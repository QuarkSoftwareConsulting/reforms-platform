"""resumen diario de solicitudes

Revision ID: a3d91c5e7f20
Revises: 393fc6d5363b
Create Date: 2026-12-11 10:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a3d91c5e7f20"
down_revision: str | None = "393fc6d5363b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # El server_default rellena a los profesionales que ya existen: el resumen queda
    # desactivado tambien para ellos y cada uno lo activa desde su perfil (decision D5).
    op.add_column(
        "professionals",
        sa.Column(
            "daily_digest_enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    # El resumen sale por la cola de correos y lleva la baja en un clic en cabeceras.
    op.add_column(
        "outbound_emails",
        sa.Column(
            "headers",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("outbound_emails", "headers")
    op.drop_column("professionals", "daily_digest_enabled")
