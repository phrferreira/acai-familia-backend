"""venda por peso passa a usar o valor digitado: remove `itens_comanda.peso_kg`

O produto vendido por peso não tem preço pronto nem peso: o atendente digita o valor que a
balança mostrou e ele vira o `preco_unitario` do item. A coluna `peso_kg` da 0015 nunca foi
usada em venda real (só em testes), então sai junto com a constraint. Itens que já tinham peso
são convertidos para o valor final (preço do kg × peso, em centavos), o que preserva o subtotal.
`produtos.vendido_por_peso` continua.
"""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE itens_comanda SET preco_unitario = ROUND(preco_unitario * peso_kg, 2) "
        "WHERE peso_kg IS NOT NULL"
    )
    op.drop_constraint("ck_itens_comanda_peso", "itens_comanda", type_="check")
    op.drop_column("itens_comanda", "peso_kg")


def downgrade() -> None:
    # Itens convertidos no upgrade ficam com o valor final (o peso original não é recuperável).
    op.add_column("itens_comanda", sa.Column("peso_kg", sa.Numeric(8, 3), nullable=True))
    op.create_check_constraint(
        "ck_itens_comanda_peso", "itens_comanda", "peso_kg IS NULL OR peso_kg > 0"
    )
