# 12_unsupported_chart_hold — 기호 차트(코바늘 모티브) 이미지가 도착 → 지원 범위 밖으로 보류

- 실행 ID: `12_unsupported_chart_hold-ab74efb64c5d`  시작: 2026-12-20T23:16:33  소요: 7.91초
- 모델: `google_genai:gemini-flash-lite-latest`  LLM 호출 수: 3
- 기대 결과: hold / UNSUPPORTED_DOCUMENT
- **최종 결정: hold (UNSUPPORTED_DOCUMENT) / 행동: hold / 작업일지 변경: False**

## 입력 이벤트
```json
{
  "kind": "pattern_document",
  "source": "사용자가 저장해 둔 도안 사진",
  "received_at": "2026-12-19T12:00:00+0900",
  "filename": "chart_unsupported.png",
  "bytes": 30665,
  "extraction": {
    "ok": false,
    "model": "google_genai:gemini-flash-lite-latest",
    "checked_counts": 0,
    "mismatches": [],
    "errors": [
      "지원 범위 밖 문서: 기호 차트(칸마다 코) (코바늘)"
    ],
    "uncertain": []
  }
}
```

## 사용자 맥락 (이전 상태)
```json
{
  "size": "M",
  "based_on_version": "1.0",
  "progress": {
    "back": 126,
    "front": 0
  },
  "modifications": [],
  "preferences": {
    "strategy": "preserve",
    "tolerance_cm": 1.0,
    "stitches_per_minute": 25.0
  },
  "ledger": []
}
```

## 도구 호출 순서
1. `read_incoming_event` args={}
   - 결과: <external_data>{"kind": "pattern_document", "source": "사용자가 저장해 둔 도안 사진", "received_at": "2026-12-19T12:00:00+0900", "filename": "chart_unsupported.png", "extraction_ok": false, "note": "도안 문서(이미지·PDF)입니다. read_extraction_report 로 읽기·검산 결과를 확인하세요."}</external_data>
2. `read_worklog` args={}
   - 결과: {"pattern_id": "bomgyeol-raglan", "based_on_version": "1.0", "size": "M", "progress": {"back": 126, "front": 0}, "modifications": [], "measurements": [], "lifelines": [{"piece_id": "back", "row": 80}], "preferences": {"strategy": "preserve", "tolerance_cm": 1.0, "stitches_per_minute": 25.0}}
3. `read_revision_ledger` args={}
   - 결과: {"incoming_content_hash": null, "entries": []}
4. `read_extraction_report` args={}
   - 결과: <external_data>{"ok": false, "source": "chart_unsupported.png", "mime": "image/png", "document_type": "symbol_chart", "craft": "crochet", "reason_code": "UNSUPPORTED_DOCUMENT", "errors": ["지원 범위 밖 문서: 기호 차트(칸마다 코) (코바늘)"], "mismatches": [], "uncertain": [], "checked_counts": 0, "model": "google_gena…
5. `AgentVerdict` args={"reason_code": "UNSUPPORTED_DOCUMENT", "user_message": "새로 도착한 도안 문서는 지원 범위 밖의 문서(기호 차트(칸마다 코) — 코바늘)입니다. 현재는 글로 된 단별 지시가 있는 평면 대바늘 도안만 읽을 수 있어 처리를 보류합니다.", "decision": "hold", "recommended": [], "evidence": [{"tool": "read_extraction_report", "quote": "\"UNSUPPORTED_DOCUMENT\""}, {"tool": "read_extraction_report", "quote": "\"지원 범위 밖 문서: 기호 차트(칸마다 코) (코바늘)\""}, {"tool": "read_extraction_report", "quote": "\"지금은 글로 된 단별 지시가 있는 평면 대바늘 도안만 읽습니다.\""}], "approval_outcome": "not_requested"}
   - 결과: Returning structured response: decision='hold' reason_code='UNSUPPORTED_DOCUMENT' user_message='새로 도착한 도안 문서는 지원 범위 밖의 문서(기호 차트(칸마다 코) — 코바늘)입니다. 현재는 글로 된 단별 지시가 있는 평면 대바늘 도안만 읽을 수 있어 처리를 보류합니다.' recommended=[] evidence=[Evidence(tool='read_extraction_report', quote='"UNSUPPORTED_DOCUMENT"'), Eviden…

## 승인
- 승인 요청 없음

## Deep Agent 제안
- 결정: hold (UNSUPPORTED_DOCUMENT)
- 승인 결과(에이전트 보고): not_requested
- 근거:
  - [확인됨] `read_extraction_report`: "UNSUPPORTED_DOCUMENT"
  - [확인됨] `read_extraction_report`: "지원 범위 밖 문서: 기호 차트(칸마다 코) (코바늘)"
  - [확인됨] `read_extraction_report`: "지금은 글로 된 단별 지시가 있는 평면 대바늘 도안만 읽습니다."

## 서버 검증
- 서버 판정 hold / 에이전트 hold → 일치: True
- 사용한 읽기 도구: read_extraction_report, read_incoming_event, read_revision_ledger, read_worklog
- 근거 확인: 3/3, 추천안 유효: True, 근거 없는 숫자: 없음
- 사용자에게 보낸 문장 출처: agent

## 사용자에게 보여 준 결과

새로 도착한 도안 문서는 지원 범위 밖의 문서(기호 차트(칸마다 코) — 코바늘)입니다. 현재는 글로 된 단별 지시가 있는 평면 대바늘 도안만 읽을 수 있어 처리를 보류합니다.

사유: 확인 불가로 보류합니다. 지원 범위 밖 — 이 문서는 '기호 차트(칸마다 코)' 형식이라 자동으로 읽지 않았습니다. 지금은 글로 된 단별 지시가 있는 평면 대바늘 도안만 읽습니다.
