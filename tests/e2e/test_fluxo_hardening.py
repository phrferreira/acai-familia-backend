"""Fluxo ponta a ponta de sessão e borda (SQLite, nenhuma rede):

login -> refresh em rotação -> reuso detectado -> relogin -> alterar senha invalida o refresh
antigo -> /ready e /metrics.

Redis e PostgreSQL reais são cobertos em `test_redis.py` e `test_postgres_*.py` (marcadores
`redis` e `postgres`, que rodam no CI com os serviços).
"""

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bootstrap.saude import head_do_codigo
from app.domain.usuarios.entities import Papel
from tests.conftest import SENHA, CriarUsuarioFn

NOVA_SENHA = "outra-senha-forte-9"


async def test_fluxo_de_hardening(
    client: AsyncClient,
    factory: async_sessionmaker[AsyncSession],
    criar_usuario: CriarUsuarioFn,
) -> None:
    c = client
    await criar_usuario("admin@acai.com", Papel.ADMIN)

    # --- sessões: rotação, reuso, relogin, troca de senha -------------------------------------
    login = (await c.post("/auth/login", json={"email": "admin@acai.com", "senha": SENHA})).json()
    h1 = (await c.post("/auth/refresh", json={"refresh_token": login["refresh_token"]})).json()
    reuso = await c.post("/auth/refresh", json={"refresh_token": login["refresh_token"]})
    assert reuso.status_code == 401 and reuso.json()["code"] == "token_invalido"
    derrubado = await c.post("/auth/refresh", json={"refresh_token": h1["refresh_token"]})
    assert derrubado.status_code == 401  # o reuso derrubou a família inteira

    de_novo = (await c.post("/auth/login", json={"email": "admin@acai.com", "senha": SENHA})).json()
    headers = {"Authorization": f"Bearer {de_novo['access_token']}"}
    troca = await c.post(
        "/auth/alterar-senha",
        json={"senha_atual": SENHA, "nova_senha": NOVA_SENHA},
        headers=headers,
    )
    assert troca.status_code == 200
    antigo = await c.post("/auth/refresh", json={"refresh_token": de_novo["refresh_token"]})
    assert antigo.status_code == 401
    atual = await c.post("/auth/refresh", json={"refresh_token": troca.json()["refresh_token"]})
    assert atual.status_code == 200  # a sessão atual seguiu com o par novo

    # --- /ready e /metrics coerentes ---------------------------------------------------------
    async with factory() as s:
        await s.execute(
            text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32))")
        )
        await s.execute(text("INSERT INTO alembic_version VALUES (:v)"), {"v": head_do_codigo()})
        await s.commit()
    pronto = await c.get("/ready")
    assert pronto.status_code == 200 and pronto.json() == {
        "db": True,
        "redis": True,
        "migrations": True,
    }
    metricas = (await c.get("/metrics")).text
    assert "refresh_reuso_total" in metricas and "sse_inscritos" in metricas
    assert "bot_" not in metricas and "gemini" not in metricas
