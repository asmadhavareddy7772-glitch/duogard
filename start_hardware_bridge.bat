@echo off
cd /d "%~dp0"
echo Starting DuoGuard Hardware Bridge (COM24 -> Render Cloud)...
".\.venv\Scripts\python.exe" -m backend.usb_render_bridge %*
pause
