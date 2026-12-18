"""제출용 ZIP 만들기.

  python scripts/make_submission.py                 # 가장 최근 runs/<시각> 을 runs/submission 으로 복사하고 ZIP 생성
  python scripts/make_submission.py --runs runs/20261219-101500

- 비밀값·개인 데이터는 넣지 않는다: .env·.env.local 등(.env.example 만 포함), .secrets/, certs/, data/, .venv/, __pycache__, 다른 runs/ 폴더
- dry-run 기록만 있으면 경고한다 (제출용 실행 기록은 실제 LLM 으로 만든 것이어야 함)
- ZIP 은 프로젝트 폴더 바깥(한 단계 위)에 만든다
"""
import argparse
import json
import shutil
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXCLUDE_DIRS = {".venv", ".secrets", "certs", "data", "__pycache__", ".pytest_cache", ".git"}
EXCLUDE_FILES = {".env"}

ap = argparse.ArgumentParser()
ap.add_argument("--runs", help="제출할 실행 기록 폴더 (기본: runs/ 안 가장 최근 폴더)")
args = ap.parse_args()

runs_root = ROOT / "runs"
src = Path(args.runs) if args.runs else max(
    (p for p in runs_root.glob("*") if p.is_dir() and p.name != "submission"), default=None,
    key=lambda p: p.stat().st_mtime)
if src is None or not src.exists():
    sys.exit("실행 기록이 없습니다. 먼저 `python -m app.replay --pause 20` 을 실행하세요.")

records = [json.loads(p.read_text(encoding="utf-8")) for p in src.glob("*.json")]
if not records:
    sys.exit(f"{src} 에 실행 기록(.json)이 없습니다.")
if any("dry-run" in r.get("model", "") for r in records):
    print("경고: dry-run(LLM 아님) 기록이 섞여 있습니다. 제출용은 실제 모델로 다시 실행하세요.")
if len(records) < 5:
    print(f"경고: 실행 기록이 {len(records)}건입니다. 대회 요건은 5건 이상입니다.")

dst = runs_root / "submission"
dst.mkdir(parents=True, exist_ok=True)
for p in src.iterdir():
    if p.is_file():
        shutil.copy2(p, dst / p.name)
(dst / "SOURCE.txt").write_text(f"copied from {src.name} at {time.strftime('%Y-%m-%d %H:%M:%S')}\n", encoding="utf-8")

out = ROOT.parent / f"LoopBack_submission_{time.strftime('%Y%m%d-%H%M')}.zip"
n = 0
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for p in sorted(ROOT.rglob("*")):
        rel = p.relative_to(ROOT)
        parts = set(rel.parts)
        secret_env = rel.name.startswith(".env") and rel.name != ".env.example"  # .env, .env.local 등
        if parts & EXCLUDE_DIRS or rel.name in EXCLUDE_FILES or secret_env or not p.is_file():
            continue
        if rel.parts[0] == "runs" and (len(rel.parts) < 2 or rel.parts[1] != "submission"):
            continue
        if rel.suffix in (".pyc", ".db", ".db-wal", ".db-shm"):
            continue
        z.write(p, Path("LoopBack") / rel)
        n += 1
print(f"ZIP 생성: {out} ({n}개 파일, 실행 기록 {len(records)}건 포함)")
