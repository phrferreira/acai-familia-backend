"""Avisos do SSE entre réplicas via Pub/Sub.

Cada réplica assina o canal e entrega aos próprios inscritos locais. Com o Redis fora do ar
o aviso só chega a quem está na mesma réplica; a fonte da verdade continua sendo o banco.
"""

import asyncio
import contextlib
import json
import logging

from redis.asyncio import Redis

from app.application.shared.avisos import EventoAtendente
from app.infrastructure.notificacoes import Broadcaster
from app.infrastructure.redis.cliente import ERROS_REDIS, registrar_falha_redis, tentar

log = logging.getLogger("app.redis")

_RECONEXAO_S = 1.0


def canal(prefixo: str) -> str:
    return f"{prefixo}eventos:pedidos"


class RedisBroadcaster(Broadcaster):
    def __init__(self, cliente: Redis, prefixo: str) -> None:
        super().__init__()
        self._r = cliente
        self._canal = canal(prefixo)
        self._tarefa: asyncio.Task[None] | None = None

    async def publicar(self, evento: EventoAtendente) -> None:
        corpo = json.dumps({"tipo": evento.tipo, "dados": evento.dados}, ensure_ascii=False)

        async def no_redis() -> None:
            await self._r.publish(self._canal, corpo)

        # Sem Redis: entrega só aos inscritos desta réplica.
        await tentar("sse", no_redis, lambda: super(RedisBroadcaster, self).publicar(evento))

    async def iniciar(self) -> None:
        if self._tarefa is None:
            self._tarefa = asyncio.create_task(self._assinar(), name="sse-assinante")

    async def parar(self) -> None:
        if self._tarefa is not None:
            self._tarefa.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._tarefa
            self._tarefa = None

    async def _assinar(self) -> None:
        """Mantém a assinatura; reconecta sozinho depois de uma queda do Redis."""
        while True:
            try:
                async with self._r.pubsub() as ps:
                    await ps.subscribe(self._canal)
                    while True:
                        # `timeout` evita o TimeoutError do socket em canal ocioso.
                        msg = await ps.get_message(ignore_subscribe_messages=True, timeout=1.0)
                        if msg is not None and msg.get("type") == "message":
                            await self._entregar(msg["data"])
            except asyncio.CancelledError:
                raise
            except ERROS_REDIS as erro:
                registrar_falha_redis("sse", erro)
            await asyncio.sleep(_RECONEXAO_S)

    async def _entregar(self, bruto: str) -> None:
        try:
            dados = json.loads(bruto)
            evento = EventoAtendente(dados["tipo"], dados["dados"])
        except (ValueError, KeyError, TypeError):
            log.warning("evento SSE inválido descartado")
            return
        await Broadcaster.publicar(self, evento)
