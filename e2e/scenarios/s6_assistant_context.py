"""시나리오 6 실행기: 어시스턴트의 대화 맥락 이어가기(후속 질문 해석·주제 전환, FR-AS-05)를 Chrome 화면으로 검증하고 단계마다 캡처한다.

사용: workmate-agent/.venv/Scripts/python.exe e2e/run_scenario.py S6 [시작단계]
- 사전 조건: S2의 준법감시팀 메일(M1, 회신 기한 11월 20일·점검 대상 3개 항목)과 S5의 일정 E5 "IFRS17 결산 배치 점검 회의"(오늘 17:00~18:00)가 있어야 한다. 새 브라우저(새 대화)로 시작한다.
- 실패(FAIL)와 시스템 밖 원인(보류)은 그 단계에서 즉시 중단하고 result.md에 기록한다. 중단해도 브라우저는 닫지 않는다.
- 7단계는 6단계 답변이 번호 목록일 때만 수행한다(아니면 사유를 기록하고 건너뛴다).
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
OUT = ROOT / "test-captures" / "scenario6"
STATE = OUT / "state.json"
API = os.environ.get("WORKMATE_E2E_API", "http://127.0.0.1:8100")
UI = os.environ.get("WORKMATE_E2E_UI", "http://localhost:3000")
PORT = 9226
PROFILE = Path(tempfile.gettempdir()) / "workmate-e2e-s6-profile"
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
        "# 시나리오 6 수행 결과",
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


        saved: dict = {}

        # ---------------- 단계 정의 ----------------
        def ask(question, check, cap):
            async def run(step, caps):
                reply = await chat(question)
                caps.append(await shot(cap))
                if "error" in reply["cls"]:
                    raise StepFailure("어시스턴트 오류: " + reply["text"][:200])
                problems = check(reply["text"], reply["confirm"])
                if problems:
                    raise StepFailure("; ".join(problems) + f" | 질문: {question} | 답변: {reply['text'][:500]}")
                saved[cap] = reply["text"]
                return reply["text"][:240].replace("\n", " ")
            return run

        MEETING_TIME = r"오후\s*5시|오후 다섯 시|17시|17:00"
        MEETING_END = r"오후\s*6시|오후 여섯 시|18시|18:00"

        def check1(t, c):
            return [] if re.search(MEETING_TIME, t) else ["'오늘 오후 5시'가 없음"]

        def check2(t, c):
            p = []
            if re.search(r"어떤 회의|어느 회의|구체적으로|알려 주세요|알려주세요", t) and not re.search(MEETING_END, t):
                p.append("'그 회의'를 해석하지 못하고 되물음")
            if not re.search(MEETING_END, t):
                p.append("종료 시각 '오후 6시'가 없음")
            return p

        def check3(t, c):
            p = [] if re.search(r"11월\s*20일|20일|금요일", t) else ["회신 기한 11월 20일(금)이 없음"]
            if c:
                p.append("정보 질문에 확인 배너가 뜸")
            return p

        def check4(t, c):
            p = [f"점검 대상 '{x}' 없음" for x in ("주민등록번호", "계좌번호", "연락처") if x not in t]
            if re.search(MEETING_TIME + "|" + MEETING_END, t):
                p.append("메일 질문인데 회의 시각을 섞어 답함")
            return p

        def check5(t, c):
            p = [] if re.search(r"11월\s*20일|20일|금요일", t) else ["직전 주제(메일)의 회신 기한 11월 20일이 없음"]
            if re.search(MEETING_TIME + "|" + MEETING_END, t):
                p.append("이전 주제(회의) 시각을 마감으로 답함")
            return p

        def check6(t, c):
            p = []
            if all(x in t for x in ("주민등록번호", "계좌번호", "연락처")) and "할 일" not in t:
                p.append("이전 답(점검 대상 3개 항목)을 재사용함")
            if not re.search(r"할 일|마감|상태|목록", t):
                p.append("할 일 목록 조회 결과로 보이지 않음")
            return p

        step1 = ask("IFRS17 점검 회의 몇 시야?", check1, "step01-meeting-time")
        step2 = ask("그 회의 몇 시에 끝나?", check2, "step02-follow-up-end")
        step3 = ask("준법감시팀 메일 언제까지 회신해야 해?", check3, "step03-topic-switch-mail")
        step4 = ask("거기서 점검하는 대상이 뭐야?", check4, "step04-follow-up-target")
        step5 = ask("마감이 언제였지?", check5, "step05-follow-up-deadline")
        step6 = ask("오늘 해야 할 일 목록 보여줘", check6, "step06-topic-switch-tasks")

        async def step7(step, caps):
            prev = saved.get("step06-topic-switch-tasks") or state.get("scratch_step6", "")
            m = re.search(r"(?m)^\s*1[\.\)]\s*(.+)$", prev)
            if not m:
                return "건너뜀: 6번 답변이 번호 목록이 아니어서 '1번' 후속 질문을 수행하지 않음(사유 기록)"
            first_item = re.sub(r"[*_`]", "", m.group(1)).strip()
            reply = await chat("1번 자세히 알려줘")
            caps.append(await shot("step07-follow-up-first-item"))
            if "error" in reply["cls"]:
                raise StepFailure("어시스턴트 오류: " + reply["text"][:200])
            key = first_item[:8]
            if key not in reply["text"].replace("*", ""):
                raise StepFailure(f"1번 항목('{first_item[:30]}')을 설명하지 않음 | 답변: {reply['text'][:400]}")
            return f"1번 항목 '{first_item[:30]}'을 설명: " + reply["text"][:160].replace("\n", " ")

        steps = [
            (1, "STEP01 회의 시각", step1),
            (2, "STEP02 '그 회의' 후속 질문", step2),
            (3, "STEP03 주제 전환(메일)", step3),
            (4, "STEP04 '거기서' 후속 질문", step4),
            (5, "STEP05 '마감이 언제였지?'", step5),
            (6, "STEP06 주제 전환(할 일 목록)", step6),
            (7, "STEP07 '1번' 후속 질문", step7),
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
    print(f"중단: 브라우저를 열어 둠(포트 {PORT}). 원인 해결 후 'run_scenario.py S6 <단계>'로 재개", flush=True)
    raise SystemExit(1)
except (OSError, urllib.error.URLError, websockets.exceptions.WebSocketException) as exc:
    state["results"].append({"step": "(실행 중)", "verdict": "보류", "detail": f"시스템 밖 오류로 중단: {type(exc).__name__}: {exc}", "captures": []})
    write_result("보류(중단)", "실행 중")
    print(f"[보류] 시스템 밖 오류로 중단: {type(exc).__name__}: {exc}", flush=True)
    raise SystemExit(1)
