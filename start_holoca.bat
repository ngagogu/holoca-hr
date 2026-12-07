@echo off
chcp 65001 >NUL
cd /d "%~dp0"
where py >NUL 2>&1
if %errorlevel%==0 (
  py holoca_hr_viewer.py --lan
) else (
  python holoca_hr_viewer.py --lan
)
pause
