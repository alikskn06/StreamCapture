@echo off
chcp 65001 >nul
setlocal

cd /d "%~dp0"

echo [1/5] Bagimliliklar kontrol ediliyor...
python -c "import PyInstaller, PIL, pystray" >nul 2>&1
if errorlevel 1 (
    echo Eksik paketler kuruluyor...
    python -m pip install -r app\requirements.txt
    if errorlevel 1 (
        echo Bagimliliklar kurulamadi. Python ve pip kurulumunu kontrol edin.
        pause
        exit /b 1
    )
)

echo [2/5] Ikonlar uretiliyor...
python app\generate_icons.py
if errorlevel 1 (
    echo Ikonlar uretilemedi. Pillow kurulumunu kontrol edin.
    pause
    exit /b 1
)

echo [3/5] Eski derleme dosyalari temizleniyor...
if exist build rmdir /s /q build
if exist "dist\StreamCapture" rmdir /s /q "dist\StreamCapture"
if exist "dist\StreamCapture_Setup.exe" del /q "dist\StreamCapture_Setup.exe"

echo [4/5] StreamCapture.exe olusturuluyor...
python -m PyInstaller --noconfirm --clean --noconsole --onedir --paths app --name "StreamCapture" --icon "app\assets\icon.ico" --add-data "app\assets;assets" --hidden-import pystray._win32 --collect-submodules pystray app\main.py
if errorlevel 1 (
    echo Derleme basarisiz oldu.
    pause
    exit /b 1
)

if not exist "dist\StreamCapture\StreamCapture.exe" (
    echo dist\StreamCapture\StreamCapture.exe bulunamadi.
    pause
    exit /b 1
)

echo Tamamlandi: dist\StreamCapture\StreamCapture.exe

if not exist "installer.iss" (
    echo [5/5] installer.iss bulunamadi, kurulum paketi atlaniyor.
    pause
    exit /b 0
)

call :find_iscc

if not defined ISCC (
    echo [5/5] Inno Setup 6 bulunamadi. winget ile otomatik kuruluyor...
    where winget >nul 2>&1
    if not errorlevel 1 (
        winget install --id JRSoftware.InnoSetup -e --accept-package-agreements --accept-source-agreements
        call :find_iscc
    ) else (
        echo winget bulunamadi.
    )
)

if not defined ISCC (
    echo [5/5] Inno Setup 6 yine bulunamadi. Kurulum paketi olusturulmadi.
    echo Elle kurulum: https://jrsoftware.org/isdl.php
    echo Kurduktan sonra bu betigi tekrar calistirin.
    pause
    exit /b 1
)

echo [5/5] Kurulum paketi olusturuluyor...
echo Kullanilan ISCC: "%ISCC%"
"%ISCC%" installer.iss
if errorlevel 1 (
    echo Kurulum paketi olusturulamadi.
    pause
    exit /b 1
)

echo Tamamlandi: dist\StreamCapture_Setup.exe
pause
endlocal
exit /b 0

:find_iscc
set "ISCC="
for /f "delims=" %%I in ('where ISCC.exe 2^>nul') do (
    if exist "%%~I" (
        set "ISCC=%%~I"
        exit /b 0
    )
)
if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if defined ISCC exit /b 0
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if defined ISCC exit /b 0
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if defined ISCC exit /b 0
call :check_iscc_reg "HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1"
if defined ISCC exit /b 0
call :check_iscc_reg "HKLM\Software\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1"
if defined ISCC exit /b 0
call :check_iscc_reg "HKLM\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1"
if defined ISCC exit /b 0
exit /b 1

:check_iscc_reg
for /f "tokens=2,*" %%A in ('reg query "%~1" /v InstallLocation 2^>nul ^| findstr /i "InstallLocation"') do (
    if not "%%~B"=="" (
        if exist "%%~BISCC.exe" (
            set "ISCC=%%~BISCC.exe"
            exit /b 0
        ) else if exist "%%~B\ISCC.exe" (
            set "ISCC=%%~B\ISCC.exe"
            exit /b 0
        )
    )
)
exit /b 1