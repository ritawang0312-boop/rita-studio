# -*- coding: utf-8 -*-
"""圖示產生器版本檢查：版本號三處一致、桌面捷徑指向本資料夾、git 已 commit 並推送到 GitHub。

用法：python 版本檢查.py        （全部通過回傳 0，有問題回傳 1）
"""
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.abspath(__file__))
HTML = os.path.join(REPO, "index.html")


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
    "index.html APP_VERSION": ver(HTML, r'APP_VERSION\s*=\s*"([^"]+)"'),
    "index.html 頁尾 #ver": ver(HTML, r'id="ver">([^<]+)<'),
    "CHANGELOG.md 最新一筆": ver(os.path.join(REPO, "CHANGELOG.md"), r"^## (\d+\.\d+\.\d+)"),
}
print("【版本號】")
for k, v in versions.items():
    print(f"  {v or '（找不到）':<10} {k}")
if len(set(versions.values())) != 1 or None in versions.values():
    problems.append("版本號不一致（請把三處改成同一個版本）")

print("【桌面捷徑】")
lnk = os.path.join(os.path.expanduser("~"), "Desktop", "圖示產生器 Icon Studio.lnk")
if os.path.exists(lnk):
    data = open(lnk, "rb").read()
    if HTML.encode("utf-16-le") in data or HTML.encode("mbcs", "ignore") in data:
        print("  ✅ 指向本資料夾的 index.html（與 git 同一份）")
    else:
        print("  ❌ 捷徑沒有指向本資料夾的 index.html")
        problems.append("桌面捷徑指向別的檔案")
else:
    print("  （桌面沒有 圖示產生器 Icon Studio.lnk，略過）")

print("【git】")
dirty = git("status", "--short", "--", "index.html", "CHANGELOG.md", "版本檢查.py")
if dirty:
    print("  ❌ 有尚未 commit 的修改：" + chr(10) + "    " + dirty.replace(chr(10), chr(10) + "    "))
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
