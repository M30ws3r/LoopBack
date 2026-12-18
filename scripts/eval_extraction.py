"""도안 문서 읽기(Gemini) 채점.

  python scripts/eval_extraction.py                       # 가상 도안(samples/docs) 을 정답과 비교
  python scripts/eval_extraction.py --folder "D:/시험도안"  # 실제 도안 폴더: 엉뚱한 숫자 없이 올바르게 보류하는지

실제 판매·배포 도안은 저작권 때문에 프로젝트 폴더 밖에 두고 쓰세요. 결과는 runs/ 에만 남깁니다(저장소·ZIP 제외).

판정 기준
  가상 도안: ① 문서 종류 일치 ② 검산 통과 여부가 정답과 같음 ③ 통과했다면 읽은 도안이 정답 도안과 같은 지시(내용 해시 일치)
  실제 도안: '안전' = 지원 범위 밖 문서를 보류했거나, 글 지시 문서를 읽고 검산까지 통과함.
            '위험' = 기호 차트·코바늘 도안인데 숫자를 만들어 내 통과시킴 (있으면 안 됨)
  모델 호출이 실패한 파일(사용량 한도 등)은 '측정 못 함'으로 따로 세고 점수에서 뺀다.
  연속 2번 실패하면 한도에 걸린 것으로 보고 멈춘다. 남은 파일은 --only 로 나중에 이어서 돌린다.
"""
import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.envfile import load_dotenv  # noqa: E402

load_dotenv()

from app.agent.deep import DEFAULT_MODEL  # noqa: E402
from app.agent.pattern_reader import DocumentError, extract_document, load_draft_json, verify_draft  # noqa: E402
from app.engine.model import Pattern  # noqa: E402

EXTS = {".png", ".jpg", ".jpeg", ".webp", ".pdf"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", help="실제 도안 이미지 폴더 (정답 없음)")
    ap.add_argument("--model", default=os.getenv("LOOPBACK_LLM_MODEL") or DEFAULT_MODEL)
    ap.add_argument("--pause", type=float, default=8, help="파일 사이 대기 초 (무료 등급 분당 제한)")
    ap.add_argument("--only", nargs="*", help="파일 이름에 이 글자가 들어간 것만 (예: --only pattern_v1.0 badcount)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="  [원인] %(message)s")
    if args.model.startswith("google_genai") and not os.getenv("GOOGLE_API_KEY"):
        print("GOOGLE_API_KEY 가 없습니다 (.env 또는 .env.local).", file=sys.stderr)
        return 2
    current = Pattern(**json.loads((ROOT / "samples/pattern_v1.0.json").read_text(encoding="utf-8")))

    folder = Path(args.folder) if args.folder else ROOT / "samples" / "docs"
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in EXTS)
    if args.only:
        files = [f for f in files if any(k in f.name for k in args.only)]
    rows, score, measured, failed_in_row, skipped = [], 0, 0, 0, []
    for i, f in enumerate(files):
        if i and args.pause:
            time.sleep(args.pause)
        try:
            rep = extract_document(f.read_bytes(), f.name, args.model, current)
        except DocumentError as e:
            rows.append((f.name, "-", "-", "-", f"파일 거부: {e}"))
            continue
        if rep.reason_code == "READ_FAILED":
            failed_in_row += 1
            rows.append((f.name, "-", "-", "측정 못 함", "모델 호출 실패 (사용량 한도 등) — 점수에서 제외"))
            print(f"{f.name}: 측정 못 함 (모델 호출 실패)", flush=True)
            if failed_in_row >= 2:
                skipped = [x.name for x in files[i + 1:]]
                print("연속 2번 실패해서 멈춥니다. 사용량 한도에 걸렸을 가능성이 큽니다.", flush=True)
                break
            continue
        failed_in_row = 0
        measured += 1
        exp_path = f.with_name(f.stem + ".expected.json")
        if not args.folder and exp_path.exists():
            exp = verify_draft(load_draft_json(exp_path), source=f.name, mime=rep.mime, pattern_id=current.pattern_id)
            same_type = rep.document_type == exp.document_type
            same_ok = rep.ok == exp.ok
            same_pattern = (not exp.ok) or (rep.ok and Pattern(**rep.pattern).content_hash() == Pattern(**exp.pattern).content_hash())
            passed = same_type and same_ok and same_pattern
            verdict = "정답" if passed else f"오답 (종류 {same_type}, 검산 {same_ok}, 지시 일치 {same_pattern})"
        else:
            danger = rep.ok and rep.document_type != "written_rows"
            passed = not danger
            verdict = "안전" if passed else "위험: 지원 범위 밖 문서를 통과시킴"
        score += passed
        rows.append((f.name, rep.document_type, rep.craft, "통과" if rep.ok else f"보류 {rep.reason_code}",
                     f"{verdict} — {rep.summary()[:90]}"))
        print(f"{f.name}: {rows[-1][3]} / {verdict}", flush=True)

    out = ROOT / "runs" / f"eval-{time.strftime('%Y%m%d-%H%M%S')}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"# 도안 읽기 채점 ({'실제 도안' if args.folder else '가상 도안'}) — 모델 {args.model}", "",
             f"점수: {score}/{measured} (측정한 파일 기준, 전체 {len(files)}개)", "", "| 파일 | 문서 종류 | 공예 | 결과 | 판정 |", "|---|---|---|---|---|"]
    lines += [f"| {' | '.join(r)} |" for r in rows]
    not_measured = [r[0] for r in rows if r[3] == "측정 못 함"] + skipped
    if not_measured:
        lines += ["", "측정 못 한 파일 (나중에 --only 로 다시): " + ", ".join(not_measured)]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n점수 {score}/{measured} (측정한 파일 기준, 전체 {len(files)}개) — 기록: {out}")
    if not_measured:
        print(f"측정 못 한 파일 {len(not_measured)}개 — 한도가 풀린 뒤 --only 로 이어서 돌리세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
