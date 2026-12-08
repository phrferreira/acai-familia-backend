"""Fakes dos testes de avisos ao atendente (SSE e Web Push)."""

from app.application.shared.avisos import EventoAtendente


class FakeNotificador:
    def __init__(self) -> None:
        self.eventos: list[EventoAtendente] = []

    async def publicar(self, evento: EventoAtendente) -> None:
        self.eventos.append(evento)

    @property
    def tipos(self) -> list[str]:
        return [e.tipo for e in self.eventos]
