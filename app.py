# -*- coding: utf-8 -*-
"""
app.py
-------
셔틀버스 예약 시스템 Flask 진입점.

흐름: 브라우저 요청 -> 라우트 함수 -> db.py의 비즈니스 로직 호출(SQLite 트랜잭션)
      -> 결과를 Jinja2 템플릿에 전달 -> HTML 렌더링 -> 브라우저 응답
"""

from flask import Flask, render_template, request, redirect, url_for, flash, session
from datetime import datetime, date, timedelta
import os
import re  # 학번/전화번호 형식(자릿수) 검증을 위해 사용

import db

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-key-change-in-production")  # 배포할 때는 환경변수 SECRET_KEY 로

# 학번은 숫자 7자리, 전화번호는 '-' 없이 숫자 11자리, 전화번호 뒷자리는 숫자 4자리만 허용
STUDENT_NUMBER_RE = re.compile(r"^\d{7}$")
PHONE_RE = re.compile(r"^\d{11}$")
PHONE_LAST4_RE = re.compile(r"^\d{4}$")


def get_selected_date():
    """?date=YYYY-MM-DD 쿼리스트링을 파싱. 없거나 잘못되면 오늘 날짜."""
    date_str = request.args.get("date")
    if date_str:
        try:
            return datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            pass
    return date.today()


@app.before_request
def run_no_show_batch():
    """
    별도의 스케줄러 없이도 노쇼 정책이 동작하도록,
    매 요청마다 가볍게 지난 회차의 미체크인 예약을 노쇼 처리한다.
    (대기자 기능) 버스가 출발해버린 회차의 잔여 대기자 정리도 여기서 함께 처리된다.
    """
    conn = db.get_db()
    try:
        db.process_no_shows(conn)
    finally:
        conn.close()


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/timetable")
def timetable():
    selected_date = get_selected_date()
    conn = db.get_db()
    try:
        rows = db.get_timetable_for_date(conn, selected_date)
        holiday_name = db.get_school_holiday_name(selected_date)
    finally:
        conn.close()

    to_school = [r for r in rows if r["schedule"]["direction"] == "TO_SCHOOL"]
    from_school = [r for r in rows if r["schedule"]["direction"] == "FROM_SCHOOL"]

    weekday_names = ["월", "화", "수", "목", "금", "토", "일"]
    return render_template(
        "timetable.html",
        selected_date=selected_date,
        weekday_name=weekday_names[selected_date.weekday()],
        holiday_name=holiday_name,
        to_school=to_school,
        from_school=from_school,
        prev_date=(selected_date - timedelta(days=1)).isoformat(),
        next_date=(selected_date + timedelta(days=1)).isoformat(),
    )


@app.route("/reserve/<int:trip_id>", methods=["GET", "POST"])
def reserve(trip_id):
    conn = db.get_db()
    try:
        trip = conn.execute(
            """SELECT t.*, s.departure_time, s.via_time, r.name AS route_name,
                      r.origin, r.destination, r.via, r.direction
               FROM trips t
               JOIN schedules s ON t.schedule_id = s.id
               JOIN routes r ON s.route_id = r.id
               WHERE t.id = ?""",
            (trip_id,),
        ).fetchone()

        if trip is None:
            flash("존재하지 않는 회차입니다.", "error")
            return redirect(url_for("timetable"))

        reserved = db.get_reserved_count(conn, trip_id)
        remaining = trip["capacity"] - reserved

        if request.method == "POST":
            student_number = request.form.get("student_number", "").strip()
            name = request.form.get("name", "").strip()
            phone = request.form.get("phone", "").strip()

            if not student_number or not name or not phone:
                flash("학번, 이름, 전화번호를 모두 입력해 주세요.", "error")
                return render_template("reserve.html", trip=trip, remaining=remaining)

            if not STUDENT_NUMBER_RE.match(student_number):
                flash("학번은 숫자 7자리로 입력해 주세요. (예: 1234567)", "error")
                return render_template("reserve.html", trip=trip, remaining=remaining)
            if not PHONE_RE.match(phone):
                flash("전화번호는 '-' 없이 숫자 11자리로 입력해 주세요. (예: 01012345678)", "error")
                return render_template("reserve.html", trip=trip, remaining=remaining)

            try:
                reservation_id = db.create_reservation(conn, trip_id, student_number, name, phone)
            except db.ReservationError as e:
                flash(str(e), "error")
                return render_template("reserve.html", trip=trip, remaining=remaining)

            # 예약 신청 화면에서 이미 전화번호 11자리 전체를 입력받았으므로
            # (뒷자리 4자리보다 더 엄격한 확인) 예약 성공 시점에 바로 verified_student를
            # 세션에 기록한다.
            session["verified_student"] = student_number

            # 추가한 기능(대기자): 정원이 다 찼으면 create_reservation()이 WAITLIST로
            # 등록해주므로, 방금 만든 예약이 대기자인지 확인해서 안내 문구를 다르게 보여준다.
            position = db.get_waitlist_position(conn, trip_id, reservation_id)
            if position is not None:
                flash(
                    f"정원이 마감되어 대기자로 등록되었습니다. 현재 대기 순번: {position}번째. "
                    "취소가 발생하면 대기 순서대로 자동으로 예약이 확정됩니다.",
                    "success",
                )
            else:
                flash("예약이 완료되었습니다.", "success")
            return redirect(url_for("my_reservations", student_number=student_number))

        return render_template("reserve.html", trip=trip, remaining=remaining)
    finally:
        conn.close()


@app.route("/my", methods=["GET", "POST"])
def my_reservations_lookup():
    """학번 + 전화번호 뒷자리로 본인 확인 후 내 예약 조회 페이지로 이동."""
    if request.method == "POST":
        student_number = request.form.get("student_number", "").strip()
        phone_last4 = request.form.get("phone_last4", "").strip()

        if not student_number or not phone_last4:
            flash("학번과 전화번호 뒷자리 4자리를 모두 입력해 주세요.", "error")
            return render_template("my_lookup.html")

        if not STUDENT_NUMBER_RE.match(student_number):
            flash("학번은 숫자 7자리로 입력해 주세요.", "error")
            return render_template("my_lookup.html")
        if not PHONE_LAST4_RE.match(phone_last4):
            flash("전화번호 뒷자리는 숫자 4자리로 입력해 주세요.", "error")
            return render_template("my_lookup.html")

        conn = db.get_db()
        try:
            student = db.get_student_by_number(conn, student_number)
        finally:
            conn.close()

        if student is None or student["phone"][-4:] != phone_last4:
            flash("학번 또는 전화번호 뒷자리가 일치하지 않습니다.", "error")
            return render_template("my_lookup.html")

        session["verified_student"] = student_number
        return redirect(url_for("my_reservations", student_number=student_number))
    return render_template("my_lookup.html")


@app.route("/my/<student_number>")
def my_reservations(student_number):
    if session.get("verified_student") != student_number:
        flash("본인 확인이 필요합니다. 학번과 전화번호 뒷자리를 입력해 주세요.", "error")
        return redirect(url_for("my_reservations_lookup"))

    conn = db.get_db()
    try:
        reservations = db.get_reservations_for_student(conn, student_number)
        # 추가한 기능(대기자): sqlite3.Row는 항목 추가가 안 되므로 dict로 변환한 뒤
        # WAITLIST 상태인 예약에 한해 대기 순번을 계산해 넣어준다.
        reservations = [dict(r) for r in reservations]
        for r in reservations:
            if r["status"] == "WAITLIST":
                r["waitlist_position"] = db.get_waitlist_position(conn, r["trip_id"], r["id"])
        student = db.get_student_by_number(conn, student_number)
    finally:
        conn.close()
    return render_template(
        "my_reservations.html",
        reservations=reservations,
        student=student,
        student_number=student_number,
    )


@app.route("/cancel/<int:reservation_id>", methods=["POST"])
def cancel(reservation_id):
    student_number = request.form.get("student_number", "").strip()

    if session.get("verified_student") != student_number:
        flash("본인 확인이 필요합니다. 학번과 전화번호 뒷자리를 다시 입력해 주세요.", "error")
        return redirect(url_for("my_reservations_lookup"))

    conn = db.get_db()
    try:
        try:
            db.cancel_reservation(conn, reservation_id, student_number)
            flash("예약이 취소되었습니다.", "success")
        except db.ReservationError as e:
            flash(str(e), "error")
    finally:
        conn.close()
    return redirect(url_for("my_reservations", student_number=student_number))


@app.route("/checkin/<int:reservation_id>", methods=["POST"])
def checkin(reservation_id):
    """탑승 체크인 (학생 본인이 승차 시 누르거나, 추후 기사/관리자용 화면에서 사용)."""
    student_number = request.form.get("student_number", "").strip()

    if session.get("verified_student") != student_number:
        flash("본인 확인이 필요합니다. 학번과 전화번호 뒷자리를 다시 입력해 주세요.", "error")
        return redirect(url_for("my_reservations_lookup"))

    conn = db.get_db()
    try:
        try:
            db.check_in(conn, reservation_id)
            flash("체크인이 완료되었습니다. 즐거운 탑승 되세요!", "success")
        except db.ReservationError as e:
            flash(str(e), "error")
    finally:
        conn.close()
    return redirect(url_for("my_reservations", student_number=student_number))


if __name__ == "__main__":
    db.init_db()
    app.run(debug=True, host="0.0.0.0", port=5000)
