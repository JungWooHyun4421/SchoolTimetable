from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.config import SchoolConfig


def _build_fictional_all_grade_rows(
    period_codes: list[str],
) -> tuple[list[list[Any]], list[list[Any]]]:
    """개인정보가 전혀 포함되지 않은 1~3학년 가상 샘플 시간표 데이터를 생성한다."""
    # 1학년 2개반(101, 102), 2학년 2개반(201, 202), 3학년 2개반(301, 302) = 6개반 36명, 교사 12명
    teachers_meta = [
        (1, "강민수", "101"),
        (2, "서지연", "102"),
        (3, "윤도현", "201"),
        (4, "한소희", "202"),
        (5, "조현우", "301"),
        (6, "임채원", "302"),
        (7, "신동혁", ""),
        (8, "배수진", ""),
        (9, "오태양", ""),
        (10, "권나연", ""),
        (11, "송재민", ""),
        (12, "류지혜", ""),
    ]

    classes_meta = [
        ("101", 1, 1, ["김민준", "이서연", "박도윤", "최지우", "정하준", "강서윤"]),
        ("102", 1, 2, ["조예준", "윤지호", "장시우", "임수아", "한지안", "오주원"]),
        ("201", 2, 1, ["서유준", "신채원", "권건우", "황하은", "안우진", "송지유"]),
        ("202", 2, 2, ["전선우", "홍아린", "유연우", "고서현", "문도현", "양하윤"]),
        ("301", 3, 1, ["손은우", "배지민", "백시현", "허수빈", "남이준", "심소율"]),
        ("302", 3, 2, ["노현우", "하유진", "곽민서", "성지훈", "차예린", "구태윤"]),
    ]

    # (teacher_name, period_code) -> "과목\n교실"
    t_grid: dict[str, dict[str, str]] = {t[1]: {} for t in teachers_meta}
    # (student_id, period_code) -> "과목\n교실"
    s_grid: dict[str, dict[str, str]] = {}

    def assign(period_code: str, teacher_name: str, subject: str, room: str, student_ids: list[str]) -> None:
        cell = f"{subject}\n{room}"
        t_grid[teacher_name][period_code] = cell
        for sid in student_ids:
            s_grid.setdefault(sid, {})[period_code] = cell

    # 반별 학생 ID 맵
    sids_by_class: dict[str, list[str]] = {}
    student_entries: list[tuple[int, str, str]] = []
    seq = 0
    for c_code, grade, c_no, names in classes_meta:
        sids: list[str] = []
        for idx, name in enumerate(names, start=1):
            seq += 1
            sid = f"{grade}{c_no:02d}{idx:02d}"
            sids.append(sid)
            student_entries.append((seq, name, sid))
        sids_by_class[c_code] = sids

    # 요일별 패턴으로 모든 학년 공통수업 + 선택 이동수업 + 창체 + 공강 구성
    day_subjects = {
        "월": [
            ("공통국어", "강민수", "101", "101"),
            ("공통영어", "서지연", "102", "102"),
            ("수학Ⅰ", "윤도현", "201", "201"),
            ("영어Ⅰ", "한소희", "202", "202"),
            ("독서", "조현우", "301", "301"),
            ("확률과통계", "임채원", "302", "302"),
        ],
        "화": [
            ("통합과학", "신동혁", "과학실1", "101"),
            ("통합사회", "배수진", "102", "102"),
            ("문학", "강민수", "201", "201"),
            ("한국사", "송재민", "202", "202"),
            ("영어독해", "한소희", "301", "301"),
            ("화법과작문", "조현우", "302", "302"),
        ],
        "수": [
            ("공통수학", "임채원", "101", "101"),
            ("공통국어", "강민수", "102", "102"),
            ("물리학Ⅰ", "신동혁", "물리실", "201"),
            ("화학Ⅰ", "오태양", "화학실", "202"),
            ("미적분", "윤도현", "301", "301"),
            ("생명과학Ⅱ", "류지혜", "생명실", "302"),
        ],
        "목": [
            ("체육", "권나연", "체육관", "101"),
            ("음악", "송재민", "음악실", "102"),
            ("미술", "류지혜", "미술실", "201"),
            ("정보", "신동혁", "정보실", "202"),
            ("정치와법", "배수진", "301", "301"),
            ("운동과건강", "오태양", "운동장", "302"),
        ],
        "금": [
            ("진로활동", "강민수", "101", "101"),
            ("진로활동", "서지연", "102", "102"),
            ("동아리", "윤도현", "201", "201"),
            ("동아리", "한소희", "202", "202"),
            ("자율활동", "조현우", "301", "301"),
            ("자율활동", "임채원", "302", "302"),
        ],
    }

    for p_code in period_codes:
        day = p_code[0]
        p_no = int(p_code[1:])
        if p_no == 1:
            for subj, t_name, room, c_code in day_subjects.get(day, day_subjects["월"]):
                assign(p_code, t_name, subj, room, sids_by_class[c_code])
        elif p_no == 2:
            # 1학년 반별 수업
            assign(p_code, "서지연", "공통영어", "101", sids_by_class["101"])
            assign(p_code, "강민수", "공통국어", "102", sids_by_class["102"])
            # 2학년 선택 이동수업 (201+202 섞임)
            g2_a = sids_by_class["201"][:3] + sids_by_class["202"][:3]
            g2_b = sids_by_class["201"][3:] + sids_by_class["202"][3:]
            assign(p_code, "신동혁", "물리학A", "물리실", g2_a)
            assign(p_code, "배수진", "사회문화A", "사회실", g2_b)
            # 3학년 선택 이동수업 (301+302 섞임)
            g3_a = sids_by_class["301"][:3] + sids_by_class["302"][:3]
            g3_b = sids_by_class["301"][3:] + sids_by_class["302"][3:]
            assign(p_code, "오태양", "화학ⅡA", "화학실", g3_a)
            assign(p_code, "권나연", "운동과건강A", "체육관", g3_b)
        elif p_no == 3:
            # 3학년 선택 이동수업 + 공강 포함
            assign(p_code, "임채원", "공통수학", "101", sids_by_class["101"])
            assign(p_code, "신동혁", "통합과학", "과학실1", sids_by_class["102"])
            assign(p_code, "한소희", "영어Ⅰ", "201", sids_by_class["201"])
            assign(p_code, "윤도현", "수학Ⅰ", "202", sids_by_class["202"])
            g3_a = sids_by_class["301"][:4] + sids_by_class["302"][:2]
            g3_b = sids_by_class["301"][4:] + sids_by_class["302"][2:5]
            g3_c = sids_by_class["302"][5:]
            assign(p_code, "조현우", "심화국어B", "301", g3_a)
            assign(p_code, "송재민", "음악감상B", "음악실", g3_b)
            assign(p_code, "류지혜", "공강1", "열람실", g3_c)
        elif p_no == 4:
            assign(p_code, "배수진", "통합사회", "101", sids_by_class["101"])
            assign(p_code, "권나연", "체육", "체육관", sids_by_class["102"])
            assign(p_code, "송재민", "음악", "음악실", sids_by_class["201"])
            assign(p_code, "류지혜", "미술", "미술실", sids_by_class["202"])
            assign(p_code, "윤도현", "기하", "301", sids_by_class["301"])
            assign(p_code, "한소희", "심화영어", "302", sids_by_class["302"])
        elif p_no == 5:
            # 3학년 이동수업 E1 / E2 (시간표 수정 테스트용으로도 최적)
            assign(p_code, "오태양", "생명과학기초", "101", sids_by_class["101"])
            assign(p_code, "류지혜", "미술창작", "102", sids_by_class["102"])
            g2_a = sids_by_class["201"][:2] + sids_by_class["202"][:4]
            g2_b = sids_by_class["201"][2:] + sids_by_class["202"][4:]
            assign(p_code, "강민수", "고전문학", "201", g2_a)
            assign(p_code, "서지연", "영미문학", "202", g2_b)
            g3_e1 = sids_by_class["301"][:3] + sids_by_class["302"][:3]
            g3_e2 = sids_by_class["301"][3:] + sids_by_class["302"][3:]
            assign(p_code, "권나연", "운동과건강E1", "체육관", g3_e1)
            assign(p_code, "신동혁", "운동과건강E2", "운동장", g3_e2)
        elif p_no == 6:
            assign(p_code, "강민수", "자율활동", "101", sids_by_class["101"])
            assign(p_code, "서지연", "자율활동", "102", sids_by_class["102"])
            assign(p_code, "윤도현", "수학탐구", "201", sids_by_class["201"])
            assign(p_code, "한소희", "영어회화", "202", sids_by_class["202"])
            assign(p_code, "배수진", "세계사", "301", sids_by_class["301"])
            assign(p_code, "오태양", "지구과학Ⅱ", "302", sids_by_class["302"])
        elif p_no == 7 and day != "금":
            assign(p_code, "송재민", "동아리", "101", sids_by_class["101"])
            assign(p_code, "류지혜", "동아리", "102", sids_by_class["102"])
            assign(p_code, "오태양", "과학탐구", "과학실1", sids_by_class["201"])
            assign(p_code, "권나연", "스포츠생활", "체육관", sids_by_class["202"])
            assign(p_code, "조현우", "논술", "301", sids_by_class["301"])
            assign(p_code, "임채원", "수학과제탐구", "302", sids_by_class["302"])

    teacher_rows: list[list[Any]] = []
    for seq_no, name, hr in teachers_meta:
        row = [seq_no, name, hr]
        for p_code in period_codes:
            row.append(t_grid[name].get(p_code, ""))
        teacher_rows.append(row)

    student_rows: list[list[Any]] = []
    for seq_no, name, sid in student_entries:
        row = [seq_no, name, sid]
        for p_code in period_codes:
            row.append(s_grid.get(sid, {}).get(p_code, ""))
        student_rows.append(row)

    return teacher_rows, student_rows


def _style_sheet(ws, header_len: int) -> None:
    header_fill = PatternFill(start_color="0066CC", end_color="0066CC", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=10)
    body_font = Font(size=10)
    thin = Side(border_style="thin", color="D1D1D6")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    ws.freeze_panes = "D2"
    ws.row_dimensions[1].height = 24
    for col_idx in range(1, header_len + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border
        width = 8 if col_idx == 1 else (12 if col_idx in (2, 3) else 14)
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    for row_idx in range(2, ws.max_row + 1):
        ws.row_dimensions[row_idx].height = 30
        for col_idx in range(1, header_len + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.font = body_font
            cell.border = border
            cell.alignment = Alignment(
                horizontal="center",
                vertical="center",
                wrap_text=True,
            )


def build_standard_xlsx_bytes(
    config: SchoolConfig | None = None,
    include_full_sample: bool = False,
) -> bytes:
    """표준 .xlsx 시간표 통합 양식(또는 가상 샘플 데이터 포함 파일)을 바이트로 생성한다."""
    cfg = config or SchoolConfig()
    period_codes = list(cfg.all_period_codes)

    wb = Workbook()

    # 1) 안내 시트
    ws_guide = wb.active
    ws_guide.title = "안내"
    guide_lines = [
        ["전학년 이동수업 출석부 — 표준 엑셀 입력 양식 안내"],
        [""],
        ["1. 시트 구성"],
        ["  - '교사시간표' 시트: 순번 | 이름 | 담임 | 월1 ~ 금N"],
        ["  - '학생시간표' 시트: 순번 | 이름 | 학번 | 월1 ~ 금N"],
        [""],
        ["2. 셀 작성 규칙 (가장 중요!)"],
        ["  - 각 교시 셀은 '과목명'과 '교실명'을 줄바꿈(Alt+Enter)으로 구분해 입력합니다."],
        ["    예시) 첫 줄: 수학Ⅰ  /  둘째 줄: 201  (또는 '수학Ⅰ / 201' 형식도 자동 인식)"],
        ["  - 교사시간표와 학생시간표의 (교시, 과목명, 교실명)이 일치하면 담당 교사가 자동 매칭됩니다."],
        [""],
        ["3. 학년·반 자동 인식"],
        ["  - 학생의 학번(예: 10101 → 1학년 1반 1번, 31028 → 3학년 10반 28번, 2-3-05 → 2학년 3반 5번)에서 학년·반을 자동 인식합니다."],
        ["  - 담임 열은 '101', '1-1', '1학년 1반' 모두 자동 인식됩니다."],
        ["  - 1개 학년만 입력하셔도, 1~3학년 전교생을 한 번에 입력하셔도 모두 정상 동작합니다."],
        [""],
        ["4. 업로드 방법"],
        ["  - 예시 행을 지우고 학교 데이터를 채운 뒤, 웹 화면(/setup 또는 /admin → 데이터·설정 탭)에서 이 파일을 그대로 업로드하세요."],
        ["  - 리로스쿨 사용자분들은 이 양식 대신 리로스쿨에서 추출한 .xls 파일들을 그대로 다중 선택해 업로드하셔도 됩니다."],
    ]
    for r_idx, row in enumerate(guide_lines, start=1):
        ws_guide.append(row)
        cell = ws_guide.cell(row=r_idx, column=1)
        if r_idx == 1:
            cell.font = Font(bold=True, size=14, color="0066CC")
        elif row[0].startswith(("1.", "2.", "3.", "4.")):
            cell.font = Font(bold=True, size=11)
        else:
            cell.font = Font(size=10)
    ws_guide.column_dimensions["A"].width = 96

    all_teacher_rows, all_student_rows = _build_fictional_all_grade_rows(period_codes)
    if include_full_sample:
        t_rows = all_teacher_rows
        s_rows = all_student_rows
    else:
        # 양식 다운로드 시에는 참고용 가상 예시 3행씩만 포함
        t_rows = all_teacher_rows[:3]
        s_rows = all_student_rows[:3]

    # 2) 교사시간표 시트
    ws_teacher = wb.create_sheet("교사시간표")
    teacher_header = ["순번", "이름", "담임", *period_codes]
    ws_teacher.append(teacher_header)
    for row in t_rows:
        ws_teacher.append(row)
    _style_sheet(ws_teacher, len(teacher_header))

    # 3) 학생시간표 시트
    ws_student = wb.create_sheet("학생시간표")
    student_header = ["순번", "이름", "학번", *period_codes]
    ws_student.append(student_header)
    for row in s_rows:
        ws_student.append(row)
    _style_sheet(ws_student, len(student_header))

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_fictional_riroschool_xls_files(
    config: SchoolConfig | None = None,
) -> list[tuple[str, bytes]]:
    """테스트·데모용 리로스쿨 HTML .xls 형식 가상 파일 묶음을 생성한다."""
    cfg = config or SchoolConfig()
    period_codes = list(cfg.all_period_codes)
    teacher_rows, student_rows = _build_fictional_all_grade_rows(period_codes)

    def _to_html_table(headers: list[str], rows: list[list[Any]]) -> bytes:
        parts = [
            '<html><head><meta charset="utf-8"></head><body><table>',
            "<tr>" + "".join(f"<th>{h}</th>" for h in headers) + "</tr>",
        ]
        for row in rows:
            tds = []
            for val in row:
                txt = str(val).replace("\n", "<br>")
                tds.append(f"<td>{txt}</td>")
            parts.append("<tr>" + "".join(tds) + "</tr>")
        parts.append("</table></body></html>")
        return "\n".join(parts).encode("utf-8")

    result: list[tuple[str, bytes]] = [
        ("선생님_시간표.xls", _to_html_table(["순번", "이름", "담임", *period_codes], teacher_rows))
    ]

    by_class: dict[str, list[list[Any]]] = {}
    for row in student_rows:
        sid = str(row[2])
        c_code = sid[:3]
        by_class.setdefault(c_code, []).append(row)

    for c_code, rows in sorted(by_class.items()):
        grade = int(c_code[0])
        c_no = int(c_code[1:])
        reindexed = [[idx, r[1], r[2], *r[3:]] for idx, r in enumerate(rows, start=1)]
        result.append(
            (
                f"{grade}학년_{c_no}반.xls",
                _to_html_table(["순번", "이름", "학번", *period_codes], reindexed),
            )
        )
    return result


def write_sample_data_files(sample_dir: Path, config: SchoolConfig | None = None) -> Path:
    sample_dir.mkdir(parents=True, exist_ok=True)
    sample_xlsx = sample_dir / "sample_timetable.xlsx"
    sample_xlsx.write_bytes(build_standard_xlsx_bytes(config=config, include_full_sample=True))
    return sample_xlsx
