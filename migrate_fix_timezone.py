# -*- coding: utf-8 -*-
"""
migrate_fix_timezone.py
-------------------------
[1회성 마이그레이션] db.py 수정 이전에 SQLite의 DEFAULT CURRENT_TIMESTAMP(UTC 기준)로
잘못 저장된 students.created_at, reservations.reserved_at 값을
로컬 시간(KST, UTC+9)으로 보정한다. 반드시 한 번만 실행할 것.
"""

import sqlite3
from datetime import datetime, timedelta

DB_PATH = "shuttle.db"
OFFSET_HOURS = 9  # UTC -> KST


def fix_table(conn, table, column):
    rows = conn.execute(f"SELECT id, {column} FROM {table} WHERE {column} IS NOT NULL").fetchall()
    fixed = 0
    for row_id, value in rows:
        dt = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
        new_value = (dt + timedelta(hours=OFFSET_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(f"UPDATE {table} SET {column} = ? WHERE id = ?", (new_value, row_id))
        fixed += 1
    return fixed


def main():
    conn = sqlite3.connect(DB_PATH)
    n1 = fix_table(conn, "students", "created_at")
    n2 = fix_table(conn, "reservations", "reserved_at")
    conn.commit()
    conn.close()
    print(f"students.created_at {n1}건, reservations.reserved_at {n2}건 보정 완료 (+{OFFSET_HOURS}시간).")


if __name__ == "__main__":
    confirm = input("이 스크립트는 한 번만 실행해야 합니다. 계속하시겠습니까? (yes 입력): ")
    if confirm.strip().lower() == "yes":
        main()
    else:
        print("취소되었습니다.")
