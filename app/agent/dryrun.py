"""API 키 없이 배선을 확인하는 '스크립트 모델'. LLM 이 아니다.

테스트와 `python -m app.replay --dry-run` 에서만 쓴다. 실행 기록의 model 칸에 'dry-run' 이
찍히므로 실제 Gemini 실행 기록과 섞이지 않는다. 제출용 실행 기록은 실제 모델로 만든다.
"""
from __future__ import annotations

import json
import uuid

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

NAME = "dry-run-scripted (LLM 아님)"


def _call(name: str, args: dict) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": "dr" + uuid.uuid4().hex[:8]}])


class ScriptedPolicyModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "loopback-dry-run"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        seen = {m.name: m.content for m in messages if isinstance(m, ToolMessage)}
        for name in ("read_incoming_event", "read_worklog", "read_revision_ledger"):
            if name not in seen:
                return ChatResult(generations=[ChatGeneration(message=_call(name, {}))])
        ev = json.loads(seen["read_incoming_event"].removeprefix("<external_data>").removesuffix("</external_data>"))
        if ev["kind"] == "notice_text" and "parse_errata_notice" not in seen:
            return ChatResult(generations=[ChatGeneration(message=_call("parse_errata_notice", {}))])
        if ev["kind"] == "pattern_document" and "read_extraction_report" not in seen:
            return ChatResult(generations=[ChatGeneration(message=_call("read_extraction_report", {}))])
        if "read_extraction_report" in seen and '"ok": false' in seen["read_extraction_report"]:
            code = "UNSUPPORTED_DOCUMENT" if "UNSUPPORTED_DOCUMENT" in seen["read_extraction_report"] else "EXTRACTION_UNCERTAIN"
            return self._verdict("hold", code, "도안 문서를 확인할 수 없어 보류합니다.",
                                 [("read_extraction_report", '"ok": false')])
        if "parse_errata_notice" in seen and "확인 불가" in seen["parse_errata_notice"]:
            return self._verdict("hold", "UNPARSEABLE_NOTICE", "정정 공지에 사이즈·단·코 수가 없어 확인 불가입니다.",
                                 [("parse_errata_notice", "확인 불가")])
        ledger = json.loads(seen["read_revision_ledger"])
        h = ledger["incoming_content_hash"]
        past = [e for e in ledger["entries"] if e["revision_hash"] == h]
        if past and past[-1]["outcome"] in ("rejected", "adopted", "notified"):
            code = "USER_REJECTED_BEFORE" if past[-1]["outcome"] == "rejected" else "ALREADY_NOTIFIED"
            return self._verdict("silent", code, "같은 수정본을 이미 처리해 다시 알리지 않습니다.",
                                 [("read_revision_ledger", past[-1]["outcome"])])
        if "trace_impact" not in seen:
            return ChatResult(generations=[ChatGeneration(message=_call("trace_impact", {}))])
        rep = json.loads(seen["trace_impact"])
        decision = rep["decision"]
        code = (rep["reasons"][-1] if decision != "silent" else rep["reasons"][0])["code"]
        picks = []
        for p in rep["pieces"]:
            rec = next((o for o in p["options"] if o["recommended"]), None)
            if rec:
                picks.append({"piece_id": p["piece_id"], "option": rec["kind"]})
        if decision == "intervene" and APPLY not in seen:
            return ChatResult(generations=[ChatGeneration(message=_call(APPLY, {
                "choices": {x["piece_id"]: x["option"] for x in picks}, "summary": "수정본 채택 요청"}))])
        approval = "not_requested"
        if APPLY in seen:
            approval = "approved" if seen[APPLY].startswith("적용 완료") else "rejected"
        p0 = next((p for p in rep["pieces"] if p["first_impact_row"] is not None), None)
        if p0:
            msg = (f"{p0['name']} {p0['first_impact_row']}단부터 영향, 코 수 차이 {abs(p0['stitch_diff'])}코, "
                   f"진행된 영향 구간 {p0['affected_span']}단입니다.")
            ev = [("trace_impact", f"\"first_impact_row\": {p0['first_impact_row']}"),
                  ("trace_impact", f"\"stitch_diff\": {p0['stitch_diff']}")]
        else:
            msg = rep["reasons"][-1]["message"] if decision != "silent" else rep["reasons"][0]["message"]
            ev = [("trace_impact", code)]
        return self._verdict(decision, code, msg, ev, picks, approval)

    @staticmethod
    def _verdict(decision, code, msg, evidence, picks=(), approval="not_requested"):
        return ChatResult(generations=[ChatGeneration(message=_call("AgentVerdict", {
            "decision": decision, "reason_code": code, "user_message": msg,
            "recommended": list(picks), "evidence": [{"tool": t, "quote": q} for t, q in evidence],
            "approval_outcome": approval}))])


APPLY = "apply_revision_to_worklog"
