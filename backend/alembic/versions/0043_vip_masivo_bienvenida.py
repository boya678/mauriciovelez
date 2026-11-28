"""vip_masivo_lotes.enviar_bienvenida

Revision ID: 0043
Revises: 0042
Create Date: 2026-11-21
"""
from alembic import op
import sqlalchemy as sa

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "vip_masivo_lotes",
        sa.Column("enviar_bienvenida", sa.Boolean(), nullable=False, server_default=sa.true()),
    )


def downgrade() -> None:
    op.drop_column("vip_masivo_lotes", "enviar_bienvenida")
