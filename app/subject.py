from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config import DEFAULT_DB_PATH, SchoolConfig
from app.database import get_connection


def _format_display_title(name: str, homeroom_code: str) -> str:
    return f"{name}({homeroom_code})" if homeroom_code else name


def _format_homeroom_badge(grade: int | None, class_no: int | None, class_code: str | None) -> str:
    if not class_code:
        return ""
    if grade and class_no:
        return f"{grade}-{class_no} 담임"
    if class_no:
        return f"{class_no}반 담임"
    return f"{class_code} 담임"


def list_teachers(db_path: Path = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    """출석부에 수업 또는 담임이 배정된 전학년 교사 목록을 반환한다."""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT t.seq_no,
                   t.name,
                   t.homeroom_code,
                   t.homeroom_class_code,
                   c.grade AS homeroom_grade,
                   c.class_no AS homeroom_class_no,
                   c.display_name AS homeroom_display_name,
                   COUNT(l.id) AS total_slots,
                   SUM(CASE WHEN l.category = '교과' THEN 1 ELSE 0 END) AS subject_slots,
                   SUM(CASE WHEN l.category != '교과' AND l.id IS NOT NULL THEN 1 ELSE 0 END) AS other_slots
            FROM teachers t
            LEFT JOIN classes c ON c.class_code = t.homeroom_class_code
            LEFT JOIN lessons l ON l.teacher_name = t.name
            WHERE t.is_active = 1
            GROUP BY t.seq_no, t.name, t.homeroom_code, t.homeroom_class_code,
                     c.grade, c.class_no, c.display_name
            ORDER BY
              CASE WHEN t.name LIKE '미기재교사(%' THEN 1 ELSE 0 END ASC,
              t.name ASC;
            """
        ).fetchall()

        subj_rows = conn.execute(
            """
            SELECT teacher_name, subject
            FROM lessons
            GROUP BY teacher_name, subject
            ORDER BY subject ASC;
            """
        ).fetchall()
        subjects_by_teacher: dict[str, list[str]] = {}
        for s_row in subj_rows:
            subjects_by_teacher.setdefault(s_row["teacher_name"], []).append(s_row["subject"])

        return [
            {
                "seq_no": row["seq_no"],
                "name": row["name"],
                "display_title": _format_display_title(row["name"], row["homeroom_code"]),
                "homeroom_code": row["homeroom_code"],
                "homeroom_class_code": row["homeroom_class_code"],
                "homeroom_display_name": row["homeroom_display_name"] or "",
                "homeroom_badge": _format_homeroom_badge(
                    row["homeroom_grade"], row["homeroom_class_no"], row["homeroom_class_code"]
                ),
                "is_homeroom": row["homeroom_class_code"] is not None,
                "total_slots": row["total_slots"] or 0,
                "subject_slots": row["subject_slots"] or 0,
                "other_slots": row["other_slots"] or 0,
                "subjects": subjects_by_teacher.get(row["name"], []),
            }
            for row in rows
        ]
    finally:
        conn.close()


def get_teacher_schedule(
    db_path: Path = DEFAULT_DB_PATH,
    teacher_name: str = "",
    config: SchoolConfig | None = None,
) -> dict[str, Any]:
    """특정 교사의 전체 주간 시간표 그리드와 수강 명단이 연결된 담당 수업 목록을 반환한다."""
    cfg = config or SchoolConfig()
    conn = get_connection(db_path)
    try:
        t_row = conn.execute(
            """
            SELECT t.seq_no,
                   t.name,
                   t.homeroom_code,
                   t.homeroom_class_code,
                   t.is_active,
                   c.display_name AS homeroom_display_name
            FROM teachers t
            LEFT JOIN classes c ON c.class_code = t.homeroom_class_code
            WHERE t.name = ?;
            """,
            (teacher_name,),
        ).fetchone()
        if t_row is None:
            raise LookupError(f"존재하지 않는 교사입니다: {teacher_name}")

        lesson_rows = conn.execute(
            """
            SELECT id AS lesson_id,
                   day,
                   period_no,
                   period_code,
                   period_order,
                   subject,
                   room_code,
                   teacher_name,
                   category,
                   student_count
            FROM lessons
            WHERE teacher_name = ?
            ORDER BY period_order ASC, room_code ASC;
            """,
            (teacher_name,),
        ).fetchall()
        lessons = [dict(row) for row in lesson_rows]
        lesson_by_period: dict[str, dict[str, Any]] = {
            l["period_code"]: l for l in lessons
        }

        all_cell_rows = conn.execute(
            """
            SELECT day,
                   period_no,
                   period_code,
                   period_order,
                   subject,
                   room_code,
                   teacher_name
            FROM teacher_cells
            WHERE teacher_name = ?
            ORDER BY period_order ASC;
            """,
            (teacher_name,),
        ).fetchall()

        cell_map: dict[tuple[int, str], dict[str, Any]] = {}
        for c_row in all_cell_rows:
            p_code = c_row["period_code"]
            matched = lesson_by_period.get(p_code)
            if matched is not None:
                cell_map[(c_row["period_no"], c_row["day"])] = {
                    **matched,
                    "has_roster": True,
                }
            else:
                cell_map[(c_row["period_no"], c_row["day"])] = {
                    "lesson_id": None,
                    "day": c_row["day"],
                    "period_no": c_row["period_no"],
                    "period_code": p_code,
                    "period_order": c_row["period_order"],
                    "subject": c_row["subject"],
                    "room_code": c_row["room_code"],
                    "teacher_name": c_row["teacher_name"],
                    "category": "미연결",
                    "student_count": 0,
                    "has_roster": False,
                }

        rows = [
            {
                "period_no": p_no,
                "cells": {day: cell_map.get((p_no, day)) for day in cfg.days},
            }
            for p_no in cfg.period_numbers
        ]

        subject_slots = sum(1 for l in lessons if l["category"] == "교과")
        teacher_info = {
            "seq_no": t_row["seq_no"],
            "name": t_row["name"],
            "display_title": _format_display_title(t_row["name"], t_row["homeroom_code"]),
            "homeroom_code": t_row["homeroom_code"],
            "homeroom_class_code": t_row["homeroom_class_code"],
            "homeroom_display_name": t_row["homeroom_display_name"] or "",
            "is_homeroom": t_row["homeroom_class_code"] is not None,
            "is_active": bool(t_row["is_active"]),
            "total_slots": len(lessons),
            "subject_slots": subject_slots,
            "other_slots": len(lessons) - subject_slots,
        }

        return {
            "teacher": teacher_info,
            "days": list(cfg.days),
            "period_numbers": list(cfg.period_numbers),
            "lessons": lessons,
            "rows": rows,
        }
    finally:
        conn.close()


def get_lesson_roster(
    db_path: Path = DEFAULT_DB_PATH,
    lesson_id: int = 0,
) -> dict[str, Any]:
    """특정 수업(lesson_id)에 들어오는 학생 명단과 학반별 분포를 반환한다."""
    conn = get_connection(db_path)
    try:
        lesson_row = conn.execute(
            """
            SELECT id AS lesson_id,
                   day,
                   period_no,
                   period_code,
                   subject,
                   room_code,
                   teacher_name,
                   category,
                   student_count
            FROM lessons
            WHERE id = ?;
            """,
            (lesson_id,),
        ).fetchone()
        if lesson_row is None:
            raise LookupError(f"존재하지 않는 수업 ID입니다: {lesson_id}")

        student_rows = conn.execute(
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
            FROM enrollments e
            JOIN students s ON s.student_id = e.student_id
            JOIN classes c ON c.class_code = s.class_code
            WHERE e.lesson_id = ?
            ORDER BY s.grade ASC, s.class_no ASC, s.number_in_class ASC, s.student_id ASC;
            """,
            (lesson_id,),
        ).fetchall()

        students = [dict(row) for row in student_rows]

        counts_by_class: dict[tuple[str, str], int] = {}
        for st in students:
            key = (st["class_code"], st["class_display_name"])
            counts_by_class[key] = counts_by_class.get(key, 0) + 1

        class_breakdown = [
            {"class_code": code, "display_name": label, "count": cnt}
            for (code, label), cnt in sorted(counts_by_class.items())
        ]

        return {
            "lesson": dict(lesson_row),
            "students": students,
            "class_breakdown": class_breakdown,
        }
    finally:
        conn.close()
