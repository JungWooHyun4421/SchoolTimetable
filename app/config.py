from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import re
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = Path(os.environ.get("DATA_DIR", str(BASE_DIR / "data")))
DEFAULT_DB_PATH = DEFAULT_DATA_DIR / "timetable.db"
DEFAULT_CONFIG_PATH = DEFAULT_DATA_DIR / "config.json"

DAYS: tuple[str, ...] = ("월", "화", "수", "목", "금")

DEFAULT_PERIOD_SCHEDULE: dict[int, tuple[str, str]] = {
    1: ("08:30", "09:20"),
    2: ("09:30", "10:20"),
    3: ("10:30", "11:20"),
    4: ("11:30", "12:20"),
    5: ("13:20", "14:10"),
    6: ("14:20", "15:10"),
    7: ("15:20", "16:10"),
}
DEFAULT_LUNCH_AFTER_PERIOD = 4
DEFAULT_LUNCH_SCHEDULE: tuple[str, str] = ("12:20", "13:20")
DEFAULT_STUDY_HALL_PREFIXES: tuple[str, ...] = ("공강", "자습")
DEFAULT_CREATIVE_SUBJECTS: tuple[str, ...] = (
    "동아리",
    "자율활동",
    "진로활동",
    "봉사활동",
    "창체",
)

_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _validate_hhmm(value: str, label: str) -> str:
    cleaned = (value or "").strip()
    if not _HHMM_RE.fullmatch(cleaned):
        raise ValueError(f"{label} 시각 형식이 올바르지 않습니다 (HH:MM): {value}")
    return cleaned


def _hhmm_to_minutes(hhmm: str) -> int:
    h_str, m_str = hhmm.split(":")
    return int(h_str) * 60 + int(m_str)


@dataclass
class SchoolConfig:
    school_name: str = "우리학교"
    days: tuple[str, ...] = DAYS
    period_schedule: dict[int, tuple[str, str]] = field(
        default_factory=lambda: dict(DEFAULT_PERIOD_SCHEDULE)
    )
    lunch_after_period: int = DEFAULT_LUNCH_AFTER_PERIOD
    lunch_schedule: tuple[str, str] = DEFAULT_LUNCH_SCHEDULE
    study_hall_prefixes: tuple[str, ...] = DEFAULT_STUDY_HALL_PREFIXES
    creative_activity_subjects: tuple[str, ...] = DEFAULT_CREATIVE_SUBJECTS
    access_pin: str = ""
    admin_pin: str = ""

    @property
    def period_numbers(self) -> tuple[int, ...]:
        return tuple(sorted(self.period_schedule.keys()))

    @property
    def all_period_codes(self) -> tuple[str, ...]:
        return tuple(f"{d}{p}" for d in self.days for p in self.period_numbers)

    @property
    def access_pin_locked_by_env(self) -> bool:
        return bool((os.environ.get("ACCESS_PIN") or "").strip())

    @property
    def admin_pin_locked_by_env(self) -> bool:
        return bool((os.environ.get("ADMIN_PIN") or "").strip())

    @property
    def effective_access_pin(self) -> str:
        env_val = (os.environ.get("ACCESS_PIN") or "").strip()
        return env_val if env_val else self.access_pin.strip()

    @property
    def effective_admin_pin(self) -> str:
        env_val = (os.environ.get("ADMIN_PIN") or "").strip()
        return env_val if env_val else self.admin_pin.strip()

    def ensure_max_period(self, max_period: int) -> None:
        """업로드된 시간표에 현재 설정보다 많은 교시가 있으면 자동으로 시정표를 확장한다."""
        if max_period <= 0:
            return
        cur_max = max(self.period_schedule.keys(), default=0)
        for p_no in range(cur_max + 1, min(max_period, 12) + 1):
            prev_end = self.period_schedule.get(p_no - 1, ("08:20", "08:20"))[1]
            start_min = min(_hhmm_to_minutes(prev_end) + 10, 22 * 60)
            end_min = min(start_min + 50, 23 * 60 + 50)
            self.period_schedule[p_no] = (
                f"{start_min // 60:02d}:{start_min % 60:02d}",
                f"{end_min // 60:02d}:{end_min % 60:02d}",
            )

    def to_storage_dict(self) -> dict[str, Any]:
        return {
            "school_name": self.school_name,
            "days": list(self.days),
            "period_schedule": {
                str(p_no): [times[0], times[1]]
                for p_no, times in sorted(self.period_schedule.items())
            },
            "lunch_after_period": self.lunch_after_period,
            "lunch_schedule": [self.lunch_schedule[0], self.lunch_schedule[1]],
            "study_hall_prefixes": list(self.study_hall_prefixes),
            "creative_activity_subjects": list(self.creative_activity_subjects),
            "access_pin": self.access_pin,
            "admin_pin": self.admin_pin,
        }

    def to_public_dict(self) -> dict[str, Any]:
        """PIN 평문을 노출하지 않고 UI/API에서 안전하게 사용할 설정 사전을 반환한다."""
        return {
            "school_name": self.school_name,
            "days": list(self.days),
            "period_numbers": list(self.period_numbers),
            "period_schedule": {
                str(p_no): [times[0], times[1]]
                for p_no, times in sorted(self.period_schedule.items())
            },
            "lunch_after_period": self.lunch_after_period,
            "lunch_schedule": [self.lunch_schedule[0], self.lunch_schedule[1]],
            "study_hall_prefixes": list(self.study_hall_prefixes),
            "creative_activity_subjects": list(self.creative_activity_subjects),
            "access_pin_enabled": bool(self.effective_access_pin),
            "admin_pin_enabled": bool(self.effective_admin_pin),
            "access_pin_locked_by_env": self.access_pin_locked_by_env,
            "admin_pin_locked_by_env": self.admin_pin_locked_by_env,
        }


def parse_school_config_dict(
    raw: dict[str, Any],
    base: SchoolConfig | None = None,
) -> SchoolConfig:
    """딕셔너리 입력을 검증하여 정규화된 SchoolConfig 객체로 변환한다."""
    current = base or SchoolConfig()

    school_name = str(raw.get("school_name", current.school_name) or "").strip()
    if not school_name:
        school_name = "우리학교"
    if len(school_name) > 40:
        raise ValueError("학교 이름은 최대 40자까지 입력할 수 있습니다.")

    raw_schedule = raw.get("period_schedule")
    if raw_schedule is None:
        period_schedule = dict(current.period_schedule)
    else:
        if not isinstance(raw_schedule, dict) or not raw_schedule:
            raise ValueError("교시 시정표는 최소 1개 이상 설정해야 합니다.")
        period_schedule = {}
        for k, v in raw_schedule.items():
            try:
                p_no = int(k)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"교시 번호는 정수여야 합니다: {k}") from exc
            if p_no < 1 or p_no > 12:
                raise ValueError(f"교시 번호는 1~12 범위여야 합니다: {p_no}")
            if not isinstance(v, (list, tuple)) or len(v) != 2:
                raise ValueError(f"{p_no}교시 시각은 [시작, 종료] 형식이어야 합니다.")
            start_s = _validate_hhmm(str(v[0]), f"{p_no}교시 시작")
            end_s = _validate_hhmm(str(v[1]), f"{p_no}교시 종료")
            if _hhmm_to_minutes(start_s) >= _hhmm_to_minutes(end_s):
                raise ValueError(f"{p_no}교시 시작 시각은 종료 시각보다 빨라야 합니다.")
            period_schedule[p_no] = (start_s, end_s)

    lunch_after = raw.get("lunch_after_period", current.lunch_after_period)
    try:
        lunch_after_int = int(lunch_after)
    except (TypeError, ValueError) as exc:
        raise ValueError("중식 위치(교시)는 정수여야 합니다.") from exc
    if lunch_after_int < 0 or lunch_after_int > max(period_schedule.keys()):
        lunch_after_int = min(4, max(period_schedule.keys()))

    raw_lunch = raw.get("lunch_schedule")
    if raw_lunch is None:
        lunch_schedule = current.lunch_schedule
    else:
        if not isinstance(raw_lunch, (list, tuple)) or len(raw_lunch) != 2:
            raise ValueError("중식 시각은 [시작, 종료] 형식이어야 합니다.")
        l_start = _validate_hhmm(str(raw_lunch[0]), "중식 시작")
        l_end = _validate_hhmm(str(raw_lunch[1]), "중식 종료")
        if _hhmm_to_minutes(l_start) >= _hhmm_to_minutes(l_end):
            raise ValueError("중식 시작 시각은 종료 시각보다 빨라야 합니다.")
        lunch_schedule = (l_start, l_end)

    def _clean_str_tuple(val: Any, fallback: tuple[str, ...]) -> tuple[str, ...]:
        if val is None:
            return fallback
        if isinstance(val, str):
            items = [x.strip() for x in val.split(",") if x.strip()]
            return tuple(items) if items else fallback
        if isinstance(val, (list, tuple)):
            items = [str(x).strip() for x in val if str(x).strip()]
            return tuple(items) if items else fallback
        return fallback

    study_prefixes = _clean_str_tuple(
        raw.get("study_hall_prefixes"), current.study_hall_prefixes
    )
    creative_subjects = _clean_str_tuple(
        raw.get("creative_activity_subjects"), current.creative_activity_subjects
    )

    # PIN 처리: None이면 기존 값 유지, ""이면 해제, 문자열이면 변경
    access_pin = current.access_pin
    if "access_pin" in raw and raw["access_pin"] is not None:
        access_pin = str(raw["access_pin"]).strip()
        if len(access_pin) > 32:
            raise ValueError("교사 PIN은 최대 32자까지 입력할 수 있습니다.")

    admin_pin = current.admin_pin
    if "admin_pin" in raw and raw["admin_pin"] is not None:
        admin_pin = str(raw["admin_pin"]).strip()
        if len(admin_pin) > 32:
            raise ValueError("관리자 PIN은 최대 32자까지 입력할 수 있습니다.")

    return SchoolConfig(
        school_name=school_name,
        days=DAYS,
        period_schedule=dict(sorted(period_schedule.items())),
        lunch_after_period=lunch_after_int,
        lunch_schedule=lunch_schedule,
        study_hall_prefixes=study_prefixes,
        creative_activity_subjects=creative_subjects,
        access_pin=access_pin,
        admin_pin=admin_pin,
    )


def load_school_config(config_path: Path = DEFAULT_CONFIG_PATH) -> SchoolConfig:
    if not config_path.exists():
        return SchoolConfig()
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return SchoolConfig()
        return parse_school_config_dict(raw)
    except Exception:
        return SchoolConfig()


def save_school_config(
    config: SchoolConfig,
    config_path: Path = DEFAULT_CONFIG_PATH,
) -> SchoolConfig:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = config_path.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(config.to_storage_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp_path.replace(config_path)
    return config


def get_current_period_info(
    config: SchoolConfig | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """학교 시정표 기준으로 현재 진행 중인 교시/중식/쉬는시간 상태를 반환한다."""
    cfg = config or SchoolConfig()
    current = now or datetime.now()
    if current.weekday() >= len(cfg.days):
        return {"state": "weekend", "period_no": None, "label": "주말"}

    period_nums = cfg.period_numbers
    if not period_nums:
        return {"state": "break", "period_no": None, "label": "일과 미설정"}

    cur_min = current.hour * 60 + current.minute
    first_start = _hhmm_to_minutes(cfg.period_schedule[period_nums[0]][0])
    last_end = _hhmm_to_minutes(cfg.period_schedule[period_nums[-1]][1])

    if cur_min < first_start:
        return {"state": "before_school", "period_no": None, "label": "일과 전"}
    if cur_min > last_end:
        return {"state": "after_school", "period_no": None, "label": "일과 종료"}

    for p_no in period_nums:
        start_str, end_str = cfg.period_schedule[p_no]
        if _hhmm_to_minutes(start_str) <= cur_min <= _hhmm_to_minutes(end_str):
            return {
                "state": "period",
                "period_no": p_no,
                "label": f"{p_no}교시 ({start_str}~{end_str})",
            }

    if cfg.lunch_after_period > 0:
        lunch_start = _hhmm_to_minutes(cfg.lunch_schedule[0])
        lunch_end = _hhmm_to_minutes(cfg.lunch_schedule[1])
        if lunch_start < cur_min < lunch_end:
            return {
                "state": "lunch",
                "period_no": None,
                "label": f"중식 ({cfg.lunch_schedule[0]}~{cfg.lunch_schedule[1]})",
            }

    return {"state": "break", "period_no": None, "label": "쉬는 시간"}
