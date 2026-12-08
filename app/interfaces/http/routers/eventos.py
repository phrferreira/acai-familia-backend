from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.bootstrap.container import SessionDep
from app.interfaces.http.deps import FluxoEventosDep, OperadorComandaDep

router = APIRouter(prefix="/eventos", tags=["eventos"])


@router.get("/pedidos")
async def eventos_de_pedidos(
    _: OperadorComandaDep, fluxo: FluxoEventosDep, session: SessionDep
) -> StreamingResponse:
    """SSE com os avisos ao atendente. Autenticação por `Authorization: Bearer` (o front usa
    `fetch` com stream; sem token na query string). É só um aviso: a verdade é o banco."""
    # A autenticação abriu uma transação; solta a conexão antes de segurar o stream aberto.
    await session.rollback()
    return StreamingResponse(
        fluxo(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
