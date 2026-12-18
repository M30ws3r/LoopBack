"""사용자 흐름: 가입 → 데모 프로젝트 → 정정본 분석 → 채택 → 같은 수정본 재수신 시 개입 안 함."""
from conftest import load


def test_full_flow(client):
    csrf = client.post("/api/auth/register", json={"email": "knit@example.test", "password": "correct-horse-battery",
                                                    "display_name": "모"}).json()["csrf"]
    H = {"X-CSRF-Token": csrf}
    pid = client.post("/api/demo/load", headers=H).json()["id"]
    r = client.post(f"/api/projects/{pid}/analyze", headers=H, json={"revision": load("pattern_v1.1.json")})
    body = r.json()
    assert r.status_code == 200 and body["report"]["decision"] == "intervene"
    assert "최초 영향 지점 84단" in body["message"] and "43단" in body["message"]

    r = client.post(f"/api/projects/{pid}/analyses/{body['analysis_id']}/adopt", headers=H,
                    json={"choices": {"back": "compensate"}})
    assert r.json()["version"] == "1.1"
    again = client.post(f"/api/projects/{pid}/analyze", headers=H, json={"revision": load("pattern_v1.1.json")}).json()
    assert again["report"]["decision"] == "silent"
    assert again["report"]["reasons"][0]["code"] == "DUPLICATE_REVISION"


def test_errata_text_parsing(client):
    csrf = client.post("/api/auth/register", json={"email": "k2@example.test", "password": "correct-horse-battery",
                                                    "display_name": "모"}).json()["csrf"]
    H = {"X-CSRF-Token": csrf}
    pid = client.post("/api/demo/load", headers=H).json()["id"]
    r = client.post(f"/api/projects/{pid}/parse-errata", headers=H,
                    json={"text": "[정정] M 사이즈 84단 2코 → 4코 줄이기로 수정합니다.", "new_version": "1.1"})
    assert r.status_code == 200 and len(r.json()["applied"]) == 2
    rep = client.post(f"/api/projects/{pid}/analyze", headers=H, json={"revision": r.json()["revision"]}).json()
    assert rep["report"]["decision"] == "intervene"
