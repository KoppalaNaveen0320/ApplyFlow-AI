"""Add interview_sessions, interview_questions, and interview_attempts tables."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20240101000009"
down_revision = "20240101000008"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = inspect(bind)
    existing = set(insp.get_table_names())

    if "interview_sessions" not in existing:
        op.create_table(
            "interview_sessions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("job_id", sa.Integer(), sa.ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True),
            sa.Column("application_id", sa.Integer(), sa.ForeignKey("applications.id", ondelete="SET NULL"), nullable=True),
            sa.Column("title", sa.String(length=255), nullable=False),
            sa.Column("company", sa.String(length=255), nullable=True),
            sa.Column("provider", sa.String(length=50), nullable=False, server_default="ollama"),
            sa.Column("model", sa.String(length=120), nullable=True),
            sa.Column("generation_status", sa.String(length=50), nullable=False, server_default="pending"),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("skill_gap_snapshot", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_interview_sessions_user_id", "interview_sessions", ["user_id"])
        op.create_index("ix_interview_sessions_job_id", "interview_sessions", ["job_id"])
        op.create_index("ix_interview_sessions_application_id", "interview_sessions", ["application_id"])

    if "interview_questions" not in existing:
        op.create_table(
            "interview_questions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("interview_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("question_index", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("category", sa.String(length=40), nullable=False),
            sa.Column("difficulty", sa.String(length=20), nullable=False, server_default="medium"),
            sa.Column("question", sa.Text(), nullable=False),
            sa.Column("relevant_requirement", sa.String(length=255), nullable=True),
            sa.Column("why_it_matters", sa.Text(), nullable=True),
            sa.Column("answer_guidance", sa.Text(), nullable=True),
            sa.Column("verified_evidence", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_interview_questions_session_id", "interview_questions", ["session_id"])
        op.create_index("ix_interview_questions_user_id", "interview_questions", ["user_id"])

    if "interview_attempts" not in existing:
        op.create_table(
            "interview_attempts",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("question_id", sa.Integer(), sa.ForeignKey("interview_questions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("interview_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("attempt_number", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("answer_text", sa.Text(), nullable=False),
            sa.Column("feedback_status", sa.String(length=40), nullable=False, server_default="pending"),
            sa.Column("feedback", sa.JSON(), nullable=True),
            sa.Column("feedback_error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_interview_attempts_question_id", "interview_attempts", ["question_id"])
        op.create_index("ix_interview_attempts_session_id", "interview_attempts", ["session_id"])
        op.create_index("ix_interview_attempts_user_id", "interview_attempts", ["user_id"])


def downgrade():
    bind = op.get_bind()
    insp = inspect(bind)
    existing = set(insp.get_table_names())

    for tbl in ("interview_attempts", "interview_questions", "interview_sessions"):
        if tbl in existing:
            for idx in insp.get_indexes(tbl):
                op.drop_index(idx["name"], table_name=tbl)
            op.drop_table(tbl)
