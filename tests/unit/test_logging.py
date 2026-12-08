import io
import json
import logging
from collections.abc import Iterator

import pytest

from app.application.shared.contexto import request_id_var
from app.infrastructure.observabilidade.logging import (
    REDIGIDO,
    FiltroRedacao,
    FormatadorJson,
    mascarar_email,
    redigir_texto,
    request_id_valido,
)


@pytest.fixture
def emitir() -> Iterator[object]:
    saida = io.StringIO()
    handler = logging.StreamHandler(saida)
    handler.addFilter(FiltroRedacao())
    handler.setFormatter(FormatadorJson())
    log = logging.getLogger("teste.redacao")
    log.handlers[:] = [handler]
    log.propagate = False
    log.setLevel(logging.DEBUG)

    def _emitir(msg: str, *args: object, **extra: object) -> dict[str, object]:
        saida.truncate(0)
        saida.seek(0)
        log.info(msg, *args, extra=extra or None)
        return dict(json.loads(saida.getvalue().strip().splitlines()[-1]))

    yield _emitir
    log.handlers.clear()


def test_linha_e_json_valido_com_utc_e_contexto(emitir) -> None:  # type: ignore[no-untyped-def]
    t1 = request_id_var.set("abc-12345678")
    try:
        linha = emitir("ola %s", "mundo", metodo="GET", rota="/comandas/{id}", status=200)
    finally:
        request_id_var.reset(t1)
    assert linha["msg"] == "ola mundo" and linha["nivel"] == "INFO"
    assert linha["request_id"] == "abc-12345678"
    assert linha["rota"] == "/comandas/{id}" and linha["status"] == 200
    assert str(linha["ts"]).endswith("+00:00")


@pytest.mark.parametrize(
    ("bruto", "esperado"),
    [
        ("abcdefgh", "abcdefgh"),
        ("a" * 64, "a" * 64),
        ("Req.id_1-2", "Req.id_1-2"),
        ("curto", None),  # menos de 8
        ("a" * 65, None),
        ("a" * 500, None),
        ("tem espaço aqui", None),
        ("quebra\nde-linha-aqui", None),
        ("cabeçalho-inválido", None),
        ("<script>alert1</script>", None),
        (None, None),
    ],
)
def test_request_id_so_aceita_o_padrao(bruto: str | None, esperado: str | None) -> None:
    assert request_id_valido(bruto) == esperado


@pytest.mark.parametrize(
    "texto",
    [
        "Authorization: Bearer abc.def.ghi",
        "refresh_token=segredo-do-token",
        "GET /health?hub.verify_token=meu-token-secreto&hub.mode=subscribe",
        '{"senha": "minha-senha-123"}',
        "api_key=AIzaSyAAAA",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.assinatura-aqui",
    ],
)
def test_redige_segredos_no_texto(texto: str) -> None:
    out = redigir_texto(texto)
    for segredo in ("abc.def.ghi", "segredo-do-token", "meu-token-secreto", "minha-senha-123"):
        assert segredo not in out
    assert "AIzaSyAAAA" not in out and "assinatura-aqui" not in out


def test_redige_campos_extras_email_e_numero(emitir) -> None:  # type: ignore[no-untyped-def]
    linha = emitir(
        "login de maria@acai.com falhou para 5511987651234",
        email="maria@acai.com",
        telefone="5511987651234",
        refresh_token="abc",
        senha="x",
        texto="quero um açaí secreto",
        authorization="Bearer abc",
        detalhe={"api_key": "k", "ok": 1},
    )
    bruto = json.dumps(linha)
    for proibido in ("maria@acai.com", "5511987651234", "açaí secreto", "Bearer abc"):
        assert proibido not in bruto
    assert linha["email"] == "m***@acai.com"
    assert linha["refresh_token"] == REDIGIDO and linha["senha"] == REDIGIDO
    assert linha["detalhe"] == {"api_key": REDIGIDO, "ok": 1}
    assert "1234" in str(linha["telefone"])  # mascarado, não apagado


def test_traceback_vai_para_o_log_redigido(emitir) -> None:  # type: ignore[no-untyped-def]
    saida = io.StringIO()
    handler = logging.StreamHandler(saida)
    handler.addFilter(FiltroRedacao())
    handler.setFormatter(FormatadorJson())
    log = logging.getLogger("teste.excecao")
    log.handlers[:] = [handler]
    log.propagate = False
    try:
        raise ValueError("falhou com senha=abc123")
    except ValueError:
        log.error("erro", exc_info=True)
    linha = json.loads(saida.getvalue())
    assert "ValueError" in linha["exc"] and "abc123" not in linha["exc"]


def test_mascarar_email() -> None:
    assert mascarar_email("maria@acai.com") == "m***@acai.com"
    assert mascarar_email("nao-e-email") == REDIGIDO
