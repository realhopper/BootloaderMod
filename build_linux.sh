#!/usr/bin/env bash
set -euo pipefail
umask 022

cd "$(dirname "$0")"

echo "============================================================"
echo "  BootloaderMod - Linux Desktop Binary Build"
echo "============================================================"

# ------------------------------------------------------------------
# Step 0: System package & runtime library check (Ubuntu auto-install)
# ------------------------------------------------------------------
check_system_packages() {
  echo "[0/5] 시스템 필수 패키지 점검 중..."
  local distro_id=""
  local distro_like=""
  if [ -r /etc/os-release ]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    distro_id="${ID:-}"
    distro_like="${ID_LIKE:-}"
  fi

  if command -v apt-get >/dev/null 2>&1 && { [[ "$distro_id" =~ ^(ubuntu|debian|linuxmint|pop)$ ]] || [[ "$distro_like" =~ (ubuntu|debian) ]]; }; then
    local required_apt=(
      python3
      python3-venv
      python3-pip
      libxcb-cursor0
      libxcb-icccm4
      libxcb-xinerama0
      libxkbcommon-x11-0
      libgl1
      libegl1
      curl
      unzip
    )
    local missing=()
    for pkg in "${required_apt[@]}"; do
      if ! dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q "install ok installed"; then
        missing+=("$pkg")
      fi
    done

    if [ "${#missing[@]}" -gt 0 ]; then
      echo "[안내] Ubuntu/Debian 환경에서 누락된 필수 패키지를 발견했습니다:"
      printf '  - %s\n' "${missing[@]}"
      echo "[설치] 누락된 패키지를 자동 설치한 뒤 빌드를 계속 진행합니다..."
      if [ "$(id -u)" -eq 0 ]; then
        apt-get update && apt-get install -y "${missing[@]}"
      else
        sudo apt-get update && sudo apt-get install -y "${missing[@]}"
      fi
    else
      echo "  [OK] Ubuntu/Debian 필수 패키지 모두 설치됨"
    fi
  else
    # Non-Ubuntu/Debian distro: verify required commands & shared libraries, then list missing items
    local missing_items=()
    command -v python3 >/dev/null 2>&1 || missing_items+=("python3")
    python3 -m venv --help >/dev/null 2>&1 || missing_items+=("python3-venv (Python venv 모듈)")
    command -v curl >/dev/null 2>&1 || missing_items+=("curl")
    command -v unzip >/dev/null 2>&1 || missing_items+=("unzip")

    local ld_cache
    ld_cache="$(ldconfig -p 2>/dev/null || true)"
    for lib in libxcb-cursor.so.0 libxcb-icccm.so.4 libxcb-xinerama.so.0 libxkbcommon-x11.so.0 libGL.so.1 libEGL.so.1; do
      if ! grep -q "$lib" <<<"$ld_cache"; then
        missing_items+=("$lib (Qt6 GUI 런타임 라이브러리)")
      fi
    done

    if [ "${#missing_items[@]}" -gt 0 ]; then
      echo
      echo "[ERROR] 현재 배포판(${distro_id:-unknown})에서 빌드에 필요한 항목이 누락되어 있습니다:"
      printf '  - %s\n' "${missing_items[@]}"
      echo
      echo "배포판 패키지 관리자로 아래 패키지를 설치한 뒤 다시 실행해 주세요:"
      echo "  - Fedora/RHEL : sudo dnf install python3 python3-pip xcb-util-cursor xcb-util-wm libxkbcommon-x11 mesa-libGL mesa-libEGL curl unzip"
      echo "  - Arch Linux  : sudo pacman -S python python-pip xcb-util-cursor xcb-util-wm libxkbcommon-x11 libglvnd curl unzip"
      echo "  - openSUSE    : sudo zypper install python3 python3-pip libxcb-cursor0 libxcb-icccm4 libxkbcommon-x11-0 Mesa-libGL1 curl unzip"
      exit 1
    else
      echo "  [OK] 필수 명령어 및 Qt6 런타임 라이브러리 확인 완료 (${distro_id:-linux})"
    fi
  fi
}

check_system_packages

# ------------------------------------------------------------------
# Step 1: Ensure open-source tools (Platform-Tools + qdl) exist
# ------------------------------------------------------------------
if [ ! -f "tools/linux/platform-tools/adb" ] || [ ! -f "tools/linux/qdl/qdl" ]; then
  echo "[1/5] 오픈소스 도구(Platform-Tools, qualcomm/qdl) 다운로드 중..."
  bash scripts/fetch_tools.sh
else
  echo "[1/5] 오픈소스 도구(tools/linux/platform-tools, tools/linux/qdl) 확인 완료"
fi

# ------------------------------------------------------------------
# Step 2: Python venv & dependencies
# ------------------------------------------------------------------
if [ ! -d ".venv" ]; then
  echo "[2/5] 가상환경(.venv) 생성 중..."
  python3 -m venv .venv
fi

echo "[3/5] PySide6-Essentials & PyInstaller 확인 및 테스트 실행 중..."
if ! .venv/bin/python -c "import PySide6, PyInstaller" >/dev/null 2>&1; then
  .venv/bin/python -m pip install --upgrade pip PySide6-Essentials pyinstaller
fi

QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v

# ------------------------------------------------------------------
# Step 4: Build single native desktop binary (bundles tools/linux)
# ------------------------------------------------------------------
echo "[4/5] dist/BootloaderMod 네이티브 데스크톱 단일 바이너리 빌드 중..."
.venv/bin/pyinstaller --clean --noconfirm bootloader_mod.spec

# ------------------------------------------------------------------
# Step 5: Prepare user-facing directories next to dist binary
# ------------------------------------------------------------------
echo "[5/5] 배포 폴더 구조 준비 중 (dist/firmware, dist/backups, dist/log)..."
mkdir -p -m 755 dist/firmware dist/backups dist/log
chmod 755 dist dist/firmware dist/backups dist/log

echo
echo "[완료] 빌드 성공: dist/BootloaderMod"
echo "  * 오픈소스 도구(adb, fastboot, qualcomm/qdl)가 단일 바이너리 내부에 포함되었습니다."
echo "  * 바로 실행하기: ./dist/BootloaderMod   (또는 python3 run_app.py)"
echo "  * 사용자가 실행 폴더(dist/)에 배치할 파일:"
echo "      - [공통 필수] dist/firmware/prog_firehose_ddr.elf"
echo "      - [Unlock 전용 필수] dist/sn.img  (본인 기기 전용 언락 토큰)"
echo "      - [자동 생성] dist/backups/ 및 dist/last_run.log"
