"""시나리오 3 실행기: 할 일 등록·수정·삭제와 3주치 주간 업무보고를 Chrome 화면으로 수행하고 단계마다 캡처한다.

사용: workmate-agent/.venv/Scripts/python.exe e2e/run_scenario.py S3 [시작단계]
- 실패(FAIL)와 시스템 밖 원인(보류)은 그 단계에서 즉시 중단하고 result.md에 기록한다. 중단해도 브라우저는 닫지 않는다.
- 비동기 대기(저장·보고서 생성·어시스턴트 응답)는 고정 시간이 아니라 조건 대기로 한다(시나리오 2의 판정 시점 문제 방지).
- 시나리오 문서와 다른 점: 날짜 D는 실행일, 7번(세 주 비교)과 3번 용어 불일치는 결함 후보를 관찰 사항으로만 기록한다.
"""
import asyncio
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import websockets

ROOT = Path(__file__).resolve().parents[2]
CHROME = os.environ.get("WORKMATE_E2E_CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
OUT = ROOT / "test-captures" / "scenario3"
STATE = OUT / "state.json"
API = os.environ.get("WORKMATE_E2E_API", "http://127.0.0.1:8100")
UI = os.environ.get("WORKMATE_E2E_UI", "http://localhost:3000")
PORT = 9226
PROFILE = Path(tempfile.gettempdir()) / "workmate-e2e-s3-profile"
START = int(sys.argv[1]) if len(sys.argv) > 1 else 1
TODAY = datetime.now().date()  # 시나리오의 D(실행일)
OUT.mkdir(parents=True, exist_ok=True)


class StepFailure(Exception):
    pass


class StepHold(Exception):
    pass


class Halt(Exception):
    pass


def load_state() -> dict:
    if START > 1 and STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"results": [], "notes": [], "started_at": datetime.now().strftime("%Y-%m-%d %H:%M")}


state = load_state()


def save_state():
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def api(path):
    req = urllib.request.Request(API + path, headers={"X-Workmate-Assignee": quote("서선정")})
    return json.loads(urllib.request.urlopen(req, timeout=30).read().decode())


def db(sql):
    return subprocess.run(["docker", "exec", "workmate-pg-dev", "psql", "-U", "postgres", "-d", "workmate", "-At", "-c", sql],
                          capture_output=True, text=True, timeout=30).stdout.strip()


def write_result(final_status, stopped_at=None):
    lines = [
        "# 시나리오 3 수행 결과",
        "",
        f"- 실행 시작: {state['started_at']} (KST)" + (f", 마지막 실행: {datetime.now():%Y-%m-%d %H:%M}" if START > 1 else ""),
        "- 계정: 서선정(담당자 모드), 화면: Chrome(빈 프로필) 원격 제어",
        f"- 실행일 기준: D = {TODAY:%Y-%m-%d}. 시나리오 문서의 D±n 날짜를 이 값으로 계산함. 시나리오 문서는 수정하지 않음",
        f"- 최종: **{final_status}**" + (f" — 중단 단계: {stopped_at}" if stopped_at else ""),
        "",
        "| 단계 | 판정 | 확인 내용 | 캡처 |",
        "|---|---|---|---|",
    ]
    for r in state["results"]:
        lines.append(f"| {r['step']} | {r['verdict']} | {r['detail'].replace('|', '/')} | {', '.join(r['captures']) or '-'} |")
    if state["notes"]:
        lines += ["", "## 관찰 사항", *[f"- {n}" for n in state["notes"]]]
    (OUT / "result.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    save_state()


def note(text):
    if text not in state["notes"]:
        state["notes"].append(text)


def chrome_alive():
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=2)
        return True
    except Exception:
        return False


async def close_browser():
    try:
        ver = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=3))
        async with websockets.connect(ver["webSocketDebuggerUrl"]) as bws:
            await bws.send(json.dumps({"id": 1, "method": "Browser.close"}))
    except Exception:
        pass


def launch_chrome():
    shutil.rmtree(PROFILE, ignore_errors=True)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([CHROME, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={PROFILE}",
                      f"--remote-debugging-port={PORT}", "--window-size=1400,900", "--hide-scrollbars", "about:blank"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)


async def main():
    if START == 1:
        if chrome_alive():
            await close_browser()
            await asyncio.sleep(2)
        launch_chrome()
    elif not chrome_alive():
        raise SystemExit(f"재개할 브라우저가 없습니다(포트 {PORT}). 처음부터 실행하세요.")
    for _ in range(40):
        try:
            page = next(t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json")) if t["type"] == "page")
            break
        except Exception:
            time.sleep(0.5)
    else:
        raise SystemExit("CDP 연결 실패")

    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=50_000_000) as ws:
        seq = 0

        async def cdp(method, **params):
            nonlocal seq
            seq += 1
            await ws.send(json.dumps({"id": seq, "method": method, "params": params}))
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("id") == seq:
                    return msg.get("result", msg)

        async def js(expr):
            r = await cdp("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
            if "exceptionDetails" in r:
                raise StepFailure("JS 오류: " + json.dumps(r["exceptionDetails"], ensure_ascii=False)[:300])
            return r.get("result", {}).get("value")

        async def shot(name):
            r = await cdp("Page.captureScreenshot", format="png")
            (OUT / f"{name}.png").write_bytes(base64.b64decode(r["data"]))
            print("  captured:", name + ".png", flush=True)
            return name + ".png"

        async def wait_js(expr, timeout=30, label=""):
            t0 = time.time()
            while time.time() - t0 < timeout:
                v = await js(expr)
                if v:
                    return v
                await asyncio.sleep(0.7)
            raise StepFailure(f"시간 초과({timeout}s): {label or expr[:80]}")

        async def click_nav(label):
            ok = await js("(() => { const b=[...document.querySelectorAll('nav button')].find(x=>x.textContent.includes(%s)); if(!b) return false; b.click(); return true; })()" % json.dumps(label, ensure_ascii=False))
            if not ok:
                raise StepFailure(f"메뉴 '{label}'를 찾지 못함(화면 변경 또는 선택 기준 불일치 가능성)")
            await asyncio.sleep(1.5)

        async def click_exact(text, scope="document"):
            ok = await js("(() => { const root=%s; if(!root) return false; const b=[...root.querySelectorAll('button')].find(x=>x.textContent.trim()===%s && !x.disabled); if(!b) return false; b.click(); return true; })()" % (scope, json.dumps(text, ensure_ascii=False)))
            if not ok:
                raise StepFailure(f"버튼 '{text}'를 찾지 못했거나 비활성(화면 변경 또는 선택 기준 불일치 가능성)")

        async def open_drawer():
            if not await js("!!document.querySelector('.assistant-drawer')"):
                await js("document.querySelector('.assistant-fab').click()")
                await wait_js("!!document.querySelector('.assistant-drawer')", 10, "어시스턴트 패널 열림")
                await asyncio.sleep(0.5)

        async def close_drawer():
            if await js("!!document.querySelector('.assistant-drawer')"):
                await js("document.querySelector('.assistant-close').click()")
                await asyncio.sleep(0.5)

        async def last_reply():
            return await js("""(() => { const m=[...document.querySelectorAll('.chat-message.assistant')]; const l=m[m.length-1]; return l ? {cls:l.className, text:l.querySelector('.chat-bubble').textContent, confirm: !!l.querySelector('.assistant-confirm')} : null; })()""")

        async def wait_reply(before, timeout=180):
            await wait_js("(() => { const m=document.querySelectorAll('.chat-message.assistant'); if(m.length<=%d) return false; return /done|error/.test(m[m.length-1].className); })()" % before, timeout, "어시스턴트 응답")
            await asyncio.sleep(0.8)
            return await last_reply()

        async def chat(text):
            await open_drawer()
            before = await js("document.querySelectorAll('.chat-message.assistant').length")
            await js("""(() => { const el=document.querySelector('input[placeholder="무엇을 도와드릴까요?"]'); const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set; set.call(el, %s); el.dispatchEvent(new Event('input',{bubbles:true})); })()""" % json.dumps(text, ensure_ascii=False))
            await asyncio.sleep(0.4)
            await js("document.querySelector('button[aria-label=\"보내기\"]').click()")
            return await wait_reply(before)

        async def cards():
            return await js("""(() => [...document.querySelectorAll('.panel')].filter(p => p.querySelector(':scope > div > .badge-like')).map(p => ({
                type: p.querySelector('.badge-like').textContent.trim(),
                title: (p.querySelector('b')||{}).textContent || '',
                date: (p.querySelector(':scope > p.muted')||{}).textContent || '',
                pid: (p.querySelector(':scope > div > span.muted')||{}).textContent || '',
                text: p.innerText }))())""")

        def classify(cs):
            def find(kind, *keys):
                return [c for c in cs if c["type"] == kind and any(k in c["text"] for k in keys)]
            return {
                "M1": find("MAIL", "준법감시팀", "마스킹"),
                "M2": find("MAIL", "인증서"),
                "M3": find("MAIL", "동호회"),
                "E1": find("CALENDAR", "배포 리허설"),
                "E2": find("CALENDAR", "손해사정"),
                "E3": find("CALENDAR", "동결"),
            }

        async def run_sync(button, idle_text, note_pattern, timeout):
            await click_exact(button)
            await wait_js("[...document.querySelectorAll('button')].some(b=>b.textContent.trim()===%s && !b.disabled)" % json.dumps(idle_text, ensure_ascii=False), timeout, f"{button} 완료")
            await asyncio.sleep(3)
            sync_note = await js("(() => { const p=[...document.querySelectorAll('.panel p')].map(x=>x.textContent).filter(t=>%s.test(t)); return p.length ? p[p.length-1] : null; })()" % note_pattern)
            if not sync_note:
                raise StepFailure(f"{button} 후 결과 문구가 화면에 없음(화면 변경 또는 선택 기준 불일치 가능성)")
            if re.search(r"HTTP \d{3}|Failed to fetch|동기화 실패|연결된 Google 계정이 없습니다", sync_note):
                raise StepHold(f"{button} 실패(외부 연동·서버): {sync_note[:200]}")
            return sync_note

        def record(step, verdict, detail, captures):
            state["results"].append({"step": step, "verdict": verdict, "detail": detail, "captures": captures})
            print(f"[{verdict}] {step}: {detail}", flush=True)
            save_state()

        async def stop(step, verdict, detail, captures):
            caps = list(captures)
            try:
                caps.append(await shot(f"{step.split()[0].lower()}-{'FAIL' if verdict == 'FAIL' else 'HOLD'}"))
            except Exception:
                pass
            record(step, verdict, detail, caps)
            write_result(f"{verdict}(중단)", step)
            raise Halt()


        # ---------------- 시나리오 3 데이터 ----------------
        def due(n):
            return (TODAY + timedelta(days=n)).strftime("%Y-%m-%dT18:00")

        # (ID, 제목, D±n, 설정할 상태, 기대 분류)
        TASKS = [
            ("T1", "자동차보험 청구 API 응답 포맷 변경", -4, "done", "완료"),
            ("T2", "금감원 보고 데이터 추출 쿼리 검증", -6, "in_progress", "지연"),
            ("T3", "운영 DB 접근권한 승인 대기", -1, "blocked", "미해결 이슈"),
            ("T4", "IFRS17 결산 배치 성능 튜닝", 1, "done", "완료"),
            ("T5", "보험금 지급 배치 이관 설계", 2, "in_progress", "진행 중"),
            ("T6", "개인정보 마스킹 로직 적용", -2, "todo", "지연"),
            ("T7", "외부 PG사 인증서 교체", 3, "blocked", "미해결 이슈"),
            ("T8", "보험료 계산 모듈 단위 테스트 보강", 8, "done", "완료"),
        ]
        T9 = ("T9", "차세대 계약관리 API 명세 리뷰", 9, "todo", "진행 중")
        ALL_TITLES = [x[1] for x in TASKS] + [T9[1]]
        NAMES = {x[0]: x[1] for x in TASKS + [T9]}
        snapshots: dict[str, dict] = {}

        def my_tasks():
            return [t for t in api("/api/v1/tasks") if t["title"] in ALL_TITLES]

        def local_due(t):
            if not t.get("due_at"):
                return None
            return datetime.fromisoformat(t["due_at"].replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%dT%H:%M")

        async def set_input(selector, value, tag="input"):
            proto = "HTMLInputElement" if tag == "input" else "HTMLSelectElement"
            event = "input" if tag == "input" else "change"
            ok = await js("(() => { const el=document.querySelector(%s); if(!el) return false; const set=Object.getOwnPropertyDescriptor(window.%s.prototype,'value').set; set.call(el, %s); el.dispatchEvent(new Event(%s,{bubbles:true})); return true; })()" % (json.dumps(selector), proto, json.dumps(value, ensure_ascii=False), json.dumps(event)))
            if not ok:
                raise StepFailure(f"입력 요소를 찾지 못함: {selector} (화면 변경 또는 선택 기준 불일치 가능성)")

        ROW = "[...document.querySelectorAll('.task-table .table-row:not(.heading)')]"

        def row_js(title):
            return "(%s.find(r => (r.children[0].textContent||'').includes(%s)))" % (ROW, json.dumps(title, ensure_ascii=False))

        async def row_click(title, button):
            ok = await js("(() => { const r=%s; if(!r) return 'norow'; const b=[...r.querySelectorAll('button')].find(x=>x.textContent.trim()===%s); if(!b) return 'nobtn'; b.click(); return 'ok'; })()" % (row_js(title), json.dumps(button, ensure_ascii=False)))
            if ok != "ok":
                raise StepFailure(f"'{title}' 행의 '{button}' 버튼을 찾지 못함({ok})")

        async def titles_visible():
            return await js("%s.map(r => r.children[0].textContent)" % ROW)

        async def to_tasks_screen():
            await close_drawer()
            await click_nav("할 일 관리")
            await wait_js("!!document.querySelector('.task-table')", 30, "할 일 관리 화면")
            await wait_js("!document.body.innerText.includes('불러오는')", 30, "목록 로딩 완료")

        async def read_report():
            await wait_js("!!document.querySelector('.stats') && !!document.querySelector('.report-sheet')", 180, "주간 보고서 생성")
            await asyncio.sleep(0.8)
            return await js("""(() => {
                const blocks = {};
                for (const b of document.querySelectorAll('.report-block')) blocks[b.querySelector('h3').textContent.trim()] = [...b.querySelectorAll('p')].map(p => p.textContent.trim()).filter(x => x !== '없음');
                return { period: (document.querySelector('.hero .eyebrow')||{}).textContent || '', blocks };
            })()""")

        def has(report, block, title):
            return any(title in x for x in report["blocks"].get(block, []))

        def counts(report):
            b = report["blocks"]
            return {k: len(b.get(k, [])) for k in ("완료 업무", "진행 중 업무", "지연 업무", "미해결 이슈", "다음 주 계획")}

        # ---------------- 단계 정의 ----------------
        async def step1(step, caps):
            exist = [t["title"] for t in my_tasks()]
            if exist:
                raise StepHold(f"시작 전에 시나리오 3 할 일이 이미 있음: {exist} (정리 후 다시 실행)")
            before = len(api("/api/v1/tasks"))
            await to_tasks_screen()
            for tid, title, n, status, _ in TASKS:
                await click_exact("＋ 할 일 등록")
                await wait_js("!!document.querySelector('form.panel')", 10, "등록 폼 열림")
                await set_input("form.panel input[placeholder]", title)
                await set_input("form.panel input[type=datetime-local]", due(n))
                await asyncio.sleep(0.3)
                await click_exact("등록")
                await wait_js("!!%s" % row_js(title), 30, f"{tid} 행 표시")
                await wait_js("!document.querySelector('form.panel')", 10, "등록 폼 닫힘")
                created = [t for t in my_tasks() if t["title"] == title]
                if len(created) != 1:
                    raise StepFailure(f"{tid} 등록 후 서버의 같은 제목 할 일이 {len(created)}건(1건이어야 함)")
                if created[0]["status"] != "todo":
                    raise StepFailure(f"{tid} 등록 직후 상태가 todo가 아님: {created[0]['status']}")
                if local_due(created[0]) != due(n):
                    raise StepFailure(f"{tid} 마감이 {due(n)}이 아님: {local_due(created[0])}")
                if status != "todo":
                    await row_click(title, "수정")
                    await wait_js("!!document.querySelector('form.panel select')", 10, "수정 폼 열림")
                    await set_input("form.panel select", status, tag="select")
                    await asyncio.sleep(0.3)
                    await click_exact("수정 저장")
                    await wait_js("!document.querySelector('form.panel')", 20, "수정 폼 닫힘")
                    await asyncio.sleep(1)
                    now = [t for t in my_tasks() if t["title"] == title][0]
                    if now["status"] != status:
                        raise StepFailure(f"{tid} 수정 후 상태가 {status}가 아님: {now['status']}")
            caps.append(await shot("step01-tasks-registered"))
            got = {t["title"]: t["status"] for t in my_tasks()}
            note("STEP01: 등록·수정 저장 버튼에는 저장 중 비활성화 처리가 없음(Tasks.tsx 확인). 중복 클릭 방지(FR-TK-03)는 화면에서 검증하지 못했고 결함 후보로만 기록함.")
            return f"T1~T8 등록(상태 todo 확인) 후 수정으로 상태 변경 — 서버 상태: {got}, 전체 할 일 {before}→{len(api('/api/v1/tasks'))}건"

        async def step2(step, caps):
            d9 = TODAY + timedelta(days=9)
            reply = await chat("할 일 추가해줘: 차세대 계약관리 API 명세 리뷰, 마감은 %d월 %d일 오후 6시" % (d9.month, d9.day))
            caps.append(await shot("step02-assistant-create-t9"))
            if "error" in reply["cls"]:
                raise StepFailure("어시스턴트 오류: " + reply["text"][:200])
            if reply["confirm"]:
                raise StepFailure("확인 배너가 떴음(확인 없이 바로 생성되어야 함) | 답변: " + reply["text"][:200])
            created = [t for t in my_tasks() if t["title"] == T9[1]]
            if len(created) != 1:
                raise StepFailure(f"T9 생성 건수가 {len(created)}(1이어야 함) | 답변: {reply['text'][:200]}")
            if local_due(created[0]) != due(9):
                raise StepFailure(f"T9 마감이 {due(9)}이 아님: {local_due(created[0])}")
            if T9[1] not in reply["text"] or str(d9.day) not in reply["text"]:
                raise StepFailure("답변에 제목 또는 마감 날짜가 없음 | 답변: " + reply["text"][:200])
            await to_tasks_screen()
            await wait_js("!!%s" % row_js(T9[1]), 30, "T9 행 표시")
            caps.append(await shot("step02-t9-in-task-list"))
            return f"확인 배너 없이 T9 생성, 마감 {local_due(created[0])}: " + reply["text"][:140].replace("\n", " ")

        async def click_toolbar(prefix):
            await js("(() => { const b=[...document.querySelectorAll('.toolbar button')].find(x=>x.textContent.trim().startsWith(%s)); b && b.click(); })()" % json.dumps(prefix, ensure_ascii=False))
            await asyncio.sleep(1)
            await wait_js("!document.body.innerText.includes('불러오는')", 30, "필터 로딩")

        async def step3(step, caps):
            await to_tasks_screen()
            await click_toolbar("진행 중")
            prog = await titles_visible()
            caps.append(await shot("step03-filter-in-progress"))
            await click_toolbar("지연")
            late = await titles_visible()
            caps.append(await shot("step03-filter-delayed"))

            def shown(lst, k):
                return any(NAMES[k] in x for x in lst)

            problems = []
            if not (shown(prog, "T2") and shown(prog, "T5")):
                problems.append("'진행 중' 필터에 T2·T5가 없음")
            if any(shown(prog, k) for k in ("T1", "T3", "T7")):
                problems.append("'진행 중' 필터에 다른 상태의 할 일이 섞임")
            if not (shown(late, "T3") and shown(late, "T7")):
                problems.append("'지연' 필터에 T3·T7(blocked)이 없음")
            if any(shown(late, k) for k in ("T2", "T5")):
                problems.append("'지연' 필터에 in_progress 할 일이 섞임")
            await click_toolbar("전체")
            await set_input("input[aria-label='마감일 필터']", (TODAY + timedelta(days=1)).strftime("%Y-%m-%d"))
            await asyncio.sleep(1.5)
            await wait_js("!document.body.innerText.includes('불러오는')", 30, "마감일 필터 로딩")
            dated = await titles_visible()
            caps.append(await shot("step03-filter-due"))
            for k in ("T1", "T2", "T3", "T4", "T6"):
                if not shown(dated, k):
                    problems.append(f"마감일 필터(D+1까지)에 {k}가 없음")
            for k in ("T5", "T7", "T8", "T9"):
                if shown(dated, k):
                    problems.append(f"마감일 필터(D+1까지)에 {k}가 포함됨")
            await click_toolbar("해제")
            if problems:
                raise StepFailure("; ".join(problems))
            note("STEP03: 할 일 화면의 '지연' 필터는 blocked를 뜻하지만 주간 보고에서 blocked는 '미해결 이슈', 마감이 지난 할 일은 '지연 업무'로 분류되어 용어가 서로 다름(시나리오 3번 확인 항목).")
            return "진행 중 필터=T2·T5, 지연 필터=T3·T7, 마감일 필터(D+1까지)=T1·T2·T3·T4·T6만 표시. 용어 불일치는 관찰 사항에 기록"

        def check_report(report, need_plan=None):
            problems = []
            for blk in ("완료 업무", "진행 중 업무", "지연 업무", "미해결 이슈"):
                if not report["blocks"].get(blk):
                    problems.append(f"{blk}가 0건")
            if need_plan and not has(report, "다음 주 계획", need_plan):
                problems.append(f"다음 주 계획에 '{need_plan}'이 없음")
            return problems

        async def step4(step, caps):
            await close_drawer()
            await click_nav("주간 업무보고")
            r = await read_report()
            snapshots["지난 1주"] = r
            caps.append(await shot("step04-report-last-week"))
            problems = check_report(r)
            exp = {"완료 업무": ("T1", "T4", "T8"), "지연 업무": ("T2", "T6"), "미해결 이슈": ("T3", "T7")}
            for blk, ks in exp.items():
                for k in ks:
                    if not has(r, blk, NAMES[k]):
                        problems.append(f"{blk}에 {k} 없음")
            if problems:
                raise StepFailure("; ".join(problems) + f" | 기간: {r['period']}, 건수: {counts(r)}")
            return f"기간 {r['period']}, 건수 {counts(r)}, 완료 T1·T4·T8 / 지연 T2·T6 / 미해결 T3·T7 확인"

        async def next_week(key, cap):
            before = await js("(document.querySelector('.hero .eyebrow')||{}).textContent")
            await click_exact("다음 주 ▶")
            await wait_js("(() => { const e=document.querySelector('.hero .eyebrow'); return e && e.textContent !== %s && !!document.querySelector('.stats'); })()" % json.dumps(before, ensure_ascii=False), 180, "다음 주 보고서 생성")
            r = await read_report()
            snapshots[key] = r
            return r, await shot(cap)

        async def step5(step, caps):
            r, c = await next_week("이번 주", "step05-report-this-week")
            caps.append(c)
            problems = check_report(r, need_plan=T9[1])
            if problems:
                raise StepFailure("; ".join(problems) + f" | 기간: {r['period']}, 건수: {counts(r)}")
            return f"기간 {r['period']}, 건수 {counts(r)}, 다음 주 계획에 T9 표시"

        async def step6(step, caps):
            r, c = await next_week("다음 주", "step06-report-next-week")
            caps.append(c)
            problems = check_report(r)
            if problems:
                raise StepFailure("; ".join(problems) + f" | 기간: {r['period']}, 건수: {counts(r)}")
            return f"기간 {r['period']}, 건수 {counts(r)}"

        async def step7(step, caps):
            if not all(k in snapshots for k in ("지난 1주", "이번 주", "다음 주")):
                raise StepHold("앞 단계 보고서 기록이 없어 비교 불가(4~6단계를 같은 실행에서 수행해야 함)")
            c = {k: counts(v) for k, v in snapshots.items()}
            body = {k: v["blocks"] for k, v in snapshots.items()}
            same = all(body[k]["완료 업무"] == body["지난 1주"]["완료 업무"] and body[k]["지연 업무"] == body["지난 1주"]["지연 업무"] for k in body)
            note(f"STEP07: 세 주의 건수 {c}. 완료·지연 목록이 세 주 " + ("모두 같음 — 할 일을 주차로 거르지 않고 현재 시각 기준으로 분류하는 현재 구현과 일치. 주차별로 달라야 한다면 결함 후보(요구사항 정의서 미결 7번)" if same else "사이에 다름"))
            return f"세 주 모두 네 분류 ≥1건(4~6단계에서 확인). 건수 {c}, 완료·지연 목록 {'동일' if same else '상이'}(관찰 사항 기록)"

        async def step8(step, caps):
            try:
                ver = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=3))
                async with websockets.connect(ver["webSocketDebuggerUrl"]) as bws:
                    await bws.send(json.dumps({"id": 1, "method": "Browser.grantPermissions", "params": {"origin": UI, "permissions": ["clipboardReadWrite", "clipboardSanitizedWrite"]}}))
                    await asyncio.wait_for(bws.recv(), 5)
            except Exception:
                pass
            await click_exact("Markdown 복사")
            await asyncio.sleep(0.6)
            label = await js("(() => { const b=document.querySelector('.hero button.primary'); return b ? b.textContent.trim() : null; })()")
            caps.append(await shot("step08-markdown-copy"))
            if label == "복사 실패":
                raise StepHold("클립보드 복사가 실패함(헤드리스 Chrome의 클립보드 제한일 수 있음 — 시스템 밖 원인 가능). 메모장 붙여넣기는 수동 확인 필요")
            if label != "복사됨!":
                raise StepFailure(f"복사 후 버튼 문구가 '복사됨!'이 아님: {label}")
            clip = await js("navigator.clipboard.readText().catch(e => 'READ_FAIL:' + e.message)")
            if isinstance(clip, str) and clip.startswith("READ_FAIL"):
                raise StepHold("'복사됨!' 표시는 확인했으나 클립보드 내용을 읽지 못함: " + clip[:100])
            miss = [k for k in ("완료", "진행", "지연", "이슈", "다음 주 계획") if k not in clip]
            if miss:
                raise StepFailure(f"Markdown에 빠진 항목: {miss} | 앞부분: {clip[:200]}")
            if "- " not in clip:
                raise StepFailure("Markdown 목록 형식이 아님 | 앞부분: " + clip[:200])
            return f"'복사됨!' 표시, 클립보드 {len(clip)}자에 완료/진행/지연/이슈·다음 주 계획 목록 포함"

        async def step9(step, caps):
            reply = await chat("지난주 업무보고 정리해줘")
            caps.append(await shot("step09-assistant-last-week-report"))
            if "error" in reply["cls"]:
                raise StepFailure("어시스턴트 오류: " + reply["text"][:200])
            problems = []
            keys = {"T1": "청구 API", "T2": "쿼리 검증", "T3": "접근권한", "T6": "마스킹 로직"}
            for k, kw in keys.items():
                if kw not in reply["text"]:
                    problems.append(f"답변에 {k}({kw}) 없음")
            if problems:
                raise StepFailure("; ".join(problems) + " | 답변: " + reply["text"][:400])
            note("STEP09 답변 앞부분: " + reply["text"][:300].replace("\n", " "))
            return "답변에 T1·T2·T3·T6 업무가 포함됨(분류·건수는 캡처와 관찰 사항으로 확인): " + reply["text"][:160].replace("\n", " ")

        async def step10(step, caps):
            await to_tasks_screen()
            caps.append(await shot("step10-before-delete"))
            await js("window.__confirmLog = []; window.confirm = (m) => { window.__confirmLog.push(m); return true; };")
            for title in ALL_TITLES:
                await row_click(title, "삭제")
                await wait_js("!%s" % row_js(title), 30, f"'{title}' 행 삭제")
            msgs = await js("window.__confirmLog")
            bad = [t for t in ALL_TITLES if not any(t in m for m in msgs)]
            if bad:
                raise StepFailure(f"삭제 확인창에 제목이 표시되지 않은 항목: {bad} | 확인창: {msgs}")
            await asyncio.sleep(1)
            caps.append(await shot("step10-after-delete"))
            left = my_tasks()
            if left:
                raise StepFailure(f"삭제 후에도 서버 목록에 남음: {[t['title'] for t in left]}")
            await click_nav("주간 업무보고")
            r = await read_report()
            caps.append(await shot("step10-report-after-delete"))
            still = [t for t in ALL_TITLES if any(t in x for v in r["blocks"].values() for x in v)]
            if still:
                raise StepFailure(f"삭제한 할 일이 주간 보고에 남음: {still}")
            return f"T1~T9 삭제(확인창에 제목 표시), 서버 목록·주간 보고에서 제외, 남은 전체 할 일 {len(api('/api/v1/tasks'))}건"

        steps = [
            (1, "STEP01 할 일 T1~T8 등록·수정", step1),
            (2, "STEP02 어시스턴트로 T9 등록", step2),
            (3, "STEP03 필터 확인", step3),
            (4, "STEP04 주간 보고(지난 1주)", step4),
            (5, "STEP05 주간 보고(이번 주)", step5),
            (6, "STEP06 주간 보고(다음 주)", step6),
            (7, "STEP07 세 주 비교", step7),
            (8, "STEP08 Markdown 복사", step8),
            (9, "STEP09 어시스턴트 지난주 보고", step9),
            (10, "STEP10 정리(삭제)", step10),
        ]

        if START == 1:
            await cdp("Page.enable")
            await cdp("DOM.enable")
            await cdp("Emulation.setDeviceMetricsOverride", width=1400, height=900, deviceScaleFactor=1, mobile=False)
            await cdp("Page.navigate", url=UI)
            await asyncio.sleep(4)
        else:
            print(f"재개: STEP{START:02d}부터, 같은 브라우저 화면 상태를 이어서 씀", flush=True)

        for number, name, fn in steps:
            if number < START:
                continue
            caps: list[str] = []
            label = name if number != START or START == 1 else f"{name} (재개 후 결과)"
            try:
                detail = await fn(label, caps)
                record(label, "PASS", detail, caps)
            except StepFailure as e:
                await stop(label, "FAIL", str(e), caps)
            except StepHold as e:
                await stop(label, "보류", str(e), caps)
            except (OSError, urllib.error.URLError, websockets.exceptions.WebSocketException, subprocess.SubprocessError) as e:
                await stop(label, "보류", f"시스템 밖 오류: {type(e).__name__}: {e}", caps)

        write_result("전 단계 PASS")
        print("ALL PASS", flush=True)
        await close_browser()


try:
    asyncio.run(main())
except Halt:
    print(f"중단: 브라우저를 열어 둠(포트 {PORT}). 원인 해결 후 'run_scenario.py S3 <단계>'로 재개", flush=True)
    raise SystemExit(1)
except (OSError, urllib.error.URLError, websockets.exceptions.WebSocketException) as exc:
    state["results"].append({"step": "(실행 중)", "verdict": "보류", "detail": f"시스템 밖 오류로 중단: {type(exc).__name__}: {exc}", "captures": []})
    write_result("보류(중단)", "실행 중")
    print(f"[보류] 시스템 밖 오류로 중단: {type(exc).__name__}: {exc}", flush=True)
    raise SystemExit(1)
