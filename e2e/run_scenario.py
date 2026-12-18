"""시나리오 실행 진입점. 사용: python e2e/run_scenario.py S1 [시작단계]

시작단계를 주면(S2) 사전 점검을 건너뛰고 열려 있는 브라우저에서 그 단계부터 재개한다(SKILL.md 3번 8항).

1) 사전 점검(읽기 전용)을 먼저 실행하고 하나라도 FAIL이면 시나리오를 시작하지 않는다.
2) 통과하면 e2e/scenarios/ 의 해당 시나리오 스크립트를 실행한다.
실행 규칙(실패·보류 시 즉시 중단 등)은 .claude/skills/workmate-e2e/SKILL.md 를 따른다.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import preflight  # noqa: E402

SCRIPTS = {"S1": "s1_meeting.py", "S2": "s2_mail_calendar.py", "S3": "s3_tasks_report.py", "S4": "s4_priority.py", "S5": "s5_inbox_today.py",
           "S6": "s6_assistant_context.py", "S7": "s7_briefing_mail_scope.py", "S8": "s8_a2a_contract.py"}  # S1~S8 모두 구현됨.


def main() -> int:
    scenario = (sys.argv[1] if len(sys.argv) > 1 else "").upper()
    if scenario not in preflight.SCENARIOS:
        print("사용: python e2e/run_scenario.py S1")
        return 2
    script = SCRIPTS.get(scenario)
    if script is None:
        print(f"{scenario}: 실행 스크립트가 아직 없습니다(구현된 시나리오: {', '.join(SCRIPTS)}). 사전 점검만 하려면 e2e/preflight.py {scenario}")
        return 2
    extra = sys.argv[2:]
    if not extra:
        checks = preflight.run(scenario)
        for name, verdict, detail in checks:
            print(f"[{verdict}] {name}: {detail}")
        if any(verdict == "FAIL" for _, verdict, _ in checks):
            print(f"\n{scenario} 사전 점검 미충족 — 시나리오를 시작하지 않았습니다.")
            return 1
        print(f"\n{scenario} 사전 점검 통과 — 시나리오를 시작합니다.\n")
    else:
        print(f"{scenario} 재개: 사전 점검을 건너뛰고 {extra[0]}단계부터 이어갑니다.\n")
    return subprocess.call([sys.executable, "-X", "utf8", str(HERE / "scenarios" / script), *extra])


if __name__ == "__main__":
    sys.exit(main())
