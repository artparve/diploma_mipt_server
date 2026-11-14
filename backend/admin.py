import csv
import io
import json
import secrets
from typing import Annotated, Literal
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from .auth import admin_user, get_db, hash_password
from .expert import RUBRICS


router = APIRouter(prefix="/api/v1/admin", dependencies=[Depends(admin_user)])
public = APIRouter(prefix="/api/v1")


@public.get("/stats")
def stats(db=Depends(get_db)):
    return db.execute("""
        SELECT count(DISTINCT (producer_id, example_external_id)) AS examples,
          count(*) AS reviews,
          (SELECT count(*) FROM expert_evaluations e JOIN model_reviews r USING (review_id)
           WHERE r.status = 'published' AND e.submitted_at IS NOT NULL) AS evaluations
        FROM model_reviews WHERE status = 'published'
    """).fetchone()


@router.get("/reviews")
def reviews(status: Literal["pending_review", "published", "rejected", "withdrawn"] | None = None,
            offset: Annotated[int, Field(ge=0)] = 0, db=Depends(get_db)):
    return db.execute("""
        SELECT r.review_id, r.external_id, r.status, r.imported_at,
               x.payload->>'model_id' AS model, x.payload->>'synthetic' AS synthetic,
               (SELECT count(*) FROM expert_evaluations e WHERE e.review_id = r.review_id
                AND e.submitted_at IS NOT NULL) AS submissions
        FROM model_reviews r JOIN experiment_runs x
          ON (x.producer_id, x.external_id) = (r.producer_id, r.run_external_id)
        WHERE (%s::text IS NULL OR r.status = %s)
        ORDER BY r.imported_at DESC, r.review_id LIMIT 50 OFFSET %s
    """, (status, status, offset)).fetchall()


@router.get("/reviews/{review_id}")
def review_details(review_id: UUID, db=Depends(get_db)):
    row = db.execute("""
        SELECT r.review_id, r.status, r.payload AS review, c.payload AS example, x.payload AS run
        FROM model_reviews r JOIN code_examples c
          ON (c.producer_id, c.external_id) = (r.producer_id, r.example_external_id)
        JOIN experiment_runs x ON (x.producer_id, x.external_id) = (r.producer_id, r.run_external_id)
        WHERE r.review_id = %s
    """, (review_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Ответ не найден.")
    row["events"] = db.execute("""
        SELECT previous_status, status, reason, created_at FROM publication_events
        WHERE review_id = %s ORDER BY id DESC
    """, (review_id,)).fetchall()
    row["evaluations"] = db.execute("""
        SELECT e.id, u.login, e.rubric_version, e.payload, e.updated_at, e.submitted_at
        FROM expert_evaluations e JOIN portal_users u ON u.id = e.expert_id
        WHERE e.review_id = %s ORDER BY e.updated_at DESC
    """, (review_id,)).fetchall()
    return row


class Decision(BaseModel):
    status: Literal["published", "rejected", "withdrawn"]
    reason: Annotated[str, Field(max_length=1000, pattern=r"^[^\x00]*$")] = ""


@router.post("/reviews/{review_id}/decision")
def decide(review_id: UUID, decision: Decision, db=Depends(get_db), user=Depends(admin_user)):
    previous = {"published": "pending_review", "rejected": "pending_review", "withdrawn": "published"}
    reason = decision.reason.strip() or None
    if decision.status != "published" and not reason:
        raise HTTPException(422, "Укажите причину решения.")
    with db.transaction():
        row = db.execute("""
            SELECT r.status, r.payload, x.payload->'synthetic' = 'true'::jsonb AS synthetic
            FROM model_reviews r JOIN experiment_runs x
              ON (x.producer_id, x.external_id) = (r.producer_id, r.run_external_id)
            WHERE r.review_id = %s FOR UPDATE OF r
        """, (review_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Ответ не найден.")
        if row["status"] != previous[decision.status]:
            raise HTTPException(409, "Статус записи уже изменился. Обновите страницу.")
        if decision.status == "published" and (not row["synthetic"] or row["payload"]["status"] not in (
            "awaiting_experts", "measured_empty_review",
        )):
            raise HTTPException(422, "Для технической проверки публикуются синтетические структурированные ответы.")
        db.execute("UPDATE model_reviews SET status = %s WHERE review_id = %s", (decision.status, review_id))
        db.execute("""
            INSERT INTO publication_events (review_id, actor_id, previous_status, status, reason)
            VALUES (%s, %s, %s, %s, %s)
        """, (review_id, user["id"], row["status"], decision.status, reason))
    return {"status": decision.status}


@router.get("/users")
def users(offset: Annotated[int, Field(ge=0)] = 0, db=Depends(get_db)):
    return db.execute("""
        SELECT id, login, role, profile, created_at, must_change FROM portal_users
        WHERE role = 'expert' ORDER BY created_at DESC, id LIMIT 50 OFFSET %s
    """, (offset,)).fetchall()


@router.post("/users/{user_id}/reset")
def reset(user_id: UUID, db=Depends(get_db)):
    password = secrets.token_urlsafe(18)
    with db.transaction():
        row = db.execute("""
            UPDATE portal_users SET password_hash = %s, must_change = true
            WHERE id = %s AND role = 'expert' RETURNING id
        """, (hash_password(password), user_id)).fetchone()
        if row is None:
            raise HTTPException(404, "Эксперт не найден.")
        db.execute("DELETE FROM portal_sessions WHERE user_id = %s", (user_id,))
    return {"temporary_password": password}


EXPORT_TABLES = {
    "code_examples": "SELECT * FROM code_examples",
    "experiment_runs": "SELECT * FROM experiment_runs",
    "model_reviews": "SELECT * FROM model_reviews",
    "publication_events": "SELECT * FROM publication_events",
    "expert_evaluations": "SELECT * FROM expert_evaluations",
    "users": "SELECT id, login, role, must_change, profile, created_at FROM portal_users",
}


@router.get("/export/{kind}")
def export(kind: Literal["json", "csv"], db=Depends(get_db)):
    tables = {}
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        for name, query in EXPORT_TABLES.items():
            cursor = db.execute(query)
            tables[name] = ([col.name for col in cursor.description], jsonable_encoder(cursor.fetchall()))
    tables["rubrics"] = (["version", "definition"], [
        {"version": version, "definition": definition} for version, definition in RUBRICS.items()
    ])
    if kind == "json":
        data = {name: rows for name, (_, rows) in tables.items()}
        return Response(json.dumps(data, ensure_ascii=False), media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="ccrqs.json"'})
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, (fields, rows) in tables.items():
            stream = io.StringIO(newline="")
            writer = csv.writer(stream)
            writer.writerow(fields)
            writer.writerows([json.dumps(row[key], ensure_ascii=False) for key in fields] for row in rows)
            archive.writestr(f"{name}.csv", stream.getvalue())
    return Response(output.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="ccrqs-csv.zip"'})
