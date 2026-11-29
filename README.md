# 학교 무료 셔틀버스 예약 시스템

소프트웨어개발 1회차 (2026.09.08 ~ 10.06, 개인 개발) · 경동대학교 메트로폴캠퍼스 무료 셔틀버스의 시간표 조회, 좌석 예약·취소, 정원·중복 예약 관리, 노쇼 처리, 대기자 등록

| 시간표 조회 (잔여 좌석) | 내 예약 (체크인·취소) |
|---|---|
| ![시간표](docs/screenshots/r1-timetable.png) | ![내 예약](docs/screenshots/r1-my-reservations.png) |

문서: [보고서](docs/보고서.docx) · [플로우차트](docs/플로우차트(상세).docx)

Flask + SQLite + Jinja2 스택으로 구현한 셔틀버스 예약 시스템입니다.
데이터는 `무료 셔틀버스 정보.txt` 및 학교 공식 "버스시간표" 페이지
(`https://www.kduniv.ac.kr/kor/CMS/Contents/Contents.do?mCode=MN186`)를 기준으로
`seed.py`에 입력해 두었습니다.

## 실행 방법

```bash
pip install -r requirements.txt
python seed.py       # 최초 1회: DB 생성 + 노선/시간표 초기 데이터 입력
python app.py         # http://localhost:5000
```

## 요청 처리 흐름

브라우저에서 버튼 클릭
→ Flask 라우트 함수(`app.py`) 실행
→ `db.py`의 함수가 SQLite 트랜잭션 안에서 예약 가능 여부 확인·기록
→ 결과를 Jinja2 템플릿(`templates/*.html`)에 전달해 HTML 렌더링
→ 브라우저에 응답

## 데이터 모델 (schema.sql)

| 테이블 | 역할 |
|---|---|
| `students` | 예약자(학번, 이름, 전화번호, 누적 노쇼 횟수, 정지 만료일) |
| `routes` | 노선(출발지·도착지·경유지·방향) |
| `schedules` | 반복 운행표 1행 = 특정 출발시각의 요일별 배차 대수(월~금 각각) |
| `trips` | 실제 특정 날짜의 운행 회차. 조회 시점에 없으면 자동 생성(lazy creation) |
| `reservations` | 예약 1건(상태: RESERVED / CANCELLED / NO_SHOW) |

### 왜 "배차 대수"를 따로 저장하나요?

원본 시간표의 "운행 횟수" 컬럼은 같은 출발 시각에 투입되는 **버스 대수**를 의미합니다.
(예: 도봉산역 08:50, 월~목 4대·금 1대 → 2026학년도 1학기부터 1대 증차되어 4대 운행)
그래서 특정 날짜·시각 회차의 정원은 다음과 같이 계산됩니다.

```
정원 = 그 요일의 배차 대수 × 버스 1대당 정원(45명)
```

예) 월요일 08:50 도봉산역→학교 = 4대 × 45명 = **180석**
    금요일 08:45 양주역→학교 = 1대 × 45명 = **45석**

## 기능 요구사항 구현 위치

1. **셔틀 시간표 조회** — `GET /timetable?date=YYYY-MM-DD`
   `db.get_timetable_for_date()`가 그 날짜 요일에 배차되는 모든 스케줄을 찾아
   해당 날짜의 `trips` 행을 필요 시 생성하고, 잔여 좌석과 함께 반환합니다.

2. **예약 신청 / 취소**
   - 신청: `POST /reserve/<trip_id>` → `db.create_reservation()`
   - 취소: `POST /cancel/<reservation_id>` → `db.cancel_reservation()`
     (취소는 폼에 함께 전달되는 학번이 예약자 학번과 일치할 때만 허용됩니다.)

3. **정원 관리(초과 예약 방지)**
   `create_reservation()`은 `BEGIN IMMEDIATE` 트랜잭션 안에서
   현재 RESERVED 건수를 세어 `trip.capacity`와 비교한 뒤에만 INSERT를 커밋합니다.
   동시 요청이 몰려도 SQLite의 즉시 잠금으로 경쟁 상태(race condition)를 방지합니다.

4. **중복 예약 방지(동일 학생, 동일 시간대)**
   같은 트랜잭션 안에서 두 가지를 모두 검사합니다.
   - 같은 회차(trip)에 대한 활성 예약 중복 → DB의 부분 유니크 인덱스로도 이중 보호
     (`ux_reservation_active_trip_student`)
   - 같은 학생이 **같은 출발 일시**에 다른 노선 회차를 예약하려는 경우도 차단
     (예: 08:50 도봉산역행과 08:50 의정부행을 동시에 예약하는 것 방지)

5. **노쇼(No-show) 처리 정책**
   별도 스케줄러 없이, 매 요청마다 `app.before_request`에서
   `db.process_no_shows()`를 가볍게 호출합니다.
   - 출발시각 + 10분(유예시간, `NO_SHOW_GRACE_MINUTES`)이 지나도
     체크인(`checked_in_at`)이 없는 RESERVED 예약을 `NO_SHOW`로 전환
   - 학생의 `no_show_count`를 1 증가
   - 누적 노쇼가 3회(`NO_SHOW_THRESHOLD`)에 도달하면
     `suspended_until`을 오늘부터 14일(`SUSPENSION_DAYS`) 뒤로 설정해 예약 제한
   - 정지 기간 중에는 `create_reservation()`에서 새 예약을 막습니다.

   ※ 정책 수치(유예시간/임계치/정지기간)는 `db.py` 상단 상수로 분리해 두었으니
   운영 방침에 맞게 쉽게 조정할 수 있습니다.

## 향후 확장 아이디어 (과제 범위 밖)

- 학번 기반 로그인/인증 강화 (현재는 학번+이름+전화번호 입력만으로 예약)
- 관리자용 화면(전체 예약 현황, 노선별 통계, 수동 노쇼/정지 해제)
- APScheduler 등으로 노쇼 배치를 별도 주기 작업으로 분리
- 예약 확정 문자/카카오톡 알림 연동
