#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
유사 사업 낙찰 통계 — docs/data/competitors.json → docs/data/award_summary.json + docs/award_summary.md
공고명으로 사업 유형(챗봇·AICC·RAG/생성형 플랫폼·에이전트·OCR/문서지능)과 계약 형태(구축/구독·라이선스/유지관리)를 나누고
유형별 건수·낙찰금액·낙찰률 분포, 업체별 수주액, 수집 기간과 누락 범위를 정리한다. API 호출 없음, 누적 데이터는 읽기만 한다.

사용: python3 award_summary.py            # 최근 2년 (누적 데이터의 마지막 개찰일 기준)
      python3 award_summary.py --years 3
"""
import argparse, collections, datetime as dt, json, re, statistics as st

DATA = "docs/data"
A = r"(?<![A-Za-z])%s(?![A-Za-z])"
AI_RX = re.compile(A % "AI" + r"|인공지능|지능형|생성형|LLM|챗봇|콜봇|" + A % "AX", re.I)
# 위에서부터 첫 매치
TYPES = [
    ("AICC·콜센터 시스템", re.compile(r"AICC|IPCC|콜봇|보이스봇|콜센터|컨택\s*센터|고객센터|상담\s*(시스템|플랫폼|솔루션|서비스|봇)|상담사|민원상담", re.I)),
    ("챗봇", re.compile(r"챗봇|대화형", re.I)),
    ("AI 에이전트·업무비서", re.compile(r"에이전트|" + A % "Agent(?:ic)?" + r"|어시스턴트|업무\s*비서", re.I)),
    ("RAG·생성형 AI 플랫폼", re.compile(A % "RAG" + r"|s?LLM|생성형|GPT|초거대", re.I)),
    ("OCR·문서지능", re.compile(r"OCR|문서\s*(AI|지능|인식|이해)|AI\s*문서|지능형\s*문서", re.I)),
]
# 같은 단어가 들어가도 솔루션 공급이 아닌 사업
EXCLUDE = re.compile(
    r"교육\s*(운영|과정|콘텐츠|프로그램|훈련|용역|위탁|$)|기본교육|기초교육|연수|강좌|강의|워크숍|캠프|특강|MOOC|커리큘럼|경진대회|공모전|해커톤|챌린지|행사|홍보|포럼|인턴십|취업준비|부트캠프|"
    r"연구\s*용역|방안\s*연구|(?<!가계)동향|실태조사|수요조사|니즈|감리|영향평가|ISP|ISMP|컨설팅(?!.*(개발|구축))|전략\s*수립|방향\s*수립|기획\s*연구|사업\s*관리\s*(전문|용역|지원)|운영지원$|"
    r"GPU|서버|워크스테이션|H/?W|하드웨어|클러스터|스캐너|노트북|키오스크|로봇|CCTV|관제|(설치|구축|시설|개선|조성)\s*공사|"
    r"고지서|용지|인쇄|발송|영상\s*제작|영화|VFX|콘텐츠\s*제작|데이터\s*(구축|품질|가공|라벨|의미|정확)|품질검증|정확성\s*검사|"
    r"심리|거점국|판로|마케팅|위탁\s*운영|상담원|콜센터\s*(운영|위탁)|상담센터\s*(운영|위탁)|시제품|비전모듈|시험분석|시약|표준화|"
    r"(?<![A-Za-z])PC(?![A-Za-z])|데스크탑|모니터\s*구매|저장장치|가속기|센서|장비\s*(구입|구매)|Humanoid|휴머노이드|서식지|Hackathon|양성|사례집|성과\s*조사|과제\s*발굴|"
    r"전시|K-POP|굿즈|암호화|DB\s*구축|글로벌\s*프로젝트|커리어|연구$|유출방지|검사도구|"
    r"조사\s*분석|가이드(라인)?\s*개발|연구\s*기획|자율주행|측정기|라이다|지도\s*제작|진도\s*점검|컴퓨터|복합기|SSD|DIGITS|콘텐츠\s*개발|디자인|시각화\s*기술|취업\s*(준비|콘텐츠)|데이터수집|상세페이지\s*제작|버스정류장|케인|컴퓨팅\s*인프라", re.I)
FORM = [
    ("단가계약", re.compile(r"3자\s*단가|제3자단가|디지털서비스_", re.I)),
    ("유지관리·운영", re.compile(r"유지\s*관리|유지\s*보수|운영\s*(용역|사업)|통합\s*운영", re.I)),
    ("구독·라이선스", re.compile(r"구독|라이[선센]스|사용권|이용권|임차|상용\s*SW|소프트웨어\s*(구매|구입)|(서비스|플랫폼|솔루션)\s*(이용|구매|구입)", re.I)),
]
BANDS = [("5천만 미만", 0, 5e7), ("5천만~1억", 5e7, 1e8), ("1~3억", 1e8, 3e8), ("3~5억", 3e8, 5e8), ("5~10억", 5e8, 1e9), ("10~30억", 1e9, 3e9), ("30억 이상", 3e9, float("inf"))]

def biz_type(name):
    """사업 유형. 유사 사업이 아니면 None"""
    if EXCLUDE.search(name): return None
    for t, rx in TYPES:
        if rx.search(name):
            if t == "AICC·콜센터 시스템" and not (AI_RX.search(name) or re.search(r"AICC|IPCC|콜센터.*(시스템|구축|고도화|솔루션)", name, re.I)): return None
            return t
    return None

def form(name):
    for f, rx in FORM:
        if rx.search(name):
            if f == "유지관리·운영" and re.search(r"구축|고도화|개발", name): return "구축·고도화"
            return f
    return "구축·고도화"

def corp(name):
    """법인 표기를 뺀 업체명 — '(주)솔트룩스'와 '주식회사 솔트룩스'를 하나로 센다"""
    return re.sub(r"\s+", "", re.sub(r"주식회사|유한회사|\(\s*주\s*\)|\(\s*유\s*\)|㈜", "", name or "")) or "(미상)"

def quant(v):
    v = sorted(v)
    if not v: return None
    q = st.quantiles(v, n=20, method="inclusive") if len(v) > 1 else [v[0]] * 19
    return {"n": len(v), "min": v[0], "p25": q[4], "median": q[9], "p75": q[14], "p90": q[17], "max": v[-1]}

def coverage(comps, rows, lo, hi, keep):
    """따로 수집된 개찰 목록(precedents·bidhist)과 대조. 개찰 1위 금액이 있는데 낙찰 목록에 없는 공고를 누락 후보로 본다"""
    have = {c["id"].rsplit("-", 1)[0] for c in comps}; seen = {}
    for r in rows: seen[r["no"]] = r
    hit, miss = collections.Counter(), []
    for r in seen.values():
        w = r.get("w") or []
        amt = (w[2] if len(w) > 2 else 0) or 0
        if not (lo <= (r.get("dt") or "") <= hi) or r.get("st") != "개찰완료" or amt <= 0 or not keep(r, amt): continue
        if r["no"] in have: hit[r["dt"][:7]] += 1
        else: miss.append({"no": r["no"], "date": r["dt"], "name": r["nm"], "inst": r.get("dm", ""), "first": w[0], "amount": amt, "type": biz_type(r["nm"])})
    miss.sort(key=lambda m: m["date"], reverse=True)
    return sum(hit.values()), miss

def summarize(comps, lo, hi):
    rows = []
    for c in comps:
        if not (lo <= (c.get("date") or "") <= hi) or c.get("result") != "낙찰" or not c.get("amount"): continue
        t = biz_type(c["name"])
        if t: rows.append({**c, "type": t, "form": form(c["name"]), "corp": corp(c["winner"])})
    build = [r for r in rows if r["form"] == "구축·고도화"]
    types = []
    for t, _ in TYPES:
        b = [r for r in build if r["type"] == t]
        types.append({"type": t, "all": sum(r["type"] == t for r in rows), "build": len(b), "amount": quant([r["amount"] for r in b]),
                      "bands": {n: sum(x <= r["amount"] < y for r in b) for n, x, y in BANDS}, "rate": quant([r["rate"] for r in b if r.get("rate")])})
    corps = collections.defaultdict(lambda: {"n": 0, "amount": 0, "types": collections.Counter(), "max": 0})
    for r in rows:
        if r["form"] == "단가계약": continue      # 품목 단가라 사업 수주액과 섞지 않는다
        k = corps[r["corp"]]; k["n"] += 1; k["amount"] += r["amount"]; k["types"][r["type"]] += 1; k["max"] = max(k["max"], r["amount"])
    corps = [{"corp": n, "n": v["n"], "amount": v["amount"], "max": v["max"], "types": dict(v["types"].most_common())} for n, v in corps.items()]
    corps.sort(key=lambda x: (-x["amount"], x["corp"]))
    forms = [{"form": f, "amount": quant([r["amount"] for r in rows if r["form"] == f])} for f in ["구축·고도화", "구독·라이선스", "유지관리·운영", "단가계약"]]
    return rows, {"all": quant([r["amount"] for r in build]), "types": types, "forms": forms, "corps": corps}

eok = lambda v: f"{v / 1e8:.2f}"
def markdown(o):
    L = ["# 유사 사업 낙찰 통계", "", f"개찰일 {o['from']} ~ {o['to']} · 데이터 기준일 {o['asOf']} · `python3 award_summary.py` 로 다시 만든다.", "",
         f"나라장터 낙찰 목록 {o['collected']:,}건 중 공고명 기준 유사 사업 **{o['similar']}건**(구축·고도화 {o['all']['n']}건). 금액은 최종 낙찰금액(억 원), 공동수급은 대표사 기준이다.", "",
         "## 유형별 낙찰금액 (구축·고도화)", "", "| 유형 | 유사 전체 | 구축 | 25% | 중앙값 | 75% | 90% | 최대 | 낙찰률 중앙값(건수) |", "|---|--:|--:|--:|--:|--:|--:|--:|--:|"]
    def row(n, total, q, r): return f"| {n} | {total} | {q['n'] if q else 0} | " + (" | ".join(eok(q[k]) for k in ("p25", "median", "p75", "p90", "max")) if q else "- | - | - | - | -") + " | " + (f"{r['median']:.1f}% ({r['n']})" if r else "-") + " |"
    L += [row(t["type"], t["all"], t["amount"], t["rate"]) for t in o["types"]] + [row("전체", o["similar"], o["all"], None)]
    L += ["", "## 금액 구간별 건수 (구축·고도화)", "", "| 유형 | " + " | ".join(b[0] for b in BANDS) + " |", "|---|" + "--:|" * len(BANDS)]
    L += [f"| {t['type']} | " + " | ".join(str(v) for v in t["bands"].values()) + " |" for t in o["types"]]
    L += ["", "## 계약 형태별", "", "| 형태 | 건수 | 25% | 중앙값 | 75% | 최대 |", "|---|--:|--:|--:|--:|--:|"]
    L += [f"| {f['form']} | {f['amount']['n']} | " + " | ".join(eok(f["amount"][k]) for k in ("p25", "median", "p75", "max")) + " |" for f in o["forms"] if f["amount"]]
    L += ["", "## 업체별 수주액 상위 20 (단가계약 제외)", "", "| 업체 | 건수 | 수주액 | 최대 건 | 유형 |", "|---|--:|--:|--:|---|"]
    L += [f"| {c['corp']} | {c['n']} | {eok(c['amount'])} | {eok(c['max'])} | " + ", ".join(f"{k} {v}" for k, v in c["types"].items()) + " |" for c in o["corps"][:20]]
    g = o["coverage"]
    L += ["", "## 수집 기간과 누락", "", f"- 낙찰 목록 보유 기간: {g['collectedFrom']} ~ {g['collectedTo']}",
          f"- 대조: 별도로 수집한 개찰 목록에서 개찰 1위 금액이 있는 공고 {g['checked']}건 중 {len(g['missing'])}건({len(g['missing']) / max(1, g['checked']) * 100:.1f}%)이 낙찰 목록에 없다. 이 중 유사 사업은 {sum(bool(m['type']) for m in g['missing'])}건이다. 수집 누락 외에 낙찰 미확정·계약 포기일 수도 있다.",
          f"- 못 받은 것으로 기록된 구간(backfill.json): {len(g['gaps'])}개 · 상한 점검 {'완료' if g['auditComplete'] else '미완료 (7일 5,000건 상한에 걸려 잘린 주가 있는지 아직 모름)'}", ""]
    m = [x for x in g["missing"] if x["type"]]
    if m: L += ["| 개찰일 | 공고번호 | 공고명 | 개찰 1위 | 금액 |", "|---|---|---|---|--:|"] + [f"| {x['date']} | {x['no']} | {x['name'].strip().replace('|', '/')} | {x['first']} | {eok(x['amount'])} |" for x in m] + [""]
    L += ["## 읽을 때 주의", "", "- 유형은 공고명 키워드로 나눈 추정이다. 교육·연구·감리·장비·데이터 구축 등은 제외했다.",
          "- 낙찰률은 예정가격 대비이고, 값이 있는 건만 집계했다. 금액에는 HW·상용SW가 섞여 있을 수 있다.",
          "- 나라장터 낙찰 목록에 나온 건만 포함한다. 자체 전자조달을 쓰는 기관의 사업과 비공개 수의계약은 없다.", ""]
    return "\n".join(L)

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--years", type=float, default=2); a = ap.parse_args()
    load = lambda n: json.load(open(f"{DATA}/{n}.json", encoding="utf-8"))
    comps, bf = load("competitors"), load("backfill")
    dates = [c["date"] for c in comps if c.get("date")]
    hi = max(dates); lo = max(min(dates), (dt.date.fromisoformat(hi) - dt.timedelta(days=round(365 * a.years))).isoformat())
    import opening as op
    today = dt.date.fromisoformat(max(c["fetchedOn"] for c in comps))
    def keep(r, amt):
        b, why, *_ = op._sg.classify({"bidNtceNm": r["nm"], "presmptPrce": amt, "dminsttNm": r.get("dm", "")}, "용역" if r.get("k") == "S" else "물품", today)
        return op._keep(b, why)
    hit, miss = coverage(comps, load("precedents")["rows"] + load("bidhist")["notices"], lo, hi, keep)
    rows, s = summarize(comps, lo, hi)
    o = {"from": lo, "to": hi, "asOf": today.isoformat(), "collected": sum(lo <= (c.get("date") or "") <= hi for c in comps), "similar": len(rows), **s,
         "coverage": {"collectedFrom": min(dates), "collectedTo": hi, "checked": hit + len(miss), "missing": miss, "gaps": bf.get("gaps") or [], "auditComplete": bool((bf.get("audit") or {}).get("complete"))},
         "rows": [{k: r.get(k) for k in ("id", "date", "type", "form", "name", "inst", "corp", "amount", "rate", "bidders")} for r in rows]}
    json.dump(o, open(f"{DATA}/award_summary.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    open("docs/award_summary.md", "w", encoding="utf-8").write(markdown(o))
    print(f"[낙찰 통계] {lo} ~ {hi} · 유사 사업 {len(rows)}건 · 누락 후보 {len(miss)}건 → docs/award_summary.md")

if __name__ == "__main__": main()
