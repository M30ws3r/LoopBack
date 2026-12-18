"""환경변수 기반 설정. 비밀값은 코드·저장소에 두지 않는다(.env, .secrets 는 .gitignore)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent


def _origins(raw: str) -> list[str]:
    out = []
    for o in (x.strip().rstrip("/") for x in raw.split(",")):
        if not o:
            continue
        u = urlparse(o)
        # '*' 와 http 출처는 허용하지 않는다 (자격증명 쿠키 + 와일드카드 조합 금지)
        if o == "*" or u.scheme != "https" or not u.netloc or u.path or u.query:
            raise ValueError(f"허용되지 않는 CORS 출처 설정: {o!r} (https://도메인 형식만 가능)")
        out.append(o)
    return out


@dataclass(frozen=True)
class Settings:
    env: str = field(default_factory=lambda: os.getenv("LOOPBACK_ENV", "dev"))
    # 기본값은 요청대로 https://myapp.com 하나. 실제 배포 도메인으로 바꿔서 쓴다.
    allowed_origins: list[str] = field(
        default_factory=lambda: _origins(os.getenv("LOOPBACK_ALLOWED_ORIGINS", "https://myapp.com")))
    allowed_hosts: list[str] = field(
        default_factory=lambda: [h.strip() for h in os.getenv(
            "LOOPBACK_ALLOWED_HOSTS", "localhost,127.0.0.1,myapp.com").split(",") if h.strip()])
    db_path: Path = field(default_factory=lambda: Path(os.getenv("LOOPBACK_DB", ROOT / "data" / "loopback.db")))
    keyring_file: Path = field(
        default_factory=lambda: Path(os.getenv("LOOPBACK_KEYRING_FILE", ROOT / ".secrets" / "keyring.json")))
    tls_cert: Path = field(default_factory=lambda: Path(os.getenv("LOOPBACK_TLS_CERT", ROOT / "certs" / "dev-cert.pem")))
    tls_key: Path = field(default_factory=lambda: Path(os.getenv("LOOPBACK_TLS_KEY", ROOT / "certs" / "dev-key.pem")))
    session_ttl_seconds: int = field(default_factory=lambda: int(os.getenv("LOOPBACK_SESSION_TTL", "43200")))
    max_body_bytes: int = 256 * 1024
    llm_model: str | None = field(default_factory=lambda: os.getenv("LOOPBACK_LLM_MODEL") or None)

    @property
    def is_prod(self) -> bool:
        return self.env == "prod"


settings = Settings()
