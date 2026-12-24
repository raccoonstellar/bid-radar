# 입찰 레이더 (bid-radar)

포지큐브 영업팀의 조달청·나라장터 공고 일일 스크리닝. 매일 07:30 KST 루틴 실행.

## 브랜치 규칙 (중요)
클라우드 루틴은 `claude/` 접두 브랜치에만 push 가능. 데이터 브랜치는 **`claude/radar`** 하나로 고정한다.
GitHub Pages 대시보드도 이 브랜치의 `/docs`를 본다. `main`은 코드 원본이며 루틴이 건드리지 않는다.

## 실행 원칙
- **같은 날 이미 실행됐어도 다시 돌린다.** 수집은 3일 겹침 설계라 재실행이 무해하고(공고번호 중복 제거, 같은 날짜 runs 덮어씀), 오후 등록분·정정 차수를 잡으려면 재실행이 필요하다. "중복 API 호출 방지"를 이유로 건너뛰지 않는다 (일일 한도 1,000회 중 한 번에 ~40회 사용).
- 실행 시각·중복 여부는 보고에 적되, 실행 자체를 생략하는 판단은 하지 않는다.

## 실행 순서 (루틴이 하는 일)
1. 데이터 브랜치로 이동
   - `git fetch origin claude/radar && git checkout claude/radar` 
   - 원격에 없으면(첫 실행) `git checkout -b claude/radar`
   - 코드가 main보다 오래됐으면 `git merge origin/main --no-edit` (코드 갱신 반영)
2. `bash run_daily.sh` 실행 (환경변수 `G2B_KEY` 필요 — 절대 파일에 쓰지 않는다)
   - `screen_g2b.py`: API 수집 → `out/screen_YYYYMMDD.json` (범위: 마지막 성공일-1 ~ 오늘, 3~14일)
   - `build_data.py`: `docs/data/{bids,runs,latest}.json` 병합 (기관 분류 `instGroup·instType·sector`, 사전영업 건의 선행 사업 유형 `sigType·sigStage` 포함)
   - `opening.py`: 낙찰정보서비스로 개찰결과 수집 → `docs/data/competitors.json` (Core 키워드 건만, 유찰·AICC 접점 태그, 적합도 점수·참가사 수, 수요기관 분류[대분류·세부·산업, `inst_class.py`], 개찰일 기준 3년 보관). 투찰 이력·5년 목록에 있는 공고는 필터와 무관하게 최종 낙찰 결과(낙찰사·금액·낙찰률·일자)를 `docs/data/awards.json` 에 남긴다(history.html 의 '낙찰 결과' 열). 활용신청 미승인이면 실패해도 무방
     - 3년 소급: 한 번 실행에 7일 구간 20개(약 460회 호출)씩 과거로 받아 나간다. 진행 위치는 `docs/data/backfill.json`(coveredFrom). 구간을 빠짐없이 받았을 때만 위치를 당기므로 중단·재실행해도 이어받고 중복이 없다. 출력의 `[소급]` 줄(어디까지·남은 구간·API 호출 수)을 보고에 그대로 적는다
     - 누락 구간: 페이지 실패·연결 실패로 못 받은 구간은 `backfill.json` 의 `gaps` 에 남고 다음 실행이 다시 받는다. 7일 5,000건 상한을 넘는 구간은 자동으로 나눠 받는다. 예전에 상한에 걸려 잘린 주가 있는지는 하루 40주씩 총건수로 한 번 점검한다(`audit`). 출력의 `[누락]` 줄과 구간 목록을 보고에 그대로 적는다
   - `bidhist.py`: 낙찰정보서비스로 공고별 **전체 투찰자**(업체·사업자번호·투찰금액·순위·부적격 사유) 수집 → `docs/data/bidhist.json` (투찰 이력 페이지 `docs/history.html` 이 읽음. 공고명 AI·컨택센터 키워드 건, 개찰일 기준 3년). 목록은 **5년치**를 받아 `docs/data/precedents.json`(선행 사업 훑어보기용: 구축·ISP·감리·영향평가·PMO·연구, 개찰 1위만)에 쌓고, 투찰자 상세는 최근 3년 구축 건만 받는다. 진행 상태·당일 호출 수는 `docs/data/bidhist_state.json`. run_daily.sh 안에서는 2분만 돌고, **이어서 `python3 bidhist.py` 를 별도 명령으로 한 번 더 실행한다(최대 8.5분, 150건마다 중간 저장)** — 하루 한도(오퍼레이션별 950회)를 매일 채워 3년치를 쌓기 위해서다. 한도에 닿으면 스스로 멈추고 다음 날 이어받는다. 출력의 `[투찰 이력]` 마지막 줄을 보고에 그대로 적는다. 실패해도 무방
   - `prespec.py`: 사전규격정보서비스로 본공고 전 사전규격 수집 → `docs/data/prespec.json` (입찰공고 필터 OPEN 건만, 45일 보관). 본공고가 나온 건도 지우지 않고 `bid` 필드로 연결한다(사전규격 API의 공고번호 → 입찰공고의 사전규격등록번호 → 같은 기관·사업명 추정 순). 출력의 `본공고 연결 N건(확정·이름 추정)`을 보고에 적는다. 실패하면 run_daily.sh 가 `--probe` 결과를 출력하니 그 오류 문구를 보고에 그대로 적는다 (403·NOT_REGISTERED = 활용신청 필요, 404·NO_OPENAPI = 오퍼레이션명 확인 필요)
   - `read_notice.py`: OPEN 건·사전규격의 공고서 첨부 + 제안요청서(e-발주 첨부, getBidPblancListInfoEorderAtchFileInfo)를 내려받아 5분 게이트 항목(공동수급·하도급·실적·배점[기술:가격·정성/정량·협상적격·차등점수제]·제출방식·대기업제한·과업내용·사업기간) 추출 → `docs/data/notices/` (Stage 1.5, 실패해도 무방). 공고에 직접 붙은 제안요청서·과업지시서·규격서도 이름으로 가려 빠짐없이 읽는다(최대 4개)
   - `hw_scope.py`: 위 텍스트에서 **HW 조달 범위**(GPU·서버를 사업자가 납품 / 발주처 제공 / 별도 발주 / 임차·클라우드 / 혼합, GPU 사양·수량, RFP 에 적힌 HW·상용SW 금액, HW 제외 실질 사업비)를 자동 추출 → `docs/data/hw.json`. 제안요청서를 못 읽은 건은 "RFP 미확보"로 둔다
2-1. `python3 bidhist.py` 를 별도 명령으로 실행 (위 bidhist 항목 참고. 실패해도 다음 단계로 진행)
2-2. **HW 조달 정독 검토** — AI 사업은 HW 비용이 커서 "공고 금액"이 아니라 "HW 를 뺀 우리 몫"이 실제 입찰 규모다. 자동 추출은 틀릴 수 있으므로 루틴이 발췌문을 읽고 확정한다
   1. `python3 hw_scope.py --todo` → 검토 대상(검토 없음·원문 변경). 한 번 실행에 **최대 15건**, 본공고(R..BK) 먼저, 그다음 사전규격(R..BD)
   2. 건마다 `python3 hw_scope.py --excerpt <ID>` 로 발췌문을 읽는다. 발췌만으로 판단이 안 서면 `docs/data/notices/text/<ID>.txt` 에서 해당 대목을 더 읽는다
   3. `python3 hw_scope.py --set <ID> '<JSON>'` 으로 기록 (`docs/data/hw_review.json`). JSON 키:
      - `who`: 사업자 조달 / 혼합 / 임차·클라우드 / 발주처 제공 / 별도 발주 / HW 없음 / 주체 불명
      - `stance`(**필수**): 발주처 스탠스 — 사업자 전량 납품 / 보유 자원 우선·부족분 사업자 / 보유 자원 우선·추가는 협의 / 발주처 전부 제공 / 추가 HW 없이 수행 / 언급 없음. RFP 단계라 확정은 아니지만 "모자라면 누가 사 오라는 태도인가"를 문장에서 읽는다("성능 미달 시 교체·증설은 사업자 비용", "추가 인프라의 비용분담은 협상으로", "기존 하드웨어 추가 확장 없이" 등). `stanceLine` 에 그 원문 한 줄
      - `own`(선택): 발주처 자원 상태 — 기 보유 / 신규 제공 예정 / 외부 연계
      - `conf`: 높음·보통·낮음 — 원문에 주체가 명시돼 있으면 높음, 정황이면 보통, 추측이면 낮음(이때 who 는 주체 불명이 낫다)
      - `summary`: 영업 담당이 한 번에 읽을 한두 문장(200자 이내). 무엇을 누가 조달하는지, 우리 몫에 어떤 영향인지
      - `items`: `[{"구분","수량","사양","부담"}]` — 부담은 우리 / 발주처 / 별도 발주 / 임차(우리) / 임차(발주처) / 파트너 / 미정
      - `base`(RFP 사업예산, 원), `hwAmount`, `swAmount`, `net`, `netBasis`: **RFP 에 적힌 금액만 쓴다.** HW 금액이 안 적혀 있으면 `net: null`, `netBasis: "금액 미기재"`. 시세·사양으로 추정한 금액은 적지 않는다. HW 부담이 전혀 없고 사업예산이 명시돼 있으면 `net = base`, `netBasis: "RFP 명시"`
      - `quote`: 판정 근거가 된 원문 한 줄(200자 이내, 원문 그대로)
   4. 끝나면 `python3 hw_scope.py` 를 한 번 더 실행해 `hw.json` 에 반영
   - 화면 맨 앞에는 `who`·`stance` 에서 계산한 **HW 구매 필요 여부**(필요 / 일부 / 임차 / 불필요 / 미확인)가 나온다. 발주처 제공이어도 스탠스가 "부족분 사업자"면 "일부"가 된다
   - 이것은 **사실 추출**이다. 참여 여부·Go/No-Go 판단은 적지 않는다
3. `git add docs/data && git commit -m "radar YYYY-MM-DD: 수집 N건 통과 M건" && git push origin claude/radar`
4. 완료 보고: `docs/data/runs.json` 첫 항목(total·pass·buckets·drops) + OPEN 상위 5건(점수·D-day·금액·공고명·포지션) + 개찰결과 신규 건수(유찰 포함)·3년 소급 진행 상태(`[소급]` 줄, 미분류 기관 건수) + 투찰 이력 수집 현황(`[투찰 이력]` 줄: 투찰자 확보·대기 건수, 포지큐브 투찰 건수, 5년 선행 사업 목록 건수) + 사전규격 신규·보관 건수(실패 시 probe 오류 문구) + HW 조달(`[HW 조달]` 줄: 유형별 건수·정독 검토·대기 건수, 이번에 정독한 건 중 "사업자 조달·혼합·임차" 건의 이름과 한 줄 요약, RFP 미확보 건수) + 공고서 확인 결과(`docs/data/notices/index.json`: ok/실패/첨부없음 건수, 공동수급 불허·차등제·방문제출로 잡힌 건 이름)

## 환경 요구
없음. HWP·PDF 텍스트 추출기는 저장소에 동봉(`vendor/olefile`, `vendor/pypdf`, `hwp_text.py`)돼 있어 pip·apt 설치가 필요 없다. `vendor/`는 수정하지 않는다.

## 실패 처리
- 스크립트가 페이지 단위로 6회 재시도하고 실패 페이지는 건너뛴다. stderr 에 "부분 수집" 경고가 있으면 보고에 실패 페이지 수를 적는다 (다음 실행이 겹침 범위로 메운다)
- 총 수집 0건이면 "수집 실패 — 네트워크/키 확인"으로 보고하고 커밋하지 않는다
- 0건 수집: 공휴일일 수 있음. `docs/data`는 건드리지 않고 보고만
- 마감 지남·투찰마감까지 영업일 5일 이내(주말·공휴일 제외)는 DROP 이다 (v0.6.4). `screen_g2b.py` 의 KR_HOLIDAYS 에 다음 해 공휴일이 없으면(매년 12월) 보고에 "공휴일 목록 갱신 필요"를 적는다
- 규칙 파일(`screen_g2b.py`)은 루틴에서 수정하지 않는다. 오탐이 보이면 보고에 적기만 한다

## 하지 않는 것
- 참여 판단, Decision Card — 사람 영역. 공고서는 HW 조달 정독 검토(2-2)에 필요한 범위만 읽는다
- `docs/index.html`·`docs/history.html` 수정 — 대시보드 변경은 별도 작업
- 키·비밀값을 커밋하거나 로그에 출력
- `main` 브랜치에 push

## 파일
- `screen_g2b.py` 필터 v0.8 — 포지큐브 Core 정의 기준 (기준 문서 `조달청_공고_1차스크리닝_기준_v0.2.md` 기반)
- `test_filter.py` 회귀 67케이스 — 규칙 수정 시 반드시 실행
- `test_opening.py` 개찰결과 수집 누락·낙찰 통계 회귀(가짜 API, 키 불필요) — `opening.py`·`award_summary.py` 수정 시 실행
- `award_summary.py` 유사 사업 유형별 낙찰금액·업체별 수주액·누락 후보 → `docs/award_summary.md`, `docs/data/award_summary.json`. 루틴에는 포함하지 않으며 필요할 때 실행한다
- `docs/` GitHub Pages 대시보드 (`docs/data/*.json` 을 읽음)
- `bidhist.py` 투찰 이력 수집기 / `docs/history.html` 투찰 이력 레이더(업체별 투찰 이력·경쟁사 패턴·투찰가 시뮬레이터)
- `inst_class.py` 수요기관명 → 대분류·세부·산업 분류 규칙. 고치면 `test_filter.py` 의 기관 분류 회귀(32케이스)를 돌린다. 화면 필터 목록(`docs/index.html` 의 IGROUPS·ISECTORS)과 값이 같아야 한다
- `hw_scope.py` HW 조달 판독(자동 추출 + 정독 검토 기록·검증). 규칙을 고치면 `test_filter.py` 의 HW 조달 회귀(14케이스)를 돌린다. 화면은 `docs/index.html` 의 hwChip·hwPanel
- `rfp_brief.py` 제안요청서 → 영업용 요약(목적·주요 과업·요구사항·참가자격·우리 접점) → `docs/data/briefs.json` (read_notice 가 생성)
