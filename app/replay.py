"""시나리오 재생 CLI — 브라우저 없이 핵심 장면을 재현하고 실행 기록을 남긴다.

  python -m app.replay                 # 전체 시나리오, 실제 LLM(Gemini 기본)
  python -m app.replay --only 01 06    # 일부만
  python -m app.replay --interactive   # 승인 요청이 오면 터미널에서 직접 승인/거절
  python -m app.replay --dry-run       # API 키 없이 배선만 확인 (LLM 아님, 기록에 표시됨)

실행 기록: runs/<시각>/<시나리오>.json (기계용) + .md (사람용) + summary.md
LangSmith: LANGSMITH_TRACING=true, LANGSMITH_API_KEY 를 설정하면 같은 실행이 trace 로도 남는다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from .envfile import ROOT, load_dotenv

load_dotenv()  # 설정보다 먼저

from .agent.case import load_case  # noqa: E402


def scenario_approval(s: dict):
    def fn(req: dict):
        kind = s.get("approval")
        if kind == "approve":
            return "approve", "승인"
        if kind == "reject":
            return "reject", s.get("approval_message", "사용자가 거절했습니다.")
        return "reject", "승인할 사람이 응답하지 않아 보류합니다."
    return fn


def interactive_approval(req: dict):
    print("\n[승인 요청]", req["name"])
    print(json.dumps(req["args"], ensure_ascii=False, indent=2))
    ans = input("승인할까요? (y = 승인 / 그 외 = 거절): ").strip().lower()
    if ans == "y":
        return "approve", "승인"
    why = input("거절 이유(선택): ").strip() or "사용자가 거절했습니다."
    return "reject", why


def to_markdown(rec: dict, title: str, expect: str) -> str:
    f, chk = rec["final"], rec["server_check"]
    lines = [f"# {rec['scenario']} — {title}", "",
             f"- 실행 ID: `{rec['run_id']}`  시작: {rec['started_at']}  소요: {rec['duration_s']}초",
             f"- 모델: `{rec['model']}`  LLM 호출 수: {rec['llm_calls']}",
             f"- 기대 결과: {expect}",
             f"- **최종 결정: {f['decision']} ({f['reason_code']}) / 행동: {f['action']} / 작업일지 변경: {f['worklog_changed']}**",
             "", "## 입력 이벤트", "```json", json.dumps(rec["input_event"], ensure_ascii=False, indent=2), "```",
             "", "## 사용자 맥락 (이전 상태)", "```json", json.dumps(rec["user_context"], ensure_ascii=False, indent=2), "```",
             "", "## 도구 호출 순서"]
    for i, c in enumerate(rec["tool_calls"], 1):
        out = (c["output"] or "").replace("\n", " ")
        lines.append(f"{i}. `{c['name']}` args={json.dumps(c['args'], ensure_ascii=False)}")
        lines.append(f"   - 결과: {out[:300]}{'…' if len(out) > 300 else ''}")
    lines += ["", "## 승인"]
    lines += [f"- `{a['tool']}` → **{a['decision']}** ({a['message']})" for a in rec["approvals"]] or ["- 승인 요청 없음"]
    v = rec["agent_verdict"] or {}
    lines += ["", "## Deep Agent 제안", f"- 결정: {v.get('decision')} ({v.get('reason_code')})",
              f"- 승인 결과(에이전트 보고): {v.get('approval_outcome')}", "- 근거:"]
    lines += [f"  - [{'확인됨' if e['verified'] else '확인 안 됨'}] `{e['tool']}`: {e['quote']}" for e in chk["evidence"]] or ["  - 없음"]
    lines += ["", "## 서버 검증",
              f"- 서버 판정 {chk['server_decision']} / 에이전트 {chk['agent_decision']} → 일치: {chk['agree']}",
              f"- 사용한 읽기 도구: {', '.join(chk['read_tools_used'])}",
              f"- 근거 확인: {chk['evidence_verified']}, 추천안 유효: {chk['recommended_valid']}, "
              f"근거 없는 숫자: {chk['unsupported_numbers'] or '없음'}",
              f"- 사용자에게 보낸 문장 출처: {chk['message_source']}",
              "", "## 사용자에게 보여 준 결과", "", f['message'] or "(침묵 — 사용자에게 알리지 않음)", "",
              f"사유: {f['reason']}"]
    return "\n".join(lines) + "\n"


def is_quota_error(e: Exception) -> bool:
    text = f"{type(e).__name__} {e}"
    return "RateLimit" in text or "RESOURCE_EXHAUSTED" in text or " 429" in text


def is_busy_error(e: Exception) -> bool:
    text = f"{type(e).__name__} {e}"
    return "503" in text or "UNAVAILABLE" in text or "overloaded" in text.lower()


def collect_records(runs_root: Path) -> dict[str, tuple[Path, dict]]:
    """runs/ 아래 모든 실행 폴더에서, 시나리오마다 실제 LLM 으로 끝까지 돈 가장 최근 기록을 고른다."""
    best: dict[str, tuple[Path, dict]] = {}
    for d in sorted(p for p in runs_root.glob("*") if p.is_dir() and not p.name.startswith("submission")):
        for f in d.glob("*.json"):
            try:
                rec = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(rec, dict) or "final" not in rec or "dry-run" in str(rec.get("model", "")):
                continue
            sid = rec.get("scenario_id") or f.stem
            if sid not in best or f.stat().st_mtime > best[sid][0].stat().st_mtime:
                best[sid] = (f, rec)
    return best


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="LoopBack 시나리오 재생")
    ap.add_argument("--only", nargs="*", help="시나리오 ID 앞부분 (예: 01 06)")
    ap.add_argument("--model", help="예: google_genai:gemini-flash-latest (기본은 LOOPBACK_LLM_MODEL)")
    ap.add_argument("--dry-run", action="store_true", help="API 키 없이 배선 확인 (LLM 아님)")
    ap.add_argument("--interactive", action="store_true", help="승인 요청을 터미널에서 직접 응답")
    ap.add_argument("--out", default=None, help="기록 폴더 (기본 runs/<시각>)")
    ap.add_argument("--pause", type=float, default=0, help="시나리오 사이 대기 초 (Gemini 무료 등급이면 20 권장)")
    ap.add_argument("--skip-done", action="store_true",
                    help="이미 실제 LLM 기록이 있는 시나리오는 건너뜀 (하루 사용량 한도가 있을 때 이어서 실행)")
    args = ap.parse_args(argv)

    load_dotenv()
    from .agent.deep import get_model, run_case

    from .agent.pattern_reader import make_extractor

    if args.dry_run:
        from .agent.dryrun import NAME, ScriptedPolicyModel
        model_factory = lambda: (ScriptedPolicyModel(), NAME)  # noqa: E731
        extractor = make_extractor(None, dry_run=True)
    else:
        name = args.model or os.getenv("LOOPBACK_LLM_MODEL")
        if (name or "google_genai").startswith("google_genai") and not os.getenv("GOOGLE_API_KEY"):
            print("GOOGLE_API_KEY 가 없습니다. .env 또는 .env.local 에 넣거나 --dry-run 으로 배선만 확인하세요.", file=sys.stderr)
            return 2
        model_factory = lambda: get_model(name)  # noqa: E731
        from .agent.deep import DEFAULT_MODEL
        extractor = make_extractor(name or DEFAULT_MODEL)

    scenarios = json.loads((ROOT / "events" / "scenarios.json").read_text(encoding="utf-8"))
    if args.only:
        scenarios = [s for s in scenarios if any(s["id"].startswith(o) for o in args.only)]
    if args.skip_done and not args.dry_run:
        done = collect_records(ROOT / "runs")
        skipped = [s["id"] for s in scenarios if s["id"] in done]
        scenarios = [s for s in scenarios if s["id"] not in done]
        if skipped:
            print(f"이미 기록이 있어 건너뜀: {', '.join(skipped)}")
        if not scenarios:
            print("모든 시나리오의 실제 실행 기록이 있습니다.")
            return 0
    out = Path(args.out) if args.out else ROOT / "runs" / time.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)

    rows, quota_fail = [], 0
    for i, s in enumerate(scenarios):
        if i and args.pause:
            time.sleep(args.pause)
        try:
            case = load_case(ROOT, s, extractor)
        except Exception as e:  # noqa: BLE001
            print(f"  준비 실패: {type(e).__name__}: {str(e)[:200]}", flush=True)
            rows.append((s["id"], s["expect"], "ERROR", "-", "-", "-"))
            continue
        approval = interactive_approval if args.interactive else scenario_approval(s)
        print(f"▶ {s['id']} {s['title']}", flush=True)
        rec, err = None, None
        for attempt in range(2):  # 분당 한도(429)·일시 과부하(503)는 1분 쉬고 한 번만 다시 시도
            if attempt:
                print(f"  {type(err).__name__} — 65초 쉬고 다시 시도합니다 (분당 한도·일시 과부하일 수 있음)", flush=True)
                time.sleep(65)
                case = load_case(ROOT, s, extractor)
            model, model_name = model_factory()
            try:
                rec = run_case(case, model=model, model_name=model_name, approval_fn=approval, scenario_id=s["id"])
                break
            except Exception as e:  # noqa: BLE001 — 한 시나리오 실패가 전체를 멈추지 않게
                err = e
                if not (is_quota_error(e) or is_busy_error(e)):
                    break
        if rec is None:
            e = err
            print(f"  실패: {type(e).__name__}: {str(e)[:200]}", flush=True)
            rows.append((s["id"], s["expect"], "ERROR", "-", "-", "-"))
            quota_fail = quota_fail + 1 if is_quota_error(e) else 0
            if quota_fail >= 2:
                left = [x["id"].split("_")[0] for x in scenarios[i + 1:]]
                print("\n1분 쉬고 다시 해도 한도에 연속 2번 걸려 멈춥니다. 하루 한도라면 미국 태평양 시간 자정(한국 오후 5시)에 풀립니다.")
                print("이어서 실행: python -m app.replay --pause 20 --skip-done"
                      + (f"   (남은 시나리오: {' '.join(left)})" if left else ""))
                break
            continue
        quota_fail = 0
        (out / f"{s['id']}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        (out / f"{s['id']}.md").write_text(to_markdown(rec, s["title"], s["expect"]), encoding="utf-8")
        f, chk = rec["final"], rec["server_check"]
        print(f"  → {f['decision']} / {f['action']}  (에이전트 {chk['agent_decision']}, 일치 {chk['agree']}, "
              f"근거 {chk['evidence_verified']})", flush=True)
        rows.append((s["id"], s["expect"], f"{f['decision']} / {f['action']}", str(chk["agree"]),
                     chk["evidence_verified"], rec["model"]))

    summary = ["# 실행 기록 요약", "", "| 시나리오 | 기대 | 최종 결정 / 행동 | 에이전트-서버 일치 | 근거 확인 | 모델 |",
               "|---|---|---|---|---|---|"] + [f"| {' | '.join(r)} |" for r in rows]
    (out / "summary.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
    print(f"\n기록 저장: {out}")
    return 0 if all(r[2] != "ERROR" for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
