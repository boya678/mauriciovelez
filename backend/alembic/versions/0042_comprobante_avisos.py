"""add comprobante_avisos (one WhatsApp notice per transaction and outcome)

Revision ID: 0042
Revises: 0041
Create Date: 2026-11-20
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "comprobante_avisos",
        sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tipo", sa.String(12), nullable=False),
        sa.Column("detalle", sa.String(300), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("message_id", "tipo"),
    )


def downgrade() -> None:
    op.drop_table("comprobante_avisos")
