from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
import re
from typing import Sequence

from openpyxl import load_workbook

from app.config import SchoolConfig

_PERIOD_HEADER_RE = re.compile(r"^([월화수목금])\s*(\d+)\s*교?시?$")
_GRADE_CLASS_RE = re.compile(r"^(\d)\s*학년\s*(\d{1,2})\s*반?$")
_DASH_CLASS_RE = re.compile(r"^(\d)\s*[-./]\s*(\d{1,2})$")
_STUDENT_DASH_RE = re.compile(r"^(\d)\s*[-./]\s*(\d{1,2})\s*[-./]\s*(\d{1,2})$")


@dataclass(frozen=True)
class TeacherRecord:
    seq_no: int
    name: str
    homeroom_code: str
    homeroom_class_code: str | None
    is_active: bool


@dataclass(frozen=True)
class ClassRecord:
    class_code: str
    grade: int
    class_no: int
    display_name: str
    room_code: str
    homeroom_teacher: str
    student_count: int


@dataclass(frozen=True)
class StudentRecord:
    student_id: str
    class_code: str
    grade: int
    class_no: int
    number_in_class: int
    name: str


@dataclass(frozen=True)
class LessonRecord:
    day: str
    period_no: int
    period_code: str
    period_order: int
    subject: str
    room_code: str
    teacher_name: str
    category: str
    student_count: int


@dataclass(frozen=True)
class EnrollmentRecord:
    student_id: str
    period_code: str
    subject: str
    room_code: str
    teacher_name: str


@dataclass(frozen=True)
class TeacherCellRecord:
    teacher_name: str
    day: str
    period_no: int
    period_code: str
    period_order: int
    subject: str
    room_code: str


@dataclass(frozen=True)
class SchoolDataset:
    periods: tuple[str, ...]
    max_period: int
    teachers: list[TeacherRecord]
    teacher_cells: list[TeacherCellRecord]
    classes: list[ClassRecord]
    students: list[StudentRecord]
    lessons: list[LessonRecord]
    enrollments: list[EnrollmentRecord]
    unmatched_slots: list[tuple[str, str, str]]
    detected_teacher_sources: list[str]
    detected_student_sources: list[str]


class _HTMLTableParser(HTMLParser):
    """리로스쿨 엑셀 HTML 테이블(.xls)에서 행/셀 텍스트를 추출하는 경량 파서."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._current_row: list[str] | None = None
        self._current_cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        if tag_lower == "tr":
            self._current_row = []
        elif tag_lower in ("td", "th"):
            self._current_cell = []
        elif tag_lower == "br" and self._current_cell is not None:
            self._current_cell.append("\n")

    def handle_data(self, data: str) -> None:
        if self._current_cell is not None:
            self._current_cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower in ("td", "th") and self._current_row is not None and self._current_cell is not None:
            self._current_row.append("".join(self._current_cell).strip())
            self._current_cell = None
        elif tag_lower == "tr" and self._current_row is not None:
            if any(cell != "" for cell in self._current_row):
                self.rows.append(self._current_row)
            self._current_row = None


def normalize_class_code(raw: str) -> tuple[str, int, int]:
    """다양한 학급 표기('308', '3-8', '3-08', '3학년 8반')를 정규화(class_code, grade, class_no)한다."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return "", 0, 0

    m = _GRADE_CLASS_RE.fullmatch(cleaned)
    if m:
        grade, cls = int(m.group(1)), int(m.group(2))
        return f"{grade}{cls:02d}", grade, cls

    m = _DASH_CLASS_RE.fullmatch(cleaned)
    if m:
        grade, cls = int(m.group(1)), int(m.group(2))
        return f"{grade}{cls:02d}", grade, cls

    if cleaned.isdigit():
        if len(cleaned) == 3:
            grade, cls = int(cleaned[0]), int(cleaned[1:])
            if 1 <= grade <= 6 and cls >= 1:
                return f"{grade}{cls:02d}", grade, cls
        elif len(cleaned) == 2:
            grade, cls = int(cleaned[0]), int(cleaned[1])
            if 1 <= grade <= 6 and cls >= 1:
                return f"{grade}{cls:02d}", grade, cls

    return cleaned, 0, 0


def format_class_display_name(class_code: str, grade: int, class_no: int) -> str:
    if grade > 0 and class_no > 0:
        return f"{grade}학년 {class_no}반"
    if class_no > 0:
        return f"{class_no}반"
    return class_code


def parse_student_class_info(
    student_id: str,
    fallback_seq: int = 1,
    source_hint: str = "",
) -> tuple[str, int, int, int]:
    """학번에서 (class_code, grade, class_no, number_in_class)를 추출한다."""
    sid = (student_id or "").strip()

    # 1) 5자리 표준 학번: 10101 -> 1학년 1반 1번 / 31028 -> 3학년 10반 28번
    if sid.isdigit() and len(sid) == 5:
        grade = int(sid[0])
        class_no = int(sid[1:3])
        num = int(sid[3:5])
        if 1 <= grade <= 6 and class_no >= 1:
            return f"{grade}{class_no:02d}", grade, class_no, num or fallback_seq

    # 2) 4자리 학번: 2305 -> 2학년 3반 5번
    if sid.isdigit() and len(sid) == 4:
        grade = int(sid[0])
        class_no = int(sid[1])
        num = int(sid[2:4])
        if 1 <= grade <= 6 and class_no >= 1:
            return f"{grade}{class_no:02d}", grade, class_no, num or fallback_seq

    # 3) 구분자 포함 학번: 3-8-01 / 3.08.01
    m = _STUDENT_DASH_RE.fullmatch(sid)
    if m:
        grade, class_no, num = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return f"{grade}{class_no:02d}", grade, class_no, num or fallback_seq

    # 4) 파일명/시트명 힌트에서 추출 (예: 3학년2반.xls, 2반.xls)
    hint_stem = Path(source_hint).stem if source_hint else ""
    code, grade, class_no = normalize_class_code(hint_stem)
    if code and grade > 0:
        return code, grade, class_no, fallback_seq
    m_cls = re.search(r"(\d+)반", hint_stem)
    if m_cls:
        c_no = int(m_cls.group(1))
        return f"C{c_no:02d}", 0, c_no, fallback_seq

    return "기타", 0, 0, fallback_seq


def _normalize_period_header(raw: str) -> str | None:
    cleaned = (raw or "").strip()
    m = _PERIOD_HEADER_RE.fullmatch(cleaned)
    if not m:
        return None
    return f"{m.group(1)}{int(m.group(2))}"


def _parse_period_code(period_code: str) -> tuple[str, int]:
    m = _PERIOD_HEADER_RE.fullmatch(period_code)
    if not m:
        raise ValueError(f"잘못된 교시 코드 형식입니다: {period_code}")
    return m.group(1), int(m.group(2))


def _split_cell(cell_value: str) -> tuple[str, str] | None:
    cleaned = (cell_value or "").strip()
    if not cleaned:
        return None
    parts = [part.strip() for part in cleaned.splitlines() if part.strip()]
    if not parts:
        return None
    if len(parts) == 1 and " / " in parts[0]:
        sub_parts = [p.strip() for p in parts[0].split(" / ", 1)]
        if sub_parts[0]:
            return sub_parts[0], sub_parts[1]
    subject = parts[0]
    room_code = parts[1] if len(parts) > 1 else ""
    return subject, room_code


def classify_subject(subject: str, config: SchoolConfig | None = None) -> str:
    cfg = config or SchoolConfig()
    for prefix in cfg.study_hall_prefixes:
        if prefix and subject.startswith(prefix):
            return "공강"
    if subject in cfg.creative_activity_subjects:
        return "창체"
    return "교과"


def _read_html_table_bytes(raw: bytes, filename: str) -> list[list[str]]:
    text: str | None = None
    for encoding in ("utf-8-sig", "utf-8", "cp949", "euc-kr"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError(f"파일 인코딩을 해석할 수 없습니다: {filename}")

    parser = _HTMLTableParser()
    parser.feed(text)
    if not parser.rows:
        raise ValueError(f"HTML 테이블 데이터를 찾을 수 없습니다: {filename}")
    return parser.rows


def _extract_tables_from_bytes(filename: str, raw: bytes) -> list[tuple[str, list[list[str]]]]:
    """업로드된 .xlsx 또는 .xls(HTML) 파일에서 (출처명, 2차원 행 리스트) 목록을 추출한다."""
    ext = Path(filename).suffix.lower()
    is_zip_xlsx = raw[:4] == b"PK\x03\x04"

    if ext == ".xlsx" or is_zip_xlsx:
        wb = load_workbook(BytesIO(raw), data_only=True, read_only=True)
        tables: list[tuple[str, list[list[str]]]] = []
        try:
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                rows: list[list[str]] = []
                for row in ws.iter_rows(values_only=True):
                    str_row = [
                        "" if cell is None else str(cell).strip()
                        for cell in row
                    ]
                    if any(cell != "" for cell in str_row):
                        rows.append(str_row)
                if rows:
                    tables.append((f"{filename}::{sheet_name}", rows))
        finally:
            wb.close()
        return tables

    if ext in (".xls", ".html", ".htm"):
        rows = _read_html_table_bytes(raw, filename)
        return [(filename, rows)]

    raise ValueError(
        f"지원하지 않는 파일 형식입니다 ({filename}). 리로스쿨 .xls 또는 표준 .xlsx 파일을 업로드해 주세요."
    )


def _detect_table_kind_and_header(
    rows: list[list[str]],
) -> tuple[str | None, int, dict[str, int], list[tuple[int, str]]]:
    """테이블 상위 5행 내에서 헤더 행을 찾아 ('teacher' | 'student' | None, header_idx, meta_cols, period_cols)를 반환한다."""
    for row_idx in range(min(5, len(rows))):
        row = [c.strip() for c in rows[row_idx]]
        period_cols: list[tuple[int, str]] = []
        for col_idx, cell in enumerate(row):
            p_code = _normalize_period_header(cell)
            if p_code:
                period_cols.append((col_idx, p_code))

        if len(period_cols) < 5:
            continue

        # 헤더 앞부분에서 메타 컬럼 위치 식별
        first_p_col = period_cols[0][0]
        header_prefix = [c.replace(" ", "") for c in row[:first_p_col]]

        name_col = next((i for i, h in enumerate(header_prefix) if h in ("이름", "성명", "교사명", "학생명")), -1)
        seq_col = next((i for i, h in enumerate(header_prefix) if h in ("순번", "번호", "No", "NO")), -1)
        homeroom_col = next((i for i, h in enumerate(header_prefix) if "담임" in h), -1)
        student_id_col = next((i for i, h in enumerate(header_prefix) if h in ("학번", "학생번호")), -1)

        if name_col == -1 and first_p_col >= 2:
            name_col = 1
        if seq_col == -1 and first_p_col >= 1:
            seq_col = 0

        if homeroom_col != -1:
            return (
                "teacher",
                row_idx,
                {"seq": seq_col, "name": name_col, "homeroom": homeroom_col},
                period_cols,
            )
        if student_id_col != -1:
            return (
                "student",
                row_idx,
                {"seq": seq_col, "name": name_col, "student_id": student_id_col},
                period_cols,
            )

    return None, -1, {}, []


def parse_uploaded_files(
    files: Sequence[tuple[str, bytes]],
    config: SchoolConfig | None = None,
) -> SchoolDataset:
    """업로드된 .xls/.xlsx 파일 묶음을 자동 판별하여 전학년 통합 SchoolDataset으로 파싱한다."""
    cfg = config or SchoolConfig()
    if not files:
        raise ValueError("업로드된 시간표 파일이 없습니다.")

    teacher_tables: list[tuple[str, list[list[str]], int, dict[str, int], list[tuple[int, str]]]] = []
    student_tables: list[tuple[str, list[list[str]], int, dict[str, int], list[tuple[int, str]]]] = []

    for filename, raw in files:
        for source_name, rows in _extract_tables_from_bytes(filename, raw):
            kind, header_idx, meta_cols, period_cols = _detect_table_kind_and_header(rows)
            if kind == "teacher":
                teacher_tables.append((source_name, rows, header_idx, meta_cols, period_cols))
            elif kind == "student":
                student_tables.append((source_name, rows, header_idx, meta_cols, period_cols))

    if not teacher_tables:
        raise ValueError(
            "교사 시간표(헤더에 '담임' 열과 '월1~금N' 교시 열 포함)를 찾지 못했습니다. "
            "선생님_시간표.xls 또는 표준 .xlsx의 '교사시간표' 시트를 함께 업로드해 주세요."
        )
    if not student_tables:
        raise ValueError(
            "학생 시간표(헤더에 '학번' 열과 '월1~금N' 교시 열 포함)를 찾지 못했습니다. "
            "학급별 .xls 파일 또는 표준 .xlsx의 '학생시간표' 시트를 함께 업로드해 주세요."
        )

    # 전체 기간(교시) 순서 통합
    day_order = {d: i for i, d in enumerate(cfg.days)}
    all_period_set: set[str] = set()
    for _, _, _, _, p_cols in teacher_tables + student_tables:
        for _, p_code in p_cols:
            all_period_set.add(p_code)

    sorted_periods = tuple(
        sorted(
            all_period_set,
            key=lambda code: (
                day_order.get(_parse_period_code(code)[0], 99),
                _parse_period_code(code)[1],
            ),
        )
    )
    period_order_map = {code: idx for idx, code in enumerate(sorted_periods)}
    max_period = max((_parse_period_code(code)[1] for code in sorted_periods), default=7)

    # 1) 교사 시간표 파싱
    slot_to_teachers: dict[tuple[str, str, str], list[str]] = {}
    homeroom_by_class_code: dict[str, str] = {}
    raw_teachers_by_name: dict[str, tuple[int, str, str, str | None]] = {}
    teacher_cells_map: dict[tuple[str, str], TeacherCellRecord] = {}
    seq_counter = 0

    for source_name, rows, header_idx, meta_cols, period_cols in teacher_tables:
        for row in rows[header_idx + 1 :]:
            seq_counter += 1
            raw_seq = row[meta_cols["seq"]].strip() if 0 <= meta_cols["seq"] < len(row) else ""
            seq_no = int(raw_seq) if raw_seq.isdigit() else seq_counter

            raw_name = row[meta_cols["name"]].strip() if 0 <= meta_cols["name"] < len(row) else ""
            raw_hr = row[meta_cols["homeroom"]].strip() if 0 <= meta_cols["homeroom"] < len(row) else ""

            # 완전 빈 행 건너뛰기
            has_any_cell = any(
                col_idx < len(row) and row[col_idx].strip()
                for col_idx, _ in period_cols
            )
            if not raw_name and not raw_hr and not has_any_cell:
                continue

            teacher_name = raw_name or f"미기재교사({seq_no}번)"
            hr_class_code, _, _ = normalize_class_code(raw_hr)
            norm_hr_code: str | None = hr_class_code or None
            if norm_hr_code:
                homeroom_by_class_code[norm_hr_code] = teacher_name

            raw_teachers_by_name[teacher_name] = (seq_no, teacher_name, raw_hr, norm_hr_code)

            for col_idx, period_code in period_cols:
                if col_idx >= len(row):
                    continue
                parsed_cell = _split_cell(row[col_idx])
                if parsed_cell is None:
                    continue
                subject, room_code = parsed_cell
                day, period_no = _parse_period_code(period_code)
                teacher_cells_map[(teacher_name, period_code)] = TeacherCellRecord(
                    teacher_name=teacher_name,
                    day=day,
                    period_no=period_no,
                    period_code=period_code,
                    period_order=period_order_map[period_code],
                    subject=subject,
                    room_code=room_code,
                )
                teachers_for_slot = slot_to_teachers.setdefault((period_code, subject, room_code), [])
                if teacher_name not in teachers_for_slot:
                    teachers_for_slot.append(teacher_name)

    # 2) 학생 시간표 파싱 (전학년 통합 — 학번에서 학년/반 자동 추출)
    students_by_id: dict[str, StudentRecord] = {}
    enrollments_by_key: dict[tuple[str, str], EnrollmentRecord] = {}
    class_meta_map: dict[str, tuple[int, int]] = {}
    unmatched_set: set[tuple[str, str, str]] = set()
    active_teacher_names: set[str] = set()

    for source_name, rows, header_idx, meta_cols, period_cols in student_tables:
        file_seq = 0
        for row in rows[header_idx + 1 :]:
            raw_name = row[meta_cols["name"]].strip() if 0 <= meta_cols["name"] < len(row) else ""
            raw_sid = row[meta_cols["student_id"]].strip() if 0 <= meta_cols["student_id"] < len(row) else ""
            if not raw_sid and not raw_name:
                continue
            file_seq += 1
            raw_seq = row[meta_cols["seq"]].strip() if 0 <= meta_cols["seq"] < len(row) else ""
            seq_in_class = int(raw_seq) if raw_seq.isdigit() else file_seq
            student_id = raw_sid or f"S{file_seq:04d}"
            student_name = raw_name or student_id

            class_code, grade, class_no, num_in_class = parse_student_class_info(
                student_id=student_id,
                fallback_seq=seq_in_class,
                source_hint=source_name.split("::")[0],
            )
            class_meta_map[class_code] = (grade, class_no)
            students_by_id[student_id] = StudentRecord(
                student_id=student_id,
                class_code=class_code,
                grade=grade,
                class_no=class_no,
                number_in_class=num_in_class,
                name=student_name,
            )

            for col_idx, period_code in period_cols:
                if col_idx >= len(row):
                    continue
                parsed_cell = _split_cell(row[col_idx])
                if parsed_cell is None:
                    continue
                subject, target_room = parsed_cell
                slot_key = (period_code, subject, target_room)
                matched_teachers = slot_to_teachers.get(slot_key, [])

                if not matched_teachers:
                    # 교실 표기 차이('3-1' vs '301') 2차 매칭 시도
                    norm_target_room, _, _ = normalize_class_code(target_room)
                    if norm_target_room and norm_target_room != target_room:
                        matched_teachers = slot_to_teachers.get(
                            (period_code, subject, norm_target_room), []
                        )

                if not matched_teachers:
                    unmatched_set.add(slot_key)
                    teacher_name = ""
                else:
                    teacher_name = ", ".join(matched_teachers)
                    active_teacher_names.update(matched_teachers)

                enrollments_by_key[(student_id, period_code)] = EnrollmentRecord(
                    student_id=student_id,
                    period_code=period_code,
                    subject=subject,
                    room_code=target_room,
                    teacher_name=teacher_name,
                )

    if not students_by_id:
        raise ValueError("학생 시간표에서 유효한 학생 행을 찾지 못했습니다.")

    # 3) 학급·수강 인원 집계
    students = sorted(
        students_by_id.values(),
        key=lambda s: (s.grade, s.class_no, s.number_in_class, s.student_id),
    )
    enrollments = list(enrollments_by_key.values())

    class_student_counts: dict[str, int] = {}
    for st in students:
        class_student_counts[st.class_code] = class_student_counts.get(st.class_code, 0) + 1

    classes: list[ClassRecord] = []
    for class_code, (grade, class_no) in sorted(
        class_meta_map.items(),
        key=lambda item: (item[1][0], item[1][1], item[0]),
    ):
        hr_teacher = homeroom_by_class_code.get(class_code, "")
        if hr_teacher:
            active_teacher_names.add(hr_teacher)
        classes.append(
            ClassRecord(
                class_code=class_code,
                grade=grade,
                class_no=class_no,
                display_name=format_class_display_name(class_code, grade, class_no),
                room_code=class_code,
                homeroom_teacher=hr_teacher,
                student_count=class_student_counts.get(class_code, 0),
            )
        )

    lesson_counts: dict[tuple[str, str, str], int] = {}
    lesson_teacher_lookup: dict[tuple[str, str, str], str] = {}
    for enr in enrollments:
        key = (enr.period_code, enr.subject, enr.room_code)
        lesson_counts[key] = lesson_counts.get(key, 0) + 1
        if enr.teacher_name and key not in lesson_teacher_lookup:
            lesson_teacher_lookup[key] = enr.teacher_name

    lessons: list[LessonRecord] = []
    for (period_code, subject, room_code), count in sorted(
        lesson_counts.items(),
        key=lambda item: (period_order_map.get(item[0][0], 999), item[0][2], item[0][1]),
    ):
        day, period_no = _parse_period_code(period_code)
        t_name = lesson_teacher_lookup.get((period_code, subject, room_code), "")
        lessons.append(
            LessonRecord(
                day=day,
                period_no=period_no,
                period_code=period_code,
                period_order=period_order_map.get(period_code, 999),
                subject=subject,
                room_code=room_code,
                teacher_name=t_name,
                category=classify_subject(subject, cfg),
                student_count=count,
            )
        )

    valid_class_codes = {c.class_code for c in classes}
    teachers: list[TeacherRecord] = []
    for seq_no, t_name, raw_hr, norm_hr in sorted(
        raw_teachers_by_name.values(), key=lambda x: (x[0], x[1])
    ):
        matched_hr_class = norm_hr if norm_hr in valid_class_codes else None
        is_active = (t_name in active_teacher_names) or (matched_hr_class is not None)
        teachers.append(
            TeacherRecord(
                seq_no=seq_no,
                name=t_name,
                homeroom_code=raw_hr,
                homeroom_class_code=matched_hr_class,
                is_active=is_active,
            )
        )

    return SchoolDataset(
        periods=sorted_periods,
        max_period=max_period,
        teachers=teachers,
        teacher_cells=list(teacher_cells_map.values()),
        classes=classes,
        students=students,
        lessons=lessons,
        enrollments=enrollments,
        unmatched_slots=sorted(unmatched_set),
        detected_teacher_sources=[t[0] for t in teacher_tables],
        detected_student_sources=[s[0] for s in student_tables],
    )


def parse_directory(
    data_dir: Path,
    config: SchoolConfig | None = None,
) -> SchoolDataset:
    """지정 디렉터리 내 모든 .xls/.xlsx 파일을 읽어 SchoolDataset으로 파싱한다."""
    candidates = sorted(
        p
        for p in data_dir.iterdir()
        if p.is_file() and p.suffix.lower() in (".xls", ".xlsx") and not p.name.startswith("~$")
    )
    if not candidates:
        raise FileNotFoundError(f"시간표 파일(.xls/.xlsx)을 찾을 수 없습니다: {data_dir}")
    file_blobs = [(p.name, p.read_bytes()) for p in candidates]
    return parse_uploaded_files(file_blobs, config=config)
