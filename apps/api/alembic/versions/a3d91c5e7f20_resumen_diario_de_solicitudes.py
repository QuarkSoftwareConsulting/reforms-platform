"""resumen diario de solicitudes

Revision ID: a3d91c5e7f20
Revises: 7704c1b84c3a
Create Date: 2026-12-11 10:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a3d91c5e7f20"
down_revision: str | None = "7704c1b84c3a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # El server_default rellena a los profesionales que ya existen: avisos activados
    # por defecto tambien para ellos (decision D5).
    op.add_column(
        "professionals",
        sa.Column(
            "daily_digest_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
    )
    op.add_column(
        "professionals",
        sa.Column("daily_digest_last_sent_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("professionals", "daily_digest_last_sent_at")
    op.drop_column("professionals", "daily_digest_enabled")
