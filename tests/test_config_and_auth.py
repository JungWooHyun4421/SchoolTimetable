from __future__ import annotations

from datetime import datetime
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from app.config import (
    SchoolConfig,
    get_current_period_info,
    load_school_config,
    parse_school_config_dict,
    save_school_config,
)
from app.database import sync_uploaded_files_to_db
from app.main import create_app
from app.xlsx_template import build_standard_xlsx_bytes


def test_dynamic_school_config_persistence_and_period_detection(tmp_path: Path):
    cfg = parse_school_config_dict(
        {
            "school_name": "테스트고",
            "lunch_after_period": 3,
            "lunch_schedule": ["11:40", "12:40"],
            "period_schedule": {
                "1": ["08:40", "09:30"],
                "2": ["09:40", "10:30"],
                "3": ["10:40", "11:30"],
                "4": ["12:40", "13:30"],
                "5": ["13:40", "14:30"],
                "6": ["14:40", "15:30"],
            },
        }
    )
    cfg_path = tmp_path / "config.json"
    save_school_config(cfg, cfg_path)
    loaded = load_school_config(cfg_path)

    assert loaded.school_name == "테스트고"
    assert loaded.period_numbers == (1, 2, 3, 4, 5, 6)
    assert loaded.lunch_after_period == 3

    # 월요일 1교시, 점심시간, 일과 종료 판별
    assert get_current_period_info(loaded, datetime(2026, 11, 23, 8, 50))["period_no"] == 1
    assert get_current_period_info(loaded, datetime(2026, 11, 23, 12, 10))["state"] == "lunch"
    assert get_current_period_info(loaded, datetime(2026, 11, 23, 16, 0))["state"] == "after_school"
    assert get_current_period_info(loaded, datetime(2026, 11, 28, 10, 0))["state"] == "weekend"

    # 잘못된 시간 범위 검증
    with pytest.raises(ValueError):
        parse_school_config_dict({"period_schedule": {"1": ["10:00", "09:00"]}})


def test_optional_pin_auth_teacher_and_admin_roles_and_env_precedence(
    empty_app_dir: Path, monkeypatch: pytest.MonkeyPatch
):
    cfg = SchoolConfig(school_name="보안테스트고", access_pin="1111", admin_pin="2222")
    save_school_config(cfg, empty_app_dir / "config.json")
    sync_uploaded_files_to_db(
        files=[("sample.xlsx", build_standard_xlsx_bytes(cfg, include_full_sample=True))],
        db_path=empty_app_dir / "timetable.db",
        config=cfg,
    )

    # 환경변수가 config.json의 PIN보다 우선함
    monkeypatch.setenv("ACCESS_PIN", "3333")
    monkeypatch.setenv("ADMIN_PIN", "9999")

    app = create_app(data_dir=empty_app_dir)
    with TestClient(app) as client:
        assert app.state.config.effective_access_pin == "3333"
        assert app.state.config.effective_admin_pin == "9999"
        assert app.state.config.access_pin_locked_by_env is True
        assert app.state.config.admin_pin_locked_by_env is True

        # 1) 비인증 상태에서 HTML은 /login으로 리다이렉트, API는 401
        r_home = client.get("/", follow_redirects=False)
        assert r_home.status_code == 303
        assert r_home.headers["location"].startswith("/login?role=teacher")

        r_api = client.get("/api/teachers")
        assert r_api.status_code == 401

        # 2) 틀린 PIN 거부
        bad = client.post("/api/auth/login", json={"pin": "1111", "role": "teacher"})
        assert bad.status_code == 401

        # 3) 교사 PIN 로그인 성공 -> 교사 화면 OK, 관리자 화면은 여전히 차단
        ok_t = client.post("/api/auth/login", json={"pin": "3333", "role": "teacher", "next": "//evil.com"})
        assert ok_t.status_code == 200
        assert ok_t.json()["next"] == "/"  # Open Redirect 차단 확인

        assert client.get("/").status_code == 200
        assert client.get("/api/teachers").status_code == 200

        r_adm_blocked = client.get("/admin", follow_redirects=False)
        assert r_adm_blocked.status_code == 303
        assert r_adm_blocked.headers["location"].startswith("/login?role=admin")
        assert client.post("/api/settings", json={"school_name": "해킹고"}).status_code == 401

        # 4) 관리자 PIN 로그인 -> /admin 및 설정 API 통과 (단, env로 잠긴 PIN은 덮어쓰기 불가)
        ok_a = client.post("/api/auth/login", json={"pin": "9999", "role": "admin", "next": "/admin"})
        assert ok_a.status_code == 200
        assert client.get("/admin").status_code == 200

        upd = client.post(
            "/api/settings",
            json={"school_name": "변경된학교", "admin_pin": "0000"},
        )
        assert upd.status_code == 200
        assert app.state.config.school_name == "변경된학교"
        assert app.state.config.effective_admin_pin == "9999"

        # 5) 로그아웃 후 다시 차단
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/teachers").status_code == 401


def test_websocket_enforces_access_pin_when_enabled(
    empty_app_dir: Path, monkeypatch: pytest.MonkeyPatch
):
    cfg = SchoolConfig(school_name="웹소켓고")
    save_school_config(cfg, empty_app_dir / "config.json")
    sync_uploaded_files_to_db(
        files=[("sample.xlsx", build_standard_xlsx_bytes(cfg, include_full_sample=True))],
        db_path=empty_app_dir / "timetable.db",
        config=cfg,
    )
    monkeypatch.setenv("ACCESS_PIN", "4242")

    app = create_app(data_dir=empty_app_dir)
    with TestClient(app) as client:
        # 비인증 WS 연결 거부
        with pytest.raises(Exception):
            with client.websocket_connect("/ws/attendance") as ws:
                ws.receive_text()

        # 인증 후 WS 연결 + ping/pong 정상
        assert client.post("/api/auth/login", json={"pin": "4242", "role": "teacher"}).status_code == 200
        with client.websocket_connect("/ws/attendance") as ws:
            ws.send_text("ping")
            assert ws.receive_text() == "pong"
