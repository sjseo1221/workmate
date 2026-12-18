"""시나리오 7 실행기: 오늘 브리핑의 메일 신호와 조회 범위(FR-BR-02)를 Chrome 화면으로 검증하고 단계마다 캡처한다.

사용: workmate-agent/.venv/Scripts/python.exe e2e/run_scenario.py S7 [시작단계]
- 사전 조건(사람): Gmail에 M5 "[PG사] 정산 수수료율 변경 안내 확인 요청"(오늘 발송, 읽지 않음, Primary)과 M6(직전 영업일 00:00 이전 수신, 읽지 않음 — 실행 시에는 기존 메일 "[준법감시팀] 개인정보 마스킹 점검 결과 회신 요청"으로 대체)을 준비하고,
  읽지 않은 Primary 메일이 5통 미만이 되도록 나머지는 읽음 처리한다. Google 계정 연결 상태여야 한다.
- 실패(FAIL)와 시스템 밖 원인(보류)은 그 단계에서 즉시 중단하고 result.md에 기록한다. 중단해도 브라우저는 닫지 않는다.
- 알려진 차이: 현재 브리핑은 Gmail 조건 is:unread category:primary 의 최신 5통만 조회하고 날짜 범위가 없다(2단계가 FAIL할 수 있음).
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
OUT = ROOT / "test-captures" / "scenario7"
STATE = OUT / "state.json"
API = os.environ.get("WORKMATE_E2E_API", "http://127.0.0.1:8100")
UI = os.environ.get("WORKMATE_E2E_UI", "http://localhost:3000")
PORT = 9226
PROFILE = Path(tempfile.gettempdir()) / "workmate-e2e-s7-profile"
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
        "# 시나리오 7 수행 결과",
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
                text: p.innerText })))()""")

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


        M5_KEY = "정산 수수료율"      # M5 카드·신호 식별 키
        M6_KEY = "마스킹 점검"        # M6(직전 영업일 이전 수신) 식별 키 — 2026-11-20 사용자 결정: 기존 메일 "[준법감시팀] 개인정보 마스킹 점검 결과 회신 요청"(11/18 수신)으로 대체
        AD_KEYS = ("동호회", "뉴스레터", "광고")
        saved: dict = {}

        def local_hour_ok():
            return True

        async def to_proposals():
            await close_drawer()
            await click_nav("제안함")
            await wait_js("document.body.innerText.includes('Google 계정 연결')", 15, "제안함 화면")
            await asyncio.sleep(2.5)

        async def read_signals():
            await close_drawer()
            await click_nav("오늘 브리핑")
            await wait_js("document.body.innerText.includes('중요 업무 신호') && !document.body.innerText.includes('불러오는')", 120, "오늘 브리핑 표시")
            await asyncio.sleep(1.5)
            if "GOOGLE_PROVIDER_UNAVAILABLE" in await js("document.body.innerText"):
                raise StepHold("오늘 브리핑에 Google Provider 경고가 표시됨(메일 조회 불가)")
            return await js("""(() => { const sec=[...document.querySelectorAll('section.panel')].find(s=>s.querySelector('h2') && s.querySelector('h2').textContent.includes('중요 업무 신호'));
                if(!sec) return null;
                const header=(sec.querySelector('.section-title span')||{}).textContent||'';
                return {count: parseInt(header,10), signals:[...sec.querySelectorAll('.signal')].map(d => ({text: d.textContent, registered: /등록됨/.test(d.textContent)}))}; })()""")

        def mail_signals(sig):
            return [s for s in sig["signals"]]

        # ---------------- 단계 정의 ----------------
        async def step1(step, caps):
            sig = await read_signals()
            caps.append(await shot("step01-briefing-signals"))
            if not sig:
                raise StepFailure("'중요 업무 신호' 영역을 찾지 못함(화면 변경 또는 선택 기준 불일치 가능성)")
            saved["count1"] = sig["count"]
            problems = []
            if not any(M5_KEY in s["text"] for s in sig["signals"]):
                problems.append(f"M5('{M5_KEY}') 신호 없음")
            if sig["count"] != len(sig["signals"]):
                problems.append(f"헤더 개수 {sig['count']} != 목록 {len(sig['signals'])}건")
            if problems:
                raise StepFailure("; ".join(problems) + " | 신호: " + " / ".join(s["text"][:50] for s in sig["signals"]))
            return f"M5 신호 표시, 헤더 개수 = 목록 {len(sig['signals'])}건: " + " / ".join(s["text"][:40] for s in sig["signals"])

        async def step2(step, caps):
            sig = await read_signals()
            caps.append(await shot("step02-m6-excluded"))
            hits = [s["text"][:60] for s in sig["signals"] if M6_KEY in s["text"]]
            if hits:
                raise StepFailure(f"직전 영업일 이전 수신인 M6이 신호에 나옴(FR-BR-02 불일치): {hits}")
            return "M6(직전 영업일 이전 수신)이 신호에 나오지 않음"

        async def step3(step, caps):
            sig = await read_signals()
            caps.append(await shot("step03-ads-excluded"))
            hits = [s["text"][:60] for s in sig["signals"] if any(k in s["text"] for k in AD_KEYS)]
            if hits:
                raise StepFailure(f"광고성 메일이 신호에 나옴: {hits}")
            return "광고·뉴스레터 메일이 신호에 나오지 않음"

        async def step4(step, caps):
            await to_proposals()
            before = len(api("/api/v1/tasks"))
            await click_exact("Gmail 동기화 실행")
            await wait_js("[...document.querySelectorAll('button')].some(b=>b.textContent.trim()==='Gmail 동기화 실행' && !b.disabled)", 300, "Gmail 동기화 완료")
            await asyncio.sleep(3)
            cs = await cards()
            m5 = [c for c in cs if c["type"] == "MAIL" and M5_KEY in c["text"]]
            caps.append(await shot("step04-m5-card"))
            if not m5:
                raise StepFailure("M5 카드 없음(제안함)")
            pid = m5[0]["pid"]
            scope = "(() => [...document.querySelectorAll('.panel')].find(p => ((p.querySelector(':scope > div > span.muted')||{}).textContent||'') === %s))()" % json.dumps(pid, ensure_ascii=False)
            await click_exact("승인", scope)
            await wait_js("(() => { const p=%s; return !p || /Task (생성|재사용)/.test(p.innerText) || /비슷한 Task/.test(p.innerText); })()" % scope, 30, "M5 승인 결과")
            await asyncio.sleep(2)
            caps.append(await shot("step04-m5-approved"))
            tasks = api("/api/v1/tasks")
            new_email = [t for t in tasks if t.get("source_type") == "email" and M5_KEY in t["title"]]
            if not new_email:
                raise StepFailure(f"M5 출처 메일 할 일이 생기지 않음(할 일 {before}→{len(tasks)}건)")
            saved["m5_task"] = new_email[0]["title"]
            return f"M5 카드 승인 → 메일 출처 할 일 생성: '{new_email[0]['title'][:40]}'"

        async def step5(step, caps):
            sig = await read_signals()
            caps.append(await shot("step05-registered-mark"))
            m5 = [s for s in sig["signals"] if M5_KEY in s["text"]]
            if not m5:
                raise StepFailure("M5 신호가 사라짐(승인 후에도 남아 있어야 함)")
            if not m5[0]["registered"]:
                raise StepFailure("M5 신호에 '등록됨'이 없음(related_task_ids)")
            saved["count5"] = sig["count"]
            return "M5 신호가 남아 있고 '등록됨'이 표시됨"

        async def step6(step, caps):
            sig = await read_signals()
            n = sig["count"]
            reply = await chat("오늘 브리핑 해줘")
            caps.append(await shot("step06-assistant-briefing"))
            if "error" in reply["cls"]:
                raise StepFailure("어시스턴트 오류: " + reply["text"][:200])
            t = reply["text"]
            problems = []
            if M6_KEY in t:
                problems.append("답변에 M6이 포함됨")
            m = re.search(r"메일 신호[^\d]{0,8}(\d+)\s*건", t)
            if m and int(m.group(1)) != n:
                problems.append(f"답변의 메일 신호 {m.group(1)}건 != 화면 {n}건")
            if M5_KEY not in t:
                problems.append("답변에 M5 내용이 없음")
            if problems:
                raise StepFailure("; ".join(problems) + " | 답변: " + t[:400])
            return f"메일 신호 건수 {m.group(1) if m else '표기 없음'} (화면 {n}건), M5 포함, M6 제외: " + t[:160].replace("\n", " ")

        steps = [
            (1, "STEP01 브리핑 메일 신호(M5)", step1),
            (2, "STEP02 M6 제외(조회 범위)", step2),
            (3, "STEP03 광고 제외", step3),
            (4, "STEP04 M5 승인", step4),
            (5, "STEP05 '등록됨' 표시", step5),
            (6, "STEP06 어시스턴트 브리핑 일치", step6),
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
    print(f"중단: 브라우저를 열어 둠(포트 {PORT}). 원인 해결 후 'run_scenario.py S7 <단계>'로 재개", flush=True)
    raise SystemExit(1)
except (OSError, urllib.error.URLError, websockets.exceptions.WebSocketException) as exc:
    state["results"].append({"step": "(실행 중)", "verdict": "보류", "detail": f"시스템 밖 오류로 중단: {type(exc).__name__}: {exc}", "captures": []})
    write_result("보류(중단)", "실행 중")
    print(f"[보류] 시스템 밖 오류로 중단: {type(exc).__name__}: {exc}", flush=True)
    raise SystemExit(1)
