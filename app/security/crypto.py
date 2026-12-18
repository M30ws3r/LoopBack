"""개인정보 암호화 — 봉투 암호화(Envelope Encryption) + 블라인드 인덱스.

키 계층
  KEK (Key Encryption Key)   : 키링 파일/환경변수 또는 KMS 에서 온다. DB 에는 절대 저장하지 않는다.
  DEK (Data Encryption Key)  : 사용자마다 1개(32바이트 랜덤). KEK 로 감싸서(wrap) users.dek_wrapped 에 저장.
  BIDX key                   : 이메일 로그인 조회용 HMAC 키. KEK 와 분리.

암호화 방식: AES-256-GCM (인증 암호화). 96비트 랜덤 nonce.
AAD(추가 인증 데이터)에 '테이블:컬럼:행 ID' 를 넣어, 암호문을 다른 행/컬럼으로 옮겨 붙이면 복호화가 실패한다.

키 교체(rotation): 새 KEK 를 키링에 추가하고 active 로 지정 → rewrap_dek() 로 DEK 만 다시 감싼다.
데이터 본문은 다시 암호화할 필요가 없다. 기존 KEK 는 모든 DEK 가 옮겨진 뒤 키링에서 뺀다.

운영 환경에서는 KeyProvider 를 KMS(AWS KMS / GCP KMS / Vault Transit) 구현으로 바꿔 끼우면 된다.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PREFIX = "v1"


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode()


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s.encode())


class CryptoError(Exception):
    """복호화 실패 등. 메시지에 키나 평문을 담지 않는다."""


@dataclass
class Keyring:
    active_kek: str
    keks: dict[str, bytes]
    bidx_key: bytes

    @classmethod
    def load(cls, path: Path) -> "Keyring":
        raw = os.getenv("LOOPBACK_KEYRING")  # 컨테이너 배포 시 시크릿 매니저가 주입
        if raw:
            data = json.loads(base64.b64decode(raw))
        elif path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
        else:
            raise CryptoError("keyring not configured")
        keks = {k: _b64d(v) for k, v in data["keks"].items()}
        if data["active_kek"] not in keks or any(len(v) != 32 for v in keks.values()):
            raise CryptoError("invalid keyring")
        bidx = _b64d(data["blind_index_key"])
        if len(bidx) != 32:
            raise CryptoError("invalid keyring")
        return cls(data["active_kek"], keks, bidx)

    @staticmethod
    def generate() -> dict:
        return {"active_kek": "k1",
                "keks": {"k1": _b64e(AESGCM.generate_key(bit_length=256))},
                "blind_index_key": _b64e(secrets.token_bytes(32))}

    @staticmethod
    def rotate(data: dict) -> dict:
        n = max(int(k[1:]) for k in data["keks"]) + 1
        kid = f"k{n}"
        data["keks"][kid] = _b64e(AESGCM.generate_key(bit_length=256))
        data["active_kek"] = kid
        return data


class Crypto:
    def __init__(self, keyring: Keyring):
        self.kr = keyring

    # --- DEK 감싸기 / 풀기
    def new_wrapped_dek(self, user_id: str) -> tuple[str, str]:
        dek = AESGCM.generate_key(bit_length=256)
        return self._wrap(dek, user_id, self.kr.active_kek), self.kr.active_kek

    def _wrap(self, dek: bytes, user_id: str, kek_id: str) -> str:
        nonce = os.urandom(12)
        ct = AESGCM(self.kr.keks[kek_id]).encrypt(nonce, dek, f"dek:{user_id}:{kek_id}".encode())
        return f"{PREFIX}:{_b64e(nonce + ct)}"

    def unwrap_dek(self, wrapped: str, user_id: str, kek_id: str) -> bytes:
        try:
            ver, body = wrapped.split(":", 1)
            raw = _b64d(body)
            if ver != PREFIX or kek_id not in self.kr.keks:
                raise ValueError
            return AESGCM(self.kr.keks[kek_id]).decrypt(raw[:12], raw[12:], f"dek:{user_id}:{kek_id}".encode())
        except Exception as e:  # noqa: BLE001 — 원인 정보를 밖으로 내보내지 않는다
            raise CryptoError("unwrap failed") from e

    def rewrap_dek(self, wrapped: str, user_id: str, kek_id: str) -> tuple[str, str]:
        dek = self.unwrap_dek(wrapped, user_id, kek_id)
        return self._wrap(dek, user_id, self.kr.active_kek), self.kr.active_kek

    # --- 필드 암복호화
    @staticmethod
    def encrypt(dek: bytes, plaintext: str, aad: str) -> str:
        nonce = os.urandom(12)
        ct = AESGCM(dek).encrypt(nonce, plaintext.encode("utf-8"), aad.encode())
        return f"{PREFIX}:{_b64e(nonce + ct)}"

    @staticmethod
    def decrypt(dek: bytes, token: str, aad: str) -> str:
        try:
            ver, body = token.split(":", 1)
            if ver != PREFIX:
                raise ValueError
            raw = _b64d(body)
            return AESGCM(dek).decrypt(raw[:12], raw[12:], aad.encode()).decode("utf-8")
        except Exception as e:  # noqa: BLE001
            raise CryptoError("decrypt failed") from e

    # --- 블라인드 인덱스 (암호화된 이메일을 평문 없이 조회)
    def blind_index(self, value: str) -> str:
        norm = unicodedata.normalize("NFKC", value).strip().lower()
        return hmac.new(self.kr.bidx_key, norm.encode(), hashlib.sha256).hexdigest()

    def ip_fingerprint(self, ip: str) -> str:
        """감사 로그용. IP 원문 대신 키 HMAC 앞 16자리만 남긴다."""
        return hmac.new(self.kr.bidx_key, b"ip:" + ip.encode(), hashlib.sha256).hexdigest()[:16]
