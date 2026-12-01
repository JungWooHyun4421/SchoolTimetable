@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==================================================
echo   전학년 이동수업 실시간 출석부 실행 ^(Windows^)
echo ==================================================
echo.

where python >nul 2>nul
if errorlevel 1 goto :no_python

if exist ".venv\Scripts\python.exe" goto :install_deps
echo [1/3] 가상환경(.venv)을 생성하는 중입니다...
python -m venv .venv
if errorlevel 1 goto :venv_error

:install_deps
echo [2/3] 필수 패키지를 확인하고 설치하는 중입니다...
".venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt
if errorlevel 1 goto :pip_error

echo [3/3] 서버를 시작합니다.
echo       접속 주소: http://localhost:8000
echo       종료하려면 이 창에서 Ctrl+C 를 누르세요.
echo.
if "%~1"=="--check" goto :check_ok

start /b "" cmd /c "timeout /t 2 /nobreak >nul & start http://localhost:8000"
".venv\Scripts\python.exe" -X utf8 run.py
pause
exit /b 0

:check_ok
echo [확인 완료] 배치 파일 및 실행 환경이 정상입니다.
exit /b 0

:no_python
echo [오류] Python 3.11 이상이 설치되어 있지 않습니다.
echo https://www.python.org/downloads/ 에서 Python 설치 시
echo "Add Python to PATH" 옵션을 체크한 뒤 다시 실행해 주세요.
pause
exit /b 1

:venv_error
echo [오류] 가상환경(.venv) 생성에 실패했습니다.
pause
exit /b 1

:pip_error
echo [오류] 필수 패키지 설치에 실패했습니다. 인터넷 연결을 확인해 주세요.
pause
exit /b 1
