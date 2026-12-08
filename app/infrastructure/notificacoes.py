"""Broadcaster em memória (uma réplica) dos avisos ao atendente, entregues por SSE.

É só um aviso: a fonte da verdade é o banco.
Com várias réplicas, trocar por Redis pub/sub (Fase 6).
"""

import asyncio
import json
from collections.abc import AsyncIterator

from app.application.shared.avisos import EventoAtendente

_FILA_MAX = 100  # cliente lento perde avisos antigos em vez de travar o servidor


class Broadcaster:
    def __init__(self) -> None:
        self._filas: set[asyncio.Queue[EventoAtendente | None]] = set()

    @property
    def inscritos(self) -> int:
        return len(self._filas)

    async def publicar(self, evento: EventoAtendente) -> None:
        for fila in list(self._filas):
            if fila.full():
                fila.get_nowait()
            fila.put_nowait(evento)

    def encerrar(self) -> None:
        """Desligamento: avisa todos os streams para terminarem (senão o shutdown esperaria
        conexões que nunca fecham)."""
        for fila in list(self._filas):
            if fila.full():
                fila.get_nowait()
            fila.put_nowait(None)

    def inscrever(self) -> asyncio.Queue[EventoAtendente | None]:
        fila: asyncio.Queue[EventoAtendente | None] = asyncio.Queue(maxsize=_FILA_MAX)
        self._filas.add(fila)
        return fila

    def cancelar(self, fila: asyncio.Queue[EventoAtendente | None]) -> None:
        self._filas.discard(fila)


def formatar_sse(evento: EventoAtendente) -> str:
    dados = json.dumps({"tipo": evento.tipo, **evento.dados}, ensure_ascii=False)
    return f"event: {evento.tipo}\ndata: {dados}\n\n"


async def fluxo_sse(broadcaster: Broadcaster, ping_s: float = 20.0) -> AsyncIterator[str]:
    """Gera o corpo `text/event-stream`: eventos e um comentário `ping` a cada ~20 s."""
    fila = broadcaster.inscrever()
    try:
        yield ": conectado\n\n"
        while True:
            try:
                evento = await asyncio.wait_for(fila.get(), timeout=ping_s)
            except TimeoutError:
                yield ": ping\n\n"
                continue
            if evento is None:  # o servidor está desligando
                return
            yield formatar_sse(evento)
    finally:
        broadcaster.cancelar(fila)
