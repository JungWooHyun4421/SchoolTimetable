from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config import DEFAULT_DB_PATH, SchoolConfig
from app.database import get_connection
from app.parser import normalize_class_code


def list_classes(db_path: Path = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT class_code, grade, class_no, display_name, room_code, homeroom_teacher, student_count
            FROM classes
            ORDER BY grade ASC, class_no ASC, class_code ASC;
            """
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def _fetch_class_info(conn, class_code: str) -> dict[str, Any]:
    norm_code, _, _ = normalize_class_code(class_code)
    target = norm_code or (class_code or "").strip()
    row = conn.execute(
        """
        SELECT class_code, grade, class_no, display_name, room_code, homeroom_teacher, student_count
        FROM classes
        WHERE class_code = ?;
        """,
        (target,),
    ).fetchone()
    if row is None:
        raise LookupError(f"존재하지 않는 학반입니다: {class_code}")
    return dict(row)


def get_class_timetable(
    db_path: Path = DEFAULT_DB_PATH,
    class_code: str = "",
    config: SchoolConfig | None = None,
) -> dict[str, Any]:
    """특정 반 전체 학생의 주간/요일별 이동수업 시간표 데이터를 반환한다."""
    cfg = config or SchoolConfig()
    conn = get_connection(db_path)
    try:
        class_info = _fetch_class_info(conn, class_code)
        actual_code = class_info["class_code"]
        homeroom_code = class_info["room_code"]

        student_rows = conn.execute(
            """
            SELECT student_id, class_code, grade, class_no, number_in_class, name
            FROM students
            WHERE class_code = ?
            ORDER BY number_in_class ASC, student_id ASC;
            """,
            (actual_code,),
        ).fetchall()

        enrollment_rows = conn.execute(
            """
            SELECT e.student_id,
                   e.period_code,
                   l.id AS lesson_id,
                   l.subject,
                   l.room_code,
                   l.teacher_name,
                   l.category
            FROM enrollments e
            JOIN lessons l ON l.id = e.lesson_id
            JOIN students s ON s.student_id = e.student_id
            WHERE s.class_code = ?;
            """,
            (actual_code,),
        ).fetchall()

        all_periods = cfg.all_period_codes
        schedule_by_student: dict[str, dict[str, dict[str, Any] | None]] = {
            row["student_id"]: {code: None for code in all_periods}
            for row in student_rows
        }

        for row in enrollment_rows:
            norm_room, _, _ = normalize_class_code(row["room_code"])
            is_moving = (norm_room or row["room_code"]) != homeroom_code
            schedule_by_student[row["student_id"]][row["period_code"]] = {
                "lesson_id": row["lesson_id"],
                "subject": row["subject"],
                "room_code": row["room_code"],
                "teacher_name": row["teacher_name"],
                "category": row["category"],
                "is_moving": is_moving,
            }

        students = [
            {
                "student_id": row["student_id"],
                "class_code": row["class_code"],
                "grade": row["grade"],
                "class_no": row["class_no"],
                "number_in_class": row["number_in_class"],
                "name": row["name"],
                "schedule": schedule_by_student[row["student_id"]],
            }
            for row in student_rows
        ]

        return {
            "class_info": class_info,
            "days": list(cfg.days),
            "period_numbers": list(cfg.period_numbers),
            "all_periods": list(all_periods),
            "students": students,
        }
    finally:
        conn.close()


def get_class_period_distribution(
    db_path: Path = DEFAULT_DB_PATH,
    class_code: str = "",
    period_code: str = "월1",
    config: SchoolConfig | None = None,
) -> dict[str, Any]:
    """특정 반 학생들이 지정된 요일·교시에 어느 교실·과목으로 이동하는지 그룹화해 반환한다."""
    cfg = config or SchoolConfig()
    if period_code not in cfg.all_period_codes:
        raise LookupError(f"유효하지 않은 교시 코드입니다: {period_code}")

    conn = get_connection(db_path)
    try:
        class_info = _fetch_class_info(conn, class_code)
        actual_code = class_info["class_code"]
        homeroom_code = class_info["room_code"]

        rows = conn.execute(
            """
            SELECT s.student_id,
                   s.number_in_class,
                   s.name,
                   l.id AS lesson_id,
                   l.subject,
                   l.room_code,
                   l.teacher_name,
                   l.category
            FROM students s
            LEFT JOIN enrollments e
              ON e.student_id = s.student_id AND e.period_code = ?
            LEFT JOIN lessons l ON l.id = e.lesson_id
            WHERE s.class_code = ?
            ORDER BY s.number_in_class ASC, s.student_id ASC;
            """,
            (period_code, actual_code),
        ).fetchall()

        groups_map: dict[tuple[str, str, str], dict[str, Any]] = {}
        unassigned: list[dict[str, Any]] = []

        for row in rows:
            st_item = {
                "student_id": row["student_id"],
                "number_in_class": row["number_in_class"],
                "name": row["name"],
            }
            if row["lesson_id"] is None:
                unassigned.append(st_item)
                continue

            norm_room, _, _ = normalize_class_code(row["room_code"])
            key = (row["room_code"], row["subject"], row["teacher_name"])
            if key not in groups_map:
                groups_map[key] = {
                    "lesson_id": row["lesson_id"],
                    "room_code": row["room_code"],
                    "subject": row["subject"],
                    "teacher_name": row["teacher_name"],
                    "category": row["category"],
                    "is_moving": (norm_room or row["room_code"]) != homeroom_code,
                    "students": [],
                }
            groups_map[key]["students"].append(st_item)

        groups = sorted(
            groups_map.values(),
            key=lambda g: (g["is_moving"], g["room_code"], g["subject"]),
        )
        for g in groups:
            g["student_count"] = len(g["students"])

        return {
            "class_info": class_info,
            "period_code": period_code,
            "groups": groups,
            "unassigned_students": unassigned,
        }
    finally:
        conn.close()


def get_student_weekly_timetable(
    db_path: Path = DEFAULT_DB_PATH,
    student_id: str = "",
    config: SchoolConfig | None = None,
) -> dict[str, Any]:
    """특정 학생 1명의 주간(교시 × 요일) 이동수업 시간표를 반환한다."""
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

        return {
            "student": student_info,
            "days": list(cfg.days),
            "period_numbers": list(cfg.period_numbers),
            "rows": rows,
        }
    finally:
        conn.close()
