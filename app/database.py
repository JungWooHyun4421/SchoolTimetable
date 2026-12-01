from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sqlite3
from typing import Any, Sequence

from app.config import DEFAULT_DB_PATH, SchoolConfig
from app.parser import SchoolDataset, parse_directory, parse_uploaded_files


def get_connection(db_path: Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path = DEFAULT_DB_PATH) -> None:
    conn = get_connection(db_path)
    try:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS teachers (
                    seq_no INTEGER NOT NULL,
                    name TEXT PRIMARY KEY,
                    homeroom_code TEXT NOT NULL DEFAULT '',
                    homeroom_class_code TEXT,
                    is_active INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS teacher_cells (
                    teacher_name TEXT NOT NULL,
                    day TEXT NOT NULL,
                    period_no INTEGER NOT NULL,
                    period_code TEXT NOT NULL,
                    period_order INTEGER NOT NULL,
                    subject TEXT NOT NULL,
                    room_code TEXT NOT NULL,
                    PRIMARY KEY (teacher_name, period_code)
                );

                CREATE TABLE IF NOT EXISTS classes (
                    class_code TEXT PRIMARY KEY,
                    grade INTEGER NOT NULL DEFAULT 0,
                    class_no INTEGER NOT NULL DEFAULT 0,
                    display_name TEXT NOT NULL,
                    room_code TEXT NOT NULL,
                    homeroom_teacher TEXT NOT NULL DEFAULT '',
                    student_count INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS students (
                    student_id TEXT PRIMARY KEY,
                    class_code TEXT NOT NULL,
                    grade INTEGER NOT NULL DEFAULT 0,
                    class_no INTEGER NOT NULL DEFAULT 0,
                    number_in_class INTEGER NOT NULL DEFAULT 0,
                    name TEXT NOT NULL,
                    FOREIGN KEY (class_code) REFERENCES classes(class_code) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS lessons (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    day TEXT NOT NULL,
                    period_no INTEGER NOT NULL,
                    period_code TEXT NOT NULL,
                    period_order INTEGER NOT NULL,
                    subject TEXT NOT NULL,
                    room_code TEXT NOT NULL,
                    teacher_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    student_count INTEGER NOT NULL DEFAULT 0,
                    UNIQUE (period_code, subject, room_code)
                );

                CREATE TABLE IF NOT EXISTS enrollments (
                    student_id TEXT NOT NULL,
                    period_code TEXT NOT NULL,
                    lesson_id INTEGER NOT NULL,
                    PRIMARY KEY (student_id, period_code),
                    FOREIGN KEY (student_id) REFERENCES students(student_id) ON DELETE CASCADE,
                    FOREIGN KEY (lesson_id) REFERENCES lessons(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_classes_grade_no ON classes(grade, class_no);
                CREATE INDEX IF NOT EXISTS idx_students_class ON students(class_code, number_in_class);
                CREATE INDEX IF NOT EXISTS idx_students_grade ON students(grade, class_no, number_in_class);
                CREATE INDEX IF NOT EXISTS idx_lessons_teacher ON lessons(teacher_name, period_order);
                CREATE INDEX IF NOT EXISTS idx_lessons_period ON lessons(period_code, room_code);
                CREATE INDEX IF NOT EXISTS idx_enrollments_lesson ON enrollments(lesson_id);

                CREATE TABLE IF NOT EXISTS attendance (
                    att_date TEXT NOT NULL,
                    period_code TEXT NOT NULL,
                    student_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    updated_by TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (att_date, period_code, student_id)
                );

                CREATE INDEX IF NOT EXISTS idx_attendance_date_period
                    ON attendance(att_date, period_code);
                CREATE INDEX IF NOT EXISTS idx_attendance_date_student
                    ON attendance(att_date, student_id);

                CREATE TABLE IF NOT EXISTS daily_notes (
                    att_date TEXT NOT NULL,
                    student_id TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (att_date, student_id)
                );

                CREATE TABLE IF NOT EXISTS enrollment_overrides (
                    student_id TEXT NOT NULL,
                    period_code TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    room_code TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (student_id, period_code)
                );
                """
            )
    finally:
        conn.close()


def sync_dataset_to_db(
    dataset: SchoolDataset,
    db_path: Path = DEFAULT_DB_PATH,
    source_summary: str = "",
) -> dict[str, Any]:
    """파싱된 전학년 SchoolDataset을 SQLite에 원자적으로 동기화한다.
    기존 출석(attendance), 결석 사유(daily_notes), 관리자 시간표 수정(enrollment_overrides)은 보존된다.
    """
    init_db(db_path)
    synced_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute("DELETE FROM enrollments;")
            conn.execute("DELETE FROM lessons;")
            conn.execute("DELETE FROM students;")
            conn.execute("DELETE FROM classes;")
            conn.execute("DELETE FROM teacher_cells;")
            conn.execute("DELETE FROM teachers;")

            conn.executemany(
                """
                INSERT INTO teachers (seq_no, name, homeroom_code, homeroom_class_code, is_active)
                VALUES (?, ?, ?, ?, ?);
                """,
                [
                    (t.seq_no, t.name, t.homeroom_code, t.homeroom_class_code, int(t.is_active))
                    for t in dataset.teachers
                ],
            )

            conn.executemany(
                """
                INSERT INTO teacher_cells (
                    teacher_name, day, period_no, period_code, period_order, subject, room_code
                )
                VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                [
                    (
                        tc.teacher_name,
                        tc.day,
                        tc.period_no,
                        tc.period_code,
                        tc.period_order,
                        tc.subject,
                        tc.room_code,
                    )
                    for tc in dataset.teacher_cells
                ],
            )

            conn.executemany(
                """
                INSERT INTO classes (
                    class_code, grade, class_no, display_name, room_code, homeroom_teacher, student_count
                )
                VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                [
                    (
                        c.class_code,
                        c.grade,
                        c.class_no,
                        c.display_name,
                        c.room_code,
                        c.homeroom_teacher,
                        c.student_count,
                    )
                    for c in dataset.classes
                ],
            )

            conn.executemany(
                """
                INSERT INTO students (student_id, class_code, grade, class_no, number_in_class, name)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                [
                    (s.student_id, s.class_code, s.grade, s.class_no, s.number_in_class, s.name)
                    for s in dataset.students
                ],
            )

            conn.executemany(
                """
                INSERT INTO lessons (
                    day, period_no, period_code, period_order,
                    subject, room_code, teacher_name, category, student_count
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                [
                    (
                        l.day,
                        l.period_no,
                        l.period_code,
                        l.period_order,
                        l.subject,
                        l.room_code,
                        l.teacher_name,
                        l.category,
                        l.student_count,
                    )
                    for l in dataset.lessons
                ],
            )

            lesson_rows = conn.execute(
                "SELECT id, period_code, subject, room_code FROM lessons;"
            ).fetchall()
            lesson_id_map = {
                (row["period_code"], row["subject"], row["room_code"]): row["id"]
                for row in lesson_rows
            }

            conn.executemany(
                """
                INSERT INTO enrollments (student_id, period_code, lesson_id)
                VALUES (?, ?, ?);
                """,
                [
                    (
                        e.student_id,
                        e.period_code,
                        lesson_id_map[(e.period_code, e.subject, e.room_code)],
                    )
                    for e in dataset.enrollments
                ],
            )

            # 관리자가 직접 수정한 학생 시간표(enrollment_overrides) 보존 재적용
            valid_student_ids = {s.student_id for s in dataset.students}
            override_rows = conn.execute(
                "SELECT student_id, period_code, subject, room_code FROM enrollment_overrides;"
            ).fetchall()
            override_applied = False
            for ov in override_rows:
                sid = ov["student_id"]
                target_lid = lesson_id_map.get((ov["period_code"], ov["subject"], ov["room_code"]))
                if sid in valid_student_ids and target_lid is not None:
                    conn.execute(
                        """
                        INSERT INTO enrollments (student_id, period_code, lesson_id)
                        VALUES (?, ?, ?)
                        ON CONFLICT(student_id, period_code) DO UPDATE SET lesson_id = excluded.lesson_id;
                        """,
                        (sid, ov["period_code"], target_lid),
                    )
                    override_applied = True

            if override_applied:
                conn.execute(
                    """
                    UPDATE lessons
                    SET student_count = (
                        SELECT COUNT(*) FROM enrollments e WHERE e.lesson_id = lessons.id
                    );
                    """
                )

            conn.execute(
                """
                INSERT INTO meta (key, value) VALUES ('last_synced_at', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value;
                """,
                (synced_at,),
            )
            if source_summary:
                conn.execute(
                    """
                    INSERT INTO meta (key, value) VALUES ('last_source', ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value;
                    """,
                    (source_summary,),
                )
    finally:
        conn.close()

    summary = get_dashboard_summary(db_path)
    summary["max_period"] = dataset.max_period
    summary["unmatched_slot_count"] = len(dataset.unmatched_slots)
    summary["detected_teacher_sources"] = dataset.detected_teacher_sources
    summary["detected_student_sources"] = dataset.detected_student_sources
    return summary


def sync_uploaded_files_to_db(
    files: Sequence[tuple[str, bytes]],
    db_path: Path = DEFAULT_DB_PATH,
    config: SchoolConfig | None = None,
    uploads_dir: Path | None = None,
) -> dict[str, Any]:
    """웹에서 업로드된 .xls/.xlsx 바이트를 파싱하여 DB에 동기화하고 선택적으로 원본을 백업한다."""
    dataset = parse_uploaded_files(files, config=config)
    if uploads_dir is not None:
        uploads_dir.mkdir(parents=True, exist_ok=True)
        for old in uploads_dir.iterdir():
            if old.is_file() and old.suffix.lower() in (".xls", ".xlsx"):
                old.unlink()
        for raw_name, blob in files:
            safe_name = Path(raw_name).name
            (uploads_dir / safe_name).write_bytes(blob)

    source_summary = f"업로드 ({len(files)}개 파일)"
    return sync_dataset_to_db(dataset, db_path=db_path, source_summary=source_summary)


def sync_directory_to_db(
    source_dir: Path,
    db_path: Path = DEFAULT_DB_PATH,
    config: SchoolConfig | None = None,
) -> dict[str, Any]:
    dataset = parse_directory(source_dir, config=config)
    return sync_dataset_to_db(dataset, db_path=db_path, source_summary=f"폴더 동기화 ({source_dir.name})")


def is_db_populated(db_path: Path = DEFAULT_DB_PATH) -> bool:
    if not db_path.exists():
        return False
    conn = get_connection(db_path)
    try:
        for table_name in ("classes", "students", "teachers"):
            table_exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?;",
                (table_name,),
            ).fetchone()
            if not table_exists:
                return False
            count = conn.execute(f"SELECT COUNT(*) FROM {table_name};").fetchone()[0]
            if count == 0:
                return False
        return True
    finally:
        conn.close()


def get_dashboard_summary(
    db_path: Path = DEFAULT_DB_PATH,
    config: SchoolConfig | None = None,
) -> dict[str, Any]:
    cfg = config or SchoolConfig()
    if not db_path.exists():
        return {
            "populated": False,
            "class_count": 0,
            "grades": [],
            "student_count": 0,
            "total_teacher_count": 0,
            "active_teacher_count": 0,
            "lesson_count": 0,
            "subject_lesson_count": 0,
            "study_hall_count": 0,
            "creative_activity_count": 0,
            "enrollment_count": 0,
            "last_synced_at": "-",
            "last_source": "-",
            "classes": [],
            "days": [{"day": d, "active_periods": 0, "lesson_slots": 0} for d in cfg.days],
        }

    init_db(db_path)
    conn = get_connection(db_path)
    try:
        class_rows = conn.execute(
            """
            SELECT class_code, grade, class_no, display_name, room_code, homeroom_teacher, student_count
            FROM classes
            ORDER BY grade ASC, class_no ASC, class_code ASC;
            """
        ).fetchall()

        student_count = conn.execute("SELECT COUNT(*) FROM students;").fetchone()[0]
        total_teacher_count = conn.execute("SELECT COUNT(*) FROM teachers;").fetchone()[0]
        active_teacher_count = conn.execute(
            "SELECT COUNT(*) FROM teachers WHERE is_active = 1;"
        ).fetchone()[0]
        lesson_count = conn.execute("SELECT COUNT(*) FROM lessons;").fetchone()[0]
        enrollment_count = conn.execute("SELECT COUNT(*) FROM enrollments;").fetchone()[0]

        grades = sorted({int(r["grade"]) for r in class_rows if int(r["grade"]) > 0})

        category_rows = conn.execute(
            "SELECT category, COUNT(*) AS cnt FROM lessons GROUP BY category;"
        ).fetchall()
        category_counts = {row["category"]: row["cnt"] for row in category_rows}

        day_rows = conn.execute(
            """
            SELECT day,
                   COUNT(DISTINCT period_no) AS active_periods,
                   COUNT(*) AS lesson_slots
            FROM lessons
            GROUP BY day;
            """
        ).fetchall()
        day_map = {row["day"]: dict(row) for row in day_rows}
        day_summaries = [
            {
                "day": d,
                "active_periods": day_map.get(d, {}).get("active_periods", 0),
                "lesson_slots": day_map.get(d, {}).get("lesson_slots", 0),
            }
            for d in cfg.days
        ]

        meta_rows = conn.execute("SELECT key, value FROM meta;").fetchall()
        meta_map = {r["key"]: r["value"] for r in meta_rows}

        return {
            "populated": bool(class_rows and student_count > 0),
            "class_count": len(class_rows),
            "grades": grades,
            "student_count": student_count,
            "total_teacher_count": total_teacher_count,
            "active_teacher_count": active_teacher_count,
            "lesson_count": lesson_count,
            "subject_lesson_count": category_counts.get("교과", 0),
            "study_hall_count": category_counts.get("공강", 0),
            "creative_activity_count": category_counts.get("창체", 0),
            "enrollment_count": enrollment_count,
            "last_synced_at": meta_map.get("last_synced_at", "-"),
            "last_source": meta_map.get("last_source", "-"),
            "classes": [dict(row) for row in class_rows],
            "days": day_summaries,
        }
    finally:
        conn.close()
