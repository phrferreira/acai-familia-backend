from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class EventoAtendente:
    """Aviso ao painel do atendente. É só um aviso: a fonte da verdade é o banco."""

    tipo: str
    dados: dict[str, Any]


class Notificador(Protocol):
    async def publicar(self, evento: EventoAtendente) -> None: ...
