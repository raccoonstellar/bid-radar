#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
투찰 이력 수집 — 조달청 낙찰정보서비스(ScsbidInfoService) → docs/data/bidhist.json
대시보드: docs/history.html (업체별 투찰 이력·경쟁사 패턴·투찰가 시뮬레이터)

opening.py(낙찰 현황)는 "누가 낙찰받았나"만 쌓는다. 이 스크립트는 공고마다 **전체 투찰자**
(업체·사업자번호·투찰금액·순위·부적격 사유)를 쌓아, 사업자번호 하나로 그 업체의 최근 3년 투찰 이력을 볼 수 있게 한다.

 1) 목록: getOpengResultListInfo{Servc,Thng}PPSSrch — 공고명 키워드 × 주 단위(조회 범위 7일 제한), 개찰일 기준
 2) 상세: getOpengResultListInfoOpengCompt — 공고 1건당 1회, 전체 투찰자

한도: 오퍼레이션별 일 1,000회. 하루 사용량을 docs/data/bidhist_state.json 에 적고 DAY_CAP 에서 멈춘다.
      첫 소급(3년)은 목록 2일 + 상세 3~5일에 걸쳐 채워진다. 이후에는 하루 수십 회.
      같은 날 여러 번 돌려도 남은 한도 안에서 이어서 받는다.

사용: python3 bidhist.py            # 이어받기 (평소)
      python3 bidhist.py --probe    # 연결 확인 1건
      python3 bidhist.py --status   # 수집 현황만 출력
필요: G2B_KEY (data.go.kr 일반 인증키 Decoding) + 「조달청_나라장터 낙찰정보서비스」 활용신청
"""
import os, sys, json, re, time, threading, datetime as dt, urllib.parse, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

KEY   = os.environ.get("G2B_KEY", "")
BASE  = "https://apis.data.go.kr/1230000/as/ScsbidInfoService"
DATA  = "docs/data"
OUT   = f"{DATA}/bidhist.json"
STATE = f"{DATA}/bidhist_state.json"

YEARS_BACK = 3          # 수집 범위(개찰일 기준) — 다년도 과업 대비 3년
DAY_CAP    = 950        # 오퍼레이션별 일일 호출 상한 (한도 1,000 — 여유 50)
RECENT_DAYS = 14        # 최근 2주는 매번 다시 조회 (늦게 올라오는 개찰결과)
WORKERS    = 6          # 동시 호출 (초당 제한에 걸리면 call() 이 쉬었다 재시도)
# 한 번 실행 전체 최대 시간(초). 루틴의 명령 1회 제한(10분) 안에 끝나야 한다. run_daily.sh 안에서는 BIDHIST_BUDGET 로 짧게 돌리고,
# 루틴이 별도 명령으로 한 번 더 돌려(기본 8.5분) 그날 한도(오퍼레이션별 950회)를 채운다.
TIME_BUDGET   = float(os.environ.get("BIDHIST_BUDGET", 8.5 * 60))
LIST_BUDGET   = TIME_BUDGET * 0.4   # 목록 단계에 쓰는 최대 시간(초)
CHECKPOINT    = 150        # 이만큼 받을 때마다 파일에 저장 (중간에 끊겨도 받은 만큼 남는다)
LOCK = threading.Lock()

# 포지큐브 사업자번호 — 우리가 투찰한 건의 상세를 먼저 받는다
SELF_BIZNO = "6638700651"
# 우리 투찰 건으로 알려진 공고(상세 우선 수집용). 사업자번호로는 목록 조회가 안 되므로 이름으로 앞에 세운다
PRIORITY = re.compile(r"가스기술공사|AI캠퍼스|K-유학생|광주아이온|KSPO|교육용 범용")

LIST_OPS = [  # (업무구분, 오퍼레이션, 공고명 키워드)
    ("S", "getOpengResultListInfoServcPPSSrch", ["AI", "생성형", "인공지능", "챗봇", "상담", "LLM", "콜센터"]),
    ("T", "getOpengResultListInfoThngPPSSrch",  ["AI", "생성형", "챗봇"]),
]
DETAIL_OP = "getOpengResultListInfoOpengCompt"

# ── 공고명 필터: 포지큐브가 경쟁했을 만한 AI 솔루션·컨택센터 구축 건만 ─────────────
STRONG = re.compile(r"챗봇|콜봇|AICC|IPCC|생성형|LLM|RAG|OCR|음성인식|에이전트|Agent", re.I)
AIW    = re.compile(r"(?<![A-Za-z])AI(?![A-Za-z])|인공지능")
BUILD  = re.compile(r"구축|개발|시스템|플랫폼|솔루션|서비스|고도화|도입|연동|구독")
NOISE  = re.compile(r"급식|부식|수학여행|체험학습|교육과정|캠프|공모전|챌린지|포럼|메이커톤|홍보|행사|커리큘럼|영상콘텐츠|콘텐츠 제작|만족도|설문|여론조사|실태조사|"
                    r"GPU|워크스테이션|노트북|모니터|카메라|로봇|프린터|복합기|태블릿|기자재|스캐너|설치 ?공사|토목|건설사업관리|감리|방제|자율주행|드론|CCTV|교구|실습실|강사|연수|연구용역")
HARD   = re.compile(r"급식|수학여행|설치 ?공사|토목")
CC     = re.compile(r"상담|콜센터")
CC_OK  = re.compile(r"시스템|구축|솔루션|플랫폼|고도화|챗봇")
CC_NO  = re.compile(r"심리|위탁운영|인력")

def keep(name, kind="S"):
    if kind == "T":   # 물품은 교구·기자재 노이즈가 많다 — 강한 키워드만
        return bool(STRONG.search(name)) and not NOISE.search(name)
    if STRONG.search(name): return not HARD.search(name)
    if AIW.search(name):    return bool(BUILD.search(name)) and not NOISE.search(name)
    if CC.search(name):     return bool(CC_OK.search(name)) and not CC_NO.search(name)
    return False

# ── 상태·한도 ─────────────────────────────────────────────────────────────
def kst_today(): return (dt.datetime.utcnow() + dt.timedelta(hours=9)).date()
def kst_now():   return (dt.datetime.utcnow() + dt.timedelta(hours=9)).isoformat(timespec="seconds") + "+09:00"

def load(path, default):
    try:
        with open(path, encoding="utf-8") as f: return json.load(f)
    except Exception: return default

class Quota:
    """오퍼레이션별 일일 사용량. 날짜가 바뀌면 0부터."""
    def __init__(self, state, today):
        used = state.get("used") or {}
        self.used = used if used.get("date") == today else {"date": today}
        self.dead = set()        # 서버가 한도 초과(22)를 돌려준 오퍼레이션
    def left(self, op): return 0 if op in self.dead else max(0, DAY_CAP - int(self.used.get(op, 0)))
    def take(self, op): self.used[op] = int(self.used.get(op, 0)) + 1

def call(op, params, quota, tries=6):
    """→ (items, total, err). err: None | 'quota' | 문자열"""
    q = {"type": "json", "pageNo": "1", "numOfRows": "100", "ServiceKey": KEY, **params}
    url = f"{BASE}/{op}?" + urllib.parse.urlencode(q, safe="")
    err = ""
    for a in range(tries):
        if quota.left(op) <= 0: return [], 0, "quota"
        quota.take(op)
        try:
            with urllib.request.urlopen(url, timeout=40) as r: body = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace"); err = f"HTTP {e.code} {body[:120]}"
        except Exception as e:
            err = repr(e)[:160]; time.sleep(1.0 * (a + 1)); continue
        if "PER_SECOND" in body:                       # 초당 제한 — 쉬었다 재시도
            err = "per-second"; time.sleep(1.5 + 0.7 * a); continue
        if "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS" in body:
            quota.dead.add(op); return [], 0, "quota"
        if "SERVICE_KEY_IS_NOT_REGISTERED" in body or "NO_OPENAPI_SERVICE" in body or "HTTP 403" in err:
            return [], 0, (err or body[:160])
        try: j = json.loads(body)
        except Exception:
            err = body[:160]; time.sleep(1.0 * (a + 1)); continue
        if "response" not in j:
            h = (j.get("nkoneps.com.response.ResponseError") or {}).get("header") or {}
            if h.get("resultCode") == "22": quota.dead.add(op); return [], 0, "quota"
            return [], 0, f"{h.get('resultCode', '?')} {h.get('resultMsg', body[:120])}"
        bd = j["response"].get("body") or {}
        items = bd.get("items") or []
        if isinstance(items, dict): items = items.get("item", []) or []
        return items, int(bd.get("totalCount") or 0), None
    return [], 0, err or "retry exhausted"

def weeks(today):
    """개찰일 기준 주 단위 구간 [(bgn, end, 완료표시 가능 여부)] — 최신부터"""
    out, e = [], today
    lim = today.replace(year=today.year - YEARS_BACK)
    while e > lim:
        b = e - dt.timedelta(days=6)
        out.append((b.strftime("%Y%m%d") + "0000", e.strftime("%Y%m%d") + "2359", (today - e).days > RECENT_DAYS))
        e = b - dt.timedelta(days=1)
    return out

def money(v):
    try: return int(float(str(v).replace(",", "") or 0))
    except Exception: return 0

# ── 수집 ─────────────────────────────────────────────────────────────────
def collect_list(notices, state, quota, today, deadline, save):
    done = state.setdefault("weeks", {})
    jobs = [(k, op, kw, w) for k, op, kws in LIST_OPS for kw in kws for w in weeks(today)]
    jobs = [j for j in jobs if f"{j[0]}|{j[2]}|{j[3][0]}" not in done]
    stat = {"jobs": len(jobs), "ok": 0, "found": 0, "new": 0, "errs": []}

    def one(job):
        k, op, kw, w = job
        if time.time() > deadline or quota.left(op) <= 0: return
        page, got = 1, 0
        while True:
            items, total, err = call(op, {"inqryDiv": "2", "inqryBgnDt": w[0], "inqryEndDt": w[1], "bidNtceNm": kw, "pageNo": str(page)}, quota)
            if err:
                if err != "quota": stat["errs"].append(f"{k}|{kw}|{w[0]} {err}")
                return
            got += len(items)
            LOCK.acquire()
            for x in items:
                stat["found"] += 1
                nid = f"{x.get('bidNtceNo', '')}-{x.get('bidNtceOrd', '')}"
                name = x.get("bidNtceNm") or ""
                if not keep(name, k): continue
                w1 = (x.get("opengCorpInfo") or "").split("^")
                rec = {"id": nid, "no": x.get("bidNtceNo", ""), "ord": x.get("bidNtceOrd", ""), "k": k, "nm": name,
                       "dt": (x.get("opengDt") or "")[:10], "n": money(x.get("prtcptCnum")), "st": x.get("progrsDivCdNm") or "",
                       "dm": x.get("dminsttNm") or "", "nt": x.get("ntceInsttNm") or "",
                       "w": [w1[0], w1[1] if len(w1) > 1 else "", money(w1[3]) if len(w1) > 3 else 0] if w1[0] else None}
                cur = notices.get(nid)
                if cur is None: notices[nid] = rec; stat["new"] += 1
                else:
                    # 진행상태·참여 수가 바뀌었으면(재입찰→개찰완료 등) 상세를 다시 받는다
                    if (cur.get("st"), cur.get("n")) != (rec["st"], rec["n"]): cur.pop("b", None)
                    cur.update(rec)
            LOCK.release()
            if not items or got >= total or page >= 10: break
            page += 1
        with LOCK:
            if w[2]: done[f"{k}|{kw}|{w[0]}"] = 1
            stat["ok"] += 1
            if stat["ok"] % CHECKPOINT == 0: save()

    with ThreadPoolExecutor(WORKERS) as ex: list(ex.map(one, jobs))
    return stat

def collect_detail(notices, quota, deadline, save):
    todo = [x for x in notices.values() if "b" not in x and x.get("n", 0) > 0]
    # 우리 투찰 건 → 용역 → 최신 순
    todo.sort(key=lambda x: (0 if PRIORITY.search(x["nm"]) else 1, 0 if x["k"] == "S" else 1, tuple(-ord(c) for c in x.get("dt", ""))))
    stat = {"todo": len(todo), "ok": 0, "errs": []}

    def one(x):
        if time.time() > deadline or quota.left(DETAIL_OP) <= 0: return
        items, _, err = call(DETAIL_OP, {"bidNtceNo": x["no"]}, quota)
        if err:
            if err != "quota": stat["errs"].append(f"{x['id']} {err}")
            return
        items = [i for i in items if i.get("bidNtceOrd") == x["ord"]]
        last = max((i.get("rbidNo") or "000" for i in items), default="000")     # 재입찰이 있으면 마지막 회차만
        rows = [[i.get("opengRank") or "", i.get("prcbdrNm") or "", i.get("prcbdrBizno") or "", money(i.get("bidprcAmt")),
                 i.get("rmrk") or "", i.get("techEvlVal") or "", i.get("bidPrceEvlVal") or "", i.get("totalEvlAmtVal") or "", i.get("bidprcrt") or ""]
                for i in items if (i.get("rbidNo") or "000") == last]
        with LOCK:
            x["b"] = rows
            stat["ok"] += 1
            if stat["ok"] % CHECKPOINT == 0: save()

    with ThreadPoolExecutor(WORKERS) as ex: list(ex.map(one, todo))
    return stat

def summary(notices):
    rows = list(notices.values())
    withb = [x for x in rows if "b" in x]
    pend = [x for x in rows if "b" not in x and x.get("n", 0) > 0]
    mine = [x for x in withb if any(b[2] == SELF_BIZNO for b in x["b"])]
    return {"notices": len(rows), "withBidders": len(withb), "pending": len(pend),
            "bidRows": sum(len(x["b"]) for x in withb), "selfBids": len(mine)}

def write(notices, state, today):
    rows = sorted(notices.values(), key=lambda x: (x.get("dt", ""), x["id"]), reverse=True)
    lim = today.replace(year=today.year - YEARS_BACK).isoformat()
    rows = [x for x in rows if (x.get("dt") or "9999") >= lim]          # 3년 지난 건은 버린다
    head = {"generatedAt": today.isoformat(), "builtAt": kst_now(), "range": [lim, today.isoformat()],
            "scope": "공고명 키워드: AI·생성형·인공지능·챗봇·상담·LLM·콜센터 (용역·물품), 개찰일 기준 최근 3년",
            "stats": summary({x["id"]: x for x in rows})}
    try:                                   # 수요기관 분류(대분류·산업) — 화면의 기관·산업별 통계용
        from inst_class import classify_inst
        for x in rows:
            g, _t, sec = classify_inst(x.get("dm", "")); x["ig"] = g; x["sc"] = sec
    except Exception: pass
    os.makedirs(DATA, exist_ok=True)
    # 공고 1건 = 1줄 (커밋 diff 가 바뀐 건만 잡히게)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(json.dumps(head, ensure_ascii=False, separators=(",", ":"))[:-1] + ',"notices":[\n')
        f.write(",\n".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) for x in rows))
        f.write("\n]}\n")
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return head["stats"]

def main():
    today = kst_today()
    data = load(OUT, {})
    notices = {x["id"]: x for x in data.get("notices", []) if x.get("id")}
    state = load(STATE, {})
    if "--status" in sys.argv:
        print(json.dumps({"stats": summary(notices), "used": state.get("used"), "weeksDone": len(state.get("weeks", {}))}, ensure_ascii=False)); return
    if not KEY: print("G2B_KEY 없음", file=sys.stderr); sys.exit(2)
    quota = Quota(state, today.isoformat())
    if "--probe" in sys.argv:
        b = (today - dt.timedelta(days=6)).strftime("%Y%m%d") + "0000"; e = today.strftime("%Y%m%d") + "2359"
        items, total, err = call(LIST_OPS[0][1], {"inqryDiv": "2", "inqryBgnDt": b, "inqryEndDt": e, "bidNtceNm": "AI", "numOfRows": "1"}, quota)
        if err: print(f"PROBE FAILED — {err}", file=sys.stderr); sys.exit(1)
        print(f"== 목록 {total}건"); print(json.dumps(items[:1], ensure_ascii=False, indent=1)[:1500])
        if items:
            d, _, err = call(DETAIL_OP, {"bidNtceNo": items[0].get("bidNtceNo", "")}, quota)
            print(f"== 상세 {len(d)}건 {err or ''}"); print(json.dumps(d[:1], ensure_ascii=False, indent=1)[:1500])
        return

    t0 = time.time()
    state["used"] = quota.used                     # 같은 dict — 중간 저장에도 호출 수가 남는다
    save = lambda: write(notices, state, today)    # LOCK 을 잡은 채로 호출
    print(f"[투찰 이력] 누적 {len(notices)}건 · 오늘 사용 {{{', '.join(f'{k}:{v}' for k, v in quota.used.items() if k != 'date')}}}")
    ls = {"jobs": 0, "ok": 0, "new": 0, "errs": []}; ds = {"todo": 0, "ok": 0, "errs": []}
    try:
        ls = collect_list(notices, state, quota, today, t0 + LIST_BUDGET, save)
        with LOCK: save()
        ds = collect_detail(notices, quota, t0 + TIME_BUDGET, save)
    finally:
        with LOCK: st = write(notices, state, today)   # 오류·중단에도 받은 만큼 저장
    errs = ls["errs"] + ds["errs"]
    if errs: print(f"  ! 오류 {len(errs)}건 — 예: {errs[0]}", file=sys.stderr)
    if time.time() - t0 >= TIME_BUDGET - 5: print("  · 시간 한도 도달 — 남은 건은 다음 실행이 이어받음 (같은 날 다시 돌려도 됨)", file=sys.stderr)
    if quota.dead: print(f"  · 일일 한도 도달: {', '.join(sorted(quota.dead))} — 내일 이어받음", file=sys.stderr)
    print(f"[투찰 이력] 목록 조회 {ls['ok']}/{ls['jobs']}회 · 신규 공고 {ls['new']}건 · 투찰자 목록 {ds['ok']}건 수집 · "
          f"누적 공고 {st['notices']}건(투찰자 확보 {st['withBidders']} · 대기 {st['pending']}) · 포지큐브 투찰 {st['selfBids']}건")
    if ls["jobs"] and not ls["ok"] and not ds["ok"] and errs: sys.exit(1)

if __name__ == "__main__":
    main()
