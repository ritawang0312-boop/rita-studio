# -*- coding: utf-8 -*-
"""截圖翻譯版本檢查：確認各處版本號一致、桌面捷徑指向本資料夾、git 已 commit 並推送。

用法：python 版本檢查.py        （全部通過回傳 0，有問題回傳 1）
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def ver(path, pattern):
    m = re.search(pattern, read(path), re.M)
    return m.group(1) if m else None


def git(*args):
    r = subprocess.run(["git", "-C", REPO, *args], capture_output=True, text=True, encoding="utf-8")
    return r.stdout.strip()


problems = []
versions = {
    "Windows 桌面版 截圖翻譯.pyw": ver(os.path.join(HERE, "截圖翻譯.pyw"), r'APP_VERSION\s*=\s*"([^"]+)"'),
    "Mac 版 screen_translate_mac.py": ver(os.path.join(HERE, "Mac版", "screen_translate_mac.py"), r'APP_VERSION\s*=\s*"([^"]+)"'),
    "線上版 index.html": ver(os.path.join(REPO, "screenshot-translate", "index.html"), r'id="ver">([^<]+)<'),
    "CHANGELOG.md 最新一筆": ver(os.path.join(HERE, "CHANGELOG.md"), r"^## (\d+\.\d+\.\d+)"),
}
print("【版本號】")
for k, v in versions.items():
    print(f"  {v or '（找不到）':<10} {k}")
if len(set(versions.values())) != 1 or None in versions.values():
    problems.append("版本號不一致（請把四處改成同一個版本）")

print("【桌面捷徑】")
lnk = os.path.join(os.path.expanduser("~"), "Desktop", "截圖翻譯.lnk")
if os.path.exists(lnk):
    data = open(lnk, "rb").read()
    target = os.path.join(HERE, "截圖翻譯.pyw")
    if target.encode("utf-16-le") in data or target.encode("mbcs", "ignore") in data:
        print("  ✅ 指向本資料夾的 截圖翻譯.pyw（與 git 同一份）")
    else:
        print("  ❌ 捷徑沒有指向本資料夾的 截圖翻譯.pyw")
        problems.append("桌面捷徑指向別的檔案")
else:
    print("  （桌面沒有 截圖翻譯.lnk，略過）")

print("【git】")
rel = "截圖翻譯"
dirty = git("status", "--short", "--", rel, "screenshot-translate")
if dirty:
    print("  ❌ 有尚未 commit 的修改：\n    " + dirty.replace("\n", "\n    "))
    problems.append("有尚未 commit 的修改")
else:
    print("  ✅ 沒有未 commit 的修改")
git("fetch", "-q", "origin")
ahead = git("rev-list", "--count", "origin/main..HEAD")
behind = git("rev-list", "--count", "HEAD..origin/main")
if ahead != "0" or behind != "0":
    print(f"  ❌ 與 GitHub 不同步（本機領先 {ahead}、落後 {behind}）")
    problems.append("尚未與 GitHub 同步")
else:
    print("  ✅ 與 GitHub main 同步：" + git("log", "--format=%h %s", "-1"))

print()
if problems:
    print("❌ 有問題：" + "；".join(problems))
    sys.exit(1)
print("✅ 全部一致：桌面捷徑、git、GitHub 是同一個版本")
