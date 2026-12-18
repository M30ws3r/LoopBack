"""도안 문서 읽기: 파일 형식 검증, 정답 초안 검산, 표기 실수 적발, 표현 방식과 무관한 해시."""
import json

import pytest

from app.agent.pattern_reader import DocumentError, load_draft_json, sniff_mime, verify_draft
from app.engine.model import Pattern
from conftest import ROOT, load

DOCS = ROOT / "samples" / "docs"


def test_sniff_accepts_only_known_formats():
    assert sniff_mime((DOCS / "pattern_v1.1.png").read_bytes()) == "image/png"
    assert sniff_mime((DOCS / "pattern_v1.1.pdf").read_bytes()) == "application/pdf"
    for bad in (b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"MZ\x90\x00", b"GIF89a"):
        with pytest.raises(DocumentError):
            sniff_mime(bad)
    with pytest.raises(DocumentError):
        sniff_mime(b"%PDF-" + b"0" * (10 * 1024 * 1024))


@pytest.mark.parametrize("name,truth", [("pattern_v1.0", "pattern_v1.0.json"), ("pattern_v1.1", "pattern_v1.1.json")])
def test_perfect_reading_passes_and_equals_ground_truth(name, truth):
    rep = verify_draft(load_draft_json(DOCS / f"{name}.expected.json"), source=name, mime="image/png",
                       pattern_id="bomgyeol-raglan")
    assert rep.ok and rep.checked_counts == 18
    assert Pattern(**rep.pattern).content_hash() == Pattern(**load(truth)).content_hash()


def test_stale_count_in_document_is_caught():
    rep = verify_draft(load_draft_json(DOCS / "pattern_v1.1_badcount.expected.json"), source="bad", mime="image/png",
                       pattern_id="bomgyeol-raglan")
    assert not rep.ok
    m = rep.mismatches[0]
    assert (m["row"], m["size"], m["stated"], m["computed"]) == (84, "M", 90, 88)


def test_misread_number_is_caught():
    data = json.loads((DOCS / "pattern_v1.1.expected.json").read_text(encoding="utf-8"))
    data["pieces"][0]["rules"][1]["values"][1]["value"] = 3      # 84단 M 을 4 대신 3 으로 잘못 읽음
    from app.agent.pattern_reader import PatternDraft
    rep = verify_draft(PatternDraft(**data), source="misread", mime="image/png", pattern_id="bomgyeol-raglan")
    assert not rep.ok and any(m["row"] == 84 and m["size"] == "M" for m in rep.mismatches)


def test_uncertain_reading_is_not_ok():
    data = json.loads((DOCS / "pattern_v1.1.expected.json").read_text(encoding="utf-8"))
    data["uncertain"] = ["140단 목표 코 수가 흐릿함"]
    from app.agent.pattern_reader import PatternDraft
    assert not verify_draft(PatternDraft(**data), source="x", mime="image/png").ok


def test_hash_ignores_value_representation(v10):
    data = v10.model_dump()
    for p in data["pieces"]:
        for r in p["rules"]:
            if isinstance(r["value"], int):
                r["value"] = {s: r["value"] for s in data["sizes"]}   # 공통 숫자 → 사이즈별 숫자
        p["rules"].reverse()                                          # 규칙 순서도 바꿈
    assert Pattern(**data).content_hash() == v10.content_hash()


def test_other_titled_document_gets_other_pattern_id(v10):
    from app.agent.pattern_reader import _same_pattern_id
    assert _same_pattern_id(v10, "봄결 래글런  풀오버") == "bomgyeol-raglan"
    assert _same_pattern_id(v10, "하늘 가디건") is None


def test_unsupported_chart_is_held_not_guessed():
    rep = verify_draft(load_draft_json(DOCS / "chart_unsupported.expected.json"), source="chart", mime="image/png")
    assert not rep.ok and rep.reason_code == "UNSUPPORTED_DOCUMENT" and rep.pattern is None
    assert "지원 범위 밖" in rep.summary()


def test_crochet_written_rows_is_still_unsupported():
    from app.agent.pattern_reader import PatternDraft
    data = json.loads((DOCS / "pattern_v1.1.expected.json").read_text(encoding="utf-8"))
    data["craft"] = "crochet"
    assert verify_draft(PatternDraft(**data), source="x", mime="image/png").reason_code == "UNSUPPORTED_DOCUMENT"
