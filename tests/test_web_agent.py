"""웹 화면의 Deep Agent 흐름: 승인 대기 → 중복 침묵 → 승인(복구안 변경)/거절. 스크립트 모델 사용(LLM 아님)."""
import pytest

from conftest import load


@pytest.fixture
def agent_client(client, monkeypatch):
    from app import web_agent
    from app.agent import deep
    from app.agent.dryrun import NAME, ScriptedPolicyModel

    monkeypatch.setattr(web_agent, "model_name", lambda: "dry-run")
    monkeypatch.setattr(deep, "get_model", lambda name=None: (ScriptedPolicyModel(), NAME))
    return client


def setup(c, email):
    csrf = c.post("/api/auth/register", json={"email": email, "password": "correct-horse-battery",
                                               "display_name": "모"}).json()["csrf"]
    H = {"X-CSRF-Token": csrf}
    return H, c.post("/api/demo/load", headers=H).json()["id"]


def test_pending_then_duplicate_silent_then_edit_approve(agent_client):
    c = agent_client
    H, pid = setup(c, "w1@example.test")
    r = c.post(f"/api/projects/{pid}/analyze", headers=H, json={"revision": load("pattern_v1.1.json")}).json()
    assert r["decision"] == "intervene" and r["pending_approval"]["choices"] == {"back": "compensate"}
    again = c.post(f"/api/projects/{pid}/analyze", headers=H, json={"revision": load("pattern_v1.1.json")}).json()
    assert again["decision"] == "silent" and again["pending_approval"] is None   # 이미 알린 수정본

    ok = c.post(f"/api/projects/{pid}/analyses/{r['analysis_id']}/adopt", headers=H,
                json={"choices": {"back": "lifeline"}}).json()
    assert ok["ok"] and ok["version"] == "1.1"
    proj = c.get(f"/api/projects/{pid}").json()
    assert proj["worklog"]["progress"]["back"] == 80                              # 사용자가 바꾼 라이프라인 복귀가 적용됨
    trace = c.get(f"/api/projects/{pid}/analyses/{r['analysis_id']}/trace").json()
    assert trace["approvals"][0]["decision"] == "edit" and trace["final"]["action"] == "adopted"


def test_reject_keeps_worklog_and_silences_resend(agent_client):
    c = agent_client
    H, pid = setup(c, "w2@example.test")
    before = c.get(f"/api/projects/{pid}").json()["worklog"]
    r = c.post(f"/api/projects/{pid}/analyze", headers=H, json={"revision": load("pattern_v1.1.json")}).json()
    c.post(f"/api/projects/{pid}/analyses/{r['analysis_id']}/reject", headers=H, json={"message": "나중에 볼게요"})
    assert c.get(f"/api/projects/{pid}").json()["worklog"] == before
    again = c.post(f"/api/projects/{pid}/analyze", headers=H, json={"revision": load("pattern_v1.1.json")}).json()
    assert again["decision"] == "silent"
    trace = c.get(f"/api/projects/{pid}/analyses/{again['analysis_id']}/trace").json()
    assert trace["final"]["reason_code"] == "USER_REJECTED_BEFORE"


def test_vague_notice_holds(agent_client):
    c = agent_client
    H, pid = setup(c, "w3@example.test")
    r = c.post(f"/api/projects/{pid}/analyze", headers=H,
               json={"notice_text": "M 사이즈 소매 쪽 오류가 있어요. 곧 수정본 올릴게요."}).json()
    assert r["decision"] == "hold" and r["report"] is None


def test_other_users_pending_session_cannot_be_approved(agent_client):
    c = agent_client
    H, pid = setup(c, "owner2@example.test")
    r = c.post(f"/api/projects/{pid}/analyze", headers=H, json={"revision": load("pattern_v1.1.json")}).json()
    c.cookies.clear()
    H2, _ = setup(c, "attacker2@example.test")
    assert c.post(f"/api/projects/{pid}/analyses/{r['analysis_id']}/adopt", headers=H2,
                  json={"choices": {}}).status_code == 404


def test_document_upload_flow(agent_client):
    from conftest import ROOT
    c = agent_client
    H, pid = setup(c, "doc1@example.test")
    png = (ROOT / "samples/docs/pattern_v1.1.png").read_bytes()
    r = c.post(f"/api/projects/{pid}/documents", headers={**H, "Content-Type": "application/octet-stream",
                                                           "X-Filename": "pattern_v1.1.png"}, content=png).json()
    assert r["ok"] and r["extraction"]["checked_counts"] == 18
    a = c.post(f"/api/projects/{pid}/analyze", headers=H, json={"document_id": r["document_id"]}).json()
    assert a["decision"] == "intervene" and a["pending_approval"]


def test_document_upload_rejects_non_image_and_bad_count_holds(agent_client):
    from conftest import ROOT
    c = agent_client
    H, pid = setup(c, "doc2@example.test")
    bad = c.post(f"/api/projects/{pid}/documents", headers={**H, "Content-Type": "application/octet-stream"},
                 content=b"<svg onload=alert(1)>")
    assert bad.status_code == 422 and "<svg" not in bad.text
    png = (ROOT / "samples/docs/pattern_v1.1_badcount.png").read_bytes()
    r = c.post(f"/api/projects/{pid}/documents", headers={**H, "Content-Type": "application/octet-stream"},
               content=png).json()
    assert not r["ok"]
    a = c.post(f"/api/projects/{pid}/analyze", headers=H, json={"document_id": r["document_id"]}).json()
    assert a["decision"] == "hold"


def test_other_users_document_id_is_not_usable(agent_client):
    from conftest import ROOT
    c = agent_client
    H, pid = setup(c, "doc3@example.test")
    png = (ROOT / "samples/docs/pattern_v1.1.png").read_bytes()
    did = c.post(f"/api/projects/{pid}/documents", headers={**H, "Content-Type": "application/octet-stream"},
                 content=png).json()["document_id"]
    c.cookies.clear()
    H2, pid2 = setup(c, "doc4@example.test")
    assert c.post(f"/api/projects/{pid2}/analyze", headers=H2, json={"document_id": did}).status_code == 404


def test_upload_size_limit_only_on_document_path(agent_client):
    c = agent_client
    H, pid = setup(c, "doc5@example.test")
    big = b"\x89PNG\r\n\x1a\n" + b"0" * (11 * 1024 * 1024)
    assert c.post(f"/api/projects/{pid}/documents", headers={**H, "Content-Type": "application/octet-stream"},
                  content=big).status_code == 413
    assert c.post("/api/auth/login", content=b"x" * (300 * 1024),
                  headers={"Content-Type": "application/json"}).status_code == 413
