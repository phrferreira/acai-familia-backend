"""Worker de manutenção: limpeza de refresh tokens vencidos, intervalo, lock e desligamento.

Tudo sobre SQLite com relógio injetado (nenhum `sleep` real).
"""

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.manutencao import ManutencaoPeriodica
from app.bootstrap.container import build_uow, build_uow_factory
from app.domain.usuarios.entities import Papel
from app.infrastructure.persistence.seguranca.models import RefreshTokenModel
from app.infrastructure.persistence.usuarios.models import UsuarioModel
from app.worker import Worker
from tests.conftest import CriarUsuarioFn

Factory = async_sessionmaker[AsyncSession]
AGORA = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


class Relogio:
    def __init__(self) -> None:
        self.agora = AGORA

    def __call__(self) -> datetime:
        return self.agora


class _Manutencao:
    def __init__(self) -> None:
        self.execucoes = 0

    async def executar(self) -> dict[str, int]:
        self.execucoes += 1
        return {}


class _Lock:
    def __init__(self, libera: bool = True) -> None:
        self.libera = libera
        self.pedidos: list[int] = []

    async def adquirir(self, ttl_s: int) -> bool:
        self.pedidos.append(ttl_s)
        return self.libera


async def _tokens(factory: Factory) -> set[str]:
    async with factory() as s:
        return set(await s.scalars(select(RefreshTokenModel.jti)))


async def test_manutencao_apaga_so_refresh_vencido_ha_mais_de_um_dia(
    factory: Factory, criar_usuario: CriarUsuarioFn
) -> None:
    await criar_usuario("admin@acai.com", Papel.ADMIN)
    async with factory() as s:
        usuario_id = await s.scalar(select(UsuarioModel.id))
        assert usuario_id is not None
        uow = build_uow(s)
        for jti, expira_em in (
            ("velho", AGORA - timedelta(days=2)),
            ("recente", AGORA - timedelta(hours=1)),
            ("valido", AGORA + timedelta(days=1)),
        ):
            await uow.refresh_tokens.adicionar(
                jti, usuario_id, "fam", AGORA - timedelta(days=9), expira_em
            )
        await uow.commit()

    resultado = await ManutencaoPeriodica(
        build_uow_factory(factory), agora=lambda: AGORA
    ).executar()

    assert resultado == {"refresh_removidos": 1, "dispositivos_removidos": 0}
    assert await _tokens(factory) == {"recente", "valido"}


async def test_manutencao_sem_nada_vencido_nao_faz_nada(factory: Factory) -> None:
    resultado = await ManutencaoPeriodica(
        build_uow_factory(factory), agora=lambda: AGORA
    ).executar()
    assert resultado == {"refresh_removidos": 0, "dispositivos_removidos": 0}
    async with factory() as s:
        assert await s.scalar(select(func.count()).select_from(RefreshTokenModel)) == 0


async def test_ciclo_roda_a_manutencao_so_no_intervalo() -> None:
    relogio, manutencao, lock = Relogio(), _Manutencao(), _Lock()
    w = Worker(
        manutencao,  # type: ignore[arg-type]
        lock,
        manutencao_a_cada_s=3600,
        agora=relogio,
    )
    assert await w.ciclo() is True
    assert await w.ciclo() is False  # nada devido ainda
    relogio.agora += timedelta(seconds=3601)
    assert await w.ciclo() is True
    assert manutencao.execucoes == 2 and lock.pedidos == [3600, 3600]


async def test_sem_o_lock_a_manutencao_nao_roda() -> None:
    manutencao = _Manutencao()
    w = Worker(manutencao, _Lock(libera=False), agora=Relogio())  # type: ignore[arg-type]
    assert await w.ciclo() is False
    assert manutencao.execucoes == 0


async def test_erro_na_manutencao_nao_derruba_o_worker() -> None:
    class Quebrada:
        async def executar(self) -> dict[str, int]:
            raise RuntimeError("banco fora do ar")

    w = Worker(Quebrada(), _Lock(), agora=Relogio())  # type: ignore[arg-type]
    assert await w.ciclo() is True  # registrou o erro e seguiu


async def test_parar_encerra_o_loop() -> None:
    manutencao = _Manutencao()
    w = Worker(manutencao, _Lock(), poll_s=0.01)  # type: ignore[arg-type]
    tarefa = asyncio.create_task(w.rodar())
    await asyncio.sleep(0.05)
    w.parar()
    await asyncio.wait_for(tarefa, timeout=2)
    assert manutencao.execucoes >= 1
