#!/usr/bin/env bash
set -euo pipefail
umask 022

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
TOOLS_DIR="$ROOT_DIR/tools"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

QDL_VERSION="v2.9.1"
QDL_BASE="https://github.com/qualcomm/qdl/releases/download/${QDL_VERSION}"
PT_BASE="https://dl.google.com/android/repository"

echo "=== Downloading Open-Source Tools into $TOOLS_DIR ==="

mkdir -p \
  "$TOOLS_DIR/linux/platform-tools" \
  "$TOOLS_DIR/linux/qdl" \
  "$TOOLS_DIR/windows/platform-tools" \
  "$TOOLS_DIR/windows/qdl"

echo "[1/4] Google Android Platform-Tools (Linux)..."
curl -fSL "$PT_BASE/platform-tools-latest-linux.zip" -o "$TMP_DIR/pt-linux.zip"
unzip -q -o "$TMP_DIR/pt-linux.zip" -d "$TMP_DIR/pt-linux"
cp -f "$TMP_DIR/pt-linux/platform-tools/adb" "$TOOLS_DIR/linux/platform-tools/"
cp -f "$TMP_DIR/pt-linux/platform-tools/fastboot" "$TOOLS_DIR/linux/platform-tools/"
[ -f "$TMP_DIR/pt-linux/platform-tools/NOTICE.txt" ] && cp -f "$TMP_DIR/pt-linux/platform-tools/NOTICE.txt" "$TOOLS_DIR/linux/platform-tools/"
chmod +x "$TOOLS_DIR/linux/platform-tools/adb" "$TOOLS_DIR/linux/platform-tools/fastboot"

echo "[2/4] Google Android Platform-Tools (Windows)..."
curl -fSL "$PT_BASE/platform-tools-latest-windows.zip" -o "$TMP_DIR/pt-win.zip"
unzip -q -o "$TMP_DIR/pt-win.zip" -d "$TMP_DIR/pt-win"
cp -f "$TMP_DIR/pt-win/platform-tools/adb.exe" "$TOOLS_DIR/windows/platform-tools/"
cp -f "$TMP_DIR/pt-win/platform-tools/fastboot.exe" "$TOOLS_DIR/windows/platform-tools/"
cp -f "$TMP_DIR/pt-win/platform-tools/AdbWinApi.dll" "$TOOLS_DIR/windows/platform-tools/"
cp -f "$TMP_DIR/pt-win/platform-tools/AdbWinUsbApi.dll" "$TOOLS_DIR/windows/platform-tools/"
[ -f "$TMP_DIR/pt-win/platform-tools/NOTICE.txt" ] && cp -f "$TMP_DIR/pt-win/platform-tools/NOTICE.txt" "$TOOLS_DIR/windows/platform-tools/"

echo "[3/4] qualcomm/qdl ${QDL_VERSION} (Linux x64)..."
curl -fSL "$QDL_BASE/qdl-binary-ubuntu-24-x64-${QDL_VERSION}.zip" -o "$TMP_DIR/qdl-linux.zip"
unzip -q -o "$TMP_DIR/qdl-linux.zip" -d "$TMP_DIR/qdl-linux"
find "$TMP_DIR/qdl-linux" -maxdepth 3 -type f -exec cp -f {} "$TOOLS_DIR/linux/qdl/" \;
[ -f "$TOOLS_DIR/linux/qdl/qdl" ] && chmod +x "$TOOLS_DIR/linux/qdl/qdl"
curl -fSL "https://raw.githubusercontent.com/qualcomm/qdl/refs/tags/${QDL_VERSION}/LICENSE" -o "$TOOLS_DIR/linux/qdl/LICENSE" || true

echo "[4/4] qualcomm/qdl ${QDL_VERSION} (Windows x64)..."
curl -fSL "$QDL_BASE/qdl-binary-windows-x64-${QDL_VERSION}.zip" -o "$TMP_DIR/qdl-win.zip"
unzip -q -o "$TMP_DIR/qdl-win.zip" -d "$TMP_DIR/qdl-win"
find "$TMP_DIR/qdl-win" -maxdepth 3 -type f -exec cp -f {} "$TOOLS_DIR/windows/qdl/" \;
curl -fSL "https://raw.githubusercontent.com/qualcomm/qdl/refs/tags/${QDL_VERSION}/LICENSE" -o "$TOOLS_DIR/windows/qdl/LICENSE" || true

echo
echo "=== Done! Contents of $TOOLS_DIR ==="
find "$TOOLS_DIR" -maxdepth 3 -type f | sort
