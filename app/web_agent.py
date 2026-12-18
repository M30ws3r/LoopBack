"""웹 화면용 Deep Agent 연결.

웹에서는 '승인 대기'가 HTTP 요청 사이에 걸친다. 분석 요청에서 에이전트를 실행하다 승인 지점에서 멈추면
세션을 메모리에 잠시 보관하고, 사용자가 [승인하고 채택] / [거절] 을 누르면 이어서 실행한다.
서버를 재시작하면 대기 중 세션은 사라지고, 그때는 사용자의 버튼 클릭(명시적 승인)으로 결정론 엔진이 직접 적용한다.

실행 기록에는 개인 작업일지가 들어 있으므로 디스크 파일로 남기지 않고, DB 에 사용자 키로 암호화해 저장한다.
"""
from __future__ import annotations

import os
import threading
import time

from .agent.case import Case, Event, LedgerEntry, now_iso
from .engine.model import Pattern, WorkLog

TTL_SECONDS = 30 * 60
MAX_PENDING = 100
_pending: dict[str, tuple[float, str, object]] = {}   # analysis_id -> (생성 시각, user_id, AgentSession)
_lock = threading.Lock()


def model_name() -> str | None:
    """LLM 사용 여부. LOOPBACK_LLM_MODEL 이 있거나, 기본 모델(Gemini) 키가 있으면 사용."""
    from .agent.deep import DEFAULT_MODEL

    if os.getenv("LOOPBACK_DRY_RUN") == "1":
        return "dry-run"
    name = os.getenv("LOOPBACK_LLM_MODEL")
    if name:
        return name
    return DEFAULT_MODEL if os.getenv("GOOGLE_API_KEY") else None


def build_case(pattern: Pattern, log: WorkLog, revision: Pattern | None, notice_text: str | None,
               source: str, ledger: list[LedgerEntry]) -> Case:
    if revision is not None:
        ev = Event("pattern_file", source, now_iso(), revision=revision)
    else:
        ev = Event("notice_text", source, now_iso(), text=notice_text)
    return Case(current=pattern, worklog=log, event=ev, ledger=ledger)


def start(aid: str, user_id: str, case: Case, name: str):
    """에이전트를 실행한다. (세션, 승인 요청 또는 None) 을 돌려준다."""
    from .agent.deep import AgentSession, get_model

    model, name = get_model(name)
    sess = AgentSession(case, model, name, scenario_id="web")
    req = sess.start()
    if req:
        with _lock:
            _gc()
            _pending[aid] = (time.time(), user_id, sess)
    return sess, req


def take(aid: str, user_id: str):
    """대기 중 세션을 꺼낸다(한 번만). 다른 사용자의 세션은 꺼낼 수 없다."""
    with _lock:
        _gc()
        item = _pending.get(aid)
        if not item or item[1] != user_id:
            return None
        del _pending[aid]
        return item[2]


def _gc() -> None:
    now = time.time()
    for k in [k for k, (t, _, _) in _pending.items() if now - t > TTL_SECONDS]:
        del _pending[k]
    while len(_pending) > MAX_PENDING:
        del _pending[min(_pending, key=lambda k: _pending[k][0])]
