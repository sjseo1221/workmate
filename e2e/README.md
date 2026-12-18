# e2e: Workmate 시나리오 테스트

통합 테스트 시나리오(S1~S8)를 Chrome 화면으로 수행하고 단계마다 캡처·판정하는 스크립트 모음이다. 에이전트가 바뀌어도 같은 방식으로 실행되도록 실행 방법을 이 폴더에 둔다.

- 시나리오 원문: [docs/testing/scenarios/](../docs/testing/scenarios/) (HTML 원본과 PDF)
- 실행 규칙(실패·보류 시 즉시 중단 등): [.claude/skills/workmate-e2e/SKILL.md](../.claude/skills/workmate-e2e/SKILL.md)
- 결과: `test-captures/<시나리오>/` 의 `stepNN-*.png` 와 `result.md`

## 구현 현황
| 시나리오 | 스크립트 | 비고 |
|---|---|---|
| S1 회의 → 어시스턴트 | `scenarios/s1_meeting.py` | 구현·검증됨(2026-11-18 13단계 PASS). 실시간 녹음(14·15번)은 제외, 파일 업로드 방식 |
| S2 메일·일정 → 어시스턴트 | `scenarios/s2_mail_calendar.py` | 작성됨(2026-11-19), 결과는 `test-captures/scenario2/`. 실행일 기준 B안: 6번 기대값을 E2(내일 일정)로 바꿈. 중단 후 `run_scenario.py S2 <단계>`로 재개 |
| S3 할 일·주간 업무보고 | `scenarios/s3_tasks_report.py` | 작성됨(2026-11-19), 결과는 `test-captures/scenario3/`. STEP08(Markdown 복사)은 헤드리스 클립보드 제한으로 보류 |
| S4 우선순위 Top 3 | `scenarios/s4_priority.py` | 작성됨(2026-11-19), 결과는 `test-captures/scenario4/`. 당일 16:00 이전에만 실행 가능. 어시스턴트 답변의 점수·제외 항목 누락으로 STEP05·07 FAIL |
| S5 메일·일정 → 오늘 할 일·Top 3 | `scenarios/s5_inbox_today.py` | 작성됨(2026-11-19), 결과는 `test-captures/scenario5/`. 당일 16:00 이전에만 실행 가능. E5 일정·M4 메일은 사람이 준비 |
| S6 어시스턴트 대화 맥락 | `scenarios/s6_assistant_context.py` | 작성됨(2026-11-20, 미실행). 사전 조건: S2 메일 M1·S5 일정 E5 |
| S7 브리핑 메일 신호·조회 범위 | `scenarios/s7_briefing_mail_scope.py` | 작성됨(2026-11-20, 미실행). M5(오늘 발송)·M6(직전 영업일 이전 발송) 메일을 사람이 준비 |
| S8 A2A 계약 | `scenarios/s8_a2a_contract.py` | 작성됨(2026-11-20, 미실행). 화면 없이 API로 수행, 서비스 토큰은 `.env`에서 읽음, 미분석 회의 1건 필요 |

## 준비물
- 에이전트 서버(`:8100`)와 UI(`:3000`)가 실행 중이고, 서버는 `.env`를 로드한 상태여야 한다. PostgreSQL 컨테이너 `workmate-pg-dev`(Docker Desktop)가 실행 중이어야 한다.
- Chrome 설치(기본 경로 `C:\Program Files\Google\Chrome\Application\chrome.exe`, 다르면 환경변수 `WORKMATE_E2E_CHROME`).
- Python은 `workmate-agent/.venv`를 쓴다(`websockets` 의존성이 이미 있다). 새 패키지를 설치하지 않는다.
- 계정은 서선정(담당자 모드, 화면 기본값). 시나리오 1은 이 계정의 회의·할 일이 비어 있어야 시작할 수 있다.

## 실행
```powershell
# 사전 점검만(읽기 전용)
workmate-agent\.venv\Scripts\python.exe e2e\preflight.py S1

# 사전 점검 후 시나리오 실행(점검에 FAIL이 있으면 시작하지 않는다)
workmate-agent\.venv\Scripts\python.exe e2e\run_scenario.py S1
```
- 환경변수: `WORKMATE_E2E_API`(기본 `http://127.0.0.1:8100`), `WORKMATE_E2E_UI`(기본 `http://localhost:3000`), `WORKMATE_E2E_CHROME`.
- 종료 코드: 0 전 단계 PASS, 1 FAIL 또는 보류로 중단, 2 사용법 오류·미구현.
- FAIL과 보류(서버 다운·네트워크 오류 같은 시스템 밖 원인)는 모두 그 단계에서 즉시 중단하고 `result.md`에 기록한다. 자동 재시도는 하지 않는다.

## 데이터
- 실행 후 데이터는 그대로 남는다(삭제는 별도 요청과 승인 후). 남은 데이터가 있으면 S1 사전 점검이 막는다.
- 삭제 안전 규칙(공용 R2 버킷, PostgreSQL, SQLite)은 SKILL.md 5번을 따른다.

## fixtures
- `fixtures/s1_meeting_script.txt`: 시나리오 1 회의 스크립트(가상의 대화, 실제 회의 아님).
- `fixtures/s1_claim_meeting.mp3`: 위 스크립트를 `meeting-recording-test/tts_gtts.py`(gTTS)로 만든 합성 음성(약 680KB, 단일 화자). 같은 입력으로 재생성하면 음성이 달라질 수 있어 고정본을 둔다. 실제 회의 음성은 두지 않는다.

## 화면 요소 이름(스크립트가 쓰는 선택 기준)
- 사이드바 메뉴 글자: 오늘 브리핑, 주간 업무보고, 할 일 관리, 회의 녹음, 회의 관리, 회의록 검색, 제안함
- 회의 녹음: 업로드 카드의 제목 입력 + 파일 입력(`input[type=file]`), 성공 문구 "업로드 완료"
- 회의 관리: 회의 행의 "열기" 버튼(aria-label 끝이 `열기`), "회의 분석 실행", "전체 스크립트 보기", Action Item의 "승인"/"거절"
- 할 일 관리: 근거 링크 "회의록에서 보기"
- 회의록 검색: `aria-label="회의록 질문"` 입력, `form.search-box` 제출 버튼, 답변 `section.answer h2`, 출처 `.citation`
- 어시스턴트: 우하단 `.assistant-fab`, 입력 `placeholder="무엇을 도와드릴까요?"`, 전송 `aria-label="보내기"`, 답변 `.chat-message.assistant`(상태 클래스 `done`/`error`), 확인 배너 `.assistant-confirm`
- UI 문구가 바뀌면 스크립트가 "버튼을 찾지 못함"으로 FAIL을 내므로 이 목록을 함께 고친다.

## 알려진 한계
- 시나리오 스크립트는 각각 한 파일로 되어 있고 브라우저 제어·캡처·결과 기록 코드를 공통 모듈로 분리하지 않았다(S2~S4는 S1 구조를 복사해 만들었다). 분리가 필요하면 별도 작업으로 한다.
- Google 메일·일정은 서버 권한이 읽기 전용이라 자동으로 만들 수 없다. 사람이 시나리오 원문의 문구·날짜대로 준비한다.
- LLM 답변은 실행마다 표현이 달라지므로 숫자·날짜·이름·출처 같은 사실로만 판정한다.
- 실제 OpenAI 호출이 들어가므로 상시 CI 실행에는 맞지 않는다(수동·정기 실행).
