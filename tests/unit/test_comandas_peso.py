"""Valor informado na venda por peso: validação do valor digitado pelo atendente."""

from decimal import Decimal

import pytest

from app.domain.comandas.regras import validar_valor_informado
from app.domain.exceptions import ValorInvalido

D = Decimal


@pytest.mark.parametrize("valor", ["0.01", "19.67", "45.00", "9999.99"])
def test_valor_valido(valor: str) -> None:
    assert validar_valor_informado(D(valor)) == D(valor)


@pytest.mark.parametrize("valor", ["0", "-1", "0.001", "10000.00", "NaN", "Infinity"])
def test_valor_invalido(valor: str) -> None:
    with pytest.raises(ValorInvalido):
        validar_valor_informado(D(valor))


def test_valor_nao_aceita_float() -> None:
    with pytest.raises(ValorInvalido):
        validar_valor_informado(19.67)  # type: ignore[arg-type]
