"""Add Groq AI provider metadata, extracted requirements, and caching keys."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20240101000004"
down_revision = "20240101000003"
branch_labels = None
depends_on = None


def _has_column(inspector, table_name: str, col_name: str) -> bool:
    return any(col["name"] == col_name for col in inspector.get_columns(table_name))


def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)

    with op.batch_alter_table("jobs") as batch_op:
        if not _has_column(inspector, "jobs", "extracted_requirements"):
            batch_op.add_column(sa.Column("extracted_requirements", sa.JSON(), nullable=True))
        if not _has_column(inspector, "jobs", "ai_provider"):
            batch_op.add_column(sa.Column("ai_provider", sa.String(50), nullable=True))
        if not _has_column(inspector, "jobs", "ai_model"):
            batch_op.add_column(sa.Column("ai_model", sa.String(120), nullable=True))
        if not _has_column(inspector, "jobs", "ai_cache_key"):
            batch_op.add_column(sa.Column("ai_cache_key", sa.String(64), nullable=True))
        if not _has_column(inspector, "jobs", "extracted_at"):
            batch_op.add_column(sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=True))
        if not _has_column(inspector, "jobs", "updated_at"):
            batch_op.add_column(sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))

    with op.batch_alter_table("applications") as batch_op:
        if not _has_column(inspector, "applications", "ai_answer_cache_key"):
            batch_op.add_column(sa.Column("ai_answer_cache_key", sa.String(64), nullable=True))
        if not _has_column(inspector, "applications", "ai_provider"):
            batch_op.add_column(sa.Column("ai_provider", sa.String(50), nullable=True))
        if not _has_column(inspector, "applications", "ai_model"):
            batch_op.add_column(sa.Column("ai_model", sa.String(120), nullable=True))


def downgrade():
    with op.batch_alter_table("applications") as batch_op:
        batch_op.drop_column("ai_model")
        batch_op.drop_column("ai_provider")
        batch_op.drop_column("ai_answer_cache_key")

    with op.batch_alter_table("jobs") as batch_op:
        batch_op.drop_column("updated_at")
        batch_op.drop_column("extracted_at")
        batch_op.drop_column("ai_cache_key")
        batch_op.drop_column("ai_model")
        batch_op.drop_column("ai_provider")
        batch_op.drop_column("extracted_requirements")
