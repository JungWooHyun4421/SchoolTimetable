#!/usr/bin/env bash
set -euo pipefail

echo "=================================================="
echo "  전학년 이동수업 실시간 출석부 실행 (macOS/Linux)"
echo "=================================================="

if ! command -v python3 >/dev/null 2>&1; then
  echo "[오류] python3 (3.11 이상)가 설치되어 있지 않습니다."
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "[1/3] 가상환경(.venv) 생성 중..."
  python3 -m venv .venv
fi

echo "[2/3] 필수 패키지 확인 및 설치 중..."
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt

echo "[3/3] 서버를 시작합니다: http://localhost:8000"
exec .venv/bin/python -X utf8 run.py
