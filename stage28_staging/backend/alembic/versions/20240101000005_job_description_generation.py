"""Add description_source, candidate_fit_summary, and inferred_cache_key to jobs."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20240101000005"
down_revision = "20240101000004"
branch_labels = None
depends_on = None


def _has_column(inspector, table_name: str, col_name: str) -> bool:
    return any(col["name"] == col_name for col in inspector.get_columns(table_name))


def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)

    with op.batch_alter_table("jobs") as batch_op:
        if not _has_column(inspector, "jobs", "description_source"):
            batch_op.add_column(sa.Column("description_source", sa.String(40), nullable=True))
        if not _has_column(inspector, "jobs", "candidate_fit_summary"):
            batch_op.add_column(sa.Column("candidate_fit_summary", sa.JSON(), nullable=True))
        if not _has_column(inspector, "jobs", "inferred_cache_key"):
            batch_op.add_column(sa.Column("inferred_cache_key", sa.String(64), nullable=True))


def downgrade():
    with op.batch_alter_table("jobs") as batch_op:
        batch_op.drop_column("inferred_cache_key")
        batch_op.drop_column("candidate_fit_summary")
        batch_op.drop_column("description_source")
