"""인증 — bcrypt 비밀번호 해시, 서버측 세션, CSRF 토큰, 로그인 시도 제한."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections import deque

import bcrypt

BCRYPT_ROUNDS = 12
SESSION_COOKIE = "__Host-lb_session"  # __Host- 접두사: Secure + Path=/ + Domain 없음 강제
# 존재하지 않는 계정으로 로그인해도 같은 시간이 걸리게 하는 더미 해시 (계정 열거 방지)
_DUMMY_HASH = bcrypt.hashpw(b"loopback-dummy-password", bcrypt.gensalt(BCRYPT_ROUNDS))


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(BCRYPT_ROUNDS)).decode()


def verify_password(password: str, pw_hash: str | None) -> bool:
    target = pw_hash.encode() if pw_hash else _DUMMY_HASH
    ok = bcrypt.checkpw(password.encode("utf-8"), target)
    return ok and pw_hash is not None


def new_session_token() -> tuple[str, str]:
    """(쿠키에 줄 원문 토큰, DB 에 저장할 SHA-256 해시). DB 가 유출돼도 세션을 탈취할 수 없다."""
    token = secrets.token_urlsafe(32)
    return token, token_hash(token)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_csrf() -> str:
    return secrets.token_urlsafe(32)


def csrf_ok(expected: str, given: str | None) -> bool:
    return bool(given) and hmac.compare_digest(expected, given)


class RateLimiter:
    """키(IP·계정)별 슬라이딩 윈도우. 단일 프로세스 데모용 — 다중 인스턴스면 Redis 로 교체."""

    def __init__(self, limit: int, window_s: int):
        self.limit, self.window = limit, window_s
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            if len(self._hits) > 50_000:  # 메모리 상한
                self._hits.clear()
            return True
