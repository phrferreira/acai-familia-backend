"""Regras puras de venda por peso: valor do peso, validação e consumo de estoque."""

from decimal import Decimal

import pytest

from app.domain.comandas.entities import AdicionalItem, ItemComanda
from app.domain.comandas.regras import (
    consumo_da_comanda,
    subtotal_item,
    total_comanda,
    validar_peso_kg,
    valor_do_peso,
)
from app.domain.estoque.entities import ItemFichaTecnica
from app.domain.exceptions import ValorInvalido

D = Decimal


def _item_peso(
    preco_kg: str, peso: str, *, adicionais: list[AdicionalItem] | None = None
) -> ItemComanda:
    return ItemComanda(
        produto_id=1,
        tamanho_id=1,
        nome_produto="Açaí no peso",
        nome_tamanho="Kg",
        preco_unitario=D(preco_kg),
        peso_kg=D(peso),
        adicionais=adicionais or [],
        id=1,
    )


@pytest.mark.parametrize(
    ("preco_kg", "peso", "esperado"),
    [
        ("45.00", "0.437", "19.67"),  # 19,665 arredonda para cima
        ("45.00", "1.000", "45.00"),
        ("39.90", "0.250", "9.98"),  # 9,975 -> 9,98
        ("39.90", "0.001", "0.04"),  # 0,0399
        ("0.00", "2.500", "0.00"),
    ],
)
def test_valor_do_peso_arredonda_para_cima_em_centavos(
    preco_kg: str, peso: str, esperado: str
) -> None:
    assert valor_do_peso(D(preco_kg), D(peso)) == D(esperado)


def test_subtotal_item_por_peso_soma_adicionais() -> None:
    item = _item_peso("45.00", "0.437", adicionais=[AdicionalItem(1, "Granola", D("2.50"), 2)])
    assert subtotal_item(item) == D("19.67") + D("5.00")
    assert total_comanda([item]) == D("24.67")


@pytest.mark.parametrize("peso", ["0.001", "0.437", "1.000", "99.999"])
def test_peso_valido(peso: str) -> None:
    assert validar_peso_kg(D(peso)) == D(peso)


@pytest.mark.parametrize("peso", ["0", "-0.1", "0.0001", "100.000", "NaN", "Infinity"])
def test_peso_invalido(peso: str) -> None:
    with pytest.raises(ValorInvalido):
        validar_peso_kg(D(peso))


def test_peso_nao_aceita_float() -> None:
    with pytest.raises(ValorInvalido):
        validar_peso_kg(0.5)  # type: ignore[arg-type]


def test_consumo_de_item_por_peso_e_ficha_por_kg_vezes_o_peso() -> None:
    item = _item_peso("45.00", "0.437", adicionais=[AdicionalItem(7, "Granola", D("2.50"), 2)])
    fichas_produto = {(1, 1): [ItemFichaTecnica(10, D("1.000")), ItemFichaTecnica(11, D("1"))]}
    fichas_adicional = {7: [ItemFichaTecnica(12, D("0.020"))]}
    consumo = consumo_da_comanda([item], fichas_produto, fichas_adicional)
    assert consumo == {10: D("0.437"), 11: D("0.437"), 12: D("0.040")}


def test_consumo_arredonda_para_3_casas_e_descarta_zero() -> None:
    item = _item_peso("45.00", "0.333")
    fichas = {(1, 1): [ItemFichaTecnica(10, D("0.500")), ItemFichaTecnica(11, D("0.001"))]}
    consumo = consumo_da_comanda([item], fichas, {})
    assert consumo == {10: D("0.167")}  # 0,1665 -> 0,167; 0,000333 -> 0 (descartado)
