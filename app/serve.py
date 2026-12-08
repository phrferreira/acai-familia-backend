"""Entrypoint da API em produção: `python -m app.serve`.

Lê o proxy confiável (`TRUSTED_PROXIES`) das configurações e o repassa ao uvicorn
(`--proxy-headers --forwarded-allow-ips=...`): só o `X-Forwarded-For` de proxy listado vale, para
o rate limit de login enxergar o IP real. Sem log de acesso do uvicorn (o nosso não loga query).
"""

import os

import uvicorn

from app.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=os.getenv("HOST", "0.0.0.0"),  # noqa: S104  # nosec B104 - dentro do container, atrás do proxy
        port=int(os.getenv("PORT", "8000")),
        proxy_headers=True,
        forwarded_allow_ips=settings.forwarded_allow_ips,
        access_log=False,
        log_config=None,  # o logging é configurado pela app (JSON, com redação)
        timeout_graceful_shutdown=int(settings.worker_shutdown_s),
    )


if __name__ == "__main__":
    main()
