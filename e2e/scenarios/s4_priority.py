"""시나리오 4 실행기: 오늘의 우선순위 Top 3 점수(결정적 계산)를 Chrome 화면으로 검증하고 단계마다 캡처한다.

사용: workmate-agent/.venv/Scripts/python.exe e2e/run_scenario.py S4 [시작단계]
- 당일 16:00 이전에만 실행한다(마감·일정 시각이 지나면 점수가 바뀜). 16시 이후면 보류한다.
- 실패(FAIL)와 시스템 밖 원인(보류)은 그 단계에서 즉시 중단하고 result.md에 기록한다. 중단해도 브라우저는 닫지 않는다.
- 정리하지 않는다: 활성 할 일 A·B·D·E와 기존 4건, C는 완료 상태로 남겨 시나리오 5로 이어간다.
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
OUT = ROOT / "test-captures" / "scenario4"
STATE = OUT / "state.json"
API = os.environ.get("WORKMATE_E2E_API", "http://127.0.0.1:8100")
UI = os.environ.get("WORKMATE_E2E_UI", "http://localhost:3000")
PORT = 9226
PROFILE = Path(tempfile.gettempdir()) / "workmate-e2e-s4-profile"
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
        "# 시나리오 4 수행 결과",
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

        # (ID, 제목, 마감 D±n(None=없음), 마감 시각, 중요도, 설정할 상태)
        TASKS = [
            ("A", "보험금 지급 API 장애 원인 분석", -1, "18:00", 9, "blocked"),
            ("B", "IFRS17 결산 배치 배포 승인 요청", 0, "23:00", 6, "todo"),
            ("C", "청구 시스템 코드 리뷰 반영", 1, "10:00", 4, "in_progress"),
            ("D", "보험료 산출 로직 리팩터링", 5, "18:00", 3, "todo"),
            ("E", "사내 기술 세미나 자료 준비", None, None, 2, "todo"),
        ]
        ALL_TITLES = [x[1] for x in TASKS]
        NAMES = {x[0]: x[1] for x in TASKS}

        def due(n, hhmm):
            return (TODAY + timedelta(days=n)).strftime("%Y-%m-%d") + "T" + hhmm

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


        # ---------------- 오늘 브리핑 읽기 ----------------
        async def read_top3():
            await wait_js("!!document.querySelector('.priority-card') && !document.body.innerText.includes('불러오는')", 120, "오늘 브리핑 Top 3 표시")
            await asyncio.sleep(0.8)
            return await js("""(() => [...document.querySelectorAll('.priority-card')].map(c => {
                const muted = [...c.querySelectorAll('p.muted')].map(p => p.textContent.trim());
                return {
                    rank: parseInt(c.querySelector('.rank').textContent, 10),
                    score: parseInt(c.querySelector('.score').textContent, 10),
                    title: c.querySelector('h3').textContent.trim(),
                    reason: (c.querySelector('.reason')||{}).textContent || '',
                    breakdown: muted[0] || '',
                    movement: (c.querySelector('.movement')||{}).textContent || '',
                    change_reason: muted[1] || ''
                };
            }))()""")

        def parse_breakdown(text):
            out = {}
            for label in ("마감임박도", "중요도", "지연/차단", "회의 약속", "일정 연관"):
                m = re.search(re.escape(label) + r"\s+(\d+)", text)
                out[label] = int(m.group(1)) if m else None
            return out

        async def open_briefing():
            await close_drawer()
            await click_nav("오늘 브리핑")
            return await read_top3()

        def fmt(cards):
            return " / ".join(f"{c['rank']}위 {c['title']} {c['score']}점" for c in cards)

        EXPECT_BREAKDOWN = {
            "A": {"마감임박도": 40, "중요도": 20, "지연/차단": 15, "회의 약속": 0, "일정 연관": 0},
            "B": {"마감임박도": 35, "중요도": 15, "지연/차단": 0, "회의 약속": 0, "일정 연관": 0},
            "C": {"마감임박도": 30, "중요도": 8, "지연/차단": 0, "회의 약속": 0, "일정 연관": 0},
        }
        EXPECT_REASON = {"A": ("기한 초과", "중요도", "차단"), "B": ("오늘 마감", "중요도"), "C": ("마감 임박", "중요도")}
        top3_first: list = []

        # ---------------- 단계 정의 ----------------
        async def step1(step, caps):
            if datetime.now().hour >= 16:
                raise StepHold("16:00 이후라 시나리오 4를 실행할 수 없음(마감·일정 시각이 지나면 점수가 바뀜)")
            exist = [t["title"] for t in my_tasks()]
            if exist:
                raise StepHold(f"시작 전에 시나리오 4 할 일이 이미 있음: {exist}")
            base = api("/api/v1/tasks")
            if len(base) != 4:
                raise StepHold(f"시작 전 할 일이 4건이 아님({len(base)}건): {[t['title'] for t in base]} — Top 3 기대값이 달라질 수 있음")
            await to_tasks_screen()
            for tid, title, n, hhmm, imp, status in TASKS:
                await click_exact("＋ 할 일 등록")
                await wait_js("!!document.querySelector('form.panel')", 10, "등록 폼 열림")
                await set_input("form.panel input[placeholder]", title)
                if n is not None:
                    await set_input("form.panel input[type=datetime-local]", due(n, hhmm))
                await set_input("form.panel input[type=number]", str(imp))
                await asyncio.sleep(0.3)
                await click_exact("등록")
                await wait_js("!!%s" % row_js(title), 30, f"{tid} 행 표시")
                await wait_js("!document.querySelector('form.panel')", 10, "등록 폼 닫힘")
                if status != "todo":
                    await row_click(title, "수정")
                    await wait_js("!!document.querySelector('form.panel select')", 10, "수정 폼 열림")
                    await set_input("form.panel select", status, tag="select")
                    await asyncio.sleep(0.3)
                    await click_exact("수정 저장")
                    await wait_js("!document.querySelector('form.panel')", 20, "수정 폼 닫힘")
                    await asyncio.sleep(1)
            await asyncio.sleep(1)
            caps.append(await shot("step01-tasks-registered"))
            got = {t["title"]: t for t in my_tasks()}
            problems = []
            for tid, title, n, hhmm, imp, status in TASKS:
                t = got.get(title)
                if not t:
                    problems.append(f"{tid} 서버에 없음")
                    continue
                if t["status"] != status:
                    problems.append(f"{tid} 상태 {t['status']} != {status}")
                if t.get("priority_hint") != imp:
                    problems.append(f"{tid} 중요도 {t.get('priority_hint')} != {imp}")
                exp_due = due(n, hhmm) if n is not None else None
                if local_due(t) != exp_due:
                    problems.append(f"{tid} 마감 {local_due(t)} != {exp_due}")
            shown = await js("%s.map(r => r.children[3].textContent.trim())" % ROW)
            if problems:
                raise StepFailure("; ".join(problems))
            return f"A~E 등록(서버: 상태·중요도·마감 일치, A=blocked, C=in_progress), 화면 중요도 열: {shown}"

        async def step2(step, caps):
            cards_ = await open_briefing()
            top3_first[:] = cards_
            caps.append(await shot("step02-briefing-top3"))
            problems = []
            want = [("A", 75), ("B", 50), ("C", 38)]
            if len(cards_) != 3:
                problems.append(f"Top 3 카드가 {len(cards_)}개")
            for (k, score), c in zip(want, cards_):
                if NAMES[k] not in c["title"] or c["score"] != score:
                    problems.append(f"{k}: 기대 {NAMES[k]} {score}점, 실제 {c['rank']}위 {c['title']} {c['score']}점")
                for kw in EXPECT_REASON[k]:
                    if kw not in c["reason"]:
                        problems.append(f"{k} 근거에 '{kw}' 없음(실제: {c['reason']})")
            if problems:
                raise StepFailure("; ".join(problems) + " | 실제: " + fmt(cards_))
            return "Top 3 = " + fmt(cards_) + " / 근거: " + " | ".join(c["reason"] for c in cards_)

        async def step3(step, caps):
            problems = []
            for k, c in zip(("A", "B", "C"), top3_first or await read_top3()):
                got = parse_breakdown(c["breakdown"])
                if got != EXPECT_BREAKDOWN[k]:
                    problems.append(f"{k} 구성 점수 기대 {EXPECT_BREAKDOWN[k]}, 실제 {got} (원문: {c['breakdown']})")
                if sum(v for v in got.values() if v is not None) != c["score"]:
                    problems.append(f"{k} 구성 합계가 표시 점수와 다름")
            caps.append(await shot("step03-score-breakdown"))
            if problems:
                raise StepFailure("; ".join(problems))
            return "A 40+20+15, B 35+15, C 30+8 구성 점수가 표와 일치하고 합계가 표시 점수와 같음"

        async def step4(step, caps):
            base = [(c["rank"], c["title"], c["score"], c["breakdown"]) for c in top3_first]
            for i in (1, 2):
                await click_exact("↻ 새로고침")
                await asyncio.sleep(0.8)
                again = await read_top3()
                if [(c["rank"], c["title"], c["score"], c["breakdown"]) for c in again] != base:
                    caps.append(await shot(f"step04-refresh{i}"))
                    raise StepFailure(f"새로고침 {i}회차 결과가 다름: {fmt(again)}")
            caps.append(await shot("step04-refresh-twice"))
            return "새로고침 2회 모두 같은 순위·점수·구성: " + fmt(top3_first)

        async def step5(step, caps):
            reply = await chat("오늘 브리핑 해줘")
            caps.append(await shot("step05-assistant-briefing"))
            if "error" in reply["cls"]:
                raise StepFailure("어시스턴트 오류: " + reply["text"][:200])
            txt = reply["text"]
            problems = [f"답변에 {x} 없음" for x in ("장애 원인", "배포 승인", "코드 리뷰 반영", "75", "50", "38") if x not in txt]
            if problems:
                raise StepFailure("; ".join(problems) + " | 답변: " + txt[:400])
            return "같은 Top 3와 점수로 답함: " + txt[:200].replace("\n", " ")

        async def step6(step, caps):
            await to_tasks_screen()
            await row_click(NAMES["C"], "완료")
            await asyncio.sleep(1.5)
            t = [t for t in my_tasks() if t["title"] == NAMES["C"]][0]
            caps.append(await shot("step06-c-done"))
            if t["status"] != "done":
                raise StepFailure(f"C 상태가 done이 아님: {t['status']}")
            return "C 완료 처리 → 서버 상태 done"

        async def step7(step, caps):
            reply = await chat("우선순위 다시 계산해줘")
            caps.append(await shot("step07-assistant-rerank"))
            if "error" in reply["cls"]:
                raise StepFailure("어시스턴트 오류: " + reply["text"][:200])
            txt = reply["text"]
            problems = [f"답변에 {x} 없음" for x in ("장애 원인", "배포 승인", "리팩터링", "75", "50", "18") if x not in txt]
            if "코드 리뷰" not in txt:
                problems.append("변경 사유에 C(코드 리뷰 반영) 언급 없음")
            if "세미나" in txt and re.search(r"세미나[^\n]{0,40}(Top|1위|2위|3위)", txt):
                problems.append("E(세미나)가 Top 3로 언급됨")
            if problems:
                raise StepFailure("; ".join(problems) + " | 답변: " + txt[:500])
            return "새 Top 3 A 75·B 50·D 18, C 제외·D 진입 언급: " + txt[:240].replace("\n", " ")

        async def step8(step, caps):
            cards_ = await open_briefing()
            caps.append(await shot("step08-briefing-after-rerank"))
            problems = []
            for (k, score), c in zip((("A", 75), ("B", 50), ("D", 18)), cards_):
                if NAMES[k] not in c["title"] or c["score"] != score:
                    problems.append(f"{k}: 기대 {NAMES[k]} {score}점, 실제 {c['rank']}위 {c['title']} {c['score']}점")
            if len(cards_) != 3:
                problems.append(f"Top 3 카드가 {len(cards_)}개")
            if any(NAMES["E"] in c["title"] for c in cards_):
                problems.append("E가 Top 3에 나옴")
            if problems:
                raise StepFailure("; ".join(problems) + " | 실제: " + fmt(cards_))
            moves = " / ".join(f"{c['title'][:8]}: {c['movement']} {c['change_reason']}".strip() for c in cards_)
            return "Top 3 = " + fmt(cards_) + " | 변동 표시: " + moves

        steps = [
            (1, "STEP01 A~E 등록·수정", step1),
            (2, "STEP02 오늘 브리핑 Top 3", step2),
            (3, "STEP03 점수 구성 확인", step3),
            (4, "STEP04 새로고침 결정성", step4),
            (5, "STEP05 어시스턴트 브리핑", step5),
            (6, "STEP06 C 완료 처리", step6),
            (7, "STEP07 우선순위 재계산", step7),
            (8, "STEP08 브리핑 재확인", step8),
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

        write_result("전 단계 PASS" if all(r["verdict"] == "PASS" for r in state["results"]) else "일부 FAIL·보류 포함(표 참고)")
        print("ALL DONE", flush=True)
        await close_browser()


try:
    asyncio.run(main())
except Halt:
    print(f"중단: 브라우저를 열어 둠(포트 {PORT}). 원인 해결 후 'run_scenario.py S4 <단계>'로 재개", flush=True)
    raise SystemExit(1)
except (OSError, urllib.error.URLError, websockets.exceptions.WebSocketException) as exc:
    state["results"].append({"step": "(실행 중)", "verdict": "보류", "detail": f"시스템 밖 오류로 중단: {type(exc).__name__}: {exc}", "captures": []})
    write_result("보류(중단)", "실행 중")
    print(f"[보류] 시스템 밖 오류로 중단: {type(exc).__name__}: {exc}", flush=True)
    raise SystemExit(1)
