from __future__ import annotations

from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from app.config import SchoolConfig, save_school_config
from app.database import sync_uploaded_files_to_db
from app.main import create_app
from app.xlsx_template import build_standard_xlsx_bytes

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def empty_app_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """빈 상태(초기 설정 전)의 격리된 data 디렉터리와 환경변수 초기화."""
    monkeypatch.delenv("ACCESS_PIN", raising=False)
    monkeypatch.delenv("ADMIN_PIN", raising=False)
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    return tmp_path / "data"


@pytest.fixture()
def populated_app_client(empty_app_dir: Path):
    """1~3학년 가상 샘플 데이터가 채워진 TestClient."""
    cfg = SchoolConfig(school_name="가상고등학교")
    save_school_config(cfg, empty_app_dir / "config.json")
    sample_xlsx = build_standard_xlsx_bytes(config=cfg, include_full_sample=True)
    sync_uploaded_files_to_db(
        files=[("sample_timetable.xlsx", sample_xlsx)],
        db_path=empty_app_dir / "timetable.db",
        config=cfg,
        uploads_dir=empty_app_dir / "uploads",
    )
    app = create_app(data_dir=empty_app_dir)
    with TestClient(app) as client:
        yield client, empty_app_dir
