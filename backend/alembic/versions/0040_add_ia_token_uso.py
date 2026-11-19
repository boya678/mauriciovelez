"""add ia_token_uso (tokens spent by each AI call of the platform)

Revision ID: 0040
Revises: 0039
Create Date: 2026-11-10
"""
from alembic import op
import sqlalchemy as sa

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ia_token_uso",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("origen", sa.String(30), nullable=False),
        sa.Column("modelo", sa.String(100), nullable=False),
        sa.Column("tokens_in", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens_out", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens_total", sa.Integer(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ia_token_uso_created_at", "ia_token_uso", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_ia_token_uso_created_at", table_name="ia_token_uso")
    op.drop_table("ia_token_uso")
