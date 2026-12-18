"""의존성 없이 .env 를 읽는다. app.config 보다 먼저 import 해야 설정에 반영되므로 다른 모듈을 import 하지 않는다."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


ENV_FILES = (".env.local", ".env")  # 앞의 것이 우선 (.env.local 의 값이 .env 보다 먼저 적용)


def load_dotenv(path: Path | None = None) -> None:
    """.env.local 과 .env 를 읽는다. 이미 설정된 환경변수는 덮어쓰지 않는다.
    테스트는 LOOPBACK_NO_DOTENV=1 로 이 단계를 건너뛴다 (개인 키가 테스트 결과를 바꾸지 않게)."""
    if os.getenv("LOOPBACK_NO_DOTENV") == "1":
        return
    for p in ([path] if path else [ROOT / n for n in ENV_FILES]):
        _load_one(p)


def _load_one(path: Path) -> None:
    if not path.exists():
        return
    # utf-8-sig: 메모장이 붙이는 BOM 이 있어도 첫 줄 키 이름이 깨지지 않게
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
