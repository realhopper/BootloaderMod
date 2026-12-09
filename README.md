# BootloaderMod (TB371FC)

**Windows**

![BootloaderMod Windows 실행 화면](docs/windows_run.png)

**Linux**

![BootloaderMod Linux 실행 화면](docs/linux_run.png)

**Lenovo Xiaoxin Pad Pro 12.7 (2023) — 모델명 `TB371FC` (Snapdragon 870 / SM8250)** 전용 **부트로더 Unlock & Lock 데스크톱 앱**입니다.

- **라이트 모드 네이티브 데스크톱 앱 (PySide6 / Qt 6)**: 브라우저 없이 독립 창으로 실행되며, 상단 중앙 4개 메인 탭(`개요`, `Unlock`, `Lock 준비`, `Lock 실행`)과 우측 상단 설정 아이콘, 하단 **Status Bar + 진행률 표시줄**, 모든 탭에서 동일한 위치·높이로 고정된 **터미널 로그**를 제공합니다.
- **세션 로그 누적 및 종료 시 자동 보관 (`last_run.log` → `log/`)**: 앱 실행 중 수행한 모든 작업(현재 탭·기능명 포함)을 실행 폴더의 `last_run.log`에 누적 기록하고, 앱을 종료할 때 `log/BootloaderMod_YYYYMMDD-HHMMSS.log`로 자동 보관한 뒤 `last_run.log`를 초기화합니다.
- **EDL / Fastboot 자동 재부팅 안내 및 안전장치**: EDL 작업 완료 후 또는 EDL 타임아웃 발생 시 원클릭 Android 재부팅 팝업을 제공하며, Lock 2단계 완료 직후에는 3단계(`rawdump` 원복) 누락을 방지하는 ADB/EDL 연결 대기 안내 창을 표시합니다.
- **오픈소스 필수 바이너리 기본 포함 (`tools/`)**: Google Android Platform-Tools(`adb`, `fastboot`)와 `qualcomm/qdl` v2.9.1(Linux / Windows 공용)이 프로젝트의 `tools/` 폴더에 포함되어 있으며, **빌드 시 단일 실행 파일 내부로 자동 패키징**됩니다.
- **Unlock / Lock 분리 실행**
  - **Unlock**: 연결 기기 모델(`TB371FC`) 확인 → **LUN 0~5 GPT + 28개 기기 고유 파티션 + `abl_a/abl_b` + `sn.img` 사본 백업** → `sn.img` 기반 Fastboot 언락
  - **Lock 준비**: 백업 세션 선택 → 순정 상태 점검(`veritymode=enforcing`) 및 필요 시 **순정 ZUI QFIL 펌웨어 복구 (EDL 9008 · `persist` 자동 보존, `enable_efuse` 제외)**
  - **Lock 실행**: 실기기 `abl` 검증 → 임시 `proinfo` LUN 0 GPT 적용 → `fastboot flashing lock` → **원본 LUN 0 GPT(`rawdump`) 100% 원복** → 최종 `unlocked: no` / `verifiedbootstate: green` 검증
- **실행 확인 환경**: **Windows 11**, **Ubuntu 24.04 LTS** 실기기(`TB371FC`) 환경에서 Unlock / Lock 전체 동작 확인 완료
- **UI 디자인 참고**: 라이트 모드 대시보드 레이아웃 및 카드 디자인은 [AI Voice Dictation SaaS Dashboard UI (Dribbble)](https://dribbble.com/shots/27951168-AI-Voice-Dictation-SaaS-Dashboard-UI)에서 영감을 받아 참고했습니다.

> **주의 (필독)**
> - 이 앱은 **TB371FC (2023 / SM8250)** 전용입니다. 다른 모델에 절대 사용하지 마세요.
> - **Lock 전에는 반드시 100% 순정 ZUI 펌웨어 상태(`ro.boot.veritymode=enforcing`)** 여야 합니다. 루팅·커스텀 리커버리·커스텀 롬·변조 `vbmeta` 상태에서 부트로더를 잠그면 부팅 불가(`corrupt`) 상태가 됩니다.
> - Unlock과 Lock 모두 **내부 저장소가 공장 초기화**됩니다.

---

## 1. 포함된 오픈소스 바이너리 및 라이선스

최상단 `tools/` 폴더에는 아래 오픈소스 도구의 공식 릴리스 바이너리가 포함되어 있으며, `bootloader_mod.spec` 빌드 시 OS에 맞는 도구가 단일 실행 파일 내부에 자동으로 포함됩니다. (최신 버전으로 다시 받으려면 `bash scripts/fetch_tools.sh` 실행)

| 도구 | 경로 | 버전 / 출처 | 라이선스 |
|---|---|---|---|
| **Android SDK Platform-Tools** (`adb`, `fastboot`) | `tools/linux/platform-tools/`<br>`tools/windows/platform-tools/` | Google 공식 최신 릴리스 (`dl.google.com`) | **Apache License 2.0** (`NOTICE.txt` 포함) |
| **Qualcomm QDL** (`qdl`, `qdl.exe` + 런타임 라이브러리) | `tools/linux/qdl/`<br>`tools/windows/qdl/` | [`qualcomm/qdl`](https://github.com/qualcomm/qdl) `v2.9.1` | **BSD-3-Clause License** (`LICENSE` 포함) |

### 사용자가 직접 배치해야 하는 파일 (독점 / 기기 고유 파일)

```text
<앱 실행 폴더>/
├── BootloaderMod                  # (또는 BootloaderMod.exe / run_app.py)
├── sn.img                         # [★ Unlock 전용 필수] 본인 기기 시리얼로 레노버에서 발급받은 언락 토큰
├── firmware/
│   └── prog_firehose_ddr.elf      # [공통 필수] TB371FC용 SM8250 Firehose 로더 (Qualcomm/Lenovo 서명)
├── tools/windows/qfil/            # [선택, Windows에서 순정 Qualcomm 9008 드라이버 사용 시]
│   ├── QSaharaServer.exe
│   └── fh_loader.exe
├── backups/                       # [자동 생성] 기기별 파티션·GPT·sn.img 백업 세션
├── log/                           # [자동 생성] 앱 종료 시 보관되는 세션별 CLI 로그
├── last_run.log                   # [자동 기록] 현재 실행 세션의 CLI 누적 로그 (종료 시 log/로 보관 후 초기화)
└── config.json                    # [자동 생성] 사용자 설정
```

---

## 2. OS별 USB 드라이버 / 권한 사전 준비

### Windows
- **ADB / Fastboot 드라이버**: Lenovo 공식 USB 드라이버 또는 [Google USB Driver](https://developer.android.com/studio/run/win-usb) 설치 (Windows Update 선택적 업데이트로도 설치 가능)
  - *참고*: Fastboot(Bootloader) 화면에서 장치 관리자에 `Android` 느낌표가 남으면 `드라이버 업데이트 → 목록에서 직접 선택 → Android Bootloader Interface`를 연결하거나 Zadig로 WinUSB를 지정해 주세요.
- **EDL 9008 드라이버** (둘 중 하나만 설치하면 내장 `qdl.exe`가 자동 인식):
  1. **Qualcomm HS-USB QDLoader 9008 (QUD)** 드라이버 *(권장 — Lenovo RSA / Software Fix 설치 시 자동 포함)*
  2. **WinUSB (Zadig)**: [Zadig](https://zadig.akeo.ie/)에서 `QHSUSB_BULK (05c6:9008)` 장치에 **WinUSB** 드라이버 연결

### Linux
- 별도 드라이버 설치는 필요 없으며, 일반 사용자 권한으로 USB(`05c6:9008`, `17ef`, `18d1`)에 접근할 수 있도록 udev 규칙만 한 번 설정해 주세요:
  ```bash
  bash scripts/install_linux_udev.sh
  ```
  *(적용 후 태블릿 USB 케이블을 한 번 분리했다가 다시 연결)*

---

## 3. 실행 방법

### 단일 실행 파일 (Linux / Windows)
```bash
# Linux
./dist/BootloaderMod

# 시뮬레이션(Dry-Run) 모드로 먼저 화면 확인하기
./dist/BootloaderMod --dry-run
```
- Windows에서는 `dist\BootloaderMod.exe`를 더블 클릭해 실행합니다.

### 소스에서 바로 실행
```bash
python3 run_app.py
```

### CLI 단독 명령어도 지원
```bash
python3 run_app.py check-files
python3 run_app.py detect
python3 run_app.py sessions
python3 run_app.py unlock-backup
python3 run_app.py unlock-execute --session backups/<session>
python3 run_app.py check-stock
python3 run_app.py restore-stock <순정_ZUI_QFIL_폴더>
python3 run_app.py lock-prepare --session backups/<session>
python3 run_app.py lock-execute
python3 run_app.py lock-restore --session backups/<session>
python3 run_app.py verify
```

---

## 4. 단일 실행 바이너리 빌드 방법

### Linux (`build_linux.sh`)
```bash
chmod +x build_linux.sh
./build_linux.sh
```
- **Ubuntu / Debian 계열**: 필수 패키지(`python3-venv`, Qt6 X11 라이브러리 `libxcb-cursor0` 등, `curl`, `unzip`) 중 누락된 항목을 자동 설치한 뒤 빌드를 진행합니다.
- **그 외 배포판(Fedora, Arch, openSUSE 등)**: 누락된 패키지 목록과 설치 안내를 출력합니다.
- 최상단 `tools/linux/`의 오픈소스 바이너리(`adb`, `fastboot`, `qdl`)가 자동으로 `dist/BootloaderMod` 단일 바이너리 내부에 포함됩니다.

### Windows (`build_windows.bat` / GitHub Actions)
- **Windows PC에서 직접 빌드**: `build_windows.bat` 실행 → `dist\BootloaderMod.exe` 생성
- **GitHub Actions 자동 빌드**: [`.github/workflows/build-windows.yml`](.github/workflows/build-windows.yml)

---

## 5. 사용 절차 요약

### 수동 모드 진입 방법 (TB371FC)
- **EDL 9008**: USB 분리 후 전원 완전 종료 → **볼륨 상(`+`) 버튼을 누른 채 USB 연결 후 PC 연결음(3~5초)이 날 때까지 유지**
- **Fastboot (Bootloader)**: 전원 완전 종료 → **볼륨 하(`-`) 유지 + USB 연결**
- **강제 재부팅 / EDL 탈출**: **전원 + 볼륨 하(`-`) 8~10초** 길게 누름

### A. Unlock (백업 → 언락)
1. **1단계**: ADB 연결(또는 수동 EDL) → **`1. 기기 확인 & 전체 백업 (ADB → EDL)`** (`backups/<시리얼>_<날짜>/`에 LUN 0~5 GPT, 28개 고유 파티션, `abl_a`/`abl_b`, `sn.img` 사본 저장 — `_a`/`_b` 어느 슬롯에서 백업해도 양쪽 슬롯 복구에 모두 사용 가능) → 완료 팝업에서 **`지금 Android로 재부팅`** 클릭
2. **2단계**: 개발자 옵션 `OEM 잠금 해제` 활성화 → **`1. ADB → Fastboot(Bootloader)`** → 체크박스 확인 후 **`2. 부트로더 Unlock 실행`** → 태블릿 화면 승인 (재부팅 후 리커버리에서 `Factory data reset` 선택)

### B. Lock 준비 → Lock 실행 (순정 복구/점검 → 잠금 → 원본 GPT 원복)
0. **Lock 준비 탭**:
   - 사용할 백업 세션(LUN 0 GPT 포함)을 선택합니다.
   - **`1. 순정 상태 점검`** 으로 `ro.boot.veritymode=enforcing` 통과 여부를 확인합니다.
   - 루팅 또는 커스텀 롬 상태라면 순정 ZUI QFIL 펌웨어 폴더를 지정해 **`2. 순정 ZUI 복구 (ADB → EDL)`** 를 실행(`persist` 자동 보존, `enable_efuse` 제외)한 뒤, 순정 ZUI로 1회 정상 부팅해 다시 `1. 순정 상태 점검`을 통과합니다.
   - **`3. Lock 실행으로 →`** 클릭
1. **Lock 실행 1단계**: **`1단계: ABL 검증 + 임시 GPT 적용 (ADB → EDL)`** (ADB에서 자동으로 EDL 9008 진입 후 실기기 `abl` 검증 → LUN 0 `rawdump`만 임시로 `proinfo` 매핑) → 완료 팝업에서 **`지금 Android로 재부팅`** 클릭
2. **Lock 실행 2단계**: **`1. ADB → Fastboot(Bootloader)`** → 체크박스 확인 후 **`2. fastboot flashing lock 실행`** → 태블릿 화면 `LOCK THE BOOTLOADER` 승인 → 뜨는 안내 창은 순정 부팅 후 ADB 연결(또는 수동 EDL 9008 진입) 시 자동으로 닫힙니다.
3. **Lock 실행 3단계**: **`3단계: 원본 LUN 0 GPT 복원 (ADB → EDL)`** (ADB에서 자동으로 EDL 9008 진입 후 백업 세션의 원본 LUN 0 GPT `rawdump` 100% 원복) → 완료 팝업에서 **`지금 Android로 재부팅`** 클릭
4. **Lock 실행 4단계**: 순정 ZUI 부팅 후 **`2. 최종 잠금 상태 확인`** (`flash.locked=1`, `verifiedbootstate=green`, `veritymode=enforcing`)

> **팁**: EDL 9008 모드를 오래 유지해 통신 타임아웃이 발생하면 자동으로 복구 팝업이 뜹니다. Android로 재부팅한 뒤 타임아웃이 발생한 단계부터 다시 진행하세요.

---

## 6. 라이선스

이 저장소의 [MIT License](LICENSE)는 **`BootloaderMod` 자체 소스 코드**에 적용됩니다. `tools/` 및 빌드된 단일 실행 파일에 포함된 서드파티 오픈소스 도구·라이브러리는 각자의 원래 라이선스를 따릅니다:

- **BootloaderMod 소스 코드**: [MIT License](LICENSE)
- **Android SDK Platform-Tools** (`adb`, `fastboot`): Apache License 2.0 (`tools/*/platform-tools/NOTICE.txt` 포함)
- **`qualcomm/qdl`**: BSD-3-Clause License (`tools/*/qdl/LICENSE` 포함)
- **`qdl` 동봉 런타임 라이브러리**:
  - `libusb-1.0`, `libiconv`: LGPL-2.1 (동적 링크)
  - `libxml2`, `libzip`, `libzstd`, `libbz2`, `zlib`, `liblzma`: MIT / BSD / zlib / Public Domain
- **`PySide6-Essentials` (Qt for Python)**: LGPLv3 (동적 링크, 소스 공개를 통해 재빌드 가능)
