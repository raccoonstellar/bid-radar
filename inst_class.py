#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
수요기관 분류 — 기관명 → (대분류, 소분류, 산업)
낙찰 현황(competitors.json)의 instGroup / instType / sector 필드를 만든다. opening.py 가 수집 시 호출.

원칙
 - 기준은 수요기관명이다. 조달청 ○○지방조달청 같은 대행기관명은 넣지 않는다
 - 규칙에 안 걸리면 억지로 끼워 맞추지 않고 "미분류"로 둔다 (화면에서 필터 값으로 보인다)
 - 규칙을 고치면 test_filter.py 의 기관 분류 회귀 케이스를 같이 돌린다
"""
import re

# 대분류 → 소분류 (화면 필터 순서)
GROUPS = [
    ("정부",     ["중앙행정기관"]),
    ("지자체",   ["광역 지자체", "기초 지자체", "지자체 출연·지방공기업"]),
    ("공공기관", ["공기업·공단", "진흥원·재단·기타"]),
    ("교육",     ["대학·산학협력단", "교육청·학교"]),
    ("연구",     ["연구기관·과학기술원"]),
    ("민간",     ["민간기업", "협회·조합"]),
    ("미분류",   ["미분류"]),
]
GROUP_OF = {t: g for g, ts in GROUPS for t in ts}
SECTORS = ["행정·민원", "교육", "과학기술·ICT", "산업·기업지원", "금융·보험", "의료·보건·복지", "에너지·환경",
           "교통·국토·건설", "국방·치안·안전", "문화·관광·체육", "농림·해양수산", "민간(업종 미상)", "기타", "미분류"]

_LEGAL = re.compile(r"^\s*(\(주\)|\(유\)|\(재\)|\(사\)|주식회사|유한회사|재단법인|사단법인)\s*|\s*(\(주\)|\(유\)|주식회사|유한회사)\s*$")
_CORP = re.compile(r"\(주\)|\(유\)|주식회사|유한회사")
# (주)가 붙어도 공기업인 곳, 지역명으로 시작해도 국가 공기업인 곳
_PUBLIC_CORP = re.compile(r"한국(남동|남부|동서|서부|중부)발전|한국수력원자력|한국전력|한전|한국거래소|강원랜드|한국가스|한국지역난방|"
                          r"항만공사|공항공사|제주국제자유도시개발센터|한국철도공사|에스알|코레일|한국공항공사|한국수자원공사|한국토지주택공사")
# 지역명으로 시작하지 않지만 중앙부처 산하인 재단 등 (지자체 출연기관으로 오인 방지)
_CENTRAL_AFFIL = re.compile(r"이노베이션아카데미")
_WIDE = (r"(서울특별시|부산광역시|대구광역시|인천광역시|광주광역시|대전광역시|울산광역시|세종특별자치시|경기도|강원특별자치도|강원도|"
         r"충청북도|충청남도|전북특별자치도|전라북도|전라남도|경상북도|경상남도|제주특별자치도|전남광주통합특별시)")
_REGION = r"(서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주|충청|전라|경상)"
_LOCAL_BODY = r"(테크노파크|진흥원|재단|공사|공단|연구원|센터|개발원)"


def inst_type(name):
    """기관명 → 소분류. 위에서부터 첫 매치."""
    n = re.sub(r"\s+", " ", str(name or "")).strip()
    if not n or n in ("각 수요기관", "수요기관", "-"):
        return "미분류"
    core = _LEGAL.sub("", _LEGAL.sub("", n)).strip()          # 법인격 표기를 뗀 이름
    if re.search(r"교육청|교육지원청|고등학교|중학교|초등학교|유치원", n):
        return "교육청·학교"
    if re.search(r"대학|산학협력단|폴리텍|학교", n):
        return "대학·산학협력단"
    if _PUBLIC_CORP.search(n):
        return "공기업·공단"
    if _CORP.search(n):
        return "민간기업"
    if re.search(r"협회|협동조합|조합$|^사단법인|^\(사\)", n):
        return "협회·조합"
    first = core.split(" ")[0]
    if re.search(r"(부|처|청|위원회|감사원|국무조정실)$", first) and not re.match(r"한국|대한", first) and not re.match(_WIDE, n) \
            and not re.search(r"[시군구]청$|공단|공사|본부$", first):
        return "중앙행정기관"                                   # 소속기관(○○부 국립△△원)도 부처로 본다
    if re.search(r"연구원|연구소|과학기술원", core) and not re.search(r"진흥원", core):
        return "연구기관·과학기술원"
    if _CENTRAL_AFFIL.search(core):
        return "진흥원·재단·기타"
    if re.search(r"테크노파크|도시공사|도시개발공사|시설공단|시설관리공단", core) \
            or (re.match(_REGION, core) and re.search(_LOCAL_BODY + r"$", core.split(" ")[-1]) and not re.match(_WIDE + r"( |$)", core)) \
            or (re.match(_WIDE, core) and re.search(_LOCAL_BODY + r"$", core)) \
            or re.match(r"[가-힣]{2,3}군[가-힣]*(재단|공단|공사)$", core) \
            or re.match(r"[가-힣]{2,3}(시|구)(시설|문화|청소년|복지|도시|관광|장학)[가-힣]*(재단|공단|공사)$", core):
        return "지자체 출연·지방공기업"
    if re.match(_WIDE + r"( |$)", n):
        rest = n.split(" ", 1)[1] if " " in n else ""
        return "기초 지자체" if re.match(r"[가-힣]+(시|군|구)( |$)", rest) else "광역 지자체"
    if re.fullmatch(r"[가-힣]{1,5}(시|군|구)(청)?", core):
        return "기초 지자체"
    if re.search(r"(공사|공단)( |$|[가-힣]{0,4}본부$)", core):
        return "공기업·공단"
    if re.search(r"진흥원|평가원|재단|진흥회|개발원|관리원|정보원|과학관|중앙회|교육원|협력단|시험원|기술원|클러스터|위원회|체육회|사업단|은행|마사회", core) \
            or re.match(r"한국|대한|국립|국가", core):
        return "진흥원·재단·기타"
    return "미분류"


# 산업 — 기관의 소관 분야. 위에서부터 첫 매치 (구체적인 것 먼저)
_SEC = [
    ("금융·보험",       r"금융|은행|거래소|보증|신용|보험|예금"),
    ("의료·보건·복지",   r"보건|질병|의료|병원|복지|사회보장|장애인|근로복지|건강|식품의약"),
    ("에너지·환경",     r"발전|에너지|석유|가스|난방|원자력|전력|환경|홍수|물재생|수자원|전기연구|기후"),
    ("교통·국토·건설",   r"국토|교통|철도|항만|공항|도로|도시공사|건설|주택|인프라|새만금|자유도시|도시기반"),
    ("국방·치안·안전",   r"국방부|국방과학|국방기술|방위사업|군사|경찰|소방|보안|안전|승강기|해양경찰|재난"),
    ("문화·관광·체육",   r"문화|관광|체육|박물관|콘텐츠|출판|언론|예술|유산|마사회|강원랜드|디자인|방송"),
    ("농림·해양수산",   r"농림|농업|농어촌|농수산|농촌|수산|산림|해양|섬진흥|식품|축산"),
    ("교육",           r"교육|학교|창의재단|아카데미|장학|인력개발"),
    ("과학기술·ICT",    r"과학기술|연구원|연구소|연구재단|과학관|정보통신|인터넷|지능정보|인공지능|전파|지역정보|정보산업|개인정보|천문|기술원"),
    ("산업·기업지원",   r"테크노파크|산업|기업|창업|중소벤처|소상공인|시험원|발명|로봇|경제|무역|고용|노동"),
]


def inst_sector(name, itype=None):
    n = re.sub(r"\s+", " ", str(name or "")).strip()
    t = itype or inst_type(n)
    if t == "미분류": return "미분류"
    if t in ("대학·산학협력단", "교육청·학교"): return "교육"        # 학교명 속 글자(농협대·해양대)에 끌려가지 않게 고정
    if t == "민간기업": return "민간(업종 미상)"                     # 기관명만으로 업종을 알 수 없다
    for s, rx in _SEC:
        if re.search(rx, n): return s
    if t in ("광역 지자체", "기초 지자체", "중앙행정기관"): return "행정·민원"
    return "기타"


def classify_inst(name):
    """→ (대분류, 소분류, 산업)"""
    t = inst_type(name)
    return GROUP_OF[t], t, inst_sector(name, t)


if __name__ == "__main__":
    import json, sys, collections
    rows = json.load(open(sys.argv[1] if len(sys.argv) > 1 else "docs/data/competitors.json", encoding="utf-8"))
    T, S = collections.Counter(), collections.Counter()
    for r in rows:
        g, t, s = classify_inst(r.get("inst", "")); T[(g, t)] += 1; S[s] += 1
    print(f"{len(rows)}건")
    for g, ts in GROUPS:
        for t in ts: print(f"  {T[(g, t)]:5d}  {g} > {t}")
    print()
    for s in SECTORS: print(f"  {S[s]:5d}  {s}")
    if "-v" in sys.argv:
        seen = set()
        for r in rows:
            if r["inst"] not in seen: seen.add(r["inst"]); print(" | ".join(classify_inst(r["inst"])), "|", r["inst"])
