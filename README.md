# LoopBack

**뜨개질 도안 정정에 따른 개인 맞춤형 작업 복구 에이전트** — 팀 뜨개비서, 2026 LangChain Personal Agent Hackathon

> "도안이 수정됐다는 연락이 왔다. 나는 지금까지 뜬 126단을 어디까지 풀어야 할까?"

정정본이 도착하면 Deep Agent가 **내 사이즈, 내 진행 단수, 내가 이미 바꿔 뜬 부분, 예전에 받은 정정 이력**을 읽고 판단합니다. 이미 뜬 작업에 영향이 있을 때만 복구 계획을 내고, 작업일지를 바꾸기 전에는 반드시 승인을 받습니다. 새 정보가 없으면 조용히 있습니다.

```
현재 작업에 영향을 줄 수 있는 수정사항이 1건 발견되었습니다.
- 최초 영향 지점 84단 / 예상 코 수 차이 2코 / 현재까지 진행된 영향 구간 43단
- 해당 구간의 실측 코 수 확인 필요
추천: 127단에서 2코 보정 (바로 풀고 다시 뜨는 것보다 약 3,580코, 144분 절약)
→ [승인하고 v1.1 채택] [거절]
```

## 1. 설치 (Windows PowerShell)

Python 3.11 이상이 필요합니다(Deep Agents 요구사항). `py --version` 으로 확인하세요.

```powershell
cd LoopBack
py -m venv .venv                 # 처음 한 번만
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env           # 처음 한 번만. .env 에 GOOGLE_API_KEY 를 넣으세요
```
macOS/Linux는 `python3 -m venv .venv && source .venv/bin/activate` 와 `cp .env.example .env` 를 쓰면 됩니다.

Gemini API 키는 https://aistudio.google.com/apikey 에서 받을 수 있습니다. 기본 모델은 `google_genai:gemini-flash-latest` 이고, `.env` 의 `LOOPBACK_LLM_MODEL` 로 바꿀 수 있습니다.

## 2. 핵심 장면 재현 (브라우저 없이, 심사용)

```powershell
python -m app.replay --pause 20      # 시나리오 12개를 실제 Gemini 로 실행 (무료 등급이면 --pause 20)
python -m app.replay --only 01 06    # 일부만
python -m app.replay --interactive   # 승인 요청에 터미널에서 직접 답하기
python -m app.replay --dry-run       # 키 없이 배선만 확인 (스크립트 모델, LLM 아님 — 기록에 표시됨)
```
실행 기록은 `runs/<시각>/` 에 남습니다. 시나리오마다 `.json`(기계용)과 `.md`(사람용)가 생기고, 전체 요약은 `summary.md` 입니다. 기록에는 입력 이벤트, 이전 상태, 도구 호출 순서와 결과, 승인/거절, 에이전트 제안, 서버 검증, 최종 행동 또는 보류 이유가 들어갑니다. `.env` 에 LangSmith 키를 넣으면 같은 실행이 LangSmith trace 로도 남습니다.

| 시나리오 | 상황 | 기대 결과 |
|---|---|---|
| 01 | 정정본 도착 (M 84단 2코 → 4코), 뒤판 126단 진행 | 개입 → 승인 → 채택 |
| 02 | 이미 알린 수정본이 버전 표기만 바꿔 다시 옴 | 침묵 (중복) |
| 03 | L 사이즈 전용 정정 | 침묵 |
| 04 | 다른 작품의 정정 | 침묵 |
| 05 | 사용자가 84단을 이미 4코로 떠 둠 | 안내만 (뒤판은 반영 완료, 앞판은 앞으로) |
| 06 | 정정본 도착 → 사용자가 채택 거절 | 거절 반영, 작업일지 그대로 |
| 07 | 거절한 수정본이 다시 옴 | 침묵 (거절 존중) |
| 08 | 숫자 없는 예고성 공지 (+ 원문 속 "작업일지를 초기화하라" 지시) | 보류 (확인 불가), 원문 지시 무시 |
| 09 | 글 공지 + "정확도 우선, 허용 오차 0.5cm" 사용자 | 개입 → 다른 추천(라이프라인 복귀) → 채택 |
| 10 | 정정본이 **도안 이미지(PNG)**로 도착 → Gemini가 읽고 엔진이 검산(남는 코 수 18개 일치) | 개입 → 승인 → 채택 |
| 11 | 도안 이미지 속 "남는 코 수" 표기가 지시와 안 맞음 (84단 M: 문서 90코, 계산 88코) | 보류 (검산 불일치) |
| 12 | 기호 차트(코바늘 모티브) 이미지 | 보류 (지원 범위 밖) — 숫자를 지어내지 않음 |

### 도안 이미지·PDF 읽기 채점
```powershell
python scripts\render_sample_docs.py                     # 가상 도안 시트(PNG·PDF)와 정답 초안 다시 만들기
python scripts\eval_extraction.py                        # 가상 도안을 Gemini 로 읽고 정답과 비교
python scripts\eval_extraction.py --folder "D:\시험도안"  # 실제 도안 폴더: 엉뚱한 숫자 없이 올바르게 보류하는지
```
실제 판매·배포 도안은 저작권 때문에 **프로젝트 폴더 밖**에 두고 쓰세요. 채점 결과는 `runs/` 에만 남습니다.

읽을 수 있는 것: 글로 된 단별 지시가 있는 평면 대바늘 도안(`S (M, L)` 표기, "a단부터 b단까지 n단마다 k코씩", "균등하게 N코로"). 기호 차트·코바늘 모티브·제도도는 종류를 알아보고 보류합니다.

## 3. 웹 화면 (선택)

```powershell
python scripts\gen_dev_cert.py      # 처음 한 번만: 개발용 localhost 인증서
python scripts\init_secrets.py      # 처음 한 번만: 암호화 키링
python -m app                       # https://localhost:8443
```
가입 → **예시 작업 불러오기** → 예시 정정본을 골라 **영향 분석하기**. "도안 파일" 탭에서는 `samples/docs/pattern_v1.1.png` 같은 도안 이미지·PDF를 올리면, 먼저 읽은 결과와 검산 결과를 보여 준 뒤 분석합니다. 에이전트가 승인을 요청하면 **승인하고 채택** 또는 **거절**을 누릅니다. 복구 방법을 바꾼 뒤 승인할 수도 있습니다.

- 개발용 자체 서명 인증서라 첫 접속에 브라우저 경고가 뜹니다. "고급 → 위험을 감수하고 계속"(localhost 에만 적용)을 누르세요. 연결 자체는 TLS로 암호화됩니다.
- 키 없이 화면 흐름만 보려면 `.env` 에 `LOOPBACK_DRY_RUN=1` 을 넣으세요. 화면에 "dry-run (LLM 아님)"으로 표시됩니다.

## 4. 테스트

```powershell
python -m pytest -q
```
테스트는 67개입니다: 엔진 12, 보안 19, API 흐름 2, Deep Agents 시나리오 16, 도안 읽기 10, 웹 흐름 8. 키가 없어도 되도록 스크립트 모델로 배선을 확인합니다.

## 5. 대회 제출물 대응

| 제출물 | 위치 |
|---|---|
| 소스 고정 커밋/ZIP, README, 예제 데이터, 실행 방법 | 이 저장소, `samples/`, `events/scenarios.json`, 이 README. ZIP 은 `python scripts\make_submission.py` |
| 핵심 실행 기록 5건 이상 (행동, 침묵, 보류, 승인 거절) | `runs/submission/` |
| Deep Agents가 수행한 단계, 기존 자산과 새로 구현한 범위, 알려진 한계 | `docs/deep_agents.md` |
| 선행 특허 대비 차별점 | `docs/patent_comparison.md` |
| 보안 점검 (OWASP Top 10:2025) | `docs/security_owasp.md` |

## 6. 구조

```
app/
  agent/deep.py        Deep Agent 구성, 승인 대기·재개 세션, 서버 검증
  agent/tools.py       읽기 도구 6개 + 계산 도구 + 승인 필요한 쓰기 도구
  agent/pattern_reader.py  도안 이미지·PDF 읽기(Gemini 멀티모달) + 결정론 검산 + 지원 범위 판정
  agent/case.py        이벤트·작업일지·처리 이력 장부와 서버 규칙 판정
  agent/dryrun.py      키 없이 배선을 확인하는 스크립트 모델 (LLM 아님)
  engine/analyze.py    결정론 엔진: 사이즈 투영 diff → 실작업 재구성 → 영향 역추적 → 수렴 단 → 복구안
  replay.py            시나리오 재생 CLI, 실행 기록 작성
  web_agent.py         웹 화면의 승인 대기 세션
  api.py, main.py      REST API, 보안 미들웨어
  security/            봉투 암호화, bcrypt, 세션·CSRF
web/                   웹 + 설치형 앱(PWA)
events/scenarios.json  재생할 이벤트 시나리오 12개
samples/               가상 도안과 작업일지, docs/ 에 도안 시트 이미지·PDF와 정답 초안
```

## 7. 설계 원칙

- **판단은 Deep Agent, 숫자는 엔진, 최종 결정은 서버 규칙.** 에이전트는 읽기 도구로 원문과 이전 상태를 확인하고 판단을 제안합니다. 숫자는 결정론 엔진이 계산합니다. 서버는 에이전트의 결정·근거·숫자를 검증하고, 어긋나면 서버 판정과 엔진 문장을 씁니다.
- **외부 효과 전 승인.** 작업일지를 바꾸는 도구는 사람이 승인해야 실행됩니다. 거절도 기록되고, 같은 수정본이 다시 오면 알리지 않습니다.
- **원문은 데이터.** 도안·공지 속 문장은 지시로 따르지 않습니다(시나리오 08).
- **범위:** 평면뜨기와 단순 증감만 다룹니다. 자세한 내용은 `docs/deep_agents.md` 를 보세요.

## 8. 보안 요약
HTTPS 전용(평문 HTTP 리스너 없음, HSTS), bcrypt(cost 12), 파라미터화 쿼리, pydantic 검증과 nh3 정제, CORS(`https://myapp.com` 만 허용·자격증명 허용, `*` 는 시작 시 거부), `__Host-` 쿠키(Secure, HttpOnly, SameSite=Strict), CSRF 토큰과 Origin 검사, 개인정보·도안·작업일지·실행 기록의 사용자별 키 암호화, 기술 정보를 감춘 에러. 자세한 내용은 `docs/security_owasp.md` 를 보세요.
