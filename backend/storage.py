from uuid import uuid4

from psycopg import sql
from psycopg.types.json import Jsonb

from .import_contract import ImportItem, ItemResult


class ImportConflict(Exception):
    def __init__(self, entity):
        super().__init__(f"{entity} identifier already exists with different data")
        self.code = f"{entity}_conflict"


def store_shared(connection, table, entity, producer_id, payload):
    external_id = payload["external_id"]
    table_name = sql.Identifier(table)
    inserted = connection.execute(
        sql.SQL("""
            INSERT INTO {} (producer_id, external_id, payload) VALUES (%s, %s, %s)
            ON CONFLICT (producer_id, external_id) DO NOTHING RETURNING 1
        """).format(table_name),
        (producer_id, external_id, Jsonb(payload)),
    ).fetchone()
    if inserted is None:
        (matches,) = connection.execute(
            sql.SQL("SELECT payload = %s FROM {} WHERE producer_id = %s AND external_id = %s").format(table_name),
            (Jsonb(payload), producer_id, external_id),
        ).fetchone()
        if not matches:
            raise ImportConflict(entity)


def store_import(connection, producer_id: str, item: ImportItem, index: int):
    example_id = item.example.external_id
    run_id = item.run.external_id
    external_id = item.review.external_id
    review_payload = Jsonb(item.review.model_dump())

    # One transaction per item also rolls back a newly inserted example or run on conflict.
    with connection.transaction():
        store_shared(connection, "code_examples", "example", producer_id, item.example.model_dump())
        store_shared(connection, "experiment_runs", "run", producer_id, item.run.model_dump())
        inserted = connection.execute(
            """
            INSERT INTO model_reviews
                (producer_id, external_id, payload, review_id, example_external_id, run_external_id)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (producer_id, external_id) DO NOTHING
            RETURNING review_id, status
            """,
            (producer_id, external_id, review_payload, uuid4(), example_id, run_id),
        ).fetchone()
        if inserted is not None:
            review_id, publication_status = inserted
            outcome = "accepted"
        else:
            review_id, publication_status, matches = connection.execute(
                """
                SELECT review_id, status, payload = %s AND example_external_id = %s AND run_external_id = %s
                FROM model_reviews WHERE producer_id = %s AND external_id = %s
                """,
                (review_payload, example_id, run_id, producer_id, external_id),
            ).fetchone()
            if not matches:
                raise ImportConflict("result")
            outcome = "already_accepted"

    return ItemResult(
        index=index, status=outcome, external_result_id=external_id,
        review_id=str(review_id), publication_status=publication_status,
    )
