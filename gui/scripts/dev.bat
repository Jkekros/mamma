@echo off
setlocal EnableDelayedExpansion
REM  dev.bat — Start MAMMA GUI in development mode
REM  Flask backend on :8000  +  Vite dev server on :3000 (proxies /api -> :8000)
REM  Windows equivalent of gui/scripts/dev.sh
REM
REM  Prerequisites:
REM    - conda (Miniconda or Anaconda) must be on PATH
REM    - the 'mamma' conda env must exist
REM      (conda env create -f requirements\mamma_conda.yaml)
REM
REM  Optional overrides (set before running):
REM    set MAMMA_DATA_DIR=D:\my\data
REM    set MAMMA_INTERFACE_DIR=D:\my\interface
REM    set MAMMA_DEFAULT_TASK_JSON=D:\my\task.yaml

REM ── Resolve gui\ root and repo root ──────────────────────────────────────
pushd "%~dp0.."
set "ROOT=%CD%"
popd
pushd "%~dp0..\.."
set "REPO_ROOT=%CD%"
popd

REM ── Activate mamma conda env ──────────────────────────────────────────────
call conda activate mamma 2>nul
if errorlevel 1 (
    echo [ERROR] Could not activate conda env 'mamma'.
    echo         Open an Anaconda Prompt or run: conda init cmd.exe
    echo         Then create the env: conda env create -f requirements\mamma_conda.yaml
    pause & exit /b 1
)

REM ── Data and interface directories ───────────────────────────────────────
if not defined MAMMA_DATA_DIR      set "MAMMA_DATA_DIR=%ROOT%\var"
if not defined MAMMA_INTERFACE_DIR set "MAMMA_INTERFACE_DIR=%MAMMA_DATA_DIR%\interface"
if not defined MAMMA_DEFAULT_TASK_JSON set "MAMMA_DEFAULT_TASK_JSON=%REPO_ROOT%\configs\examples\quick_tasks\140725_Breakdance.yaml"

mkdir "%MAMMA_DATA_DIR%" 2>nul
mkdir "%MAMMA_INTERFACE_DIR%\capture_jsons" 2>nul
mkdir "%MAMMA_INTERFACE_DIR%\task_jsons" 2>nul
mkdir "%MAMMA_INTERFACE_DIR%\samples\tasks" 2>nul

REM ── Seed preset picker on first launch ───────────────────────────────────
dir /b "%MAMMA_INTERFACE_DIR%\samples\tasks" 2>nul | findstr "." >nul
if errorlevel 1 (
    if exist "%REPO_ROOT%\configs\examples\quick_tasks\140725_Breakdance.yaml" (
        copy "%REPO_ROOT%\configs\examples\quick_tasks\140725_Breakdance.yaml" "%MAMMA_INTERFACE_DIR%\samples\tasks\" >nul
        echo ==^> seeded preset: 140725_Breakdance.yaml (quick_tasks)
    )
    if exist "%REPO_ROOT%\configs\examples\tasks\140725_Breakdance.yaml" (
        copy "%REPO_ROOT%\configs\examples\tasks\140725_Breakdance.yaml" "%MAMMA_INTERFACE_DIR%\samples\tasks\" >nul
        echo ==^> seeded preset: 140725_Breakdance.yaml (tasks)
    )
)

echo.
echo ==^> MAMMA_DATA_DIR=%MAMMA_DATA_DIR%
echo ==^> MAMMA_INTERFACE_DIR=%MAMMA_INTERFACE_DIR%
echo ==^> MAMMA_DEFAULT_TASK_JSON=%MAMMA_DEFAULT_TASK_JSON%
echo.

REM ── Start backend in a new console window ────────────────────────────────
start "MAMMA Backend :8000" /d "%ROOT%\backend" cmd /k "conda activate mamma && python app.py"

REM ── Start frontend in a new console window ───────────────────────────────
REM    Installs node_modules on first run (Node 20 ships in the mamma env)
start "MAMMA Frontend :3000" /d "%ROOT%\frontend" cmd /k "conda activate mamma && (if not exist node_modules npm install) && npm run dev"

echo ==^> backend  : http://localhost:8000
echo ==^> frontend : http://localhost:3000   (proxies /api -^> :8000)
echo.
echo Servers are running in their own windows.
echo Close those windows (or press Ctrl-C inside them) to stop.
echo.
