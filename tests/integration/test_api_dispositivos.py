"""Pareamento do celular por QR code: código de uso único, token restrito e avisos (SQLite)."""

import asyncio
from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.dispositivos.notificar_push import (
    NotificadorComPush,
    ResultadoPush,
    mensagem_push,
)
from app.application.shared.avisos import EventoAtendente
from app.bootstrap.container import build_uow, build_uow_factory
from app.domain.comandas.entities import Comanda, OrigemComanda
from app.domain.dispositivos.entidades import AssinaturaPush, hash_segredo
from app.domain.usuarios.entities import Papel
from app.infrastructure.persistence.dispositivos.models import DispositivoModel
from app.infrastructure.persistence.usuarios.models import UsuarioModel
from tests.avisos_helpers import FakeNotificador
from tests.conftest import AuthHeaders

ASSINATURA = {
    "endpoint": "https://push.exemplo.com/abc",
    "keys": {"p256dh": "chave-p256dh", "auth": "chave-auth"},
}


async def _parear(
    client: AsyncClient, headers: dict[str, str], nome: str = "Celular da Ana"
) -> str:
    r = await client.post("/dispositivos/pareamento", headers=headers)
    assert r.status_code == 201, r.text
    r = await client.post(
        "/dispositivos/pareamento/confirmar", json={"codigo": r.json()["codigo"], "nome": nome}
    )
    assert r.status_code == 200, r.text
    return str(r.json()["token"])


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_fluxo_completo_de_pareamento(client: AsyncClient, auth_headers: AuthHeaders) -> None:
    h = await auth_headers("caixa@x.com", Papel.CAIXA)
    gerado = (await client.post("/dispositivos/pareamento", headers=h)).json()
    assert len(gerado["codigo"]) >= 20

    r = await client.post(
        "/dispositivos/pareamento/confirmar", json={"codigo": gerado["codigo"], "nome": "  Ana  "}
    )
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["dispositivo"]["nome"] == "Ana"
    assert corpo["token"] != gerado["codigo"]

    eu = await client.get("/dispositivos/eu", headers=_bearer(corpo["token"]))
    assert eu.status_code == 200 and eu.json()["id"] == corpo["dispositivo"]["id"]

    lista = (await client.get("/dispositivos", headers=h)).json()
    assert [d["nome"] for d in lista] == ["Ana"]
    assert "token" not in lista[0]


async def test_codigo_vale_uma_vez(client: AsyncClient, auth_headers: AuthHeaders) -> None:
    h = await auth_headers("caixa@x.com", Papel.CAIXA)
    codigo = (await client.post("/dispositivos/pareamento", headers=h)).json()["codigo"]
    primeira = await client.post("/dispositivos/pareamento/confirmar", json={"codigo": codigo})
    segunda = await client.post("/dispositivos/pareamento/confirmar", json={"codigo": codigo})
    assert primeira.status_code == 200
    assert segunda.status_code == 400
    assert segunda.json()["code"] == "codigo_pareamento_invalido"


async def test_codigo_expirado_ou_inventado_e_recusado(
    client: AsyncClient, auth_headers: AuthHeaders, factory: async_sessionmaker[AsyncSession]
) -> None:
    h = await auth_headers("caixa@x.com", Papel.CAIXA)
    codigo = (await client.post("/dispositivos/pareamento", headers=h)).json()["codigo"]
    async with factory() as s:
        await s.execute(
            update(DispositivoModel).values(
                codigo_expira_em=datetime.now(UTC) - timedelta(seconds=1)
            )
        )
        await s.commit()
    r = await client.post("/dispositivos/pareamento/confirmar", json={"codigo": codigo})
    assert r.status_code == 400
    r = await client.post("/dispositivos/pareamento/confirmar", json={"codigo": "x" * 43})
    assert r.status_code == 400


async def test_confirmar_nao_aceita_campos_extras_nem_codigo_curto(client: AsyncClient) -> None:
    r = await client.post("/dispositivos/pareamento/confirmar", json={"codigo": "curto"})
    assert r.status_code == 422
    r = await client.post(
        "/dispositivos/pareamento/confirmar", json={"codigo": "x" * 43, "usuario_id": 1}
    )
    assert r.status_code == 422


async def test_gerar_exige_login(client: AsyncClient) -> None:
    assert (await client.post("/dispositivos/pareamento")).status_code == 401
    assert (await client.get("/dispositivos")).status_code == 401


async def test_o_token_do_celular_nao_abre_o_resto_da_api(
    client: AsyncClient, auth_headers: AuthHeaders
) -> None:
    h = await auth_headers("caixa@x.com", Papel.CAIXA)
    celular = _bearer(await _parear(client, h))
    assert (await client.get("/comandas", headers=celular)).status_code == 401
    assert (await client.get("/eventos/pedidos", headers=celular)).status_code == 401
    assert (await client.post("/dispositivos/pareamento", headers=celular)).status_code == 401
    assert (await client.get("/dispositivos", headers=celular)).status_code == 401
    # e o JWT do operador não vale como token de celular
    assert (await client.get("/dispositivos/eu", headers=h)).status_code == 401
    assert (await client.get("/dispositivos/eu")).status_code == 401


async def test_revogar_derruba_o_celular(client: AsyncClient, auth_headers: AuthHeaders) -> None:
    h = await auth_headers("caixa@x.com", Papel.CAIXA)
    celular = _bearer(await _parear(client, h))
    disp_id = (await client.get("/dispositivos/eu", headers=celular)).json()["id"]

    assert (await client.delete(f"/dispositivos/{disp_id}", headers=h)).status_code == 204
    assert (await client.get("/dispositivos/eu", headers=celular)).status_code == 401
    assert (await client.get("/dispositivos", headers=h)).json() == []
    assert (await client.delete(f"/dispositivos/{disp_id}", headers=h)).status_code == 404


async def test_desativar_quem_gerou_o_qr_derruba_o_celular(
    client: AsyncClient, auth_headers: AuthHeaders, factory: async_sessionmaker[AsyncSession]
) -> None:
    h = await auth_headers("caixa@x.com", Papel.CAIXA)
    celular = _bearer(await _parear(client, h))
    async with factory() as s:
        await s.execute(update(UsuarioModel).values(ativo=False))
        await s.commit()
    assert (await client.get("/dispositivos/eu", headers=celular)).status_code == 401


async def test_comandas_abertas_do_celular(
    client: AsyncClient, auth_headers: AuthHeaders, factory: async_sessionmaker[AsyncSession]
) -> None:
    h = await auth_headers("caixa@x.com", Papel.CAIXA)
    celular = _bearer(await _parear(client, h))
    async with factory() as s:
        uow = build_uow(s)
        for nome, origem in (("Zap", OrigemComanda.WHATSAPP), ("Balcão", OrigemComanda.BALCAO)):
            await uow.comandas.adicionar(
                Comanda(cliente_nome=nome, aberta_em=datetime.now(UTC), origem=origem)
            )
        await s.commit()

    todas = (await client.get("/dispositivos/eu/comandas-abertas", headers=celular)).json()
    assert {c["cliente_nome"] for c in todas["itens"]} == {"Zap", "Balcão"}
    balcao = (
        await client.get("/dispositivos/eu/comandas-abertas?origem=balcao", headers=celular)
    ).json()
    assert [c["cliente_nome"] for c in balcao["itens"]] == ["Balcão"]


async def test_push_chave_e_assinatura(client: AsyncClient, auth_headers: AuthHeaders) -> None:
    h = await auth_headers("caixa@x.com", Papel.CAIXA)
    celular = _bearer(await _parear(client, h))

    # sem VAPID no ambiente de teste: o front cai no SSE
    chave = await client.get("/dispositivos/eu/push/chave", headers=celular)
    assert chave.json() == {"chave_publica": None}

    assert (
        await client.put("/dispositivos/eu/push", json=ASSINATURA, headers=celular)
    ).status_code == 204
    assert (await client.get("/dispositivos/eu", headers=celular)).json()["push_ativo"] is True
    assert (await client.delete("/dispositivos/eu/push", headers=celular)).status_code == 204
    assert (await client.get("/dispositivos/eu", headers=celular)).json()["push_ativo"] is False


async def test_push_exige_https_e_celular_pareado(
    client: AsyncClient, auth_headers: AuthHeaders
) -> None:
    h = await auth_headers("caixa@x.com", Papel.CAIXA)
    celular = _bearer(await _parear(client, h))
    http = {**ASSINATURA, "endpoint": "http://inseguro.exemplo.com/abc"}
    assert (
        await client.put("/dispositivos/eu/push", json=http, headers=celular)
    ).status_code == 422
    assert (await client.put("/dispositivos/eu/push", json=ASSINATURA)).status_code == 401


async def test_token_e_guardado_so_como_hash(
    client: AsyncClient, auth_headers: AuthHeaders, factory: async_sessionmaker[AsyncSession]
) -> None:
    h = await auth_headers("caixa@x.com", Papel.CAIXA)
    token = await _parear(client, h)
    async with factory() as s:
        m = (await s.execute(DispositivoModel.__table__.select())).one()
    assert token not in tuple(m)
    assert m.token_hash == hash_segredo(token)
    assert m.codigo_hash is None  # o código foi queimado


# --- Web Push --------------------------------------------------------------------------


class FakeEnviador:
    def __init__(self, resultado: ResultadoPush = "ok") -> None:
        self.resultado = resultado
        self.enviados: list[tuple[str, dict[str, str]]] = []

    async def enviar(self, assinatura: AssinaturaPush, mensagem: dict[str, str]) -> ResultadoPush:
        self.enviados.append((assinatura.endpoint, mensagem))
        return self.resultado


async def _com_push(
    client: AsyncClient, h: dict[str, str], endpoint: str = "https://push.exemplo.com/abc"
) -> None:
    celular = _bearer(await _parear(client, h))
    corpo = {**ASSINATURA, "endpoint": endpoint}
    assert (
        await client.put("/dispositivos/eu/push", json=corpo, headers=celular)
    ).status_code == 204


async def _aguardar(notificador: NotificadorComPush) -> None:
    await asyncio.gather(*NotificadorComPush._tarefas)


async def test_pedido_dispara_sse_e_push(
    client: AsyncClient, auth_headers: AuthHeaders, factory: async_sessionmaker[AsyncSession]
) -> None:
    h = await auth_headers("caixa@x.com", Papel.CAIXA)
    await _com_push(client, h)
    interno, enviador = FakeNotificador(), FakeEnviador()
    notificador = NotificadorComPush(interno, build_uow_factory(factory), enviador)

    await notificador.publicar(
        EventoAtendente(
            "novo_aviso",
            {"titulo": "Novo aviso", "corpo": "Ana · 2 item(ns)"},
        )
    )
    await _aguardar(notificador)

    assert interno.tipos == ["novo_aviso"]
    assert len(enviador.enviados) == 1
    endpoint, msg = enviador.enviados[0]
    assert endpoint == "https://push.exemplo.com/abc"
    assert msg["titulo"] == "Novo aviso"
    assert "Ana" in msg["corpo"] and msg["tipo"] == "novo_aviso"


async def test_assinatura_expirada_e_removida(
    client: AsyncClient, auth_headers: AuthHeaders, factory: async_sessionmaker[AsyncSession]
) -> None:
    h = await auth_headers("caixa@x.com", Papel.CAIXA)
    await _com_push(client, h)
    notificador = NotificadorComPush(
        FakeNotificador(), build_uow_factory(factory), FakeEnviador("expirada")
    )
    await notificador.publicar(EventoAtendente("aviso", {}))
    await _aguardar(notificador)
    async with factory() as s:
        assert await build_uow(s).dispositivos.listar_pushes() == []


async def test_falha_no_push_nao_derruba_o_aviso(factory: async_sessionmaker[AsyncSession]) -> None:
    class Quebrado:
        async def enviar(self, assinatura: AssinaturaPush, mensagem: dict[str, str]) -> str:
            raise RuntimeError("serviço fora do ar")

    interno = FakeNotificador()
    notificador = NotificadorComPush(interno, build_uow_factory(factory), Quebrado())  # type: ignore[arg-type]
    await notificador.publicar(EventoAtendente("aviso", {}))
    await _aguardar(notificador)
    assert interno.tipos == ["aviso"]


async def test_sem_vapid_so_o_sse(factory: async_sessionmaker[AsyncSession]) -> None:
    interno = FakeNotificador()
    await NotificadorComPush(interno, build_uow_factory(factory), None).publicar(
        EventoAtendente("aviso", {})
    )
    assert interno.tipos == ["aviso"]


def test_mensagem_de_push_usa_so_titulo_e_corpo_e_tem_padrao() -> None:
    evento = EventoAtendente("x", {"titulo": "T", "corpo": "C", "telefone": "5511987651234"})
    assert mensagem_push(evento) == {"titulo": "T", "corpo": "C"}
    assert mensagem_push(EventoAtendente("x", {"telefone": "5511987651234"})) == {
        "titulo": "Aviso",
        "corpo": "",
    }
