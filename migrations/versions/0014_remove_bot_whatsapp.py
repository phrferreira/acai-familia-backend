"""remove o bot do WhatsApp: apaga `whatsapp_mensagens` e `conversas_whatsapp`

Revision ID: 0014
Revises: 0013

DESTRUTIVA: as mensagens e conversas do bot são apagadas (o `downgrade` recria as tabelas
vazias, sem os dados). As comandas abertas pelo bot continuam: `comandas.origem = 'whatsapp'`,
`cliente_contato` e `aberta_por_id` nulo seguem valendo para o histórico.

A coluna `whatsapp_mensagens.comanda_id` referenciava `comandas`; nada referencia estas tabelas,
então a ordem do drop não importa.
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("ix_whatsapp_mensagens_fila", table_name="whatsapp_mensagens")
    op.drop_index("ix_whatsapp_mensagens_wa_id_recebida_em", table_name="whatsapp_mensagens")
    op.drop_index("ix_whatsapp_mensagens_status_recebida_em", table_name="whatsapp_mensagens")
    op.drop_index("ix_whatsapp_mensagens_wa_id", table_name="whatsapp_mensagens")
    op.drop_table("whatsapp_mensagens")
    op.drop_table("conversas_whatsapp")


def downgrade() -> None:
    op.create_table(
        "conversas_whatsapp",
        sa.Column("wa_id", sa.String(32), primary_key=True),
        sa.Column("nome_perfil", sa.String(120), nullable=True),
        sa.Column("estado", sa.String(24), nullable=False, server_default="livre"),
        sa.Column("rascunho", sa.JSON, nullable=True),
        sa.Column("expira_em", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "atualizado_em",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "estado IN ('livre','aguardando_confirmacao','humano')",
            name="ck_conversas_whatsapp_estado",
        ),
    )
    op.create_table(
        "whatsapp_mensagens",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("message_id", sa.String(128), nullable=False, unique=True),
        sa.Column("wa_id", sa.String(32), nullable=False),
        sa.Column("direcao", sa.String(10), nullable=False, server_default="entrada"),
        sa.Column("tipo", sa.String(20), nullable=False),
        sa.Column("texto", sa.Text, nullable=True),
        sa.Column("status", sa.String(12), nullable=False, server_default="recebida"),
        sa.Column("erro", sa.String(255), nullable=True),
        sa.Column("comanda_id", sa.Integer, sa.ForeignKey("comandas.id"), nullable=True),
        sa.Column("resposta_status", sa.String(12), nullable=False, server_default="nao_enviada"),
        sa.Column(
            "recebida_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("processada_em", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tentativas", sa.Integer, nullable=False, server_default="0"),
        sa.Column("reservada_em", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("direcao IN ('entrada','saida')", name="ck_whatsapp_mensagens_direcao"),
        sa.CheckConstraint(
            "status IN ('recebida','processando','processada','ignorada','falhou')",
            name="ck_whatsapp_mensagens_status",
        ),
        sa.CheckConstraint(
            "resposta_status IN ('enviada','falhou','nao_enviada')",
            name="ck_whatsapp_mensagens_resposta_status",
        ),
    )
    op.create_index("ix_whatsapp_mensagens_wa_id", "whatsapp_mensagens", ["wa_id"])
    op.create_index(
        "ix_whatsapp_mensagens_status_recebida_em",
        "whatsapp_mensagens",
        ["status", "recebida_em"],
    )
    op.create_index(
        "ix_whatsapp_mensagens_wa_id_recebida_em",
        "whatsapp_mensagens",
        ["wa_id", sa.text("recebida_em DESC")],
    )
    op.create_index(
        "ix_whatsapp_mensagens_fila",
        "whatsapp_mensagens",
        ["recebida_em"],
        postgresql_where=sa.text("status = 'recebida'"),
        sqlite_where=sa.text("status = 'recebida'"),
    )
