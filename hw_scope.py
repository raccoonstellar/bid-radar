#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HW 조달 범위 — 공고서·제안요청서 텍스트에서 "GPU·서버를 누가 사 오는가"를 뽑는다 → docs/data/hw.json

왜: AI 사업은 HW 비용이 크다. 같은 10억 공고라도 GPU·서버를 사업비 안에서 우리가 납품하면 남는 게 적고,
    발주처가 장비를 제공하거나 별도 발주하면 거의 전부가 SW·용역 몫이다. 공고 금액이 아니라 "HW 제외 실질 사업비"로 본다.

두 겹으로 만든다
 1) 자동 추출(auto) — 규칙 기반. 원문 줄을 근거로 조달 주체·GPU 사양·명시 금액을 뽑는다. 틀릴 수 있어서 근거 문장과 확신도를 같이 낸다
 2) 정독 검토(review) — 루틴(Claude)이 발췌문을 읽고 판정을 확정해 docs/data/hw_review.json 에 적는다. 있으면 화면은 이쪽을 우선한다

사용: python3 hw_scope.py                 # OPEN·사전규격 전부 → docs/data/hw.json
      python3 hw_scope.py --todo          # 정독 검토가 필요한 건 목록 (검토 없음 / 원문이 바뀜)
      python3 hw_scope.py --excerpt ID    # 그 건의 HW 관련 발췌문 (검토용, 최대 ~7천자)
      python3 hw_scope.py --set ID JSON   # 정독 검토 결과 기록 (스키마 검증)
금액은 추정하지 않는다 — RFP 에 적힌 금액만 쓴다. 안 적혀 있으면 "금액 미기재"다.
"""
import os, re, sys, json, hashlib, datetime as dt

DATA = "docs/data"; TEXT = f"{DATA}/notices/text"
VER = 1
WHO = ["사업자 조달", "혼합", "임차·클라우드", "발주처 제공", "별도 발주", "HW 없음", "주체 불명", "RFP 미확보"]   # 화면 필터 순서
_RFP_NAME = re.compile(r"제안\s*요청|과업\s*(지시|내용|설명)|규격서|사양서|시방서|RFP|요구\s*사항|구매\s*규격|기술\s*규격|사업\s*계획", re.I)   # read_notice.RFP_NAME 과 같게
# 사업자 조달 = 사업비 안에서 우리가 납품 / 발주처 제공 = 기존 보유·제공 장비 사용 / 별도 발주 = HW는 다른 계약
# 임차·클라우드 = 사는 게 아니라 빌림(비용 부담 주체는 근거 문장 확인) / 혼합 = 일부 제공 + 일부 납품
# RFP 미확보 = 공고문만 읽혔고 제안요청서·과업지시서는 못 읽음 → "HW 없음"이라고 말할 수 없는 상태

# 핵심 질문 — "이 과업을 하려면 HW 를 새로 사 들고 들어가야 하는가" 의 답. 화면 맨 앞에 이것을 보여준다
BUY = {"사업자 조달": "필요", "혼합": "일부", "임차·클라우드": "임차", "발주처 제공": "불필요", "별도 발주": "불필요", "HW 없음": "불필요",
       "주체 불명": "미확인", "RFP 미확보": "미확인"}
OWN = ("기 보유", "신규 제공 예정", "외부 연계")           # 발주처 쪽 자원의 상태 — 이미 있는가, 새로 사서 줄 예정인가, 외부 공용 자원인가
# 발주처 장비를 쓰더라도 "성능이 안 나오면 교체·증설은 사업자 비용" 조항이 있으면 결국 우리가 살 수 있다
_EXPAND = re.compile(r"(?:교체|증설|추가\s*도입)[^.。\n]{0,40}(?:사업자|제안사|계약\s*상대자|수행사|낙찰자)[^.。\n]{0,15}(?:비용|부담|책임)|"
                     r"(?:사업자|제안사|계약\s*상대자|수행사|낙찰자)[^.。\n]{0,30}(?:비용|부담|책임)[^.。\n]{0,20}(?:교체|증설)")

# 발주처 스탠스 — RFP 단계라 확정은 아니지만 "모자라면 누가 사 오라는 태도인가"는 문장에 드러난다
STANCE = ["사업자 전량 납품", "보유 자원 우선·부족분 사업자", "보유 자원 우선·추가는 협의", "발주처 전부 제공", "추가 HW 없이 수행", "언급 없음"]
_STANCE_RX = [
    ("보유 자원 우선·부족분 사업자", _EXPAND),
    ("보유 자원 우선·부족분 사업자", re.compile(r"(?:부족|미달|미충족|필요)\s*(?:할\s*경우|시|한\s*경우)[^.。\n]{0,40}(?:사업자|제안사|계약\s*상대자|수행사)[^.。\n]{0,25}(?:부담|비용|도입|증설|추가)")),
    ("보유 자원 우선·추가는 협의", re.compile(r"추가\s*(?:인프라|장비|H\s*/\s*W|하드웨어|서버|자원)[^.。\n]{0,40}(?:협의|협상|분담|제안)|(?:H\s*/\s*W|하드웨어|장비|서버)\s*구성[^.。\n]{0,30}변경[^.。\n]{0,30}(?:추가\s*제안|협의)|도입\s*범위[^.。\n]{0,12}비용\s*분담")),
    ("추가 HW 없이 수행",         re.compile(r"(?:하드웨어|H\s*/\s*W|서버|장비)\s*(?:의\s*)?추가\s*(?:확장|도입|증설|구매)\s*없이|별도\s*(?:서버|장비|H\s*/\s*W)\s*(?:구축|도입|구매)\s*없이")),
    ("발주처 전부 제공",           re.compile(r"하드웨어는\s*발주\s*기관\s*제공|(?:신규\s*)?(?:하드웨어|H\s*/\s*W)\s*(?:구입|구매|도입)(?:비)?[^.。\n]{0,40}(?:포함하지\s*아니|포함되지\s*아니|포함하지\s*않|제외)")),
    ("보유 자원 우선·추가는 협의", re.compile(r"(?:보유|기존|기\s*구축)[^.。\n]{0,40}(?:최대한|우선)\s*(?:재?활용|검토|이용)")),
]

def stance_of(lines, who):
    """→ (스탠스, 근거 줄). 못 찾으면 조달 주체에서 기본값"""
    for name, rx in _STANCE_RX:
        for l in lines:
            if 12 <= len(l) <= 320 and rx.search(l) and not _NOISE.search(l): return name, l[:220]
    return ("사업자 전량 납품" if who == "사업자 조달" else "언급 없음"), ""

def buy_of(r):
    """→ 필요 / 일부 / 임차 / 불필요 / 미확인. 발주처 제공이어도 '부족분은 사업자' 스탠스면 '일부'로 올린다"""
    b = BUY.get(r.get("who"), "미확인")
    if b == "불필요" and r.get("stance") == "보유 자원 우선·부족분 사업자": b = "일부"
    return b

_GPU_MODEL = r"(?:H100|H200|H20|A100|A40|L40S|L40|L4|T4|V100|B200|GB200|RTX\s?A?\d{4}(?:\s?Ada)?|RTX\s?PRO\s?\d{4}|A6000|A5000|[45]090|MI300X?|Gaudi\s?\d?)"
_HW = re.compile(r"장비\s*(?:납품|설치)\s*및|장비\s*내역|GPU|그래픽\s*카드|" + _GPU_MODEL + r"\b|서버|스토리지|워크스테이션|하드웨어|H\s*/\s*W|\bHW\b|어플라이언스|NPU|전산\s*장비|인프라\s*장비|"
                 r"네트워크\s*장비|L[234]\s*스위치|백업\s*장비|장비\s*(도입|납품|구매|구성)|도입\s*장비|납품\s*장비", re.I)
_CORE = re.compile(r"GPU|그래픽\s*카드|" + _GPU_MODEL + r"\b|서버|스토리지|워크스테이션|하드웨어|H\s*/\s*W|\bHW\b|어플라이언스|NPU", re.I)
_CLIENT = r"(?:발주\s*기관|발주처|발주자|주관\s*기관|수요\s*기관|전담\s*기관|우리\s*(?:기관|대학|원|공단|공사|재단|청|시|도|군|구)|본\s*(?:기관|대학|원|공단|공사|재단|청)|당\s*(?:기관|원|공단|공사)|" \
          r"[가-힣]{2,10}(?:공단|공사|재단|진흥원|연구원|대학교|대학|위원회|사무처|[시도군구]청|교육청))"
_SUPPLIER = r"(?:제안사|제안\s*업체|제안자|계약\s*상대자|계약자|사업자|수행사|수행\s*업체|낙찰자|주관\s*사업자|공급사|공급자|납품\s*업체|용역\s*업체|입찰자)"
# 조달과 무관한 상투 문구 — 보안·반납·교육·유지보수·검사 등
_NOISE = re.compile(r"반납|유출|비밀|지식\s*재산|특허|보안\s*(서약|각서|점검|담당|관리|규정|정책|취약)|인가|반출|반입|교육\s*(장|시행|훈련)|교재|노트북|개발\s*PC|업무용\s*PC|"
                    r"유지\s*(보수|관리)\s*(대상|요율|비용|기간|범위)|수리비|교정|재검사|손해\s*배상|방어|출입|파기|폐기|저장\s*매체|USB|로그|계정|접근\s*권한|비인가")

_PATS = {
    # (정규식, 가중치)
    "사업자": [
        (_SUPPLIER + r"[^.。\n]{0,40}(?:납품|도입|공급|구매|구입|설치|구성)[^.。\n]{0,12}(?:하여야|해야|한다|함\b|하며|할\s*것)", 2),
        (r"(?:도입|납품|공급)\s*(?:장비|물량|대상|내역|규격|목록)|장비\s*(?:도입|납품)\s*(?:내역|목록|규격|수량)|도입\s*(?:H\s*/\s*W|하드웨어)", 2),
        (r"(?:사업비|사업\s*예산|제안\s*금액|계약\s*금액|사업\s*비용)[^.。\n]{0,20}포함(?!하지|되지|\s*하지|\s*되지)", 2),
        (_SUPPLIER + r"[^.。\n]{0,25}(?:부담|책임)\s*(?:으로|하에)?\s*(?:납품|도입|설치|구성|제공|교체|증설)", 2),
        (r"(?:교체|증설)[^.。\n]{0,20}" + _SUPPLIER + r"[^.。\n]{0,10}(?:비용|부담)", 2),
        (r"신규\s*(?:도입|구매|구축)\s*(?:장비|서버|H\s*/\s*W)|(?:서버|GPU|스토리지|장비)[^.。\n]{0,12}신규\s*(?:도입|구매)", 1),
        (r"장비\s*(?:납품|설치)\s*및\s*(?:검수|시험|설치)|장비\s*내역\s*및\s*규격", 2),
        (r"ECR\s*-\s*\d{2,3}", 1),
        (r"(?:운송|반입|설치|배선|랙\s*실장)[^.。\n]{0,20}(?:비용|일체)[^.。\n]{0,20}(?:" + _SUPPLIER + r"|포함|부담)", 1),
    ],
    "발주처": [
        (_CLIENT + r"[^.。\n]{0,30}(?:제공|지원|대여)\s*(?:한다|함\b|하는|하며|예정|받|하고|되는|된)", 2),
        (_CLIENT + r"[^.。\n]{0,20}(?:이|가|에서)?\s*(?:기\s*)?(?:보유|운영|구축)\s*(?:한|하고\s*있는|중인)[^.。\n]{0,25}(?:활용|이용|사용|설치|탑재|배포)", 2),
        (r"기\s*(?:보유|구축|도입)\s*(?:된|한)?\s*(?:\S{1,8}\s*)?(?:장비|인프라|서버|GPU|자원|H\s*/\s*W)|기존\s*(?:\S{1,8}\s*)?(?:장비|인프라|서버|GPU|자원|H\s*/\s*W)[^.。\n]{0,15}(?:활용|이용|사용|재활용|대상|연동|호환)", 2),
        (r"(?:신규\s*)?(?:하드웨어|H\s*/\s*W|서버|장비)\s*(?:구입|구매|도입)(?:비)?[^.。\n]{0,40}(?:포함하지\s*아니|포함되지\s*아니|포함하지\s*않|제외)", 3),
        (r"(?:운영\s*)?서버[^.。\n]{0,20}(?:은|는)\s*(?:대학|공단|공사|재단|기관|발주처)에서\s*제공", 3),
        (_CLIENT + r"\s*(?:내부|보유|제공)\s*(?:GPU|서버|인프라|클라우드|자원)", 2),
        (r"(?:GPU|서버|인프라|자원|장비)[^.。\n]{0,25}" + _CLIENT + r"(?:이|가|에서)\s*(?:제공|지원|보유)", 2),
        (r"별도\s*(?:서버|장비|H\s*/\s*W)\s*(?:구축|도입|구매)\s*없이", 1),
    ],
    "별도": [
        (r"(?:서버|GPU|스토리지|장비|H\s*/\s*W|하드웨어|인프라)[^.。\n]{0,25}별도\s*(?:발주|구매|도입|사업|계약|조달|입찰)", 3),
        (r"별도\s*(?:발주|구매|조달|입찰)\s*(?:장비|예정|분|한)", 2),
        (r"(?:H\s*/\s*W|하드웨어|서버|장비)[^.。\n]{0,20}(?:본\s*사업|과업)\s*(?:범위)?\s*(?:에서)?\s*(?:제외|미포함)", 3),
    ],
    "임차": [
        (r"(?:GPU|서버|인프라|클라우드)[^.。\n]{0,20}(?:임차|임대|렌탈|구독)", 2),
        (r"(?:클라우드|IaaS|CSP|GPUaaS)[^.。\n]{0,30}(?:사용료|이용료|비용|요금)[^.。\n]{0,30}(?:포함|부담|지급)", 3),
        (r"(?:인프라|클라우드)\s*(?:사용료|이용료)[^.。\n]{0,30}(?:제안\s*금액|사업비|계약\s*금액)[^.。\n]{0,6}포함", 3),
        (r"(?:민간|공공)\s*클라우드\s*(?:를|에)?\s*(?:이용|활용|기반)|클라우드\s*기반\s*(?:SaaS|서비스형)|SaaS\s*\(?구독", 1),
    ],
}
_RX = {k: [(re.compile(p, re.I), w) for p, w in v] for k, v in _PATS.items()}


def _lines(t):
    t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f 　﻿]", " ", t or "")
    out = []
    for l in t.split("\n"):
        l = re.sub(r"[ \t]+", " ", l).strip()
        if l: out.append(l)
    return out


def _won(num, unit):
    try: v = float(num.replace(",", ""))
    except ValueError: return 0
    return int(v * {"억원": 1e8, "억": 1e8, "백만원": 1e6, "천원": 1e3, "만원": 1e4, "원": 1}[unit])

_AMT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(억원|백만원|천원|만원|원|억)(?![가-힣])")
_M_HW = re.compile(r"(?:장비|H\s*/\s*W|하드웨어|서버|GPU|인프라|물품|기자재)\s*(?:및\s*\S{1,8}\s*)?(?:도입|구매|구입|구축|임차)?\s*(?:비|비용|금액|예산|단가)|(?:도입|구매)\s*(?:장비|H\s*/\s*W)", re.I)
_M_SW = re.compile(r"(?:상용\s*S\s*/?\s*W|상용\s*소프트웨어|S\s*/\s*W\s*(?:도입|구매)|라이선스|라이센스|솔루션)\s*(?:도입|구매|구입)?\s*(?:비|비용|금액|예산)?", re.I)
_M_DEV = re.compile(r"(?:S\s*/?\s*W|소프트웨어)\s*개발비|개발\s*비|용역\s*비|인건비|구축\s*비", re.I)
_M_TOT = re.compile(r"(?:사업|소요|총|배정)\s*(?:예산|금액|사업비)|사업비|추정\s*(?:가격|금액)|기초\s*금액|예산\s*액")


def _money(lines):
    """RFP 에 적힌 금액 줄 → 총예산·HW·상용SW·개발비 (적힌 것만)"""
    out = {"total": [], "hw": [], "sw": [], "dev": []}
    for l in lines:
        if len(l) > 220 or not _AMT.search(l): continue
        amts = [(_won(a, u), a + u) for a, u in _AMT.findall(l)]
        amts = [(v, s) for v, s in amts if v >= 1_000_000]            # 100만원 미만은 단가·과태료 등
        if not amts: continue
        if re.search(r"미만|이상\s*인\s*경우|초과\s*시|지체상금|보증금|과태료|벌금|자본금|매출액|실적|수리비|건\s*당|1인당|노임|단가\s*기준", l): continue
        kind = "hw" if _M_HW.search(l) else "sw" if _M_SW.search(l) else "dev" if _M_DEV.search(l) else "total" if _M_TOT.search(l) else None
        if not kind: continue
        v, s = max(amts)
        if all(v != x["amount"] for x in out[kind]): out[kind].append({"amount": v, "text": s, "line": l[:200]})
    return {k: v[:4] for k, v in out.items()}


_QTY = r"(\d{1,3})\s*(장|개|EA|ea|식|대|매|ea\.|EA\.)"
def _gpus(lines):
    """GPU 모델·메모리·수량이 적힌 줄"""
    out, seen = [], set()
    for l in lines:
        if len(l) > 260: continue
        for m in re.finditer(r"(?<![A-Za-z0-9])(" + _GPU_MODEL + r")(?![A-Za-z0-9])", l, re.I):
            model = re.sub(r"\s+", " ", m.group(1)).upper()
            if model in ("L4", "T4", "A40", "L40", "H20", "4090", "5090") and not re.search(r"GPU|NVIDIA|엔비디아|그래픽|VRAM|GB", l, re.I): continue   # 문단 번호·규격 코드 오인 방지
            tail = l[m.end():m.end() + 40]; head = l[max(0, m.start() - 30):m.start()]
            mem = re.search(r"(\d{2,3})\s*GB", tail) or re.search(r"(\d{2,3})\s*GB", head)
            q = re.search(r"[x×*]\s*(\d{1,3})(?!\d)|" + _QTY, tail) or re.search(_QTY, head)
            qty = (q.group(1) or q.group(2)) if q else ""
            key = (model, qty)
            if key in seen: continue
            seen.add(key); out.append({"model": model, "mem": (mem.group(1) + "GB") if mem else "", "qty": qty, "line": l[:200]})
            if len(out) >= 6: return out
    if not out:
        for l in lines:
            m = re.search(r"GPU[^.\n]{0,25}?" + _QTY, l) if len(l) < 220 else None
            if m: out.append({"model": "GPU(모델 미기재)", "mem": "", "qty": m.group(1), "line": l[:200]}); break
    return out


def analyze(text, amount=0):
    """→ dict. amount: 공고 추정가격(원, VAT 제외)"""
    L = _lines(text)
    ev = {k: [] for k in _RX}; score = {k: 0 for k in _RX}; seen = {k: set() for k in _RX}; ecr = 0
    n = {"gpu": 0, "server": 0, "storage": 0, "cloud": 0, "ecr": 0}
    for l in L:
        n["gpu"] += len(re.findall(r"GPU", l)); n["server"] += len(re.findall(r"서버", l)); n["storage"] += len(re.findall(r"스토리지", l))
        n["cloud"] += len(re.findall(r"클라우드|IaaS", l)); n["ecr"] += len(re.findall(r"ECR\s*-\s*\d", l))
        if len(l) < 8 or len(l) > 320 or not _HW.search(l): continue
        if _NOISE.search(l) and not re.search(r"GPU|" + _GPU_MODEL, l, re.I): continue
        for k, pats in _RX.items():
            for rx, w in pats:
                if not rx.search(l): continue
                # 조달 주체 문장은 실제 장비 명사가 있어야 한다 ("제안사는 … 장비 교육" 같은 문장 배제)
                if k in ("사업자", "발주처") and not _CORE.search(l) and not re.search(r"장비", l): continue
                if k == "발주처" and re.search(r"요구|요청|승인|협의|지정|검수|확인을|보고", l) and not re.search(r"제공|보유|기존|기\s*구축", l): continue
                key = re.sub(r"\W+", "", l)[:80]
                if key in seen[k]: break                                  # 같은 문장 반복(목차·요약표)은 한 번만
                seen[k].add(key)
                if w == 1 and rx.pattern.startswith("ECR"):               # 요구사항 번호 줄은 다 합쳐 2점까지만
                    if ecr >= 2: break
                    ecr += 1
                else:
                    if len(ev[k]) < 5: ev[k].append(l[:220])
                score[k] += w
                break
    gpus = _gpus(L); money = _money(L)
    own_auto = "기 보유" if any(re.search(r"기\s*(?:보유|구축|도입)|기존\s*(?:\S{1,8}\s*)?(?:장비|인프라|서버|GPU)", l) for l in ev["발주처"]) else \
               "신규 제공 예정" if (ev["별도"] or any(re.search(r"예정|병렬|구축\s*중", l) for l in ev["발주처"])) else ""
    hw_mention = n["gpu"] + n["storage"] + n["ecr"] + sum(1 for l in L if re.search(r"서버\s*(도입|구매|납품|증설)|하드웨어\s*(도입|구매|납품)|H\s*/\s*W\s*(도입|구매|납품)|장비\s*(도입|납품)", l))
    s, c, sep, r = score["사업자"], score["발주처"], score["별도"], score["임차"]
    top = max(s, c, sep, r)
    if hw_mention < 2 and top < 2 and not gpus: who, conf = "HW 없음", ("보통" if len(text) > 8000 else "낮음")
    elif top < 2: who, conf = "주체 불명", "낮음"
    else:
        ranked = sorted([("사업자 조달", s), ("발주처 제공", c), ("별도 발주", sep), ("임차·클라우드", r)], key=lambda x: -x[1])
        (w1, v1), (w2, v2) = ranked[0], ranked[1]
        if {w1, w2} == {"사업자 조달", "발주처 제공"} and v2 >= max(3, v1 * 0.5): who = "혼합"
        elif r >= 5 and max(c, sep) >= 3 and w1 != "임차·클라우드": who = "혼합"      # 서버는 발주처·별도 발주, 클라우드 이용료는 사업비에 포함
        else: who = w1
        conf = "높음" if v1 >= 5 and v2 <= v1 * 0.34 else "보통" if v1 >= 3 else "낮음"
        if who == "혼합": conf = "보통" if v1 + v2 >= 8 else "낮음"
    # 실질 사업비 — RFP 에 HW·상용SW 금액이 적힌 경우에만 계산. 기준은 RFP 총예산(대개 VAT 포함), 없으면 추정가격×1.1
    total = money["total"][0]["amount"] if money["total"] else 0
    base, base_src = (total, "RFP 사업예산") if total else ((round(amount * 1.1) if amount else 0), "추정가격×1.1(VAT 포함 환산)")
    hw_amt = sum(x["amount"] for x in money["hw"]); sw_amt = sum(x["amount"] for x in money["sw"])
    net, basis = None, "금액 미기재"
    if base and (hw_amt or sw_amt) and (hw_amt + sw_amt) < base * 0.97:
        net, basis = base - hw_amt - sw_amt, "RFP 명시"
    elif hw_amt or sw_amt: basis = "RFP 금액 불일치 — 원문 확인"
    out = {"v": VER, "who": who, "conf": conf, "by": "auto", "n": n, "score": score, "gpus": gpus,
           "evid": {k: v[:3] for k, v in ev.items() if v}, "money": {k: v for k, v in money.items() if v},
           "stance": "", "stanceLine": "", "own": own_auto if who in ("발주처 제공", "별도 발주", "혼합") else "",
           "base": base, "baseSrc": base_src, "hwAmount": hw_amt, "swAmount": sw_amt, "net": net, "netBasis": basis}
    out["stance"], out["stanceLine"] = stance_of(L, who) if who not in ("HW 없음",) else ("언급 없음", "")
    return out


def excerpt(text, limit=7000):
    """정독 검토용 발췌 — HW·조달·금액 관련 문단만 앞뒤 1줄과 함께"""
    L = _lines(text); keep = set()
    for i, l in enumerate(L):
        hit = (_HW.search(l) and (any(rx.search(l) for pats in _RX.values() for rx, _ in pats) or re.search(_GPU_MODEL, l, re.I) or re.search(r"GPU", l))) \
              or (_AMT.search(l) and (_M_HW.search(l) or _M_SW.search(l) or _M_DEV.search(l) or _M_TOT.search(l)) and len(l) < 220) \
              or re.search(r"ECR\s*-\s*\d", l) or any(rx.search(l) for _, rx in _STANCE_RX)
        if hit and not (_NOISE.search(l) and not re.search(r"GPU", l)):
            keep.update(range(max(0, i - 1), min(len(L), i + 3)))
    out, last, size = [], -2, 0
    for i in sorted(keep):
        if i != last + 1: out.append("…")
        s = L[i][:300]; size += len(s) + 1
        if size > limit: out.append("… (발췌 한도 — 나머지는 원문에서)"); break
        out.append(s); last = i
    return "\n".join(out)


def _hash(text): return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:12]
def _safe(i): return re.sub(r"[^A-Za-z0-9_.:@+-]", "-", i)
def _load(p, d):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return d

def targets():
    """OPEN 공고 + 사전규격 → [(id, name, amount, kind)]"""
    out = []
    for b in _load(f"{DATA}/bids.json", []):
        if b.get("bucket") == "OPEN": out.append((b["id"], b.get("name", ""), b.get("amount") or 0, "bid"))
    for p in _load(f"{DATA}/prespec.json", []) or []:
        out.append((p["id"], p.get("name", ""), p.get("amount") or p.get("budget") or 0, "prespec"))
    return out

def rfp_read(i, text):
    """제안요청서·과업지시서·규격서를 실제로 읽었는가 (공고문만 읽고 'HW 없음'이라 하지 않기 위해)"""
    j = _load(f"{DATA}/notices/{_safe(i)}.json", {})
    for f in j.get("files", []):
        if (f.get("chars") or 0) >= 200 and (f.get("doc") not in (None, "", "공고") or _RFP_NAME.search(f.get("name") or "")): return True
    return bool(re.search(r"#####[^\n]*(제안\s*요청|과업\s*(지시|내용)|규격서|사양서)[^\n]*#####", text)) or len(text) > 60_000

REVIEW = f"{DATA}/hw_review.json"
_ITEM_KEYS = {"구분", "수량", "사양", "부담"}
_BURDEN = {"우리", "발주처", "별도 발주", "임차(우리)", "임차(발주처)", "파트너", "미정"}
def validate_review(r):
    if r.get("who") not in WHO or r.get("who") == "RFP 미확보": raise ValueError(f"who 는 {[w for w in WHO if w != 'RFP 미확보']} 중 하나")
    if r.get("conf") not in ("높음", "보통", "낮음"): raise ValueError("conf 는 높음/보통/낮음")
    if not isinstance(r.get("summary"), str) or not (5 <= len(r["summary"]) <= 200): raise ValueError("summary 는 5~200자 한 줄")
    for it in r.get("items", []):
        if set(it) - _ITEM_KEYS or "구분" not in it: raise ValueError(f"items 항목 키는 {_ITEM_KEYS}")
        if it.get("부담") and it["부담"] not in _BURDEN: raise ValueError(f"부담 은 {_BURDEN} 중 하나")
    for k in ("hwAmount", "swAmount", "net", "base"):
        if r.get(k) is not None and not isinstance(r[k], (int, float)): raise ValueError(f"{k} 는 숫자(원) 또는 null")
    if r.get("netBasis") not in ("RFP 명시", "금액 미기재"): raise ValueError("netBasis 는 'RFP 명시' 또는 '금액 미기재' — 추정 금액은 쓰지 않는다")
    if r.get("netBasis") == "금액 미기재" and r.get("net") is not None: raise ValueError("금액 미기재면 net 은 null")
    if r.get("own") not in (None, "") + OWN: raise ValueError(f"own 은 {OWN} 중 하나 또는 생략")
    if r.get("stance") not in STANCE: raise ValueError(f"stance(발주처 스탠스)는 {STANCE} 중 하나")
    if r.get("stanceLine") and len(r["stanceLine"]) > 220: raise ValueError("stanceLine 은 220자 이내 원문")
    if not r.get("quote") or len(r["quote"]) > 200: raise ValueError("quote: 판정 근거가 된 원문 한 줄(200자 이내)")


def main():
    a = sys.argv[1:]
    tg = targets(); rev = _load(REVIEW, {})
    def text_of(i):
        p = f"{TEXT}/{_safe(i)}.txt"
        return open(p, encoding="utf-8").read() if os.path.exists(p) else ""
    if a[:1] == ["--excerpt"]:
        t = text_of(a[1])
        if not t: print("원문 텍스트 없음", file=sys.stderr); sys.exit(1)
        r = analyze(t, next((x[2] for x in tg if x[0] == a[1]), 0))
        print(f"# {a[1]} · 자동 판정: {r['who']}({r['conf']}) · 원문 {len(t):,}자 · hash {_hash(t)}\n"); print(excerpt(t)); return
    if a[:1] == ["--set"]:
        r = json.loads(a[2]); validate_review(r); t = text_of(a[1])
        r.update({"by": "review", "reviewedOn": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9)).date().isoformat(), "textHash": _hash(t) if t else ""})
        rev[a[1]] = r; json.dump(rev, open(REVIEW, "w", encoding="utf-8"), ensure_ascii=False, indent=1); print(f"기록: {a[1]} → {r['who']}"); return
    out, todo, stat = {}, [], {}
    for i, name, amount, kind in tg:
        t = text_of(i)
        if not t: continue
        r = analyze(t, amount); h = _hash(t); rv = rev.get(i)
        r["textHash"] = h; r["rfp"] = rfp_read(i, t)
        if not r["rfp"] and r["who"] in ("HW 없음", "주체 불명"): r["who"], r["conf"] = "RFP 미확보", "낮음"
        if rv:
            stale = bool(rv.get("textHash")) and rv["textHash"] != h          # 검토 뒤에 원문(제안요청서)이 새로 붙었으면 다시 본다
            r = {**r, **{k: v for k, v in rv.items() if k != "textHash"}, "auto": {"who": r["who"], "conf": r["conf"]}, "stale": stale}
            if stale: todo.append((i, name, "원문 변경"))
        elif r["rfp"] and (r["who"] != "HW 없음" or r["n"]["gpu"]): todo.append((i, name, f"자동 {r['who']}({r['conf']})"))   # RFP 를 못 읽은 건은 검토할 원문이 없다
        r["buy"] = buy_of(r)
        out[i] = r; stat[r["who"]] = stat.get(r["who"], 0) + 1; bstat = stat.setdefault("_buy", {}); bstat[r["buy"]] = bstat.get(r["buy"], 0) + 1
    if a[:1] == ["--todo"]:
        for i, name, why in todo: print(f"{i}\t{why}\t{name[:50]}")
        print(f"# 정독 검토 대상 {len(todo)}건", file=sys.stderr); return
    json.dump(out, open(f"{DATA}/hw.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    bs = stat.pop("_buy", {})
    print(f"[HW 구매] 필요 {bs.get('필요', 0)} · 일부 {bs.get('일부', 0)} · 임차 {bs.get('임차', 0)} · 불필요 {bs.get('불필요', 0)} · 미확인 {bs.get('미확인', 0)}")
    print(f"[HW 조달] {len(out)}건 → " + " · ".join(f"{k} {stat[k]}" for k in WHO if k in stat) + f" · 정독 검토 {sum(1 for r in out.values() if r.get('by') == 'review')}건 · 검토 대기 {len(todo)}건")


if __name__ == "__main__":
    main()
