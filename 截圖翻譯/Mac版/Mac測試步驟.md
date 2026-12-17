# 截圖翻譯 Mac 版：測試步驟

整個 `Mac版` 資料夾複製到 Mac 上（USB、雲端硬碟都行），例如放在「桌面」。
下面的指令都在「終端機」裡輸入（⌘空白鍵 → 搜尋「終端機」）。

> 小技巧：遇到要輸入路徑的地方，可以先打 `bash `（後面有一個空白），再把檔案從 Finder 拖進終端機視窗，路徑就會自動填好。

---

## 步驟 1：確認 Python（約 1 分鐘）

```bash
python3 -c "import sys, tkinter; print(sys.version); print('Tk', tkinter.TkVersion)"
```

| 結果 | 怎麼做 |
|---|---|
| 印出 `3.1x…` 而且 `Tk 8.6` | ✅ 直接到步驟 2 |
| `Tk 8.5`、找不到 tkinter、或叫你安裝開發者工具 | 到 https://www.python.org/downloads/macos/ 下載 **Python 3.12 macOS 64-bit universal2 installer**，安裝後**關掉終端機重開**，再測一次 |

（Mac 內建或 Homebrew 的 Python 常缺少可用的 Tk，請用 python.org 的官方版。）

## 步驟 2：自我檢測（第一次會自動安裝套件，約 1～2 分鐘）

```bash
bash ~/Desktop/Mac版/run_mac.sh --selftest
```

正常的結果應該像這樣：

```
✅ Tk 8.6.x
✅ Vision 可辨識語言：en-US, ja-JP, ko-KR, zh-Hans, zh-Hant, …
✅ 文字辨識：'Hello world, this is a test.'
✅ 翻譯：你好世界，這是一個測試。
✅ 介面建立與版面繪製
❌ 螢幕錄製權限        ← 第一次是 ❌ 很正常，步驟 3 會開
❌ 輔助使用權限        ← 同上
```

**請把這段輸出截圖帶回來**，有 ❌（權限那兩項除外）我就能直接修。

## 步驟 3：開權限

到「系統設定 → 隱私權與安全性」，在下面兩項裡把「**終端機**」打開：

1. **螢幕錄製**（有些版本叫「螢幕與系統錄音」）：截圖需要
2. **輔助使用**：視窗在背景時，按 ⌘⇧1 才叫得出來

開好後**關掉終端機（⌘Q）再重開**，權限才會生效。

## 步驟 4：啟動並測試

```bash
bash ~/Desktop/Mac版/run_mac.sh
```

測試清單：

- [ ] 視窗正常顯示：漸層背景、三張動作卡片、左右兩張圓角卡片、底部狀態列，文字清楚不模糊
- [ ] 點「截圖辨識」→ 游標變成十字 → 框一段英文 → 左邊出現原文，右邊出現中文
- [ ] 切到別的 App，按 **⌘⇧1** → 可以框選（需要「輔助使用」權限）
- [ ] 框一段中文，把右上「翻成」切成英文
- [ ] 「開啟圖片」選一張 PNG／JPG（也試試 iPhone 的 HEIC）
- [ ] 按 ⌘⌃⇧4 把截圖存到剪貼簿 → 回到程式按 ⌘V 或「貼上圖片」
- [ ] 直接在左邊打字，停一下會自動翻譯
- [ ] 複製按鈕、⇄ 對調、語言分頁的 ▾ 選單、底部「辨識語言」選單
- [ ] 關掉再開，語言和開關設定有沒有被記住

## 步驟 5（選擇性）：打包成 .app 分享給別人

```bash
bash ~/Desktop/Mac版/build_mac.sh
```

完成後會產生：
- `Mac版/dist/ScreenTranslate.app`：拖到「應用程式」資料夾就能用
- `Mac版/dist/ScreenTranslate-mac.zip`：傳給別人用這個

打包版自我檢測：

```bash
~/Desktop/Mac版/dist/ScreenTranslate.app/Contents/MacOS/ScreenTranslate --selftest
```

**給別人時要提醒：**
- 程式沒有 Apple 簽章，第一次開啟會被擋。到「系統設定 → 隱私權與安全性」，在最下方按「**強制打開**」（舊版 macOS 可以用「右鍵 → 打開」）。
- 一樣要開「螢幕錄製」和「輔助使用」權限，對象改成 **ScreenTranslate**。
- 在 M 系列（Apple 晶片）的 Mac 打包，只能給 M 系列的 Mac 用；Intel Mac 要在 Intel Mac 上另外打包。
- 每次重新打包，權限都可能要重新允許（系統會把它當成新的程式）。

---

## 常見問題

| 狀況 | 原因／解法 |
|---|---|
| 框選後截到的只有桌布，看不到視窗內容 | 沒開「螢幕錄製」權限，或開了沒重開終端機 |
| ⌘⇧1 在別的 App 裡沒反應 | 沒開「輔助使用」；或快捷鍵被其他軟體占用（在程式視窗內按看看有沒有反應） |
| 翻譯失敗：CERTIFICATE_VERIFY_FAILED | 執行一次「應用程式 → Python 3.12 → Install Certificates.command」 |
| 套件安裝失敗 | 公司網路可能擋 pypi.org，換手機熱點再跑一次 |
| 想重裝套件 | 刪掉 `Mac版/.venv` 資料夾，再執行 run_mac.sh |
| 辨識不到日文／韓文 | 日韓文辨識需要 macOS 13 以上；在底部「辨識語言」選對語言 |

## 和 Windows 版的差異

| 項目 | Windows | Mac |
|---|---|---|
| 快捷鍵 | Ctrl+Alt+Q | ⌘⇧1 |
| 文字辨識 | Windows OCR（看語言套件） | macOS Vision（內建中英日韓） |
| 框選 | 程式自己畫的框選層 | 系統內建框選（同 ⌘⇧4） |
| 貼上 | Ctrl+V | ⌘V |
| 設定存放 | `%APPDATA%\截圖翻譯` | `~/Library/Application Support/截圖翻譯` |
