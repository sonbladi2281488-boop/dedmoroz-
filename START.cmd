@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if exist "%LocalAppData%\Programs\Python\Python313\python.exe" (
    "%LocalAppData%\Programs\Python\Python313\python.exe" bot.py
    goto done
)
python -c "import sys; assert sys.version_info.major == 3" >nul 2>nul
if not errorlevel 1 (
    python bot.py
    goto done
)
py -3 bot.py
:done
pause
