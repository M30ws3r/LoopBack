# 제출용 실행 기록

| 시나리오 | 최종 결정 / 행동 | 에이전트-서버 일치 | 근거 확인 | 모델 | 원본 폴더 |
|---|---|---|---|---|---|
| 01_revision_arrives_approve | intervene / adopted | True | 4/4 | google_genai:gemini-flash-latest | 20261219-030714 |
| 02_same_revision_resent | silent / silent | True | 3/3 | google_genai:gemini-flash-latest | 20261219-201909 |
| 03_other_size_only | silent / silent | True | 3/3 | google_genai:gemini-flash-latest | 20261220-223319 |
| 04_other_pattern | silent / silent | True | 3/3 | google_genai:gemini-flash-latest | 20261220-223319 |
| 05_user_already_fixed | notice / notified | True | 4/4 | google_genai:gemini-flash-latest | 20261219-201909 |
| 06_approval_rejected | intervene / approval_rejected | True | 2/4 | google_genai:gemini-flash-lite-latest | 20261219-213010 |
| 07_resent_after_reject | silent / silent | True | 3/3 | google_genai:gemini-flash-latest | 20261220-223319 |
| 08_vague_notice_hold | hold / hold | True | 3/3 | google_genai:gemini-flash-latest | 20261219-030714 |
| 09_notice_text_fidelity_pref | intervene / adopted | True | 4/4 | google_genai:gemini-flash-latest | 20261220-223319 |
| 10_document_image_arrives | intervene / adopted | True | 3/3 | google_genai:gemini-flash-latest | 20261220-223319 |
| 11_document_count_mismatch_hold | hold / hold | True | 3/3 | google_genai:gemini-flash-lite-latest | 20261220-231545 |
| 12_unsupported_chart_hold | hold / hold | True | 3/3 | google_genai:gemini-flash-lite-latest | 20261220-231545 |
