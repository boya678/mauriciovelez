"""vip_masivo_registros: origen_asignacion y respondio_at

Revision ID: 0044
Revises: 0043
Create Date: 2026-11-25
"""
from alembic import op
import sqlalchemy as sa

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("vip_masivo_registros", sa.Column("origen_asignacion", sa.String(12), nullable=True))
    op.add_column("vip_masivo_registros", sa.Column("respondio_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("vip_masivo_registros", "respondio_at")
    op.drop_column("vip_masivo_registros", "origen_asignacion")
