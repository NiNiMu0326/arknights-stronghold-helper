# -*- coding: utf-8 -*-
"""Multi-theme UI engine for Arknights Stronghold Protocol Lineup Planner.

All 3 official Stronghold Protocol in-game skin themes (100% procedural QPainter + QSS,
zero copyrighted game bitmap dependencies, instant live hot-swap):
  - "closure":  「全能的」可露希尔 — Y2K Retro OS Desktop (deep indigo 22px cyan grid,
                royal-blue OS titlebars, Win9x blue/pink/cyan beveled square buttons,
                aqua-cyan glossy gel pills, folder tabs, light-faced cards + sparkles).
  - "ursus":    乌萨斯齐心团 — Soviet Constructivist Poster (warm espresso radial sunbeams,
                rust-red #d64828 slogan banners & 3px borders, Cyrillic УРСУС badge,
                7px slanted parallelograms, chamfered poster panels, riveted metal popovers,
                cream-parchment & sage-mint accents).
  - "terminal": 卫戍协议终端 — Authentic Mint-Green Charcoal Tactical HUD (#0b0c0d charcoal,
                glowing mint #22e3b2 accents, weathered tactical header bars with [ ][///]
                Rhodes stamps, crisp 2px HUD borders, segmented mint progress bars).
"""
import math
import os
import re
import sys

from PyQt5 import QtCore, QtGui, QtWidgets

SPACE = 8

THEME_ORDER = ("closure", "ursus", "terminal")
THEME_NAMES = {
    "closure": "「全能的」可露希尔",
    "ursus": "乌萨斯齐心团",
    "terminal": "卫戍协议终端",
}
DEFAULT_THEME = "closure"

# ---- Theme Token Palettes ----------------------------------------------------
THEMES = {
    "terminal": {
        # Authentic Stronghold Protocol Terminal (charcoal + mint #22e3b2)
        "bg_canvas": "#0b0c0d",
        "bg_panel": "#131416",
        "bg_panel_alt": "#1b1d20",       # Opaque hover card / menu base
        "bg_well": "#101214",
        "bg_surface": "#1b1d20",
        "bg_surface_hover": "#24272a",
        "bg_surface_active": "#13312a",  # Mint-washed active surface
        "bg_amber_tint": "#2c220a",
        "bg_emerald_tint": "#0d2e26",
        "bg_danger_tint": "#311518",
        # Typography
        "text_primary": "#ecedee",
        "text_bright": "#ffffff",
        "text_secondary": "#b4b8bc",
        "text_dim": "#7d8287",
        # Borders
        "border_subtle": "#222528",
        "border_default": "#303438",
        "border_hover": "#5a6066",
        "border_accent": "#22e3b2",      # Glowing mint accent border
        "border_amber": "#f3b322",
        "border_amber_dim": "#664d14",
        "border_danger": "#e5484d",
        "border_online": "#22e3b2",
        # Accents
        "accent_cyan": "#22e3b2",        # Mint green primary
        "accent_cyan_bright": "#5ef5cf",
        "accent_cyan_dim": "#10a982",
        "accent_amber": "#f3b322",
        "accent_danger": "#e5484d",
        "accent_online": "#22e3b2",
        "accent_pink": "#ff8a9a",
        "accent_ink": "#06231b",         # Dark mint-black text on mint pills
        # Extra theme-specific chrome tokens
        "head_top": "#2a2d31",
        "head_bottom": "#202326",
        "win_title_a": "#2a2d31",
        "win_title_b": "#202326",
        "win_title_c": "#1b1d20",
        "win_edge": "#303438",
        "win_frame": "#22e3b2",
        "win_drop": "#000000",
        "win_btn": "#24272a",
        "win_cyan": "#22e3b2",
        "win_ink": "#b4b8bc",
        "rust": "#e5484d",
        "rust_hi": "#ff6166",
        "cream": "#ecedee",
        "cream_ink": "#0b0c0d",
        "card_name_bg": "#152622",
        "card_name_fg": "#ecedee",
        "titlebar_bg": "#111315",
        "titlebar_fg": "#ecedee",
        "titlebar_border": "#22e3b2",
        "radius_none": 0,
        "radius_xs": 2,
        "anim_ms": 160,
    },
    "ursus": {
        # Soviet Constructivist Poster (warm espresso + rust-red #d64828 + cream #f0e4c8 + sage-mint #a8d6c4)
        "bg_canvas": "#110d0b",
        "bg_panel": "#191411",
        "bg_panel_alt": "#231c18",       # Opaque metal-plate hover / menu base
        "bg_well": "#15100d",
        "bg_surface": "#231c18",
        "bg_surface_hover": "#312822",
        "bg_surface_active": "#3b231b",  # Warm rust-tinted selection
        "bg_amber_tint": "#33220c",
        "bg_emerald_tint": "#1f2e28",
        "bg_danger_tint": "#3f1713",
        # Typography (warm parchment cream)
        "text_primary": "#efe7d6",
        "text_bright": "#fffaf0",
        "text_secondary": "#c4b8a4",
        "text_dim": "#8d8273",
        # Borders
        "border_subtle": "#271f1a",
        "border_default": "#3e342c",
        "border_hover": "#6e5f52",
        "border_accent": "#d64828",      # Rust-red constructivist accent
        "border_amber": "#f0a32a",
        "border_amber_dim": "#6e4c19",
        "border_danger": "#d9483a",
        "border_online": "#a8d6c4",
        # Accents
        "accent_cyan": "#a8d6c4",        # Pale sage-mint secondary accent
        "accent_cyan_bright": "#d4f0e4",
        "accent_cyan_dim": "#6f9c8c",
        "accent_amber": "#f0a32a",       # Warm Soviet gold
        "accent_danger": "#d9483a",
        "accent_online": "#a8d6c4",
        "accent_pink": "#ed5528",        # Rust-orange highlight
        "accent_ink": "#12201b",
        # Ursus chrome tokens
        "head_top": "#3a2a22",
        "head_bottom": "#2a1f1a",
        "win_title_a": "#2a221d",
        "win_title_b": "#201915",
        "win_title_c": "#17120f",
        "win_edge": "#d64828",
        "win_frame": "#d64828",
        "win_drop": "#090605",
        "win_btn": "#312822",
        "win_cyan": "#a8d6c4",
        "win_ink": "#f0e4c8",
        "rust": "#d64828",
        "rust_hi": "#ed5528",
        "cream": "#f0e4c8",
        "cream_ink": "#2a211b",
        "card_name_bg": "#3e4b4e",       # Slanted dark teal-slate nameplate
        "card_name_fg": "#f2ece0",
        "titlebar_bg": "#241c18",
        "titlebar_fg": "#f0e4c8",
        "titlebar_border": "#d64828",
        "radius_none": 0,
        "radius_xs": 0,
        "anim_ms": 160,
    },
    "closure": {
        # Y2K Retro OS Desktop (deep indigo + royal blue + electric cyan + hot pink)
        "bg_canvas": "#0a0b1a",
        "bg_panel": "#10122a",
        "bg_panel_alt": "#191b3a",
        "bg_well": "#10122a",
        "bg_surface": "#191b3a",
        "bg_surface_hover": "#252950",
        "bg_surface_active": "#2e3360",
        "bg_amber_tint": "#2d1f0a",
        "bg_emerald_tint": "#072b38",
        "bg_danger_tint": "#3b112c",
        # Typography
        "text_primary": "#eef0ff",
        "text_bright": "#ffffff",
        "text_secondary": "#b8bce0",
        "text_dim": "#7c82b4",
        # Borders
        "border_subtle": "#1a1d3c",
        "border_default": "#2c3160",
        "border_hover": "#5a62a0",
        "border_accent": "#3a40e8",
        "border_amber": "#f3b322",
        "border_amber_dim": "#6b501a",
        "border_danger": "#f0476a",
        "border_online": "#00e8f8",
        # Accents
        "accent_cyan": "#00e8f8",
        "accent_cyan_bright": "#7ff6ff",
        "accent_cyan_dim": "#00a6c8",
        "accent_amber": "#f3b322",
        "accent_danger": "#f0476a",
        "accent_online": "#00e8f8",
        "accent_pink": "#ff3da8",
        "accent_ink": "#031c24",
        # Closure chrome tokens
        "head_top": "#2c32e6",
        "head_bottom": "#1b1fa0",
        "win_title_a": "#2c32e6",
        "win_title_b": "#1b1fa0",
        "win_title_c": "#2a1d7a",
        "win_edge": "#3a40e8",
        "win_frame": "#252dd5",
        "win_drop": "#7c1a64",
        "win_btn": "#1a1d8f",
        "win_cyan": "#2ee6ff",
        "win_ink": "#c9ccff",
        "rust": "#ff3da8",
        "rust_hi": "#ff6ec0",
        "cream": "#eef0ff",
        "cream_ink": "#0a0b1a",
        "card_name_bg": "#f0f2ff",
        "card_name_fg": "#1a1c3a",
        "titlebar_bg": "#1e23b8",
        "titlebar_fg": "#eef0ff",
        "titlebar_border": "#3a40e8",
        "radius_none": 0,
        "radius_xs": 6,
        "anim_ms": 160,
    },
}

# Authentic Stronghold Protocol chess tier colors (shared across all 3 official skins)
_CHESS_TIERS = {
    1: "#8c9094",   # T1 Cool Gray
    2: "#e4e6e8",   # T2 Silver White
    3: "#27d6a0",   # T3 Mint Emerald
    4: "#22b0e3",   # T4 Sky Cyan
    5: "#f2c315",   # T5 Bright Gold
    6: "#f27a12",   # T6 Blaze Orange
}

TIER_PALETTES = {
    "terminal": dict(_CHESS_TIERS),
    "ursus": dict(_CHESS_TIERS),
    "closure": dict(_CHESS_TIERS),
}

_CURRENT_THEME = DEFAULT_THEME
TOKENS = dict(THEMES[_CURRENT_THEME])
TIER_COLORS = dict(TIER_PALETTES[_CURRENT_THEME])


def is_closure():
    return _CURRENT_THEME == "closure"


def is_ursus():
    return _CURRENT_THEME == "ursus"


def is_terminal():
    return _CURRENT_THEME == "terminal"


def normalize_theme(theme_id):
    t = str(theme_id or "").strip().lower()
    return t if t in THEMES else DEFAULT_THEME


def set_theme(theme_id):
    """Switch active theme in-place (updates TOKENS & TIER_COLORS)."""
    global _CURRENT_THEME
    tid = normalize_theme(theme_id)
    _CURRENT_THEME = tid
    TOKENS.clear()
    TOKENS.update(THEMES[tid])
    TIER_COLORS.clear()
    TIER_COLORS.update(TIER_PALETTES[tid])
    return tid


# ---- Native Windows Title Bar & Border Theme Sync (Win11 DWM / Win10 Dark) ---
def _hex_to_colorref(hex_str):
    s = str(hex_str or "").strip().lstrip("#")
    if len(s) != 6:
        return 0
    r = int(s[0:2], 16)
    g = int(s[2:4], 16)
    b = int(s[4:6], 16)
    return (b << 16) | (g << 8) | r


def apply_window_chrome_theme(widget):
    """Sync native Windows 11/10 titlebar background, caption text, and window border to active theme."""
    if sys.platform != "win32" or widget is None:
        return False
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return False
        import ctypes
        from ctypes import wintypes

        dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        dwmapi.DwmSetWindowAttribute.argtypes = [
            wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
        ]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long

        # Enable dark mode titlebar buttons (minimize/maximize/close stay bright white)
        dark = ctypes.c_int(1)
        hr_dark = dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        if hr_dark != 0:
            dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(dark), ctypes.sizeof(dark))

        # Windows 11 (Build >= 22000): exact caption bg, text fg, and 1px outer border color
        bg_val = wintypes.DWORD(_hex_to_colorref(TOKENS.get("titlebar_bg", TOKENS["bg_canvas"])))
        fg_val = wintypes.DWORD(_hex_to_colorref(TOKENS.get("titlebar_fg", TOKENS["text_bright"])))
        bd_val = wintypes.DWORD(_hex_to_colorref(TOKENS.get("titlebar_border", TOKENS["border_accent"])))
        hr_cap = dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(bg_val), ctypes.sizeof(bg_val))
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(fg_val), ctypes.sizeof(fg_val))
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(bd_val), ctypes.sizeof(bd_val))
        return hr_cap == 0
    except Exception:
        return False


# ---- Fonts -------------------------------------------------------------------
FONT_SANS = "Noto Sans SC"
FONT_SANS_MEDIUM = "Noto Sans SC Medium"
FONT_SANS_FALLBACK = "Microsoft YaHei UI"
FONT_CONDENSED = "Bahnschrift Condensed"
FONT_TECH = "Bahnschrift"
FONT_MONO = "Consolas"
FONT_PIXEL = "Consolas"

_WIN_FONTS = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
_FONT_CANDIDATES = [
    os.path.join(_WIN_FONTS, "NotoSansSC-VF.ttf"),
    os.path.join(_WIN_FONTS, "bahnschrift.ttf"),
    os.path.join(_WIN_FONTS, "consola.ttf"),
]
_fonts_ready = False


def ensure_fonts():
    """Register fonts for live and offscreen Qt rendering with crisp CJK fallback."""
    global _fonts_ready, FONT_SANS, FONT_SANS_MEDIUM, FONT_CONDENSED, FONT_TECH, FONT_MONO, FONT_PIXEL
    if _fonts_ready:
        return
    _fonts_ready = True
    for path in _FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                QtGui.QFontDatabase.addApplicationFont(path)
            except Exception:
                pass
    try:
        fams = set(QtGui.QFontDatabase().families())
    except Exception:
        fams = set()

    for cand in ("Noto Sans SC", "Microsoft YaHei UI", "Microsoft YaHei", "SimHei", "SimSun"):
        if cand in fams:
            FONT_SANS = cand
            break
    if "Noto Sans SC Medium" in fams and FONT_SANS == "Noto Sans SC":
        FONT_SANS_MEDIUM = "Noto Sans SC Medium"
    else:
        FONT_SANS_MEDIUM = FONT_SANS

    for cand in ("Bahnschrift SemiBold Condensed", "Bahnschrift Condensed", "Bahnschrift", "Consolas"):
        if cand in fams:
            FONT_CONDENSED = cand
            break
    for cand in ("Bahnschrift", "Segoe UI", FONT_SANS):
        if cand in fams:
            FONT_TECH = cand
            break
    for cand in ("Cascadia Mono", "JetBrains Mono", "Consolas", "Bahnschrift"):
        if cand in fams:
            FONT_MONO = cand
            break
    for cand in ("Fusion Pixel 12px Proportional latin", "Cascadia Mono", "Consolas", "Courier New"):
        if cand in fams:
            FONT_PIXEL = cand
            break

    # Ensure Latin-only UI/numeric fonts cleanly fall back to Noto Sans SC / YaHei (never SimSun)
    cjk_chain = [FONT_SANS, FONT_SANS_FALLBACK]
    for latin_fam in {
        FONT_CONDENSED, FONT_TECH, FONT_MONO, FONT_PIXEL,
        "Bahnschrift", "Bahnschrift Light", "Bahnschrift Condensed",
        "Bahnschrift SemiBold Condensed", "Consolas", "Cascadia Mono",
    }:
        try:
            QtGui.QFont.insertSubstitutions(latin_fam, cjk_chain)
        except Exception:
            pass


# ---- 全局字号缩放（UI_SCALE）-----------------------------------------------
# 界面里所有字号都写成"设计尺寸 × UI_SCALE"，不要写死最终 px。系数由 planner_app 在启动时
# 用显示器分辨率 + 上次窗口宽度算一次（见 compute_ui_scale）。夹在 0.90~1.25（保守区间）：
# 界面里还有大量写死的固定高度（按钮 24~30px），字放大过头就会把文字裁掉；而"随窗口无限放大字体"
# 对密集界面也不是好事——大窗口应该显示更多内容，不是更胖的字。
UI_SCALE = 1.0
UI_SCALE_MIN = 0.90
UI_SCALE_MAX = 1.25
FONT_PX_BOOST = 2            # 全局字体基准整体放大 +2px


_QSS_CACHE = {}
_FONT_CACHE = {}


def set_ui_scale(v):
    global UI_SCALE
    try:
        UI_SCALE = max(UI_SCALE_MIN, min(UI_SCALE_MAX, float(v)))
    except Exception:
        UI_SCALE = 1.0
    _QSS_CACHE.clear()
    _FONT_CACHE.clear()
    return UI_SCALE


def ui_scale():
    return UI_SCALE


def scale_px(px):
    """设计尺寸 -> 实际像素尺寸（下限 7px）。"""
    try:
        return max(7, int(round(float(px) * UI_SCALE)))
    except Exception:
        return max(7, int(px or 7))


def font_px(px):
    """字体设计尺寸 -> 实际像素尺寸（含全局 +2px 放大与 UI_SCALE 缩放）。"""
    try:
        return max(9, int(round((float(px) + FONT_PX_BOOST) * UI_SCALE)))
    except Exception:
        return max(9, int((px or 9) + FONT_PX_BOOST))


def qss_px(px):
    """内联样式表用的字号片段（`font-size: Npx;`），统一走 font_px()。"""
    return "font-size:%dpx;" % font_px(px)


def current_theme():
    """当前主题 id（给"按主题分别缓存"的贴图缓存当 key 用）。"""
    return _CURRENT_THEME


_QSS_FONT_RE = re.compile(r"font-size:\s*([0-9.]+)px")


def scale_qss(qss):
    """把 QSS 里所有 font-size: Npx 应用全局 +2px 与 UI_SCALE 缩放。"""
    if not qss:
        return qss
    if FONT_PX_BOOST == 0 and abs(UI_SCALE - 1.0) < 1e-3:
        return qss
    return _QSS_FONT_RE.sub(
        lambda m: "font-size: %dpx" % font_px(float(m.group(1))), qss)


_scale_qss = scale_qss


def build_stylesheet():
    """主题 QSS（字号已按全局 +2px 与 UI_SCALE 缩放，按主题与缩放缓存避免反复正则替换）。"""
    key = (_CURRENT_THEME, round(UI_SCALE, 3), FONT_PX_BOOST, FONT_SANS, FONT_CONDENSED)
    cached = _QSS_CACHE.get(key)
    if cached is not None:
        return cached
    out = scale_qss(_build_stylesheet_raw())
    if len(_QSS_CACHE) > 12:
        _QSS_CACHE.clear()
    _QSS_CACHE[key] = out
    return out


def sans_font(px, bold=False, italic=False):
    px = int(px)                 # 设计尺寸（只用来挑字重/字形）
    bold = bool(bold)
    italic = bool(italic)
    key = ("sans", px, bold, italic, FONT_SANS, FONT_SANS_MEDIUM, round(UI_SCALE, 3), FONT_PX_BOOST)
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    fpx = font_px(px)            # 真正落到字体上的像素尺寸（含全局 +2px 与 UI_SCALE）
    if bold and px <= 15 and FONT_SANS_MEDIUM != FONT_SANS:
        f = QtGui.QFont(FONT_SANS_MEDIUM)
        f.setWeight(QtGui.QFont.Normal)
    else:
        f = QtGui.QFont(FONT_SANS)
        f.setWeight(QtGui.QFont.DemiBold if (bold and FONT_SANS == "Noto Sans SC" and px <= 16)
                    else (QtGui.QFont.Bold if bold else QtGui.QFont.Normal))
    f.setPixelSize(fpx)
    f.setItalic(italic)
    f.setStyleStrategy(QtGui.QFont.PreferAntialias)
    if len(_FONT_CACHE) > 256:
        _FONT_CACHE.clear()
    _FONT_CACHE[key] = f
    return f


def condensed_font(px, bold=True, tracking=0.0, light=False, italic=False):
    px = int(px)
    bold = bool(bold)
    light = bool(light)
    italic = bool(italic)
    tr = float(tracking or 0.0)
    key = ("cond", px, bold, tr, light, italic, FONT_CONDENSED, FONT_TECH, round(UI_SCALE, 3), FONT_PX_BOOST)
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    fam = "Bahnschrift Light" if (light and FONT_TECH == "Bahnschrift") else FONT_CONDENSED
    f = QtGui.QFont(fam)
    f.setPixelSize(font_px(px))
    if light:
        f.setWeight(QtGui.QFont.Light)
    else:
        f.setBold(bold)
    f.setItalic(italic)
    f.setStyleStrategy(QtGui.QFont.PreferAntialias)
    if tr:
        f.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, tr)
    if len(_FONT_CACHE) > 256:
        _FONT_CACHE.clear()
    _FONT_CACHE[key] = f
    return f


def pixel_font(px=13, bold=True, tracking=0.5):
    px = int(px)
    bold = bool(bold)
    tr = float(tracking or 0.0)
    key = ("pix", px, bold, tr, FONT_PIXEL, round(UI_SCALE, 3), FONT_PX_BOOST)
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    f = QtGui.QFont(FONT_PIXEL)
    f.setPixelSize(font_px(px))
    f.setBold(bold)
    f.setStyleStrategy(QtGui.QFont.PreferAntialias)
    if tr:
        f.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, tr)
    if len(_FONT_CACHE) > 256:
        _FONT_CACHE.clear()
    _FONT_CACHE[key] = f
    return f


class _NoFocusRectStyle(QtWidgets.QProxyStyle):
    """全局抑制按钮/复选框/下拉框点击后在文字周围绘制的虚线焦点框。"""

    def drawPrimitive(self, element, option, painter, widget=None):
        if element == QtWidgets.QStyle.PE_FrameFocusRect:
            if widget is None or isinstance(widget, (
                QtWidgets.QAbstractButton, QtWidgets.QComboBox, QtWidgets.QAbstractItemView
            )):
                return
        super().drawPrimitive(element, option, painter, widget)


def apply_palette():
    """Apply active theme palette across Qt widgets and dialogs."""
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    if not isinstance(app.style(), _NoFocusRectStyle):
        try:
            app.setStyle(_NoFocusRectStyle(app.style()))
        except Exception:
            pass
    pal = app.palette()
    pal.setColor(QtGui.QPalette.Window, QtGui.QColor(TOKENS["bg_canvas"]))
    pal.setColor(QtGui.QPalette.Base, QtGui.QColor(TOKENS["bg_well"]))
    pal.setColor(QtGui.QPalette.AlternateBase, QtGui.QColor(TOKENS["bg_panel"]))
    pal.setColor(QtGui.QPalette.WindowText, QtGui.QColor(TOKENS["text_primary"]))
    pal.setColor(QtGui.QPalette.Text, QtGui.QColor(TOKENS["text_primary"]))
    pal.setColor(QtGui.QPalette.PlaceholderText, QtGui.QColor(TOKENS["text_dim"]))
    pal.setColor(QtGui.QPalette.Button, QtGui.QColor(TOKENS["bg_surface"]))
    pal.setColor(QtGui.QPalette.ButtonText, QtGui.QColor(TOKENS["text_primary"]))
    pal.setColor(QtGui.QPalette.Highlight, QtGui.QColor(TOKENS["bg_surface_active"]))
    pal.setColor(QtGui.QPalette.HighlightedText, QtGui.QColor(TOKENS["text_bright"]))
    pal.setColor(QtGui.QPalette.ToolTipBase, QtGui.QColor(TOKENS["bg_panel_alt"]))
    pal.setColor(QtGui.QPalette.ToolTipText, QtGui.QColor(TOKENS["text_primary"]))
    pal.setColor(QtGui.QPalette.Disabled, QtGui.QPalette.ButtonText, QtGui.QColor(TOKENS["text_dim"]))
    pal.setColor(QtGui.QPalette.Disabled, QtGui.QPalette.Text, QtGui.QColor(TOKENS["text_dim"]))
    app.setPalette(pal)


class _LineEditArrowNavFilter(QtCore.QObject):
    """全局事件过滤器：所有 QLineEdit 按 ↑ 光标到开头、按 ↓ 光标到末尾。

    QLineEdit 原生对单行 ↑/↓ 不做事（被忽略后会向上冒泡，可能触发对话框默认按钮或焦点切换）。
    这里统一拦截：↑ = home，↓ = end；按住 Shift 时保持「选中到首/尾」的语义。
    排除 QSpinBox / QDoubleSpinBox / QComboBox 内部的编辑框（它们的上下键用于调值或切项），
    带 Ctrl / Alt / Meta 修饰键时也不拦截，保留原生行为。
    """

    _EXCLUDED_PARENTS = (QtWidgets.QAbstractSpinBox, QtWidgets.QComboBox)

    def eventFilter(self, obj, ev):  # noqa: N802
        if ev.type() == QtCore.QEvent.KeyPress and isinstance(obj, QtWidgets.QLineEdit):
            key = ev.key()
            if key in (QtCore.Qt.Key_Up, QtCore.Qt.Key_Down):
                if not isinstance(obj.parentWidget(), self._EXCLUDED_PARENTS):
                    mods = ev.modifiers()
                    if not (mods & (QtCore.Qt.ControlModifier | QtCore.Qt.AltModifier | QtCore.Qt.MetaModifier)):
                        mark = bool(mods & QtCore.Qt.ShiftModifier)
                        if key == QtCore.Qt.Key_Up:
                            obj.home(mark)
                        else:
                            obj.end(mark)
                        return True
        return False


def install_line_edit_arrow_nav(app=None):
    """给 QApplication 安装一次「输入框 ↑ 到开头 / ↓ 到末尾」过滤器（重复调用安全）。"""
    if app is None:
        app = QtWidgets.QApplication.instance()
    if app is None:
        return None
    flt = getattr(app, "_line_edit_arrow_nav_filter", None)
    if flt is None:
        flt = _LineEditArrowNavFilter(app)
        app._line_edit_arrow_nav_filter = flt
        app.installEventFilter(flt)
    return flt


# ---- Color & Geometry Primitives ---------------------------------------------
def lerp_color(c1, c2, t):
    t = max(0.0, min(1.0, float(t)))
    return QtGui.QColor(
        int(round(c1.red() + (c2.red() - c1.red()) * t)),
        int(round(c1.green() + (c2.green() - c1.green()) * t)),
        int(round(c1.blue() + (c2.blue() - c1.blue()) * t)),
        int(round(c1.alpha() + (c2.alpha() - c1.alpha()) * t)),
    )


def chamfer_path(rect, tl=0.0, tr=0.0, br=0.0, bl=0.0):
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    r, b = x + w, y + h
    path = QtGui.QPainterPath()
    path.moveTo(x + tl, y)
    path.lineTo(r - tr, y)
    if tr > 0:
        path.lineTo(r, y + tr)
    path.lineTo(r, b - br)
    if br > 0:
        path.lineTo(r - br, b)
    path.lineTo(x + bl, b)
    if bl > 0:
        path.lineTo(x, b - bl)
    path.lineTo(x, y + tl)
    if tl > 0:
        path.lineTo(x + tl, y)
    path.closeSubpath()
    return path


def draw_diagonal_stripes(painter, rect, color, spacing=10, stripe_w=4, clip_path=None):
    painter.save()
    if clip_path is not None:
        painter.setClipPath(clip_path)
    else:
        painter.setClipRect(rect)
    pen = QtGui.QPen(QtGui.QColor(color), float(stripe_w))
    pen.setCapStyle(QtCore.Qt.FlatCap)
    painter.setPen(pen)
    h = rect.height()
    x = rect.left() - h - spacing
    x1 = rect.right() + h + spacing
    while x <= x1:
        painter.drawLine(QtCore.QPointF(x, rect.bottom() + 2),
                         QtCore.QPointF(x + h + 4, rect.top() - 2))
        x += spacing
    painter.restore()


def draw_sparkle(painter, cx, cy, radius, color, tilt_deg=-10.0):
    """Draw a crisp 4-point Closure Y2K sparkle star with smooth concave curves."""
    painter.save()
    painter.translate(float(cx), float(cy))
    if tilt_deg:
        painter.rotate(float(tilt_deg))
    r = float(radius)
    c = r * 0.24
    path = QtGui.QPainterPath()
    path.moveTo(0.0, -r)
    path.quadTo(c, -c, r, 0.0)
    path.quadTo(c, c, 0.0, r)
    path.quadTo(-c, c, -r, 0.0)
    path.quadTo(-c, -c, 0.0, -r)
    path.closeSubpath()
    painter.setPen(QtCore.Qt.NoPen)
    painter.setBrush(QtGui.QColor(color))
    painter.drawPath(path)
    painter.restore()


def draw_bevel_square(painter, rect, bg_hex, glyph=None, glyph_color="#c9ccff"):
    """Draw a sharp Win9x-style beveled square chrome button (Closure motif)."""
    painter.save()
    r = QtCore.QRectF(rect)
    painter.setPen(QtCore.Qt.NoPen)
    painter.setBrush(QtGui.QColor(bg_hex))
    painter.drawRect(r)
    painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 110), 1.0))
    painter.drawLine(r.topLeft() + QtCore.QPointF(0.5, 0.5), r.topRight() + QtCore.QPointF(-0.5, 0.5))
    painter.drawLine(r.topLeft() + QtCore.QPointF(0.5, 0.5), r.bottomLeft() + QtCore.QPointF(0.5, -0.5))
    painter.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 145), 1.0))
    painter.drawLine(r.bottomLeft() + QtCore.QPointF(0.5, -0.5), r.bottomRight() + QtCore.QPointF(-0.5, -0.5))
    painter.drawLine(r.topRight() + QtCore.QPointF(-0.5, 0.5), r.bottomRight() + QtCore.QPointF(-0.5, -0.5))
    if glyph:
        painter.setFont(pixel_font(max(8, int(r.height() * 0.68)), bold=True, tracking=0.0))
        painter.setPen(QtGui.QColor(glyph_color))
        painter.drawText(r, QtCore.Qt.AlignCenter, glyph)
    painter.restore()


def draw_rivet(painter, cx, cy, r=2.6):
    """Draw an industrial circular metal rivet (Ursus motif)."""
    painter.save()
    painter.setPen(QtGui.QPen(QtGui.QColor("#140f0c"), 1.0))
    painter.setBrush(QtGui.QColor("#6e5f52"))
    painter.drawEllipse(QtCore.QPointF(float(cx), float(cy)), float(r), float(r))
    painter.setPen(QtCore.Qt.NoPen)
    painter.setBrush(QtGui.QColor("#b8a898"))
    painter.drawEllipse(QtCore.QPointF(float(cx) - 0.7, float(cy) - 0.7), float(r) * 0.38, float(r) * 0.38)
    painter.restore()


def draw_ursus_chevrons(painter, right_x, cy, count=4, color="#6e5f52"):
    """Draw a row of constructivist angled chevrons (>>>>) on Ursus section headers."""
    painter.save()
    pen = QtGui.QPen(QtGui.QColor(color), 1.7)
    pen.setCapStyle(QtCore.Qt.SquareCap)
    pen.setJoinStyle(QtCore.Qt.MiterJoin)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.NoBrush)
    step = 7.5
    for i in range(count):
        x = right_x - (count - 1 - i) * step
        c = QtGui.QColor(TOKENS["rust_hi"] if i == count - 1 else color)
        pen.setColor(c)
        painter.setPen(pen)
        path = QtGui.QPainterPath()
        path.moveTo(x - 3.5, cy - 4.0)
        path.lineTo(x + 0.5, cy)
        path.lineTo(x - 3.5, cy + 4.0)
        painter.drawPath(path)
    painter.restore()


def draw_terminal_stamp(painter, right_x, cy):
    """Draw Stronghold Protocol Terminal's signature [ ][///] micro-frame HUD stamp."""
    painter.save()
    c_line = QtGui.QColor("#50555a")
    r1 = QtCore.QRectF(right_x - 26.0, cy - 5.5, 10.0, 11.0)
    r2 = QtCore.QRectF(right_x - 13.0, cy - 5.5, 10.0, 11.0)
    painter.setPen(QtGui.QPen(c_line, 1.0))
    painter.setBrush(QtCore.Qt.NoBrush)
    painter.drawRect(r1)
    painter.drawRect(r2)
    draw_diagonal_stripes(painter, r2, QtGui.QColor(34, 227, 178, 120), spacing=4, stripe_w=1)
    painter.restore()


def draw_y2k_bar(painter, rect):
    """Draw Closure's signature 3px iridescent rainbow strip (#ff4fb2 -> #b26bff -> #2ee6ff)."""
    r = QtCore.QRectF(rect)
    g = QtGui.QLinearGradient(r.left(), r.top(), r.right(), r.top())
    g.setColorAt(0.0, QtGui.QColor("#ff4fb2"))
    g.setColorAt(0.45, QtGui.QColor("#b26bff"))
    g.setColorAt(1.0, QtGui.QColor("#2ee6ff"))
    painter.fillRect(r, g)


def draw_gloss_pill(painter, rect, c_hi, c_mid, c_lo, radius=None):
    """Draw a two-layer Y2K aqua/cyan glossy gel pill with upper specular sheen."""
    painter.save()
    r = QtCore.QRectF(rect)
    rad = float(r.height() / 2.0) if radius is None else float(radius)
    path = QtGui.QPainterPath()
    path.addRoundedRect(r, rad, rad)
    painter.setClipPath(path)

    base = QtGui.QLinearGradient(r.left(), r.top(), r.left(), r.bottom())
    base.setColorAt(0.0, QtGui.QColor(c_hi))
    base.setColorAt(0.55, QtGui.QColor(c_mid))
    base.setColorAt(1.0, QtGui.QColor(c_lo))
    painter.fillRect(r, base)

    gloss_r = QtCore.QRectF(r.left() + 1.0, r.top() + 0.5, max(1.0, r.width() - 2.0), r.height() * 0.50)
    gloss = QtGui.QLinearGradient(gloss_r.left(), gloss_r.top(), gloss_r.left(), gloss_r.bottom())
    gloss.setColorAt(0.0, QtGui.QColor(255, 255, 255, 145))
    gloss.setColorAt(0.85, QtGui.QColor(255, 255, 255, 18))
    gloss.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
    painter.setPen(QtCore.Qt.NoPen)
    painter.setBrush(gloss)
    painter.drawRoundedRect(gloss_r, rad * 0.85, rad * 0.85)

    painter.fillRect(QtCore.QRectF(r.left(), r.bottom() - 2.0, r.width(), 2.0),
                     QtGui.QColor(0, 0, 0, 52))
    painter.restore()


# ---- Main Window Canvas & Zone Containers ------------------------------------
class ArknightsCanvas(QtWidgets.QWidget):
    """Main window backdrop adapting cleanly across Closure, Ursus, and Terminal (pixmap-cached per theme/size)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._bg_cache = {}

    def _render_backdrop(self, iw, ih, dpr):
        pm = QtGui.QPixmap(max(1, int(round(iw * dpr))), max(1, int(round(ih * dpr))))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w, h = float(iw), float(ih)
        rect = QtCore.QRect(0, 0, iw, ih)

        if is_closure():
            rad = QtGui.QRadialGradient(w * 0.5, 0.0, max(w * 0.75, h * 0.85))
            rad.setColorAt(0.0, QtGui.QColor("#171a3e"))
            rad.setColorAt(0.55, QtGui.QColor("#0e1026"))
            rad.setColorAt(1.0, QtGui.QColor("#0a0b1a"))
            p.fillRect(rect, rad)
            step = 22
            p.setRenderHint(QtGui.QPainter.Antialiasing, False)
            p.setPen(QtGui.QPen(QtGui.QColor(0, 232, 248, 10), 1.0))
            for x in range(0, iw + 1, step):
                p.drawLine(x, 0, x, ih)
            for y in range(0, ih + 1, step):
                p.drawLine(0, y, iw, y)
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            aura = QtGui.QRadialGradient(w * 0.92, h * 0.95, min(w, h) * 0.55)
            aura.setColorAt(0.0, QtGui.QColor(255, 61, 168, 22))
            aura.setColorAt(1.0, QtGui.QColor(255, 61, 168, 0))
            p.fillRect(rect, aura)
        elif is_ursus():
            rad = QtGui.QRadialGradient(0.0, 0.0, max(w, h) * 1.05)
            rad.setColorAt(0.0, QtGui.QColor("#2c1b12"))
            rad.setColorAt(0.45, QtGui.QColor("#1a130f"))
            rad.setColorAt(1.0, QtGui.QColor("#110d0b"))
            p.fillRect(rect, rad)
            ox, oy = -w * 0.10, -h * 0.10
            reach = math.hypot(w * 1.3, h * 1.3)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(214, 72, 40, 14))
            for deg in range(5, 88, 10):
                a1 = math.radians(deg)
                a2 = math.radians(deg + 4.2)
                ray = QtGui.QPolygonF([
                    QtCore.QPointF(ox, oy),
                    QtCore.QPointF(ox + math.cos(a1) * reach, oy + math.sin(a1) * reach),
                    QtCore.QPointF(ox + math.cos(a2) * reach, oy + math.sin(a2) * reach),
                ])
                p.drawPolygon(ray)
            draw_diagonal_stripes(p, QtCore.QRectF(0, 0, w, h),
                                  QtGui.QColor(240, 228, 200, 5), spacing=14, stripe_w=1)
        else:
            rad = QtGui.QRadialGradient(w * 0.5, 0.0, max(w * 0.72, h * 0.85))
            rad.setColorAt(0.0, QtGui.QColor("#131817"))
            rad.setColorAt(0.50, QtGui.QColor("#0e1011"))
            rad.setColorAt(1.0, QtGui.QColor("#0b0c0d"))
            p.fillRect(rect, rad)
            draw_diagonal_stripes(p, QtCore.QRectF(0, 0, w, h),
                                  QtGui.QColor(255, 255, 255, 5), spacing=16, stripe_w=1)
            edge = QtGui.QPolygonF([
                QtCore.QPointF(w * 0.64, 0.0),
                QtCore.QPointF(w * 0.652, 0.0),
                QtCore.QPointF(w * 0.442, h),
                QtCore.QPointF(w * 0.43, h),
            ])
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(34, 227, 178, 12))
            p.drawPolygon(edge)
        p.end()
        return pm

    def paintEvent(self, e):
        iw, ih = self.width(), self.height()
        if iw <= 0 or ih <= 0:
            return
        dpr = round(float(self.devicePixelRatioF() or 1.0), 2)
        key = (_CURRENT_THEME, iw, ih, dpr)
        pm = self._bg_cache.get(key)
        if pm is None:
            # 尺寸变化时只保留当前尺寸的 3 套主题缓存，防止拖窗内存累积
            self._bg_cache = {k: v for k, v in self._bg_cache.items() if k[1] == iw and k[2] == ih and k[3] == dpr}
            pm = self._render_backdrop(iw, ih, dpr)
            self._bg_cache[key] = pm
        p = QtGui.QPainter(self)
        p.drawPixmap(0, 0, pm)
        p.end()


class ZoneSurface(QtWidgets.QFrame):
    """Zone container across all 3 official skins (pixmap-cached per theme/size)."""

    HEADER_BAR_H = 38

    def __init__(self, watermark="", wm_align="tr", bg_rgba=(16, 19, 24, 175),
                 left_divider=False, parent=None):
        super().__init__(parent)
        self._watermark = (watermark or "").upper()
        self._wm_align = wm_align
        self._bg = QtGui.QColor(*bg_rgba)
        self._left_divider = bool(left_divider)
        self._surf_cache = {}
        self.setAttribute(QtCore.Qt.WA_StyledBackground, False)

    def _render_surface(self, iw, ih, dpr):
        pm = QtGui.QPixmap(max(1, int(round(iw * dpr))), max(1, int(round(ih * dpr))))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w, h = float(iw), float(ih)
        bar_h = float(self.HEADER_BAR_H)

        if is_closure():
            sh = QtCore.QRectF(2.0, 2.0, max(1.0, w - 2.0), max(1.0, h - 2.0))
            sh_path = QtGui.QPainterPath()
            sh_path.addRoundedRect(sh, 5.0, 5.0)
            p.fillPath(sh_path, QtGui.QColor(TOKENS["win_drop"]))

            body = QtCore.QRectF(0.0, 0.0, max(1.0, w - 2.0), max(1.0, h - 2.0))
            body_path = QtGui.QPainterPath()
            body_path.addRoundedRect(body, 5.0, 5.0)
            p.save()
            p.setClipPath(body_path)
            p.fillRect(body, QtGui.QColor(10, 11, 26, 178))

            glow_h = min(46.0, h * 0.14)
            glow = QtGui.QLinearGradient(0.0, body.bottom() - glow_h, 0.0, body.bottom())
            glow.setColorAt(0.0, QtGui.QColor(99, 49, 90, 0))
            glow.setColorAt(1.0, QtGui.QColor(99, 49, 90, 88))
            p.fillRect(QtCore.QRectF(body.left(), body.bottom() - glow_h, body.width(), glow_h), glow)

            tg = QtGui.QLinearGradient(0.0, 0.0, body.width(), 0.0)
            tg.setColorAt(0.0, QtGui.QColor(TOKENS["win_title_a"]))
            tg.setColorAt(0.70, QtGui.QColor(TOKENS["win_title_b"]))
            tg.setColorAt(1.0, QtGui.QColor(TOKENS["win_title_c"]))
            p.fillRect(QtCore.QRectF(0.0, 0.0, body.width(), bar_h), tg)
            p.fillRect(QtCore.QRectF(0.0, 1.0, body.width(), 1.0), QtGui.QColor(255, 255, 255, 55))
            p.fillRect(QtCore.QRectF(0.0, bar_h - 2.0, body.width(), 2.0), QtGui.QColor(TOKENS["win_edge"]))

            sq = 13.0
            sy = (bar_h - 2.0 - sq) / 2.0
            rx = body.right() - 8.0
            draw_bevel_square(p, QtCore.QRectF(rx - sq, sy, sq, sq), TOKENS["win_cyan"])
            draw_bevel_square(p, QtCore.QRectF(rx - 2 * sq - 3.0, sy, sq, sq), TOKENS["accent_pink"])
            draw_bevel_square(p, QtCore.QRectF(rx - 3 * sq - 6.0, sy, sq, sq), TOKENS["win_btn"])

            self._draw_watermark(p, body, bar_h, QtGui.QColor(0, 232, 248, 12))
            p.restore()

            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["win_edge"]), 2.0))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(body_path)
        elif is_ursus():
            body = QtCore.QRectF(0.0, 0.0, w, h)
            clip = chamfer_path(body, tl=0.0, tr=0.0, br=14.0, bl=0.0)
            p.save()
            p.setClipPath(clip)
            p.fillRect(body, QtGui.QColor(20, 15, 13, 195))

            hg = QtGui.QLinearGradient(0.0, 0.0, 0.0, bar_h)
            hg.setColorAt(0.0, QtGui.QColor("#29201b"))
            hg.setColorAt(1.0, QtGui.QColor("#1a1411"))
            p.fillRect(QtCore.QRectF(0.0, 0.0, w, bar_h), hg)

            flag_w = min(w * 0.56, 178.0)
            flag = QtGui.QPolygonF([
                QtCore.QPointF(0.0, 0.0),
                QtCore.QPointF(flag_w, 0.0),
                QtCore.QPointF(flag_w - 11.0, bar_h - 2.0),
                QtCore.QPointF(0.0, bar_h - 2.0),
            ])
            fg = QtGui.QLinearGradient(0.0, 0.0, flag_w, 0.0)
            fg.setColorAt(0.0, QtGui.QColor("#d64828"))
            fg.setColorAt(1.0, QtGui.QColor("#a8341b"))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(fg)
            p.drawPolygon(flag)

            p.fillRect(QtCore.QRectF(0.0, bar_h - 2.0, w, 2.0), QtGui.QColor(214, 72, 40, 155))
            draw_ursus_chevrons(p, w - 10.0, (bar_h - 2.0) / 2.0, count=4, color="#6e5f52")
            self._draw_watermark(p, body, bar_h, QtGui.QColor(240, 228, 200, 9), italic=True)
            p.fillRect(QtCore.QRectF(0.0, h - 3.0, w, 3.0), QtGui.QColor(TOKENS["rust"]))
            p.restore()

            p.setPen(QtGui.QPen(QtGui.QColor("#3e342c"), 1.0))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(clip)
        else:
            body = QtCore.QRectF(0.5, 0.5, w - 1.0, h - 1.0)
            clip = QtGui.QPainterPath()
            clip.addRoundedRect(body, 2.0, 2.0)
            p.save()
            p.setClipPath(clip)
            p.fillRect(body, QtGui.QColor(19, 20, 22, 212))

            hg = QtGui.QLinearGradient(0.0, 0.0, 0.0, bar_h)
            hg.setColorAt(0.0, QtGui.QColor(TOKENS["head_top"]))
            hg.setColorAt(1.0, QtGui.QColor(TOKENS["head_bottom"]))
            p.fillRect(QtCore.QRectF(0.0, 0.0, w, bar_h), hg)
            p.fillRect(QtCore.QRectF(0.0, 1.0, w, 1.0), QtGui.QColor(255, 255, 255, 14))
            p.fillRect(QtCore.QRectF(0.0, bar_h - 1.0, w, 1.0), QtGui.QColor(0, 0, 0, 165))
            p.fillRect(QtCore.QRectF(0.0, 0.0, 3.0, bar_h), QtGui.QColor(TOKENS["accent_cyan"]))
            draw_terminal_stamp(p, w - 8.0, bar_h / 2.0)
            self._draw_watermark(p, body, bar_h, QtGui.QColor(34, 227, 178, 10))
            p.restore()

            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["border_default"]), 1.0))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(clip)
        p.end()
        return pm

    def paintEvent(self, e):
        iw, ih = self.width(), self.height()
        if iw <= 0 or ih <= 0:
            return
        dpr = round(float(self.devicePixelRatioF() or 1.0), 2)
        key = (_CURRENT_THEME, iw, ih, dpr)
        pm = self._surf_cache.get(key)
        if pm is None:
            self._surf_cache = {k: v for k, v in self._surf_cache.items() if k[1] == iw and k[2] == ih and k[3] == dpr}
            pm = self._render_surface(iw, ih, dpr)
            self._surf_cache[key] = pm
        p = QtGui.QPainter(self)
        p.drawPixmap(0, 0, pm)
        p.end()

    def _draw_watermark(self, p, body, bar_h, color, italic=False):
        if not self._watermark:
            return
        f = condensed_font(104, bold=False, tracking=4.0, light=True, italic=italic)
        p.setFont(f)
        p.setPen(color)
        fm = QtGui.QFontMetrics(f)
        tw = fm.width(self._watermark)
        if self._wm_align == "tr":
            p.drawText(QtCore.QRectF(body.width() - tw + 16, bar_h + 4, tw + 20, 116),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop, self._watermark)
        elif self._wm_align == "br":
            p.drawText(QtCore.QRectF(body.width() - tw + 14, body.height() - 96, tw + 20, 110),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignBottom, self._watermark)
        else:
            p.drawText(QtCore.QRectF(-10, bar_h + 6, tw + 40, 116),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop, self._watermark)


class TopHazardBar(QtWidgets.QFrame):
    """Top command bar across Closure / Ursus / Terminal."""

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())

        if is_closure():
            tg = QtGui.QLinearGradient(0.0, 0.0, w, 0.0)
            tg.setColorAt(0.0, QtGui.QColor(TOKENS["win_title_a"]))
            tg.setColorAt(0.68, QtGui.QColor(TOKENS["win_title_b"]))
            tg.setColorAt(1.0, QtGui.QColor(TOKENS["win_title_c"]))
            p.fillRect(self.rect(), tg)
            draw_y2k_bar(p, QtCore.QRectF(0.0, 0.0, w, 2.5))
            p.fillRect(QtCore.QRectF(0.0, 2.5, w, 1.0), QtGui.QColor(255, 255, 255, 55))
            p.fillRect(QtCore.QRectF(0.0, h - 2.0, w, 2.0), QtGui.QColor(TOKENS["win_edge"]))
            p.end()
            return

        if is_ursus():
            # Deep espresso metallic bar + left rust-red diagonal sweep + 3px rust-red bottom line
            mg = QtGui.QLinearGradient(0.0, 0.0, 0.0, h)
            mg.setColorAt(0.0, QtGui.QColor("#2c231e"))
            mg.setColorAt(1.0, QtGui.QColor("#17120f"))
            p.fillRect(self.rect(), mg)
            # Bold rust-red diagonal sweep on left (mirrors game back_left)
            sweep = QtGui.QPolygonF([
                QtCore.QPointF(0.0, 0.0),
                QtCore.QPointF(min(260.0, w * 0.22), 0.0),
                QtCore.QPointF(min(230.0, w * 0.20), h - 3.0),
                QtCore.QPointF(0.0, h - 3.0),
            ])
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(214, 72, 40, 48))
            p.drawPolygon(sweep)
            # Crisp rust-red slash edge
            slash = QtGui.QPolygonF([
                QtCore.QPointF(min(260.0, w * 0.22), 0.0),
                QtCore.QPointF(min(266.0, w * 0.22) + 6.0, 0.0),
                QtCore.QPointF(min(236.0, w * 0.20) + 6.0, h - 3.0),
                QtCore.QPointF(min(230.0, w * 0.20), h - 3.0),
            ])
            p.setBrush(QtGui.QColor(214, 72, 40, 140))
            p.drawPolygon(slash)
            # Top hazard thin stripe + 3px solid rust-red bottom bar
            draw_diagonal_stripes(p, QtCore.QRectF(0, 0, w, 3.0),
                                  QtGui.QColor(214, 72, 40, 150), spacing=12, stripe_w=4)
            p.fillRect(QtCore.QRectF(0.0, h - 3.0, w, 3.0), QtGui.QColor(TOKENS["rust"]))
            p.end()
            return

        # Terminal: Charcoal HUD topbar with glowing mint-green #22e3b2 accent bar
        p.fillRect(self.rect(), QtGui.QColor(17, 19, 21, 248))
        # Glowing mint top edge bar
        p.fillRect(QtCore.QRectF(0.0, 0.0, w, 2.0), QtGui.QColor(34, 227, 178, 70))
        p.fillRect(QtCore.QRectF(0.0, 0.0, min(320.0, w * 0.34), 2.5), QtGui.QColor(TOKENS["accent_cyan"]))
        # Bottom border hairline
        p.fillRect(QtCore.QRectF(0.0, h - 1.0, w, 1.0), QtGui.QColor(TOKENS["border_default"]))
        p.end()


class _HeaderAccentMark(QtWidgets.QWidget):
    """Left accent mark of ZoneHeader: sparkle (Closure), slanted slash (Ursus), mint square (Terminal)."""

    def __init__(self, accent=None, parent=None):
        super().__init__(parent)
        self._accent = accent
        self.setFixedSize(15, 22)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        cy = self.height() / 2.0
        if is_closure():
            draw_sparkle(p, 7.5, cy, 6.5, TOKENS["win_cyan"], tilt_deg=-8.0)
        elif is_ursus():
            # Cream bold slanted bar on rust-red slogan banner
            poly = QtGui.QPolygonF([
                QtCore.QPointF(5.5, 4.0),
                QtCore.QPointF(10.0, 4.0),
                QtCore.QPointF(6.5, self.height() - 4.0),
                QtCore.QPointF(2.0, self.height() - 4.0),
            ])
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(TOKENS["cream"]))
            p.drawPolygon(poly)
        else:
            # Glowing mint tactical diamond-dot
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(34, 227, 178, 65))
            p.drawRect(QtCore.QRectF(1.0, cy - 5.5, 11.0, 11.0))
            p.setBrush(QtGui.QColor(self._accent or TOKENS["accent_cyan"]))
            p.drawRect(QtCore.QRectF(3.5, cy - 3.0, 6.0, 6.0))
        p.end()


class ZoneHeader(QtWidgets.QWidget):
    """Compact single-row section title embedded cleanly inside all 3 themes' 32px header bars."""

    def __init__(self, cn_title, en_sub, accent=None, parent=None):
        super().__init__(parent)
        self._accent = accent
        self._lay = QtWidgets.QHBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(6)

        self._mark = _HeaderAccentMark(accent=accent, parent=self)
        self._lay.addWidget(self._mark, 0, QtCore.Qt.AlignVCenter)

        self._text_box = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.LeftToRight)
        self._text_box.setContentsMargins(0, 0, 0, 0)
        self._text_box.setSpacing(6)

        self.lbl_cn = QtWidgets.QLabel(cn_title, self)
        self.lbl_cn.setObjectName("zoneTitle")

        self.lbl_en = QtWidgets.QLabel(en_sub.upper(), self)
        self.lbl_en.setObjectName("panelSubEn")

        self._text_box.addWidget(self.lbl_cn, 0, QtCore.Qt.AlignVCenter)
        self._text_box.addWidget(self.lbl_en, 0, QtCore.Qt.AlignVCenter)
        self._lay.addLayout(self._text_box)
        self.setFixedHeight(28)
        self.apply_theme()

    def apply_theme(self):
        if is_closure():
            self._mark.setFixedSize(16, 24)
            self.lbl_cn.setFont(sans_font(16, bold=True))
            self.lbl_en.setFont(pixel_font(12, bold=False, tracking=0.5))
        elif is_ursus():
            self._mark.setFixedSize(13, 24)
            self.lbl_cn.setFont(sans_font(16, bold=True, italic=True))
            self.lbl_en.setFont(condensed_font(12, bold=True, tracking=0.8, italic=True))
        else:
            self._mark.setFixedSize(14, 24)
            self.lbl_cn.setFont(sans_font(16, bold=True))
            self.lbl_en.setFont(condensed_font(12, bold=True, tracking=1.1))
        self._mark.update()
        self.update()


def _draw_double_chevron(painter, cx, cy, direction, color, size=3.8, pen_w=1.7):
    """Draw crisp vector double-chevron (« for left, » for right) centered at (cx, cy)."""
    painter.save()
    pen = QtGui.QPen(QtGui.QColor(color), float(pen_w))
    pen.setCapStyle(QtCore.Qt.RoundCap)
    pen.setJoinStyle(QtCore.Qt.MiterJoin)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.NoBrush)
    sgn = -1.0 if direction == "left" else 1.0
    for dx in (-2.5, 2.5):
        ox = float(cx) + dx
        path = QtGui.QPainterPath()
        path.moveTo(ox - sgn * size * 0.55, cy - size)
        path.lineTo(ox + sgn * size * 0.55, cy)
        path.lineTo(ox - sgn * size * 0.55, cy + size)
        painter.drawPath(path)
    painter.restore()


class SidebarCollapseButton(QtWidgets.QToolButton):
    """Compact themed header button to collapse a sidebar left («) or right (»)."""

    def __init__(self, direction="left", tooltip="", parent=None):
        super().__init__(parent)
        self._dir = "right" if direction == "right" else "left"
        self._hover = False
        self.setFixedSize(26, 22)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        if tooltip:
            self.setToolTip(tooltip)

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        r = QtCore.QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        hov = self._hover or self.isDown()
        if is_closure():
            bg = QtGui.QColor(0, 232, 248, 56) if hov else QtGui.QColor(18, 22, 62, 135)
            bd = QtGui.QColor(TOKENS["win_cyan"] if hov else "#7c88ff")
            fg = "#ffffff" if hov else TOKENS["win_cyan"]
            path = QtGui.QPainterPath()
            path.addRoundedRect(r, 4.0, 4.0)
            p.fillPath(path, bg)
            p.setPen(QtGui.QPen(bd, 1.1))
            p.drawPath(path)
        elif is_ursus():
            bg = QtGui.QColor(214, 72, 40, 120) if hov else QtGui.QColor(26, 20, 17, 175)
            bd = QtGui.QColor(TOKENS["rust_hi"] if hov else "#6e5f52")
            fg = TOKENS["cream"] if hov else "#d2c5b0"
            path = chamfer_path(r, tl=0.0, tr=0.0, br=4.0, bl=0.0)
            p.fillPath(path, bg)
            p.setPen(QtGui.QPen(bd, 1.1))
            p.drawPath(path)
        else:
            bg = QtGui.QColor(34, 227, 178, 42) if hov else QtGui.QColor(22, 26, 29, 185)
            bd = QtGui.QColor(TOKENS["accent_cyan"] if hov else TOKENS["border_default"])
            fg = TOKENS["accent_cyan"] if hov else TOKENS["text_secondary"]
            path = QtGui.QPainterPath()
            path.addRoundedRect(r, 2.0, 2.0)
            p.fillPath(path, bg)
            p.setPen(QtGui.QPen(bd, 1.0))
            p.drawPath(path)
        _draw_double_chevron(p, self.width() / 2.0, self.height() / 2.0, self._dir, fg, size=3.6, pen_w=1.6)
        p.end()


class CollapsedSideRail(QtWidgets.QAbstractButton):
    """Slim vertical rail shown when a left filter panel or right squad panel is collapsed."""

    RAIL_W = 34

    def __init__(self, title_cn, side="left", tooltip="", parent=None):
        super().__init__(parent)
        self._title_cn = str(title_cn or "")
        self._side = "right" if side == "right" else "left"
        self._hover = False
        self._active_dot = False
        self._badge_text = ""
        self.setFixedWidth(self.RAIL_W)
        self.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Expanding)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        if tooltip:
            self.setToolTip(tooltip)

    def sizeHint(self):
        return QtCore.QSize(self.RAIL_W, 180)

    def set_active_dot(self, on):
        on = bool(on)
        if self._active_dot != on:
            self._active_dot = on
            self.update()

    def set_badge_text(self, text):
        txt = str(text or "").strip()
        if self._badge_text != txt:
            self._badge_text = txt
            self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, e):
        iw, ih = self.width(), self.height()
        if iw <= 0 or ih <= 0:
            return
        w, h = float(iw), float(ih)
        bar_h = float(ZoneSurface.HEADER_BAR_H)
        hov = self._hover or self.isDown()
        arrow_dir = "right" if self._side == "left" else "left"

        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)

        if is_closure():
            sh = QtCore.QRectF(2.0, 2.0, max(1.0, w - 2.0), max(1.0, h - 2.0))
            sh_p = QtGui.QPainterPath()
            sh_p.addRoundedRect(sh, 5.0, 5.0)
            p.fillPath(sh_p, QtGui.QColor(TOKENS["win_drop"]))

            body = QtCore.QRectF(0.0, 0.0, max(1.0, w - 2.0), max(1.0, h - 2.0))
            bp = QtGui.QPainterPath()
            bp.addRoundedRect(body, 5.0, 5.0)
            p.save()
            p.setClipPath(bp)
            p.fillRect(body, QtGui.QColor(20, 24, 56, 212) if hov else QtGui.QColor(10, 11, 26, 185))
            tg = QtGui.QLinearGradient(0.0, 0.0, body.width(), 0.0)
            tg.setColorAt(0.0, QtGui.QColor(TOKENS["win_title_a"]))
            tg.setColorAt(1.0, QtGui.QColor(TOKENS["win_title_c"]))
            p.fillRect(QtCore.QRectF(0.0, 0.0, body.width(), bar_h), tg)
            p.fillRect(QtCore.QRectF(0.0, bar_h - 2.0, body.width(), 2.0), QtGui.QColor(TOKENS["win_edge"]))
            p.restore()
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["win_cyan"] if hov else TOKENS["win_edge"]), 1.8))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(bp)

            cx = body.center().x()
            arrow_c = "#ffffff" if hov else TOKENS["win_cyan"]
            text_c = "#ffffff" if hov else TOKENS["text_bright"]
            accent_c = TOKENS["win_cyan"]
            title_font = sans_font(13, bold=True)
        elif is_ursus():
            body = QtCore.QRectF(0.0, 0.0, w, h)
            bp = chamfer_path(body, tl=0.0, tr=0.0, br=8.0, bl=0.0)
            p.save()
            p.setClipPath(bp)
            p.fillRect(body, QtGui.QColor(34, 24, 19, 222) if hov else QtGui.QColor(20, 15, 13, 200))
            hg = QtGui.QLinearGradient(0.0, 0.0, 0.0, bar_h)
            hg.setColorAt(0.0, QtGui.QColor("#e35733" if hov else "#d64828"))
            hg.setColorAt(1.0, QtGui.QColor("#b93d20" if hov else "#a8341b"))
            p.fillRect(QtCore.QRectF(0.0, 0.0, w, bar_h), hg)
            p.fillRect(QtCore.QRectF(0.0, h - 3.0, w, 3.0), QtGui.QColor(TOKENS["rust"]))
            p.restore()
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["rust_hi"] if hov else "#3e342c"), 1.0))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(bp)

            cx = w / 2.0
            arrow_c = TOKENS["cream"]
            text_c = TOKENS["cream"] if hov else "#d8cbb8"
            accent_c = TOKENS["rust_hi"]
            title_font = sans_font(13, bold=True, italic=True)
        else:
            body = QtCore.QRectF(0.5, 0.5, w - 1.0, h - 1.0)
            bp = QtGui.QPainterPath()
            bp.addRoundedRect(body, 2.0, 2.0)
            p.save()
            p.setClipPath(bp)
            p.fillRect(body, QtGui.QColor(26, 33, 33, 228) if hov else QtGui.QColor(19, 20, 22, 215))
            hg = QtGui.QLinearGradient(0.0, 0.0, 0.0, bar_h)
            hg.setColorAt(0.0, QtGui.QColor(TOKENS["head_top"]))
            hg.setColorAt(1.0, QtGui.QColor(TOKENS["head_bottom"]))
            p.fillRect(QtCore.QRectF(0.0, 0.0, w, bar_h), hg)
            edge_x = 0.0 if self._side == "left" else (w - 3.0)
            p.fillRect(QtCore.QRectF(edge_x, 0.0, 3.0, bar_h), QtGui.QColor(TOKENS["accent_cyan"]))
            p.fillRect(QtCore.QRectF(0.0, bar_h - 1.0, w, 1.0), QtGui.QColor(0, 0, 0, 165))
            p.restore()
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["accent_cyan"] if hov else TOKENS["border_default"]), 1.0))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(bp)

            cx = w / 2.0
            arrow_c = TOKENS["accent_cyan"]
            text_c = TOKENS["text_bright"] if hov else TOKENS["text_primary"]
            accent_c = TOKENS["accent_cyan"]
            title_font = sans_font(13, bold=True)

        _draw_double_chevron(p, cx, (bar_h - 1.0) / 2.0, arrow_dir, arrow_c, size=4.0, pen_w=1.8)

        # Vertical stacked Chinese title characters
        p.setFont(title_font)
        p.setPen(QtGui.QColor(text_c))
        y = bar_h + 16.0
        step_y = 20.0
        for ch in self._title_cn:
            p.drawText(QtCore.QRectF(0.0, y, w - (2.0 if is_closure() else 0.0), step_y),
                       QtCore.Qt.AlignCenter, ch)
            y += step_y

        # Optional badge count or active filter indicator dot
        if self._badge_text:
            br = QtCore.QRectF(cx - 11.0, y + 6.0, 22.0, 18.0)
            pill_bg = QtGui.QColor(accent_c)
            pill_bg.setAlpha(46)
            p.setPen(QtGui.QPen(QtGui.QColor(accent_c), 1.0))
            p.setBrush(pill_bg)
            p.drawRoundedRect(br, 4.0, 4.0)
            p.setFont(condensed_font(11, bold=True))
            p.setPen(QtGui.QColor(text_c))
            p.drawText(br, QtCore.Qt.AlignCenter, self._badge_text)
        elif self._active_dot:
            p.setPen(QtCore.Qt.NoPen)
            glow = QtGui.QColor(accent_c)
            glow.setAlpha(85)
            p.setBrush(glow)
            p.drawEllipse(QtCore.QPointF(cx, y + 12.0), 5.5, 5.5)
            p.setBrush(QtGui.QColor(accent_c))
            p.drawEllipse(QtCore.QPointF(cx, y + 12.0), 3.0, 3.0)

        p.end()


_ICON_PM_CACHE = {}
_ICON_SCALED_CACHE = {}
_ICON_TINTED_CACHE = {}


def _cached_icon(path, size, tint_hex=None):
    """Cache loaded, scaled, and optionally tinted small UI icons to avoid per-paint scaling."""
    if not path:
        return None
    pm = _ICON_PM_CACHE.get(path)
    if pm is None:
        pm = QtGui.QPixmap(path) if os.path.exists(path) else QtGui.QPixmap()
        _ICON_PM_CACHE[path] = pm
    if pm.isNull():
        return None
    sz = int(size)
    skey = (path, sz)
    sc = _ICON_SCALED_CACHE.get(skey)
    if sc is None:
        sc = pm.scaled(sz, sz, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        _ICON_SCALED_CACHE[skey] = sc
    if not tint_hex:
        return sc
    tkey = (path, sz, tint_hex)
    tinted = _ICON_TINTED_CACHE.get(tkey)
    if tinted is None:
        tinted = QtGui.QPixmap(sc.size())
        tinted.fill(QtCore.Qt.transparent)
        tp = QtGui.QPainter(tinted)
        tp.drawPixmap(0, 0, sc)
        tp.setCompositionMode(QtGui.QPainter.CompositionMode_SourceIn)
        tp.fillRect(tinted.rect(), QtGui.QColor(tint_hex))
        tp.end()
        _ICON_TINTED_CACHE[tkey] = tinted
    return tinted


class SkewFilterButton(QtWidgets.QToolButton):
    """Filter button adapting across all 3 official Stronghold Protocol themes:
      - Closure:  Folder tabs (view) & Y2K glossy aqua/gold gel pills
      - Ursus:    7px slanted constructivist parallelograms (rust-red italic active / sage-mint extra)
      - Terminal: Mint-underline flat tabs (view) & crisp 2px charcoal HUD chips (mint / gold active)
    """

    def __init__(self, text, icon_path=None, dot_color=None, core=False, center_text=False,
                 folder_tab=False, parent=None):
        super().__init__(parent)
        self._icon_path = icon_path or ""
        self._icon_pm = _cached_icon(self._icon_path, 14) if self._icon_path else None
        self._dot_color = QtGui.QColor(dot_color) if dot_color else None
        self._core = bool(core)
        self._center = bool(center_text)
        self._folder_tab = bool(folder_tab)
        self._hover = False
        self._paint_cache_key = None
        self._paint_cache_pm = None
        self.setText(text)
        self.setCheckable(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def _paint_closure(self, p, w, h):
        checked = self.isChecked()
        if self._folder_tab:
            poly = QtGui.QPolygonF([
                QtCore.QPointF(1.0, 1.0),
                QtCore.QPointF(w * 0.44, 1.0),
                QtCore.QPointF(w * 0.54, 6.0),
                QtCore.QPointF(w - 1.0, 6.0),
                QtCore.QPointF(w - 1.0, h - 1.0),
                QtCore.QPointF(1.0, h - 1.0),
            ])
            path = QtGui.QPainterPath()
            path.addPolygon(poly)
            path.closeSubpath()
            if checked:
                p.fillPath(path, QtGui.QColor(TOKENS["accent_cyan"]))
                p.fillRect(QtCore.QRectF(2.0, 1.5, w * 0.40, 1.5), QtGui.QColor(255, 255, 255, 150))
                tx = QtGui.QColor(TOKENS["accent_ink"])
            else:
                bg = QtGui.QColor("#2e3360" if self._hover else "#252950")
                p.fillPath(path, bg)
                p.setPen(QtGui.QPen(QtGui.QColor("#3a4074"), 1.0))
                p.drawPath(path)
                tx = QtGui.QColor(TOKENS["text_bright"] if self._hover else TOKENS["text_secondary"])
            p.fillRect(QtCore.QRectF(0.0, h - 2.0, w, 2.0), QtGui.QColor(TOKENS["accent_cyan"]))
            p.setFont(sans_font(14, bold=checked))
            p.setPen(tx)
            p.drawText(QtCore.QRectF(2.0, 3.0, w - 4.0, h - 4.0), QtCore.Qt.AlignCenter, self.text())
            return

        r = QtCore.QRectF(0.75, 0.75, w - 1.5, h - 1.5)
        rad = r.height() / 2.0
        if checked:
            if self._core:
                draw_gloss_pill(p, r, "#ffe380", "#f3b322", "#c88208", radius=rad)
                tx = QtGui.QColor("#2a1d02")
                border_c = QtGui.QColor("#ffe380")
            else:
                draw_gloss_pill(p, r, TOKENS["accent_cyan_bright"],
                                TOKENS["accent_cyan"], TOKENS["accent_cyan_dim"], radius=rad)
                tx = QtGui.QColor(TOKENS["accent_ink"])
                border_c = QtGui.QColor(TOKENS["accent_cyan_bright"])
            p.setPen(QtGui.QPen(border_c, 1.0))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawRoundedRect(r, rad, rad)
        else:
            bg = QtGui.QColor("#252950" if self._hover else ("#211e3d" if self._core else "#191b3a"))
            bc = QtGui.QColor(
                TOKENS["accent_cyan"] if (self._hover and not self._core)
                else (TOKENS["accent_amber"] if (self._hover and self._core)
                      else (TOKENS["border_amber_dim"] if self._core else "#3a4074"))
            )
            p.setPen(QtGui.QPen(bc, 1.0))
            p.setBrush(bg)
            p.drawRoundedRect(r, rad, rad)
            tx = QtGui.QColor(TOKENS["text_bright"] if self._hover
                              else (TOKENS["text_primary"] if self._core else TOKENS["text_secondary"]))

        self._draw_chip_content(p, w, h, 8.0, 7.0, checked, tx,
                                "#2a1d02" if self._core else "#031c24", dot_round=True)

    def _paint_ursus(self, p, w, h):
        checked = self.isChecked()
        slant = 6.5 if self._folder_tab else 5.0
        poly = QtGui.QPolygonF([
            QtCore.QPointF(slant, 0.5),
            QtCore.QPointF(w - 0.5, 0.5),
            QtCore.QPointF(w - slant, h - 0.5),
            QtCore.QPointF(0.5, h - 0.5),
        ])
        if checked:
            if self._folder_tab or self._core:
                g = QtGui.QLinearGradient(0, 0, 0, h)
                g.setColorAt(0.0, QtGui.QColor(TOKENS["rust_hi"]))
                g.setColorAt(1.0, QtGui.QColor(TOKENS["rust"]))
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(g)
                p.drawPolygon(poly)
                tx = QtGui.QColor(TOKENS["cream"])
                icon_tint = TOKENS["cream"]
            else:
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor(TOKENS["accent_cyan"]))
                p.drawPolygon(poly)
                tx = QtGui.QColor(TOKENS["accent_ink"])
                icon_tint = TOKENS["accent_ink"]
        else:
            bg = QtGui.QColor("#3b3129" if self._hover else ("#2a1f1a" if self._core else "#231c18"))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(bg)
            p.drawPolygon(poly)
            bc = QtGui.QColor(
                TOKENS["rust_hi"] if (self._hover and (self._core or self._folder_tab))
                else (TOKENS["accent_cyan"] if self._hover
                      else ("#6a3726" if self._core else "#3e342c"))
            )
            p.setPen(QtGui.QPen(bc, 1.1))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPolygon(poly)
            tx = QtGui.QColor(TOKENS["cream"] if self._hover
                              else (TOKENS["text_primary"] if self._core else TOKENS["text_secondary"]))
            icon_tint = None

        if self._folder_tab:
            p.fillRect(QtCore.QRectF(0.0, h - 2.5, w, 2.5), QtGui.QColor(TOKENS["rust"]))
            p.setFont(sans_font(14, bold=checked, italic=True))
            p.setPen(tx)
            p.drawText(QtCore.QRectF(slant, 0.0, w - 2 * slant, h - 2.0), QtCore.Qt.AlignCenter, self.text())
            return

        self._draw_chip_content(p, w, h, slant + 4.0, slant + 2.0, checked, tx, icon_tint,
                                italic=(checked and self._core), dot_round=False)

    def _paint_terminal(self, p, w, h):
        checked = self.isChecked()
        if self._folder_tab:
            # Clean flat mint-underline tactical HUD tabs
            bg = QtGui.QColor(34, 227, 178, 24) if checked else (
                QtGui.QColor("#24272a") if self._hover else QtGui.QColor("#16181a")
            )
            p.fillRect(QtCore.QRectF(0.5, 0.5, w - 1.0, h - 1.0), bg)
            p.fillRect(QtCore.QRectF(0.0, h - 1.0, w, 1.0), QtGui.QColor(TOKENS["border_default"]))
            if checked:
                # Glowing mint bottom bar
                p.fillRect(QtCore.QRectF(0.0, h - 3.5, w, 3.5), QtGui.QColor(34, 227, 178, 70))
                p.fillRect(QtCore.QRectF(1.0, h - 2.2, w - 2.0, 2.2), QtGui.QColor(TOKENS["accent_cyan"]))
            tx = QtGui.QColor(TOKENS["accent_cyan_bright"] if checked
                              else (TOKENS["text_bright"] if self._hover else TOKENS["text_secondary"]))
            p.setFont(sans_font(14, bold=checked))
            p.setPen(tx)
            p.drawText(QtCore.QRectF(2.0, 0.0, w - 4.0, h - 2.0), QtCore.Qt.AlignCenter, self.text())
            return

        r = QtCore.QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        accent = QtGui.QColor(TOKENS["accent_amber"] if self._core else TOKENS["accent_cyan"])
        if checked:
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(accent)
            p.drawRoundedRect(r, 2.0, 2.0)
            tx = QtGui.QColor("#2a1d02" if self._core else TOKENS["accent_ink"])
            icon_tint = "#2a1d02" if self._core else TOKENS["accent_ink"]
        else:
            bg = QtGui.QColor("#24272a" if self._hover else ("#211d15" if self._core else "#1b1d20"))
            bc = accent if self._hover else QtGui.QColor(
                TOKENS["border_amber_dim"] if self._core else TOKENS["border_default"]
            )
            p.setPen(QtGui.QPen(bc, 1.0))
            p.setBrush(bg)
            p.drawRoundedRect(r, 2.0, 2.0)
            # Subtle 2px left edge indicator
            p.fillRect(QtCore.QRectF(1.0, 2.0, 2.0, h - 4.0),
                       accent if self._hover else QtGui.QColor(TOKENS["border_amber_dim"] if self._core else "#3a3e43"))
            tx = QtGui.QColor(TOKENS["text_bright"] if self._hover
                              else (TOKENS["text_primary"] if self._core else TOKENS["text_secondary"]))
            icon_tint = None

        self._draw_chip_content(p, w, h, 6.0, 4.0, checked, tx, icon_tint, dot_round=False)

    def _draw_chip_content(self, p, w, h, left_pad, right_pad, checked, tx, icon_tint,
                           italic=False, dot_round=False):
        x_cur = float(left_pad)
        if self._icon_pm is not None and not self._icon_pm.isNull():
            sz = 14.0
            iy = (h - sz) / 2.0
            pm = (_cached_icon(self._icon_path, 14, icon_tint) if (checked and icon_tint) else self._icon_pm)
            if pm is not None and not pm.isNull():
                p.drawPixmap(int(x_cur), int(iy), pm)
            x_cur += sz + 4.0
        elif self._dot_color is not None:
            ds = 6.5 if dot_round else 6.0
            dy = (h - ds) / 2.0
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(icon_tint) if (checked and icon_tint) else self._dot_color)
            if dot_round:
                p.drawEllipse(QtCore.QRectF(x_cur, dy, ds, ds))
            else:
                p.drawRect(QtCore.QRectF(x_cur, dy, ds, ds))
            x_cur += ds + 4.0

        p.setFont(sans_font(14, bold=checked, italic=italic))
        p.setPen(tx)
        if self._center and self._icon_pm is None and self._dot_color is None:
            p.drawText(QtCore.QRectF(left_pad * 0.5, 0.0, w - left_pad, h), QtCore.Qt.AlignCenter, self.text())
        else:
            tr = QtCore.QRectF(x_cur, 0.0, max(10.0, w - x_cur - right_pad), h)
            fm = QtGui.QFontMetrics(p.font())
            p.drawText(tr, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                       fm.elidedText(self.text(), QtCore.Qt.ElideRight, int(tr.width())))

    def paintEvent(self, e):
        iw, ih = self.width(), self.height()
        if iw <= 0 or ih <= 0:
            return
        dpr = float(self.devicePixelRatioF() or 1.0)
        ck = (
            iw, ih, round(dpr, 2),
            _CURRENT_THEME, round(UI_SCALE, 3), TOKENS["bg_surface"],
            self.text(), self.isChecked(), self._hover, self.isEnabled(),
            self._dot_color.rgba() if self._dot_color is not None else 0,
        )
        pm = self._paint_cache_pm if self._paint_cache_key == ck else None
        if pm is None:
            pw = max(1, int(round(iw * dpr)))
            ph = max(1, int(round(ih * dpr)))
            pm = QtGui.QPixmap(pw, ph)
            pm.setDevicePixelRatio(dpr)
            pm.fill(QtCore.Qt.transparent)
            bp = QtGui.QPainter(pm)
            bp.setRenderHint(QtGui.QPainter.Antialiasing, True)
            bp.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
            w, h = float(iw), float(ih)
            if is_closure():
                self._paint_closure(bp, w, h)
            elif is_ursus():
                self._paint_ursus(bp, w, h)
            else:
                self._paint_terminal(bp, w, h)
            bp.end()
            self._paint_cache_key = ck
            self._paint_cache_pm = pm
        p = QtGui.QPainter(self)
        p.drawPixmap(0, 0, pm)
        p.end()


class HighlightCheckBox(QtWidgets.QWidget):
    """Square highlight checkbox placed top-left of portrait (16x16)."""

    clicked = QtCore.pyqtSignal()

    def __init__(self, checked=True, parent=None):
        super().__init__(parent)
        self._checked = bool(checked)
        self._hover = False
        self.setFixedSize(16, 16)
        self.setCursor(QtCore.Qt.PointingHandCursor)

    def is_checked(self):
        return self._checked

    def set_checked(self, on):
        on = bool(on)
        if on != self._checked:
            self._checked = on
            self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton:
            e.accept()
            self.clicked.emit()
            return
        super().mousePressEvent(e)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        box = QtCore.QRectF(1.5, 1.5, 13.0, 13.0)
        if is_closure():
            p.fillRect(self.rect(), QtGui.QColor(16, 18, 42, 238))
            bcol = QtGui.QColor(
                TOKENS["accent_pink"] if (self._checked and self._hover)
                else (TOKENS["accent_cyan"] if (self._checked or self._hover) else TOKENS["text_dim"])
            )
            p.setPen(QtGui.QPen(bcol, 1.2))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawRect(box)
            if self._checked:
                inner = box.adjusted(2.5, 2.5, -2.5, -2.5)
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor(TOKENS["accent_cyan"]))
                p.drawRect(inner)
                p.fillRect(QtCore.QRectF(inner.left(), inner.top(), inner.width(), 2.0),
                           QtGui.QColor(255, 255, 255, 140))
            p.end()
            return

        if is_ursus():
            p.fillRect(self.rect(), QtGui.QColor(20, 15, 13, 235))
            bcol = QtGui.QColor(TOKENS["rust_hi"] if (self._checked or self._hover) else TOKENS["text_dim"])
            p.setPen(QtGui.QPen(bcol, 1.2))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawRect(box)
            if self._checked:
                inner = box.adjusted(2.5, 2.5, -2.5, -2.5)
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor(TOKENS["accent_cyan"]))
                p.drawRect(inner)
            p.end()
            return

        # Terminal (Mint-green square checkbox)
        p.fillRect(self.rect(), QtGui.QColor(11, 12, 13, 232))
        bcol = QtGui.QColor(TOKENS["accent_cyan"] if (self._checked or self._hover) else TOKENS["text_dim"])
        p.setPen(QtGui.QPen(bcol, 1.1))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRect(box)
        if self._checked:
            inner = box.adjusted(2.5, 2.5, -2.5, -2.5)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(TOKENS["accent_cyan"]))
            p.drawRect(inner)
        p.end()


class PriorityBadge(QtWidgets.QWidget):
    """Clickable 2-tier shop highlight badge on squad cards: 关键 (Gold) <-> 追踪 (Mint/Cyan)."""

    clicked = QtCore.pyqtSignal()

    def __init__(self, is_key=False, parent=None):
        super().__init__(parent)
        self._is_key = bool(is_key)
        self._muted = False
        self._hover = False
        self.setFixedSize(max(50, scale_px(50)), max(20, scale_px(20)))
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self._sync_tip()

    def is_key(self):
        return self._is_key

    def set_key(self, on):
        on = bool(on)
        if on != self._is_key:
            self._is_key = on
            self._sync_tip()
            self.update()

    def set_muted(self, muted):
        muted = bool(muted)
        if muted != self._muted:
            self._muted = muted
            self.update()

    def _sync_tip(self):
        self.setToolTip(
            "当前档位：关键（商店金色重点高亮）\n点击切换为「追踪」"
            if self._is_key else
            "当前档位：追踪（商店青绿常规高亮）\n点击切换为「关键」"
        )

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton:
            e.accept()
            self.clicked.emit()
            return
        super().mousePressEvent(e)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r = QtCore.QRectF(0.6, 0.6, w - 1.2, h - 1.2)

        if self._is_key:
            if self._muted:
                bg = QtGui.QColor("#524018" if not self._hover else "#6c5420")
                bd = QtGui.QColor("#b8953c")
                fg = QtGui.QColor("#e8cf86")
            else:
                bg = QtGui.QColor("#ffd24c" if self._hover else "#f3b322")
                bd = QtGui.QColor("#fff0a8" if self._hover else "#ffe078")
                fg = QtGui.QColor("#1e1300")
            txt = "★关键" if w >= 42 else "关键"
        else:
            if self._muted:
                bg = QtGui.QColor(22, 24, 30, 225)
                bd = QtGui.QColor("#565c66")
                fg = QtGui.QColor("#9aa0aa")
            else:
                ac = QtGui.QColor(TOKENS["accent_cyan"])
                bg = QtGui.QColor(14, 42, 40, 238) if self._hover else QtGui.QColor(10, 28, 30, 230)
                bd = QtGui.QColor(TOKENS["accent_cyan_bright"] if self._hover else ac)
                fg = QtGui.QColor(TOKENS["accent_cyan_bright"] if self._hover else ac)
            txt = "追踪"

        if is_closure():
            rad = h / 2.0
            p.setPen(QtGui.QPen(bd, 1.1))
            p.setBrush(bg)
            p.drawRoundedRect(r, rad, rad)
        elif is_ursus():
            sl = 3.5
            poly = QtGui.QPolygonF([
                QtCore.QPointF(sl, 0.6),
                QtCore.QPointF(w - 0.6, 0.6),
                QtCore.QPointF(w - sl, h - 0.6),
                QtCore.QPointF(0.6, h - 0.6),
            ])
            p.setPen(QtGui.QPen(bd, 1.1))
            p.setBrush(bg)
            p.drawPolygon(poly)
        else:
            p.setPen(QtGui.QPen(bd, 1.0))
            p.setBrush(bg)
            p.drawRoundedRect(r, 2.5, 2.5)

        p.setFont(sans_font(11, bold=True))
        p.setPen(fg)
        p.drawText(r, QtCore.Qt.AlignCenter, txt)
        p.end()


class PactProgressWidget(QtWidgets.QWidget):
    """Pact progress bar across all 3 official Stronghold Protocol themes."""

    def __init__(self, name, count, need, active, core, icon_path="", bonus_tag="", parent=None):
        super().__init__(parent)
        self.name = name
        self.count = int(count)
        self.need = max(1, int(need))
        self.active = bool(active)
        self.core = bool(core)
        self.bonus_tag = str(bonus_tag or "")
        self._icon_path = icon_path or ""
        self._pm = _cached_icon(icon_path, 16) if icon_path else None
        self.setFixedHeight(48)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)

    def _paint_closure(self, p, w, h):
        accent = QtGui.QColor(TOKENS["accent_amber"] if (self.core and self.active) else TOKENS["accent_cyan"])
        dcx, dcy, rad = 19.0, h / 2.0, 14.5

        if self.active:
            aura = QtGui.QRadialGradient(dcx, dcy, rad + 4.5)
            c0 = QtGui.QColor(accent)
            c0.setAlpha(115)
            c1 = QtGui.QColor(accent)
            c1.setAlpha(0)
            aura.setColorAt(0.4, c0)
            aura.setColorAt(1.0, c1)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(aura)
            p.drawEllipse(QtCore.QPointF(dcx, dcy), rad + 4.5, rad + 4.5)

            orb = QtGui.QLinearGradient(dcx - rad, dcy - rad, dcx + rad, dcy + rad)
            if self.core:
                orb.setColorAt(0.0, QtGui.QColor("#ff3da8"))
                orb.setColorAt(0.45, QtGui.QColor("#f3b322"))
                orb.setColorAt(1.0, QtGui.QColor("#ffe380"))
            else:
                orb.setColorAt(0.0, QtGui.QColor("#2c32e6"))
                orb.setColorAt(0.65, QtGui.QColor("#00b8e6"))
                orb.setColorAt(1.0, QtGui.QColor("#7ff6ff"))
            p.setBrush(orb)
            p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 130), 1.0))
            p.drawEllipse(QtCore.QPointF(dcx, dcy), rad, rad)
        else:
            p.setBrush(QtGui.QColor("#141632"))
            p.setPen(QtGui.QPen(QtGui.QColor("#2c3160"), 1.2))
            p.drawEllipse(QtCore.QPointF(dcx, dcy), rad, rad)

        if self._pm is not None and not self._pm.isNull():
            sz = 16
            pm = (_cached_icon(self._icon_path, sz, "#ffffff") if self.active
                  else _cached_icon(self._icon_path, sz, "#7c82b4")) or self._pm
            p.drawPixmap(int(dcx - sz / 2), int(dcy - sz / 2), pm)

        bx = 42.0
        bw = max(20.0, w - bx - 4.0)

        p.setFont(sans_font(14, bold=self.active))
        p.setPen(QtGui.QColor(TOKENS["text_bright"] if self.active else TOKENS["text_secondary"]))
        fm = QtGui.QFontMetrics(p.font())
        nw = fm.width(self.name)
        p.drawText(QtCore.QRectF(bx, 2.0, bw - 58.0, 23.0),
                   QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, self.name)

        tag_x = bx + nw + 7.0
        if self.core and tag_x + 48.0 < bx + bw - 48.0:
            tag_r = QtCore.QRectF(tag_x, 4.0, 46.0, 19.0)
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["accent_amber"] if self.active else "#5b4a26"), 1.0))
            p.setBrush(QtGui.QColor("#2d1f0a" if self.active else "#191b3a"))
            p.drawRoundedRect(tag_r, 9.0, 9.0)
            p.setFont(pixel_font(11, bold=True, tracking=0.3))
            p.setPen(QtGui.QColor(TOKENS["accent_amber"] if self.active else "#9a8248"))
            p.drawText(tag_r, QtCore.Qt.AlignCenter, "CORE")
            tag_x += 52.0
        if self.bonus_tag:
            bf = sans_font(10, bold=True)
            bfm = QtGui.QFontMetrics(bf)
            btw = max(46.0, bfm.width(self.bonus_tag) + 12.0)
            if tag_x + btw < bx + bw - 48.0:
                br = QtCore.QRectF(tag_x, 4.0, btw, 19.0)
                p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["accent_cyan"]), 1.0))
                p.setBrush(QtGui.QColor("#13283d"))
                p.drawRoundedRect(br, 9.0, 9.0)
                p.setFont(bf)
                p.setPen(QtGui.QColor(TOKENS["accent_cyan_bright"]))
                p.drawText(br, QtCore.Qt.AlignCenter, self.bonus_tag)

        p.setFont(condensed_font(16, bold=True))
        p.setPen(accent if self.active else QtGui.QColor(TOKENS["text_dim"]))
        p.drawText(QtCore.QRectF(bx, 1.0, bw, 24.0),
                   QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, "%d/%d" % (self.count, self.need))

        bar_y, bar_h = 30.0, 11.0
        bar_rect = QtCore.QRectF(bx, bar_y, bw, bar_h)
        p.setPen(QtGui.QPen(QtGui.QColor("#2c3160"), 1.0))
        p.setBrush(QtGui.QColor("#10122a"))
        p.drawRoundedRect(bar_rect, 5.5, 5.5)

        ratio = max(0.0, min(1.0, self.count / float(self.need)))
        if ratio > 0.0:
            fw = max(8.0, bw * ratio)
            fr = QtCore.QRectF(bx + 0.5, bar_y + 0.5, min(bw - 1.0, fw), bar_h - 1.0)
            if self.active:
                if self.core:
                    draw_gloss_pill(p, fr, "#ffe380", "#f3b322", "#c88208", radius=5.0)
                else:
                    draw_gloss_pill(p, fr, TOKENS["accent_cyan_bright"],
                                    TOKENS["accent_cyan"], TOKENS["accent_cyan_dim"], radius=5.0)
            else:
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor("#3a4074"))
                p.drawRoundedRect(fr, 5.0, 5.0)

        if 1 < self.need <= 12:
            p.setPen(QtGui.QPen(QtGui.QColor("#0a0b1a"), 1.6))
            step = bw / float(self.need)
            for i in range(1, self.need):
                tx = round(bx + i * step)
                p.drawLine(QtCore.QPointF(tx, bar_y + 1.0), QtCore.QPointF(tx, bar_y + bar_h - 1.0))

    def _paint_ursus(self, p, w, h):
        accent = QtGui.QColor(TOKENS["rust_hi"] if (self.core and self.active) else TOKENS["accent_cyan"])
        dcx, dcy, rad = 19.0, h / 2.0, 14.0

        # Chamfered industrial badge disc (rust-red for active core, sage-mint for active extra)
        octa = chamfer_path(QtCore.QRectF(dcx - rad, dcy - rad, rad * 2, rad * 2), 4.5, 4.5, 4.5, 4.5)
        if self.active:
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["cream"]), 1.2))
            p.setBrush(QtGui.QColor(TOKENS["rust"] if self.core else "#4f7a6c"))
            p.drawPath(octa)
        else:
            p.setPen(QtGui.QPen(QtGui.QColor("#4a3e34"), 1.2))
            p.setBrush(QtGui.QColor("#1e1814"))
            p.drawPath(octa)

        if self._pm is not None and not self._pm.isNull():
            sz = 16
            pm = (_cached_icon(self._icon_path, sz, TOKENS["cream"]) if self.active
                  else _cached_icon(self._icon_path, sz, "#8a8278")) or self._pm
            p.drawPixmap(int(dcx - sz / 2), int(dcy - sz / 2), pm)

        bx = 42.0
        bw = max(20.0, w - bx - 4.0)

        p.setFont(sans_font(14, bold=self.active, italic=self.active))
        p.setPen(QtGui.QColor(TOKENS["cream"] if self.active else TOKENS["text_secondary"]))
        fm = QtGui.QFontMetrics(p.font())
        nw = fm.width(self.name)
        p.drawText(QtCore.QRectF(bx, 2.0, bw - 58.0, 23.0),
                   QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, self.name)

        tag_x = bx + nw + 7.0
        if self.core and tag_x + 48.0 < bx + bw - 48.0:
            tp = QtGui.QPolygonF([
                QtCore.QPointF(tag_x + 4.0, 4.0),
                QtCore.QPointF(tag_x + 48.0, 4.0),
                QtCore.QPointF(tag_x + 44.0, 23.0),
                QtCore.QPointF(tag_x, 23.0),
            ])
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(TOKENS["rust"] if self.active else "#3a2a22"))
            p.drawPolygon(tp)
            p.setFont(condensed_font(11, bold=True, italic=True))
            p.setPen(QtGui.QColor(TOKENS["cream"] if self.active else "#9a8273"))
            p.drawText(QtCore.QRectF(tag_x, 4.0, 48.0, 19.0), QtCore.Qt.AlignCenter, "CORE")
            tag_x += 53.0
        if self.bonus_tag:
            bf = sans_font(10, bold=True)
            bfm = QtGui.QFontMetrics(bf)
            btw = max(46.0, bfm.width(self.bonus_tag) + 12.0)
            if tag_x + btw < bx + bw - 48.0:
                br = QtCore.QRectF(tag_x, 4.0, btw, 19.0)
                p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["accent_cyan"]), 1.0))
                p.setBrush(QtGui.QColor("#24332e"))
                p.drawRect(br)
                p.setFont(bf)
                p.setPen(QtGui.QColor(TOKENS["accent_cyan_bright"]))
                p.drawText(br, QtCore.Qt.AlignCenter, self.bonus_tag)

        p.setFont(condensed_font(16, bold=True, italic=True))
        p.setPen(accent if self.active else QtGui.QColor(TOKENS["text_dim"]))
        p.drawText(QtCore.QRectF(bx, 1.0, bw, 24.0),
                   QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, "%d/%d" % (self.count, self.need))

        # Bold slanted constructivist progress bar
        bar_y, bar_h = 30.0, 10.0
        sl = 4.0
        track = QtGui.QPolygonF([
            QtCore.QPointF(bx + sl, bar_y),
            QtCore.QPointF(bx + bw, bar_y),
            QtCore.QPointF(bx + bw - sl, bar_y + bar_h),
            QtCore.QPointF(bx, bar_y + bar_h),
        ])
        p.setPen(QtGui.QPen(QtGui.QColor("#3e342c"), 1.0))
        p.setBrush(QtGui.QColor("#17120f"))
        p.drawPolygon(track)

        ratio = max(0.0, min(1.0, self.count / float(self.need)))
        if ratio > 0.0:
            fw = max(6.0, bw * ratio)
            fill = QtGui.QPolygonF([
                QtCore.QPointF(bx + sl, bar_y),
                QtCore.QPointF(bx + fw, bar_y),
                QtCore.QPointF(bx + max(0.0, fw - sl), bar_y + bar_h),
                QtCore.QPointF(bx, bar_y + bar_h),
            ])
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(accent if self.active else QtGui.QColor("#5c4e43"))
            p.drawPolygon(fill)

        if 1 < self.need <= 12:
            p.setPen(QtGui.QPen(QtGui.QColor("#110d0b"), 1.8))
            step = bw / float(self.need)
            for i in range(1, self.need):
                tx = bx + i * step
                p.drawLine(QtCore.QPointF(tx + 2.0, bar_y), QtCore.QPointF(tx - 2.0, bar_y + bar_h))

    def _paint_terminal(self, p, w, h):
        # Authentic Stronghold Protocol Terminal: glowing mint circular disc + segmented mint bar
        accent = QtGui.QColor(TOKENS["accent_amber"] if (self.core and self.active) else TOKENS["accent_cyan"])
        dcx, dcy, rad = 19.0, h / 2.0, 14.0

        if self.active:
            aura = QtGui.QRadialGradient(dcx, dcy, rad + 4.0)
            c0 = QtGui.QColor(accent)
            c0.setAlpha(95)
            c1 = QtGui.QColor(accent)
            c1.setAlpha(0)
            aura.setColorAt(0.45, c0)
            aura.setColorAt(1.0, c1)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(aura)
            p.drawEllipse(QtCore.QPointF(dcx, dcy), rad + 4.0, rad + 4.0)

            p.setBrush(accent)
            p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 120), 1.0))
            p.drawEllipse(QtCore.QPointF(dcx, dcy), rad, rad)
        else:
            p.setBrush(QtGui.QColor("#1e2023"))
            p.setPen(QtGui.QPen(QtGui.QColor("#3a3e43"), 1.2))
            p.drawEllipse(QtCore.QPointF(dcx, dcy), rad, rad)

        if self._pm is not None and not self._pm.isNull():
            sz = 16
            tint = ("#2a1d02" if self.core else TOKENS["accent_ink"]) if self.active else "#8a8f93"
            pm = _cached_icon(self._icon_path, sz, tint) or self._pm
            p.drawPixmap(int(dcx - sz / 2), int(dcy - sz / 2), pm)

        bx = 42.0
        bw = max(20.0, w - bx - 4.0)

        p.setFont(sans_font(14, bold=self.active))
        p.setPen(QtGui.QColor(TOKENS["text_bright"] if self.active else TOKENS["text_secondary"]))
        fm = QtGui.QFontMetrics(p.font())
        nw = fm.width(self.name)
        p.drawText(QtCore.QRectF(bx, 3.0, bw - 58.0, 23.0),
                   QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, self.name)

        tag_x = bx + nw + 7.0
        if self.core and tag_x + 46.0 < bx + bw - 48.0:
            p.setFont(condensed_font(11, bold=True))
            p.setPen(QtGui.QColor(TOKENS["accent_amber"] if self.active else "#75602e"))
            p.drawText(QtCore.QRectF(tag_x, 4.0, 46.0, 19.0),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, "CORE")
            tag_x += 44.0
        if self.bonus_tag:
            bf = sans_font(10, bold=True)
            bfm = QtGui.QFontMetrics(bf)
            btw = max(44.0, bfm.width(self.bonus_tag) + 10.0)
            if tag_x + btw < bx + bw - 48.0:
                br = QtCore.QRectF(tag_x, 4.0, btw, 19.0)
                p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["accent_cyan_dim"]), 1.0))
                p.setBrush(QtGui.QColor("#142824"))
                p.drawRect(br)
                p.setFont(bf)
                p.setPen(QtGui.QColor(TOKENS["accent_cyan_bright"]))
                p.drawText(br, QtCore.Qt.AlignCenter, self.bonus_tag)

        p.setFont(condensed_font(16, bold=True))
        p.setPen(accent if self.active else QtGui.QColor(TOKENS["text_dim"]))
        p.drawText(QtCore.QRectF(bx, 2.0, bw, 23.0),
                   QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, "%d/%d" % (self.count, self.need))

        bar_y, bar_h = 30.0, 9.0
        bar_rect = QtCore.QRectF(bx, bar_y, bw, bar_h)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor("#1e2124"))
        p.drawRect(bar_rect)

        ratio = max(0.0, min(1.0, self.count / float(self.need)))
        if ratio > 0.0:
            fw = bw * ratio
            if self.active:
                glow_bar = QtGui.QColor(accent)
                glow_bar.setAlpha(45)
                p.fillRect(QtCore.QRectF(bx, bar_y - 2.0, fw, bar_h + 4.0), glow_bar)
                p.fillRect(QtCore.QRectF(bx, bar_y, fw, bar_h), accent)
            else:
                p.fillRect(QtCore.QRectF(bx, bar_y, fw, bar_h), QtGui.QColor("#484e54"))

        if 1 < self.need <= 12:
            p.setPen(QtGui.QPen(QtGui.QColor("#0b0c0d"), 2.0))
            step = bw / float(self.need)
            for i in range(1, self.need):
                tx = round(bx + i * step)
                p.drawLine(QtCore.QPointF(tx, bar_y - 1.0), QtCore.QPointF(tx, bar_y + bar_h + 1.0))

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        w, h = float(self.width()), float(self.height())
        if is_closure():
            self._paint_closure(p, w, h)
        elif is_ursus():
            self._paint_ursus(p, w, h)
        else:
            self._paint_terminal(p, w, h)
        p.end()


# ---- Stylesheets (Closure Y2K / Ursus Constructivist / Terminal Mint HUD) ----
def _build_closure_stylesheet(t, sans, mono):
    pix = '"%s", "%s", "Consolas", %s, monospace' % (FONT_PIXEL, FONT_MONO, sans)
    return f"""
QMainWindow, QWidget#root {{
    background: {t["bg_canvas"]};
}}
QWidget {{
    color: {t["text_primary"]};
    font-family: {sans};
    font-size: 15px;
}}
QAbstractButton, QPushButton, QToolButton, QCheckBox, QRadioButton, QComboBox {{
    outline: none;
}}
QDialog, QMessageBox, QInputDialog {{
    background: {t["bg_panel_alt"]};
    color: {t["text_primary"]};
    border: 2px solid {t["win_frame"]};
}}
QMenu {{
    background: {t["bg_panel_alt"]};
    border: 1.5px solid {t["win_edge"]};
    border-top: 3px solid {t["accent_pink"]};
    border-radius: 6px;
    padding: 5px;
    color: {t["text_primary"]};
    font-size: 14px;
}}
QMenu::item {{
    padding: 7px 24px 7px 14px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background: {t["bg_surface_active"]};
    color: {t["accent_cyan_bright"]};
}}
QMenu::separator {{
    height: 1px;
    background: {t["border_default"]};
    margin: 4px 8px;
}}
QLabel#zoneTitle {{
    color: {t["text_bright"]};
    font-size: 16px;
    font-weight: 700;
    background: transparent;
}}
QLabel#panelSubEn {{
    color: {t["win_ink"]};
    font-family: {pix};
    font-size: 12px;
    font-weight: 600;
    background: transparent;
}}
QLabel#panelSub {{
    color: {t["text_secondary"]};
    font-family: {sans};
    font-size: 14px;
    font-weight: 600;
    background: transparent;
}}
QLabel#groupLabel {{
    color: {t["accent_cyan"]};
    font-family: {sans};
    font-size: 12px;
    font-weight: 700;
    background: transparent;
}}
QLabel#hint {{
    color: {t["text_dim"]};
    font-size: 13px;
    background: transparent;
}}
QLabel#emptyHint {{
    color: {t["text_secondary"]};
    font-size: 15px;
    padding: 24px;
    background: transparent;
}}
QLabel#result {{
    color: {t["win_ink"]};
    background: rgba(0, 0, 0, 75);
    border: 1px solid rgba(201, 204, 255, 65);
    border-radius: 10px;
    padding: 1px 9px;
    font-family: {sans};
    font-size: 13px;
    font-weight: 700;
}}
QLabel#saveTag {{
    color: {t["win_ink"]};
    background: transparent;
    padding: 0px;
    font-family: {sans};
    font-size: 13px;
}}
QLabel#brandTag {{
    background: rgba(0, 0, 0, 78);
    border: 1px solid rgba(201, 204, 255, 115);
    border-radius: 3px;
    color: {t["win_ink"]};
    font-family: {pix};
    font-size: 13px;
    font-weight: 700;
    padding: 2px 8px;
}}
QFrame#kpiBox {{
    background: #101014;
    border: 1.5px solid #df992b;
    border-top: 2px solid #df992b;
    border-radius: 5px;
}}
QLabel#heroKpiVal {{
    color: {t["accent_amber"]};
    font-family: {mono};
    font-size: 46px;
    font-weight: 700;
    background: transparent;
}}
QLabel#kpiVal {{
    color: {t["text_bright"]};
    font-family: {mono};
    font-size: 22px;
    font-weight: 700;
    background: transparent;
}}
QLabel#kpiLabel {{
    color: {t["text_secondary"]};
    font-family: {sans};
    font-size: 12px;
    font-weight: 600;
    background: transparent;
}}
QLineEdit {{
    background: rgba(10, 11, 26, 215);
    border: 1px solid #4950c8;
    border-radius: 16px;
    padding: 3px 14px;
    color: {t["text_bright"]};
    font-size: 14px;
    selection-background-color: rgba(0, 232, 248, 88);
    selection-color: {t["text_bright"]};
}}
QLineEdit:hover {{
    border-color: {t["win_cyan"]};
}}
QLineEdit:focus {{
    border: 1.5px solid {t["accent_cyan"]};
    background: #0d0f24;
}}
QToolButton#mini {{
    background: rgba(25, 27, 58, 210);
    border: 1px solid #3a4074;
    border-radius: 11px;
    padding: 0px 9px;
    color: {t["text_secondary"]};
    font-size: 13px;
}}
QToolButton#mini:hover {{
    color: {t["accent_cyan_bright"]};
    border-color: {t["accent_cyan"]};
    background: #252950;
}}
QToolButton#miniDanger {{
    background: rgba(59, 17, 44, 210);
    border: 1px solid rgba(255, 61, 168, 140);
    border-radius: 11px;
    padding: 0px 9px;
    color: #ffc2e2;
    font-size: 13px;
}}
QToolButton#miniDanger:hover {{
    color: #ffffff;
    background: {t["accent_pink"]};
    border-color: #ff8cd0;
}}
QToolButton#rm {{
    background: rgba(26, 29, 143, 225);
    border: 1px solid rgba(255, 255, 255, 80);
    border-radius: 0px;
    color: {t["win_ink"]};
    font-size: 13px;
    font-weight: 700;
    padding: 0px;
}}
QToolButton#rm:hover {{
    color: #001a20;
    background: {t["win_cyan"]};
    border-color: #ffffff;
}}
QPushButton {{
    background: {t["bg_surface"]};
    border: 1px solid #3a4074;
    border-radius: 13px;
    padding: 3px 12px;
    color: {t["text_primary"]};
    font-size: 14px;
}}
QPushButton:hover {{
    background: {t["bg_surface_hover"]};
    border-color: {t["accent_cyan"]};
    color: {t["text_bright"]};
}}
QPushButton#overlayBtn {{
    background: rgba(16, 18, 42, 220);
    border: 1px solid #5a62a0;
    border-radius: 15px;
    font-size: 14px;
    font-weight: 700;
    padding: 2px 15px;
    color: {t["text_secondary"]};
}}
QPushButton#overlayBtn:hover {{
    border-color: {t["accent_cyan"]};
    color: {t["text_bright"]};
}}
QPushButton#overlayBtn:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #9af9ff, stop:0.48 #00e8f8, stop:1 #00a6c8);
    border: 1px solid #9af9ff;
    color: {t["accent_ink"]};
}}
QPushButton#overlayBtn:checked:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #c8fcff, stop:0.50 #2eeeff, stop:1 #00b8dc);
    color: {t["accent_ink"]};
}}
QPushButton#obsBtn {{
    background: rgba(16, 18, 42, 220);
    border: 1px solid #5a62a0;
    border-radius: 15px;
    font-size: 14px;
    font-weight: 700;
    padding: 2px 15px;
    color: {t["text_secondary"]};
}}
QPushButton#obsBtn:hover {{
    border-color: {t["accent_cyan"]};
    color: {t["text_bright"]};
}}
QPushButton#obsBtn[obsActive="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #9af9ff, stop:0.48 #00e8f8, stop:1 #00a6c8);
    border: 1px solid #9af9ff;
    color: {t["accent_ink"]};
}}
QPushButton#obsBtn[obsActive="true"]:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #c8fcff, stop:0.50 #2eeeff, stop:1 #00b8dc);
    color: {t["accent_ink"]};
}}
QLabel#banWarn {{
    color: #ff7ab8;
    background: rgba(240, 71, 106, 36);
    border: 1px solid rgba(240, 71, 106, 150);
    border-radius: 9px;
    padding: 0px 7px;
    font-size: 12px;
    font-weight: 700;
}}
QPushButton#iconBtnCyan, QToolButton#iconBtnCyan {{
    background: {t["win_cyan"]};
    border-top: 1px solid rgba(255, 255, 255, 165);
    border-left: 1px solid rgba(255, 255, 255, 165);
    border-right: 1px solid rgba(0, 0, 0, 155);
    border-bottom: 1px solid rgba(0, 0, 0, 155);
    border-radius: 0px;
    color: #001a20;
    font-size: 15px;
    font-weight: 700;
    padding: 0px;
}}
QPushButton#iconBtnCyan:hover, QToolButton#iconBtnCyan:hover {{
    background: #8ff4ff;
    color: #001a20;
}}
QToolButton#iconBtnCyan::menu-indicator {{
    image: none;
    width: 0px;
}}
QPushButton#miniBtn {{
    padding: 2px 10px;
    border-radius: 12px;
    font-size: 13px;
}}
QPushButton#dangerBtn {{
    padding: 2px 10px;
    border-radius: 12px;
    font-size: 13px;
    border-color: rgba(240, 71, 106, 130);
    color: #ffb8cc;
}}
QPushButton#dangerBtn:hover {{
    background: {t["accent_pink"]};
    border-color: #ff8cd0;
    color: #ffffff;
}}
QPushButton#dangerBtn:disabled {{
    color: {t["text_dim"]};
    border-color: #252950;
    background: rgba(16, 18, 42, 140);
}}
QComboBox {{
    background: {t["bg_surface"]};
    border: 1px solid #3a4074;
    border-radius: 6px;
    padding: 3px 9px;
    color: {t["text_primary"]};
    font-size: 14px;
}}
QComboBox:hover {{
    background: {t["bg_surface_hover"]};
    border-color: {t["accent_cyan"]};
}}
QComboBox#squadCombo {{
    padding: 2px 24px 2px 10px;
    font-size: 14px;
}}
QComboBox::drop-down {{
    border: none;
    width: 0px;
}}
QComboBox::down-arrow {{
    image: none;
}}
QComboBox QAbstractItemView {{
    background: {t["bg_panel_alt"]};
    border: 1.5px solid {t["win_edge"]};
    selection-background-color: {t["bg_surface_active"]};
    selection-color: {t["accent_cyan_bright"]};
    color: {t["text_primary"]};
    font-size: 14px;
    outline: 0;
}}
QScrollArea, QScrollArea#gridScroll {{
    border: none;
    background: transparent;
}}
QScrollArea > QWidget > QWidget {{
    background: transparent;
}}
QAbstractScrollArea::corner {{
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 2px 0px;
}}
QScrollBar::handle:vertical {{
    background: #2e3360;
    border-radius: 3px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: {t["accent_cyan"]};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QFrame#settingsCard {{
    background: rgba(16, 18, 42, 225);
    border: 1.5px solid #333980;
    border-top: 2px solid {t["win_edge"]};
    border-radius: 8px;
}}
QPushButton#optBtn {{
    background: #171a38;
    border: 1px solid #3a4074;
    border-radius: 12px;
    padding: 4px 12px;
    color: {t["text_secondary"]};
    font-size: 13px;
    font-weight: 600;
}}
QPushButton#optBtn:hover {{
    background: #232756;
    border-color: {t["accent_cyan"]};
    color: #ffffff;
}}
QPushButton#optBtn:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #8af6ff, stop:0.50 #00e8f8, stop:1 #00a6c8);
    border: 1px solid #9af9ff;
    color: {t["accent_ink"]};
    font-weight: 700;
}}
QCheckBox#settingCheck {{
    color: {t["text_primary"]};
    font-size: 14px;
    font-weight: 600;
    spacing: 9px;
    background: transparent;
}}
QCheckBox#settingCheck::indicator {{
    width: 17px;
    height: 17px;
    border: 1.5px solid #4e569c;
    border-radius: 4px;
    background: #0d0f24;
}}
QCheckBox#settingCheck::indicator:hover {{
    border-color: {t["accent_cyan"]};
}}
QCheckBox#settingCheck::indicator:checked {{
    background: {t["accent_cyan"]};
    border: 1.5px solid #9af9ff;
}}
"""


def _build_ursus_stylesheet(t, sans, mono):
    return f"""
QMainWindow, QWidget#root {{
    background: {t["bg_canvas"]};
}}
QWidget {{
    color: {t["text_primary"]};
    font-family: {sans};
    font-size: 15px;
}}
QAbstractButton, QPushButton, QToolButton, QCheckBox, QRadioButton, QComboBox {{
    outline: none;
}}
QDialog, QMessageBox, QInputDialog {{
    background: {t["bg_panel_alt"]};
    color: {t["text_primary"]};
    border: 1px solid {t["border_default"]};
    border-top: 3px solid {t["rust"]};
}}
QMenu {{
    background: {t["bg_panel_alt"]};
    border: 1px solid {t["border_hover"]};
    border-top: 3px solid {t["rust"]};
    padding: 5px;
    color: {t["cream"]};
    font-size: 14px;
}}
QMenu::item {{
    padding: 7px 24px 7px 14px;
    border-radius: 0px;
}}
QMenu::item:selected {{
    background: {t["rust"]};
    color: {t["cream"]};
}}
QMenu::separator {{
    height: 1px;
    background: {t["border_default"]};
    margin: 4px 6px;
}}
QLabel#zoneTitle {{
    color: {t["cream"]};
    font-size: 16px;
    font-weight: 700;
    font-style: italic;
    background: transparent;
}}
QLabel#panelSubEn {{
    color: #f4d8c8;
    font-family: {mono};
    font-size: 12px;
    font-weight: 700;
    font-style: italic;
    background: transparent;
}}
QLabel#panelSub {{
    color: {t["text_secondary"]};
    font-family: {sans};
    font-size: 14px;
    font-weight: 600;
    background: transparent;
}}
QLabel#groupLabel {{
    color: {t["rust_hi"]};
    font-family: {sans};
    font-size: 12px;
    font-weight: 700;
    font-style: italic;
    background: transparent;
}}
QLabel#hint {{
    color: {t["text_dim"]};
    font-size: 13px;
    background: transparent;
}}
QLabel#emptyHint {{
    color: {t["text_secondary"]};
    font-size: 15px;
    padding: 24px;
    background: transparent;
}}
QLabel#result {{
    color: {t["cream"]};
    background: rgba(214, 72, 40, 52);
    border: 1px solid rgba(214, 72, 40, 145);
    padding: 1px 8px;
    font-family: {sans};
    font-size: 13px;
    font-weight: 700;
}}
QLabel#saveTag {{
    color: {t["text_secondary"]};
    background: transparent;
    padding: 0px;
    font-family: {sans};
    font-size: 13px;
}}
QLabel#brandTag {{
    background: {t["rust"]};
    border: none;
    color: {t["cream"]};
    font-family: {mono};
    font-size: 13px;
    font-weight: 800;
    font-style: italic;
    padding: 2px 9px;
}}
QFrame#kpiBox {{
    background: #1c1613;
    border: 1px solid {t["border_default"]};
    border-left: 3px solid {t["rust"]};
    border-right: 2px solid {t["rust"]};
}}
QLabel#heroKpiVal {{
    color: {t["accent_amber"]};
    font-family: {mono};
    font-size: 46px;
    font-weight: 700;
    font-style: italic;
    background: transparent;
}}
QLabel#kpiVal {{
    color: {t["cream"]};
    font-family: {mono};
    font-size: 22px;
    font-weight: 700;
    background: transparent;
}}
QLabel#kpiLabel {{
    color: {t["text_secondary"]};
    font-family: {sans};
    font-size: 12px;
    font-weight: 600;
    font-style: italic;
    background: transparent;
}}
QLineEdit {{
    background: rgba(20, 15, 13, 230);
    border: 1px solid {t["border_default"]};
    border-bottom: 2px solid {t["border_hover"]};
    border-radius: 0px;
    padding: 3px 12px;
    color: {t["cream"]};
    font-size: 14px;
    selection-background-color: {t["rust"]};
    selection-color: {t["cream"]};
}}
QLineEdit:hover {{
    border-bottom-color: {t["rust"]};
}}
QLineEdit:focus {{
    border-color: {t["rust"]};
    border-bottom: 2px solid {t["rust_hi"]};
    background: #1c1612;
}}
QToolButton#mini {{
    background: rgba(49, 40, 34, 180);
    border: 1px solid {t["border_default"]};
    padding: 0px 8px;
    color: {t["text_secondary"]};
    font-size: 13px;
}}
QToolButton#mini:hover {{
    color: {t["cream"]};
    border-color: {t["accent_cyan"]};
    background: #3b3129;
}}
QToolButton#miniDanger {{
    background: rgba(63, 23, 19, 210);
    border: 1px solid rgba(214, 72, 40, 150);
    padding: 0px 8px;
    color: {t["cream"]};
    font-size: 13px;
}}
QToolButton#miniDanger:hover {{
    background: {t["rust"]};
    color: #fffaf0;
}}
QToolButton#rm {{
    background: rgba(23, 18, 15, 225);
    border: 1px solid {t["border_default"]};
    color: {t["cream"]};
    font-size: 13px;
    font-weight: 700;
    padding: 0px;
}}
QToolButton#rm:hover {{
    background: {t["rust"]};
    color: #fffaf0;
    border-color: {t["rust_hi"]};
}}
QPushButton {{
    background: {t["bg_surface"]};
    border: 1px solid {t["border_default"]};
    border-radius: 0px;
    padding: 3px 11px;
    color: {t["cream"]};
    font-size: 14px;
}}
QPushButton:hover {{
    background: {t["bg_surface_hover"]};
    border-color: {t["rust"]};
    color: {t["text_bright"]};
}}
QPushButton#overlayBtn {{
    background: {t["bg_surface"]};
    border: 1px solid {t["border_default"]};
    border-left: 3px solid {t["text_dim"]};
    font-size: 14px;
    font-weight: 700;
    font-style: italic;
    padding: 2px 14px;
    color: {t["text_secondary"]};
}}
QPushButton#overlayBtn:hover {{
    border-color: {t["rust"]};
    color: {t["text_bright"]};
}}
QPushButton#overlayBtn:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ed5528, stop:1 #d64828);
    border: 1px solid #f0805c;
    border-left: 3px solid {t["cream"]};
    color: {t["cream"]};
}}
QPushButton#overlayBtn:checked:hover {{
    background: #f26032;
    color: #fffaf0;
}}
QPushButton#obsBtn {{
    background: {t["bg_surface"]};
    border: 1px solid {t["border_default"]};
    border-left: 3px solid {t["text_dim"]};
    font-size: 14px;
    font-weight: 700;
    font-style: italic;
    padding: 2px 14px;
    color: {t["text_secondary"]};
}}
QPushButton#obsBtn:hover {{
    border-color: {t["rust"]};
    color: {t["text_bright"]};
}}
QPushButton#obsBtn[obsActive="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ed5528, stop:1 #d64828);
    border: 1px solid #f0805c;
    border-left: 3px solid {t["cream"]};
    color: {t["cream"]};
}}
QPushButton#obsBtn[obsActive="true"]:hover {{
    background: #f26032;
    color: #fffaf0;
}}
QLabel#banWarn {{
    color: #ffb8ac;
    background: rgba(217, 72, 58, 45);
    border: 1px solid rgba(217, 72, 58, 165);
    padding: 0px 7px;
    font-size: 12px;
    font-weight: 700;
}}
QPushButton#iconBtnCyan, QToolButton#iconBtnCyan {{
    background: #2f3b37;
    border: 1px solid {t["accent_cyan"]};
    color: {t["accent_cyan_bright"]};
    font-size: 15px;
    font-weight: 700;
    padding: 0px;
}}
QPushButton#iconBtnCyan:hover, QToolButton#iconBtnCyan:hover {{
    background: {t["accent_cyan"]};
    color: {t["accent_ink"]};
}}
QToolButton#iconBtnCyan::menu-indicator {{
    image: none;
    width: 0px;
}}
QPushButton#miniBtn {{
    padding: 2px 9px;
    font-size: 13px;
}}
QPushButton#dangerBtn {{
    padding: 2px 9px;
    font-size: 13px;
    border-color: rgba(214, 72, 40, 140);
    color: #f5bfb0;
}}
QPushButton#dangerBtn:hover {{
    background: {t["rust"]};
    color: {t["cream"]};
}}
QPushButton#dangerBtn:disabled {{
    color: {t["text_dim"]};
    border-color: {t["border_subtle"]};
    background: rgba(25, 20, 17, 140);
}}
QComboBox {{
    background: {t["bg_surface"]};
    border: 1px solid {t["border_default"]};
    border-radius: 0px;
    padding: 3px 9px;
    color: {t["cream"]};
    font-size: 14px;
}}
QComboBox:hover {{
    background: {t["bg_surface_hover"]};
    border-color: {t["rust"]};
}}
QComboBox#squadCombo {{
    padding: 2px 24px 2px 9px;
    font-size: 14px;
}}
QComboBox::drop-down {{
    border: none;
    width: 0px;
}}
QComboBox::down-arrow {{
    image: none;
}}
QComboBox QAbstractItemView {{
    background: {t["bg_panel_alt"]};
    border: 1px solid {t["rust"]};
    selection-background-color: {t["rust"]};
    selection-color: {t["cream"]};
    color: {t["cream"]};
    font-size: 14px;
    outline: 0;
}}
QScrollArea, QScrollArea#gridScroll {{
    border: none;
    background: transparent;
}}
QScrollArea > QWidget > QWidget {{
    background: transparent;
}}
QAbstractScrollArea::corner {{
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 2px 0px;
}}
QScrollBar::handle:vertical {{
    background: #4a3e34;
    border-radius: 0px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: {t["rust"]};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QFrame#settingsCard {{
    background: #1a1411;
    border: 1px solid {t["border_default"]};
    border-left: 3px solid {t["rust"]};
}}
QPushButton#optBtn {{
    background: #231c18;
    border: 1px solid {t["border_default"]};
    border-radius: 0px;
    padding: 4px 12px;
    color: {t["text_secondary"]};
    font-size: 13px;
    font-weight: 600;
}}
QPushButton#optBtn:hover {{
    background: #312822;
    border-color: {t["rust"]};
    color: {t["cream"]};
}}
QPushButton#optBtn:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ed5528, stop:1 #d64828);
    border: 1px solid #f0805c;
    color: {t["cream"]};
    font-weight: 700;
}}
QCheckBox#settingCheck {{
    color: {t["cream"]};
    font-size: 14px;
    font-weight: 600;
    spacing: 9px;
    background: transparent;
}}
QCheckBox#settingCheck::indicator {{
    width: 17px;
    height: 17px;
    border: 1.5px solid #6e5f52;
    border-radius: 0px;
    background: #140f0c;
}}
QCheckBox#settingCheck::indicator:hover {{
    border-color: {t["rust_hi"]};
}}
QCheckBox#settingCheck::indicator:checked {{
    background: {t["rust"]};
    border: 1.5px solid {t["cream"]};
}}
"""


def _build_stylesheet_raw():
    t = TOKENS
    sans = '"%s", "%s", "Noto Sans SC", "Microsoft YaHei UI", "Segoe UI"' % (
        FONT_SANS, FONT_SANS_FALLBACK
    )
    mono = '"%s", "%s", "Consolas", %s, monospace' % (FONT_CONDENSED, FONT_MONO, sans)
    if is_closure():
        return _build_closure_stylesheet(t, sans, mono)
    if is_ursus():
        return _build_ursus_stylesheet(t, sans, mono)
    # Official Stronghold Protocol Terminal (charcoal + mint #22e3b2)
    return f"""
QMainWindow, QWidget#root {{
    background: {t["bg_canvas"]};
}}
QWidget {{
    color: {t["text_primary"]};
    font-family: {sans};
    font-size: 15px;
}}
QAbstractButton, QPushButton, QToolButton, QCheckBox, QRadioButton, QComboBox {{
    outline: none;
}}
QDialog, QMessageBox, QInputDialog {{
    background: {t["bg_panel"]};
    color: {t["text_primary"]};
    border: 1px solid {t["border_default"]};
}}
QMenu {{
    background: {t["bg_panel_alt"]};
    border: 1px solid {t["accent_cyan"]};
    padding: 5px;
    color: {t["text_primary"]};
    font-size: 14px;
}}
QMenu::item {{
    padding: 7px 24px 7px 14px;
    border-radius: 2px;
}}
QMenu::item:selected {{
    background: {t["bg_surface_active"]};
    color: {t["accent_cyan_bright"]};
}}
QMenu::separator {{
    height: 1px;
    background: {t["border_subtle"]};
    margin: 4px 6px;
}}
QLabel#zoneTitle {{
    color: {t["text_bright"]};
    font-size: 16px;
    font-weight: 700;
    background: transparent;
}}
QLabel#panelSubEn {{
    color: {t["text_secondary"]};
    font-family: {mono};
    font-size: 12px;
    font-weight: 600;
    background: transparent;
}}
QLabel#panelSub {{
    color: {t["text_secondary"]};
    font-family: {sans};
    font-size: 14px;
    font-weight: 600;
    background: transparent;
}}
QLabel#groupLabel {{
    color: {t["text_secondary"]};
    font-family: {sans};
    font-size: 12px;
    font-weight: 700;
    background: transparent;
}}
QLabel#hint {{
    color: {t["text_dim"]};
    font-size: 13px;
    background: transparent;
}}
QLabel#emptyHint {{
    color: {t["text_secondary"]};
    font-size: 15px;
    padding: 24px;
    background: transparent;
}}
QLabel#result {{
    color: {t["accent_cyan"]};
    background: rgba(34, 227, 178, 22);
    border: 1px solid rgba(34, 227, 178, 85);
    border-radius: 2px;
    padding: 1px 8px;
    font-family: {sans};
    font-size: 13px;
    font-weight: 700;
}}
QLabel#saveTag {{
    color: {t["text_secondary"]};
    background: transparent;
    padding: 0px;
    font-family: {sans};
    font-size: 13px;
}}
QLabel#brandTag {{
    background: {t["accent_cyan"]};
    border: none;
    border-radius: 2px;
    color: {t["accent_ink"]};
    font-family: {mono};
    font-size: 13px;
    font-weight: 800;
    padding: 2px 8px;
}}
QFrame#kpiBox {{
    background: #16181a;
    border: 1px solid {t["border_default"]};
    border-left: 2px solid {t["accent_cyan"]};
    border-radius: 2px;
}}
QLabel#heroKpiVal {{
    color: {t["accent_amber"]};
    font-family: {mono};
    font-size: 46px;
    font-weight: 700;
    background: transparent;
}}
QLabel#kpiVal {{
    color: {t["text_bright"]};
    font-family: {mono};
    font-size: 22px;
    font-weight: 700;
    background: transparent;
}}
QLabel#kpiLabel {{
    color: {t["text_secondary"]};
    font-family: {sans};
    font-size: 12px;
    font-weight: 600;
    background: transparent;
}}
QLineEdit {{
    background: #131416;
    border: 1px solid {t["border_default"]};
    border-radius: 2px;
    padding: 3px 12px;
    color: {t["text_bright"]};
    font-size: 14px;
    selection-background-color: {t["accent_cyan_dim"]};
    selection-color: {t["text_bright"]};
}}
QLineEdit:hover {{
    border-color: {t["border_hover"]};
}}
QLineEdit:focus {{
    border: 1px solid {t["accent_cyan"]};
    background: #16181a;
}}
QToolButton#mini {{
    background: #24272a;
    border: 1px solid {t["border_default"]};
    border-radius: 2px;
    padding: 0px 8px;
    color: {t["text_secondary"]};
    font-size: 13px;
}}
QToolButton#mini:hover {{
    color: {t["accent_cyan_bright"]};
    border-color: {t["accent_cyan"]};
}}
QToolButton#miniDanger {{
    background: #24272a;
    border: 1px solid {t["border_default"]};
    border-radius: 2px;
    padding: 0px 8px;
    color: {t["text_secondary"]};
    font-size: 13px;
}}
QToolButton#miniDanger:hover {{
    color: #ffd9da;
    border-color: {t["accent_danger"]};
    background: {t["bg_danger_tint"]};
}}
QToolButton#rm {{
    background: rgba(11, 12, 13, 215);
    border: 1px solid {t["border_default"]};
    color: {t["text_secondary"]};
    font-size: 13px;
    font-weight: 700;
    padding: 0px;
}}
QToolButton#rm:hover {{
    color: #ffffff;
    background: {t["accent_danger"]};
    border-color: {t["accent_danger"]};
}}
QPushButton {{
    background: {t["bg_surface"]};
    border: 1px solid {t["border_default"]};
    border-radius: 2px;
    padding: 3px 11px;
    color: {t["text_primary"]};
    font-size: 14px;
}}
QPushButton:hover {{
    background: {t["bg_surface_hover"]};
    border-color: {t["border_hover"]};
    color: {t["text_bright"]};
}}
QPushButton#overlayBtn {{
    background: {t["bg_surface"]};
    border: 1px solid {t["border_default"]};
    border-left: 3px solid {t["text_dim"]};
    font-size: 14px;
    font-weight: 700;
    padding: 2px 14px;
    color: {t["text_secondary"]};
}}
QPushButton#overlayBtn:hover {{
    border-color: {t["border_hover"]};
    color: {t["text_bright"]};
}}
QPushButton#overlayBtn:checked {{
    background: {t["bg_emerald_tint"]};
    border: 1px solid {t["accent_cyan_dim"]};
    border-left: 3px solid {t["accent_cyan"]};
    color: {t["accent_cyan_bright"]};
}}
QPushButton#overlayBtn:checked:hover {{
    background: #123e33;
    color: #d6fff4;
}}
QPushButton#obsBtn {{
    background: {t["bg_surface"]};
    border: 1px solid {t["border_default"]};
    border-left: 3px solid {t["text_dim"]};
    font-size: 14px;
    font-weight: 700;
    padding: 2px 14px;
    color: {t["text_secondary"]};
}}
QPushButton#obsBtn:hover {{
    border-color: {t["border_hover"]};
    color: {t["text_bright"]};
}}
QPushButton#obsBtn[obsActive="true"] {{
    background: {t["bg_emerald_tint"]};
    border: 1px solid {t["accent_cyan_dim"]};
    border-left: 3px solid {t["accent_cyan"]};
    color: {t["accent_cyan_bright"]};
}}
QPushButton#obsBtn[obsActive="true"]:hover {{
    background: #123e33;
    color: #d6fff4;
}}
QLabel#banWarn {{
    color: #ff8e92;
    background: rgba(229, 72, 77, 36);
    border: 1px solid rgba(229, 72, 77, 150);
    border-radius: 2px;
    padding: 0px 7px;
    font-size: 12px;
    font-weight: 700;
}}
QPushButton#iconBtnCyan, QToolButton#iconBtnCyan {{
    background: {t["bg_surface"]};
    border: 1px solid {t["border_default"]};
    border-radius: 2px;
    color: {t["text_secondary"]};
    font-size: 15px;
    padding: 0px;
}}
QPushButton#iconBtnCyan:hover, QToolButton#iconBtnCyan:hover {{
    color: {t["accent_cyan_bright"]};
    border-color: {t["accent_cyan"]};
    background: {t["bg_surface_hover"]};
}}
QToolButton#iconBtnCyan::menu-indicator {{
    image: none;
    width: 0px;
}}
QPushButton#miniBtn {{
    padding: 2px 9px;
    font-size: 13px;
}}
QPushButton#dangerBtn {{
    padding: 2px 9px;
    font-size: 13px;
}}
QPushButton#dangerBtn:hover {{
    background: {t["bg_danger_tint"]};
    border-color: {t["accent_danger"]};
    color: #ffd9da;
}}
QPushButton#dangerBtn:disabled {{
    color: {t["text_dim"]};
    border-color: {t["border_subtle"]};
    background: rgba(19, 20, 22, 140);
}}
QComboBox {{
    background: {t["bg_surface"]};
    border: 1px solid {t["border_default"]};
    border-radius: 2px;
    padding: 3px 9px;
    color: {t["text_primary"]};
    font-size: 14px;
}}
QComboBox:hover {{
    background: {t["bg_surface_hover"]};
    border-color: {t["border_hover"]};
}}
QComboBox#squadCombo {{
    padding: 2px 24px 2px 9px;
    font-size: 14px;
}}
QComboBox::drop-down {{
    border: none;
    width: 0px;
}}
QComboBox::down-arrow {{
    image: none;
}}
QComboBox QAbstractItemView {{
    background: {t["bg_panel_alt"]};
    border: 1px solid {t["accent_cyan"]};
    selection-background-color: {t["bg_surface_active"]};
    selection-color: {t["accent_cyan_bright"]};
    color: {t["text_primary"]};
    font-size: 14px;
    outline: 0;
}}
QScrollArea, QScrollArea#gridScroll {{
    border: none;
    background: transparent;
}}
QScrollArea > QWidget > QWidget {{
    background: transparent;
}}
QAbstractScrollArea::corner {{
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 2px 0px;
}}
QScrollBar::handle:vertical {{
    background: #303438;
    border-radius: 2px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: {t["accent_cyan"]};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QFrame#settingsCard {{
    background: #141618;
    border: 1px solid {t["border_default"]};
    border-left: 2.5px solid {t["accent_cyan"]};
    border-radius: 2px;
}}
QPushButton#optBtn {{
    background: #1b1d20;
    border: 1px solid {t["border_default"]};
    border-radius: 2px;
    padding: 4px 12px;
    color: {t["text_secondary"]};
    font-size: 13px;
    font-weight: 600;
}}
QPushButton#optBtn:hover {{
    background: #24272a;
    border-color: {t["accent_cyan"]};
    color: {t["text_bright"]};
}}
QPushButton#optBtn:checked {{
    background: {t["bg_emerald_tint"]};
    border: 1px solid {t["accent_cyan"]};
    color: {t["accent_cyan_bright"]};
    font-weight: 700;
}}
QCheckBox#settingCheck {{
    color: {t["text_primary"]};
    font-size: 14px;
    font-weight: 600;
    spacing: 9px;
    background: transparent;
}}
QCheckBox#settingCheck::indicator {{
    width: 17px;
    height: 17px;
    border: 1.5px solid #4a5056;
    border-radius: 2px;
    background: #101214;
}}
QCheckBox#settingCheck::indicator:hover {{
    border-color: {t["accent_cyan"]};
}}
QCheckBox#settingCheck::indicator:checked {{
    background: {t["accent_cyan"]};
    border: 1.5px solid {t["accent_cyan_bright"]};
}}
"""
