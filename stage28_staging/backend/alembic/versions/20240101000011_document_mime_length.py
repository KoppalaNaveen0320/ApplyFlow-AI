"""Allow full document media types, including DOCX."""
from alembic import op
import sqlalchemy as sa

revision = "20240101000011"
down_revision = "20240101000010"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("documents", "file_type", existing_type=sa.String(50), type_=sa.String(127))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM documents WHERE length(file_type) > 50)")):
        raise RuntimeError("Cannot narrow file_type without losing stored media types")
    op.alter_column("documents", "file_type", existing_type=sa.String(127), type_=sa.String(50))
