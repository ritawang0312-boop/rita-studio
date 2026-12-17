#!/bin/bash
# 打包成可分享的 ScreenTranslate.app（輸出到 dist/）
#   bash build_mac.sh
# 注意：在 Apple 晶片（M 系列）上打包的 .app 只能在 Apple 晶片的 Mac 執行；Intel Mac 要在 Intel Mac 上另外打包。
cd "$(dirname "$0")" || exit 1

bash run_mac.sh --selftest >/dev/null 2>&1   # 借用 run_mac.sh 建好虛擬環境
if [ ! -x .venv/bin/python ]; then
  echo "❌ 虛擬環境沒有建立成功，請先執行：bash run_mac.sh --selftest，看看錯誤訊息"
  exit 1
fi
.venv/bin/python -m pip install --quiet pyinstaller || { echo "❌ PyInstaller 安裝失敗"; exit 1; }

rm -rf build dist
.venv/bin/python -m PyInstaller --noconfirm --clean --windowed --name ScreenTranslate \
  --icon icon.icns --osx-bundle-identifier tw.rita.screentranslate \
  --hidden-import objc --hidden-import Foundation --hidden-import AppKit \
  --hidden-import Quartz --hidden-import Vision --hidden-import ApplicationServices \
  screen_translate_mac.py || { echo "❌ 打包失敗"; exit 1; }

APP="dist/ScreenTranslate.app"
PL="$APP/Contents/Info.plist"
plist_set() {  # 有就改、沒有就新增
  /usr/libexec/PlistBuddy -c "Set :$1 $3" "$PL" 2>/dev/null || /usr/libexec/PlistBuddy -c "Add :$1 $2 $3" "$PL"
}
plist_set CFBundleDisplayName string "截圖翻譯"
plist_set NSHighResolutionCapable bool true      # Retina 清晰
codesign --force --deep --sign - "$APP"          # 改過 Info.plist 要重新做本機簽章

(cd dist && ditto -c -k --keepParent ScreenTranslate.app ScreenTranslate-mac.zip)
echo ""
echo "✅ 完成"
echo "   程式：$(pwd)/$APP"
echo "   分享用壓縮檔：$(pwd)/dist/ScreenTranslate-mac.zip"
echo ""
echo "自我檢測打包版：\"$APP/Contents/MacOS/ScreenTranslate\" --selftest"
