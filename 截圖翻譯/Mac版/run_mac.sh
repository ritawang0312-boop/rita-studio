#!/bin/bash
# 截圖翻譯 Mac 版：第一次會建立虛擬環境並安裝套件，之後直接啟動
#   bash run_mac.sh              啟動程式
#   bash run_mac.sh --selftest   自我檢測（不開視窗）
cd "$(dirname "$0")" || exit 1
PY="${PYTHON:-python3}"

if ! command -v "$PY" >/dev/null 2>&1; then
  echo "❌ 找不到 python3。請到 https://www.python.org/downloads/macos/ 安裝 Python 3.12，再執行一次。"
  exit 1
fi
if ! "$PY" -c 'import sys, tkinter; sys.exit(0 if tkinter.TkVersion >= 8.6 else 1)' 2>/dev/null; then
  echo "❌ 目前的 Python 沒有 Tk 8.6（介面元件）：$("$PY" -c 'import sys; print(sys.executable)' 2>/dev/null)"
  echo "   請到 https://www.python.org/downloads/macos/ 安裝 Python 3.12（官方版內含 Tk 8.6），"
  echo "   裝好後關掉終端機重開，再執行一次。"
  exit 1
fi

if [ ! -x .venv/bin/python ]; then
  echo "▶ 第一次執行：建立虛擬環境並安裝套件（約 1～2 分鐘）…"
  "$PY" -m venv .venv || exit 1
  .venv/bin/python -m pip install --quiet --upgrade pip
  .venv/bin/python -m pip install --quiet pillow certifi pyobjc-core pyobjc-framework-Cocoa \
    pyobjc-framework-Quartz pyobjc-framework-Vision pyobjc-framework-ApplicationServices || {
      echo "❌ 套件安裝失敗（請確認網路，或公司網路是否擋 pypi.org）"; rm -rf .venv; exit 1; }
  echo "✅ 安裝完成"
fi

exec .venv/bin/python screen_translate_mac.py "$@"
