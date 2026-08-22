@echo off
set "DOWNLOAD_SCRIPT=download_mamma_multi_people.sh"
call "%~dp0run_download_script.bat" %*
exit /b %ERRORLEVEL%
