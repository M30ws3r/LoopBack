"""한 번의 '정정본 도착' 이벤트를 처리할 때 필요한 상태(케이스)와, 서버 규칙 판정.

LLM(Deep Agents)은 행동을 '제안'만 하고, 최종 결정은 여기 있는 서버 규칙이 내린다
(대회 참고 사례 타이리의 원칙과 같음). 그래서 LLM 이 틀려도 중복·이미 알린 건·거절한 건에
다시 개입하지 않는다.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from ..engine.analyze import Report, analyze, reconcile_log
from ..engine.model import Pattern, WorkLog
from .errata import apply_patches, parse_rule_based

Decision = Literal["intervene", "notice", "silent", "hold"]


@dataclass
class LedgerEntry:
    revision_hash: str
    outcome: Literal["adopted", "rejected", "notified", "silent", "hold"]
    at: str = ""
    note: str = ""


@dataclass
class Event:
    kind: Literal["pattern_file", "notice_text", "pattern_document"]
    source: str                       # 예: "디자이너 이메일 첨부", "Ravelry 업데이트 알림"
    received_at: str
    revision: Pattern | None = None   # pattern_file 일 때
    text: str | None = None           # notice_text 일 때
    document: dict | None = None      # pattern_document 일 때: 파일 이름·형식 + 추출·검산 보고서(ExtractionReport.to_dict)


@dataclass
class Case:
    current: Pattern                  # 사용자가 지금 따르고 있는 도안
    worklog: WorkLog
    event: Event
    ledger: list[LedgerEntry] = field(default_factory=list)
    # 실행 중 채워지는 값
    resolved: Pattern | None = None   # 수정 도안(파일이면 그대로, 공지면 파싱 결과)
    parsed_edits: list[str] = field(default_factory=list)
    applied: bool = False
    approval: str | None = None       # approve / reject / None
    # 이벤트 도착 시점 기준으로 한 번만 계산해 고정한다 (승인 후 기준 도안이 바뀌어도 판정이 흔들리지 않게)
    _report: Report | None = field(default=None, repr=False)
    _decision: tuple | None = field(default=None, repr=False)

    # ---------------------------------------------------------- 수정 도안 확정
    def resolve(self) -> Pattern | None:
        if self.resolved is not None:
            return self.resolved
        if self.event.kind == "pattern_file":
            self.resolved = self.event.revision
        elif self.event.kind == "pattern_document":
            rep = (self.event.document or {}).get("extraction") or {}
            # 검산을 통과한 추출 결과만 수정 도안으로 쓴다. 실패하면 None → 보류
            self.resolved = Pattern(**rep["pattern"]) if rep.get("ok") and rep.get("pattern") else None
        else:
            patches = parse_rule_based(self.event.text or "")
            if patches:
                new, edits = apply_patches(self.current, patches, f"{self.current.version}-errata")
                if edits:
                    self.resolved, self.parsed_edits = new, edits
        return self.resolved

    def report(self) -> Report | None:
        if self._report is None:
            rev = self.resolve()
            self._report = analyze(self.current, rev, self.worklog) if rev else None
        return self._report

    # ---------------------------------------------------------- 서버 규칙 판정
    def server_decision(self) -> tuple[Decision, str, str]:
        """(결정, 사유 코드, 사유 문장). LLM 과 독립적으로, 이벤트 도착 시점 상태로 계산한다."""
        if self._decision is None:
            self._decision = self._compute_decision()
        return self._decision

    def _compute_decision(self) -> tuple[Decision, str, str]:
        rev = self.resolve()
        if rev is None and self.event.kind == "pattern_document":
            rep = (self.event.document or {}).get("extraction") or {}
            from .pattern_reader import ExtractionReport
            report = ExtractionReport(**rep) if rep else None
            summary = report.summary() if report else "문서를 읽지 못했습니다."
            if report and report.reason_code == "UNSUPPORTED_DOCUMENT":
                return ("hold", "UNSUPPORTED_DOCUMENT", f"확인 불가로 보류합니다. {summary}")
            return ("hold", "EXTRACTION_UNCERTAIN",
                    f"도안 문서를 읽은 결과를 검산했지만 맞지 않아 보류합니다. {summary} 사용자가 원문을 확인한 뒤 다시 분석합니다.")
        if rev is None:
            return ("hold", "UNPARSEABLE_NOTICE",
                    "공지에 사이즈·단·코 수가 명시되지 않아 영향을 계산할 수 없습니다(확인 불가). 수정본이 올라오면 다시 확인합니다.")
        h = rev.content_hash()
        past = next((e for e in reversed(self.ledger) if e.revision_hash == h), None)
        if past and past.outcome == "rejected":
            return ("silent", "USER_REJECTED_BEFORE", "같은 수정본을 사용자가 이미 거절했습니다. 다시 알리지 않습니다.")
        if past and past.outcome in ("adopted", "notified"):
            return ("silent", "ALREADY_NOTIFIED", "같은 내용의 수정본을 이미 알렸습니다. 다시 알리지 않습니다.")
        rep = self.report()
        code = rep.reasons[-1].code if rep.reasons else "UNKNOWN"
        msg = rep.reasons[-1].message if rep.reasons else ""
        if rep.decision == "silent":
            code, msg = rep.reasons[0].code, rep.reasons[0].message
        return (rep.decision, code, msg)

    # ---------------------------------------------------------- 승인 후 실행
    def apply(self, choices: dict[str, str]) -> str:
        decision, code, _ = self.server_decision()
        if self.applied:
            return "이미 적용했습니다. 다시 실행하지 않습니다."
        if decision not in ("intervene", "notice"):
            return f"차단됨: 서버 규칙상 '{decision}'({code}) 인 건이라 작업일지를 바꿀 수 없습니다."
        self.report()  # 적용 전 상태로 리포트 고정
        rev = self.resolve()
        log = reconcile_log(self.current, rev, self.worklog, choices)
        hashes = [x for x in log.processed_revisions if x != rev.content_hash()] + [rev.content_hash()]
        self.worklog = log.model_copy(update={"based_on_version": rev.version, "processed_revisions": hashes[-200:]})
        self.current = rev
        self.applied = True
        return (f"적용 완료: 기준 도안을 v{rev.version} 로 바꾸고 작업일지를 갱신했습니다. "
                f"진행 단수 {self.worklog.progress}, 변형 기록 {len(self.worklog.modifications)}건.")


# ------------------------------------------------------------------ 시나리오 파일 로딩
def _load_json(root: Path, rel: str) -> dict:
    return json.loads((root / rel).read_text(encoding="utf-8"))


def load_case(root: Path, scenario: dict, extractor=None) -> Case:
    """extractor(data, filename, current, event) -> ExtractionReport. pattern_document 이벤트에만 쓴다."""
    current = Pattern(**_load_json(root, scenario["current_pattern"]))
    wl = _load_json(root, scenario["worklog"])
    for k, v in scenario.get("worklog_overrides", {}).items():
        wl[k] = v
    worklog = WorkLog(**wl)
    ev = scenario["event"]
    if ev["kind"] == "pattern_file":
        data = _load_json(root, ev["file"])
        data.update(ev.get("patch", {}))
        event = Event("pattern_file", ev["source"], ev["received_at"], revision=Pattern(**data))
    elif ev["kind"] == "pattern_document":
        path = root / ev["file"]
        data = path.read_bytes()
        if extractor is None:
            raise ValueError("pattern_document 이벤트에는 extractor 가 필요합니다.")
        rep = extractor(data, path.name, current, ev)
        event = Event("pattern_document", ev["source"], ev["received_at"],
                      document={"filename": path.name, "bytes": len(data), "extraction": rep.to_dict()})
    else:
        event = Event("notice_text", ev["source"], ev["received_at"], text=ev["text"])
    ledger = []
    for e in scenario.get("ledger", []):
        h = e.get("revision_hash") or Pattern(**_load_json(root, e["revision_file"])).content_hash()
        ledger.append(LedgerEntry(h, e["outcome"], e.get("at", ""), e.get("note", "")))
    return Case(current=current, worklog=worklog, event=event, ledger=ledger)


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")
