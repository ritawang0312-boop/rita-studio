# -*- coding: utf-8 -*-
"""截圖翻譯：框選螢幕區域 → Windows 內建 OCR 擷取文字 → Google 翻譯。

快捷鍵 Ctrl+Alt+Q 隨時截圖（全域）。也可開啟圖片、Ctrl+V 貼上圖片或直接輸入文字。
介面背景（漸層、圓角卡片、陰影）以 Pillow 繪製後鋪在 Canvas 上，文字框等元件疊在卡片內。
"""
import asyncio
import ctypes
import ctypes.wintypes as wt
import json
import math
import os
import queue
import re
import sys
import threading
import urllib.parse
import urllib.request
import socket

# 連線優先走 IPv4：有些網路（例如家用 Wi-Fi）會派發 IPv6 位址但 IPv6 對外不通，
# Google 主機的 DNS 又先回 IPv6，逐一等逾時（每個 15 秒）會讓翻譯卡住或失敗；
# 把 IPv4 位址排到前面，第一個就能連上。（2026-10-18）
_getaddrinfo_orig = socket.getaddrinfo


def _getaddrinfo_ipv4_first(*args, **kwargs):
    res = _getaddrinfo_orig(*args, **kwargs)
    return sorted(res, key=lambda r: r[0] != socket.AF_INET)


socket.getaddrinfo = _getaddrinfo_ipv4_first
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageGrab, ImageTk

APP_TITLE = "截圖翻譯"
APP_VERSION = "1.4.4"  # 改程式必須同步改 CHANGELOG.md，並執行 版本檢查.py
FROZEN = getattr(sys, "frozen", False)  # 打包成 exe 時為 True
RES_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))  # 圖示等資源
# exe 版設定存 %APPDATA%\截圖翻譯（單檔 exe 每次解壓到暫存資料夾，不能存在程式旁）
DATA_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_TITLE) if FROZEN else RES_DIR
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")
HOTKEY_TEXT = "Ctrl+Alt+Q"
UI = "Microsoft JhengHei UI"

FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
ICON_FILE = next((p for p in (os.path.join(FONT_DIR, "SegoeIcons.ttf"), os.path.join(FONT_DIR, "segmdl2.ttf"))
                  if os.path.exists(p)), None)
ICON_FAMILY = "Segoe Fluent Icons" if ICON_FILE and ICON_FILE.endswith("SegoeIcons.ttf") else "Segoe MDL2 Assets"
G = {"camera": "\ue722", "image": "\ue91b", "paste": "\ue77f", "copy": "\ue8c8", "clear": "\ue711",
     "refresh": "\ue72c", "swap": "\ue8ab", "down": "\ue70d", "arrow": "\ue72a", "pin": "\ue718",
     "check": "\ue73e", "translate": "\uf2b7", "font": "\ue8d2"}

# 配色（柔和漸層 + 藍紫主色）
BG_TOP, BG_BOTTOM = (245, 247, 255), (251, 247, 255)
INK = (21, 26, 51)
SUB = (93, 97, 120)
HINT = (160, 163, 184)
ACCENT = (91, 79, 240)
LINE = (234, 232, 248)
CARD = (255, 255, 255)
CARD2 = (250, 249, 255)
GRAD = [(59, 108, 255), (124, 92, 255), (176, 82, 246)]


def hexc(rgb):
    return "#%02x%02x%02x" % tuple(rgb)


def shade(rgb, d):
    return tuple(max(0, min(255, c + d)) for c in rgb)


# 翻譯語言（顯示名稱 → Google 語言代碼）
SRC_LANGS = {"自動偵測": "auto", "英文": "en", "中文(繁體)": "zh-TW", "中文(簡體)": "zh-CN",
             "日文": "ja", "韓文": "ko", "法文": "fr", "德文": "de", "西班牙文": "es",
             "越南文": "vi", "泰文": "th"}
DST_LANGS = {k: v for k, v in SRC_LANGS.items() if v != "auto"}
CODE_TO_NAME = {v: k for k, v in SRC_LANGS.items()}
CODE_TO_NAME.update({"zh-CN": "中文(簡體)", "zh": "中文"})

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Safari/537.36"
CJK = r"\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uff00-\uffef"


# ---------------------------------------------------------------- OCR ----
def ocr_languages():
    """回傳本機已安裝的 OCR 語言 [(tag, 顯示名稱)]。"""
    from winrt.windows.media.ocr import OcrEngine
    return [(l.language_tag, l.display_name) for l in OcrEngine.available_recognizer_languages]


async def _ocr_async(img, lang_tag):
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat
    from winrt.windows.storage.streams import DataWriter

    engine = OcrEngine.try_create_from_language(Language(lang_tag)) if lang_tag else None
    if engine is None:
        engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("找不到可用的 Windows OCR 語言套件")

    writer = DataWriter()
    writer.write_bytes(img.tobytes("raw", "BGRA"))
    bmp = SoftwareBitmap.create_copy_from_buffer(
        writer.detach_buffer(), BitmapPixelFormat.BGRA8, img.width, img.height)
    result = await engine.recognize_async(bmp)
    lines = []
    for line in result.lines:
        rects = [w.bounding_rect for w in line.words]
        top = min(r.y for r in rects)
        bottom = max(r.y + r.height for r in rects)
        left = min(r.x for r in rects)
        lines.append((top, bottom, left, line.text))
    return lines


def pad_image(img):
    """四周補一圈背景色的邊：框選貼著文字邊緣時，邊緣的字（例如最後一行）才不會被漏辨識。"""
    from collections import Counter
    w, h = img.size
    pts = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2)]
    bg = Counter(img.getpixel(p) for p in pts).most_common(1)[0][0]
    pad = max(24, int(min(w, h) * 0.08))
    out = Image.new(img.mode, (w + pad * 2, h + pad * 2), bg)
    out.paste(img, (pad, pad))
    return out


_FW = {",": "，", ";": "；", ":": "：", "!": "！", "?": "？", ".": "。", ")": "）"}


def fullwidth(t):
    """中文旁的半形標點轉全形（辨識結果與中文譯文常出現半形）。"""
    t = re.sub(rf"([{CJK}])[°˚º]", r"\1。", t)
    t = re.sub(rf"([{CJK}])[ \t]+(?=[,;:!?.)])", r"\1", t)  # Windows 辨識常輸出「字 , 字」
    t = re.sub(rf"([{CJK}])([,;:!?.)])", lambda m: m.group(1) + _FW[m.group(2)], t)
    t = re.sub(rf"(?<=[，；：！？。）])[ \t]+(?=[{CJK}])", "", t)
    return re.sub(rf"\((?=[{CJK}])", "（", t)


TARGET_PITCH = 40  # 辨識引擎最準的行距（約字高 30px）；字太大反而會把字讀錯（例如「評」讀成「平」）


def estimate_scale(img):
    """估計文字大小，回傳讓行距約 TARGET_PITCH 的縮放比例；估不出來回傳 0。
    做法：縮成小圖，扣掉整條直線（表格線、邊框），再用列墨量的自相關找行距。"""
    try:
        import numpy as np
        f = min(1.0, 700 / img.width, 900 / img.height)
        sm = img.convert("L").resize((max(8, int(img.width * f)), max(8, int(img.height * f))), Image.BILINEAR)
        a = np.asarray(sm, dtype=np.float32)
        ink = np.abs(a - a.mean()) > 55
        use = ink.mean(axis=0) <= 0.6
        if not use.any():
            return 0
        row = ink[:, use].mean(axis=1)
        ch = len(row)
        d = row - row.mean()
        den = float((d * d).sum())
        max_lag = ch // 2
        if den > 0 and max_lag > 10:
            corr = np.array([float((d[:ch - l] * d[l:]).sum()) / den for l in range(max_lag + 1)])
            valley = 1
            while valley < max_lag - 1 and corr[valley + 1] < corr[valley]:
                valley += 1  # 自相關一開始必然很高（相鄰列很像）：先跳過第一個低谷
            best = float(corr[valley + 1:].max()) if valley + 1 <= max_lag else 0
            if best > 0.2:
                for l in range(valley + 1, max_lag):
                    if corr[l] >= best * 0.85 and corr[l] >= corr[l - 1] and corr[l] >= corr[l + 1]:
                        return min(3.0, max(0.15, TARGET_PITCH / (l / f)))
        # 只有一兩行：用墨帶高度
        bands, start, gap = [], -1, 0
        for y in range(ch):
            if row[y] > 0.015:
                if start < 0:
                    start = y
                gap = 0
            elif start >= 0:
                gap += 1
                if gap > 3:
                    bands.append(y - gap - start + 1)
                    start, gap = -1, 0
        if start >= 0:
            bands.append(ch - gap - start)
        bands = sorted(b for b in bands if b >= 4)
        if not bands:
            return 0
        return min(3.0, max(0.15, TARGET_PITCH * 0.78 / (bands[len(bands) // 2] / f)))
    except Exception:
        return 0


def prepare_image(img, estimate=False):
    """轉 RGBA，小圖放大以提高辨識率，超過 OCR 上限則縮小；estimate=True 時改依文字大小縮放。"""
    from winrt.windows.media.ocr import OcrEngine
    img = img.convert("RGBA")
    est = estimate_scale(img) if estimate else 0  # 依文字大小縮放（字太大要縮小、太小要放大）
    img = pad_image(img)
    limit = OcrEngine.max_image_dimension
    if est and abs(est - 1) > 0.1:
        img = img.resize((max(1, int(img.width * est)), max(1, int(img.height * est))), Image.LANCZOS)
    elif not est and max(img.size) < 800:
        scale = min(3.0, 800 / max(img.size))
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    if max(img.size) > limit:
        scale = limit / max(img.size)
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    return img


OCR_NOTE = ""  # 最近一次辨識的提醒（例如底部可能有文字沒讀到），由介面顯示在狀態列


def _chars(lines):
    return sum(len(re.sub(r"\s", "", l[3])) for l in lines)


def _resized(img, s, limit):
    w, h = max(1, int(img.width * s)), max(1, int(img.height * s))
    return img.resize((w, h), Image.LANCZOS) if max(w, h) <= limit else None


def _has_ink_below(img, y):
    """y 以下是否還有和背景不同的內容（用來判斷最後一行是否被漏掉）。"""
    from PIL import ImageChops
    g = img.convert("L")
    diff = ImageChops.difference(g, Image.new("L", g.size, g.getpixel((0, 0)))).point(lambda v: 255 if v > 60 else 0)
    return diff.crop((0, max(0, int(y)), g.width, g.height)).getbbox() is not None


def _tail_by_join(img, lines, mh, lang_tag):
    """Windows 內建辨識常漏掉「單獨成行的短尾行」（例如「間。」）。
    做法：把最後一行最右邊的幾個字剪下來，和被漏掉的尾行緊接拼成同一行再辨識，引擎就讀得出來；
    再把拼進去的前幾個字（已知內容）去掉。成功回傳一行 (top, bottom, left, text)，否則回傳 None。"""
    try:
        import numpy as np
        a = np.asarray(img.convert("L"), dtype=np.float32)
        bg_gray = float(np.median(a))  # 整張圖大部分是背景；不用四邊判斷（邊緣常有黑邊）
        ink = np.abs(a - bg_gray) > 55
        ink[:, ink.mean(axis=0) > 0.6] = False  # 去掉整條直線（表格線、邊框）
        last_top, last_bottom, _, last_text = lines[-1]
        y0 = int(last_bottom + mh * 0.1)
        if y0 >= a.shape[0] - 2:
            return None
        ys, xs = np.nonzero(ink[y0:])
        if ys.size < 20:
            return None
        ty0, ty1, tx0, tx1 = y0 + int(ys.min()), y0 + int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1
        row_cols = np.nonzero(ink[max(0, int(last_top)):int(last_bottom)].any(axis=0))[0]
        if row_cols.size == 0:
            return None
        right = int(row_cols.max()) + 1
        carrier = img.crop((max(0, right - int(mh * 3.2)), max(0, int(last_top)), min(img.width, right + 2), int(last_bottom)))
        tail = img.crop((max(0, tx0 - 4), max(0, ty0 - 4), min(img.width, tx1 + 4), min(img.height, ty1 + 4)))
        bg = tuple(int(v) for v in np.median(np.asarray(img.convert("RGBA")), axis=(0, 1)))
        pad = max(24, int(mh * 0.6))
        gap = max(2, int(mh * 0.05))
        h = max(carrier.height, tail.height)
        comp = Image.new("RGBA", (carrier.width + gap + tail.width + pad * 2, h + pad * 2), bg)
        comp.paste(carrier, (pad, pad + (h - carrier.height) // 2))
        comp.paste(tail, (pad + carrier.width + gap, pad + (h - tail.height) // 2))
        got = asyncio.run(_ocr_async(comp, lang_tag))
        if not got:
            return None
        res = "".join(l[3] for l in sorted(got, key=lambda l: l[2])).replace(" ", "")
        known = last_text.replace(" ", "")
        for k in range(min(len(known), 8), 0, -1):  # 去掉拼進去的前幾個字
            if res.startswith(known[-k:]):
                res = res[k:]
                break
        else:
            res = res[max(0, int(round(carrier.width / max(1, mh)))):]
        if not res.strip():
            return None
        return (last_bottom + mh * 0.2, last_bottom + mh * 1.2, float(tx0), res)
    except Exception:
        return None


# 常見的形近字混淆（內建辨識常把「間」讀成「問」）：只修明確的詞組，避免誤改真正的「問」
_CONFUSABLE = [("時問", "時間"), ("空問", "空間"), ("期問", "期間"), ("中問", "中間"), ("夾問", "夾間"), ("區問", "區間"),
               ("房問", "房間"), ("夜問", "夜間"), ("瞬問", "瞬間"), ("晚問", "晚間"), ("世問", "世間"),
               ("問隔", "間隔"), ("問接", "間接"), ("問斷", "間斷"), ("問諜", "間諜"), ("問距", "間距"), ("問歇", "間歇")]


def fix_confusables(t):
    for wrong, right in _CONFUSABLE:
        t = t.replace(wrong, right)
    return t


def _ocr_complete(img, lang_tag):
    """Windows 內建辨識會隨機漏掉行（尤其是只有一兩個字的最後一行）：
    ①同一張圖用幾種縮放各辨識一次，取字數最多的；②底部還有墨跡卻沒讀到，就單獨補辨識底部。
    回傳 (行清單, 是否仍疑似漏掉底部文字)。"""
    from winrt.windows.media.ocr import OcrEngine
    limit = OcrEngine.max_image_dimension
    best_img, best = img, asyncio.run(_ocr_async(img, lang_tag))
    if not best:
        return best, False
    mh = sorted(b - t for t, b, _, _ in best)[len(best) // 2] or 1
    for target in (20, 30, 45):
        s = target / mh
        if not 0.2 < s < 4 or abs(s - 1) < 0.15:
            continue
        cand_img = _resized(img, s, limit)
        if cand_img is None:
            continue
        cand = asyncio.run(_ocr_async(cand_img, lang_tag))
        if _chars(cand) > _chars(best):
            best_img, best = cand_img, cand
    best.sort(key=lambda l: (l[0], l[2]))
    mh = sorted(b - t for t, b, _, _ in best)[len(best) // 2] or 1
    last_top, last_bottom = best[-1][0], best[-1][1]
    if not _has_ink_below(best_img, last_bottom + mh * 0.3):
        return best, False
    joined = _tail_by_join(best_img, best, mh, lang_tag)
    if joined:
        best.append(joined)
        return best, False
    strip = best_img.crop((0, max(0, int(last_top - mh * 0.3)), best_img.width, best_img.height))
    tail = []
    for s in (1, 0.6, 1.6, 0.4):
        sim = _resized(pad_image(strip), s, limit)
        if sim is None:
            continue
        got = asyncio.run(_ocr_async(sim, lang_tag))
        got.sort(key=lambda l: (l[0], l[2]))
        if len(got) >= 2 and _chars(got[1:]) > _chars(tail):
            tail = got[1:]  # 第一行是帶進來當前後文的最後一行，不重複收
    top = last_bottom + mh * 0.2
    for _, _, left, text in tail:
        best.append((top, top + mh, left, text))
        top += mh * 1.2
    return best, not tail


def run_ocr(img, lang_tag):
    """回傳辨識文字；段落之間以空行分隔。"""
    global OCR_NOTE
    raw_img = img
    img = prepare_image(raw_img)
    lines, suspect = _ocr_complete(img, lang_tag)
    # 辨識結果以中文為主時，再用「依字大小縮放」的圖辨識一次：字太大時內建辨識會把字讀錯（例如「評」讀成「平」）
    cjk = sum(len(re.findall(rf"[{CJK}]", l[3])) for l in lines)
    if lines and cjk / max(1, _chars(lines)) >= 0.3:
        est_img = prepare_image(raw_img, estimate=True)
        if est_img.size != img.size:
            lines2, suspect2 = _ocr_complete(est_img, lang_tag)
            if _chars(lines2) >= _chars(lines) * 0.85:
                lines, suspect = lines2, suspect2
    OCR_NOTE = "底部可能還有文字沒讀到：請連同上一行再框一次，或直接在原文補字。" if suspect else ""
    if not lines:
        return ""
    lines.sort(key=lambda l: (l[0], l[2]))
    heights = sorted(b - t for t, b, _, _ in lines)
    median_h = heights[len(heights) // 2] or 1
    out, prev_bottom = [], None
    for top, bottom, _, text in lines:
        text = re.sub(rf"(?<=[{CJK}])\s+(?=[{CJK}])", "", text)  # 中日韓字之間不留空白
        text = re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", text))
        text = re.sub(r"\s+(?=[、。，；：！？）」』])|(?<=[、。，；：！？（「『])\s+", "", text)
        text = fullwidth(text)
        if prev_bottom is not None and top - prev_bottom > median_h * 0.8:
            out.append("")
        out.append(text)
        prev_bottom = bottom
    return fix_confusables("\n".join(out))


def merge_paragraphs(text):
    """把同一段落內被 OCR 切斷的行接回來，讓翻譯更通順。"""
    paras = []
    for block in re.split(r"\n\s*\n", text.strip()):
        merged = ""
        for line in (l.strip() for l in block.splitlines() if l.strip()):
            if not merged:
                merged = line
            elif merged.endswith("-") and re.match(r"[a-z]", line):
                merged = merged[:-1] + line
            elif re.search(rf"[{CJK}]$", merged) or re.match(rf"[{CJK}]", line):
                merged += line
            else:
                merged += " " + line
        paras.append(merged)
    return "\n\n".join(paras)


# ---------------------------------------------------------- 翻譯 ----
def translate(text, src, dst):
    """回傳 (譯文, 偵測到的來源語言代碼)；譯成中文時標點一律全形。"""
    out, detected = _translate_raw(text, src, dst)
    return (fullwidth(out) if dst.startswith("zh") else out), detected


def _translate_raw(text, src, dst):
    q =urllib.parse.urlencode({"client": "gtx", "sl": src, "tl": dst, "dt": "t", "q": text})
    req = urllib.request.Request("https://translate.googleapis.com/translate_a/single",
                                 data=q.encode(), headers={"User-Agent": UA})
    try:
        data = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
        return "".join(seg[0] for seg in data[0] if seg and seg[0]), data[2]
    except Exception:
        # 備援端點
        q = urllib.parse.urlencode({"client": "dict-chrome-ex", "sl": src, "tl": dst, "q": text})
        req = urllib.request.Request("https://clients5.google.com/translate_a/t?" + q, headers={"User-Agent": UA})
        data = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
        item = data[0]
        if isinstance(item, list):
            return item[0], (item[1] if len(item) > 1 else src)
        return item, src


# ------------------------------------------------------ 全域快捷鍵 ----
class HotkeyThread(threading.Thread):
    MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, WM_HOTKEY = 0x1, 0x2, 0x4000, 0x0312

    def __init__(self, events):
        super().__init__(daemon=True)
        self.events = events
        self.ok = threading.Event()
        self.failed = threading.Event()

    def run(self):
        user32 = ctypes.windll.user32
        if not user32.RegisterHotKey(None, 1, self.MOD_CONTROL | self.MOD_ALT | self.MOD_NOREPEAT, ord("Q")):
            self.failed.set()
            return
        self.ok.set()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == self.WM_HOTKEY:
                self.events.put(("capture",))


# -------------------------------------------------------- 框選視窗 ----
class RegionSelector:
    """全螢幕覆蓋層，拖曳框選後回傳裁切圖片。"""

    def __init__(self, root, on_done):
        self.on_done = on_done
        sm = ctypes.windll.user32.GetSystemMetrics
        self.vx, self.vy, vw, vh = sm(76), sm(77), sm(78), sm(79)
        self.shot = ImageGrab.grab(all_screens=True)
        dim = ImageEnhance.Brightness(self.shot).enhance(0.55)

        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.geometry(f"{vw}x{vh}+{self.vx}+{self.vy}")
        self.canvas = tk.Canvas(self.win, highlightthickness=0, cursor="cross", width=vw, height=vh)
        self.canvas.pack(fill="both", expand=True)
        self.bg = ImageTk.PhotoImage(dim)
        self.canvas.create_image(0, 0, image=self.bg, anchor="nw")
        # 提示膠囊
        hint = self.canvas.create_text(vw // 2, 48, text="拖曳框選要辨識的區域　·　Esc 或右鍵取消",
                                       fill="white", font=(UI, 13, "bold"))
        x0, y0, x1, y1 = self.canvas.bbox(hint)
        pill = self.canvas.create_rectangle(x0 - 22, y0 - 10, x1 + 22, y1 + 10, fill="#202124", outline="")
        self.canvas.tag_raise(hint, pill)
        self.rect = self.label = self.crop_item = self.crop_tk = None
        self.start = None
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.canvas.bind("<ButtonPress-3>", lambda e: self.finish(None))
        self.win.bind("<Escape>", lambda e: self.finish(None))
        self.win.focus_force()
        self.win.grab_set()

    def _box(self, e):
        x0, y0 = self.start
        return min(x0, e.x), min(y0, e.y), max(x0, e.x), max(y0, e.y)

    def press(self, e):
        self.start = (e.x, e.y)

    def drag(self, e):
        if not self.start:
            return
        x0, y0, x1, y1 = self._box(e)
        for item in (self.rect, self.label, self.crop_item):
            if item:
                self.canvas.delete(item)
        self.crop_item = None
        if x1 - x0 > 2 and y1 - y0 > 2:
            self.crop_tk = ImageTk.PhotoImage(self.shot.crop((x0, y0, x1, y1)))
            self.crop_item = self.canvas.create_image(x0, y0, image=self.crop_tk, anchor="nw")
        self.rect = self.canvas.create_rectangle(x0, y0, x1, y1, outline=hexc(ACCENT), width=2)
        self.label = self.canvas.create_text(x0, max(y0 - 12, 10), anchor="w", fill="white",
                                             text=f"{x1 - x0} × {y1 - y0}", font=("Segoe UI", 10, "bold"))

    def release(self, e):
        if not self.start:
            return
        x0, y0, x1, y1 = self._box(e)
        self.finish(self.shot.crop((x0, y0, x1, y1)) if x1 - x0 > 5 and y1 - y0 > 5 else None)

    def finish(self, img):
        self.win.grab_release()
        self.win.destroy()
        self.on_done(img)


# ------------------------------------------------------------ 繪圖 ----
SS = 4  # 圓角反鋸齒的超取樣倍率
_fonts = {}


def pfont(pt, s, bold=False, icon=False):
    size = max(6, round(pt * 96 / 72 * s))
    key = (size, bold, icon)
    if key not in _fonts:
        _fonts[key] = ImageFont.truetype(ICON_FILE if icon else text_font_path(bold), size)
    return _fonts[key]


def text_font_path(bold):
    """優先微軟正黑體；別台電腦沒裝時依序改用雅黑、Segoe UI。"""
    names = ("msjhbd.ttc", "msjh.ttc") if bold else ("msjh.ttc",)
    for name in names + ("msyhbd.ttc" if bold else "msyh.ttc", "segoeuib.ttf" if bold else "segoeui.ttf", "arial.ttf"):
        path = os.path.join(FONT_DIR, name)
        if os.path.exists(path):
            return path
    return "arial.ttf"


def gradient(w, h, stops, vertical=False):
    n = 256
    data = []
    for i in range(n):
        t = i / (n - 1) * (len(stops) - 1)
        k = min(int(t), len(stops) - 2)
        f = t - k
        a, b = stops[k], stops[k + 1]
        data.append(tuple(round(a[j] + (b[j] - a[j]) * f) for j in range(3)))
    line = Image.new("RGB", (n, 1))
    line.putdata(data)
    if vertical:
        line = line.rotate(90, expand=True).transpose(Image.FLIP_TOP_BOTTOM)
    return line.resize((max(1, int(w)), max(1, int(h))), Image.BILINEAR)


def rr_mask(w, h, r):
    """反鋸齒圓角遮罩。"""
    w, h = int(w), int(h)
    r = max(1, min(int(r), w // 2, h // 2))
    big = Image.new("L", (r * 2 * SS, r * 2 * SS), 0)
    ImageDraw.Draw(big).ellipse((0, 0, r * 2 * SS - 1, r * 2 * SS - 1), fill=255)
    circ = big.resize((r * 2, r * 2), Image.LANCZOS)
    m = Image.new("L", (w, h), 255)
    m.paste(circ.crop((0, 0, r, r)), (0, 0))
    m.paste(circ.crop((r, 0, 2 * r, r)), (w - r, 0))
    m.paste(circ.crop((0, r, r, 2 * r)), (0, h - r))
    m.paste(circ.crop((r, r, 2 * r, 2 * r)), (w - r, h - r))
    return m


def shape(w, h, r, fill, border=None, bw=1, alpha=255):
    """圓角矩形；fill 可為顏色或同尺寸的漸層圖。"""
    w, h = int(w), int(h)
    solid = lambda c: c.convert("RGB") if isinstance(c, Image.Image) else Image.new("RGB", (w, h), c)
    rgb = solid(fill)
    if border:
        inner = Image.new("L", (w, h), 0)
        inner.paste(rr_mask(w - 2 * bw, h - 2 * bw, max(1, r - bw)), (bw, bw))
        rgb = Image.composite(rgb, Image.new("RGB", (w, h), border), inner)
    out = rgb.convert("RGBA")
    m = rr_mask(w, h, r)
    if alpha < 255:
        m = m.point(lambda v: v * alpha // 255)
    out.putalpha(m)
    return out


def ring(w, h, r, color, bw):
    """只有外框的圓角矩形（hover 用）。"""
    w, h = int(w), int(h)
    inner = Image.new("L", (w, h), 0)
    inner.paste(rr_mask(w - 2 * bw, h - 2 * bw, max(1, r - bw)), (bw, bw))
    out = Image.new("RGBA", (w, h), color + (0,))
    out.putalpha(ImageChops.subtract(rr_mask(w, h, r), inner))
    return out


def soft_shadow(w, h, r, blur, alpha, tint=(84, 72, 170)):
    """柔和陰影（低解析度模糊後放大，速度快）。回傳 (圖, 外擴距離)。"""
    pad = int(blur * 2.2)
    k = 0.25
    sw, sh = int(w) + pad * 2, int(h) + pad * 2
    small = Image.new("L", (max(1, int(sw * k)), max(1, int(sh * k))), 0)
    ImageDraw.Draw(small).rounded_rectangle((pad * k, pad * k, (pad + w) * k, (pad + h) * k), radius=r * k, fill=alpha)
    small = small.filter(ImageFilter.GaussianBlur(max(1, blur * k)))
    out = Image.new("RGBA", (sw, sh), tint + (0,))
    out.putalpha(small.resize((sw, sh), Image.BICUBIC))
    return out, pad


def comp(dst, src, x, y):
    """把 RGBA 圖疊到 dst 上（可超出邊界）。"""
    x, y = int(round(x)), int(round(y))
    l, t = max(0, -x), max(0, -y)
    r, b = min(src.width, dst.width - x), min(src.height, dst.height - y)
    if r <= l or b <= t:
        return
    if (l, t, r, b) != (0, 0, src.width, src.height):
        src = src.crop((l, t, r, b))
    dst.alpha_composite(src, (x + l, y + t))


def grad_text(text, font, stops):
    asc, desc = font.getmetrics()
    w = int(font.getlength(text)) + 8
    m = Image.new("L", (w, asc + desc), 0)
    ImageDraw.Draw(m).text((4, asc), text, font=font, fill=255, anchor="ls")
    im = gradient(w, asc + desc, stops).convert("RGBA")
    im.putalpha(m)
    return im, 4, asc


def swoosh(w, h, stops):
    """標題下方的漸層弧線。"""
    W, H = int(w) * SS, int(h) * SS
    m = Image.new("L", (W, H), 0)
    pts = []
    for i in range(41):
        t = i / 40
        x = t * W
        y = H * 0.78 - math.sin(t * math.pi * 0.9) * H * 0.45 - t * H * 0.15
        pts.append((x, y))
    ImageDraw.Draw(m).line(pts, fill=255, width=int(H * 0.26), joint="curve")
    m = m.resize((int(w), int(h)), Image.LANCZOS)
    im = gradient(w, h, stops).convert("RGBA")
    im.putalpha(m)
    return im


def sparkle(size, stops):
    """四角星（星芒曲線）。"""
    S = size * SS
    m = Image.new("L", (S, S), 0)
    c, R, p = S / 2, S / 2 * 0.98, 2.4
    pts = []
    for i in range(160):
        t = i / 160 * 2 * math.pi
        ct, st = math.cos(t), math.sin(t)
        pts.append((c + R * math.copysign(abs(ct) ** p, ct), c + R * math.copysign(abs(st) ** p, st)))
    ImageDraw.Draw(m).polygon(pts, fill=255)
    m = m.resize((size, size), Image.LANCZOS)
    im = gradient(size, size, stops).convert("RGBA")
    im.putalpha(m)
    return im


def grid_icon(size, stops):
    S = size * SS
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    g = S * 0.12
    q = (S - g) / 2
    for ix in range(2):
        for iy in range(2):
            x, y = ix * (q + g), iy * (q + g)
            d.rounded_rectangle((x, y, x + q, y + q), radius=q * 0.28, fill=255)
    m = m.resize((size, size), Image.LANCZOS)
    im = gradient(size, size, stops).convert("RGBA")
    im.putalpha(m)
    return im


def spaced(text):
    return "   ".join(" ".join(word) for word in text.split())


def fit(text, font, maxw):
    if font.getlength(text) <= maxw:
        return text
    while text and font.getlength(text + "…") > maxw:
        text = text[:-1]
    return text + "…"


# ------------------------------------------------------------ 元件 ----
class Hot:
    """畫在 Canvas 上、可點擊的圖塊（膠囊開關、圓形按鈕、卡片 hover 外框）。"""

    def __init__(self, app, render, command, anchor="nw"):
        self.app, self.render, self.command, self.anchor = app, render, command, anchor
        self.item = app.canvas.create_image(0, 0, anchor="nw")
        self.hover = False
        self.ax = self.ay = self.x = self.y = self.w = self.h = 0
        self.tk = None

    def place(self, x, y):
        self.ax, self.ay = x, y
        self.redraw()
        return self.x

    def redraw(self):
        img, (bx, by, bw, bh) = self.render(self.hover)
        a = self.anchor
        if a == "center":
            hx = hy = 0.5
        else:
            hx = 0 if "w" in a else (1 if "e" in a else 0.5)
            hy = 0 if "n" in a else (1 if "s" in a else 0.5)
        self.x, self.y, self.w, self.h = self.ax - bw * hx, self.ay - bh * hy, bw, bh
        self.tk = ImageTk.PhotoImage(img)
        self.app.canvas.itemconfigure(self.item, image=self.tk)
        self.app.canvas.coords(self.item, round(self.x - bx), round(self.y - by))

    def contains(self, px, py):
        return self.x <= px <= self.x + self.w and self.y <= py <= self.y + self.h

    def set_hover(self, value):
        self.hover = value
        self.redraw()


class IconButton(tk.Frame):
    """卡片內的小按鈕：圖示 + 文字。"""

    def __init__(self, parent, glyph, text, command, bg, s):
        super().__init__(parent, bg=hexc(bg), cursor="hand2")
        self.base, self.hover_bg = hexc(bg), hexc(shade(bg, -10))
        self.glyph, self.caption, self.command = glyph, text, command
        self.icon = tk.Label(self, text=glyph, font=(ICON_FAMILY, 10), bg=self.base, fg=hexc(SUB), cursor="hand2")
        self.icon.pack(side="left", padx=(int(10 * s), int(5 * s)), pady=int(6 * s))
        self.lbl = tk.Label(self, text=text, font=(UI, 10), bg=self.base, fg=hexc(SUB), cursor="hand2")
        self.lbl.pack(side="left", padx=(0, int(12 * s)))
        for w in (self, self.icon, self.lbl):
            w.bind("<Enter>", lambda e: self.paint(self.hover_bg))
            w.bind("<Leave>", lambda e: self.paint(self.base))
            w.bind("<Button-1>", lambda e: self.command())

    def paint(self, color):
        for w in (self, self.icon, self.lbl):
            w.configure(bg=color)

    def flash(self, text, ms=1200):
        self.icon.configure(text=G["check"], fg=hexc(ACCENT))
        self.lbl.configure(text=text, fg=hexc(ACCENT))
        self.after(ms, lambda: (self.icon.configure(text=self.glyph, fg=hexc(SUB)),
                                self.lbl.configure(text=self.caption, fg=hexc(SUB))))


class LangTabs(tk.Frame):
    """語言分頁：常用語言直接點，▾ 展開全部。"""

    def __init__(self, parent, langs, quick, var, on_change, s, bg, fixed=None, maxn=4):
        super().__init__(parent, bg=hexc(bg))
        self.langs, self.var, self.on_change, self.s, self.bg = list(langs), var, on_change, s, bg
        self.fixed, self.maxn = fixed, maxn
        self.quick = [q for q in quick if q in self.langs][:maxn]
        if fixed and fixed not in self.quick:
            self.quick.insert(0, fixed)
        self.tabs = tk.Frame(self, bg=hexc(bg))
        self.tabs.pack(side="left")
        self.more = tk.Label(self, text=G["down"], font=(ICON_FAMILY, 9), bg=hexc(bg), fg=hexc(SUB),
                             cursor="hand2", padx=int(10 * s), pady=int(8 * s))
        self.more.pack(side="left")
        self.more.bind("<Button-1>", lambda e: self.open_menu())
        self.more.bind("<Enter>", lambda e: self.more.configure(bg=hexc(shade(bg, -10))))
        self.more.bind("<Leave>", lambda e: self.more.configure(bg=hexc(bg)))
        self.set(var.get())

    def set(self, name):
        if name not in self.quick:
            if len(self.quick) >= self.maxn:
                self.quick.pop()
            self.quick.insert(1 if self.fixed else 0, name)
        self.var.set(name)
        self.render()

    def select(self, name):
        self.set(name)
        self.on_change()

    def render(self):
        for w in self.tabs.winfo_children():
            w.destroy()
        cur, bg = self.var.get(), hexc(self.bg)
        for name in self.quick:
            active = name == cur
            cell = tk.Frame(self.tabs, bg=bg)
            cell.pack(side="left")
            lbl = tk.Label(cell, text=name, bg=bg, fg=hexc(ACCENT if active else SUB),
                           font=(UI, 10, "bold" if active else "normal"), cursor="hand2",
                           padx=int(12 * self.s), pady=int(10 * self.s))
            lbl.pack()
            tk.Frame(cell, height=max(2, int(3 * self.s)), bg=hexc(ACCENT) if active else bg).pack(fill="x")
            lbl.bind("<Button-1>", lambda e, n=name: self.select(n))
            lbl.bind("<Enter>", lambda e, l=lbl: l.configure(bg=hexc(shade(self.bg, -8))))
            lbl.bind("<Leave>", lambda e, l=lbl: l.configure(bg=bg))

    def open_menu(self):
        menu = tk.Menu(self, tearoff=0, font=(UI, 10), bg="#ffffff", activebackground="#eeecff",
                       activeforeground=hexc(ACCENT), relief="flat")
        for name in self.langs:
            menu.add_command(label=("✓  " if name == self.var.get() else "     ") + name,
                             command=lambda n=name: self.select(n))
        menu.tk_popup(self.more.winfo_rootx(), self.more.winfo_rooty() + self.more.winfo_height())


# ------------------------------------------------------------ 主視窗 ----
class App:
    ACTIONS = [
        {"title": "截圖辨識", "desc": f"{HOTKEY_TEXT}　框選螢幕文字", "icon": "camera", "tile": None},
        {"title": "開啟圖片", "desc": "PNG、JPG、WEBP 等圖片檔", "icon": "image",
         "tile": ((255, 236, 220), (240, 120, 40))},
        {"title": "貼上圖片", "desc": "Ctrl+V　貼上圖片或文字", "icon": "paste",
         "tile": ((216, 245, 233), (16, 168, 118))},
    ]

    def __init__(self, root):
        self.root = root
        self.s = root.winfo_fpixels("1i") / 96  # 高 DPI 螢幕依比例放大
        self.events = queue.Queue()
        self.settings = self.load_settings()
        self.current_img = None
        self.thumb_tk = self.view_tk = self.bg_tk = None
        self.busy = self.selecting = self.programmatic = False
        self.tr_seq = 0
        self.debounce = self.anim_job = self.layout_job = None
        self.detected_name = None
        self.L = {}
        self.hots, self.hover_hot = [], None

        root.title(APP_TITLE)
        root.configure(bg=hexc(BG_TOP))
        # 視窗大小依螢幕調整，避免超出畫面
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(self.P(1120), int(sw * 0.92)), min(self.P(800), int(sh * 0.86))
        geo = self.settings.get("geometry", "")
        m = re.match(r"(\d+)x(\d+)", geo)
        if not m or int(m.group(1)) > sw or int(m.group(2)) > sh * 0.92 or not self.geometry_on_screen(geo):
            geo =f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 2 - self.P(24))}"
        root.geometry(geo)
        root.minsize(min(self.P(900), int(sw * 0.8)), min(self.P(600), int(sh * 0.75)))
        ico = os.path.join(RES_DIR, "icon.ico")
        if os.path.exists(ico):
            root.iconbitmap(ico)
        self.build_ui()
        root.protocol("WM_DELETE_WINDOW", self.quit)
        root.bind("<Control-v>", self.on_ctrl_v)
        root.bind("<Control-o>", lambda e: self.open_image())
        root.update_idletasks()
        self.tint_titlebar()

        self.hotkey = HotkeyThread(self.events)
        self.hotkey.start()
        self.root.after(300, self.check_hotkey)
        self.root.after(100, self.poll_events)

    def P(self, n):
        return int(round(n * self.s))

    def tint_titlebar(self):
        """Windows 11 標題列改成與背景同色。"""
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            color = ctypes.c_int(BG_TOP[0] | BG_TOP[1] << 8 | BG_TOP[2] << 16)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color), 4)
        except Exception:
            pass

    # ---- 設定 ----
    def load_settings(self):
        try:
            with open(SETTINGS_PATH, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def save_settings(self):
        self.settings.update({
            "src": self.src_var.get(), "dst": self.dst_var.get(), "ocr": self.ocr_tag,
            "src_quick": self.src_tabs.quick, "dst_quick": self.dst_tabs.quick,
            "topmost": self.top_var.get(), "merge": self.merge_var.get(),
            "autocopy": self.autocopy_var.get(), "geometry": self.root.geometry(),
        })
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # ---- 介面 ----
    def build_ui(self):
        s, P = self.s, self.P
        c = self.canvas = tk.Canvas(self.root, highlightthickness=0, bd=0, bg=hexc(BG_TOP))
        c.pack(fill="both", expand=True)
        self.bg_item = c.create_image(0, 0, anchor="nw")

        self.top_var = tk.BooleanVar(value=self.settings.get("topmost", False))
        self.autocopy_var = tk.BooleanVar(value=self.settings.get("autocopy", False))
        self.merge_var = tk.BooleanVar(value=self.settings.get("merge", True))
        try:
            self.ocr_langs = ocr_languages()
        except Exception:
            self.ocr_langs = []
        tags = [t for t, _ in self.ocr_langs]
        saved = self.settings.get("ocr")
        self.ocr_tag = saved if saved in tags else (tags[0] if tags else None)

        # 畫布上的可點擊元件
        commands = [self.start_capture, self.open_image, self.paste_image]
        self.action_hots = [Hot(self, self.render_action_hover(a), cmd) for a, cmd in zip(self.ACTIONS, commands)]
        self.swap_hot = Hot(self, self.render_swap, self.swap_langs, anchor="center")
        self.top_hot = Hot(self, self.render_pill(lambda: "視窗置頂", self.top_var.get, G["pin"]),
                           lambda: self.toggle(self.top_var, self.top_hot, self.apply_topmost), anchor="e")
        self.autocopy_hot = Hot(self, self.render_pill(lambda: "辨識後自動複製原文", self.autocopy_var.get, G["copy"]),
                                lambda: self.toggle(self.autocopy_var, self.autocopy_hot), anchor="e")
        self.ocr_hot = Hot(self, self.render_pill(self.ocr_caption, None, G["font"], G["down"]),
                           self.open_ocr_menu, anchor="e")
        self.merge_hot = Hot(self, self.render_pill(lambda: "合併斷行再翻譯", self.merge_var.get, G["refresh"]),
                             lambda: self.toggle(self.merge_var, self.merge_hot, self.do_translate), anchor="e")
        self.hots = self.action_hots + [self.swap_hot, self.top_hot, self.autocopy_hot, self.ocr_hot, self.merge_hot]

        self.status = tk.StringVar(value=f"按 {HOTKEY_TEXT} 或「截圖辨識」開始框選。")
        self.status_font = tkfont.Font(family=UI, size=10)
        self.status_item = c.create_text(0, 0, anchor="w", font=self.status_font, fill=hexc(SUB))
        self.status.trace_add("write", lambda *a: self.update_status_text())

        c.bind("<Motion>", self.on_motion)
        c.bind("<Leave>", lambda e: self.set_hover(None))
        c.bind("<Button-1>", self.on_click)
        c.bind("<Configure>", lambda e: self.schedule_layout())

        # 原文卡片
        self.src_frame = tk.Frame(c, bg=hexc(CARD))
        self.src_win = c.create_window(0, 0, window=self.src_frame, anchor="nw")
        src = self.settings.get("src", "自動偵測")
        dst = self.settings.get("dst", "中文(繁體)")
        self.src_var = tk.StringVar(value=src if src in SRC_LANGS else "自動偵測")
        self.dst_var = tk.StringVar(value=dst if dst in DST_LANGS else "中文(繁體)")
        self.src_tabs = LangTabs(self.src_frame, SRC_LANGS,
                                 self.settings.get("src_quick", ["自動偵測", "英文", "中文(繁體)", "日文"]),
                                 self.src_var, self.do_translate, s, CARD, fixed="自動偵測", maxn=4)
        self.src_tabs.pack(fill="x", padx=P(6))
        tk.Frame(self.src_frame, bg=hexc(LINE), height=max(1, P(1))).pack(fill="x")
        self.thumb_bar = tk.Frame(self.src_frame, bg=hexc(CARD))
        self.thumb_lbl = tk.Label(self.thumb_bar, bg=hexc(CARD), cursor="hand2",
                                  highlightthickness=1, highlightbackground=hexc(LINE))
        self.thumb_lbl.pack(side="left")
        self.thumb_lbl.bind("<Button-1>", lambda e: self.view_image())
        self.thumb_info = tk.Label(self.thumb_bar, bg=hexc(CARD), fg=hexc(SUB), font=(UI, 9), justify="left")
        self.thumb_info.pack(side="left", padx=P(12))
        foot = tk.Frame(self.src_frame, bg=hexc(CARD))
        foot.pack(side="bottom", fill="x", padx=P(6), pady=P(6))
        self.count_lbl = tk.Label(foot, text="", bg=hexc(CARD), fg=hexc(HINT), font=(UI, 9))
        self.count_lbl.pack(side="left", padx=P(12))
        self.src_copy_btn = IconButton(foot, G["copy"], "複製", lambda: self.copy(self.src_text, self.src_copy_btn),
                                       CARD, s)
        self.src_copy_btn.pack(side="right")
        IconButton(foot, G["refresh"], "翻譯", self.do_translate, CARD, s).pack(side="right")
        IconButton(foot, G["clear"], "清除", self.clear_all, CARD, s).pack(side="right")
        self.src_text = self.make_text(self.src_frame, CARD)
        self.src_ph = self.add_placeholder(
            self.src_text, f"按 {HOTKEY_TEXT} 框選螢幕上的文字\n也可以開啟圖片、Ctrl+V 貼上圖片，或直接輸入文字")
        self.src_text.bind("<<Modified>>", self.on_src_modified)
        self.src_text.bind("<Control-Return>", lambda e: (self.do_translate(), "break")[1])

        # 譯文卡片
        self.dst_frame = tk.Frame(c, bg=hexc(CARD2))
        self.dst_win = c.create_window(0, 0, window=self.dst_frame, anchor="nw")
        self.dst_tabs = LangTabs(self.dst_frame, DST_LANGS, self.settings.get("dst_quick", ["中文(繁體)", "英文", "日文"]),
                                 self.dst_var, self.do_translate, s, CARD2, maxn=3)
        self.dst_tabs.pack(fill="x", padx=P(6))
        tk.Frame(self.dst_frame, bg=hexc(LINE), height=max(1, P(1))).pack(fill="x")
        foot = tk.Frame(self.dst_frame, bg=hexc(CARD2))
        foot.pack(side="bottom", fill="x", padx=P(6), pady=P(6))
        self.detect_lbl = tk.Label(foot, text="", bg=hexc(CARD2), fg=hexc(HINT), font=(UI, 9))
        self.detect_lbl.pack(side="left", padx=P(12))
        self.dst_copy_btn = IconButton(foot, G["copy"], "複製", lambda: self.copy(self.dst_text, self.dst_copy_btn),
                                       CARD2, s)
        self.dst_copy_btn.pack(side="right")
        self.dst_text = self.make_text(self.dst_frame, CARD2)
        self.dst_ph = self.add_placeholder(self.dst_text, "翻譯結果")
        self.dst_text.bind("<KeyRelease>", lambda e: self.refresh_placeholders())

        self.apply_topmost()

    def make_text(self, parent, bg):
        text = tk.Text(parent, wrap="word", font=(UI, 13), undo=True, bg=hexc(bg), fg=hexc(INK),
                       relief="flat", borderwidth=0, highlightthickness=0,
                       padx=self.P(18), pady=self.P(14), spacing1=self.P(2), spacing3=self.P(3),
                       insertbackground=hexc(ACCENT), selectbackground="#dcd7ff", selectforeground=hexc(INK))
        text.pack(fill="both", expand=True)
        return text

    def add_placeholder(self, text_widget, msg):
        lbl = tk.Label(text_widget, text=msg, bg=text_widget.cget("bg"), fg=hexc(HINT),
                       font=(UI, 12), justify="left", anchor="nw")
        lbl.place(x=self.P(18), y=self.P(14))
        lbl.bind("<Button-1>", lambda e: text_widget.focus_set())
        text_widget.bind("<Configure>", lambda e: lbl.configure(wraplength=max(e.width - self.P(44), 50)), add="+")
        return lbl

    # ---- 繪製 ----
    def render_pill(self, text_fn, on_fn=None, glyph=None, trailing=None):
        def render(hover):
            s, P = self.s, self.P
            on = bool(on_fn and on_fn())
            text = text_fn()
            font, gfont = pfont(9.5, s), pfont(9, s, icon=True)
            lead = G["check"] if on else glyph
            h, padx, gap = P(32), P(14), P(7)
            w = padx * 2 + font.getlength(text)
            if lead:
                w += gfont.getlength(lead) + gap
            if trailing:
                w += gfont.getlength(trailing) + gap
            if on:
                fill, border, fg = (238, 236, 255), (214, 208, 255), ACCENT
            else:
                fill, border, fg = (255, 255, 255), (228, 226, 242), SUB
            if hover:
                fill = shade(fill, -9)
            im = shape(int(w), h, h // 2, fill, border, max(1, P(1)), alpha=240)
            d = ImageDraw.Draw(im)
            x, cy = padx, h / 2
            if lead:
                d.text((x, cy + P(1)), lead, font=gfont, fill=fg, anchor="lm")
                x += gfont.getlength(lead) + gap
            d.text((x, cy), text, font=font, fill=fg, anchor="lm")
            if trailing:
                d.text((x + font.getlength(text) + gap, cy + P(1)), trailing, font=gfont, fill=fg, anchor="lm")
            return im, (0, 0, im.width, h)
        return render

    def render_swap(self, hover):
        P = self.P
        D = P(46)
        sh, pad = soft_shadow(D, D, D // 2, P(8), 46)
        img = Image.new("RGBA", sh.size, (0, 0, 0, 0))
        comp(img, sh, 0, P(3))
        if hover:
            circ = shape(D, D, D // 2, gradient(D, D, GRAD))
            col = (255, 255, 255)
        else:
            circ = shape(D, D, D // 2, (255, 255, 255), LINE, max(1, P(1)))
            col = ACCENT
        ImageDraw.Draw(circ).text((D / 2, D / 2), G["swap"], font=pfont(12, self.s, icon=True), fill=col, anchor="mm")
        comp(img, circ, pad, pad)
        return img, (pad, pad, D, D)

    def arrow_circle(self, action, hover):
        P = self.P
        D = P(36)
        if hover:
            fill = gradient(D, D, GRAD) if action["tile"] is None else action["tile"][1]
            col = (255, 255, 255)
        else:
            fill = (238, 236, 255) if action["tile"] is None else shade(action["tile"][0], 6)
            col = ACCENT if action["tile"] is None else action["tile"][1]
        im = shape(D, D, D // 2, fill)
        ImageDraw.Draw(im).text((D / 2, D / 2), G["arrow"], font=pfont(10, self.s, icon=True), fill=col, anchor="mm")
        return im

    def render_action_hover(self, action):
        def render(hover):
            w, h, P = self.L.get("act_w", 10), self.L.get("act_h", 10), self.P
            if not hover:
                return Image.new("RGBA", (w, h), (0, 0, 0, 0)), (0, 0, w, h)
            im = ring(w, h, P(18), (190, 180, 255), max(2, P(1.5)))
            comp(im, self.arrow_circle(action, True), w - P(34) - P(18), h / 2 - P(18))
            return im, (0, 0, w, h)
        return render

    def draw_card(self, bg, x, y, w, h, r, fill, blur, alpha, fill_alpha=255):
        sh, pad = soft_shadow(w, h, r, blur, alpha)
        comp(bg, sh, x - pad, y - pad + blur * 0.35)
        comp(bg, shape(w, h, r, fill, LINE, max(1, self.P(1)), alpha=fill_alpha), x, y)

    def render_background(self):
        L, P, s = self.L, self.P, self.s
        W, H, M = L["W"], L["H"], L["M"]
        bg = gradient(W, H, [BG_TOP, BG_BOTTOM], vertical=True).convert("RGBA")

        # 柔光色塊（低解析度模糊再放大）
        k = 8
        blob = Image.new("RGBA", (W // k + 1, H // k + 1), (255, 255, 255, 0))
        d = ImageDraw.Draw(blob)
        for cx, cy, r, col in [(0.88, 0.0, 0.26, (196, 206, 255, 150)), (1.02, 0.42, 0.18, (226, 210, 255, 120)),
                               (0.04, 1.0, 0.24, (206, 228, 255, 110)), (0.72, 1.04, 0.22, (255, 218, 236, 110))]:
            X, Y, R = cx * W / k, cy * H / k, r * W / k
            d.ellipse((X - R, Y - R, X + R, Y + R), fill=col)
        blob = blob.filter(ImageFilter.GaussianBlur(W / k * 0.07)).resize((W, H), Image.BICUBIC)
        bg.alpha_composite(blob)
        d = ImageDraw.Draw(bg)

        # 頁首：小標、漸層標題、副標
        compact = L["compact"]
        cap_font = pfont(7.5, s, bold=True)
        d.text((M, P(26 if compact else 30)), spaced("SCREENSHOT TRANSLATOR"), font=cap_font,
               fill=(150, 154, 184), anchor="ls")
        tf = pfont(22 if compact else 27, s, bold=True)
        base = P(64 if compact else 78)
        d.text((M, base), "截圖", font=tf, fill=INK, anchor="ls")
        x2 = M + tf.getlength("截圖")
        gt, ox, oy = grad_text("翻譯", tf, GRAD)
        comp(bg, gt, x2 - ox, base - oy)
        comp(bg, swoosh(tf.getlength("翻譯") + P(10), P(14), GRAD), x2 - P(2), base + P(2))
        if compact:  # 副標改放在標題右側
            d.text((x2 + tf.getlength("翻譯") + P(18), base - P(2)), "框選螢幕上的文字，立即擷取內容並翻譯",
                   font=pfont(10, s), fill=SUB, anchor="ls")
        else:
            d.text((M, P(116)), "框選螢幕上的文字，立即擷取內容並翻譯", font=pfont(11, s), fill=SUB, anchor="ls")

        # 動作卡片
        title_f, desc_f = pfont(12.5, s, bold=True), pfont(9.5, s)
        for i, a in enumerate(self.ACTIONS):
            w, h = L["act_w"], L["act_h"]
            x, y = M + i * (w + L["act_gap"]), L["act_y"]
            self.draw_card(bg, x, y, w, h, P(18), CARD, P(16), 30)
            T = P(52)
            if a["tile"] is None:
                tile, col = shape(T, T, P(16), gradient(T, T, GRAD)), (255, 255, 255)
            else:
                tile, col = shape(T, T, P(16), a["tile"][0]), a["tile"][1]
            ImageDraw.Draw(tile).text((T / 2, T / 2), G[a["icon"]], font=pfont(15, s, icon=True), fill=col, anchor="mm")
            tx = x + P(16)
            comp(bg, tile, tx, y + (h - T) / 2)
            text_x, arrow_cx = tx + T + P(16), x + w - P(34)
            maxw = arrow_cx - P(26) - text_x
            d.text((text_x, y + P(40)), fit(a["title"], title_f, maxw), font=title_f, fill=INK, anchor="ls")
            d.text((text_x, y + P(64)), fit(a["desc"], desc_f, maxw), font=desc_f, fill=SUB, anchor="ls")
            comp(bg, self.arrow_circle(a, False), arrow_cx - P(18), y + h / 2 - P(18))

        # 區塊標題
        hy = L["head_y"]
        comp(bg, grid_icon(P(18), GRAD), M, hy - P(9))
        d.text((M + P(28), hy), "辨識與翻譯", font=pfont(13, s, bold=True), fill=INK, anchor="lm")
        d.text((W - M, hy), spaced("FROM SCREEN TO ANY LANGUAGE"), font=pfont(7.5, s), fill=(150, 154, 184), anchor="rm")

        # 原文 / 譯文卡片
        for key, fill in (("src", CARD), ("dst", CARD2)):
            x, y, w, h = L[key]
            self.draw_card(bg, x, y, w, h, L["card_r"], fill, P(22), 34)

        # 狀態列
        sy, sh = L["st_y"], L["st_h"]
        self.draw_card(bg, M, sy, W - 2 * M, sh, P(16), CARD, P(14), 18, fill_alpha=215)
        comp(bg, sparkle(P(22), GRAD), M + P(16), sy + sh / 2 - P(11))
        return bg

    # ---- 版面 ----
    def schedule_layout(self):
        if self.layout_job:
            self.root.after_cancel(self.layout_job)
        self.layout_job = self.root.after(60, self.relayout)

    def relayout(self):
        self.layout_job = None
        c, P, L = self.canvas, self.P, self.L
        W, H = c.winfo_width(), c.winfo_height()
        if W < 200 or H < 200:
            return
        M = P(28)
        compact = H < P(740)  # 螢幕較矮時收掉副標、縮小間距
        L.update(W=W, H=H, M=M, compact=compact, act_y=P(92 if compact else 136), act_h=P(76 if compact else 86),
                 act_gap=P(16), card_r=P(20))
        L["act_w"] = (W - 2 * M - 2 * L["act_gap"]) // 3
        L["head_y"] = L["act_y"] + L["act_h"] + P(26 if compact else 32)
        card_y = L["head_y"] + P(24 if compact else 26)
        L["st_h"] = P(46 if compact else 50)
        L["st_y"] = H - P(16 if compact else 20) - L["st_h"]
        card_h = L["st_y"] - P(14 if compact else 16) - card_y
        gap = P(64)
        cw = (W - 2 * M - gap) // 2
        L["src"] = (M, card_y, cw, card_h)
        L["dst"] = (W - M - cw, card_y, cw, card_h)

        self.bg_tk = ImageTk.PhotoImage(self.render_background())
        c.itemconfigure(self.bg_item, image=self.bg_tk)
        inset = P(8)  # 卡片內元件往內縮，避開圓角
        for win, (x, y, w, h) in ((self.src_win, L["src"]), (self.dst_win, L["dst"])):
            c.coords(win, x + inset, y + inset)
            c.itemconfigure(win, width=w - 2 * inset, height=h - 2 * inset)
        for i, hot in enumerate(self.action_hots):
            hot.place(M + i * (L["act_w"] + L["act_gap"]), L["act_y"])
        self.swap_hot.place(W / 2, card_y + inset + self.src_tabs.winfo_reqheight() / 2)
        self.place_header_pills()
        self.place_status_row()

    def place_header_pills(self):
        L, P = self.L, self.P
        y = P(44 if L["compact"] else 58)
        x = self.top_hot.place(L["W"] - L["M"], y)
        self.autocopy_hot.place(x - P(10), y)

    def place_status_row(self):
        L, P = self.L, self.P
        if "st_y" not in L:
            return
        cy = L["st_y"] + L["st_h"] / 2
        x = self.ocr_hot.place(L["W"] - L["M"] - P(10), cy)
        x = self.merge_hot.place(x - P(8), cy)
        left = L["M"] + P(50)
        L["status_max"] = x - P(16) - left
        self.canvas.coords(self.status_item, left, cy)
        self.update_status_text()

    def update_status_text(self):
        text, maxw = self.status.get(), self.L.get("status_max", 10000)
        if self.status_font.measure(text) > maxw:
            while text and self.status_font.measure(text + "…") > maxw:
                text = text[:-1]
            text += "…"
        self.canvas.itemconfigure(self.status_item, text=text)

    # ---- 畫布互動 ----
    def hit(self, x, y):
        for h in reversed(self.hots):
            if h.contains(x, y):
                return h
        return None

    def set_hover(self, hot):
        if hot is self.hover_hot:
            return
        if self.hover_hot:
            self.hover_hot.set_hover(False)
        self.hover_hot = hot
        if hot:
            hot.set_hover(True)
        self.canvas.configure(cursor="hand2" if hot else "")

    def on_motion(self, e):
        self.set_hover(self.hit(e.x, e.y))

    def on_click(self, e):
        hot = self.hit(e.x, e.y)
        if hot:
            hot.command()

    def toggle(self, var, hot, after=None):
        var.set(not var.get())
        hot.redraw()
        if hot in (self.merge_hot, self.ocr_hot):
            self.place_status_row()
        else:
            self.place_header_pills()
        if after:
            after()

    def ocr_caption(self):
        return "辨識語言：" + dict(self.ocr_langs).get(self.ocr_tag, "無可用語言")

    def set_ocr(self, tag):
        self.ocr_tag = tag
        self.place_status_row()

    def open_ocr_menu(self):
        menu = tk.Menu(self.root, tearoff=0, font=(UI, 10), bg="#ffffff", activebackground="#eeecff",
                       activeforeground=hexc(ACCENT))
        for tag, name in self.ocr_langs:
            menu.add_command(label=("✓  " if tag == self.ocr_tag else "     ") + name,
                             command=lambda t=tag: self.set_ocr(t))
        menu.add_separator()
        menu.add_command(label="     如何新增辨識語言…", command=lambda: messagebox.showinfo(
            APP_TITLE, "Windows 設定 → 時間與語言 → 語言與地區 → 新增語言，\n"
                       "安裝時勾選「光學字元辨識 (OCR)」，重新開啟本工具即可選用。"))
        h = self.ocr_hot
        menu.tk_popup(self.canvas.winfo_rootx() + int(h.x),
                      self.canvas.winfo_rooty() + int(h.y) - menu.winfo_reqheight() - self.P(4))

    # ---- 共用 ----
    def refresh_placeholders(self):
        for text, ph in ((self.src_text, self.src_ph), (self.dst_text, self.dst_ph)):
            if text.get("1.0", "end-1c"):
                ph.place_forget()
            else:
                ph.place(x=self.P(18), y=self.P(14))
        n = len(re.sub(r"\s", "", self.src_text.get("1.0", "end-1c")))
        self.count_lbl.configure(text=f"{n} 字" if n else "")

    def apply_topmost(self):
        self.root.attributes("-topmost", self.top_var.get())

    def swap_langs(self):
        src, dst = self.src_var.get(), self.dst_var.get()
        if src == "自動偵測":
            src = self.detected_name if self.detected_name in DST_LANGS else None
            if not src:
                self.status.set("請先翻譯一次或選定來源語言，才能對調。")
                return
        self.src_tabs.set(dst)
        self.dst_tabs.set(src)
        src_body = self.src_text.get("1.0", "end-1c")
        dst_body = self.dst_text.get("1.0", "end-1c")
        if dst_body.strip():
            self.set_text(self.src_text, dst_body)
            self.set_text(self.dst_text, src_body)
        else:
            self.do_translate()

    def set_text(self, widget, value):
        self.programmatic = True
        widget.delete("1.0", "end")
        widget.insert("1.0", value)
        widget.edit_modified(False)
        self.programmatic = False
        self.refresh_placeholders()

    def copy(self, widget, btn):
        value = widget.get("1.0", "end-1c")
        if not value.strip():
            self.status.set("沒有可複製的內容。")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(value)
        btn.flash("已複製")
        self.status.set("已複製到剪貼簿。")

    def start_busy(self, msg):
        self.stop_busy()

        def tick(n=0):
            self.status.set(msg + "." * (n % 4))
            self.anim_job = self.root.after(350, tick, n + 1)
        tick()

    def stop_busy(self):
        if self.anim_job:
            self.root.after_cancel(self.anim_job)
            self.anim_job = None

    # ---- 事件 ----
    def check_hotkey(self):
        if self.hotkey.failed.is_set():
            self.status.set(f"快捷鍵 {HOTKEY_TEXT} 已被其他程式占用，請改用「截圖辨識」按鈕。")

    def poll_events(self):
        try:
            while True:
                kind, *payload = self.events.get_nowait()
                if kind == "capture":
                    self.start_capture()
                elif kind == "ocr_done":
                    self.on_ocr_done(*payload)
                elif kind == "tr_done":
                    self.on_translate_done(*payload)
                elif kind == "tr_error":
                    if payload[0] == self.tr_seq:
                        self.stop_busy()
                        self.status.set(payload[1])
                elif kind == "error":
                    self.busy = False
                    self.stop_busy()
                    self.status.set(payload[0])
        except queue.Empty:
            pass
        self.root.after(80, self.poll_events)

    def on_src_modified(self, e=None):
        if not self.src_text.edit_modified():
            return
        self.src_text.edit_modified(False)
        self.refresh_placeholders()
        if self.programmatic:
            return
        # 手動輸入/修改原文：停手 0.9 秒後自動翻譯
        if self.debounce:
            self.root.after_cancel(self.debounce)
        self.debounce = self.root.after(900, self.do_translate)

    def on_ctrl_v(self, e=None):
        try:
            if isinstance(self.root.focus_get(), tk.Text):
                return
        except Exception:
            pass
        self.paste_image()

    def start_capture(self):
        if self.busy or self.selecting:
            return
        self.selecting = True
        self.set_hover(None)
        self.root.withdraw()
        self.root.after(250, lambda: RegionSelector(self.root, self.on_region))

    def on_region(self, img):
        self.selecting = False
        self.show_window()
        if img is None:
            self.status.set("已取消截圖。")
            return
        self.process_image(img)

    @staticmethod
    def geometry_on_screen(geo):
        """上次存的視窗位置是否還在目前的螢幕範圍內（拔掉外接螢幕後座標會落在畫面外，視窗就看不到）。"""
        m = re.match(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)$", geo)
        if not m:
            return False
        w, h, x, y = (int(v) for v in m.groups())
        gm = ctypes.windll.user32.GetSystemMetrics
        vx, vy, vw, vh = gm(76), gm(77), gm(78), gm(79)  # 所有螢幕合起來的範圍
        # 標題列左側 100px 必須在畫面內，才拖得到、看得到
        return vx <= x + 100 <= vx + vw and vy <= y <= vy + vh - 60

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.apply_topmost()

    def open_image(self):
        path = filedialog.askopenfilename(title="選擇圖片", filetypes=[
            ("圖片", "*.png *.jpg *.jpeg *.bmp *.webp *.gif *.tif *.tiff"), ("所有檔案", "*.*")])
        if path:
            try:
                self.process_image(Image.open(path))
            except Exception as e:
                messagebox.showerror(APP_TITLE, f"無法開啟圖片：{e}")

    def paste_image(self):
        data = ImageGrab.grabclipboard()
        if isinstance(data, Image.Image):
            self.process_image(data)
            return
        if isinstance(data, list) and data:
            try:
                self.process_image(Image.open(data[0]))
            except Exception:
                self.status.set("剪貼簿裡的檔案不是圖片。")
            return
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            text = ""
        if text.strip():  # 剪貼簿是文字就直接翻譯
            self.set_text(self.src_text, text)
            self.do_translate()
        else:
            self.status.set("剪貼簿裡沒有圖片（可先用 Win+Shift+S 截圖）。")

    def view_image(self):
        if self.current_img is None:
            return
        win = tk.Toplevel(self.root)
        win.title("原始截圖")
        win.configure(bg=hexc(BG_TOP))
        win.attributes("-topmost", True)
        img = self.current_img.copy()
        img.thumbnail((int(win.winfo_screenwidth() * 0.85), int(win.winfo_screenheight() * 0.85)))
        self.view_tk = ImageTk.PhotoImage(img)
        tk.Label(win, image=self.view_tk, bg=hexc(BG_TOP)).pack(padx=self.P(12), pady=self.P(12))
        win.bind("<Escape>", lambda e: win.destroy())
        win.bind("<Button-1>", lambda e: win.destroy())
        win.focus_force()

    def clear_all(self):
        self.current_img = None
        self.thumb_bar.pack_forget()
        self.set_text(self.src_text, "")
        self.set_text(self.dst_text, "")
        self.detect_lbl.configure(text="")
        self.status.set(f"按 {HOTKEY_TEXT} 或「截圖辨識」開始框選。")

    # ---- 辨識與翻譯 ----
    def process_image(self, img):
        if self.busy:
            return
        self.busy = True
        self.current_img = img.copy()
        thumb = img.copy()
        thumb.thumbnail((self.P(180), self.P(64)))
        self.thumb_tk = ImageTk.PhotoImage(thumb)
        self.thumb_lbl.configure(image=self.thumb_tk)
        self.thumb_info.configure(text=f"{img.width} × {img.height} px\n點縮圖可放大檢視")
        self.thumb_bar.pack(fill="x", padx=self.P(18), pady=(self.P(14), 0), before=self.src_text)
        self.set_text(self.src_text, "")
        self.set_text(self.dst_text, "")
        self.detect_lbl.configure(text="")
        self.start_busy("文字辨識中")
        tag = self.ocr_tag

        def work():
            try:
                self.events.put(("ocr_done", run_ocr(img, tag)))
            except Exception as e:
                self.events.put(("error", f"辨識失敗：{e}"))
        threading.Thread(target=work, daemon=True).start()

    def on_ocr_done(self, text):
        self.busy = False
        self.stop_busy()
        self.set_text(self.src_text, text)
        if not text.strip():
            self.status.set("沒有辨識到文字。可試著換「辨識語言」或框大一點。")
            return
        if self.autocopy_var.get():
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        self.do_translate()

    def do_translate(self):
        if self.debounce:
            self.root.after_cancel(self.debounce)
            self.debounce = None
        text = self.src_text.get("1.0", "end-1c").strip()
        if not text:
            self.set_text(self.dst_text, "")
            self.detect_lbl.configure(text="")
            return
        if self.merge_var.get():
            text = merge_paragraphs(text)
        src = SRC_LANGS.get(self.src_var.get(), "auto")
        dst = DST_LANGS.get(self.dst_var.get(), "zh-TW")
        self.tr_seq += 1
        seq = self.tr_seq
        self.start_busy("翻譯中")

        def work():
            try:
                self.events.put(("tr_done", seq, *translate(text, src, dst)))
            except Exception as e:
                self.events.put(("tr_error", seq, f"翻譯失敗（請確認網路連線）：{e}"))
        threading.Thread(target=work, daemon=True).start()

    def on_translate_done(self, seq, result, detected):
        if seq != self.tr_seq:  # 已有較新的翻譯請求
            return
        self.stop_busy()
        self.set_text(self.dst_text, result)
        self.detected_name = CODE_TO_NAME.get(detected, detected)
        auto = self.src_var.get() == "自動偵測" and detected
        self.detect_lbl.configure(text=f"偵測為：{self.detected_name}" if auto else "")
        if OCR_NOTE and self.current_img is not None:
            self.status.set("⚠ " + OCR_NOTE)
        elif self.autocopy_var.get() and self.current_img is not None:
            self.status.set(f"完成，原文已複製。按 {HOTKEY_TEXT} 可再次截圖。")
        else:
            self.status.set(f"完成。按 {HOTKEY_TEXT} 可再次截圖。")

    def quit(self):
        self.save_settings()
        self.root.destroy()


def selftest():
    """`截圖翻譯.exe --selftest`：檢查 OCR 與翻譯能否運作，結果寫到 %TEMP%\\截圖翻譯_selftest.txt。"""
    img = Image.new("RGB", (640, 90), "white")
    ImageDraw.Draw(img).text((16, 24), "Hello world, this is a test.", fill="black",
                             font=ImageFont.truetype(os.path.join(FONT_DIR, "arial.ttf"), 34))
    try:
        text = run_ocr(img, None)
        msg = f"OK\t版本={APP_VERSION}\tOCR={text}\t翻譯={translate(text, 'auto', 'zh-TW')[0]}"
        # 介面也在背景建立一次並繪製版面
        root = tk.Tk()
        root.withdraw()
        app = App(root)
        app.canvas.winfo_width = lambda: app.P(1120)
        app.canvas.winfo_height = lambda: app.P(800)
        app.relayout()
        root.destroy()
        msg += "\t介面=OK"
    except Exception as e:
        msg = f"FAIL\t{e!r}"
    with open(os.path.join(os.environ.get("TEMP", "."), "截圖翻譯_selftest.txt"), "w", encoding="utf-8") as f:
        f.write(msg)


def main():
    if "--selftest" in sys.argv:
        selftest()
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # 讓截圖座標與實際像素一致
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()

    # 只允許執行一份（快捷鍵無法重複註冊）
    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\RitaScreenshotTranslate")
    if ctypes.windll.kernel32.GetLastError() == 183:
        hwnd = ctypes.windll.user32.FindWindowW(None, APP_TITLE)
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 9)
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        return

    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
