"""Worker de manutenção: `python -m app.worker`. Roda a limpeza periódica (refresh tokens e
dispositivos vencidos). Desliga limpo no SIGTERM/SIGINT."""

import asyncio
import contextlib
import logging
import os
import signal
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from app.application.manutencao import LockManutencao, ManutencaoPeriodica
from app.config import Settings

log = logging.getLogger("app.worker")


def _agora() -> datetime:
    return datetime.now(UTC)


class Worker:
    def __init__(
        self,
        manutencao: ManutencaoPeriodica,
        lock: LockManutencao,
        *,
        poll_s: float = 1.0,
        manutencao_a_cada_s: int = 3600,
        agora: Callable[[], datetime] = _agora,
    ) -> None:
        self._manutencao = manutencao
        self._lock = lock
        self._poll_s = poll_s
        self._manutencao_s = manutencao_a_cada_s
        self._agora = agora
        self._ultimo: dict[str, datetime] = {}
        self.parada = asyncio.Event()

    def parar(self) -> None:
        """Pede para o loop sair; o passo em curso termina antes."""
        self.parada.set()

    def _devido(self, nome: str, intervalo_s: int) -> bool:
        agora = self._agora()
        ultimo = self._ultimo.get(nome)
        if ultimo is not None and agora - ultimo < timedelta(seconds=intervalo_s):
            return False
        self._ultimo[nome] = agora
        return True

    async def ciclo(self) -> bool:
        """Um passo do loop. True se a manutenção rodou."""
        if self._devido("manutencao", self._manutencao_s) and await self._lock.adquirir(
            self._manutencao_s
        ):
            await self._seguro("manutencao", self._manutencao.executar)
            return True
        return False

    @staticmethod
    async def _seguro(nome: str, fn: Callable[[], object]) -> object:
        """Um erro num passo não derruba o worker: loga (só o tipo) e segue."""
        try:
            resultado = fn()
            if asyncio.iscoroutine(resultado):
                return await resultado
            return resultado
        except Exception as erro:
            log.error("worker: erro em %s (%s)", nome, type(erro).__name__)
            return None

    async def rodar(self) -> None:
        log.info("worker iniciado")
        while not self.parada.is_set():
            await self.ciclo()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.parada.wait(), timeout=self._poll_s)
        log.info("worker encerrado")


def criar_worker(settings: Settings) -> Worker:
    # Importa aqui: o módulo é testável sem montar o container inteiro.
    from app.bootstrap.container import build_worker

    return build_worker(settings)


async def main() -> None:
    os.environ["DB_APPLICATION_NAME"] = "acai-worker"  # antes de qualquer get_settings()
    from app.config import get_settings
    from app.infrastructure.observabilidade.logging import configurar_logging
    from app.infrastructure.observabilidade.metricas import ligar_telemetria

    settings = get_settings()
    configurar_logging(settings.log_level, settings.log_format)
    ligar_telemetria()
    worker = criar_worker(settings)
    loop = asyncio.get_running_loop()
    for sinal in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):  # Windows não tem add_signal_handler
            loop.add_signal_handler(sinal, worker.parar)
    tarefa = asyncio.create_task(worker.rodar())
    espera_parada = asyncio.create_task(worker.parada.wait())
    await asyncio.wait({tarefa, espera_parada}, return_when=asyncio.FIRST_COMPLETED)
    espera_parada.cancel()
    if not tarefa.done():
        try:
            await asyncio.wait_for(tarefa, timeout=settings.worker_shutdown_s)
        except TimeoutError:
            log.error("worker: encerramento forçado depois de %ss", settings.worker_shutdown_s)


if __name__ == "__main__":
    asyncio.run(main())
