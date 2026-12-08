from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import StreamingResponse

from app.application.comandas.ports import FiltrosComanda
from app.bootstrap.container import SessionDep, SettingsDep
from app.domain.comandas.entities import OrigemComanda, StatusComanda
from app.domain.dispositivos.entidades import AssinaturaPush
from app.interfaces.http.deps import (
    ConfirmarPareamentoDep,
    DispositivoAtualDep,
    FluxoEventosDep,
    GerarPareamentoDep,
    ListarComandasDep,
    ListarDispositivosDep,
    OperadorComandaDep,
    RemoverPushDep,
    RevogarDispositivoDep,
    SalvarPushDep,
    limitar_pareamento,
)
from app.interfaces.http.schemas.comandas import ComandaResumoOut, PaginaComandasOut
from app.interfaces.http.schemas.dispositivos import (
    AssinaturaPushIn,
    ChavePushOut,
    ConfirmarPareamentoIn,
    DispositivoOut,
    DispositivoPareadoOut,
    PareamentoOut,
)

router = APIRouter(prefix="/dispositivos", tags=["dispositivos"])

# --- no PC do balcão (usuário logado) ---------------------------------------------------


@router.post("/pareamento", response_model=PareamentoOut, status_code=status.HTTP_201_CREATED)
async def gerar_pareamento(ator: OperadorComandaDep, caso: GerarPareamentoDep) -> PareamentoOut:
    """Gera o código de uso único (2 min) que vai no QR code."""
    gerado = await caso.executar(ator)
    return PareamentoOut(codigo=gerado.codigo, expira_em=gerado.expira_em)


@router.get("", response_model=list[DispositivoOut])
async def listar_dispositivos(
    ator: OperadorComandaDep, caso: ListarDispositivosDep
) -> list[DispositivoOut]:
    return [DispositivoOut.de_entidade(d) for d in await caso.executar(ator)]


@router.delete("/{dispositivo_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revogar_dispositivo(
    dispositivo_id: int, ator: OperadorComandaDep, caso: RevogarDispositivoDep
) -> Response:
    await caso.executar(ator, dispositivo_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- no celular -------------------------------------------------------------------------


@router.post(
    "/pareamento/confirmar",
    response_model=DispositivoPareadoOut,
    dependencies=[Depends(limitar_pareamento)],
)
async def confirmar_pareamento(
    body: ConfirmarPareamentoIn, caso: ConfirmarPareamentoDep
) -> DispositivoPareadoOut:
    """Sem login: o código do QR é a credencial. Devolve o token do celular (uma única vez)."""
    pareado = await caso.executar(body.codigo, body.nome)
    return DispositivoPareadoOut(
        token=pareado.token, dispositivo=DispositivoOut.de_entidade(pareado.dispositivo)
    )


@router.get("/eu", response_model=DispositivoOut)
async def dispositivo_atual(dispositivo: DispositivoAtualDep) -> DispositivoOut:
    """Valida o token guardado no celular (401 = foi revogado; peça um novo QR)."""
    return DispositivoOut.de_entidade(dispositivo.dispositivo)


@router.get("/eu/comandas-abertas", response_model=PaginaComandasOut)
async def comandas_abertas(
    atual: DispositivoAtualDep,
    caso: ListarComandasDep,
    origem: OrigemComanda | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaginaComandasOut:
    """Comandas abertas, as mais antigas primeiro. Só leitura; `origem` filtra (sem ela, todas)."""
    filtros = FiltrosComanda(status=StatusComanda.ABERTA, origem=origem)
    itens, total = await caso.executar(atual.dono, filtros, limit, offset)
    return PaginaComandasOut(
        itens=[ComandaResumoOut.de_entidade(c) for c in itens],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/eu/eventos")
async def eventos_do_dispositivo(
    _: DispositivoAtualDep, fluxo: FluxoEventosDep, session: SessionDep
) -> StreamingResponse:
    """Mesmo SSE de `GET /eventos/pedidos`, autenticado pelo token do celular. É só um aviso:
    a verdade é `GET /dispositivos/eu/comandas-abertas` (um dispositivo revogado só é
    desconectado quando o stream reconecta)."""
    await session.rollback()  # solta a conexão do banco antes de segurar o stream aberto
    return StreamingResponse(
        fluxo(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/eu/push/chave", response_model=ChavePushOut)
async def chave_push(_: DispositivoAtualDep, settings: SettingsDep) -> ChavePushOut:
    """Chave pública VAPID para `pushManager.subscribe({ applicationServerKey })`."""
    chave = settings.vapid_public_key if settings.push_configurado else None
    return ChavePushOut(chave_publica=chave)


@router.put("/eu/push", status_code=status.HTTP_204_NO_CONTENT)
async def salvar_push(
    body: AssinaturaPushIn, atual: DispositivoAtualDep, caso: SalvarPushDep
) -> Response:
    await caso.executar(
        atual.dispositivo,
        AssinaturaPush(endpoint=body.endpoint, p256dh=body.keys.p256dh, auth=body.keys.auth),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/eu/push", status_code=status.HTTP_204_NO_CONTENT)
async def remover_push(atual: DispositivoAtualDep, caso: RemoverPushDep) -> Response:
    await caso.executar(atual.dispositivo)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
