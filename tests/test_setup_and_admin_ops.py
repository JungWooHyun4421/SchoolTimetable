from __future__ import annotations

from io import BytesIO
from pathlib import Path
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.main import create_app
from app.xlsx_template import build_fictional_riroschool_xls_files, build_standard_xlsx_bytes


def test_empty_db_redirects_to_setup_and_supports_template_and_uploads(empty_app_dir: Path):
    app = create_app(data_dir=empty_app_dir)
    with TestClient(app) as client:
        # 1) 데이터 없을 때 / 및 /admin 접속 -> /setup으로 자동 리다이렉트
        for path in ("/", "/admin"):
            r = client.get(path, follow_redirects=False)
            assert r.status_code == 303
            assert r.headers["location"] == "/setup"

        setup_res = client.get("/setup")
        assert setup_res.status_code == 200
        assert "처음 오셨나요?" in setup_res.text
        assert "/api/template/standard.xlsx" in setup_res.text

        # 2) 표준 .xlsx 양식 다운로드 검증
        tpl_res = client.get("/api/template/standard.xlsx")
        assert tpl_res.status_code == 200
        assert tpl_res.content[:4] == b"PK\x03\x04"
        wb = load_workbook(BytesIO(tpl_res.content))
        assert set(wb.sheetnames) >= {"안내", "교사시간표", "학생시간표"}
        wb.close()

        # 3) 학교 설정 저장 (학교명 + 시정표 + 선택형 관리자 PIN)
        cfg_res = client.post(
            "/api/settings",
            json={
                "school_name": "미래고등학교",
                "lunch_after_period": 4,
                "lunch_schedule": ["12:10", "13:10"],
                "period_schedule": {
                    "1": ["08:20", "09:10"],
                    "2": ["09:20", "10:10"],
                    "3": ["10:20", "11:10"],
                    "4": ["11:20", "12:10"],
                    "5": ["13:10", "14:00"],
                    "6": ["14:10", "15:00"],
                    "7": ["15:10", "16:00"],
                },
                "admin_pin": "7788",
            },
        )
        assert cfg_res.status_code == 200
        assert cfg_res.json()["config"]["school_name"] == "미래고등학교"
        assert cfg_res.json()["config"]["admin_pin_enabled"] is True

        # 4) 리로스쿨 .xls 다중 파일 업로드 (관리자 PIN 쿠키가 자동 갱신되어 바로 업로드 가능!)
        xls_files = build_fictional_riroschool_xls_files()
        multipart = [
            ("files", (fname, blob, "application/vnd.ms-excel"))
            for fname, blob in xls_files
        ]
        up_res = client.post("/api/upload", files=multipart)
        assert up_res.status_code == 200
        summary = up_res.json()["summary"]
        assert summary["populated"] is True
        assert summary["grades"] == [1, 2, 3]
        assert summary["student_count"] == 36

        # 5) 데이터 등록 후 /setup은 /admin?tab=settings로 리다이렉트, /는 선생님 선택 표시
        after_setup = client.get("/setup", follow_redirects=False)
        assert after_setup.status_code == 303
        assert after_setup.headers["location"] == "/admin?tab=settings"

        home = client.get("/")
        assert home.status_code == 200
        assert "미래고등학교" in home.text
        assert "강민수" in home.text
        assert "1-1 담임" in home.text
        assert "3-2 담임" in home.text


def test_one_click_sample_load_and_reupload_xlsx(empty_app_dir: Path):
    app = create_app(data_dir=empty_app_dir)
    with TestClient(app) as client:
        res = client.post("/api/upload-sample")
        assert res.status_code == 200
        assert res.json()["summary"]["student_count"] == 36

        # 표준 .xlsx 재업로드
        xlsx_bytes = build_standard_xlsx_bytes(include_full_sample=True)
        res2 = client.post(
            "/api/upload",
            files=[("files", ("all_grades.xlsx", xlsx_bytes, "application/octet-stream"))],
        )
        assert res2.status_code == 200
        assert res2.json()["summary"]["class_count"] == 6
