"""Métricas Prometheus. Rótulos de baixa cardinalidade: a rota é o *template*
(`/comandas/{id}`), nunca o path real; nunca e-mail, telefone ou id."""

from collections.abc import Callable

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

from app.application.shared import telemetria

REGISTRO = CollectorRegistry(auto_describe=True)

HTTP_REQUESTS = Counter(
    "http_requests_total",
    "Requisições HTTP",
    ["metodo", "rota", "status"],
    registry=REGISTRO,
)
HTTP_DURACAO = Histogram(
    "http_request_duration_seconds",
    "Duração das requisições HTTP",
    ["metodo", "rota"],
    registry=REGISTRO,
)
LOGIN_FALHAS = Counter("login_falhas_total", "Logins com credencial inválida", registry=REGISTRO)
REFRESH_REUSO = Counter(
    "refresh_reuso_total", "Reutilização de refresh token detectada", registry=REGISTRO
)
SSE_INSCRITOS = Gauge("sse_inscritos", "Painéis conectados ao SSE", registry=REGISTRO)
REDIS_FALHAS = Counter(
    "redis_falhas_total", "Falhas do Redis por componente", ["componente"], registry=REGISTRO
)

_EVENTOS: dict[str, Callable[[dict[str, str]], None]] = {
    "login_falha": lambda _: LOGIN_FALHAS.inc(),
    "refresh_reuso": lambda _: REFRESH_REUSO.inc(),
    "redis_falha": lambda r: REDIS_FALHAS.labels(r.get("componente", "desconhecido")).inc(),
}


def _destino(nome: str, rotulos: dict[str, str]) -> None:
    acao = _EVENTOS.get(nome)
    if acao is not None:
        acao(rotulos)


def ligar_telemetria() -> None:
    """Liga os contadores de negócio (chamado na criação da app e do worker)."""
    telemetria.configurar(_destino)


def renderizar() -> bytes:
    return generate_latest(REGISTRO)
