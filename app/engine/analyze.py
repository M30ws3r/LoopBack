"""LoopBack 핵심 엔진 — 도안 정정본이 '이미 떠 놓은 개인 작업'에 미치는 영향을 역추적한다.

LLM 을 쓰지 않는 결정론적 계산이다. 숫자(영향 단, 코 수 차이, 재작업량)는 전부 여기서 나오고,
LLM 은 설명 문장만 다듬는다. 그래서 같은 입력이면 항상 같은 결론이 나오고, 도안 텍스트에 숨은
프롬프트 인젝션이 숫자를 바꿀 수 없다.

처리 순서
1. 개입 게이트: 다른 작품 / 동일 수정본 / 다른 사이즈 전용 / 표기만 변경 / 이미 반영 → 개입하지 않음
2. 사이즈 투영 diff: 사용자 사이즈로 펼친 '단별 지시'끼리 비교
3. 실작업 재구성: 기존 도안 + 사용자 변형(modifications) 으로 실제 코 수 경로를 만든다
4. 영향 역추적: 최초 영향 단, 진행된 영향 구간, 현재 코 수 차이, 수렴 단(목표형 규칙에서 차이가 흡수되는 단)
5. 실측 근거 대조: 사용자가 기록한 실측 코 수가 기존/수정 중 어느 경로와 맞는지
6. 복구안 산출: 흡수 대기 / 다음 단 보정 / 라이프라인 복귀 / 최초 영향 직전까지 풀기 — 비용·편차 계산 후 선호에 따라 정렬
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Literal

from .model import Pattern, Piece, WorkLog

Instr = tuple[str, int]  # (op, value)


# ---------------------------------------------------------------- 펼치기 / 시뮬레이션
def expand(piece: Piece, size: str) -> dict[int, list[Instr]]:
    """사이즈 하나에 대해 단 번호 → 지시 목록."""
    out: dict[int, list[Instr]] = {}
    total = piece.total_rows[size]
    for rule in piece.rules:
        v = rule.value_for(size)
        if v is None:
            continue
        for r in rule.rows():
            if r <= total:
                out.setdefault(r, []).append((rule.op, v))
    return out


def apply_row(prev: int, instrs: list[Instr]) -> int:
    count = prev
    for op, v in instrs:
        if op == "inc":
            count += v
        elif op == "dec":
            count -= v
        else:  # "to"
            count = v
    return max(count, 0)


def simulate(cast_on: int, total: int, instr: dict[int, list[Instr]],
             overrides: dict[int, int] | None = None,
             start_row: int = 0, start_count: int | None = None) -> list[int]:
    """counts[r] = r단을 마친 뒤 코 수 (counts[0] = 코잡기). start_row 이전 값은 0 으로 둔다."""
    counts = [0] * (total + 1)
    counts[start_row] = cast_on if start_count is None else start_count
    for r in range(start_row + 1, total + 1):
        if overrides and r in overrides:
            counts[r] = max(counts[r - 1] + overrides[r], 0)
        else:
            counts[r] = apply_row(counts[r - 1], instr.get(r, []))
    return counts


def signature(instrs: list[Instr]) -> tuple[Instr, ...]:
    return tuple(sorted(instrs))


def changed_rows(old: Piece, new: Piece, size: str) -> list[int]:
    a, b = expand(old, size), expand(new, size)
    rows = sorted(r for r in set(a) | set(b) if signature(a.get(r, [])) != signature(b.get(r, [])))
    if old.cast_on[size] != new.cast_on[size]:
        rows.insert(0, 0)
    return rows


# ---------------------------------------------------------------- 결과 구조
@dataclass
class Reason:
    code: str
    message: str


@dataclass
class Option:
    kind: Literal["absorb", "compensate", "lifeline", "rip_exact"]
    title: str
    steps: list[str]
    rework_rows: int
    rework_stitches: int
    est_minutes: int
    deviation_rows: int
    deviation_cm: float
    fidelity: Literal["exact", "approx"]
    viable: bool
    recommended: bool = False


@dataclass
class Change:
    row: int
    old: list[Instr]
    new: list[Instr]
    status: Literal["past", "future", "already_applied"]
    evidence: str | None = None


@dataclass
class PieceImpact:
    piece_id: str
    name: str
    current_row: int
    total_rows: int
    changes: list[Change]
    first_impact_row: int | None = None
    affected_span: int = 0
    stitch_diff: int = 0                 # 실제 - 수정기준 (양수면 코가 더 많음)
    expected_new_now: int | None = None
    expected_actual_now: int | None = None
    convergence_row: int | None = None   # 수정 도안대로 계속 뜨면 차이가 사라지는 단
    final_diff: int = 0                  # 수렴하지 않을 때 마지막 단 코 수 차이
    width_dev_cm: float = 0.0
    measurement_verdict: Literal["confirms_impact", "matches_new", "inconclusive", "none"] = "none"
    needs_measurement: bool = True
    options: list[Option] = field(default_factory=list)
    checklist: list[str] = field(default_factory=list)
    savings_stitches: int = 0
    savings_minutes: int = 0
    lifeline_rows: list[int] = field(default_factory=list)


@dataclass
class Report:
    decision: Literal["intervene", "notice", "silent"]
    revision_hash: str
    title: str
    old_version: str
    new_version: str
    size: str
    reasons: list[Reason] = field(default_factory=list)
    pieces: list[PieceImpact] = field(default_factory=list)
    other_size_changes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- 메인 분석
def analyze(old: Pattern, new: Pattern, log: WorkLog) -> Report:
    rev = new.content_hash()
    rep = Report(decision="silent", revision_hash=rev, title=new.title,
                 old_version=old.version, new_version=new.version, size=log.size)

    # 1) 게이트 — 작품·수정본 단위
    if new.pattern_id != log.pattern_id or old.pattern_id != log.pattern_id:
        rep.reasons.append(Reason("OTHER_PATTERN", "현재 작업과 다른 작품의 도안이라 개입하지 않습니다."))
        return rep
    if rev in log.processed_revisions or rev == old.content_hash():
        rep.reasons.append(Reason("DUPLICATE_REVISION", "이미 확인한 수정본과 지시 내용이 같아 개입하지 않습니다."))
        return rep
    if log.size not in old.sizes or log.size not in new.sizes:
        rep.reasons.append(Reason("SIZE_NOT_IN_PATTERN", "선택한 사이즈가 도안에 없어 분석할 수 없습니다."))
        return rep
    if old.version != log.based_on_version:
        rep.reasons.append(Reason("BASE_VERSION_MISMATCH",
                                  f"작업일지는 {log.based_on_version} 기준인데 비교 기준 도안은 {old.version} 입니다."))

    # 다른 사이즈에만 있는 정정 수집
    for s in new.sizes:
        if s == log.size or s not in old.sizes:
            continue
        if any(changed_rows(op, np_, s) for op in old.pieces
               if (np_ := new.piece(op.piece_id)) is not None):
            rep.other_size_changes.append(s)

    gauge_spc = new.gauge.stitches_per_10cm / 10.0   # cm 당 코
    any_past = any_future = False

    for op in old.pieces:
        np_ = new.piece(op.piece_id)
        if np_ is None:
            continue
        rows = changed_rows(op, np_, log.size)
        if not rows:
            continue
        impact = _piece_impact(op, np_, log, rows, gauge_spc)
        rep.pieces.append(impact)
        any_past |= any(c.status == "past" for c in impact.changes)
        any_future |= any(c.status == "future" for c in impact.changes)

    if not rep.pieces:
        if rep.other_size_changes:
            rep.reasons.append(Reason("OTHER_SIZE_ONLY",
                                      f"{', '.join(rep.other_size_changes)} 사이즈에만 해당하는 정정이라 "
                                      f"{log.size} 작업에는 영향이 없습니다."))
        else:
            rep.reasons.append(Reason("NO_INSTRUCTION_CHANGE", "표기·설명만 바뀌고 실제 지시는 같아 개입하지 않습니다."))
        return rep

    if any_past:
        rep.decision = "intervene"
        n = sum(1 for p in rep.pieces for c in p.changes if c.status == "past")
        rep.reasons.append(Reason("PAST_IMPACT", f"현재 작업에 영향을 줄 수 있는 수정사항이 {n}건 발견되었습니다."))
    elif any_future:
        rep.decision = "notice"
        rep.reasons.append(Reason("FUTURE_ONLY", "아직 뜨지 않은 구간만 바뀌었습니다. 해당 단에 도착하면 수정 도안을 따르면 됩니다."))
    else:
        rep.reasons.append(Reason("ALREADY_APPLIED", "바뀐 지시가 이미 사용자 작업에 반영되어 있어 개입하지 않습니다."))
    return rep


def _piece_impact(old: Piece, new: Piece, log: WorkLog, rows: list[int], spc: float) -> PieceImpact:
    size = log.size
    total_new = new.total_rows[size]
    current = min(log.progress.get(old.piece_id, 0), old.total_rows[size])
    old_instr, new_instr = expand(old, size), expand(new, size)

    overrides = {m.row: m.actual_delta for m in log.modifications if m.piece_id == old.piece_id}
    actual = simulate(old.cast_on[size], old.total_rows[size], old_instr, overrides)
    expected_new = simulate(new.cast_on[size], total_new, new_instr)
    measures = {m.row: m.stitches for m in log.measurements if m.piece_id == old.piece_id}

    imp = PieceImpact(piece_id=old.piece_id, name=new.name, current_row=current,
                      total_rows=total_new, changes=[])

    for r in rows:
        ch = Change(row=r, old=old_instr.get(r, []), new=new_instr.get(r, []), status="future")
        if r > current or (r == 0 and current == 0 and not measures):
            imp.changes.append(ch)
            continue
        # 사용자가 실제로 한 증감이 수정 지시와 같으면 이미 반영된 것
        if r == 0:
            done_same = actual[0] == expected_new[0]
        else:
            actual_delta = actual[r] - actual[r - 1]
            new_delta = apply_row(actual[r - 1], new_instr.get(r, [])) - actual[r - 1]
            done_same = actual_delta == new_delta
        if done_same:
            ch.status, ch.evidence = "already_applied", "작업일지의 변형 기록이 수정 지시와 같습니다."
        else:
            ch.status = "past"
        imp.changes.append(ch)

    past = [c for c in imp.changes if c.status == "past"]
    if not past:
        return imp

    # 실측 근거: 영향 단 이후의 실측이 수정 경로와 맞으면 '이미 고쳐 뜬 것'으로 본다
    first = past[0].row
    in_span = sorted((r, s) for r, s in measures.items() if first <= r <= current)
    if in_span:
        r, s = in_span[-1]
        if s == expected_new[r] and s != actual[r]:
            for c in past:
                c.status, c.evidence = "already_applied", f"{r}단 실측 {s}코가 수정 도안 기준과 같습니다."
            imp.measurement_verdict = "matches_new"
            return imp
        imp.measurement_verdict = "confirms_impact" if s == actual[r] else "inconclusive"

    imp.first_impact_row = max(first, 1) if first > 0 else 0
    imp.affected_span = current - imp.first_impact_row + 1 if imp.first_impact_row else current
    imp.expected_new_now = expected_new[current] if current <= total_new else None
    imp.expected_actual_now = actual[current]
    imp.stitch_diff = actual[current] - (imp.expected_new_now or 0)
    imp.needs_measurement = imp.measurement_verdict != "confirms_impact"
    imp.width_dev_cm = round(abs(imp.stitch_diff) / spc, 1)

    # 수렴 단: 현재 실제 코 수에서 수정 도안대로 계속 떴을 때 기준 경로와 다시 같아지는 첫 단
    if current < total_new:
        cont = simulate(0, total_new, new_instr, start_row=current, start_count=actual[current])
        imp.convergence_row = next((r for r in range(current + 1, total_new + 1)
                                    if cont[r] == expected_new[r]), None)
        imp.final_diff = 0 if imp.convergence_row else cont[total_new] - expected_new[total_new]
    else:
        imp.final_diff = imp.stitch_diff

    imp.lifeline_rows = sorted(l.row for l in log.lifelines if l.piece_id == imp.piece_id and l.row <= current)
    imp.options = _options(imp, log, expected_new, spc)
    imp.checklist = _checklist(imp, log, old)
    rip = next(o for o in imp.options if o.kind == "rip_exact")
    best = next((o for o in imp.options if o.recommended), rip)
    imp.savings_stitches = max(rip.rework_stitches - best.rework_stitches, 0)
    imp.savings_minutes = max(rip.est_minutes - best.est_minutes, 0)
    return imp


def _options(imp: PieceImpact, log: WorkLog, expected_new: list[int], spc: float) -> list[Option]:
    pref = log.preferences
    cur, first, diff = imp.current_row, imp.first_impact_row or 0, imp.stitch_diff
    within = imp.width_dev_cm <= pref.tolerance_cm
    verb = "줄이기" if diff > 0 else "늘리기"
    opts: list[Option] = []

    def minutes(stitches: int) -> int:
        return math.ceil(stitches / pref.stitches_per_minute)

    def reknit_cost(from_row: int) -> int:
        return sum(expected_new[from_row + 1: cur + 1])

    if diff != 0 and imp.convergence_row:
        opts.append(Option(
            kind="absorb", title=f"그대로 진행하고 {imp.convergence_row}단에서 차이 흡수",
            steps=[f"{cur + 1}단부터 수정 도안대로 계속 뜹니다.",
                   f"{imp.convergence_row}단의 '균등하게 맞추기' 지시에서 코 수를 수정 기준({expected_new[imp.convergence_row]}코)에 맞춥니다.",
                   f"{first}~{imp.convergence_row - 1}단은 폭이 약 {imp.width_dev_cm}cm 다를 수 있습니다."],
            rework_rows=0, rework_stitches=0, est_minutes=0,
            deviation_rows=imp.convergence_row - first, deviation_cm=imp.width_dev_cm,
            fidelity="approx", viable=within))

    if diff != 0:
        per_row = min(abs(diff), 4)
        n_rows = math.ceil(abs(diff) / per_row)
        if n_rows == 1:
            first_step = f"{cur + 1}단에서 지시된 작업에 더해 {per_row}코를 추가로 {verb} (양 끝에서 나눠서)."
        else:
            first_step = (f"{cur + 1}단부터 겉면 단마다 {n_rows}번에 걸쳐, 지시된 작업에 더해 "
                          f"{per_row}코씩 추가로 {verb} (양 끝에서 나눠서).")
        opts.append(Option(
            kind="compensate", title=f"{cur + 1}단에서 {abs(diff)}코 보정",
            steps=[first_step,
                   f"보정 후 코 수가 수정 기준과 같은지 세어 봅니다.",
                   f"{first}~{cur}단은 폭이 약 {imp.width_dev_cm}cm 다를 수 있습니다."],
            rework_rows=0, rework_stitches=0, est_minutes=0,
            deviation_rows=cur - first + 1, deviation_cm=imp.width_dev_cm,
            fidelity="approx", viable=within))

    safe = [l.row for l in log.lifelines if l.piece_id == imp.piece_id and l.row < first]
    if safe and max(safe) != first - 1:
        L = max(safe)
        st = reknit_cost(L)
        opts.append(Option(
            kind="lifeline", title=f"{L}단 라이프라인까지 풀고 다시 뜨기",
            steps=[f"{L}단 라이프라인이 온전한지 확인한 뒤 바늘을 빼고 {L}단까지 풉니다.",
                   f"라이프라인을 따라 코를 바늘에 다시 겁니다 ({expected_new[L]}코).",
                   f"{L + 1}단부터 수정 도안대로 {cur}단까지 다시 뜹니다."],
            rework_rows=cur - L, rework_stitches=st, est_minutes=minutes(st),
            deviation_rows=0, deviation_cm=0.0, fidelity="exact", viable=True))

    st = reknit_cost(first - 1) if first else reknit_cost(0)
    opts.append(Option(
        kind="rip_exact", title=f"{max(first - 1, 0)}단까지 풀고 수정 도안대로 다시 뜨기",
        steps=[f"{max(first - 1, 0)}단이 끝난 지점까지 풉니다. 이 단에는 라이프라인이 없으니, 코가 풀려 내려가지 않게 가는 바늘로 {max(first - 1, 0)}단의 코를 먼저 주워 두세요.",
               f"코 수가 {expected_new[max(first - 1, 0)]}코인지 확인합니다.",
               f"{first}단의 수정된 지시부터 {cur}단까지 다시 뜹니다."],
        rework_rows=cur - first + 1 if first else cur, rework_stitches=st, est_minutes=minutes(st),
        deviation_rows=0, deviation_cm=0.0, fidelity="exact", viable=True))

    if pref.strategy == "preserve":
        key = lambda o: (not o.viable, o.rework_stitches, o.deviation_rows)
    else:
        key = lambda o: (o.fidelity != "exact", not o.viable, o.kind == "rip_exact" and bool(safe), o.rework_stitches)
    opts.sort(key=key)
    opts[0].recommended = True
    return opts


def _checklist(imp: PieceImpact, log: WorkLog, piece: Piece) -> list[str]:
    cur, first = imp.current_row, imp.first_impact_row
    items: list[str] = []
    if imp.needs_measurement:
        items.append(f"{imp.name} {cur}단 코 수를 세어 주세요. 수정 도안 기준 {imp.expected_new_now}코, "
                     f"기존 도안대로 떴다면 {imp.expected_actual_now}코입니다.")
    items.append(f"{first}단의 코 줄임·늘림 자국을 세어 실제로 몇 코를 조정했는지 확인해 주세요.")
    if imp.width_dev_cm:
        items.append(f"영향 구간의 폭이 수정 기준보다 약 {imp.width_dev_cm}cm 다를 수 있습니다. "
                     f"허용 오차 {log.preferences.tolerance_cm}cm 안에 드는지 줄자로 확인해 주세요.")
    for l in log.lifelines:
        if l.piece_id == imp.piece_id and l.row < (first or 0):
            items.append(f"{l.row}단 라이프라인이 끊기거나 빠진 곳이 없는지 확인해 주세요.")
    if imp.final_diff:
        items.append(f"보정하지 않으면 마지막 단 코 수가 수정 기준과 {imp.final_diff:+d}코 차이 납니다. "
                     f"이어 붙일 다른 조각과 코 수를 맞춰야 하는지 확인해 주세요.")
    return items


# ---------------------------------------------------------------- 수정본 채택 시 작업일지 갱신
def reconcile_log(old: Pattern, new: Pattern, log: WorkLog, choices: dict[str, str]) -> WorkLog:
    """수정 도안을 기준 도안으로 바꿀 때, 작업일지가 '실제로 뜬 것'을 계속 정확히 가리키도록 고친다.
    - 보존(absorb/compensate): 정정 전 지시대로 뜬 단을 변형 기록으로 남긴다.
    - 되돌림(lifeline/rip_exact): 진행 단수를 복귀 지점으로 내리고 그 뒤 변형 기록을 지운다."""
    from .model import Modification

    rep = analyze(old, new, log)
    mods = list(log.modifications)
    progress = dict(log.progress)
    for imp in rep.pieces:
        if imp.first_impact_row is None:
            continue
        kind = choices.get(imp.piece_id, "compensate")
        if kind in ("absorb", "compensate"):
            op = old.piece(imp.piece_id)
            overrides = {m.row: m.actual_delta for m in mods if m.piece_id == imp.piece_id}
            actual = simulate(op.cast_on[log.size], op.total_rows[log.size], expand(op, log.size), overrides)
            for c in imp.changes:
                if c.status == "past" and c.row > 0 and c.row not in overrides:
                    mods.append(Modification(piece_id=imp.piece_id, row=c.row,
                                             actual_delta=actual[c.row] - actual[c.row - 1],
                                             note=f"v{old.version} 지시대로 뜬 단 (정정 전)"))
        else:
            opt = next((o for o in imp.options if o.kind == kind), None)
            if opt is None:
                continue
            back_to = imp.current_row - opt.rework_rows
            progress[imp.piece_id] = back_to
            mods = [m for m in mods if not (m.piece_id == imp.piece_id and m.row > back_to)]
    return log.model_copy(update={"modifications": mods, "progress": progress})
