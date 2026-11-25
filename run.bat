@echo off
rem One command: install, make safe passwords on the first run, start the server.   run.bat
cd /d "%~dp0"
if not exist .venv ( py -3 -m venv .venv || python -m venv .venv )
call .venv\Scripts\activate.bat
if not "%TT_SKIP_PIP%"=="1" pip install -q -r requirements.txt
python -m app.makeenv
for /f "usebackq eol=# tokens=1,* delims==" %%a in (".env") do set "%%a=%%b"
set TT_REQUIRE_SECURE=1
if "%PORT%"=="" set PORT=8000
echo เปิดที่ http://localhost:%PORT%  (หยุดด้วย Ctrl+C)
uvicorn app.main:app --host 0.0.0.0 --port %PORT%
