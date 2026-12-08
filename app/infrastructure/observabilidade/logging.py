"""Logs estruturados (um JSON por linha, UTC) com `request_id` e redação obrigatória.

Nada de segredo, token, query string, e-mail em claro, número completo ou texto de mensagem
chega ao log: a redação roda num filtro, depois de formatada a mensagem.
"""

import json
import logging
import re
import sys
import traceback
from datetime import UTC, datetime
from typing import Any

from app.application.shared.contexto import request_id_var, usuario_id_var

REDIGIDO = "[REDACTED]"
_NOME_HANDLER = "acai-json"

_REQUEST_ID_VALIDO = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

# Chaves cujo valor nunca vai para o log (campos extras e dicionários).
_CHAVE_SENSIVEL = re.compile(
    r"(authorization|senha|password|passwd|secret|api[_-]?key|cookie|texto|text|body|"
    r"(^|[_.-])token$|refresh|jwt|credential)",
    re.IGNORECASE,
)

_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*")
_PAR_SENSIVEL = re.compile(
    r"(?i)((?:authorization|senha|password|refresh_token|access_token|hub\.verify_token|"
    r"[a-z_]*token|[a-z_]*secret|api[_-]?key)[\"']?\s*[:=]\s*[\"']?)[^\s,&\"'}\]]+"
)
_EMAIL = re.compile(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)\b")
_NUMERO = re.compile(r"(?<![\w.])\+?\d{10,15}(?![\w.])")


def mascarar_numero(numero: str) -> str:
    """`5511987651234` -> `+55 •• •••••-1234`. Nunca devolve o número completo."""
    digitos = "".join(c for c in numero if c.isdigit())
    if len(digitos) < 6:
        return "••••"
    return f"+{digitos[:2]} •• •••••-{digitos[-4:]}"


def request_id_valido(valor: str | None) -> str | None:
    """Aceita o `X-Request-ID` do cliente só se casar com o padrão (sem quebra de linha)."""
    if valor is not None and _REQUEST_ID_VALIDO.fullmatch(valor):
        return valor
    return None


def mascarar_email(email: str) -> str:
    m = _EMAIL.fullmatch(email)
    return f"{m.group(1)}***@{m.group(2)}" if m else REDIGIDO


def redigir_texto(texto: str) -> str:
    texto = _BEARER.sub(f"Bearer {REDIGIDO}", texto)
    texto = _JWT.sub(REDIGIDO, texto)
    texto = _PAR_SENSIVEL.sub(lambda m: m.group(1) + REDIGIDO, texto)
    texto = _EMAIL.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", texto)
    return _NUMERO.sub(lambda m: mascarar_numero(m.group(0).lstrip("+")), texto)


def redigir_valor(chave: str, valor: Any) -> Any:
    if chave.lower() in ("numero", "telefone"):
        return mascarar_numero(str(valor))
    if chave.lower() in ("email", "e_mail"):
        return mascarar_email(str(valor))
    if _CHAVE_SENSIVEL.search(chave):
        return REDIGIDO
    if isinstance(valor, dict):
        return {str(k): redigir_valor(str(k), v) for k, v in valor.items()}
    if isinstance(valor, list | tuple):
        return [redigir_valor(chave, v) for v in valor]
    if isinstance(valor, str):
        return redigir_texto(valor)
    return valor


# Atributos padrão do LogRecord: o que sobrar em `record.__dict__` veio de `extra=`.
_PADRAO = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
    "taskName",
    "color_message",  # extra do uvicorn (versão colorida da mensagem)
}


def _extras(record: logging.LogRecord) -> dict[str, Any]:
    return {k: v for k, v in record.__dict__.items() if k not in _PADRAO and not k.startswith("_")}


class FiltroRedacao(logging.Filter):
    """Fecha a mensagem (já formatada), redige e remove os argumentos."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            mensagem = record.getMessage()
        except Exception:  # argumentos inconsistentes não podem derrubar o log
            mensagem = str(record.msg)
        record.msg = redigir_texto(mensagem)
        record.args = None
        for chave, valor in _extras(record).items():
            setattr(record, chave, redigir_valor(chave, valor))
        if record.exc_info and record.exc_info[0] is not None:
            record.exc_text = redigir_texto("".join(traceback.format_exception(*record.exc_info)))
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = redigir_texto(record.exc_text)
        return True


def _contexto() -> dict[str, Any]:
    dados: dict[str, Any] = {}
    for nome, var in (
        ("request_id", request_id_var),
        ("usuario_id", usuario_id_var),
    ):
        valor = var.get()
        if valor is not None:
            dados[nome] = valor
    return dados


class FormatadorJson(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        linha: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "nivel": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            **_contexto(),
            **_extras(record),
        }
        if record.exc_text:
            linha["exc"] = record.exc_text
        return json.dumps(linha, ensure_ascii=False, default=str)


class FormatadorTexto(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ctx = _contexto()
        rid = f" [{ctx['request_id']}]" if "request_id" in ctx else ""
        base = f"{record.levelname} {record.name}{rid}: {record.getMessage()}"
        return base + (f"\n{record.exc_text}" if record.exc_text else "")


def configurar_logging(nivel: str = "INFO", formato: str = "json") -> None:
    """Raiz com um handler em stdout. Os loggers do uvicorn passam pela mesma raiz; o log de
    acesso do uvicorn fica desligado (o nosso não loga query string)."""
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(FiltroRedacao())
    handler.setFormatter(FormatadorJson() if formato == "json" else FormatadorTexto())
    handler.set_name(_NOME_HANDLER)
    raiz = logging.getLogger()
    # Troca só o handler que este módulo instalou antes (idempotente; não pisa em handlers de
    # fora, como o do pytest).
    raiz.handlers[:] = [h for h in raiz.handlers if h.get_name() != _NOME_HANDLER] + [handler]
    raiz.setLevel(nivel.upper())
    for nome in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(nome)
        lg.handlers[:] = []
        lg.propagate = True
    logging.getLogger("uvicorn.access").disabled = True
    logging.getLogger("httpx").setLevel(logging.WARNING)  # a URL de serviços externos pode ter ids
