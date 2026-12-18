"""가상 도안(봄결 래글런)을 실제 도안처럼 생긴 이미지(PNG)와 PDF 로 만든다.

정답은 samples/pattern_*.json 이라, Gemini 가 문서를 얼마나 정확히 읽었는지 채점할 수 있다.
실제 판매 도안은 저작권 때문에 저장소·제출물에 넣지 않는다.

  python scripts/render_sample_docs.py     # samples/docs/ 에 생성

만드는 파일
  pattern_v1.0.png / .pdf      기존 도안
  pattern_v1.1.png / .pdf      정정본 (M 84단 2코 → 4코, 정오표 포함)
  pattern_v1.1_badcount.png    정정본인데 84단 뒤 '남는 코 수' 표기를 디자이너가 안 고친 실수 버전
"""
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.engine.analyze import expand, simulate  # noqa: E402
from app.engine.model import Pattern  # noqa: E402

OUT = ROOT / "samples" / "docs"
W, H, M = 1240, 1754, 90
FONT_CANDIDATES = [
    "C:/Windows/Fonts/malgun.ttf", "C:/Windows/Fonts/malgunbd.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
]


def font(size: int, bold: bool = False):
    for p in FONT_CANDIDATES:
        if Path(p).exists() and (("Bold" in p or "bd" in p) == bold):
            return ImageFont.truetype(p, size)
    for p in FONT_CANDIDATES:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    raise SystemExit("한글 글꼴을 찾지 못했습니다 (Windows: 맑은 고딕).")


def sml(values: dict, sizes: list[str]) -> str:
    """{'S':90,'M':100,'L':110} → '90 (100, 110)' — 뜨개 도안의 사이즈 표기."""
    v = [str(values[s]) for s in sizes]
    return v[0] if len(set(v)) == 1 else f"{v[0]} ({', '.join(v[1:])})"


def counts_after(p: Pattern, piece, row: int) -> dict:
    out = {}
    for s in p.sizes:
        c = simulate(piece.cast_on[s], piece.total_rows[s], expand(piece, s))
        out[s] = c[min(row, piece.total_rows[s])]
    return out


def lines_for(p: Pattern, piece, stale: dict | None = None) -> list[str]:
    """조각 하나의 지시문. stale 은 {단: 코 수 dict} — 일부러 틀리게 적을 '남는 코 수'."""
    S = p.sizes
    out = [f"시작코: {sml(piece.cast_on, S)}코를 잡고 메리야스뜨기로 뜹니다."]
    for r in piece.rules:
        end = r.end_row or r.start_row
        val = r.value if isinstance(r.value, dict) else {s: r.value for s in S}
        what = {"dec": "줄입니다", "inc": "늘립니다"}.get(r.op)
        if r.op == "to":
            text = f"{r.start_row}단: 균등하게 {sml(val, S)}코가 되도록 줄입니다."
            after = r.start_row
        elif end == r.start_row:
            text = f"{r.start_row}단: {sml(val, S)}코 {what}."
            after = r.start_row
        else:
            text = f"{r.start_row}단부터 {end}단까지 {r.every}단마다 {sml(val, S)}코씩 {what}."
            after = end
            if end > min(piece.total_rows.values()):
                text += " (총 단수가 더 적은 사이즈는 마지막 단까지만 합니다.)"
        if r.note:
            text += f" ({r.note.split(':')[0].split(' (')[0]})"
        if r.op != "to" and after < min(piece.total_rows.values()):
            cnt = (stale or {}).get(after) or counts_after(p, piece, after)
            text += f" → {sml(cnt, S)}코"
        out.append(text)
    out.append(f"총 {sml(piece.total_rows, S)}단을 뜨고 코를 쉬어 둡니다.")
    return out


def render(p: Pattern, path_png: Path, errata: list[str] | None = None, stale: dict | None = None,
           front_same: bool = True) -> Image.Image:
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    y = M
    d.text((M, y), p.title, font=font(52, True), fill="black"); y += 80
    d.text((M, y), f"디자인 {p.designer}   ·   버전 {p.version}", font=font(26), fill=(70, 70, 70)); y += 56
    d.line((M, y, W - M, y), fill=(0, 0, 0), width=2); y += 30
    info = [f"사이즈: {' ('.join([p.sizes[0], ', '.join(p.sizes[1:])])})",
            f"게이지: 메리야스뜨기 10cm = {p.gauge.stitches_per_10cm:g}코 × {p.gauge.rows_per_10cm:g}단",
            "표기: 숫자는 S (M, L) 순서입니다. 숫자가 하나면 모든 사이즈 공통입니다."]
    for t in info:
        d.text((M, y), t, font=font(28), fill="black"); y += 46
    if errata:
        y += 14
        box_top = y
        y += 18
        d.text((M + 24, y), "정오표 (수정 내역)", font=font(30, True), fill=(150, 20, 40)); y += 50
        for t in errata:
            d.text((M + 24, y), "• " + t, font=font(27), fill=(150, 20, 40)); y += 44
        y += 10
        d.rectangle((M, box_top, W - M, y), outline=(150, 20, 40), width=3)
        y += 20
    pieces = p.pieces[:1] if front_same else p.pieces
    for piece in pieces:
        y += 26
        d.text((M, y), piece.name, font=font(38, True), fill="black"); y += 64
        for t in lines_for(p, piece, stale):
            y = _wrap(d, t, y)
    if front_same and len(p.pieces) > 1:
        y += 26
        d.text((M, y), p.pieces[1].name, font=font(38, True), fill="black"); y += 64
        _wrap(d, f"{p.pieces[0].name}과 같은 방법으로 뜹니다.", y)
    path_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(path_png)
    return img


def _wrap(d, text, y, width=W - 2 * M - 40):
    f = font(29)
    words, line = text.split(" "), ""
    for w in words:
        test = (line + " " + w).strip()
        if d.textlength(test, font=f) > width and line:
            d.text((M + 20, y), line, font=f, fill="black"); y += 46
            line = w
        else:
            line = test
    d.text((M + 20, y), line, font=f, fill="black")
    return y + 58


def expected_draft(p: Pattern, errata: list[str] | None, stale: dict | None) -> dict:
    """완벽하게 읽었다면 나와야 할 PatternDraft (dry-run 의 추출 결과 대용이자 채점 기준)."""
    back = p.pieces[0]
    sv = lambda d: [{"size": s, "value": d[s]} for s in p.sizes]  # noqa: E731
    rules, stated = [], []
    for r in back.rules:
        val = r.value if isinstance(r.value, dict) else {s: r.value for s in p.sizes}
        end = r.end_row or r.start_row
        rules.append({"start_row": r.start_row, "end_row": None if end == r.start_row else end, "every": r.every,
                      "op": r.op, "values": sv(val), "note": None, "source_quote": f"{r.start_row}단"})
        if r.op != "to" and end < min(back.total_rows.values()):
            cnt = (stale or {}).get(end) or counts_after(p, back, end)
            stated += [{"row": end, "size": s, "stitches": cnt[s], "source_quote": f"{end}단"} for s in p.sizes]
    pieces = [{"piece_id": back.piece_id, "name": back.name, "same_as": None, "cast_on": sv(back.cast_on),
               "total_rows": sv(back.total_rows), "rules": rules, "stated_counts": stated}]
    for other in p.pieces[1:]:
        pieces.append({"piece_id": other.piece_id, "name": other.name, "same_as": back.piece_id,
                       "cast_on": [], "total_rows": [], "rules": [], "stated_counts": []})
    return {"document_type": "written_rows", "craft": "knitting", "title": p.title, "designer": p.designer, "version": p.version, "sizes": p.sizes,
            "stitches_per_10cm": p.gauge.stitches_per_10cm, "rows_per_10cm": p.gauge.rows_per_10cm,
            "changelog": " ".join(errata) if errata else None, "pieces": pieces, "uncertain": []}


def main():
    v10 = Pattern(**json.loads((ROOT / "samples/pattern_v1.0.json").read_text(encoding="utf-8")))
    v11 = Pattern(**json.loads((ROOT / "samples/pattern_v1.1.json").read_text(encoding="utf-8")))
    errata = ["M 사이즈 84단 줄이기 코 수 오류를 바로잡았습니다: 2코 → 4코 (뒤판·앞판 공통)."]
    def save_expected(name, p, er, st=None):
        (OUT / f"{name}.expected.json").write_text(
            json.dumps(expected_draft(p, er, st), ensure_ascii=False, indent=2), encoding="utf-8")

    for p, name, er in ((v10, "pattern_v1.0", None), (v11, "pattern_v1.1", errata)):
        img = render(p, OUT / f"{name}.png", er)
        img.save(OUT / f"{name}.pdf", "PDF", resolution=150)
        save_expected(name, p, er)
    # 실수 버전: 84단 지시는 고쳤지만 그 뒤 '→ 남는 코 수'는 v1.0 값을 그대로 둔 도안
    stale = {84: counts_after(v10, v10.pieces[0], 84)}
    render(v11, OUT / "pattern_v1.1_badcount.png", errata, stale)
    save_expected("pattern_v1.1_badcount", v11, errata, stale)
    print(f"생성: {', '.join(sorted(x.name for x in OUT.iterdir()))}")


if __name__ == "__main__":
    main()
