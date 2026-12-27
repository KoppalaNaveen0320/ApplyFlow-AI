"""Add nullable planning & follow-up columns to jobs and applications."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20240101000008"
down_revision = "20240101000007"
branch_labels = None
depends_on = None


def _has_col(inspector, table: str, col: str) -> bool:
    return col in {c["name"] for c in inspector.get_columns(table)}


def _has_idx(inspector, table: str, idx: str) -> bool:
    return idx in {i["name"] for i in inspector.get_indexes(table)}


def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)

    if not _has_col(inspector, "jobs", "application_deadline"):
        op.add_column("jobs", sa.Column("application_deadline", sa.DateTime(timezone=True), nullable=True))
    if not _has_idx(inspector, "jobs", "ix_jobs_application_deadline"):
        op.create_index("ix_jobs_application_deadline", "jobs", ["application_deadline"])

    if not _has_col(inspector, "applications", "interview_at"):
        op.add_column("applications", sa.Column("interview_at", sa.DateTime(timezone=True), nullable=True))
    if not _has_idx(inspector, "applications", "ix_applications_interview_at"):
        op.create_index("ix_applications_interview_at", "applications", ["interview_at"])

    if not _has_col(inspector, "applications", "notes"):
        op.add_column("applications", sa.Column("notes", sa.Text(), nullable=True))

    if not _has_col(inspector, "applications", "follow_up_at"):
        op.add_column("applications", sa.Column("follow_up_at", sa.DateTime(timezone=True), nullable=True))
    if not _has_idx(inspector, "applications", "ix_applications_follow_up_at"):
        op.create_index("ix_applications_follow_up_at", "applications", ["follow_up_at"])


def downgrade():
    bind = op.get_bind()
    inspector = inspect(bind)

    if _has_idx(inspector, "applications", "ix_applications_follow_up_at"):
        op.drop_index("ix_applications_follow_up_at", table_name="applications")
    if _has_col(inspector, "applications", "follow_up_at"):
        op.drop_column("applications", "follow_up_at")

    if _has_col(inspector, "applications", "notes"):
        op.drop_column("applications", "notes")

    if _has_idx(inspector, "applications", "ix_applications_interview_at"):
        op.drop_index("ix_applications_interview_at", table_name="applications")
    if _has_col(inspector, "applications", "interview_at"):
        op.drop_column("applications", "interview_at")

    if _has_idx(inspector, "jobs", "ix_jobs_application_deadline"):
        op.drop_index("ix_jobs_application_deadline", table_name="jobs")
    if _has_col(inspector, "jobs", "application_deadline"):
        op.drop_column("jobs", "application_deadline")
