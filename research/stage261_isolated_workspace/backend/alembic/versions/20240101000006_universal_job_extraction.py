"""Add url_classification and extraction_metadata provenance columns to jobs."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20240101000006"
down_revision = "20240101000005"
branch_labels = None
depends_on = None


def _has_column(inspector, table_name: str, col_name: str) -> bool:
    return any(col["name"] == col_name for col in inspector.get_columns(table_name))


def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)

    with op.batch_alter_table("jobs") as batch_op:
        if not _has_column(inspector, "jobs", "url_classification"):
            batch_op.add_column(sa.Column("url_classification", sa.String(60), nullable=True))
        if not _has_column(inspector, "jobs", "extraction_metadata"):
            batch_op.add_column(sa.Column("extraction_metadata", sa.JSON(), nullable=True))


def downgrade():
    with op.batch_alter_table("jobs") as batch_op:
        batch_op.drop_column("extraction_metadata")
        batch_op.drop_column("url_classification")
