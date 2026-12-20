"""시연 영상용 '실제 실행 기록 재생' 모델. 새 판단을 만들지 않는다.

runs/submission/ 의 실제 Gemini 실행 기록에 남은 도구 호출 순서와 최종 제안(AgentVerdict)을 그대로 다시 낸다.
도구 실행, 결정론 엔진 계산, 서버 검증, 승인 대기는 모두 지금 실제로 돈다. 화면과 기록의 모델 칸에는
"실제 실행 기록 재생"이 찍혀서, 실시간 LLM 호출과 헷갈리지 않는다.

켜는 법 (시연 녹화 때만): LOOPBACK_DEMO_REPLAY=기록1.json,기록2.json,...
분석을 요청할 때마다 목록의 다음 기록을 쓴다. 도안 문서 업로드는 목록에서 pattern_document 기록을 찾아 쓴다.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from pathlib import Path

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

_lock = threading.Lock()
_queue: list[Path] | None = None


def enabled() -> bool:
    return bool(os.getenv("LOOPBACK_DEMO_REPLAY"))


def _paths() -> list[Path]:
    return [Path(p.strip()) for p in os.getenv("LOOPBACK_DEMO_REPLAY", "").split(",") if p.strip()]


def next_record() -> dict:
    """분석 요청마다 다음 기록을 꺼낸다."""
    global _queue
    with _lock:
        if _queue is None:
            _queue = _paths()
        if not _queue:
            raise RuntimeError("재생할 실행 기록이 더 없습니다.")
        return json.loads(_queue.pop(0).read_text(encoding="utf-8"))


def document_record() -> dict | None:
    for p in _paths():
        rec = json.loads(p.read_text(encoding="utf-8"))
        if rec["input_event"]["kind"] == "pattern_document":
            return rec
    return None


def label(rec: dict) -> str:
    model = str(rec.get("model", "")).split(":")[-1]
    return f"{model} — 실제 실행 기록 재생 ({rec.get('run_id', '')[:28]})"


class RecordedModel(BaseChatModel):
    record: dict

    @property
    def _llm_type(self) -> str:
        return "loopback-recorded"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        made = sum(len(m.tool_calls or []) for m in messages if isinstance(m, AIMessage))
        calls = [c for c in self.record["tool_calls"] if c["name"] != "AgentVerdict"]
        if made < len(calls):
            c = calls[made]
            msg = AIMessage(content="", tool_calls=[{"name": c["name"], "args": c.get("args") or {},
                                                     "id": "rp" + uuid.uuid4().hex[:8]}])
            return ChatResult(generations=[ChatGeneration(message=msg)])
        verdict = dict(self.record["agent_verdict"])
        seen = {m.name: m.content for m in messages if isinstance(m, ToolMessage)}
        if "apply_revision_to_worklog" in seen:  # 승인 여부는 지금 사람이 누른 대로
            verdict["approval_outcome"] = ("approved" if str(seen["apply_revision_to_worklog"]).startswith("적용 완료")
                                           else "rejected")
        msg = AIMessage(content="", tool_calls=[{"name": "AgentVerdict", "args": verdict,
                                                 "id": "rp" + uuid.uuid4().hex[:8]}])
        return ChatResult(generations=[ChatGeneration(message=msg)])
