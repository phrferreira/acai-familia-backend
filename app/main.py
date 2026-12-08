import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.bootstrap.container import build_worker, get_broadcaster, get_redis
from app.config import get_settings
from app.infrastructure.observabilidade.logging import configurar_logging
from app.infrastructure.observabilidade.metricas import ligar_telemetria
from app.infrastructure.redis.eventos import RedisBroadcaster
from app.interfaces.http.errors import register_error_handlers
from app.interfaces.http.middleware import register_middleware
from app.interfaces.http.routers import (
    auth,
    caixa,
    cardapio,
    comandas,
    dashboard,
    dispositivos,
    estoque,
    eventos,
    financeiro,
    health,
    usuarios,
)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    broadcaster = get_broadcaster()
    if isinstance(broadcaster, RedisBroadcaster):
        await broadcaster.iniciar()
    worker = build_worker(get_settings()) if get_settings().worker_embutido else None
    tarefa = asyncio.create_task(worker.rodar(), name="worker-embutido") if worker else None
    try:
        yield
    finally:
        broadcaster.encerrar()  # fecha os streams SSE para o desligamento não esperar
        if worker is not None and tarefa is not None:
            worker.parar()
            with contextlib.suppress(TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(tarefa, timeout=get_settings().worker_shutdown_s)
        if isinstance(broadcaster, RedisBroadcaster):
            await broadcaster.parar()
        redis = get_redis()
        if redis is not None:
            await redis.aclose()


def create_app() -> FastAPI:
    settings = get_settings()
    configurar_logging(settings.log_level, settings.log_format)
    ligar_telemetria()
    app = FastAPI(
        title="Açaí Família API",
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
        lifespan=lifespan,
    )
    register_middleware(app, settings)
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(usuarios.router)
    for router in (
        *cardapio.routers,
        *estoque.routers,
        comandas.router,
        caixa.router,
        financeiro.router,
        dashboard.router,
        eventos.router,
        dispositivos.router,
    ):
        app.include_router(router)
    return app


app = create_app()
