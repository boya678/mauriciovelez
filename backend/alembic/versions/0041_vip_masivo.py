"""add VIP mass subscription campaigns and subscription origin

Revision ID: 0041
Revises: 0040
Create Date: 2026-11-19
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "suscripciones",
        sa.Column("origen", sa.String(24), nullable=False, server_default="normal"),
    )
    op.create_table(
        "vip_masivo_lotes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("usuario", sa.String(100), nullable=False),
        sa.Column("archivo", sa.String(200), nullable=False),
        sa.Column("dias", sa.Integer(), nullable=False),
        sa.Column("estado", sa.String(12), nullable=False, server_default="cargado"),
        sa.Column("total_filas", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("validas", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("invalidas", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duplicadas", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("invalidas_json", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "vip_masivo_registros",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("lote_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("celular", sa.String(15), nullable=False),
        sa.Column("celular_local", sa.String(10), nullable=False),
        sa.Column("nombre", sa.String(150), nullable=True),
        sa.Column("cliente_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("suscripcion_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("suscripcion_inicio", sa.DateTime(timezone=True), nullable=True),
        sa.Column("suscripcion_fin", sa.DateTime(timezone=True), nullable=True),
        sa.Column("estado", sa.String(24), nullable=False, server_default="pendiente"),
        sa.Column("notificacion_encolada", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("error", sa.String(300), nullable=True),
        sa.ForeignKeyConstraint(["lote_id"], ["vip_masivo_lotes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["suscripcion_id"], ["suscripciones.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("lote_id", "celular_local", name="uq_vip_masivo_lote_celular"),
    )
    op.create_index("ix_vip_masivo_registros_lote_id", "vip_masivo_registros", ["lote_id"])
    op.create_index("ix_vip_masivo_registros_celular_local", "vip_masivo_registros", ["celular_local"])
    op.create_index("ix_vip_masivo_registros_cliente_id", "vip_masivo_registros", ["cliente_id"])
    op.create_index("ix_vip_masivo_registros_suscripcion_id", "vip_masivo_registros", ["suscripcion_id"])


def downgrade() -> None:
    op.drop_index("ix_vip_masivo_registros_suscripcion_id", table_name="vip_masivo_registros")
    op.drop_index("ix_vip_masivo_registros_cliente_id", table_name="vip_masivo_registros")
    op.drop_index("ix_vip_masivo_registros_celular_local", table_name="vip_masivo_registros")
    op.drop_index("ix_vip_masivo_registros_lote_id", table_name="vip_masivo_registros")
    op.drop_table("vip_masivo_registros")
    op.drop_table("vip_masivo_lotes")
    op.drop_column("suscripciones", "origen")
