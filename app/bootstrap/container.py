"""Composition root: único lugar que conhece as implementações concretas das portas.

Routers e casos de uso nunca importam `infrastructure`; recebem o que este módulo monta.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from functools import lru_cache
from typing import TYPE_CHECKING, Annotated, TypeVar

from fastapi import Depends
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.dashboard.ports import DashboardQueries
from app.application.dispositivos.notificar_push import EnviadorPush, NotificadorComPush
from app.application.manutencao import ManutencaoPeriodica
from app.application.seguranca.ports import LoginThrottle, PasswordHasher, TokenService
from app.application.shared.avisos import Notificador
from app.application.unit_of_work import UnitOfWork, UowFactory
from app.application.usuarios.use_cases.alterar_propria_senha import AlterarPropriaSenha
from app.application.usuarios.use_cases.alterar_status_usuario import AlterarStatusUsuario
from app.application.usuarios.use_cases.atualizar_usuario import AtualizarUsuario
from app.application.usuarios.use_cases.autenticar_usuario import AutenticarUsuario
from app.application.usuarios.use_cases.criar_usuario import CriarUsuario
from app.application.usuarios.use_cases.encerrar_sessao import Logout, LogoutTodos
from app.application.usuarios.use_cases.listar_usuarios import ListarUsuarios
from app.application.usuarios.use_cases.obter_usuario import ObterUsuario
from app.application.usuarios.use_cases.redefinir_senha import RedefinirSenha
from app.application.usuarios.use_cases.renovar_token import RenovarToken
from app.config import Settings, get_settings
from app.domain.financeiro.regras import data_local
from app.infrastructure.notificacoes import Broadcaster, fluxo_sse
from app.infrastructure.persistence.dashboard_queries import SqlAlchemyDashboardQueries
from app.infrastructure.persistence.session import get_session, get_session_factory
from app.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWork
from app.infrastructure.redis.cliente import criar_cliente
from app.infrastructure.redis.eventos import RedisBroadcaster
from app.infrastructure.redis.throttle import RedisLoginThrottle
from app.infrastructure.redis.worker import RedisLockManutencao, SemLockManutencao
from app.infrastructure.security.hashing import Argon2Hasher
from app.infrastructure.security.jwt_service import JwtService
from app.infrastructure.security.rate_limit import InMemoryLoginThrottle
from app.infrastructure.webpush import WebPushVapid

if TYPE_CHECKING:
    from app.worker import Worker

# --- singletons ----------------------------------------------------------------------------


@lru_cache
def get_hasher() -> PasswordHasher:
    return Argon2Hasher()


@lru_cache
def get_redis() -> Redis | None:
    """Cliente único por processo; None sem `REDIS_URL` (dev/testes usam memória)."""
    url = get_settings().redis_url
    return criar_cliente(url.get_secret_value()) if url else None


def _prefixo() -> str:
    return get_settings().redis_chave_base


@lru_cache
def get_login_throttle() -> InMemoryLoginThrottle | RedisLoginThrottle:
    s = get_settings()
    redis = get_redis()
    if redis is None:
        return InMemoryLoginThrottle(s.login_max_attempts, s.login_lockout_seconds)
    return RedisLoginThrottle(
        redis, _prefixo(), "login", s.login_max_attempts, s.login_lockout_seconds
    )


@lru_cache
def get_refresh_throttle_singleton() -> InMemoryLoginThrottle | RedisLoginThrottle:
    s = get_settings()
    redis = get_redis()
    if redis is None:
        return InMemoryLoginThrottle(s.refresh_rate_limit_max, s.refresh_rate_limit_janela_s)
    return RedisLoginThrottle(
        redis, _prefixo(), "refresh", s.refresh_rate_limit_max, s.refresh_rate_limit_janela_s
    )


@lru_cache
def get_broadcaster() -> Broadcaster:
    redis = get_redis()
    return Broadcaster() if redis is None else RedisBroadcaster(redis, _prefixo())


# --- construtores puros (usáveis fora do FastAPI: scripts, workers, testes) -----------------


def build_uow(session: AsyncSession) -> UnitOfWork:
    return SqlAlchemyUnitOfWork(session)


def build_dashboard_queries(session: AsyncSession, fuso: str) -> DashboardQueries:
    return SqlAlchemyDashboardQueries(session, fuso)


def build_token_service(settings: Settings) -> TokenService:
    return JwtService(settings)


def build_criar_usuario(session: AsyncSession) -> CriarUsuario:
    return CriarUsuario(build_uow(session), get_hasher())


def abrir_sessao() -> AsyncSession:
    return get_session_factory()()


# --- providers do FastAPI -------------------------------------------------------------------


async def get_db() -> AsyncIterator[AsyncSession]:
    async for session in get_session():
        yield session


SettingsDep = Annotated[Settings, Depends(get_settings)]
SessionDep = Annotated[AsyncSession, Depends(get_db)]


def get_uow(session: SessionDep) -> UnitOfWork:
    return build_uow(session)


def get_token_service(settings: SettingsDep) -> TokenService:
    return build_token_service(settings)


def get_throttle() -> LoginThrottle:
    return get_login_throttle()


def get_refresh_throttle() -> LoginThrottle:
    return get_refresh_throttle_singleton()


def get_hoje(settings: SettingsDep) -> date:
    return data_local(datetime.now(UTC), settings.timezone)


def get_dashboard_queries(session: SessionDep, settings: SettingsDep) -> DashboardQueries:
    """Consultas de leitura do dashboard: a mesma sessão da requisição, sem UoW de escrita."""
    return build_dashboard_queries(session, settings.timezone)


FluxoEventos = Callable[[], AsyncIterator[str]]


def get_fluxo_eventos() -> FluxoEventos:
    """Corpo `text/event-stream` dos avisos ao atendente (o router não conhece o broadcaster)."""
    return lambda: fluxo_sse(get_broadcaster())


def get_enviador_push(settings: Settings | None = None) -> EnviadorPush | None:
    """Web Push só existe com as chaves VAPID no ambiente; sem elas, só o SSE."""
    s = settings or get_settings()
    if not s.push_configurado or s.vapid_private_key is None or s.vapid_subject is None:
        return None
    return WebPushVapid(s.vapid_private_key.get_secret_value(), s.vapid_subject)


def get_notificador() -> Notificador:
    """SSE para o painel aberto + Web Push para os celulares pareados (se configurado)."""
    return NotificadorComPush(
        get_broadcaster(), build_uow_factory(get_session_factory()), get_enviador_push()
    )


UowDep = Annotated[UnitOfWork, Depends(get_uow)]
DashboardQueriesDep = Annotated[DashboardQueries, Depends(get_dashboard_queries)]
TokensDep = Annotated[TokenService, Depends(get_token_service)]

_Caso = TypeVar("_Caso")


def caso_de_uso(caso: Callable[[UnitOfWork], _Caso]) -> Callable[[UowDep], _Caso]:
    """Provider FastAPI de um caso de uso que só depende da UoW (cardápio e estoque)."""

    def provider(uow: UowDep) -> _Caso:
        return caso(uow)

    return provider


def consulta_de_uso(
    caso: Callable[[DashboardQueries], _Caso],
) -> Callable[[DashboardQueriesDep], _Caso]:
    """Provider FastAPI de um caso de uso de leitura do dashboard."""

    def provider(queries: DashboardQueriesDep) -> _Caso:
        return caso(queries)

    return provider


def build_uow_factory(factory: async_sessionmaker[AsyncSession]) -> UowFactory:
    """Uma sessão (e UoW) nova por uso, fechada ao sair: o worker nunca reaproveita sessão."""

    @asynccontextmanager
    async def abrir() -> AsyncIterator[UnitOfWork]:
        async with factory() as session:
            yield build_uow(session)

    return abrir


def build_worker(settings: Settings) -> "Worker":
    from app.worker import Worker

    redis = get_redis()
    return Worker(
        ManutencaoPeriodica(build_uow_factory(get_session_factory())),
        SemLockManutencao() if redis is None else RedisLockManutencao(redis, _prefixo()),
        poll_s=settings.worker_poll_s,
        manutencao_a_cada_s=settings.manutencao_intervalo_min * 60,
    )


def get_autenticar_usuario(
    uow: UowDep, tokens: TokensDep, throttle: Annotated[LoginThrottle, Depends(get_throttle)]
) -> AutenticarUsuario:
    return AutenticarUsuario(uow, get_hasher(), tokens, throttle)


def get_renovar_token(uow: UowDep, tokens: TokensDep) -> RenovarToken:
    return RenovarToken(uow, tokens)


def get_logout(uow: UowDep, tokens: TokensDep) -> Logout:
    return Logout(uow, tokens)


def get_logout_todos(uow: UowDep) -> LogoutTodos:
    return LogoutTodos(uow)


def get_criar_usuario(uow: UowDep) -> CriarUsuario:
    return CriarUsuario(uow, get_hasher())


def get_listar_usuarios(uow: UowDep) -> ListarUsuarios:
    return ListarUsuarios(uow)


def get_obter_usuario(uow: UowDep) -> ObterUsuario:
    return ObterUsuario(uow)


def get_atualizar_usuario(uow: UowDep) -> AtualizarUsuario:
    return AtualizarUsuario(uow)


def get_alterar_status_usuario(uow: UowDep) -> AlterarStatusUsuario:
    return AlterarStatusUsuario(uow)


def get_alterar_propria_senha(
    uow: UowDep, throttle: Annotated[LoginThrottle, Depends(get_throttle)], tokens: TokensDep
) -> AlterarPropriaSenha:
    return AlterarPropriaSenha(uow, get_hasher(), throttle, tokens)


def get_redefinir_senha(uow: UowDep) -> RedefinirSenha:
    return RedefinirSenha(uow, get_hasher())
