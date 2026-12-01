# bid-radar
조달청·나라장터 공고 일일 스크리닝 (포지큐브 영업팀). 대시보드: `https://raccoonstellar.github.io/bid-radar/`

- 수집·판정 규칙: `screen_g2b.py` / 회귀 테스트: `python3 test_filter.py`
- 데이터: `docs/data/bids.json`(누적), `runs.json`(일별 통계), `latest.json`(당일)
- 인증키는 저장소에 없음 — 실행 환경의 `G2B_KEY` 환경변수
- 투찰 이력 레이더: `https://raccoonstellar.github.io/bid-radar/history.html` — 업체별 투찰 이력·경쟁사 패턴·투찰가 시뮬레이터 (`bidhist.py` → `docs/data/bidhist.json`)
