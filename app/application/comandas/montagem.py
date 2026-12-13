"""Montagem de um item de comanda a partir do cardápio, usada pelo balcão
(`AdicionarItem`): validação e preço congelados num único lugar."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from app.application.cardapio.ports import CardapioRepository
from app.domain.comandas.entities import AdicionalItem, ItemComanda
from app.domain.comandas.regras import validar_valor_informado
from app.domain.exceptions import (
    AdicionalNaoEncontrado,
    ItemComandaInvalido,
    ProdutoNaoEncontrado,
    TamanhoNaoEncontrado,
)


@dataclass(frozen=True)
class AdicionalPedido:
    adicional_id: int
    quantidade: int = 1


async def montar_item(
    cardapio: CardapioRepository,
    produto_id: int,
    tamanho_id: int,
    quantidade: int,
    adicionais: Sequence[AdicionalPedido],
    observacao: str | None,
    valor: Decimal | None = None,
) -> ItemComanda:
    """Valida produto, tamanho e adicionais (existentes e ativos) e congela preço e nomes."""
    produto = await cardapio.obter_produto(produto_id)
    if produto is None:
        raise ProdutoNaoEncontrado
    tamanho = await cardapio.obter_tamanho(tamanho_id)
    if tamanho is None:
        raise TamanhoNaoEncontrado
    if not produto.ativo:
        raise ItemComandaInvalido("produto_inativo")
    if not tamanho.ativo:
        raise ItemComandaInvalido("tamanho_inativo")
    preco = await cardapio.obter_preco(produto_id, tamanho_id)
    if preco is None:
        raise ItemComandaInvalido("produto_sem_preco")
    if produto.vendido_por_peso:
        # O preço vem da balança: o atendente digita o valor, o cardápio não tem preço pronto.
        if valor is None:
            raise ItemComandaInvalido("valor_obrigatorio")
        validar_valor_informado(valor)
        if quantidade != 1:
            raise ItemComandaInvalido("quantidade_invalida_para_peso")
        preco_unitario = valor
    elif valor is not None:
        raise ItemComandaInvalido("produto_nao_vendido_por_peso")
    else:
        preco_unitario = preco.preco

    congelados: list[AdicionalItem] = []
    for pedido in adicionais:
        adicional = await cardapio.obter_adicional(pedido.adicional_id)
        if adicional is None:
            raise AdicionalNaoEncontrado
        if not adicional.ativo:
            raise ItemComandaInvalido("adicional_inativo")
        # Em produto por peso o adicional já está no valor da balança: não soma preço.
        preco_adicional = Decimal("0.00") if produto.vendido_por_peso else adicional.preco
        congelados.append(
            AdicionalItem(
                adicional.id_persistido, adicional.nome, preco_adicional, pedido.quantidade
            )
        )
    return ItemComanda(
        produto_id=produto_id,
        tamanho_id=tamanho_id,
        nome_produto=produto.nome,
        nome_tamanho=tamanho.nome,
        preco_unitario=preco_unitario,
        quantidade=quantidade,
        observacao=observacao,
        adicionais=congelados,
    )
