# Workmate AI — 업무지원 Agent

메일, 캘린더, 회의록, 할 일에 흩어진 업무 정보를 모아 **오늘 할 일의 우선순위, 주간 업무보고, 회의 분석, 회의록 검색**을 제공하는 업무지원 AI Agent입니다. 팀 Orchestrator와는 A2A(Agent-to-Agent) 프로토콜로 연결되고, 자체 웹 화면과 대화형 어시스턴트로도 쓸 수 있습니다.

## 무엇을 만들었나

| 기능 | 하는 일 |
|---|---|
| 오늘 브리핑 · 우선순위 Top 3 | 오늘 일정, 중요 메일, 할 일을 모아 보여 주고, 마감·중요도·지연 여부로 점수를 계산해 Top 3와 근거를 제시 |
| 주간 업무보고 | 할 일을 완료·진행 중·지연·미해결 이슈·다음 주 계획으로 분류하고 요약 문단과 Markdown을 생성 |
| 회의 녹음 · 분석 | 녹음 파일 업로드 또는 실시간 녹음 → STT → 요약과 Action Item 추출. Action Item은 사람이 승인해야 할 일로 등록 |
| 회의록 검색 | 이전 회의 내용을 질문하면 답변과 함께 회의명·날짜·원문 출처를 제시(Vector + Keyword 하이브리드 검색) |
| Gmail · Calendar 할 일 제안 | 새 메일과 일정에서 할 일 후보를 뽑아 실시간으로 제안하고, 사용자가 승인하거나 무시 |
| Workmate 어시스턴트 | 어느 화면에서든 자연어로 질문·요청. 위 기능을 11개 Skill로 호출하고, 데이터를 바꾸는 작업은 확인을 받은 뒤 실행 |

### 설계 원칙
- **점수, 날짜, 권한, 상태는 코드가 결정합니다.** LLM은 계산된 결과를 문장으로 설명할 뿐, 순위나 근거 ID를 만들거나 바꾸지 않습니다.
- **AI가 만든 할 일은 사람이 승인해야 등록됩니다.** 회의 Action Item과 메일·일정 제안 모두 같습니다.
- **답변에는 출처를 붙입니다.** 회의록 검색과 브리핑은 근거가 된 회의·메일·일정을 함께 보여 줍니다.
- **외부 서비스가 실패해도 멈추지 않습니다.** 받을 수 있는 부분 결과와 `warnings`를 함께 반환합니다.

## 화면

담당자 모드와 가상 테스트 데이터로 실행한 화면입니다. 화면 상단의 "연결 미확인"과 왼쪽 아래 "로그인 필요"는 Google 로그인 없이 담당자 모드로 실행했다는 표시입니다.

**오늘 브리핑 — 우선순위 Top 3와 점수 구성**
![오늘 브리핑 우선순위 Top 3](docs/images/briefing-top3.png)

**회의 분석 — 요약과 Action Item(승인·거절)**
![회의 분석 결과와 Action Item](docs/images/meeting-action-items.png)

**회의록 검색 — 답변과 원문 출처**
![회의록 검색 결과](docs/images/meeting-search.png)

**주간 업무보고 — 분류별 집계와 요약**
![주간 업무보고](docs/images/weekly-report.png)

**Workmate 어시스턴트 — 연속 질문, 확인 후 실행, 근거 없는 내용은 "없다"고 답함**
![Workmate 어시스턴트 대화](docs/images/assistant.png)

## 구조

```mermaid
flowchart LR
    UI[Workmate 웹 화면 · 어시스턴트] -->|REST · SSE · WebSocket| W
    O[팀 Orchestrator] -->|A2A| W[Workmate Agent<br/>FastAPI + a2a-sdk]
    W --> S[Skill Workflow<br/>브리핑 · 우선순위 · 주간 보고 · 회의 · 검색 · 제안]
    S --> DB[(PostgreSQL 16<br/>+ pgvector · pg_trgm)]
    S --> AI[OpenAI<br/>LLM · Embedding · STT]
    S --> G[Gmail · Google Calendar]
    S --> R2[(오브젝트 저장소<br/>회의 녹음 파일)]
```

Workmate는 하나의 배포 단위입니다. 브리핑, 회의, 검색 같은 기능은 별도 Agent가 아니라 같은 서버 안의 Workflow 모듈이며, 웹 화면과 Orchestrator가 같은 Workflow를 호출합니다.

| 구분 | 사용 기술 |
|---|---|
| Agent 서버 | Python 3.12, FastAPI, 공식 A2A SDK `a2a-sdk==1.1.2` (HTTP+JSON) |
| 데이터 | PostgreSQL 16 + pgvector(HNSW) + pg_trgm |
| LLM | `gpt-4.1-mini` (JSON Schema 구조화 출력, `temperature=0`) |
| Embedding | `text-embedding-3-small` (1536차원), Dense + Trigram RRF 하이브리드 검색 |
| STT | `gpt-4o-transcribe` (파일 업로드, Realtime 실시간 자막) |
| 웹 화면 | vinext(Next.js 16 호환) + React 19, Node.js 22.13 이상 |

## 코드 위치

이 저장소는 문서·평가·테스트를 담는 상위 저장소이고, 서버와 화면은 Git Submodule로 연결돼 있습니다.

| 경로 | 내용 |
|---|---|
| [`workmate-agent/`](https://github.com/sjseo1221/workmate-agent) | Agent 서버(Submodule) |
| ├ `app/main.py`, `app/server.py` | FastAPI 앱과 실행 진입점 |
| ├ `app/a2a/` | A2A 런타임과 Task 저장 |
| ├ `app/workflows/` | Skill별 Workflow — `daily_briefing.py`, `priority.py`, `weekly_report.py`, `meetings.py`, `assistant_router.py`(어시스턴트) |
| ├ `app/domain/` | 우선순위 점수, 주간 분류 등 업무 규칙 |
| ├ `app/repositories/`, `migrations/` | PostgreSQL 저장소와 Migration(서버 시작 시 자동 적용) |
| ├ `app/providers/`, `app/embeddings.py`, `app/stt.py` | Google·OpenAI 연동 |
| └ `tests/` | 단위·계약 테스트 |
| [`workmate-ui/`](https://github.com/sjseo1221/workmate-ui-demo) | 웹 화면(Submodule) |
| ├ `app/views/` | 화면별 컴포넌트 — `Briefing.tsx`, `Report.tsx`, `Tasks.tsx`, `Meeting.tsx`, `Search.tsx`, `Proposals.tsx`, `AssistantDrawer.tsx` |
| └ `lib/workmate-api.ts` | Agent API Client |
| [`docs/`](docs/README.md) | 설계 문서, 모델 평가, 마일스톤별 검수 증빙(`docs/evidence/`) |
| [`e2e/`](e2e/README.md) | 통합 테스트 시나리오 S1~S8 실행 스크립트(Chrome 화면 제어·캡처·판정) |
| `test-captures/` | 시나리오별 실행 결과 기록(`result.md`) |
| `llm-evaluation/`, `embedding-evaluation/`, `stt-evaluation/` | 모델 선정 평가 하네스와 결과 |
| `google-oauth-test/` | 개발용 Google OAuth Token 발급 도구 |

## 실행 방법

Windows PowerShell 기준입니다. Python 3.12와 [uv](https://docs.astral.sh/uv/), Node.js 22.13 이상, Docker Desktop이 필요합니다.

### 1. 코드 받기

```powershell
git clone --recurse-submodules https://github.com/sjseo1221/workmate.git
cd workmate
```

### 2. PostgreSQL 실행

pgvector와 pg_trgm 확장이 필요해 pgvector 이미지를 씁니다. 테이블은 서버가 시작할 때 `migrations/`를 자동으로 적용합니다.

```powershell
docker run -d --name workmate-pg-dev -e POSTGRES_PASSWORD=<비밀번호> -e POSTGRES_DB=workmate -p 55432:5432 pgvector/pgvector:pg16
```

### 3. 환경변수

저장소 루트에 `.env`를 만듭니다. `.env`는 Git에 올라가지 않습니다.

| 변수 | 필수 | 설명 |
|---|:---:|---|
| `DATABASE_URL` | ✔ | `postgresql://postgres:<비밀번호>@127.0.0.1:55432/workmate` |
| `WORKMATE_PORT` | ✔ | Agent 포트. 화면 기본값에 맞춰 `8100` |
| `WORKMATE_SERVICE_TOKEN` | ✔ | A2A 호출용 서비스 토큰(임의 문자열) |
| `WORKMATE_INTERNAL_CHAT_ENABLED` | ✔ | 화면·어시스턴트 API 사용. `true` |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | ✔ | OpenAI 호환 API. 예: `https://api.openai.com/v1`, `gpt-4.1-mini` |
| `EMBEDDING_BASE_URL`, `EMBEDDING_API_KEY`, `EMBEDDING_MODEL` | ✔ | 예: `https://api.openai.com/v1`, `openai/text-embedding-3-small` |
| `STT_BASE_URL`, `STT_API_KEY`, `STT_MODEL` | ✔ | 예: `https://api.openai.com/v1`, `gpt-4o-transcribe` |
| `R2_ENDPOINT`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET` | 녹음 저장 시 | 회의 녹음 파일 저장소(S3 호환) |
| `WORKMATE_DEV_GMAIL_SYNC_ENABLED`, `WORKMATE_DEV_CALENDAR_SYNC_ENABLED` | 선택 | 제안함의 Gmail·Calendar 동기화. `true` |
| `WORKMATE_OAUTH_REDIRECT_BASE_URL`, `WORKMATE_OAUTH_RETURN_URL` | 선택 | 화면에서 Google 계정을 연결할 때 사용. `google-oauth-test/client_secret.json`도 필요 |

### 4. Agent 서버 실행

서버는 `.env`를 자동으로 읽지 않으므로, 같은 PowerShell 창에 먼저 불러옵니다.

```powershell
Get-Content .env | Where-Object { $_ -match '^\s*[^#].*=' } | ForEach-Object {
  $name, $value = $_ -split '=', 2; Set-Item "env:$($name.Trim())" $value.Trim()
}
cd workmate-agent
uv sync --frozen
uv run python -m app.server
```

`http://127.0.0.1:8100/health/ready`가 `{"status":"ready"}`를 반환하면 준비된 것입니다. Windows에서는 `uvicorn app.main:app`으로 직접 실행하지 말고 위 명령을 쓰세요(PostgreSQL 비동기 연결과 이벤트 루프 호환 문제).

### 5. 웹 화면 실행

새 PowerShell 창을 열고 저장소 루트에서:

```powershell
cd workmate-ui
npm install
npm run dev
```

`http://localhost:3000`을 엽니다. 별도 로그인 없이 담당자 모드로 시작합니다.

### 6. 테스트

```powershell
# 저장소 루트에서
cd workmate-agent; uv run python -m unittest discover tests; cd ..   # Agent 단위·계약 테스트
cd workmate-ui; npm test; cd ..                                      # 화면 빌드와 Client 테스트
```

화면을 실제로 조작하는 통합 테스트는 [`e2e/README.md`](e2e/README.md)를 참고하세요. 실제 OpenAI·Google을 호출하므로 수동으로 실행합니다.

## 검증 결과

| 항목 | 결과 | 자세히 |
|---|---|---|
| LLM 선정 | 후보 5개 비교 후 `gpt-4.1-mini` 채택. 독립 평가 세트 2개에서 각 20/20 통과(Schema·의미 검증 포함) | [LLM 평가](docs/11-llm-evaluation-plan.md) |
| 회의록 검색 | 실제 비식별 회의록 60 Case에서 Hit@3 98.21%, MRR 0.9777, DB 검색 p95 66ms | [Embedding 평가](docs/10-embedding-evaluation-plan.md) |
| STT | 합성 음성 20 Case 핵심어 인식 95%, Provider 오류 0건 | [stt-evaluation](stt-evaluation/README.md) |
| 통합 테스트 | 시나리오 8개, 판정 61단계 중 48단계 통과(78.7%). 실패 13건을 원인별로 분류하고 제품 결함 후보 9건을 기록 | [정량평가](docs/testing/integration-test-quantitative-evaluation.md) |

## 더 읽을 문서

- [설계 문서 목차](docs/README.md) — 아키텍처, A2A 인터페이스, 데이터·우선순위 규칙, AI·보안·운영
- [프로젝트 개요와 아키텍처](docs/01-overview-architecture.md)
- [통합 테스트 시나리오 원문](docs/testing/scenarios/README.md)
- [개발 인수인계](HANDOFF.md) — 현재 진행 상태와 다음 작업
- [개발 작업 규칙](AGENTS.md) — 구현·검수·커밋 규칙
