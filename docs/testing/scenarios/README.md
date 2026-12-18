# 통합 테스트 시나리오 원문

- `Workmate_AI_통합테스트시나리오.html`: 원본(수정은 이 파일에서 한다)
- `Workmate_AI_통합테스트시나리오.pdf`: 원본에서 생성한 PDF
- 저장소 루트의 `Workmate_AI_통합테스트시나리오.pdf`는 같은 문서의 이전 사본이다. 이후 수정은 이 폴더의 원본을 기준으로 한다.

## PDF 다시 만들기
Chrome이 설치된 Windows 기준이다(PowerShell).
```powershell
$html = "file:///" + ((Resolve-Path docs\testing\scenarios\Workmate_AI_통합테스트시나리오.html).Path -replace '\\','/')
& "C:\Program Files\Google\Chrome\Application\chrome.exe" --headless=new --disable-gpu --no-pdf-header-footer `
  --print-to-pdf="docs\testing\scenarios\Workmate_AI_통합테스트시나리오.pdf" $html
```
글꼴은 Windows 기본 "맑은 고딕"이다.

## 시나리오 6~8 추가(2026-11-19, v1.1)
- 요구사항정의서 v1.0의 기능 요구사항 중 시나리오 1~5에 없던 FR-AS-05 · FR-BR-02 · FR-IF-01~05를 시나리오 6~8로 보강했다. 비기능 요구사항과 FR-SR-06(조건부, 운영 코드 미연결)은 포함하지 않는다.
- 시나리오 6~8의 실행 스크립트(`e2e/`)는 아직 없다.

## 실행 방법
시나리오를 화면으로 수행하는 방법은 [e2e/README.md](../../../e2e/README.md)와 스킬 [workmate-e2e](../../../.claude/skills/workmate-e2e/SKILL.md)를 따른다.

## 문서와 현재 구현의 차이(2026-11-18 실행 결과 기준)
- 시나리오 1의 14·15번(실시간 녹음)은 수행하지 않기로 했다. 문서에는 남아 있다.
- 화면의 "회의록에서 보기"는 근거 구간을 강조하지 않는 간이 회의 상세로 이동한다.
- 날짜를 묻는 어시스턴트 답변 끝에 대기 중 Action Item의 추가 확인이 붙는 경우가 있다.
- 주간 보고는 할 일을 주차로 거르지 않아 세 주의 완료·지연·이슈 목록이 같다.
