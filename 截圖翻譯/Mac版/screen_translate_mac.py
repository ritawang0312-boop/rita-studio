#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""截圖翻譯 Mac 版：框選螢幕區域 → macOS Vision 擷取文字 → Google 翻譯。

執行：bash run_mac.sh（第一次會自動建立虛擬環境並安裝套件）
自我檢測：bash run_mac.sh --selftest
快捷鍵 ⌘⇧1 隨時截圖（需在「系統設定 → 隱私權與安全性 → 輔助使用」允許）。

介面風格見 ../DESIGN.md：背景、卡片、陰影用 Pillow 繪製；所有文字交給 Tk 繪製，Retina 螢幕才會清晰。
"""
import io
import json
import math
import os
import platform
import queue
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request

# 連線優先走 IPv4：有些網路會派發 IPv6 位址但 IPv6 對外不通，逐一等逾時會讓翻譯失敗（與 Windows 版相同，2026-12-17 同步）
_getaddrinfo_orig = socket.getaddrinfo


def _getaddrinfo_ipv4_first(*args, **kwargs):
    res = _getaddrinfo_orig(*args, **kwargs)
    return sorted(res, key=lambda r: r[0] != socket.AF_INET)


socket.getaddrinfo = _getaddrinfo_ipv4_first
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageGrab, ImageTk

IS_MAC = sys.platform == "darwin"
APP_TITLE = "截圖翻譯"
APP_VERSION = "1.3.0"  # 改程式必須同步改 CHANGELOG.md，並執行 版本檢查.py
RES_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = (os.path.expanduser("~/Library/Application Support/截圖翻譯") if IS_MAC
            else os.path.join(RES_DIR, ".preview_data"))  # 非 Mac 只用來預覽版面
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")
HOTKEY_TEXT = "⌘⇧1"
UI = "PingFang TC" if IS_MAC else "Microsoft JhengHei UI"
MOD = "Command" if IS_MAC else "Control"
HAND = "pointinghand" if IS_MAC else "hand2"


def FS(pt):
    """Windows 版字級（96dpi 的 pt）換成 Mac 的點數，讓兩邊看起來一樣大。"""
    return round(pt * 1.33)


# 配色（與 Windows 版 / DESIGN.md 相同）
BG_TOP, BG_BOTTOM = (245, 247, 255), (251, 247, 255)
INK = (21, 26, 51)
SUB = (93, 97, 120)
HINT = (160, 163, 184)
CAPTION = (150, 154, 184)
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

# OCR 辨識語言（顯示名稱 → Vision 語言清單）
OCR_CHOICES = [
    ("繁體中文＋英文", ["zh-Hant", "en-US"]),
    ("簡體中文＋英文", ["zh-Hans", "en-US"]),
    ("日文＋英文", ["ja-JP", "en-US"]),
    ("韓文＋英文", ["ko-KR", "en-US"]),
    ("英文", ["en-US"]),
]

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Safari/537.36"
CJK = r"\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uff00-\uffef"


# ---------------------------------------------------------- 系統權限 ----
def screen_permission():
    """是否已允許螢幕錄製（macOS 11+）；無法判斷時回傳 None。"""
    try:
        from Quartz import CGPreflightScreenCaptureAccess
        return bool(CGPreflightScreenCaptureAccess())
    except Exception:
        return None


def request_screen_permission():
    try:
        from Quartz import CGRequestScreenCaptureAccess
        CGRequestScreenCaptureAccess()
    except Exception:
        pass


def accessibility_trusted():
    """是否已允許輔助使用（全域快捷鍵需要）；無法判斷時回傳 None。"""
    try:
        from ApplicationServices import AXIsProcessTrusted
        return bool(AXIsProcessTrusted())
    except Exception:
        return None


# ---------------------------------------------------------------- OCR ----
def vision_supported():
    """Vision 支援的辨識語言。"""
    import Vision
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    try:  # macOS 12+
        langs, _ = req.supportedRecognitionLanguagesAndReturnError_(None)
        return set(str(l) for l in (langs or []))
    except Exception:  # macOS 11
        langs, _ = Vision.VNRecognizeTextRequest.supportedRecognitionLanguagesForTextRecognitionLevel_revision_error_(
            Vision.VNRequestTextRecognitionLevelAccurate, Vision.VNRecognizeTextRequestRevision2, None)
        return set(str(l) for l in (langs or []))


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
    t = re.sub(rf"([{CJK}])[ \t]+(?=[,;:!?.)])", r"\1", t)
    t = re.sub(rf"([{CJK}])([,;:!?.)])", lambda m: m.group(1) + _FW[m.group(2)], t)
    t = re.sub(rf"(?<=[，；：！？。）])[ \t]+(?=[{CJK}])", "", t)
    return re.sub(rf"\((?=[{CJK}])", "（", t)


def prepare_image(img):
    img = pad_image(img.convert("RGB"))
    if max(img.size) < 600:  # 小圖放大，辨識率較好
        scale = min(3.0, 600 / max(img.size))
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    return img


def run_ocr(img, langs):
    """回傳辨識文字；段落之間以空行分隔。"""
    import objc
    import Vision
    from Foundation import NSData

    img = prepare_image(img)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    raw = buf.getvalue()
    with objc.autorelease_pool():
        data = NSData.dataWithBytes_length_(raw, len(raw))
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, {})
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        req.setUsesLanguageCorrection_(True)
        if langs:
            req.setRecognitionLanguages_(langs)
        ok, err = handler.performRequests_error_([req], None)
        if not ok:
            raise RuntimeError(f"Vision 辨識失敗：{err}")
        W, H = img.size
        lines = []
        for obs in req.results() or []:
            cands = obs.topCandidates_(1)
            if not cands:
                continue
            box = obs.boundingBox()  # 0~1 正規化座標，原點在左下
            top = (1 - box.origin.y - box.size.height) * H
            bottom = (1 - box.origin.y) * H
            lines.append((top, bottom, box.origin.x * W, str(cands[0].string())))
    return layout_lines(lines)


def layout_lines(lines):
    """依行的位置排序，間距大的地方切成新段落。"""
    if not lines:
        return ""
    lines.sort(key=lambda l: (round(l[0]), l[2]))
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
    return "\n".join(out)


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
def _ssl_context():
    # python.org 版 Python 預設沒有根憑證，改用 certifi 的憑證
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return None


SSL_CTX = _ssl_context()


def translate(text, src, dst):
    """回傳 (譯文, 偵測到的來源語言代碼)；譯成中文時標點一律全形。"""
    out, detected = _translate_raw(text, src, dst)
    return (fullwidth(out) if dst.startswith("zh") else out), detected


def _translate_raw(text, src, dst):
    q =urllib.parse.urlencode({"client": "gtx", "sl": src, "tl": dst, "dt": "t", "q": text})
    req = urllib.request.Request("https://translate.googleapis.com/translate_a/single",
                                 data=q.encode(), headers={"User-Agent": UA})
    try:
        data = json.loads(urllib.request.urlopen(req, timeout=15, context=SSL_CTX).read().decode("utf-8"))
        return "".join(seg[0] for seg in data[0] if seg and seg[0]), data[2]
    except Exception:
        # 備援端點
        q = urllib.parse.urlencode({"client": "dict-chrome-ex", "sl": src, "tl": dst, "q": text})
        req = urllib.request.Request("https://clients5.google.com/translate_a/t?" + q, headers={"User-Agent": UA})
        data = json.loads(urllib.request.urlopen(req, timeout=15, context=SSL_CTX).read().decode("utf-8"))
        item = data[0]
        if isinstance(item, list):
            return item[0], (item[1] if len(item) > 1 else src)
        return item, src


# ---------------------------------------------------------- 截圖 ----
def capture_region():
    """呼叫 macOS 內建框選截圖（等同 ⌘⇧4）；取消時回傳 None。"""
    path = os.path.join(tempfile.gettempdir(), f"screen_translate_{os.getpid()}.png")
    if os.path.exists(path):
        os.remove(path)
    subprocess.run(["screencapture", "-i", "-x", path])
    if os.path.exists(path) and os.path.getsize(path) > 0:
        img = Image.open(path)
        img.load()
        os.remove(path)
        return img
    return None


# ------------------------------------------------------ 全域快捷鍵 ----
class MacHotkey:
    """⌘⇧1：視窗在背景時用 global monitor（需輔助使用權限），在前景時用 local monitor。"""
    KEY_1 = 18
    CMD, SHIFT, OPT, CTRL = 1 << 20, 1 << 17, 1 << 19, 1 << 18

    def __init__(self, events):
        self.events = events
        self.ok = False
        self.error = None
        try:
            from AppKit import NSEvent
            mask = 1 << 10  # NSEventMaskKeyDown
            want = self.CMD | self.SHIFT

            def matches(event):
                flags = event.modifierFlags() & (self.CMD | self.SHIFT | self.OPT | self.CTRL)
                return event.keyCode() == self.KEY_1 and flags == want

            def on_global(event):
                if matches(event):
                    self.events.put(("capture",))

            def on_local(event):
                if matches(event):
                    self.events.put(("capture",))
                    return None
                return event

            self._handlers = (on_global, on_local)  # 保留參照，避免被回收
            self.global_monitor = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, on_global)
            self.local_monitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(mask, on_local)
            self.ok = True
        except Exception as e:
            self.error = e


# ------------------------------------------------------------ 繪圖 ----
SS = 4  # 圓角反鋸齒的超取樣倍率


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
    rgb = fill.convert("RGB") if isinstance(fill, Image.Image) else Image.new("RGB", (w, h), fill)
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
    """柔和陰影（低解析度模糊後放大）。回傳 (圖, 外擴距離)。"""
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


def _masked_gradient(mask, stops):
    im = gradient(mask.width, mask.height, stops).convert("RGBA")
    im.putalpha(mask)
    return im


def swoosh(w, h, stops):
    """標題下方的漸層弧線。"""
    W, H = int(w) * SS, int(h) * SS
    m = Image.new("L", (W, H), 0)
    pts = [(t / 40 * W, H * 0.78 - math.sin(t / 40 * math.pi * 0.9) * H * 0.45 - t / 40 * H * 0.15)
           for t in range(41)]
    ImageDraw.Draw(m).line(pts, fill=255, width=int(H * 0.26), joint="curve")
    return _masked_gradient(m.resize((int(w), int(h)), Image.LANCZOS), stops)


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
    return _masked_gradient(m.resize((size, size), Image.LANCZOS), stops)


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
    return _masked_gradient(m.resize((size, size), Image.LANCZOS), stops)


def line_icon(name, size, color):
    """Mac 沒有 Segoe 圖示字型，動作圖示改用向量線條繪製。"""
    S = size * SS
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    w = max(1, int(S * 0.075))
    if name == "camera":
        d.rounded_rectangle((S * .36, S * .20, S * .64, S * .34), radius=S * .05, fill=255)
        d.rounded_rectangle((S * .12, S * .30, S * .88, S * .80), radius=S * .11, outline=255, width=w)
        d.ellipse((S * .36, S * .41, S * .64, S * .69), outline=255, width=w)
    elif name == "image":
        d.rounded_rectangle((S * .14, S * .20, S * .86, S * .80), radius=S * .11, outline=255, width=w)
        d.line([(S * .22, S * .72), (S * .42, S * .50), (S * .58, S * .64), (S * .68, S * .55), (S * .80, S * .68)],
               fill=255, width=w, joint="curve")
        d.ellipse((S * .58, S * .31, S * .70, S * .43), fill=255)
    elif name == "paste":
        d.rounded_rectangle((S * .22, S * .20, S * .78, S * .86), radius=S * .09, outline=255, width=w)
        d.rounded_rectangle((S * .36, S * .12, S * .64, S * .29), radius=S * .05, fill=255)
        for y in (.50, .64):
            d.line([(S * .36, S * y), (S * .64, S * y)], fill=255, width=w)
    m = m.resize((size, size), Image.LANCZOS)
    out = Image.new("RGBA", (size, size), color + (0,))
    out.putalpha(m)
    return out


def spaced(text):
    return "   ".join(" ".join(word) for word in text.split())


# ------------------------------------------------------------ 元件 ----
class Hot:
    """畫在 Canvas 上、可點擊的圖塊；圖形用 Pillow，文字用 Tk（Retina 清晰）。"""

    def __init__(self, app, render, command, anchor="nw"):
        self.app, self.render, self.command, self.anchor = app, render, command, anchor
        self.item = app.canvas.create_image(0, 0, anchor="nw")
        self.text_items = []
        self.hover = False
        self.ax = self.ay = self.x = self.y = self.w = self.h = 0
        self.tk = None

    def place(self, x, y):
        self.ax, self.ay = x, y
        self.redraw()
        return self.x

    def redraw(self):
        c = self.app.canvas
        img, (bx, by, bw, bh), texts = self.render(self.hover)
        a = self.anchor
        if a == "center":
            hx = hy = 0.5
        else:
            hx = 0 if "w" in a else (1 if "e" in a else 0.5)
            hy = 0 if "n" in a else (1 if "s" in a else 0.5)
        self.x, self.y, self.w, self.h = self.ax - bw * hx, self.ay - bh * hy, bw, bh
        self.tk = ImageTk.PhotoImage(img)
        c.itemconfigure(self.item, image=self.tk)
        c.coords(self.item, round(self.x - bx), round(self.y - by))
        for it in self.text_items:
            c.delete(it)
        self.text_items = [c.create_text(self.x + tx, self.y + ty, text=t, font=f, fill=col, anchor=anc)
                           for tx, ty, t, f, col, anc in texts]

    def contains(self, px, py):
        return self.x <= px <= self.x + self.w and self.y <= py <= self.y + self.h

    def set_hover(self, value):
        self.hover = value
        self.redraw()


class IconButton(tk.Label):
    """卡片內的小按鈕：符號 + 文字。"""

    def __init__(self, parent, symbol, text, command, bg):
        self.caption = f"{symbol}  {text}"
        self.base, self.hover_bg = hexc(bg), hexc(shade(bg, -10))
        super().__init__(parent, text=self.caption, font=(UI, FS(10)), bg=self.base, fg=hexc(SUB),
                         cursor=HAND, padx=10, pady=5)
        self.command = command
        self.bind("<Enter>", lambda e: self.configure(bg=self.hover_bg))
        self.bind("<Leave>", lambda e: self.configure(bg=self.base))
        self.bind("<Button-1>", lambda e: self.command())

    def flash(self, text, ms=1200):
        self.configure(text=f"✓  {text}", fg=hexc(ACCENT))
        self.after(ms, lambda: self.configure(text=self.caption, fg=hexc(SUB)))


class LangTabs(tk.Frame):
    """語言分頁：常用語言直接點，▾ 展開全部。"""

    def __init__(self, parent, langs, quick, var, on_change, bg, fixed=None, maxn=4):
        super().__init__(parent, bg=hexc(bg))
        self.langs, self.var, self.on_change, self.bg = list(langs), var, on_change, bg
        self.fixed, self.maxn = fixed, maxn
        self.quick = [q for q in quick if q in self.langs][:maxn]
        if fixed and fixed not in self.quick:
            self.quick.insert(0, fixed)
        self.tabs = tk.Frame(self, bg=hexc(bg))
        self.tabs.pack(side="left")
        self.more = tk.Label(self, text="▾", font=(UI, FS(10)), bg=hexc(bg), fg=hexc(SUB),
                             cursor=HAND, padx=10, pady=8)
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
                           font=(UI, FS(10), "bold" if active else "normal"), cursor=HAND, padx=12, pady=10)
            lbl.pack()
            tk.Frame(cell, height=3, bg=hexc(ACCENT) if active else bg).pack(fill="x")
            lbl.bind("<Button-1>", lambda e, n=name: self.select(n))
            lbl.bind("<Enter>", lambda e, l=lbl: l.configure(bg=hexc(shade(self.bg, -8))))
            lbl.bind("<Leave>", lambda e, l=lbl: l.configure(bg=bg))

    def open_menu(self):
        menu = tk.Menu(self, tearoff=0)
        for name in self.langs:
            menu.add_command(label=("✓  " if name == self.var.get() else "     ") + name,
                             command=lambda n=name: self.select(n))
        menu.tk_popup(self.more.winfo_rootx(), self.more.winfo_rooty() + self.more.winfo_height())


# ------------------------------------------------------------ 主視窗 ----
class App:
    ACTIONS = [
        {"title": "截圖辨識", "desc": f"{HOTKEY_TEXT}　框選螢幕文字", "icon": "camera", "tile": None},
        {"title": "開啟圖片", "desc": "PNG、JPG、HEIC 等圖片檔", "icon": "image",
         "tile": ((255, 236, 220), (240, 120, 40))},
        {"title": "貼上圖片", "desc": "⌘V　貼上圖片或文字", "icon": "paste",
         "tile": ((216, 245, 233), (16, 168, 118))},
    ]

    def __init__(self, root):
        self.root = root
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
        self._fonts = {}

        root.title(APP_TITLE)
        root.configure(bg=hexc(BG_TOP))
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(1120, int(sw * 0.92)), min(800, int(sh * 0.82))  # 預留選單列與 Dock
        geo = self.settings.get("geometry", "")
        m = re.match(r"(\d+)x(\d+)", geo)
        if not m or int(m.group(1)) > sw or int(m.group(2)) > sh * 0.9:
            geo = f"{w}x{h}+{(sw - w) // 2}+{max(30, (sh - h) // 2 - 20)}"
        root.geometry(geo)
        root.minsize(min(900, int(sw * 0.8)), min(600, int(sh * 0.7)))
        self.build_ui()
        root.protocol("WM_DELETE_WINDOW", self.quit)
        root.bind(f"<{MOD}-v>", self.on_paste_key)
        root.bind(f"<{MOD}-o>", lambda e: self.open_image())
        if IS_MAC:
            root.createcommand("tk::mac::Quit", self.quit)  # ⌘Q 也會存設定

        self.hotkey = MacHotkey(self.events) if IS_MAC else None
        self.root.after(400, self.check_permissions)
        self.root.after(100, self.poll_events)

    @staticmethod
    def P(n):
        return int(round(n))

    def font(self, pt, bold=False):
        key = (pt, bold)
        if key not in self._fonts:
            self._fonts[key] = tkfont.Font(family=UI, size=FS(pt), weight="bold" if bold else "normal")
        return self._fonts[key]

    # ---- 設定 ----
    def load_settings(self):
        try:
            with open(SETTINGS_PATH, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def save_settings(self):
        self.settings.update({
            "src": self.src_var.get(), "dst": self.dst_var.get(), "ocr": self.ocr_key,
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
        c = self.canvas = tk.Canvas(self.root, highlightthickness=0, bd=0, bg=hexc(BG_TOP))
        c.pack(fill="both", expand=True)
        self.bg_item = c.create_image(0, 0, anchor="nw")

        self.top_var = tk.BooleanVar(value=self.settings.get("topmost", False))
        self.autocopy_var = tk.BooleanVar(value=self.settings.get("autocopy", False))
        self.merge_var = tk.BooleanVar(value=self.settings.get("merge", True))
        try:
            supported = vision_supported() if IS_MAC else set()
        except Exception:
            supported = set()
        self.ocr_choices = [(n, l) for n, l in OCR_CHOICES if not supported or l[0] in supported] or OCR_CHOICES
        names = [n for n, _ in self.ocr_choices]
        saved = self.settings.get("ocr")
        self.ocr_key = saved if saved in names else names[0]

        commands = [self.start_capture, self.open_image, self.paste_image]
        self.action_hots = [Hot(self, self.render_action(a), cmd) for a, cmd in zip(self.ACTIONS, commands)]
        self.swap_hot = Hot(self, self.render_swap, self.swap_langs, anchor="center")
        self.top_hot = Hot(self, self.render_pill(lambda: "視窗置頂", self.top_var.get),
                           lambda: self.toggle(self.top_var, self.top_hot, self.apply_topmost), anchor="e")
        self.autocopy_hot = Hot(self, self.render_pill(lambda: "辨識後自動複製原文", self.autocopy_var.get),
                                lambda: self.toggle(self.autocopy_var, self.autocopy_hot), anchor="e")
        self.ocr_hot = Hot(self, self.render_pill(lambda: f"辨識語言：{self.ocr_key}", None, "▾"),
                           self.open_ocr_menu, anchor="e")
        self.merge_hot = Hot(self, self.render_pill(lambda: "合併斷行再翻譯", self.merge_var.get),
                             lambda: self.toggle(self.merge_var, self.merge_hot, self.do_translate), anchor="e")
        self.hots = self.action_hots + [self.swap_hot, self.top_hot, self.autocopy_hot, self.ocr_hot, self.merge_hot]

        self.status = tk.StringVar(value=f"按 {HOTKEY_TEXT} 或「截圖辨識」開始框選。")
        self.status_font = self.font(10)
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
                                 self.src_var, self.do_translate, CARD, fixed="自動偵測", maxn=4)
        self.src_tabs.pack(fill="x", padx=6)
        tk.Frame(self.src_frame, bg=hexc(LINE), height=1).pack(fill="x")
        self.thumb_bar = tk.Frame(self.src_frame, bg=hexc(CARD))
        self.thumb_lbl = tk.Label(self.thumb_bar, bg=hexc(CARD), cursor=HAND,
                                  highlightthickness=1, highlightbackground=hexc(LINE))
        self.thumb_lbl.pack(side="left")
        self.thumb_lbl.bind("<Button-1>", lambda e: self.view_image())
        self.thumb_info = tk.Label(self.thumb_bar, bg=hexc(CARD), fg=hexc(SUB), font=(UI, FS(9)), justify="left")
        self.thumb_info.pack(side="left", padx=12)
        foot = tk.Frame(self.src_frame, bg=hexc(CARD))
        foot.pack(side="bottom", fill="x", padx=6, pady=6)
        self.count_lbl = tk.Label(foot, text="", bg=hexc(CARD), fg=hexc(HINT), font=(UI, FS(9)))
        self.count_lbl.pack(side="left", padx=12)
        self.src_copy_btn = IconButton(foot, "❐", "複製", lambda: self.copy(self.src_text, self.src_copy_btn), CARD)
        self.src_copy_btn.pack(side="right")
        IconButton(foot, "↻", "翻譯", self.do_translate, CARD).pack(side="right")
        IconButton(foot, "✕", "清除", self.clear_all, CARD).pack(side="right")
        self.src_text = self.make_text(self.src_frame, CARD)
        self.src_ph = self.add_placeholder(
            self.src_text, f"按 {HOTKEY_TEXT} 框選螢幕上的文字\n也可以開啟圖片、⌘V 貼上圖片，或直接輸入文字")
        self.src_text.bind("<<Modified>>", self.on_src_modified)
        self.src_text.bind(f"<{MOD}-Return>", lambda e: (self.do_translate(), "break")[1])

        # 譯文卡片
        self.dst_frame = tk.Frame(c, bg=hexc(CARD2))
        self.dst_win = c.create_window(0, 0, window=self.dst_frame, anchor="nw")
        self.dst_tabs = LangTabs(self.dst_frame, DST_LANGS, self.settings.get("dst_quick", ["中文(繁體)", "英文", "日文"]),
                                 self.dst_var, self.do_translate, CARD2, maxn=3)
        self.dst_tabs.pack(fill="x", padx=6)
        tk.Frame(self.dst_frame, bg=hexc(LINE), height=1).pack(fill="x")
        foot = tk.Frame(self.dst_frame, bg=hexc(CARD2))
        foot.pack(side="bottom", fill="x", padx=6, pady=6)
        self.detect_lbl = tk.Label(foot, text="", bg=hexc(CARD2), fg=hexc(HINT), font=(UI, FS(9)))
        self.detect_lbl.pack(side="left", padx=12)
        self.dst_copy_btn = IconButton(foot, "❐", "複製", lambda: self.copy(self.dst_text, self.dst_copy_btn), CARD2)
        self.dst_copy_btn.pack(side="right")
        self.dst_text = self.make_text(self.dst_frame, CARD2)
        self.dst_ph = self.add_placeholder(self.dst_text, "翻譯結果")
        self.dst_text.bind("<KeyRelease>", lambda e: self.refresh_placeholders())

        self.apply_topmost()

    def make_text(self, parent, bg):
        text = tk.Text(parent, wrap="word", font=(UI, FS(13)), undo=True, bg=hexc(bg), fg=hexc(INK),
                       relief="flat", borderwidth=0, highlightthickness=0, padx=18, pady=14,
                       spacing1=2, spacing3=3, insertbackground=hexc(ACCENT),
                       selectbackground="#dcd7ff", selectforeground=hexc(INK))
        text.pack(fill="both", expand=True)
        return text

    def add_placeholder(self, text_widget, msg):
        lbl = tk.Label(text_widget, text=msg, bg=text_widget.cget("bg"), fg=hexc(HINT),
                       font=(UI, FS(12)), justify="left", anchor="nw")
        lbl.place(x=18, y=14)
        lbl.bind("<Button-1>", lambda e: text_widget.focus_set())
        text_widget.bind("<Configure>", lambda e: lbl.configure(wraplength=max(e.width - 44, 50)), add="+")
        return lbl

    # ---- 繪製 ----
    def render_pill(self, text_fn, on_fn=None, trailing=None):
        def render(hover):
            on = bool(on_fn and on_fn())
            text = ("✓  " if on else "") + text_fn() + (f"  {trailing}" if trailing else "")
            f = self.font(9.5)
            h, padx = 32, 15
            w = int(f.measure(text) + padx * 2)
            if on:
                fill, border, fg = (238, 236, 255), (214, 208, 255), ACCENT
            else:
                fill, border, fg = (255, 255, 255), (228, 226, 242), SUB
            if hover:
                fill = shade(fill, -9)
            im = shape(w, h, h // 2, fill, border, 1, alpha=240)
            return im, (0, 0, w, h), [(w / 2, h / 2, text, f, hexc(fg), "center")]
        return render

    def render_swap(self, hover):
        D = 46
        sh, pad = soft_shadow(D, D, D // 2, 8, 46)
        img = Image.new("RGBA", sh.size, (0, 0, 0, 0))
        comp(img, sh, 0, 3)
        if hover:
            circ, col = shape(D, D, D // 2, gradient(D, D, GRAD)), "#ffffff"
        else:
            circ, col = shape(D, D, D // 2, (255, 255, 255), LINE, 1), hexc(ACCENT)
        comp(img, circ, pad, pad)
        return img, (pad, pad, D, D), [(D / 2, D / 2, "⇄", self.font(13, True), col, "center")]

    def arrow_circle(self, action, hover):
        D = 36
        if hover:
            fill = gradient(D, D, GRAD) if action["tile"] is None else action["tile"][1]
        else:
            fill = (238, 236, 255) if action["tile"] is None else shade(action["tile"][0], 6)
        return shape(D, D, D // 2, fill)

    def render_action(self, action):
        def render(hover):
            w, h = self.L.get("act_w", 10), self.L.get("act_h", 10)
            im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            if hover:
                im = ring(w, h, 18, (190, 180, 255), 2)
                comp(im, self.arrow_circle(action, True), w - 34 - 18, h / 2 - 18)
                col = "#ffffff"
            else:
                col = hexc(ACCENT if action["tile"] is None else action["tile"][1])
            return im, (0, 0, w, h), [(w - 34, h / 2, "→", self.font(12, True), col, "center")]
        return render

    def draw_card(self, bg, x, y, w, h, r, fill, blur, alpha, fill_alpha=255):
        sh, pad = soft_shadow(w, h, r, blur, alpha)
        comp(bg, sh, x - pad, y - pad + blur * 0.35)
        comp(bg, shape(w, h, r, fill, LINE, 1, alpha=fill_alpha), x, y)

    def render_background(self):
        """只畫圖形（漸層、色塊、卡片、陰影、圖示）；文字另外用 Tk 疊上去。"""
        L = self.L
        W, H, M = L["W"], L["H"], L["M"]
        bg = gradient(W, H, [BG_TOP, BG_BOTTOM], vertical=True).convert("RGBA")

        k = 8
        blob = Image.new("RGBA", (W // k + 1, H // k + 1), (255, 255, 255, 0))
        d = ImageDraw.Draw(blob)
        for cx, cy, r, col in [(0.88, 0.0, 0.26, (196, 206, 255, 150)), (1.02, 0.42, 0.18, (226, 210, 255, 120)),
                               (0.04, 1.0, 0.24, (206, 228, 255, 110)), (0.72, 1.04, 0.22, (255, 218, 236, 110))]:
            X, Y, R = cx * W / k, cy * H / k, r * W / k
            d.ellipse((X - R, Y - R, X + R, Y + R), fill=col)
        blob = blob.filter(ImageFilter.GaussianBlur(W / k * 0.07)).resize((W, H), Image.BICUBIC)
        bg.alpha_composite(blob)

        # 標題「翻譯」下方的弧線
        comp(bg, swoosh(L["title2_w"] + 10, 14, GRAD), L["title2_x"] - 2, L["title_y"] + L["title_h"] * 0.42)

        for i, a in enumerate(self.ACTIONS):
            w, h = L["act_w"], L["act_h"]
            x, y = M + i * (w + L["act_gap"]), L["act_y"]
            self.draw_card(bg, x, y, w, h, 18, CARD, 16, 30)
            T = L["tile"]
            if a["tile"] is None:
                tile, col = shape(T, T, 16, gradient(T, T, GRAD)), (255, 255, 255)
            else:
                tile, col = shape(T, T, 16, a["tile"][0]), a["tile"][1]
            icon = line_icon(a["icon"], int(T * 0.56), col)
            comp(tile, icon, (T - icon.width) / 2, (T - icon.height) / 2)
            comp(bg, tile, x + 16, y + (h - T) / 2)
            comp(bg, self.arrow_circle(a, False), x + w - 34 - 18, y + h / 2 - 18)

        comp(bg, grid_icon(18, GRAD), M, L["head_y"] - 9)
        for key, fill in (("src", CARD), ("dst", CARD2)):
            x, y, w, h = L[key]
            self.draw_card(bg, x, y, w, h, 20, fill, 22, 34)
        sy, sh = L["st_y"], L["st_h"]
        self.draw_card(bg, M, sy, W - 2 * M, sh, 16, CARD, 14, 18, fill_alpha=215)
        comp(bg, sparkle(22, GRAD), M + 16, sy + sh / 2 - 11)
        return bg

    def draw_texts(self):
        """標題、卡片標題等靜態文字（Tk 繪製，Retina 清晰）。"""
        c, L = self.canvas, self.L
        c.delete("deco")
        M, compact = L["M"], L["compact"]

        def T(x, y, text, font, color, anchor="w"):
            return c.create_text(x, y, text=text, font=font, fill=hexc(color), anchor=anchor, tags="deco")

        T(M, 24 if compact else 26, spaced("SCREENSHOT TRANSLATOR"), self.font(7.5, True), CAPTION)
        tf = self.font(22 if compact else 27, True)
        ty = L["title_y"]
        T(M, ty, "截圖", tf, INK)
        T(L["title2_x"], ty, "翻譯", tf, ACCENT)
        sub = "框選螢幕上的文字，立即擷取內容並翻譯"
        if compact:
            T(L["title2_x"] + L["title2_w"] + 18, ty + 3, sub, self.font(10), SUB)
        else:
            T(M, 110, sub, self.font(11), SUB)

        title_f, desc_f = self.font(12.5, True), self.font(9.5)
        for i, a in enumerate(self.ACTIONS):
            w, h = L["act_w"], L["act_h"]
            x, y = M + i * (w + L["act_gap"]), L["act_y"]
            text_x = x + 16 + L["tile"] + 16
            maxw = x + w - 34 - 26 - text_x
            T(text_x, y + h * 0.36, self.fit(a["title"], title_f, maxw), title_f, INK)
            T(text_x, y + h * 0.66, self.fit(a["desc"], desc_f, maxw), desc_f, SUB)

        T(M + 28, L["head_y"], "辨識與翻譯", self.font(13, True), INK)
        T(L["W"] - M, L["head_y"], spaced("FROM SCREEN TO ANY LANGUAGE"), self.font(7.5), CAPTION, "e")

    @staticmethod
    def fit(text, font, maxw):
        if font.measure(text) <= maxw:
            return text
        while text and font.measure(text + "…") > maxw:
            text = text[:-1]
        return text + "…"

    # ---- 版面 ----
    def schedule_layout(self):
        if self.layout_job:
            self.root.after_cancel(self.layout_job)
        self.layout_job = self.root.after(60, self.relayout)

    def relayout(self):
        self.layout_job = None
        c, L = self.canvas, self.L
        W, H = c.winfo_width(), c.winfo_height()
        if W < 200 or H < 200:
            return
        M = 28
        compact = H < 740  # 螢幕較矮時收掉副標、縮小間距
        tf = self.font(22 if compact else 27, True)
        L.update(W=W, H=H, M=M, compact=compact, act_y=92 if compact else 132, act_h=76 if compact else 86,
                 act_gap=16, tile=48 if compact else 52, title_y=56 if compact else 66,
                 title_h=tf.metrics("linespace"), title2_x=M + tf.measure("截圖"), title2_w=tf.measure("翻譯"))
        L["act_w"] = (W - 2 * M - 2 * L["act_gap"]) // 3
        L["head_y"] = L["act_y"] + L["act_h"] + (26 if compact else 32)
        card_y = L["head_y"] + (24 if compact else 26)
        L["st_h"] = 46 if compact else 50
        L["st_y"] = H - (16 if compact else 20) - L["st_h"]
        card_h = L["st_y"] - (14 if compact else 16) - card_y
        gap = 64
        cw = (W - 2 * M - gap) // 2
        L["src"] = (M, card_y, cw, card_h)
        L["dst"] = (W - M - cw, card_y, cw, card_h)

        self.bg_tk = ImageTk.PhotoImage(self.render_background())
        c.itemconfigure(self.bg_item, image=self.bg_tk)
        self.draw_texts()
        inset = 8  # 卡片內元件往內縮，避開圓角
        for win, (x, y, w, h) in ((self.src_win, L["src"]), (self.dst_win, L["dst"])):
            c.coords(win, x + inset, y + inset)
            c.itemconfigure(win, width=w - 2 * inset, height=h - 2 * inset)
        for i, hot in enumerate(self.action_hots):
            hot.place(M + i * (L["act_w"] + L["act_gap"]), L["act_y"])
        self.swap_hot.place(W / 2, card_y + inset + self.src_tabs.winfo_reqheight() / 2)
        self.place_header_pills()
        self.place_status_row()

    def place_header_pills(self):
        L = self.L
        y = 40 if L["compact"] else 52
        x = self.top_hot.place(L["W"] - L["M"], y)
        self.autocopy_hot.place(x - 10, y)

    def place_status_row(self):
        L = self.L
        if "st_y" not in L:
            return
        cy = L["st_y"] + L["st_h"] / 2
        x = self.ocr_hot.place(L["W"] - L["M"] - 10, cy)
        x = self.merge_hot.place(x - 8, cy)
        left = L["M"] + 50
        L["status_max"] = x - 16 - left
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
        self.canvas.configure(cursor=HAND if hot else "")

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

    def set_ocr(self, key):
        self.ocr_key = key
        self.place_status_row()

    def open_ocr_menu(self):
        menu = tk.Menu(self.root, tearoff=0)
        for name, _ in self.ocr_choices:
            menu.add_command(label=("✓  " if name == self.ocr_key else "     ") + name,
                             command=lambda n=name: self.set_ocr(n))
        h = self.ocr_hot
        menu.tk_popup(self.canvas.winfo_rootx() + int(h.x),
                      self.canvas.winfo_rooty() + int(h.y) - menu.winfo_reqheight() - 4)

    # ---- 共用 ----
    def refresh_placeholders(self):
        for text, ph in ((self.src_text, self.src_ph), (self.dst_text, self.dst_ph)):
            if text.get("1.0", "end-1c"):
                ph.place_forget()
            else:
                ph.place(x=18, y=14)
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

    # ---- 權限與事件 ----
    def check_permissions(self):
        if not IS_MAC:
            return
        notes = []
        if screen_permission() is False:
            notes.append("螢幕錄製")
        if self.hotkey and not self.hotkey.ok:
            self.status.set(f"快捷鍵無法啟用（{self.hotkey.error}），請改用「截圖辨識」按鈕。")
            return
        if accessibility_trusted() is False:
            notes.append("輔助使用（背景快捷鍵）")
        if notes:
            self.status.set("請到「系統設定 → 隱私權與安全性」允許：" + "、".join(notes) + "，允許後重新開啟本程式。")

    def poll_events(self):
        try:
            while True:
                kind, *payload = self.events.get_nowait()
                if kind == "capture":
                    self.start_capture()
                elif kind == "captured":
                    self.on_region(payload[0])
                elif kind == "ocr_done":
                    self.on_ocr_done(*payload)
                elif kind == "tr_done":
                    self.on_translate_done(*payload)
                elif kind == "tr_error":
                    if payload[0] == self.tr_seq:
                        self.stop_busy()
                        self.status.set(payload[1])
                elif kind == "error":
                    self.busy = self.selecting = False
                    self.stop_busy()
                    self.show_window()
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

    def on_paste_key(self, e=None):
        try:
            if isinstance(self.root.focus_get(), tk.Text):
                return
        except Exception:
            pass
        self.paste_image()

    def start_capture(self):
        if self.busy or self.selecting:
            return
        if not IS_MAC:
            self.status.set("框選截圖只在 Mac 上可用。")
            return
        if screen_permission() is False:
            request_screen_permission()
            self.status.set("需要「螢幕錄製」權限：請到 系統設定 → 隱私權與安全性 → 螢幕錄製 允許後，重新開啟本程式。")
            return
        self.selecting = True
        self.set_hover(None)
        self.root.withdraw()

        def work():
            try:
                self.events.put(("captured", capture_region()))
            except Exception as e:
                self.events.put(("error", f"截圖失敗：{e}"))
        self.root.after(200, lambda: threading.Thread(target=work, daemon=True).start())

    def on_region(self, img):
        self.selecting = False
        self.show_window()
        if img is None:
            self.status.set("已取消截圖。")
            return
        self.process_image(img)

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        if IS_MAC:
            try:
                from AppKit import NSApplication
                NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            except Exception:
                pass
        self.apply_topmost()

    def open_image(self):
        path = filedialog.askopenfilename(title="選擇圖片", filetypes=[
            ("圖片", "*.png *.jpg *.jpeg *.bmp *.webp *.gif *.tif *.tiff *.heic"), ("所有檔案", "*.*")])
        if not path:
            return
        try:
            if path.lower().endswith(".heic") and IS_MAC:  # Pillow 不認得 HEIC，先用系統 sips 轉 PNG
                tmp = os.path.join(tempfile.gettempdir(), "screen_translate_heic.png")
                subprocess.run(["sips", "-s", "format", "png", path, "--out", tmp], capture_output=True)
                path = tmp
            self.process_image(Image.open(path))
        except Exception as e:
            messagebox.showerror(APP_TITLE, f"無法開啟圖片：{e}")

    def paste_image(self):
        try:
            data = ImageGrab.grabclipboard()
        except Exception:
            data = None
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
            self.status.set("剪貼簿裡沒有圖片（可先用 ⌘⌃⇧4 截圖到剪貼簿）。")

    def view_image(self):
        if self.current_img is None:
            return
        win = tk.Toplevel(self.root)
        win.title("原始截圖")
        win.configure(bg=hexc(BG_TOP))
        win.attributes("-topmost", True)
        img = self.current_img.copy()
        img.thumbnail((int(win.winfo_screenwidth() * 0.85), int(win.winfo_screenheight() * 0.8)))
        self.view_tk = ImageTk.PhotoImage(img)
        tk.Label(win, image=self.view_tk, bg=hexc(BG_TOP)).pack(padx=12, pady=12)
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
        thumb.thumbnail((180, 64))
        self.thumb_tk = ImageTk.PhotoImage(thumb)
        self.thumb_lbl.configure(image=self.thumb_tk)
        self.thumb_info.configure(text=f"{img.width} × {img.height} px\n點縮圖可放大檢視")
        self.thumb_bar.pack(fill="x", padx=18, pady=(14, 0), before=self.src_text)
        self.set_text(self.src_text, "")
        self.set_text(self.dst_text, "")
        self.detect_lbl.configure(text="")
        self.start_busy("文字辨識中")
        langs = dict(self.ocr_choices).get(self.ocr_key)

        def work():
            try:
                self.events.put(("ocr_done", run_ocr(img, langs)))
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
        if self.autocopy_var.get() and self.current_img is not None:
            self.status.set(f"完成，原文已複製。按 {HOTKEY_TEXT} 可再次截圖。")
        else:
            self.status.set(f"完成。按 {HOTKEY_TEXT} 可再次截圖。")

    def quit(self):
        self.save_settings()
        self.root.destroy()


# ------------------------------------------------------------ 檢測 ----
def _test_font(size):
    for path in ("/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/Supplemental/Arial.ttf",
                 "/Library/Fonts/Arial.ttf", r"C:\Windows\Fonts\arial.ttf"):
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def selftest():
    """bash run_mac.sh --selftest：逐項檢查，結果印在終端機。"""
    ok = lambda b: "✅" if b else ("⚠️ 無法判斷" if b is None else "❌")
    print(f"=== 截圖翻譯 Mac 版 v{APP_VERSION} 自我檢測 ===")
    print(f"Python {sys.version.split()[0]}｜macOS {platform.mac_ver()[0] or '-'}｜架構 {platform.machine()}")
    try:
        r = tk.Tk()
        r.withdraw()
        patch = r.call("info", "patchlevel")
        r.destroy()
        print(f"{ok(tk.TkVersion >= 8.6)} Tk {patch}（需要 8.6 以上）")
    except Exception as e:
        print(f"❌ Tk 無法啟動：{e}")
    try:
        langs = sorted(vision_supported())
        print(f"✅ Vision 可辨識語言：{', '.join(langs)}")
    except Exception as e:
        print(f"❌ Vision 載入失敗：{e}")
    img = Image.new("RGB", (760, 110), "white")
    ImageDraw.Draw(img).text((20, 30), "Hello world, this is a test.", fill="black", font=_test_font(44))
    text = "Hello world, this is a test."
    try:
        text = run_ocr(img, ["en-US"])
        print(f"{ok(bool(text.strip()))} 文字辨識：{text!r}")
    except Exception as e:
        print(f"❌ 文字辨識失敗：{e}")
    try:
        print(f"✅ 翻譯：{translate(text, 'auto', 'zh-TW')[0]}")
    except Exception as e:
        print(f"❌ 翻譯失敗：{e}")
    try:
        r = tk.Tk()
        r.withdraw()
        app = App(r)
        app.canvas.winfo_width = lambda: 1120
        app.canvas.winfo_height = lambda: 780
        app.relayout()
        r.destroy()
        print("✅ 介面建立與版面繪製")
    except Exception as e:
        print(f"❌ 介面建立失敗：{e!r}")
    print(f"{ok(screen_permission())} 螢幕錄製權限（截圖需要）")
    print(f"{ok(accessibility_trusted())} 輔助使用權限（視窗在背景時 ⌘⇧1 需要）")
    print("※ 權限是給「終端機」或「ScreenTranslate.app」，允許後要重新開啟該程式才生效。")


def main():
    if "--selftest" in sys.argv:
        selftest()
        return
    # 只允許執行一份（.app 由系統保證；用終端機執行時用檔案鎖）
    lock = None
    if IS_MAC:
        import fcntl
        os.makedirs(DATA_DIR, exist_ok=True)
        lock = open(os.path.join(DATA_DIR, ".lock"), "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("截圖翻譯已經在執行中。")
            return
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
