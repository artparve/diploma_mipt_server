"""Add accounts, publication history and versioned expert submissions."""

from alembic import op

revision = "0002_portal"
down_revision = "0001_import"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE portal_users (
            id uuid PRIMARY KEY, login text UNIQUE NOT NULL, password_hash text NOT NULL,
            role text NOT NULL CHECK (role IN ('expert', 'admin')),
            must_change boolean NOT NULL DEFAULT false,
            profile jsonb NOT NULL DEFAULT '{}'::jsonb, created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE TABLE portal_sessions (
            token_hash text PRIMARY KEY, user_id uuid NOT NULL REFERENCES portal_users(id) ON DELETE CASCADE,
            expires_at timestamptz NOT NULL DEFAULT (now() + interval '7 days')
        );
        CREATE INDEX portal_sessions_user ON portal_sessions(user_id);
        CREATE TABLE auth_limits (
            bucket text PRIMARY KEY, attempts integer NOT NULL, until timestamptz NOT NULL
        );
        CREATE TABLE publication_events (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            review_id uuid NOT NULL REFERENCES model_reviews(review_id),
            actor_id uuid NOT NULL REFERENCES portal_users(id), previous_status text NOT NULL,
            status text NOT NULL, reason text, created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE TABLE expert_evaluations (
            id uuid PRIMARY KEY, expert_id uuid NOT NULL REFERENCES portal_users(id),
            review_id uuid NOT NULL REFERENCES model_reviews(review_id),
            rubric_version text NOT NULL, packet jsonb NOT NULL, payload jsonb NOT NULL DEFAULT '{}'::jsonb,
            assigned_at timestamptz NOT NULL DEFAULT now(),
            reserved_until timestamptz NOT NULL DEFAULT (now() + interval '45 minutes'),
            updated_at timestamptz NOT NULL DEFAULT now(), submitted_at timestamptz,
            UNIQUE (expert_id, review_id)
        );
        CREATE INDEX expert_evaluations_review ON expert_evaluations(review_id);
    """)


def downgrade():
    op.execute("DROP TABLE expert_evaluations, publication_events, auth_limits, portal_sessions, portal_users")
