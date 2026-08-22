@echo off
set "DOWNLOAD_SCRIPT=download_smplx_locked_head.sh"
call "%~dp0run_download_script.bat" %*
exit /b %ERRORLEVEL%
