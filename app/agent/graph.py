"""LoopBack 에이전트 (LangGraph).

  [trace: 게이트+역추적] ──decision──▶ intervene ─▶ [plan_message]   ─▶ END
                                   ├─▶ notice    ─▶ [notice_message] ─▶ END
                                   └─▶ silent    ─▶ [silent]         ─▶ END  (개입하지 않음)
수정본 '채택' 시 처리한 수정본 해시를 작업일지에 남기는 일은 API(acknowledge)가 한다.

숫자 계산은 engine.analyze 가 결정론적으로 하고, LLM(선택)은 안내 문장만 다듬는다.
LLM 문장에 리포트에 없는 숫자가 들어가면 버리고 템플릿 문장을 쓴다 (수치 무결성 검사).
"""
from __future__ import annotations

import re
from typing import TypedDict

from langgraph.graph import END, StateGraph

from ..engine.analyze import Report, analyze
from ..engine.model import Pattern, WorkLog


class AgentState(TypedDict, total=False):
    old: Pattern
    new: Pattern
    log: WorkLog
    report: Report
    message: str
    message_source: str
    llm_model: str | None


def node_trace(state: AgentState) -> AgentState:
    return {"report": analyze(state["old"], state["new"], state["log"])}


def route(state: AgentState) -> str:
    return state["report"].decision


def template_message(rep: Report) -> str:
    lines = [rep.reasons[-1].message if rep.reasons else ""]
    for p in rep.pieces:
        if p.first_impact_row is None:
            fut = [c.row for c in p.changes if c.status == "future"]
            if fut:
                lines.append(f"[{p.name}] 아직 뜨지 않은 {', '.join(map(str, fut))}단의 지시가 바뀌었습니다.")
            continue
        lines += [f"[{p.name}]",
                  f"- 최초 영향 지점 {p.first_impact_row}단",
                  f"- 예상 코 수 차이 {abs(p.stitch_diff)}코",
                  f"- 현재까지 진행된 영향 구간 {p.affected_span}단"]
        if p.needs_measurement:
            lines.append("- 해당 구간의 실측 코 수 확인 필요")
        rec = next((o for o in p.options if o.recommended), None)
        if rec:
            lines.append(f"추천: {rec.title}")
            if p.savings_stitches:
                lines.append(f"(바로 풀고 다시 뜨는 것보다 약 {p.savings_stitches:,}코, {p.savings_minutes}분 절약)")
    lines.append("수정 도안에 따라 다시 작업하는 방법과 현재 작업을 보존할 수 있는지 확인하는 체크리스트를 준비했습니다.")
    return "\n".join(lines)


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text.replace(",", "")))


async def node_plan_message(state: AgentState) -> AgentState:
    rep = state["report"]
    base = template_message(rep)
    model = state.get("llm_model")
    if not model:
        return {"message": base, "message_source": "template"}
    try:
        from langchain.chat_models import init_chat_model

        llm = init_chat_model(model, temperature=0.2)
        out = await llm.ainvoke([
            ("system", "아래 분석 결과를 뜨개질하는 사람에게 다정하고 짧게 다시 써라. 숫자는 그대로 쓰고 새 숫자를 만들지 마라."),
            ("human", base)])
        text = str(out.content).strip()
        if text and _numbers(text) <= _numbers(base):
            return {"message": text[:2000], "message_source": "llm"}
    except Exception:  # noqa: BLE001 — LLM 장애는 템플릿으로 대체 (fail-safe)
        pass
    return {"message": base, "message_source": "template"}


def node_notice_message(state: AgentState) -> AgentState:
    return {"message": template_message(state["report"]), "message_source": "template"}


def node_silent(state: AgentState) -> AgentState:
    rep = state["report"]
    return {"message": rep.reasons[0].message if rep.reasons else "", "message_source": "template"}


def build_graph():
    g = StateGraph(AgentState)
    g.add_node("trace", node_trace)
    g.add_node("plan_message", node_plan_message)
    g.add_node("notice_message", node_notice_message)
    g.add_node("silent", node_silent)
    g.set_entry_point("trace")
    g.add_conditional_edges("trace", route,
                            {"intervene": "plan_message", "notice": "notice_message", "silent": "silent"})
    for n in ("plan_message", "notice_message", "silent"):
        g.add_edge(n, END)
    return g.compile()


GRAPH = build_graph()


async def run_agent(old: Pattern, new: Pattern, log: WorkLog, llm_model: str | None = None) -> AgentState:
    return await GRAPH.ainvoke({"old": old, "new": new, "log": log, "llm_model": llm_model})
