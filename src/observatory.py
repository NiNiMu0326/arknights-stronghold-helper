# -*- coding: utf-8 -*-
"""观星（反推 / 预测）内嵌主工作区面板（单局独立种子）。

工作流：
  · 内嵌于主界面「观星」Tab，右侧常驻「编队」面板；计算线程与自动反推选项已合并入右上角 ⚙ 系统设置。
  · 顶部右侧提供「启动观星 / 关闭观星」联动开关，开启后自动联动游戏内简报识别、回合提醒与按 T 敌情排除；
    关闭时不弹游戏内 HUD 也不拦截按 T。
  · 反推页：
      - 左侧「本局简报」：5 核心禁用 + 5 次要禁用 + 1 首领 + 3 特训敌人，底部展示本局作战地图；
      - 右侧「可能的上怪」：直接按当前简报（3 个特训 + 特异）与回合活跃槽位（1~2 仅普通，3 普通+精英，
        4+ 特训+普通+精英）从第 1 回合开始列出可能出现的敌人；漏看可用上方「›」切到下一回合，
        在反推前、反推中或反推后都可填写；一旦候选收窄到唯一种子，自动填入种子并切换到「预测」页。
  · 预测页：展示/手填本局种子，查看本局简报（战场地图 / 首领 / 特训 / 禁用盟约）、15 回合敌人与出怪路线。

界面全部使用 ui_theme 主题件（ZoneSurface / ZoneHeader / SkewFilterButton / #optBtn / #overlayBtn），
切主题时 Planner.apply_theme() 会回来调 _apply_style()。
"""
import html as _html
import json
import math
import os
import re
import threading
import time

import numpy as np
from PyQt5 import QtCore, QtGui, QtWidgets

import seed_engine
from pacts_core import data_file, resource_dir, user_dir
from ui_theme import (TOKENS, SkewFilterButton, ZoneHeader, ZoneSurface,
                      apply_window_chrome_theme, build_stylesheet, chamfer_path, condensed_font,
                      draw_diagonal_stripes, draw_rivet, draw_y2k_bar,
                      install_line_edit_arrow_nav,
                      is_closure, is_ursus, qss_px, sans_font, scale_px, scale_qss)

_C = TOKENS

# 槽位元数据：(预测字段, 中文名, 点色 token)
_SLOT_META = {
    "special": ("特训怪", "accent_amber"),
    "normal": ("普通怪", "text_secondary"),
    "elite": ("精英怪", "accent_pink"),
}
_FIELD_SHORT = {
    "type": "特性",
    "special": "特训",
    "normal": "普通",
    "elite": "精英",
}
_PICK_CAP = 2000       # 候选过多时统计前 N 个（常规简报通常在百个以内，全量精确统计）

_ROLE_LABELS = {
    "special": "特训",
    "normal": "普通",
    "elite": "精英",
    "fixed": "固定",
    "boss": "首领",
}
_ROLE_ORDER = ("special", "elite", "normal", "fixed", "boss")
_ENTRY_COLOR = "#8B84FF"
_PATH_PALETTE = (
    "#38E8FF",  # 航线/路线 1：亮青蓝
    "#FFB830",  # 航线/路线 2：琥珀金
    "#FF5EA8",  # 航线/路线 3：玫红
    "#52E59B",  # 航线/路线 4：薄荷绿
    "#B48CFF",  # 航线/路线 5：薰衣紫
    "#FF784E",  # 航线/路线 6：珊瑚橙
)


def _path_palette_color(rank):
    return _PATH_PALETTE[int(rank) % len(_PATH_PALETTE)]
_BOSS_COLOR = "#F05A5A"

# 观星专用样式：只写全局主题表里没有的控件，避免覆盖 #optBtn / #miniBtn / #overlayBtn 的主题规则。
_QSS_BASE = """
    QDialog#obsDialog { background: %(bg_canvas)s; }
    QWidget#obsPanel { background: transparent; }
    QAbstractButton, QPushButton, QToolButton, QCheckBox, QRadioButton { outline: none; }
    QTableWidget#obsTable { background: transparent; alternate-background-color: rgba(255,255,255,10);
                            color: %(text_primary)s; border: none; gridline-color: transparent;
                            selection-background-color: %(bg_surface_active)s;
                            selection-color: %(text_bright)s; }
    QTableWidget#obsTable::item { border-bottom: 1px solid %(border_subtle)s; padding: 2px 2px; }
    QTableWidget#obsTable::item:hover { background: %(bg_surface_hover)s; }
    QTableWidget#obsTable::item:selected { background: %(bg_surface_active)s; color: %(text_bright)s; }
    QTableWidget#obsTable QHeaderView { background-color: %(bg_panel_alt)s; border: none; }
    QTableWidget#obsTable QHeaderView::section {
        background-color: %(bg_panel_alt)s;
        color: %(text_secondary)s;
        border: none;
        border-bottom: 1px solid %(border_default)s;
        padding: 5px 6px;
        font-weight: 600;
    }
    QHeaderView { background-color: %(bg_panel_alt)s; border: none; }
    QHeaderView::section { background-color: %(bg_panel_alt)s; color: %(text_secondary)s;
                           border: none; border-bottom: 1px solid %(border_default)s;
                           padding: 5px 6px; font-weight: 600; }
    QTableCornerButton::section { background-color: %(bg_panel_alt)s; border: none; }
    QSplitter::handle { background: transparent; }
    QProgressBar#obsBar { background: %(bg_well)s; border: none; border-radius: 2px; }
    QProgressBar#obsBar::chunk { background: %(accent_cyan)s; border-radius: 2px; }
    QLabel#obsDim { color: %(text_dim)s; background: transparent; }
    QLabel#obsNote { color: %(text_secondary)s; background: transparent; }
    QLabel#obsCountDone { color: %(accent_cyan_bright)s; background: transparent; }
    QLabel#obsWarnText { color: %(accent_amber)s; background: transparent; }
    QLabel#obsSeedBanner { color: %(accent_cyan_bright)s; background: transparent; }
    QWidget#obsCell { background: transparent; }
    QLabel#obsCellType { background: transparent; color: %(accent_cyan_bright)s; }
    QLabel#obsCellSpecial { background: transparent; color: %(accent_amber)s; }
    QLabel#obsCellElite { background: transparent; color: %(accent_pink)s; }
    QLabel#obsCellNormal { background: transparent; color: %(text_primary)s; }
    QLabel#obsCellBoss { background: transparent; color: #F05A5A; }
    QLabel#obsCellBossLight { background: transparent; color: #D9363E; }
    QLabel#obsCellCount { background: transparent; color: %(text_dim)s; }
    QLabel#obsScanBadge { color: %(accent_amber)s; background: transparent; }
    QFrame#obsEnemyChip { border-radius: 6px; border: 1px solid %(border_subtle)s; background: %(bg_surface)s; }
    QFrame#obsRoundChip { border-radius: 5px; background: %(bg_panel_alt)s; border: 1px solid %(border_subtle)s; }
    QLineEdit#obsSeedInput { background: %(bg_surface)s; border: 1px solid %(border_default)s;
                             border-radius: 6px; padding: 2px 8px; color: %(text_bright)s;
                             selection-background-color: %(accent_cyan)s;
                             selection-color: %(accent_ink)s; }
    QLineEdit#obsSeedInput:focus { border-color: %(accent_cyan)s; }
    QFrame#obsBanner { background: %(bg_surface)s; border: 1px solid %(border_default)s;
                       border-radius: 6px; }
    QFrame#obsBriefCard { background: %(bg_panel_alt)s; border: 1px solid %(border_subtle)s;
                          border-radius: 8px; }
    QFrame#obsWaveLegend { background: %(bg_surface)s; border: 1px solid %(border_subtle)s;
                           border-radius: 7px; }
    QPushButton#obsRouteChip { background: %(bg_surface)s; border: 1px solid %(border_default)s;
                               border-radius: 11px; padding: 1px 9px; color: %(text_secondary)s; }
    QPushButton#obsRouteChip:hover { border-color: %(accent_cyan)s; color: %(text_bright)s;
                                     background: %(bg_surface_hover)s; }
    QPushButton#obsRouteChip:checked { background: %(bg_surface_active)s; border: 1px solid %(accent_cyan)s;
                                       color: %(text_bright)s; }
    QFrame#obsWarnBox { background: %(bg_surface)s; border: 1px solid %(accent_amber)s;
                        border-radius: 6px; }
    QPushButton#obsStageBtn { background: %(bg_surface)s; border: 1px solid %(border_default)s;
                              border-radius: 10px; padding: 2px 9px 2px 4px; color: %(text_primary)s; }
    QPushButton#obsStageBtn:hover { border-color: %(accent_cyan)s; color: %(text_bright)s;
                                    background: %(bg_surface_hover)s; }
    QFrame#obsMapBox { background: %(bg_surface)s; border: 1px solid %(border_subtle)s;
                       border-radius: 7px; }
    QFrame#obsMapBox:hover { border-color: %(accent_cyan)s; background: %(bg_surface_hover)s; }
    QFrame#obsMapEmpty { background: %(bg_panel_alt)s; border: 1px dashed %(border_subtle)s;
                         border-radius: 7px; }
    QFrame#obsMapPopup { background: %(bg_panel)s; border: 1px solid %(accent_cyan)s;
                         border-radius: 8px; }
    QFrame#obsTypePill { background: %(bg_surface)s; border: 1px solid %(border_default)s;
                         border-radius: 12px; }
    QFrame#obsBondPill { background: %(bg_surface)s; border: 1px solid %(border_subtle)s;
                         border-radius: 10px; }
    QFrame#obsBossHover { background: transparent; border: 1px solid transparent;
                          border-radius: 8px; }
    QFrame#obsBossHover:hover { background: %(bg_surface)s; border: 1px solid %(accent_cyan)s; }
    QFrame#obsDetBox { background: %(bg_panel_alt)s; border: 1px solid %(border_subtle)s;
                       border-radius: 6px; }
    QPushButton#obsBossPill { background: %(bg_surface)s; border: 1px solid %(border_subtle)s;
                              border-radius: 12px; padding: 2px 10px 2px 6px; color: %(text_secondary)s; }
    QPushButton#obsBossPill:hover { border-color: %(accent_cyan)s; color: %(text_bright)s;
                                    background: %(bg_surface_hover)s; }
    QPushButton#obsBossPill:checked { background: %(bg_surface_active)s; color: %(text_bright)s;
                                      border: 1px solid %(accent_cyan)s; font-weight: 600; }
    QPushButton#obsTag { background: %(bg_surface)s; border: 1px solid %(border_default)s;
                         border-radius: 10px; padding: 2px 9px; color: %(text_primary)s;
                         font-size: 11px; }
    QPushButton#obsTag:hover { border-color: %(accent_amber)s; color: %(text_bright)s;
                               background: %(bg_surface_hover)s; }
    QFrame#obsSpawnRow { background: transparent; border-radius: 4px; }
    QFrame#obsSpawnRow[hovered="true"] { background: %(bg_surface_hover)s; }
    QFrame#obsSpawnRow[pinned="true"] { background: %(bg_surface_active)s; }
    QScrollArea { background: transparent; border: none; }
    QScrollArea > QWidget > QWidget { background: transparent; }
    QScrollBar:vertical { background: transparent; width: 6px; margin: 2px 0; }
    QScrollBar::handle:vertical { background: %(border_default)s; border-radius: 3px; min-height: 24px; }
    QScrollBar::handle:vertical:hover { background: %(accent_cyan)s; }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
    QScrollBar:horizontal { background: transparent; height: 6px; margin: 0 2px; }
    QScrollBar::handle:horizontal { background: %(border_default)s; border-radius: 3px; min-width: 24px; }
    QScrollBar::handle:horizontal:hover { background: %(accent_cyan)s; }
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }
    QWidget { color: %(text_primary)s; }
"""

_QSS_STANDALONE = """
    QLabel#groupLabel { color: %(accent_cyan)s; background: transparent; }
    QLabel#zoneTitle { color: %(text_bright)s; background: transparent; }
    QLabel#panelSubEn { color: %(win_ink)s; background: transparent; }
    QPushButton#optBtn { background: %(bg_surface)s; border: 1px solid %(border_default)s;
                         border-radius: 12px; padding: 4px 12px; color: %(text_secondary)s; }
    QPushButton#optBtn:hover { border-color: %(accent_cyan)s; color: %(text_bright)s;
                               background: %(bg_surface_hover)s; }
    QPushButton#optBtn:checked { background: %(accent_cyan)s; color: %(accent_ink)s;
                                 border: 1px solid %(accent_cyan_bright)s; }
    QPushButton#miniBtn { background: %(bg_surface)s; border: 1px solid %(border_subtle)s;
                          border-radius: 12px; padding: 2px 10px; color: %(text_secondary)s; }
    QPushButton#miniBtn:hover { border-color: %(accent_cyan)s; color: %(text_bright)s; }
    QPushButton#overlayBtn { background: %(bg_surface)s; border: 1px solid %(border_default)s;
                             border-radius: 15px; font-size: 14px; font-weight: 700;
                             padding: 2px 15px; color: %(text_secondary)s; }
    QPushButton#overlayBtn:hover { border-color: %(accent_cyan)s; color: %(text_bright)s; }
    QPushButton#overlayBtn:checked { background: %(accent_cyan)s; color: %(accent_ink)s;
                                     border: 1px solid %(accent_cyan_bright)s; }
    QCheckBox#settingCheck { color: %(text_primary)s; background: transparent; }
"""


def _state_path():
    return os.path.join(user_dir(), "observatory.json")


# ---------------------------------------------------------------- 主题小件
def _mini(text, tip="", danger=False, h=28):
    b = QtWidgets.QPushButton(text)
    b.setObjectName("dangerBtn" if danger else "miniBtn")
    b.setCursor(QtCore.Qt.PointingHandCursor)
    b.setFixedHeight(h)
    if tip:
        b.setToolTip(tip)
    return b


def _chip(text, h=30, dot=None, core=False, center=False, tip=""):
    b = SkewFilterButton(text, dot_color=dot, core=core, center_text=center)
    b.setFixedHeight(h)
    b.setMinimumWidth(0)
    b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
    if tip:
        b.setToolTip(tip)
    return b


def _card(title, en, wm="", align="tr", extra=None):
    """主题卡片：ZoneSurface 画外壳，ZoneHeader 放标题。"""
    box = ZoneSurface(watermark=wm, wm_align=align)
    box.setObjectName("panel")
    lay = QtWidgets.QVBoxLayout(box)
    lay.setContentsMargins(12, 5, 12, 10)
    lay.setSpacing(6)
    head = QtWidgets.QHBoxLayout()
    head.setSpacing(6)
    hdr = ZoneHeader(title, en)
    head.addWidget(hdr, 0, QtCore.Qt.AlignVCenter)
    head.addStretch(1)
    if extra is not None:
        head.addWidget(extra, 0, QtCore.Qt.AlignVCenter)
    lay.addLayout(head)
    return box, lay, hdr


def _clear_layout(lay):
    while lay.count():
        item = lay.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


class Stepper(QtWidgets.QWidget):
    """‹  值  ›  的步进器（局数 / 人数 / 回合 / 线程）。"""

    changed = QtCore.pyqtSignal(int)

    def __init__(self, lo, hi, value, fmt, parent=None, width=84):
        super().__init__(parent)
        self._lo, self._hi = int(lo), int(hi)
        self._val = max(self._lo, min(self._hi, int(value)))
        h = QtWidgets.QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        self.btn_prev = _mini("‹", "", h=28)
        self.btn_prev.setFixedWidth(28)
        self.lbl = QtWidgets.QLabel("")
        self.lbl.setFont(sans_font(13, bold=True))
        self.lbl.setMinimumWidth(int(width))
        self.lbl.setAlignment(QtCore.Qt.AlignCenter)
        self.btn_next = _mini("›", "", h=28)
        self.btn_next.setFixedWidth(28)
        h.addWidget(self.btn_prev)
        h.addWidget(self.lbl)
        h.addWidget(self.btn_next)
        self._fmt = fmt
        self.btn_prev.clicked.connect(lambda: self._step(-1))
        self.btn_next.clicked.connect(lambda: self._step(1))
        self._refresh()

    def _step(self, d):
        v = max(self._lo, min(self._hi, self._val + d))
        if v == self._val:
            return
        self._val = v
        self._refresh()
        self.changed.emit(v)

    def _refresh(self):
        self.lbl.setText(self._fmt % self._val)

    def value(self):
        return self._val

    def set_value(self, v):
        v = max(self._lo, min(self._hi, int(v)))
        if v != self._val:
            self._val = v
            self._refresh()

    def setEnabled(self, on):        # noqa: N802 - Qt 命名
        super().setEnabled(bool(on))
        for w in (self.btn_prev, self.btn_next, self.lbl):
            w.setEnabled(bool(on))


# ---------------------------------------------------------------- 图标与格式工具
def _parse_live_round(raw):
    """把 MatchWatcher 识别到的回合值（int / '5' / 'R5' / '第5回合' / '??'）规范化为 1..15 整数，无效返回 None。"""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if "?" in s or "？" in s or "隐秘" in s:
        return 15
    m = re.match(r"^(?:[Rr]|第\s*)?(\d{1,2})(?:\s*回合)?$", s)
    if not m:
        return None
    v = int(m.group(1))
    return v if 1 <= v <= 15 else None


def _fmt_count(rng):
    if rng is None:
        return ""
    if isinstance(rng, (tuple, list)):
        lo, hi = int(rng[0]), int(rng[1])
        return str(lo) if lo == hi else ("%d–%d" % (lo, hi))
    return str(int(rng))


def _fmt_sec(val):
    s = "%.2f" % float(val)
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def _is_light_theme():
    return QtGui.QColor(_C["bg_canvas"]).lightness() > 140


def _role_color(role, for_line=False):
    if role == "special":
        return _C["accent_amber"]
    if role == "normal":
        return _C["accent_cyan"]
    if role == "elite":
        return _C["accent_pink"]
    if role == "boss":
        return _BOSS_COLOR
    if for_line:
        return "#1E293B" if _is_light_theme() else "#F0F4FA"
    return _C["text_secondary"]


def _timeline_ticks(end_sec, track_w=180):
    span = max(10, int(math.ceil(float(end_sec or 0.0) / 10.0)) * 10)
    max_labels = max(1, int(track_w // 54))
    step = 300
    for cand in (5, 10, 20, 30, 60, 120):
        if span / float(cand) <= max_labels:
            step = cand
            break
    ticks = []
    t = 0
    while t <= span:
        ticks.append(t)
        t += step
    return span, ticks


class _ObsIconBank(object):
    """观星预测页图标缓存（type / bond / enemy / stage，优先读 data/obs_icons/）。"""

    def __init__(self):
        self._root = self._locate_root()
        self._pm_cache = {}
        self._raw_cache = {}
        self._predecoded = {}
        self._predecoded_lock = threading.Lock()

    def put_predecoded(self, fp, qimg):
        """后台线程预解码 QImage 投递入口（线程安全；仅保存非空 QImage，禁止跨线程创建 QPixmap）。"""
        if not fp or qimg is None or qimg.isNull():
            return
        with self._predecoded_lock:
            self._predecoded[fp] = qimg

    def _load_raw_pixmap(self, fp):
        if not fp:
            return None
        if fp in self._raw_cache:
            return self._raw_cache[fp]
        qi = None
        with self._predecoded_lock:
            qi = self._predecoded.pop(fp, None)
        if qi is not None and not qi.isNull():
            src = QtGui.QPixmap.fromImage(qi)
        else:
            src = QtGui.QPixmap(fp)
        src = None if src.isNull() else src
        self._raw_cache[fp] = src
        return src

    @staticmethod
    def _locate_root():
        base = resource_dir()
        for rel in (os.path.join("data", "obs_icons"),):
            p = os.path.join(base, rel)
            if os.path.isdir(p):
                return p
        return os.path.join(base, "data", "obs_icons")

    def _find_file(self, kind, key):
        if not key:
            return ""
        p = os.path.join(self._root, kind, "%s.webp" % key)
        if os.path.exists(p):
            return p
        if kind == "enemy" and str(key).endswith("_2"):
            p2 = os.path.join(self._root, kind, "%s.webp" % str(key)[:-2])
            if os.path.exists(p2):
                return p2
        return ""

    def pixmap(self, kind, key, size=20, radius=3):
        ck = (kind, str(key or ""), int(size), int(radius))
        if ck in self._pm_cache:
            return self._pm_cache[ck]
        fp = self._find_file(kind, key)
        if not fp:
            self._pm_cache[ck] = None
            return None
        src = self._load_raw_pixmap(fp)
        if src is None:
            self._pm_cache[ck] = None
            return None
        sz = int(size)
        if radius > 0:
            scaled = src.scaled(sz, sz, QtCore.Qt.KeepAspectRatioByExpanding,
                                QtCore.Qt.SmoothTransformation)
            out = QtGui.QPixmap(sz, sz)
            out.fill(QtCore.Qt.transparent)
            p = QtGui.QPainter(out)
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
            path = QtGui.QPainterPath()
            path.addRoundedRect(QtCore.QRectF(0, 0, sz, sz), radius, radius)
            p.setClipPath(path)
            dx = (scaled.width() - sz) // 2
            dy = (scaled.height() - sz) // 2
            p.drawPixmap(-dx, -dy, scaled)
            p.end()
            self._pm_cache[ck] = out
            return out
        scaled = src.scaled(sz, sz, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        self._pm_cache[ck] = scaled
        return scaled

    def type_pixmap(self, type_id, size=18):
        tid = 1 if (type_id in (0, None)) else int(type_id)
        return self.pixmap("type", str(tid), size=size, radius=0)

    def enemy_pixmap(self, enemy_key, size=22, radius=4):
        return self.pixmap("enemy", enemy_key, size=size, radius=radius)

    def bond_pixmap(self, bond_id, size=16):
        return self.pixmap("bond", bond_id, size=size, radius=0)

    def stage_pixmap(self, stage_key, width=320, height=180, radius=6):
        short = _stage_short(stage_key)
        if not short:
            return None
        ck = ("stage_rect", short, int(width), int(height), int(radius))
        if ck in self._pm_cache:
            return self._pm_cache[ck]
        fp = self._find_file("stage", short)
        if not fp:
            self._pm_cache[ck] = None
            return None
        src = self._load_raw_pixmap(fp)
        if src is None:
            self._pm_cache[ck] = None
            return None
        w, h = max(16, int(width)), max(12, int(height))
        scaled = src.scaled(w, h, QtCore.Qt.KeepAspectRatioByExpanding,
                            QtCore.Qt.SmoothTransformation)
        out = QtGui.QPixmap(w, h)
        out.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(out)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        if radius > 0:
            path = QtGui.QPainterPath()
            path.addRoundedRect(QtCore.QRectF(0, 0, w, h), float(radius), float(radius))
            p.setClipPath(path)
        dx = (scaled.width() - w) // 2
        dy = (scaled.height() - h) // 2
        p.drawPixmap(-dx, -dy, scaled)
        p.end()
        self._pm_cache[ck] = out
        return out

    def icon(self, kind, key, size=20, radius=3):
        pm = self.pixmap(kind, key, size=size, radius=radius)
        return QtGui.QIcon(pm) if pm is not None else QtGui.QIcon()


_STAGE_NAMES_CACHE = None


def _stage_short(stage_id):
    s = str(stage_id or "").strip()
    if not s:
        return ""
    if "_" in s:
        s = s.split("_")[-1]
    return s


def _stage_names_map():
    global _STAGE_NAMES_CACHE
    if _STAGE_NAMES_CACHE is not None:
        return _STAGE_NAMES_CACHE
    names = {
        "m01": "沙漠（中央木箱）",
        "m02": "沙漠（双仙人掌）",
        "m03": "沙漠（铁板箱）",
        "m04": "沙漠（红地板）",
        "m05": "城区",
        "m06": "沙漠（沼泽）",
        "m09": "雪原（隐匿格）",
        "m10": "宫殿",
        "m11": "雪原（冰面）",
        "m12": "宫殿（蓝箭头）",
    }
    try:
        p = data_file("enemy-info.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as _f:
                d = json.load(_f)
            for m in (d.get("maps") or ()):
                mid = _stage_short(m.get("id"))
                nm = str(m.get("name") or "").strip()
                if mid and nm:
                    names[mid] = nm
    except Exception:
        pass
    _STAGE_NAMES_CACHE = names
    return names


def _stage_code(stage_id):
    short = _stage_short(stage_id)
    if not short:
        return ""
    return ("#%s" % short[1:]) if short.startswith("m") else short


def _stage_label(stage_id):
    short = _stage_short(stage_id)
    if not short:
        return ""
    code = _stage_code(short)
    zh = _stage_names_map().get(short, "")
    return ("%s %s" % (code, zh)) if zh else code


class _ClickableFrame(QtWidgets.QFrame):
    """支持点击与悬停信号的可交互卡片容器（用于作战地图悬停详情与点击跳转图鉴）。"""

    clicked = QtCore.pyqtSignal()
    hovered = QtCore.pyqtSignal(bool)

    def enterEvent(self, ev):     # noqa: N802
        self.hovered.emit(True)
        super().enterEvent(ev)

    def leaveEvent(self, ev):     # noqa: N802
        self.hovered.emit(False)
        super().leaveEvent(ev)

    def mouseReleaseEvent(self, ev):    # noqa: N802
        if ev.button() == QtCore.Qt.LeftButton and self.rect().contains(ev.pos()):
            self.clicked.emit()
        super().mouseReleaseEvent(ev)


class _HoverStageButton(QtWidgets.QPushButton):
    """支持悬停通知的预测页战场地图按钮（鼠标移入即显示地图详情浮窗）。"""

    hovered = QtCore.pyqtSignal(bool)

    def enterEvent(self, ev):     # noqa: N802
        self.hovered.emit(True)
        super().enterEvent(ev)

    def leaveEvent(self, ev):     # noqa: N802
        self.hovered.emit(False)
        super().leaveEvent(ev)


class _StagePreviewPopup(QtWidgets.QFrame):
    """点击战场徽标 / 地图缩略图弹出的实拍战场大图预览框。"""

    def __init__(self, parent=None):
        super().__init__(parent, QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint)
        self.setObjectName("obsMapPopup")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(6)
        head = QtWidgets.QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        self._title = QtWidgets.QLabel("")
        self._title.setFont(sans_font(12, bold=True))
        self._title.setStyleSheet("background: transparent;")
        self._sub = QtWidgets.QLabel("")
        self._sub.setObjectName("obsDim")
        self._sub.setFont(condensed_font(10))
        head.addWidget(self._title)
        head.addStretch(1)
        head.addWidget(self._sub)
        lay.addLayout(head)
        self._img = QtWidgets.QLabel()
        self._img.setAlignment(QtCore.Qt.AlignCenter)
        self._img.setStyleSheet("background: transparent;")
        lay.addWidget(self._img)

    def show_stage(self, icons, stage_id, anchor_widget, extra_note=""):
        short = _stage_short(stage_id)
        if not short:
            return
        pm = icons.stage_pixmap(short, width=448, height=252, radius=6)
        if pm is None:
            return
        self.setStyleSheet(
            "QFrame#obsMapPopup { background: %s; border: 1px solid %s; border-radius: 8px; }"
            "QLabel { color: %s; background: transparent; }"
            "QLabel#obsDim { color: %s; }"
            % (_C["bg_panel"], _C["accent_cyan"], _C["text_bright"], _C["text_dim"])
        )
        self._title.setText("战场 %s" % _stage_label(short))
        self._sub.setText(str(extra_note or short.upper()))
        self._img.setPixmap(pm)
        self._img.setFixedSize(pm.size())
        self.adjustSize()
        if anchor_widget is not None:
            gpos = anchor_widget.mapToGlobal(QtCore.QPoint(0, anchor_widget.height() + 6))
            scr = QtWidgets.QApplication.screenAt(gpos) or QtWidgets.QApplication.primaryScreen()
            if scr is not None:
                sg = scr.availableGeometry()
                x = max(sg.left() + 8, min(gpos.x(), sg.right() - self.width() - 8))
                y = gpos.y()
                if y + self.height() > sg.bottom() - 8:
                    y = max(sg.top() + 8, anchor_widget.mapToGlobal(QtCore.QPoint(0, 0)).y() - self.height() - 6)
                self.move(x, y)
            else:
                self.move(gpos)
        self.show()


_ENEMY_INFO_DATA_CACHE = None
_ENEMY_DETAILS_CACHE = None
_ENEMY_DETAILS_INDEX = None
_BOSS_INFO_CACHE = None
_MAP_INFO_CACHE = None
_SUMMON_INFO_CACHE = None
_MOB_OVERRIDE_CACHE = None
_ENEMY_WAVES_CACHE = None
_ENEMY_WAVE_GROUPS_CACHE = None


def _load_enemy_info_raw():
    global _ENEMY_INFO_DATA_CACHE
    if _ENEMY_INFO_DATA_CACHE is not None:
        return _ENEMY_INFO_DATA_CACHE
    data = {}
    try:
        p = data_file("enemy-info.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as _f:
                raw = json.load(_f)
            if isinstance(raw, dict):
                data = raw
    except Exception:
        data = {}
    _ENEMY_INFO_DATA_CACHE = data
    return data


def _load_enemy_details_raw():
    global _ENEMY_DETAILS_CACHE
    if _ENEMY_DETAILS_CACHE is not None:
        return _ENEMY_DETAILS_CACHE
    data = {}
    try:
        p = data_file("enemy-details.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as _f:
                raw = json.load(_f)
            if isinstance(raw, dict):
                data = raw
    except Exception:
        data = {}
    _ENEMY_DETAILS_CACHE = data
    return data


def _enemy_detail_lookup(enemy_key="", enemy_name=""):
    """按 enemy_key 或中文名查找 data/enemy-details.json 中的完整敌人档案（终极模拟基准）。"""
    global _ENEMY_DETAILS_INDEX
    if _ENEMY_DETAILS_INDEX is None:
        by_key, by_name = {}, {}
        raw_map = _load_enemy_details_raw().get("enemies") or {}
        if isinstance(raw_map, dict):
            for k, rec in raw_map.items():
                if not isinstance(rec, dict):
                    continue
                kk = str(rec.get("key") or k or "").strip()
                nm = str(rec.get("name") or "").strip()
                if kk:
                    by_key[kk] = rec
                if nm and nm not in by_name:
                    by_name[nm] = rec
        _ENEMY_DETAILS_INDEX = (by_key, by_name)
    by_key, by_name = _ENEMY_DETAILS_INDEX
    ek = str(enemy_key or "").strip()
    nm = str(enemy_name or "").strip()
    if ek and ek in by_key:
        return by_key[ek]
    if nm and nm in by_name:
        return by_name[nm]
    if ek.endswith("_2") and ek[:-2] in by_key:
        return by_key[ek[:-2]]
    return {}


def _load_enemy_waves_raw():
    global _ENEMY_WAVES_CACHE
    if _ENEMY_WAVES_CACHE is not None:
        return _ENEMY_WAVES_CACHE
    data = {}
    try:
        p = data_file("enemy-waves.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as _f:
                raw = json.load(_f)
            if isinstance(raw, dict):
                data = raw
    except Exception:
        data = {}
    _ENEMY_WAVES_CACHE = data
    return data


def _map_info_lookup(stage_id):
    """按地图短码（如 m12）或关卡 ID 查找 data/enemy-info.json 中的战场详情。"""
    global _MAP_INFO_CACHE
    if _MAP_INFO_CACHE is None:
        mp = {}
        for m in (_load_enemy_info_raw().get("maps") or ()):
            if not isinstance(m, dict):
                continue
            mid = _stage_short(m.get("id"))
            if mid:
                mp[mid] = m
        _MAP_INFO_CACHE = mp
    short = _stage_short(stage_id)
    return _MAP_INFO_CACHE.get(short) if short else None


def _stage_weight_info(engine, stage_id):
    """返回 (weight, total_weight, pct, in_pool)：该地图在深渊/终极模拟随机池中的精确概率。"""
    short = _stage_short(stage_id)
    if engine is None or not short:
        return 0, 0, 0.0, False
    stages = list(getattr(engine, "stages", None) or ())
    total = sum(int(s.get("weight", 50)) for s in stages)
    if total <= 0:
        return 0, 0, 0.0, False
    for s in stages:
        if _stage_short(s.get("id")) == short or _stage_short(s.get("name")) == short:
            w = int(s.get("weight", 50))
            return w, total, (100.0 * w / float(total)), True
    return 0, total, 0.0, False


def _mob_override_lookup(enemy_key=""):
    """按精确 enemy_key 查找 data/enemy-info.json 中的卫戍协议小怪/伴生单位显示层覆写。"""
    global _MOB_OVERRIDE_CACHE
    if _MOB_OVERRIDE_CACHE is None:
        raw = _load_enemy_info_raw().get("mob_overrides") or {}
        _MOB_OVERRIDE_CACHE = raw if isinstance(raw, dict) else {}
    ek = str(enemy_key or "").strip()
    if not ek:
        return None
    rec = _MOB_OVERRIDE_CACHE.get(ek)
    return rec if isinstance(rec, dict) else None


def _enemy_display_attrs(engine, enemy_key=""):
    """返回 (attrs_dict, override_note)：仅用于展示，不修改 seed_engine.enemy_attrs（保持刷怪权重/数量计算不变）。"""
    ek = str(enemy_key or "").strip()
    attrs = {}
    if engine is not None and ek:
        attrs = dict(engine.enemy_attrs.get(ek) or {})
        if not attrs and ek.endswith("_2"):
            attrs = dict(engine.enemy_attrs.get(ek[:-2]) or {})
    ov = _mob_override_lookup(ek)
    note = ""
    if ov:
        ov_attrs = ov.get("attrs")
        if isinstance(ov_attrs, dict):
            for k, v in ov_attrs.items():
                if v is not None:
                    attrs[k] = v
        note = str(ov.get("note") or "").strip()
    return attrs, note


def _summon_info_lookup(enemy_key="", enemy_name=""):
    """按 enemy key 或中文名查找首领伴生/召唤单位详情，返回 (summon_dict, boss_name) 或 (None, '')。"""
    global _SUMMON_INFO_CACHE
    if _SUMMON_INFO_CACHE is None:
        by_id, by_name = {}, {}
        for b in (_load_enemy_info_raw().get("bosses") or ()):
            if not isinstance(b, dict):
                continue
            bname = str(b.get("name") or "").strip()
            for sm in (b.get("summons") or ()):
                if not isinstance(sm, dict):
                    continue
                sid = str(sm.get("id") or "").strip()
                snm = str(sm.get("name") or "").strip()
                if sid:
                    by_id[sid] = (sm, bname)
                if snm:
                    by_name[snm] = (sm, bname)
        _SUMMON_INFO_CACHE = (by_id, by_name)
    by_id, by_name = _SUMMON_INFO_CACHE
    ek = str(enemy_key or "").strip()
    if ek:
        if ek in by_id:
            return by_id[ek]
        if ek.endswith("_2") and ek[:-2] in by_id:
            return by_id[ek[:-2]]
    nm = str(enemy_name or "").strip()
    if nm and nm in by_name:
        return by_name[nm]
    return None, ""


def _enemy_wave_groups_lookup(enemy_key="", enemy_name=""):
    """查找某敌人在 data/enemy-waves.json 中的全部出怪波次归属记录。"""
    global _ENEMY_WAVE_GROUPS_CACHE
    if _ENEMY_WAVE_GROUPS_CACHE is None:
        by_key, by_name = {}, {}
        for grp in (_load_enemy_waves_raw().get("groups") or ()):
            if not isinstance(grp, dict):
                continue
            slots = grp.get("slots") or {}
            skeys = grp.get("slot_keys") or {}
            scores = grp.get("scores") or {}
            for sk_code in ("S", "E", "N"):
                enm = str(slots.get(sk_code) or "").strip()
                ek = str(skeys.get(sk_code) or "").strip()
                rec = {
                    "enemy_type": str(grp.get("enemy_type") or ""),
                    "half": str(grp.get("half") or ""),
                    "role": sk_code,
                    "group_name": str(grp.get("name") or ""),
                    "terrain": str(grp.get("terrain") or ""),
                    "prob": float(grp.get("prob") or 0.0),
                    "score": scores.get(sk_code),
                    "slots": dict(slots),
                    "slot_keys": dict(skeys),
                }
                if ek:
                    by_key.setdefault(ek, []).append(rec)
                    if ek.endswith("_2"):
                        by_key.setdefault(ek[:-2], []).append(rec)
                if enm:
                    by_name.setdefault(enm, []).append(rec)
        _ENEMY_WAVE_GROUPS_CACHE = (by_key, by_name)
    by_key, by_name = _ENEMY_WAVE_GROUPS_CACHE
    ek = str(enemy_key or "").strip()
    if ek:
        if ek in by_key:
            return by_key[ek]
        if ek.endswith("_2") and ek[:-2] in by_key:
            return by_key[ek[:-2]]
    nm = str(enemy_name or "").strip()
    if nm and nm in by_name:
        return by_name[nm]
    return []


def _boss_info_lookup(boss_name="", enemy_key=""):
    """按首领中文名或 enemy key 读取 data/enemy-info.json 中的数值、技能与隐秘核心信息。"""
    global _BOSS_INFO_CACHE
    if _BOSS_INFO_CACHE is None:
        by_id, by_name = {}, {}
        for b in (_load_enemy_info_raw().get("bosses") or ()):
            if not isinstance(b, dict):
                continue
            bid = str(b.get("id") or "").strip()
            bn = str(b.get("name") or "").strip()
            if bid:
                by_id[bid] = b
            if bn:
                by_name[bn] = b
            for al in (b.get("aliases") or ()):
                if al:
                    by_name[str(al).strip()] = b
        _BOSS_INFO_CACHE = (by_id, by_name)
    by_id, by_name = _BOSS_INFO_CACHE
    ek = str(enemy_key or "").strip()
    if ek:
        if ek in by_id:
            return by_id[ek]
        if ek.endswith("_2") and ek[:-2] in by_id:
            return by_id[ek[:-2]]
    bn = str(boss_name or "").strip()
    if bn and bn in by_name:
        return by_name[bn]
    return None


def _fmt_boss_stat(val):
    if val is None:
        return "—"
    try:
        f = float(val)
    except Exception:
        return str(val)
    if f >= 10000:
        w = f / 10000.0
        s = ("%.2f" % w).rstrip("0").rstrip(".")
        return "%s万" % s
    if abs(f - round(f)) < 1e-6:
        return str(int(round(f)))
    return ("%g" % f)


def _fmt_exact_int(val):
    if val is None:
        return "—"
    try:
        f = float(val)
    except Exception:
        return str(val)
    if abs(f - round(f)) < 1e-6:
        return "{:,}".format(int(round(f)))
    return "%g" % f


def _fmt_boss_ability_html(text):
    s = _html.escape(str(text or "").strip())
    s = re.sub(
        r"(【[^】]+】)",
        r"<span style='color:%s;font-weight:700;'>\1</span>" % _C["accent_cyan_bright"],
        s,
    )
    s = re.sub(
        r"(&lt;[^&]+&gt;)",
        r"<span style='color:%s;font-weight:600;'>\1</span>" % _C["accent_amber"],
        s,
    )
    return s


class _BossHoverBox(QtWidgets.QFrame):
    """预测页顶部首领悬停触发容器（鼠标移入弹出数值与技能特性浮窗）。"""

    hovered = QtCore.pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("obsBossHover")
        self.setCursor(QtCore.Qt.PointingHandCursor)

    def enterEvent(self, ev):     # noqa: N802
        self.hovered.emit(True)
        super().enterEvent(ev)

    def leaveEvent(self, ev):     # noqa: N802
        self.hovered.emit(False)
        super().leaveEvent(ev)


class _HoverBossButton(QtWidgets.QPushButton):
    """支持悬停通知的 R15 隐藏首领按钮。"""

    hovered = QtCore.pyqtSignal(bool)

    def enterEvent(self, ev):     # noqa: N802
        self.hovered.emit(True)
        super().enterEvent(ev)

    def leaveEvent(self, ev):     # noqa: N802
        self.hovered.emit(False)
        super().leaveEvent(ev)


def _paint_floating_card_bg(w, p):
    """三主题统一的悬浮详情卡外壳绘制（供 Boss / 敌人 / 地图悬停卡复用）。"""
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    bg = QtGui.QColor(_C["bg_panel_alt"])
    bd = QtGui.QColor(_C["border_accent"])
    if is_closure():
        r = QtCore.QRectF(0.75, 0.75, w.width() - 1.5, w.height() - 1.5)
        path = QtGui.QPainterPath()
        path.addRoundedRect(r, 6.0, 6.0)
        p.save()
        p.setClipPath(path)
        p.fillPath(path, bg)
        draw_y2k_bar(p, QtCore.QRectF(r.left(), r.top(), r.width(), 3.0))
        p.restore()
        p.setPen(QtGui.QPen(bd, 1.5))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawPath(path)
        return
    if is_ursus():
        r = QtCore.QRectF(0.5, 0.5, w.width() - 1.0, w.height() - 1.0)
        path = chamfer_path(r, tl=0.0, tr=0.0, br=12.0, bl=0.0)
        p.save()
        p.setClipPath(path)
        p.fillPath(path, bg)
        draw_diagonal_stripes(p, QtCore.QRectF(r.left(), r.top(), r.width(), 3.0),
                              QtGui.QColor(_C["rust"]), spacing=10, stripe_w=4)
        p.fillRect(QtCore.QRectF(r.left(), r.bottom() - 2.5, r.width(), 2.5), QtGui.QColor(_C["rust"]))
        p.restore()
        p.setPen(QtGui.QPen(bd, 1.2))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawPath(path)
        draw_rivet(p, 9.0, 10.0, 2.5)
        draw_rivet(p, w.width() - 9.0, 10.0, 2.5)
        return
    r = QtCore.QRectF(0.5, 0.5, w.width() - 1.0, w.height() - 1.0)
    path = chamfer_path(r, tl=0.0, tr=12.0, br=0.0, bl=12.0)
    p.fillPath(path, bg)
    p.setPen(QtGui.QPen(bd, 1.0))
    p.setBrush(QtCore.Qt.NoBrush)
    p.drawPath(path)
    p.setPen(QtGui.QPen(QtGui.QColor(_C["accent_cyan"]), 2.0))
    p.drawLine(QtCore.QPointF(r.left(), r.top() + 12), QtCore.QPointF(r.left(), r.top()))
    p.drawLine(QtCore.QPointF(r.left(), r.top()), QtCore.QPointF(r.left() + 14, r.top()))
    p.drawLine(QtCore.QPointF(r.right() - 14, r.bottom()), QtCore.QPointF(r.right(), r.bottom()))
    p.drawLine(QtCore.QPointF(r.right(), r.bottom() - 12), QtCore.QPointF(r.right(), r.bottom()))


def _position_floating_card(card, anchor=None, anchor_rect=None):
    """按锚定控件或单元格全局矩形把悬浮详情卡贴近摆放并夹在屏幕可见区域内。"""
    if anchor_rect is not None and not anchor_rect.isNull():
        gpos = QtCore.QPoint(anchor_rect.left(), anchor_rect.bottom() + 6)
        anchor_top = anchor_rect.top()
        anchor_right = anchor_rect.right()
        anchor_left = anchor_rect.left()
    elif anchor is not None:
        tl = anchor.mapToGlobal(QtCore.QPoint(0, 0))
        gpos = QtCore.QPoint(tl.x(), tl.y() + anchor.height() + 6)
        anchor_top = tl.y()
        anchor_right = tl.x() + anchor.width()
        anchor_left = tl.x()
    else:
        cpos = QtGui.QCursor.pos()
        gpos = QtCore.QPoint(cpos.x() + 16, cpos.y() + 14)
        anchor_top = cpos.y()
        anchor_right = cpos.x()
        anchor_left = cpos.x()
    scr = QtWidgets.QApplication.screenAt(gpos) or QtWidgets.QApplication.primaryScreen()
    if scr is not None:
        sg = scr.availableGeometry()
        x = max(sg.left() + 8, min(gpos.x(), sg.right() - card.width() - 8))
        y = gpos.y()
        if y + card.height() > sg.bottom() - 8:
            y_above = anchor_top - card.height() - 6
            if y_above >= sg.top() + 8:
                y = y_above
            else:
                # 上下都放不下时，尝试放到锚点左侧或右侧，避免遮挡当前单元格
                if anchor_right + 10 + card.width() <= sg.right() - 8:
                    x = anchor_right + 10
                elif anchor_left - 10 - card.width() >= sg.left() + 8:
                    x = anchor_left - 10 - card.width()
                y = max(sg.top() + 8, sg.bottom() - card.height() - 8)
        card.move(int(x), int(y))
    else:
        card.move(gpos)


class _BossHoverCard(QtWidgets.QWidget):
    """预测页 Boss 悬停详情浮窗（整合图鉴完整面板、免疫、技能特性、修正与伴生单位，三主题实时同步）。"""

    WIDTH = 486
    PAD = 14

    def __init__(self, parent=None):
        super().__init__(
            parent,
            QtCore.Qt.ToolTip
            | QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.setFixedWidth(self.WIDTH)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(self.PAD, self.PAD + 2, self.PAD, self.PAD)
        root.setSpacing(7)

        # Header: Avatar + Name + Damage/Code badge + Meta tags + Summary
        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(10)
        self._pic = QtWidgets.QLabel(self)
        self._pic.setFixedSize(56, 56)
        self._pic.setScaledContents(True)
        hdr.addWidget(self._pic, 0, QtCore.Qt.AlignTop)

        hcol = QtWidgets.QVBoxLayout()
        hcol.setSpacing(3)
        trow = QtWidgets.QHBoxLayout()
        trow.setSpacing(6)
        self._title = QtWidgets.QLabel(self)
        self._badge = QtWidgets.QLabel(self)
        self._badge.setFont(condensed_font(11, bold=True))
        trow.addWidget(self._title)
        trow.addWidget(self._badge, 0, QtCore.Qt.AlignVCenter)
        trow.addStretch(1)
        hcol.addLayout(trow)

        self._tags_lbl = QtWidgets.QLabel(self)
        self._tags_lbl.setTextFormat(QtCore.Qt.RichText)
        self._tags_lbl.setWordWrap(True)
        hcol.addWidget(self._tags_lbl)

        self._summary = QtWidgets.QLabel(self)
        self._summary.setWordWrap(True)
        hcol.addWidget(self._summary)
        hdr.addLayout(hcol, 1)
        root.addLayout(hdr)

        # Stats bar
        self._stats_lbl = QtWidgets.QLabel(self)
        self._stats_lbl.setWordWrap(True)
        self._stats_lbl.setTextFormat(QtCore.Qt.RichText)
        root.addWidget(self._stats_lbl)

        self._sep1 = QtWidgets.QFrame(self)
        self._sep1.setFixedHeight(1)
        root.addWidget(self._sep1)

        # Abilities & Mode notes & Summons & Description
        self._body = QtWidgets.QLabel(self)
        self._body.setWordWrap(True)
        self._body.setTextFormat(QtCore.Qt.RichText)
        root.addWidget(self._body)

        self.apply_theme()
        self.hide()

    def apply_theme(self):
        rad = "border-radius:4px;" if is_closure() else ""
        self._pic.setStyleSheet("border: 1px solid %s; background: %s; %s" % (
            _C["border_default"], _C["bg_well"], rad))
        self._title.setStyleSheet("color:%s; %s font-weight:700; background:transparent;"
                                  % (_C["text_bright"], qss_px(16)))
        self._tags_lbl.setStyleSheet("color:%s; %s background:transparent;"
                                     % (_C["text_secondary"], qss_px(11)))
        self._summary.setStyleSheet("color:%s; %s font-weight:600; background:transparent;"
                                    % (_C["accent_cyan"], qss_px(12)))
        self._stats_lbl.setStyleSheet(
            "color:%s; background:%s; border:1px solid %s; border-radius:6px; padding:6px 9px; %s"
            % (_C["text_primary"], _C["bg_well"], _C["border_subtle"], qss_px(12))
        )
        self._sep1.setStyleSheet("background:%s; border:none;" % _C["border_default"])
        self._body.setStyleSheet("color:%s; %s background:transparent;"
                                 % (_C["text_primary"], qss_px(12)))
        self.update()

    def paintEvent(self, _ev):    # noqa: N802
        p = QtGui.QPainter(self)
        _paint_floating_card_bg(self, p)
        p.end()

    def show_boss(self, boss_name, enemy_key, icons, engine=None, anchor=None, anchor_rect=None, focus_secret=False):
        info = _boss_info_lookup(boss_name=boss_name, enemy_key=enemy_key)
        ek = str(enemy_key or (info.get("id") if info else "") or "").strip()
        title = (info.get("name") if info else "") or str(boss_name or "")
        ed = _enemy_detail_lookup(enemy_key=ek, enemy_name=title)
        attrs = (engine.enemy_attrs.get(ek) or {}) if (engine is not None and ek) else {}
        if info is None and not attrs and not ed:
            return
        self.apply_theme()

        disp_title = title + (" · 隐秘核心" if focus_secret else "")
        self._title.setText(disp_title)

        dmg_map = {"PHYSIC": "物理", "MAGIC": "法术", "NO_DAMAGE": "无伤害"}
        dmgs = [dmg_map.get(x, x) for x in ((info.get("damage") if info else None) or ())]
        if not dmgs and ed.get("damage"):
            dmgs = list(ed.get("damage") or ())
        code = str((info or {}).get("code") or ed.get("code") or "").strip()
        badge_parts = []
        if code:
            badge_parts.append(code)
        if dmgs:
            badge_parts.append(" / ".join(dmgs))
        if badge_parts:
            pill_r = "border-radius:8px;" if is_closure() else ""
            bcol = _C["accent_pink"] if focus_secret else _C["accent_amber"]
            self._badge.setText(" · ".join(badge_parts))
            self._badge.setStyleSheet(
                "color:%s; background:%s; border:1px solid %s; padding:1px 7px; %s"
                % (bcol, _C["bg_well"], bcol, pill_r)
            )
            self._badge.show()
        else:
            self._badge.hide()

        is_fly = bool(ed.get("fly")) if "fly" in ed else bool(attrs.get("fly", False))
        apply_way = str(ed.get("apply_way") or "").strip()
        races = list(ed.get("races") or ())
        meta_bits = []
        if info and info.get("can_appear_r15"):
            meta_bits.append("R14 首领 / R15 隐秘核心")
        else:
            meta_bits.append("R14 首领")
        meta_bits.append("空中单位" if is_fly else "地面单位")
        if apply_way:
            meta_bits.append("攻击方式：" + apply_way)
        if races:
            meta_bits.append("种族：" + "/".join(races))
        self._tags_lbl.setText("  ·  ".join(_html.escape(x) for x in meta_bits))
        self._tags_lbl.setVisible(bool(meta_bits))

        summary = str((info or {}).get("summary") or "").strip()
        self._summary.setText(summary)
        self._summary.setVisible(bool(summary))

        pm = icons.enemy_pixmap(ek or (info.get("icon") if info else ""), size=56, radius=6)
        if pm is not None and not pm.isNull():
            self._pic.setPixmap(pm)
            self._pic.show()
        else:
            self._pic.hide()

        # Stats: boss["stats"] (or secret_stats) > seed-core attrs > enemy-details.json
        base_st = dict((info or {}).get("stats") or {})
        sec_st = (info or {}).get("secret_stats") or {}
        st = dict(base_st)
        if focus_secret and isinstance(sec_st, dict) and sec_st:
            st.update(sec_st)
        for k in ("hp", "atk", "def", "res"):
            if st.get(k) is None and attrs.get(k) is not None:
                st[k] = attrs[k]
        for k in (
            "hp", "atk", "def", "res", "ep_res", "ep_dmg_res",
            "interval", "speed", "weight", "range", "hp_regen",
            "life_cost", "block_cnt",
        ):
            if st.get(k) is None and ed.get(k) is not None:
                st[k] = ed[k]

        dim = _C["text_dim"]
        hi = _C["text_bright"]
        am = _C["accent_amber"]
        pk = _C["accent_pink"]
        mode_tag = (
            "<span style='color:%s;font-weight:700;'>终极模拟 · R15 隐秘核心</span>"
            " <span style='color:%s;'>（4人共享血量 · 攻防为关卡基准）</span>" % (pk, dim)
            if focus_secret else
            "<span style='color:%s;font-weight:700;'>终极模拟 · R14 首领</span>"
            " <span style='color:%s;'>（4人共享血量 · 攻防为关卡基准）</span>" % (am, dim)
        )
        hp_val = st.get("hp")
        hp_str = ("%s (%s)" % (_fmt_boss_stat(hp_val), _fmt_exact_int(hp_val))) if (hp_val is not None and float(hp_val) >= 10000) else _fmt_boss_stat(hp_val)
        core_items = [
            ("生命", hp_str, pk if focus_secret else am),
            ("攻击", _fmt_boss_stat(st.get("atk")), hi),
            ("防御", _fmt_boss_stat(st.get("def")), hi),
            ("法抗", _fmt_boss_stat(st.get("res")), hi),
        ]
        if st.get("ep_res") and float(st["ep_res"]) > 0:
            core_items.append(("元素抗性", _fmt_boss_stat(st["ep_res"]), _C["accent_cyan"]))
        if st.get("ep_dmg_res") and float(st["ep_dmg_res"]) > 0:
            core_items.append(("损伤抵抗", _fmt_boss_stat(st["ep_dmg_res"]), _C["accent_cyan"]))
        line1 = " &nbsp;&nbsp; ".join(
            "<span style='white-space:nowrap;'><span style='color:%s;'>%s</span> "
            "<span style='color:%s;font-weight:700;'>%s</span></span>"
            % (dim, k, c, v) for k, v, c in core_items
        )

        extras = []
        if st.get("interval") is not None:
            extras.append(("攻击间隔", "%ss" % _fmt_boss_stat(st["interval"]), hi))
        if st.get("speed") is not None:
            extras.append(("移速", _fmt_boss_stat(st["speed"]), hi))
        if st.get("weight") is not None:
            extras.append(("重量", _fmt_boss_stat(st["weight"]), hi))
        rng = st.get("range")
        if rng is not None and float(rng) > 0:
            extras.append(("攻击距离", "%s 格" % _fmt_boss_stat(rng), _C["accent_cyan"]))
        elif apply_way in ("近战", "近战/远程", "不攻击"):
            extras.append(("攻击距离", apply_way, _C["text_secondary"]))
        if st.get("hp_regen") and float(st["hp_regen"]) > 0:
            extras.append(("生命回复", "%s/秒" % _fmt_boss_stat(st["hp_regen"]), "#6BE585"))
        if st.get("block_cnt") and int(st["block_cnt"]) > 1:
            extras.append(("占用阻挡", str(int(st["block_cnt"])), am))
        if st.get("life_cost") is not None:
            extras.append(("目标生命扣除", str(int(st["life_cost"])), _C["text_secondary"]))

        stat_lines = [mode_tag, line1]
        if extras:
            stat_lines.append(" &nbsp;&nbsp; ".join(
                "<span style='white-space:nowrap;'><span style='color:%s;'>%s</span> "
                "<span style='color:%s;font-weight:700;'>%s</span></span>"
                % (dim, k, c, v) for k, v, c in extras
            ))
        immunes = list(ed.get("immunes") or (info or {}).get("immunes") or ())
        if immunes:
            stat_lines.append(
                "<span style='color:%s;'>异常免疫</span> "
                "<span style='color:%s;font-weight:700;'>%s</span>"
                % (dim, pk, " · ".join(_html.escape(x) for x in immunes))
            )
        if not focus_secret and isinstance(sec_st, dict) and sec_st:
            shp = sec_st.get("hp")
            shp_disp = "%s (%s)" % (_fmt_boss_stat(shp), _fmt_exact_int(shp)) if (shp is not None and float(shp) >= 10000) else _fmt_boss_stat(shp)
            stat_lines.append(
                "<span style='color:%s;font-weight:700;'>R15 隐秘核心</span> "
                "<span style='color:%s;'>生命</span> <span style='color:%s;font-weight:700;'>%s</span> &nbsp; "
                "<span style='color:%s;'>攻</span> <b>%s</b> &nbsp; "
                "<span style='color:%s;'>防</span> <b>%s</b> &nbsp; "
                "<span style='color:%s;'>抗</span> <b>%s</b>"
                % (pk, dim, pk, shp_disp,
                   dim, _fmt_boss_stat(sec_st.get("atk")),
                   dim, _fmt_boss_stat(sec_st.get("def")),
                   dim, _fmt_boss_stat(sec_st.get("res")))
            )
        self._stats_lbl.setText("<br/>".join(stat_lines))

        # Abilities + Secret abilities + Mode notes + Summons + Description
        blocks = []
        abs_list = list((info or {}).get("abilities") or ed.get("abilities") or ())
        sec_list = list((info or {}).get("secret_abilities") or ())
        mode_notes = list((info or {}).get("mode_notes") or ())
        summons = list((info or {}).get("summons") or ())

        if focus_secret and sec_list:
            blocks.append(
                "<div style='color:%s;font-weight:700;margin-bottom:3px;'>// 隐秘核心强化（R15）</div>"
                % pk
                + "".join("<div style='margin:2px 0;'>• %s</div>" % _fmt_boss_ability_html(a) for a in sec_list)
            )
        if abs_list:
            blocks.append(
                "<div style='color:%s;font-weight:700;margin:%s;'>// 技能与特性</div>"
                % (am, "6px 0 3px 0" if blocks else "0 0 3px 0")
                + "".join("<div style='margin:2px 0;'>• %s</div>" % _fmt_boss_ability_html(a) for a in abs_list)
            )
        if mode_notes:
            blocks.append(
                "<div style='color:%s;font-weight:700;margin:6px 0 3px 0;'>// 终极模拟 / 关卡修正</div>"
                % _C["accent_cyan"]
                + "".join("<div style='margin:2px 0;color:%s;'>• %s</div>"
                          % (_C["text_secondary"], _fmt_boss_ability_html(n)) for n in mode_notes)
            )
        if summons:
            s_lines = []
            for sm in summons:
                snm = _html.escape(str(sm.get("name") or ""))
                s_hp = 6000 if (focus_secret and sm.get("id") == "enemy_9028_acfncb") else sm.get("hp")
                s_atk = 610 if (focus_secret and sm.get("id") == "enemy_9028_acfncb") else sm.get("atk")
                s_st = "HP %s / ATK %s / DEF %s / RES %s" % (
                    _fmt_boss_stat(s_hp), _fmt_boss_stat(s_atk),
                    _fmt_boss_stat(sm.get("def")), _fmt_boss_stat(sm.get("res")),
                )
                s_ab = "；".join(str(x).strip() for x in (sm.get("abilities") or ())[:2])
                s_lines.append(
                    "<div style='margin:2px 0;'><span style='color:%s;font-weight:700;'>%s</span> "
                    "<span style='color:%s;'>(%s)</span>%s</div>"
                    % (_C["accent_amber"], snm, dim, s_st,
                       ("：" + _fmt_boss_ability_html(s_ab)) if s_ab else "")
                )
            blocks.append(
                "<div style='color:%s;font-weight:700;margin:6px 0 3px 0;'>// 伴生 / 召唤单位</div>"
                % _C["accent_cyan"]
                + "".join(s_lines)
            )
        desc_txt = str((info or {}).get("description") or ed.get("description") or "").strip()
        if desc_txt:
            blocks.append(
                "<div style='color:%s;font-weight:700;margin:6px 0 2px 0;'>// 档案简介</div>"
                "<div style='margin:2px 0;color:%s;'>%s</div>"
                % (_C["accent_cyan"], _C["text_secondary"], _html.escape(desc_txt))
            )

        self._body.setText("".join(blocks) if blocks else "<span style='color:%s;'>暂无详细技能数据</span>" % dim)
        self._body.setVisible(True)

        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)
        self.adjustSize()
        try:
            h = self.layout().heightForWidth(self.WIDTH)
            if h and h > 0:
                self.setFixedHeight(int(h))
        except Exception:
            pass

        _position_floating_card(self, anchor=anchor, anchor_rect=anchor_rect)
        self.show()
        self.raise_()

    def mouseReleaseEvent(self, ev):    # noqa: N802
        self.hide()
        super().mouseReleaseEvent(ev)


class _EnemyHoverCard(QtWidgets.QWidget):
    """预测页普通/精英/特训/伴生敌人悬停详情浮窗（与图鉴同源的终极模拟完整面板、免疫、技能特性与档案简介）。"""

    WIDTH = 464
    PAD = 14

    def __init__(self, parent=None):
        super().__init__(
            parent,
            QtCore.Qt.ToolTip
            | QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.setFixedWidth(self.WIDTH)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(self.PAD, self.PAD + 2, self.PAD, self.PAD)
        root.setSpacing(8)

        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(10)
        self._pic = QtWidgets.QLabel(self)
        self._pic.setFixedSize(56, 56)
        self._pic.setScaledContents(True)
        hdr.addWidget(self._pic, 0, QtCore.Qt.AlignTop)

        hcol = QtWidgets.QVBoxLayout()
        hcol.setSpacing(4)
        trow = QtWidgets.QHBoxLayout()
        trow.setSpacing(6)
        self._title = QtWidgets.QLabel(self)
        self._title.setWordWrap(True)
        self._cnt_badge = QtWidgets.QLabel(self)
        self._cnt_badge.setFont(condensed_font(12, bold=True))
        trow.addWidget(self._title, 1)
        trow.addWidget(self._cnt_badge, 0, QtCore.Qt.AlignVCenter)
        hcol.addLayout(trow)

        self._tags_lbl = QtWidgets.QLabel(self)
        self._tags_lbl.setTextFormat(QtCore.Qt.RichText)
        self._tags_lbl.setWordWrap(True)
        hcol.addWidget(self._tags_lbl)
        hdr.addLayout(hcol, 1)
        root.addLayout(hdr)

        self._stats_lbl = QtWidgets.QLabel(self)
        self._stats_lbl.setWordWrap(True)
        self._stats_lbl.setTextFormat(QtCore.Qt.RichText)
        root.addWidget(self._stats_lbl)

        self._sep1 = QtWidgets.QFrame(self)
        self._sep1.setFixedHeight(1)
        root.addWidget(self._sep1)

        self._body = QtWidgets.QLabel(self)
        self._body.setWordWrap(True)
        self._body.setTextFormat(QtCore.Qt.RichText)
        root.addWidget(self._body)

        self.apply_theme()
        self.hide()

    def apply_theme(self):
        rad = "border-radius:4px;" if is_closure() else ""
        self._pic.setStyleSheet("border: 1px solid %s; background: %s; %s" % (
            _C["border_default"], _C["bg_well"], rad))
        self._title.setStyleSheet("color:%s; %s font-weight:700; background:transparent;"
                                  % (_C["text_bright"], qss_px(15)))
        self._tags_lbl.setStyleSheet("color:%s; %s background:transparent;"
                                     % (_C["text_secondary"], qss_px(11)))
        self._stats_lbl.setStyleSheet(
            "color:%s; background:%s; border:1px solid %s; border-radius:6px; padding:6px 9px; %s"
            % (_C["text_primary"], _C["bg_well"], _C["border_subtle"], qss_px(12))
        )
        self._sep1.setStyleSheet("background:%s; border:none;" % _C["border_default"])
        self._body.setStyleSheet("color:%s; %s background:transparent;"
                                 % (_C["text_primary"], qss_px(12)))
        self.update()

    def paintEvent(self, _ev):    # noqa: N802
        p = QtGui.QPainter(self)
        _paint_floating_card_bg(self, p)
        p.end()

    def show_enemy(self, name, enemy_key, icons, engine=None, role="", count_txt="",
                   wave_detail="", round_no=None, type_name="", anchor=None, anchor_rect=None):
        nm = str(name or "").strip()
        ek = str(enemy_key or "").strip()
        if not nm and not ek:
            return
        self.apply_theme()
        self._title.setText(nm or ek)

        if count_txt:
            pill_r = "border-radius:8px;" if is_closure() else ""
            rc = _role_color(role) if role else _C["accent_cyan"]
            self._cnt_badge.setText("×%s" % str(count_txt))
            self._cnt_badge.setStyleSheet(
                "color:%s; background:%s; border:1px solid %s; padding:1px 7px; %s"
                % (rc, _C["bg_well"], rc, pill_r)
            )
            self._cnt_badge.show()
        else:
            self._cnt_badge.hide()

        ed = _enemy_detail_lookup(enemy_key=ek, enemy_name=nm)
        if ed and (not ek or (engine is not None and ek not in engine.enemy_attrs)):
            ed_k = str(ed.get("key") or "").strip()
            if ed_k:
                ek = ed_k
        pm = icons.enemy_pixmap(ek, size=56, radius=6)
        if pm is not None and not pm.isNull():
            self._pic.setPixmap(pm)
            self._pic.show()
        else:
            self._pic.hide()

        attrs, ov_note = _enemy_display_attrs(engine, ek)
        if ek == "enemy_9028_acfncb" and round_no == 15:
            attrs["hp"] = 6000
            attrs["atk"] = 610
            ov_note = "R15 隐秘核心（假想敌：械）关卡覆写：生命 4,500→6,000、攻击 570→610"
        summon_info, parent_boss = _summon_info_lookup(enemy_key=ek, enemy_name=nm)

        # 合并终极模拟数值：seed-core/mob_overrides(attrs) > summon > enemy-details.json(ed)
        st = {}
        if summon_info:
            for k in ("hp", "atk", "def", "res"):
                if summon_info.get(k) is not None:
                    st[k] = summon_info[k]
        for k in ("hp", "atk", "def", "res", "factor"):
            if attrs.get(k) is not None:
                st[k] = attrs[k]
        for k in (
            "hp", "atk", "def", "res", "ep_res", "ep_dmg_res",
            "interval", "speed", "weight", "range", "hp_regen",
            "life_cost", "block_cnt", "factor",
        ):
            if st.get(k) is None and ed.get(k) is not None:
                st[k] = ed[k]

        is_fly = bool(attrs["fly"]) if "fly" in attrs else bool(ed.get("fly", False))
        apply_way = str(ed.get("apply_way") or "").strip()
        code = str(ed.get("code") or "").strip()
        lvl = str(ed.get("level") or "").strip()
        dmgs = list(ed.get("damage") or ())
        races = list(ed.get("races") or ())

        tag_line1 = []
        if role:
            rc = _role_color(role)
            tag_line1.append("<span style='color:%s;font-weight:700;'>[%s]</span>"
                             % (rc, _html.escape(_ROLE_LABELS.get(role, role))))
        if code:
            tag_line1.append("代号 %s" % _html.escape(code))
        if lvl:
            tag_line1.append("级别：%s" % _html.escape(lvl))
        tag_line1.append("<span style='color:%s;font-weight:600;'>%s</span>"
                         % (_C["accent_cyan"] if is_fly else _C["text_secondary"],
                            "空中单位" if is_fly else "地面单位"))
        tag_line2 = []
        if apply_way:
            tag_line2.append("攻击方式：%s" % _html.escape(apply_way))
        if dmgs:
            tag_line2.append("伤害：%s" % _html.escape("/".join(dmgs)))
        if races:
            tag_line2.append("种族：%s" % _html.escape("/".join(races)))
        if round_no:
            tag_line2.append("<span style='color:%s;'>第 %02d 回合%s</span>"
                             % (_C["text_dim"], int(round_no),
                                (" · %s" % _html.escape(type_name)) if type_name else ""))
        elif type_name:
            tag_line2.append("<span style='color:%s;'>%s</span>" % (_C["text_dim"], _html.escape(type_name)))
        if parent_boss:
            tag_line2.append("<span style='color:%s;'>伴生于 %s</span>"
                             % (_C["accent_amber"], _html.escape(parent_boss)))
        tag_lines = []
        if tag_line1:
            tag_lines.append(" &nbsp;·&nbsp; ".join(tag_line1))
        if tag_line2:
            tag_lines.append(" &nbsp;·&nbsp; ".join(tag_line2))
        self._tags_lbl.setText("<br/>".join(tag_lines))
        self._tags_lbl.setVisible(bool(tag_lines))

        dim = _C["text_dim"]
        hi = _C["text_bright"]
        am = _C["accent_amber"]
        if st:
            hdr_cap = (
                "<span style='color:%s;font-weight:700;'>终极模拟 · 卫戍基准面板</span>"
                " <span style='color:%s;'>（实战逐回合叠加攻坚装备与移速加成）</span>"
                % (_C["accent_cyan"], dim)
            )
            core_items = [
                ("生命", _fmt_boss_stat(st.get("hp")), am),
                ("攻击", _fmt_boss_stat(st.get("atk")), hi),
                ("防御", _fmt_boss_stat(st.get("def")), hi),
                ("法抗", _fmt_boss_stat(st.get("res")), hi),
            ]
            if st.get("ep_res") and float(st["ep_res"]) > 0:
                core_items.append(("元素抗性", _fmt_boss_stat(st["ep_res"]), _C["accent_cyan"]))
            if st.get("ep_dmg_res") and float(st["ep_dmg_res"]) > 0:
                core_items.append(("损伤抵抗", _fmt_boss_stat(st["ep_dmg_res"]), _C["accent_cyan"]))
            line1 = " &nbsp;&nbsp; ".join(
                "<span style='white-space:nowrap;'><span style='color:%s;'>%s</span> "
                "<span style='color:%s;font-weight:700;'>%s</span></span>"
                % (dim, k, c, v) for k, v, c in core_items
            )
            extras = []
            if st.get("interval") is not None:
                extras.append(("攻击间隔", "%ss" % _fmt_boss_stat(st["interval"]), hi))
            if st.get("speed") is not None:
                extras.append(("移速", _fmt_boss_stat(st["speed"]), hi))
            if st.get("weight") is not None:
                extras.append(("重量", _fmt_boss_stat(st["weight"]), hi))
            rng = st.get("range")
            if rng is not None and float(rng) > 0:
                extras.append(("攻击距离", "%s 格" % _fmt_boss_stat(rng), _C["accent_cyan"]))
            elif apply_way in ("近战", "近战/远程", "不攻击"):
                extras.append(("攻击距离", apply_way, _C["text_secondary"]))
            if st.get("hp_regen") and float(st["hp_regen"]) > 0:
                extras.append(("生命回复", "%s/秒" % _fmt_boss_stat(st["hp_regen"]), "#6BE585"))
            if st.get("block_cnt") and int(st["block_cnt"]) > 1:
                extras.append(("占用阻挡", str(int(st["block_cnt"])), am))
            if st.get("life_cost") is not None:
                extras.append(("目标生命扣除", str(int(st["life_cost"])), _C["text_secondary"]))
            if st.get("factor") is not None:
                extras.append(("数量系数", _fmt_boss_stat(st["factor"]), _C["text_secondary"]))
            if engine is not None and ek and ek in engine.enemy_attrs:
                pw = engine.enemy_power(ek)
                if pw > 0:
                    extras.append(("战力分", _fmt_boss_stat(round(pw)), _C["accent_cyan"]))

            stat_lines = [hdr_cap, line1]
            # 按最多 4 项/行分组，避免 Qt 富文本在中文词中间意外断行（如「数\n量系数」）
            for i in range(0, len(extras), 4):
                chunk = extras[i:i + 4]
                stat_lines.append(" &nbsp;&nbsp; ".join(
                    "<span style='color:%s;'>%s</span> "
                    "<span style='color:%s;font-weight:700;'>%s</span>"
                    % (dim, k, c, v) for k, v, c in chunk
                ))
            immunes = list(ed.get("immunes") or ())
            if immunes:
                stat_lines.append(
                    "<span style='color:%s;'>异常免疫</span> "
                    "<span style='color:%s;font-weight:700;'>%s</span>"
                    % (dim, _C["accent_pink"], " · ".join(_html.escape(x) for x in immunes))
                )
            ov_eff = ov_note or str(ed.get("override_note") or "").strip()
            if ov_eff:
                stat_lines.append(
                    "<span style='color:%s;'>• %s</span>"
                    % (_C["accent_cyan_bright"], _html.escape(ov_eff))
                )
            self._stats_lbl.setText("<br/>".join(stat_lines))
        else:
            self._stats_lbl.setText("<span style='color:%s;'>暂无基础属性数据</span>" % dim)

        blocks = []
        if wave_detail:
            blocks.append(
                "<div style='color:%s;font-weight:700;margin-bottom:2px;'>// 本波次出怪</div>"
                "<div style='margin:2px 0;color:%s;'>%s</div>"
                % (_C["accent_cyan"], _C["text_primary"], _html.escape(wave_detail))
            )

        ab_list = []
        if summon_info and summon_info.get("abilities"):
            ab_list = list(summon_info["abilities"])
        elif ed.get("abilities"):
            ab_list = list(ed["abilities"])
        if ab_list:
            alines = []
            for item in ab_list:
                s_ab = str(item or "").strip()
                if not s_ab:
                    continue
                if len(s_ab) <= 10 and (s_ab.endswith("形态") or s_ab.endswith("阶段")):
                    alines.append(
                        "<div style='margin:5px 0 2px 0;color:%s;font-weight:700;'>【%s】</div>"
                        % (am, _html.escape(s_ab))
                    )
                else:
                    alines.append("<div style='margin:2px 0;'>• %s</div>" % _fmt_boss_ability_html(s_ab))
            if alines:
                blocks.append(
                    "<div style='color:%s;font-weight:700;margin:%s;'>// 技能与特性</div>"
                    % (am, "6px 0 2px 0" if blocks else "0 0 2px 0")
                    + "".join(alines)
                )

        brief_txt = str(ed.get("brief_desc") or "").strip()
        desc_txt = str(ed.get("description") or "").strip()
        if brief_txt or desc_txt:
            dparts = []
            if brief_txt and brief_txt != desc_txt:
                dparts.append("<div style='margin:2px 0;'>%s</div>" % _html.escape(brief_txt))
            if desc_txt:
                dparts.append("<div style='margin:2px 0;color:%s;'>%s</div>"
                              % (_C["text_secondary"], _html.escape(desc_txt)))
            blocks.append(
                "<div style='color:%s;font-weight:700;margin:%s;'>// 档案简介</div>"
                % (_C["accent_cyan"], "6px 0 2px 0" if blocks else "0 0 2px 0")
                + "".join(dparts)
            )

        if blocks:
            self._sep1.show()
            self._body.setText("".join(blocks))
            self._body.show()
        else:
            self._sep1.hide()
            self._body.hide()

        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)
        self.adjustSize()
        try:
            h = self.layout().heightForWidth(self.WIDTH)
            if h and h > 0:
                self.setFixedHeight(int(h))
        except Exception:
            pass

        _position_floating_card(self, anchor=anchor, anchor_rect=anchor_rect)
        self.show()
        self.raise_()


class _MapHoverCard(QtWidgets.QWidget):
    """预测页与反推页作战地图悬停详情浮窗（悬停即见实拍大图、地形格子、出现概率与特殊规则）。"""

    WIDTH = 424
    PAD = 14

    def __init__(self, parent=None):
        super().__init__(
            parent,
            QtCore.Qt.ToolTip
            | QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.setFixedWidth(self.WIDTH)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(self.PAD, self.PAD + 2, self.PAD, self.PAD)
        root.setSpacing(8)

        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(8)
        self._title = QtWidgets.QLabel(self)
        self._badge = QtWidgets.QLabel(self)
        self._badge.setFont(condensed_font(11, bold=True))
        hdr.addWidget(self._title, 1)
        hdr.addWidget(self._badge, 0, QtCore.Qt.AlignVCenter)
        root.addLayout(hdr)

        self._img = QtWidgets.QLabel(self)
        self._img.setAlignment(QtCore.Qt.AlignCenter)
        root.addWidget(self._img)

        self._body = QtWidgets.QLabel(self)
        self._body.setWordWrap(True)
        self._body.setTextFormat(QtCore.Qt.RichText)
        root.addWidget(self._body)

        self.apply_theme()
        self.hide()

    def apply_theme(self):
        self._title.setStyleSheet("color:%s; %s font-weight:700; background:transparent;"
                                  % (_C["text_bright"], qss_px(15)))
        self._img.setStyleSheet("background:transparent; border:1px solid %s; border-radius:6px;"
                                % _C["border_default"])
        self._body.setStyleSheet("color:%s; %s background:transparent;"
                                 % (_C["text_primary"], qss_px(12)))
        self.update()

    def paintEvent(self, _ev):    # noqa: N802
        p = QtGui.QPainter(self)
        _paint_floating_card_bg(self, p)
        p.end()

    def show_map(self, stage_id, icons, engine=None, anchor=None, extra_note=""):
        short = _stage_short(stage_id)
        if not short:
            return
        self.apply_theme()
        info = _map_info_lookup(short) or {}
        self._title.setText("战场 " + _stage_label(short))

        w, tot, pct, in_pool = _stage_weight_info(engine, short)
        pill_r = "border-radius:8px;" if is_closure() else ""
        if in_pool:
            is_rare = (w <= 15)
            bcol = _C["accent_amber"] if is_rare else _C["accent_cyan"]
            self._badge.setText("概率 %.2f%%" % pct)
            self._badge.setStyleSheet(
                "color:%s; background:%s; border:1px solid %s; padding:1px 7px; %s"
                % (bcol, _C["bg_well"], bcol, pill_r)
            )
            self._badge.show()
        elif extra_note:
            self._badge.setText(str(extra_note))
            self._badge.setStyleSheet(
                "color:%s; background:%s; border:1px solid %s; padding:1px 7px; %s"
                % (_C["text_secondary"], _C["bg_well"], _C["border_default"], pill_r)
            )
            self._badge.show()
        else:
            self._badge.hide()

        img_w = self.WIDTH - self.PAD * 2 - 2
        img_h = int(round(img_w * 9.0 / 16.0))
        pm = icons.stage_pixmap(short, width=img_w, height=img_h, radius=5)
        if pm is not None and not pm.isNull():
            self._img.setPixmap(pm)
            self._img.setFixedSize(pm.size())
            self._img.show()
        else:
            self._img.hide()

        am = _C["accent_amber"]
        blocks = []
        for tr in (info.get("terrain_rules") or ()):
            tname = _html.escape(str(tr.get("name") or ""))
            tcnt = int(tr.get("count") or 0)
            tdesc = _html.escape(str(tr.get("desc") or ""))
            blocks.append(
                "<div style='margin:2px 0;'><span style='color:%s;font-weight:700;'>【%s%s】</span>%s</div>"
                % (am, tname, (" ×%d" % tcnt) if tcnt else "", tdesc)
            )
        if blocks:
            self._body.setText("".join(blocks))
            self._body.show()
        else:
            self._body.hide()

        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)
        self.adjustSize()
        try:
            h = self.layout().heightForWidth(self.WIDTH)
            if h and h > 0:
                self.setFixedHeight(int(h))
        except Exception:
            pass

        _position_floating_card(self, anchor=anchor)
        self.show()
        self.raise_()


def _make_icon_lbl(pm, size):
    lbl = QtWidgets.QLabel()
    lbl.setFixedSize(int(size), int(size))
    lbl.setAlignment(QtCore.Qt.AlignCenter)
    lbl.setStyleSheet("background: transparent;")
    if pm is not None:
        lbl.setPixmap(pm)
    return lbl


class _ElidedLabel(QtWidgets.QLabel):
    """自动右侧省略号截断的单行标签（paintEvent 直接截断绘制，避免 setCellWidget 期间反复 setText 触发重排）。"""

    def __init__(self, text="", parent=None):
        super().__init__("", parent)
        self._full_text = str(text or "")
        self._elide_sig = None
        self._elide_txt = ""
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)

    def setText(self, text):          # noqa: N802
        s = str(text or "")
        if s != self._full_text:
            self._full_text = s
            self._elide_sig = None
            self.update()

    def setFont(self, font):          # noqa: N802
        super().setFont(font)
        self._elide_sig = None

    def sizeHint(self):               # noqa: N802
        return QtCore.QSize(24, self.fontMetrics().height() + 2)

    def paintEvent(self, _ev):        # noqa: N802
        if not self._full_text:
            return
        r = self.contentsRect()
        w = max(16, r.width() - 2)
        f = self.font()
        sig = (w, self._full_text, f.pixelSize(), f.pointSize(), f.weight())
        if sig != self._elide_sig:
            self._elide_sig = sig
            self._elide_txt = self.fontMetrics().elidedText(self._full_text, QtCore.Qt.ElideRight, w)
        p = QtGui.QPainter(self)
        p.setFont(f)
        self.style().drawItemText(
            p, r,
            int(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter | QtCore.Qt.TextSingleLine),
            self.palette(), self.isEnabled(), self._elide_txt, self.foregroundRole(),
        )
        p.end()


def _make_entry_badge(num, size=16):
    out = QtGui.QPixmap(size, size)
    out.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(out)
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(QtGui.QColor(_ENTRY_COLOR))
    p.drawEllipse(QtCore.QRectF(0.5, 0.5, size - 1.0, size - 1.0))
    p.setPen(QtGui.QColor("#FFFFFF"))
    p.setFont(condensed_font(max(8, int(size * 0.62)), bold=True))
    p.drawText(QtCore.QRectF(0, 0, size, size), QtCore.Qt.AlignCenter, str(int(num)))
    p.end()
    return out


class _DotMark(QtWidgets.QWidget):
    def __init__(self, color, size=8, parent=None):
        super().__init__(parent)
        self._color = color
        self.setFixedSize(size, size)

    def set_color(self, color):
        self._color = color
        self.update()

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(self._color))
        r = min(self.width(), self.height())
        p.drawEllipse(QtCore.QRectF(0.5, 0.5, r - 1.0, r - 1.0))
        p.end()


class _LineMark(QtWidgets.QWidget):
    def __init__(self, dashed=False, parent=None):
        super().__init__(parent)
        self._dashed = bool(dashed)
        self.setFixedSize(16, 10)

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        col = QtGui.QColor(_C["text_secondary"])
        pen = QtGui.QPen(col, 1.8)
        if self._dashed:
            pen.setStyle(QtCore.Qt.DashLine)
        p.setPen(pen)
        y = self.height() / 2.0
        p.drawLine(QtCore.QPointF(1, y), QtCore.QPointF(self.width() - 1, y))
        p.end()


class _RingMark(QtWidgets.QWidget):
    def __init__(self, size=11, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        pen = QtGui.QPen(QtGui.QColor(_C["text_secondary"]), 1.6)
        p.setPen(pen)
        p.setBrush(QtCore.Qt.NoBrush)
        s = min(self.width(), self.height())
        p.drawEllipse(QtCore.QRectF(1.5, 1.5, s - 3.0, s - 3.0))
        p.end()


class _TileMark(QtWidgets.QWidget):
    def __init__(self, roadblock=False, parent=None):
        super().__init__(parent)
        self._roadblock = bool(roadblock)
        self.setFixedSize(11, 11)

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        light = _is_light_theme()
        p.setPen(QtCore.Qt.NoPen)
        if self._roadblock:
            bg = QtGui.QColor(30, 40, 60, 32) if light else QtGui.QColor(255, 255, 255, 34)
            fg = QtGui.QColor(30, 40, 60, 120) if light else QtGui.QColor(255, 255, 255, 105)
            p.setBrush(bg)
            p.drawRoundedRect(QtCore.QRectF(0.5, 0.5, 10, 10), 2, 2)
            p.setBrush(fg)
            p.drawRoundedRect(QtCore.QRectF(3, 3, 5, 5), 1, 1)
        else:
            bg = QtGui.QColor(30, 40, 60, 76) if light else QtGui.QColor(255, 255, 255, 68)
            p.setBrush(bg)
            p.drawRoundedRect(QtCore.QRectF(0.5, 0.5, 10, 10), 2, 2)
        p.end()


# 10 张 PRTS 910×512 原版 3D 战场图（4×9 有效棋盘区域）的归一化透视四角坐标：(BL, BR, TR, TL)
# 对应棋盘坐标 (u=0,v=0), (u=9,v=0), (u=9,v=4), (u=0,v=4)（u 为列 0..9 左→右，v 为行 0..4 下→上）
_STAGE_QUADS_NORM = {
    "desert": ((88.0 / 480.0, 174.0 / 270.0), (427.0 / 480.0, 174.0 / 270.0),
               (399.0 / 480.0, 66.0 / 270.0), (120.0 / 480.0, 66.0 / 270.0)),
    "city":   ((88.0 / 480.0, 173.0 / 270.0), (424.0 / 480.0, 173.0 / 270.0),
               (400.0 / 480.0, 66.0 / 270.0), (120.0 / 480.0, 66.0 / 270.0)),
    "ice":    ((81.0 / 480.0, 204.0 / 270.0), (410.0 / 480.0, 204.0 / 270.0),
               (384.0 / 480.0, 97.0 / 270.0), (112.0 / 480.0, 97.0 / 270.0)),
    "palace": ((75.0 / 480.0, 175.0 / 270.0), (408.0 / 480.0, 175.0 / 270.0),
               (386.0 / 480.0, 66.0 / 270.0), (106.0 / 480.0, 66.0 / 270.0)),
}
_STAGE_BIOME = {
    "m01": "desert", "m02": "desert", "m03": "desert", "m04": "desert", "m06": "desert",
    "m05": "city", "m09": "ice", "m11": "ice", "m10": "palace", "m12": "palace",
}


def _solve_homography(src_pts, dst_pts):
    """由 4 组对应点求解 3×3 单应性透视投影矩阵 H（纯 numpy，无外部依赖）。"""
    rows = []
    rhs = []
    for (x, y), (u, v) in zip(src_pts, dst_pts):
        rows.append([x, y, 1.0, 0.0, 0.0, 0.0, -u * x, -u * y])
        rhs.append(u)
        rows.append([0.0, 0.0, 0.0, x, y, 1.0, -v * x, -v * y])
        rhs.append(v)
    h = np.linalg.solve(np.array(rows, dtype=np.float64), np.array(rhs, dtype=np.float64))
    return np.array([[h[0], h[1], h[2]], [h[3], h[4], h[5]], [h[6], h[7], 1.0]], dtype=np.float64)


class _RouteFilterChip(QtWidgets.QPushButton):
    """地图下方的紧凑路线/航线切换芯片（悬停即时预览、点击锁定单条或恢复全部）。"""

    hovered = QtCore.pyqtSignal(object)   # path_idx (int) | "all" | None

    def __init__(self, label, dot_color=None, route_key="all", parent=None):
        super().__init__(parent)
        self._route_key = route_key
        self._dot_color = str(dot_color or "")
        self.setObjectName("obsRouteChip")
        self.setCheckable(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFixedHeight(23)
        self.setFont(sans_font(10, bold=True))
        if self._dot_color:
            pm = QtGui.QPixmap(9, 9)
            pm.fill(QtCore.Qt.transparent)
            pt = QtGui.QPainter(pm)
            pt.setRenderHint(QtGui.QPainter.Antialiasing, True)
            pt.setPen(QtCore.Qt.NoPen)
            pt.setBrush(QtGui.QColor(self._dot_color))
            pt.drawEllipse(QtCore.QRectF(1.0, 1.0, 7.0, 7.0))
            pt.end()
            self.setIcon(QtGui.QIcon(pm))
            self.setIconSize(QtCore.QSize(9, 9))
        self.setText(str(label))

    def enterEvent(self, ev):     # noqa: N802
        self.hovered.emit(self._route_key)
        super().enterEvent(ev)

    def leaveEvent(self, ev):     # noqa: N802
        self.hovered.emit(None)
        super().leaveEvent(ev)


class BattleMapCanvas(QtWidgets.QWidget):
    """原版 3D 战场实拍图 + 2D→3D 透视校准出怪路线画布（支持悬浮/选中高亮与双层描边抗亮底）。"""

    _WALK_BG = frozenset("rSEiomuxdc")
    _SPECIAL_DOT = frozenset("iomuxd")

    def __init__(self, icons=None, parent=None):
        super().__init__(parent)
        self._icons = icons
        self.setMinimumHeight(176)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self._wave = None
        self._stage_short = ""
        self._focus_paths = None     # set[int] or None
        self._focus_color = None
        self._path_colors = {}       # path_idx -> hex color string
        self._crop_cache = {}        # stage_short -> (QPixmap_cropped, H_norm_3x3, aspect_w_over_h)

    def _get_real_map(self, stage_short):
        sh = _stage_short(stage_short)
        if not sh or sh not in _STAGE_BIOME or self._icons is None:
            return None
        cached = self._crop_cache.get(sh)
        if cached is not None:
            return cached
        fp = self._icons._find_file("stage", sh)
        raw = self._icons._load_raw_pixmap(fp) if fp else None
        if raw is None or raw.isNull():
            return None
        iw, ih = raw.width(), raw.height()
        quad = _STAGE_QUADS_NORM[_STAGE_BIOME[sh]]
        # 紧贴 4×9 有效棋盘四周裁剪并留出精致景框，让实际作战格占满画布
        xs = [p[0] for p in quad]
        ys = [p[1] for p in quad]
        cx0 = max(0.0, min(xs) - 0.055)
        cx1 = min(1.0, max(xs) + 0.055)
        cy0 = max(0.0, min(ys) - 0.085)
        cy1 = min(1.0, max(ys) + 0.085)
        px0 = int(round(cx0 * iw))
        py0 = int(round(cy0 * ih))
        pw = max(1, int(round((cx1 - cx0) * iw)))
        ph = max(1, int(round((cy1 - cy0) * ih)))
        cropped = raw.copy(px0, py0, pw, ph)
        # 构造从 4×9 棋盘坐标 (u∈[0,9], v∈[0,4]) 到裁剪图归一化坐标 ([0,1]×[0,1]) 的透视矩阵
        src4 = [(0.0, 0.0), (9.0, 0.0), (9.0, 4.0), (0.0, 4.0)]
        dst4 = [((p[0] * iw - px0) / float(pw), (p[1] * ih - py0) / float(ph)) for p in quad]
        H = _solve_homography(src4, dst4)
        res = (cropped, H, float(pw) / float(ph))
        self._crop_cache[sh] = res
        return res

    def _sync_height(self):
        rm = self._get_real_map(self._stage_short) if self._wave else None
        grid = (self._wave or {}).get("map") or []
        if rm is not None and len(grid) == 4 and max((len(r) for r in grid), default=0) == 9:
            aspect = rm[2]
            w = max(280, self.width() or 380)
            h = int(round((w - 8) / max(1.4, aspect))) + 6
            self.setFixedHeight(max(176, min(252, h)))
        elif grid:
            rows = len(grid)
            cols = max((len(r) for r in grid), default=9)
            h = 140 if cols <= 9 else 124
            self.setFixedHeight(max(120, min(180, int(round(h * rows / 4.0)))))
        else:
            self.setFixedHeight(176)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self._wave is not None:
            self._sync_height()

    def set_wave(self, wave, stage_id="", path_colors=None):
        self._wave = wave
        self._stage_short = _stage_short(stage_id)
        self._focus_paths = None
        self._focus_color = None
        self._path_colors = dict(path_colors or {})
        self._sync_height()
        self.update()

    def set_focus(self, path_indices=None, color=None):
        if path_indices:
            self._focus_paths = set(int(i) for i in path_indices)
            self._focus_color = color
        else:
            self._focus_paths = None
            self._focus_color = None
        self.update()

    @staticmethod
    def _compute_lane_offsets(paths, visible_indices):
        """为多条共享路段（常见于飞行蛇形航线）分配轻量侧向偏移，避免多条线像素完全重合。"""
        if len(visible_indices) < 2:
            return {}
        edge_users = {}
        for pi in visible_indices:
            po = paths[pi]
            for leg in (po.get("legs") or ()):
                for i in range(len(leg) - 1):
                    a = (int(leg[i][0]), int(leg[i][1]))
                    b = (int(leg[i + 1][0]), int(leg[i + 1][1]))
                    if a == b:
                        continue
                    ek = (a, b) if a <= b else (b, a)
                    edge_users.setdefault(ek, set()).add(pi)
        if not any(len(u) >= 2 for u in edge_users.values()):
            return {}
        n = len(visible_indices)
        return {pi: (idx - (n - 1) / 2.0) for idx, pi in enumerate(visible_indices)}

    @staticmethod
    def _offset_polyline(pts, offset_px):
        """对折线沿法线做轻量平移（保持起终点贴近红/蓝门，中段并行防重合）。"""
        if abs(offset_px) < 0.25 or len(pts) < 2:
            return pts
        out = []
        n = len(pts)
        for i in range(n):
            if i == 0 or i == n - 1:
                out.append(pts[i])
                continue
            px, py = pts[i - 1]
            cx, cy = pts[i]
            nx, ny = pts[i + 1]
            dx1, dy1 = cx - px, cy - py
            l1 = math.hypot(dx1, dy1) or 1.0
            nx1, ny1 = -dy1 / l1, dx1 / l1
            dx2, dy2 = nx - cx, ny - cy
            l2 = math.hypot(dx2, dy2) or 1.0
            nx2, ny2 = -dy2 / l2, dx2 / l2
            mx, my = nx1 + nx2, ny1 + ny2
            ml = math.hypot(mx, my)
            if ml < 0.25:
                out.append((cx + nx1 * offset_px, cy + ny1 * offset_px))
            else:
                mx, my = mx / ml, my / ml
                dot = max(0.55, mx * nx1 + my * ny1)
                scale = min(1.35, 1.0 / dot)
                out.append((cx + mx * offset_px * scale, cy + my * offset_px * scale))
        return out

    @staticmethod
    def _draw_flow_chevrons(p, qpath, color, halo_color, spacing_px=44.0, size_px=4.8):
        """沿路径等距绘制方向小箭头（›），清晰标识蛇形飞行航线的上下折返方向。"""
        total_len = qpath.length()
        if total_len < spacing_px * 1.15:
            return
        n_marks = max(1, min(9, int(total_len // spacing_px)))
        step = 1.0 / float(n_marks + 1)
        for k in range(1, n_marks + 1):
            t = k * step
            if t < 0.08 or t > 0.90:
                continue
            pt = qpath.pointAtPercent(t)
            ang = math.radians(-qpath.angleAtPercent(t))
            ux, uy = math.cos(ang), math.sin(ang)
            nx, ny = -uy, ux
            tip = QtCore.QPointF(pt.x() + ux * size_px * 0.55, pt.y() + uy * size_px * 0.55)
            back_x = pt.x() - ux * size_px * 0.55
            back_y = pt.y() - uy * size_px * 0.55
            left = QtCore.QPointF(back_x + nx * size_px * 0.65, back_y + ny * size_px * 0.65)
            right = QtCore.QPointF(back_x - nx * size_px * 0.65, back_y - ny * size_px * 0.65)
            chev = QtGui.QPainterPath()
            chev.moveTo(left)
            chev.lineTo(tip)
            chev.lineTo(right)
            if halo_color is not None:
                hpen = QtGui.QPen(halo_color, 3.0, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
                p.setPen(hpen)
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawPath(chev)
            cpen = QtGui.QPen(color, 1.65, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
            p.setPen(cpen)
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(chev)

    @staticmethod
    def _build_smooth_path(pts, corner_r):
        path = QtGui.QPainterPath()
        if not pts:
            return path
        path.moveTo(pts[0][0], pts[0][1])
        if len(pts) == 2 or corner_r <= 0.5:
            for x, y in pts[1:]:
                path.lineTo(x, y)
            return path
        for i in range(1, len(pts) - 1):
            px, py = pts[i - 1]
            cx, cy = pts[i]
            nx, ny = pts[i + 1]
            d1 = math.hypot(cx - px, cy - py)
            d2 = math.hypot(nx - cx, ny - cy)
            if d1 < 1e-3 or d2 < 1e-3:
                path.lineTo(cx, cy)
                continue
            r = min(corner_r, d1 * 0.35, d2 * 0.35)
            in_x = cx - (cx - px) / d1 * r
            in_y = cy - (cy - py) / d1 * r
            out_x = cx + (nx - cx) / d2 * r
            out_y = cy + (ny - cy) / d2 * r
            path.lineTo(in_x, in_y)
            path.quadTo(cx, cy, out_x, out_y)
        path.lineTo(pts[-1][0], pts[-1][1])
        return path

    def _paint_real_3d_map(self, p, rect, wave, real_map):
        cropped, H, aspect = real_map
        pad = 3.0
        aw = max(40.0, rect.width() - 2 * pad)
        ah = max(40.0, rect.height() - 2 * pad)
        if aw / ah > aspect:
            dh = ah
            dw = ah * aspect
        else:
            dw = aw
            dh = aw / aspect
        ox = (rect.width() - dw) / 2.0
        oy = (rect.height() - dh) / 2.0
        img_rect = QtCore.QRectF(ox, oy, dw, dh)

        # 1) 绘制高清实拍图（带精致圆角裁剪与外边框）
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(img_rect, 7.0, 7.0)
        p.save()
        p.setClipPath(clip)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        p.drawPixmap(img_rect, cropped, QtCore.QRectF(cropped.rect()))

        # 悬浮某条路线时轻微压暗底图，让高亮路线在亮沙漠/雪地地图上依然极度醒目
        focus = self._focus_paths
        p.fillRect(img_rect, QtGui.QColor(8, 12, 20, 72 if focus else 28))

        def project_rc(rc):
            rr, cc = rc
            u = float(cc) + 0.5
            v = float(rr) + 0.5
            w_d = H[2, 0] * u + H[2, 1] * v + H[2, 2]
            nx = (H[0, 0] * u + H[0, 1] * v + H[0, 2]) / w_d
            ny = (H[1, 0] * u + H[1, 1] * v + H[1, 2]) / w_d
            return (ox + nx * dw, oy + ny * dh)

        cell_est = dw / 10.2
        paths = wave.get("paths") or []
        active_indices = [i for i, po in enumerate(paths) if not po.get("stays")]
        multi_path = len(active_indices) >= 2
        lane_rank = self._compute_lane_offsets(paths, active_indices) if (focus is None or len(focus) > 1) else {}
        lane_step = max(2.2, min(3.4, cell_est * 0.085))
        order = sorted(active_indices, key=lambda i: 1 if (focus and i in focus) else 0)
        base_lw = max(2.1, min(3.1, cell_est * 0.076))
        arrow_len = 2.75 * base_lw

        # 2) 绘制透视出怪路线：飞行航线采用圆角平滑折返 + 分色 + 归一化虚线 + 连续柔光暗底 + 方向小箭头
        for pi in order:
            po = paths[pi]
            is_fly = bool(po.get("fly"))
            p_hex = self._path_colors.get(pi)
            if focus is None:
                state = "idle"
            elif pi in focus:
                state = "lit"
            else:
                state = "dim"

            if state == "lit":
                use_col = (
                    p_hex if (p_hex and (len(focus) > 1 or not self._focus_color))
                    else (self._focus_color or p_hex or _ENTRY_COLOR)
                )
                inner_c = QtGui.QColor(use_col)
                inner_c.setAlpha(255)
                case_c = QtGui.QColor(8, 11, 18, 175 if is_fly else 225)
                lw = base_lw + (0.65 if is_fly else 0.7)
            elif state == "dim":
                inner_c = QtGui.QColor(p_hex or "#DCE6FF")
                inner_c.setAlpha(46 if is_fly else 62)
                case_c = QtGui.QColor(8, 11, 18, 28 if is_fly else 60)
                lw = max(1.3, base_lw * (0.58 if is_fly else 0.78))
            else:
                if multi_path and p_hex:
                    inner_c = QtGui.QColor(p_hex)
                    inner_c.setAlpha(215 if is_fly else 228)
                    case_c = QtGui.QColor(8, 11, 18, 115 if is_fly else 175)
                    lw = max(1.85, base_lw * (0.82 if is_fly else 0.96))
                else:
                    inner_c = QtGui.QColor("#38E8FF" if is_fly else "#F2F8FF")
                    inner_c.setAlpha(232 if is_fly else 210)
                    case_c = QtGui.QColor(8, 11, 18, 135 if is_fly else 175)
                    lw = base_lw * (0.94 if is_fly else 1.0)

            off_px = lane_rank.get(pi, 0.0) * lane_step if (state != "lit" or len(focus or ()) > 1) else 0.0
            legs_px = [self._offset_polyline([project_rc(pt) for pt in leg], off_px) for leg in (po.get("legs") or ())]
            if state == "lit" and len(legs_px) > 1:
                jc = QtGui.QColor(inner_c)
                jc.setAlpha(190)
                jpen = QtGui.QPen(jc, max(1.4, lw * 0.75))
                jpen.setStyle(QtCore.Qt.DotLine)
                jpen.setCapStyle(QtCore.Qt.RoundCap)
                p.setPen(jpen)
                for k in range(len(legs_px) - 1):
                    if legs_px[k] and legs_px[k + 1]:
                        ax, ay = legs_px[k][-1]
                        bx, by = legs_px[k + 1][0]
                        p.drawLine(QtCore.QPointF(ax, ay), QtCore.QPointF(bx, by))

            corner_r = cell_est * (0.31 if is_fly else 0.28)
            for pts in legs_px:
                if len(pts) < 2:
                    continue
                ax, ay = pts[-1]
                di = len(pts) - 2
                while di > 0 and math.hypot(ax - pts[di][0], ay - pts[di][1]) < arrow_len * 1.4:
                    di -= 1
                bx, by = pts[di]
                seg_l = math.hypot(ax - bx, ay - by) or 1.0
                ux, uy = (ax - bx) / seg_l, (ay - by) / seg_l
                tip_x = ax - ux * cell_est * 0.16
                tip_y = ay - uy * cell_est * 0.16
                base_x = tip_x - ux * arrow_len
                base_y = tip_y - uy * arrow_len
                line_pts = list(pts[:di + 1]) + [(base_x + ux * arrow_len * 0.32, base_y + uy * arrow_len * 0.32)]
                qpath = self._build_smooth_path(line_pts, corner_r)

                # 外层连续暗晕描边（避免双层虚线周期错位产生杂乱黑块）
                cpen = QtGui.QPen(case_c, lw + (2.4 if is_fly else 3.0))
                cpen.setCapStyle(QtCore.Qt.RoundCap)
                cpen.setJoinStyle(QtCore.Qt.RoundJoin)
                p.setPen(cpen)
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawPath(qpath)

                # 内层亮色路径（飞行虚线按 lw 归一化像素步长，干净锐利）
                ipen = QtGui.QPen(inner_c, lw)
                ipen.setCapStyle(QtCore.Qt.RoundCap)
                ipen.setJoinStyle(QtCore.Qt.RoundJoin)
                if is_fly and state != "dim":
                    dash_px = 6.4 if state == "lit" else 5.2
                    gap_px = 4.6 if state == "lit" else 4.2
                    ipen.setDashPattern([dash_px / max(1.0, lw), gap_px / max(1.0, lw)])
                elif is_fly:
                    ipen.setDashPattern([4.0 / max(1.0, lw), 4.5 / max(1.0, lw)])
                p.setPen(ipen)
                p.drawPath(qpath)

                # 高亮态（或单条飞行航线）沿途加方向小箭头，一眼看清蛇形航线上下流向
                if state == "lit" or (state == "idle" and is_fly and not multi_path):
                    chev_col = QtGui.QColor("#FFFFFF") if state == "lit" else inner_c
                    chev_halo = QtGui.QColor(8, 11, 18, 195) if state == "lit" else QtGui.QColor(8, 11, 18, 130)
                    self._draw_flow_chevrons(
                        p, qpath, chev_col, chev_halo,
                        spacing_px=44.0 if state == "lit" else 54.0,
                        size_px=4.8 if state == "lit" else 4.0,
                    )

                if state != "dim":
                    hw = arrow_len * (0.60 if state == "lit" else 0.52)
                    tri = QtGui.QPolygonF([
                        QtCore.QPointF(tip_x, tip_y),
                        QtCore.QPointF(base_x - uy * hw, base_y + ux * hw),
                        QtCore.QPointF(base_x + uy * hw, base_y - ux * hw),
                    ])
                    p.setPen(QtGui.QPen(case_c, 1.3, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
                    p.setBrush(inner_c)
                    p.drawPolygon(tri)

        # 3) 红门入口编号圆标（带高对比白边+暗晕，精准压在对应红门中心）
        entries = wave.get("entries") or []
        er = max(8.0, min(11.5, cell_est * 0.28))
        efont = condensed_font(max(9, int(er * 1.15)), bold=True)
        for idx, (rr, cc) in enumerate(entries):
            cx, cy = project_rc((rr, cc))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(8, 11, 18, 180))
            p.drawEllipse(QtCore.QPointF(cx, cy), er + 2.2, er + 2.2)
            p.setPen(QtGui.QPen(QtGui.QColor("#FFFFFF"), 1.5))
            p.setBrush(QtGui.QColor(_ENTRY_COLOR))
            p.drawEllipse(QtCore.QPointF(cx, cy), er, er)
            p.setPen(QtGui.QColor("#FFFFFF"))
            p.setFont(efont)
            p.drawText(QtCore.QRectF(cx - er, cy - er, er * 2, er * 2),
                       QtCore.Qt.AlignCenter, str(idx + 1))

        p.restore()
        p.setPen(QtGui.QPen(QtGui.QColor(_C["border_default"]), 1.2))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawPath(clip)

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        rect = self.rect()
        p.fillRect(rect, QtCore.Qt.transparent)
        wave = self._wave
        grid = (wave or {}).get("map") or []
        if not grid:
            p.end()
            return

        # 优先渲染高清原版 3D 战场图 + 透视路线；非 4×9 或缺图时自动回退 2D 网格
        if len(grid) == 4 and max((len(r) for r in grid), default=0) == 9:
            rm = self._get_real_map(self._stage_short)
            if rm is not None:
                self._paint_real_3d_map(p, rect, wave, rm)
                p.end()
                return

        rows = len(grid)
        cols = max((len(r) for r in grid), default=1)
        pad_x, pad_y = 8.0, 6.0
        gap = 2.0
        avail_w = max(40.0, rect.width() - 2 * pad_x)
        avail_h = max(40.0, rect.height() - 2 * pad_y)
        cell = min((avail_w - gap * (cols - 1)) / cols, (avail_h - gap * (rows - 1)) / rows)
        cell = max(12.0, min(36.0, cell))
        step = cell + gap
        total_w = cols * step - gap
        total_h = rows * step - gap
        ox = (rect.width() - total_w) / 2.0
        oy = (rect.height() - total_h) / 2.0

        def center_of(rc):
            rr, cc = rc
            return (ox + cc * step + cell / 2.0, oy + (rows - 1 - rr) * step + cell / 2.0)

        light = _is_light_theme()
        col_walk = QtGui.QColor(30, 40, 60, 24) if light else QtGui.QColor(255, 255, 255, 26)
        col_floor = QtGui.QColor(30, 40, 60, 11) if light else QtGui.QColor(255, 255, 255, 12)
        col_fence = QtGui.QColor(30, 40, 60, 56) if light else QtGui.QColor(255, 255, 255, 52)
        col_wall = QtGui.QColor(30, 40, 60, 74) if light else QtGui.QColor(255, 255, 255, 68)
        col_block = QtGui.QColor(30, 40, 60, 110) if light else QtGui.QColor(255, 255, 255, 86)
        col_ring = QtGui.QColor(30, 40, 60, 150) if light else QtGui.QColor(255, 255, 255, 145)
        col_dot = QtGui.QColor(30, 40, 60, 85) if light else QtGui.QColor(255, 255, 255, 90)
        col_idle = QtGui.QColor(25, 35, 55) if light else QtGui.QColor(255, 255, 255)

        entries = wave.get("entries") or []
        entry_idx = {(int(r), int(c)): i for i, (r, c) in enumerate(entries)}
        rad = max(2.5, min(4.5, cell * 0.14))

        # 1) 地形格子
        for r in range(rows):
            row_s = grid[r]
            y = oy + (rows - 1 - r) * step
            for c, ch in enumerate(row_s):
                x = ox + c * step
                fill = None
                if ch in self._WALK_BG:
                    fill = col_walk
                elif ch == "f":
                    fill = col_floor
                elif ch == "b":
                    fill = col_fence
                elif ch == "W":
                    fill = col_wall
                if fill is not None:
                    p.setPen(QtCore.Qt.NoPen)
                    p.setBrush(fill)
                    p.drawRoundedRect(QtCore.QRectF(x, y, cell, cell), rad, rad)
                cx = x + cell / 2.0
                cy = y + cell / 2.0
                if ch == "c":
                    bw = cell * 0.54
                    p.setPen(QtCore.Qt.NoPen)
                    p.setBrush(col_block)
                    p.drawRoundedRect(QtCore.QRectF(cx - bw / 2.0, cy - bw / 2.0, bw, bw), 2.0, 2.0)
                if (r, c) not in entry_idx:
                    if ch == "E":
                        p.setPen(QtGui.QPen(col_ring, max(1.5, cell * 0.065)))
                        p.setBrush(QtCore.Qt.NoBrush)
                        rr = max(3.0, cell * 0.21)
                        p.drawEllipse(QtCore.QPointF(cx, cy), rr, rr)
                    elif ch in self._SPECIAL_DOT:
                        p.setPen(QtCore.Qt.NoPen)
                        p.setBrush(col_dot)
                        p.drawEllipse(QtCore.QPointF(cx, cy), 1.9, 1.9)

        # 2) 出怪路径（未高亮的先画，高亮的后画叠在最上层）
        paths = wave.get("paths") or []
        focus = self._focus_paths
        order = sorted(range(len(paths)), key=lambda i: 1 if (focus and i in focus) else 0)
        line_w = 2.4 if cell >= 28 else 1.75
        arrow_len = 2.5 * line_w

        for pi in order:
            po = paths[pi]
            if po.get("stays"):
                continue
            p_hex = self._path_colors.get(pi)
            if focus is None:
                state = "idle"
            elif pi in focus:
                state = "lit"
            else:
                state = "dim"
            if state == "lit":
                use_col = (
                    p_hex if (p_hex and (len(focus) > 1 or not self._focus_color))
                    else (self._focus_color or p_hex or _ENTRY_COLOR)
                )
                base_c = QtGui.QColor(use_col)
                alpha = 245
            elif state == "dim":
                base_c = QtGui.QColor(p_hex or col_idle)
                alpha = 32
            else:
                base_c = QtGui.QColor(p_hex or col_idle)
                alpha = 185 if p_hex else 86
            base_c.setAlpha(alpha)

            legs_px = [[center_of(pt) for pt in leg] for leg in (po.get("legs") or ())]
            # 中途传送虚线（高亮时画）
            if state == "lit" and len(legs_px) > 1:
                jc = QtGui.QColor(base_c)
                jc.setAlpha(155)
                jpen = QtGui.QPen(jc, max(1.2, line_w * 0.75))
                jpen.setStyle(QtCore.Qt.DotLine)
                jpen.setCapStyle(QtCore.Qt.RoundCap)
                p.setPen(jpen)
                for k in range(len(legs_px) - 1):
                    if legs_px[k] and legs_px[k + 1]:
                        ax, ay = legs_px[k][-1]
                        bx, by = legs_px[k + 1][0]
                        p.drawLine(QtCore.QPointF(ax, ay), QtCore.QPointF(bx, by))

            pen = QtGui.QPen(base_c, line_w)
            pen.setCapStyle(QtCore.Qt.RoundCap)
            pen.setJoinStyle(QtCore.Qt.RoundJoin)
            if po.get("fly"):
                pen.setDashPattern([5.6 / max(1.0, line_w), 4.0 / max(1.0, line_w)])
            corner_r = cell * 0.28

            for pts in legs_px:
                if len(pts) < 2:
                    continue
                ax, ay = pts[-1]
                di = len(pts) - 2
                while di > 0 and math.hypot(ax - pts[di][0], ay - pts[di][1]) < arrow_len * 1.4:
                    di -= 1
                bx, by = pts[di]
                seg_l = math.hypot(ax - bx, ay - by) or 1.0
                ux, uy = (ax - bx) / seg_l, (ay - by) / seg_l
                tip_x = ax - ux * cell * 0.14
                tip_y = ay - uy * cell * 0.14
                base_x = tip_x - ux * arrow_len
                base_y = tip_y - uy * arrow_len
                line_pts = list(pts[:di + 1]) + [(base_x + ux * arrow_len * 0.35, base_y + uy * arrow_len * 0.35)]
                qpath = self._build_smooth_path(line_pts, corner_r)
                p.setPen(pen)
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawPath(qpath)

                hw = arrow_len * 0.58
                tri = QtGui.QPolygonF([
                    QtCore.QPointF(tip_x, tip_y),
                    QtCore.QPointF(base_x - uy * hw, base_y + ux * hw),
                    QtCore.QPointF(base_x + uy * hw, base_y - ux * hw),
                ])
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(base_c)
                p.drawPolygon(tri)

        # 3) 入口圆标（压在路线最上层）
        er = max(6.5, (cell - 8.0) / 2.0)
        efont = condensed_font(max(8, int(er * 1.2)), bold=True)
        for idx, (rr, cc) in enumerate(entries):
            cx, cy = center_of((rr, cc))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(_ENTRY_COLOR))
            p.drawEllipse(QtCore.QPointF(cx, cy), er, er)
            p.setPen(QtGui.QColor("#FFFFFF"))
            p.setFont(efont)
            p.drawText(QtCore.QRectF(cx - er, cy - er, er * 2, er * 2),
                       QtCore.Qt.AlignCenter, str(idx + 1))
        p.end()


class WaveRulerBar(QtWidgets.QWidget):
    """时间轴顶部刻度尺（与下方每一行的 WaveTrackBar 像素对齐）。"""

    def __init__(self, left_width=216, parent=None):
        super().__init__(parent)
        self._left_w = int(left_width)
        self._end = 10.0
        self.setFixedHeight(max(28, scale_px(30)))

    def set_params(self, end_sec, left_width=216):
        self._end = float(end_sec or 0.0)
        self._left_w = int(left_width)
        self.update()

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        r = self.rect()
        p.setPen(QtGui.QColor(_C["text_dim"]))
        p.setFont(sans_font(11))
        p.drawText(QtCore.QRectF(0, 0, self._left_w - 6, r.height()),
                   QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, "选中一行看它的路线")

        tx0 = self._left_w + 4
        tw = max(40, r.width() - tx0 - 14)
        span, ticks = _timeline_ticks(self._end, tw)
        p.setPen(QtGui.QColor(_C["text_primary"]))
        p.setFont(sans_font(13, bold=True))
        box_w = 54.0
        for t in ticks:
            px = tx0 + (t / float(span)) * tw
            box_x = max(tx0, min(tx0 + tw - box_w, px - box_w / 2.0))
            align = QtCore.Qt.AlignLeft if px <= tx0 + 2 else (
                QtCore.Qt.AlignRight if px >= tx0 + tw - 2 else QtCore.Qt.AlignCenter)
            p.drawText(QtCore.QRectF(box_x, 0, box_w, r.height()),
                       align | QtCore.Qt.AlignVCenter, "%ss" % _fmt_sec(t))
        p.end()


class WaveTrackBar(QtWidgets.QWidget):
    """单波次时间点轨（竖网格 + 起止连线 + 每只怪的圆点）。"""

    def __init__(self, delay, interval, last, count, end_sec, color, parent=None):
        super().__init__(parent)
        self._delay = float(delay)
        self._interval = float(interval)
        self._last = float(last)
        self._count = int(count)
        self._end = float(end_sec or 0.0)
        self._color = color
        self.setFixedHeight(26)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)

    def set_color(self, color):
        self._color = color
        self.update()

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w = max(40.0, float(self.width() - 10))
        x0 = 4.0
        h = float(self.height())
        cy = h / 2.0
        span, ticks = _timeline_ticks(self._end, int(w))

        gcol = QtGui.QColor(30, 40, 60, 22) if _is_light_theme() else QtGui.QColor(255, 255, 255, 16)
        p.setPen(QtGui.QPen(gcol, 1.0))
        for t in ticks:
            px = x0 + (t / float(span)) * w
            p.drawLine(QtCore.QPointF(px, 2.0), QtCore.QPointF(px, h - 2.0))

        col = QtGui.QColor(self._color)
        if self._count > 1 and self._last > self._delay:
            lc = QtGui.QColor(col)
            lc.setAlpha(135)
            p.setPen(QtGui.QPen(lc, 1.8))
            ax = x0 + (self._delay / float(span)) * w
            bx = x0 + (self._last / float(span)) * w
            p.drawLine(QtCore.QPointF(ax, cy), QtCore.QPointF(bx, cy))

        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(col)
        for i in range(max(0, self._count)):
            t = self._delay + self._interval * i
            px = x0 + (t / float(span)) * w
            p.drawEllipse(QtCore.QPointF(px, cy), 2.8, 2.8)
        p.end()


class WaveEntryHeader(QtWidgets.QWidget):
    """分入口标题行（悬浮时高亮该入口所有路线）。"""

    hovered = QtCore.pyqtSignal(object)   # list[int] or None

    def __init__(self, entry_no, total_cnt, path_indices, parent=None):
        super().__init__(parent)
        self._paths = list(path_indices or ())
        # 与下方出怪行无缝相接（列表布局 spacing=0）：整个 30px 行高都是悬浮命中区，
        # 从入口标题移到首只怪时不会因中间空隙触发 leave 而闪回默认路线。
        self.setFixedHeight(30)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        h = QtWidgets.QHBoxLayout(self)
        h.setContentsMargins(2, 0, 2, 0)
        h.setSpacing(6)
        h.addWidget(_make_icon_lbl(_make_entry_badge(entry_no, 16), 16))
        t = QtWidgets.QLabel("入口 %d" % int(entry_no))
        t.setObjectName("obsNote")
        t.setFont(sans_font(12, bold=True))
        h.addWidget(t)
        sep = QtWidgets.QLabel("·")
        sep.setObjectName("obsDim")
        sep.setFont(sans_font(12, bold=True))
        h.addWidget(sep)
        c = QtWidgets.QLabel("%d 只" % int(total_cnt))
        c.setObjectName("obsDim")
        c.setFont(condensed_font(12))
        h.addWidget(c)
        h.addStretch(1)

    def enterEvent(self, ev):
        self.hovered.emit(self._paths)
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self.hovered.emit(None)
        super().leaveEvent(ev)


class WaveSpawnRow(QtWidgets.QFrame):
    """单波次交互行（左侧角色点+敌人头像+怪名+数量，右侧时间轴；点击展开详情并钉住路线）。"""

    hovered = QtCore.pyqtSignal(int, bool)   # spawn_idx, entered
    clicked = QtCore.pyqtSignal(int)         # spawn_idx

    def __init__(self, spawn_idx, sp, path_obj, end_sec, icons, left_w=192,
                 route_tag="", route_color="", parent=None):
        super().__init__(parent)
        self.setObjectName("obsSpawnRow")
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self._idx = int(spawn_idx)
        self._sp = sp
        self._path_obj = path_obj
        self._pinned = False

        role = sp["role"]
        col = _role_color(role)

        # 上下各留 3px 内边距：行高（含整行悬浮高亮区）由 20px 提高到 24px，且与相邻行无缝相接
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(4, 3, 2, 3)
        outer.setSpacing(2)

        top = QtWidgets.QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(0)

        left = QtWidgets.QWidget()
        left.setFixedWidth(int(left_w) - 4)
        left.setStyleSheet("background: transparent;")
        lh = QtWidgets.QHBoxLayout(left)
        lh.setContentsMargins(0, 0, 6, 0)
        lh.setSpacing(5)
        self._dot = _DotMark(col, 7)
        lh.addWidget(self._dot, 0, QtCore.Qt.AlignVCenter)
        pm = icons.enemy_pixmap(sp["key"], size=18, radius=3)
        lh.addWidget(_make_icon_lbl(pm, 18), 0, QtCore.Qt.AlignVCenter)
        nm = _ElidedLabel(sp["name"])
        nm.setFont(sans_font(11, bold=(role in ("special", "boss"))))
        nm.setStyleSheet("background: transparent;")
        nm.setMinimumWidth(40)
        lh.addWidget(nm, 1)
        cnt_lbl = QtWidgets.QLabel("×%d" % int(sp["count"]))
        cnt_lbl.setObjectName("obsNote")
        cnt_lbl.setFont(condensed_font(11))
        cnt_lbl.setFixedWidth(28)
        cnt_lbl.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        lh.addWidget(cnt_lbl)
        if route_tag and route_color:
            rt_lbl = QtWidgets.QLabel(str(route_tag))
            rt_lbl.setFont(condensed_font(10, bold=True))
            rt_lbl.setAlignment(QtCore.Qt.AlignCenter)
            rt_lbl.setFixedHeight(16)
            rt_lbl.setStyleSheet(
                "color:%s; background:rgba(8,12,24,140); border:1px solid %s; "
                "border-radius:4px; padding:0 4px;" % (route_color, route_color)
            )
            lh.addWidget(rt_lbl, 0, QtCore.Qt.AlignVCenter)
        flags = ("随" if sp.get("random") else "") + ("" if route_tag else ("飞" if sp.get("fly") else ""))
        if flags:
            fl = QtWidgets.QLabel(flags)
            fl.setObjectName("obsDim")
            fl.setFont(sans_font(10))
            lh.addWidget(fl)
        top.addWidget(left)

        self._track = WaveTrackBar(
            sp["delay"], sp["interval"], sp["last"], sp["count"], end_sec, col, self
        )
        top.addWidget(self._track, 1)
        outer.addLayout(top)

        detail_txt = self._build_detail(sp, path_obj)
        self._detail_txt = detail_txt
        self._detail = QtWidgets.QLabel(detail_txt)
        self._detail.setObjectName("obsDim")
        self._detail.setFont(sans_font(10))
        self._detail.setWordWrap(True)
        self._detail.setContentsMargins(16, 0, 4, 3)
        self._detail.hide()
        outer.addWidget(self._detail)

    @staticmethod
    def _build_detail(sp, po):
        role_cn = _ROLE_LABELS.get(sp["role"], sp["role"])
        if int(sp["count"]) > 1:
            tm = "%s 秒起，每 %s 秒 1 只（末只 %s 秒）" % (
                _fmt_sec(sp["delay"]), _fmt_sec(sp["interval"]), _fmt_sec(sp["last"]))
        else:
            tm = "%s 秒出现" % _fmt_sec(sp["delay"])
        parts = ["%s · %s ×%d" % (role_cn, sp["name"], int(sp["count"])), tm,
                 "飞行" if sp.get("fly") else "地面"]
        if po:
            if po.get("stays"):
                parts.append("原地不动")
            elif po.get("patrol"):
                parts.append("循环巡逻")
            if len(po.get("legs") or ()) > 1:
                parts.append("中途传送")
        if sp.get("random"):
            parts.append("随机组，战斗中抽取")
        return " · ".join(parts)

    def set_pinned(self, on):
        self._pinned = bool(on)
        self._detail.setVisible(self._pinned)
        self.setProperty("pinned", "true" if self._pinned else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def refresh_theme(self):
        col = _role_color(self._sp["role"])
        self._dot.set_color(col)
        self._track.set_color(col)

    def enterEvent(self, ev):
        self.setProperty("hovered", "true")
        self.style().unpolish(self)
        self.style().polish(self)
        self.hovered.emit(self._idx, True)
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self.setProperty("hovered", "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.hovered.emit(self._idx, False)
        super().leaveEvent(ev)

    def mousePressEvent(self, ev):
        if ev.button() == QtCore.Qt.LeftButton:
            self.clicked.emit(self._idx)
        super().mousePressEvent(ev)


class RoundWavePanel(QtWidgets.QWidget):
    """预测页右侧回合详情面板：标题 + R15隐藏首领切换 + 真实战场路线 + 图例 + 分入口时间轴。"""

    hidden_boss_toggled = QtCore.pyqtSignal(str)
    boss_hovered = QtCore.pyqtSignal(str, str, bool, object)   # boss_name, enemy_key, entered, anchor_widget
    spawn_hovered = QtCore.pyqtSignal(object, bool, object)    # payload_dict, entered, anchor_widget

    def __init__(self, icons, parent=None):
        super().__init__(parent)
        self._icons = icons
        self._wave = None
        self._round = 0
        self._type_name = ""
        self._pinned_idx = None
        self._pinned_route = None    # int path_idx or None ("全部")
        self._path_colors = {}       # path_idx -> hex color
        self._route_chips = {}       # "all" | path_idx -> _RouteFilterChip
        self._spawn_rows = []
        self._left_w = 216

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # 1) 头部：第 XX 回合 + [特性图标] 特性名 + 共 N 只
        hdr = QtWidgets.QHBoxLayout()
        hdr.setContentsMargins(2, 0, 2, 0)
        hdr.setSpacing(8)
        self._lbl_round = QtWidgets.QLabel("第 01 回合")
        self._lbl_round.setFont(sans_font(14, bold=True))
        hdr.addWidget(self._lbl_round)
        self._type_pill = QtWidgets.QFrame()
        self._type_pill.setObjectName("obsTypePill")
        self._type_pill.setFixedHeight(24)
        self._type_pill.setSizePolicy(QtWidgets.QSizePolicy.Maximum, QtWidgets.QSizePolicy.Fixed)
        tpl = QtWidgets.QHBoxLayout(self._type_pill)
        tpl.setContentsMargins(6, 2, 9, 2)
        tpl.setSpacing(4)
        self._type_ico = _make_icon_lbl(None, 16)
        self._type_txt = QtWidgets.QLabel("")
        self._type_txt.setFont(sans_font(11, bold=True))
        self._type_txt.setStyleSheet("background: transparent;")
        tpl.addWidget(self._type_ico)
        tpl.addWidget(self._type_txt)
        self._type_pill.hide()
        hdr.addWidget(self._type_pill, 0, QtCore.Qt.AlignVCenter)
        hdr.addStretch(1)
        self._lbl_total = QtWidgets.QLabel("")
        self._lbl_total.setObjectName("obsDim")
        self._lbl_total.setFont(condensed_font(12))
        hdr.addWidget(self._lbl_total, 0, QtCore.Qt.AlignVCenter)
        root.addLayout(hdr)

        # 2) 第 15 回合隐藏首领切换条（已废弃，保留隐藏空容器兼容布局）
        self._r15_box = QtWidgets.QWidget()
        self._r15_grid = QtWidgets.QGridLayout(self._r15_box)
        self._r15_grid.setContentsMargins(0, 0, 0, 0)
        self._r15_grid.setSpacing(4)
        self._r15_box.hide()
        root.addWidget(self._r15_box)

        # 3) 空态/提示
        self._empty_lbl = QtWidgets.QLabel("填写或反推锁定种子后，点左侧回合行查看战场路线与出怪时间轴")
        self._empty_lbl.setObjectName("obsDim")
        self._empty_lbl.setFont(sans_font(11))
        self._empty_lbl.setWordWrap(True)
        self._empty_lbl.setAlignment(QtCore.Qt.AlignCenter)
        self._empty_lbl.setContentsMargins(12, 24, 12, 24)
        root.addWidget(self._empty_lbl, 1)

        # 4) 原版 3D 战场与透视路线画布
        self._map = BattleMapCanvas(icons=self._icons, parent=self)
        self._map.hide()
        root.addWidget(self._map)

        # 4.5) 多航线/多路线快捷切换条（飞行多航线回合默认聚焦主航线，避免多条蛇形线叠成网）
        self._route_bar = QtWidgets.QWidget()
        self._route_bar.setStyleSheet("background: transparent;")
        self._route_bar_lay = QtWidgets.QHBoxLayout(self._route_bar)
        self._route_bar_lay.setContentsMargins(2, 0, 2, 0)
        self._route_bar_lay.setSpacing(5)
        self._route_bar.hide()
        root.addWidget(self._route_bar)

        # 5) 图例框
        self._legend = QtWidgets.QFrame()
        self._legend.setObjectName("obsWaveLegend")
        self._legend_lay = QtWidgets.QVBoxLayout(self._legend)
        self._legend_lay.setContentsMargins(8, 5, 8, 5)
        self._legend_lay.setSpacing(3)
        self._legend.hide()
        root.addWidget(self._legend)

        # 6) 时间刻度尺
        self._ruler = WaveRulerBar(self._left_w, self)
        self._ruler.hide()
        root.addWidget(self._ruler)

        # 7) 分入口时间轴滚动区
        self._scroll = QtWidgets.QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self._list_host = QtWidgets.QWidget()
        self._list_host.setStyleSheet("background: transparent;")
        self._list_lay = QtWidgets.QVBoxLayout(self._list_host)
        # spacing=0：入口标题行与各出怪行、以及相邻出怪行之间不留空隙，
        # 否则鼠标跨行时会反复经过空隙触发 leave/enter，地图在默认与高亮路线间来回闪。
        self._list_lay.setContentsMargins(0, 2, 0, 6)
        self._list_lay.setSpacing(0)
        self._scroll.setWidget(self._list_host)
        self._scroll.verticalScrollBar().valueChanged.connect(
            lambda _v: self.spawn_hovered.emit(None, False, None)
        )
        self._scroll.hide()
        root.addWidget(self._scroll, 1)

    def clear_empty(self, msg=""):
        self._wave = None
        self._pinned_idx = None
        self._pinned_route = None
        self._path_colors = {}
        self._route_chips = {}
        self._spawn_rows = []
        _clear_layout(self._r15_grid)
        _clear_layout(self._route_bar_lay)
        _clear_layout(self._legend_lay)
        _clear_layout(self._list_lay)
        self._lbl_round.setText("出怪路线")
        self._type_pill.hide()
        self._lbl_total.setText("")
        self._r15_box.hide()
        self._map.hide()
        self._route_bar.hide()
        self._legend.hide()
        self._ruler.hide()
        self._scroll.hide()
        self._empty_lbl.setText(msg or "填写或反推锁定种子后，点左侧回合行查看战场路线与出怪时间轴")
        self._empty_lbl.show()

    def set_round_wave(self, round_row, wave, r15_bosses=None, picked_hidden="", stage_id=""):
        self.setUpdatesEnabled(False)
        try:
            self._set_round_wave_inner(round_row, wave, r15_bosses=r15_bosses,
                                       picked_hidden=picked_hidden, stage_id=stage_id)
        finally:
            self.setUpdatesEnabled(True)

    def _set_round_wave_inner(self, round_row, wave, r15_bosses=None, picked_hidden="", stage_id=""):
        self._pinned_idx = None
        self._pinned_route = None
        self._path_colors = {}
        self._route_chips = {}
        self._spawn_rows = []
        if not round_row:
            self.clear_empty()
            return
        rnd = int(round_row.get("round") or 0)
        self._round = rnd
        self._lbl_round.setText("第 15 回合 · 隐秘" if rnd == 15 else ("第 %02d 回合" % rnd))

        tid = round_row.get("type_id")
        tname = round_row.get("type") or ""
        self._type_name = str(tname)
        if tname:
            pm = self._icons.type_pixmap(tid, 16)
            self._type_ico.setPixmap(pm if pm is not None else QtGui.QPixmap())
            self._type_ico.setVisible(pm is not None)
            self._type_txt.setText(tname)
            self._type_pill.show()
        else:
            self._type_pill.hide()

        # R15 隐秘首领由游戏内按 W + T 自动识别，不再展示丑陋的 6 选 1 按钮栏
        _clear_layout(self._r15_grid)
        self._r15_box.hide()

        self._wave = wave
        if not wave:
            self._lbl_total.setText(("共 %s 只" % _fmt_count(round_row.get("total"))) if round_row.get("total") else "")
            self._map.hide()
            self._route_bar.hide()
            self._legend.hide()
            self._ruler.hide()
            self._scroll.hide()
            if rnd == 15:
                self._empty_lbl.setText("第 15 回合 · 隐秘核心\n本回合隐秘首领随机出现，不作预设路线展示")
            else:
                self._empty_lbl.setText("暂无该回合关卡波次数据")
            self._empty_lbl.show()
            return

        self._empty_lbl.hide()
        self._lbl_total.setText("共 %d 只" % int(wave["total"]))

        paths = wave.get("paths") or []
        spawns = wave.get("spawns") or []
        active_paths = [i for i, po in enumerate(paths) if not po.get("stays")]
        path_meta = {}
        for pi in active_paths:
            ps = [sp for sp in spawns if sp.get("path") == pi]
            cnt = sum(int(sp.get("count") or 0) for sp in ps)
            min_e = min((int(sp.get("entry") or 0) for sp in ps), default=0)
            min_d = min((float(sp.get("delay") or 0.0) for sp in ps), default=0.0)
            has_hi = any(sp.get("role") in ("special", "boss") for sp in ps)
            is_fly = bool(paths[pi].get("fly"))
            wpts = sum(len(leg) for leg in (paths[pi].get("legs") or ()))
            path_meta[pi] = {
                "count": cnt, "entry": min_e, "delay": min_d,
                "has_hi": has_hi, "fly": is_fly, "wpts": wpts,
            }
        ordered_paths = sorted(
            active_paths,
            key=lambda i: (path_meta[i]["entry"], path_meta[i]["delay"], i),
        )
        route_rank_of = {}
        if len(ordered_paths) >= 2:
            for rk, pi in enumerate(ordered_paths):
                self._path_colors[pi] = _path_palette_color(rk)
                route_rank_of[pi] = rk + 1

        grid = wave.get("map") or []
        is_std_board = (len(grid) == 4 and max((len(r) for r in grid), default=0) == 9)
        fly_paths = [i for i in ordered_paths if path_meta[i]["fly"]]
        total_fly_wpts = sum(path_meta[i]["wpts"] for i in fly_paths)
        # 常规 4×9 战场含 2 条及以上复杂蛇形飞行航线（如 R09 / R10）时，默认单条聚焦高威胁/首条航线，其余淡隐参考
        if is_std_board and len(fly_paths) >= 2 and total_fly_wpts >= 16:
            hi_fly = [i for i in fly_paths if path_meta[i]["has_hi"]]
            self._pinned_route = hi_fly[0] if hi_fly else fly_paths[0]
        else:
            self._pinned_route = None

        self._map.set_wave(wave, stage_id=stage_id, path_colors=self._path_colors)
        self._map.show()
        self._rebuild_route_bar(ordered_paths, path_meta, route_rank_of)
        self._apply_pinned_focus()
        self._rebuild_legend(wave, show_row_route=(len(ordered_paths) >= 2))
        self._legend.show()

        # 计算左侧名字+数量列宽，让时间轴对齐且敌人名完整显示
        max_name_px = 76
        has_flag = False
        show_row_route = len(ordered_paths) >= 2
        for sp in spawns:
            est = sum(8.0 if ord(ch) < 128 else 14.0 for ch in sp["name"])
            if est > max_name_px:
                max_name_px = est
            if sp.get("random") or (sp.get("fly") and not show_row_route):
                has_flag = True
        name_w = int(min(138, max(76, max_name_px + 10)))
        self._left_w = 7 + 5 + 18 + 5 + name_w + 5 + 28 + (38 if show_row_route else 0) + (18 if has_flag else 0) + 14
        self._ruler.set_params(wave.get("end") or 10.0, self._left_w)
        self._ruler.show()

        # 按入口分组、按 delay 升序排布（精确出怪顺序）
        _clear_layout(self._list_lay)
        entries = wave.get("entries") or []
        end_sec = wave.get("end") or 10.0
        for e_idx in range(len(entries)):
            grp = [(si, sp) for si, sp in enumerate(spawns) if sp["entry"] == e_idx]
            grp.sort(key=lambda pair: (pair[1]["delay"], pair[0]))
            if not grp:
                continue
            tot_e = sum(sp["count"] for _, sp in grp)
            e_paths = sorted({sp["path"] for _, sp in grp if sp.get("path") is not None})
            eh = WaveEntryHeader(e_idx + 1, tot_e, e_paths, self._list_host)
            eh.hovered.connect(self._on_entry_hover)
            self._list_lay.addWidget(eh)
            for si, sp in grp:
                pi = sp.get("path")
                po = paths[pi] if (pi is not None and pi < len(paths)) else None
                r_tag = ""
                r_col = ""
                if show_row_route and pi in route_rank_of:
                    r_tag = "%s%d" % ("航" if (po and po.get("fly")) else "路", route_rank_of[pi])
                    r_col = self._path_colors.get(pi, "")
                row_w = WaveSpawnRow(
                    si, sp, po, end_sec, self._icons, left_w=self._left_w,
                    route_tag=r_tag, route_color=r_col, parent=self._list_host,
                )
                row_w.hovered.connect(self._on_spawn_hover)
                row_w.clicked.connect(self._on_spawn_click)
                self._spawn_rows.append((si, row_w))
                self._list_lay.addWidget(row_w)
        self._list_lay.addStretch(1)
        self._scroll.show()

    def _rebuild_route_bar(self, ordered_paths, path_meta, route_rank_of):
        _clear_layout(self._route_bar_lay)
        self._route_chips = {}
        if len(ordered_paths) < 2:
            self._route_bar.hide()
            return
        compact_bar = len(ordered_paths) >= 5
        self._route_bar_lay.setSpacing(3 if compact_bar else 5)
        all_btn = _RouteFilterChip("全部", dot_color=None, route_key="all", parent=self._route_bar)
        if compact_bar:
            all_btn.setStyleSheet("padding: 1px 6px;")
        all_btn.setToolTip("同时显示本回合全部路线（分色并行展示）")
        all_btn.hovered.connect(self._on_route_chip_hover)
        all_btn.clicked.connect(lambda: self._on_route_chip_click("all"))
        self._route_bar_lay.addWidget(all_btn)
        self._route_chips["all"] = all_btn

        for pi in ordered_paths:
            pm = path_meta[pi]
            rk = route_rank_of[pi]
            col = self._path_colors.get(pi, _ENTRY_COLOR)
            prefix = "航线" if pm["fly"] else "路线"
            lbl = ("%s%d" % ("航" if pm["fly"] else "路", rk)) if compact_bar else ("%s%d" % (prefix, rk))
            if pm["count"] > 0 and len(ordered_paths) <= 4:
                lbl += "·%d只" % pm["count"]
            btn = _RouteFilterChip(lbl, dot_color=col, route_key=pi, parent=self._route_bar)
            if compact_bar:
                btn.setStyleSheet("padding: 1px 6px;")
            btn.setToolTip("悬停预览 / 点击锁定「%s %d」（共 %d 只%s）" % (
                prefix, rk, pm["count"], " · 含特训/首领" if pm["has_hi"] else ""
            ))
            btn.hovered.connect(self._on_route_chip_hover)
            btn.clicked.connect(lambda _=False, p_i=pi: self._on_route_chip_click(p_i))
            self._route_bar_lay.addWidget(btn)
            self._route_chips[pi] = btn
        self._route_bar_lay.addStretch(1)
        self._sync_route_chips()
        self._route_bar.show()

    def _sync_route_chips(self):
        cur = "all" if self._pinned_route is None else self._pinned_route
        for key, btn in self._route_chips.items():
            btn.blockSignals(True)
            btn.setChecked(key == cur)
            btn.blockSignals(False)

    def _on_route_chip_hover(self, route_key):
        if not self._wave:
            return
        if route_key is None:
            self._apply_pinned_focus()
        elif route_key == "all":
            self._map.set_focus(None)
        else:
            self._map.set_focus([int(route_key)], self._path_colors.get(int(route_key)))

    def _on_route_chip_click(self, route_key):
        if not self._wave:
            return
        if route_key == "all" or self._pinned_route == route_key:
            self._pinned_route = None
        else:
            self._pinned_route = int(route_key)
        if self._pinned_idx is not None:
            self._pinned_idx = None
            for _si, w in self._spawn_rows:
                w.set_pinned(False)
        self._sync_route_chips()
        self._apply_pinned_focus()

    def _rebuild_legend(self, wave, show_row_route=None):
        _clear_layout(self._legend_lay)
        paths = wave.get("paths") or []
        spawns = wave.get("spawns") or []
        if show_row_route is None:
            show_row_route = sum(1 for po in paths if not po.get("stays")) >= 2
        has_ground = any((not po.get("fly")) and (not po.get("stays")) for po in paths)
        has_fly = any(po.get("fly") and (not po.get("stays")) for po in paths)

        def add_item(lay, mark_w, text):
            lay.addWidget(mark_w, 0, QtCore.Qt.AlignVCenter)
            lb = QtWidgets.QLabel(text)
            lb.setObjectName("obsNote")
            lb.setFont(sans_font(10))
            lay.addWidget(lb, 0, QtCore.Qt.AlignVCenter)
            lay.addSpacing(5)

        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        add_item(row, _make_icon_lbl(_make_entry_badge(1, 13), 13), "入口")
        if has_ground:
            add_item(row, _LineMark(False), "地面")
        if has_fly:
            add_item(row, _LineMark(True), "飞行")
        sep = QtWidgets.QLabel("|")
        sep.setObjectName("obsDim")
        sep.setFont(sans_font(10))
        row.addWidget(sep, 0, QtCore.Qt.AlignVCenter)
        row.addSpacing(4)
        present = {sp["role"] for sp in spawns}
        for role in _ROLE_ORDER:
            if role in present:
                add_item(row, _DotMark(_role_color(role), 8), _ROLE_LABELS[role])
        if (not show_row_route) and any(sp.get("fly") for sp in spawns):
            f_m = QtWidgets.QLabel("飞")
            f_m.setObjectName("obsDim")
            f_m.setFont(sans_font(10, bold=True))
            add_item(row, f_m, "飞行")
        if any(sp.get("random") for sp in spawns):
            rd_m = QtWidgets.QLabel("随")
            rd_m.setObjectName("obsDim")
            rd_m.setFont(sans_font(10, bold=True))
            add_item(row, rd_m, "随机")
        row.addStretch(1)
        self._legend_lay.addLayout(row)

    def _apply_pinned_focus(self):
        if not self._wave:
            self._map.set_focus(None)
            return
        if self._pinned_idx is not None:
            sp = self._wave["spawns"][self._pinned_idx]
            pi = sp.get("path")
            if pi is not None:
                col = self._path_colors.get(pi) or _role_color(sp["role"], for_line=True)
                self._map.set_focus([pi], col)
                return
        if self._pinned_route is not None:
            self._map.set_focus([self._pinned_route], self._path_colors.get(self._pinned_route))
            return
        self._map.set_focus(None)

    def _on_entry_hover(self, path_indices):
        if path_indices:
            col = self._path_colors.get(path_indices[0], _ENTRY_COLOR) if len(path_indices) == 1 else None
            self._map.set_focus(path_indices, col)
        else:
            self._apply_pinned_focus()

    def _on_spawn_hover(self, spawn_idx, entered):
        if not self._wave:
            return
        if entered:
            sp = self._wave["spawns"][spawn_idx]
            pi = sp.get("path")
            if pi is not None:
                col = self._path_colors.get(pi) or _role_color(sp["role"], for_line=True)
                self._map.set_focus([pi], col)
        else:
            self._apply_pinned_focus()

    def _on_spawn_click(self, spawn_idx):
        self._pinned_idx = None if self._pinned_idx == spawn_idx else spawn_idx
        for si, w in self._spawn_rows:
            w.set_pinned(si == self._pinned_idx)
        if self._pinned_idx is not None and self._wave:
            sp = self._wave["spawns"][self._pinned_idx]
            if sp.get("path") is not None and sp["path"] in self._route_chips:
                self._pinned_route = int(sp["path"])
                self._sync_route_chips()
        self._apply_pinned_focus()

    def refresh_theme(self):
        self._map.update()
        self._ruler.update()
        if self._wave:
            self._rebuild_legend(self._wave)
        for _si, w in self._spawn_rows:
            w.refresh_theme()


class ObservatoryPanel(QtWidgets.QWidget):
    """观星内嵌面板（反推 / 预测；观星设置已并入主程序系统设置弹窗）。"""

    scan_progress = QtCore.pyqtSignal(int, int, int)   # gen, done, total
    scan_done = QtCore.pyqtSignal(int, list)           # gen, hits
    scan_failed = QtCore.pyqtSignal(int, str)          # gen, err

    def __init__(self, planner=None, embedded=True, parent=None):
        super().__init__(parent if parent is not None else planner)
        self._planner = planner
        self._embedded = bool(embedded)
        self.setObjectName("obsPanel")
        self.engine = seed_engine.SeedEngine()
        self._icons = _ObsIconBank()

        self._cancel = threading.Event()
        self._thread = None
        self._scanning = False
        self._scan_gen = 0
        self._scan_started = 0.0
        self._auto_timer = QtCore.QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.timeout.connect(self._auto_scan_fire)
        self._building = False

        self._scan_hits = []          # 上一次扫描的原始候选 [(seed, 1), ...]
        self._scan_brief_sig = None   # 上一次扫描对应的简报签名
        self._scan_done_once = False  # 当前简报是否已跑完过扫描
        self._candidates = []         # 经过已填回合 / T 观测过滤后的候选
        self._filters = {}            # {(round_no, field): value}
        self._t_obs = []              # 游戏内按 T 识别到的敌情
        self._pick_history = []       # 撤销栈：[("pick", (rnd, field), old_val)]
        self._pick_round = 1          # 反推页右侧当前填写的回合（默认从第 1 回合开始）
        self._pred_round = 1          # 预测页当前选中的回合行
        self._last_live_round = None  # 上一次从游戏内同步到的回合号（用于仅在回合推进时自动跟随）
        self._theme_dirty = False     # 窗口隐藏期间主题变化标记，showEvent 时再补刷
        self._hidden_boss = ""        # 第 15 回合已选隐藏首领 id
        self._pred_boss_name = ""     # 预测页当前首领中文名（悬停卡用）
        self._pred_boss_key = ""      # 预测页当前首领 enemy key（悬停卡用）
        self._boss_hover_card = None  # 预测页首领数值/技能悬停卡
        self._enemy_hover_card = None # 预测页普通/精英/特训/伴生敌人悬停卡
        self._map_hover_card = None   # 预测/反推页地图悬停卡
        self._hovered_table_cell = None
        self._last_hud_broadcast = None  # (seed, round_no) 避免同回合重复弹出游戏内出怪提示
        self._pred_cache = {}         # (seed, hidden_boss) -> full game dict
        self._pred_lite_cache = {}    # seed -> lite game dict (with_counts=False)
        self._obs_enabled = bool(getattr(planner, "obs_enabled", False)) if planner is not None else False
        self._obs_enabled_ui = None
        self._theme_ver = 0
        self._sig_brief_chips = None
        self._sig_rev_map = None
        self._sig_picker = None
        self._sig_predict = None
        self._sig_route = None

        st = self._load_state()
        self._st = st
        self.threads = max(1, min(32, int(st.get("threads") or min(16, os.cpu_count() or 8))))
        self.auto = bool(st.get("auto", True))

        # 兼容旧版多局存档：优先读单局 seed / brief，缺失时回退读旧版 seeds / briefs
        saved_seed = st.get("seed")
        if saved_seed is None and isinstance(st.get("seeds"), dict):
            old_g = str(st.get("game") or 1)
            saved_seed = st["seeds"].get(old_g) or st["seeds"].get("1")
        try:
            self.seed = int(saved_seed) if saved_seed is not None else None
        except Exception:
            self.seed = None

        raw_brief = st.get("brief")
        if not isinstance(raw_brief, dict) and isinstance(st.get("briefs"), dict):
            old_g = str(st.get("game") or 1)
            raw_brief = st["briefs"].get(old_g) or st["briefs"].get("1")
        if isinstance(raw_brief, dict):
            self.brief = {
                "boss": str(raw_brief.get("boss") or ""),
                "stage": _stage_short(raw_brief.get("stage") or ""),
                "types": list(raw_brief.get("types") or [])[:3],
                "sec_bans": list(raw_brief.get("sec_bans") or [])[:5],
                "core_bans": list(raw_brief.get("core_bans") or [])[:5],
            }
        else:
            self.brief = {}

        # 恢复重启前的反推候选、已点选回合上怪与按 T 观测，避免未锁种子前重启清空「可能的上怪」
        self._hidden_boss = str(st.get("hidden_boss") or "")
        try:
            self._pick_round = max(1, min(15, int(st.get("pick_round") or 1)))
        except Exception:
            self._pick_round = 1
        raw_filters = st.get("filters")
        if isinstance(raw_filters, list):
            for item in raw_filters:
                if isinstance(item, (list, tuple)) and len(item) == 3:
                    try:
                        r_i, f_s, v_s = int(item[0]), str(item[1]), item[2]
                        if 1 <= r_i <= 15 and f_s and v_s is not None and v_s != "":
                            self._filters[(r_i, f_s)] = v_s
                    except Exception:
                        pass
        raw_tobs = st.get("t_obs")
        if isinstance(raw_tobs, list):
            for ob in raw_tobs:
                if isinstance(ob, dict):
                    try:
                        r_i = int(ob.get("round") or 0)
                        nms = [str(x).strip() for x in (ob.get("names") or ()) if str(x).strip()]
                        if 1 <= r_i <= 15 and nms:
                            self._t_obs.append({"round": r_i, "names": nms, "type_id": ob.get("type_id")})
                    except Exception:
                        pass
        raw_sig = st.get("scan_brief_sig")
        raw_hits = st.get("scan_hits")
        if isinstance(raw_sig, list) and len(raw_sig) == 4 and isinstance(raw_hits, list) and raw_hits:
            try:
                restored_sig = (
                    str(raw_sig[0] or ""),
                    tuple(sorted(raw_sig[1] or ())),
                    tuple(sorted(raw_sig[2] or ())),
                    tuple(sorted(raw_sig[3] or ())),
                )
                if restored_sig == self._current_brief_sig():
                    self._scan_hits = [(int(s), 1) for s in raw_hits]
                    self._scan_brief_sig = restored_sig
                    self._scan_done_once = True
                    self._candidates = self._filtered()
            except Exception:
                self._scan_hits = []
                self._scan_brief_sig = None
                self._scan_done_once = False
                self._candidates = []

        root = QtWidgets.QVBoxLayout(self)
        if self._embedded:
            root.setContentsMargins(0, 0, 0, 0)
        else:
            root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(8)

        # 单页模式：直接展示敌情预测主界面（已移除独立的「种子反推 / 出怪表」子页签，后台仍自动识别简报与按 T 锁定种子）
        self.tab_btns = []
        self.stack = None
        self._predict_page = self._build_predict()
        root.addWidget(self._predict_page, 1)

        self.scan_progress.connect(self._on_progress)
        self.scan_done.connect(self._on_scan_done)
        self.scan_failed.connect(self._on_scan_failed)
        self.sync_enabled_state(self._obs_enabled)
        self._apply_style()
        self.refresh_all()
        # 兼容旧存档（已填满简报但升级前未存 scan_hits）：启动后自动补跑一次反推，恢复「可能的上怪」
        if self.seed is None and self.auto and self._brief_ready_full() and not self._has_fresh_scan():
            self._auto_timer.start(150)

    # ------------------------------------------------------------------ 启停同步
    def sync_enabled_state(self, on):
        on = bool(on)
        self._obs_enabled = on
        if getattr(self, "_obs_enabled_ui", None) == on:
            return
        self._obs_enabled_ui = on

    # ------------------------------------------------------------------ 窗口
    def _hide_enemy_and_boss_hovers(self):
        for attr in ("_boss_hover_card", "_enemy_hover_card"):
            card = getattr(self, attr, None)
            if card is not None:
                try:
                    card.hide()
                except Exception:
                    pass

    def _hide_all_hovers(self):
        self._hovered_table_cell = None
        for attr in ("_boss_hover_card", "_enemy_hover_card", "_map_hover_card", "_stage_popup"):
            card = getattr(self, attr, None)
            if card is not None:
                try:
                    card.hide()
                except Exception:
                    pass

    def _hide_boss_hover(self):
        self._hide_all_hovers()

    def _ensure_boss_hover(self):
        if getattr(self, "_boss_hover_card", None) is None:
            self._boss_hover_card = _BossHoverCard(self)
        return self._boss_hover_card

    def _ensure_enemy_hover(self):
        if getattr(self, "_enemy_hover_card", None) is None:
            self._enemy_hover_card = _EnemyHoverCard(self)
        return self._enemy_hover_card

    def _ensure_map_hover(self):
        if getattr(self, "_map_hover_card", None) is None:
            self._map_hover_card = _MapHoverCard(self)
        return self._map_hover_card

    def _on_pred_boss_hover(self, entered):
        if not entered or not getattr(self, "_pred_boss_name", ""):
            self._hide_all_hovers()
            return
        self._hide_all_hovers()
        self._ensure_boss_hover().show_boss(
            self._pred_boss_name,
            self._pred_boss_key,
            self._icons,
            engine=self.engine,
            anchor=self._b_boss_box,
            focus_secret=False,
        )

    def _on_pred_stage_hover(self, entered):
        if not entered or not getattr(self, "_pred_stage_id", ""):
            card = getattr(self, "_map_hover_card", None)
            if card is not None:
                card.hide()
            return
        self._hide_all_hovers()
        self._ensure_map_hover().show_map(
            self._pred_stage_id,
            self._icons,
            engine=self.engine,
            anchor=self.btn_pred_stage,
            extra_note="本局战场",
        )

    def _on_rev_map_hover(self, entered):
        if not entered or not getattr(self, "_rev_map_stage", ""):
            card = getattr(self, "_map_hover_card", None)
            if card is not None:
                card.hide()
            return
        self._hide_all_hovers()
        self._ensure_map_hover().show_map(
            self._rev_map_stage,
            self._icons,
            engine=self.engine,
            anchor=self._rev_map_box,
            extra_note="本局战场",
        )

    def _on_r15_boss_hover(self, boss_name, enemy_key, entered, anchor):
        if not entered or not boss_name:
            self._hide_enemy_and_boss_hovers()
            return
        self._hide_enemy_and_boss_hovers()
        self._ensure_boss_hover().show_boss(
            boss_name,
            enemy_key,
            self._icons,
            engine=self.engine,
            anchor=anchor,
            focus_secret=True,
        )

    def _on_table_cell_entered(self, row, col):
        self._hovered_table_cell = (int(row), int(col))
        it = self.table.item(int(row), int(col))
        if it is None:
            self._hide_enemy_and_boss_hovers()
            return
        meta = it.data(QtCore.Qt.UserRole)
        if not isinstance(meta, dict):
            self._hide_enemy_and_boss_hovers()
            return
        kind = meta.get("kind")
        if kind not in ("boss", "enemy"):
            self._hide_enemy_and_boss_hovers()
            return
        vrect = self.table.visualRect(self.table.model().index(int(row), int(col)))
        tl = self.table.viewport().mapToGlobal(vrect.topLeft())
        grect = QtCore.QRect(tl, vrect.size())
        if kind == "boss":
            if getattr(self, "_enemy_hover_card", None) is not None:
                self._enemy_hover_card.hide()
            self._ensure_boss_hover().show_boss(
                meta.get("name", ""),
                meta.get("key", ""),
                self._icons,
                engine=self.engine,
                anchor_rect=grect,
                focus_secret=bool(meta.get("focus_secret", False)),
            )
        else:
            if getattr(self, "_boss_hover_card", None) is not None:
                self._boss_hover_card.hide()
            self._ensure_enemy_hover().show_enemy(
                meta.get("name", ""),
                meta.get("key", ""),
                self._icons,
                engine=self.engine,
                role=meta.get("role", ""),
                count_txt=meta.get("count_txt", ""),
                round_no=meta.get("round"),
                type_name=meta.get("type_name", ""),
                anchor_rect=grect,
            )

    def _on_route_spawn_hover(self, _payload=None, _entered=False, _anchor=None):
        """右侧出怪路线不再弹出悬停怪物详情（避免遮挡路线图，查看详情统一在左侧出怪表悬停）。"""
        self._hide_enemy_and_boss_hovers()

    def eventFilter(self, obj, ev):    # noqa: N802
        etype = ev.type()
        if etype == QtCore.QEvent.MouseButtonPress:
            ed = getattr(self, "edit_seed", None)
            if ed is not None and ed.isVisible() and ed.hasFocus():
                try:
                    gpos = ev.globalPos()
                    rect = QtCore.QRect(ed.mapToGlobal(QtCore.QPoint(0, 0)), ed.size())
                    if not rect.contains(gpos):
                        ed.clearFocus()
                except Exception:
                    pass
        elif hasattr(self, "edit_seed") and obj is self.edit_seed:
            if etype == QtCore.QEvent.KeyPress and ev.key() == QtCore.Qt.Key_Escape:
                self.edit_seed.clearFocus()
                return True
        if hasattr(self, "table") and obj is self.table.viewport():
            if etype in (QtCore.QEvent.Leave, QtCore.QEvent.Wheel, QtCore.QEvent.Hide):
                self._hovered_table_cell = None
                self._hide_enemy_and_boss_hovers()
        return super().eventFilter(obj, ev)

    def _maybe_broadcast_round_hud(self, rnd):
        """新回合开始且已锁定种子时，在游戏上方短暂展示本回合敌人与数量（约 6 秒自动淡出）。"""
        pl = self._planner
        if pl is None or self.seed is None:
            return
        if not getattr(pl, "obs_enabled", False) or not getattr(pl, "obs_round_hud", True):
            return
        r = int(rnd or 0)
        if r < 1 or r > 15:
            return
        sig = (int(self.seed), r)
        if self._last_hud_broadcast == sig:
            return
        try:
            hb = self._hidden_boss or ""
            g = self._pred(self.seed, hidden_boss=hb)
            rows = g.get("rounds") or []
            if r > len(rows):
                return
            row = rows[r - 1]
            tname = str(row.get("type") or "")
            tot_txt = _fmt_count(row.get("total"))
            title = "第 %d 回合%s%s" % (
                r,
                (" · %s" % tname) if tname else "",
                ("（共 %s 只）" % tot_txt) if tot_txt else "",
            )
            parts = []
            items = []
            if r == 14:
                boss_id = g.get("boss")
                bn = self.engine.boss_name(boss_id)
                bkey = self.engine.boss_icon_key(boss_id)
                if bn:
                    parts.append("首领 %s ×1" % bn)
                    items.append({
                        "role": "boss", "tag": "首领", "name": bn, "count": "×1",
                        "key": bkey, "pixmap": self._icons.enemy_pixmap(bkey, size=64, radius=0),
                    })
            elif r == 15:
                b15 = self.engine._r15_by_id.get(hb) if hb else None
                if b15:
                    b15_key = str(b15.get("icon") or b15.get("enemy") or "")
                    parts.append("隐秘首领 %s ×1" % b15["name"])
                    items.append({
                        "role": "boss", "tag": "隐秘首领", "name": str(b15["name"]), "count": "×1",
                        "key": b15_key, "pixmap": self._icons.enemy_pixmap(b15_key, size=64, radius=0),
                    })
                else:
                    parts.append("隐秘首领（按 T 识别）")
                    items.append({
                        "role": "boss", "tag": "隐秘首领", "name": "按 T 识别", "count": "×1",
                        "key": "", "pixmap": None,
                    })
            active = set(row.get("active_slots") or self.engine.active_slots(r))
            counts = row.get("counts") or {}
            for field, tag in (("special", "特训"), ("elite", "精英"), ("normal", "普通")):
                nm = row.get(field) or ""
                if field in active and nm:
                    c_str = _fmt_count(counts.get(field))
                    ek = str(row.get(field + "_key") or "")
                    parts.append("%s %s%s" % (tag, nm, (" ×%s" % c_str) if c_str else ""))
                    items.append({
                        "role": field, "tag": tag, "name": nm,
                        "count": ("×%s" % c_str) if c_str else "",
                        "key": ek, "pixmap": self._icons.enemy_pixmap(ek, size=64, radius=0),
                    })
            type_pm = self._icons.type_pixmap(row.get("type_id"), size=28) if tname else None
            detail = " ｜ ".join(parts)
            self._last_hud_broadcast = sig
            if hasattr(pl, "show_round_forecast_hud"):
                pl.show_round_forecast_hud(
                    title, detail, round_label="R%d" % r, ttl=6.0,
                    items=items, type_icon=type_pm,
                )
            else:
                self.notify(title, detail, kind="forecast", ttl=6.0)
        except Exception:
            pass

    def _live_round(self):
        """读取主程序当前识别到的游戏内回合号（如 R8 -> 8；观星未开启或未在局内时返回 None）。"""
        pl = self._planner
        if pl is None or not getattr(pl, "obs_enabled", False):
            return None
        try:
            st = pl.worker.watcher.get_state_snapshot()
            return _parse_live_round((st or {}).get("round"))
        except Exception:
            return None

    def sync_live_round(self, rnd=None, force=False, refresh=False):
        """把预测页当前选中回合同步到游戏内实时回合。
        - force=True（打开观星 / 切到预测页 / 锁定种子跳预测）：直接对齐当前回合；
        - force=False（游戏内轮询推进）：仅当回合号真正变化时跟随，并按需在游戏上方短暂播报本回合敌人。
        """
        r = _parse_live_round(rnd) if rnd is not None else self._live_round()
        if r is None:
            if rnd is None and not force:
                self._last_live_round = None
            return False
        changed = (r != self._last_live_round)
        self._last_live_round = r
        if changed and not force and self.seed is not None:
            self._maybe_broadcast_round_hud(r)
        if force or changed:
            self._pred_round = r
            if refresh and self.seed is not None:
                self._update_predict_route()
            return True
        return False

    def set_tab(self, idx):
        self._hide_boss_hover()
        self.sync_live_round(force=True, refresh=False)
        self._refresh_active_page()

    def ensure_visible_fresh(self):
        """切回敌情预测页签时调用：仅同步脏数据，无变动时直接跳过。"""
        self._refresh_active_page()

    def _sync_brief_chips(self):
        return

    def _refresh_active_page(self):
        self._update_predict()
        self._sync_task()

    def showEvent(self, ev):       # noqa: N802
        super().showEvent(ev)
        if getattr(self, "_theme_dirty", False):
            self._theme_dirty = False
            self._apply_style()
        if self.isWindow():
            try:
                apply_window_chrome_theme(self)
            except Exception:
                pass

    def hideEvent(self, ev):       # noqa: N802
        self._hide_boss_hover()
        super().hideEvent(ev)

    def changeEvent(self, ev):     # noqa: N802
        if ev.type() in (QtCore.QEvent.ActivationChange, QtCore.QEvent.WindowStateChange):
            if not self.isActiveWindow() or self.isMinimized():
                self._hide_boss_hover()
        super().changeEvent(ev)

    def shutdown(self):
        """退出主程序或独立窗口时停止后台扫描、收起浮层并保存观星状态。"""
        if getattr(self, "_app_ev_filter_installed", False):
            self._app_ev_filter_installed = False
            app = QtWidgets.QApplication.instance()
            if app is not None:
                try:
                    app.removeEventFilter(self)
                except Exception:
                    pass
        self._hide_boss_hover()
        try:
            self._auto_timer.stop()
        except Exception:
            pass
        try:
            self._cancel.set()
        except Exception:
            pass
        try:
            self.save_state()
        except Exception:
            pass

    def closeEvent(self, ev):
        self.shutdown()
        super().closeEvent(ev)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if hasattr(self, "_rev_left") and hasattr(self, "_rev_body"):
            w = max(self.width(), 1)
            stack_v = w < 740
            want_dir = QtWidgets.QBoxLayout.TopToBottom if stack_v else QtWidgets.QBoxLayout.LeftToRight
            if self._rev_body.direction() != want_dir:
                self._rev_body.setDirection(want_dir)
                if stack_v:
                    self._rev_left.setMinimumWidth(0)
                    self._rev_left.setMaximumWidth(16777215)
                    self._rev_body.setStretch(0, 3)
                    self._rev_body.setStretch(1, 2)
                else:
                    self._rev_body.setStretch(0, 0)
                    self._rev_body.setStretch(1, 1)
            if not stack_v:
                want_lw = 448 if w >= 860 else max(360, int(w * 0.50))
                if self._rev_left.width() != want_lw or self._rev_left.maximumWidth() != want_lw:
                    self._rev_left.setFixedWidth(want_lw)
        # 宽度跨过 2/3 列阈值时重排右侧「可能的上怪」列数
        if hasattr(self, "_pick_lay"):
            want_cols = self._picker_cols()
            if getattr(self, "_last_pick_cols", None) != want_cols:
                self._refresh_picker()

    # ------------------------------------------------------------------ 状态
    def _load_state(self):
        try:
            with open(_state_path(), encoding="utf-8") as _f:
                raw = json.load(_f)
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def save_state(self):
        fresh = self._has_fresh_scan()
        save_hits = fresh and len(self._scan_hits or ()) <= 20000
        sig = self._scan_brief_sig if save_hits else None
        data = {
            "geometry": (self._st or {}).get("geometry") or "",
            "threads": self.threads,
            "auto": self.auto,
            "seed": self.seed,
            "brief": dict(self.brief or {}),
            "hidden_boss": str(self._hidden_boss or ""),
            "pick_round": int(self._pick_round or 1),
            "filters": [
                [int(r), str(f), v]
                for (r, f), v in sorted((self._filters or {}).items())
            ],
            "t_obs": [
                {
                    "round": int(ob.get("round") or 0),
                    "names": [str(x) for x in (ob.get("names") or ()) if str(x).strip()],
                    "type_id": ob.get("type_id"),
                }
                for ob in (self._t_obs or ())
                if isinstance(ob, dict) and int(ob.get("round") or 0) >= 1
            ],
            "scan_brief_sig": (
                [sig[0], list(sig[1]), list(sig[2]), list(sig[3])] if sig else None
            ),
            "scan_hits": (
                [int(s) for s, _g in (self._scan_hits or ())] if save_hits else []
            ),
        }
        tmp = ""
        try:
            path = _state_path()
            folder = os.path.dirname(os.path.abspath(path)) or "."
            tmp = os.path.join(folder, ".%s.%d.tmp" % (os.path.basename(path), os.getpid()))
            with open(tmp, "w", encoding="utf-8") as _f:
                json.dump(data, _f, ensure_ascii=False)
                _f.flush()
                os.fsync(_f.fileno())
            os.replace(tmp, path)
        except Exception:
            if tmp:
                try:
                    os.remove(tmp)
                except Exception:
                    pass

    def _brief(self):
        return self.brief or {}

    def _seed(self):
        return self.seed

    def _current_brief_sig(self):
        b = self._brief()
        return (
            str(b.get("boss") or ""),
            tuple(sorted(b.get("types") or ())),
            tuple(sorted(b.get("sec_bans") or ())),
            tuple(sorted(b.get("core_bans") or ())),
        )

    def _has_fresh_scan(self):
        return bool(self._scan_hits) and self._scan_brief_sig == self._current_brief_sig()

    def _brief_ready_full(self, b=None):
        b = self._brief() if b is None else b
        return (bool(b.get("boss"))
                and len(b.get("types") or ()) == 3
                and len(b.get("core_bans") or ()) == 5
                and len(b.get("sec_bans") or ()) == 5)

    def _brief_ready_manual(self, b=None):
        b = self._brief() if b is None else b
        return (bool(b.get("boss"))
                and len(b.get("types") or ()) == 3
                and len(b.get("core_bans") or ()) >= 3
                and len(b.get("sec_bans") or ()) >= 3)

    def _pred(self, seed, hidden_boss=None):
        hb = str(hidden_boss or "")
        key = (int(seed), hb)
        p = self._pred_cache.get(key)
        if p is None:
            if len(self._pred_cache) > 600:
                self._pred_cache.clear()
            p = self.engine.game(int(seed), 1, 4, hidden_boss=(hb or None), with_counts=True)
            self._pred_cache[key] = p
        return p

    def _pred_lite(self, seed):
        key = int(seed)
        p = self._pred_lite_cache.get(key)
        if p is None:
            if len(self._pred_lite_cache) > 1200:
                self._pred_lite_cache.clear()
            p = self.engine.game(key, 1, 4, with_counts=False)
            self._pred_lite_cache[key] = p
        return p

    def _drop_cache(self):
        self._pred_cache.clear()
        self._pred_lite_cache.clear()

    def _is_scanning(self):
        return bool(self._scanning)

    # ------------------------------------------------------------------ 反推页
    def _build_reverse(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        # ---- 顶部控制条：清空 / 开始反推
        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        bar.addStretch(1)
        self.btn_clear = _mini("清空简报", "清掉本局的简报与已填回合")
        self.btn_clear.clicked.connect(self.clear_brief)
        bar.addWidget(self.btn_clear)
        self.btn_reverse = QtWidgets.QPushButton("开始反推")
        self.btn_reverse.setObjectName("optBtn")
        self.btn_reverse.setFixedHeight(34)
        self.btn_reverse.setMinimumWidth(112)
        self.btn_reverse.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_reverse.clicked.connect(self._on_reverse_btn)
        bar.addWidget(self.btn_reverse)
        lay.addLayout(bar)

        body = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.LeftToRight)
        body.setSpacing(10)
        self._rev_body = body
        lay.addLayout(body, 1)

        # ---- 左：本局简报（448px 完整容纳 5/6 列盟约与计数无裁切；底部展示本局作战地图缩略图）
        left, ll, _h = _card("本局简报", "BRIEF", wm="BRIEF", align="br")
        self._rev_left = left
        left.setFixedWidth(448)
        body.addWidget(left, 0)
        lscroll = QtWidgets.QScrollArea()
        lscroll.setWidgetResizable(True)
        lscroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        lscroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        lbody = QtWidgets.QWidget()
        bl = QtWidgets.QVBoxLayout(lbody)
        bl.setContentsMargins(0, 2, 2, 2)
        bl.setSpacing(8)
        lscroll.setWidget(lbody)
        ll.addWidget(lscroll, 1)

        self._chips_core = {}
        self._chips_sec = {}
        self._chips_boss = {}
        self._chips_type = {}
        self._cnt = {}
        self._add_chip_section(bl, "被禁用的核心盟约", self.engine.core_bonds,
                               self._chips_core, 5, cols=5, core_style=False)
        self._add_chip_section(bl, "被禁用的次要盟约", self.engine.sec_bonds,
                               self._chips_sec, 5, cols=6, core_style=False)
        self._add_chip_section(bl, "首领", self.engine.bosses,
                               self._chips_boss, 1, cols=2, core_style=False)
        self._add_chip_section(bl, "特训敌人", self.engine.types,
                               self._chips_type, 3, cols=4, core_style=False)

        # ---- 作战地图展示区（锁定种子 / 候选收窄 / 简报识别自动展示本局战场）
        mhead = QtWidgets.QHBoxLayout()
        mlbl = QtWidgets.QLabel("作战地图")
        mlbl.setObjectName("groupLabel")
        mlbl.setFont(sans_font(12, bold=True))
        self._rev_map_badge = QtWidgets.QLabel("未锁定")
        self._rev_map_badge.setObjectName("obsDim")
        self._rev_map_badge.setFont(condensed_font(11))
        mhead.addWidget(mlbl)
        mhead.addStretch(1)
        mhead.addWidget(self._rev_map_badge)
        bl.addLayout(mhead)

        self._rev_map_stage = ""
        self._rev_map_box = _ClickableFrame()
        self._rev_map_box.setObjectName("obsMapBox")
        self._rev_map_box.setCursor(QtCore.Qt.PointingHandCursor)
        self._rev_map_box.hovered.connect(self._on_rev_map_hover)
        self._rev_map_box.clicked.connect(self._on_rev_map_clicked)
        mbl = QtWidgets.QHBoxLayout(self._rev_map_box)
        mbl.setContentsMargins(7, 6, 9, 6)
        mbl.setSpacing(10)
        self._rev_map_img = QtWidgets.QLabel()
        self._rev_map_img.setFixedSize(160, 90)
        self._rev_map_img.setAlignment(QtCore.Qt.AlignCenter)
        self._rev_map_img.setStyleSheet("background: transparent;")
        mbl.addWidget(self._rev_map_img, 0, QtCore.Qt.AlignVCenter)
        mv = QtWidgets.QVBoxLayout()
        mv.setContentsMargins(0, 2, 0, 2)
        mv.setSpacing(4)
        self._rev_map_title = QtWidgets.QLabel("")
        self._rev_map_title.setFont(sans_font(13, bold=True))
        self._rev_map_title.setStyleSheet("background: transparent;")
        self._rev_map_title.setWordWrap(True)
        self._rev_map_sub = QtWidgets.QLabel("")
        self._rev_map_sub.setObjectName("obsNote")
        self._rev_map_sub.setFont(sans_font(11))
        self._rev_map_sub.setWordWrap(True)
        self._rev_map_tip = QtWidgets.QLabel("悬停查看详情 · 点击跳图鉴")
        self._rev_map_tip.setObjectName("obsDim")
        self._rev_map_tip.setFont(condensed_font(10))
        mv.addWidget(self._rev_map_title)
        mv.addWidget(self._rev_map_sub)
        mv.addStretch(1)
        mv.addWidget(self._rev_map_tip)
        mbl.addLayout(mv, 1)
        self._rev_map_box.hide()
        bl.addWidget(self._rev_map_box)

        self._rev_map_empty = QtWidgets.QFrame()
        self._rev_map_empty.setObjectName("obsMapEmpty")
        mel = QtWidgets.QHBoxLayout(self._rev_map_empty)
        mel.setContentsMargins(10, 7, 10, 7)
        self._rev_map_empty_lbl = QtWidgets.QLabel("锁定种子或识别简报后，在此展示本局作战地图")
        self._rev_map_empty_lbl.setObjectName("obsDim")
        self._rev_map_empty_lbl.setFont(sans_font(11))
        self._rev_map_empty_lbl.setWordWrap(True)
        mel.addWidget(self._rev_map_empty_lbl)
        bl.addWidget(self._rev_map_empty)

        bl.addStretch(1)

        # ---- 右：可能的上怪
        self._build_picker(body)
        return page

    def _add_chip_section(self, parent_lay, title, items, store, need, cols=5, core_style=False):
        head = QtWidgets.QHBoxLayout()
        lbl = QtWidgets.QLabel(title)
        lbl.setObjectName("groupLabel")
        lbl.setFont(sans_font(12, bold=True))
        cnt = QtWidgets.QLabel("")
        cnt.setObjectName("obsDim")
        cnt.setFont(condensed_font(11))
        head.addWidget(lbl)
        head.addStretch(1)
        head.addWidget(cnt)
        parent_lay.addLayout(head)
        grid = QtWidgets.QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        for i, item in enumerate(items):
            item_id = item["id"]
            name = item.get("name") or item_id
            c = _chip(name, h=30, core=core_style, center=True)
            c.toggled.connect(
                lambda on, st=store, k=item_id, n=need, t=title: self._on_brief_chip(st, k, n, t, on))
            store[item_id] = c
            grid.addWidget(c, i // cols, i % cols)
        parent_lay.addLayout(grid)
        self._cnt[title] = (cnt, need)
        return grid

    def _build_picker(self, body_lay):
        card, cl, _h = _card("可能的上怪", "ROUND ENEMIES", wm="WAVE", align="br")
        body_lay.addWidget(card, 1)

        # 扫描进度条（仅在扫描进行中显示）
        self.bar = QtWidgets.QProgressBar()
        self.bar.setObjectName("obsBar")
        self.bar.setFixedHeight(4)
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 100)
        self.bar.hide()
        cl.addWidget(self.bar)

        # 回合导航 + 状态字 + 撤销 + 清空已填
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        self.step_pick = Stepper(1, 15, self._pick_round, "第 %d 回合", width=92)
        self.step_pick.changed.connect(self._on_pick_round_changed)
        row.addWidget(self.step_pick)
        row.addStretch(1)
        self.lbl_pick_status = QtWidgets.QLabel("")
        self.lbl_pick_status.setFont(condensed_font(11))
        self.lbl_pick_status.setObjectName("obsDim")
        row.addWidget(self.lbl_pick_status)
        row.addSpacing(4)
        self.btn_pick_undo = _mini("撤销", "撤回最近一次点选")
        self.btn_pick_undo.clicked.connect(self.undo_pick)
        row.addWidget(self.btn_pick_undo)
        self.btn_pick_reset = _mini("清空已填", "清掉所有已填回合，回到第 1 回合")
        self.btn_pick_reset.clicked.connect(self.reset_filters)
        row.addWidget(self.btn_pick_reset)
        cl.addLayout(row)

        # 已填 / 已跳过回合记录条（有内容时显示）
        self._tags_host = QtWidgets.QWidget()
        self._tags_lay = QtWidgets.QHBoxLayout(self._tags_host)
        self._tags_lay.setContentsMargins(0, 0, 0, 0)
        self._tags_lay.setSpacing(5)
        self._tags_scroll = QtWidgets.QScrollArea()
        self._tags_scroll.setWidgetResizable(True)
        self._tags_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self._tags_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self._tags_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self._tags_scroll.setFixedHeight(34)
        self._tags_scroll.setWidget(self._tags_host)
        self._tags_scroll.hide()
        cl.addWidget(self._tags_scroll)

        # 主选项滚动区
        self._pick_scroll = QtWidgets.QScrollArea()
        self._pick_scroll.setWidgetResizable(True)
        self._pick_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self._pick_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self._pick_host = QtWidgets.QWidget()
        self._pick_lay = QtWidgets.QVBoxLayout(self._pick_host)
        self._pick_lay.setContentsMargins(0, 2, 4, 4)
        self._pick_lay.setSpacing(8)
        self._pick_scroll.setWidget(self._pick_host)
        cl.addWidget(self._pick_scroll, 1)

    # ------------------------------------------------------------------ 预测页
    def _build_predict(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        # ---- 行 1：种子输入 + 复制/清除 + 自动反推状态（单页模式）
        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        lbl_s = QtWidgets.QLabel("种子")
        lbl_s.setObjectName("obsDim")
        lbl_s.setFont(condensed_font(11))
        bar.addWidget(lbl_s)
        self.edit_seed = QtWidgets.QLineEdit()
        self.edit_seed.setObjectName("obsSeedInput")
        self.edit_seed.setFont(condensed_font(13, bold=True))
        self.edit_seed.setFixedSize(168, 32)
        self.edit_seed.setPlaceholderText("自动识别或手动输入")
        self.edit_seed.returnPressed.connect(self._on_seed_return)
        self.edit_seed.editingFinished.connect(self._on_seed_input_commit)
        self.edit_seed.installEventFilter(self)
        app = QtWidgets.QApplication.instance()
        if app is not None and not getattr(self, "_app_ev_filter_installed", False):
            app.installEventFilter(self)
            self._app_ev_filter_installed = True
        bar.addWidget(self.edit_seed)
        self.btn_copy_seed = _mini("复制", "复制当前种子到剪贴板", h=28)
        self.btn_copy_seed.clicked.connect(self._copy_seed)
        bar.addWidget(self.btn_copy_seed)
        self.btn_clear_seed = _mini("清空本局", "清空当前种子、简报与反推记录", h=28)
        self.btn_clear_seed.clicked.connect(self._clear_seed)
        bar.addWidget(self.btn_clear_seed)
        self._lbl_scan_status = QtWidgets.QLabel("")
        self._lbl_scan_status.setObjectName("obsDim")
        self._lbl_scan_status.setFont(sans_font(11, bold=True))
        bar.addWidget(self._lbl_scan_status, 0, QtCore.Qt.AlignVCenter)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setObjectName("obsBar")
        self.bar.setFixedSize(120, 6)
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 100)
        self.bar.hide()
        bar.addWidget(self.bar, 0, QtCore.Qt.AlignVCenter)
        self.btn_stop_scan = _mini("停止", "停止当前种子反推扫描", h=26)
        self.btn_stop_scan.clicked.connect(self.stop_reverse)
        self.btn_stop_scan.hide()
        bar.addWidget(self.btn_stop_scan, 0, QtCore.Qt.AlignVCenter)
        bar.addStretch(1)
        lay.addLayout(bar)

        # ---- 行 2：本局简报概览卡（带战场缩略图 / 首领头像（悬停看数值与技能） / 特性图标 / 盟约图标）
        brief_card = QtWidgets.QFrame()
        brief_card.setObjectName("obsBriefCard")
        bcl = QtWidgets.QVBoxLayout(brief_card)
        bcl.setContentsMargins(10, 7, 10, 7)
        bcl.setSpacing(5)

        self._brief_empty = QtWidgets.QLabel(
            "等待开局简报：进入游戏内「1/3 确认本局信息」页将自动识别并反推种子，也可在上方直接输入种子"
        )
        self._brief_empty.setObjectName("obsNote")
        self._brief_empty.setFont(sans_font(12))
        bcl.addWidget(self._brief_empty)

        self._brief_content = QtWidgets.QWidget()
        self._brief_content.setStyleSheet("background: transparent;")
        bv = QtWidgets.QVBoxLayout(self._brief_content)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.setSpacing(5)

        btop = QtWidgets.QHBoxLayout()
        btop.setContentsMargins(0, 0, 0, 0)
        btop.setSpacing(8)

        self._pred_stage_id = ""
        self.btn_pred_stage = _HoverStageButton("战场")
        self.btn_pred_stage.setObjectName("obsStageBtn")
        self.btn_pred_stage.setFont(sans_font(11, bold=True))
        self.btn_pred_stage.setFixedHeight(32)
        self.btn_pred_stage.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_pred_stage.hovered.connect(self._on_pred_stage_hover)
        self.btn_pred_stage.clicked.connect(self._on_pred_stage_clicked)
        btop.addWidget(self.btn_pred_stage)

        self._b_boss_box = _BossHoverBox(self._brief_content)
        self._b_boss_box.hovered.connect(self._on_pred_boss_hover)
        bbl = QtWidgets.QHBoxLayout(self._b_boss_box)
        bbl.setContentsMargins(6, 2, 10, 2)
        bbl.setSpacing(7)
        self._b_boss_ico = _make_icon_lbl(None, 28)
        bbl.addWidget(self._b_boss_ico)
        self._b_boss_lbl = QtWidgets.QLabel("")
        self._b_boss_lbl.setFont(sans_font(14, bold=True))
        self._b_boss_lbl.setStyleSheet("background: transparent;")
        bbl.addWidget(self._b_boss_lbl)
        btop.addWidget(self._b_boss_box)
        btop.addStretch(1)

        self._b_types_lay = QtWidgets.QHBoxLayout()
        self._b_types_lay.setContentsMargins(0, 0, 0, 0)
        self._b_types_lay.setSpacing(6)
        btop.addLayout(self._b_types_lay)
        bv.addLayout(btop)

        bbot = QtWidgets.QHBoxLayout()
        bbot.setContentsMargins(0, 0, 0, 0)
        bbot.setSpacing(6)
        lc = QtWidgets.QLabel("核心禁用")
        lc.setObjectName("obsDim")
        lc.setFont(sans_font(11))
        bbot.addWidget(lc)
        self._b_core_lay = QtWidgets.QHBoxLayout()
        self._b_core_lay.setContentsMargins(0, 0, 0, 0)
        self._b_core_lay.setSpacing(4)
        bbot.addLayout(self._b_core_lay)
        bbot.addSpacing(10)
        ls = QtWidgets.QLabel("次要禁用")
        ls.setObjectName("obsDim")
        ls.setFont(sans_font(11))
        bbot.addWidget(ls)
        self._b_sec_lay = QtWidgets.QHBoxLayout()
        self._b_sec_lay.setContentsMargins(0, 0, 0, 0)
        self._b_sec_lay.setSpacing(4)
        bbot.addLayout(self._b_sec_lay)
        bbot.addStretch(1)
        bv.addLayout(bbot)

        self._brief_content.hide()
        bcl.addWidget(self._brief_content)
        lay.addWidget(brief_card)

        # ---- 行 3：左侧出怪表（总览 1~15 回合） + 右侧原版 3D 地图路线与时间轴
        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(10)

        tcard, tl, _h = _card("出怪表", "WAVE SCHEDULE", wm="WAVES", align="tl")
        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setObjectName("obsTable")
        self.table.setHorizontalHeaderLabels(["回合", "特性", "特训 / 首领", "精英", "普通", "总数"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setFocusPolicy(QtCore.Qt.NoFocus)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        self.table.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.table.setMouseTracking(True)
        self.table.viewport().installEventFilter(self)
        hh = self.table.horizontalHeader()
        hh.setStretchLastSection(False)
        hh.setHighlightSections(False)
        hh.setMinimumSectionSize(38)
        for col, mode in (
            (0, QtWidgets.QHeaderView.Fixed),
            (1, QtWidgets.QHeaderView.Fixed),
            (2, QtWidgets.QHeaderView.Stretch),
            (3, QtWidgets.QHeaderView.Stretch),
            (4, QtWidgets.QHeaderView.Stretch),
            (5, QtWidgets.QHeaderView.Fixed),
        ):
            hh.setSectionResizeMode(col, mode)
        self.table.setColumnWidth(0, 46)
        self.table.setColumnWidth(1, 70)
        self.table.setColumnWidth(5, 48)
        for _hc in (0, 5):
            _hi = self.table.horizontalHeaderItem(_hc)
            if _hi is not None:
                _hi.setTextAlignment(QtCore.Qt.AlignCenter)
        self.table.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.cellClicked.connect(self._on_predict_row_clicked)
        self.table.cellEntered.connect(self._on_table_cell_entered)
        tl.addWidget(self.table, 1)
        split.addWidget(tcard)

        rcard, rl, _h = _card("出怪路线", "SPAWN ROUTE", wm="ROUTE", align="br")
        self.route = RoundWavePanel(self._icons, self)
        self.route.hidden_boss_toggled.connect(self._on_r15_hidden_boss)
        rl.addWidget(self.route, 1)
        split.addWidget(rcard)
        split.setStretchFactor(0, 13)
        split.setStretchFactor(1, 7)
        split.setSizes([705, 390])
        self._pred_split = split
        lay.addWidget(split, 1)
        return page

    # ------------------------------------------------------------------ 交互：简报与设置
    def _abort_scan_state(self):
        self._auto_timer.stop()
        self._scan_gen += 1
        self._scanning = False
        self._cancel.set()
        self._scan_hits = []
        self._scan_brief_sig = None
        self._scan_done_once = False
        self._candidates = []
        if hasattr(self, "bar"):
            self.bar.hide()
        if hasattr(self, "btn_stop_scan"):
            self.btn_stop_scan.hide()
        if hasattr(self, "btn_reverse"):
            self.btn_reverse.setText("开始反推")

    def _reset_round_picks(self):
        self._filters = {}
        self._t_obs = []
        self._pick_history = []
        self._pick_round = 1

    def _on_r15_hidden_boss(self, boss_id):
        if self._hidden_boss == boss_id:
            self._hidden_boss = ""
        else:
            self._hidden_boss = str(boss_id)
        self.save_state()
        self._update_predict()

    def set_threads(self, v):
        self.threads = max(1, min(32, int(v)))
        self.save_state()

    def set_auto(self, on):
        self.auto = bool(on)
        self.save_state()

    def _on_threads(self, v):
        self.set_threads(v)

    def _on_auto_toggled(self, on):
        self.set_auto(on)

    def _on_brief_chip(self, store, item_id, need, title, on):
        if self._building:
            return
        old_types = set((self._brief() or {}).get("types") or ())
        self._building = True
        try:
            if on and need == 1:
                for k, c in store.items():
                    if k != item_id and c.isChecked():
                        c.setChecked(False)
            elif on and need > 1:
                checked = [k for k, c in store.items() if c.isChecked()]
                if len(checked) > need:
                    store[item_id].setChecked(False)
                    self._flash_pick_status("%s最多选 %d 项（先取消一项再改选）" % (title, need))
                    return
        finally:
            self._building = False

        self._store_brief_from_chips()
        new_types = set((self._brief() or {}).get("types") or ())
        self.seed = None
        self._hidden_boss = ""
        self._last_hud_broadcast = None
        self._drop_cache()
        self._abort_scan_state()
        if new_types != old_types:
            # 只有改了「特训敌人」时才清已填回合（改首领或补勾选盟约时保留用户已填的回合怪物）
            self._reset_round_picks()
        self.save_state()
        self.refresh_all()
        self._schedule_scan()

    def _store_brief_from_chips(self):
        prev_stage = str((self.brief or {}).get("stage") or "")
        self.brief = {
            "boss": self._checked_one(self._chips_boss),
            "stage": prev_stage,
            "types": self._checked_many(self._chips_type),
            "sec_bans": self._checked_many(self._chips_sec),
            "core_bans": self._checked_many(self._chips_core),
        }

    @staticmethod
    def _checked_one(store):
        for k, c in store.items():
            if c.isChecked():
                return k
        return ""

    @staticmethod
    def _checked_many(store):
        return [k for k, c in store.items() if c.isChecked()]

    def clear_brief(self):
        self._building = True
        for store in (self._chips_boss, self._chips_type, self._chips_sec, self._chips_core):
            for c in store.values():
                c.setChecked(False)
        self._building = False
        self.brief = {}
        self.seed = None
        self._hidden_boss = ""
        self._last_hud_broadcast = None
        self._drop_cache()
        self._abort_scan_state()
        self._reset_round_picks()
        self.save_state()
        self._sig_predict = None
        self.refresh_all()

    # ------------------------------------------------------------------ 预测页种子输入
    def _on_seed_return(self):
        self._on_seed_input_commit()
        if getattr(self, "edit_seed", None) is not None:
            self.edit_seed.clearFocus()

    def _on_seed_input_commit(self):
        if self._building:
            return
        raw = (self.edit_seed.text() or "").strip()
        if not raw:
            if self.seed is not None:
                self._clear_seed()
            return
        try:
            val = int(raw)
        except Exception:
            self.edit_seed.blockSignals(True)
            self.edit_seed.setText("" if self.seed is None else str(self.seed))
            self.edit_seed.blockSignals(False)
            return
        if val < -(1 << 31) or val >= (1 << 31):
            self.edit_seed.blockSignals(True)
            self.edit_seed.setText("" if self.seed is None else str(self.seed))
            self.edit_seed.blockSignals(False)
            return
        if val == self.seed:
            return
        self._abort_scan_state()
        self.seed = val
        self._hidden_boss = ""
        self._last_hud_broadcast = None
        self._drop_cache()
        self.save_state()
        self.refresh_all()

    def _copy_seed(self):
        s = self._seed()
        if s is None:
            return
        try:
            QtWidgets.QApplication.clipboard().setText(str(s))
        except Exception:
            pass
        self.notify("已复制种子 %d" % s, "", ttl=3)

    def _clear_seed(self):
        self._abort_scan_state()
        self.seed = None
        self.brief = {"boss": "", "stage": "", "types": [], "sec_bans": [], "core_bans": []}
        self._reset_round_picks()
        self._hidden_boss = ""
        self._last_hud_broadcast = None
        self._drop_cache()
        self._sig_predict = None
        self._sig_route = None
        self.save_state()
        self.refresh_all()

    def _on_predict_row_clicked(self, row, _col):
        if getattr(self, "edit_seed", None) is not None and self.edit_seed.hasFocus():
            self.edit_seed.clearFocus()
        rnd = max(1, min(15, int(row) + 1))
        if rnd == self._pred_round:
            return
        self._pred_round = rnd
        self._update_predict_route()

    # ------------------------------------------------------------------ 游戏内联动
    def feed_brief_from_ban_res(self, res):
        """把游戏内识别到的本局简报（ban_tracker 结果）转成引擎 ID（地图仅展示，不参与反推约束）。"""
        res = res or {}
        boss = ""
        bname = str(res.get("boss") or "").strip()
        for b in self.engine.bosses:
            if b["name"] == bname:
                boss = b["id"]
                break
        types = []
        for t in res.get("enemy_types") or ():
            for x in self.engine.types:
                if x["name"] == str(t) and x["id"] not in types:
                    types.append(x["id"])
                    break
        sec, core = [], []
        extra_names = res.get("banned_extra") or res.get("covenants_extra_banned") or ()
        core_names = res.get("banned_core") or res.get("covenants_core_banned") or ()
        for name in extra_names:
            for b in self.engine.sec_bonds:
                if b["name"] == str(name) and b["id"] not in sec:
                    sec.append(b["id"])
        for name in core_names:
            for b in self.engine.core_bonds:
                if b["name"] == str(name) and b["id"] not in core:
                    core.append(b["id"])
        if not (boss or types or sec or core):
            return None
        stage_short = _stage_short(res.get("map_id") or res.get("stage") or "")
        return self.feed_brief(
            boss=boss, stage=stage_short, types=types, sec_bans=sec, core_bans=core,
            source="auto",
        )

    def feed_brief(self, boss="", stage="", types=(), sec_bans=(), core_bans=(),
                   game=None, source="manual"):
        """填入识别到的本局简报（地图仅用于界面展示，不参与反推约束）。

        若识别到的简报与当前局完全一致（例如中途重启后再次点开简报页触发 ban_tracker 锁定），
        或自动识别偶发只读到当前完整简报的子集，则保留已锁种子、反推候选与「可能的上怪」已选项，
        避免把本局已有进度清空。返回 'kept' | 'updated'。
        """
        new_brief = {
            "boss": boss or "",
            "stage": _stage_short(stage),
            "types": list(types or [])[:3],
            "sec_bans": list(sec_bans or [])[:5],
            "core_bans": list(core_bans or [])[:5],
        }
        new_sig = (
            str(new_brief["boss"]),
            tuple(sorted(new_brief["types"])),
            tuple(sorted(new_brief["sec_bans"])),
            tuple(sorted(new_brief["core_bans"])),
        )
        cur_brief = self._brief()
        cur_sig = self._current_brief_sig()
        has_progress = bool(
            self.seed is not None
            or self._has_fresh_scan()
            or self._is_scanning()
            or self._filters
            or self._t_obs
        )
        same_brief = (new_sig == cur_sig)
        partial_subset = False
        if (not same_brief and source == "auto" and has_progress
                and self._brief_ready_full(cur_brief) and not self._brief_ready_full(new_brief)):
            boss_ok = (not new_brief["boss"]) or (new_brief["boss"] == cur_brief.get("boss"))
            types_ok = set(new_brief["types"]).issubset(set(cur_brief.get("types") or ()))
            sec_ok = set(new_brief["sec_bans"]).issubset(set(cur_brief.get("sec_bans") or ()))
            core_ok = set(new_brief["core_bans"]).issubset(set(cur_brief.get("core_bans") or ()))
            partial_subset = bool(boss_ok and types_ok and sec_ok and core_ok)

        if (same_brief and has_progress) or partial_subset:
            stage_changed = bool(new_brief["stage"] and new_brief["stage"] != cur_brief.get("stage"))
            if stage_changed:
                if not isinstance(self.brief, dict):
                    self.brief = dict(cur_brief)
                self.brief["stage"] = new_brief["stage"]
                self.save_state()
                self.refresh_all()
            if (self.seed is None and self.auto and self._brief_ready_full()
                    and not self._has_fresh_scan() and not self._is_scanning()):
                self._schedule_scan()
            self.notify(
                "本局简报未变化",
                "已保留当前种子与「可能的上怪」记录",
                ttl=3.0,
            )
            return "kept"

        self.brief = new_brief
        self.seed = None
        self._hidden_boss = ""
        self._last_hud_broadcast = None
        self._drop_cache()
        self._abort_scan_state()
        self._reset_round_picks()
        self.save_state()
        self._sig_predict = None
        self.refresh_all()
        if self.auto:
            self._schedule_scan()
        top_parts = []
        bn = self.engine.boss_name(boss)
        if bn:
            top_parts.append("首领 %s" % bn)
        tnames = [self.engine.type_name(x) for x in (types or ())]
        if tnames:
            top_parts.append("特训 %s" % " / ".join(tnames))
        cnames = [self.engine.bond_name(x) for x in (core_bans or ())]
        snames = [self.engine.bond_name(x) for x in (sec_bans or ())]
        lines = []
        if top_parts:
            lines.append(" ｜ ".join(top_parts))
        if cnames:
            lines.append("核心禁：%s" % "、".join(cnames))
        if snames:
            lines.append("次要禁：%s" % "、".join(snames))
        self.notify(
            "本局简报已填入",
            "\n".join(lines),
            ttl=6.0,
        )
        return "updated"

    def _match_r15_hidden_boss(self, names, is_r15=False):
        """从按 W+T 识别到的敌情名单中匹配第 15 回合隐秘首领（支持冒号/标点容错、OCR形近字与专属伴生兜底）。"""
        r15_list = list(getattr(self.engine, "r15_bosses", None) or ())
        if not r15_list or not names:
            return None

        def _norm(s):
            s = str(s or "").strip().replace(":", "：").replace(" ", "")
            return s.strip("“”\"'·[]【】")

        by_id = {b["id"]: b for b in r15_list}
        norm_names = [_norm(x) for x in names if _norm(x)]
        if not norm_names:
            return None

        # 1) 专属 R15 伴生单位（即便回合胶囊 OCR 漏读 "??"，见到这些单位也 100% 确定是 R15 对应隐秘首领）
        r15_exclusive_summons = (
            (("斩胄之剑", "破胄之锤", "帝国的甲胄"), "boss_8"),
            (("碎铳之簧",), "boss_9"),
            (("假想敌：弦",), "boss_10"),
        )
        for nm in norm_names:
            for kws, bid in r15_exclusive_summons:
                if any(kw in nm for kw in kws) and bid in by_id:
                    return by_id[bid]

        if not is_r15:
            return None

        # 2) R15 回合内：精确匹配 6 位隐秘首领名称
        by_norm_name = {_norm(b["name"]): b for b in r15_list}
        for nm in norm_names:
            if nm in by_norm_name:
                return by_norm_name[nm]

        # 3) R15 回合内：常见 OCR 形近字容错（假想敌：X 的末字）
        r15_char_hints = (
            (("胄", "冑", "胃", "宙"), "boss_8"),
            (("铳", "统", "充"), "boss_9"),
            (("管", "官", "营"), "boss_10"),
            (("械", "戒"), "boss_14"),
            (("茧", "简"), "boss_15"),
            (("鳍", "鲭"), "boss_16"),
        )
        for nm in norm_names:
            if "假想敌" in nm:
                tail = nm.split("：")[-1] if "：" in nm else nm.replace("假想敌", "")
                for chars, bid in r15_char_hints:
                    if any(ch in tail for ch in chars) and bid in by_id:
                        return by_id[bid]

        # 4) R15 回合内：通用召唤物/伴生兜底
        r15_round_summons = (
            (("刺胄之弹",), "boss_8"),
            (("余音",), "boss_10"),
            (("量变之械", "冲击之械"), "boss_14"),
            (("淤困之茧",), "boss_15"),
        )
        for nm in norm_names:
            for kws, bid in r15_round_summons:
                if any(kw in nm for kw in kws) and bid in by_id:
                    return by_id[bid]
        return None

    def feed_round(self, round_no, names, type_id=None):
        """游戏内按 T 识别到的回合敌情：用于多候选种子过滤收敛（第 15 回合隐秘首领不再按 T 识别）。"""
        try:
            rnd = int(round_no)
        except Exception:
            rnd = 0
        raw_names = [str(x).strip() for x in (names or ()) if str(x).strip()]

        if rnd == 15:
            if self._seed() is not None:
                self.notify("当前种子已锁定", "第 15 回合隐秘首领无需按 T 识别", ttl=3)
            return

        if self._seed() is not None:
            if rnd == 14 and raw_names:
                self.notify("第 14 回合 · 识别到：%s" % (" / ".join(raw_names)[:36]),
                            "种子已锁定，可直接查看「出怪表」", ttl=4)
            else:
                self.notify("第 %s 回合 · 识别到 %d 种敌人" % (round_no or "?", len(names or ())),
                            "种子已锁定，可直接查看「出怪表」", ttl=4)
            return
        if rnd < 1 or rnd > 15:
            self.notify("回合号没认出来", "请确保顶部回合数没有被遮挡后再按 T", kind="warn", ttl=4)
            return
        names_clean = [
            x for x in raw_names
            if x not in seed_engine._FIXED_IGNORE
        ]
        if not names_clean:
            self.notify("第 %d 回合仅识别到固定敌人" % rnd, "未发现可用于反推的波次怪物，请重试按 T", kind="warn", ttl=4)
            return

        # 1) 自动把识别到的怪名匹配到该回合活跃槽位（normal / elite / special），直接填入右侧「可能的上怪」
        b = self._brief()
        brief_types = list(b.get("types") or ())
        matched_slots, _unmatched = self.engine.match_round_enemies(rnd, brief_types, names_clean)

        old_filters = dict(self._filters)
        old_tobs = list(self._t_obs)
        old_round = self._pick_round

        # 同回合重按 T 覆盖旧记录（清掉该回合旧槽位与旧 _t_obs），不堆积冲突
        self._t_obs = [ob for ob in self._t_obs if int(ob.get("round") or 0) != rnd]
        for k in [k for k in self._filters if k[0] == rnd]:
            self._filters.pop(k, None)
        self._pick_round = rnd

        if matched_slots:
            for field, canon_name in matched_slots.items():
                self._filters[(rnd, field)] = canon_name
        else:
            # 简报还没填或暂未对上槽位时，记进 _t_obs 兜底，反推完成后仍能参与过滤
            self._t_obs.append({"round": rnd, "names": names_clean, "type_id": type_id})

        disp_names = list(matched_slots.values()) if matched_slots else names_clean
        disp_str = " / ".join(disp_names)[:32] or "—"

        if not self._has_fresh_scan():
            if matched_slots and self._round_slots_complete(rnd) and rnd < 15:
                self._pick_round = self._next_unfilled_round(rnd + 1)
            self.save_state()
            self.refresh_all()
            self.notify("第 %d 回合已自动填入" % rnd,
                        "%s（反推完成后将自动过滤）" % disp_str, ttl=5)
            if self.auto and self._brief_ready_full() and not self._is_scanning() and not self._scan_done_once:
                self.start_reverse(manual=False)
            return

        keep = self._filtered()
        if not keep:
            self._filters = old_filters
            self._t_obs = old_tobs
            self._pick_round = old_round
            self.refresh_all()
            self.notify("第 %d 回合：敌情与现有候选冲突" % rnd,
                        "认到的「%s」对不上（识别错或简报有误），未覆盖已填项" % disp_str,
                        kind="warn", ttl=7)
            return

        if len(keep) > 1 and matched_slots and not self._round_can_split(rnd, keep) and rnd < 15:
            self._pick_round = self._next_splittable_round(rnd + 1, keep)
        self._apply_filters(t_round=rnd, t_names=disp_names)

    # ------------------------------------------------------------------ 候选过滤 & 自动跳预测
    def _filtered(self, exclude_key=None):
        """返回通过所有已填回合 / 按 T 敌情的候选列表；exclude_key 可跳过单个 (rnd, field)。"""
        hits = list(self._scan_hits or []) if self._has_fresh_scan() else []
        if not hits:
            return []
        out = []
        for seed, g in hits:
            pred = self._pred_lite(seed)
            ok = True
            for ob in self._t_obs:
                if not seed_engine.round_matches(pred, {
                        "round": ob.get("round"), "names": ob.get("names") or (),
                        "type_id": ob.get("type_id")}):
                    ok = False
                    break
            if ok:
                rows = pred.get("rounds") or []
                for (rnd, field), val in (self._filters or {}).items():
                    if exclude_key is not None and (rnd, field) == exclude_key:
                        continue
                    if int(rnd) > len(rows):
                        ok = False
                        break
                    if rows[int(rnd) - 1].get(field) != val:
                        ok = False
                        break
            if ok:
                out.append((int(seed), int(g)))
        return out

    def _lock_seed_and_jump(self, seed, game=None, notify_title="", notify_detail=""):
        """唯一种子锁定：填进种子并自动切换到「预测」页。"""
        self.seed = int(seed)
        self._hidden_boss = ""
        self._last_hud_broadcast = (self.seed, self._last_live_round) if self._last_live_round else None
        self._candidates = [(self.seed, 1)]
        self._drop_cache()
        self.save_state()
        self.set_tab(1)
        if notify_title:
            self.notify(notify_title, notify_detail)

    def _apply_filters(self, quiet=False, t_round=None, t_names=None, pick=None):
        keep = self._filtered()
        self._candidates = keep
        if len(keep) == 1:
            s_val, _g_val = keep[0]
            if t_round is not None:
                what = "第 %d 回合 · 认出「%s」" % (int(t_round), " / ".join(t_names or ())[:28] or "—")
            elif pick:
                what = "第 %d 回合 · %s「%s」" % (int(pick[0]), pick[1], pick[2])
            else:
                what = "已唯一锁定"
            self._lock_seed_and_jump(
                s_val,
                notify_title=("" if quiet else ("已锁定种子 %d" % s_val)),
                notify_detail="%s，已自动切到「出怪表」" % what,
            )
            return keep
        self.save_state()
        self.refresh_all()
        if quiet:
            return keep
        n = len(keep)
        if t_round is not None:
            what = "第 %d 回合 · 认出「%s」" % (int(t_round), " / ".join(t_names or ())[:28] or "—")
        elif pick:
            what = "第 %d 回合 · %s「%s」" % (int(pick[0]), pick[1], pick[2])
        else:
            what = "本轮筛选"
        if not n:
            self.notify("没有匹配的种子", "%s 与所有候选冲突，请检查简报或已填回合" % what,
                        kind="warn", ttl=7)
        else:
            self.notify("%s：还剩 %d 个可能种子" % (what, n),
                        "继续在右侧填下一回合的怪或按 T 排除")
        return keep

    # ------------------------------------------------------------------ 可能的上怪：交互与渲染
    def _picker_cols(self):
        try:
            w = self._pick_scroll.viewport().width()
        except Exception:
            w = 0
        if w <= 0:
            w = max(460, self.width() - 490)
        return 3 if w >= 560 else 2

    def _round_slots_complete(self, rnd):
        active = self.engine.active_slots(rnd)
        return all((int(rnd), f) in self._filters for f in active)

    def _round_can_split(self, rnd, candidates=None):
        """第 rnd 回合在当前剩余候选中是否还有任意字段存在 ≥2 种不同取值（还能继续收窄）。"""
        pool = list(self._candidates if candidates is None else candidates)[:_PICK_CAP]
        if len(pool) <= 1:
            return False
        fields = ("type",) + tuple(self.engine.active_slots(rnd))
        for field in fields:
            seen = set()
            for seed, _g in pool:
                try:
                    v = self._pred_lite(seed)["rounds"][int(rnd) - 1].get(field) or ""
                except Exception:
                    continue
                if v:
                    seen.add(v)
                    if len(seen) >= 2:
                        return True
        return False

    def _next_splittable_round(self, start_rnd, candidates=None):
        """找下一个还能区分候选种子的回合（先往后找 start_rnd..15，再绕回 1..start_rnd-1）。"""
        s = max(1, min(15, int(start_rnd)))
        for r in range(s, 16):
            if self._round_can_split(r, candidates):
                return r
        for r in range(1, s):
            if self._round_can_split(r, candidates):
                return r
        return s

    def _next_unfilled_round(self, start_rnd):
        for r in range(max(1, int(start_rnd)), 16):
            if not self._round_slots_complete(r):
                return r
        return min(15, max(1, int(start_rnd)))

    def _on_pick_round_changed(self, v):
        self._pick_round = max(1, min(15, int(v)))
        self.save_state()
        self._refresh_picker()

    def undo_pick(self):
        if not self._pick_history:
            return
        act = self._pick_history.pop()
        if act[0] == "pick":
            key, old_val = act[1], act[2]
            if old_val is None:
                self._filters.pop(key, None)
            else:
                self._filters[key] = old_val
            self._pick_round = key[0]
        self.seed = None
        if self._has_fresh_scan():
            self._candidates = self._filtered()
        self.save_state()
        self.refresh_all()

    def reset_filters(self):
        if not self._filters and not self._t_obs and self._pick_round == 1:
            return
        self._reset_round_picks()
        self.seed = None
        if self._has_fresh_scan():
            self._candidates = self._filtered()
        self.save_state()
        self.refresh_all()

    def _remove_filter_entry(self, kind, payload):
        if kind == "filter":
            rnd, field = payload
            self._filters.pop((int(rnd), field), None)
            self._pick_round = int(rnd)
        elif kind == "tobs":
            idx = int(payload)
            if 0 <= idx < len(self._t_obs):
                rnd = int(self._t_obs[idx].get("round") or 1)
                self._t_obs.pop(idx)
                self._pick_round = rnd
        self.seed = None
        if self._has_fresh_scan():
            self._candidates = self._filtered()
        self.save_state()
        self.refresh_all()

    def _on_pick(self, field, value, on):
        if self._building:
            return
        if not self._has_fresh_scan() or self._is_scanning():
            return
        rnd = int(self._pick_round)
        key = (rnd, field)
        old = self._filters.get(key)
        if on:
            self._filters[key] = value
        else:
            if old == value:
                self._filters.pop(key, None)

        keep = self._filtered()
        if on and not keep:
            # 防止点一下把候选清零卡死
            if old is None:
                self._filters.pop(key, None)
            else:
                self._filters[key] = old
            self.notify("这个选项对不上", "选它会与已有条件冲突，已撤回", kind="warn", ttl=4)
            self._refresh_picker()
            return
        self._pick_history.append(("pick", key, old))
        label = _FIELD_SHORT.get(field, field)
        if len(keep) == 1:
            self._apply_filters(pick=(rnd, label, value))
            return
        # 选完任一选项后，若当前回合在剩余候选中已完全确定（无法继续区分），无需再选其余槽位，自动跳到下一可区分回合
        if on and len(keep) > 1 and not self._round_can_split(rnd, keep):
            self._pick_round = self._next_splittable_round(min(15, rnd + 1), keep)
        self._apply_filters(pick=(rnd, label, value))

    def _flash_pick_status(self, text):
        if hasattr(self, "lbl_pick_status"):
            self.lbl_pick_status.setText(text)
        if hasattr(self, "_lbl_scan_status"):
            self._lbl_scan_status.setText(text)

    def _refresh_tags_bar(self):
        _clear_layout(self._tags_lay)
        tags = []
        for (rnd, field), val in sorted(self._filters.items(), key=lambda kv: (kv[0][0], kv[0][1])):
            tags.append(("filter", (rnd, field),
                         "R%d %s·%s ×" % (rnd, _FIELD_SHORT.get(field, field), val)))
        for i, ob in enumerate(self._t_obs):
            rnd = int(ob.get("round") or 0)
            nms = " / ".join(ob.get("names") or ())[:16]
            tags.append(("tobs", i, "R%d [T]%s ×" % (rnd, nms)))

        if not tags:
            self._tags_scroll.hide()
            return
        for kind, payload, text in tags:
            b = QtWidgets.QPushButton(text)
            b.setObjectName("obsTag")
            b.setFixedHeight(26)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setToolTip("点击移除这条记录并回到该回合")
            b.clicked.connect(lambda _=False, k=kind, p=payload: self._remove_filter_entry(k, p))
            self._tags_lay.addWidget(b)
        self._tags_lay.addStretch(1)
        self._tags_scroll.show()

    def _candidate_options_for_round(self, rnd):
        """已扫描出候选时：仅返回选完必有剩余种子的选项；已被唯一确定的未选槽位归入 determined。"""
        active = self.engine.active_slots(rnd)
        determined = []

        def _count_field(field):
            picked = (rnd, field) in self._filters
            pool = (self._filtered(exclude_key=(rnd, field)) if picked else list(self._candidates))[:_PICK_CAP]
            counts = {}
            for seed, _g in pool:
                try:
                    row = self._pred_lite(seed)["rounds"][rnd - 1]
                except Exception:
                    continue
                v = row.get(field) or ""
                if not v:
                    continue
                counts[v] = counts.get(v, 0) + 1
            opts = sorted(((k, c) for k, c in counts.items() if c > 0), key=lambda kv: (-kv[1], kv[0]))
            # 未手动点选且所有剩余候选取值完全一致时，无需再点选，归入只读已确定提示
            if not picked and len(opts) == 1 and opts[0][1] == len(pool):
                determined.append((field, opts[0][0]))
                return []
            return opts

        types_opts = _count_field("type")
        slot_opts = [(f, _count_field(f)) for f in active]
        return types_opts, slot_opts, determined

    def _refresh_picker(self):
        if not hasattr(self, "_pick_lay"):
            return
        cols = self._picker_cols()
        self._last_pick_cols = cols
        rnd = max(1, min(15, int(self._pick_round)))
        self._pick_round = rnd

        b = self._brief()
        scanning = self._is_scanning()
        fresh = self._has_fresh_scan()
        cands = self._candidates or ()
        pick_sig = (
            self._seed(),
            scanning,
            fresh,
            bool(self._scan_done_once),
            bool(self._scan_hits),
            len(cands),
            tuple(cands[:8]),
            tuple(sorted((self._filters or {}).items())),
            tuple((int(ob.get("round") or 0), tuple(ob.get("names") or ()), ob.get("type_id")) for ob in (self._t_obs or ())),
            rnd,
            len(self._pick_history or ()),
            cols,
            self._brief_ready_manual(b),
            self._theme_ver,
        )
        if self._sig_picker == pick_sig:
            return
        self._sig_picker = pick_sig

        self._pick_host.setUpdatesEnabled(False)
        self._building = True
        try:
            self.step_pick.set_value(rnd)
            self.btn_pick_undo.setEnabled(bool(self._pick_history))
            self.btn_pick_reset.setEnabled(bool(self._filters or self._t_obs))
            self._refresh_tags_bar()
            _clear_layout(self._pick_lay)

            can_pick = bool(fresh and not scanning and self._candidates and self.seed is None)
            self.step_pick.setEnabled(can_pick)

            # 顶部状态字
            if scanning:
                self.lbl_pick_status.setText("反推计算中…")
            elif self.seed is not None:
                self.lbl_pick_status.setText("已锁定种子 %d" % self.seed)
            elif fresh and self._candidates:
                self.lbl_pick_status.setText("剩余 %d 个可能种子" % len(self._candidates))
            elif self._scan_done_once and not self._candidates:
                self.lbl_pick_status.setText("未匹配到种子")
            elif self._brief_ready_manual(b):
                self.lbl_pick_status.setText("等待反推完成")
            else:
                self.lbl_pick_status.setText("等待填写简报")

            # 若已锁定唯一种子但用户主动切回反推页：只展示锁定提示条，不再出现可点选怪表
            if self.seed is not None:
                banner = QtWidgets.QFrame()
                banner.setObjectName("obsBanner")
                bh = QtWidgets.QHBoxLayout(banner)
                bh.setContentsMargins(10, 7, 10, 7)
                bh.setSpacing(8)
                st_tail = ""
                try:
                    gb = self.engine.brief(self.seed, 1, 4)
                    st_lbl = _stage_label(gb.get("stage"))
                    if st_lbl:
                        st_tail = " · 战场 " + st_lbl
                except Exception:
                    pass
                lb = QtWidgets.QLabel("已锁定种子 %d%s" % (self.seed, st_tail))
                lb.setObjectName("obsSeedBanner")
                lb.setFont(sans_font(12, bold=True))
                bh.addWidget(lb)
                bh.addStretch(1)
                btn_go = _mini("查看出怪表 ›", "跳回出怪表查看本局 15 回合与出怪路线")
                btn_go.clicked.connect(lambda: self.set_tab(1))
                bh.addWidget(btn_go)
                self._pick_lay.addWidget(banner)
                self._pick_lay.addStretch(1)
                return

            # 反推完成之前（正在扫描 / 简报未填完 / 尚未开始反推）：绝不展示可选上怪选项
            if scanning:
                self._add_pick_note(
                    "正在反推本局候选种子…\n反推完成后，这里将仅列出剩余候选中实际可能出现的上怪选项。"
                )
                self._pick_lay.addStretch(1)
                return

            if not fresh:
                if self._scan_done_once and not self._scan_hits:
                    warn = QtWidgets.QFrame()
                    warn.setObjectName("obsWarnBox")
                    wv = QtWidgets.QVBoxLayout(warn)
                    wv.setContentsMargins(10, 8, 10, 8)
                    wl = QtWidgets.QLabel("当前简报在种子空间中没有匹配结果：请检查左侧首领 / 特训 / 禁用盟约是否有误。")
                    wl.setObjectName("obsWarnText")
                    wl.setFont(sans_font(11))
                    wl.setWordWrap(True)
                    wv.addWidget(wl)
                    self._pick_lay.addWidget(warn)
                elif self._brief_ready_manual(b):
                    self._add_pick_note(
                        "本局简报已就绪，请点击上方「开始反推」。\n"
                        "反推完成前不会显示上怪选项；完成后将仅列出选完仍有剩余种子的有效选项。"
                    )
                else:
                    self._add_pick_note(
                        "请先在左侧填完「本局简报」并完成反推。\n"
                        "反推完成后，这里会自动列出当前候选下实际能选的上怪选项；"
                        "同一波次多个怪对应同一结果时任选其一即可，无需全选。"
                    )
                self._pick_lay.addStretch(1)
                return

            # 反推已完成但 0 匹配（通常是已填回合冲突）
            if not self._candidates:
                warn = QtWidgets.QFrame()
                warn.setObjectName("obsWarnBox")
                wv = QtWidgets.QVBoxLayout(warn)
                wv.setContentsMargins(10, 8, 10, 8)
                wl = QtWidgets.QLabel("已填回合的怪物与当前简报的候选全部冲突：请点上方记录标签移除误选，或点「清空已填」重试。")
                wl.setObjectName("obsWarnText")
                wl.setFont(sans_font(11))
                wl.setWordWrap(True)
                wv.addWidget(wl)
                self._pick_lay.addWidget(warn)
                self._pick_lay.addStretch(1)
                return

            # 反推已完成且存在候选：仅渲染选完仍有种子剩余的有效选项
            types_opts, slot_opts, determined = self._candidate_options_for_round(rnd)
            has_any_choice = bool(types_opts) or any(bool(opts) for _f, opts in slot_opts)

            sub = (
                "仅列出选完仍有剩余种子的选项；同一波次多个怪对应同一结果时任选其一即可，无需全选。"
                if has_any_choice else
                "当前剩余 %d 个候选在第 %d 回合的出怪完全一致，请点上方「›」查看下一回合。"
                % (len(self._candidates), rnd)
            )
            sub_lbl = QtWidgets.QLabel(sub)
            sub_lbl.setObjectName("obsDim")
            sub_lbl.setFont(sans_font(11))
            sub_lbl.setWordWrap(True)
            self._pick_lay.addWidget(sub_lbl)

            if determined:
                det_box = QtWidgets.QFrame()
                det_box.setObjectName("obsDetBox")
                dl = QtWidgets.QHBoxLayout(det_box)
                dl.setContentsMargins(9, 5, 9, 5)
                det_txt = "本回合已确定：" + " · ".join(
                    "%s %s" % (_FIELD_SHORT.get(f, f), v) for f, v in determined
                )
                det_lbl = QtWidgets.QLabel(det_txt)
                det_lbl.setObjectName("obsNote")
                det_lbl.setFont(sans_font(11))
                det_lbl.setWordWrap(True)
                dl.addWidget(det_lbl)
                self._pick_lay.addWidget(det_box)

            # ---- 行 0：本回合特性（仅显示有剩余种子的有效项）
            if types_opts:
                th = QtWidgets.QHBoxLayout()
                tl = QtWidgets.QLabel("本回合特性（任选一项即可）")
                tl.setObjectName("groupLabel")
                tl.setFont(sans_font(11, bold=True))
                th.addWidget(tl)
                th.addStretch(1)
                self._pick_lay.addLayout(th)
                tgrid = QtWidgets.QGridLayout()
                tgrid.setContentsMargins(0, 0, 0, 0)
                tgrid.setSpacing(5)
                cur_t = self._filters.get((rnd, "type"))
                for i, (tn, cnt) in enumerate(types_opts):
                    txt = "%s  %d" % (tn, cnt)
                    one_lock = bool(cnt == 1 and tn != cur_t)
                    cb = _chip(txt, h=30, core=one_lock, center=True,
                               tip=("第 %d 回合特性：%s\n%s" % (
                                   rnd, tn,
                                   "点选后立即锁定唯一种子" if cnt == 1 else "选完剩 %d 个候选种子" % cnt)))
                    if tn == cur_t:
                        cb.setChecked(True)
                    cb.toggled.connect(lambda on, v=tn: self._on_pick("type", v, on))
                    tgrid.addWidget(cb, i // 4, i % 4)
                self._pick_lay.addLayout(tgrid)

            # ---- 各活跃槽位的有效怪物（每项均保证选完剩 ≥1 颗种子）
            for field, opts in slot_opts:
                if not opts:
                    continue
                slot_title, dot_tok = _SLOT_META.get(field, (field, "text_secondary"))
                sh = QtWidgets.QHBoxLayout()
                sl = QtWidgets.QLabel(slot_title)
                sl.setObjectName("groupLabel")
                sl.setFont(sans_font(12, bold=True))
                sh.addWidget(sl)
                sc = QtWidgets.QLabel("%d 种可选" % len(opts))
                sc.setObjectName("obsDim")
                sc.setFont(condensed_font(10))
                sh.addStretch(1)
                sh.addWidget(sc)
                self._pick_lay.addLayout(sh)

                grid = QtWidgets.QGridLayout()
                grid.setContentsMargins(0, 0, 0, 0)
                grid.setSpacing(5)
                cur_val = self._filters.get((rnd, field))
                dot_c = _C.get(dot_tok)
                for i, (name, cnt) in enumerate(opts):
                    txt = "%s  %d" % (name, cnt)
                    one_lock = bool(cnt == 1 and name != cur_val)
                    tip = "第 %d 回合 · %s：%s\n%s" % (
                        rnd, slot_title, name,
                        "点选后立即锁定唯一种子" if cnt == 1 else "选完剩 %d 个候选种子（无需同时勾选同波次其它怪）" % cnt,
                    )
                    b = _chip(txt, h=32, dot=dot_c, core=one_lock, center=False, tip=tip)
                    if name == cur_val:
                        b.setChecked(True)
                    b.toggled.connect(lambda on, f=field, v=name: self._on_pick(f, v, on))
                    grid.addWidget(b, i // cols, i % cols)
                self._pick_lay.addLayout(grid)

            self._pick_lay.addStretch(1)
        finally:
            self._building = False
            self._pick_host.setUpdatesEnabled(True)

    def _add_pick_note(self, text):
        lbl = QtWidgets.QLabel(text)
        lbl.setObjectName("obsNote")
        lbl.setFont(sans_font(12))
        lbl.setWordWrap(True)
        self._pick_lay.addWidget(lbl)

    # ------------------------------------------------------------------ 反推扫描线程
    def _schedule_scan(self):
        self._auto_timer.stop()
        if not self.auto:
            return
        if not self._brief_ready_full():
            return
        self._auto_timer.start(350)

    def _auto_scan_fire(self):
        if self.auto and self._brief_ready_full() and not self._is_scanning():
            self.start_reverse(manual=False)

    def _on_reverse_btn(self):
        if self._is_scanning():
            self.stop_reverse()
        else:
            self.start_reverse(manual=True)

    def start_reverse(self, manual=True):
        if self._is_scanning():
            return
        b = self._brief()
        if not self._brief_ready_manual(b):
            if manual:
                self._flash_pick_status("请先填全首领 / 3 个特训 / 禁用盟约")
                self.notify("简报还不完整", "请先选好首领、3 个特训敌人与禁用盟约后再反推",
                            kind="warn", ttl=5)
            return

        # 每次扫描分配独立 cancel Event，旧线程自行退出且不会与新扫描互串信号
        self._cancel.set()
        cancel = threading.Event()
        self._cancel = cancel
        self._scan_gen += 1
        gen = self._scan_gen
        self._scanning = True
        self._scan_brief_sig = self._current_brief_sig()
        self._scan_done_once = False
        self._scan_started = time.time()
        if hasattr(self, "bar"):
            self.bar.setRange(0, 100)
            self.bar.setValue(0)
            self.bar.show()
        if hasattr(self, "btn_stop_scan"):
            self.btn_stop_scan.show()
        if hasattr(self, "btn_reverse"):
            self.btn_reverse.setText("停止")
        self._flash_pick_status("正在反推种子 0%…")

        b_snap = dict(b)
        eng = self.engine
        threads = self.threads
        sig_p = self.scan_progress
        sig_d = self.scan_done
        sig_f = self.scan_failed

        def work():
            try:
                def cb(done, total):
                    if total and not cancel.is_set():
                        sig_p.emit(gen, int(done * 100 / total), 100)
                hits = eng.scan(
                    boss=b_snap.get("boss"),
                    stage=None,      # 算法反推不需要地图信息
                    types=b_snap.get("types"),
                    sec_bans=b_snap.get("sec_bans"),
                    core_bans=b_snap.get("core_bans"),
                    games=(1,),
                    players=4,
                    threads=threads,
                    progress=cb,
                    cancel=cancel,
                )
                if not cancel.is_set():
                    sig_d.emit(gen, hits)
            except Exception as e:      # pragma: no cover
                if not cancel.is_set():
                    sig_f.emit(gen, str(e))

        self._thread = threading.Thread(target=work, name="obs-scan", daemon=True)
        self._thread.start()

    def stop_reverse(self):
        self._scan_gen += 1
        self._scanning = False
        self._cancel.set()
        if hasattr(self, "btn_reverse"):
            self.btn_reverse.setText("开始反推")
        if hasattr(self, "bar"):
            self.bar.hide()
        if hasattr(self, "btn_stop_scan"):
            self.btn_stop_scan.hide()
        self._sig_predict = None
        self.refresh_all()
        self._flash_pick_status("已停止反推")

    def _on_progress(self, gen, done, total):
        if gen != self._scan_gen or not self._scanning:
            return
        if hasattr(self, "bar"):
            self.bar.setValue(int(done))
        pct = done if total else 0
        self._flash_pick_status("正在反推种子 %d%% · %.1fs" % (pct, time.time() - self._scan_started))

    def _on_scan_done(self, gen, hits):
        if gen != self._scan_gen:
            return
        self._scanning = False
        if hasattr(self, "btn_reverse"):
            self.btn_reverse.setText("开始反推")
        if hasattr(self, "bar"):
            self.bar.hide()
        if hasattr(self, "btn_stop_scan"):
            self.btn_stop_scan.hide()
        self._drop_cache()
        self._scan_hits = [(int(s), int(g)) for s, g in (hits or [])]
        self._scan_done_once = True
        dt = time.time() - self._scan_started
        self._candidates = self._filtered()
        if len(self._candidates) == 1:
            s_val, _g_val = self._candidates[0]
            self._lock_seed_and_jump(
                s_val,
                notify_title="已锁定种子 %d" % s_val,
                notify_detail="用时 %.1fs，已更新出怪表与路线" % dt,
            )
            return
        if self._candidates and not self._round_can_split(self._pick_round, self._candidates):
            self._pick_round = self._next_splittable_round(1, self._candidates)
        self._sig_predict = None
        self.save_state()
        self.refresh_all()
        if not self._candidates:
            self.notify("反推没有匹配种子",
                        "请重新截取开局 1/3 本局简报页或检查手动输入",
                        kind="warn", ttl=7)
        else:
            self.notify("反推完成（%.1fs）：剩 %d 个可能种子" % (dt, len(self._candidates)),
                        "进入准备期按 W 打开敌情后按 T，即可自动锁定唯一种子")

    def _on_scan_failed(self, gen, msg):
        if gen != self._scan_gen:
            return
        self._scanning = False
        if hasattr(self, "btn_reverse"):
            self.btn_reverse.setText("开始反推")
        if hasattr(self, "bar"):
            self.bar.hide()
        if hasattr(self, "btn_stop_scan"):
            self.btn_stop_scan.hide()
        self._flash_pick_status("反推失败：%s" % msg)
        self.notify("反推失败", str(msg), kind="warn", ttl=7)

    # ------------------------------------------------------------------ 提示与全局刷新
    def _ensure_stage_popup(self):
        if getattr(self, "_stage_popup", None) is None:
            self._stage_popup = _StagePreviewPopup(self)
        return self._stage_popup

    def _on_rev_map_clicked(self):
        if not getattr(self, "_rev_map_stage", ""):
            return
        self._hide_all_hovers()
        pl = self._planner
        if pl is not None and hasattr(pl, "open_encyclopedia_map"):
            pl.open_encyclopedia_map(self._rev_map_stage)
            return
        self._ensure_stage_popup().show_stage(
            self._icons, self._rev_map_stage, self._rev_map_box,
            extra_note="本局战场",
        )

    def _on_pred_stage_clicked(self):
        if not getattr(self, "_pred_stage_id", ""):
            return
        self._hide_all_hovers()
        pl = self._planner
        if pl is not None and hasattr(pl, "open_encyclopedia_map"):
            pl.open_encyclopedia_map(self._pred_stage_id)
            return
        self._ensure_stage_popup().show_stage(
            self._icons, self._pred_stage_id, self.btn_pred_stage,
            extra_note="本局战场",
        )

    def _refresh_reverse_map(self):
        """刷新反推页左侧的「作战地图」展示（支持锁定种子、候选收窄或简报自动识别）。"""
        if not hasattr(self, "_rev_map_box"):
            return
        seed = self._seed()
        fresh = self._has_fresh_scan()
        cands = self._candidates or ()
        b_stage = _stage_short((self._brief() or {}).get("stage") or "")
        rmap_sig = (seed, fresh, len(cands), tuple(cands[:8]), b_stage, self._theme_ver)
        if self._sig_rev_map == rmap_sig:
            return
        self._sig_rev_map = rmap_sig

        stage_id = ""
        badge_txt = "未锁定"
        badge_done = False
        sub_txt = ""

        if seed is not None:
            try:
                gb = self.engine.brief(seed, 1, 4)
                stage_id = str(gb.get("stage") or "")
                boss_nm = self.engine.boss_name(gb.get("boss"))
                badge_txt = _stage_code(stage_id) or "已锁定"
                badge_done = True
                sub_txt = ("本局首领 · %s" % boss_nm) if boss_nm else "已锁定本局种子"
            except Exception:
                stage_id = ""
        elif self._has_fresh_scan() and self._candidates:
            counts = {}
            for s_val, _g_val in self._candidates[:_PICK_CAP]:
                try:
                    st = self.engine.brief(s_val, 1, 4).get("stage") or ""
                except Exception:
                    continue
                if st:
                    counts[st] = counts.get(st, 0) + 1
            if counts:
                ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
                stage_id = ranked[0][0]
                if len(ranked) == 1:
                    badge_txt = _stage_code(stage_id)
                    badge_done = True
                    sub_txt = "当前 %d 个候选均为此战场" % len(self._candidates)
                else:
                    others = " / ".join(_stage_code(st) for st, _ in ranked[:4])
                    badge_txt = "可能 %d 张" % len(ranked)
                    sub_txt = "可能战场：%s%s" % (others, "…" if len(ranked) > 4 else "")
        else:
            b_st = _stage_short((self._brief() or {}).get("stage") or "")
            if b_st:
                stage_id = b_st
                badge_txt = _stage_code(b_st)
                badge_done = True
                sub_txt = "简报自动识别"

        self._rev_map_stage = _stage_short(stage_id)
        self._rev_map_badge.setText(badge_txt)
        want_obj = "obsCountDone" if badge_done else "obsDim"
        if self._rev_map_badge.objectName() != want_obj:
            self._rev_map_badge.setObjectName(want_obj)
            self._rev_map_badge.style().unpolish(self._rev_map_badge)
            self._rev_map_badge.style().polish(self._rev_map_badge)

        if self._rev_map_stage:
            pm = self._icons.stage_pixmap(self._rev_map_stage, width=160, height=90, radius=5)
            self._rev_map_img.setPixmap(pm if pm is not None else QtGui.QPixmap())
            self._rev_map_img.setVisible(pm is not None)
            self._rev_map_title.setText("战场 " + _stage_label(self._rev_map_stage))
            self._rev_map_sub.setText(sub_txt)
            self._rev_map_box.show()
            self._rev_map_empty.hide()
        else:
            self._rev_map_box.hide()
            self._rev_map_empty.show()

    def notify(self, title, detail="", kind="saved", ttl=6.0):
        """游戏内 HUD（仅启动观星时显示）；不再往主窗口顶栏弹应用内通知。"""
        pl = self._planner
        if pl is None:
            return
        if getattr(pl, "obs_enabled", False):
            try:
                pl.overlay.set_dataset_hud({
                    "visible": True, "kind": kind, "title": title, "detail": detail,
                    "target_rel": None, "ttl": float(ttl), "round_label": "",
                })
                pl._sync_overlay_visibility()
            except Exception:
                pass
        try:
            flat = " ｜ ".join(ln.strip() for ln in str(detail or "").splitlines() if ln.strip())
            if hasattr(pl, "_diag"):
                pl._diag("obs: " + title + ((" · " + flat) if flat else ""))
        except Exception:
            pass

    def refresh_all(self):
        self._refresh_active_page()

    def _update_counts(self):
        mapping = (
            ("被禁用的核心盟约", self._chips_core),
            ("被禁用的次要盟约", self._chips_sec),
            ("首领", self._chips_boss),
            ("特训敌人", self._chips_type),
        )
        for title, store in mapping:
            cnt_lbl, need = self._cnt[title]
            n = sum(1 for c in store.values() if c.isChecked())
            cnt_lbl.setText("%d / %d" % (n, need))
            want_obj = "obsCountDone" if n == need else "obsDim"
            if cnt_lbl.objectName() != want_obj:
                cnt_lbl.setObjectName(want_obj)
                cnt_lbl.style().unpolish(cnt_lbl)
                cnt_lbl.style().polish(cnt_lbl)

    def _sync_task(self):
        """告诉游戏内观测：是否还需要回合敌情提醒（启动观星 + 未锁定种子 + 简报已填）。"""
        pl = self._planner
        w = getattr(pl, "worker", None) if pl is not None else None
        if w is None:
            return
        try:
            n = len(getattr(self, "_candidates", None) or [])
            obs_on = bool(getattr(pl, "obs_enabled", False))
            active = obs_on and (self._seed() is None) and n != 1 and bool(self._brief())
            w.watcher.set_task(active, n)
        except Exception:
            pass

    def _make_type_pill(self, tid):
        fr = QtWidgets.QFrame()
        fr.setObjectName("obsTypePill")
        hl = QtWidgets.QHBoxLayout(fr)
        hl.setContentsMargins(6, 2, 9, 2)
        hl.setSpacing(4)
        pm = self._icons.type_pixmap(tid, 16)
        if pm is not None:
            hl.addWidget(_make_icon_lbl(pm, 16))
        lb = QtWidgets.QLabel(self.engine.type_name(tid))
        lb.setFont(sans_font(11, bold=True))
        lb.setStyleSheet("background: transparent;")
        hl.addWidget(lb)
        return fr

    def _make_bond_pill(self, bid):
        fr = QtWidgets.QFrame()
        fr.setObjectName("obsBondPill")
        hl = QtWidgets.QHBoxLayout(fr)
        hl.setContentsMargins(5, 1, 7, 1)
        hl.setSpacing(4)
        pm = self._icons.bond_pixmap(bid, 15)
        if pm is not None:
            hl.addWidget(_make_icon_lbl(pm, 15))
        lb = QtWidgets.QLabel(self.engine.bond_name(bid))
        lb.setObjectName("obsNote")
        lb.setFont(sans_font(11))
        hl.addWidget(lb)
        return fr

    def _populate_brief_bar(self, stage_id, boss_id, types, core_bans, sec_bans):
        st_short = _stage_short(self.engine.stage_name(stage_id) if stage_id else "")
        self._pred_stage_id = st_short
        if st_short:
            self.btn_pred_stage.setText(" " + _stage_label(st_short))
            spm = self._icons.stage_pixmap(st_short, width=38, height=21, radius=4)
            if spm is not None:
                self.btn_pred_stage.setIcon(QtGui.QIcon(spm))
                self.btn_pred_stage.setIconSize(QtCore.QSize(38, 21))
            else:
                self.btn_pred_stage.setIcon(QtGui.QIcon())
            self.btn_pred_stage.show()
        else:
            self.btn_pred_stage.hide()

        boss_ico_key = self.engine.boss_icon_key(boss_id) if boss_id else ""
        boss_zh = self.engine.boss_name(boss_id) if boss_id else ""
        self._pred_boss_key = str(boss_ico_key or "")
        self._pred_boss_name = str(boss_zh or "")
        if boss_zh:
            bpm = self._icons.enemy_pixmap(boss_ico_key, size=28, radius=5)
            self._b_boss_ico.setPixmap(bpm if bpm is not None else QtGui.QPixmap())
            self._b_boss_ico.setVisible(bpm is not None)
            self._b_boss_lbl.setText(boss_zh)
            self._b_boss_box.show()
        else:
            self._b_boss_box.hide()

        _clear_layout(self._b_types_lay)
        for tid in (types or ()):
            self._b_types_lay.addWidget(self._make_type_pill(tid))

        _clear_layout(self._b_core_lay)
        for bid in (core_bans or ()):
            self._b_core_lay.addWidget(self._make_bond_pill(bid))

        _clear_layout(self._b_sec_lay)
        for bid in (sec_bans or ()):
            self._b_sec_lay.addWidget(self._make_bond_pill(bid))

    def _update_predict(self):
        seed = self._seed()
        b = self._brief()
        has_brief = bool(b.get("boss") or b.get("types") or b.get("core_bans") or b.get("sec_bans"))
        cand_n = len(self._candidates or ())
        pred_sig = (seed, self._current_brief_sig() if seed is None else None, cand_n, self._scanning, self._theme_ver)
        if self._sig_predict == pred_sig:
            self._update_predict_route()
            return
        self._sig_predict = pred_sig

        self._building = True
        try:
            want_txt = "" if seed is None else str(seed)
            if self.edit_seed.text() != want_txt:
                self.edit_seed.setText(want_txt)
        finally:
            self._building = False
        self.btn_copy_seed.setEnabled(seed is not None)
        self.btn_clear_seed.setEnabled(seed is not None or has_brief or cand_n > 0)

        # 顶栏状态提示（已锁定时静默隐藏）
        if hasattr(self, "_lbl_scan_status"):
            if seed is not None:
                self._lbl_scan_status.setText("")
                self._lbl_scan_status.hide()
            elif self._scanning:
                self._lbl_scan_status.setObjectName("obsScanBadge")
                self._lbl_scan_status.style().unpolish(self._lbl_scan_status)
                self._lbl_scan_status.style().polish(self._lbl_scan_status)
                self._lbl_scan_status.show()
            elif cand_n > 1:
                self._lbl_scan_status.setObjectName("obsScanBadge")
                self._lbl_scan_status.style().unpolish(self._lbl_scan_status)
                self._lbl_scan_status.style().polish(self._lbl_scan_status)
                self._lbl_scan_status.setText("简报已识别 · 准备期按 W 打开敌情后按 T 自动锁定")
                self._lbl_scan_status.show()
            elif has_brief and self._scan_done_once and cand_n == 0:
                self._lbl_scan_status.setObjectName("obsWarnText")
                self._lbl_scan_status.style().unpolish(self._lbl_scan_status)
                self._lbl_scan_status.style().polish(self._lbl_scan_status)
                self._lbl_scan_status.setText("未匹配到种子，请重截简报或手动输入")
                self._lbl_scan_status.show()
            else:
                self._lbl_scan_status.setObjectName("obsDim")
                self._lbl_scan_status.style().unpolish(self._lbl_scan_status)
                self._lbl_scan_status.style().polish(self._lbl_scan_status)
                self._lbl_scan_status.setText("开局进 1/3 简报页自动识别反推")
                self._lbl_scan_status.show()

        if seed is None:
            self._hide_boss_hover()
            if has_brief:
                self._populate_brief_bar(
                    b.get("stage") or "", b.get("boss") or "",
                    b.get("types") or (), b.get("core_bans") or (), b.get("sec_bans") or (),
                )
                self._brief_empty.hide()
                self._brief_content.show()
                wait_msg = (
                    "正在根据本局简报反推唯一种子…" if self._scanning
                    else "简报已识别：进入准备期按 W 打开敌情面板后按 T，\n即可自动锁定唯一种子并展开完整出怪表与路线"
                )
            else:
                self._pred_boss_name = ""
                self._pred_boss_key = ""
                self._brief_content.hide()
                self._brief_empty.show()
                wait_msg = "开局进入游戏「1/3 确认本局信息」页自动识别并反推，\n或在左上方直接粘贴种子查看出怪表与路线"
            self.table.clearContents()
            self.table.setRowCount(0)
            self._sig_route = None
            self.route.clear_empty(wait_msg)
            return

        g = self._pred(seed, hidden_boss="")
        self._brief_empty.hide()
        self._brief_content.show()
        self._populate_brief_bar(g["stage"], g["boss"], g["types"], g["core_bans"], g["sec_bans"])

        self._fill_table(g)
        self._sig_route = None
        self._update_predict_route(g)

    def _update_predict_route(self, g=None):
        seed = self._seed()
        if seed is None:
            if self._sig_route is not None:
                self._sig_route = None
                self.route.clear_empty()
            return
        rnd_i = int(self._pred_round)
        route_sig = (seed, rnd_i, self._theme_ver)
        if self._sig_route == route_sig:
            return
        self._sig_route = route_sig
        if g is None:
            g = self._pred(seed, hidden_boss="")
        rows = g.get("rounds") or []
        idx = max(0, min(len(rows) - 1, rnd_i - 1)) if rows else 0
        row = rows[idx] if rows else None
        if rows and self.table.rowCount() > idx:
            self.table.selectRow(idx)
            it_row = self.table.item(idx, 0)
            if it_row is not None:
                self.table.scrollToItem(it_row, QtWidgets.QAbstractItemView.PositionAtCenter)
        wave = self.engine.round_wave(g["stage"], row, boss_id=g["boss"], hidden_boss=None) if (row and rnd_i != 15) else None
        self.route.set_round_wave(row, wave, stage_id=g.get("stage") or "")

    def _make_round_cell(self, rnd):
        w = QtWidgets.QWidget()
        w.setObjectName("obsCell")
        w.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        hl = QtWidgets.QHBoxLayout(w)
        hl.setContentsMargins(4, 5, 4, 5)
        hl.setSpacing(0)
        chip = QtWidgets.QFrame(w)
        chip.setObjectName("obsRoundChip")
        if rnd >= 14:
            accent = _BOSS_COLOR
        elif rnd >= 8:
            accent = _C["accent_amber"]
        else:
            accent = _C["accent_cyan"]
        chip.setStyleSheet(
            "QFrame#obsRoundChip { border-left: 3px solid %s; border-top: none; "
            "border-right: none; border-bottom: none; border-radius: 3px; "
            "background: rgba(255,255,255,10); }" % accent
        )
        cl = QtWidgets.QHBoxLayout(chip)
        cl.setContentsMargins(3, 0, 3, 0)
        lbl = QtWidgets.QLabel("R%02d" % rnd)
        lbl.setFont(condensed_font(12, bold=True))
        lbl.setAlignment(QtCore.Qt.AlignCenter)
        lbl.setStyleSheet("color:%s; background:transparent;" % (
            accent if rnd >= 14 else _C["text_primary"]))
        cl.addWidget(lbl)
        hl.addWidget(chip)
        return w

    def _make_type_cell(self, tid, tname):
        w = QtWidgets.QWidget()
        w.setObjectName("obsCell")
        w.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        hl = QtWidgets.QHBoxLayout(w)
        hl.setContentsMargins(4, 0, 2, 0)
        hl.setSpacing(4)
        pm = self._icons.type_pixmap(tid, 17)
        if pm is not None:
            hl.addWidget(_make_icon_lbl(pm, 17), 0, QtCore.Qt.AlignVCenter)
        lb = QtWidgets.QLabel(tname)
        lb.setObjectName("obsCellType")
        lb.setFont(sans_font(11, bold=True))
        hl.addWidget(lb, 1, QtCore.Qt.AlignVCenter)
        return w

    def _make_enemy_cell(self, enemy_key, name, count_rng, role):
        w = QtWidgets.QWidget()
        w.setObjectName("obsCell")
        w.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        outer = QtWidgets.QHBoxLayout(w)
        outer.setContentsMargins(1, 3, 1, 3)
        outer.setSpacing(0)

        chip = QtWidgets.QFrame(w)
        chip.setObjectName("obsEnemyChip")
        bar_col = _role_color(role)
        bg_a = "rgba(240,90,90,26)" if role == "boss" else (
            "rgba(245,180,60,18)" if role == "special" else (
                "rgba(240,90,170,16)" if role == "elite" else "rgba(255,255,255,9)"))
        chip.setStyleSheet(
            "QFrame#obsEnemyChip { background:%s; border:none; "
            "border-left: 2.5px solid %s; border-radius: 4px; }" % (bg_a, bar_col)
        )
        hl = QtWidgets.QHBoxLayout(chip)
        hl.setContentsMargins(3, 1, 3, 1)
        hl.setSpacing(3)
        pm = self._icons.enemy_pixmap(enemy_key, size=20, radius=4)
        if pm is not None:
            hl.addWidget(_make_icon_lbl(pm, 20), 0, QtCore.Qt.AlignVCenter)
        lb = _ElidedLabel(name)
        lb.setFont(sans_font(12, bold=(role in ("special", "boss"))))
        if role == "boss":
            lb.setObjectName("obsCellBossLight" if _is_light_theme() else "obsCellBoss")
        elif role == "special":
            lb.setObjectName("obsCellSpecial")
        elif role == "elite":
            lb.setObjectName("obsCellElite")
        else:
            lb.setObjectName("obsCellNormal")
        lb.setMinimumWidth(24)
        hl.addWidget(lb, 1, QtCore.Qt.AlignVCenter)
        c_txt = _fmt_count(count_rng)
        if c_txt:
            cl = QtWidgets.QLabel("×%s" % c_txt)
            cl.setObjectName("obsCellCount")
            cl.setFont(condensed_font(11, bold=True))
            cl.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            hl.addWidget(cl, 0, QtCore.Qt.AlignVCenter)
        outer.addWidget(chip)
        return w

    def _fill_table(self, g):
        rows = g.get("rounds") or []
        self._hide_enemy_and_boss_hovers()
        self.table.setUpdatesEnabled(False)
        try:
            self._fill_table_inner(g, rows)
        finally:
            self.table.setUpdatesEnabled(True)

    def _fill_table_inner(self, g, rows):
        self.table.clearContents()
        self.table.setRowCount(len(rows))
        c_dim = QtGui.QColor(_C["text_dim"])
        boss_id = g.get("boss") or ""
        boss_zh = self.engine.boss_name(boss_id)
        boss_key = self.engine.boss_icon_key(boss_id)

        for i, r in enumerate(rows):
            rnd = int(r["round"])
            active = set(r.get("active_slots") or self.engine.active_slots(rnd))
            counts = r.get("counts") or {}

            # 列 0：阶段色标回合胶囊
            it0 = QtWidgets.QTableWidgetItem("")
            self.table.setItem(i, 0, it0)
            self.table.setCellWidget(i, 0, self._make_round_cell(rnd))

            # 列 1：特性（[图标] + 名称）
            it1 = QtWidgets.QTableWidgetItem("")
            it1.setToolTip(r["type"])
            self.table.setItem(i, 1, it1)
            self.table.setCellWidget(i, 1, self._make_type_cell(r.get("type_id"), r["type"]))

            # 列 2/3/4：特训/首领 → 精英 → 普通（第 15 回合隐秘首领留空，不再按 T 识别）
            for col_idx, field in ((2, "special"), (3, "elite"), (4, "normal")):
                if col_idx == 2 and rnd == 14 and boss_zh:
                    it = QtWidgets.QTableWidgetItem("")
                    it.setData(QtCore.Qt.UserRole, {
                        "kind": "boss",
                        "name": boss_zh,
                        "key": boss_key,
                        "focus_secret": False,
                    })
                    self.table.setItem(i, col_idx, it)
                    self.table.setCellWidget(i, col_idx, self._make_enemy_cell(boss_key, boss_zh, 1, "boss"))
                    continue
                if col_idx == 2 and rnd == 15:
                    it = QtWidgets.QTableWidgetItem("")
                    self.table.setItem(i, col_idx, it)
                    continue

                nm = r.get(field) or ""
                if field in active and nm:
                    ek = r.get(field + "_key") or ""
                    cr = counts.get(field)
                    it = QtWidgets.QTableWidgetItem("")
                    c_str = _fmt_count(cr)
                    it.setData(QtCore.Qt.UserRole, {
                        "kind": "enemy",
                        "key": ek,
                        "name": nm,
                        "role": field,
                        "count_txt": c_str,
                        "round": rnd,
                        "type_name": r["type"],
                    })
                    self.table.setItem(i, col_idx, it)
                    self.table.setCellWidget(i, col_idx, self._make_enemy_cell(ek, nm, cr, field))
                else:
                    it = QtWidgets.QTableWidgetItem("·")
                    it.setTextAlignment(QtCore.Qt.AlignCenter)
                    it.setForeground(c_dim)
                    self.table.setItem(i, col_idx, it)

            # 列 5：总数
            tot_txt = _fmt_count(r.get("total")) or "·"
            it5 = QtWidgets.QTableWidgetItem(tot_txt)
            it5.setTextAlignment(QtCore.Qt.AlignCenter)
            it5.setFont(condensed_font(15, bold=True))
            it5.setForeground(QtGui.QColor(_C["text_primary"]))
            self.table.setItem(i, 5, it5)

    # ------------------------------------------------------------------ 样式
    def _parent_has_qss(self):
        try:
            p = self.parentWidget()
            return bool(p is not None and str(p.styleSheet() or "").strip())
        except Exception:
            return False

    def prewarm_ui(self, phase=0):
        """空闲期分步预热敌情预测页（对齐隐藏几何、polish 出怪表控件、预构造三类悬浮详情卡）。"""
        try:
            if phase == 0:
                ws = getattr(self._planner, "_workspace_stack", None) if self._planner is not None else None
                if ws is not None and not self.isVisible() and ws.width() >= 300 and ws.height() >= 200:
                    self.setGeometry(ws.rect())
                    if self.layout() is not None:
                        self.layout().activate()
                self.ensurePolished()
                if getattr(self, "_predict_page", None) is not None:
                    self._predict_page.ensurePolished()
                if hasattr(self, "table"):
                    self.table.ensurePolished()
                    self.table.horizontalHeader().ensurePolished()
                    self.table.viewport().ensurePolished()
                if hasattr(self, "route"):
                    self.route.ensurePolished()
            elif phase == 1:
                for fn in (self._ensure_boss_hover, self._ensure_enemy_hover, self._ensure_map_hover):
                    hc = fn()
                    if hc is not None:
                        hc.ensurePolished()
        except Exception:
            pass

    def _apply_style(self, force=False):
        theme_sig = (_C["bg_canvas"], _C["accent_cyan"], _C["text_primary"])
        self._theme_dirty = False
        if not force and getattr(self, "_styled_theme_sig", None) == theme_sig:
            return
        self._styled_theme_sig = theme_sig
        self.setUpdatesEnabled(False)
        try:
            css = _QSS_BASE % _C
            if self._parent_has_qss():
                full_qss = scale_qss(css)
            else:
                full_qss = build_stylesheet() + "\n" + scale_qss(css)
            self.setStyleSheet(full_qss)
            if hasattr(self, "table"):
                self.table.horizontalHeader().setStyleSheet(scale_qss(
                    "QHeaderView { background-color: %s; border: none; }"
                    "QHeaderView::section { background-color: %s; color: %s; border: none; "
                    "border-bottom: 1px solid %s; padding: 5px 6px; font-size: 13px; font-weight: 600; }"
                    % (_C["bg_panel_alt"], _C["bg_panel_alt"], _C["text_secondary"], _C["border_default"])
                ))
            for _attr in ("_boss_hover_card", "_enemy_hover_card", "_map_hover_card"):
                _hc = getattr(self, _attr, None)
                if _hc is not None:
                    _hc.apply_theme()
            if hasattr(self, "route") and hasattr(self.route, "refresh_theme"):
                self.route.refresh_theme()
            for hdr in self.findChildren(ZoneHeader):
                if hasattr(hdr, "apply_theme"):
                    hdr.apply_theme()
            self._theme_ver += 1
            self._sig_brief_chips = None
            self._sig_rev_map = None
            self._sig_picker = None
            self._sig_predict = None
            self._sig_route = None
            try:
                self._refresh_active_page()
            except Exception:
                pass
        finally:
            self.setUpdatesEnabled(True)
        self.update()
        if self.isWindow() and (self.isVisible() or self.testAttribute(QtCore.Qt.WA_WState_Created)):
            try:
                apply_window_chrome_theme(self)
            except Exception:
                pass


class ObservatoryWindow(QtWidgets.QDialog):
    """独立弹窗封装（仅用于单文件调试启动或旧测试兼容，主程序内嵌使用 ObservatoryPanel）。"""

    def __init__(self, planner=None):
        super().__init__(planner)
        self.setObjectName("obsDialog")
        self.setWindowTitle("敌情预测")
        self.resize(1240, 780)
        self.setMinimumSize(980, 640)
        self.setWindowFlags(self.windowFlags() & ~QtCore.Qt.WindowContextHelpButtonHint)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.panel = ObservatoryPanel(planner, embedded=False, parent=self)
        lay.addWidget(self.panel, 1)
        self._apply_dialog_bg()
        self.restore_geometry_now()

    def _apply_dialog_bg(self):
        self.setStyleSheet("QDialog#obsDialog { background: %s; }" % _C["bg_canvas"])

    def _apply_style(self):
        self._apply_dialog_bg()
        self.panel._apply_style()
        if self.isVisible() or self.testAttribute(QtCore.Qt.WA_WState_Created):
            try:
                apply_window_chrome_theme(self)
            except Exception:
                pass

    def restore_geometry_now(self):
        blob = (self.panel._st or {}).get("geometry")
        if blob:
            try:
                self.restoreGeometry(QtCore.QByteArray.fromBase64(str(blob).encode("ascii")))
                return True
            except Exception:
                pass
        self.resize(1240, 800)
        return False

    def showEvent(self, ev):       # noqa: N802
        super().showEvent(ev)
        try:
            apply_window_chrome_theme(self)
        except Exception:
            pass

    def closeEvent(self, ev):
        try:
            self.panel._st["geometry"] = bytes(self.saveGeometry().toBase64()).decode("ascii")
        except Exception:
            pass
        self.panel.shutdown()
        super().closeEvent(ev)

    def __getattr__(self, name):
        return getattr(self.panel, name)


def _main():
    import sys
    app = QtWidgets.QApplication(sys.argv)
    install_line_edit_arrow_nav(app)
    w = ObservatoryWindow(None)
    w.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    _main()
