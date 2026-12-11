"""Venda por peso pela API: cardápio (preço por kg), lançamento com o peso da balança,
subtotal, baixa de estoque proporcional ao peso e validações."""

import pytest
from httpx import AsyncClient

from app.domain.usuarios.entities import Papel
from tests.comandas_helpers import abrir_caixa_api, fechar_comanda_api
from tests.conftest import AuthHeaders


@pytest.fixture
async def gerente(auth_headers: AuthHeaders) -> dict[str, str]:
    return await auth_headers("gerente@acai.com", Papel.GERENTE)


async def _cardapio_por_peso(client: AsyncClient, h: dict[str, str]) -> dict[str, int]:
    """Produto por peso a R$ 45,00/kg (ficha: 1 kg de polpa por kg) e um unitário (Guaraçaí)."""
    cat = (await client.post("/categorias", json={"nome": "Açaí"}, headers=h)).json()["id"]
    kg = (await client.post("/tamanhos", json={"nome": "Kg"}, headers=h)).json()["id"]
    r = await client.post(
        "/produtos",
        json={"nome": "Açaí no peso", "categoria_id": cat, "vendido_por_peso": True},
        headers=h,
    )
    assert r.status_code == 201, r.text
    assert r.json()["vendido_por_peso"] is True
    produto = r.json()["id"]
    r = await client.put(f"/produtos/{produto}/tamanhos/{kg}", json={"preco": "45.00"}, headers=h)
    assert r.status_code == 200, r.text
    unit = (
        await client.post("/produtos", json={"nome": "Guaraçaí", "categoria_id": cat}, headers=h)
    ).json()
    assert unit["vendido_por_peso"] is False
    await client.put(f"/produtos/{unit['id']}/tamanhos/{kg}", json={"preco": "6.00"}, headers=h)
    polpa = (
        await client.post(
            "/estoque/insumos",
            json={"nome": "Polpa", "unidade": "kg", "estoque_minimo": "0"},
            headers=h,
        )
    ).json()["id"]
    r = await client.post(
        f"/estoque/insumos/{polpa}/movimentacoes",
        json={"tipo": "entrada", "quantidade": "10.000"},
        headers=h,
    )
    assert r.status_code == 201, r.text
    r = await client.put(
        f"/produtos/{produto}/tamanhos/{kg}/ficha-tecnica",
        json={"itens": [{"insumo_id": polpa, "quantidade": "1.000"}]},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return {"produto": produto, "kg": kg, "unitario": unit["id"], "polpa": polpa}


async def _comanda(client: AsyncClient, h: dict[str, str]) -> int:
    r = await client.post("/comandas", json={"cliente_nome": "Ana"}, headers=h)
    return int(r.json()["id"])


async def test_lanca_item_por_peso_e_calcula_subtotal(
    client: AsyncClient, gerente: dict[str, str]
) -> None:
    c = await _cardapio_por_peso(client, gerente)
    cid = await _comanda(client, gerente)
    r = await client.post(
        f"/comandas/{cid}/itens",
        json={"produto_id": c["produto"], "tamanho_id": c["kg"], "peso_kg": "0.437"},
        headers=gerente,
    )
    assert r.status_code == 201, r.text
    item = r.json()["itens"][0]
    assert item["peso_kg"] == "0.437" and item["quantidade"] == 1
    assert item["preco_unitario"] == "45.00"  # preço do kg congelado
    assert item["subtotal"] == "19.67" and r.json()["total"] == "19.67"


async def test_item_unitario_tem_peso_nulo(client: AsyncClient, gerente: dict[str, str]) -> None:
    c = await _cardapio_por_peso(client, gerente)
    cid = await _comanda(client, gerente)
    r = await client.post(
        f"/comandas/{cid}/itens",
        json={"produto_id": c["unitario"], "tamanho_id": c["kg"], "quantidade": 2},
        headers=gerente,
    )
    assert r.status_code == 201, r.text
    assert r.json()["itens"][0]["peso_kg"] is None and r.json()["total"] == "12.00"


@pytest.mark.parametrize(
    ("corpo", "motivo"),
    [
        ({}, "peso_obrigatorio"),
        ({"peso_kg": "0.437", "quantidade": 2}, "quantidade_invalida_para_peso"),
    ],
)
async def test_produto_por_peso_exige_peso_e_quantidade_1(
    client: AsyncClient, gerente: dict[str, str], corpo: dict[str, object], motivo: str
) -> None:
    c = await _cardapio_por_peso(client, gerente)
    cid = await _comanda(client, gerente)
    r = await client.post(
        f"/comandas/{cid}/itens",
        json={"produto_id": c["produto"], "tamanho_id": c["kg"], **corpo},
        headers=gerente,
    )
    assert r.status_code == 422, r.text
    assert motivo in r.text


async def test_produto_unitario_recusa_peso(client: AsyncClient, gerente: dict[str, str]) -> None:
    c = await _cardapio_por_peso(client, gerente)
    cid = await _comanda(client, gerente)
    r = await client.post(
        f"/comandas/{cid}/itens",
        json={"produto_id": c["unitario"], "tamanho_id": c["kg"], "peso_kg": "0.300"},
        headers=gerente,
    )
    assert r.status_code == 422, r.text
    assert "produto_nao_vendido_por_peso" in r.text


@pytest.mark.parametrize("peso", ["0", "-1", "0.0001", "100", "abc"])
async def test_peso_invalido_e_recusado(
    client: AsyncClient, gerente: dict[str, str], peso: str
) -> None:
    c = await _cardapio_por_peso(client, gerente)
    cid = await _comanda(client, gerente)
    r = await client.post(
        f"/comandas/{cid}/itens",
        json={"produto_id": c["produto"], "tamanho_id": c["kg"], "peso_kg": peso},
        headers=gerente,
    )
    assert r.status_code == 422, r.text


async def test_atualiza_o_peso_do_item(client: AsyncClient, gerente: dict[str, str]) -> None:
    c = await _cardapio_por_peso(client, gerente)
    cid = await _comanda(client, gerente)
    r = await client.post(
        f"/comandas/{cid}/itens",
        json={"produto_id": c["produto"], "tamanho_id": c["kg"], "peso_kg": "0.437"},
        headers=gerente,
    )
    item_id = r.json()["itens"][0]["id"]
    r = await client.patch(
        f"/comandas/{cid}/itens/{item_id}", json={"peso_kg": "0.500"}, headers=gerente
    )
    assert r.status_code == 200, r.text
    assert r.json()["itens"][0]["peso_kg"] == "0.500" and r.json()["total"] == "22.50"
    # quantidade > 1 não vale em item por peso
    r = await client.patch(
        f"/comandas/{cid}/itens/{item_id}", json={"quantidade": 2}, headers=gerente
    )
    assert r.status_code == 422, r.text
    # observação não mexe no peso
    r = await client.patch(
        f"/comandas/{cid}/itens/{item_id}", json={"observacao": "sem granola"}, headers=gerente
    )
    assert r.status_code == 200 and r.json()["itens"][0]["peso_kg"] == "0.500"


async def test_peso_so_em_item_por_peso_na_atualizacao(
    client: AsyncClient, gerente: dict[str, str]
) -> None:
    c = await _cardapio_por_peso(client, gerente)
    cid = await _comanda(client, gerente)
    r = await client.post(
        f"/comandas/{cid}/itens",
        json={"produto_id": c["unitario"], "tamanho_id": c["kg"]},
        headers=gerente,
    )
    item_id = r.json()["itens"][0]["id"]
    r = await client.patch(
        f"/comandas/{cid}/itens/{item_id}", json={"peso_kg": "1.000"}, headers=gerente
    )
    assert r.status_code == 422, r.text
    assert "item_nao_vendido_por_peso" in r.text


async def test_fechar_baixa_estoque_proporcional_ao_peso(
    client: AsyncClient, gerente: dict[str, str]
) -> None:
    c = await _cardapio_por_peso(client, gerente)
    await abrir_caixa_api(client, gerente)
    cid = await _comanda(client, gerente)
    await client.post(
        f"/comandas/{cid}/itens",
        json={"produto_id": c["produto"], "tamanho_id": c["kg"], "peso_kg": "0.437"},
        headers=gerente,
    )
    r = await fechar_comanda_api(client, gerente, cid)
    assert r.status_code == 200, r.text
    assert r.json()["total"] == "19.67"
    assert r.json()["itens_sem_ficha"] == []
    insumo = (await client.get(f"/estoque/insumos/{c['polpa']}", headers=gerente)).json()
    assert insumo["estoque_atual"] == "9.563"  # 10,000 − 0,437


async def test_estoque_insuficiente_considera_o_peso(
    client: AsyncClient, gerente: dict[str, str]
) -> None:
    c = await _cardapio_por_peso(client, gerente)
    await abrir_caixa_api(client, gerente)
    cid = await _comanda(client, gerente)
    await client.post(
        f"/comandas/{cid}/itens",
        json={"produto_id": c["produto"], "tamanho_id": c["kg"], "peso_kg": "10.500"},
        headers=gerente,
    )
    r = await fechar_comanda_api(client, gerente, cid)
    assert r.status_code == 409, r.text
    assert "estoque_insuficiente" in r.text


async def test_alterar_produto_para_por_peso(client: AsyncClient, gerente: dict[str, str]) -> None:
    c = await _cardapio_por_peso(client, gerente)
    r = await client.patch(
        f"/produtos/{c['unitario']}", json={"vendido_por_peso": True}, headers=gerente
    )
    assert r.status_code == 200 and r.json()["vendido_por_peso"] is True
    r = await client.patch(f"/produtos/{c['unitario']}", json={}, headers=gerente)
    assert r.status_code == 422


async def test_dashboard_soma_a_receita_do_item_por_peso(
    client: AsyncClient, gerente: dict[str, str]
) -> None:
    # Peso fora da fronteira de arredondamento: o SQLite dos testes soma em ponto flutuante
    # (no PostgreSQL, `numeric`, o centavo é exato).
    c = await _cardapio_por_peso(client, gerente)
    await abrir_caixa_api(client, gerente)
    cid = await _comanda(client, gerente)
    await client.post(
        f"/comandas/{cid}/itens",
        json={"produto_id": c["produto"], "tamanho_id": c["kg"], "peso_kg": "0.400"},
        headers=gerente,
    )
    assert (await fechar_comanda_api(client, gerente, cid)).status_code == 200
    r = await client.get("/dashboard/vendas/mais-vendidos", headers=gerente)
    assert r.status_code == 200, r.text
    assert r.json()["itens"][0]["receita"] == "18.00"
    assert r.json()["itens"][0]["quantidade"] == 1
