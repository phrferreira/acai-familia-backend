"""venda por peso: `produtos.vendido_por_peso` e `itens_comanda.peso_kg`

Revision ID: 0015
Revises: 0014

Aditiva: produtos existentes ficam `vendido_por_peso = false` e itens existentes `peso_kg` nulo,
então nada muda no que já foi vendido. Em produto por peso o preço é por kg (tamanho "Kg") e o
item da comanda guarda o peso da balança.
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "produtos",
        sa.Column("vendido_por_peso", sa.Boolean, nullable=False, server_default=sa.false()),
    )
    op.add_column("itens_comanda", sa.Column("peso_kg", sa.Numeric(8, 3), nullable=True))
    op.create_check_constraint(
        "ck_itens_comanda_peso", "itens_comanda", "peso_kg IS NULL OR peso_kg > 0"
    )


def downgrade() -> None:
    op.drop_constraint("ck_itens_comanda_peso", "itens_comanda", type_="check")
    op.drop_column("itens_comanda", "peso_kg")
    op.drop_column("produtos", "vendido_por_peso")
