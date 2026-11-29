# -*- coding: utf-8 -*-
"""
db.py
------
SQLite 연결 관리 + 셔틀버스 예약 시스템의 핵심 비즈니스 로직.

핵심 정책 요약 (요구사항 매핑)
1. 셔틀 시간표 조회      -> get_timetable_for_date()
2. 예약 신청 / 취소      -> create_reservation() / cancel_reservation()
3. 정원 관리(초과 방지)  -> create_reservation() 내부에서 트랜잭션으로 잔여좌석 확인 후 확정
                            (정원이 다 찬 경우 거절 대신 대기자로 등록 — 아래 4번 참고)
4. 중복 예약 방지        -> create_reservation() 내부에서
                            (a) 같은 트립 중복,
                            (b) 같은 학생이 같은 출발 일시(동일 시간대)에 다른 노선 중복 예약
                            두 가지를 모두 검사 (RESERVED/WAITLIST 모두 포함)
5. 노쇼 처리 정책        -> process_no_shows() : 출발시각 + 유예시간이 지나도 체크인 안 한
                            RESERVED 예약을 NO_SHOW로 전환, 학생 누적 카운트 증가,
                            임계치 초과 시 일정 기간 예약 정지(suspended_until)
6. 대기자(Waitlist)      -> create_reservation()이 정원 초과 시 WAITLIST로 등록하고,
   [추가한 기능]            cancel_reservation()이 확정 좌석 취소 시 _promote_waitlist()로
                            대기 1순위를 자동으로 RESERVED 승격시킨다.
7. 공휴일 자동 판정       -> get_school_holiday_name() : holidays 라이브러리로 셔틀 미운행일 판정
"""

import sqlite3
from datetime import datetime, timedelta, date
import os
import holidays  # 공휴일 자동 판정을 위한 라이브러리 (오프라인 데이터, API 키 불필요)

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shuttle.db")
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")

# ==============================================================================
# [버그 수정 이력] 시간대(Timezone) 불일치 문제 — DB Browser에 15시가 05시로 보이던 현상
# ==============================================================================
# 원인: schema.sql에서 students.created_at, reservations.reserved_at 두 컬럼은
#       SQLite의 DEFAULT CURRENT_TIMESTAMP를 사용해 값을 채우고 있었다. 그런데
#       SQLite의 CURRENT_TIMESTAMP는 '협정세계시(UTC)' 기준이다. 반면 같은 테이블의
#       cancelled_at, checked_in_at, 그리고 trips.departure_datetime 등 나머지
#       시간 컬럼들은 전부 Python의 datetime.now()(=서버의 로컬 시간, 한국은 UTC+9)로
#       채우고 있었다. 그 결과 한 DB 안에 컬럼마다 서로 다른 시간대의 값이 섞여서,
#       예를 들어 실제로는 오후 3시(15시)에 예약했는데 created_at/reserved_at에는
#       그보다 9시간 이른 값(화면상 05~06시대)이 저장되는 문제가 있었다.
#       (실제로 문제가 있던 DB를 열어보면 같은 예약 건인데 reserved_at은 04:31,
#        cancelled_at은 13:32로 정확히 9시간 차이가 나는 것으로 확인했다.)
# 해결: get_or_create_student()와 create_reservation()의 INSERT 문에서
#       created_at / reserved_at 값을 SQLite 기본값에 맡기지 않고, 다른 컬럼들과
#       동일하게 Python datetime.now()로 명시적으로 채워 넣도록 수정했다.
#       (아래 두 함수의 "# 버그 수정" 주석이 달린 부분 참고)
#       schema.sql의 기본값도 혹시 모를 다른 경로의 INSERT를 대비해
#       datetime('now','localtime')로 함께 맞춰두었다.
#       이미 잘못 저장돼 있던 과거 데이터는 별도의 migrate_fix_timezone.py
#       스크립트로 해당 두 컬럼에만 +9시간을 더해 한 번 보정했다.
# ==============================================================================

# ---- 정책 상수 --------------------------------------------------------
NO_SHOW_GRACE_MINUTES = 10     # 출발시각 이후 이 시간이 지나면 노쇼 판정 대상
NO_SHOW_THRESHOLD = 3          # 이 횟수 이상 누적되면 예약 정지
SUSPENSION_DAYS = 14           # 정지 기간(일)
WEEKDAY_COLUMNS = ["mon_buses", "tue_buses", "wed_buses", "thu_buses", "fri_buses"]

# 대한민국 공휴일 자동 조회 (연도를 미리 지정하지 않아도 조회 시점에 동적으로 계산됨)
KR_HOLIDAYS = holidays.country_holidays("KR")

# holidays 라이브러리는 '노동절(5/1)'도 공휴일로 분류하지만, 노동절은 근로기준법상
# 유급휴일일 뿐 관공서·학교의 공휴일이 아니므로(학교는 정상 운영) 셔틀 운행 판단에서는 제외한다.
HOLIDAY_NAMES_TO_IGNORE = {"노동절"}


def get_school_holiday_name(d):
    """
    주어진 날짜가 학교 기준으로 '셔틀 미운행' 공휴일이면 공휴일 이름을, 아니면 None을 반환한다.
    (holidays 라이브러리가 제공하는 공휴일 중 HOLIDAY_NAMES_TO_IGNORE에 해당하는 항목은 제외)
    """
    name = KR_HOLIDAYS.get(d)
    if name and name not in HOLIDAY_NAMES_TO_IGNORE:
        return name
    return None


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    """스키마 최초 생성. 이미 있으면 아무 것도 하지 않음."""
    conn = get_db()
    with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
        conn.executescript(f.read())
    conn.commit()
    conn.close()


# ---- 예외 정의 ----------------------------------------------------------
class ReservationError(Exception):
    """예약 처리 중 사용자에게 보여줄 사유가 있는 오류."""
    def __init__(self, message):
        super().__init__(message)
        self.message = message


# ---- 학생 ---------------------------------------------------------------
def get_or_create_student(conn, student_number, name, phone):
    row = conn.execute(
        "SELECT * FROM students WHERE student_number = ?", (student_number,)
    ).fetchone()
    if row:
        # 이름/전화번호가 갱신되었을 수 있으니 최신값으로 업데이트
        conn.execute(
            "UPDATE students SET name = ?, phone = ? WHERE id = ?",
            (name, phone, row["id"]),
        )
        return row["id"]
    # 버그 수정: created_at을 SQLite 기본값(UTC)에 맡기지 않고 명시적으로 로컬 시간으로 저장
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cur = conn.execute(
        "INSERT INTO students (student_number, name, phone, created_at) VALUES (?, ?, ?, ?)",
        (student_number, name, phone, now_str),
    )
    return cur.lastrowid


def get_student_by_number(conn, student_number):
    return conn.execute(
        "SELECT * FROM students WHERE student_number = ?", (student_number,)
    ).fetchone()


# ---- 스케줄 -> 트립 생성(lazy) -------------------------------------------
def _buses_for_weekday(schedule_row, weekday_idx):
    """weekday_idx: 0=월 ... 4=금. 그 외(토,일)는 0대(운행없음)."""
    if weekday_idx < 0 or weekday_idx > 4:
        return 0
    return schedule_row[WEEKDAY_COLUMNS[weekday_idx]]


def get_or_create_trip(conn, schedule_row, trip_date):
    """
    해당 날짜에 이 스케줄이 실제로 운행하는지 확인하고,
    운행한다면 trips 테이블에 없을 경우 생성하여 반환한다.
    운행하지 않는 날(배차 0대, 또는 공휴일)이면 None을 반환한다.
    """
    # 공휴일이면 요일별 배차 대수와 무관하게 무조건 미운행 처리한다.
    if get_school_holiday_name(trip_date) is not None:
        return None

    weekday_idx = trip_date.weekday()  # 0=Mon .. 6=Sun
    buses = _buses_for_weekday(schedule_row, weekday_idx)
    if buses <= 0:
        return None

    existing = conn.execute(
        "SELECT * FROM trips WHERE schedule_id = ? AND trip_date = ?",
        (schedule_row["id"], trip_date.isoformat()),
    ).fetchone()
    if existing:
        return existing

    capacity = buses * schedule_row["capacity_per_bus"]
    dep_time = datetime.strptime(schedule_row["departure_time"], "%H:%M").time()
    departure_dt = datetime.combine(trip_date, dep_time)

    cur = conn.execute(
        """INSERT INTO trips (schedule_id, trip_date, departure_datetime, capacity)
           VALUES (?, ?, ?, ?)""",
        (schedule_row["id"], trip_date.isoformat(), departure_dt.strftime("%Y-%m-%d %H:%M"), capacity),
    )
    conn.commit()
    return conn.execute("SELECT * FROM trips WHERE id = ?", (cur.lastrowid,)).fetchone()


def get_reserved_count(conn, trip_id):
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM reservations WHERE trip_id = ? AND status = 'RESERVED'",
        (trip_id,),
    ).fetchone()
    return row["c"]


# 추가한 기능(대기자): 해당 회차의 현재 대기자 수를 센다.
def get_waitlist_count(conn, trip_id):
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM reservations WHERE trip_id = ? AND status = 'WAITLIST'",
        (trip_id,),
    ).fetchone()
    return row["c"]


# 추가한 기능(대기자): 이 예약이 대기열에서 몇 번째인지 반환한다(1부터 시작).
# WAITLIST 상태가 아니면 None을 반환한다. 순서는 '먼저 신청한 사람이 먼저' 원칙(FIFO)으로,
# reserved_at이 같으면 id(등록 순서)로 다시 비교해 순위를 매긴다.
def get_waitlist_position(conn, trip_id, reservation_id):
    row = conn.execute(
        "SELECT status, reserved_at FROM reservations WHERE id = ?", (reservation_id,)
    ).fetchone()
    if row is None or row["status"] != "WAITLIST":
        return None
    ahead = conn.execute(
        """SELECT COUNT(*) AS c FROM reservations
           WHERE trip_id = ? AND status = 'WAITLIST'
             AND (reserved_at < ? OR (reserved_at = ? AND id < ?))""",
        (trip_id, row["reserved_at"], row["reserved_at"], reservation_id),
    ).fetchone()
    return ahead["c"] + 1


def get_timetable_for_date(conn, trip_date):
    """
    주어진 날짜에 운행하는 모든 트립을 노선 정보와 함께 반환.
    반환 항목: route, schedule, trip(있으면 생성됨), reserved, remaining, waitlist_count
    """
    schedules = conn.execute(
        """SELECT s.*, r.name AS route_name, r.origin, r.destination, r.via, r.direction
           FROM schedules s JOIN routes r ON s.route_id = r.id
           WHERE s.active = 1
           ORDER BY r.direction, s.departure_time"""
    ).fetchall()

    result = []
    for sched in schedules:
        trip = get_or_create_trip(conn, sched, trip_date)
        if trip is None:
            continue  # 오늘은 운행 없음 (예: 금요일 미운행 시간대, 공휴일)
        reserved = get_reserved_count(conn, trip["id"])
        result.append({
            "trip": trip,
            "schedule": sched,
            "reserved": reserved,
            "remaining": trip["capacity"] - reserved,
            "waitlist_count": get_waitlist_count(conn, trip["id"]),  # 추가한 기능(대기자)
        })
    return result


# ---- 예약 신청 / 취소 -----------------------------------------------------
def create_reservation(conn, trip_id, student_number, name, phone):
    """
    하나의 IMMEDIATE 트랜잭션 안에서:
      - 학생 정지 여부 확인
      - 정원 초과 여부 확인 (초과 시 예약을 거절하는 대신 'WAITLIST'로 등록 — 추가한 기능)
      - 중복 예약(동일 트립, RESERVED/WAITLIST 모두 포함) 확인
      - 중복 예약(동일 학생, 동일 출발일시=동일 시간대, 다른 노선, RESERVED/WAITLIST 모두 포함) 확인
    를 모두 검사한 뒤 예약(또는 대기 등록)을 확정한다. 문제가 있으면 ReservationError를 발생시킨다.
    반환값은 새로 생성된 reservations.id이며, 실제 상태(RESERVED/WAITLIST)는
    get_waitlist_position()으로 조회해 판단할 수 있다.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        trip = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
        if trip is None or trip["status"] != "SCHEDULED":
            raise ReservationError("존재하지 않거나 운행이 취소된 회차입니다.")

        # 출발시각이 이미 지난 트립은 예약 불가
        departure_dt = datetime.strptime(trip["departure_datetime"], "%Y-%m-%d %H:%M")
        if departure_dt <= datetime.now():
            raise ReservationError("이미 출발 시각이 지난 회차는 예약할 수 없습니다.")

        student_id = get_or_create_student(conn, student_number, name, phone)
        student = conn.execute("SELECT * FROM students WHERE id = ?", (student_id,)).fetchone()

        # 정지 여부 확인 (노쇼 누적으로 인한 예약 제한)
        if student["suspended_until"]:
            suspended_until = datetime.strptime(student["suspended_until"], "%Y-%m-%d").date()
            if suspended_until >= date.today():
                raise ReservationError(
                    f"노쇼 누적으로 {student['suspended_until']}까지 예약이 제한되어 있습니다."
                )

        # 정원 확인
        # 수정한 부분(대기자 기능): 예전에는 정원이 다 찼으면 바로 예약을 거절했지만,
        # 이제는 거절하는 대신 'WAITLIST'(대기자) 상태로 등록한다.
        reserved = get_reserved_count(conn, trip_id)
        is_waitlist = reserved >= trip["capacity"]

        # 중복 예약(동일 트립) 확인
        # 수정한 부분(대기자 기능): 이미 RESERVED이거나 WAITLIST로 대기 중인데 또 신청하는 것도 막는다.
        dup_same_trip = conn.execute(
            """SELECT 1 FROM reservations
               WHERE trip_id = ? AND student_id = ? AND status IN ('RESERVED', 'WAITLIST')""",
            (trip_id, student_id),
        ).fetchone()
        if dup_same_trip:
            raise ReservationError("이미 해당 회차를 예약(또는 대기 신청)하셨습니다.")

        # 중복 예약(동일 학생, 동일 시간대 - 다른 노선 포함) 확인
        # 수정한 부분(대기자 기능): 대기자로 걸려 있는 경우도 동일 시간대 중복으로 간주한다.
        dup_same_slot = conn.execute(
            """SELECT 1 FROM reservations res
               JOIN trips t ON res.trip_id = t.id
               WHERE res.student_id = ? AND t.departure_datetime = ?
                 AND res.status IN ('RESERVED', 'WAITLIST')""",
            (student_id, trip["departure_datetime"]),
        ).fetchone()
        if dup_same_slot:
            raise ReservationError("동일 시간대에 이미 예약(또는 대기 신청)된 다른 셔틀이 있습니다.")

        # 버그 수정: reserved_at을 SQLite 기본값(UTC)에 맡기지 않고 명시적으로 로컬 시간으로 저장
        # 추가한 기능(대기자): is_waitlist에 따라 상태를 'WAITLIST' 또는 'RESERVED'로 저장한다.
        new_status = "WAITLIST" if is_waitlist else "RESERVED"
        cur = conn.execute(
            "INSERT INTO reservations (trip_id, student_id, status, reserved_at) VALUES (?, ?, ?, ?)",
            (trip_id, student_id, new_status, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )
        conn.commit()
        return cur.lastrowid
    except Exception:
        conn.rollback()
        raise


def cancel_reservation(conn, reservation_id, student_number):
    """본인 확인(학번 일치) 후 예약을 취소 상태로 변경.
    추가한 기능(대기자): 취소된 예약이 확정(RESERVED) 좌석이었다면, 자리가 하나 비었다는
    뜻이므로 해당 회차의 대기자 중 가장 먼저 신청한 사람을 자동으로 RESERVED로 승격시킨다.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            """SELECT res.*, s.student_number FROM reservations res
               JOIN students s ON res.student_id = s.id
               WHERE res.id = ?""",
            (reservation_id,),
        ).fetchone()
        if row is None:
            raise ReservationError("예약 내역을 찾을 수 없습니다.")
        if row["student_number"] != student_number:
            raise ReservationError("본인 명의의 예약만 취소할 수 있습니다.")
        # 수정한 부분(대기자 기능): 대기자(WAITLIST) 상태도 취소할 수 있어야 한다.
        if row["status"] not in ("RESERVED", "WAITLIST"):
            raise ReservationError("이미 취소되었거나 취소할 수 없는 상태입니다.")

        was_reserved = row["status"] == "RESERVED"  # 추가한 기능(대기자): 좌석이 실제로 비는지 여부

        conn.execute(
            "UPDATE reservations SET status = 'CANCELLED', cancelled_at = ? WHERE id = ?",
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), reservation_id),
        )

        # 추가한 기능(대기자): 확정된 좌석이 취소된 경우에만 대기자를 승격시킨다.
        # (대기자 본인이 대기를 취소한 경우는 애초에 좌석을 차지하지 않았으므로 승격 대상이 아니다.)
        if was_reserved:
            _promote_waitlist(conn, row["trip_id"])

        conn.commit()
    except Exception:
        conn.rollback()
        raise


# 추가한 기능(대기자): 좌석에 여유가 생겼을 때 대기열의 맨 앞사람을 RESERVED로 승격시킨다.
# 승격 후에도 여전히 자리가 남고 대기자가 있으면 자리가 다 찰 때까지 반복한다.
# (반드시 cancel_reservation()처럼 이미 BEGIN IMMEDIATE 트랜잭션이 걸린 상태에서 호출해야 한다.)
def _promote_waitlist(conn, trip_id):
    trip = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
    if trip is None:
        return
    while True:
        reserved = get_reserved_count(conn, trip_id)
        if reserved >= trip["capacity"]:
            break  # 더 이상 빈자리 없음
        next_in_line = conn.execute(
            """SELECT * FROM reservations
               WHERE trip_id = ? AND status = 'WAITLIST'
               ORDER BY reserved_at ASC, id ASC
               LIMIT 1""",
            (trip_id,),
        ).fetchone()
        if next_in_line is None:
            break  # 대기자 없음
        conn.execute(
            "UPDATE reservations SET status = 'RESERVED' WHERE id = ?",
            (next_in_line["id"],),
        )


def check_in(conn, reservation_id):
    """탑승 체크인(기사/관리자 또는 학생 본인이 탑승 직전 버튼으로 처리)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM reservations WHERE id = ?", (reservation_id,)).fetchone()
        if row is None or row["status"] != "RESERVED":
            raise ReservationError("체크인할 수 없는 예약입니다.")
        conn.execute(
            "UPDATE reservations SET checked_in_at = ? WHERE id = ?",
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), reservation_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


# ---- 노쇼 처리 ------------------------------------------------------------
def process_no_shows(conn):
    """
    출발시각 + NO_SHOW_GRACE_MINUTES 가 지났는데도 체크인하지 않은 RESERVED 예약을
    NO_SHOW로 전환하고, 학생의 누적 노쇼 횟수를 증가시킨다.
    임계치(NO_SHOW_THRESHOLD)를 넘으면 SUSPENSION_DAYS 동안 예약을 정지시킨다.
    매 요청마다 가볍게 호출해도 되도록 조건에 맞는 건만 처리한다.

    추가한 기능(대기자): 버스가 이미 출발해버린 회차에 아직 WAITLIST로 남아있는 예약은
    더 이상 승격될 기회가 없으므로(자리가 나도 태울 수 없음) 함께 CANCELLED로 자동 정리한다.
    """
    cutoff = datetime.now() - timedelta(minutes=NO_SHOW_GRACE_MINUTES)
    cutoff_str = cutoff.strftime("%Y-%m-%d %H:%M")

    targets = conn.execute(
        """SELECT res.id AS reservation_id, res.student_id
           FROM reservations res
           JOIN trips t ON res.trip_id = t.id
           WHERE res.status = 'RESERVED'
             AND res.checked_in_at IS NULL
             AND t.departure_datetime <= ?""",
        (cutoff_str,),
    ).fetchall()

    for row in targets:
        conn.execute(
            "UPDATE reservations SET status = 'NO_SHOW' WHERE id = ?",
            (row["reservation_id"],),
        )
        conn.execute(
            "UPDATE students SET no_show_count = no_show_count + 1 WHERE id = ?",
            (row["student_id"],),
        )
        student = conn.execute(
            "SELECT * FROM students WHERE id = ?", (row["student_id"],)
        ).fetchone()
        if student["no_show_count"] >= NO_SHOW_THRESHOLD:
            suspended_until = (date.today() + timedelta(days=SUSPENSION_DAYS)).isoformat()
            conn.execute(
                "UPDATE students SET suspended_until = ? WHERE id = ?",
                (suspended_until, student["id"]),
            )

    # 추가한 기능(대기자): 출발이 지난 회차의 잔여 대기자를 자동 정리 (학생 귀책이 아니므로 no_show_count는 증가시키지 않음)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    stale_waitlist = conn.execute(
        """SELECT res.id AS reservation_id
           FROM reservations res
           JOIN trips t ON res.trip_id = t.id
           WHERE res.status = 'WAITLIST' AND t.departure_datetime <= ?""",
        (now_str,),
    ).fetchall()
    for row in stale_waitlist:
        conn.execute(
            "UPDATE reservations SET status = 'CANCELLED', cancelled_at = ? WHERE id = ?",
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), row["reservation_id"]),
        )

    if targets or stale_waitlist:
        conn.commit()


def get_reservations_for_student(conn, student_number):
    return conn.execute(
        """SELECT res.*, t.trip_date, t.departure_datetime, t.capacity,
                  r.name AS route_name, r.direction, s.departure_time, s.via_time
           FROM reservations res
           JOIN trips t ON res.trip_id = t.id
           JOIN schedules s ON t.schedule_id = s.id
           JOIN routes r ON s.route_id = r.id
           JOIN students st ON res.student_id = st.id
           WHERE st.student_number = ?
           ORDER BY t.departure_datetime DESC""",
        (student_number,),
    ).fetchall()
