import json
import os
import sys
from pathlib import Path

# 테스트는 개인 .env / .env.local 과 셸의 LLM 설정을 쓰지 않는다 (키 없이 누구나 같은 결과)
os.environ["LOOPBACK_NO_DOTENV"] = "1"
for _k in ("GOOGLE_API_KEY", "LOOPBACK_LLM_MODEL", "LOOPBACK_DRY_RUN", "LANGSMITH_TRACING"):
    os.environ.pop(_k, None)

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.engine.model import Pattern, WorkLog  # noqa: E402


def load(name: str) -> dict:
    return json.loads((ROOT / "samples" / name).read_text(encoding="utf-8"))


@pytest.fixture
def v10():
    return Pattern(**load("pattern_v1.0.json"))


@pytest.fixture
def v11():
    return Pattern(**load("pattern_v1.1.json"))


@pytest.fixture
def log():
    return WorkLog(**load("worklog_M_126.json"))


@pytest.fixture
def client(tmp_path):
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.db import DB
    from app.main import create_app
    from app.security.crypto import Crypto, Keyring

    data = Keyring.generate()
    kr = tmp_path / "kr.json"
    kr.write_text(json.dumps(data))
    s = Settings(db_path=tmp_path / "t.db", keyring_file=kr, allowed_hosts=["testserver"])
    app = create_app(s, DB(":memory:"), Crypto(Keyring.load(kr)))
    # 레이트리미터는 모듈 전역이라 테스트마다 비운다
    from app import api
    for lim in (api.login_limiter, api.register_limiter, api.analyze_limiter):
        lim._hits.clear()
    return TestClient(app, base_url="https://testserver")
