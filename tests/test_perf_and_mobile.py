from __future__ import annotations

from pathlib import Path
import re

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_gzip_immutable_caching_icons_security_headers_and_lazy_admin(populated_app_client):
    client, _ = populated_app_client

    # 1) HTML GZip 압축, 보안 헤더, SEO 메타, 버전 정적 자산, defer JS
    hr = client.get(
        "/homeroom?class_code=101&date=2026-11-23&day=월",
        headers={"Accept-Encoding": "gzip"},
    )
    assert hr.status_code == 200
    assert hr.headers.get("content-encoding") == "gzip"
    assert hr.headers.get("x-content-type-options") == "nosniff"
    assert hr.headers.get("x-frame-options") == "SAMEORIGIN"
    assert '<meta name="description"' in hr.text
    assert re.search(r'/static/styles\.css\?v=[0-9a-f]{8}', hr.text)
    assert re.search(r'/static/mobile\.css\?v=[0-9a-f]{8}', hr.text)
    assert re.search(r'<script src="/static/realtime\.js\?v=[0-9a-f]{8}" defer></script>', hr.text)

    v_css = re.search(r'(/static/styles\.css\?v=[0-9a-f]{8})', hr.text).group(1)
    css_res = client.get(v_css)
    assert css_res.status_code == 200
    assert "immutable" in css_res.headers.get("cache-control", "")

    # 2) 실제 바이너리 아이콘 3종 서빙
    ico = client.get("/favicon.ico")
    assert ico.status_code == 200
    assert ico.content[:4] == b"\x00\x00\x01\x00"

    svg = client.get("/favicon.svg")
    assert svg.status_code == 200
    assert "<svg" in svg.text

    png = client.get("/apple-touch-icon.png")
    assert png.status_code == 200
    assert png.content[:8] == b"\x89PNG\r\n\x1a\n"

    # 3) 관리자 기본 탭(반별)은 학생별/시간표 수정 DOM을 지연 로딩
    adm = client.get("/admin?class_code=101&date=2026-11-23&day=월")
    assert adm.status_code == 200
    assert 'data-students-loaded="0"' in adm.text
    assert 'data-admin-student-row="10101"' not in adm.text
    assert 'data-admin-tab="settings"' in adm.text

    # 학생별 탭 직접 접근 시 학년 필터 및 전학년 행 렌더링
    adm_st = client.get("/admin?tab=students&date=2026-11-23&day=월")
    assert adm_st.status_code == 200
    assert 'data-grade-filter="1"' in adm_st.text
    assert 'data-grade-filter="2"' in adm_st.text
    assert 'data-grade-filter="3"' in adm_st.text
    assert 'data-admin-student-row="10101"' in adm_st.text
    assert 'data-admin-student-row="30206"' in adm_st.text


def test_desktop_css_min_font_size_and_mobile_isolation():
    desktop_css = (PROJECT_ROOT / "app" / "static" / "styles.css").read_text(encoding="utf-8")
    # @media 블록 제거 후 데스크톱 전역 font-size가 모두 >= 14px인지 검증
    cleaned = re.sub(r"@media\b[^{]*\{(?:[^{}]|\{[^{}]*\})*\}", "", desktop_css, flags=re.S)
    sizes = [float(m) for m in re.findall(r"font-size\s*:\s*([0-9.]+)px", cleaned)]
    assert sizes, "No px font sizes found"
    assert min(sizes) >= 14.0, f"Desktop font size below 14px found: {min(sizes)}px"

    mobile_css = (PROJECT_ROOT / "app" / "static" / "mobile.css").read_text(encoding="utf-8")
    outside_media = re.sub(r"@media\b[^{]*\{(?:[^{}]|\{[^{}]*\})*\}", "", mobile_css, flags=re.S)
    assert "font-size:" not in outside_media


def test_repository_contains_zero_school_specific_hardcoding():
    """공개 저장소 내 소스·템플릿·테스트에 특정 학교명·도메인 하드코딩이 없는지 확인한다."""
    forbidden = ("ymk_recent_teacher", "siamese.one", "YMK_Timetable")
    for folder in ("app", "tests"):
        for f in (PROJECT_ROOT / folder).rglob("*"):
            if f.is_file() and f.suffix in (".py", ".html", ".js", ".css") and f.name != "test_perf_and_mobile.py":
                txt = f.read_text(encoding="utf-8", errors="ignore")
                for bad in forbidden:
                    assert bad not in txt, f"Found {bad} in {f}"


def test_launch_scripts_line_endings_and_encoding():
    bat_raw = (PROJECT_ROOT / "start.bat").read_bytes()
    assert not bat_raw.startswith(b"\xef\xbb\xbf"), "start.bat must not have UTF-8 BOM"
    assert b"\r\n" in bat_raw and b"\n" not in bat_raw.replace(b"\r\n", b""), "start.bat must use strict CRLF"
    bat_text = bat_raw.decode("utf-8")
    assert "chcp 65001" in bat_text
    assert 'cd /d "%~dp0"' in bat_text

    sh_raw = (PROJECT_ROOT / "start.sh").read_bytes()
    assert b"\r\n" not in sh_raw, "start.sh must use LF line endings"
