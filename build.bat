@echo off
REM ============================================================
REM  Builds dist\PROEDIT_STUDIO.exe  (Windows 10/11, 64-bit)
REM  Requires: Python 3.11-3.13 x64 from python.org on PATH
REM  Usage:    build.bat            (single-file exe)
REM            build.bat onedir     (folder build, starts faster)
REM ============================================================
setlocal
cd /d "%~dp0"

where py >nul 2>nul && (set PY=py -3) || (set PY=python)

if not exist .venv (
    echo [1/4] Creating virtual environment...
    %PY% -m venv .venv || goto :error
)
call .venv\Scripts\activate.bat || goto :error

echo [2/4] Installing dependencies...
python -m pip install --upgrade pip >nul
pip install -r requirements-dev.txt || goto :error
REM faster-whisper pulls in CPU-only onnxruntime, which shadows onnxruntime-gpu
pip uninstall -y onnxruntime onnxruntime-gpu >nul
pip install onnxruntime-gpu || goto :error

echo [3/4] Running engine tests...
python -m pytest tests\test_engine.py -q || (
    echo Tests failed - fix before shipping. Building anyway in 5s...
    timeout /t 5 >nul
)

echo [4/4] Building exe...
if /I "%1"=="onedir" (set PROEDIT_ONEDIR=1) else (set PROEDIT_ONEDIR=)
pyinstaller --noconfirm --clean proedit_studio.spec || goto :error

echo.
if "%PROEDIT_ONEDIR%"=="1" (
    echo Done: dist\PROEDIT_STUDIO\PROEDIT_STUDIO.exe
) else (
    echo Done: dist\PROEDIT_STUDIO.exe
)
exit /b 0

:error
echo BUILD FAILED (see messages above)
exit /b 1
