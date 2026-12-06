@echo off
setlocal
cd /d "%~dp0"

where pythonw >nul 2>&1
if %ERRORLEVEL%==0 (
    where python >nul 2>&1
    if %ERRORLEVEL%==0 (
        python -c "import tkinter" >nul 2>&1
        if errorlevel 1 (
            echo Python with Tkinter is required. Install Python with Tcl/Tk support and try again.
            pause
            exit /b 1
        )
    )
    start "" pythonw "%~dp0app\wintolin_gui.py"
    exit /b 0
)

where python >nul 2>&1
if %ERRORLEVEL%==0 (
    python "%~dp0app\wintolin_gui.py"
    exit /b %ERRORLEVEL%
)

echo Python 3 was not found in PATH. Please install Python 3 from python.org.
pause
exit /b 1
