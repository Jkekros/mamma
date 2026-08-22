@echo off
set "DOWNLOAD_SCRIPT=download_example.sh"
call "%~dp0run_download_script.bat" %*
exit /b %ERRORLEVEL%
