from __future__ import annotations

from pathlib import Path
import pytest

from app.admin_service import update_student_period_enrollment
from app.config import SchoolConfig
from app.database import get_dashboard_summary, sync_uploaded_files_to_db
from app.homeroom import get_class_timetable, list_classes
from app.parser import normalize_class_code, parse_student_class_info, parse_uploaded_files
from app.subject import list_teachers
from app.xlsx_template import (
    build_fictional_riroschool_xls_files,
    build_standard_xlsx_bytes,
)


def test_class_code_and_student_id_normalization_across_formats():
    assert normalize_class_code("308") == ("308", 3, 8)
    assert normalize_class_code("3-8") == ("308", 3, 8)
    assert normalize_class_code("3-08") == ("308", 3, 8)
    assert normalize_class_code("3학년 8반") == ("308", 3, 8)
    assert normalize_class_code("1학년10반") == ("110", 1, 10)

    assert parse_student_class_info("10101") == ("101", 1, 1, 1)
    assert parse_student_class_info("31028") == ("310", 3, 10, 28)
    assert parse_student_class_info("2305") == ("203", 2, 3, 5)
    assert parse_student_class_info("2-3-05") == ("203", 2, 3, 5)


def test_dual_format_all_grade_parsing_xlsx_and_riroschool_xls(tmp_path: Path):
    cfg = SchoolConfig()

    # 1) 표준 .xlsx 1파일 통합 업로드 (1~3학년 6개반 36명, 교사 12명)
    xlsx_bytes = build_standard_xlsx_bytes(config=cfg, include_full_sample=True)
    ds_xlsx = parse_uploaded_files([("임의파일명_시간표.xlsx", xlsx_bytes)], config=cfg)

    assert len(ds_xlsx.classes) == 6
    assert [c.class_code for c in ds_xlsx.classes] == ["101", "102", "201", "202", "301", "302"]
    assert len(ds_xlsx.students) == 36
    assert len(ds_xlsx.teachers) == 12
    assert ds_xlsx.unmatched_slots == []

    # 2) 리로스쿨 HTML .xls 다중 파일 업로드 (임의 파일명이어도 헤더로 자동 판별)
    xls_files = build_fictional_riroschool_xls_files(config=cfg)
    renamed_xls = [(f"export_{idx}.xls", blob) for idx, (_, blob) in enumerate(xls_files)]
    ds_xls = parse_uploaded_files(renamed_xls, config=cfg)

    assert [c.class_code for c in ds_xls.classes] == ["101", "102", "201", "202", "301", "302"]
    assert len(ds_xls.students) == len(ds_xlsx.students)
    assert len(ds_xls.lessons) == len(ds_xlsx.lessons)
    assert ds_xls.unmatched_slots == []

    # 3) DB 동기화 후 전학년 학급/담임 정상 매핑 확인
    db_path = tmp_path / "all_grade.db"
    summary = sync_uploaded_files_to_db(renamed_xls, db_path=db_path, config=cfg)
    assert summary["grades"] == [1, 2, 3]
    assert summary["class_count"] == 6
    assert summary["student_count"] == 36

    classes = list_classes(db_path)
    assert classes[0]["display_name"] == "1학년 1반"
    assert classes[-1]["display_name"] == "3학년 2반"

    teachers = list_teachers(db_path)
    hr_badges = {t["name"]: t["homeroom_badge"] for t in teachers if t["is_homeroom"]}
    assert hr_badges["강민수"] == "1-1 담임"
    assert hr_badges["임채원"] == "3-2 담임"


def test_enrollment_overrides_survive_reupload(tmp_path: Path):
    cfg = SchoolConfig()
    db_path = tmp_path / "override_test.db"
    xlsx_bytes = build_standard_xlsx_bytes(config=cfg, include_full_sample=True)
    sync_uploaded_files_to_db([("sample.xlsx", xlsx_bytes)], db_path=db_path, config=cfg)

    # 30101 월5: 원래 운동과건강E1(체육관) -> 운동과건강E2(운동장)로 변경
    tt_before = get_class_timetable(db_path, class_code="301", config=cfg)
    st_before = next(s for s in tt_before["students"] if s["student_id"] == "30101")
    assert st_before["schedule"]["월5"]["subject"] == "운동과건강E1"

    from app.admin_service import get_student_timetable_editor_data

    editor = get_student_timetable_editor_data(db_path, student_id="30101", config=cfg)
    e2_opt = next(
        opt for opt in editor["options_by_period"]["월5"] if opt["subject"] == "운동과건강E2"
    )
    update_student_period_enrollment(
        db_path, student_id="30101", period_code="월5", lesson_id=e2_opt["lesson_id"], config=cfg
    )

    # 원본 시간표를 다시 업로드해도 관리자 수정 내역이 그대로 유지되어야 함
    sync_uploaded_files_to_db([("sample_v2.xlsx", xlsx_bytes)], db_path=db_path, config=cfg)
    tt_after = get_class_timetable(db_path, class_code="301", config=cfg)
    st_after = next(s for s in tt_after["students"] if s["student_id"] == "30101")
    assert st_after["schedule"]["월5"]["subject"] == "운동과건강E2"
    assert st_after["schedule"]["월5"]["room_code"] == "운동장"


def test_missing_teacher_or_student_file_raises_helpful_error():
    xls_files = build_fictional_riroschool_xls_files()
    only_teacher = [xls_files[0]]
    only_students = xls_files[1:]

    with pytest.raises(ValueError, match="학생 시간표"):
        parse_uploaded_files(only_teacher)
    with pytest.raises(ValueError, match="교사 시간표"):
        parse_uploaded_files(only_students)
