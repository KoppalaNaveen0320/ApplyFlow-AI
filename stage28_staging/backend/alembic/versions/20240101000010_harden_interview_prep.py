"""Harden interview prep schema: question source tracking and unique attempt number constraint."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect, text

revision = "20240101000010"
down_revision = "20240101000009"
branch_labels = None
depends_on = None

UQ_NAME = "uq_interview_attempts_question_attempt_num"


def upgrade():
    bind = op.get_bind()
    insp = inspect(bind)
    existing_tables = set(insp.get_table_names())

    if "interview_questions" in existing_tables:
        q_cols = {c["name"] for c in insp.get_columns("interview_questions")}
        if "source" not in q_cols:
            op.add_column(
                "interview_questions",
                sa.Column(
                    "source",
                    sa.String(length=20),
                    nullable=False,
                    server_default="deterministic",
                ),
            )
            # Backfill legacy Stage 2.12 rows from their owning session provider without deleting data
            bind.execute(
                text(
                    """
                    UPDATE interview_questions
                    SET source = CASE
                        WHEN EXISTS (
                            SELECT 1 FROM interview_sessions AS s
                            WHERE s.id = interview_questions.session_id
                              AND s.provider = 'ollama'
                        ) THEN 'ollama'
                        ELSE 'deterministic'
                    END
                    """
                )
            )

    if "interview_attempts" in existing_tables:
        # Preserve all existing rows: if any question has duplicate attempt_numbers, renumber that question's rows sequentially
        dup_qids = [
            row[0]
            for row in bind.execute(
                text(
                    """
                    SELECT DISTINCT question_id
                    FROM interview_attempts
                    GROUP BY question_id, attempt_number
                    HAVING COUNT(*) > 1
                    """
                )
            ).fetchall()
        ]
        for qid in dup_qids:
            rows = bind.execute(
                text(
                    """
                    SELECT id, attempt_number
                    FROM interview_attempts
                    WHERE question_id = :qid
                    ORDER BY attempt_number ASC, created_at ASC, id ASC
                    """
                ),
                {"qid": qid},
            ).fetchall()
            for seq_num, (att_id, current_num) in enumerate(rows, start=1):
                if current_num != seq_num:
                    bind.execute(
                        text(
                            "UPDATE interview_attempts SET attempt_number = :num WHERE id = :id"
                        ),
                        {"num": seq_num, "id": att_id},
                    )
        uqs = {u["name"] for u in insp.get_unique_constraints("interview_attempts")}
        if UQ_NAME not in uqs:
            if bind.dialect.name == "sqlite":
                with op.batch_alter_table("interview_attempts") as batch_op:
                    batch_op.create_unique_constraint(
                        UQ_NAME, ["question_id", "attempt_number"]
                    )
            else:
                op.create_unique_constraint(
                    UQ_NAME,
                    "interview_attempts",
                    ["question_id", "attempt_number"],
                )


def downgrade():
    bind = op.get_bind()
    insp = inspect(bind)
    existing_tables = set(insp.get_table_names())

    if "interview_attempts" in existing_tables:
        uqs = {u["name"] for u in insp.get_unique_constraints("interview_attempts")}
        if UQ_NAME in uqs:
            if bind.dialect.name == "sqlite":
                with op.batch_alter_table("interview_attempts") as batch_op:
                    batch_op.drop_constraint(UQ_NAME, type_="unique")
            else:
                op.drop_constraint(UQ_NAME, "interview_attempts", type_="unique")

    if "interview_questions" in existing_tables:
        q_cols = {c["name"] for c in insp.get_columns("interview_questions")}
        if "source" in q_cols:
            if bind.dialect.name == "sqlite":
                with op.batch_alter_table("interview_questions") as batch_op:
                    batch_op.drop_column("source")
            else:
                op.drop_column("interview_questions", "source")
