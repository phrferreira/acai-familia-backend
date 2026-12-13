"""Venda por peso pela API: produto sem preço pronto; o atendente digita o valor da balança."""

import pytest
from httpx import AsyncClient

from app.domain.usuarios.entities import Papel
from tests.comandas_helpers import abrir_caixa_api, fechar_comanda_api
from tests.conftest import AuthHeaders


@pytest.fixture
async def gerente(auth_headers: AuthHeaders) -> dict[str, str]:
    return await auth_headers("gerente@acai.com", Papel.GERENTE)


async def _cardapio(client: AsyncClient, h: dict[str, str]) -> dict[str, int]:
    """Produto por peso (vínculo com tamanho a R$ 0,00, ficha de 1 kg de polpa por venda) e um
    unitário (Guaraçaí a R$ 6,00)."""
    cat = (await client.post("/categorias", json={"nome": "Açaí"}, headers=h)).json()["id"]
    tam = (await client.post("/tamanhos", json={"nome": "Balança"}, headers=h)).json()["id"]
    r = await client.post(
        "/produtos",
        json={"nome": "Açaí no peso", "categoria_id": cat, "vendido_por_peso": True},
        headers=h,
    )
    assert r.status_code == 201, r.text
    assert r.json()["vendido_por_peso"] is True
    produto = r.json()["id"]
    r = await client.put(f"/produtos/{produto}/tamanhos/{tam}", json={"preco": "0.00"}, headers=h)
    assert r.status_code == 200, r.text
    unit = (
        await client.post("/produtos", json={"nome": "Guaraçaí", "categoria_id": cat}, headers=h)
    ).json()
    assert unit["vendido_por_peso"] is False
    await client.put(f"/produtos/{unit['id']}/tamanhos/{tam}", json={"preco": "6.00"}, headers=h)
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
        f"/produtos/{produto}/tamanhos/{tam}/ficha-tecnica",
        json={"itens": [{"insumo_id": polpa, "quantidade": "0.500"}]},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return {"produto": produto, "tam": tam, "unitario": unit["id"], "polpa": polpa}


async def _comanda(client: AsyncClient, h: dict[str, str]) -> int:
    r = await client.post("/comandas", json={"cliente_nome": "Ana"}, headers=h)
    return int(r.json()["id"])


async def _lancar(
    client: AsyncClient, h: dict[str, str], cid: int, produto: int, tam: int, **extra: object
):  # type: ignore[no-untyped-def]
    return await client.post(
        f"/comandas/{cid}/itens",
        json={"produto_id": produto, "tamanho_id": tam, **extra},
        headers=h,
    )


async def test_lanca_item_com_o_valor_digitado(
    client: AsyncClient, gerente: dict[str, str]
) -> None:
    c = await _cardapio(client, gerente)
    cid = await _comanda(client, gerente)
    r = await _lancar(client, gerente, cid, c["produto"], c["tam"], valor="19.67")
    assert r.status_code == 201, r.text
    item = r.json()["itens"][0]
    assert item["quantidade"] == 1 and item["preco_unitario"] == "19.67"
    assert item["subtotal"] == "19.67" and r.json()["total"] == "19.67"


async def test_adicional_nao_soma_no_valor_da_balanca(
    client: AsyncClient, gerente: dict[str, str]
) -> None:
    c = await _cardapio(client, gerente)
    ad = (
        await client.post("/adicionais", json={"nome": "Granola", "preco": "2.50"}, headers=gerente)
    ).json()["id"]
    cid = await _comanda(client, gerente)
    r = await _lancar(
        client,
        gerente,
        cid,
        c["produto"],
        c["tam"],
        valor="20.00",
        adicionais=[{"adicional_id": ad, "quantidade": 2}],
    )
    assert r.status_code == 201, r.text
    assert r.json()["total"] == "20.00"  # o adicional já está no valor da balança
    assert r.json()["itens"][0]["adicionais"][0]["preco_unitario"] == "0.00"


async def test_item_unitario_usa_o_preco_do_cardapio(
    client: AsyncClient, gerente: dict[str, str]
) -> None:
    c = await _cardapio(client, gerente)
    cid = await _comanda(client, gerente)
    r = await _lancar(client, gerente, cid, c["unitario"], c["tam"], quantidade=2)
    assert r.status_code == 201, r.text
    assert r.json()["total"] == "12.00"


@pytest.mark.parametrize(
    ("corpo", "motivo"),
    [
        ({}, "valor_obrigatorio"),
        ({"valor": "19.67", "quantidade": 2}, "quantidade_invalida_para_peso"),
    ],
)
async def test_produto_por_peso_exige_valor_e_quantidade_1(
    client: AsyncClient, gerente: dict[str, str], corpo: dict[str, object], motivo: str
) -> None:
    c = await _cardapio(client, gerente)
    cid = await _comanda(client, gerente)
    r = await _lancar(client, gerente, cid, c["produto"], c["tam"], **corpo)
    assert r.status_code == 422, r.text
    assert motivo in r.text


async def test_produto_unitario_recusa_valor(client: AsyncClient, gerente: dict[str, str]) -> None:
    c = await _cardapio(client, gerente)
    cid = await _comanda(client, gerente)
    r = await _lancar(client, gerente, cid, c["unitario"], c["tam"], valor="6.00")
    assert r.status_code == 422, r.text
    assert "produto_nao_vendido_por_peso" in r.text


@pytest.mark.parametrize("valor", ["0", "-1", "0.001", "10000", "abc"])
async def test_valor_invalido_e_recusado(
    client: AsyncClient, gerente: dict[str, str], valor: str
) -> None:
    c = await _cardapio(client, gerente)
    cid = await _comanda(client, gerente)
    r = await _lancar(client, gerente, cid, c["produto"], c["tam"], valor=valor)
    assert r.status_code == 422, r.text


async def test_corrige_o_valor_do_item(client: AsyncClient, gerente: dict[str, str]) -> None:
    c = await _cardapio(client, gerente)
    cid = await _comanda(client, gerente)
    r = await _lancar(client, gerente, cid, c["produto"], c["tam"], valor="19.67")
    item_id = r.json()["itens"][0]["id"]
    r = await client.patch(
        f"/comandas/{cid}/itens/{item_id}", json={"valor": "22.50"}, headers=gerente
    )
    assert r.status_code == 200, r.text
    assert r.json()["itens"][0]["preco_unitario"] == "22.50" and r.json()["total"] == "22.50"
    r = await client.patch(
        f"/comandas/{cid}/itens/{item_id}", json={"quantidade": 2}, headers=gerente
    )
    assert r.status_code == 422, r.text
    r = await client.patch(
        f"/comandas/{cid}/itens/{item_id}", json={"observacao": "sem granola"}, headers=gerente
    )
    assert r.status_code == 200 and r.json()["itens"][0]["preco_unitario"] == "22.50"


async def test_valor_so_em_item_por_peso_na_atualizacao(
    client: AsyncClient, gerente: dict[str, str]
) -> None:
    c = await _cardapio(client, gerente)
    cid = await _comanda(client, gerente)
    r = await _lancar(client, gerente, cid, c["unitario"], c["tam"])
    item_id = r.json()["itens"][0]["id"]
    r = await client.patch(
        f"/comandas/{cid}/itens/{item_id}", json={"valor": "9.00"}, headers=gerente
    )
    assert r.status_code == 422, r.text
    assert "item_nao_vendido_por_peso" in r.text


async def test_fechar_baixa_a_ficha_do_produto(
    client: AsyncClient, gerente: dict[str, str]
) -> None:
    c = await _cardapio(client, gerente)
    await abrir_caixa_api(client, gerente)
    cid = await _comanda(client, gerente)
    await _lancar(client, gerente, cid, c["produto"], c["tam"], valor="19.67")
    r = await fechar_comanda_api(client, gerente, cid)
    assert r.status_code == 200, r.text
    assert r.json()["total"] == "19.67"
    insumo = (await client.get(f"/estoque/insumos/{c['polpa']}", headers=gerente)).json()
    assert insumo["estoque_atual"] == "9.500"


async def test_alterar_produto_para_por_peso(client: AsyncClient, gerente: dict[str, str]) -> None:
    c = await _cardapio(client, gerente)
    r = await client.patch(
        f"/produtos/{c['unitario']}", json={"vendido_por_peso": True}, headers=gerente
    )
    assert r.status_code == 200 and r.json()["vendido_por_peso"] is True
    r = await client.patch(f"/produtos/{c['unitario']}", json={}, headers=gerente)
    assert r.status_code == 422


async def test_dashboard_usa_o_valor_digitado(client: AsyncClient, gerente: dict[str, str]) -> None:
    c = await _cardapio(client, gerente)
    await abrir_caixa_api(client, gerente)
    cid = await _comanda(client, gerente)
    await _lancar(client, gerente, cid, c["produto"], c["tam"], valor="18.00")
    assert (await fechar_comanda_api(client, gerente, cid)).status_code == 200
    r = await client.get("/dashboard/vendas/mais-vendidos", headers=gerente)
    assert r.status_code == 200, r.text
    assert r.json()["itens"][0]["receita"] == "18.00"
