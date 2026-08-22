@echo off
setlocal EnableDelayedExpansion
REM  prod.bat — Start MAMMA GUI in production mode
REM  Builds the React bundle once, then serves everything from a single
REM  waitress WSGI worker on :8000 (no Vite dev server, no auto-reloader).
REM  Windows equivalent of gui/scripts/prod.sh
REM
REM  Usage:
REM    prod.bat              — always rebuilds the React bundle first
REM    prod.bat --skip-build — reuse existing build\ dir (rebuild if missing)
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
REM    set MAMMA_BIND_HOST=0.0.0.0
REM    set MAMMA_BIND_PORT=8000
REM    set MAMMA_DEBUG=1

REM ── Parse arguments ───────────────────────────────────────────────────────
set "SKIP_BUILD=0"
for %%a in (%*) do (
    if /i "%%a"=="--skip-build" set "SKIP_BUILD=1"
    if /i "%%a"=="-h"           goto :usage
    if /i "%%a"=="--help"       goto :usage
)
goto :main

:usage
echo Usage: prod.bat [--skip-build]
echo.
echo   --skip-build   Reuse gui\frontend\build\ if present; only rebuild if missing.
exit /b 0

:main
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
if not defined MAMMA_BIND_HOST     set "MAMMA_BIND_HOST=127.0.0.1"
if not defined MAMMA_BIND_PORT     set "MAMMA_BIND_PORT=8000"
if not defined MAMMA_DEBUG         set "MAMMA_DEBUG=0"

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

REM ── Build React bundle ────────────────────────────────────────────────────
set "BUILD_DIR=%ROOT%\frontend\build"
if "%SKIP_BUILD%"=="1" (
    if exist "%BUILD_DIR%\" (
        echo ==^> reusing existing build: %BUILD_DIR%
        goto :start_server
    ) else (
        echo ==^> --skip-build set but %BUILD_DIR% is missing; building anyway
    )
)

if not exist "%ROOT%\frontend\node_modules\" (
    echo ==^> frontend: npm install
    pushd "%ROOT%\frontend"
    npm install
    if errorlevel 1 ( echo [ERROR] npm install failed & pause & exit /b 1 )
    popd
)

echo ==^> frontend: npm run build
pushd "%ROOT%\frontend"
npm run build
if errorlevel 1 ( echo [ERROR] npm run build failed & pause & exit /b 1 )
popd

:start_server
echo.
echo ==^> MAMMA_DATA_DIR=%MAMMA_DATA_DIR%
echo ==^> MAMMA_INTERFACE_DIR=%MAMMA_INTERFACE_DIR%
echo ==^> MAMMA_DEFAULT_TASK_JSON=%MAMMA_DEFAULT_TASK_JSON%
echo ==^> MAMMA_BIND_HOST=%MAMMA_BIND_HOST%
echo ==^> MAMMA_BIND_PORT=%MAMMA_BIND_PORT%
echo ==^> MAMMA_DEBUG=%MAMMA_DEBUG%
echo ==^> bundle: %BUILD_DIR%
echo ==^> open: http://%MAMMA_BIND_HOST%:%MAMMA_BIND_PORT%/
echo.

REM ── Start waitress (foreground — Ctrl-C to stop) ─────────────────────────
cd /d "%ROOT%\backend"
waitress-serve --listen="%MAMMA_BIND_HOST%:%MAMMA_BIND_PORT%" app:app
