# 截圖翻譯

框選螢幕上的文字，自動擷取內容並翻譯（Google 翻譯，需連網）。

**線上版（免安裝）**：https://ritawang0312-boop.github.io/rita-studio/screenshot-translate/ ，原始碼在上一層的 screenshot-translate/index.html。

| | Windows | Mac |
|---|---|---|
| 程式 | `截圖翻譯.pyw` | `Mac版/screen_translate_mac.py` |
| 快捷鍵 | Ctrl+Alt+Q | ⌘⇧1 |
| 文字辨識 | Windows 內建 OCR | macOS Vision |
| 啟動 | `python 截圖翻譯.pyw`，或用 `打包exe.bat` 打成單一 exe | 雙擊 `Mac版/啟動截圖翻譯.command` |

## Windows

```
pip install pillow winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Globalization
python 截圖翻譯.pyw
```

打包：執行 `打包exe.bat`，輸出到 `分享版\截圖翻譯.exe`（需 PyInstaller）。自我檢測：`截圖翻譯.exe --selftest`。

## Mac

需要 Python 3.12（python.org 官方版，內含 Tk 8.6）。詳見 `Mac版/給同事-Mac使用說明.txt` 與 `Mac版/Mac測試步驟.md`。
第一次執行需到「系統設定 → 隱私權與安全性」開啟「螢幕錄製」與「輔助使用」。

## 備註

- 翻譯呼叫 Google 翻譯公開端點，需帶瀏覽器 User-Agent；連線優先走 IPv4。
- 程式沒有數位簽章，第一次開啟會被作業系統提醒，請依說明選擇「仍要執行」。

## 版本管理

- 版本紀錄見 CHANGELOG.md；桌面捷徑直接執行本資料夾的程式，與 git 同一份。
- 改程式後：更新 CHANGELOG.md 與各處版本號 → 執行 python 版本檢查.py → 全部通過再 commit、push。
