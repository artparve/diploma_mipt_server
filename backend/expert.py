from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from .auth import expert_user, get_db


router = APIRouter(prefix="/api/v1/expert", dependencies=[Depends(expert_user)])
ACTIVE_RUBRIC = "demo-h-v1"
RUBRICS = {
    ACTIVE_RUBRIC: {
        "title": "Целостная оценка ревью (H)",
        "technical_demo": True,
        "anchors": [
            "Полезного ревью нет или ответ вводит в заблуждение.",
            "Есть верные наблюдения, но основная проблема не раскрыта.",
            "Проблема распознана частично или требуется существенная доработка.",
            "Проблема объяснена, исправление применимо с небольшими недочётами.",
            "Проблема точно выявлена, комментарий конкретен, исправление пригодно к применению.",
        ],
    },
}


class EvaluationForm(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    status: Literal["completed", "abstained", "data_problem"] | None = None
    score: Annotated[int | None, Field(ge=0, le=4)] = None
    rationale: Annotated[str, Field(max_length=4000, pattern=r"^[^\x00]*$")] = ""


def make_packet(example, review):
    issue_fields = ("file", "line_start", "line_end", "category", "comment", "proposed_patch")
    return {
        "source_files": [{"path": file["path"], "content": file["content"]} for file in example["source_files"]],
        "allowed_context": example["allowed_context"],
        "issues": [{key: issue[key] for key in issue_fields} for issue in review["structured_response"]["issues"]],
    }


def present(row):
    return {
        "id": row["id"], "rubric_version": row["rubric_version"], "rubric": RUBRICS[row["rubric_version"]],
        "data": row["payload"], "submitted_at": row["submitted_at"],
        "packet": row["packet"] if row["status"] == "published" else None,
        "available": row["status"] == "published",
    }


@router.get("/history")
def history(user=Depends(expert_user), db=Depends(get_db)):
    return db.execute("""
        SELECT e.id, e.rubric_version, e.payload AS data, e.updated_at, e.submitted_at,
               r.status = 'published' AS available
        FROM expert_evaluations e JOIN model_reviews r USING (review_id)
        WHERE e.expert_id = %s ORDER BY e.updated_at DESC
    """, (user["id"],)).fetchall()


@router.post("/next")
def next_task(user=Depends(expert_user), db=Depends(get_db)):
    with db.transaction():
        db.execute("SELECT id FROM portal_users WHERE id = %s FOR UPDATE", (user["id"],))
        draft = db.execute("""
            SELECT e.*, r.status FROM expert_evaluations e JOIN model_reviews r USING (review_id)
            WHERE e.expert_id = %s AND e.submitted_at IS NULL AND r.status = 'published'
            ORDER BY e.updated_at DESC LIMIT 1
        """, (user["id"],)).fetchone()
        if draft is not None:
            return present(draft)

        review = db.execute("""
            SELECT r.review_id, r.payload AS review, c.payload AS example
            FROM model_reviews r JOIN code_examples c
              ON (c.producer_id, c.external_id) = (r.producer_id, r.example_external_id)
            WHERE r.status = 'published' AND NOT EXISTS (
              SELECT 1 FROM expert_evaluations e WHERE e.review_id = r.review_id AND e.expert_id = %s
            )
            ORDER BY CASE
              WHEN EXISTS (SELECT 1 FROM expert_evaluations e WHERE e.review_id = r.review_id
                           AND e.submitted_at IS NOT NULL AND e.payload->>'status' = 'completed') THEN 2
              WHEN EXISTS (SELECT 1 FROM expert_evaluations e WHERE e.review_id = r.review_id
                           AND e.submitted_at IS NULL AND e.reserved_until > now()) THEN 1 ELSE 0
            END, random() LIMIT 1 FOR UPDATE OF r
        """, (user["id"],)).fetchone()
        if review is None:
            return None
        row = db.execute("""
            INSERT INTO expert_evaluations (id, expert_id, review_id, rubric_version, packet)
            VALUES (%s, %s, %s, %s, %s) RETURNING *, 'published' AS status
        """, (uuid4(), user["id"], review["review_id"], ACTIVE_RUBRIC,
              Jsonb(make_packet(review["example"], review["review"])))).fetchone()
        return present(row)


def get_task(db, user_id, evaluation_id, lock=False):
    query = """
        SELECT e.*, r.status FROM expert_evaluations e JOIN model_reviews r USING (review_id)
        WHERE e.id = %s AND e.expert_id = %s
    """
    row = db.execute(query + (" FOR UPDATE OF r, e" if lock else ""), (evaluation_id, user_id)).fetchone()
    if row is None:
        raise HTTPException(404, "Задание не найдено.")
    return row


@router.get("/tasks/{evaluation_id}")
def task(evaluation_id: UUID, user=Depends(expert_user), db=Depends(get_db)):
    return present(get_task(db, user["id"], evaluation_id))


def save_task(db, user_id, evaluation_id, form, submit):
    with db.transaction():
        task = get_task(db, user_id, evaluation_id, lock=True)
        if task["submitted_at"] is not None or task["status"] != "published":
            raise HTTPException(409, "Оценка уже отправлена или задание снято с публикации.")
        if submit and (not form.status or not form.rationale or (form.status == "completed" and form.score is None)):
            raise HTTPException(422, "Выберите статус, укажите обоснование и поставьте балл для завершённой оценки.")
        payload = form.model_dump()
        if form.status != "completed":
            payload["score"] = None
        updated = db.execute("""
            UPDATE expert_evaluations SET payload = %s, updated_at = now(),
              submitted_at = CASE WHEN %s THEN now() END WHERE id = %s RETURNING *
        """, (Jsonb(payload), submit, evaluation_id)).fetchone()
        return present({**updated, "status": "published"})


@router.put("/tasks/{evaluation_id}")
def save_draft(evaluation_id: UUID, form: EvaluationForm, user=Depends(expert_user), db=Depends(get_db)):
    return save_task(db, user["id"], evaluation_id, form, submit=False)


@router.post("/tasks/{evaluation_id}/submit")
def submit_task(evaluation_id: UUID, form: EvaluationForm, user=Depends(expert_user), db=Depends(get_db)):
    return save_task(db, user["id"], evaluation_id, form, submit=True)
