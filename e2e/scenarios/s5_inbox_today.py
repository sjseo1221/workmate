"""시나리오 5 실행기: 메일·일정이 제안함 승인을 거쳐 오늘 할 일과 Top 3에 반영되는지 Chrome 화면으로 검증하고 단계마다 캡처한다.

사용: workmate-agent/.venv/Scripts/python.exe e2e/run_scenario.py S5 [시작단계]
- 사전 준비(사람): 오늘 17:00~18:00 확정 일정 E5 "IFRS17 결산 배치 점검 회의"와, 받은편지함 최신 5통 안의 메일 M4
  "[보험금지급팀] 지급 배치 장애 조치 결과 오늘 18시까지 공유 요청". 시나리오 4 데이터(A·B·D·E, C 완료)와 시나리오 2의 E1 카드가 남아 있어야 한다.
- 당일 16:00 이전에만 실행한다(17:00 이후면 E5가 마감 경과 +10으로 75점이 되어 A와 동점).
- 실패(FAIL)와 시스템 밖 원인(보류)은 그 단계에서 즉시 중단하고 result.md에 기록한다. 중단해도 브라우저는 닫지 않는다.
- 정리하지 않는다. 10단계의 유사 할 일 재확인은 "그래도 추가"를 누르지 않고 그대로 둔다(취소 = 등록 안 함).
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
OUT = ROOT / "test-captures" / "scenario5"
STATE = OUT / "state.json"
API = os.environ.get("WORKMATE_E2E_API", "http://127.0.0.1:8100")
UI = os.environ.get("WORKMATE_E2E_UI", "http://localhost:3000")
PORT = 9226
PROFILE = Path(tempfile.gettempdir()) / "workmate-e2e-s5-profile"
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
        "# 시나리오 5 수행 결과",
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

        # ---------------- 시나리오 4 데이터(이전 시나리오에서 이어짐) ----------------
        NAMES = {"A": "보험금 지급 API 장애 원인 분석", "B": "IFRS17 결산 배치 배포 승인 요청", "C": "청구 시스템 코드 리뷰 반영",
                 "D": "보험료 산출 로직 리팩터링", "E": "사내 기술 세미나 자료 준비"}
        E5_KEY = "점검 회의"          # E5 카드·할 일 제목 식별 키
        M4_KEY = "지급 배치"          # M4 카드·할 일 제목 식별 키
        EXPECT_BREAKDOWN = {
            "A": {"마감임박도": 40, "중요도": 20, "지연/차단": 15, "회의 약속": 0, "일정 연관": 0},
            "E5": {"마감임박도": 35, "중요도": 20, "지연/차단": 0, "회의 약속": 0, "일정 연관": 10},
            "M4": {"마감임박도": 35, "중요도": 20, "지연/차단": 0, "회의 약속": 0, "일정 연관": 0},
        }

        def due(n, hhmm):
            return (TODAY + timedelta(days=n)).strftime("%Y-%m-%d") + "T" + hhmm

        def local_due(t):
            if not t.get("due_at"):
                return None
            return datetime.fromisoformat(t["due_at"].replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%dT%H:%M")

        def task_by(source_type, key):
            return next((t for t in api("/api/v1/tasks") if t.get("source_type") == source_type and key in t["title"]), None)

        def card_scope(pid):
            return "(() => [...document.querySelectorAll('.panel')].find(p => ((p.querySelector(':scope > div > span.muted')||{}).textContent||'') === %s))()" % json.dumps(pid, ensure_ascii=False)

        async def card_values(pid):
            """카드의 입력값(제목·담당자·마감·우선순위)을 읽는다."""
            return await js("(() => { const p=%s; if(!p) return null; const i=[...p.querySelectorAll('input')]; return {title:i[0].value, assignee:i[1].value, due:i[2].value, priority:i[3].value}; })()" % card_scope(pid))

        async def set_card_input(pid, index, value):
            ok = await js("(() => { const p=%s; if(!p) return false; const el=[...p.querySelectorAll('input')][%d]; if(!el) return false; const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set; set.call(el, %s); el.dispatchEvent(new Event('input',{bubbles:true})); return true; })()" % (card_scope(pid), index, json.dumps(value, ensure_ascii=False)))
            if not ok:
                raise StepFailure(f"카드 입력칸을 찾지 못함: {pid} #{index}")

        async def to_proposals():
            await close_drawer()
            await click_nav("제안함")
            await wait_js("document.body.innerText.includes('Google 계정 연결')", 15, "제안함 화면")
            await asyncio.sleep(1.5)

        def pick(cs, kind, *keys):
            return [c for c in cs if c["type"] == kind and any(k in c["text"] for k in keys)]

        SYNC_NOTE_GMAIL = r"/메일 \d+건 분석|동기화 실패|HTTP \d+/"
        SYNC_NOTE_CAL = r"/일정 \d+건 확인|동기화 실패|HTTP \d+/"
        saved: dict = {}

        # ---------------- 단계 정의 ----------------
        async def step1(step, caps):
            if datetime.now().hour >= 16:
                raise StepHold("16:00 이후라 시나리오 5를 실행할 수 없음(17:00 이후에는 E5 점수가 달라짐)")
            if task_by("calendar", E5_KEY) or task_by("email", M4_KEY):
                raise StepHold("시작 전에 E5 또는 M4 할 일이 이미 있음")
            await to_proposals()
            note_ = await run_sync("Calendar 동기화 실행", "Calendar 동기화 실행", SYNC_NOTE_CAL, 120)
            cs = await cards()
            caps.append(await shot("step01-calendar-sync"))
            e5, e1, e2 = pick(cs, "CALENDAR", E5_KEY), pick(cs, "CALENDAR", "배포 리허설"), pick(cs, "CALENDAR", "손해사정")
            problems = []
            if not e5:
                problems.append("E5 카드 없음")
            if not e1:
                problems.append("시나리오 2의 E1 카드가 사라짐")
            if e2:
                problems.append("무시한 E2 카드가 다시 나타남(시나리오 2에서 화면 잔존이 이미 확인된 결함 후보일 수 있음)")
            if problems:
                raise StepFailure("; ".join(problems) + f" | 동기화 결과: {note_}")
            v = await card_values(e5[0]["pid"])
            saved["e5_pid"] = e5[0]["pid"]
            if not v["due"].endswith("17:00"):
                raise StepFailure(f"E5 카드 마감 칸이 17:00으로 채워지지 않음: '{v['due']}' (카드: {e5[0]['date']})")
            return f"E5 카드 생성(마감 칸 {v['due']}), E1 대기 유지, E2 재제안 없음 / {note_}"

        async def step2(step, caps):
            await to_proposals()
            note_ = await run_sync("Gmail 동기화 실행", "Gmail 동기화 실행", SYNC_NOTE_GMAIL, 300)
            cs = await cards()
            caps.append(await shot("step02-gmail-sync"))
            m4 = pick(cs, "MAIL", M4_KEY)
            if not m4:
                raise StepFailure(f"M4 카드 없음 | 동기화 결과: {note_}")
            v = await card_values(m4[0]["pid"])
            saved["m4_pid"] = m4[0]["pid"]
            if v["due"]:
                raise StepFailure(f"M4 카드 마감 칸이 비어 있지 않음: '{v['due']}'")
            return f"M4 카드 생성(제목 '{v['title'][:40]}'), 마감 칸 비어 있음 / {note_}"

        async def step3(step, caps):
            await to_proposals()
            cs = await cards()
            e5, m4 = pick(cs, "CALENDAR", E5_KEY), pick(cs, "MAIL", M4_KEY)
            if not e5 or not m4:
                raise StepFailure(f"승인할 카드가 없음(E5 {len(e5)}, M4 {len(m4)})")
            e5p, m4p = e5[0]["pid"], m4[0]["pid"]
            before = {t["task_id"] for t in api("/api/v1/tasks")}
            await set_card_input(e5p, 3, "8")
            await set_card_input(m4p, 2, due(0, "18:00"))
            await set_card_input(m4p, 3, "9")
            await asyncio.sleep(0.4)
            caps.append(await shot("step03a-before-approve"))
            for pid in (e5p, m4p):
                await click_exact("승인", card_scope(pid))
                await wait_js("(() => { const p=%s; return !p || /Task (생성|재사용)/.test(p.innerText) || /비슷한 Task/.test(p.innerText); })()" % card_scope(pid), 30, f"{pid} 승인 결과")
                if await js("(() => { const p=%s; return !!p && /비슷한 Task/.test(p.innerText); })()" % card_scope(pid)):
                    raise StepFailure(f"{pid} 승인 시 유사 할 일 재확인이 뜸")
            await asyncio.sleep(2)
            caps.append(await shot("step03b-approved"))
            new = [t for t in api("/api/v1/tasks") if t["task_id"] not in before]
            e5t = next((t for t in new if t.get("source_type") == "calendar"), None)
            m4t = next((t for t in new if t.get("source_type") == "email"), None)
            problems = []
            if not e5t or not m4t:
                raise StepFailure(f"새 할 일 생성 부족: {[(t['title'], t.get('source_type')) for t in new]}")
            if e5t.get("priority_hint") != 8 or local_due(e5t) != due(0, "17:00"):
                problems.append(f"E5 할 일 중요도/마감 불일치: {e5t.get('priority_hint')} / {local_due(e5t)}")
            if m4t.get("priority_hint") != 9 or local_due(m4t) != due(0, "18:00"):
                problems.append(f"M4 할 일 중요도/마감 불일치: {m4t.get('priority_hint')} / {local_due(m4t)}")
            await asyncio.sleep(1.5)
            cs2 = await cards()
            if pick(cs2, "CALENDAR", E5_KEY) or pick(cs2, "MAIL", M4_KEY):
                problems.append("승인한 카드가 제안함에서 사라지지 않음")
            if problems:
                raise StepFailure("; ".join(problems))
            return f"E5 승인(중요도 8, 마감 17:00, 출처 calendar) · M4 승인(중요도 9, 마감 18:00, 출처 email) → 할 일 2건 생성, 카드 사라짐: '{e5t['title'][:30]}' / '{m4t['title'][:30]}'"

        async def step4(step, caps):
            await to_tasks_screen()
            await set_input("input[aria-label=\"마감일 필터\"]", TODAY.strftime("%Y-%m-%d"))
            await asyncio.sleep(2)
            titles = await titles_visible()
            caps.append(await shot("step04-due-filter"))
            want = [NAMES["A"], NAMES["B"], E5_KEY, M4_KEY]
            problems = [f"'{w}' 행이 안 보임" for w in want if not any(w in t for t in titles)]
            extra = [t for t in titles if not any(w in t for w in want)]
            if extra:
                problems.append(f"필터에 나오면 안 되는 행: {extra}")
            await click_exact("해제")
            if problems:
                raise StepFailure("; ".join(problems) + f" | 보인 행: {titles}")
            return f"마감일 필터({TODAY}) → A·B·E5·M4 {len(titles)}건만 표시(D·E·C·마감 없는 할 일 제외)"

        async def step5(step, caps):
            cards_ = await open_briefing()
            saved["top3"] = cards_
            caps.append(await shot("step05-briefing-top3"))
            problems = []
            if len(cards_) != 3:
                problems.append(f"Top 3 카드가 {len(cards_)}개")
            want = [("A", NAMES["A"], 75), ("E5", E5_KEY, 65), ("M4", M4_KEY, 55)]
            for (k, key, score), c in zip(want, cards_):
                if key not in c["title"] or c["score"] != score:
                    problems.append(f"{k}: 기대 {key} {score}점, 실제 {c['rank']}위 {c['title']} {c['score']}점")
                got = parse_breakdown(c["breakdown"])
                if got != EXPECT_BREAKDOWN[k]:
                    problems.append(f"{k} 구성 점수 기대 {EXPECT_BREAKDOWN[k]}, 실제 {got}")
            if len(cards_) >= 3:
                if "관련 일정 임박" not in cards_[1]["reason"]:
                    problems.append(f"E5 근거에 '관련 일정 임박' 없음(실제: {cards_[1]['reason']})")
                if "오늘 마감" not in cards_[2]["reason"]:
                    problems.append(f"M4 근거에 '오늘 마감' 없음(실제: {cards_[2]['reason']})")
            if any(NAMES["B"] in c["title"] for c in cards_):
                problems.append("B가 Top 3에 있음(4위여야 함)")
            if problems:
                raise StepFailure("; ".join(problems) + " | 실제: " + fmt(cards_))
            return "Top 3 = " + fmt(cards_) + " / 근거: " + " | ".join(c["reason"] for c in cards_) + " / B는 Top 3 밖"

        async def step6(step, caps):
            body = await js("document.body.innerText")
            if "GOOGLE_PROVIDER_UNAVAILABLE" in body:
                raise StepHold("오늘 브리핑에 Google Provider 경고가 표시됨(시나리오 문서: 보류)")
            row = await js("(() => { const r=[...document.querySelectorAll('.timeline > div')].find(d => d.textContent.includes(%s)); return r ? r.textContent : null; })()" % json.dumps(E5_KEY, ensure_ascii=False))
            caps.append(await shot("step06-today-events"))
            if not row:
                raise StepFailure("오늘 일정에 E5가 없음")
            if not re.search(r"17:00|오후\s*0?5:00", row):
                raise StepFailure(f"E5 시각이 17:00으로 표시되지 않음: {row}")
            return f"오늘 일정에 E5 표시: {row.strip()}"

        async def ask(question, check, fail_text, cap):
            async def run(step, caps):
                reply = await chat(question)
                caps.append(await shot(cap))
                if "error" in reply["cls"]:
                    raise StepFailure("어시스턴트 오류: " + reply["text"][:200])
                problems = check(reply["text"])
                if problems:
                    raise StepFailure(f"{fail_text}: {'; '.join(problems)} | 답변: {reply['text'][:500]}")
                return reply["text"][:240].replace("\n", " ")
            return run

        def check7(txt):
            p = [f"답변에 {x} 없음" for x in ("장애 원인", "배포 승인") if x not in txt]
            if E5_KEY not in txt:
                p.append("E5(점검 회의) 없음")
            if M4_KEY not in txt:
                p.append("M4(지급 배치) 없음")
            if "코드 리뷰" in txt:
                p.append("완료된 C가 목록에 있음")
            if not re.search(r"막힘|차단|blocked", txt):
                p.append("A의 막힘 상태 언급 없음")
            if re.search(r"(확인해|확인하시|목록에서 확인)[^\n]{0,20}(주세요|보세요)", txt) and "장애 원인" not in txt:
                p.append("목록을 사용자에게 미룸")
            return p

        step7 = await ask("오늘 해야 할 일 목록 보여줘", check7, "실제 할 일 목록 조회 기대와 다름", "step07-assistant-task-list")
        step8 = await ask("IFRS17 점검 회의 몇 시야?", lambda t: [] if re.search(r"오후\s*5시|오후 다섯 시|17시|17:00|5:00", t) else ["'오늘 오후 5시'가 없음"], "회의 시각 기대와 다름", "step08-assistant-meeting-time")

        async def step9(step, caps):
            await to_proposals()
            g = await run_sync("Gmail 동기화 실행", "Gmail 동기화 실행", SYNC_NOTE_GMAIL, 300)
            c_ = await run_sync("Calendar 동기화 실행", "Calendar 동기화 실행", SYNC_NOTE_CAL, 120)
            caps.append(await shot("step09-resync"))
            cs = await cards()
            problems = []
            if pick(cs, "CALENDAR", E5_KEY):
                problems.append("승인한 E5가 다시 제안됨")
            if pick(cs, "MAIL", M4_KEY):
                problems.append("승인한 M4가 다시 제안됨")
            if problems:
                raise StepFailure("; ".join(problems) + f" | Gmail: {g} / Calendar: {c_}")
            return f"E5·M4 재제안 없음 / Gmail: {g} / Calendar: {c_}"

        async def step10(step, caps):
            await to_proposals()
            cs = await cards()
            e1 = pick(cs, "CALENDAR", "배포 리허설")
            if not e1:
                raise StepFailure("제안함에 남아 있어야 할 E1 카드가 없음")
            pid = e1[0]["pid"]
            e5t = task_by("calendar", E5_KEY)
            if not e5t:
                raise StepFailure("비교할 E5 할 일이 없음")
            before_n = len(api("/api/v1/tasks"))
            await set_card_input(pid, 0, e5t["title"])
            await set_card_input(pid, 2, due(0, "17:00"))
            await asyncio.sleep(0.4)
            await click_exact("승인", card_scope(pid))
            await wait_js("(() => { const p=%s; return !p || /Task (생성|재사용)/.test(p.innerText) || /비슷한 Task/.test(p.innerText); })()" % card_scope(pid), 30, "승인 결과")
            asked = await js("(() => { const p=%s; return !!p && /비슷한 Task/.test(p.innerText) && /그래도 추가/.test(p.innerText); })()" % card_scope(pid))
            caps.append(await shot("step10-similar-confirm"))
            after_n = len(api("/api/v1/tasks"))
            if not asked:
                raise StepFailure(f"유사 할 일 재확인이 뜨지 않음(할 일 {before_n}→{after_n}건)")
            if after_n != before_n:
                raise StepFailure(f"재확인 중인데 할 일이 생성됨({before_n}→{after_n})")
            return f"'비슷한 Task가 이미 있습니다' 재확인 표시(그래도 추가 버튼 노출), '그래도 추가'를 누르지 않아 등록 안 됨(할 일 {after_n}건 그대로)"

        steps = [
            (1, "STEP01 Calendar 동기화(E5)", step1),
            (2, "STEP02 Gmail 동기화(M4)", step2),
            (3, "STEP03 E5·M4 승인", step3),
            (4, "STEP04 마감일 필터", step4),
            (5, "STEP05 오늘 브리핑 Top 3", step5),
            (6, "STEP06 오늘 일정 표시", step6),
            (7, "STEP07 어시스턴트 할 일 목록", step7),
            (8, "STEP08 어시스턴트 회의 시각", step8),
            (9, "STEP09 재동기화", step9),
            (10, "STEP10 유사 할 일 재확인", step10),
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
    print(f"중단: 브라우저를 열어 둠(포트 {PORT}). 원인 해결 후 'run_scenario.py S5 <단계>'로 재개", flush=True)
    raise SystemExit(1)
except (OSError, urllib.error.URLError, websockets.exceptions.WebSocketException) as exc:
    state["results"].append({"step": "(실행 중)", "verdict": "보류", "detail": f"시스템 밖 오류로 중단: {type(exc).__name__}: {exc}", "captures": []})
    write_result("보류(중단)", "실행 중")
    print(f"[보류] 시스템 밖 오류로 중단: {type(exc).__name__}: {exc}", flush=True)
    raise SystemExit(1)
