import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import __version__
from .api import router
from .cloudflare import CloudflareClient
from .config import Settings
from .db import Database
from .errors import AppError, CloudflareError
from .service import DomainService

log = logging.getLogger("kylin_cloudflare_helper")


def create_app(settings: Settings | None = None, cf_client: CloudflareClient | None = None) -> FastAPI:
    settings = settings or Settings()
    if not settings.access_token_list:
        raise RuntimeError("ACCESS_TOKENS is not set; refusing to start without caller authentication")
    if cf_client is None and not (settings.cf_api_token and settings.cf_account_id):
        raise RuntimeError("CF_API_TOKEN and CF_ACCOUNT_ID must be set")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = Database(settings.database_path)
        cf = cf_client or CloudflareClient(
            settings.cf_api_token, settings.cf_account_id, settings.cf_api_base, settings.cf_timeout
        )
        app.state.service = DomainService(db, cf, settings)
        try:
            yield
        finally:
            if cf_client is None:
                await cf.aclose()
            db.close()

    app = FastAPI(title="Kylin Cloudflare Helper", version=__version__, lifespan=lifespan)
    app.state.settings = settings

    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError):
        body = {"error": {"code": exc.code, "message": exc.message}}
        if exc.details is not None:
            body["error"]["details"] = exc.details
        return JSONResponse(body, status_code=exc.status_code)

    @app.exception_handler(CloudflareError)
    async def _cf_error(_: Request, exc: CloudflareError):
        # Caller input problems (bad DNS record etc.) come back as 400; everything else is an upstream failure.
        code = 400 if exc.status_code == 400 else 404 if exc.status_code == 404 else 502
        log.warning("cloudflare error %s: %s", exc.status_code, exc)
        return JSONResponse(
            {"error": {"code": "CLOUDFLARE_ERROR", "message": str(exc), "details": exc.errors}},
            status_code=code,
        )

    @app.get("/healthz", tags=["meta"])
    def healthz():
        return {"status": "ok", "version": __version__}

    app.include_router(router)
    return app


def run() -> None:
    import uvicorn

    settings = Settings()
    logging.basicConfig(level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level=settings.log_level)
