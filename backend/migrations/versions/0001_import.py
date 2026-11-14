"""Store immutable import payloads in PostgreSQL."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001_import"
down_revision = None
branch_labels = None
depends_on = None


def import_columns():
    return (
        sa.Column("producer_id", sa.Text(), primary_key=True),
        sa.Column("external_id", sa.Text(), primary_key=True),
        sa.Column("payload", JSONB(), nullable=False),
    )


def upgrade():
    op.create_table("code_examples", *import_columns())
    op.create_table("experiment_runs", *import_columns())
    op.create_table(
        "model_reviews",
        *import_columns(),
        sa.Column("review_id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("example_external_id", sa.Text(), nullable=False),
        sa.Column("run_external_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending_review"),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["producer_id", "example_external_id"], ["code_examples.producer_id", "code_examples.external_id"]
        ),
        sa.ForeignKeyConstraint(
            ["producer_id", "run_external_id"], ["experiment_runs.producer_id", "experiment_runs.external_id"]
        ),
        sa.CheckConstraint(
            "status IN ('pending_review', 'published', 'rejected', 'withdrawn')", name="review_status"
        ),
    )


def downgrade():
    op.drop_table("model_reviews")
    op.drop_table("experiment_runs")
    op.drop_table("code_examples")
