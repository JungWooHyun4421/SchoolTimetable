from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date
import hashlib
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlencode

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.admin_service import (
    get_admin_overall_counts,
    get_admin_snapshot,
    get_student_timetable_editor_data,
    list_all_students_brief,
)
from app.api_routes import api_router
from app.attendance import (
    get_class_day_attendance,
    get_lesson_attendance_roster,
    resolve_day_and_date,
    resolve_week_dates,
)
from app.auth import (
    SESSION_COOKIE_NAME,
    has_required_access,
    is_safe_next_path,
    load_or_create_session_secret,
)
from app.config import (
    DEFAULT_DATA_DIR,
    SchoolConfig,
    get_current_period_info,
    load_school_config,
)
from app.database import get_dashboard_summary, init_db, is_db_populated
from app.homeroom import list_classes
from app.subject import (
    get_lesson_roster,
    get_teacher_schedule,
    list_teachers,
)
from app.ws import ConnectionManager

APP_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = APP_DIR / "templates"
STATIC_DIR = APP_DIR / "static"

_PUBLIC_EXACT_PATHS = {
    "/login",
    "/favicon.ico",
    "/favicon.svg",
    "/apple-touch-icon.png",
    "/apple-touch-icon-precomposed.png",
    "/api/health",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/template/standard.xlsx",
}


def _compute_static_hashes(static_dir: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    if not static_dir.exists():
        return hashes
    for p in static_dir.iterdir():
        if p.is_file():
            hashes[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()[:8]
    return hashes


def _is_admin_path(path: str) -> bool:
    return (
        path == "/admin"
        or path == "/setup"
        or path.startswith("/api/admin/")
        or path in ("/api/settings", "/api/upload", "/api/upload-sample", "/api/reload")
    )


def create_app(
    data_dir: Path | None = None,
    db_path: Path | None = None,
    config_path: Path | None = None,
) -> FastAPI:
    resolved_data_dir = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    resolved_db_path = Path(db_path) if db_path is not None else (resolved_data_dir / "timetable.db")
    resolved_config_path = (
        Path(config_path) if config_path is not None else (resolved_data_dir / "config.json")
    )
    resolved_uploads_dir = resolved_data_dir / "uploads"

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        resolved_data_dir.mkdir(parents=True, exist_ok=True)
        init_db(app_instance.state.db_path)
        app_instance.state.session_secret = load_or_create_session_secret(resolved_data_dir)
        yield

    application = FastAPI(
        title="전학년 이동수업 실시간 출석부",
        description="리로스쿨(.xls)·표준 엑셀(.xlsx) 업로드 기반 전학년 이동수업 시간표 및 실시간 출석 확인 웹 서비스",
        lifespan=lifespan,
    )
    application.state.data_dir = resolved_data_dir
    application.state.db_path = resolved_db_path
    application.state.config_path = resolved_config_path
    application.state.uploads_dir = resolved_uploads_dir
    application.state.config = load_school_config(resolved_config_path)
    application.state.session_secret = ""
    application.state.ws_manager = ConnectionManager()

    # HTML/JSON/정적 자산 응답 GZip 압축
    application.add_middleware(GZipMiddleware, minimum_size=500)

    @application.middleware("http")
    async def auth_and_headers_middleware(request: Request, call_next):
        path = request.url.path

        # 1) 정적 파일·로그인·헬스체크·양식 다운로드는 인증 예외
        is_public = path.startswith("/static/") or path in _PUBLIC_EXACT_PATHS
        if not is_public:
            cfg: SchoolConfig = request.app.state.config
            token = request.cookies.get(SESSION_COOKIE_NAME)
            secret: str = request.app.state.session_secret

            required_role: str | None = None
            if _is_admin_path(path):
                if cfg.effective_admin_pin:
                    required_role = "admin"
                elif cfg.effective_access_pin and path != "/setup":
                    required_role = "teacher"
            else:
                if cfg.effective_access_pin:
                    required_role = "teacher"

            if required_role and not has_required_access(token, required_role, secret, cfg):
                if path.startswith("/api/"):
                    return JSONResponse(
                        status_code=401,
                        content={"detail": "PIN 인증이 필요합니다.", "required_role": required_role},
                    )
                next_full = path + (f"?{request.url.query}" if request.url.query else "")
                login_qs = urlencode({"role": required_role, "next": next_full})
                return RedirectResponse(url=f"/login?{login_qs}", status_code=303)

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        if path.startswith("/static/"):
            if "v" in request.query_params:
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            else:
                response.headers.setdefault("Cache-Control", "public, max-age=86400")
        return response

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.trim_blocks = True
    templates.env.lstrip_blocks = True
    static_hashes = _compute_static_hashes(STATIC_DIR)

    def _static_url(filename: str) -> str:
        ver = static_hashes.get(filename)
        return f"/static/{filename}?v={ver}" if ver else f"/static/{filename}"

    templates.env.globals["static_url"] = _static_url

    application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    application.include_router(api_router)

    @application.get("/favicon.ico", include_in_schema=False)
    async def favicon_ico() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "favicon.ico",
            media_type="image/x-icon",
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    @application.get("/favicon.svg", include_in_schema=False)
    async def favicon_svg() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "favicon.svg",
            media_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    @application.get("/apple-touch-icon.png", include_in_schema=False)
    @application.get("/apple-touch-icon-precomposed.png", include_in_schema=False)
    async def apple_touch_icon() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "apple-touch-icon.png",
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    @application.websocket("/ws/attendance")
    async def ws_attendance(websocket: WebSocket) -> None:
        cfg: SchoolConfig = websocket.app.state.config
        token = websocket.cookies.get(SESSION_COOKIE_NAME)
        if cfg.effective_access_pin and not has_required_access(
            token, "teacher", websocket.app.state.session_secret, cfg
        ):
            await websocket.close(code=1008)
            return

        manager: ConnectionManager = websocket.app.state.ws_manager
        await manager.connect(websocket)
        try:
            while True:
                msg = await websocket.receive_text()
                if msg == "ping":
                    await websocket.send_text("pong")
        except WebSocketDisconnect:
            manager.disconnect(websocket)
        except Exception:
            manager.disconnect(websocket)

    def _base_context(request: Request, **extra: Any) -> dict[str, Any]:
        cfg: SchoolConfig = request.app.state.config
        pin_enabled = bool(cfg.effective_access_pin or cfg.effective_admin_pin)
        has_cookie = bool(request.cookies.get(SESSION_COOKIE_NAME))
        return {
            "request": request,
            "school_config": cfg,
            "school_name": cfg.school_name,
            "pin_enabled": pin_enabled,
            "is_logged_in": pin_enabled and has_cookie,
            **extra,
        }

    def _set_recent_cookie(response: HTMLResponse | RedirectResponse, teacher_name: str) -> None:
        if teacher_name:
            response.set_cookie(
                key="recent_teacher",
                value=quote(teacher_name, safe=""),
                max_age=60 * 60 * 24 * 365,
                path="/",
                samesite="lax",
            )

    @application.get("/login", response_class=HTMLResponse)
    async def login_page(
        request: Request,
        role: str = Query(default="teacher"),
        next: str = Query(default="/"),
    ):
        cfg: SchoolConfig = request.app.state.config
        target_role = "admin" if role == "admin" else "teacher"
        safe_next = is_safe_next_path(next, default="/admin" if target_role == "admin" else "/")

        # 이미 인증이 필요 없거나 통과된 상태면 즉시 이동
        token = request.cookies.get(SESSION_COOKIE_NAME)
        if has_required_access(token, target_role, request.app.state.session_secret, cfg):
            return RedirectResponse(url=safe_next, status_code=303)

        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context=_base_context(
                request,
                role=target_role,
                next_url=safe_next,
                nav_teacher_name="",
                nav_is_homeroom=False,
            ),
        )

    @application.get("/setup", response_class=HTMLResponse)
    async def setup_page(request: Request):
        if is_db_populated(request.app.state.db_path):
            return RedirectResponse(url="/admin?tab=settings", status_code=303)
        cfg: SchoolConfig = request.app.state.config
        return templates.TemplateResponse(
            request=request,
            name="setup.html",
            context=_base_context(
                request,
                config_public=cfg.to_public_dict(),
                nav_teacher_name="초기 설정",
                nav_is_homeroom=False,
                nav_is_admin=False,
            ),
        )

    @application.get("/", response_class=HTMLResponse)
    async def select_teacher_page(request: Request):
        if not is_db_populated(request.app.state.db_path):
            return RedirectResponse(url="/setup", status_code=303)

        teachers = list_teachers(request.app.state.db_path)
        raw_recent = request.cookies.get("recent_teacher", "")
        recent_name = unquote(raw_recent) if raw_recent else ""

        ordered_teachers = []
        recent_items = []
        for t in teachers:
            if recent_name and t["name"] == recent_name:
                recent_items.append({**t, "is_recent": True})
            else:
                ordered_teachers.append({**t, "is_recent": False})
        teachers_display = recent_items + ordered_teachers

        return templates.TemplateResponse(
            request=request,
            name="select_teacher.html",
            context=_base_context(
                request,
                teachers=teachers_display,
                recent_teacher=recent_name,
                nav_teacher_name="",
                nav_is_homeroom=False,
            ),
        )

    @application.get("/hub", response_class=HTMLResponse)
    async def teacher_hub_page(
        request: Request,
        teacher: str = Query(...),
    ):
        if not is_db_populated(request.app.state.db_path):
            return RedirectResponse(url="/setup", status_code=303)

        try:
            schedule = get_teacher_schedule(
                request.app.state.db_path,
                teacher_name=teacher,
                config=request.app.state.config,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        teacher_info = schedule["teacher"]
        if not teacher_info["is_homeroom"]:
            qs = urlencode({"teacher": teacher_info["name"]})
            redirect = RedirectResponse(url=f"/timetable?{qs}", status_code=303)
            _set_recent_cookie(redirect, teacher_info["name"])
            return redirect

        response = templates.TemplateResponse(
            request=request,
            name="hub.html",
            context=_base_context(
                request,
                teacher=teacher_info,
                nav_teacher_name=teacher_info["name"],
                nav_is_homeroom=True,
            ),
        )
        _set_recent_cookie(response, teacher_info["name"])
        return response

    @application.get("/homeroom", response_class=HTMLResponse)
    async def homeroom_page(
        request: Request,
        class_code: str = Query(default=""),
        day: str | None = Query(default=None),
        date_param: str | None = Query(default=None, alias="date"),
        teacher: str | None = Query(default=None),
    ):
        if not is_db_populated(request.app.state.db_path):
            return RedirectResponse(url="/setup", status_code=303)

        cfg: SchoolConfig = request.app.state.config
        classes = list_classes(request.app.state.db_path)
        target_code = class_code or classes[0]["class_code"]

        try:
            selected_day, selected_date, week_dates = resolve_day_and_date(date_param, day)
            class_day = get_class_day_attendance(
                request.app.state.db_path,
                class_code=target_code,
                att_date=selected_date,
                day=selected_day,
                config=cfg,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        homeroom_teacher = teacher or class_day["class_info"]["homeroom_teacher"]
        response = templates.TemplateResponse(
            request=request,
            name="homeroom.html",
            context=_base_context(
                request,
                class_day=class_day,
                days=cfg.days,
                period_numbers=cfg.period_numbers,
                period_schedule=cfg.period_schedule,
                lunch_after_period=cfg.lunch_after_period,
                lunch_schedule=cfg.lunch_schedule,
                current_period_info=get_current_period_info(cfg),
                selected_day=selected_day,
                selected_date=selected_date,
                week_dates=week_dates,
                today_iso=date.today().isoformat(),
                nav_teacher_name=homeroom_teacher,
                nav_is_homeroom=True,
            ),
        )
        _set_recent_cookie(response, homeroom_teacher)
        return response

    @application.get("/timetable", response_class=HTMLResponse)
    async def timetable_page(
        request: Request,
        teacher: str = Query(...),
    ):
        if not is_db_populated(request.app.state.db_path):
            return RedirectResponse(url="/setup", status_code=303)

        cfg: SchoolConfig = request.app.state.config
        try:
            schedule = get_teacher_schedule(
                request.app.state.db_path,
                teacher_name=teacher,
                config=cfg,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        today_wd = date.today().weekday()
        today_day_kr = cfg.days[today_wd] if 0 <= today_wd < len(cfg.days) else ""

        teacher_info = schedule["teacher"]
        response = templates.TemplateResponse(
            request=request,
            name="timetable.html",
            context=_base_context(
                request,
                teacher=teacher_info,
                schedule=schedule,
                days=cfg.days,
                period_schedule=cfg.period_schedule,
                lunch_after_period=cfg.lunch_after_period,
                lunch_schedule=cfg.lunch_schedule,
                current_period_info=get_current_period_info(cfg),
                today_day_kr=today_day_kr,
                nav_teacher_name=teacher_info["name"],
                nav_is_homeroom=teacher_info["is_homeroom"],
            ),
        )
        _set_recent_cookie(response, teacher_info["name"])
        return response

    @application.get("/roster", response_class=HTMLResponse)
    async def roster_page(
        request: Request,
        lesson_id: int = Query(...),
        date_param: str | None = Query(default=None, alias="date"),
        teacher: str | None = Query(default=None),
    ):
        if not is_db_populated(request.app.state.db_path):
            return RedirectResponse(url="/setup", status_code=303)

        cfg: SchoolConfig = request.app.state.config
        try:
            lesson_meta = get_lesson_roster(request.app.state.db_path, lesson_id=lesson_id)
            _, selected_date, _ = resolve_day_and_date(date_param, lesson_meta["lesson"]["day"])
            roster = get_lesson_attendance_roster(
                request.app.state.db_path,
                lesson_id=lesson_id,
                att_date=selected_date,
                config=cfg,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        teacher_name = teacher or roster["lesson"]["teacher_name"]
        nav_is_homeroom = False
        if teacher_name:
            try:
                t_sched = get_teacher_schedule(
                    request.app.state.db_path, teacher_name=teacher_name, config=cfg
                )
                nav_is_homeroom = t_sched["teacher"]["is_homeroom"]
            except LookupError:
                nav_is_homeroom = False

        response = templates.TemplateResponse(
            request=request,
            name="roster.html",
            context=_base_context(
                request,
                roster=roster,
                today_iso=date.today().isoformat(),
                nav_teacher_name=teacher_name,
                nav_is_homeroom=nav_is_homeroom,
            ),
        )
        _set_recent_cookie(response, teacher_name)
        return response

    @application.get("/admin", response_class=HTMLResponse)
    async def admin_page(
        request: Request,
        class_code: str = Query(default=""),
        day: str | None = Query(default=None),
        date_param: str | None = Query(default=None, alias="date"),
        tab: str = Query(default="classes"),
        student_id: str | None = Query(default=None),
    ):
        if not is_db_populated(request.app.state.db_path):
            return RedirectResponse(url="/setup", status_code=303)

        cfg: SchoolConfig = request.app.state.config
        classes = list_classes(request.app.state.db_path)
        valid_codes = {c["class_code"] for c in classes}
        target_code = class_code if class_code in valid_codes else classes[0]["class_code"]
        grades = sorted({int(c["grade"]) for c in classes if int(c["grade"]) > 0})

        selected_tab = tab if tab in ("classes", "students", "edit", "settings") else "classes"
        try:
            selected_day, selected_date, week_dates = resolve_day_and_date(date_param, day)
            if selected_tab == "students":
                snapshot = get_admin_snapshot(
                    request.app.state.db_path,
                    att_date=selected_date,
                    day=selected_day,
                    class_code=target_code,
                    config=cfg,
                )
                students_loaded = True
            else:
                class_day = get_class_day_attendance(
                    request.app.state.db_path,
                    class_code=target_code,
                    att_date=selected_date,
                    day=selected_day,
                    config=cfg,
                )
                overall = get_admin_overall_counts(
                    request.app.state.db_path,
                    att_date=selected_date,
                    day=selected_day,
                    config=cfg,
                )
                snapshot = {
                    "att_date": selected_date,
                    "day": selected_day,
                    "class_day": class_day,
                    "overall": overall,
                    "students": [],
                }
                students_loaded = False
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        students_brief: list[dict[str, Any]] = []
        initial_editor: dict[str, Any] | None = None
        if selected_tab == "edit":
            students_brief = list_all_students_brief(request.app.state.db_path)
            default_sid = students_brief[0]["student_id"] if students_brief else ""
            target_sid = student_id or default_sid
            if target_sid:
                try:
                    initial_editor = get_student_timetable_editor_data(
                        request.app.state.db_path,
                        student_id=target_sid,
                        config=cfg,
                    )
                except LookupError:
                    if default_sid:
                        initial_editor = get_student_timetable_editor_data(
                            request.app.state.db_path,
                            student_id=default_sid,
                            config=cfg,
                        )

        today_wd = date.today().weekday()
        today_day_kr = cfg.days[today_wd] if 0 <= today_wd < len(cfg.days) else ""
        db_summary = get_dashboard_summary(request.app.state.db_path, config=cfg)

        return templates.TemplateResponse(
            request=request,
            name="admin.html",
            context=_base_context(
                request,
                snapshot=snapshot,
                students_loaded=students_loaded,
                classes=classes,
                grades=grades,
                selected_class_code=target_code,
                days=cfg.days,
                period_numbers=cfg.period_numbers,
                period_schedule=cfg.period_schedule,
                lunch_after_period=cfg.lunch_after_period,
                lunch_schedule=cfg.lunch_schedule,
                current_period_info=get_current_period_info(cfg),
                selected_day=selected_day,
                selected_date=selected_date,
                week_dates=week_dates,
                today_iso=date.today().isoformat(),
                today_day_kr=today_day_kr,
                selected_tab=selected_tab,
                students_brief=students_brief,
                initial_editor=initial_editor,
                config_public=cfg.to_public_dict(),
                db_summary=db_summary,
                nav_teacher_name="관리자",
                nav_is_homeroom=False,
                nav_is_admin=True,
            ),
        )

    return application


app = create_app()
