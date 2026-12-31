#!/bin/zsh
# 一键构建「理卷 · Folio」macOS 桌面应用（方案 A：原生 Swift AppKit + WKWebView + Python Sidecar）
# 用法：
#   ./desktop/macos/build_app.sh                      # 默认 dev 模式（快速构建 dist/Folio.app，复用本机 .venv/.models）
#   ./desktop/macos/build_app.sh --mode standalone    # 独立模式（打包便携 Python 3.12 核心运行时进 .app，免系统 Python）
#   ./desktop/macos/build_app.sh --mode dev --dmg     # 同时打包 dist/Folio-macOS-arm64.dmg

set -euo pipefail

SCRIPT_DIR="${0:A:h}"
MVP_ROOT="${SCRIPT_DIR:h:h}"
MODE="dev"
MAKE_DMG=0
APP_NAME="Folio"
BUNDLE_ID="com.folio.legal.desktop"
APP_VERSION="0.9.0"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode)
      MODE="${2:-dev}"
      shift 2
      ;;
    --dmg)
      MAKE_DMG=1
      shift
      ;;
    --version)
      APP_VERSION="${2:-0.9.0}"
      shift 2
      ;;
    *)
      echo "未知参数: $1" >&2
      exit 1
      ;;
  esac
done

if [[ "$MODE" != "dev" && "$MODE" != "standalone" ]]; then
  echo "仅支持 --mode dev 或 --mode standalone" >&2
  exit 1
fi

DIST_DIR="$MVP_ROOT/dist"
APP_DIR="$DIST_DIR/${APP_NAME}.app"
CONTENTS="$APP_DIR/Contents"
MACOS_DIR="$CONTENTS/MacOS"
RES_DIR="$CONTENTS/Resources"
ARCH="$(uname -m)"

echo "==> [1/6] 准备目录：$APP_DIR（模式：$MODE，架构：$ARCH）"
rm -rf "$APP_DIR"
mkdir -p "$MACOS_DIR" "$RES_DIR"

echo "==> [2/6] 编译原生 Swift 桌面壳与 Apple Vision 二进制"
swiftc -O \
  -target "${ARCH}-apple-macos14.0" \
  -framework Cocoa \
  -framework WebKit \
  -framework UniformTypeIdentifiers \
  "$SCRIPT_DIR/Sources/Config.swift" \
  "$SCRIPT_DIR/Sources/BackendProcess.swift" \
  "$SCRIPT_DIR/Sources/WebViewController.swift" \
  "$SCRIPT_DIR/Sources/AppDelegate.swift" \
  "$SCRIPT_DIR/Sources/main.swift" \
  -o "$MACOS_DIR/$APP_NAME"

swiftc -O "$MVP_ROOT/vision.swift" -o "$MACOS_DIR/vision"
chmod +x "$MACOS_DIR/$APP_NAME" "$MACOS_DIR/vision"

echo "==> [3/6] 生成高分 AppIcon.icns"
"$MVP_ROOT/.venv/bin/python" "$SCRIPT_DIR/make_icon.py" "$RES_DIR/AppIcon.icns"

echo "==> [4/6] 复制只读应用资源（严格排除 data/、.models/、.venv* 与缓存）"
cp "$MVP_ROOT/app.py" "$RES_DIR/app.py"
rsync -a --exclude '__pycache__' --exclude '*.pyc' --exclude '.DS_Store' "$MVP_ROOT/folio" "$RES_DIR/"
rsync -a --exclude '.DS_Store' "$MVP_ROOT/static" "$RES_DIR/"
rsync -a --exclude '.DS_Store' "$MVP_ROOT/packs" "$RES_DIR/"
rsync -a --exclude '.DS_Store' "$MVP_ROOT/samples" "$RES_DIR/"

DEV_PLIST_ENTRY=""
if [[ "$MODE" == "dev" ]]; then
  DEV_PLIST_ENTRY="    <key>FolioDevWorkspaceRoot</key>
    <string>${MVP_ROOT}</string>"
else
  echo "==> [4.5/6] 打包独立便携 Python 3.12 核心运行时（runtime/）"
  if ! command -v uv >/dev/null 2>&1; then
    echo "standalone 模式需要本机已安装 uv（用于生成独立便携 Python 3.12）" >&2
    exit 1
  fi
  uv venv --python 3.12 --python-preference only-managed --relocatable "$RES_DIR/runtime"
  # 将托管的独立 Python 实体随 runtime 一并拷贝，避免依赖宿主目录符号链接
  REAL_PY="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$RES_DIR/runtime/bin/python")"
  PY_HOME="${REAL_PY:h:h}"
  cp -R "$PY_HOME" "$RES_DIR/runtime/python-home"
  rm -f "$RES_DIR/runtime/bin/python" "$RES_DIR/runtime/bin/python3" "$RES_DIR/runtime/bin/python3.12"
  ln -s "../python-home/bin/python3.12" "$RES_DIR/runtime/bin/python3.12"
  ln -s "python3.12" "$RES_DIR/runtime/bin/python3"
  ln -s "python3" "$RES_DIR/runtime/bin/python"
  uv pip install --python "$RES_DIR/runtime/bin/python" -r "$MVP_ROOT/requirements.txt"
  find "$RES_DIR/runtime" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true
fi

echo "==> [5/6] 生成 Info.plist 并进行代码签名"
cat > "$CONTENTS/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>
    <string>理卷 · Folio</string>
    <key>CFBundleDisplayName</key>
    <string>理卷 · Folio</string>
    <key>CFBundleExecutable</key>
    <string>${APP_NAME}</string>
    <key>CFBundleIdentifier</key>
    <string>${BUNDLE_ID}</string>
    <key>CFBundleVersion</key>
    <string>${APP_VERSION}</string>
    <key>CFBundleShortVersionString</key>
    <string>${APP_VERSION}</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>LSMinimumSystemVersion</key>
    <string>14.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSAppTransportSecurity</key>
    <dict>
        <key>NSAllowsLocalNetworking</key>
        <true/>
    </dict>
${DEV_PLIST_ENTRY}
</dict>
</plist>
PLIST

codesign --force --deep --sign - "$APP_DIR"

if [[ "$MAKE_DMG" -eq 1 ]]; then
  echo "==> [6/6] 打包压缩 DMG"
  DMG_PATH="$DIST_DIR/${APP_NAME}-macOS-${ARCH}-${MODE}.dmg"
  STAGE_DIR="$(mktemp -d)"
  cp -R "$APP_DIR" "$STAGE_DIR/"
  ln -s /Applications "$STAGE_DIR/Applications"
  rm -f "$DMG_PATH"
  hdiutil create -volname "理卷 · Folio" -srcfolder "$STAGE_DIR" -ov -format UDZO "$DMG_PATH" >/dev/null
  rm -rf "$STAGE_DIR"
  echo "DMG 已生成：$DMG_PATH ($(du -sh "$DMG_PATH" | awk '{print $1}'))"
else
  echo "==> [6/6] 跳过 DMG（如需生成请追加 --dmg）"
fi

echo "构建完成：$APP_DIR ($(du -sh "$APP_DIR" | awk '{print $1}'))"
