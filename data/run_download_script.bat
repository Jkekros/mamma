@echo off
setlocal
set "LAUNCHER_DIR=%~dp0"

rem Shared Windows launcher for the dataset download scripts.
rem Git for Windows includes the Bash runtime required by the .sh files.

if not defined DOWNLOAD_SCRIPT (
    echo Error: no download script was specified. 1>&2
    exit /b 2
)

set "BASH_EXE="
if exist "%ProgramFiles%\Git\bin\bash.exe" set "BASH_EXE=%ProgramFiles%\Git\bin\bash.exe"
if not defined BASH_EXE if exist "%LocalAppData%\Programs\Git\bin\bash.exe" set "BASH_EXE=%LocalAppData%\Programs\Git\bin\bash.exe"
if not defined BASH_EXE if defined ProgramFiles(x86) if exist "%ProgramFiles(x86)%\Git\bin\bash.exe" set "BASH_EXE=%ProgramFiles(x86)%\Git\bin\bash.exe"

if not defined BASH_EXE (
    for /f "delims=" %%B in ('where bash.exe 2^>nul') do if not defined BASH_EXE set "BASH_EXE=%%B"
)

if not defined BASH_EXE (
    echo Error: Bash was not found. Install Git for Windows from https://git-scm.com/download/win 1>&2
    echo Then run this .bat file again. 1>&2
    exit /b 1
)

echo(%BASH_EXE%| findstr /i /c:"\Windows\System32\bash.exe" >nul
if not errorlevel 1 (
    for /f "delims=" %%D in ('wsl.exe wslpath -a "%LAUNCHER_DIR%"') do set "WSL_SCRIPT_DIR=%%D"
    if not defined WSL_SCRIPT_DIR (
        echo Error: WSL is installed but the data directory could not be mapped into it. 1>&2
        exit /b 1
    )
    wsl.exe env "PATH=%WSL_SCRIPT_DIR%/windows-bin:$PATH" bash "%WSL_SCRIPT_DIR%/%DOWNLOAD_SCRIPT%" %*
    exit /b %ERRORLEVEL%
)

pushd "%LAUNCHER_DIR%" || exit /b 1
set "PATH=%LAUNCHER_DIR%windows-bin;%PATH%"
"%BASH_EXE%" "./%DOWNLOAD_SCRIPT%" %*
set "RESULT=%ERRORLEVEL%"
popd
exit /b %RESULT%
