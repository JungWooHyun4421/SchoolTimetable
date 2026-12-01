from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.attendance import set_student_absence_reason, set_student_attendance


def test_all_grade_pages_attendance_cascade_reason_and_ws(populated_app_client):
    client, _ = populated_app_client

    # 1) 1학년·2학년·3학년 화면 모두 정상 렌더링
    home = client.get("/")
    assert home.status_code == 200
    assert "가상고등학교" in home.text
    assert "1-1 담임" in home.text
    assert "2-1 담임" in home.text
    assert "3-2 담임" in home.text

    hub_g1 = client.get("/hub?teacher=강민수")
    assert hub_g1.status_code == 200
    assert "1학년 1반" in hub_g1.text

    hr_g2 = client.get("/homeroom?class_code=201&date=2026-11-23&day=월&teacher=윤도현")
    assert hr_g2.status_code == 200
    assert "2학년 1반" in hr_g2.text
    assert "20101" in hr_g2.text

    tt = client.get("/timetable?teacher=권나연")
    assert tt.status_code == 200
    assert "운동과건강E1" in tt.text

    # 2) 실시간 WebSocket 브로드캐스트 검증 (단일/연쇄/사유/반 일괄/시간표 수정)
    with client.websocket_connect("/ws/attendance") as ws1, client.websocket_connect("/ws/attendance") as ws2:
        # 담임 연쇄 출석 (20101 월요일 3교시부터)
        casc = client.post(
            "/api/attendance/homeroom-cascade",
            json={
                "att_date": "2026-11-23",
                "day": "월",
                "from_period_no": 3,
                "student_id": "20101",
                "checked": True,
            },
        )
        assert casc.status_code == 200
        assert casc.json()["period_codes"] == ["월3", "월4", "월5", "월6", "월7"]
        m1 = ws1.receive_json()
        m2 = ws2.receive_json()
        assert m1["type"] == "attendance_bulk_updated"
        assert m2["scope"] == "student_from_period"

        # 담임 결석 사유 저장 -> 교과 출석부(/roster) 읽기 전용 표시
        reason_res = client.post(
            "/api/attendance/reason",
            json={"att_date": "2026-11-23", "student_id": "30101", "reason": "병원 진료"},
        )
        assert reason_res.status_code == 200
        assert ws1.receive_json()["type"] == "reason_updated"
        assert ws2.receive_json()["reason"] == "병원 진료"

        # 15자 초과 사유 거부
        too_long = client.post(
            "/api/attendance/reason",
            json={"att_date": "2026-11-23", "student_id": "30101", "reason": "가" * 16},
        )
        assert too_long.status_code == 400

        # 교과 출석부에서 사유 확인
        sched = client.get("/api/teachers/권나연/schedule").json()
        e1_lesson = next(l for l in sched["lessons"] if l["period_code"] == "월5" and l["subject"] == "운동과건강E1")
        roster_html = client.get(f"/roster?lesson_id={e1_lesson['lesson_id']}&date=2026-11-23").text
        assert "병원 진료" in roster_html

        # 반 전체 일괄 출석 (class_code 기반)
        bulk = client.post(
            "/api/attendance/class-day-bulk",
            json={"att_date": "2026-11-23", "day": "월", "class_code": "101", "checked": True},
        )
        assert bulk.status_code == 200
        assert bulk.json()["class_code"] == "101"
        assert ws1.receive_json()["scope"] == "class_day"
        assert ws2.receive_json()["checked"] is True

        # 관리자 학생 시간표 즉시 수정 + timetable_updated 브로드캐스트
        editor = client.get("/api/admin/students/30101/timetable-editor").json()
        e2_opt = next(o for o in editor["options_by_period"]["월5"] if o["subject"] == "운동과건강E2")
        edit_res = client.post(
            "/api/admin/students/30101/enrollment",
            json={"period_code": "월5", "lesson_id": e2_opt["lesson_id"]},
        )
        assert edit_res.status_code == 200
        ws_tt = ws1.receive_json()
        assert ws_tt["type"] == "timetable_updated"
        assert ws_tt["lesson"]["subject"] == "운동과건강E2"
        ws2.receive_json()


def test_concurrent_sqlite_wal_writes(populated_app_client):
    _, data_dir = populated_app_client
    db_path = data_dir / "timetable.db"
    student_ids = ["10101", "10201", "20101", "20201", "30101", "30201"]

    def worker(idx: int) -> None:
        sid = student_ids[idx % len(student_ids)]
        set_student_attendance(
            db_path=db_path,
            att_date="2026-11-24",
            period_code=f"화{(idx % 6) + 1}",
            student_id=sid,
            status="출석",
        )
        set_student_absence_reason(
            db_path=db_path,
            att_date="2026-11-24",
            student_id=sid,
            reason=f"사유{idx}",
        )

    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(worker, range(36)))
