"""Componentes em Redis real (Lua, INCR e Pub/Sub). Só rodam com `TEST_REDIS_URL`.

Cada teste usa um prefixo único, então não precisa limpar o Redis.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from redis.asyncio import Redis

from app.application.shared.avisos import EventoAtendente
from app.domain.exceptions import MuitasTentativas
from app.infrastructure.redis.cliente import criar_cliente
from app.infrastructure.redis.eventos import RedisBroadcaster
from app.infrastructure.redis.throttle import RedisLoginThrottle

pytestmark = pytest.mark.redis


@pytest.fixture
async def redis() -> AsyncIterator[Redis]:
    import os

    url = os.environ.get("TEST_REDIS_URL")
    if not url:
        pytest.skip("TEST_REDIS_URL não definida")
    cliente = criar_cliente(url)
    yield cliente
    await cliente.aclose()


@pytest.fixture
def prefixo() -> str:
    return f"acai:teste:{uuid.uuid4().hex}:"


async def test_throttle_de_login_compartilhado_e_sem_email_na_chave(
    redis: Redis, prefixo: str
) -> None:
    a = RedisLoginThrottle(redis, prefixo, "login", 3, 300)
    b = RedisLoginThrottle(redis, prefixo, "login", 3, 300)
    chave = "10.0.0.1:pessoa@acai.com"
    for _ in range(3):
        await a.verificar(chave)
        await a.registrar_falha(chave)
    with pytest.raises(MuitasTentativas) as erro:
        await b.verificar(chave)  # o bloqueio feito na réplica A vale na B
    assert 0 < erro.value.retry_after <= 300
    chaves = [k async for k in redis.scan_iter(f"{prefixo}*")]
    assert chaves and not any("pessoa" in k or "@" in k for k in chaves)
    await b.zerar(chave)
    await a.verificar(chave)


async def test_sse_entre_instancias_e_reconexao(redis: Redis, prefixo: str) -> None:
    a, b = RedisBroadcaster(redis, prefixo), RedisBroadcaster(redis, prefixo)
    await a.iniciar()
    await b.iniciar()
    try:
        fila = b.inscrever()
        await asyncio.sleep(0.3)  # tempo de a assinatura valer
        await a.publicar(EventoAtendente("aviso", {"comanda_id": 7}))
        evento = await asyncio.wait_for(fila.get(), timeout=3)
        assert evento.tipo == "aviso" and evento.dados == {"comanda_id": 7}

        # derruba as conexões de Pub/Sub (queda do Redis): as réplicas reconectam sozinhas
        await redis.client_kill_filter(_type="pubsub")
        await asyncio.sleep(2.5)
        await a.publicar(EventoAtendente("humano", {"motivo": "x"}))
        assert (await asyncio.wait_for(fila.get(), timeout=5)).tipo == "humano"
    finally:
        await a.parar()
        await b.parar()
