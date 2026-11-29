-- ============================================================
-- 셔틀버스 예약 시스템 DB 스키마
-- ============================================================

PRAGMA foreign_keys = ON;

-- 학생 (예약자)
CREATE TABLE IF NOT EXISTS students (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    student_number  TEXT UNIQUE NOT NULL,      -- 학번
    name            TEXT NOT NULL,
    phone           TEXT NOT NULL,
    no_show_count   INTEGER NOT NULL DEFAULT 0,-- 누적 노쇼 횟수
    suspended_until DATE,                      -- 이 날짜까지 예약 정지 (NULL이면 정지 아님)
    created_at      TIMESTAMP NOT NULL DEFAULT (datetime('now', 'localtime'))  -- 버그 수정: UTC였던 것을 로컬시간으로
);

-- 노선 (구간 + 방향). 예: "도봉산역 -> 학교"
CREATE TABLE IF NOT EXISTS routes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,                 -- 노선명 (표시용)
    origin      TEXT NOT NULL,                 -- 출발지
    destination TEXT NOT NULL,                 -- 도착지
    via         TEXT,                          -- 경유지 설명 (없으면 NULL)
    direction   TEXT NOT NULL CHECK (direction IN ('TO_SCHOOL', 'FROM_SCHOOL'))
);

-- 반복 운행 스케줄 (요일별 배차 대수를 각각 저장)
-- capacity_per_bus(45) * n요일 = 그 요일 총 정원
CREATE TABLE IF NOT EXISTS schedules (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id        INTEGER NOT NULL REFERENCES routes(id),
    departure_time  TEXT NOT NULL,             -- 'HH:MM' 학교/역 출발 시각
    via_time        TEXT,                      -- 경유지 통과 시각 ('HH:MM' or NULL)
    mon_buses       INTEGER NOT NULL DEFAULT 0,
    tue_buses       INTEGER NOT NULL DEFAULT 0,
    wed_buses       INTEGER NOT NULL DEFAULT 0,
    thu_buses       INTEGER NOT NULL DEFAULT 0,
    fri_buses       INTEGER NOT NULL DEFAULT 0,
    capacity_per_bus INTEGER NOT NULL DEFAULT 45,
    active          INTEGER NOT NULL DEFAULT 1
);

-- 실제 운행일자에 대응하는 트립(회차) - 최초 조회 시점에 생성됨(lazy creation)
CREATE TABLE IF NOT EXISTS trips (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    schedule_id        INTEGER NOT NULL REFERENCES schedules(id),
    trip_date          DATE NOT NULL,          -- 'YYYY-MM-DD'
    departure_datetime TEXT NOT NULL,          -- 'YYYY-MM-DD HH:MM' 정렬/노쇼 판정용
    capacity           INTEGER NOT NULL,       -- 그날 배차 대수 * capacity_per_bus
    status             TEXT NOT NULL DEFAULT 'SCHEDULED'
                        CHECK (status IN ('SCHEDULED', 'CANCELLED')),
    UNIQUE (schedule_id, trip_date)
);

-- 예약
CREATE TABLE IF NOT EXISTS reservations (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id        INTEGER NOT NULL REFERENCES trips(id),
    student_id     INTEGER NOT NULL REFERENCES students(id),
    status         TEXT NOT NULL DEFAULT 'RESERVED'
                    -- 추가한 기능(대기자): 정원이 다 찼을 때 'WAITLIST' 상태로 예약을 받아두고,
                    -- 다른 사람이 취소하면 대기 순서대로 자동으로 'RESERVED'로 승격시킨다.
                    CHECK (status IN ('RESERVED', 'WAITLIST', 'CANCELLED', 'NO_SHOW', 'COMPLETED')),
    reserved_at    TIMESTAMP NOT NULL DEFAULT (datetime('now', 'localtime')),  -- 버그 수정: UTC였던 것을 로컬시간으로
    cancelled_at   TIMESTAMP,
    checked_in_at  TIMESTAMP                     -- 탑승 체크인 시각 (NULL이면 미탑승)
);

-- 같은 트립에 같은 학생이 "활성(RESERVED 또는 WAITLIST)" 예약을 중복으로 가질 수 없도록 부분 유니크 인덱스
-- 추가한 기능(대기자): 기존에는 RESERVED만 막았는데, 대기자 상태도 같은 트립에 중복으로
-- 쌓일 수 없도록 WAITLIST까지 함께 검사하도록 확장했다.
CREATE UNIQUE INDEX IF NOT EXISTS ux_reservation_active_trip_student
    ON reservations (trip_id, student_id)
    WHERE status IN ('RESERVED', 'WAITLIST');

CREATE INDEX IF NOT EXISTS ix_trips_schedule_date ON trips (schedule_id, trip_date);
CREATE INDEX IF NOT EXISTS ix_reservations_student ON reservations (student_id);
CREATE INDEX IF NOT EXISTS ix_reservations_trip ON reservations (trip_id);
