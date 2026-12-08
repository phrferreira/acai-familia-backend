"""Contexto da requisição atual, lido pelos logs (`ContextVar`: isolado por tarefa)."""

from contextvars import ContextVar

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
usuario_id_var: ContextVar[int | None] = ContextVar("usuario_id", default=None)
