"""시나리오 실행 전 점검(읽기 전용). 사용: python e2e/preflight.py S1

서버·UI·DB·Chrome과 시나리오별 사전 조건을 조회만 한다. 데이터를 만들거나 지우지 않는다.
하나라도 FAIL이면 종료 코드 1을 돌려주고, 사람이 직접 확인해야 하는 항목은 "확인필요"로 표시한다.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
API = os.environ.get("WORKMATE_E2E_API", "http://127.0.0.1:8100")
UI = os.environ.get("WORKMATE_E2E_UI", "http://localhost:3000")
CHROME = Path(os.environ.get("WORKMATE_E2E_CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe"))
ASSIGNEE = "서선정"
R2_KEYS = ("R2_ENDPOINT", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET")

Check = tuple[str, str, str]  # (이름, OK|FAIL|확인필요, 설명)


def _get(url: str, assignee: bool = False, timeout: int = 10) -> tuple[int, str]:
    headers = {"X-Workmate-Assignee": quote(ASSIGNEE)} if assignee else {}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as exc:
        return 0, str(exc)


def _env_has(keys: tuple[str, ...]) -> list[str]:
    """`.env`에서 값이 비어 있거나 없는 키 이름만 돌려준다(값은 읽어도 출력하지 않는다)."""

    env_path = ROOT / ".env"
    found: dict[str, str] = {}
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                name, value = line.split("=", 1)
                found[name.strip()] = value.strip()
    return [key for key in keys if not found.get(key)]


def common() -> list[Check]:
    checks: list[Check] = []
    status, body = _get(f"{API}/health/ready")
    checks.append(("에이전트 서버", "OK" if status == 200 and "ready" in body else "FAIL", f"{API}/health/ready -> {status or body}"))
    status, _ = _get(UI)
    checks.append(("UI", "OK" if status == 200 else "FAIL", f"{UI} -> {status}"))
    try:
        out = subprocess.run(["docker", "exec", "workmate-pg-dev", "pg_isready", "-U", "postgres"], capture_output=True, text=True, timeout=20)
        checks.append(("PostgreSQL(workmate-pg-dev)", "OK" if out.returncode == 0 else "FAIL", (out.stdout or out.stderr).strip()[:120]))
    except (OSError, subprocess.SubprocessError) as exc:
        checks.append(("PostgreSQL(workmate-pg-dev)", "FAIL", f"Docker 확인 실패: {exc}"))
    checks.append(("Chrome", "OK" if CHROME.exists() else "FAIL", str(CHROME)))
    return checks


def _data_counts() -> tuple[int, int] | None:
    ok_m, meetings = _get(f"{API}/api/v1/meetings", assignee=True)
    ok_t, tasks = _get(f"{API}/api/v1/tasks", assignee=True)
    if ok_m != 200 or ok_t != 200:
        return None
    return len(json.loads(meetings)), len(json.loads(tasks))


def s1() -> list[Check]:
    checks: list[Check] = []
    fixture = ROOT / "e2e" / "fixtures" / "s1_claim_meeting.mp3"
    checks.append(("음성 파일", "OK" if fixture.exists() else "FAIL", str(fixture.relative_to(ROOT))))
    counts = _data_counts()
    if counts is None:
        checks.append(("서선정 데이터", "FAIL", "회의·할 일 목록을 조회하지 못함"))
    else:
        meetings, tasks = counts
        checks.append(("서선정 데이터가 비어 있음", "OK" if (meetings, tasks) == (0, 0) else "FAIL",
                       f"회의 {meetings}건, 할 일 {tasks}건 — 남아 있으면 기대 결과가 달라지므로 정리 후 실행(삭제는 사용자 승인 필요)"))
    missing = _env_has(R2_KEYS)
    checks.append(("R2 설정(.env)", "OK" if not missing else "FAIL", "필수 키 있음" if not missing else "비어 있음: " + ", ".join(missing)))
    checks.append(("OpenAI 크레딧", "확인필요", "분석·검색·어시스턴트에서 OpenAI 호출이 들어감(잔액은 미리 확인할 수 없음)"))
    return checks


def s2() -> list[Check]:
    status, body = _get(f"{API}/api/v1/auth/google/status", assignee=True)
    connected = status == 200 and json.loads(body).get("connected") is True
    return [
        ("Google 계정 연결", "OK" if connected else "FAIL", f"connected={connected}"),
        ("테스트 메일 M1~M3·일정 E1~E3", "확인필요", "시나리오 원문의 문구·날짜대로 사용자가 준비. 실행일은 E1의 하루 전이어야 함"),
        ("서버 재시작 금지", "확인필요", "제안함 카드는 서버 메모리에만 있어 재시작하면 사라짐"),
    ]


def before_four_pm() -> list[Check]:
    now = datetime.now(ZoneInfo("Asia/Seoul"))
    return [("실행 시각(16:00 이전)", "OK" if now.hour < 16 else "FAIL", f"현재 {now:%H:%M} (KST)")]


SCENARIOS = {
    "S1": s1,
    "S2": s2,
    "S3": lambda: [],
    "S4": before_four_pm,
    "S5": before_four_pm,
    "S6": lambda: [],
    "S7": lambda: [],
    "S8": lambda: [],
}


def run(scenario: str) -> list[Check]:
    return common() + SCENARIOS[scenario]()


def main() -> int:
    scenario = (sys.argv[1] if len(sys.argv) > 1 else "").upper()
    if scenario not in SCENARIOS:
        print("사용: python e2e/preflight.py S1|S2|S3|S4|S5")
        return 2
    checks = run(scenario)
    for name, verdict, detail in checks:
        print(f"[{verdict}] {name}: {detail}")
    failed = [c for c in checks if c[1] == "FAIL"]
    print(f"\n{scenario} 사전 점검: {'통과' if not failed else f'미충족 {len(failed)}건'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
