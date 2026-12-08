"""Logs, request_id, handler de 500, /health, /ready, /metrics e endurecimento da borda."""

import io
import json
import logging
import os
import re
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.bootstrap.container import get_db, get_login_throttle
from app.bootstrap.saude import head_do_codigo
from app.config import Settings, get_settings
from app.infrastructure.observabilidade.logging import FiltroRedacao, FormatadorJson
from app.infrastructure.redis.cliente import criar_cliente
from app.main import create_app
from tests.conftest import SENHA

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _settings(**extra: Any) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        database_url="sqlite+aiosqlite:///:memory:",
        secret_key=os.environ["SECRET_KEY"],
        environment="test",
        **extra,
    )


MontarApp = Callable[..., FastAPI]


@pytest.fixture
def montar(factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch) -> MontarApp:
    def _montar(**settings: Any) -> FastAPI:
        cfg = _settings(**settings)
        monkeypatch.setattr("app.main.get_settings", lambda: cfg)
        app = create_app()

        async def _db() -> AsyncIterator[AsyncSession]:
            async with factory() as s:
                yield s

        app.dependency_overrides[get_db] = _db
        app.dependency_overrides[get_settings] = lambda: cfg
        return app

    return _montar


def _cliente(app: Any, **transporte: Any) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False, **transporte),
        base_url="http://test",
    )


@pytest.fixture
def capturar_log() -> Any:
    saida = io.StringIO()
    handler = logging.StreamHandler(saida)
    handler.addFilter(FiltroRedacao())
    handler.setFormatter(FormatadorJson())
    logger = logging.getLogger("app")
    logger.addHandler(handler)
    nivel = logger.level
    logger.setLevel(logging.INFO)
    yield lambda: [json.loads(linha) for linha in saida.getvalue().splitlines() if linha]
    logger.removeHandler(handler)
    logger.setLevel(nivel)


# --- 500 e request_id ------------------------------------------------------------------------


async def test_excecao_nao_tratada_devolve_erro_interno_sem_stacktrace(
    montar: MontarApp, capturar_log: Any
) -> None:
    app = montar()

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("detalhe-interno-secreto")

    async with _cliente(app) as c:
        r = await c.get("/boom")
    assert r.status_code == 500
    corpo = r.json()
    assert corpo["code"] == "erro_interno" and corpo["request_id"] == r.headers["x-request-id"]
    assert "Traceback" not in r.text and "detalhe-interno" not in r.text
    erros = [x for x in capturar_log() if x["nivel"] == "ERROR" and "exc" in x]
    assert erros and erros[0]["request_id"] == corpo["request_id"]
    assert "RuntimeError" in erros[0]["exc"]  # o traceback está no log, com o mesmo request_id


async def test_request_id_do_cliente_e_aceito_so_se_valido(montar: MontarApp) -> None:
    async with _cliente(montar()) as c:
        ok = await c.get("/health", headers={"X-Request-ID": "meu-id-valido-123"})
        ruim = await c.get("/health", headers={"X-Request-ID": "x" * 500})
        invalido = await c.get("/health", headers={"X-Request-ID": "tem espaco e <tag>"})
        sem = await c.get("/health")
    assert ok.headers["x-request-id"] == "meu-id-valido-123"
    for r in (ruim, invalido, sem):
        assert UUID.match(r.headers["x-request-id"])


async def test_log_de_acesso_usa_template_e_nunca_a_query_string(
    montar: MontarApp, capturar_log: Any
) -> None:
    async with _cliente(montar()) as c:
        await c.get("/health?hub.mode=subscribe&hub.verify_token=SEGREDO-NA-URL&x=1")
        await c.get("/usuarios/12345")
    linhas = [x for x in capturar_log() if x.get("msg") == "requisição"]
    assert {x["rota"] for x in linhas} == {"/health", "/usuarios/{usuario_id}"}
    bruto = json.dumps(linhas)
    assert "SEGREDO-NA-URL" not in bruto and "12345" not in bruto
    for x in linhas:
        assert {"metodo", "status", "duracao_ms", "request_id"} <= set(x)


async def test_log_de_acesso_traz_o_usuario_autenticado(
    montar: MontarApp, criar_usuario: Any, capturar_log: Any
) -> None:
    from app.domain.usuarios.entities import Papel

    await criar_usuario("a@acai.com", Papel.ADMIN)
    async with _cliente(montar()) as c:
        r = await c.post("/auth/login", json={"email": "a@acai.com", "senha": SENHA})
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        await c.get("/auth/me", headers=h)
    me = [x for x in capturar_log() if x.get("rota") == "/auth/me"][0]
    assert me["usuario_id"] == 1
    assert r.json()["access_token"] not in json.dumps(capturar_log())


# --- saúde ----------------------------------------------------------------------------------


async def test_health_e_estatico(montar: MontarApp) -> None:
    async with _cliente(montar(git_sha="abc1234")) as c:
        r = await c.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok", "versao": "abc1234"}


async def _marcar_versao(factory: async_sessionmaker[AsyncSession], versao: str) -> None:
    async with factory() as s:
        await s.execute(
            text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32))")
        )
        await s.execute(text("DELETE FROM alembic_version"))
        await s.execute(text("INSERT INTO alembic_version VALUES (:v)"), {"v": versao})
        await s.commit()


async def test_ready_ok_quando_banco_e_migrations_estao_no_head(
    montar: MontarApp, factory: async_sessionmaker[AsyncSession]
) -> None:
    head = head_do_codigo()
    assert head is not None and head >= "0012"
    await _marcar_versao(factory, head)
    async with _cliente(montar()) as c:
        r = await c.get("/ready")
    assert r.status_code == 200 and r.json() == {"db": True, "redis": True, "migrations": True}


async def test_ready_503_com_migration_atrasada_sem_vazar_detalhe(
    montar: MontarApp, factory: async_sessionmaker[AsyncSession]
) -> None:
    await _marcar_versao(factory, "0001")
    async with _cliente(montar()) as c:
        r = await c.get("/ready")
    assert r.status_code == 503
    assert r.json() == {"db": True, "redis": True, "migrations": False}


async def test_ready_503_sem_banco_e_sem_vazar_erro_interno(montar: MontarApp) -> None:
    app = montar()

    class SessaoQuebrada:
        async def execute(self, *_: Any, **__: Any) -> None:
            raise ConnectionError("postgresql://user:senha@10.0.0.9/acai recusou")

        async def rollback(self) -> None:
            return None

    async def _db() -> AsyncIterator[Any]:
        yield SessaoQuebrada()

    app.dependency_overrides[get_db] = _db
    async with _cliente(app) as c:
        r = await c.get("/ready")
    assert r.status_code == 503 and r.json()["db"] is False
    assert "senha" not in r.text and "10.0.0.9" not in r.text


async def test_ready_503_com_redis_fora_do_ar(
    montar: MontarApp, factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    await _marcar_versao(factory, head_do_codigo() or "")
    morto = criar_cliente("redis://127.0.0.1:1/0")
    monkeypatch.setattr("app.bootstrap.saude.get_redis", lambda: morto)
    async with _cliente(montar()) as c:
        r = await c.get("/ready")
    await morto.aclose()
    assert r.status_code == 503 and r.json() == {"db": True, "redis": False, "migrations": True}


# --- métricas -------------------------------------------------------------------------------


async def test_metrics_exige_token_e_usa_rota_por_template(montar: MontarApp) -> None:
    app = montar(metrics_token="token-de-metricas")
    async with _cliente(app) as c:
        await c.get("/usuarios/987654")  # rota com id: o rótulo deve ser o template
        sem = await c.get("/metrics")
        errado = await c.get("/metrics", headers={"Authorization": "Bearer outro"})
        ok = await c.get("/metrics", headers={"Authorization": "Bearer token-de-metricas"})
    assert sem.status_code == 401 and errado.status_code == 401
    assert ok.status_code == 200
    corpo = ok.text
    assert 'rota="/usuarios/{usuario_id}"' in corpo and "987654" not in corpo
    for nome in (
        "http_requests_total",
        "http_request_duration_seconds",
        "sse_inscritos",
        "refresh_reuso_total",
        "login_falhas_total",
    ):
        assert nome in corpo


async def test_metrics_desligado_devolve_404(montar: MontarApp) -> None:
    async with _cliente(montar(metrics_ativo=False)) as c:
        assert (await c.get("/metrics")).status_code == 404


async def test_metricas_de_negocio_contam_login_falho_e_reuso(
    montar: MontarApp, criar_usuario: Any
) -> None:
    from app.domain.usuarios.entities import Papel
    from app.infrastructure.observabilidade import metricas

    get_login_throttle().zerar_tudo()
    await criar_usuario("m@acai.com", Papel.ADMIN)
    antes_login = metricas.LOGIN_FALHAS._value.get()  # type: ignore[attr-defined]
    antes_reuso = metricas.REFRESH_REUSO._value.get()  # type: ignore[attr-defined]
    async with _cliente(montar()) as c:
        await c.post("/auth/login", json={"email": "m@acai.com", "senha": "errada-errada"})
        par = (await c.post("/auth/login", json={"email": "m@acai.com", "senha": SENHA})).json()
        await c.post("/auth/refresh", json={"refresh_token": par["refresh_token"]})
        await c.post("/auth/refresh", json={"refresh_token": par["refresh_token"]})  # reuso
    assert metricas.LOGIN_FALHAS._value.get() == antes_login + 1  # type: ignore[attr-defined]
    assert metricas.REFRESH_REUSO._value.get() == antes_reuso + 1  # type: ignore[attr-defined]


# --- borda ----------------------------------------------------------------------------------


async def test_corpo_em_pedacos_acima_do_limite_da_413_em_qualquer_rota(
    montar: MontarApp,
) -> None:
    async def pedacos() -> AsyncIterator[bytes]:
        for _ in range(40):
            yield b"x" * 50_000  # 2 MB, sem Content-Length

    async with _cliente(montar(max_body_bytes=1_000_000)) as c:
        r = await c.post("/auth/login", content=pedacos())
        grande = await c.post("/auth/login", content=b"x" * 1_100_000)
        pequeno = await c.post("/auth/login", json={"email": "a@a.com", "senha": "x"})
    assert r.status_code == 413 and r.json()["code"] == "corpo_grande_demais"
    assert grande.status_code == 413
    assert pequeno.status_code != 413


async def test_host_nao_listado_e_recusado_e_o_interno_passa(montar: MontarApp) -> None:
    app = montar(allowed_hosts=["api.acai.com.br"])
    async with _cliente(app) as c:
        assert (await c.get("/health", headers={"Host": "api.acai.com.br"})).status_code == 200
        assert (await c.get("/health", headers={"Host": "evil.com"})).status_code == 400
        assert (await c.get("/health", headers={"Host": "127.0.0.1:8000"})).status_code == 200


async def test_cabecalhos_de_seguranca(montar: MontarApp) -> None:
    async with _cliente(montar()) as c:
        r = await c.post("/auth/login", json={"email": "a@a.com", "senha": "x"})
        h = await c.get("/health")
    assert r.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
    assert r.headers["cache-control"] == "no-store"
    assert "permissions-policy" in r.headers and r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "cache-control" not in h.headers  # só /auth/* é no-store


@pytest.mark.parametrize(
    ("origem", "xff", "esperado"),
    [
        ("10.0.0.1", "203.0.113.9", "203.0.113.9"),  # proxy listado: vale o IP do cliente
        ("198.51.100.7", "203.0.113.9", "198.51.100.7"),  # origem não listada: forjado, ignorado
    ],
)
async def test_x_forwarded_for_so_de_proxy_listado(
    montar: MontarApp, origem: str, xff: str, esperado: str
) -> None:
    app = montar(trusted_proxies=["10.0.0.1"])

    @app.get("/ip")
    async def ip(request: Request) -> dict[str, str]:
        return {"ip": request.client.host if request.client else ""}

    envolvido = ProxyHeadersMiddleware(
        app, trusted_hosts=_settings(trusted_proxies=["10.0.0.1"]).forwarded_allow_ips
    )
    async with _cliente(envolvido, client=(origem, 4000)) as c:
        r = await c.get("/ip", headers={"X-Forwarded-For": xff})
    assert r.json() == {"ip": esperado}
