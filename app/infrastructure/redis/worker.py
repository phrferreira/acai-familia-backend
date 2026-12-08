"""Lock da manutenção do worker em Redis."""

from redis.asyncio import Redis

from app.infrastructure.redis.cliente import tentar


class RedisLockManutencao:
    """`SET NX EX`: só um worker roda a manutenção por intervalo."""

    def __init__(self, cliente: Redis, prefixo: str) -> None:
        self._r = cliente
        self._chave = f"{prefixo}worker:manutencao"

    async def adquirir(self, ttl_s: int) -> bool:
        async def no_redis() -> bool:
            return bool(await self._r.set(self._chave, "1", nx=True, ex=ttl_s))

        async def sem_redis() -> bool:
            return False  # sem Redis não dá para garantir exclusão: pula este ciclo

        return await tentar("worker", no_redis, sem_redis)


class SemLockManutencao:
    async def adquirir(self, ttl_s: int) -> bool:
        return True
