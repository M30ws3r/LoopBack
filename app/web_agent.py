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

    from .agent import recorded

    if recorded.enabled():  # 시연 녹화용: 실제 실행 기록 재생
        return "replay"
    if os.getenv("LOOPBACK_DRY_RUN") == "1":
        return "dry-run"
    name = os.getenv("LOOPBACK_LLM_MODEL")
    if name:
        return name
    return DEFAULT_MODEL if os.getenv("GOOGLE_API_KEY") else None


_docs: dict[str, tuple[float, str, dict]] = {}   # document_id -> (시각, user_id, {filename, bytes, extraction})


def keep_document(user_id: str, doc: dict) -> str:
    """읽기·검산 결과만 30분 보관한다(원본 파일은 저장하지 않음)."""
    import uuid

    did = str(uuid.uuid4())
    with _lock:
        now = time.time()
        for k in [k for k, (t, _, _) in _docs.items() if now - t > TTL_SECONDS]:
            del _docs[k]
        while len(_docs) >= MAX_PENDING:
            del _docs[min(_docs, key=lambda k: _docs[k][0])]
        _docs[did] = (now, user_id, doc)
    return did


def get_document(did: str, user_id: str) -> dict | None:
    with _lock:
        item = _docs.get(did)
        return item[2] if item and item[1] == user_id and time.time() - item[0] <= TTL_SECONDS else None


def extract(data: bytes, filename: str, current: Pattern, name: str):
    """웹 업로드 문서 읽기. dry-run 이면 예시 도안 파일만 정답 초안으로 읽은 것처럼 한다."""
    import hashlib
    from pathlib import Path

    from .agent.pattern_reader import DocumentError, extract_document, make_extractor, sniff_mime

    sniff_mime(data)  # 형식·크기 검증 (DocumentError)
    if name == "replay":  # 시연 녹화용: 예시 도안을 읽고, 모델 칸에 재생 기록을 표시
        from .agent import recorded

        rep = extract(data, filename, current, "dry-run")
        rec = recorded.document_record()
        if rec:
            rep.model = recorded.label(rec)
        return rep
    if name == "dry-run":
        docs = Path(__file__).resolve().parent.parent / "samples" / "docs"
        digest = hashlib.sha256(data).hexdigest()
        for f in docs.iterdir():
            if f.suffix in (".png", ".pdf", ".jpg") and hashlib.sha256(f.read_bytes()).hexdigest() == digest:
                draft = docs / (f.stem + ".expected.json")
                if draft.exists():
                    return make_extractor(None, dry_run=True)(data, filename, current,
                                                              {"dry_run_draft": f"samples/docs/{draft.name}"})
        raise DocumentError("dry-run 모드에서는 samples/docs 의 예시 도안만 읽을 수 있습니다.")
    return extract_document(data, filename, name, current)


def build_case(pattern: Pattern, log: WorkLog, revision: Pattern | None, notice_text: str | None,
               source: str, ledger: list[LedgerEntry], document: dict | None = None) -> Case:
    if document is not None:
        ev = Event("pattern_document", source, now_iso(), document=document)
    elif revision is not None:
        ev = Event("pattern_file", source, now_iso(), revision=revision)
    else:
        ev = Event("notice_text", source, now_iso(), text=notice_text)
    return Case(current=pattern, worklog=log, event=ev, ledger=ledger)


def start(aid: str, user_id: str, case: Case, name: str):
    """에이전트를 실행한다. (세션, 승인 요청 또는 None) 을 돌려준다."""
    from .agent.deep import AgentSession, get_model

    if name == "replay":  # 시연 녹화용: 실제 실행 기록의 입력 출처와 도구 호출·제안을 그대로 재생
        from .agent import recorded

        rec = recorded.next_record()
        case.event.source = rec["input_event"].get("source", case.event.source)
        case.event.received_at = rec["input_event"].get("received_at", case.event.received_at)
        model, name = recorded.RecordedModel(record=rec), recorded.label(rec)
    else:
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
