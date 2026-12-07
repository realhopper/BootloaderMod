#!/usr/bin/env bash
# BootloaderMod — Linux udev USB permission setup for Lenovo TB371FC (ADB / Fastboot / EDL 9008)
set -euo pipefail

RULE_FILE="/etc/udev/rules.d/51-bootloadermod-tb371fc.rules"

echo "============================================================"
echo "  BootloaderMod - Linux USB udev 권한 설정 (TB371FC)"
echo "============================================================"
echo "대상 규칙 파일: ${RULE_FILE}"
echo "  - Qualcomm EDL 9008 (05c6:9008)"
echo "  - Lenovo ADB / Fastboot (17ef:*)"
echo "  - Google Android ADB / Fastboot (18d1:*)"
echo ""

sudo tee "${RULE_FILE}" > /dev/null <<'EOF'
# BootloaderMod — Lenovo Xiaoxin Pad Pro 12.7 (TB371FC) USB permissions
# Qualcomm HS-USB QDLoader 9008 (EDL)
SUBSYSTEM=="usb", ATTR{idVendor}=="05c6", ATTR{idProduct}=="9008", MODE="0666", TAG+="uaccess"
# Lenovo ADB / Fastboot
SUBSYSTEM=="usb", ATTR{idVendor}=="17ef", MODE="0666", TAG+="uaccess"
# Google Android ADB / Fastboot
SUBSYSTEM=="usb", ATTR{idVendor}=="18d1", MODE="0666", TAG+="uaccess"
EOF

sudo chmod 644 "${RULE_FILE}"
sudo udevadm control --reload-rules
sudo udevadm trigger

echo ""
echo "[완료] udev 규칙이 적용되었습니다."
echo "태블릿 USB 케이블을 한 번 뺐다가 다시 연결해 주세요."
