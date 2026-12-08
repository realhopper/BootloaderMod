@echo off
setlocal enabledelayedexpansion

echo ============================================================
echo   BootloaderMod - Windows Desktop EXE Build Script
echo ============================================================

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.10+ 가 PATH에 없습니다. python.org에서 설치 후 다시 실행해 주세요.
    exit /b 1
)

if not exist ".venv" (
    echo [1/4] 빌드용 가상환경(.venv) 생성 중...
    python -m venv .venv
    if errorlevel 1 exit /b 1
)

echo [2/4] PySide6-Essentials 및 PyInstaller 설치 / 테스트 실행 중...
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip PySide6-Essentials pyinstaller
if errorlevel 1 exit /b 1

set QT_QPA_PLATFORM=offscreen
python -m unittest discover -s tests -v
if errorlevel 1 (
    echo [ERROR] 단위 테스트에 실패했습니다. 빌드를 중단합니다.
    exit /b 1
)

echo [3/4] BootloaderMod.exe 네이티브 데스크톱 앱 빌드 중...
pyinstaller --clean --noconfirm bootloader_mod.spec
if errorlevel 1 exit /b 1

echo [4/4] 배포용 폴더 구조 준비 중 (dist\firmware, dist\backups, dist\log)...
if not exist "dist\firmware" mkdir "dist\firmware"
if not exist "dist\backups" mkdir "dist\backups"
if not exist "dist\log" mkdir "dist\log"

echo.
echo [완료] 빌드 성공: dist\BootloaderMod.exe
echo   * tools\windows\ 아래 오픈소스 도구(adb, fastboot, qdl)가 단일 EXE 내부에 포함됩니다.
echo.
echo 실행 파일이 있는 폴더(dist\)에 아래 파일을 배치하세요:
echo   - [공통 필수] dist\firmware\prog_firehose_ddr.elf
echo   - [Unlock 전용 필수] dist\sn.img  (본인 기기 시리얼로 레노버에서 발급받은 파일)
echo   - [자동 저장] dist\backups\ 및 dist\last_run.log
echo.
endlocal
