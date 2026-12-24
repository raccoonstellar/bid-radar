#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""opening.py 수집 누락 회귀 — 가짜 API 로 돌린다 (네트워크·G2B_KEY 불필요). 사용: python3 test_opening.py"""
import contextlib, datetime as dt, io, json, os, re, sys, tempfile, unittest, urllib.error, urllib.parse
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import award_summary as a
import opening as o

D = dt.date
OK = {"resultCode": "00", "resultMsg": "정상"}

class FakeApi:
    """per_day: (오퍼레이션, 날짜) → 건수. down: 연결이 끊기는 오퍼레이션. bad_page: 오류 JSON 을 돌려주는 페이지"""
    def __init__(self, per_day, down=(), bad_page=None): self.per_day, self.down, self.bad_page, self.ops = per_day, set(down), bad_page, []
    def __call__(self, url, timeout=0):
        u = urllib.parse.urlparse(url); op = u.path.rsplit("/", 1)[1]; q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        self.ops.append(op)
        if op in self.down: raise urllib.error.URLError(ConnectionResetError(104, "reset"))
        page, rows = int(q["pageNo"]), int(q["numOfRows"])
        if self.bad_page == page and rows > 1:
            return io.BytesIO(json.dumps({"response": {"header": {"resultCode": "99", "resultMsg": "오류"}}}).encode())
        lo, hi = (dt.datetime.strptime(q[k][:8], "%Y%m%d").date() for k in ("inqryBgnDt", "inqryEndDt"))
        rec = []
        while lo <= hi:
            rec += [{"bidNtceNo": f"{op[-4:]}{lo:%Y%m%d}{i:05d}", "bidNtceOrd": "000", "bidNtceNm": "생성형 AI 챗봇 시스템 구축", "dminsttNm": "시험기관",
                     "bidwinnrNm": "시험회사", "sucsfbidAmt": "200000000", "rlOpengDt": f"{lo} 10:00:00"} for i in range(self.per_day(op, lo))]
            lo += dt.timedelta(days=1)
        return io.BytesIO(json.dumps({"response": {"header": OK, "body": {"items": rec[(page - 1) * rows: page * rows], "totalCount": len(rec)}}}).encode())

SERV, THNG = o.OPS["용역"], o.OPS["물품"]

class Base(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(o.time, "sleep"), mock.patch.object(o, "KEY", "test")): p.start(); self.addCleanup(p.stop)
        for cm in (contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO())): cm.__enter__(); self.addCleanup(cm.__exit__, None, None, None)
    def api(self, *a, **k):
        f = FakeApi(*a, **k); p = mock.patch.object(o.urllib.request, "urlopen", f); p.start(); self.addCleanup(p.stop); return f

class Fetch(Base):
    def test_error_page_is_not_empty_success(self):
        self.api(lambda op, d: 500, bad_page=2)
        got = o.fetch(SERV, "202601010000", "202601012359")
        self.assertEqual(len(got), 300); self.assertFalse(o.FETCH["ok"]); self.assertIn("[2]", o.FETCH["why"])
    def test_over_cap_range_is_split_without_loss(self):
        self.api(lambda op, d: 1500)
        got, miss = o.fetch_range(SERV, D(2026, 1, 1), D(2026, 1, 7))
        self.assertEqual((len({x["bidNtceNo"] for x in got}), miss), (10500, []))
    def test_single_day_over_cap_is_reported(self):
        self.api(lambda op, d: 5100)
        got, miss = o.fetch_range(SERV, D(2026, 1, 1), D(2026, 1, 1))
        self.assertEqual(len(got), 5000); self.assertEqual(len(miss), 1); self.assertIn("5100", miss[0][2])
    def test_network_failure_never_switches_operation(self):
        f = self.api(lambda op, d: 10, down=SERV)
        got, miss = o.fetch_range(SERV, D(2026, 1, 1), D(2026, 1, 2))
        self.assertEqual(got, []); self.assertEqual(miss[0][2], "연결 실패"); self.assertEqual(set(f.ops), set(SERV))
    def test_no_records_is_success(self):
        self.api(lambda op, d: 0)
        self.assertEqual(o.fetch_range(SERV, D(2026, 1, 1), D(2026, 1, 2)), ([], []))

class Run(Base):
    def setUp(self):
        super().setUp()
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.dir = t.name
        for k, v in (("DATA", t.name), ("BACKFILL", f"{t.name}/backfill.json"), ("AWARDS", f"{t.name}/awards.json")):
            p = mock.patch.object(o, k, v); p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(sys, "argv", ["opening.py"]); p.start(); self.addCleanup(p.stop)
        self.today = (dt.datetime.utcnow() + dt.timedelta(hours=9)).date()
        start = self.today - dt.timedelta(days=o.KEEP_DAYS)
        self.write("backfill.json", {"awardsPass": 1, "coveredFrom": start.isoformat()})
        self.write("competitors.json", [{"id": "OLD-000", "kind": "용역", "name": "AI 챗봇 구축", "inst": "시험기관", "winner": "기존회사", "amount": 200000000, "budget": 0,
                                         "date": (self.today - dt.timedelta(days=30)).isoformat(), "result": "낙찰", "fetchedOn": self.today.isoformat()}])
    def write(self, n, d): json.dump(d, open(f"{self.dir}/{n}", "w", encoding="utf-8"), ensure_ascii=False)
    def read(self, n): return json.load(open(f"{self.dir}/{n}", encoding="utf-8"))
    def test_failed_window_is_recorded_then_refetched(self):
        self.api(lambda op, d: 1, down=THNG); o.main()
        gaps = self.read("backfill.json")["gaps"]
        self.assertTrue(gaps); self.assertEqual({g["kind"] for g in gaps}, {"물품"})
        self.assertIn("OLD-000", {c["id"] for c in self.read("competitors.json")})
        n = len(self.read("competitors.json"))
        self.api(lambda op, d: 1); o.main()
        self.assertEqual(self.read("backfill.json")["gaps"], []); self.assertGreater(len(self.read("competitors.json")), n)
    def test_audit_finds_and_refills_truncated_week(self):
        busy = self.today - dt.timedelta(days=60)
        self.api(lambda op, d: 1300 if op == SERV[0] and abs((d - busy).days) <= 7 else 0)
        with mock.patch.object(o, "AUDIT_WEEKS", 200), mock.patch.object(o._sg, "classify", return_value=("OPEN", "키워드 적합", 14)): o.main()
        bf = self.read("backfill.json"); self.assertTrue(bf["audit"]["complete"]); self.assertEqual(bf["gaps"], [])
        ids = {c["id"] for c in self.read("competitors.json")}
        weeks = [i for i in ids if i.startswith("ervc")]
        self.assertGreater(len(weeks), 0); self.assertIn("OLD-000", ids)
    def test_audit_resumes_after_network_failure(self):
        self.api(lambda op, d: 0, down=THNG); o.main()
        a = self.read("backfill.json")["audit"]; self.assertFalse(a["complete"]); self.assertEqual(a["checkedFrom"], self.today.isoformat())

class Summary(unittest.TestCase):
    def test_biz_type(self):
        for name, want in [("한국가스기술공사 생성형 AI 플랫폼 구축  사업", "RAG·생성형 AI 플랫폼"), ("KoAT AI챗봇 기반 종자사업관리 플랫폼 고도화 사업", "챗봇"),
                           ("구성원 선호 반영 교육·연구용 생성형 AI 단일 서비스 도입", "RAG·생성형 AI 플랫폼"), ("AI 콜봇 구축 사업", "AICC·콜센터 시스템"),
                           ("가계동향조사 OCR자료 인공지능 통계분류 자동화시스템 개발 용역 사업", "OCR·문서지능"), ("한국부동산원 AI 에이전트 플랫폼 구축 용역", "AI 에이전트·업무비서"),
                           ("AICC 서버 구매", None), ("행정업무 효율화를 위한 생성형 AI 기본교육", None), ("2026년 경찰청 전자우편 OCR용지(고지서) 연간 구매", None),
                           ("초거대AI연구센터 기본사업 업무 수행을 위한 복합기 구매", None), ("2027년 세법상담 위탁운영", None), ("전산실 이전 용역", None)]:
            self.assertEqual(a.biz_type(name), want, name)
    def test_form(self):
        for name, want in [("SW 3자단가(ArCH-OCR v2.0)", "단가계약"), ("클라우드 기반 생성형 AI(8종)플랫폼 임차 사업", "구독·라이선스"), ("2027~2028년 AI 민원상담시스템 유지관리 용역", "유지관리·운영"), ("AI 챗봇 구축 및 유지관리", "구축·고도화")]:
            self.assertEqual(a.form(name), want, name)
    def test_corp_merges_legal_forms(self):
        self.assertEqual({a.corp(n) for n in ("(주)솔트룩스", "주식회사 솔트룩스", "㈜ 솔트룩스")}, {"솔트룩스"})

if __name__ == "__main__": unittest.main()
