from __future__ import annotations

import os
from pathlib import Path
import uvicorn


def _load_dotenv_if_present() -> None:
    env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


if __name__ == "__main__":
    _load_dotenv_if_present()
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8000"))
    # WebSocket 실시간 브로드캐스트 및 SQLite WAL 단일 프로세스 정합성을 위해 workers=1 유지
    uvicorn.run("app.main:app", host=host, port=port, reload=False, workers=1)
