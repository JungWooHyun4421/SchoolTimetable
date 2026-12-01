from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from app.config import DAYS, DEFAULT_DB_PATH, SchoolConfig
from app.database import get_connection
from app.homeroom import get_class_timetable
from app.parser import normalize_class_code
from app.subject import get_lesson_roster

ATTENDANCE_STATUSES = ("출석", "지각", "결석", "조퇴", "공결")
CLEAR_STATUS = "미체크"
ALL_ALLOWED_INPUT_STATUSES = ATTENDANCE_STATUSES + (CLEAR_STATUS,)
MAX_ABSENCE_REASON_LEN = 15


def validate_date_str(att_date: str) -> str:
    cleaned = (att_date or "").strip()
    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"유효하지 않은 날짜 형식입니다 (YYYY-MM-DD): {att_date}") from exc
    return parsed.isoformat()


def resolve_week_dates(ref_date_str: str | None = None) -> dict[str, str]:
    """기준 날짜가 속한 주간의 월~금 날짜(YYYY-MM-DD) 사전을 반환한다."""
    if ref_date_str:
        ref = date.fromisoformat(validate_date_str(ref_date_str))
    else:
        ref = date.today()
    monday = ref - timedelta(days=ref.weekday())
    return {
        day_kr: (monday + timedelta(days=idx)).isoformat()
        for idx, day_kr in enumerate(DAYS)
    }


def resolve_day_and_date(
    date_param: str | None = None,
    day_param: str | None = None,
) -> tuple[str, str, dict[str, str]]:
    """URL 쿼리의 date 및 day 파라미터로부터 일관된 (요일, YYYY-MM-DD, 주간날짜맵)을 계산한다."""
    week_dates = resolve_week_dates(date_param)
    if day_param in DAYS:
        selected_day = day_param
        selected_date = week_dates[selected_day]
        return selected_day, selected_date, week_dates

    ref = date.fromisoformat(validate_date_str(date_param)) if date_param else date.today()
    if 0 <= ref.weekday() < len(DAYS):
        selected_day = DAYS[ref.weekday()]
    else:
        selected_day = "월"
    return selected_day, week_dates[selected_day], week_dates


def _validate_period_code(period_code: str, config: SchoolConfig) -> str:
    if period_code not in config.all_period_codes:
        raise ValueError(f"유효하지 않은 교시 코드입니다: {period_code}")
    return period_code


def _validate_status(status: str, allow_clear: bool = True) -> str:
    cleaned = (status or "").strip()
    allowed = ALL_ALLOWED_INPUT_STATUSES if allow_clear else ATTENDANCE_STATUSES
    if cleaned not in allowed:
        raise ValueError(f"유효하지 않은 출결 상태입니다: {status}")
    return cleaned


def _sanitize_text(value: str, max_len: int) -> str:
    return (value or "").strip()[:max_len]


def _ensure_student_exists(conn, student_id: str) -> str:
    row = conn.execute(
        "SELECT class_code FROM students WHERE student_id = ?;",
        (student_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"존재하지 않는 학번입니다: {student_id}")
    return str(row["class_code"])


def set_student_attendance(
    db_path: Path = DEFAULT_DB_PATH,
    att_date: str = "",
    period_code: str = "",
    student_id: str = "",
    status: str = "출석",
    note: str = "",
    updated_by: str = "",
    config: SchoolConfig | None = None,
) -> dict[str, Any]:
    """단일 학생·교시 출결 상태를 저장하거나 '미체크'로 초기화한다."""
    cfg = config or SchoolConfig()
    valid_date = validate_date_str(att_date)
    valid_period = _validate_period_code(period_code, cfg)
    valid_status = _validate_status(status, allow_clear=True)
    clean_note = _sanitize_text(note, 200)
    clean_actor = _sanitize_text(updated_by, 60)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conn = get_connection(db_path)
    try:
        class_code = _ensure_student_exists(conn, student_id)
        with conn:
            if valid_status == CLEAR_STATUS:
                conn.execute(
                    """
                    DELETE FROM attendance
                    WHERE att_date = ? AND period_code = ? AND student_id = ?;
                    """,
                    (valid_date, valid_period, student_id),
                )
                return {
                    "att_date": valid_date,
                    "period_code": valid_period,
                    "student_id": student_id,
                    "class_code": class_code,
                    "status": CLEAR_STATUS,
                    "checked": False,
                    "note": "",
                    "updated_by": "",
                    "updated_at": now_str,
                }

            conn.execute(
                """
                INSERT INTO attendance (
                    att_date, period_code, student_id, status, note, updated_by, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(att_date, period_code, student_id) DO UPDATE SET
                    status = excluded.status,
                    note = excluded.note,
                    updated_by = excluded.updated_by,
                    updated_at = excluded.updated_at;
                """,
                (
                    valid_date,
                    valid_period,
                    student_id,
                    valid_status,
                    clean_note,
                    clean_actor,
                    now_str,
                ),
            )
        return {
            "att_date": valid_date,
            "period_code": valid_period,
            "student_id": student_id,
            "class_code": class_code,
            "status": valid_status,
            "checked": valid_status == "출석",
            "note": clean_note,
            "updated_by": clean_actor,
            "updated_at": now_str,
        }
    finally:
        conn.close()


def mark_lesson_bulk_attendance(
    db_path: Path = DEFAULT_DB_PATH,
    att_date: str = "",
    lesson_id: int = 0,
    status: str = "출석",
    only_unmarked: bool = True,
    updated_by: str = "",
) -> dict[str, Any]:
    """특정 수업(lesson_id) 입실 학생들을 일괄 출결 처리한다."""
    valid_date = validate_date_str(att_date)
    valid_status = _validate_status(status, allow_clear=True)
    clean_actor = _sanitize_text(updated_by, 60)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    roster = get_lesson_roster(db_path, lesson_id=lesson_id)
    period_code = roster["lesson"]["period_code"]
    student_ids = [s["student_id"] for s in roster["students"]]

    conn = get_connection(db_path)
    try:
        with conn:
            if valid_status == CLEAR_STATUS:
                conn.executemany(
                    """
                    DELETE FROM attendance
                    WHERE att_date = ? AND period_code = ? AND student_id = ?;
                    """,
                    [(valid_date, period_code, sid) for sid in student_ids],
                )
                return {
                    "att_date": valid_date,
                    "lesson_id": lesson_id,
                    "period_code": period_code,
                    "status": CLEAR_STATUS,
                    "checked": False,
                    "student_ids": student_ids,
                    "total_students": len(student_ids),
                    "updated_count": len(student_ids),
                }

            existing_ids: set[str] = set()
            if only_unmarked:
                rows = conn.execute(
                    """
                    SELECT student_id FROM attendance
                    WHERE att_date = ? AND period_code = ?;
                    """,
                    (valid_date, period_code),
                ).fetchall()
                existing_ids = {r["student_id"] for r in rows}

            targets = [sid for sid in student_ids if sid not in existing_ids]
            conn.executemany(
                """
                INSERT INTO attendance (
                    att_date, period_code, student_id, status, note, updated_by, updated_at
                )
                VALUES (?, ?, ?, ?, '', ?, ?)
                ON CONFLICT(att_date, period_code, student_id) DO UPDATE SET
                    status = excluded.status,
                    updated_by = excluded.updated_by,
                    updated_at = excluded.updated_at;
                """,
                [
                    (valid_date, period_code, sid, valid_status, clean_actor, now_str)
                    for sid in targets
                ],
            )
            return {
                "att_date": valid_date,
                "lesson_id": lesson_id,
                "period_code": period_code,
                "status": valid_status,
                "checked": valid_status == "출석",
                "student_ids": targets,
                "total_students": len(student_ids),
                "updated_count": len(targets),
            }
    finally:
        conn.close()


def mark_student_day_attendance(
    db_path: Path = DEFAULT_DB_PATH,
    att_date: str = "",
    day: str = "월",
    student_id: str = "",
    status: str = "공결",
    note: str = "",
    updated_by: str = "",
) -> dict[str, Any]:
    """특정 학생의 하루(해당 요일 배정된 모든 교시) 출결을 일괄 설정/초기화한다."""
    valid_date = validate_date_str(att_date)
    if day not in DAYS:
        raise ValueError(f"유효하지 않은 요일입니다: {day}")
    valid_status = _validate_status(status, allow_clear=True)
    clean_note = _sanitize_text(note, 200)
    clean_actor = _sanitize_text(updated_by, 60)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conn = get_connection(db_path)
    try:
        class_code = _ensure_student_exists(conn, student_id)
        period_rows = conn.execute(
            """
            SELECT e.period_code
            FROM enrollments e
            JOIN lessons l ON l.id = e.lesson_id
            WHERE e.student_id = ? AND l.day = ?
            ORDER BY l.period_no ASC;
            """,
            (student_id, day),
        ).fetchall()
        active_periods = [r["period_code"] for r in period_rows]

        with conn:
            if valid_status == CLEAR_STATUS:
                conn.executemany(
                    """
                    DELETE FROM attendance
                    WHERE att_date = ? AND period_code = ? AND student_id = ?;
                    """,
                    [(valid_date, p_code, student_id) for p_code in active_periods],
                )
            else:
                conn.executemany(
                    """
                    INSERT INTO attendance (
                        att_date, period_code, student_id, status, note, updated_by, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(att_date, period_code, student_id) DO UPDATE SET
                        status = excluded.status,
                        note = excluded.note,
                        updated_by = excluded.updated_by,
                        updated_at = excluded.updated_at;
                    """,
                    [
                        (
                            valid_date,
                            p_code,
                            student_id,
                            valid_status,
                            clean_note,
                            clean_actor,
                            now_str,
                        )
                        for p_code in active_periods
                    ],
                )

        return {
            "att_date": valid_date,
            "day": day,
            "student_id": student_id,
            "class_code": class_code,
            "status": valid_status,
            "checked": valid_status == "출석",
            "note": clean_note,
            "period_codes": active_periods,
            "updated_count": len(active_periods),
        }
    finally:
        conn.close()


def mark_student_from_period_attendance(
    db_path: Path = DEFAULT_DB_PATH,
    att_date: str = "",
    day: str = "월",
    from_period_no: int = 1,
    student_id: str = "",
    checked: bool = True,
    updated_by: str = "",
    config: SchoolConfig | None = None,
) -> dict[str, Any]:
    """담임이 특정 교시(from_period_no)에서 출석 체크/해제 시 해당 교시부터 이후 모든 배정 교시에 반영한다."""
    cfg = config or SchoolConfig()
    valid_date = validate_date_str(att_date)
    if day not in DAYS:
        raise ValueError(f"유효하지 않은 요일입니다: {day}")
    if from_period_no not in cfg.period_numbers:
        raise ValueError(f"유효하지 않은 교시 번호입니다: {from_period_no}")
    clean_actor = _sanitize_text(updated_by, 60)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conn = get_connection(db_path)
    try:
        class_code = _ensure_student_exists(conn, student_id)
        period_rows = conn.execute(
            """
            SELECT e.period_code
            FROM enrollments e
            JOIN lessons l ON l.id = e.lesson_id
            WHERE e.student_id = ? AND l.day = ? AND l.period_no >= ?
            ORDER BY l.period_no ASC;
            """,
            (student_id, day, from_period_no),
        ).fetchall()
        active_periods = [r["period_code"] for r in period_rows]

        with conn:
            if not checked:
                conn.executemany(
                    """
                    DELETE FROM attendance
                    WHERE att_date = ? AND period_code = ? AND student_id = ?;
                    """,
                    [(valid_date, p_code, student_id) for p_code in active_periods],
                )
            else:
                conn.executemany(
                    """
                    INSERT INTO attendance (
                        att_date, period_code, student_id, status, note, updated_by, updated_at
                    )
                    VALUES (?, ?, ?, '출석', '', ?, ?)
                    ON CONFLICT(att_date, period_code, student_id) DO UPDATE SET
                        status = '출석',
                        updated_by = excluded.updated_by,
                        updated_at = excluded.updated_at;
                    """,
                    [(valid_date, p_code, student_id, clean_actor, now_str) for p_code in active_periods],
                )

        return {
            "att_date": valid_date,
            "day": day,
            "from_period_no": from_period_no,
            "student_id": student_id,
            "class_code": class_code,
            "checked": checked,
            "status": "출석" if checked else CLEAR_STATUS,
            "period_codes": active_periods,
            "updated_count": len(active_periods),
        }
    finally:
        conn.close()


def mark_class_day_bulk_attendance(
    db_path: Path = DEFAULT_DB_PATH,
    att_date: str = "",
    day: str = "월",
    class_code: str = "",
    checked: bool = True,
    updated_by: str = "",
) -> dict[str, Any]:
    """특정 반 전체 학생의 지정 요일 모든 배정 교시를 일괄 출석(checked=True) 또는 해제(checked=False)한다."""
    valid_date = validate_date_str(att_date)
    if day not in DAYS:
        raise ValueError(f"유효하지 않은 요일입니다: {day}")
    clean_actor = _sanitize_text(updated_by, 60)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    norm_code, _, _ = normalize_class_code(class_code)
    target_code = norm_code or (class_code or "").strip()

    conn = get_connection(db_path)
    try:
        cls_row = conn.execute(
            "SELECT class_code FROM classes WHERE class_code = ?;",
            (target_code,),
        ).fetchone()
        if cls_row is None:
            raise LookupError(f"존재하지 않는 학반입니다: {class_code}")

        slot_rows = conn.execute(
            """
            SELECT e.student_id, e.period_code
            FROM enrollments e
            JOIN students s ON s.student_id = e.student_id
            JOIN lessons l ON l.id = e.lesson_id
            WHERE s.class_code = ? AND l.day = ?
            ORDER BY s.number_in_class ASC, l.period_no ASC;
            """,
            (target_code, day),
        ).fetchall()
        slots = [(r["student_id"], r["period_code"]) for r in slot_rows]

        with conn:
            if not checked:
                conn.executemany(
                    """
                    DELETE FROM attendance
                    WHERE att_date = ? AND student_id = ? AND period_code = ?;
                    """,
                    [(valid_date, sid, p_code) for sid, p_code in slots],
                )
            else:
                conn.executemany(
                    """
                    INSERT INTO attendance (
                        att_date, period_code, student_id, status, note, updated_by, updated_at
                    )
                    VALUES (?, ?, ?, '출석', '', ?, ?)
                    ON CONFLICT(att_date, period_code, student_id) DO UPDATE SET
                        status = '출석',
                        updated_by = excluded.updated_by,
                        updated_at = excluded.updated_at;
                    """,
                    [(valid_date, p_code, sid, clean_actor, now_str) for sid, p_code in slots],
                )

        return {
            "att_date": valid_date,
            "day": day,
            "class_code": target_code,
            "checked": checked,
            "status": "출석" if checked else CLEAR_STATUS,
            "slots": [{"student_id": sid, "period_code": p_code} for sid, p_code in slots],
            "updated_count": len(slots),
        }
    finally:
        conn.close()


def get_daily_reasons_map(
    db_path: Path = DEFAULT_DB_PATH,
    att_date: str = "",
) -> dict[str, str]:
    valid_date = validate_date_str(att_date)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT student_id, reason FROM daily_notes WHERE att_date = ?;",
            (valid_date,),
        ).fetchall()
        return {row["student_id"]: row["reason"] for row in rows if row["reason"]}
    finally:
        conn.close()


def set_student_absence_reason(
    db_path: Path = DEFAULT_DB_PATH,
    att_date: str = "",
    student_id: str = "",
    reason: str = "",
) -> dict[str, Any]:
    """담임 전용: 특정 날짜·학생의 결석 사유(최대 15자)를 저장하거나 빈 값이면 삭제한다."""
    valid_date = validate_date_str(att_date)
    clean_reason = (reason or "").strip()
    if len(clean_reason) > MAX_ABSENCE_REASON_LEN:
        raise ValueError(f"사유는 최대 {MAX_ABSENCE_REASON_LEN}자까지 입력할 수 있습니다.")
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conn = get_connection(db_path)
    try:
        class_code = _ensure_student_exists(conn, student_id)
        with conn:
            if not clean_reason:
                conn.execute(
                    "DELETE FROM daily_notes WHERE att_date = ? AND student_id = ?;",
                    (valid_date, student_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO daily_notes (att_date, student_id, reason, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(att_date, student_id) DO UPDATE SET
                        reason = excluded.reason,
                        updated_at = excluded.updated_at;
                    """,
                    (valid_date, student_id, clean_reason, now_str),
                )
        return {
            "att_date": valid_date,
            "student_id": student_id,
            "class_code": class_code,
            "reason": clean_reason,
            "updated_at": now_str,
        }
    finally:
        conn.close()


def get_period_attendance_map(
    db_path: Path = DEFAULT_DB_PATH,
    att_date: str = "",
    period_code: str = "",
    config: SchoolConfig | None = None,
) -> dict[str, dict[str, Any]]:
    cfg = config or SchoolConfig()
    valid_date = validate_date_str(att_date)
    valid_period = _validate_period_code(period_code, cfg)

    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT student_id, status, note, updated_by, updated_at
            FROM attendance
            WHERE att_date = ? AND period_code = ?;
            """,
            (valid_date, valid_period),
        ).fetchall()
        return {row["student_id"]: dict(row) for row in rows}
    finally:
        conn.close()


def _summarize_counts(statuses: list[str], total: int) -> dict[str, int]:
    counts = {s: 0 for s in ATTENDANCE_STATUSES}
    for st in statuses:
        if st in counts:
            counts[st] += 1
    checked = sum(counts.values())
    counts[CLEAR_STATUS] = max(0, total - checked)
    return counts


def get_lesson_attendance_roster(
    db_path: Path = DEFAULT_DB_PATH,
    lesson_id: int = 0,
    att_date: str = "",
    config: SchoolConfig | None = None,
) -> dict[str, Any]:
    """교과 수업 입실 명단과 지정 일자의 출결 상태를 결합해 반환한다."""
    cfg = config or SchoolConfig()
    valid_date = validate_date_str(att_date)
    roster = get_lesson_roster(db_path, lesson_id=lesson_id)
    period_code = roster["lesson"]["period_code"]
    att_map = get_period_attendance_map(
        db_path, att_date=valid_date, period_code=period_code, config=cfg
    )
    reasons_map = get_daily_reasons_map(db_path, att_date=valid_date)

    enriched_students: list[dict[str, Any]] = []
    recorded_statuses: list[str] = []
    for st in roster["students"]:
        rec = att_map.get(st["student_id"])
        att_obj = rec if rec else {
            "status": CLEAR_STATUS,
            "note": "",
            "updated_by": "",
            "updated_at": "",
        }
        att_obj = {**att_obj, "checked": att_obj["status"] == "출석"}
        if rec:
            recorded_statuses.append(rec["status"])
        enriched_students.append(
            {
                **st,
                "attendance": att_obj,
                "absence_reason": reasons_map.get(st["student_id"], ""),
            }
        )

    return {
        "att_date": valid_date,
        "lesson": roster["lesson"],
        "students": enriched_students,
        "class_breakdown": roster["class_breakdown"],
        "counts": _summarize_counts(recorded_statuses, len(enriched_students)),
    }


def get_class_day_attendance(
    db_path: Path = DEFAULT_DB_PATH,
    class_code: str = "",
    att_date: str = "",
    day: str = "월",
    config: SchoolConfig | None = None,
) -> dict[str, Any]:
    """담임용 특정 반·요일(날짜)의 학생×전교시 시간표와 출결 상태를 결합해 반환한다."""
    cfg = config or SchoolConfig()
    valid_date = validate_date_str(att_date)
    if day not in DAYS:
        raise ValueError(f"유효하지 않은 요일입니다: {day}")

    timetable = get_class_timetable(db_path, class_code=class_code, config=cfg)
    actual_code = timetable["class_info"]["class_code"]
    day_period_codes = [f"{day}{p}" for p in cfg.period_numbers]

    conn = get_connection(db_path)
    try:
        placeholders = ",".join("?" for _ in day_period_codes)
        rows = conn.execute(
            f"""
            SELECT a.student_id, a.period_code, a.status, a.note, a.updated_by, a.updated_at
            FROM attendance a
            JOIN students s ON s.student_id = a.student_id
            WHERE a.att_date = ?
              AND s.class_code = ?
              AND a.period_code IN ({placeholders});
            """,
            [valid_date, actual_code, *day_period_codes],
        ).fetchall()
    finally:
        conn.close()

    att_lookup: dict[tuple[str, str], dict[str, Any]] = {
        (r["student_id"], r["period_code"]): dict(r) for r in rows
    }
    reasons_map = get_daily_reasons_map(db_path, att_date=valid_date)

    enriched_students: list[dict[str, Any]] = []
    recorded_statuses: list[str] = []
    total_active_slots = 0
    attended_student_count = 0

    for st in timetable["students"]:
        periods_dict: dict[str, dict[str, Any] | None] = {}
        has_issue = False
        student_active = 0
        student_present = 0
        for p_code in day_period_codes:
            lesson_cell = st["schedule"].get(p_code)
            if lesson_cell is None:
                periods_dict[p_code] = None
                continue
            total_active_slots += 1
            student_active += 1
            rec = att_lookup.get((st["student_id"], p_code))
            att_obj = rec if rec else {
                "status": CLEAR_STATUS,
                "note": "",
                "updated_by": "",
                "updated_at": "",
            }
            is_checked = att_obj["status"] == "출석"
            if is_checked:
                student_present += 1
            if rec:
                recorded_statuses.append(rec["status"])
                if rec["status"] in {"지각", "결석", "조퇴"}:
                    has_issue = True
            periods_dict[p_code] = {
                **lesson_cell,
                "attendance": {**att_obj, "checked": is_checked},
            }

        if student_present > 0:
            attended_student_count += 1

        enriched_students.append(
            {
                "student_id": st["student_id"],
                "class_code": st["class_code"],
                "grade": st["grade"],
                "class_no": st["class_no"],
                "number_in_class": st["number_in_class"],
                "name": st["name"],
                "has_issue": has_issue,
                "any_checked": student_present > 0,
                "all_checked": (student_active > 0 and student_present == student_active),
                "absence_reason": reasons_map.get(st["student_id"], ""),
                "periods": periods_dict,
            }
        )

    counts = _summarize_counts(recorded_statuses, total_active_slots)
    return {
        "att_date": valid_date,
        "day": day,
        "class_info": timetable["class_info"],
        "period_numbers": list(cfg.period_numbers),
        "period_codes": day_period_codes,
        "students": enriched_students,
        "attended_student_count": attended_student_count,
        "total_active_slots": total_active_slots,
        "all_checked": (total_active_slots > 0 and counts["출석"] == total_active_slots),
        "counts": counts,
    }
