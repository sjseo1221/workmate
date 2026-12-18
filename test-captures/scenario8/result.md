# 시나리오 8 수행 결과

- 실행 시작: 2026-11-20 11:18 (KST), 마지막 실행: 2026-11-20 11:25
- 대상: 공개 A2A 인터페이스(API 호출, 화면 없음). 서비스 토큰 값은 기록하지 않음
- 최종: **FAIL(중단)** — 중단 단계: STEP07 결과 공통 필드 (재개 후 결과)

| 단계 | 판정 | 확인 내용 |
|---|---|---|
| STEP01 Agent Card | FAIL | extendedAgentCard=None |
| STEP01 (수동 확인) | FAIL 유지(해석 메모) | Skill 11개·200·Cache-Control(public, max-age=3600)·pushNotifications=false는 일치. capabilities에 extendedAgentCard 키가 없음(현재 {streaming:true, pushNotifications:false}). 키 없음=미지원(기본값 false)으로 해석하나 규격 직접 확인은 하지 않음. 실제 Route 노출은 STEP04에서 확인 |
| STEP02 서비스 인증 401 (재개 후 결과) | PASS | Authorization 없음 → 401, 틀린 토큰 → 401, Task 미생성 |
| STEP03 권한 없음 403 | 보류 | 허용 범위 설정이 없는 환경으로 보임: 허용되지 않은 workspace_id 호출이 HTTP 200(403 기대). FR-IF-02의 403은 확인 못 함 / {"task":{"id":"57b21711-a938-499b-bbf7-10d812e80fa8","contextId":"58225987-7083-44e9-beda-d01df2a0126c","status":{"state |
| STEP04 Route 공개 제한 | PASS | 허용 목록 밖 Route 모두 404/405: GET /a2a/tasks → 404, GET /a2a/extendedAgentCard → 404, GET /a2a/card → 404, POST /a2a/tasks/does-not-exist/pushNotificationConfigs → 404, GET /a2a/tasks/does-not-exist/pushNotificationConfigs → 404 |
| STEP05 즉시 Skill | PASS | 첫 응답에 완료 Task와 Artifact(Top 0건)가 함께 옴 |
| STEP06 장기 작업 Polling | FAIL | 장기 작업인데 첫 응답이 이미 완료 상태(TASK_STATE_COMPLETED) — 이미 분석된 회의를 재사용했을 수 있음 |
| STEP06 (수동 확인·원인) | FAIL 유지 | 문서 요청 형식(returnImmediately 없음)으로 analyze_meeting을 호출하면 서버가 분석 완료까지 기다렸다가 첫 응답을 TASK_STATE_COMPLETED로 반환(회의 has_analysis=True 확인, 재사용 아님). 문서 4.2의 "최초 응답 SUBMITTED"와 다름. 옵션 지정 시 즉시 응답 여부는 미확인 |
| STEP07 결과 공통 필드 (재개 후 결과) | FAIL | rank: 공통 필드 없음 ['schema_version', 'request_id', 'generated_at', 'data_freshness', 'warnings']; daily_briefing: 공통 필드 없음 ['schema_version', 'request_id', 'generated_at', 'data_freshness', 'warnings']; weekly_report: 공통 필드 없음 ['schema_version', 'request_id', 'generated_at', 'data_freshness', 'warnings']; rank: Schema 검증 실패 Additional properties are not allowed ('data', 'type' were unexpected); daily_briefing: Schema 검증 실패 Additional properties are not allowed ('data', 'type' were unexpected); weekly_report: Schema 검증 실패 Additional properties are not allowed ('data', 'type' were unexpected) |

## 관찰 사항
- STEP01: Agent Card가 extendedAgentCard=false를 명시하지 않음(키 생략). 요구사항 표현과 다른 점은 제품 결함 후보(저중요도)로 남기지 않고 해석 메모로만 기록
- STEP06: 장기 작업(analyze_meeting)이 문서 형식 요청에서 동기 완료됨 — 제품 결함 후보(문서 4.2·FR-IF-04와 불일치). returnImmediately 옵션 재시도는 하지 않음
- STEP05: Artifact 데이터 Part의 키가 type·data뿐이라 스크립트의 Top N 표시가 0건으로 나옴(판정 PASS에는 영향 없음)
