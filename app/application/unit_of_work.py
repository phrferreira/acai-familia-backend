from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Protocol

from app.application.caixa.ports import CaixaRepository
from app.application.cardapio.ports import CardapioRepository
from app.application.comandas.ports import ComandaRepository
from app.application.dispositivos.ports import DispositivoRepository
from app.application.estoque.ports import EstoqueRepository, FichaTecnicaRepository
from app.application.financeiro.ports import FinanceiroRepository
from app.application.seguranca.ports import RefreshTokenRepository
from app.application.shared.ports import Auditoria
from app.application.usuarios.ports import UsuarioRepository


class UnitOfWork(Protocol):
    """Uma transação. Todos os repositórios expostos compartilham a mesma sessão,
    então `commit()` confirma (ou o descarte desfaz) tudo de uma vez.

    Novos módulos entram aqui como atributos, e é isso que permite ao fechamento de
    comanda alterar estoque, caixa e comanda numa única transação.
    """

    @property
    def usuarios(self) -> UsuarioRepository: ...

    @property
    def cardapio(self) -> CardapioRepository: ...

    @property
    def comandas(self) -> ComandaRepository: ...

    @property
    def estoque(self) -> EstoqueRepository: ...

    @property
    def ficha_tecnica(self) -> FichaTecnicaRepository: ...

    @property
    def caixa(self) -> CaixaRepository: ...

    @property
    def financeiro(self) -> FinanceiroRepository: ...

    @property
    def refresh_tokens(self) -> RefreshTokenRepository: ...

    @property
    def dispositivos(self) -> DispositivoRepository: ...

    @property
    def auditoria(self) -> Auditoria: ...

    async def commit(self) -> None: ...
    async def rollback(self) -> None: ...


# Abre uma UoW (e a sessão por trás) e a fecha ao sair: o worker e os avisos abrem uma por uso.
UowFactory = Callable[[], AbstractAsyncContextManager[UnitOfWork]]
