@echo off
rem ---------------------------------------------------------------------------
rem n3-tui launcher.
rem KEEP THIS FILE PURE ASCII. cmd.exe reads .bat files in the OEM codepage
rem (936/GBK on zh-CN). Non-ASCII bytes here get mis-decoded, break the
rem parenthesis blocks and the file aborts instantly (window flashes and
rem closes). All Chinese lives inside the Python TUI, which does UTF-8 itself.
rem ---------------------------------------------------------------------------
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem Detect "double-clicked from Explorer" so we can hold the window open.
set "LAUNCHED="
echo %cmdcmdline% | find /i "%~nx0" >nul && set "LAUNCHED=1"

where python >nul 2>nul
if errorlevel 1 goto nopython

python -c "import sys;sys.exit(0 if sys.maxsize>2**32 else 1)" >nul 2>nul
if errorlevel 1 goto not64

python -m n3tui %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto failed
rem Hold the window only for the double-click case (no arguments).
if defined LAUNCHED if "%~1"=="" pause
exit /b 0

:nopython
echo.
echo [x] Python not found in PATH.
echo     Install 64-bit Python 3.9+ and tick "Add python.exe to PATH".
echo.
pause
exit /b 1

:not64
echo.
echo [x] This python is 32-bit. dji_usb / libusb0.dll need a 64-bit interpreter.
echo.
pause
exit /b 1

:failed
echo.
echo [x] n3-tui exited with code %RC%.
echo     The error is above this line. Task logs: %~dp0logs
pause
exit /b %RC%
