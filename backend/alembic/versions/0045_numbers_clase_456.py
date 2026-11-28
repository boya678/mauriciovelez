"""agrega al pool la clase 456 (el Excel original la traía como 465 duplicada)

Revision ID: 0045
Revises: 0044
Create Date: 2026-11-27
"""
from alembic import op
import sqlalchemy as sa

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None

NUMEROS = ["0456", "1456", "2456", "3456", "7456", "8456", "9456"]


def upgrade() -> None:
    conn = op.get_bind()
    existentes = conn.execute(
        sa.text("SELECT count(*) FROM numbers WHERE right(number, 3) IN ('456', '654')")
    ).scalar()
    if existentes:
        return
    siguiente = conn.execute(sa.text("SELECT coalesce(max(order_index), 0) FROM numbers")).scalar()
    for numero in NUMEROS:
        siguiente += 1
        conn.execute(
            sa.text("INSERT INTO numbers (number, assigned, order_index) VALUES (:n, false, :i)"),
            {"n": numero, "i": siguiente},
        )


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM numbers WHERE number = ANY(:n)"), {"n": NUMEROS})
