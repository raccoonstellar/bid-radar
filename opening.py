#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
개찰결과 수집 — 조달청 낙찰정보서비스(ScsbidInfoService) → docs/data/competitors.json
기준 v0.2 §11: 우리 Core 영역에서 낙찰된 건·낙찰사·투찰률을 매일 쌓아 경쟁사 DB로 쓴다.
 - 유찰(낙찰금액 0·"공고문참조")은 재공고 신호로 별도 표기
 - 콜센터·BPO 운영 낙찰사는 경쟁자가 아니라 AICC 도입 접점 → tag "partner"

사용: python3 opening.py                 # 마지막 성공일-1 ~ 오늘 (3~14일) + 3년 소급 이어받기
      python3 opening.py 20260910 20260917
      python3 opening.py --gaps          # 누락 구간·상한 점검 진행 상태만 출력 (API 호출 없음)
      python3 opening.py --probe         # API 응답 필드명 1건 출력 (첫 연결 확인용)
필요: data.go.kr 「조달청_나라장터 낙찰정보서비스」 활용신청 승인 + G2B_KEY
"""
import os, sys, json, re, time, datetime as dt, urllib.parse, urllib.request, urllib.error

KEY = os.environ.get("G2B_KEY", "")
DATA = "docs/data"
# 낙찰정보서비스 — 신규(as) 경로 우선, 구 경로 폴백
# 오퍼레이션 후보 — 낙찰정보서비스 1.1: 낙찰 목록(getScsbidListSttus*) / 개찰결과 목록(getOpengResultListInfo*). 첫 응답하는 것을 쓴다
OPS = {"용역": ["getScsbidListSttusServc"], "물품": ["getScsbidListSttusThng"]}   # 고정 — 필드 구성이 섞이지 않게
BASES = ["https://apis.data.go.kr/1230000/as/ScsbidInfoService"]

# 필드명 후보 (버전·오퍼레이션에 따라 다름) — 첫 매치 사용
F = {
  "name":   ["bidNtceNm"],
  "no":     ["bidNtceNo"],
  "ord":    ["bidNtceOrd"],
  "inst":   ["dminsttNm", "ntceInsttNm"],
  "winner": ["bidwinnrNm", "sucsfbidCorpNm", "scsbidCorpNm", "opengCorpInfo", "prtcptCnum"],
  "amount": ["sucsfbidAmt", "scsbidAmt", "bidwinnrAmt", "opengAmt"],
  "rate":   ["sucsfbidRate", "scsbidRate", "bidwinnrRate", "opengRate"],
  "date":   ["rlOpengDt", "opengDt", "fnlSucsfDate", "sucsfbidDt"],
  "budget": ["presmptPrce", "asignBdgtAmt", "bssamt"],
  "flag":   ["progrsDivCdNm", "sucsfbidMthdNm", "bidClseExcpYn"],
}
import importlib.util as _iu
_spec = _iu.spec_from_file_location("screen_g2b", os.path.join(os.path.dirname(os.path.abspath(__file__)), "screen_g2b.py"))
_sg = _iu.module_from_spec(_spec); _spec.loader.exec_module(_sg)
STRONG = ["챗봇","콜봇","AICC","IPCC","생성형","LLM","RAG","OCR","콜센터","상담","음성인식","에이전트","Agent","AI","인공지능","비정형","문서","STT","TTS","민원"]
KEEP_DAYS = 365 * 3  # 개찰일 기준 보관기간 (3년 — 다년도 과업의 이전 낙찰사를 보려면 3년이 필요)
# 3년 소급 — 일일 한도(1,000회)를 넘지 않게 하루에 정해진 구간(7일 단위)만 받고 다음 실행이 이어받는다.
# 진행 위치는 docs/data/backfill.json 에 기록 (coveredFrom = 이 날짜부터 오늘까지는 수집 완료)
BACKFILL_RANGES = int(os.environ.get("BACKFILL_RANGES", "20"))   # 하루 13구간 ≈ 300회 호출 → 39구간을 3일에
BACKFILL = f"{DATA}/backfill.json"
AWARDS = f"{DATA}/awards.json"     # 투찰 이력 공고의 최종 낙찰 결과 (history.html 이 읽음)
from inst_class import classify_inst
PARTNER = re.compile(r"콜센터.*(운영|위탁)|상담센터.*(운영|위탁)|BPO|고객센터 운영")

def _keep(bucket, reason):
    """경쟁사 DB 기준: 노이즈 필터만 적용. 점수 미달·소액은 정보로 남긴다"""
    return bucket in ("OPEN", "WATCH") or reason.startswith(("저점", "소액"))

def pick(it, keys):
    for k in keys:
        v = it.get(k)
        if v not in (None, ""): return v
    return ""

def money(v):
    try: return int(float(str(v).replace(",", "") or 0))
    except Exception: return 0

LAST_ERR = {}
FETCH = {"ok": True, "calls": 0, "over": False, "why": ""}   # 직전 fetch() 가 빠짐없이 받았는지 / 누적 호출 수 / 구간당 상한 초과 여부 / 불완전 사유
ROWS, MAX_PAGES = 200, 25          # 한 구간에서 받는 최대 건수 = 5,000건
AUDIT_WEEKS = int(os.environ.get("AUDIT_WEEKS", "40"))   # 하루에 총건수를 점검하는 지난 주 수 (주당 2회 호출)

def _body(j):
    """정상 응답이면 (items, totalCount), 오류 응답이면 None.
    오류 응답에는 body 가 없어 그냥 읽으면 '0건 성공'으로 보인다 — 반드시 resultCode 를 먼저 본다"""
    resp = j.get("response") if isinstance(j, dict) else None
    if not isinstance(resp, dict) or (resp.get("header") or {}).get("resultCode") not in ("00", "0"): return None
    bd = resp.get("body") or {}
    if bd.get("totalCount") in (None, ""): return None
    items = bd.get("items") or []
    if isinstance(items, dict): items = items.get("item", []) or []
    if isinstance(items, dict): items = [items]
    return items, int(bd["totalCount"])

def _try(base, op, bgn, end):
    params = {"inqryDiv": "1", "type": "json", "inqryBgnDt": bgn, "inqryEndDt": end, "pageNo": "1", "numOfRows": "1", "ServiceKey": KEY}
    url = f"{base}/{op}?" + urllib.parse.urlencode(params, safe="")
    FETCH["calls"] += 1
    try:
        with urllib.request.urlopen(url, timeout=60) as r: body = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code} {e.read().decode('utf-8','replace')[:160]}"
    except Exception as e:
        return None, repr(e)[:160]
    if body.lstrip().startswith("<"): return None, body[:160]
    try: j = json.loads(body)
    except Exception: return None, body[:160]
    hdr = j.get("response", {}).get("header", {})
    if hdr.get("resultCode") not in ("00", "0"): return None, f"{hdr.get('resultCode')} {hdr.get('resultMsg')}"
    return j, ""

def fetch(ops, bgn, end, rows=ROWS, max_pages=MAX_PAGES, tries=6, split=False):
    """ops: 오퍼레이션 후보 리스트. 첫 성공 조합으로 페이징.
    split=True 면 총건수가 상한을 넘는 구간은 첫 페이지만 보고 멈춘다(FETCH["over"]) — 호출한 쪽이 구간을 나눠 다시 받는다."""
    base_used = op = None
    FETCH.update(ok=True, over=False, why="")
    for o in (ops if isinstance(ops, list) else [ops]):
        for base in BASES:
            for a in range(5):
                j, err = _try(base, o, bgn, end)
                if j is not None: base_used, op = base, o; break
                LAST_ERR[o] = err; time.sleep(1.5 * (a + 1))
                if err.startswith("HTTP 403") or "NOT_REGISTERED" in err or "NO_OPENAPI" in err: break
            if base_used: break
        if base_used: break
    if not base_used:
        print(f"  ! 낙찰정보서비스 연결 실패 — " + " | ".join(f"{k}: {v}" for k, v in LAST_ERR.items()), file=sys.stderr); FETCH.update(ok=False, why="연결 실패"); return []
    print(f"  · 오퍼레이션 {op}", file=sys.stderr)
    got, page, total, failed = [], 1, None, []
    while True:
        params = {"inqryDiv": "1", "type": "json", "inqryBgnDt": bgn, "inqryEndDt": end, "pageNo": str(page), "numOfRows": str(rows), "ServiceKey": KEY}
        url = f"{base_used}/{op}?" + urllib.parse.urlencode(params, safe="")
        res = None
        for a in range(tries):
            FETCH["calls"] += 1
            try:
                with urllib.request.urlopen(url, timeout=60) as r: res = _body(json.loads(r.read().decode("utf-8", "replace")))
            except Exception: res = None
            if res is not None: break
            time.sleep(1.5 * (a + 1))
        if res is None:
            failed.append(page)
            if total is None: break
        else:
            items, total = res
            if split and total > max_pages * rows: FETCH["over"] = True; return []
            got.extend(items)
        if total is not None and (page * rows >= total or page >= max_pages): break
        page += 1; time.sleep(0.3)
    if failed: print(f"  ! {op}: 실패 페이지 {failed}", file=sys.stderr); FETCH.update(ok=False, why=f"실패 페이지 {failed}")
    if total and total > max_pages * rows and max_pages > 1:
        FETCH.update(ok=False, over=True, why=f"상한 초과 {total}건 중 {max_pages * rows}건")
        print(f"  ! {op} {bgn[:8]}~{end[:8]}: 총 {total}건 중 {max_pages * rows}건까지만 받음 (구간당 상한)", file=sys.stderr)
    return got

def _d8(d): return d.strftime("%Y%m%d")

def fetch_range(ops, lo, hi):
    """[lo, hi] 를 빠짐없이 받는다. 상한을 넘으면 절반으로 나눠 다시 받는다. → (항목, 못 받은 구간 [(lo, hi, 사유)])"""
    one_day = lo >= hi
    items = fetch(ops, _d8(lo) + "0000", _d8(hi) + "2359", split=not one_day)
    if FETCH["over"] and not one_day:
        mid = lo + (hi - lo) // 2
        a, miss_a = fetch_range(ops, lo, mid)
        b, miss_b = fetch_range(ops, mid + dt.timedelta(days=1), hi)
        return a + b, miss_a + miss_b
    return items, ([] if FETCH["ok"] else [(lo, hi, FETCH["why"])])

def total_count(ops, lo, hi):
    """구간 총건수만 확인 (1회 호출, 실패 시 재시도). 확인하지 못하면 None"""
    for a in range(4):
        j, err = _try(BASES[0], ops[0], _d8(lo) + "0000", _d8(hi) + "2359")
        res = _body(j) if j is not None else None
        if res is not None: return res[1]
        LAST_ERR[ops[0]] = err; time.sleep(1.5 * (a + 1))
    return None

def add_gap(gaps, kind, lo, hi, why, today):
    """누락 구간 기록 — 같은 업무구분의 기존 구간에 포함되면 새로 만들지 않는다"""
    lo, hi = lo.isoformat(), hi.isoformat()
    if any(g["kind"] == kind and g["from"] <= lo and hi <= g["to"] for g in gaps): return
    gaps[:] = [g for g in gaps if not (g["kind"] == kind and lo <= g["from"] and g["to"] <= hi)]
    gaps.append({"kind": kind, "from": lo, "to": hi, "why": why, "since": today.isoformat()})

def print_gaps(bf):
    a = bf.get("audit") or {}
    print(f"[누락] 남은 구간 {len(bf.get('gaps') or [])}개 · 상한 점검 " + ("완료" if a.get("complete") else f"{a.get('checkedFrom', '시작 전')} 까지"))
    for g in bf.get("gaps") or []: print(f"  - {g['kind']} {g['from']}~{g['to']}: {g['why']}")

def main():
    if "--gaps" in sys.argv:
        try: print_gaps(json.load(open(BACKFILL, encoding="utf-8")))
        except FileNotFoundError: print("[누락] 기록 없음")
        return
    if "--probe" in sys.argv:
        t = (dt.datetime.utcnow() + dt.timedelta(hours=9)).date(); b = (t - dt.timedelta(days=2)).strftime("%Y%m%d") + "0000"; e = t.strftime("%Y%m%d") + "2359"
        ok = False; fails = []
        for kind, ops in OPS.items():
            items = fetch(ops, b, e, rows=3, max_pages=1)
            print(f"== {kind} {len(items)}건")
            if not items: fails.append(kind)
            if items: ok = True; print(json.dumps(items[0], ensure_ascii=False, indent=1)[:3000])
        if not ok: print("PROBE FAILED — 위 오류 참고", file=sys.stderr); sys.exit(1)
        if fails: print(f"PROBE PARTIAL — 실패: {fails}", file=sys.stderr); sys.exit(1)
        return
    if not KEY: print("G2B_KEY 없음", file=sys.stderr); sys.exit(2)
    today = (dt.datetime.utcnow() + dt.timedelta(hours=9)).date()   # KST — 클라우드 컨테이너는 UTC
    try: comps = json.load(open(f"{DATA}/competitors.json", encoding="utf-8"))
    except Exception: comps = []
    if len(sys.argv) >= 3 and not sys.argv[1].startswith("--"): b, e = sys.argv[1], sys.argv[2]
    else:
        back = 14 if not comps else 3   # 첫 적재는 2주만 — 나머지는 아래 소급이 나눠 받는다
        try:
            last = dt.date.fromisoformat(max(c["fetchedOn"] for c in comps if c.get("fetchedOn")))
            back = max(3, min(14, (today - last).days + 1))
        except Exception: pass
        b = (today - dt.timedelta(days=back)).strftime("%Y%m%d"); e = today.strftime("%Y%m%d")
    manual = len(sys.argv) >= 3 and not sys.argv[1].startswith("--")
    ranges = [(b, e)]
    # 3년 소급 — coveredFrom 앞쪽을 7일 구간으로, 최신 → 과거 순서로 하루 BACKFILL_RANGES 개씩 메운다.
    # 구간을 빠짐없이 받았을 때만 coveredFrom 을 당긴다 → 중단돼도 다음 실행이 같은 자리부터 이어받고, 재실행해도 중복이 없다(공고번호-차수로 거름)
    start = today - dt.timedelta(days=KEEP_DAYS)
    try: bf = json.load(open(BACKFILL, encoding="utf-8"))
    except Exception: bf = {}
    if bf.get("awardsPass") != 1:      # awards.json 도입(26-12-03): 이미 지나온 구간도 낙찰 결과를 남기려면 한 번 다시 훑는다
        bf = {"awardsPass": 1, "coveredFrom": (today - dt.timedelta(days=14)).isoformat()}
    if not bf.get("coveredFrom"):
        dates = [c["date"] for c in comps if c.get("date")]
        bf["coveredFrom"] = min(dates) if dates else (today - dt.timedelta(days=14)).isoformat()
    covered = max(dt.date.fromisoformat(bf["coveredFrom"]), start)
    audit_from = covered               # 상한 점검 대상: 예전 코드가 '완료'로 넘긴 구간의 시작
    gaps = [g for g in (bf.get("gaps") or []) if g["to"] >= start.isoformat()]   # 못 받은 구간 — 받을 때까지 매 실행 다시 시도한다
    back_ranges = []
    if not manual:
        cur = covered
        while cur > start and len(back_ranges) < BACKFILL_RANGES:
            lo = max(cur - dt.timedelta(days=7), start)
            back_ranges.append((lo, cur - dt.timedelta(days=1))); cur = lo
    print(f"[개찰결과] {ranges[0][0]}0000 ~ {ranges[0][1]}2359" + (f" + 소급 {len(back_ranges)}구간" if back_ranges else ""))

    before = len(comps)
    kept = []
    for c in comps:
        bk, rs, sc, *_ = _sg.classify({"bidNtceNm": c.get("name",""), "presmptPrce": c.get("budget") or c.get("amount",0), "dminsttNm": c.get("inst","")}, c.get("kind","용역"), today)
        if not _keep(bk, rs): continue
        c["score"], c["bucket"], c["fit"] = sc, bk, rs          # 규칙 갱신 시 적합도도 재판정
        c["instGroup"], c["instType"], c["sector"] = classify_inst(c.get("inst", ""))   # 기관 분류도 같은 규칙으로 재분류
        kept.append(c)
    comps = kept
    if len(comps) != before: print(f"  · 누적 재필터: {before} → {len(comps)}건", file=sys.stderr)
    seen = {c["id"] for c in comps}
    try: est = {b.get("bidNo") or str(b["id"]).rsplit("-",1)[0]: b.get("amount") for b in json.load(open(f"{DATA}/bids.json", encoding="utf-8"))}
    except Exception: est = {}
    # 투찰 이력 화면용 낙찰 결과(awards.json): 공고번호 → 최종 낙찰사·낙찰금액·낙찰률·일자
    try: awards = json.load(open(AWARDS, encoding="utf-8")).get("awards", {})
    except Exception: awards = {}
    hist_nos = set()
    try: hist_nos = {r.get("no") for r in json.load(open(f"{DATA}/precedents.json", encoding="utf-8")).get("rows", []) if r.get("no")}
    except Exception: pass
    def ingest(items, kind):
        """응답 항목 → comps 추가. 추가 건수 반환"""
        n = 0
        for it in items:
            name = str(pick(it, F["name"]))
            # 입찰공고와 같은 필터 통과 건만 (OPEN 이 됐을 사업 = 우리가 경쟁했을 사업). 감리·연구(SIGNAL)·노이즈는 제외
            no = str(pick(it, F["no"])); ord_ = str(pick(it, F["ord"]) or "000")
            cid = f"{no}-{ord_}"
            if no in hist_nos:                       # 투찰 이력·5년 목록에 있는 공고면 필터와 무관하게 낙찰 결과를 남긴다
                a_ = money(pick(it, F["amount"])); w_ = str(pick(it, F["winner"])); r_ = pick(it, F["rate"])
                try: r_ = round(float(str(r_).replace("%", "")), 2) if r_ != "" else None
                except Exception: r_ = None
                d_ = re.sub(r"\D", "", str(pick(it, F["date"])))[:8]
                if a_ or w_:
                    awards[no] = {"w": w_, "a": a_, "r": r_, "d": f"{d_[:4]}-{d_[4:6]}-{d_[6:]}" if len(d_) == 8 else "",
                                  "b": money(pick(it, F["budget"])) or 0, "ord": ord_}
            if cid in seen: continue
            amt = money(pick(it, F["amount"])); budget = money(pick(it, F["budget"])) or money(est.get(no) or 0)
            b_, reason_, score_, *_ = _sg.classify({"bidNtceNm": name, "presmptPrce": budget or amt, "dminsttNm": pick(it, F["inst"])}, kind, today)
            if not _keep(b_, reason_): continue
            rate = pick(it, F["rate"]); rate_est = None
            try: rate = round(float(str(rate).replace("%", "")), 2) if rate != "" else None
            except Exception: rate = None
            if rate is None and amt and budget: rate_est = round(amt / budget * 100, 1)   # 추정가격 대비 (예정가격 미공개)
            winner = str(pick(it, F["winner"]))
            ig, it_, sec = classify_inst(pick(it, F["inst"]))
            failed = (amt == 0) or ("유찰" in str(pick(it, F["flag"]))) or (winner == "")
            comps.append({
                "id": cid, "kind": kind, "name": name, "inst": str(pick(it, F["inst"])),
                "winner": winner, "amount": amt, "budget": budget, "rate": rate, "rateEst": rate_est, "bidders": money(pick(it, ["prtcptCnum"])),
                "score": score_, "bucket": b_, "fit": reason_,
                "date": re.sub(r"\D", "", str(pick(it, F["date"])))[:8] and dt.datetime.strptime(re.sub(r"\D", "", str(pick(it, F["date"])))[:8], "%Y%m%d").date().isoformat(),
                "result": "유찰" if failed else "낙찰",
                "tag": "partner" if PARTNER.search(name) else "competitor",
                "instGroup": ig, "instType": it_, "sector": sec,
                "fetchedOn": today.isoformat(),
                "raw": {k: it.get(k) for k in ("bidwinnrNm","sucsfbidAmt","sucsfbidRate","opengDt","progrsDivCdNm") if it.get(k) not in (None, "")},
            })
            seen.add(cid); n += 1
        return n

    added = 0
    _date = lambda x: dt.datetime.strptime(x, "%Y%m%d").date()
    main_lo, main_hi = _date(b), _date(e)
    for kind in OPS:
        items, miss = fetch_range(OPS[kind], main_lo, main_hi)
        print(f"  {kind} {b}~{e}: {len(items)}건" + (" (불완전)" if miss else ""))
        added += ingest(items, kind)
        if not miss: gaps = [g for g in gaps if not (g["kind"] == kind and g["from"] >= main_lo.isoformat() and g["to"] <= main_hi.isoformat())]
        for lo, hi, why in miss: add_gap(gaps, kind, lo, hi, why, today)
    back_added = 0
    # 예전에 '완료'로 넘어간 주 중 상한(5,000건)을 넘어 잘린 주를 찾는다. 총건수만 물어보므로 주당 2회 호출. 한 번 끝나면 다시 하지 않는다
    if not manual and not (bf.get("audit") or {}).get("complete"):
        audit = bf.get("audit") or {}
        cur = dt.date.fromisoformat(audit.get("checkedFrom") or today.isoformat())
        low = max(start, dt.date.fromisoformat(audit.get("target") or audit_from.isoformat()))
        n = 0
        while cur > low and n < AUDIT_WEEKS:
            lo = max(cur - dt.timedelta(days=7), low); hi = cur - dt.timedelta(days=1)
            totals = {k: total_count(OPS[k], lo, hi) for k in OPS}
            if None in totals.values(): print(f"  ! 상한 점검 {lo}~{hi} 실패 — 다음 실행이 이어서 점검", file=sys.stderr); break
            for k, t in totals.items():
                if t > ROWS * MAX_PAGES: add_gap(gaps, k, lo, hi, f"상한 초과 {t}건 중 {ROWS * MAX_PAGES}건", today)
            cur = lo; n += 1
        bf["audit"] = {"target": low.isoformat(), "checkedFrom": cur.isoformat(), "complete": cur <= low}
    # 기록된 누락 구간 다시 받기 (최신부터). 하루 BACKFILL_RANGES 구간까지
    tries_left = 0 if manual else BACKFILL_RANGES
    for g in sorted(gaps, key=lambda g: g["from"], reverse=True):
        if tries_left <= 0: break
        if g["since"] == today.isoformat() and g["from"] >= main_lo.isoformat(): continue   # 방금 실패한 구간은 다음 실행에서
        tries_left -= 1
        items, miss = fetch_range(OPS[g["kind"]], dt.date.fromisoformat(g["from"]), dt.date.fromisoformat(g["to"]))
        n = ingest(items, g["kind"]); back_added += n
        gaps = [x for x in gaps if x is not g]
        for lo, hi, why in miss: add_gap(gaps, g["kind"], lo, hi, why, today)
        print(f"  누락 재수집 {g['kind']} {g['from']}~{g['to']}: {len(items)}건, 신규 {n}건" + (" (불완전 — 다음 실행이 다시 시도)" if miss else ""))
        if any(why == "연결 실패" for *_, why in miss): break
    for lo, hi in back_ranges:
        ok = True; got = 0
        for kind in OPS:
            items, miss = fetch_range(OPS[kind], lo, hi)
            got += len(items); back_added += ingest(items, kind)
            if miss: ok = False; break
        if not ok:
            print(f"  ! 소급 {lo}~{hi} 수집 불완전 — 다음 실행이 이 구간부터 다시 받는다", file=sys.stderr); break
        covered = lo
        print(f"  소급 {lo}~{hi}: {got}건")
    added += back_added
    if manual:                         # 수동 실행은 소급 위치를 바꾸지 않고 누락 기록만 갱신
        bf["gaps"] = gaps
        json.dump(bf, open(BACKFILL, "w", encoding="utf-8"), ensure_ascii=False)
    if not manual:
        left = max(0, -(-(covered - start).days // 7))
        bf.update({"coveredFrom": covered.isoformat(), "target": start.isoformat(), "keepDays": KEEP_DAYS,
                   "complete": covered <= start, "rangesLeft": left, "updatedOn": today.isoformat(), "gaps": gaps})
        json.dump(bf, open(BACKFILL, "w", encoding="utf-8"), ensure_ascii=False)
        print(f"[소급] {covered} 까지 수집 · 목표 {start} · " + ("완료" if covered <= start else f"남은 구간 {left}개 (약 {-(-left // BACKFILL_RANGES)}일)") + f" · 이번 실행 API 호출 {FETCH['calls']}회")
    print_gaps(bf)
    try:
        json.dump({"generatedAt": today.isoformat(), "count": len(awards), "awards": awards}, open(AWARDS, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        print(f"  · 투찰 이력 공고의 낙찰 결과 {len(awards)}건 (awards.json)")
    except Exception as e: print(f"  ! awards.json 저장 실패 {e}", file=sys.stderr)
    # 보관: 개찰일 기준 최근 KEEP_DAYS일 롤링 (날짜 없는 건은 수집일 기준)
    cutoff = (today - dt.timedelta(days=KEEP_DAYS)).isoformat()
    comps = [c for c in comps if (c.get("date") or c.get("fetchedOn") or "") >= cutoff]
    comps.sort(key=lambda c: (c.get("date") or ""), reverse=True)
    comps = comps[:5000]
    json.dump(comps, open(f"{DATA}/competitors.json", "w", encoding="utf-8"), ensure_ascii=False, indent=0, separators=(",", ":"))
    print(f"[개찰결과] 신규 {added}건 (소급분 {back_added}) · 최근 {KEEP_DAYS}일 보관 {len(comps)}건 (유찰 {sum(1 for c in comps if c['result']=='유찰')})")

if __name__ == "__main__":
    main()
