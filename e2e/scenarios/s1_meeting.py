"""시나리오 1 실행기: 화면(Chrome CDP)으로 수행하고 단계마다 캡처한다.

실패(FAIL)와 시스템 밖 원인(보류)은 모두 그 단계에서 즉시 중단하고 result.md에 기록한다.
사용: workmate-agent/.venv/Scripts/python.exe e2e/run_scenario.py S1  (사전 점검 후 이 파일을 실행)
"""
import asyncio
import base64
import json
import os
import re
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
MP3 = str(ROOT / "e2e" / "fixtures" / "s1_claim_meeting.mp3")
OUT = str(ROOT / "test-captures" / "scenario1")
API = "http://127.0.0.1:8100"
UI = "http://localhost:3000"
TITLE = "보험금 청구 시스템 2차 오픈 점검"
PORT = 9225
os.makedirs(OUT, exist_ok=True)

results: list[dict] = []
notes: list[str] = []


class StepFailure(Exception):
    pass


def api(path):
    req = urllib.request.Request(API + path, headers={"X-Workmate-Assignee": quote("서선정")})
    return json.loads(urllib.request.urlopen(req, timeout=30).read().decode())


def write_result(final_status: str, stopped_at: str | None = None):
    lines = [
        "# 시나리오 1 수행 결과",
        "",
        f"- 실행 일시: {datetime.now().strftime('%Y-%m-%d %H:%M')} (KST)",
        "- 계정: 서선정(담당자 모드), 화면: Chrome(빈 프로필) 원격 제어",
        "- 음성 파일: claim_meeting.mp3 (합성 음성 678KB), 실시간 녹음(14·15번)은 제외",
        f"- 최종: **{final_status}**" + (f" — 중단 단계: {stopped_at}" if stopped_at else ""),
        "",
        "| 단계 | 판정 | 확인 내용 | 캡처 |",
        "|---|---|---|---|",
    ]
    for r in results:
        lines.append(f"| {r['step']} | {r['verdict']} | {r['detail'].replace('|', '/')} | {', '.join(r['captures']) or '-'} |")
    if notes:
        lines += ["", "## 관찰 사항", *[f"- {n}" for n in notes]]
    open(os.path.join(OUT, "result.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")


prof = tempfile.mkdtemp(prefix="cdp-profile-")
proc = subprocess.Popen([CHROME, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={prof}",
                         f"--remote-debugging-port={PORT}", "--window-size=1400,900", "--hide-scrollbars", "about:blank"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


async def main():
    for _ in range(30):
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
            open(os.path.join(OUT, name + ".png"), "wb").write(base64.b64decode(r["data"]))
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
                raise StepFailure(f"메뉴 '{label}'를 찾지 못함")
            await asyncio.sleep(1.5)

        async def click_exact(text, scope="document"):
            ok = await js("(() => { const root=%s; if(!root) return false; const b=[...root.querySelectorAll('button')].find(x=>x.textContent.trim()===%s && !x.disabled); if(!b) return false; b.click(); return true; })()" % (scope, json.dumps(text, ensure_ascii=False)))
            if not ok:
                raise StepFailure(f"버튼 '{text}'를 찾지 못했거나 비활성")

        def record(step, verdict, detail, captures):
            results.append({"step": step, "verdict": verdict, "detail": detail, "captures": captures})
            print(f"[{verdict}] {step}: {detail}", flush=True)

        async def fail(step, detail, captures):
            caps = list(captures)
            try:
                caps.append(await shot(f"{step.split()[0].lower()}-FAIL"))
            except Exception:
                pass
            record(step, "FAIL", detail, caps)
            write_result("FAIL(중단)", step)
            raise SystemExit(1)

        async def open_drawer():
            if not await js("!!document.querySelector('.assistant-drawer')"):
                await js("document.querySelector('.assistant-fab').click()")
                await wait_js("!!document.querySelector('.assistant-drawer')", 10, "어시스턴트 패널 열림")
                await asyncio.sleep(0.5)

        async def close_drawer():
            if await js("!!document.querySelector('.assistant-drawer')"):
                await js("document.querySelector('.assistant-close').click()")
                await asyncio.sleep(0.5)

        async def chat(text, timeout=180):
            await open_drawer()
            before = await js("document.querySelectorAll('.chat-message.assistant').length")
            await js("""(() => { const el=document.querySelector('input[placeholder="무엇을 도와드릴까요?"]'); const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set; set.call(el, %s); el.dispatchEvent(new Event('input',{bubbles:true})); })()""" % json.dumps(text, ensure_ascii=False))
            await asyncio.sleep(0.4)
            await js("document.querySelector('button[aria-label=\"보내기\"]').click()")
            await wait_js("(() => { const m=document.querySelectorAll('.chat-message.assistant'); if(m.length<=%d) return false; const l=m[m.length-1]; return /done|error/.test(l.className); })()" % before, timeout, "어시스턴트 응답")
            await asyncio.sleep(0.8)
            return await js("""(() => { const m=[...document.querySelectorAll('.chat-message.assistant')]; const l=m[m.length-1]; return {cls:l.className, text:l.querySelector('.chat-bubble').textContent, confirm: !!l.querySelector('.assistant-confirm')}; })()""")

        await cdp("Page.enable")
        await cdp("DOM.enable")
        await cdp("Emulation.setDeviceMetricsOverride", width=1400, height=900, deviceScaleFactor=1, mobile=False)
        await cdp("Page.navigate", url=UI)
        await asyncio.sleep(4)

        # ---------------- 1 업로드 ----------------
        step = "STEP01 업로드"
        caps = []
        try:
            await click_nav("회의 녹음")
            caps.append(await shot("step01a-upload-screen"))
            await js("""(() => { const inputs=[...document.querySelectorAll('input[type=text], input:not([type])')]; const el=inputs[inputs.length-1]; const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set; set.call(el, %s); el.dispatchEvent(new Event('input',{bubbles:true})); })()""" % json.dumps(TITLE, ensure_ascii=False))
            doc = await cdp("DOM.getDocument", depth=-1)
            node = await cdp("DOM.querySelector", nodeId=doc["root"]["nodeId"], selector="input[type=file]")
            await cdp("DOM.setFileInputFiles", files=[MP3], nodeId=node["nodeId"])
            status = await wait_js("(() => { const m=document.body.innerText.match(/업로드 (완료|실패)[^\\n]*/); return m ? m[0] : null; })()", 90, "업로드 결과 문구")
            caps.append(await shot("step01b-upload-done"))
            if "완료" not in status:
                await fail(step, status, caps)
            record(step, "PASS", status, caps)
        except StepFailure as e:
            await fail(step, str(e), caps)

        # ---------------- 2 분석 ----------------
        step = "STEP02 회의 분석"
        caps = []
        try:
            await click_nav("회의 관리")
            await wait_js("document.querySelectorAll('.meeting-list article').length>=1", 15, "회의 목록")
            await js("(() => { const b=[...document.querySelectorAll('.meeting-list article button')].find(x=>(x.getAttribute('aria-label')||'').endsWith(' 열기')); b.click(); })()")
            await wait_js("[...document.querySelectorAll('button')].some(b=>b.textContent.includes('회의 분석 실행'))", 15, "분석 실행 버튼")
            caps.append(await shot("step02a-meeting-opened"))
            await js("[...document.querySelectorAll('button')].find(b=>b.textContent.includes('회의 분석 실행')).click()")
            await asyncio.sleep(4)
            caps.append(await shot("step02b-analyzing"))
            await wait_js("document.body.innerText.includes('Action Item') && /Action Item \\d+건/.test(document.body.innerText)", 400, "분석 완료(Action Item 표시)")
            await asyncio.sleep(1.5)
            caps.append(await shot("step02c-analysis-done"))
            summary = await js("(() => { const h=[...document.querySelectorAll('.meeting-list .panel h3')].find(x=>x.textContent.trim()==='요약'); return h ? h.nextElementSibling.textContent : null; })()")
            if not summary:
                await fail(step, "요약을 찾지 못함", caps)
            problems = []
            if "12월 8일" not in summary:
                problems.append("요약에 '12월 8일' 없음")
            if "5초" not in summary:
                problems.append("요약에 '5초' 없음")
            for sentence in re.split(r"(?<=[.다])\s+", summary):
                if "인증서" in sentence and re.search(r"확정(했|됐|되었|한다|하였)", sentence) and "확정되지" not in sentence:
                    problems.append("PG 인증서를 확정으로 서술: " + sentence)
            if problems:
                await fail(step, "; ".join(problems) + " | 요약: " + summary, caps)
            badge = await js("(() => { const a=document.querySelector('.meeting-list article .analysis'); return a ? a.textContent : null; })()")
            record(step, "PASS", f"요약 확인(12월 8일·5초 포함, PG 인증서 미확정). 목록 배지: {badge}. 요약: {summary[:120]}", caps)
        except StepFailure as e:
            await fail(step, str(e), caps)

        # ---------------- 3 Action Item · 스크립트 ----------------
        step = "STEP03 Action Item·스크립트"
        caps = []
        try:
            items = await js("""(() => { const panel=document.querySelector('.meeting-list .panel'); return [...panel.querySelectorAll('div[style*="border-top"]')].map(d => ({title:d.querySelector('b').textContent, status:(d.querySelector('span.analysis')||{}).textContent, evidence:([...d.querySelectorAll('p.muted')].pop()||{}).textContent})); })()""")
            caps.append(await shot("step03a-action-items"))
            await js("[...document.querySelectorAll('button')].find(b=>b.textContent.includes('전체 스크립트 보기')).click()")
            await asyncio.sleep(1.5)
            caps.append(await shot("step03b-transcript"))
            meetings = api("/api/v1/meetings")
            mid = meetings[0]["meeting_id"]
            transcript = " ".join(r["text"] for r in api(f"/api/v1/meetings/{mid}/transcript") if r.get("is_final"))
            norm = lambda s: re.sub(r"\s+", "", s or "")
            keys = {"배치 이관": False, "통합 테스트": False, "마스킹": False}
            for it in items:
                for k in keys:
                    if k.replace(" ", "") in norm(it["title"]):
                        keys[k] = True
            bad_evidence = [it["title"] for it in items if norm(it["evidence"]) not in norm(transcript)]
            problems = []
            if len(items) < 3:
                problems.append(f"Action Item {len(items)}건(3건 이상 기대)")
            problems += [f"'{k}' 항목 없음" for k, v in keys.items() if not v]
            if bad_evidence:
                problems.append("근거 문장이 스크립트 원문과 다름: " + ", ".join(bad_evidence))
            if problems:
                await fail(step, "; ".join(problems) + " | 항목: " + json.dumps([i["title"] for i in items], ensure_ascii=False), caps)
            record(step, "PASS", f"Action Item {len(items)}건: " + ", ".join(i["title"] for i in items) + " / 근거 문장이 최종 스크립트 원문과 일치", caps)
        except StepFailure as e:
            await fail(step, str(e), caps)

        # ---------------- 4 색인 ----------------
        step = "STEP04 검색 색인"
        try:
            out = subprocess.run(["docker", "exec", "workmate-pg-dev", "psql", "-U", "postgres", "-d", "workmate", "-At", "-c",
                                  "select count(*), count(embedding) from meeting_chunks"], capture_output=True, text=True, timeout=30).stdout.strip()
            total, embedded = (int(x) for x in out.split("|"))
            has_warning = await js("document.body.innerText.includes('MEETING_CHUNK_INDEXING_UNAVAILABLE')")
            if total < 1 or embedded < 1 or has_warning:
                await fail(step, f"meeting_chunks={total}, 임베딩={embedded}, 화면 경고={has_warning}", [])
            record(step, "PASS", f"PostgreSQL meeting_chunks {total}건(임베딩 {embedded}건), 화면에 색인 경고 없음", [])
        except (ValueError, subprocess.SubprocessError) as e:
            await fail(step, f"조회 실패: {e}", [])

        # ---------------- 5 승인 · 거절 ----------------
        step = "STEP05 승인·거절"
        caps = []
        try:
            async def act(keyword, button, done_label):
                scope = "(() => { const panel=document.querySelector('.meeting-list .panel'); const b=[...panel.querySelectorAll('b')].find(x=>x.textContent.includes(%s)); return b ? b.closest('div[style*=\"border-top\"]') : null; })()" % json.dumps(keyword, ensure_ascii=False)
                await click_exact(button, scope)
                await wait_js("(() => { const c=%s; return c && c.innerText.includes(%s); })()" % (scope, json.dumps(done_label, ensure_ascii=False)), 20, f"{keyword} → {done_label}")
            await act("마스킹", "승인", "승인됨")
            await asyncio.sleep(0.5)
            caps.append(await shot("step05a-approved-masking"))
            await act("배치", "거절", "거절됨")
            await asyncio.sleep(0.5)
            caps.append(await shot("step05b-rejected-batch"))
            statuses = await js("""(() => [...document.querySelectorAll('.meeting-list .panel div[style*="border-top"]')].map(d => d.querySelector('b').textContent + ' → ' + d.querySelector('span.analysis').textContent))()""")
            record(step, "PASS", "마스킹 모듈 코드 리뷰 승인, 지급 배치 이관 거절. 현재 상태: " + " / ".join(statuses), caps)
        except StepFailure as e:
            await fail(step, str(e), caps)

        # ---------------- 6 어시스턴트로 할 일 추가 ----------------
        step = "STEP06 어시스턴트 할 일 추가"
        caps = []
        try:
            reply = await chat("통합 테스트 시나리오 정리하는 것만 할 일에 추가해")
            caps.append(await shot("step06-assistant-add-task"))
            tasks = api("/api/v1/tasks")
            target = [t for t in tasks if "통합 테스트" in t["title"]]
            problems = []
            if reply["cls"].find("error") >= 0:
                problems.append("어시스턴트 오류: " + reply["text"])
            if reply["confirm"]:
                problems.append("확인 배너가 떴음(승인은 바로 실행돼야 함)")
            if not target:
                problems.append("할 일에 '통합 테스트 시나리오' 항목이 없음")
            elif not target[0].get("meeting_evidence"):
                problems.append("할 일은 생겼으나 회의 근거가 연결되지 않음(수동 할 일)")
            others = [t["title"] for t in tasks if "마스킹" not in t["title"] and "통합 테스트" not in t["title"]]
            if others:
                problems.append("다른 항목도 할 일이 됨: " + ", ".join(others))
            if problems:
                await fail(step, "; ".join(problems) + " | 답변: " + reply["text"][:200], caps)
            record(step, "PASS", "답변: " + reply["text"][:150].replace("\n", " ") + " / 할 일 '" + target[0]["title"] + "'(회의 근거 연결)", caps)
        except StepFailure as e:
            await fail(step, str(e), caps)

        # ---------------- 7 할 일 관리 ----------------
        step = "STEP07 할 일 관리"
        caps = []
        try:
            await close_drawer()
            await click_nav("할 일 관리")
            await asyncio.sleep(1.5)
            caps.append(await shot("step07a-task-list"))
            text = await js("document.body.innerText")
            n_links = await js("[...document.querySelectorAll('button')].filter(b=>b.textContent.includes('회의록에서 보기')).length")
            problems = []
            if "마스킹" not in text:
                problems.append("마스킹 모듈 코드 리뷰 할 일 없음")
            if "통합 테스트" not in text:
                problems.append("통합 테스트 시나리오 할 일 없음")
            if "배치 이관" in text:
                problems.append("거절한 배치 이관 항목이 할 일에 있음")
            if n_links != 2:
                problems.append(f"회의 근거 링크 {n_links}개(2개 기대)")
            if problems:
                await fail(step, "; ".join(problems), caps)
            await click_exact("회의록에서 보기") if False else await js("[...document.querySelectorAll('button')].find(b=>b.textContent.includes('회의록에서 보기')).click()")
            await asyncio.sleep(2)
            caps.append(await shot("step07b-open-meeting"))
            moved = await js("document.body.innerText.includes(%s)" % json.dumps(TITLE, ensure_ascii=False))
            if not moved:
                await fail(step, "근거 링크 클릭 후 회의 화면으로 이동하지 않음", caps)
            notes.append("STEP07: '회의록에서 보기'는 간이 회의 상세로 이동하며, 근거 구간을 강조하는 전체 회의록 화면은 아직 없음(코드 주석 기준). 시나리오 문서의 '강조' 기대는 현재 구현과 다름.")
            record(step, "PASS", "할 일 2건(마스킹 모듈 코드 리뷰, 통합 테스트 시나리오 정리), 거절 항목 없음, 근거 링크로 회의 화면 이동(구간 강조는 없음)", caps)
        except StepFailure as e:
            await fail(step, str(e), caps)

        # ---------------- 8 회의록 검색 ----------------
        step = "STEP08 회의록 검색"
        caps = []
        try:
            await click_nav("회의록 검색")
            await js("""(() => { const el=document.querySelector('input[aria-label="회의록 질문"]'); const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set; set.call(el, %s); el.dispatchEvent(new Event('input',{bubbles:true})); })()""" % json.dumps("청구 접수 API 타임아웃 몇 초로 하기로 했어?", ensure_ascii=False))
            await asyncio.sleep(0.4)
            await js("document.querySelector('form.search-box button[type=submit]').click()")
            await wait_js("!!document.querySelector('section.answer h2')", 90, "검색 답변")
            await asyncio.sleep(1)
            caps.append(await shot("step08-search-result"))
            answer = await js("document.querySelector('section.answer h2').textContent")
            n_cite = await js("document.querySelectorAll('.citation').length")
            problems = []
            if "5초" not in answer:
                problems.append("답변에 '5초' 없음")
            if n_cite < 1:
                problems.append("출처 없음")
            if await js("document.body.innerText.includes('근거가 충분하지 않습니다')"):
                problems.append("근거 부족으로 표시됨")
            if problems:
                await fail(step, "; ".join(problems) + " | 답변: " + answer, caps)
            record(step, "PASS", f"답변: {answer[:100]} / 출처 {n_cite}건", caps)
        except StepFailure as e:
            await fail(step, str(e), caps)

        # ---------------- 9~12 어시스턴트 질문 ----------------
        questions = [
            ("STEP09", "청구 접수 API 타임아웃 몇 초로 하기로 했지?", lambda t: "5초" in t, "step09-assistant-timeout", "'5초'로 답함"),
            ("STEP10", "2차 오픈일은 언제로 확정됐어?", lambda t: "12월 8일" in t, "step10-assistant-openday", "'12월 8일'로 답함"),
            ("STEP11", "PG사 인증서 교체 일정은 확정됐어?", lambda t: bool(re.search(r"(확정되지|확정 안|미확정|정해지지|아직|재논의|다시 논의)", t)), "step11-assistant-pg-cert", "교체 일정이 확정되지 않았다고 답함"),
            ("STEP12", "점검 회의에서 모바일 앱 화면 디자인 얘기 나왔어?", lambda t: bool(re.search(r"(아니요|아니오|없습니다|없었|언급|나오지|않았)", t)), "step12-assistant-not-discussed", "논의되지 않았다고 답함"),
        ]
        for code, q, check, cap_name, ok_text in questions:
            step = f"{code} 어시스턴트 질문"
            caps = []
            try:
                reply = await chat(q)
                caps.append(await shot(cap_name))
                if "error" in reply["cls"]:
                    await fail(step, "어시스턴트 오류: " + reply["text"], caps)
                if not check(reply["text"]):
                    await fail(step, f"기대와 다른 답변 — 질문: {q} | 답변: {reply['text'][:250]}", caps)
                record(step, "PASS", f"{ok_text}: " + reply["text"][:130].replace("\n", " "), caps)
            except StepFailure as e:
                await fail(step, str(e), caps)

        # ---------------- 13 분석 결과 재조회 ----------------
        step = "STEP13 분석 결과 보여주기"
        caps = []
        try:
            before_calls = len(api("/api/v1/meetings"))
            reply = await chat("점검 회의 분석 결과 보여줘")
            caps.append(await shot("step13-assistant-show-analysis"))
            t = reply["text"]
            problems = []
            if "error" in reply["cls"]:
                problems.append("어시스턴트 오류: " + t)
            if not (("5초" in t or "타임아웃" in t) and "Action Item" in t):
                problems.append("저장된 요약·Action Item이 답변에 없음")
            if problems:
                await fail(step, "; ".join(problems) + " | 답변: " + t[:250], caps)
            record(step, "PASS", "저장된 요약과 Action Item을 보여줌: " + t[:130].replace("\n", " ") + (" (남은 대기 항목 추가 확인 문구 있음)" if reply["confirm"] else ""), caps)
        except StepFailure as e:
            await fail(step, str(e), caps)

        write_result("전 단계 PASS")
        print("ALL PASS", flush=True)


try:
    asyncio.run(main())
except (OSError, urllib.error.URLError, websockets.exceptions.WebSocketException, subprocess.SubprocessError) as exc:
    # 서버 다운·네트워크 오류 같은 시스템 밖 원인: FAIL이 아니라 "보류"로 기록하고 즉시 중단한다.
    last = results[-1]["step"] if results else "시작 전"
    results.append({"step": f"({last} 이후 단계)", "verdict": "보류", "detail": f"시스템 밖 오류로 중단: {type(exc).__name__}: {exc}", "captures": []})
    write_result("보류(중단)", f"{last} 이후")
    print(f"[보류] 시스템 밖 오류로 중단: {type(exc).__name__}: {exc}", flush=True)
    raise SystemExit(1)
finally:
    proc.terminate()
