"""Manutenção periódica rodada pelo worker (`python -m app.worker`)."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from app.application.unit_of_work import UowFactory

Relogio = Callable[[], datetime]


def _agora() -> datetime:
    return datetime.now(UTC)


class LockManutencao(Protocol):
    async def adquirir(self, ttl_s: int) -> bool:
        """True se este worker pode rodar a manutenção agora (exclusão entre workers)."""
        ...


class ManutencaoPeriodica:
    """Limpeza de refresh tokens vencidos há mais de 1 dia e de dispositivos vencidos há 30."""

    def __init__(self, abrir_uow: UowFactory, agora: Relogio = _agora) -> None:
        self._abrir_uow = abrir_uow
        self._agora = agora

    async def executar(self) -> dict[str, int]:
        agora = self._agora()
        async with self._abrir_uow() as uow:
            try:
                tokens = await uow.refresh_tokens.remover_vencidos(agora - timedelta(days=1))
                dispositivos = await uow.dispositivos.remover_vencidos(agora - timedelta(days=30))
                await uow.commit()
            except Exception:
                await uow.rollback()
                raise
        return {"refresh_removidos": tokens, "dispositivos_removidos": dispositivos}
