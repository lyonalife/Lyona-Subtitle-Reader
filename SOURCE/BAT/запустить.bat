@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
set "PYTHONDONTWRITEBYTECODE=1"
set "NLTK_DATA=%CD%\.qwen-venv\nltk_data"
set "CHECK_PY=import platform,sys; sys.exit(sys.version_info[:3] != (3, 11, 9) or platform.machine().lower() not in ('amd64', 'x86_64') or sys.maxsize < 2**32)"

if exist ".venv\Scripts\python.exe" if exist ".qwen-venv\Scripts\python.exe" goto BASE_DEPS
set "PY_CMD="
py -3.11-64 -c "%CHECK_PY%" >nul 2>&1
if not errorlevel 1 set "PY_CMD=py -3.11-64"
if not defined PY_CMD (
  python -c "%CHECK_PY%" >nul 2>&1
  if not errorlevel 1 set "PY_CMD=python"
)
if not defined PY_CMD goto NO_PYTHON
if not exist ".venv\Scripts\python.exe" (
  echo Preparing the main Python environment...
  %PY_CMD% -m venv .venv
  if errorlevel 1 goto ERROR
)
if not exist ".qwen-venv\Scripts\python.exe" (
  echo Preparing the Qwen Python environment...
  %PY_CMD% -m venv .qwen-venv
  if errorlevel 1 goto ERROR
)

:BASE_DEPS
if not exist ".venv\.deps_public_v1" (
  echo Installing main dependencies. Internet required on first launch...
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --only-binary=:all: -r requirements.txt
  if errorlevel 1 goto ERROR
  ".venv\Scripts\python.exe" -m pip check
  if errorlevel 1 goto ERROR
  echo ready>".venv\.deps_public_v1"
)
if not exist ".qwen-venv\.deps_public_v1" (
  echo Installing Qwen dependencies. Internet required on first launch...
  ".qwen-venv\Scripts\python.exe" -m pip install --disable-pip-version-check --only-binary=:all: -r requirements-qwen.txt
  if errorlevel 1 goto ERROR
  ".qwen-venv\Scripts\python.exe" -m pip check
  if errorlevel 1 goto ERROR
  ".qwen-venv\Scripts\python.exe" -c "import nltk; nltk.data.find('tokenizers/punkt_tab/english/')" >nul 2>&1
  if errorlevel 1 (
    ".qwen-venv\Scripts\python.exe" -c "import os,nltk; assert nltk.download('punkt_tab', download_dir=os.environ['NLTK_DATA'], quiet=True, raise_on_error=True); nltk.data.find('tokenizers/punkt_tab/english/')"
    if errorlevel 1 goto ERROR
  )
  echo ready>".qwen-venv\.deps_public_v1"
)
echo Starting Lyona Subtitle Reader...
".venv\Scripts\python.exe" "%~dp0subtitle_reader.py"
if errorlevel 1 goto ERROR
exit /b 0

:NO_PYTHON
echo Install Python 3.11.9 x64 from https://www.python.org/downloads/release/python-3119/
echo Select "Add python.exe to PATH" in the installer.
pause
exit /b 1

:ERROR
echo.
echo Startup failed. See the error above.
pause
exit /b 1
