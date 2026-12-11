"""Liveness (`/health`), readiness (`/ready`) e métricas (`/metrics`)."""

from typing import Annotated

from fastapi import APIRouter, Header, Response
from fastapi.responses import JSONResponse

from app.bootstrap.container import SessionDep, SettingsDep
from app.bootstrap.saude import metricas_autorizadas, prontidao, renderizar_metricas

router = APIRouter(tags=["infra"])


@router.api_route("/health", methods=["GET", "HEAD"])
async def health(settings: SettingsDep) -> dict[str, str]:
    """Liveness: estático, sem I/O (HEALTHCHECK do container)."""
    return {"status": "ok", "versao": settings.git_sha}


@router.get("/ready")
async def ready(session: SessionDep) -> JSONResponse:
    """Readiness (proxy e deploy): banco, Redis e migrations no head."""
    corpo = await prontidao(session)
    return JSONResponse(corpo, status_code=200 if all(corpo.values()) else 503)


@router.get("/metrics", include_in_schema=False)
async def metrics(
    settings: SettingsDep,
    authorization: Annotated[str | None, Header()] = None,
) -> Response:
    if not settings.metrics_ativo:
        return Response(status_code=404)
    if not metricas_autorizadas(settings, authorization):
        return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
    return Response(await renderizar_metricas(), media_type="text/plain; version=0.0.4")
