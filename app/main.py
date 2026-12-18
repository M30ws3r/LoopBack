"""FastAPI 앱 조립 — 보안 미들웨어, CORS, 일반화된 에러 응답, 정적 웹앱(PWA) 서빙."""
from __future__ import annotations

import logging
import re
import uuid
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api import router
from .config import ROOT, Settings, settings as default_settings
from .db import DB
from .security.crypto import Crypto, Keyring

log = logging.getLogger("loopback")

# 도안 문서 업로드 경로만 큰 본문(10MB)을 허용한다. 나머지는 256KB.
UPLOAD_PATH = re.compile(r"^/api/projects/[0-9a-f-]{36}/documents$")
UPLOAD_LIMIT = 10 * 1024 * 1024 + 4096


def body_limit_for(path: str, default: int) -> int:
    return UPLOAD_LIMIT if UPLOAD_PATH.match(path) else default

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; manifest-src 'self'; worker-src 'self'; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; "
       "upgrade-insecure-requests")

GENERIC = {400: "요청을 처리할 수 없습니다.", 401: "로그인이 필요합니다.", 403: "허용되지 않은 요청입니다.",
           404: "찾을 수 없습니다.", 405: "허용되지 않은 요청입니다.", 413: "요청이 너무 큽니다.",
           422: "입력값이 올바르지 않습니다.", 429: "요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.",
           500: "일시적인 오류가 발생했습니다."}


def create_app(settings: Settings = default_settings, db: DB | None = None, crypto: Crypto | None = None) -> FastAPI:
    app = FastAPI(title="LoopBack", docs_url=None if settings.is_prod else "/api/docs",
                  redoc_url=None, openapi_url=None if settings.is_prod else "/api/openapi.json")
    app.state.settings = settings
    app.state.db = db or DB(settings.db_path)
    app.state.crypto = crypto or Crypto(Keyring.load(settings.keyring_file))

    # --- 보안 헤더 + 요청 크기 제한 + Origin 검사
    @app.middleware("http")
    async def security_layer(request: Request, call_next):
        request.state.rid = uuid.uuid4().hex[:12]
        length = request.headers.get("content-length")
        if length and (not length.isdigit() or int(length) > body_limit_for(request.url.path, settings.max_body_bytes)):
            return _err(413, request)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin:
                same = f"https://{request.headers.get('host', '')}"
                if origin != same and origin not in settings.allowed_origins:
                    return _err(403, request)
        response = await call_next(request)
        h = response.headers
        h["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        h["Content-Security-Policy"] = CSP
        h["X-Content-Type-Options"] = "nosniff"
        h["X-Frame-Options"] = "DENY"
        h["Referrer-Policy"] = "no-referrer"
        h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
        h["Cross-Origin-Opener-Policy"] = "same-origin"
        h["Cross-Origin-Resource-Policy"] = "same-origin"
        if request.url.path.startswith("/api"):
            h["Cache-Control"] = "no-store"
        if "server" in h:
            del h["server"]
        return response

    # 미들웨어는 나중에 추가한 것이 바깥쪽. CORS 를 가장 바깥에 둔다.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,      # '*' 금지 — config 에서 검증
        allow_credentials=True,                       # 인증 쿠키 허용
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
        max_age=600,
    )

    # --- 에러: 기술 정보(스택, SQL, 경로, 입력값)를 응답에 담지 않는다
    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        fields = sorted({".".join(str(x) for x in e["loc"][1:3]) for e in exc.errors()})[:10]
        return JSONResponse({"error": GENERIC[422], "fields": fields, "request_id": request.state.rid},
                            status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        # detail 은 우리가 직접 쓴 한국어 안내문일 때만 노출
        msg = exc.detail if isinstance(exc.detail, str) and exc.detail and not exc.detail.isascii() \
            else GENERIC.get(exc.status_code, GENERIC[400])
        return _err(exc.status_code, request, msg)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        log.exception("unhandled error rid=%s path=%s", getattr(request.state, "rid", "-"), request.url.path)
        return _err(500, request)

    app.add_middleware(BodyLimit, limit=settings.max_body_bytes)
    app.include_router(router)
    app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
    return app


class BodyLimit:
    """Content-Length 가 없는 chunked 요청도 실제로 받은 바이트 수로 제한한다.
    본문을 상한까지만 먼저 읽고(최대 256KB), 넘으면 앱에 넘기기 전에 413 으로 끊는다."""

    def __init__(self, app, limit: int):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            return await self.app(scope, receive, send)
        chunks, size, more = [], 0, True
        while more:
            msg = await receive()
            if msg["type"] != "http.request":
                return
            body = msg.get("body", b"")
            size += len(body)
            if size > body_limit_for(scope.get("path", ""), self.limit):
                return await JSONResponse({"error": GENERIC[413]}, status_code=413)(scope, receive, send)
            chunks.append(body)
            more = msg.get("more_body", False)
        data, sent = b"".join(chunks), False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": data, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


def _err(status: int, request: Request, msg: str | None = None) -> JSONResponse:
    return JSONResponse({"error": msg or GENERIC.get(status, GENERIC[400]),
                         "request_id": getattr(request.state, "rid", None)}, status_code=status)
