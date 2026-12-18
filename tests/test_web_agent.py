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
