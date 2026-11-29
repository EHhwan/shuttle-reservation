# -*- coding: utf-8 -*-
"""
seed.py
--------
'무료 셔틀버스 정보.txt' 및 학교 홈페이지(버스시간표) 데이터를 바탕으로
routes / schedules 테이블 초기 데이터를 입력한다.
"""

from db import get_db, init_db

ROUTES = [
    ("dobongsan_to_school", "도봉산역 -> 학교", "도봉산역", "학교", None, "TO_SCHOOL"),
    ("school_to_dobongsan", "학교 -> 도봉산역", "학교", "도봉산역", None, "FROM_SCHOOL"),
    ("yangju_to_school", "양주역 -> 학교", "양주역", "학교", "덕현초교, 덕고개", "TO_SCHOOL"),
    ("school_to_yangju", "학교 -> 양주역", "학교", "양주역", "덕현초교, 덕고개", "FROM_SCHOOL"),
    ("uijeongbu_to_school", "의정부 중앙역 -> 학교", "의정부 중앙역", "학교", "의정부 제일교회 맞은편", "TO_SCHOOL"),
    ("school_to_uijeongbu", "학교 -> 의정부 중앙역", "학교", "의정부 중앙역", "의정부 제일교회 맞은편", "FROM_SCHOOL"),
]

SCHEDULES = [
    ("dobongsan_to_school", "08:50", None, 4, 4, 4, 4, 1),
    ("dobongsan_to_school", "09:50", None, 3, 3, 3, 3, 0),
    ("dobongsan_to_school", "10:50", None, 2, 2, 2, 2, 0),
    ("school_to_dobongsan", "16:30", None, 2, 2, 1, 1, 0),
    ("school_to_dobongsan", "17:30", None, 2, 2, 1, 1, 1),
    ("school_to_dobongsan", "18:30", None, 1, 1, 1, 1, 0),
    ("yangju_to_school", "08:00", "08:05", 1, 1, 1, 1, 0),
    ("yangju_to_school", "08:45", "08:50", 0, 0, 0, 0, 1),
    ("yangju_to_school", "08:50", "08:55", 1, 1, 1, 1, 0),
    ("yangju_to_school", "09:10", "09:15", 1, 1, 1, 1, 0),
    ("yangju_to_school", "09:40", "09:45", 0, 0, 0, 0, 1),
    ("yangju_to_school", "09:50", "09:55", 1, 1, 1, 1, 0),
    ("yangju_to_school", "10:30", "10:35", 1, 1, 1, 1, 0),
    ("yangju_to_school", "11:10", "11:15", 1, 1, 1, 1, 0),
    ("school_to_yangju", "13:30", None, 1, 1, 1, 1, 0),
    ("school_to_yangju", "14:00", None, 1, 1, 1, 1, 0),
    ("school_to_yangju", "14:30", None, 1, 1, 1, 1, 0),
    ("school_to_yangju", "15:30", None, 1, 1, 1, 1, 0),
    ("school_to_yangju", "16:10", None, 1, 1, 1, 1, 0),
    ("school_to_yangju", "17:00", None, 1, 1, 1, 1, 0),
    ("school_to_yangju", "17:40", None, 0, 0, 0, 0, 1),
    ("school_to_yangju", "17:45", None, 1, 1, 1, 1, 0),
    ("school_to_yangju", "18:30", None, 1, 1, 1, 1, 1),
    ("uijeongbu_to_school", "08:50", "08:55", 1, 1, 1, 1, 0),
    ("uijeongbu_to_school", "09:50", "09:55", 1, 1, 1, 1, 0),
    ("school_to_uijeongbu", "14:00", "14:10", 1, 1, 1, 1, 0),
    ("school_to_uijeongbu", "15:00", "15:10", 1, 1, 1, 1, 0),
]


def seed():
    init_db()
    conn = get_db()
    conn.execute("DELETE FROM reservations")
    conn.execute("DELETE FROM trips")
    conn.execute("DELETE FROM schedules")
    conn.execute("DELETE FROM routes")
    conn.commit()

    route_ids = {}
    for key, name, origin, destination, via, direction in ROUTES:
        cur = conn.execute(
            "INSERT INTO routes (name, origin, destination, via, direction) VALUES (?, ?, ?, ?, ?)",
            (name, origin, destination, via, direction),
        )
        route_ids[key] = cur.lastrowid

    for route_key, dep_time, via_time, mon, tue, wed, thu, fri in SCHEDULES:
        conn.execute(
            """INSERT INTO schedules
               (route_id, departure_time, via_time, mon_buses, tue_buses, wed_buses, thu_buses, fri_buses)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (route_ids[route_key], dep_time, via_time, mon, tue, wed, thu, fri),
        )

    conn.commit()
    conn.close()
    print("초기 데이터(노선/스케줄) 입력 완료.")


if __name__ == "__main__":
    seed()
