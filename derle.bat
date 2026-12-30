@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==================================================
echo   TOKBYS Bot - Tek Tikla (.exe Klasor) Derleme
echo ==================================================
echo.

set "PYTHON_CMD="
if defined PYTHON (
    set "PYTHON_CMD=%PYTHON%"
) else (
    py --version >nul 2>&1
    if not errorlevel 1 (
        set "PYTHON_CMD=py"
    ) else (
        python --version >nul 2>&1
        if not errorlevel 1 (
            set "PYTHON_CMD=python"
        ) else if exist "%LOCALAPPDATA%\Python\bin\python.exe" (
            set "PYTHON_CMD=%LOCALAPPDATA%\Python\bin\python.exe"
        )
    )
)
if "%PYTHON_CMD%"=="" (
    echo [HATA] Python komutu bulunamadi. Lutfen Python kurun.
    if "%NO_PAUSE%"=="" if "%1" neq "--nopause" pause
    exit /b 1
)

"%PYTHON_CMD%" -m PyInstaller --version >nul 2>&1
if errorlevel 1 (
    echo [BILGI] PyInstaller bulunamadi, kuruluyor...
    "%PYTHON_CMD%" -m pip install --upgrade pyinstaller
    if errorlevel 1 (
        echo [HATA] PyInstaller kurulumu basarisiz oldu.
        if "%NO_PAUSE%"=="" if "%1" neq "--nopause" pause
        exit /b 1
    )
)

"%PYTHON_CMD%" -c "import certifi" >nul 2>&1
if errorlevel 1 (
    echo [BILGI] certifi bulunamadi, kuruluyor...
    "%PYTHON_CMD%" -m pip install --upgrade certifi
    if errorlevel 1 (
        echo [HATA] certifi kurulumu basarisiz oldu.
        if "%NO_PAUSE%"=="" if "%1" neq "--nopause" pause
        exit /b 1
    )
)

"%PYTHON_CMD%" -c "import pypdf, pdfplumber" >nul 2>&1
if errorlevel 1 (
    echo [BILGI] pypdf/pdfplumber bulunamadi, kuruluyor...
    "%PYTHON_CMD%" -m pip install --upgrade pypdf pdfplumber
    if errorlevel 1 (
        echo [HATA] pypdf/pdfplumber kurulumu basarisiz oldu.
        if "%NO_PAUSE%"=="" if "%1" neq "--nopause" pause
        exit /b 1
    )
)

echo [1/3] Eski gecici derleme dosyalari temizleniyor...
if exist "build" rmdir /s /q "build"
if exist "dist\TOKBYS_Bot" rmdir /s /q "dist\TOKBYS_Bot"
if exist "TOKBYS_Bot.spec" del /f /q "TOKBYS_Bot.spec"

echo [2/3] TOKBYS_Bot paketleniyor...
"%PYTHON_CMD%" -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --onedir ^
    --noconsole ^
    --windowed ^
    --name "TOKBYS_Bot" ^
    --icon "assets\tokbys_icon.ico" ^
    --add-data "assets;assets" ^
    --collect-all customtkinter ^
    --collect-all certifi ^
    --collect-all playwright ^
    --collect-all pdfplumber ^
    --collect-all pdfminer ^
    --hidden-import pypdf ^
    --hidden-import maas_parser ^
    --hidden-import openpyxl ^
    --hidden-import updater ^
    --hidden-import ayarlar ^
    --hidden-import browser ^
    --hidden-import parser ^
    app.py

if errorlevel 1 (
    echo.
    echo [HATA] Derleme sirasinda hata olustu.
    if "%NO_PAUSE%"=="" if "%1" neq "--nopause" pause
    exit /b 1
)

echo [3/3] Gecici build ve .spec dosyalari siliniyor...
if exist "build" rmdir /s /q "build"
if exist "TOKBYS_Bot.spec" del /f /q "TOKBYS_Bot.spec"

echo.
echo ==================================================
echo   TAMAMLANDI: dist\TOKBYS_Bot\TOKBYS_Bot.exe
echo ==================================================
if "%NO_PAUSE%"=="" if "%1" neq "--nopause" pause