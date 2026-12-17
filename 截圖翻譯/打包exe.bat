@echo off
chcp 65001 >nul
rem 重新打包成可分享的單一 exe，輸出到「分享版」資料夾
cd /d "%~dp0"
python -m pip install --quiet pyinstaller pillow winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Globalization
python -m PyInstaller --noconfirm --clean --onefile --windowed --name "截圖翻譯" ^
  --icon "%~dp0icon.ico" --add-data "%~dp0icon.ico;." --collect-all winrt ^
  --distpath "%~dp0分享版" --workpath "%TEMP%\截圖翻譯_build" --specpath "%TEMP%\截圖翻譯_build" ^
  "%~dp0截圖翻譯.pyw"
echo.
echo 完成：%~dp0分享版\截圖翻譯.exe
