"""시나리오 기반 엔진 테스트 — 아이디어 문서의 예시 수치를 그대로 검증한다."""
from app.engine.analyze import analyze, reconcile_log
from app.engine.model import Modification, Measurement, Pattern
from conftest import load


def test_main_scenario_numbers(v10, v11, log):
    rep = analyze(v10, v11, log)
    assert rep.decision == "intervene"
    assert rep.reasons[-1].message.startswith("현재 작업에 영향을 줄 수 있는 수정사항이 1건")
    back = next(p for p in rep.pieces if p.piece_id == "back")
    assert back.first_impact_row == 84
    assert back.stitch_diff == 2
    assert back.affected_span == 43
    assert back.needs_measurement
    assert back.convergence_row == 140          # 140단 '균등하게 72코'에서 차이 흡수
    rec = next(o for o in back.options if o.recommended)
    assert rec.rework_stitches == 0             # 보존 선호 → 재작업 없는 안 추천
    assert back.savings_stitches > 3000
    front = next(p for p in rep.pieces if p.piece_id == "front")
    assert [c.status for c in front.changes] == ["future"]


def test_other_size_only_is_silent(v10, log):
    rep = analyze(v10, Pattern(**load("pattern_v1.1_L_only.json")), log)
    assert rep.decision == "silent" and rep.reasons[0].code == "OTHER_SIZE_ONLY"
    assert rep.other_size_changes == ["L"]


def test_other_pattern_is_silent(v10, log):
    rep = analyze(v10, Pattern(**load("other_pattern.json")), log)
    assert rep.decision == "silent" and rep.reasons[0].code == "OTHER_PATTERN"


def test_duplicate_revision_is_silent(v10, v11, log):
    log2 = log.model_copy(update={"processed_revisions": [v11.content_hash()]})
    assert analyze(v10, v11, log2).reasons[0].code == "DUPLICATE_REVISION"
    # 버전 문자열·메모만 다른 재배포도 같은 수정본으로 본다
    same = v11.model_copy(update={"version": "1.1b", "changelog": "오타 수정"})
    assert analyze(v10, same, log2).reasons[0].code == "DUPLICATE_REVISION"


def test_user_already_modified_is_silent(v10, v11, log):
    mod = Modification(piece_id="back", row=84, actual_delta=-4, note="이상해서 4코 줄임")
    rep = analyze(v10, v11, log.model_copy(update={"modifications": [mod]}))
    assert rep.decision == "notice"            # 뒤판은 이미 반영, 앞판은 앞으로 바뀔 구간만
    back = next(p for p in rep.pieces if p.piece_id == "back")
    assert back.changes[0].status == "already_applied"


def test_measurement_matching_new_means_already_fixed(v10, v11, log):
    m = Measurement(piece_id="back", row=126, stitches=76)
    back = next(p for p in analyze(v10, v11, log.model_copy(update={"measurements": [m]})).pieces
                if p.piece_id == "back")
    assert back.changes[0].status == "already_applied" and back.measurement_verdict == "matches_new"


def test_measurement_confirming_old_removes_measure_item(v10, v11, log):
    m = Measurement(piece_id="back", row=126, stitches=78)
    back = next(p for p in analyze(v10, v11, log.model_copy(update={"measurements": [m]})).pieces
                if p.piece_id == "back")
    assert back.measurement_verdict == "confirms_impact" and not back.needs_measurement


def test_future_only_notice(v10, v11, log):
    rep = analyze(v10, v11, log.model_copy(update={"progress": {"back": 60, "front": 0}}))
    assert rep.decision == "notice"


def test_fidelity_prefers_lifeline(v10, v11, log):
    prefs = log.preferences.model_copy(update={"strategy": "fidelity"})
    back = next(p for p in analyze(v10, v11, log.model_copy(update={"preferences": prefs})).pieces
                if p.piece_id == "back")
    rec = next(o for o in back.options if o.recommended)
    assert rec.kind == "lifeline" and rec.fidelity == "exact" and rec.rework_rows == 46


def test_tolerance_makes_preserve_unviable(v10, v11, log):
    prefs = log.preferences.model_copy(update={"tolerance_cm": 0.5})
    back = next(p for p in analyze(v10, v11, log.model_copy(update={"preferences": prefs})).pieces
                if p.piece_id == "back")
    rec = next(o for o in back.options if o.recommended)
    assert rec.fidelity == "exact"


def test_reconcile_then_reanalyze_is_quiet(v10, v11, log):
    new_log = reconcile_log(v10, v11, log, {"back": "compensate"})
    new_log = new_log.model_copy(update={"based_on_version": "1.1", "processed_revisions": [v11.content_hash()]})
    # 기준 도안을 v1.1 로 바꾼 뒤에도 '실제로 뜬 84단(-2)'이 기록돼 있어야 한다
    assert any(m.row == 84 and m.actual_delta == -2 for m in new_log.modifications)
    assert analyze(v11, v11, new_log).decision == "silent"


def test_reconcile_rip_moves_progress(v10, v11, log):
    new_log = reconcile_log(v10, v11, log, {"back": "rip_exact"})
    assert new_log.progress["back"] == 83
