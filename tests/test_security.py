"""보안 통제 테스트 — OWASP Top 10:2025 항목별로 최소 한 개씩."""
import json

import pytest

from app.config import _origins
from app.security.auth import hash_password, verify_password
from app.security.crypto import Crypto, CryptoError, Keyring
from conftest import load

PW = "correct-horse-battery"


def signup(c, email="user1@example.test", name="뜨개러"):
    r = c.post("/api/auth/register", json={"email": email, "password": PW, "display_name": name})
    assert r.status_code == 201, r.text
    return r.json()["csrf"]


# A04 암호화 실패 ----------------------------------------------------------
def test_field_encryption_roundtrip_and_aad_binding():
    c = Crypto(Keyring(**{"active_kek": "k1", "keks": {"k1": b"\x01" * 32}, "bidx_key": b"\x02" * 32}))
    wrapped, kid = c.new_wrapped_dek("u1")
    dek = c.unwrap_dek(wrapped, "u1", kid)
    tok = c.encrypt(dek, "비밀 메모", "projects:worklog:p1")
    assert c.decrypt(dek, tok, "projects:worklog:p1") == "비밀 메모"
    with pytest.raises(CryptoError):        # 다른 행으로 옮겨 붙인 암호문
        c.decrypt(dek, tok, "projects:worklog:p2")
    with pytest.raises(CryptoError):        # 다른 사용자의 DEK 로 위장
        c.unwrap_dek(wrapped, "u2", kid)
    bad = tok[:-4] + ("AAAA" if not tok.endswith("AAAA") else "BBBB")
    with pytest.raises(CryptoError):        # 변조
        c.decrypt(dek, bad, "projects:worklog:p1")


def test_key_rotation_rewrap_keeps_data():
    data = Keyring.generate()
    c1 = Crypto(Keyring(data["active_kek"], {k: __import__("base64").urlsafe_b64decode(v) for k, v in data["keks"].items()},
                        b"\x00" * 32))
    wrapped, kid = c1.new_wrapped_dek("u1")
    dek = c1.unwrap_dek(wrapped, "u1", kid)
    tok = c1.encrypt(dek, "hello", "a")
    data = Keyring.rotate(data)
    import base64
    c2 = Crypto(Keyring(data["active_kek"], {k: base64.urlsafe_b64decode(v) for k, v in data["keks"].items()}, b"\x00" * 32))
    w2, k2 = c2.rewrap_dek(wrapped, "u1", kid)
    assert k2 == "k2" and c2.decrypt(c2.unwrap_dek(w2, "u1", k2), tok, "a") == "hello"


def test_db_holds_no_plaintext_pii(client):
    signup(client, "secret.person@example.test", "홍길동")
    csrf = client.get("/api/me").json()["csrf"]
    client.post("/api/demo/load", headers={"X-CSRF-Token": csrf})
    db = client.app.state.db
    dump = json.dumps([dict(r) for t in ("users", "projects") for r in db.all(f"SELECT * FROM {t}")], ensure_ascii=False)
    assert "secret.person" not in dump and "홍길동" not in dump and "봄결" not in dump and '"progress"' not in dump
    # 작업 진행 단수(126)가 평문 숫자로 남지 않았는지. 암호문(base64)·시각 속에 우연히 섞인 '126' 은 제외한다.
    import re
    assert not re.search(r"(?<![0-9A-Za-z_\-])126(?![0-9A-Za-z_\-])", dump)


# A07 인증 실패 ------------------------------------------------------------
def test_bcrypt_hash():
    h = hash_password(PW)
    assert h.startswith("$2b$12$") and verify_password(PW, h) and not verify_password("wrong", h)
    assert not verify_password(PW, None)


def test_login_generic_error_and_rate_limit(client):
    signup(client)
    client.cookies.clear()
    r1 = client.post("/api/auth/login", json={"email": "user1@example.test", "password": "wrong-password"})
    r2 = client.post("/api/auth/login", json={"email": "nobody@example.test", "password": "wrong-password"})
    assert r1.status_code == r2.status_code == 401 and r1.json()["error"] == r2.json()["error"]
    codes = [client.post("/api/auth/login", json={"email": "user1@example.test", "password": "x"}).status_code
             for _ in range(5)]
    assert 429 in codes


def test_session_cookie_flags(client):
    r = client.post("/api/auth/register", json={"email": "a@example.test", "password": PW, "display_name": "a"})
    sc = r.headers["set-cookie"].lower()
    assert "__host-lb_session=" in sc and "httponly" in sc and "secure" in sc and "samesite=strict" in sc


def test_password_over_72_bytes_rejected(client):
    r = client.post("/api/auth/register", json={"email": "b@example.test", "password": "가" * 30, "display_name": "b"})
    assert r.status_code == 422


# A01 접근 제어 ------------------------------------------------------------
def test_idor_other_users_project_is_404(client):
    csrf = signup(client, "owner@example.test")
    pid = client.post("/api/demo/load", headers={"X-CSRF-Token": csrf}).json()["id"]
    client.cookies.clear()
    signup(client, "attacker@example.test")
    assert client.get(f"/api/projects/{pid}").status_code == 404


def test_csrf_required_for_state_change(client):
    signup(client)
    assert client.post("/api/demo/load").status_code == 403
    assert client.post("/api/demo/load", headers={"X-CSRF-Token": "forged"}).status_code == 403


def test_foreign_origin_rejected(client):
    r = client.post("/api/auth/login", headers={"Origin": "https://evil.example"},
                    json={"email": "a@example.test", "password": "x"})
    assert r.status_code == 403


# A02 보안 설정 오류 -------------------------------------------------------
def test_cors_config_refuses_wildcard_and_http():
    for bad in ("*", "http://myapp.com", "https://myapp.com/path"):
        with pytest.raises(ValueError):
            _origins(bad)
    assert _origins("https://myapp.com") == ["https://myapp.com"]


def test_cors_allows_only_configured_origin_with_credentials(client):
    ok = client.options("/api/me", headers={"Origin": "https://myapp.com", "Access-Control-Request-Method": "GET"})
    assert ok.headers["access-control-allow-origin"] == "https://myapp.com"
    assert ok.headers["access-control-allow-credentials"] == "true"
    bad = client.options("/api/me", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in bad.headers


def test_security_headers(client):
    h = client.get("/").headers
    assert "max-age" in h["strict-transport-security"]
    assert "default-src 'self'" in h["content-security-policy"] and "frame-ancestors 'none'" in h["content-security-policy"]
    assert h["x-content-type-options"] == "nosniff"


# A05 인젝션 / A10 예외 처리 ------------------------------------------------
def test_sql_injection_payload_is_just_data(client):
    r = client.post("/api/auth/login", json={"email": "a@b.cd' OR '1'='1", "password": "x"})
    assert r.status_code == 422 and "OR" not in r.text   # 입력값을 응답에 되돌려주지 않음


def test_html_in_text_is_stripped(client):
    csrf = signup(client)
    p, w = load("pattern_v1.0.json"), load("worklog_M_126.json")
    p["title"] = "<img src=x onerror=alert(1)>봄결"
    r = client.post("/api/projects", headers={"X-CSRF-Token": csrf}, json={"title": "<script>x</script>제목", "pattern": p, "worklog": w})
    proj = client.get(f"/api/projects/{r.json()['id']}").json()
    assert "<" not in proj["title"] and "onerror" not in proj["pattern"]["title"]


def test_errors_do_not_leak_internals(client):
    r = client.get("/api/projects/not-a-uuid")
    assert r.status_code in (401, 422) and "Traceback" not in r.text and "sqlite" not in r.text.lower()
    r = client.post("/api/auth/login", content=b"{bad json", headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and "JSONDecodeError" not in r.text


def test_body_size_limit(client):
    r = client.post("/api/auth/login", content=b"x" * (300 * 1024), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_chunked_body_without_length_is_limited(client):
    def gen():
        for _ in range(40):
            yield b"x" * 10_000
    r = client.post("/api/auth/login", content=gen(), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_default_hosts_exclude_testserver():
    from app.config import Settings
    assert "testserver" not in Settings().allowed_hosts
