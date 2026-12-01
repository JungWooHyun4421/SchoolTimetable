from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from app.attendance import get_class_day_attendance, validate_date_str
from app.config import DAYS, DEFAULT_DB_PATH, SchoolConfig
from app.database import get_connection, init_db
from app.parser import normalize_class_code


def list_all_students_brief(
    db_path: Path = DEFAULT_DB_PATH,
) -> list[dict[str, Any]]:
    """관리자 시간표 수정 탭용 전교생 경량 목록(학번·학급·이름·담임)을 반환한다."""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT s.student_id,
                   s.class_code,
                   s.grade,
                   s.class_no,
                   s.name,
                   c.display_name AS class_display_name,
                   c.homeroom_teacher
            FROM students s
            JOIN classes c ON c.class_code = s.class_code
            ORDER BY s.grade ASC, s.class_no ASC, s.number_in_class ASC, s.student_id ASC;
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_admin_overall_counts(
    db_path: Path = DEFAULT_DB_PATH,
    att_date: str = "",
    day: str = "월",
    config: SchoolConfig | None = None,
) -> dict[str, int]:
    """전교생 총원 및 해당 요일 출석 학생 수만 초경량 집계한다."""
    cfg = config or SchoolConfig()
    valid_date = validate_date_str(att_date)
    if day not in DAYS:
        raise ValueError(f"유효하지 않은 요일입니다: {day}")
    day_period_codes = [f"{day}{p}" for p in cfg.period_numbers]
    placeholders = ",".join("?" for _ in day_period_codes)

    conn = get_connection(db_path)
    try:
        total_students = conn.execute("SELECT COUNT(*) FROM students;").fetchone()[0]
        day_attended = conn.execute(
            f"""
            SELECT COUNT(DISTINCT a.student_id)
            FROM attendance a
            JOIN enrollments e
              ON e.student_id = a.student_id
             AND e.period_code = a.period_code
            WHERE a.att_date = ?
              AND a.period_code IN ({placeholders})
              AND a.status = '출석';
            """,
            [valid_date, *day_period_codes],
        ).fetchone()[0]
        return {
            "total_students": int(total_students),
            "day_attended_count": int(day_attended),
        }
    finally:
        conn.close()


def get_admin_snapshot(
    db_path: Path = DEFAULT_DB_PATH,
    att_date: str = "",
    day: str = "월",
    class_code: str = "",
    config: SchoolConfig | None = None,
    grade_filter: int | None = None,
) -> dict[str, Any]:
    """관리자용 선택 반 일일 출석표 및 전교 학생별 일일 시간표·출석 현황을 반환한다."""
    cfg = config or SchoolConfig()
    valid_date = validate_date_str(att_date)
    if day not in DAYS:
        raise ValueError(f"유효하지 않은 요일입니다: {day}")

    class_day = get_class_day_attendance(
        db_path,
        class_code=class_code,
        att_date=valid_date,
        day=day,
        config=cfg,
    )
    day_period_codes = [f"{day}{p}" for p in cfg.period_numbers]

    conn = get_connection(db_path)
    try:
        if grade_filter is not None and grade_filter > 0:
            student_rows = conn.execute(
                """
                SELECT s.student_id,
                       s.class_code,
                       s.grade,
                       s.class_no,
                       s.number_in_class,
                       s.name,
                       c.display_name AS class_display_name,
                       c.homeroom_teacher
                FROM students s
                JOIN classes c ON c.class_code = s.class_code
                WHERE s.grade = ?
                ORDER BY s.grade ASC, s.class_no ASC, s.number_in_class ASC, s.student_id ASC;
                """,
                (grade_filter,),
            ).fetchall()
        else:
            student_rows = conn.execute(
                """
                SELECT s.student_id,
                       s.class_code,
                       s.grade,
                       s.class_no,
                       s.number_in_class,
                       s.name,
                       c.display_name AS class_display_name,
                       c.homeroom_teacher
                FROM students s
                JOIN classes c ON c.class_code = s.class_code
                ORDER BY s.grade ASC, s.class_no ASC, s.number_in_class ASC, s.student_id ASC;
                """
            ).fetchall()

        placeholders = ",".join("?" for _ in day_period_codes)
        enrollment_rows = conn.execute(
            f"""
            SELECT e.student_id,
                   e.period_code,
                   l.period_no,
                   l.subject,
                   l.room_code
            FROM enrollments e
            JOIN lessons l ON l.id = e.lesson_id
            WHERE e.period_code IN ({placeholders});
            """,
            day_period_codes,
        ).fetchall()

        att_rows = conn.execute(
            f"""
            SELECT student_id, period_code, status
            FROM attendance
            WHERE att_date = ?
              AND period_code IN ({placeholders});
            """,
            [valid_date, *day_period_codes],
        ).fetchall()
    finally:
        conn.close()

    enroll_map: dict[tuple[str, str], dict[str, Any]] = {
        (r["student_id"], r["period_code"]): dict(r) for r in enrollment_rows
    }
    checked_set: set[tuple[str, str]] = {
        (r["student_id"], r["period_code"])
        for r in att_rows
        if r["status"] == "출석"
    }

    students_status: list[dict[str, Any]] = []
    overall_day_attended = 0

    for s_row in student_rows:
        sid = s_row["student_id"]
        day_present = 0
        period_cells: list[dict[str, Any]] = []
        search_tokens: list[str] = [
            sid,
            s_row["name"],
            s_row["class_display_name"],
            s_row["homeroom_teacher"],
        ]

        for p_no in cfg.period_numbers:
            p_c = f"{day}{p_no}"
            enr = enroll_map.get((sid, p_c))
            is_chk = (sid, p_c) in checked_set if enr else False
            if enr is not None:
                if is_chk:
                    day_present += 1
                search_tokens.append(enr["subject"])
                search_tokens.append(enr["room_code"])
            period_cells.append(
                {
                    "period_no": p_no,
                    "period_code": p_c,
                    "has_lesson": enr is not None,
                    "subject": enr["subject"] if enr else "",
                    "room_code": enr["room_code"] if enr else "",
                    "checked": is_chk,
                }
            )

        if day_present > 0:
            overall_day_attended += 1

        students_status.append(
            {
                "student_id": sid,
                "class_code": s_row["class_code"],
                "grade": s_row["grade"],
                "class_no": s_row["class_no"],
                "class_display_name": s_row["class_display_name"],
                "name": s_row["name"],
                "homeroom_teacher": s_row["homeroom_teacher"],
                "any_checked": day_present > 0,
                "search_text": " ".join(search_tokens),
                "periods": period_cells,
            }
        )

    return {
        "att_date": valid_date,
        "day": day,
        "lunch_after_period": cfg.lunch_after_period,
        "class_day": class_day,
        "overall": {
            "total_students": len(students_status),
            "day_attended_count": overall_day_attended,
        },
        "students": students_status,
    }


def get_student_timetable_editor_data(
    db_path: Path = DEFAULT_DB_PATH,
    student_id: str = "",
    config: SchoolConfig | None = None,
) -> dict[str, Any]:
    """관리자 시간표 수정 탭용: 특정 학생의 주간 시간표 그리드와 교시별 선택 가능한 개설 과목 목록을 반환한다."""
    cfg = config or SchoolConfig()
    conn = get_connection(db_path)
    try:
        st_row = conn.execute(
            """
            SELECT s.student_id,
                   s.class_code,
                   s.grade,
                   s.class_no,
                   s.number_in_class,
                   s.name,
                   c.display_name AS class_display_name,
                   c.room_code AS homeroom_code,
                   c.homeroom_teacher
            FROM students s
            JOIN classes c ON c.class_code = s.class_code
            WHERE s.student_id = ?;
            """,
            (student_id,),
        ).fetchone()
        if st_row is None:
            raise LookupError(f"존재하지 않는 학번입니다: {student_id}")

        student_info = dict(st_row)
        homeroom_code = student_info["homeroom_code"]

        enrollment_rows = conn.execute(
            """
            SELECT e.period_code,
                   l.id AS lesson_id,
                   l.day,
                   l.period_no,
                   l.subject,
                   l.room_code,
                   l.teacher_name,
                   l.category
            FROM enrollments e
            JOIN lessons l ON l.id = e.lesson_id
            WHERE e.student_id = ?;
            """,
            (student_id,),
        ).fetchall()

        cell_map: dict[tuple[int, str], dict[str, Any]] = {}
        for row in enrollment_rows:
            norm_room, _, _ = normalize_class_code(row["room_code"])
            cell_map[(row["period_no"], row["day"])] = {
                "lesson_id": row["lesson_id"],
                "period_code": row["period_code"],
                "subject": row["subject"],
                "room_code": row["room_code"],
                "teacher_name": row["teacher_name"],
                "category": row["category"],
                "is_moving": (norm_room or row["room_code"]) != homeroom_code,
            }

        rows = [
            {
                "period_no": p_no,
                "cells": {day: cell_map.get((p_no, day)) for day in cfg.days},
            }
            for p_no in cfg.period_numbers
        ]

        lesson_rows = conn.execute(
            """
            SELECT id AS lesson_id,
                   period_code,
                   subject,
                   room_code,
                   teacher_name,
                   category,
                   student_count
            FROM lessons
            ORDER BY period_order ASC, room_code ASC, subject ASC;
            """
        ).fetchall()

        options_by_period: dict[str, list[dict[str, Any]]] = {
            code: [] for code in cfg.all_period_codes
        }
        for l_row in lesson_rows:
            options_by_period.setdefault(l_row["period_code"], []).append(dict(l_row))

        return {
            "student": student_info,
            "days": list(cfg.days),
            "period_numbers": list(cfg.period_numbers),
            "period_schedule": {
                str(k): list(v) for k, v in cfg.period_schedule.items()
            },
            "lunch_after_period": cfg.lunch_after_period,
            "lunch_schedule": list(cfg.lunch_schedule),
            "rows": rows,
            "options_by_period": options_by_period,
        }
    finally:
        conn.close()


def update_student_period_enrollment(
    db_path: Path = DEFAULT_DB_PATH,
    student_id: str = "",
    period_code: str = "",
    lesson_id: int = 0,
    config: SchoolConfig | None = None,
) -> dict[str, Any]:
    """특정 학생의 지정 교시 수강 과목·교실·담당교사를 즉시 변경하고 인원수 및 오버라이드를 갱신한다."""
    cfg = config or SchoolConfig()
    if period_code not in cfg.all_period_codes:
        raise ValueError(f"유효하지 않은 교시 코드입니다: {period_code}")

    init_db(db_path)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conn = get_connection(db_path)
    try:
        st_row = conn.execute(
            "SELECT student_id, class_code, name FROM students WHERE student_id = ?;",
            (student_id,),
        ).fetchone()
        if st_row is None:
            raise LookupError(f"존재하지 않는 학번입니다: {student_id}")

        new_lesson = conn.execute(
            """
            SELECT id, day, period_no, period_code, subject, room_code, teacher_name, category
            FROM lessons
            WHERE id = ?;
            """,
            (lesson_id,),
        ).fetchone()
        if new_lesson is None:
            raise LookupError(f"존재하지 않는 수업 ID입니다: {lesson_id}")

        if new_lesson["period_code"] != period_code:
            raise ValueError(
                f"선택한 수업({new_lesson['period_code']})이 변경 대상 교시({period_code})와 일치하지 않습니다."
            )

        old_lesson = conn.execute(
            """
            SELECT l.id, l.subject, l.room_code, l.teacher_name
            FROM enrollments e
            JOIN lessons l ON l.id = e.lesson_id
            WHERE e.student_id = ? AND e.period_code = ?;
            """,
            (student_id, period_code),
        ).fetchone()

        with conn:
            conn.execute(
                """
                INSERT INTO enrollments (student_id, period_code, lesson_id)
                VALUES (?, ?, ?)
                ON CONFLICT(student_id, period_code) DO UPDATE SET lesson_id = excluded.lesson_id;
                """,
                (student_id, period_code, lesson_id),
            )

            conn.execute(
                """
                INSERT INTO enrollment_overrides (student_id, period_code, subject, room_code, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(student_id, period_code) DO UPDATE SET
                    subject = excluded.subject,
                    room_code = excluded.room_code,
                    updated_at = excluded.updated_at;
                """,
                (
                    student_id,
                    period_code,
                    new_lesson["subject"],
                    new_lesson["room_code"],
                    now_str,
                ),
            )

            affected_ids = {lesson_id}
            if old_lesson is not None:
                affected_ids.add(old_lesson["id"])

            for lid in affected_ids:
                conn.execute(
                    """
                    UPDATE lessons
                    SET student_count = (
                        SELECT COUNT(*) FROM enrollments WHERE lesson_id = ?
                    )
                    WHERE id = ?;
                    """,
                    (lid, lid),
                )

        return {
            "student_id": student_id,
            "student_name": st_row["name"],
            "class_code": st_row["class_code"],
            "period_code": period_code,
            "day": new_lesson["day"],
            "period_no": new_lesson["period_no"],
            "old_lesson_id": old_lesson["id"] if old_lesson else None,
            "old_subject": old_lesson["subject"] if old_lesson else "",
            "old_room_code": old_lesson["room_code"] if old_lesson else "",
            "old_teacher_name": old_lesson["teacher_name"] if old_lesson else "",
            "lesson": {
                "lesson_id": new_lesson["id"],
                "period_code": period_code,
                "subject": new_lesson["subject"],
                "room_code": new_lesson["room_code"],
                "teacher_name": new_lesson["teacher_name"],
                "category": new_lesson["category"],
            },
        }
    finally:
        conn.close()
