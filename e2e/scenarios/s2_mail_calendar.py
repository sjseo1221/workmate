"""시나리오 2 실행기: 메일·일정 제안과 어시스턴트 질의를 Chrome 화면으로 수행하고 단계마다 캡처한다.

사용: workmate-agent/.venv/Scripts/python.exe e2e/run_scenario.py S2 [시작단계]
- 실패(FAIL)와 시스템 밖 원인(보류)은 그 단계에서 즉시 중단하고 result.md에 기록한다.
- 중단해도 브라우저는 닫지 않는다. 시작 단계를 주면 같은 브라우저에 다시 붙어 그 단계부터 이어간다(SKILL.md 3번 8항).
- 실행일 기준(B안, 2026-11-19 사용자 결정): 6번 "내일 무슨 일정 있어?"의 기대값은 E2(손해사정 연동 장애 회고, 오후 2시)다.
  시나리오 문서는 E1을 기대하지만 일정은 11/18 실행 기준으로 만들어져 있어, 문서는 고치지 않고 기대값만 바꿨다.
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
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import websockets

ROOT = Path(__file__).resolve().parents[2]
CHROME = os.environ.get("WORKMATE_E2E_CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
OUT = ROOT / "test-captures" / "scenario2"
STATE = OUT / "state.json"
API = os.environ.get("WORKMATE_E2E_API", "http://127.0.0.1:8100")
UI = os.environ.get("WORKMATE_E2E_UI", "http://localhost:3000")
PORT = 9226
PROFILE = Path(tempfile.gettempdir()) / "workmate-e2e-s2-profile"
START = int(sys.argv[1]) if len(sys.argv) > 1 else 1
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
        "# 시나리오 2 수행 결과",
        "",
        f"- 실행 시작: {state['started_at']} (KST)" + (f", 마지막 실행: {datetime.now():%Y-%m-%d %H:%M}" if START > 1 else ""),
        "- 계정: 서선정(담당자 모드), 화면: Chrome(빈 프로필) 원격 제어",
        "- 실행일 기준: 2026-11-19(B안) — 6번 기대값을 E2(내일=11/20)로 바꿈. 시나리오 문서는 수정하지 않음",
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

        SYNC_NOTE_GMAIL = r"/메일 \d+건 분석|동기화 실패|HTTP \d+/"
        SYNC_NOTE_CAL = r"/일정 \d+건 확인|동기화 실패|HTTP \d+/"

        # ---------------- 단계 정의 ----------------
        async def step1(step, caps):
            await click_nav("제안함")
            await wait_js("document.body.innerText.includes('Google 계정 연결')", 15, "제안함 화면")
            await asyncio.sleep(2)
            caps.append(await shot("step01-proposals-screen"))
            missing = []
            for label in ("Gmail 동기화 실행", "Calendar 동기화 실행"):
                if not await js("[...document.querySelectorAll('button')].some(b=>b.textContent.trim()===%s || b.textContent.trim()==='동기화 중...')" % json.dumps(label, ensure_ascii=False)):
                    missing.append(label)
            if not await js("!!document.querySelector('.assistant-fab')"):
                missing.append("어시스턴트 버튼")
            if missing:
                raise StepFailure("화면 요소 없음: " + ", ".join(missing) + " (화면 변경 또는 선택 기준 불일치 가능성)")
            if not await js("document.body.innerText.includes('내 Google 계정이 연결돼 있습니다')"):
                raise StepFailure("Google 계정 연결 상태로 표시되지 않음")
            pre = await cards()
            if pre:
                note(f"STEP01: 수동 동기화 전에 이미 카드 {len(pre)}건이 있음(화면을 열면 자동 동기화가 바로 한 번 돌기 때문): " + ", ".join(f"[{c['type']}] {c['title']}" for c in pre))
            return "Google 계정 연결됨 표시, 동기화 버튼·어시스턴트 버튼 확인"

        async def step2(step, caps):
            sync_note = await run_sync("Gmail 동기화 실행", "Gmail 동기화 실행", SYNC_NOTE_GMAIL, 300)
            caps.append(await shot("step02-gmail-sync"))
            k = classify(await cards())
            problems = []
            if not k["M1"]:
                problems.append("M1(준법감시팀) 카드 없음")
            if not k["M2"]:
                problems.append("M2(PG사 인증서) 카드 없음")
            if k["M3"]:
                problems.append("M3(뉴스레터) 카드가 생김")
            for key in ("M1", "M2"):
                if any(not re.search(r"수신: .*\d", c["date"]) for c in k[key]):
                    problems.append(f"{key} 카드에 수신 날짜 없음")
            if problems:
                raise StepFailure("; ".join(problems) + f" | 동기화 결과: {sync_note}")
            others = [c for c in await cards() if c["type"] == "MAIL" and c not in k["M1"] + k["M2"]]
            if others:
                note("STEP02: 시나리오 메일이 아닌 다른 메일에서도 카드가 생김: " + ", ".join(c["title"] for c in others))
            return f"M1 카드 {len(k['M1'])}건({k['M1'][0]['title']}), M2 카드 {len(k['M2'])}건({k['M2'][0]['title']}), M3 카드 없음, 수신 날짜 표시 / {sync_note}"

        async def step3(step, caps):
            sync_note = await run_sync("Calendar 동기화 실행", "Calendar 동기화 실행", SYNC_NOTE_CAL, 120)
            caps.append(await shot("step03-calendar-sync"))
            k = classify(await cards())
            problems = []
            if not k["E1"]:
                problems.append("E1(배포 리허설) 카드 없음")
            if not k["E2"]:
                problems.append("E2(손해사정 회고) 카드 없음")
            if k["E3"]:
                problems.append("E3(한 달 이후 일정) 카드가 생김")
            for key in ("E1", "E2"):
                if any(not re.search(r"일정: .*\d", c["date"]) for c in k[key]):
                    problems.append(f"{key} 카드에 일정 시각 없음")
            if problems:
                raise StepFailure("; ".join(problems) + f" | 동기화 결과: {sync_note}")
            return f"E1·E2 카드 생성({k['E1'][0]['date']} / {k['E2'][0]['date']}), E3 없음 / {sync_note}"

        async def ask_step(question, check, fail_text, cap):
            async def run(step, caps):
                reply = await chat(question)
                caps.append(await shot(cap))
                if "error" in reply["cls"]:
                    raise StepFailure("어시스턴트 오류: " + reply["text"][:200])
                ok, extra = check(reply)
                if not ok:
                    raise StepFailure(f"{fail_text} — 질문: {question} | 답변: {reply['text'][:300]}")
                return extra + ": " + reply["text"][:160].replace("\n", " ")
            return run

        step4 = await ask_step(
            "준법감시팀 메일 내용 요약해줘",
            lambda r: (bool(re.search(r"11월\s*20일|20일", r["text"])) and all(k in r["text"] for k in ("주민등록번호", "계좌번호", "연락처")), "회신 기한 11/20과 점검 대상 3개 항목"),
            "회신 기한(11월 20일) 또는 점검 대상 3개 항목이 답변에 없음", "step04-assistant-compliance-mail")
        step5 = await ask_step(
            "PG사 인증서 메일에서 신규 인증서 발급 예정일이 언제야?",
            lambda r: (bool(re.search(r"11월\s*25일|25일", r["text"])), "발급 예정일 11월 25일"),
            "발급 예정일(11월 25일)이 답변에 없음", "step05-assistant-pg-mail")
        step6 = await ask_step(
            "내일 무슨 일정 있어?",
            lambda r: ("손해사정" in r["text"] and bool(re.search(r"오후\s*2시|오후 두 시|14시|14:00", r["text"])), "B안 기대값: 내일(11/20) 손해사정 연동 장애 회고 오후 2시"),
            "내일(11/20) 일정 E2(손해사정 연동 장애 회고, 오후 2시)로 답하지 않음", "step06-assistant-tomorrow")

        async def step7(step, caps):
            question = "손해사정 연동 장애 회고 일정 제안은 무시해"
            reply = await chat(question)
            caps.append(await shot("step07a-ignore-confirm"))
            if not reply["confirm"]:
                raise StepFailure("확인 배너 없이 처리됨(무시는 확인을 거쳐야 함) | 답변: " + reply["text"][:200])
            before = await js("document.querySelectorAll('.chat-message.assistant').length")
            await click_exact("확인", "(() => { const c=[...document.querySelectorAll('.assistant-confirm')]; return c[c.length-1]; })()")
            reply2 = await wait_reply(before)
            caps.append(await shot("step07b-ignore-done"))
            if "error" in reply2["cls"]:
                raise StepFailure("확인 후 어시스턴트 오류: " + reply2["text"][:200])
            ignored = db("select count(*) from ignored_proposals where source_type='calendar'")
            await close_drawer()
            await click_nav("제안함")
            await asyncio.sleep(1.5)
            caps.append(await shot("step07c-proposals-after-ignore"))
            k = classify(await cards())
            if not ignored or int(ignored) < 1:
                raise StepFailure("서버에 무시 기록이 없음(ignored_proposals calendar 0건) | 답변: " + reply2["text"][:150])
            if k["E2"]:
                raise StepFailure(f"서버에는 무시가 기록됐으나(ignored_proposals {ignored}건) 화면 제안함에 E2 카드가 그대로 남아 있음 | 답변: " + reply2["text"][:150])
            return f"확인 배너 → 확인 → '{reply2['text'][:60]}', 서버 무시 기록 {ignored}건, 제안함에서 E2 카드 사라짐"

        step8 = None

        async def step8_fn(step, caps):
            reply = await chat("준법감시팀 메일 언제까지 회신해야 해?")
            caps.append(await shot("step08-assistant-deadline"))
            if "error" in reply["cls"]:
                raise StepFailure("어시스턴트 오류: " + reply["text"][:200])
            if reply["confirm"]:
                raise StepFailure("정보 질문에 확인 배너가 뜸 | 답변: " + reply["text"][:200])
            if not re.search(r"11월\s*20일|20일|금요일", reply["text"]):
                raise StepFailure("회신 기한(11/20, 금요일)이 답변에 없음 | 답변: " + reply["text"][:200])
            return "확인 배너 없이 답함: " + reply["text"][:150].replace("\n", " ")

        step8 = step8_fn

        async def step9(step, caps):
            await close_drawer()
            await click_nav("제안함")
            await asyncio.sleep(1)
            k = classify(await cards())
            targets = k["M1"] + k["M2"]
            if not targets:
                raise StepFailure("승인할 M1·M2 카드가 화면에 없음")
            before_tasks = [t for t in api("/api/v1/tasks") if t["source_type"] == "email"]
            approved = []
            for c in targets:
                scope = "(() => [...document.querySelectorAll('.panel')].find(p => ((p.querySelector(':scope > div > span.muted')||{}).textContent||'') === %s))()" % json.dumps(c["pid"], ensure_ascii=False)
                await click_exact("승인", scope)
                await wait_js("(() => { const p=%s; return !p || /Task (생성|재사용)/.test(p.innerText) || /비슷한 Task/.test(p.innerText); })()" % scope, 30, f"'{c['title']}' 승인 결과")
                if await js("(() => { const p=%s; return !!p && /비슷한 Task/.test(p.innerText); })()" % scope):
                    raise StepFailure(f"'{c['title']}' 승인 시 유사 할 일 재확인이 뜸")
                approved.append(c["title"])
            await asyncio.sleep(1.5)
            caps.append(await shot("step09-approved-mail-cards"))
            after_tasks = [t for t in api("/api/v1/tasks") if t["source_type"] == "email"]
            new = [t["title"] for t in after_tasks if t["task_id"] not in {b["task_id"] for b in before_tasks}]
            if len(new) < len(approved):
                raise StepFailure(f"승인 {len(approved)}건 중 할 일 생성 {len(new)}건 | 생성: {new}")
            return f"메일 카드 {len(approved)}건 승인 → 할 일 생성(출처 메일): " + ", ".join(new)

        async def step10(step, caps):
            await close_drawer()
            await click_nav("제안함")
            g = await run_sync("Gmail 동기화 실행", "Gmail 동기화 실행", SYNC_NOTE_GMAIL, 300)
            c_ = await run_sync("Calendar 동기화 실행", "Calendar 동기화 실행", SYNC_NOTE_CAL, 120)
            caps.append(await shot("step10-resync"))
            k = classify(await cards())
            problems = []
            if k["M1"] or k["M2"]:
                problems.append("승인한 메일(M1·M2) 카드가 다시 나타남")
            if k["E2"]:
                problems.append("무시한 E2 카드가 다시 나타남")
            if not k["E1"]:
                problems.append("대기 중이어야 할 E1 카드가 없음")
            if problems:
                raise StepFailure("; ".join(problems) + f" | Gmail: {g} / Calendar: {c_}")
            return f"M1·M2·E2 재제안 없음, E1 대기 유지 / Gmail: {g} / Calendar: {c_}"

        steps = [
            (1, "STEP01 제안함·연결 상태", step1),
            (2, "STEP02 Gmail 동기화", step2),
            (3, "STEP03 Calendar 동기화", step3),
            (4, "STEP04 메일 요약 질문", step4),
            (5, "STEP05 PG사 메일 질문", step5),
            (6, "STEP06 내일 일정 질문(B안)", step6),
            (7, "STEP07 일정 제안 무시", step7),
            (8, "STEP08 회신 기한 질문", step8),
            (9, "STEP09 메일 카드 승인", step9),
            (10, "STEP10 재동기화", step10),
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
    print(f"중단: 브라우저를 열어 둠(포트 {PORT}). 원인 해결 후 'run_scenario.py S2 <단계>'로 재개", flush=True)
    raise SystemExit(1)
except (OSError, urllib.error.URLError, websockets.exceptions.WebSocketException) as exc:
    state["results"].append({"step": "(실행 중)", "verdict": "보류", "detail": f"시스템 밖 오류로 중단: {type(exc).__name__}: {exc}", "captures": []})
    write_result("보류(중단)", "실행 중")
    print(f"[보류] 시스템 밖 오류로 중단: {type(exc).__name__}: {exc}", flush=True)
    raise SystemExit(1)
