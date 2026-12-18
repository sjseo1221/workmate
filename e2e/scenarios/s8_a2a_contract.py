"""시나리오 8 실행기: Orchestrator가 공개 A2A 인터페이스로 Workmate를 호출하는 계약(FR-IF-01~05)을 API로 검증한다.

사용: workmate-agent/.venv/Scripts/python.exe e2e/run_scenario.py S8 [시작단계]
- 화면(Chrome)을 쓰지 않는다. 서비스 토큰은 저장소 `.env`의 `WORKMATE_SERVICE_TOKEN`을 읽어 쓰며 결과·로그에 값을 남기지 않는다.
- 단계 6은 아직 분석하지 않은 회의(`has_analysis=false`)가 필요하다. 환경변수 `WORKMATE_E2E_MEETING_ID`로 지정하거나, 없으면 담당자 회의 목록에서 첫 미분석 회의를 고른다. 없으면 보류한다.
- 단계 6은 OpenAI를 호출해 회의를 실제로 분석한다(소액 비용, 분석 결과가 회의에 저장됨).
- FAIL과 시스템 밖 원인(보류)은 그 단계에서 즉시 중단하고 result.md에 기록한다. 단계 3은 403 설정이 없는 환경이면 보류로 기록하고 다음 단계로 계속한다.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "test-captures" / "scenario8"
STATE = OUT / "state.json"
API = os.environ.get("WORKMATE_E2E_API", "http://127.0.0.1:8100")
START = int(sys.argv[1]) if len(sys.argv) > 1 else 1
OUT.mkdir(parents=True, exist_ok=True)
USER_ID = "10464531542706509691"  # 서선정(담당자 모드) user_id
EXPECTED_SKILLS = {"daily_briefing", "weekly_report", "analyze_meeting", "search_meetings", "rank_priorities", "get_meeting_analysis",
                   "review_action_items", "review_proposal", "manage_tasks", "read_email", "assistant_ask"}
COMMON_FIELDS = ("schema_version", "request_id", "generated_at", "data_freshness", "warnings")


class StepFailure(Exception):
    pass


class StepHold(Exception):
    pass


class Halt(Exception):
    pass


def service_token() -> str:
    env = ROOT / ".env"
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.startswith("WORKMATE_SERVICE_TOKEN="):
            return line.split("=", 1)[1].strip()
    raise StepHold("저장소 .env에 WORKMATE_SERVICE_TOKEN이 없음")


def load_state() -> dict:
    if START > 1 and STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"results": [], "notes": [], "started_at": datetime.now().strftime("%Y-%m-%d %H:%M"), "scratch": {}}


state = load_state()
scratch = state.setdefault("scratch", {})


def save_state():
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def http(method, path, body=None, token="", headers=None, timeout=60):
    """(상태코드, 응답헤더 dict, 본문 문자열)을 돌려준다. HTTP 오류 상태도 예외 없이 반환한다."""
    h = {"A2A-Version": "1.0", "Content-Type": "application/a2a+json", "Accept": "application/a2a+json, application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    h.update(headers or {})
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode("utf-8", "replace")


def message(skill_id, extra=None):
    payload = {"schema_version": "1.0", "skill_id": skill_id, "user_id": USER_ID, "timezone": "Asia/Seoul", "locale": "ko-KR"}
    payload.update(extra or {})
    return {
        "message": {"messageId": f"msg-e2e-{uuid.uuid4().hex[:10]}", "role": "ROLE_USER", "parts": [{"data": payload, "mediaType": "application/json"}]},
        "configuration": {"acceptedOutputModes": ["application/json", "text/markdown"]},
        "metadata": {"request_id": f"req-e2e-{uuid.uuid4().hex[:8]}"},
    }


def task_of(text):
    return (json.loads(text) or {}).get("task") or {}


def artifact_data(task):
    for art in task.get("artifacts") or []:
        for part in art.get("parts") or []:
            if isinstance(part.get("data"), dict):
                return part["data"]
    return None


def write_result(final_status, stopped_at=None):
    lines = [
        "# 시나리오 8 수행 결과",
        "",
        f"- 실행 시작: {state['started_at']} (KST)" + (f", 마지막 실행: {datetime.now():%Y-%m-%d %H:%M}" if START > 1 else ""),
        "- 대상: 공개 A2A 인터페이스(API 호출, 화면 없음). 서비스 토큰 값은 기록하지 않음",
        f"- 최종: **{final_status}**" + (f" — 중단 단계: {stopped_at}" if stopped_at else ""),
        "",
        "| 단계 | 판정 | 확인 내용 |",
        "|---|---|---|",
    ]
    for r in state["results"]:
        lines.append(f"| {r['step']} | {r['verdict']} | {r['detail'].replace('|', '/').replace(chr(10), ' ')} |")
    if state["notes"]:
        lines += ["", "## 관찰 사항", *[f"- {n}" for n in state["notes"]]]
    (OUT / "result.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    save_state()


def note(text):
    if text not in state["notes"]:
        state["notes"].append(text)


def record(step, verdict, detail):
    state["results"].append({"step": step, "verdict": verdict, "detail": detail, "captures": []})
    print(f"[{verdict}] {step}: {detail}", flush=True)
    save_state()


def stop(step, verdict, detail):
    record(step, verdict, detail)
    write_result(f"{verdict}(중단)", step)
    raise Halt()


# ---------------- 단계 정의 ----------------
def step1():
    status, headers, text = http("GET", "/.well-known/agent-card.json")
    if status != 200:
        raise StepFailure(f"Agent Card 조회 HTTP {status}")
    card = json.loads(text)
    ids = {s.get("id") for s in card.get("skills", [])}
    problems = []
    if ids != EXPECTED_SKILLS:
        problems.append(f"Skill 불일치: 없음 {sorted(EXPECTED_SKILLS - ids)}, 추가 {sorted(ids - EXPECTED_SKILLS)}")
    caps = card.get("capabilities", {})
    if caps.get("pushNotifications") is not False:
        problems.append(f"pushNotifications={caps.get('pushNotifications')}")
    if caps.get("extendedAgentCard") is not False:
        problems.append(f"extendedAgentCard={caps.get('extendedAgentCard')}")
    cc = next((v for k, v in headers.items() if k.lower() == "cache-control"), "")
    if "max-age=3600" not in cc or "public" not in cc:
        problems.append(f"Cache-Control={cc!r}")
    if problems:
        raise StepFailure("; ".join(problems))
    return f"200, Skill {len(ids)}개 일치, pushNotifications=false, extendedAgentCard=false, Cache-Control={cc}"


def step2():
    out = []
    for label, token in (("Authorization 없음", ""), ("틀린 토큰", "wrong-token-" + uuid.uuid4().hex)):
        status, _, text = http("POST", "/a2a/message:send", message("daily_briefing"), token=token)
        if status != 401:
            raise StepFailure(f"{label}: HTTP {status} (401 기대) | {text[:160]}")
        if '"task"' in text and task_of(text).get("id"):
            raise StepFailure(f"{label}: 401인데 Task가 생성됨")
        out.append(f"{label} → 401")
    return ", ".join(out) + ", Task 미생성"


def step3():
    token = service_token()
    body = message("rank_priorities")
    body["metadata"]["workspace_id"] = "ws-not-allowed-e2e"
    status, _, text = http("POST", "/a2a/message:send", body, token=token)
    if status == 403:
        return "허용되지 않은 workspace_id → 403"
    raise StepHold(f"허용 범위 설정이 없는 환경으로 보임: 허용되지 않은 workspace_id 호출이 HTTP {status}(403 기대). FR-IF-02의 403은 확인 못 함 | {text[:120]}")


def step4():
    token = service_token()
    probes = [("GET", "/a2a/tasks", None), ("GET", "/a2a/extendedAgentCard", None), ("GET", "/a2a/card", None),
              ("POST", "/a2a/tasks/does-not-exist/pushNotificationConfigs", {}), ("GET", "/a2a/tasks/does-not-exist/pushNotificationConfigs", None)]
    bad, ok = [], []
    for method, path, body in probes:
        status, _, text = http(method, path, body, token=token)
        (ok if status in (404, 405) else bad).append(f"{method} {path} → {status}")
    if bad:
        raise StepFailure("허용 목록 밖 Route가 404/405가 아님: " + "; ".join(bad))
    return "허용 목록 밖 Route 모두 404/405: " + ", ".join(ok)


def step5():
    token = service_token()
    status, _, text = http("POST", "/a2a/message:send", message("rank_priorities"), token=token)
    if status != 200:
        raise StepFailure(f"rank_priorities HTTP {status} | {text[:200]}")
    task = task_of(text)
    state_ = (task.get("status") or {}).get("state")
    if state_ != "TASK_STATE_COMPLETED":
        raise StepFailure(f"첫 응답 상태가 {state_} (TASK_STATE_COMPLETED 기대)")
    data = artifact_data(task)
    if not data:
        raise StepFailure("첫 응답에 artifacts 데이터가 없음")
    scratch["rank"] = data
    top = ((data.get("result") or {}).get("data") or {}).get("priorities") or []
    return f"첫 응답에 완료 Task와 Artifact(Top {len(top)}건)가 함께 옴"


def pick_meeting():
    mid = os.environ.get("WORKMATE_E2E_MEETING_ID")
    if mid:
        return mid
    req = urllib.request.Request(API + "/api/v1/meetings", headers={"X-Workmate-Assignee": quote("서선정")})
    meetings = json.loads(urllib.request.urlopen(req, timeout=30).read().decode())
    meetings = meetings.get("meetings", meetings) if isinstance(meetings, dict) else meetings
    for m in meetings:
        if not m.get("has_analysis"):
            return m["meeting_id"]
    return None


def step6():
    token = service_token()
    mid = pick_meeting()
    if not mid:
        raise StepHold("아직 분석하지 않은 회의가 없음(has_analysis=false 회의 필요). 회의를 업로드하거나 WORKMATE_E2E_MEETING_ID를 지정")
    status, _, text = http("POST", "/a2a/message:send", message("analyze_meeting", {"meeting_id": mid}), token=token, timeout=120)
    if status != 200:
        raise StepFailure(f"analyze_meeting HTTP {status} | {text[:200]}")
    task = task_of(text)
    first = (task.get("status") or {}).get("state")
    tid = task.get("id")
    if not tid:
        raise StepFailure("첫 응답에 Task ID가 없음")
    if first == "TASK_STATE_COMPLETED":
        raise StepFailure("장기 작업인데 첫 응답이 이미 완료 상태(TASK_STATE_COMPLETED) — 이미 분석된 회의를 재사용했을 수 있음")
    states = [first]
    deadline = time.time() + 420
    final = None
    while time.time() < deadline:
        time.sleep(3)
        st, _, t2 = http("GET", f"/a2a/tasks/{tid}", token=token)
        if st != 200:
            raise StepFailure(f"Task 조회 HTTP {st}")
        task2 = task_of(t2)
        s = (task2.get("status") or {}).get("state")
        if s != states[-1]:
            states.append(s)
        if s in ("TASK_STATE_COMPLETED", "TASK_STATE_FAILED", "TASK_STATE_CANCELED"):
            final = task2
            break
    if final is None:
        raise StepFailure(f"420초 안에 끝나지 않음 (상태 변화: {states})")
    if final["status"]["state"] != "TASK_STATE_COMPLETED":
        raise StepFailure(f"최종 상태 {final['status']['state']} (상태 변화: {states})")
    data = artifact_data(final)
    if not data:
        raise StepFailure("완료 Task에 artifacts 데이터가 없음")
    scratch["analyze"] = data
    return f"첫 응답 {first}(Task ID 있음) → Polling → COMPLETED, 상태 변화 {states}, Artifact 수신(meeting_id={mid})"


def step7():
    token = service_token()
    results = dict(scratch)
    for skill in ("daily_briefing", "weekly_report"):
        extra = {"week_of": datetime.now().strftime("%Y-%m-%d")} if skill == "weekly_report" else {}
        status, _, text = http("POST", "/a2a/message:send", message(skill, extra), token=token, timeout=120)
        if status != 200:
            raise StepFailure(f"{skill} HTTP {status} | {text[:200]}")
        data = artifact_data(task_of(text))
        if not data:
            raise StepFailure(f"{skill} 결과에 artifacts 데이터가 없음")
        results[skill] = data
    problems = []
    for name, data in results.items():
        missing = [f for f in COMMON_FIELDS if f not in data]
        if missing:
            problems.append(f"{name}: 공통 필드 없음 {missing}")
        if any(k.lower() == "mock" for k in data) or json.dumps(data, ensure_ascii=False).count('"mock"'):
            problems.append(f"{name}: Mock 전용 필드(mock) 노출")
    schema_note = ""
    try:
        import jsonschema  # type: ignore

        schema = json.loads((ROOT / "docs" / "schemas" / "a2a-artifact.schema.json").read_text(encoding="utf-8"))
        for name, data in results.items():
            try:
                jsonschema.validate(data, schema)
            except jsonschema.ValidationError as e:  # noqa: PERF203
                problems.append(f"{name}: Schema 검증 실패 {e.message[:120]}")
        schema_note = ", a2a-artifact.schema.json 검증 통과" if not problems else ""
    except ImportError:
        note("STEP07: jsonschema 모듈이 없어 JSON Schema 검증은 하지 않고 공통 필드·mock 필드만 확인함")
    if problems:
        raise StepFailure("; ".join(problems))
    return f"{', '.join(results)} 결과 모두 공통 필드 5개 포함, mock 필드 없음{schema_note}"


steps = [
    (1, "STEP01 Agent Card", step1),
    (2, "STEP02 서비스 인증 401", step2),
    (3, "STEP03 권한 없음 403", step3),
    (4, "STEP04 Route 공개 제한", step4),
    (5, "STEP05 즉시 Skill", step5),
    (6, "STEP06 장기 작업 Polling", step6),
    (7, "STEP07 결과 공통 필드", step7),
]

try:
    hold_notes = False
    for number, name, fn in steps:
        if number < START:
            continue
        label = name if number != START or START == 1 else f"{name} (재개 후 결과)"
        try:
            record(label, "PASS", fn())
        except StepFailure as e:
            stop(label, "FAIL", str(e))
        except StepHold as e:
            if number == 3:  # 403 설정이 없는 환경은 보류로 기록하고 계속한다.
                record(label, "보류", str(e))
                hold_notes = True
            else:
                stop(label, "보류", str(e))
        except (OSError, urllib.error.URLError) as e:
            stop(label, "보류", f"시스템 밖 오류: {type(e).__name__}: {e}")
    write_result("전 단계 PASS" if all(r["verdict"] == "PASS" for r in state["results"]) else "일부 FAIL·보류 포함(표 참고)")
    print("ALL DONE", flush=True)
except Halt:
    print("중단: 원인 해결 후 'run_scenario.py S8 <단계>'로 재개", flush=True)
    raise SystemExit(1)
