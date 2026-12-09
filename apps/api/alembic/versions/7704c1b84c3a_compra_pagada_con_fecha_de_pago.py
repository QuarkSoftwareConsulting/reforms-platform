"""compra pagada con fecha de pago

Revision ID: 7704c1b84c3a
Revises: f886d0363520
Create Date: 2026-12-05 17:55:23.948032
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "7704c1b84c3a"
down_revision: str | None = "f886d0363520"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Una compra pagada o reembolsada escrita fuera de la app puede no tener fecha de
    # pago y el CHECK no se podria crear. Se fecha por su creacion: es el dia en que
    # la grafica del Resumen ya la mostraba (coalesce de #56), asi que no cambia nada.
    op.execute(
        "UPDATE lead_purchases SET paid_at = created_at "
        "WHERE status IN ('paid', 'refunded') AND paid_at IS NULL"
    )
    op.create_check_constraint(
        op.f("ck_lead_purchases_paid_has_paid_at"),
        "lead_purchases",
        "status NOT IN ('paid', 'refunded') OR paid_at IS NOT NULL",
    )


def downgrade() -> None:
    # El relleno del upgrade no se deshace: ya no se distingue que filas lo recibieron,
    # y una fecha de pago de mas no rompe nada.
    op.drop_constraint(op.f("ck_lead_purchases_paid_has_paid_at"), "lead_purchases", type_="check")
