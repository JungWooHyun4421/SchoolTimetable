from __future__ import annotations

from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field

from app.admin_service import (
    get_admin_snapshot,
    get_student_timetable_editor_data,
    list_all_students_brief,
    update_student_period_enrollment,
)
from app.attendance import (
    get_class_day_attendance,
    get_lesson_attendance_roster,
    mark_class_day_bulk_attendance,
    mark_lesson_bulk_attendance,
    mark_student_day_attendance,
    mark_student_from_period_attendance,
    resolve_day_and_date,
    set_student_absence_reason,
    set_student_attendance,
)
from app.auth import (
    SESSION_COOKIE_NAME,
    SESSION_MAX_AGE_SECONDS,
    authenticate_pin,
    create_session_token,
    is_safe_next_path,
)
from app.config import parse_school_config_dict, save_school_config
from app.database import (
    get_dashboard_summary,
    is_db_populated,
    sync_directory_to_db,
    sync_uploaded_files_to_db,
)
from app.homeroom import (
    get_class_period_distribution,
    get_class_timetable,
    get_student_weekly_timetable,
    list_classes,
)
from app.subject import (
    get_lesson_roster,
    get_teacher_schedule,
    list_teachers,
)
from app.xlsx_template import build_standard_xlsx_bytes

api_router = APIRouter(prefix="/api")

MAX_TOTAL_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB


class SingleAttendancePayload(BaseModel):
    att_date: str
    period_code: str
    student_id: str
    status: str
    note: str = Field(default="", max_length=200)
    updated_by: str = Field(default="", max_length=60)


class LessonBulkAttendancePayload(BaseModel):
    att_date: str
    lesson_id: int
    status: str = "출석"
    only_unmarked: bool = True
    updated_by: str = Field(default="", max_length=60)


class StudentDayAttendancePayload(BaseModel):
    att_date: str
    day: str
    student_id: str
    status: str
    note: str = Field(default="", max_length=200)
    updated_by: str = Field(default="", max_length=60)


class ClassDayBulkAttendancePayload(BaseModel):
    att_date: str
    day: str
    class_code: str
    checked: bool = True
    updated_by: str = Field(default="", max_length=60)


class HomeroomCascadePayload(BaseModel):
    att_date: str
    day: str
    from_period_no: int
    student_id: str
    checked: bool = True
    updated_by: str = Field(default="", max_length=60)


class AbsenceReasonPayload(BaseModel):
    att_date: str
    student_id: str
    reason: str = ""


class AdminEnrollmentUpdatePayload(BaseModel):
    period_code: str
    lesson_id: int


class PinLoginPayload(BaseModel):
    pin: str
    role: str = "teacher"
    next: str = "/"


class SchoolSettingsPayload(BaseModel):
    school_name: str | None = None
    period_schedule: dict[str, list[str]] | None = None
    lunch_after_period: int | None = None
    lunch_schedule: list[str] | None = None
    study_hall_prefixes: list[str] | str | None = None
    creative_activity_subjects: list[str] | str | None = None
    access_pin: str | None = None
    admin_pin: str | None = None


def _is_https_request(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    return proto.lower() == "https"


@api_router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    cfg = request.app.state.config
    return {
        "status": "ok",
        "populated": is_db_populated(request.app.state.db_path),
        "school_name": cfg.school_name,
    }


@api_router.get("/config")
async def api_get_config(request: Request) -> dict[str, Any]:
    return request.app.state.config.to_public_dict()


@api_router.post("/auth/login")
async def api_auth_login(
    payload: PinLoginPayload,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    cfg = request.app.state.config
    role = "admin" if payload.role == "admin" else "teacher"
    matched = authenticate_pin(payload.pin, role, cfg)
    if matched is None:
        raise HTTPException(status_code=401, detail="PIN 번호가 일치하지 않습니다.")

    granted_role, matched_pin = matched
    token = create_session_token(granted_role, request.app.state.session_secret, matched_pin)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        path="/",
    )
    next_url = is_safe_next_path(payload.next, default="/admin" if role == "admin" else "/")
    return {"status": "ok", "role": granted_role, "next": next_url}


@api_router.post("/auth/logout")
async def api_auth_logout(response: Response) -> dict[str, Any]:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"status": "logged_out"}


@api_router.post("/settings")
async def api_save_settings(
    payload: SchoolSettingsPayload,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    current_cfg = request.app.state.config
    raw = payload.model_dump(exclude_unset=True)

    # 환경변수로 고정된 PIN은 웹 UI에서 덮어쓰지 않음
    if current_cfg.access_pin_locked_by_env:
        raw.pop("access_pin", None)
    if current_cfg.admin_pin_locked_by_env:
        raw.pop("admin_pin", None)

    try:
        new_cfg = parse_school_config_dict(raw, base=current_cfg)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    save_school_config(new_cfg, request.app.state.config_path)
    request.app.state.config = new_cfg

    # 웹에서 관리자 PIN을 새로 설정/변경한 경우 현재 관리자가 바로 튕기지 않도록 새 쿠키 발급
    if new_cfg.effective_admin_pin:
        token = create_session_token(
            "admin", request.app.state.session_secret, new_cfg.effective_admin_pin
        )
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=SESSION_MAX_AGE_SECONDS,
            httponly=True,
            samesite="lax",
            secure=_is_https_request(request),
            path="/",
        )
    elif new_cfg.effective_access_pin:
        token = create_session_token(
            "teacher", request.app.state.session_secret, new_cfg.effective_access_pin
        )
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=SESSION_MAX_AGE_SECONDS,
            httponly=True,
            samesite="lax",
            secure=_is_https_request(request),
            path="/",
        )

    return {"status": "saved", "config": new_cfg.to_public_dict()}


@api_router.get("/template/standard.xlsx")
async def api_download_standard_template(request: Request) -> Response:
    xlsx_bytes = build_standard_xlsx_bytes(
        config=request.app.state.config,
        include_full_sample=False,
    )
    encoded_name = quote("시간표_표준양식.xlsx")
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename=\"timetable_template.xlsx\"; filename*=UTF-8''{encoded_name}",
            "Cache-Control": "no-store",
        },
    )


@api_router.post("/upload")
async def api_upload_timetables(
    request: Request,
    files: list[UploadFile] = File(...),
) -> dict[str, Any]:
    if not files:
        raise HTTPException(status_code=400, detail="업로드할 시간표 파일을 선택해 주세요.")

    blobs: list[tuple[str, bytes]] = []
    total_size = 0
    for uf in files:
        content = await uf.read()
        total_size += len(content)
        if total_size > MAX_TOTAL_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail="업로드 파일 총 용량이 20MB를 초과했습니다.",
            )
        if not content:
            continue
        blobs.append((uf.filename or "upload.xlsx", content))

    if not blobs:
        raise HTTPException(status_code=400, detail="비어 있는 파일만 업로드되었습니다.")

    cfg = request.app.state.config
    try:
        summary = sync_uploaded_files_to_db(
            files=blobs,
            db_path=request.app.state.db_path,
            config=cfg,
            uploads_dir=request.app.state.uploads_dir,
        )
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"시간표 파싱 중 오류가 발생했습니다: {exc}") from exc

    max_p = int(summary.get("max_period") or 0)
    if max_p > max(cfg.period_numbers, default=0):
        cfg.ensure_max_period(max_p)
        save_school_config(cfg, request.app.state.config_path)

    await request.app.state.ws_manager.broadcast({"type": "timetable_reloaded"})
    return {"status": "uploaded", "summary": summary}


@api_router.post("/upload-sample")
async def api_load_sample_data(request: Request) -> dict[str, Any]:
    """체험·검증용 1~3학년 가상 샘플 시간표(개인정보 없음)를 원클릭으로 로드한다."""
    cfg = request.app.state.config
    sample_bytes = build_standard_xlsx_bytes(config=cfg, include_full_sample=True)
    summary = sync_uploaded_files_to_db(
        files=[("sample_timetable.xlsx", sample_bytes)],
        db_path=request.app.state.db_path,
        config=cfg,
        uploads_dir=request.app.state.uploads_dir,
    )
    await request.app.state.ws_manager.broadcast({"type": "timetable_reloaded"})
    return {"status": "sample_loaded", "summary": summary}


@api_router.post("/reload")
async def api_reload(request: Request) -> dict[str, Any]:
    uploads_dir = request.app.state.uploads_dir
    try:
        summary = sync_directory_to_db(
            source_dir=uploads_dir,
            db_path=request.app.state.db_path,
            config=request.app.state.config,
        )
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await request.app.state.ws_manager.broadcast({"type": "timetable_reloaded"})
    return {"status": "reloaded", "summary": summary}


@api_router.get("/summary")
async def api_summary(request: Request) -> dict[str, Any]:
    return get_dashboard_summary(request.app.state.db_path, config=request.app.state.config)


@api_router.get("/classes")
async def api_classes(request: Request) -> dict[str, Any]:
    return {"classes": list_classes(request.app.state.db_path)}


@api_router.get("/admin/snapshot")
async def api_admin_snapshot(
    request: Request,
    class_code: str = Query(default=""),
    date: str | None = Query(default=None),
    day: str | None = Query(default=None),
    grade: int | None = Query(default=None),
) -> dict[str, Any]:
    try:
        classes = list_classes(request.app.state.db_path)
        if not classes:
            raise LookupError("등록된 학급 데이터가 없습니다.")
        target_code = class_code or classes[0]["class_code"]
        resolved_day, resolved_date, _ = resolve_day_and_date(date, day)
        return get_admin_snapshot(
            request.app.state.db_path,
            att_date=resolved_date,
            day=resolved_day,
            class_code=target_code,
            config=request.app.state.config,
            grade_filter=grade,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@api_router.get("/classes/{class_code}/timetable")
async def api_class_timetable(class_code: str, request: Request) -> dict[str, Any]:
    try:
        return get_class_timetable(
            request.app.state.db_path,
            class_code=class_code,
            config=request.app.state.config,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@api_router.get("/classes/{class_code}/periods/{period_code}")
async def api_class_period_distribution(
    class_code: str,
    period_code: str,
    request: Request,
) -> dict[str, Any]:
    try:
        return get_class_period_distribution(
            request.app.state.db_path,
            class_code=class_code,
            period_code=period_code,
            config=request.app.state.config,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@api_router.get("/students/{student_id}/timetable")
async def api_student_timetable(student_id: str, request: Request) -> dict[str, Any]:
    try:
        return get_student_weekly_timetable(
            request.app.state.db_path,
            student_id=student_id,
            config=request.app.state.config,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@api_router.get("/teachers")
async def api_teachers(request: Request) -> dict[str, Any]:
    return {"teachers": list_teachers(request.app.state.db_path)}


@api_router.get("/teachers/{teacher_name}/schedule")
async def api_teacher_schedule(teacher_name: str, request: Request) -> dict[str, Any]:
    try:
        return get_teacher_schedule(
            request.app.state.db_path,
            teacher_name=teacher_name,
            config=request.app.state.config,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@api_router.get("/lessons/{lesson_id}/students")
async def api_lesson_students(lesson_id: int, request: Request) -> dict[str, Any]:
    try:
        return get_lesson_roster(request.app.state.db_path, lesson_id=lesson_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@api_router.get("/attendance/lesson/{lesson_id}")
async def api_get_lesson_attendance(
    lesson_id: int,
    request: Request,
    date: str | None = Query(default=None),
) -> dict[str, Any]:
    try:
        roster_meta = get_lesson_roster(request.app.state.db_path, lesson_id=lesson_id)
        _, resolved_date, _ = resolve_day_and_date(date, roster_meta["lesson"]["day"])
        return get_lesson_attendance_roster(
            request.app.state.db_path,
            lesson_id=lesson_id,
            att_date=resolved_date,
            config=request.app.state.config,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@api_router.get("/attendance/class/{class_code}")
async def api_get_class_attendance(
    class_code: str,
    request: Request,
    date: str | None = Query(default=None),
    day: str | None = Query(default=None),
) -> dict[str, Any]:
    try:
        resolved_day, resolved_date, _ = resolve_day_and_date(date, day)
        return get_class_day_attendance(
            request.app.state.db_path,
            class_code=class_code,
            att_date=resolved_date,
            day=resolved_day,
            config=request.app.state.config,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@api_router.post("/attendance")
async def api_set_single_attendance(
    payload: SingleAttendancePayload,
    request: Request,
) -> dict[str, Any]:
    try:
        result = set_student_attendance(
            request.app.state.db_path,
            att_date=payload.att_date,
            period_code=payload.period_code,
            student_id=payload.student_id,
            status=payload.status,
            note=payload.note,
            updated_by=payload.updated_by,
            config=request.app.state.config,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    await request.app.state.ws_manager.broadcast(
        {
            "type": "attendance_updated",
            "att_date": result["att_date"],
            "period_code": result["period_code"],
            "student_id": result["student_id"],
            "class_code": result["class_code"],
            "status": result["status"],
            "checked": result["checked"],
        }
    )
    return result


@api_router.post("/attendance/lesson-bulk")
async def api_set_lesson_bulk_attendance(
    payload: LessonBulkAttendancePayload,
    request: Request,
) -> dict[str, Any]:
    try:
        result = mark_lesson_bulk_attendance(
            request.app.state.db_path,
            att_date=payload.att_date,
            lesson_id=payload.lesson_id,
            status=payload.status,
            only_unmarked=payload.only_unmarked,
            updated_by=payload.updated_by,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    await request.app.state.ws_manager.broadcast(
        {
            "type": "attendance_bulk_updated",
            "scope": "lesson",
            "att_date": result["att_date"],
            "lesson_id": result["lesson_id"],
            "period_code": result["period_code"],
            "student_ids": result["student_ids"],
            "status": result["status"],
            "checked": result["checked"],
        }
    )
    return result


@api_router.post("/attendance/student-day")
async def api_set_student_day_attendance(
    payload: StudentDayAttendancePayload,
    request: Request,
) -> dict[str, Any]:
    try:
        result = mark_student_day_attendance(
            request.app.state.db_path,
            att_date=payload.att_date,
            day=payload.day,
            student_id=payload.student_id,
            status=payload.status,
            note=payload.note,
            updated_by=payload.updated_by,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    await request.app.state.ws_manager.broadcast(
        {
            "type": "attendance_bulk_updated",
            "scope": "student_day",
            "att_date": result["att_date"],
            "day": result["day"],
            "student_id": result["student_id"],
            "class_code": result["class_code"],
            "period_codes": result["period_codes"],
            "status": result["status"],
            "checked": result["checked"],
        }
    )
    return result


@api_router.post("/attendance/class-day-bulk")
async def api_set_class_day_bulk_attendance(
    payload: ClassDayBulkAttendancePayload,
    request: Request,
) -> dict[str, Any]:
    try:
        result = mark_class_day_bulk_attendance(
            request.app.state.db_path,
            att_date=payload.att_date,
            day=payload.day,
            class_code=payload.class_code,
            checked=payload.checked,
            updated_by=payload.updated_by,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    await request.app.state.ws_manager.broadcast(
        {
            "type": "attendance_bulk_updated",
            "scope": "class_day",
            "att_date": result["att_date"],
            "day": result["day"],
            "class_code": result["class_code"],
            "slots": result["slots"],
            "status": result["status"],
            "checked": result["checked"],
        }
    )
    return result


@api_router.post("/attendance/homeroom-cascade")
async def api_set_homeroom_cascade_attendance(
    payload: HomeroomCascadePayload,
    request: Request,
) -> dict[str, Any]:
    try:
        result = mark_student_from_period_attendance(
            request.app.state.db_path,
            att_date=payload.att_date,
            day=payload.day,
            from_period_no=payload.from_period_no,
            student_id=payload.student_id,
            checked=payload.checked,
            updated_by=payload.updated_by,
            config=request.app.state.config,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    await request.app.state.ws_manager.broadcast(
        {
            "type": "attendance_bulk_updated",
            "scope": "student_from_period",
            "att_date": result["att_date"],
            "day": result["day"],
            "from_period_no": result["from_period_no"],
            "student_id": result["student_id"],
            "class_code": result["class_code"],
            "period_codes": result["period_codes"],
            "status": result["status"],
            "checked": result["checked"],
        }
    )
    return result


@api_router.post("/attendance/reason")
async def api_set_absence_reason(
    payload: AbsenceReasonPayload,
    request: Request,
) -> dict[str, Any]:
    try:
        result = set_student_absence_reason(
            request.app.state.db_path,
            att_date=payload.att_date,
            student_id=payload.student_id,
            reason=payload.reason,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    await request.app.state.ws_manager.broadcast(
        {
            "type": "reason_updated",
            "att_date": result["att_date"],
            "student_id": result["student_id"],
            "class_code": result["class_code"],
            "reason": result["reason"],
        }
    )
    return result


@api_router.get("/admin/students")
async def api_admin_students_brief(request: Request) -> dict[str, Any]:
    return {"students": list_all_students_brief(request.app.state.db_path)}


@api_router.get("/admin/students/{student_id}/timetable-editor")
async def api_admin_student_timetable_editor(
    student_id: str,
    request: Request,
) -> dict[str, Any]:
    try:
        return get_student_timetable_editor_data(
            request.app.state.db_path,
            student_id=student_id,
            config=request.app.state.config,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@api_router.post("/admin/students/{student_id}/enrollment")
async def api_admin_update_student_enrollment(
    student_id: str,
    payload: AdminEnrollmentUpdatePayload,
    request: Request,
) -> dict[str, Any]:
    try:
        result = update_student_period_enrollment(
            request.app.state.db_path,
            student_id=student_id,
            period_code=payload.period_code,
            lesson_id=payload.lesson_id,
            config=request.app.state.config,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    await request.app.state.ws_manager.broadcast(
        {
            "type": "timetable_updated",
            "student_id": result["student_id"],
            "class_code": result["class_code"],
            "period_code": result["period_code"],
            "day": result["day"],
            "period_no": result["period_no"],
            "old_lesson_id": result["old_lesson_id"],
            "lesson": result["lesson"],
        }
    )
    return result
