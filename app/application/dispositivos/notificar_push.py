"""Web Push: o mesmo aviso do SSE, entregue ao celular mesmo com a tela bloqueada.

É só um aviso (a verdade é o banco) e nunca atrapalha o fluxo: roda em segundo plano e todo
erro é só registrado.
"""

import asyncio
import logging
from typing import ClassVar, Literal, Protocol

from app.application.shared.avisos import EventoAtendente, Notificador
from app.application.unit_of_work import UowFactory
from app.domain.dispositivos.entidades import AssinaturaPush

_log = logging.getLogger("app.push")

ResultadoPush = Literal["ok", "expirada", "falha"]


class EnviadorPush(Protocol):
    async def enviar(self, assinatura: AssinaturaPush, mensagem: dict[str, str]) -> ResultadoPush:
        """`expirada` = o navegador cancelou a assinatura (HTTP 404/410): deve ser apagada."""
        ...


def mensagem_push(evento: EventoAtendente) -> dict[str, str]:
    """Título e corpo do aviso: o que o emissor pôs em `titulo` e `corpo` dos dados (nunca
    telefone nem texto do cliente). Sem eles, um aviso genérico."""
    d = evento.dados
    return {"titulo": str(d.get("titulo") or "Aviso"), "corpo": str(d.get("corpo") or "")}


class NotificadorComPush:
    """Decora o notificador (SSE): publica nele e, em segundo plano, dispara os pushes."""

    _tarefas: ClassVar[set[asyncio.Task[None]]] = set()  # evita o GC de tarefas soltas

    def __init__(
        self, interno: Notificador, abrir_uow: UowFactory, enviador: EnviadorPush | None
    ) -> None:
        self._interno = interno
        self._abrir_uow = abrir_uow
        self._enviador = enviador

    async def publicar(self, evento: EventoAtendente) -> None:
        await self._interno.publicar(evento)
        if self._enviador is None:
            return
        tarefa = asyncio.create_task(self._disparar(evento), name="push-avisos")
        self._tarefas.add(tarefa)
        tarefa.add_done_callback(self._tarefas.discard)

    async def _disparar(self, evento: EventoAtendente) -> None:
        enviador = self._enviador
        if enviador is None:
            return
        try:
            async with self._abrir_uow() as uow:
                assinaturas = await uow.dispositivos.listar_pushes()
                await uow.rollback()
            if not assinaturas:
                return
            mensagem = mensagem_push(evento) | {"tipo": evento.tipo}
            resultados = await asyncio.gather(*(enviador.enviar(a, mensagem) for a in assinaturas))
            expiradas = [a for a, r in zip(assinaturas, resultados, strict=True) if r == "expirada"]
            if expiradas:
                async with self._abrir_uow() as uow:
                    for a in expiradas:
                        await uow.dispositivos.remover_push_por_endpoint(a.endpoint)
                    await uow.commit()
        except Exception as erro:
            _log.warning("push: falha ao avisar os celulares (%s)", type(erro).__name__)
