from datetime import datetime
from decimal import Decimal
from typing import Annotated, Self

from pydantic import BaseModel, Field, StrictInt, StringConstraints, model_validator

from app.application.comandas.dto import DetalheComanda, ResultadoFechamento
from app.application.comandas.use_cases.itens import AdicionalPedido
from app.domain.comandas.entities import (
    AdicionalItem,
    Comanda,
    ItemComanda,
    OrigemComanda,
    StatusComanda,
)
from app.domain.comandas.regras import subtotal_item, total_efetivo
from app.interfaces.http.schemas.base import DinheiroOut, EntradaEstrita, QuantidadeOut
from app.interfaces.http.schemas.caixa import PagamentoIn, PagamentoOut

ClienteNome = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ClienteContato = Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)]
Observacao = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
QuantidadeItem = Annotated[StrictInt, Field(ge=1, le=99)]
# Peso da balança em kg: > 0, até 3 casas (gramas) e 99,999 kg (o domínio revalida).
PesoKg = Annotated[Decimal, Field(gt=0, le=Decimal("99.999"), max_digits=5, decimal_places=3)]


class ComandaIn(EntradaEstrita):
    cliente_nome: ClienteNome
    origem: OrigemComanda = OrigemComanda.BALCAO
    cliente_contato: ClienteContato | None = None
    observacao: Observacao | None = None


class AdicionalPedidoIn(EntradaEstrita):
    adicional_id: int
    quantidade: QuantidadeItem = 1

    def para_pedido(self) -> AdicionalPedido:
        return AdicionalPedido(self.adicional_id, self.quantidade)


class ItemIn(EntradaEstrita):
    produto_id: int
    tamanho_id: int
    quantidade: QuantidadeItem = 1
    adicionais: list[AdicionalPedidoIn] = Field(default_factory=list, max_length=20)
    observacao: Observacao | None = None
    peso_kg: PesoKg | None = Field(
        default=None,
        description="Peso da balança em kg. Obrigatório em produto vendido por peso "
        "(a quantidade fica 1) e proibido nos demais.",
    )


class ItemUpdateIn(EntradaEstrita):
    quantidade: QuantidadeItem | None = None
    observacao: Observacao | None = Field(default=None, description='"" limpa a observação')
    peso_kg: PesoKg | None = Field(default=None, description="Novo peso (só item por peso)")

    @model_validator(mode="after")
    def _ao_menos_um_campo(self) -> Self:
        if self.quantidade is None and self.observacao is None and self.peso_kg is None:
            raise ValueError("Informe ao menos um campo: quantidade, observacao ou peso_kg")
        return self


class CancelarIn(EntradaEstrita):
    motivo: Annotated[
        str | None, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
    ] = None


class FecharComandaIn(EntradaEstrita):
    pagamentos: list[PagamentoIn] = Field(default_factory=list, max_length=4)


class AdicionalItemOut(BaseModel):
    adicional_id: int
    nome: str
    quantidade: int
    preco_unitario: DinheiroOut

    @classmethod
    def de_entidade(cls, a: AdicionalItem) -> Self:
        return cls(
            adicional_id=a.adicional_id,
            nome=a.nome,
            quantidade=a.quantidade,
            preco_unitario=a.preco_unitario,
        )


class ItemComandaOut(BaseModel):
    id: int
    produto_id: int
    tamanho_id: int
    nome_produto: str
    nome_tamanho: str
    quantidade: int
    preco_unitario: DinheiroOut
    peso_kg: QuantidadeOut | None
    observacao: str | None
    adicionais: list[AdicionalItemOut]
    subtotal: DinheiroOut

    @classmethod
    def de_entidade(cls, i: ItemComanda) -> Self:
        return cls(
            id=i.id_persistido,
            produto_id=i.produto_id,
            tamanho_id=i.tamanho_id,
            nome_produto=i.nome_produto,
            nome_tamanho=i.nome_tamanho,
            quantidade=i.quantidade,
            preco_unitario=i.preco_unitario,
            peso_kg=i.peso_kg,
            observacao=i.observacao,
            adicionais=[AdicionalItemOut.de_entidade(a) for a in i.adicionais],
            subtotal=subtotal_item(i),
        )


class ComandaOut(BaseModel):
    id: int
    cliente_nome: str
    origem: OrigemComanda
    cliente_contato: str | None
    observacao: str | None
    status: StatusComanda
    aberta_por_id: int | None
    fechada_por_id: int | None
    aberta_em: datetime
    fechada_em: datetime | None
    total: DinheiroOut
    itens: list[ItemComandaOut]

    @classmethod
    def de_entidade(cls, c: Comanda) -> Self:
        return cls(
            id=c.id_persistido,
            cliente_nome=c.cliente_nome,
            origem=c.origem,
            cliente_contato=c.cliente_contato,
            observacao=c.observacao,
            status=c.status,
            aberta_por_id=c.aberta_por_id,
            fechada_por_id=c.fechada_por_id,
            aberta_em=c.aberta_em,
            fechada_em=c.fechada_em,
            total=total_efetivo(c),
            itens=[ItemComandaOut.de_entidade(i) for i in c.itens],
        )


class ConsumoInsumoOut(BaseModel):
    insumo_id: int
    quantidade: QuantidadeOut


class ComandaDetalheOut(ComandaOut):
    pagamentos: list[PagamentoOut]
    troco: DinheiroOut

    @classmethod
    def de_detalhe(cls, d: DetalheComanda) -> Self:
        base = ComandaOut.de_entidade(d.comanda)
        return cls(
            **base.model_dump(),
            pagamentos=[PagamentoOut.de_entidade(p) for p in d.pagamentos],
            troco=d.troco,
        )


class FechamentoOut(ComandaDetalheOut):
    consumo: list[ConsumoInsumoOut]
    itens_sem_ficha: list[int]  # itens sem ficha técnica: fecharam sem baixar estoque
    sessao_caixa_id: int | None

    @classmethod
    def de_resultado(cls, r: ResultadoFechamento) -> Self:
        base = ComandaDetalheOut.de_detalhe(DetalheComanda(r.comanda, r.pagamentos))
        return cls(
            **base.model_dump(),
            consumo=[
                ConsumoInsumoOut(insumo_id=i, quantidade=q) for i, q in sorted(r.consumo.items())
            ],
            itens_sem_ficha=r.itens_sem_ficha,
            sessao_caixa_id=r.sessao_id,
        )


class ComandaResumoOut(BaseModel):
    """Linha da listagem: sem os itens (use o detalhe para eles)."""

    id: int
    cliente_nome: str
    origem: OrigemComanda
    status: StatusComanda
    aberta_por_id: int | None
    aberta_em: datetime
    fechada_em: datetime | None
    quantidade_itens: int
    total: DinheiroOut

    @classmethod
    def de_entidade(cls, c: Comanda) -> Self:
        return cls(
            id=c.id_persistido,
            cliente_nome=c.cliente_nome,
            origem=c.origem,
            status=c.status,
            aberta_por_id=c.aberta_por_id,
            aberta_em=c.aberta_em,
            fechada_em=c.fechada_em,
            quantidade_itens=len(c.itens),
            total=total_efetivo(c),
        )


class PaginaComandasOut(BaseModel):
    itens: list[ComandaResumoOut]
    total: int
    limit: int
    offset: int
