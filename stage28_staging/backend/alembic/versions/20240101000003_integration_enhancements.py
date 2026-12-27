"""Safe integration enhancements: user prefs, profile fields, languages, document storage, job normalization, application events & constraints."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20240101000003"
down_revision = "20240101000002"
branch_labels = None
depends_on = None


def _has_table(inspector, table_name: str) -> bool:
    return table_name in inspector.get_table_names()


def _has_column(inspector, table_name: str, col_name: str) -> bool:
    return any(col["name"] == col_name for col in inspector.get_columns(table_name))


def _has_index(inspector, table_name: str, index_name: str) -> bool:
    return any(idx["name"] == index_name for idx in inspector.get_indexes(table_name))


def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)

    # 1. Users preferences
    with op.batch_alter_table("users") as batch_op:
        if not _has_column(inspector, "users", "timezone"):
            batch_op.add_column(sa.Column("timezone", sa.String(100), nullable=True, server_default="Central"))
        if not _has_column(inspector, "users", "preferred_language"):
            batch_op.add_column(sa.Column("preferred_language", sa.String(50), nullable=True, server_default="English"))
        if not _has_column(inspector, "users", "notification_preferences"):
            batch_op.add_column(sa.Column("notification_preferences", sa.JSON(), nullable=True))

    # 2. Profiles enhancements + unique(user_id)
    with op.batch_alter_table("profiles") as batch_op:
        if not _has_column(inspector, "profiles", "target_role"):
            batch_op.add_column(sa.Column("target_role", sa.String(255), nullable=True))
        if not _has_column(inspector, "profiles", "work_style"):
            batch_op.add_column(sa.Column("work_style", sa.String(100), nullable=True))
        if not _has_column(inspector, "profiles", "target_locations"):
            batch_op.add_column(sa.Column("target_locations", sa.String(500), nullable=True))
        if not _has_column(inspector, "profiles", "experience_level"):
            batch_op.add_column(sa.Column("experience_level", sa.String(100), nullable=True))
        if not _has_column(inspector, "profiles", "work_authorization"):
            batch_op.add_column(sa.Column("work_authorization", sa.String(255), nullable=True))
        if not _has_column(inspector, "profiles", "notice_period"):
            batch_op.add_column(sa.Column("notice_period", sa.String(100), nullable=True))
        if not _has_column(inspector, "profiles", "onboarding_completed"):
            batch_op.add_column(sa.Column("onboarding_completed", sa.Boolean(), nullable=True, server_default=sa.false()))
        if not _has_column(inspector, "profiles", "updated_at"):
            batch_op.add_column(sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))

    inspector = inspect(bind)
    if not _has_index(inspector, "profiles", "ix_profiles_user_id_unique"):
        op.create_index("ix_profiles_user_id_unique", "profiles", ["user_id"], unique=True)

    # 3. Languages table
    if not _has_table(inspector, "languages"):
        op.create_table(
            "languages",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("profile_id", sa.Integer(), sa.ForeignKey("profiles.id"), nullable=False),
            sa.Column("name", sa.String(100)),
            sa.Column("proficiency", sa.String(50)),
        )

    # 4. Documents storage metadata
    with op.batch_alter_table("documents") as batch_op:
        if not _has_column(inspector, "documents", "stored_path"):
            batch_op.add_column(sa.Column("stored_path", sa.String(1000), nullable=True))
        if not _has_column(inspector, "documents", "file_hash"):
            batch_op.add_column(sa.Column("file_hash", sa.String(64), nullable=True))
        if not _has_column(inspector, "documents", "idempotency_key"):
            batch_op.add_column(sa.Column("idempotency_key", sa.String(128), nullable=True))

    # 5. Jobs normalization & timestamp
    with op.batch_alter_table("jobs") as batch_op:
        if not _has_column(inspector, "jobs", "normalized_url"):
            batch_op.add_column(sa.Column("normalized_url", sa.String(1000), nullable=True))
        if not _has_column(inspector, "jobs", "analyzed_at"):
            batch_op.add_column(sa.Column("analyzed_at", sa.DateTime(timezone=True), nullable=True))

    inspector = inspect(bind)
    if not _has_index(inspector, "jobs", "ix_jobs_user_normalized_url"):
        op.create_index(
            "ix_jobs_user_normalized_url",
            "jobs",
            ["user_id", "normalized_url"],
            unique=True,
            sqlite_where=sa.text("normalized_url IS NOT NULL"),
            postgresql_where=sa.text("normalized_url IS NOT NULL"),
        )

    # 6. Applications enhancements & attempt constraint
    with op.batch_alter_table("applications") as batch_op:
        if not _has_column(inspector, "applications", "answers"):
            batch_op.add_column(sa.Column("answers", sa.JSON(), nullable=True))
        if not _has_column(inspector, "applications", "consent_confirmed"):
            batch_op.add_column(sa.Column("consent_confirmed", sa.Boolean(), nullable=True, server_default=sa.false()))
        if not _has_column(inspector, "applications", "approved_at"):
            batch_op.add_column(sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))
        if not _has_column(inspector, "applications", "requires_action_reason"):
            batch_op.add_column(sa.Column("requires_action_reason", sa.Text(), nullable=True))
        if not _has_column(inspector, "applications", "attempt_number"):
            batch_op.add_column(sa.Column("attempt_number", sa.Integer(), nullable=False, server_default="1"))
        if not _has_column(inspector, "applications", "updated_at"):
            batch_op.add_column(sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))

    inspector = inspect(bind)
    if not _has_index(inspector, "applications", "ix_applications_user_job_attempt"):
        op.create_index(
            "ix_applications_user_job_attempt",
            "applications",
            ["user_id", "job_id", "attempt_number"],
            unique=True,
            sqlite_where=sa.text("job_id IS NOT NULL"),
            postgresql_where=sa.text("job_id IS NOT NULL"),
        )

    # 7. Application events table
    if not _has_table(inspector, "application_events"):
        op.create_table(
            "application_events",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("application_id", sa.Integer(), sa.ForeignKey("applications.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("event_type", sa.String(100), nullable=False),
            sa.Column("stage", sa.String(100), nullable=True),
            sa.Column("message", sa.Text(), nullable=True),
            sa.Column("idempotency_key", sa.String(128), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_application_events_application_id", "application_events", ["application_id"])
        op.create_index(
            "ix_app_events_app_idempotency",
            "application_events",
            ["application_id", "idempotency_key"],
            unique=True,
            sqlite_where=sa.text("idempotency_key IS NOT NULL"),
            postgresql_where=sa.text("idempotency_key IS NOT NULL"),
        )


def downgrade():
    op.drop_table("application_events")
    op.drop_index("ix_applications_user_job_attempt", table_name="applications")
    op.drop_index("ix_jobs_user_normalized_url", table_name="jobs")
    op.drop_table("languages")
    op.drop_index("ix_profiles_user_id_unique", table_name="profiles")
