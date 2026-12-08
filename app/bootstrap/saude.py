"""Verificações de prontidão e métricas (monta infra: banco, Redis, Prometheus).

Os routers só chamam estas funções; não importam `infrastructure`.
"""

import asyncio
import hmac
from functools import lru_cache
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.bootstrap.container import get_broadcaster, get_redis
from app.config import Settings
from app.infrastructure.observabilidade import metricas
from app.infrastructure.redis.cliente import ERROS_REDIS, registrar_falha_redis

_TIMEOUT_DB_S = 2.0
_RAIZ = Path(__file__).resolve().parents[2]


@lru_cache
def head_do_codigo() -> str | None:
    """Revisão mais nova das migrations do código (None se o diretório não estiver na imagem)."""
    try:
        cfg = Config(str(_RAIZ / "alembic.ini"))
        cfg.set_main_option("script_location", str(_RAIZ / "migrations"))
        return ScriptDirectory.from_config(cfg).get_current_head()
    except Exception:
        return None


async def _banco_ok(session: AsyncSession) -> tuple[bool, bool]:
    """(banco responde, `alembic_version` == head do código). Sem detalhe de erro."""
    try:
        async with asyncio.timeout(_TIMEOUT_DB_S):
            await session.execute(text("SELECT 1"))
            versao = (await session.execute(text("SELECT version_num FROM alembic_version"))).all()
    except Exception:
        # `SELECT 1` pode ter passado e só a tabela de versão faltar: refaz o teste do banco.
        try:
            async with asyncio.timeout(_TIMEOUT_DB_S):
                await session.rollback()
                await session.execute(text("SELECT 1"))
            return True, False
        except Exception:
            return False, False
    head = head_do_codigo()
    return True, head is not None and [r[0] for r in versao] == [head]


async def _redis_ok(redis: Redis | None) -> bool:
    if redis is None:
        return True  # não configurado (dev/teste): não conta como falha
    try:
        return bool(await redis.ping())
    except ERROS_REDIS as erro:
        registrar_falha_redis("ready", erro)
        return False


async def prontidao(session: AsyncSession) -> dict[str, bool]:
    """Só booleanos: nada de mensagem de erro interna, host ou credencial."""
    db, migracoes = await _banco_ok(session)
    return {"db": db, "redis": await _redis_ok(get_redis()), "migrations": migracoes}


def metricas_autorizadas(settings: Settings, authorization: str | None) -> bool:
    if settings.metrics_token is None:
        return True  # sem token: só a rede interna alcança (o proxy bloqueia /metrics)
    esperado = f"Bearer {settings.metrics_token.get_secret_value()}"
    return hmac.compare_digest((authorization or "").encode(), esperado.encode())


async def renderizar_metricas() -> bytes:
    """Atualiza o gauge lido na hora do scrape (SSE) e devolve o texto Prometheus."""
    metricas.SSE_INSCRITOS.set(get_broadcaster().inscritos)
    return metricas.renderizar()
