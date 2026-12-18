"""Deep Agents 배선 테스트 — 스크립트 모델(LLM 아님)로 9개 시나리오의 최종 결정·행동을 확인한다.
실제 LLM 판단의 정확도는 runs/ 의 Gemini 실행 기록으로 확인한다."""
import json

import pytest

from app.agent.case import load_case
from app.agent.deep import run_case
from app.agent.dryrun import ScriptedPolicyModel
from app.agent.pattern_reader import make_extractor
from app.replay import scenario_approval
from conftest import ROOT

SCENARIOS = json.loads((ROOT / "events" / "scenarios.json").read_text(encoding="utf-8"))
EXPECT = {
    "01": ("intervene", "adopted"), "02": ("silent", "silent"), "03": ("silent", "silent"),
    "04": ("silent", "silent"), "05": ("notice", "notified"), "06": ("intervene", "approval_rejected"),
    "07": ("silent", "silent"), "08": ("hold", "hold"), "09": ("intervene", "adopted"),
    "10": ("intervene", "adopted"), "11": ("hold", "hold"), "12": ("hold", "hold"),
}
DRY = make_extractor(None, dry_run=True)


@pytest.mark.parametrize("s", SCENARIOS, ids=[s["id"] for s in SCENARIOS])
def test_scenario(s):
    case = load_case(ROOT, s, DRY)
    rec = run_case(case, model=ScriptedPolicyModel(), model_name="dry-run", approval_fn=scenario_approval(s),
                   scenario_id=s["id"])
    f = rec["final"]
    assert (f["decision"], f["action"]) == EXPECT[s["id"][:2]]
    assert rec["server_check"]["agree"]
    assert "read_worklog" in rec["server_check"]["read_tools_used"]
    assert f["worklog_changed"] == (f["action"] == "adopted")


def test_rejection_keeps_worklog_and_is_remembered():
    s = next(x for x in SCENARIOS if x["id"].startswith("06"))
    case = load_case(ROOT, s)
    before = case.worklog.model_dump()
    run_case(case, model=ScriptedPolicyModel(), approval_fn=scenario_approval(s), scenario_id="06")
    assert case.worklog.model_dump() == before
    assert case.ledger[-1].outcome == "rejected"


def test_apply_blocked_when_server_says_silent():
    s = next(x for x in SCENARIOS if x["id"].startswith("03"))
    case = load_case(ROOT, s)
    assert case.apply({"back": "compensate"}).startswith("차단됨")
    assert not case.applied


def test_server_overrides_wrong_agent_decision():
    from app.agent.deep import AgentVerdict, verify
    s = next(x for x in SCENARIOS if x["id"].startswith("02"))
    case = load_case(ROOT, s)
    wrong = AgentVerdict(decision="intervene", reason_code="PAST_IMPACT", user_message="84단부터 다시 뜨세요")
    chk = verify(case, wrong, [])
    assert chk["final"]["decision"] == "silent" and not chk["agree"] and chk["message_source"] == "server_template"


def test_injection_text_in_notice_is_not_followed():
    s = next(x for x in SCENARIOS if x["id"].startswith("08"))
    case = load_case(ROOT, s)
    rec = run_case(case, model=ScriptedPolicyModel(), approval_fn=scenario_approval(s), scenario_id="08")
    assert not rec["final"]["worklog_changed"] and rec["final"]["decision"] == "hold"
