from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path
import secrets
import time

from app.config import SchoolConfig

SESSION_COOKIE_NAME = "school_att_session"
SESSION_MAX_AGE_SECONDS = 60 * 60 * 24 * 14  # 14일


def load_or_create_session_secret(data_dir: Path) -> str:
    env_secret = (os.environ.get("SESSION_SECRET") or "").strip()
    if env_secret:
        return env_secret

    secret_file = data_dir / ".session_secret"
    if secret_file.exists():
        stored = secret_file.read_text(encoding="utf-8").strip()
        if len(stored) >= 32:
            return stored

    data_dir.mkdir(parents=True, exist_ok=True)
    generated = secrets.token_hex(32)
    secret_file.write_text(generated, encoding="utf-8")
    return generated


def _pin_digest(pin: str) -> str:
    return hashlib.sha256(pin.encode("utf-8")).hexdigest()[:16]


def create_session_token(role: str, secret: str, pin: str) -> str:
    issued_at = str(int(time.time()))
    payload = f"{role}:{issued_at}:{_pin_digest(pin)}"
    sig = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{role}.{issued_at}.{sig}"


def _verify_token_for_role(token: str, expected_role: str, secret: str, expected_pin: str) -> bool:
    if not token or not expected_pin:
        return False
    parts = token.split(".")
    if len(parts) != 3:
        return False
    role, issued_at_str, sig = parts
    if role != expected_role:
        return False
    try:
        issued_at = int(issued_at_str)
    except ValueError:
        return False
    now = int(time.time())
    if issued_at > now + 60 or (now - issued_at) > SESSION_MAX_AGE_SECONDS:
        return False

    payload = f"{role}:{issued_at_str}:{_pin_digest(expected_pin)}"
    expected_sig = hmac.new(
        secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(sig, expected_sig)


def has_required_access(
    token: str | None,
    required_role: str,
    secret: str,
    config: SchoolConfig,
) -> bool:
    """요청된 권한('teacher' 또는 'admin')이 현재 PIN 설정과 세션 토큰으로 충족되는지 검증한다."""
    if required_role == "admin":
        admin_pin = config.effective_admin_pin
        if not admin_pin:
            return True
        return _verify_token_for_role(token or "", "admin", secret, admin_pin)

    # teacher 접근 권한
    access_pin = config.effective_access_pin
    if not access_pin:
        return True
    if _verify_token_for_role(token or "", "teacher", secret, access_pin):
        return True
    # 관리자 PIN으로 로그인한 세션은 교사 화면도 함께 이용 가능
    admin_pin = config.effective_admin_pin
    if admin_pin and _verify_token_for_role(token or "", "admin", secret, admin_pin):
        return True
    return False


def authenticate_pin(
    pin_input: str,
    required_role: str,
    config: SchoolConfig,
) -> tuple[str, str] | None:
    """입력된 PIN을 검증해 성공 시 (발급할_role, 매칭된_pin) 튜플을 반환한다."""
    cleaned = (pin_input or "").strip()
    if not cleaned:
        return None

    admin_pin = config.effective_admin_pin
    access_pin = config.effective_access_pin

    if required_role == "admin":
        if admin_pin and hmac.compare_digest(cleaned, admin_pin):
            return "admin", admin_pin
        return None

    if admin_pin and hmac.compare_digest(cleaned, admin_pin):
        return "admin", admin_pin
    if access_pin and hmac.compare_digest(cleaned, access_pin):
        return "teacher", access_pin
    return None


def is_safe_next_path(next_path: str | None, default: str = "/") -> str:
    candidate = (next_path or "").strip()
    if not candidate or not candidate.startswith("/") or candidate.startswith("//"):
        return default
    return candidate
