# -*- coding: utf-8 -*-
"""卫戍助手「图鉴」主工作区面板（与配队页统一风格：需要筛选的子图鉴左筛右网格，其余全宽网格，点击卡片看详情）。

包含六大可点击详情子图鉴（全部支持点击卡片查看全宽详情、跨图鉴互跳与返回，所有随难度变化数值统一以「终极模拟」为准）：
  1. 自选干员（diy）        —— 67 名自选 6★ 干员：配队阶数 / 所属盟约 / 职业筛选；点击看 5阶(Stg.1) vs 6阶(Stg.3) 模组对比、技能天赋并一键切阶/编队
  2. 策略（strategies）     —— 61 套开局策略：分类 / 触发方式 / 核心盟约筛选；点击看发起人立绘、初始生命、完整效果与 PRTS 机制详解
  3. 敌人（enemies）        —— 全部首领（含 R15 隐秘核心与伴生单位）、110 名悬赏敌人与波次/固定敌军完整档案（含重量/攻距/攻击方式/免疫/特性/悬赏情报）
  4. 地图（maps）           —— 10 张战场实拍大图全宽展示；点击看大图、格数、概率与特殊地形规则
  5. 盟约（pacts）          —— 26 个盟约全宽展示；点击看分层换行盟约效果与全部所属干员卡片（含自选干员区分展示）
  6. 波次特性（types）      —— 9 大敌军特性全宽展示；点击看应对要点与前后半区波次怪组互跳
"""
import difflib
import html as _html
import json
import os
import re
import threading
import time

from PyQt5 import QtCore, QtGui, QtWidgets

import observatory
from pacts_core import data_file, resource_dir
from ui_theme import (
    SPACE,
    TIER_COLORS,
    TOKENS,
    CollapsedSideRail,
    SidebarCollapseButton,
    SkewFilterButton,
    ZoneHeader,
    ZoneSurface,
    build_stylesheet,
    condensed_font,
    is_closure,
    is_ursus,
    pixel_font,
    sans_font,
    scale_qss,
)

_C = TOKENS
_TIER_NAMES = {1: "一阶", 2: "二阶", 3: "三阶", 4: "四阶", 5: "五阶", 6: "六阶"}
_TIER_ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI"}
_PROFS = ("先锋", "近卫", "重装", "狙击", "术师", "医疗", "辅助", "特种")
_STRAT_TRIGGER_LABELS = (
    ("passive", "被动"),
    ("click", "主动点击"),
    ("drag", "主动拖拽"),
    ("evolve", "升级·变换"),
)
_STRAT_TRIGGER_CN = dict(_STRAT_TRIGGER_LABELS)
_TYPE_NAME_TO_ID = {
    "特异": 1,
    "飞行": 2,
    "频次": 3,
    "元素": 4,
    "持续": 5,
    "隐匿": 6,
    "折射": 7,
    "致命": 8,
    "复苏": 9,
}

_SKILL_NUM_RE = re.compile(r"[+\-*]?\d+(?:\.\d+)?%?s?")
_SKILL_TOK_RE = re.compile(r"[+\-*]?\d+(?:\.\d+)?%?s?|[A-Za-z0-9_]+|.")
_PACT_BREAK_RE = re.compile(r"(?<!^)(<(?:在场|每叠加|达到|首次到达)[^>]*>)")
_PACT_HEAD_TAG_RE = re.compile(r"^(<[^>]+>)(.*)$")
_DMG_CODE_CN = {"PHYSIC": "物理", "MAGIC": "法术", "HEAL": "治疗", "NO_DAMAGE": "无伤害"}


def _merge_skill_7_m3(s7, sm):
    """以 7 级描述为主干，把专三有差异的数值/词句用括号标注在后（如 +70%(+90%)）。"""
    s7 = (s7 or "").strip()
    sm = (sm or "").strip()
    if not s7:
        return sm
    if not sm or s7 == sm:
        return s7
    if _SKILL_NUM_RE.sub("#", s7) == _SKILL_NUM_RE.sub("#", sm):
        pairs = iter(zip(_SKILL_NUM_RE.findall(s7), _SKILL_NUM_RE.findall(sm)))

        def _repl(_m):
            a, b = next(pairs)
            return a if a == b else "%s(%s)" % (a, b)

        return _SKILL_NUM_RE.sub(_repl, s7)
    t7 = _SKILL_TOK_RE.findall(s7)
    tm = _SKILL_TOK_RE.findall(sm)
    sm_diff = difflib.SequenceMatcher(None, t7, tm, autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm_diff.get_opcodes():
        a = "".join(t7[i1:i2])
        b = "".join(tm[j1:j2])
        if tag == "equal":
            out.append(a)
        elif tag == "replace":
            out.append("%s(%s)" % (a, b))
        elif tag == "insert":
            out.append("(专三:%s)" % b)
        elif tag == "delete":
            out.append("%s(专三无)" % a)
    return "".join(out)


def _load_json_safe(name):
    fp = data_file(name)
    if not os.path.isfile(fp):
        return {}
    try:
        with open(fp, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _format_pact_effect_html(pact):
    """将盟约效果格式化为清晰分段 HTML：
    - 若原文未以 <在场...> 开头，自动前置 <在场N名不同的【盟约名】干员>（1 人为 <在场1名【盟约名】干员>）；
    - 每个 <在场...> / <每叠加...> / <达到...> / <首次到达...> 独立换行分段并高亮标签，便于区分 3 人/6 人等档位效果。
    """
    eff = str(pact.get("effect") or "").strip()
    if not eff:
        return ""
    nm = str(pact.get("name") or "").strip()
    need = int(pact.get("need") or 0)
    is_core = bool(pact.get("core"))
    tag_col = _C["accent_amber"] if is_core else _C["accent_cyan"]
    note_col = _C["text_dim"]

    # 拆成行并确保任何行内 <在场...> / <每叠加...> / <达到...> / <首次到达...> 都会强制换行
    raw_lines = []
    for ln in eff.splitlines():
        s = ln.strip()
        if not s:
            continue
        s = _PACT_BREAK_RE.sub(r"\n\1", s)
        for sub in s.splitlines():
            sub = sub.strip()
            if sub:
                raw_lines.append(sub)
    if not raw_lines:
        return ""

    # 若首行尚未携带 <在场...> 门槛声明，前置统一门槛标签
    if need > 0 and not raw_lines[0].startswith("<在场"):
        if need == 1:
            base_tag = "<在场1名【%s】干员>" % nm
        elif nm.endswith("干员"):
            base_tag = "<在场%d名不同的【%s】>" % (need, nm)
        else:
            base_tag = "<在场%d名不同的【%s】干员>" % (need, nm)
        if raw_lines[0].startswith("<"):
            raw_lines.insert(0, base_tag)
        else:
            raw_lines[0] = base_tag + raw_lines[0]

    esc = _html.escape
    blocks = []
    for idx, ln in enumerate(raw_lines):
        m = _PACT_HEAD_TAG_RE.match(ln)
        mt = "0" if idx == 0 else "7px"
        if m:
            head_tag, rest = m.group(1), m.group(2).strip()
            if rest:
                blocks.append(
                    "<div style='margin-top:%s;'><span style='color:%s;font-weight:700;'>%s</span> %s</div>"
                    % (mt, tag_col, esc(head_tag), esc(rest))
                )
            else:
                blocks.append(
                    "<div style='margin-top:%s;'><span style='color:%s;font-weight:700;'>%s</span></div>"
                    % (mt, tag_col, esc(head_tag))
                )
        elif ln.startswith("（") or "整备区的" in ln:
            blocks.append(
                "<div style='margin-top:%s;color:%s;'>%s</div>" % (mt, note_col, esc(ln))
            )
        else:
            blocks.append("<div style='margin-top:%s;'>%s</div>" % (mt, esc(ln)))
    return "<div style='line-height:165%%'>%s</div>" % "".join(blocks)


def _format_bounty_coin_badge(bounty):
    if not bounty:
        return ""
    lo = int(bounty.get("min_coin") or 0)
    hi = int(bounty.get("max_coin") or 0)
    if hi <= 0:
        return "悬赏"
    if lo == hi:
        return "%d金" % hi
    return "%d~%d金" % (lo, hi)


def _clear_layout(lay):
    """安全清空布局：先 hide 再 deleteLater（绝不把可见子控件 setParent(None)，彻底避免 Windows 弹窗闪烁）。"""
    while lay.count():
        item = lay.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


_QSS_ENC = """
    QWidget#encPanel, QWidget#encFilterBody, QWidget#encDetailHost, QWidget#encChipGrid,
    QWidget#encGalleryHost, QWidget#encFilterPage { background: transparent; }
    QAbstractButton, QPushButton, QToolButton { outline: none; }
    QLineEdit#encSearch {
        background: %(bg_surface)s;
        border: 1px solid %(border_default)s;
        border-radius: 6px;
        padding: 3px 10px;
        color: %(text_bright)s;
        selection-background-color: %(accent_cyan)s;
        selection-color: %(accent_ink)s;
    }
    QLineEdit#encSearch:focus { border-color: %(accent_cyan)s; }
    QFrame#encBox {
        background-color: %(bg_panel_alt)s;
        border: 1px solid %(border_subtle)s;
        border-radius: 8px;
    }
    QFrame#encStatBox {
        background-color: %(bg_well)s;
        border: 1px solid %(border_subtle)s;
        border-radius: 7px;
    }
    QPushButton#encLinkBtn {
        background-color: %(bg_surface)s;
        border: 1px solid %(border_default)s;
        border-radius: 6px;
        padding: 4px 10px;
        color: %(text_primary)s;
        text-align: left;
    }
    QPushButton#encLinkBtn:hover {
        background-color: %(bg_surface_hover)s;
        border-color: %(accent_cyan)s;
        color: %(text_bright)s;
    }
    QPushButton#encPactChip {
        background-color: %(bg_surface)s;
        border: 1px solid %(border_default)s;
        border-radius: 11px;
        padding: 2px 10px;
        color: %(text_bright)s;
        font-weight: 600;
    }
    QPushButton#encPactChip:hover {
        background-color: %(bg_surface_hover)s;
        border-color: %(accent_cyan)s;
    }
    QPushButton#encBackBtn {
        background-color: %(bg_surface)s;
        border: 1px solid %(border_default)s;
        border-radius: 8px;
        padding: 3px 12px;
        color: %(text_bright)s;
        font-weight: 600;
    }
    QPushButton#encBackBtn:hover {
        background-color: %(bg_surface_hover)s;
        border-color: %(accent_cyan)s;
    }
    QPushButton#encActionBtn {
        background-color: %(bg_surface)s;
        border: 1px solid %(accent_cyan)s;
        border-radius: 8px;
        padding: 4px 14px;
        color: %(accent_cyan_bright)s;
        font-weight: 700;
    }
    QPushButton#encActionBtn:hover {
        background-color: %(accent_cyan)s;
        color: %(accent_ink)s;
    }
    QPushButton#encActionBtn[in_squad="true"] {
        background-color: %(accent_cyan)s;
        color: %(accent_ink)s;
        border: 1px solid %(accent_cyan_bright)s;
    }
    QPushButton#encActionBtn[in_squad="true"]:hover {
        background-color: %(accent_danger)s;
        border-color: %(accent_danger)s;
        color: #ffffff;
    }
    QLabel#encDim { color: %(text_dim)s; background: transparent; }
    QLabel#encNote { color: %(text_secondary)s; background: transparent; }
    QLabel#encSection { color: %(accent_cyan)s; background: transparent; font-weight: 700; }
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
"""


# ---------------------------------------------------------------- 流式自适应网格
class _EncFlowLayout(QtWidgets.QLayout):
    def __init__(self, parent=None, h_spacing=8, v_spacing=8, min_col_w=92, max_col_w=108,
                 fixed_cols=0, section_gap=22):
        super().__init__(parent)
        self._items = []
        self._h = int(h_spacing)
        self._v = int(v_spacing)
        self._min_col_w = int(min_col_w)
        self._max_col_w = int(max_col_w)
        self._fixed_cols = int(fixed_cols)
        self._section_gap = int(section_gap)
        self._cached_item_h = 0
        self._last_geo_sig = None
        self._break_ys = []
        self.setContentsMargins(0, 0, 0, 0)

    def _item_h(self, item):
        """始终优先取 widget().sizeHint().height()，避免隐藏控件 QWidgetItem.sizeHint()=0 污染行高缓存导致卡片叠压。"""
        if item is None:
            return 0
        w = item.widget()
        if w is not None:
            h = int(w.sizeHint().height())
            if h > 1:
                return h
            h = int(w.minimumHeight())
            if h > 1:
                return h
        return int(item.sizeHint().height())

    def set_col_bounds(self, min_w, max_w, gap=8):
        self._min_col_w = int(min_w)
        self._max_col_w = int(max_w)
        self._h = int(gap)
        self._v = int(gap)
        self._last_geo_sig = None
        self.invalidate()

    def addItem(self, item):           # noqa: N802
        self._items.append(item)
        if self._cached_item_h <= 1:
            h = self._item_h(item)
            if h > 1:
                self._cached_item_h = h
        self._last_geo_sig = None

    def count(self):
        return len(self._items)

    def itemAt(self, i):               # noqa: N802
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):               # noqa: N802
        it = self._items.pop(i)
        if not self._items:
            self._cached_item_h = 0
        self._last_geo_sig = None
        return it

    def expandingDirections(self):     # noqa: N802
        return QtCore.Qt.Orientations(0)

    def hasHeightForWidth(self):       # noqa: N802
        return True

    def heightForWidth(self, width):   # noqa: N802
        return self._do_layout(QtCore.QRect(0, 0, int(width), 0), True)

    def setGeometry(self, rect):       # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):                # noqa: N802
        return self.minimumSize()

    def minimumSize(self):             # noqa: N802
        m = self.contentsMargins()
        if not self._items:
            return QtCore.QSize(m.left() + m.right(), m.top() + m.bottom())
        h = self._cached_item_h if self._cached_item_h > 1 else self._item_h(self._items[0])
        h = max(1, h)
        return QtCore.QSize(self._min_col_w + m.left() + m.right(), h + m.top() + m.bottom())

    def _do_layout(self, rect, test_only):
        m = self.contentsMargins()
        n = len(self._items)
        if n == 0:
            if not test_only:
                self._break_ys = []
            return m.top() + m.bottom()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        h0 = self._cached_item_h if self._cached_item_h > 1 else self._item_h(self._items[0])
        if h0 > 1:
            self._cached_item_h = h0
        else:
            h0 = 1
        col_w = self._min_col_w
        if eff.width() > 0:
            avail = max(1, eff.width())
            if self._fixed_cols > 0:
                row_cols = self._fixed_cols if avail >= self._fixed_cols * 64 else max(1, avail // 80)
                col_w = max(48, (avail - (row_cols - 1) * self._h) // row_cols)
                if self._max_col_w > 0 and col_w > self._max_col_w:
                    col_w = self._max_col_w
            else:
                ncols = max(1, (avail + self._h) // (self._min_col_w + self._h))
                col_w = min(self._max_col_w, max(self._min_col_w, (avail - (ncols - 1) * self._h) // ncols))
                if col_w > avail:
                    col_w = avail
                row_cols = max(1, (avail + self._h) // (col_w + self._h))
        else:
            row_cols = self._fixed_cols if self._fixed_cols > 0 else 1

        x0 = eff.x()
        y0 = eff.y()
        step_x = col_w + self._h
        step_y = h0 + self._v
        r = 0
        c = 0
        extra_y = 0
        break_idxs = []
        break_ys = []
        coords = []
        for i, it in enumerate(self._items):
            w_obj = it.widget()
            if i > 0 and w_obj is not None and bool(w_obj.property("enc_section_break")):
                break_idxs.append(i)
                if c > 0:
                    r += 1
                    c = 0
                div_y = y0 + r * step_y + extra_y - (self._v // 2) + (self._section_gap // 2)
                break_ys.append(div_y)
                extra_y += self._section_gap
            coords.append((it, x0 + c * step_x, y0 + r * step_y + extra_y))
            c += 1
            if c >= row_cols:
                c = 0
                r += 1
        last_y = coords[-1][2] if coords else y0
        total_h = (last_y - rect.y()) + h0 + m.bottom()
        if test_only:
            return total_h
        geo_sig = (eff.x(), eff.y(), eff.width(), n, col_w, h0, row_cols, tuple(break_idxs))
        if geo_sig == self._last_geo_sig:
            return total_h
        self._last_geo_sig = geo_sig
        self._break_ys = break_ys
        sz = QtCore.QSize(col_w, h0)
        for it, x, y in coords:
            it.setGeometry(QtCore.QRect(QtCore.QPoint(x, y), sz))
        return total_h


class _EncFlowBox(QtWidgets.QWidget):
    def __init__(self, parent=None, min_col_w=90, max_col_w=104, gap=8, margins=(6, 6, 8, 12),
                 fixed_cols=0, section_gap=22):
        super().__init__(parent)
        self.setObjectName("encGalleryHost")
        self._flow = _EncFlowLayout(
            self, h_spacing=gap, v_spacing=gap,
            min_col_w=min_col_w, max_col_w=max_col_w,
            fixed_cols=fixed_cols, section_gap=section_gap,
        )
        self.setContentsMargins(*margins)
        sp = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        sp.setHeightForWidth(True)
        self.setSizePolicy(sp)
        self._last_sync_sig = None

    def paintEvent(self, ev):     # noqa: N802
        super().paintEvent(ev)
        bys = getattr(self._flow, "_break_ys", None) or ()
        if not bys:
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, False)
        col = QtGui.QColor(_C["border_default"])
        col.setAlpha(150)
        pen = QtGui.QPen(col, 1.0, QtCore.Qt.DashLine)
        p.setPen(pen)
        m = self.contentsMargins()
        x1 = m.left() + 2
        x2 = max(x1 + 10, self.width() - m.right() - 2)
        for y in bys:
            p.drawLine(int(x1), int(y), int(x2), int(y))
        p.end()

    def sync_height(self, force=False, hint_w=0):
        w = self.width()
        if w <= 0 and self.parentWidget() is not None:
            w = self.parentWidget().width()
        if w <= 0 and hint_w > 0:
            w = int(hint_w)
        if w > 0:
            sig = (int(w), self._flow.count())
            if not force and sig == self._last_sync_sig:
                return
            self._last_sync_sig = sig
            h = self._flow.heightForWidth(w)
            h_clamped = max(h, 40)
            if self.minimumHeight() != h_clamped or self.maximumHeight() != h_clamped:
                self.setMinimumHeight(h_clamped)
                self.setMaximumHeight(h_clamped)

    def resizeEvent(self, ev):    # noqa: N802
        super().resizeEvent(ev)
        self.sync_height()


# ---------------------------------------------------------------- 图片资产缓存
class _EncAssetBank(object):
    """图鉴图片加载与缩放缓存（干员头像 / 策略发起人 / 盟约图标 / 敌人 / 地图 / 波次特性）。"""

    def __init__(self, obs_icons=None):
        self._res = resource_dir()
        self._obs_icons = obs_icons if obs_icons is not None else observatory._ObsIconBank()
        self._cache = {}
        self._predecoded = {}
        self._predecoded_lock = threading.Lock()

    def put_predecoded(self, path, qimg):
        """后台线程预解码 QImage 投递入口（线程安全；禁止在非 GUI 线程创建 QPixmap）。"""
        if not path or qimg is None or qimg.isNull():
            return
        with self._predecoded_lock:
            self._predecoded[path] = qimg

    def predecode_paths(self, items, stop_event=None, on_tag_done=None):
        """在后台守护线程批量解码 WebP/PNG 为 QImage，消除首次切页时 GUI 线程磁盘读取与解码卡顿。"""
        seen = set()
        for entry in items:
            if stop_event is not None and stop_event.is_set():
                return
            if entry[0] == "__tag__":
                if on_tag_done is not None:
                    on_tag_done(entry[1])
                continue
            target, fp = entry
            if not fp or fp in seen:
                continue
            seen.add(fp)
            if not os.path.isfile(fp):
                continue
            try:
                qi = QtGui.QImage(fp)
            except Exception:
                continue
            if qi.isNull():
                continue
            if target == "obs":
                self._obs_icons.put_predecoded(fp, qi)
            elif target == "both":
                self.put_predecoded(fp, qi)
                self._obs_icons.put_predecoded(fp, qi)
            else:
                self.put_predecoded(fp, qi)

    def _load_raw(self, path):
        ck = ("raw", path)
        if ck in self._cache:
            return self._cache[ck]
        if not path:
            self._cache[ck] = None
            return None
        with self._predecoded_lock:
            qi = self._predecoded.pop(path, None)
        if qi is not None and not qi.isNull():
            pm = QtGui.QPixmap.fromImage(qi)
        else:
            if not os.path.isfile(path):
                self._cache[ck] = None
                return None
            pm = QtGui.QPixmap(path)
        pm = None if pm.isNull() else pm
        self._cache[ck] = pm
        return pm

    def _load_rounded(self, path, w, h, radius=5, crop=True):
        ck = (path, int(w), int(h), int(radius), bool(crop))
        if ck in self._cache:
            return self._cache[ck]
        src = self._load_raw(path)
        if src is None:
            self._cache[ck] = None
            return None
        w, h = max(8, int(w)), max(8, int(h))
        if crop:
            scaled = src.scaled(w, h, QtCore.Qt.KeepAspectRatioByExpanding, QtCore.Qt.SmoothTransformation)
            out = QtGui.QPixmap(w, h)
            out.fill(QtCore.Qt.transparent)
            p = QtGui.QPainter(out)
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
            if radius > 0:
                path_q = QtGui.QPainterPath()
                path_q.addRoundedRect(QtCore.QRectF(0, 0, w, h), float(radius), float(radius))
                p.setClipPath(path_q)
            p.drawPixmap(-(scaled.width() - w) // 2, -(scaled.height() - h) // 2, scaled)
            p.end()
            self._cache[ck] = out
            return out
        scaled = src.scaled(w, h, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        self._cache[ck] = scaled
        return scaled

    def op_raw(self, stem):
        if not stem:
            return None
        return self._load_raw(os.path.join(self._res, "assets", "stronghold", "head", "%s.webp" % stem))

    def op_pixmap(self, stem, size=40, radius=6):
        if not stem:
            return None
        p = os.path.join(self._res, "assets", "stronghold", "head", "%s.webp" % stem)
        return self._load_rounded(p, size, size, radius=radius, crop=True)

    def strategy_path(self, icon_stem):
        if not icon_stem:
            return ""
        return os.path.join(self._res, "assets", "stronghold", "strategy", "%s.webp" % icon_stem)

    def strategy_raw(self, icon_stem):
        p = self.strategy_path(icon_stem)
        return self._load_raw(p) if p else None

    def strategy_pixmap(self, icon_stem, size=60, radius=8):
        p = self.strategy_path(icon_stem)
        return self._load_rounded(p, size, size, radius=radius, crop=True) if p else None

    def pact_path(self, pact_id):
        if not pact_id:
            return ""
        return os.path.join(self._res, "assets", "stronghold", "pact", "%s.webp" % pact_id)

    def pact_pixmap(self, pact_id, size=32):
        p = self.pact_path(pact_id)
        return self._load_rounded(p, size, size, radius=0, crop=False)

    def type_path(self, type_name_or_id):
        tid = _TYPE_NAME_TO_ID.get(type_name_or_id, 1) if isinstance(type_name_or_id, str) else int(type_name_or_id or 1)
        return self._obs_icons._find_file("type", str(tid))

    def enemy_raw(self, key):
        k = str(key or "").strip()
        if not k:
            return None
        p = self._obs_icons._find_file("enemy", k)
        if not p and k.endswith("_2"):
            p = self._obs_icons._find_file("enemy", k[:-2])
        return self._load_raw(p) if p else None

    def enemy_pixmap(self, key, size=40, radius=6):
        return self._obs_icons.enemy_pixmap(key, size=size, radius=radius)

    def stage_pixmap(self, stage_id, width=80, height=45, radius=5):
        return self._obs_icons.stage_pixmap(stage_id, width=width, height=height, radius=radius)

    def type_pixmap(self, type_name_or_id, size=32):
        tid = _TYPE_NAME_TO_ID.get(type_name_or_id, 1) if isinstance(type_name_or_id, str) else int(type_name_or_id or 1)
        return self._obs_icons.type_pixmap(tid, size=size)


# ---------------------------------------------------------------- 自绘视觉卡片
class _EncCardTile(QtWidgets.QWidget):
    """图鉴网格自绘卡片（支持 diy / pact_op / strategy / enemy / map / pact / type 视觉版式）。"""

    clicked = QtCore.pyqtSignal(str)

    def __init__(self, item_id, mode, meta, assets, height=118, parent=None):
        super().__init__(parent)
        self.item_id = str(item_id)
        self.mode = str(mode)      # diy | pact_op | strategy | enemy | map | pact | type
        self.meta = dict(meta or {})
        self._assets = assets
        self._card_h = int(height)
        self._hover = False
        self._pm_cache_key = None
        self._pm_cache_val = None
        self._render_cache_key = None
        self._render_cache_pm = None
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.setFixedHeight(self._card_h)

    def invalidate_cache(self):
        self._render_cache_key = None
        self._render_cache_pm = None
        self.update()

    def sizeHint(self):            # noqa: N802
        return QtCore.QSize(96, self._card_h)

    def enterEvent(self, ev):      # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):      # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(ev)

    def mouseReleaseEvent(self, ev):    # noqa: N802
        if ev.button() == QtCore.Qt.LeftButton and self.rect().contains(ev.pos()):
            self.clicked.emit(self.item_id)
        super().mouseReleaseEvent(ev)

    def _accent_color(self):
        if self.mode in ("diy", "pact_op"):
            tier = int(self.meta.get("tier") or 5)
            return QtGui.QColor(TIER_COLORS.get(tier, _C["accent_cyan"]))
        if self.mode == "strategy":
            return QtGui.QColor(_C["accent_amber"] if self.meta.get("category") == "bond" else _C["accent_cyan"])
        if self.mode == "enemy":
            cat = self.meta.get("cat")
            if cat == "boss":
                return QtGui.QColor("#F05A5A")
            if cat == "bounty":
                return QtGui.QColor(_C["accent_amber"])
            if cat == "summon":
                return QtGui.QColor(_C["accent_amber"])
            roles = self.meta.get("roles") or set()
            if "special" in roles:
                return QtGui.QColor(_C["accent_amber"])
            if "elite" in roles:
                return QtGui.QColor(_C["accent_pink"])
            if "normal" in roles:
                return QtGui.QColor(_C["accent_cyan"])
            return QtGui.QColor(_C["text_secondary"])
        if self.mode == "map":
            if self.meta.get("in_pool"):
                return QtGui.QColor(_C["accent_amber"] if self.meta.get("rare") else _C["accent_cyan"])
            return QtGui.QColor(_C["text_dim"])
        if self.mode == "pact":
            return QtGui.QColor(_C["accent_amber"] if self.meta.get("core") else _C["accent_cyan"])
        return QtGui.QColor(_C["accent_cyan"])

    def _ensure_render_cache(self, iw, ih, dpr):
        ck = (
            iw, ih, round(dpr, 2),
            _C["bg_surface"], _C["accent_cyan"],
            self._hover,
            self.meta.get("title"),
            self.meta.get("tier"),
            self.meta.get("diy"),
            self.meta.get("role_tag"),
            self.meta.get("bounty_badge"),
            self.meta.get("badge"),
            self.meta.get("sub"),
            self.meta.get("sub1"),
            self.meta.get("sub2"),
            self.meta.get("is_r15"),
            self.meta.get("hp"),
            self.meta.get("category"),
            tuple(self.meta.get("pacts") or ()),
            self.meta.get("cur_pact"),
            len(self.meta.get("op_heads") or ()),
        )
        pm = self._render_cache_pm if self._render_cache_key == ck else None
        if pm is None:
            pw = max(1, int(round(iw * dpr)))
            ph = max(1, int(round(ih * dpr)))
            pm = QtGui.QPixmap(pw, ph)
            pm.setDevicePixelRatio(dpr)
            pm.fill(QtCore.Qt.transparent)
            bp = QtGui.QPainter(pm)
            bp.setRenderHint(QtGui.QPainter.Antialiasing, True)
            bp.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
            bp.setRenderHint(QtGui.QPainter.TextAntialiasing, True)
            if self.mode in ("diy", "enemy"):
                self._paint_portrait_card(bp)
            elif self.mode == "pact_op":
                self._paint_pact_op_card(bp)
            elif self.mode == "strategy":
                self._paint_strategy_card(bp)
            elif self.mode == "map":
                self._paint_map_card(bp)
            elif self.mode == "pact":
                self._paint_pact_card(bp)
            else:
                self._paint_type_card(bp)
            bp.end()
            self._render_cache_key = ck
            self._render_cache_pm = pm
        return pm

    def prewarm_render(self, target_w=None):
        """在空闲分片中提前完成离屏缩放与卡片整图缓存，使首次切入该子图鉴时 paintEvent 直接命中缓存。"""
        if target_w is not None:
            tw = max(48, int(target_w))
            if self.width() != tw or self.height() != self._card_h:
                self.resize(tw, self._card_h)
        iw, ih = self.width(), self.height()
        if iw <= 0 or ih <= 0:
            return
        dpr = float(self.devicePixelRatioF() or 1.0)
        self._ensure_render_cache(iw, ih, dpr)

    def paintEvent(self, _ev):     # noqa: N802
        iw, ih = self.width(), self.height()
        if iw <= 0 or ih <= 0:
            return
        dpr = float(self.devicePixelRatioF() or 1.0)
        pm = self._ensure_render_cache(iw, ih, dpr)
        p = QtGui.QPainter(self)
        p.drawPixmap(0, 0, pm)
        p.end()

    def _get_cached_art(self, w, art_h):
        """按卡片尺寸缓存一次 SmoothTransformation 缩放图，消除滚动/悬停/切页重复缩放开销。"""
        if self.mode in ("diy", "pact_op"):
            key = ("op", self.meta.get("head") or "", int(w), int(art_h))
        elif self.mode == "enemy":
            key = ("enemy", self.meta.get("key") or "", int(w), int(art_h))
        elif self.mode == "map":
            key = ("map", self.item_id, int(w), int(art_h))
        else:
            return None
        if self._pm_cache_key == key:
            return self._pm_cache_val
        sc = None
        if self.mode in ("diy", "pact_op"):
            src = self._assets.op_raw(key[1])
            if src is not None:
                sc = src.scaled(int(w), int(art_h), QtCore.Qt.KeepAspectRatioByExpanding, QtCore.Qt.SmoothTransformation)
        elif self.mode == "enemy":
            src = self._assets.enemy_raw(key[1])
            if src is not None:
                sc = src.scaled(int(w), int(art_h), QtCore.Qt.KeepAspectRatioByExpanding, QtCore.Qt.SmoothTransformation)
        elif self.mode == "map":
            sc = self._assets.stage_pixmap(self.item_id, width=max(160, int(w)), height=max(90, int(art_h)), radius=0)
        self._pm_cache_key = key
        self._pm_cache_val = sc
        return sc

    def _paint_portrait_card(self, p):
        """自选干员 / 敌人竖卡（贴合配队 CardTile 美学：满画幅头像 + 角标 + 底部高对比名牌 + 等阶/槽位色条）。"""
        w, h = self.width(), self.height()
        cl = is_closure()
        ur = is_ursus()
        acol = self._accent_color()

        stripe_h = 4
        name_h = 26
        strip_y = h - stripe_h - name_h
        art_h = max(36, strip_y)
        rad = 6.0 if cl else (2.0 if ur else 4.0)

        outer = QtCore.QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(outer, rad, rad)
        p.save()
        p.setClipPath(clip)

        bg_art = QtGui.QColor("#141632") if cl else QtGui.QColor(_C["bg_well"])
        p.fillRect(0, 0, w, h, bg_art)
        sc = self._get_cached_art(w, art_h)
        if sc is not None:
            if self.mode == "diy":
                p.drawPixmap((w - sc.width()) // 2, min(0, (art_h - sc.height()) // 3), sc)
            else:
                p.drawPixmap((w - sc.width()) // 2, (art_h - sc.height()) // 2, sc)

        if self._hover:
            p.fillRect(0, 0, w, art_h, QtGui.QColor(255, 255, 255, 24))

        if self.mode == "diy":
            tier = 5
            roman = _TIER_ROMAN.get(tier, "V")
            pr = QtCore.QRectF(4.0, 4.0, 24.0, 18.0)
            p.setPen(QtGui.QPen(acol, 1.3))
            p.setBrush(QtGui.QColor(14, 16, 26, 224))
            p.drawRoundedRect(pr, 4.0, 4.0)
            p.setFont(pixel_font(11, bold=True, tracking=0.0))
            p.setPen(acol)
            p.drawText(pr, QtCore.Qt.AlignCenter, roman)

            # 右上角静态「自选」徽标
            df = sans_font(9, bold=True)
            dw = QtGui.QFontMetrics(df).horizontalAdvance("自选") + 10
            dr = QtCore.QRectF(w - dw - 4.0, 4.0, float(dw), 18.0)
            p.setPen(QtGui.QPen(QtGui.QColor(_C["accent_amber"]), 1.1))
            p.setBrush(QtGui.QColor(38, 26, 8, 234))
            p.drawRoundedRect(dr, 4.0, 4.0)
            p.setFont(df)
            p.setPen(QtGui.QColor(_C["accent_amber"]))
            p.drawText(dr, QtCore.Qt.AlignCenter, "自选")

            # 左侧盟约微标
            pids = self.meta.get("pact_ids") or ()
            iy = 25
            for pid in pids[:3]:
                pm_p = self._assets.pact_pixmap(pid, size=11)
                if pm_p is None:
                    continue
                ir = QtCore.QRectF(4.0, float(iy), 15.0, 15.0)
                p.setPen(QtGui.QPen(QtGui.QColor(_C["border_default"]), 1.0))
                p.setBrush(QtGui.QColor(14, 16, 26, 215))
                p.drawRoundedRect(ir, 3.5, 3.5)
                p.drawPixmap(6, iy + 2, pm_p)
                iy += 17
        else:
            rtag = str(self.meta.get("role_tag") or "")
            if rtag:
                tf = sans_font(10, bold=True)
                tw = QtGui.QFontMetrics(tf).horizontalAdvance(rtag) + 10
                rr = QtCore.QRectF(4.0, 4.0, float(tw), 18.0)
                p.setPen(QtGui.QPen(acol, 1.2))
                p.setBrush(QtGui.QColor(14, 16, 26, 226))
                p.drawRoundedRect(rr, 4.0, 4.0)
                p.setFont(tf)
                p.setPen(acol)
                p.drawText(rr, QtCore.Qt.AlignCenter, rtag)

            b_badge = str(self.meta.get("bounty_badge") or "")
            top_right_used = False
            if self.meta.get("cat") == "boss" and self.meta.get("is_r15"):
                bf = condensed_font(10, bold=True)
                btxt = "含R15"
                bw = QtGui.QFontMetrics(bf).horizontalAdvance(btxt) + 8
                fr = QtCore.QRectF(w - bw - 4.0, 4.0, float(bw), 18.0)
                p.setPen(QtGui.QPen(QtGui.QColor(_C["accent_pink"]), 1.1))
                p.setBrush(QtGui.QColor(14, 16, 26, 232))
                p.drawRoundedRect(fr, 4.0, 4.0)
                p.setFont(bf)
                p.setPen(QtGui.QColor(_C["accent_pink"]))
                p.drawText(fr, QtCore.Qt.AlignCenter, btxt)
                top_right_used = True
            elif b_badge:
                bf = condensed_font(10, bold=True)
                bw = QtGui.QFontMetrics(bf).horizontalAdvance(b_badge) + 8
                fr = QtCore.QRectF(w - bw - 4.0, 4.0, float(bw), 18.0)
                p.setPen(QtGui.QPen(QtGui.QColor(_C["accent_amber"]), 1.1))
                p.setBrush(QtGui.QColor(14, 16, 26, 232))
                p.drawRoundedRect(fr, 4.0, 4.0)
                p.setFont(bf)
                p.setPen(QtGui.QColor(_C["accent_amber"]))
                p.drawText(fr, QtCore.Qt.AlignCenter, b_badge)
                top_right_used = True

            if self.meta.get("fly"):
                fy = float(art_h - 21) if top_right_used else 4.0
                fr = QtCore.QRectF(w - 22.0, fy, 18.0, 18.0)
                p.setPen(QtGui.QPen(QtGui.QColor(_C["accent_cyan"]), 1.0))
                p.setBrush(QtGui.QColor(14, 16, 26, 222))
                p.drawRoundedRect(fr, 4.0, 4.0)
                p.setFont(sans_font(10, bold=True))
                p.setPen(QtGui.QColor(_C["accent_cyan"]))
                p.drawText(fr, QtCore.Qt.AlignCenter, "空")

        grad = QtGui.QLinearGradient(0, strip_y - 12, 0, strip_y)
        grad.setColorAt(0.0, QtGui.QColor(0, 0, 0, 0))
        grad.setColorAt(1.0, QtGui.QColor(0, 0, 0, 128))
        p.fillRect(0, max(0, strip_y - 12), w, 12, grad)

        if cl:
            p.fillRect(0, strip_y, w, name_h, QtGui.QColor(242, 244, 255, 240))
            name_col = QtGui.QColor(_C["card_name_fg"])
        else:
            p.fillRect(0, strip_y, w, name_h, QtGui.QColor(_C["bg_surface"]))
            name_col = QtGui.QColor(_C["text_bright"])
        p.fillRect(0, h - stripe_h, w, stripe_h, acol)

        title = str(self.meta.get("title") or self.item_id)
        nf = sans_font(12, bold=True)
        nfm = QtGui.QFontMetrics(nf)
        el = nfm.elidedText(title, QtCore.Qt.ElideRight, max(20, w - 8))
        p.setFont(nf)
        p.setPen(name_col)
        p.drawText(QtCore.QRectF(4.0, float(strip_y), w - 8.0, float(name_h)), QtCore.Qt.AlignCenter, el)
        p.restore()

        bd_col = QtGui.QColor(_C["accent_cyan"]) if self._hover else QtGui.QColor(_C["border_default"])
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(bd_col, 1.8 if self._hover else 1.0))
        p.drawPath(clip)

    def _paint_pact_op_card(self, p):
        """盟约详情页「所属干员」卡片：配队页竖卡风格 + 阶数角标 + 全部所属盟约胶囊 + 自选干员高亮区分。"""
        w, h = self.width(), self.height()
        cl = is_closure()
        ur = is_ursus()
        acol = self._accent_color()
        is_diy = bool(self.meta.get("diy"))

        stripe_h = 4
        name_h = 23
        pact_h = 34
        strip_y = h - stripe_h - name_h
        pact_y = strip_y - pact_h
        art_h = max(44, pact_y)
        rad = 6.0 if cl else (2.0 if ur else 4.0)

        outer = QtCore.QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(outer, rad, rad)
        p.save()
        p.setClipPath(clip)

        bg_art = QtGui.QColor("#141632") if cl else QtGui.QColor(_C["bg_well"])
        p.fillRect(0, 0, w, h, bg_art)
        sc = self._get_cached_art(w, art_h)
        if sc is not None:
            p.drawPixmap((w - sc.width()) // 2, min(0, (art_h - sc.height()) // 3), sc)

        if self._hover:
            p.fillRect(0, 0, w, art_h, QtGui.QColor(255, 255, 255, 24))

        # 左上角阶数胶囊
        tier = int(self.meta.get("tier") or 1)
        roman = _TIER_ROMAN.get(tier, str(tier))
        pr = QtCore.QRectF(4.0, 4.0, 24.0, 18.0)
        p.setPen(QtGui.QPen(acol, 1.3))
        p.setBrush(QtGui.QColor(14, 16, 26, 226))
        p.drawRoundedRect(pr, 4.0, 4.0)
        p.setFont(pixel_font(11, bold=True, tracking=0.0))
        p.setPen(acol)
        p.drawText(pr, QtCore.Qt.AlignCenter, roman)

        # 右上角：自选干员显示醒目金色「自选」徽标；预设干员显示费用
        if is_diy:
            df = sans_font(9, bold=True)
            dw = QtGui.QFontMetrics(df).horizontalAdvance("自选") + 10
            dr = QtCore.QRectF(w - dw - 4.0, 4.0, float(dw), 18.0)
            p.setPen(QtGui.QPen(QtGui.QColor(_C["accent_amber"]), 1.2))
            p.setBrush(QtGui.QColor(46, 30, 8, 236))
            p.drawRoundedRect(dr, 4.0, 4.0)
            p.setFont(df)
            p.setPen(QtGui.QColor(_C["accent_amber"]))
            p.drawText(dr, QtCore.Qt.AlignCenter, "自选")
        else:
            price = self.meta.get("price")
            if price is not None:
                cr = QtCore.QRectF(w - 25.0, 4.0, 21.0, 18.0)
                p.setPen(QtGui.QPen(QtGui.QColor(_C["border_default"]), 1.0))
                p.setBrush(QtGui.QColor(14, 16, 26, 216))
                p.drawRoundedRect(cr, 8.0, 8.0)
                p.setFont(condensed_font(11, bold=True))
                p.setPen(QtGui.QColor(_C["accent_amber"]))
                p.drawText(cr, QtCore.Qt.AlignCenter, str(price))

        # 头像与盟约条之间柔和渐变
        grad = QtGui.QLinearGradient(0, pact_y - 10, 0, pact_y)
        grad.setColorAt(0.0, QtGui.QColor(0, 0, 0, 0))
        grad.setColorAt(1.0, QtGui.QColor(10, 12, 22, 165))
        p.fillRect(0, max(0, pact_y - 10), w, 10, grad)

        # 所属盟约条（图标 + 中文盟约名，支持 1~3 个盟约自动 1~2 行居中排布）
        p.fillRect(0, pact_y, w, pact_h, QtGui.QColor(14, 16, 28, 245))
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 24), 1.0))
        p.drawLine(0, pact_y, w, pact_y)

        pacts = list(self.meta.get("pacts") or ())
        pids = list(self.meta.get("pact_ids") or ())
        core_set = self.meta.get("core_set") or set()
        cur_pact = str(self.meta.get("cur_pact") or "")
        pf = sans_font(9, bold=True)
        pfm = QtGui.QFontMetrics(pf)
        pills = []
        for idx, pn in enumerate(pacts):
            pid = pids[idx] if idx < len(pids) else ""
            pm_p = self._assets.pact_pixmap(pid, size=10)
            tw = pfm.horizontalAdvance(pn)
            ico_w = 12 if pm_p is not None else 0
            pw_i = min(w - 8, ico_w + tw + 8)
            pills.append((pn, pm_p, pw_i))

        rows = []
        cur_row = []
        cur_w = 0
        max_rw = max(40, w - 6)
        for item in pills:
            gap_x = 3 if cur_row else 0
            if cur_row and (cur_w + gap_x + item[2] > max_rw):
                rows.append((cur_row, cur_w))
                cur_row = [item]
                cur_w = item[2]
            else:
                cur_row.append(item)
                cur_w += gap_x + item[2]
        if cur_row:
            rows.append((cur_row, cur_w))

        row_h = 14
        row_gap = 2
        tot_rh = len(rows) * row_h + max(0, len(rows) - 1) * row_gap
        ry = pact_y + (pact_h - tot_rh) / 2.0
        p.setFont(pf)
        for r_items, rw in rows:
            rx = (w - rw) / 2.0
            for pn, pm_p, pw_i in r_items:
                is_cur = (pn == cur_pact)
                is_c = pn in core_set
                col_txt = QtGui.QColor(_C["accent_amber"] if (is_cur or is_c) else _C["accent_cyan"])
                bg_pill = QtGui.QColor(
                    col_txt.red(), col_txt.green(), col_txt.blue(), 46 if is_cur else 24
                )
                bd_pill = QtGui.QColor(
                    col_txt.red(), col_txt.green(), col_txt.blue(), 190 if is_cur else 110
                )
                pr_rect = QtCore.QRectF(rx, ry, float(pw_i), float(row_h))
                p.setPen(QtGui.QPen(bd_pill, 0.9))
                p.setBrush(bg_pill)
                p.drawRoundedRect(pr_rect, 3.0, 3.0)
                tx = rx + 4.0
                if pm_p is not None:
                    p.drawPixmap(int(tx), int(ry + (row_h - pm_p.height()) / 2.0), pm_p)
                    tx += 12.0
                p.setPen(col_txt)
                el_p = pfm.elidedText(pn, QtCore.Qt.ElideRight, max(12, int(rx + pw_i - tx - 2)))
                p.drawText(
                    QtCore.QRectF(tx, ry, max(12.0, rx + pw_i - tx - 2.0), float(row_h)),
                    QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                    el_p,
                )
                rx += pw_i + 3.0
            ry += row_h + row_gap

        # 底部名牌 + 等阶色条
        if cl:
            p.fillRect(0, strip_y, w, name_h, QtGui.QColor(242, 244, 255, 240))
            name_col = QtGui.QColor(_C["card_name_fg"])
        else:
            p.fillRect(0, strip_y, w, name_h, QtGui.QColor(_C["bg_surface"]))
            name_col = QtGui.QColor(_C["text_bright"])
        p.fillRect(0, h - stripe_h, w, stripe_h, acol)

        title = str(self.meta.get("title") or self.item_id)
        nf = sans_font(12, bold=True)
        nfm = QtGui.QFontMetrics(nf)
        el = nfm.elidedText(title, QtCore.Qt.ElideRight, max(20, w - 8))
        p.setFont(nf)
        p.setPen(name_col)
        p.drawText(QtCore.QRectF(4.0, float(strip_y), w - 8.0, float(name_h)), QtCore.Qt.AlignCenter, el)
        p.restore()

        if self._hover:
            bd_col = QtGui.QColor(_C["accent_cyan"])
            bd_w = 1.9
        elif is_diy:
            bd_col = QtGui.QColor(_C["accent_amber"])
            bd_w = 1.3
        else:
            bd_col = QtGui.QColor(_C["border_default"])
            bd_w = 1.0
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(bd_col, bd_w))
        p.drawPath(clip)

    def _paint_strategy_card(self, p):
        """策略卡片（一行三列大字号大卡片）：左色条 + 发起人头像与下方 HP 胶囊 + 全宽放大标题/发起人/盟约 + 清晰效果区。"""
        w, h = self.width(), self.height()
        cl = is_closure()
        acol = self._accent_color()
        rad = 7.0 if cl else 5.0
        outer = QtCore.QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(outer, rad, rad)
        p.save()
        p.setClipPath(clip)

        bg = QtGui.QColor(_C["bg_surface_hover"] if self._hover else _C["bg_surface"])
        p.fillRect(0, 0, w, h, bg)
        p.fillRect(0, 0, 4, h, acol)

        # 左侧发起人头像槽 + 下方居中 HP 胶囊
        well = QtCore.QRectF(12.0, 12.0, 56.0, 56.0)
        p.setPen(QtGui.QPen(acol, 1.2))
        p.setBrush(QtGui.QColor(_C["bg_well"]))
        p.drawRoundedRect(well, 6.0, 6.0)
        pm = self._assets.strategy_pixmap(self.meta.get("icon") or "", size=52, radius=5)
        if pm is not None:
            p.drawPixmap(
                int(well.left() + (well.width() - pm.width()) / 2.0),
                int(well.top() + (well.height() - pm.height()) / 2.0),
                pm,
            )

        hp = int(self.meta.get("hp") or 0)
        hp_txt = "HP %d" % hp
        hf = condensed_font(12, bold=True)
        hr = QtCore.QRectF(12.0, 72.0, 56.0, 20.0)
        p.setPen(QtGui.QPen(QtGui.QColor("#F05A5A"), 1.1))
        p.setBrush(QtGui.QColor(_C["bg_well"]))
        p.drawRoundedRect(hr, 4.0, 4.0)
        p.setFont(hf)
        p.setPen(QtGui.QColor("#FF7A7A"))
        p.drawText(hr, QtCore.Qt.AlignCenter, hp_txt)

        x0 = 76.0
        avail = max(48.0, w - x0 - 10.0)

        # 策略名（放大至 16pt 加粗）
        tf = sans_font(16, bold=True)
        title = str(self.meta.get("title") or self.item_id)
        p.setFont(tf)
        p.setPen(QtGui.QColor(_C["text_bright"]))
        p.drawText(
            QtCore.QRectF(x0, 11.0, avail, 26.0),
            QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
            QtGui.QFontMetrics(tf).elidedText(title, QtCore.Qt.ElideRight, int(avail)),
        )

        # 发起人 + 分类（放大至 13pt 加粗）
        sf1 = sans_font(13, bold=True)
        sub = str(self.meta.get("sub1") or "")
        p.setFont(sf1)
        p.setPen(acol)
        p.drawText(
            QtCore.QRectF(x0, 40.0, avail, 22.0),
            QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
            QtGui.QFontMetrics(sf1).elidedText(sub, QtCore.Qt.ElideRight, int(avail)),
        )

        # 关联盟约 / 模式说明（放大至 12pt）
        sub2 = str(self.meta.get("sub2") or "")
        if sub2:
            sf2 = sans_font(12)
            p.setFont(sf2)
            p.setPen(QtGui.QColor(_C["text_dim"]))
            p.drawText(
                QtCore.QRectF(x0, 65.0, avail, 20.0),
                QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                QtGui.QFontMetrics(sf2).elidedText(sub2, QtCore.Qt.ElideRight, int(avail)),
            )

        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 20), 1.0))
        p.drawLine(12, 98, max(20, w - 12), 98)

        desc = str(self.meta.get("desc") or "").replace("\n", " ")
        if desc:
            p.setFont(sans_font(13))
            p.setPen(QtGui.QColor(_C["text_secondary"]))
            p.drawText(
                QtCore.QRectF(12.0, 104.0, w - 24.0, h - 112.0),
                QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop | QtCore.Qt.TextWordWrap,
                desc,
            )
        p.restore()

        bd_col = QtGui.QColor(_C["accent_cyan"]) if self._hover else QtGui.QColor(_C["border_default"])
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(bd_col, 1.8 if self._hover else 1.0))
        p.drawPath(clip)

    def _paint_map_card(self, p):
        """战场大图卡片：16:9 实拍图 + 概率角标 + 名称与特殊地形条（不显示地面/高台格数）。"""
        w, h = self.width(), self.height()
        cl = is_closure()
        acol = self._accent_color()
        rad = 7.0 if cl else 5.0
        sub = str(self.meta.get("sub") or "").strip()
        foot_h = 46 if sub else 38
        img_h = h - foot_h

        outer = QtCore.QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(outer, rad, rad)
        p.save()
        p.setClipPath(clip)

        p.fillRect(0, 0, w, h, QtGui.QColor(_C["bg_surface"]))
        pm = self._get_cached_art(w, img_h)
        if pm is not None:
            p.drawPixmap(0, 0, pm)
        if self._hover:
            p.fillRect(0, 0, w, img_h, QtGui.QColor(255, 255, 255, 22))

        badge = str(self.meta.get("badge") or "")
        if badge:
            bf = condensed_font(11, bold=True)
            bw = QtGui.QFontMetrics(bf).horizontalAdvance(badge) + 14
            br = QtCore.QRectF(w - bw - 6.0, 6.0, float(bw), 20.0)
            p.setPen(QtGui.QPen(acol, 1.2))
            p.setBrush(QtGui.QColor(14, 16, 26, 228))
            p.drawRoundedRect(br, 6.0, 6.0)
            p.setFont(bf)
            p.setPen(acol)
            p.drawText(br, QtCore.Qt.AlignCenter, badge)

        p.fillRect(0, img_h, w, h - img_h, QtGui.QColor(_C["bg_panel_alt"]))
        p.fillRect(0, h - 3, w, 3, acol)

        title = str(self.meta.get("title") or self.item_id)
        tf = sans_font(13, bold=True)
        p.setFont(tf)
        p.setPen(QtGui.QColor(_C["text_bright"]))
        if sub:
            p.drawText(QtCore.QRectF(10.0, float(img_h + 4), w - 20.0, 20.0),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                       QtGui.QFontMetrics(tf).elidedText(title, QtCore.Qt.ElideRight, max(40, w - 20)))
            sf = sans_font(11)
            p.setFont(sf)
            p.setPen(QtGui.QColor(_C["accent_amber"]))
            p.drawText(QtCore.QRectF(10.0, float(img_h + 23), w - 20.0, 18.0),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                       QtGui.QFontMetrics(sf).elidedText(sub, QtCore.Qt.ElideRight, max(40, w - 20)))
        else:
            p.drawText(QtCore.QRectF(10.0, float(img_h), w - 20.0, float(foot_h - 3)),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                       QtGui.QFontMetrics(tf).elidedText(title, QtCore.Qt.ElideRight, max(40, w - 20)))
        p.restore()

        bd_col = QtGui.QColor(_C["accent_cyan"]) if self._hover else QtGui.QColor(_C["border_default"])
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(bd_col, 1.8 if self._hover else 1.0))
        p.drawPath(clip)

    def _paint_pact_card(self, p):
        """盟约横卡（五列大卡）：左侧盟约图标/名称/核心次要徽标，右侧展示全部所属预设干员头像网格。"""
        w, h = self.width(), self.height()
        cl = is_closure()
        acol = self._accent_color()
        rad = 7.0 if cl else 5.0
        outer = QtCore.QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(outer, rad, rad)
        p.save()
        p.setClipPath(clip)

        bg = QtGui.QColor(_C["bg_surface_hover"] if self._hover else _C["bg_surface"])
        p.fillRect(0, 0, w, h, bg)
        p.fillRect(0, 0, 4, h, acol)

        # 左侧身份区（x = 6..74，垂直居中：图标 + 盟约名 + 核心/次要徽标）
        left_x = 6.0
        left_w = 68.0
        well_sz = 38.0
        well = QtCore.QRectF(left_x + (left_w - well_sz) / 2.0, 12.0, well_sz, well_sz)
        p.setPen(QtGui.QPen(QtGui.QColor(_C["border_subtle"]), 1.0))
        p.setBrush(QtGui.QColor(_C["bg_well"]))
        p.drawRoundedRect(well, 6.0, 6.0)
        pm = self._assets.pact_pixmap(self.meta.get("pact_id") or "", size=28)
        if pm is not None:
            p.drawPixmap(int(well.left() + (well.width() - pm.width()) / 2.0),
                         int(well.top() + (well.height() - pm.height()) / 2.0), pm)

        tf = sans_font(13, bold=True)
        p.setFont(tf)
        p.setPen(QtGui.QColor(_C["text_bright"]))
        p.drawText(
            QtCore.QRectF(left_x, 54.0, left_w, 22.0),
            QtCore.Qt.AlignCenter,
            QtGui.QFontMetrics(tf).elidedText(str(self.meta.get("title") or ""), QtCore.Qt.ElideRight, int(left_w)),
        )

        badge = "核心" if self.meta.get("core") else "次要"
        bf = condensed_font(10, bold=True)
        bw = QtGui.QFontMetrics(bf).horizontalAdvance(badge) + 12
        br = QtCore.QRectF(left_x + (left_w - bw) / 2.0, 80.0, float(bw), 18.0)
        p.setPen(QtGui.QPen(acol, 1.0))
        p.setBrush(QtGui.QColor(_C["bg_well"]))
        p.drawRoundedRect(br, 4.0, 4.0)
        p.setFont(bf)
        p.setPen(acol)
        p.drawText(br, QtCore.Qt.AlignCenter, badge)

        # 中间柔和分隔竖线
        div_x = 76
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 22), 1.0))
        p.drawLine(div_x, 10, div_x, h - 10)

        # 右侧预设干员头像网格（按可用宽高与干员数动态选取最大清晰头像尺寸）
        gx0 = div_x + 7
        gy0 = 9
        avail_w = max(24, w - gx0 - 8)
        avail_h = max(24, h - gy0 - 9)
        op_heads = list(self.meta.get("op_heads") or ())
        if op_heads:
            n_ops = len(op_heads)
            chosen_sz = 18
            chosen_gap = 2
            chosen_cols = max(1, (avail_w + 2) // 20)
            for cand_sz in (34, 30, 26, 24, 22, 20, 18):
                cand_gap = 3 if cand_sz >= 24 else 2
                cols = max(1, (avail_w + cand_gap) // (cand_sz + cand_gap))
                rows = max(1, (avail_h + cand_gap) // (cand_sz + cand_gap))
                if cols * rows >= n_ops:
                    chosen_sz, chosen_gap, chosen_cols = cand_sz, cand_gap, cols
                    break
            step = chosen_sz + chosen_gap
            max_rows = max(1, (avail_h + chosen_gap) // step)
            cap = chosen_cols * max_rows
            show_ops = op_heads[:cap]
            used_rows = (len(show_ops) + chosen_cols - 1) // chosen_cols
            tot_h = used_rows * chosen_sz + max(0, used_rows - 1) * chosen_gap
            oy = gy0 + max(0, (avail_h - tot_h) // 2)
            rad_i = 4 if chosen_sz >= 24 else 3
            for idx, (hd, tier) in enumerate(show_ops):
                rr, cc = divmod(idx, chosen_cols)
                ix = gx0 + cc * step
                iy = oy + rr * step
                op_pm = self._assets.op_pixmap(hd, size=chosen_sz, radius=rad_i)
                if op_pm is not None:
                    p.drawPixmap(ix, iy, op_pm)
                tcol = QtGui.QColor(TIER_COLORS.get(int(tier or 1), _C["border_default"]))
                tcol.setAlpha(185)
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(QtGui.QPen(tcol, 1.0))
                p.drawRoundedRect(QtCore.QRectF(ix + 0.5, iy + 0.5, chosen_sz - 1.0, chosen_sz - 1.0),
                                  float(rad_i), float(rad_i))
        else:
            p.setFont(sans_font(11))
            p.setPen(QtGui.QColor(_C["text_dim"]))
            p.drawText(QtCore.QRectF(float(gx0), float(gy0), float(avail_w), float(avail_h)),
                       QtCore.Qt.AlignCenter, "任意精锐干员")
        p.restore()

        bd_col = QtGui.QColor(_C["accent_cyan"]) if self._hover else QtGui.QColor(_C["border_default"])
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(bd_col, 1.8 if self._hover else 1.0))
        p.drawPath(clip)

    def _paint_type_card(self, p):
        """波次特性卡片（大字号精简版）：特性图标 + 放大标题/定位徽标 + 放大应对要点（不显示前半/后半组数）。"""
        w, h = self.width(), self.height()
        cl = is_closure()
        acol = self._accent_color()
        rad = 7.0 if cl else 5.0
        outer = QtCore.QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(outer, rad, rad)
        p.save()
        p.setClipPath(clip)

        bg = QtGui.QColor(_C["bg_surface_hover"] if self._hover else _C["bg_surface"])
        p.fillRect(0, 0, w, h, bg)
        p.fillRect(0, 0, 4, h, acol)

        well = QtCore.QRectF(12.0, 12.0, 46.0, 46.0)
        p.setPen(QtGui.QPen(QtGui.QColor(_C["border_subtle"]), 1.0))
        p.setBrush(QtGui.QColor(_C["bg_well"]))
        p.drawRoundedRect(well, 6.0, 6.0)
        pm = self._assets.type_pixmap(self.item_id, size=34)
        if pm is not None:
            p.drawPixmap(int(well.left() + (well.width() - pm.width()) / 2.0),
                         int(well.top() + (well.height() - pm.height()) / 2.0), pm)

        x0 = 68.0
        avail = max(40.0, w - x0 - 10.0)
        short = str(self.meta.get("short") or "")
        bw = 0
        if short:
            bf = sans_font(12, bold=True)
            bw = QtGui.QFontMetrics(bf).horizontalAdvance(short) + 14
            br = QtCore.QRectF(w - bw - 10.0, 22.0, float(bw), 24.0)
            p.setPen(QtGui.QPen(acol, 1.1))
            p.setBrush(QtGui.QColor(_C["bg_well"]))
            p.drawRoundedRect(br, 5.0, 5.0)
            p.setFont(bf)
            p.setPen(acol)
            p.drawText(br, QtCore.Qt.AlignCenter, short)

        tf = sans_font(17, bold=True)
        p.setFont(tf)
        p.setPen(QtGui.QColor(_C["text_bright"]))
        p.drawText(QtCore.QRectF(x0, 14.0, max(24.0, avail - bw - 8.0), 40.0),
                   QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, str(self.meta.get("title") or self.item_id))

        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 20), 1.0))
        p.drawLine(14, 65, max(20, w - 14), 65)

        tip = str(self.meta.get("tip") or "")
        if tip:
            p.setFont(sans_font(13))
            p.setPen(QtGui.QColor(_C["text_secondary"]))
            p.drawText(QtCore.QRectF(14.0, 72.0, w - 26.0, h - 80.0),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop | QtCore.Qt.TextWordWrap, tip)
        p.restore()

        bd_col = QtGui.QColor(_C["accent_cyan"]) if self._hover else QtGui.QColor(_C["border_default"])
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(bd_col, 1.8 if self._hover else 1.0))
        p.drawPath(clip)


# ---------------------------------------------------------------- 图鉴主面板
class EncyclopediaPanel(QtWidgets.QWidget):
    """「图鉴」主工作区：顶部 6 子图鉴切换 + 左筛选栏 + 右卡片网格（点击直接进入全宽详情页）。"""

    SUBTABS = (
        ("diy", "自选干员", "自选干员图鉴", "CUSTOM 6★", "查看全部 67 名自选 6★ 干员盟约、技能天赋与模组详情（配队统一按五阶）"),
        ("strategies", "策略", "策略图鉴", "STRATEGIES", "查看全部 61 套开局策略初始生命、效果、盟约联动与 PRTS 机制备注"),
        ("enemies", "敌人", "敌人图鉴", "HOSTILES", "查看全部首领（含 R15 隐秘核心与伴生单位）、悬赏敌人及波次敌人完整档案（终极模拟基准）"),
        ("maps", "地图", "地图图鉴", "BATTLEFIELDS", "查看全部战场实拍预览、地形格数、出图概率与特殊地形规则"),
        ("pacts", "盟约", "盟约图鉴", "COVENANTS", "查看全部核心与次要盟约分级效果及所属干员（含自选干员）卡片一览"),
        ("types", "波次特性", "波次特性", "WAVE TRAITS", "查看 9 大敌军特性应对要点与波次怪组"),
    )

    _FILTERED_SUBTABS = frozenset(("diy", "strategies", "enemies"))

    # (min_col_w, max_col_w, card_h, gap, fixed_cols)
    _GRID_SPECS = {
        "diy": (92, 106, 118, 8, 0),
        "strategies": (176, 9999, 212, 10, 3),
        "enemies": (100, 114, 120, 8, 0),
        "maps": (228, 276, 166, 10, 0),
        "pacts": (156, 9999, 114, 8, 5),
        "types": (264, 340, 168, 10, 0),
    }

    def __init__(self, planner, parent=None):
        super().__init__(parent if parent is not None else planner)
        self._planner = planner
        self.setObjectName("encPanel")
        self._theme_dirty = False
        self._subtab = "diy"
        self._filter_collapsed = False
        self._query = ""
        self._current_detail = None     # (subtab, item_id) or None when in gallery view
        self._history = []              # 跨图鉴详情浏览返回栈 [(subtab, item_id), ...]
        self._squad_btn = None
        self._squad_btn_target = ""
        self._detail_flow_boxes = []
        self._card_pools = {k: {} for k, *_ in self.SUBTABS}
        self._sub_scrolls = {}
        self._sub_boxes = {}
        self._sub_shown_cards = {k: [] for k, *_ in self.SUBTABS}
        self._sub_shown_order = {k: [] for k, *_ in self.SUBTABS}
        self._sub_built = set()
        self._sub_filter_sig = {}
        self._sub_counts = {}
        self._shown_cards = []
        self._shown_order = []

        # 各需要筛选的子图鉴筛选状态（地图 / 盟约 / 波次特性不设左侧筛选栏）
        self._f_diy_pacts = set()
        self._f_diy_profs = set()
        self._f_st_cat = "all"
        self._f_st_pacts = set()
        self._f_en_role = "all"
        self._f_en_coins = set()
        self._f_en_types = set()

        obs = getattr(planner, "obs_panel", None)
        obs_icons = getattr(obs, "_icons", None) if obs is not None else None
        self._engine = getattr(obs, "engine", None) if obs is not None else None
        self._assets = _EncAssetBank(obs_icons=obs_icons)

        # 冷启动后台预热状态（不拖慢主窗口启动，启动后在后台解码图片 + 空闲分片预构建隐藏子图鉴）
        self._prewarm_started = False
        self._prewarm_done = False
        self._prewarm_stop = threading.Event()
        self._prewarm_thread = None
        self._prewarm_bg_done = False
        self._prewarm_bg_ready = set()
        self._prewarm_polished_chrome = False
        self._prewarm_timer = None
        self._prewarm_build_tabs = []
        self._prewarm_build_cur = None      # (st, entries, idx)
        self._prewarm_render_tabs = []      # 尚未入队首屏渲染的子图鉴
        self._prewarm_render_queue = []     # [(st, card), ...]

        self._build_catalog_indices()
        self._build_ui()
        self._apply_style()
        self.set_subtab("diy")
        self.destroyed.connect(self.stop_background_prewarm)

    # ------------------------------------------------------------------ 索引构建
    def _build_catalog_indices(self):
        core = self._planner.core
        self._enemy_info = observatory._load_enemy_info_raw()
        self._enemy_waves = observatory._load_enemy_waves_raw()
        ed_raw = _load_json_safe("enemy-details.json")
        self._enemy_details = dict(ed_raw.get("enemies") or {})
        st_raw = _load_json_safe("strategies.json")
        self._strategies_list = sorted(
            list(st_raw.get("strategies") or ()),
            key=lambda s: (int(s.get("sort") or 999), str(s.get("name") or "")),
        )
        self._strategies_by_id = {str(s.get("id") or ""): s for s in self._strategies_list if s.get("id")}
        self._strategies_by_name = {str(s.get("name") or ""): s["id"] for s in self._strategies_list if s.get("id")}

        self._core_pact_names = {p["name"] for p in (core.data.get("pacts") or ()) if p.get("core")}
        self._pact_preset_ops = {}
        self._pact_diy_ops = {}
        self._pact_ops = {}
        for on, od in core.ops.items():
            is_diy = bool(od.get("diy"))
            for pn in (od.get("pacts") or ()):
                self._pact_ops.setdefault(pn, []).append(on)
                if is_diy:
                    self._pact_diy_ops.setdefault(pn, []).append(on)
                else:
                    self._pact_preset_ops.setdefault(pn, []).append(on)
        for d_map in (self._pact_preset_ops, self._pact_diy_ops, self._pact_ops):
            for pn in d_map:
                d_map[pn].sort(key=lambda n: (int(core.ops[n].get("tier") or 0), n))

        eng = self._engine
        r15_names = {b["name"] for b in (getattr(eng, "r15_bosses", None) or ())}
        enemies_map = {}
        name_to_cid = {}
        key_to_cid = {}

        def _reg(cid, rec):
            enemies_map[cid] = rec
            if rec.get("name"):
                name_to_cid.setdefault(rec["name"], cid)
            if rec.get("key"):
                key_to_cid.setdefault(rec["key"], cid)

        for b in (self._enemy_info.get("bosses") or ()):
            bid = str(b.get("id") or "").strip()
            bnm = str(b.get("name") or "").strip()
            if not bnm:
                continue
            cid = "boss:" + (bid or bnm)
            is_r15 = (bnm in r15_names) or bool(b.get("secret_abilities"))
            _reg(cid, {
                "cid": cid, "cat": "boss", "is_r15": is_r15,
                "key": str(b.get("icon") or bid), "name": bnm,
                "boss": b, "summon": None, "parent_boss": "", "bounty": None,
                "roles": set(["boss"]), "types": set(),
            })

        for b in (self._enemy_info.get("bosses") or ()):
            bnm = str(b.get("name") or "").strip()
            for sm in (b.get("summons") or ()):
                sid = str(sm.get("id") or "").strip()
                snm = str(sm.get("name") or "").strip()
                if not snm or snm in name_to_cid:
                    continue
                cid = "summon:" + (sid or snm)
                _reg(cid, {
                    "cid": cid, "cat": "summon", "is_r15": False,
                    "key": str(sm.get("icon") or sid), "name": snm,
                    "boss": None, "summon": sm, "parent_boss": bnm, "bounty": None,
                    "roles": set(["fixed"]), "types": set(),
                })

        role_code_map = {"S": "special", "E": "elite", "N": "normal"}
        for grp in (self._enemy_waves.get("groups") or ()):
            et = str(grp.get("enemy_type") or "")
            slots = grp.get("slots") or {}
            skeys = grp.get("slot_keys") or {}
            for sc in ("S", "E", "N"):
                enm = str(slots.get(sc) or "").strip()
                ek = str(skeys.get(sc) or "").strip()
                if not enm:
                    continue
                cid = key_to_cid.get(ek) or name_to_cid.get(enm)
                if cid and cid in enemies_map:
                    rec = enemies_map[cid]
                    rec["roles"].add(role_code_map[sc])
                    if et:
                        rec["types"].add(et)
                    if not rec["key"] and ek:
                        rec["key"] = ek
                else:
                    cid = "wave:" + (ek or enm)
                    _reg(cid, {
                        "cid": cid, "cat": "wave", "is_r15": False,
                        "key": ek, "name": enm,
                        "boss": None, "summon": None, "parent_boss": "", "bounty": None,
                        "roles": set([role_code_map[sc]]), "types": set([et]) if et else set(),
                    })

        fixed_names = []
        for lst in (self._enemy_waves.get("fixed_round_enemies") or {}).values():
            fixed_names.extend(lst or ())
        for _rnd, bmap in (self._enemy_waves.get("endgame_fixed_by_boss") or {}).items():
            if isinstance(bmap, dict):
                for lst in bmap.values():
                    fixed_names.extend(lst or ())
        rev_en = {}
        if eng is not None:
            for ek, enm in (eng.enemy_names or {}).items():
                rev_en.setdefault(str(enm), str(ek))
        for fnm in fixed_names:
            fnm = str(fnm or "").strip()
            if not fnm or fnm in name_to_cid:
                continue
            ek = rev_en.get(fnm, "")
            cid = "fixed:" + (ek or fnm)
            _reg(cid, {
                "cid": cid, "cat": "fixed", "is_r15": False,
                "key": ek, "name": fnm,
                "boss": None, "summon": None, "parent_boss": "", "bounty": None,
                "roles": set(["fixed"]), "types": set(),
            })

        # 合并悬赏敌人（110 名：机变阶段悬赏轮选 + 鸭爵策略替换）
        for bt in (self._enemy_info.get("bounties") or ()):
            bid = str(bt.get("id") or "").strip()
            bnm = str(bt.get("name") or "").strip()
            if not bid and not bnm:
                continue
            bcats = {c.get("category") for c in (bt.get("contracts") or ()) if c.get("category")}
            cid = key_to_cid.get(bid) or name_to_cid.get(bnm)
            if cid and cid in enemies_map:
                rec = enemies_map[cid]
                rec["roles"].add("bounty")
                rec["bounty"] = bt
                if not rec["key"] and bid:
                    rec["key"] = bid
                if bcats:
                    rec["types"].update(bcats)
            else:
                cid = "bounty:" + (bid or bnm)
                _reg(cid, {
                    "cid": cid, "cat": "bounty", "is_r15": False,
                    "key": str(bt.get("icon") or bid), "name": bnm or bid,
                    "boss": None, "summon": None, "parent_boss": "", "bounty": bt,
                    "roles": set(["bounty"]), "types": set(bcats),
                })

        # 补充每个敌人的空中/地面属性与详细档案引用
        for rec in enemies_map.values():
            ek = rec.get("key") or ""
            ed = self._enemy_details.get(ek) or (self._enemy_details.get(ek[:-2]) if ek.endswith("_2") else None) or {}
            attrs = {}
            if eng is not None and ek:
                attrs = eng.enemy_attrs.get(ek) or (eng.enemy_attrs.get(ek[:-2]) if ek.endswith("_2") else {}) or {}
            rec["fly"] = bool(attrs.get("fly", ed.get("fly", False)))
            rec["detail"] = ed

        cat_rank = {"boss": 0, "wave": 1, "bounty": 2, "summon": 3, "fixed": 4}
        self._enemies_list = sorted(
            enemies_map.values(),
            key=lambda r: (
                cat_rank.get(r["cat"], 9),
                0 if r.get("is_r15") else 1,
                0 if "special" in r["roles"] else (1 if "elite" in r["roles"] else 2),
                -int((r.get("bounty") or {}).get("max_coin") or 0),
                r["name"],
            ),
        )
        self._enemies_by_cid = enemies_map
        self._enemy_name_to_cid = name_to_cid
        self._enemy_key_to_cid = key_to_cid

        self._maps_list = list(self._enemy_info.get("maps") or ())
        self._maps_by_id = {observatory._stage_short(m.get("id")): m for m in self._maps_list}
        self._types_list = list(self._enemy_info.get("enemy_types") or ())
        self._types_by_name = {t["name"]: t for t in self._types_list if t.get("name")}
        self._type_groups = {}
        for grp in (self._enemy_waves.get("groups") or ()):
            et = str(grp.get("enemy_type") or "")
            hf = str(grp.get("half") or "first")
            self._type_groups.setdefault((et, hf), []).append(grp)
        for k in self._type_groups:
            self._type_groups[k].sort(key=lambda g: int(g.get("group_index") or 0))
        self._type_has_air = {}
        for t in self._types_list:
            nm = t["name"]
            gs = list(self._type_groups.get((nm, "first")) or ()) + list(self._type_groups.get((nm, "second")) or ())
            self._type_has_air[nm] = any("空" in str(g.get("terrain") or "") for g in gs)

    # ------------------------------------------------------------------ UI 搭建
    def _group_heading(self, text):
        lbl = QtWidgets.QLabel(text.upper())
        lbl.setObjectName("groupLabel")
        lbl.setFont(sans_font(12, bold=True))
        return lbl

    def _mini_btn(self, text, danger=False):
        b = QtWidgets.QToolButton()
        b.setObjectName("miniDanger" if danger else "mini")
        b.setText(text)
        b.setCursor(QtCore.Qt.PointingHandCursor)
        b.setFixedHeight(27)
        return b

    def _build_ui(self):
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        # ---- 顶栏：6 大子图鉴页签 + 搜索框
        top = QtWidgets.QHBoxLayout()
        top.setSpacing(6)
        self._sub_group = QtWidgets.QButtonGroup(self)
        self._sub_group.setExclusive(True)
        self._sub_btns = {}
        for key, label, _cn, _en, tip in self.SUBTABS:
            b = SkewFilterButton(label, center_text=True, folder_tab=True)
            b.setFixedHeight(34)
            b.setMinimumWidth(58 if len(label) >= 4 else 44)
            b.setMaximumWidth(96 if len(label) >= 4 else 76)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, k=key: self.set_subtab(k))
            self._sub_group.addButton(b)
            self._sub_btns[key] = b
            top.addWidget(b, 1)
        top.addStretch(1)
        self.edit_search = QtWidgets.QLineEdit()
        self.edit_search.setObjectName("encSearch")
        self.edit_search.setPlaceholderText("搜索当前图鉴（支持干员拼音/别名、策略/敌人名）")
        self.edit_search.setFixedHeight(32)
        self.edit_search.setMinimumWidth(90)
        self.edit_search.setMaximumWidth(320)
        self.edit_search.setClearButtonEnabled(True)
        self.edit_search.textChanged.connect(self._on_search_changed)
        top.addWidget(self.edit_search, 2)
        root.addLayout(top)

        # ---- 主体：左侧筛选栏（仅自选干员/策略/敌人显示，可向左收起） + 右侧展示/详情区
        body = QtWidgets.QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(SPACE + 4)

        self._filter_panel = self._build_filter_panel()
        self._filter_rail = CollapsedSideRail("筛选", side="left", tooltip="点击展开图鉴筛选栏")
        self._filter_rail.clicked.connect(lambda: self.set_filter_collapsed(False))
        self._filter_rail.hide()
        self._content_panel = self._build_content_panel()
        body.addWidget(self._filter_panel, 0)
        body.addWidget(self._filter_rail, 0)
        body.addWidget(self._content_panel, 1)
        root.addLayout(body, 1)

    def _build_filter_panel(self):
        panel = ZoneSurface(watermark="FILTER", wm_align="tl", bg_rgba=(12, 14, 19, 175))
        panel.setObjectName("panel")
        panel.setFixedWidth(268)
        v = QtWidgets.QVBoxLayout(panel)
        v.setContentsMargins(SPACE + 2, 4, SPACE + 4, SPACE + 3)
        v.setSpacing(6)
        self._lay_f_v = v

        hdr_row = QtWidgets.QHBoxLayout()
        hdr_row.setSpacing(4)
        self._hdr_filters = ZoneHeader("筛选", "FILTERS")
        hdr_row.addWidget(self._hdr_filters)
        hdr_row.addStretch(1)
        self.btn_collapse_filter = SidebarCollapseButton("left", "向左收起筛选栏")
        self.btn_collapse_filter.clicked.connect(lambda: self.set_filter_collapsed(True))
        hdr_row.addWidget(self.btn_collapse_filter, 0, QtCore.Qt.AlignVCenter)
        self.btn_reset_filters = None
        self._lay_f_hdr = hdr_row
        v.addLayout(hdr_row)

        fscroll = QtWidgets.QScrollArea()
        fscroll.setWidgetResizable(True)
        fscroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        fscroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self._filter_stack = QtWidgets.QStackedWidget()
        self._filter_stack.setObjectName("encFilterBody")
        self._filter_page_idx = {}

        for key, builder in (
            ("diy", self._build_filter_diy),
            ("strategies", self._build_filter_strategies),
            ("enemies", self._build_filter_enemies),
        ):
            self._filter_page_idx[key] = self._filter_stack.addWidget(builder())

        fscroll.setWidget(self._filter_stack)
        v.addWidget(fscroll, 1)
        return panel

    def _make_filter_page(self):
        pg = QtWidgets.QWidget()
        pg.setObjectName("encFilterPage")
        fv = QtWidgets.QVBoxLayout(pg)
        fv.setContentsMargins(0, 2, 2, 6)
        fv.setSpacing(7)
        return pg, fv

    def _build_filter_diy(self):
        pg, fv = self._make_filter_page()
        # 所属盟约（10 核心盟约 + 协防干员）
        r2 = QtWidgets.QHBoxLayout()
        r2.addWidget(self._group_heading("PACT"))
        r2.addStretch(1)
        bp = self._mini_btn("清除")
        bp.clicked.connect(self._clear_diy_pacts)
        r2.addWidget(bp)
        fv.addLayout(r2)
        pg_grid = QtWidgets.QGridLayout()
        pg_grid.setContentsMargins(0, 0, 0, 0)
        pg_grid.setSpacing(4)
        self._diy_pact_chips = {}
        diy_pacts = list(self._planner._pacts_core)
        for p in self._planner._pacts_extra:
            if p["name"] == "协防干员":
                diy_pacts.append(p)
                break
        for idx, p in enumerate(diy_pacts):
            b = SkewFilterButton(p["name"], icon_path=self._assets.pact_path(p.get("id")), core=bool(p.get("core")))
            b.setFixedHeight(30)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.toggled.connect(lambda c, n=p["name"]: self._on_diy_pact(n, c))
            self._diy_pact_chips[p["name"]] = b
            pg_grid.addWidget(b, idx // 2, idx % 2)
        fv.addLayout(pg_grid)

        # 职业
        r3 = QtWidgets.QHBoxLayout()
        r3.addWidget(self._group_heading("CLASS"))
        r3.addStretch(1)
        bpr = self._mini_btn("清除")
        bpr.clicked.connect(self._clear_diy_profs)
        r3.addWidget(bpr)
        fv.addLayout(r3)
        cg = QtWidgets.QGridLayout()
        cg.setContentsMargins(0, 0, 0, 0)
        cg.setSpacing(4)
        self._diy_prof_chips = {}
        for idx, pr in enumerate(_PROFS):
            b = SkewFilterButton(pr, center_text=True)
            b.setFixedHeight(29)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.toggled.connect(lambda c, x=pr: self._on_diy_prof(x, c))
            self._diy_prof_chips[pr] = b
            cg.addWidget(b, idx // 2, idx % 2)
        fv.addLayout(cg)
        fv.addStretch(1)
        return pg

    def _build_filter_strategies(self):
        pg, fv = self._make_filter_page()
        fv.addWidget(self._group_heading("CATEGORY"))
        cg = QtWidgets.QGridLayout()
        cg.setContentsMargins(0, 0, 0, 0)
        cg.setSpacing(4)
        self._st_cat_grp = QtWidgets.QButtonGroup(pg)
        self._st_cat_grp.setExclusive(True)
        self._st_cat_chips = {}
        for idx, (k, lb) in enumerate((("all", "全部"), ("general", "泛用型"), ("bond", "盟约型"))):
            b = SkewFilterButton(lb, center_text=True)
            b.setFixedHeight(31)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.setChecked(k == "all")
            b.clicked.connect(lambda _=False, x=k: self._on_st_cat(x))
            self._st_cat_grp.addButton(b)
            self._st_cat_chips[k] = b
            cg.addWidget(b, 0, idx)
        fv.addLayout(cg)

        r3 = QtWidgets.QHBoxLayout()
        r3.addWidget(self._group_heading("CORE PACT"))
        r3.addStretch(1)
        bp = self._mini_btn("清除")
        bp.clicked.connect(self._clear_st_pacts)
        r3.addWidget(bp)
        fv.addLayout(r3)
        pg_grid = QtWidgets.QGridLayout()
        pg_grid.setContentsMargins(0, 0, 0, 0)
        pg_grid.setSpacing(4)
        self._st_pact_chips = {}
        for idx, p in enumerate(self._planner._pacts_core):
            b = SkewFilterButton(p["name"], icon_path=self._assets.pact_path(p.get("id")), core=True)
            b.setFixedHeight(30)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.toggled.connect(lambda c, n=p["name"]: self._on_st_pact(n, c))
            self._st_pact_chips[p["name"]] = b
            pg_grid.addWidget(b, idx // 2, idx % 2)
        fv.addLayout(pg_grid)
        fv.addStretch(1)
        return pg

    def _build_filter_enemies(self):
        pg, fv = self._make_filter_page()
        fv.addWidget(self._group_heading("ROLE"))
        rg = QtWidgets.QGridLayout()
        rg.setContentsMargins(0, 0, 0, 0)
        rg.setSpacing(4)
        self._en_role_grp = QtWidgets.QButtonGroup(pg)
        self._en_role_grp.setExclusive(True)
        self._en_role_chips = {}
        roles = (
            ("all", "全部", "显示全部敌人"),
            ("boss", "首领", "全部 10 位首领（均可在 R14 首领回合登场）"),
            ("r15", "含隐秘形态", "既可在 R14 登场、也可在 R15 隐秘核心以强化形态登场的 6 位假想敌（同局可重复遭遇）"),
            ("bounty", "悬赏敌人", "机变阶段悬赏轮选与鸭爵策略替换的 110 名悬赏敌人（击倒获得 0~5 资金）"),
            ("special", "特训怪", "特训波次槽位敌人"),
            ("elite", "精英怪", "精英波次槽位敌人"),
            ("normal", "普通怪", "普通波次槽位敌人"),
            ("fixed", "伴生/固定", "首领伴生召唤单位与回合固定敌军"),
        )
        for idx, (k, lb, tip) in enumerate(roles):
            b = SkewFilterButton(lb, center_text=True)
            b.setFixedHeight(30)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.setToolTip(tip)
            b.setChecked(k == "all")
            b.clicked.connect(lambda _=False, x=k: self._on_en_role(x))
            self._en_role_grp.addButton(b)
            self._en_role_chips[k] = b
            rg.addWidget(b, idx // 2, idx % 2)
        fv.addLayout(rg)

        # 悬赏金额筛选区（仅 ROLE == 悬赏敌人 时显示）
        self._en_coin_box = QtWidgets.QWidget()
        self._en_coin_box.setObjectName("encFilterPage")
        cb_lay = QtWidgets.QVBoxLayout(self._en_coin_box)
        cb_lay.setContentsMargins(0, 2, 0, 2)
        cb_lay.setSpacing(5)
        ch = QtWidgets.QHBoxLayout()
        ch.addWidget(self._group_heading("BOUNTY // 悬赏金额"))
        ch.addStretch(1)
        bc = self._mini_btn("清除")
        bc.clicked.connect(self._clear_en_coins)
        ch.addWidget(bc)
        cb_lay.addLayout(ch)
        cg = QtWidgets.QGridLayout()
        cg.setContentsMargins(0, 0, 0, 0)
        cg.setSpacing(4)
        self._en_coin_chips = {}
        avail_coins = sorted({
            int(ct.get("coin") or 0)
            for bt in (self._enemy_info.get("bounties") or ())
            for ct in (bt.get("contracts") or ())
        }) or [0, 1, 2, 3, 4, 5]
        for idx, coin in enumerate(avail_coins):
            b = SkewFilterButton("%d 资金" % coin, center_text=True)
            b.setFixedHeight(29)
            b.setToolTip("筛选击倒赏金为 %d 资金的悬赏敌人" % coin)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.toggled.connect(lambda on, c=coin: self._on_en_coin(c, on))
            self._en_coin_chips[coin] = b
            cg.addWidget(b, idx // 3, idx % 3)
        cb_lay.addLayout(cg)
        self._en_coin_box.setVisible(False)
        fv.addWidget(self._en_coin_box)

        th = QtWidgets.QHBoxLayout()
        th.addWidget(self._group_heading("WAVE TRAIT"))
        th.addStretch(1)
        bt = self._mini_btn("清除")
        bt.clicked.connect(self._clear_en_types)
        th.addWidget(bt)
        fv.addLayout(th)
        tg = QtWidgets.QGridLayout()
        tg.setContentsMargins(0, 0, 0, 0)
        tg.setSpacing(4)
        self._en_type_chips = {}
        for idx, t in enumerate(self._types_list):
            tn = t["name"]
            b = SkewFilterButton(tn, icon_path=self._assets.type_path(tn))
            b.setFixedHeight(30)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.toggled.connect(lambda c, x=tn: self._on_en_type(x, c))
            self._en_type_chips[tn] = b
            tg.addWidget(b, idx // 2, idx % 2)
        fv.addLayout(tg)
        fv.addStretch(1)
        return pg

    def _build_content_panel(self):
        panel = ZoneSurface(watermark="ARCHIVE", wm_align="tr", bg_rgba=(13, 16, 22, 130), left_divider=True)
        panel.setObjectName("panel")
        v = QtWidgets.QVBoxLayout(panel)
        v.setContentsMargins(SPACE + 4, 4, SPACE + 4, SPACE + 3)
        v.setSpacing(6)
        self._lay_c_v = v

        self._right_stack = QtWidgets.QStackedWidget()
        self._right_stack.setStyleSheet("QStackedWidget { background: transparent; }")

        # ---- Page 0: 卡片网格展示页（6 子图鉴独立 QScrollArea+_EncFlowBox，切换 O(1) 零拆装）
        gpage = QtWidgets.QWidget()
        gpage.setObjectName("encGalleryHost")
        gv = QtWidgets.QVBoxLayout(gpage)
        gv.setContentsMargins(0, 0, 0, 0)
        gv.setSpacing(6)

        gh = QtWidgets.QHBoxLayout()
        gh.setSpacing(SPACE)
        self._hdr_gallery = ZoneHeader("自选干员图鉴", "CUSTOM 6★")
        self._lbl_result = QtWidgets.QLabel("")
        self._lbl_result.setObjectName("encDim")
        self._lbl_result.setFont(condensed_font(12))
        gh.addWidget(self._hdr_gallery)
        gh.addStretch(1)
        gh.addWidget(self._lbl_result, 0, QtCore.Qt.AlignVCenter)
        self._lay_g_hdr = gh
        gv.addLayout(gh)

        self._gallery_stack = QtWidgets.QStackedWidget()
        self._gallery_stack.setStyleSheet("QStackedWidget { background: transparent; }")
        self._gallery_page_idx = {}
        for key, *_ in self.SUBTABS:
            min_w, max_w, _card_h, gap, fcols = self._GRID_SPECS[key]
            sc = QtWidgets.QScrollArea()
            sc.setWidgetResizable(True)
            sc.setFrameShape(QtWidgets.QFrame.NoFrame)
            sc.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
            box = _EncFlowBox(min_col_w=min_w, max_col_w=max_w, gap=gap, fixed_cols=fcols)
            sc.setWidget(box)
            self._sub_scrolls[key] = sc
            self._sub_boxes[key] = box
            self._gallery_page_idx[key] = self._gallery_stack.addWidget(sc)
        self._grid_scroll = self._sub_scrolls["diy"]
        self._grid_box = self._sub_boxes["diy"]
        gv.addWidget(self._gallery_stack, 1)

        self._empty_lbl = QtWidgets.QLabel("没有符合条件的图鉴条目")
        self._empty_lbl.setObjectName("encDim")
        self._empty_lbl.setFont(sans_font(13))
        self._empty_lbl.setAlignment(QtCore.Qt.AlignCenter)
        self._empty_lbl.hide()
        gv.addWidget(self._empty_lbl)
        self._right_stack.addWidget(gpage)

        # ---- Page 1: 全宽详情档案页
        dpage = QtWidgets.QWidget()
        dpage.setObjectName("encGalleryHost")
        dv = QtWidgets.QVBoxLayout(dpage)
        dv.setContentsMargins(0, 0, 0, 0)
        dv.setSpacing(6)

        dh = QtWidgets.QHBoxLayout()
        dh.setSpacing(8)
        self.btn_back = QtWidgets.QPushButton("← 返回")
        self.btn_back.setObjectName("encBackBtn")
        self.btn_back.setFixedHeight(30)
        self.btn_back.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_back.clicked.connect(self.go_back)
        self.btn_to_grid = QtWidgets.QPushButton("回到网格")
        self.btn_to_grid.setObjectName("encBackBtn")
        self.btn_to_grid.setFixedHeight(30)
        self.btn_to_grid.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_to_grid.clicked.connect(self.show_gallery)
        self.btn_to_grid.hide()
        self._hdr_detail = ZoneHeader("详情档案", "DOSSIER")
        dh.addWidget(self.btn_back, 0, QtCore.Qt.AlignVCenter)
        dh.addWidget(self.btn_to_grid, 0, QtCore.Qt.AlignVCenter)
        dh.addWidget(self._hdr_detail, 0, QtCore.Qt.AlignVCenter)
        dh.addStretch(1)
        self._lay_d_hdr = dh
        dv.addLayout(dh)

        self._detail_scroll = QtWidgets.QScrollArea()
        self._detail_scroll.setWidgetResizable(True)
        self._detail_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self._detail_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self._detail_host = QtWidgets.QWidget()
        self._detail_host.setObjectName("encDetailHost")
        self._detail_lay = QtWidgets.QVBoxLayout(self._detail_host)
        self._detail_lay.setContentsMargins(4, 4, 8, 14)
        self._detail_lay.setSpacing(10)
        self._detail_scroll.setWidget(self._detail_host)
        dv.addWidget(self._detail_scroll, 1)
        self._right_stack.addWidget(dpage)

        v.addWidget(self._right_stack, 1)
        return panel

    def set_filter_width(self, w):
        w = int(w)
        if getattr(self, "_filter_panel", None) is not None:
            self._filter_panel.setFixedWidth(w)
        if getattr(self, "_hdr_filters", None) is not None:
            self._hdr_filters.lbl_en.setVisible(w >= 228)

    def set_filter_collapsed(self, collapsed):
        """向左收起 / 展开图鉴左侧筛选栏（默认展开，不会默认收起）。"""
        on = bool(collapsed)
        if self._filter_collapsed == on:
            return
        self._filter_collapsed = on
        self._apply_subtab_layout_chrome(self._subtab)
        self.sync_after_layout_change()

    def sync_after_layout_change(self):
        """侧栏展开/收起后刷新当前图鉴网格与详情流式布局。"""
        if getattr(self, "_grid_box", None) is not None:
            QtCore.QTimer.singleShot(0, self._grid_box.sync_height)
        if getattr(self, "_detail_flow_boxes", None):
            QtCore.QTimer.singleShot(0, self._sync_detail_flows)

    # ------------------------------------------------------------------ 筛选回调
    def _on_search_changed(self, txt):
        self._query = (txt or "").strip()
        self._show_gallery_and_rebuild()

    def _on_diy_pact(self, name, on):
        (self._f_diy_pacts.add if on else self._f_diy_pacts.discard)(name)
        self._show_gallery_and_rebuild()

    def _clear_diy_pacts(self):
        self._f_diy_pacts.clear()
        for b in self._diy_pact_chips.values():
            b.blockSignals(True)
            b.setChecked(False)
            b.blockSignals(False)
        self._show_gallery_and_rebuild()

    def _on_diy_prof(self, prof, on):
        (self._f_diy_profs.add if on else self._f_diy_profs.discard)(prof)
        self._show_gallery_and_rebuild()

    def _clear_diy_profs(self):
        self._f_diy_profs.clear()
        for b in self._diy_prof_chips.values():
            b.blockSignals(True)
            b.setChecked(False)
            b.blockSignals(False)
        self._show_gallery_and_rebuild()

    def _on_st_cat(self, cat):
        self._f_st_cat = cat
        self._show_gallery_and_rebuild()

    def _on_st_pact(self, pn, on):
        (self._f_st_pacts.add if on else self._f_st_pacts.discard)(pn)
        self._show_gallery_and_rebuild()

    def _clear_st_pacts(self):
        self._f_st_pacts.clear()
        for b in self._st_pact_chips.values():
            b.blockSignals(True)
            b.setChecked(False)
            b.blockSignals(False)
        self._show_gallery_and_rebuild()

    def _on_en_role(self, role):
        self._f_en_role = role
        is_bounty = (role == "bounty")
        if getattr(self, "_en_coin_box", None) is not None:
            self._en_coin_box.setVisible(is_bounty)
        if not is_bounty and self._f_en_coins:
            self._f_en_coins.clear()
            for b in (getattr(self, "_en_coin_chips", None) or {}).values():
                b.blockSignals(True)
                b.setChecked(False)
                b.blockSignals(False)
        self._show_gallery_and_rebuild()

    def _on_en_coin(self, coin, on):
        (self._f_en_coins.add if on else self._f_en_coins.discard)(int(coin))
        self._show_gallery_and_rebuild()

    def _clear_en_coins(self):
        self._f_en_coins.clear()
        for b in (getattr(self, "_en_coin_chips", None) or {}).values():
            b.blockSignals(True)
            b.setChecked(False)
            b.blockSignals(False)
        self._show_gallery_and_rebuild()

    def _on_en_type(self, tn, on):
        (self._f_en_types.add if on else self._f_en_types.discard)(tn)
        self._show_gallery_and_rebuild()

    def _clear_en_types(self):
        self._f_en_types.clear()
        for b in self._en_type_chips.values():
            b.blockSignals(True)
            b.setChecked(False)
            b.blockSignals(False)
        self._show_gallery_and_rebuild()

    def _reset_current_filters(self):
        if self.edit_search.text():
            self.edit_search.blockSignals(True)
            self.edit_search.clear()
            self.edit_search.blockSignals(False)
            self._query = ""
        st = self._subtab
        if st == "diy":
            self._f_diy_pacts.clear()
            self._f_diy_profs.clear()
            for d in (self._diy_pact_chips, self._diy_prof_chips):
                for b in d.values():
                    b.blockSignals(True)
                    b.setChecked(False)
                    b.blockSignals(False)
        elif st == "strategies":
            self._f_st_cat = "all"
            self._f_st_pacts.clear()
            for k, b in self._st_cat_chips.items():
                b.blockSignals(True)
                b.setChecked(k == "all")
                b.blockSignals(False)
            for b in self._st_pact_chips.values():
                b.blockSignals(True)
                b.setChecked(False)
                b.blockSignals(False)
        elif st == "enemies":
            self._f_en_role = "all"
            self._f_en_coins.clear()
            self._f_en_types.clear()
            for k, b in self._en_role_chips.items():
                b.blockSignals(True)
                b.setChecked(k == "all")
                b.blockSignals(False)
            for b in (getattr(self, "_en_coin_chips", None) or {}).values():
                b.blockSignals(True)
                b.setChecked(False)
                b.blockSignals(False)
            if getattr(self, "_en_coin_box", None) is not None:
                self._en_coin_box.setVisible(False)
            for b in self._en_type_chips.values():
                b.blockSignals(True)
                b.setChecked(False)
                b.blockSignals(False)
        self._show_gallery_and_rebuild()

    def _has_active_filter(self):
        if self._query:
            return True
        st = self._subtab
        if st == "diy":
            return bool(self._f_diy_pacts or self._f_diy_profs)
        if st == "strategies":
            return bool(self._f_st_cat != "all" or self._f_st_pacts)
        if st == "enemies":
            return bool(self._f_en_role != "all" or self._f_en_coins or self._f_en_types)
        return False

    def _current_filter_sig(self, st, query=None):
        q = self._query if query is None else str(query)
        if st == "diy":
            return (q, frozenset(self._f_diy_pacts), frozenset(self._f_diy_profs))
        if st == "strategies":
            return (q, self._f_st_cat, frozenset(self._f_st_pacts))
        if st == "enemies":
            coins_sig = frozenset(self._f_en_coins) if self._f_en_role == "bounty" else frozenset()
            return (q, self._f_en_role, coins_sig, frozenset(self._f_en_types))
        return (q,)

    def _apply_subtab_layout_chrome(self, key):
        has_filter = key in self._FILTERED_SUBTABS
        show_panel = has_filter and (not self._filter_collapsed)
        show_rail = has_filter and self._filter_collapsed
        if self._filter_panel.isVisible() != show_panel:
            self._filter_panel.setVisible(show_panel)
        if getattr(self, "_filter_rail", None) is not None and self._filter_rail.isVisible() != show_rail:
            self._filter_rail.setVisible(show_rail)
        if has_filter:
            fidx = self._filter_page_idx[key]
            if self._filter_stack.currentIndex() != fidx:
                self._filter_stack.setCurrentIndex(fidx)
        if hasattr(self._content_panel, "_left_divider"):
            if self._content_panel._left_divider != has_filter:
                self._content_panel._left_divider = has_filter
                self._content_panel.update()
        gidx = self._gallery_page_idx[key]
        if self._gallery_stack.currentIndex() != gidx:
            self._gallery_stack.setCurrentIndex(gidx)
        self._grid_scroll = self._sub_scrolls[key]
        self._grid_box = self._sub_boxes[key]
        self._shown_cards = self._sub_shown_cards[key]
        self._shown_order = self._sub_shown_order[key]

    # ------------------------------------------------------------------ 子图鉴与网格构建
    def set_subtab(self, key, open_item=None, clear_history=True):
        if key not in self._sub_btns:
            key = "diy"
        changed = (key != self._subtab)
        self._subtab = key
        if clear_history:
            self._history = []
        if changed and self.edit_search.text():
            self.edit_search.blockSignals(True)
            self.edit_search.clear()
            self.edit_search.blockSignals(False)
            self._query = ""
        for k, b in self._sub_btns.items():
            want_chk = (k == key)
            if b.isChecked() != want_chk:
                b.blockSignals(True)
                b.setChecked(want_chk)
                b.blockSignals(False)
        for k, _lb, cn, en, _tip in self.SUBTABS:
            if k == key:
                self._hdr_gallery.lbl_cn.setText(cn)
                self._hdr_gallery.lbl_en.setText(en)
                break
        self._apply_subtab_layout_chrome(key)
        self._rebuild_gallery()
        if open_item is not None:
            self.open_detail(key, open_item, push_history=False)
        else:
            self.show_gallery()

    def _show_gallery_and_rebuild(self):
        self.show_gallery()
        self._rebuild_gallery()

    def show_gallery(self):
        self._current_detail = None
        self._squad_btn = None
        self._squad_btn_target = ""
        if self._right_stack.currentIndex() != 0:
            self._right_stack.setCurrentIndex(0)
        self._grid_box.sync_height()

    def go_back(self):
        if self._history:
            prev_tab, prev_id = self._history.pop()
            self._sync_subtab_chrome(prev_tab)
            self.open_detail(prev_tab, prev_id, push_history=False)
        else:
            self.show_gallery()

    def _sync_subtab_chrome(self, key):
        if key not in self._sub_btns:
            return
        self._subtab = key
        for k, b in self._sub_btns.items():
            want_chk = (k == key)
            if b.isChecked() != want_chk:
                b.blockSignals(True)
                b.setChecked(want_chk)
                b.blockSignals(False)
        for k, _lb, cn, en, _tip in self.SUBTABS:
            if k == key:
                self._hdr_gallery.lbl_cn.setText(cn)
                self._hdr_gallery.lbl_en.setText(en)
                break
        self._apply_subtab_layout_chrome(key)
        self._rebuild_gallery()

    def _visible_entries(self, subtab=None, query=None):
        st = self._subtab if subtab is None else subtab
        q = self._query if query is None else str(query)
        ql = q.lower()
        core = self._planner.core
        sidx = getattr(self._planner, "search_index", None)
        out = []

        if st == "diy":
            ops = sorted(
                (o for o in core.ops.values() if o.get("diy")),
                key=lambda o: o["name"],
            )
            for o in ops:
                nm = o["name"]
                if self._f_diy_pacts and not (self._f_diy_pacts & set(o.get("pacts") or ())):
                    continue
                if self._f_diy_profs and str(o.get("prof") or "") not in self._f_diy_profs:
                    continue
                if q:
                    if sidx is not None:
                        if (
                            not sidx.match(nm, "op", q)
                            and ql not in " ".join(o.get("pacts") or ()).lower()
                            and ql not in str(o.get("prof") or "").lower()
                        ):
                            continue
                    elif ql not in nm.lower():
                        continue
                pids = [self._planner._pact_id.get(pn, "") for pn in (o.get("pacts") or ())]
                out.append((nm, "diy", {
                    "title": nm, "tier": 5, "diy": True,
                    "head": o.get("head") or "", "pact_ids": pids,
                    "pacts": list(o.get("pacts") or ()),
                }))
            if q and sidx is not None:
                out.sort(key=lambda it: sidx.rank(it[0], "op", q))

        elif st == "strategies":
            for s in self._strategies_list:
                sid = str(s.get("id") or "")
                cat = str(s.get("category") or "general")
                pacts = list(s.get("pacts") or ())
                if self._f_st_cat != "all" and cat != self._f_st_cat:
                    continue
                if self._f_st_pacts and not (self._f_st_pacts & set(pacts)):
                    continue
                nm = str(s.get("name") or "")
                ini = str(s.get("initiator") or "")
                desc = str(s.get("desc") or "")
                note = str(s.get("note") or "")
                if q:
                    blob = (nm + " " + ini + " " + " ".join(pacts) + " " + desc + " " + note).lower()
                    if ql not in blob:
                        continue
                cat_cn = "盟约型" if cat == "bond" else "泛用型"
                sub1 = "%s · %s" % (ini, cat_cn)
                sub2_parts = []
                if pacts:
                    sub2_parts.append("【%s】" % "·".join(pacts))
                if not s.get("available_in_abyss", True):
                    sub2_parts.append("仅联合模拟")
                out.append((sid, "strategy", {
                    "title": nm or ini,
                    "icon": str(s.get("icon") or ""),
                    "hp": int(s.get("hp") or 0),
                    "category": cat,
                    "sub1": sub1,
                    "sub2": " · ".join(sub2_parts),
                    "desc": desc,
                }))

        elif st == "enemies":
            rf = self._f_en_role
            matched = []
            for e in self._enemies_list:
                cat = e["cat"]
                if rf == "boss" and cat != "boss":
                    continue
                if rf == "r15" and not e.get("is_r15"):
                    continue
                if rf == "bounty":
                    if "bounty" not in e["roles"]:
                        continue
                    if self._f_en_coins:
                        e_coins = {
                            int(ct.get("coin") or 0)
                            for ct in ((e.get("bounty") or {}).get("contracts") or ())
                        }
                        if not (self._f_en_coins & e_coins):
                            continue
                if rf == "special" and "special" not in e["roles"]:
                    continue
                if rf == "elite" and "elite" not in e["roles"]:
                    continue
                if rf == "normal" and "normal" not in e["roles"]:
                    continue
                if rf == "fixed" and cat not in ("summon", "fixed"):
                    continue
                if self._f_en_types and not (self._f_en_types & e["types"]):
                    continue
                nm = e["name"]
                ed = e.get("detail") or {}
                if q:
                    blob = (
                        nm + " " + " ".join(e["types"]) + " " + e.get("parent_boss", "")
                        + " " + str(ed.get("code") or "")
                        + " " + " ".join(ed.get("races") or ())
                        + " " + " ".join(ed.get("abilities") or ())
                    ).lower()
                    if e.get("boss"):
                        blob += " " + str(e["boss"].get("code") or "").lower()
                        blob += " " + str(e["boss"].get("summary") or "").lower()
                    if e.get("bounty"):
                        blob += " 悬赏 " + " ".join(c.get("title", "") for c in (e["bounty"].get("contracts") or ())).lower()
                    if ql not in blob:
                        continue
                matched.append(e)
            if rf == "bounty":
                matched.sort(key=lambda r: (
                    -int((r.get("bounty") or {}).get("max_coin") or 0),
                    -int((r.get("bounty") or {}).get("min_coin") or 0),
                    r["name"],
                ))
            for e in matched:
                cat = e["cat"]
                bounty = e.get("bounty")
                if rf == "bounty" or cat == "bounty":
                    rtag = "悬赏"
                elif cat == "boss":
                    rtag = "首领"
                elif cat == "summon":
                    rtag = "伴生"
                elif "special" in e["roles"]:
                    rtag = "特训"
                elif "elite" in e["roles"]:
                    rtag = "精英"
                elif "normal" in e["roles"]:
                    rtag = "普通"
                else:
                    rtag = "固定"
                out.append((e["cid"], "enemy", {
                    "title": e["name"], "key": e["key"], "cat": cat, "is_r15": e.get("is_r15", False),
                    "roles": e["roles"], "role_tag": rtag, "fly": e.get("fly", False),
                    "bounty_badge": _format_bounty_coin_badge(bounty),
                }))

        elif st == "maps":
            eng = self._engine
            for m in self._maps_list:
                mid = observatory._stage_short(m.get("id"))
                w, _tot, pct, in_pool = observatory._stage_weight_info(eng, mid)
                rare = bool(in_pool and w <= 15)
                label = observatory._stage_label(mid)
                tags_s = " / ".join(m.get("terrain_tags") or ())
                rules_s = " ".join(
                    str(tr.get("name") or "") + " " + str(tr.get("desc") or "")
                    for tr in (m.get("terrain_rules") or ())
                )
                if q:
                    blob = (mid + " " + label + " " + tags_s + " " + rules_s).lower()
                    if ql not in blob:
                        continue
                badge = ("%.2f%%" % pct) if in_pool else "非终极池"
                out.append((mid, "map", {
                    "title": label, "sub": tags_s, "badge": badge,
                    "in_pool": in_pool, "rare": rare,
                }))

        elif st == "pacts":
            all_pacts = list(core.data.get("pacts") or ())
            core_list = [p for p in all_pacts if p.get("core")]
            sub_list = [p for p in all_pacts if not p.get("core")]
            has_core_emitted = False
            first_sub = True
            for p in core_list + sub_list:
                is_core = bool(p.get("core"))
                nm = p["name"]
                eff = str(p.get("effect") or "")
                if q and ql not in (nm + " " + eff).lower():
                    continue
                sec_break = False
                if is_core:
                    has_core_emitted = True
                else:
                    if first_sub and has_core_emitted:
                        sec_break = True
                    first_sub = False
                op_heads = [
                    (core.ops[on].get("head") or "", int(core.ops[on].get("tier") or 1))
                    for on in (self._pact_preset_ops.get(nm) or ())
                    if on in core.ops
                ]
                out.append((nm, "pact", {
                    "title": nm, "pact_id": p.get("id") or "", "core": is_core,
                    "section_break": sec_break, "op_heads": op_heads,
                }))

        elif st == "types":
            for t in self._types_list:
                nm = str(t.get("name") or "")
                short = str(t.get("short") or "")
                tip = str(t.get("tip") or "")
                if q and ql not in (nm + " " + short + " " + tip + " " + str(t.get("code") or "")).lower():
                    continue
                out.append((nm, "type", {
                    "title": nm, "short": short, "tip": tip,
                }))
        return out

    def _rebuild_gallery(self):
        st = self._subtab
        fsig = self._current_filter_sig(st)
        has_f = self._has_active_filter()
        if self.btn_reset_filters is not None:
            self.btn_reset_filters.setEnabled(has_f)
        if getattr(self, "_filter_rail", None) is not None:
            self._filter_rail.set_active_dot(has_f)

        if st in self._sub_built and self._sub_filter_sig.get(st) == fsig:
            cnt = self._sub_counts.get(st, 0)
            self._lbl_result.setText("共 %d 项 · 点击卡片查看详情" % cnt)
            self._empty_lbl.setVisible(cnt == 0)
            self._shown_cards = self._sub_shown_cards[st]
            self._shown_order = self._sub_shown_order[st]
            self._sub_boxes[st].sync_height()
            return

        entries = self._visible_entries()
        _min_w, _max_w, card_h, _gap, _fcols = self._GRID_SPECS[st]
        pool = self._card_pools[st]
        box = self._sub_boxes[st]
        sc = self._sub_scrolls[st]
        new_ids = [(st, eid) for eid, _, _ in entries]
        self._sub_filter_sig[st] = fsig
        self._sub_counts[st] = len(entries)
        self._sub_built.add(st)

        self._lbl_result.setText("共 %d 项 · 点击卡片查看详情" % len(entries))
        self._empty_lbl.setVisible(len(entries) == 0)

        if new_ids == self._sub_shown_order[st]:
            # 顺序不变时仍需刷新 meta 与 section_break（例如敌人角色标签或自选干员阶数变化）
            need_relayout = False
            for eid, _mode, meta in entries:
                card = pool.get(eid)
                if card is not None:
                    sb = bool(meta.get("section_break"))
                    if bool(card.property("enc_section_break")) != sb:
                        card.setProperty("enc_section_break", sb)
                        need_relayout = True
                    if card.meta != meta:
                        card.meta = meta
                        card.invalidate_cache()
            self._shown_cards = self._sub_shown_cards[st]
            self._shown_order = self._sub_shown_order[st]
            if need_relayout:
                box._flow._last_geo_sig = None
                box._flow.activate()
            box.sync_height(force=need_relayout)
            return

        prev_cards = self._sub_shown_cards[st]
        box.setUpdatesEnabled(False)
        box._flow.setEnabled(False)
        try:
            while box._flow.count():
                box._flow.takeAt(0)
            keep_set = set()
            next_cards = []
            for eid, mode, meta in entries:
                card = pool.get(eid)
                if card is None:
                    card = _EncCardTile(eid, mode, meta, self._assets, height=card_h, parent=box)
                    card.clicked.connect(lambda x=eid, s=st: self.open_detail(s, x))
                    pool[eid] = card
                elif card.meta != meta:
                    card.meta = meta
                    card.invalidate_cache()
                card.setProperty("enc_section_break", bool(meta.get("section_break")))
                keep_set.add(card)
                next_cards.append(card)
            for old_c in prev_cards:
                if old_c not in keep_set:
                    old_c.hide()
            for c in next_cards:
                c.show()
                box._flow.addWidget(c)
            self._sub_shown_cards[st] = next_cards
            self._sub_shown_order[st] = new_ids
            self._shown_cards = next_cards
            self._shown_order = new_ids
        finally:
            box._flow.setEnabled(True)
            box._flow.activate()
            box.sync_height(force=True)
            box.setUpdatesEnabled(True)
        sc.verticalScrollBar().setValue(0)

    # ------------------------------------------------------------------ 冷启动后台预热
    def _collect_prewarm_asset_paths(self):
        """按用户最常访问的顺序收集全部图鉴图片路径，并插入子图鉴完成标记，支持流水线预渲染。"""
        core = self._planner.core
        res = self._assets._res
        obs_icons = self._assets._obs_icons
        items = []

        # 1) 盟约图标 + 预设干员头像（盟约卡右侧展示）+ 自选干员头像
        for p in (core.data.get("pacts") or ()):
            pid = p.get("id") or ""
            if pid:
                items.append(("enc", self._assets.pact_path(pid)))
        for o in core.ops.values():
            if not o.get("diy") and o.get("head"):
                items.append(("enc", os.path.join(res, "assets", "stronghold", "head", "%s.webp" % o["head"])))
        items.append(("__tag__", "pacts"))

        diy_ops = sorted(
            (o for o in core.ops.values() if o.get("diy")),
            key=lambda o: (int(o.get("tier") or 5), o["name"]),
        )
        for o in diy_ops:
            hd = o.get("head") or ""
            if hd:
                items.append(("enc", os.path.join(res, "assets", "stronghold", "head", "%s.webp" % hd)))
        items.append(("__tag__", "diy"))

        # 2) 开局策略发起人头像
        for s in self._strategies_list:
            ic = str(s.get("icon") or "")
            if ic:
                items.append(("enc", self._assets.strategy_path(ic)))
        items.append(("__tag__", "strategies"))

        # 3) 地图实拍大图（单张体积最大，后台预解码收益最显著）
        for m in self._maps_list:
            mid = observatory._stage_short(m.get("id"))
            fp = obs_icons._find_file("stage", mid)
            if fp:
                items.append(("obs", fp))
        items.append(("__tag__", "maps"))

        # 4) 敌人头像（含 110 名悬赏敌人；共享 QImage 给 _EncAssetBank 与 _ObsIconBank）
        for e in self._enemies_list:
            ek = str(e.get("key") or "").strip()
            if not ek:
                continue
            fp = obs_icons._find_file("enemy", ek)
            if not fp and ek.endswith("_2"):
                fp = obs_icons._find_file("enemy", ek[:-2])
            if fp:
                items.append(("both", fp))
        items.append(("__tag__", "enemies"))

        # 5) 波次特性图标
        for t in self._types_list:
            fp = self._assets.type_path(t.get("name") or "")
            if fp:
                items.append(("obs", fp))
        items.append(("__tag__", "types"))
        return items

    def _estimate_gallery_box_width(self, st):
        """精确推算子图鉴网格容器的实际可视宽度（绝不采信未显示 QScrollArea 的默认 640px 占位宽）。"""
        sc = self._sub_scrolls.get(st)
        if sc is not None and sc.isVisible() and sc.viewport().width() >= 200:
            return int(sc.viewport().width())

        ws = getattr(self._planner, "_workspace_stack", None)
        if ws is not None and ws.width() >= 300:
            ws_w = int(ws.width())
            ws_h = int(ws.height())
        else:
            ws_w = max(640, int(self._planner.width()) - 460)
            ws_h = max(480, int(self._planner.height()) - 90)

        has_filter = st in self._FILTERED_SUBTABS
        filter_w = 0
        if has_filter:
            fp = getattr(self, "_filter_panel", None)
            fw = fp.minimumWidth() if (fp is not None and fp.minimumWidth() > 0) else 268
            filter_w = int(fw) + (SPACE + 4)

        inner_w = max(240, ws_w - filter_w - 2 * (SPACE + 4))

        box = self._sub_boxes.get(st)
        if box is not None and box._flow.count() > 0:
            avail_h = max(240, ws_h - 98)
            if box._flow.heightForWidth(inner_w) > avail_h:
                inner_w = max(240, inner_w - 6)
        return int(inner_w)

    def _expected_col_width(self, st, box_w):
        min_w, max_w, _card_h, gap, fcols = self._GRID_SPECS[st]
        avail = max(1, int(box_w) - 14)
        if fcols > 0:
            row_cols = fcols if avail >= fcols * 64 else max(1, avail // 80)
            col_w = max(48, (avail - (row_cols - 1) * gap) // row_cols)
            if max_w > 0 and col_w > max_w:
                col_w = max_w
            return min(col_w, avail)
        ncols = max(1, (avail + gap) // (min_w + gap))
        col_w = min(max_w, max(min_w, (avail - (ncols - 1) * gap) // ncols))
        return min(col_w, avail)

    def _enqueue_subtab_render(self, st):
        """将单个已构建子图鉴的首屏可见卡片加入空闲离屏预渲染队列。"""
        caps = {
            "diy": 56,
            "strategies": 24,
            "maps": 16,
            "enemies": 56,
            "pacts": 32,
            "types": 16,
        }
        cards = self._sub_shown_cards.get(st) or ()
        limit = caps.get(st, 48)
        for c in cards[:limit]:
            self._prewarm_render_queue.append((st, c))

    def _polish_enc_chrome(self):
        """提前对齐隐藏面板几何并触发 Qt QSS ensurePolished，消除首次打开图鉴 Tab 时的布局与样式卡顿。"""
        if self._prewarm_polished_chrome:
            return
        self._prewarm_polished_chrome = True
        try:
            ws = getattr(self._planner, "_workspace_stack", None)
            if ws is not None and not self.isVisible() and ws.width() >= 300 and ws.height() >= 200:
                self.setGeometry(ws.rect())
                if self.layout() is not None:
                    self.layout().activate()
            self.ensurePolished()
            for w in (self._filter_panel, self._content_panel, self._filter_stack, self._gallery_stack):
                if w is not None:
                    w.ensurePolished()
            for sc in self._sub_scrolls.values():
                sc.ensurePolished()
            for box in self._sub_boxes.values():
                box.ensurePolished()
            for b in self._filter_panel.findChildren(QtWidgets.QAbstractButton):
                b.ensurePolished()
            for b in self._sub_btns.values():
                b.ensurePolished()
            for c in (self._sub_shown_cards.get("diy") or ()):
                c.ensurePolished()
        except Exception:
            pass

    def start_background_prewarm(self):
        """启动图鉴冷启动预热：后台线程预解码全部图片 + 主线程空闲分片预建隐藏子图鉴与首屏缓存。"""
        if self._prewarm_started or self._prewarm_stop.is_set():
            return
        self._prewarm_started = True
        self._prewarm_done = False

        paths = self._collect_prewarm_asset_paths()

        def _bg_worker():
            try:
                self._assets.predecode_paths(
                    paths,
                    stop_event=self._prewarm_stop,
                    on_tag_done=lambda tag: self._prewarm_bg_ready.add(tag),
                )
            except Exception:
                pass
            finally:
                self._prewarm_bg_done = True

        self._prewarm_thread = threading.Thread(target=_bg_worker, name="enc-img-prewarm", daemon=True)
        self._prewarm_thread.start()

        self._prewarm_build_tabs = [
            st for st in ("strategies", "maps", "enemies", "pacts", "types")
            if st not in self._sub_built
        ]
        self._prewarm_build_cur = None
        self._prewarm_render_tabs = ["diy", "strategies", "maps", "enemies", "pacts", "types"]
        self._prewarm_render_queue = []
        if self._prewarm_timer is None:
            t = QtCore.QTimer(self)
            t.setInterval(12)
            t.timeout.connect(self._prewarm_step)
            self._prewarm_timer = t
        self._prewarm_timer.start()

    def stop_background_prewarm(self):
        """安全终止冷启动预热线程与定时器（关窗或销毁时调用）。"""
        self._prewarm_stop.set()
        t = getattr(self, "_prewarm_timer", None)
        if t is not None:
            try:
                t.stop()
            except Exception:
                pass

    def _finish_prewarm_subtab(self, st, entries):
        """把某个已完成卡片实例化的隐藏子图鉴一次性挂入其独立 FlowBox，并按真实尺寸预排布。"""
        if st in self._sub_built:
            return
        pool = self._card_pools[st]
        box = self._sub_boxes[st]
        new_ids = [(st, eid) for eid, _, _ in entries]
        next_cards = [pool[eid] for eid, _, _ in entries if eid in pool]

        box.setUpdatesEnabled(False)
        box._flow.setEnabled(False)
        try:
            while box._flow.count():
                box._flow.takeAt(0)
            for c in next_cards:
                c.show()
                box._flow.addWidget(c)
            self._sub_shown_cards[st] = next_cards
            self._sub_shown_order[st] = new_ids
            self._sub_counts[st] = len(next_cards)
            self._sub_filter_sig[st] = self._current_filter_sig(st, query="")
            self._sub_built.add(st)
        finally:
            box._flow.setEnabled(True)
            box._flow.activate()
            est_w = self._estimate_gallery_box_width(st)
            h = max(box._flow.heightForWidth(est_w), 40)
            box.setMinimumHeight(h)
            box.setMaximumHeight(h)
            box.resize(est_w, h)
            box._flow.setGeometry(QtCore.QRect(0, 0, est_w, h))
            box._last_sync_sig = (int(est_w), box._flow.count())
            box.setUpdatesEnabled(True)

    def _prewarm_step(self):
        if self._prewarm_stop.is_set():
            if self._prewarm_timer is not None:
                self._prewarm_timer.stop()
            return

        t0 = time.perf_counter()
        budget_sec = 0.0085

        if not self._prewarm_polished_chrome:
            self._polish_enc_chrome()
            if (time.perf_counter() - t0) >= budget_sec:
                return

        while self._prewarm_build_cur is not None or self._prewarm_build_tabs:
            if self._prewarm_build_cur is None:
                st = self._prewarm_build_tabs.pop(0)
                if st in self._sub_built:
                    continue
                entries = self._visible_entries(subtab=st, query="")
                self._prewarm_build_cur = [st, entries, 0]

            st, entries, idx = self._prewarm_build_cur
            if st in self._sub_built:
                self._prewarm_build_cur = None
                continue

            _min_w, _max_w, card_h, _gap, _fcols = self._GRID_SPECS[st]
            pool = self._card_pools[st]
            box = self._sub_boxes[st]
            total = len(entries)
            while idx < total:
                eid, mode, meta = entries[idx]
                card = pool.get(eid)
                if card is None:
                    card = _EncCardTile(eid, mode, meta, self._assets, height=card_h, parent=box)
                    card.clicked.connect(lambda x=eid, s=st: self.open_detail(s, x))
                    card.ensurePolished()
                    pool[eid] = card
                card.setProperty("enc_section_break", bool(meta.get("section_break")))
                idx += 1
                if (idx % 8 == 0) and (time.perf_counter() - t0) >= budget_sec:
                    break
            if idx >= total:
                self._finish_prewarm_subtab(st, entries)
                self._prewarm_build_cur = None
            else:
                self._prewarm_build_cur[2] = idx
            if (time.perf_counter() - t0) >= budget_sec:
                return

        if self._prewarm_render_tabs:
            remaining = []
            for st in self._prewarm_render_tabs:
                if (st in self._sub_built) and (self._prewarm_bg_done or st in self._prewarm_bg_ready):
                    self._enqueue_subtab_render(st)
                else:
                    remaining.append(st)
            self._prewarm_render_tabs = remaining

        if self._prewarm_render_queue:
            col_w_cache = {}
            while self._prewarm_render_queue:
                st, card = self._prewarm_render_queue.pop(0)
                if st not in col_w_cache:
                    bw = self._estimate_gallery_box_width(st)
                    col_w_cache[st] = self._expected_col_width(st, bw)
                    box = self._sub_boxes.get(st)
                    if box is not None and not box.isVisible() and box.width() != bw:
                        h = max(box._flow.heightForWidth(bw), 40)
                        box.setMinimumHeight(h)
                        box.setMaximumHeight(h)
                        box.resize(bw, h)
                        box._flow.setGeometry(QtCore.QRect(0, 0, bw, h))
                        box._last_sync_sig = (int(bw), box._flow.count())
                try:
                    card.prewarm_render(target_w=col_w_cache[st])
                except RuntimeError:
                    pass
                if (time.perf_counter() - t0) >= budget_sec:
                    return

        if not self._prewarm_render_tabs and not self._prewarm_render_queue:
            self._prewarm_done = True
            if self._prewarm_timer is not None:
                self._prewarm_timer.stop()

    # ------------------------------------------------------------------ 公共跳转与同步接口
    def show_diy(self, name):
        if self._planner.core.is_diy(name):
            self.open_detail("diy", name)

    def show_operator(self, name):
        """定位干员：自选干员直接打开「自选干员」详情；预设干员切回「配队」页并搜索定位。"""
        core = self._planner.core
        if core.is_diy(name):
            self.open_detail("diy", name)
            return
        if name in core.ops:
            try:
                self._planner.set_active_tab("roster")
                self._planner._clear_all_filters()
                if getattr(self._planner, "search", None) is not None:
                    self._planner.search.setText(name)
            except Exception:
                pass

    def show_strategy(self, sid_or_name):
        s = str(sid_or_name or "").strip()
        sid = s if s in self._strategies_by_id else self._strategies_by_name.get(s)
        if sid:
            self.open_detail("strategies", sid)

    def show_enemy(self, key_or_name):
        s = str(key_or_name or "").strip()
        cid = (
            s if s in self._enemies_by_cid
            else self._enemy_key_to_cid.get(s)
            or self._enemy_name_to_cid.get(s)
            or (self._enemy_key_to_cid.get(s[:-2]) if s.endswith("_2") else None)
        )
        if cid:
            self.open_detail("enemies", cid)

    def show_map(self, stage_id):
        mid = observatory._stage_short(stage_id)
        if mid in self._maps_by_id:
            self.open_detail("maps", mid)

    def show_pact(self, pact_name):
        if any(p["name"] == pact_name for p in (self._planner.core.data.get("pacts") or ())):
            self.open_detail("pacts", pact_name)

    def show_enemy_type(self, type_name):
        if type_name in self._types_by_name:
            self.open_detail("types", type_name)

    def _sync_detail_flows(self):
        vp_w = 0
        try:
            vp_w = max(240, int(self._detail_scroll.viewport().width()) - 48)
        except Exception:
            vp_w = 640
        alive = []
        for box in list(self._detail_flow_boxes):
            try:
                box.sync_height(force=True, hint_w=vp_w)
                alive.append(box)
            except RuntimeError:
                pass
        self._detail_flow_boxes = alive

    def open_detail(self, subtab, item_id, push_history=True):
        if push_history and self._current_detail is not None and self._current_detail != (subtab, item_id):
            self._history.append(self._current_detail)
            if len(self._history) > 24:
                self._history = self._history[-24:]
        if subtab != self._subtab:
            self._sync_subtab_chrome(subtab)
        self._current_detail = (subtab, item_id)
        self._squad_btn = None
        self._squad_btn_target = ""
        self._detail_flow_boxes = []
        self.btn_back.setText("← 返回上一页" if self._history else "← 返回列表")
        self.btn_to_grid.setVisible(bool(self._history))

        self._detail_host.setUpdatesEnabled(False)
        try:
            _clear_layout(self._detail_lay)
            if subtab == "diy":
                self._render_diy_detail(item_id)
            elif subtab == "strategies":
                self._render_strategy_detail(item_id)
            elif subtab == "enemies":
                self._render_enemy_detail(item_id)
            elif subtab == "maps":
                self._render_map_detail(item_id)
            elif subtab == "pacts":
                self._render_pact_detail(item_id)
            elif subtab == "types":
                self._render_type_detail(item_id)
            self._detail_lay.addStretch(1)
        finally:
            self._detail_host.setUpdatesEnabled(True)
        self._detail_scroll.verticalScrollBar().setValue(0)
        self._right_stack.setCurrentIndex(1)
        if self._detail_flow_boxes:
            self._sync_detail_flows()
            QtCore.QTimer.singleShot(0, self._sync_detail_flows)

    def sync_squad_buttons(self):
        btn = getattr(self, "_squad_btn", None)
        target = getattr(self, "_squad_btn_target", "")
        if btn is None or not target:
            return
        try:
            in_sq = (target in self._planner.sel_ops) or (target in self._planner.sel_wp)
            btn.setText("✓ 已在编队（点击移出）" if in_sq else "＋ 加入编队")
            btn.setProperty("in_squad", "true" if in_sq else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        except RuntimeError:
            self._squad_btn = None

    # ------------------------------------------------------------------ 详情构建工具
    def _section_label(self, text, color=None):
        lbl = QtWidgets.QLabel("// " + text)
        lbl.setObjectName("encSection")
        lbl.setFont(sans_font(12, bold=True))
        if color:
            lbl.setStyleSheet("color:%s; background:transparent; font-weight:700;" % color)
        return lbl

    def _make_card_box(self):
        fr = QtWidgets.QFrame()
        fr.setObjectName("encBox")
        lay = QtWidgets.QVBoxLayout(fr)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(6)
        return fr, lay

    def _make_rich_lbl(self, html_text, size=12):
        lbl = QtWidgets.QLabel(html_text)
        lbl.setTextFormat(QtCore.Qt.RichText)
        lbl.setWordWrap(True)
        lbl.setMinimumWidth(0)
        lbl.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        lbl.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        lbl.setFont(sans_font(size))
        lbl.setStyleSheet("color:%s; background:transparent;" % _C["text_primary"])
        return lbl

    def _make_link_btn(self, text, on_click, icon_pm=None, obj_name="encLinkBtn", tip=""):
        b = QtWidgets.QPushButton(text)
        b.setObjectName(obj_name)
        b.setCursor(QtCore.Qt.PointingHandCursor)
        b.setMinimumWidth(0)
        b.setFont(sans_font(11, bold=(obj_name == "encPactChip")))
        if icon_pm is not None and not icon_pm.isNull():
            b.setIcon(QtGui.QIcon(icon_pm))
            b.setIconSize(icon_pm.size())
        if tip:
            b.setToolTip(tip)
        b.clicked.connect(lambda _=False: on_click())
        return b

    def _make_chip_grid(self, widgets, cols=3):
        host = QtWidgets.QWidget()
        host.setObjectName("encChipGrid")
        g = QtWidgets.QGridLayout(host)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(6)
        for i, w in enumerate(widgets):
            g.addWidget(w, i // cols, i % cols)
        return host

    # ---- 1. 自选干员详情 -----------------------------------------------------
    def _render_diy_detail(self, name):
        core = self._planner.core
        o = core.ops.get(name)
        if not o or not o.get("diy"):
            return
        self._hdr_detail.lbl_cn.setText(name)
        self._hdr_detail.lbl_en.setText("CUSTOM 6★ DOSSIER")

        tier = 5
        t_col = TIER_COLORS.get(tier, _C["accent_amber"])
        box, bl = self._make_card_box()
        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(14)
        pic = QtWidgets.QLabel()
        pic.setFixedSize(78, 78)
        pm = self._assets.op_pixmap(o.get("head") or "", size=78, radius=8)
        if pm is not None:
            pic.setPixmap(pm)
        pic.setStyleSheet("border: 2px solid %s; border-radius: 8px; background: %s;" % (t_col, _C["bg_well"]))
        hdr.addWidget(pic, 0, QtCore.Qt.AlignTop)

        mid = QtWidgets.QVBoxLayout()
        mid.setSpacing(6)
        trow = QtWidgets.QHBoxLayout()
        trow.setSpacing(8)
        nlbl = QtWidgets.QLabel(name)
        nlbl.setFont(sans_font(18, bold=True))
        nlbl.setStyleSheet("color:%s; background:transparent;" % _C["text_bright"])
        trow.addWidget(nlbl)
        for pn in (o.get("pacts") or ()):
            pid = self._planner._pact_id.get(pn, "")
            trow.addWidget(self._make_link_btn(
                pn, lambda x=pn: self.show_pact(x),
                icon_pm=self._assets.pact_pixmap(pid, size=15),
                obj_name="encPactChip",
                tip="点击跳转到「盟约」图鉴查看 %s" % pn,
            ))
        trow.addStretch(1)
        mid.addLayout(trow)

        sk = (getattr(self._planner, "skills", None) or {}).get(name) or {}
        meta_bits = ["自选 6★ 干员", "五阶"]
        if o.get("prof"):
            meta_bits.append(str(o["prof"]) + ((" · " + sk["branch"]) if sk.get("branch") else ""))
        meta_bits.append("4 资金购买 / 1 资金售出")
        mlbl = QtWidgets.QLabel("  ·  ".join(meta_bits))
        mlbl.setObjectName("encNote")
        mlbl.setFont(sans_font(12))
        mlbl.setWordWrap(True)
        mlbl.setMinimumWidth(0)
        mlbl.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        mid.addWidget(mlbl)

        act_row = QtWidgets.QHBoxLayout()
        act_row.setSpacing(8)
        btn = QtWidgets.QPushButton("")
        btn.setObjectName("encActionBtn")
        btn.setCursor(QtCore.Qt.PointingHandCursor)
        btn.setFixedHeight(30)
        btn.clicked.connect(lambda _=False, n=name: self._planner.toggle_name(n))
        self._squad_btn = btn
        self._squad_btn_target = name
        self.sync_squad_buttons()
        act_row.addWidget(btn)
        act_row.addStretch(1)
        mid.addLayout(act_row)
        hdr.addLayout(mid, 1)
        bl.addLayout(hdr)
        self._detail_lay.addWidget(box)

        esc = _html.escape
        c_sec = _C["text_secondary"]
        c_dim = _C["text_dim"]
        c5, c6 = TIER_COLORS[5], TIER_COLORS[6]

        # 卫戍协议自选规则（5阶 vs 6阶）
        rb, rbl = self._make_card_box()
        rbl.addWidget(self._section_label("自选机制 · Ⅴ阶 vs Ⅵ阶区别"))
        rule_html = (
            "<div style='line-height:165%%'>"
            "<div><span style='color:%s;'>通用规则</span>　无卫戍专属特质，4 资金购入 / 1 资金售出；"
            "初始状态均为 <b>精英二 Lv.1 · 技能 4 级 · 无模组 · 0%% 信赖</b>。</div>"
            "<div style='margin-top:4px;'><span style='color:%s;font-weight:700;'>Ⅴ阶自选</span>　"
            "5 级调度中心可刷出；合成精锐后为 <b>精英二 Lv.60 · 技能 7 级 · 解锁 1 级模组（Stg.1）</b>。</div>"
            "<div style='margin-top:4px;'><span style='color:%s;font-weight:700;'>Ⅵ阶自选</span>　"
            "6 级调度中心可刷出；合成精锐后为 <b>精英二 Lv.60 · 技能 7 级 · 解锁 3 级满级模组（Stg.3）</b>。</div>"
            "</div>"
            % (c_sec, c5, c6)
        )
        rbl.addWidget(self._make_rich_lbl(rule_html))
        self._detail_lay.addWidget(rb)

        # 专属模组 Stg.1 (5阶) vs Stg.3 (6阶) 对比
        mods = sk.get("modules") or []
        mb, mbl = self._make_card_box()
        mbl.addWidget(self._section_label("专属模组对比（Ⅴ阶精锐 Stg.1  vs  Ⅵ阶精锐 Stg.3）"))
        if mods:
            for mod in mods:
                sub_fr = QtWidgets.QFrame()
                sub_fr.setObjectName("encStatBox")
                sv = QtWidgets.QVBoxLayout(sub_fr)
                sv.setContentsMargins(12, 8, 12, 8)
                sv.setSpacing(5)

                m_code = str(mod.get("code") or "").strip()
                m_name = str(mod.get("name") or "").strip()
                m_hdr = "【%s】%s" % (m_code, m_name) if m_code else m_name
                ml = QtWidgets.QLabel(m_hdr)
                ml.setFont(sans_font(12, bold=True))
                ml.setStyleSheet("color:%s; background:transparent;" % _C["text_bright"])
                sv.addWidget(ml)

                lv1 = mod.get("lv1") or {}
                lv3 = mod.get("lv3") or {}
                parts = []
                for lv_key, lv_data, lv_tag, lv_col in (
                    ("lv1", lv1, "Ⅴ阶精锐 · 模组 Stg.1", c5),
                    ("lv3", lv3, "Ⅵ阶精锐 · 模组 Stg.3", c6),
                ):
                    if not lv_data:
                        continue
                    lines = ["<span style='color:%s;font-weight:700;'>%s</span>" % (lv_col, lv_tag)]
                    if lv_data.get("attrs"):
                        lines.append("<span style='color:%s;'>属性</span>　%s" % (c_sec, esc(str(lv_data["attrs"]))))
                    if lv_data.get("trait"):
                        lines.append("<span style='color:%s;'>特性</span>　%s" % (c_sec, esc(str(lv_data["trait"]))))
                    seen_t = set()
                    for td in (lv_data.get("talents") or ()):
                        tn = str(td.get("name") or "").strip()
                        tdesc = str(td.get("desc") or "").strip()
                        if not tdesc or (tn, tdesc) in seen_t:
                            continue
                        seen_t.add((tn, tdesc))
                        t_pfx = ("天赋强化【%s】" % tn) if tn else "天赋强化"
                        lines.append(
                            "<span style='color:%s;font-weight:600;'>%s</span>　%s"
                            % (_C["accent_amber"], esc(t_pfx), esc(tdesc).replace("\n", "<br/>"))
                        )
                    parts.append("<div style='margin-top:%s;'>%s</div>" % ("0" if lv_key == "lv1" else "6px", "<br/>".join(lines)))
                sv.addWidget(self._make_rich_lbl("<div style='line-height:155%%'>%s</div>" % "".join(parts)))
                mbl.addWidget(sub_fr)
        else:
            mbl.addWidget(self._make_rich_lbl(
                "<span style='color:%s;'>当前游戏版本暂未实装该干员专属模组（Ⅴ/Ⅵ阶仅影响调度中心刷出梯队）。</span>" % c_dim
            ))
        self._detail_lay.addWidget(mb)

        if sk:
            info_bits = []
            if sk.get("branch"):
                info_bits.append("分支 <b>%s</b>" % esc(sk["branch"]))
            if sk.get("block"):
                info_bits.append("阻挡 <b>%s</b>" % esc(str(sk["block"])))
            if sk.get("aspd"):
                info_bits.append("攻速 <b>%s</b>" % esc(str(sk["aspd"])))
            if sk.get("cost"):
                info_bits.append("部署费 <b>%s</b>" % esc(str(sk["cost"])))
            if info_bits or sk.get("trait"):
                sb, sbl = self._make_card_box()
                sbl.addWidget(self._section_label("干员资料"))
                lines = []
                if info_bits:
                    lines.append("　".join(info_bits))
                if sk.get("trait"):
                    lines.append("<span style='color:%s;'>特性</span>　%s" % (c_sec, esc(sk["trait"])))
                sbl.addWidget(self._make_rich_lbl("<div style='line-height:155%%'>%s</div>" % "<br/>".join(lines)))
                self._detail_lay.addWidget(sb)

            skills = sk.get("skills") or []
            if skills:
                kb, kbl = self._make_card_box()
                kbl.addWidget(self._section_label("技能（7级 / 括号内为专三差异）"))
                slines = []
                for i, s in enumerate(skills, 1):
                    meta_b = []
                    if s.get("t"):
                        meta_b.append(esc(s["t"]))
                    sp_m = _merge_skill_7_m3(s.get("x7"), s.get("xm"))
                    if sp_m:
                        meta_b.append(esc(sp_m))
                    head = "<span style='color:%s;font-weight:700;'>%d. %s</span>" % (
                        _C["text_bright"], i, esc(s.get("n") or ""))
                    if meta_b:
                        head += "　<span style='color:%s;'>%s</span>" % (c_sec, "　".join(meta_b))
                    desc_m = _merge_skill_7_m3(s.get("d7"), s.get("dm"))
                    slines.append("<div style='margin-bottom:6px;'>%s<br/>%s</div>"
                                  % (head, esc(desc_m).replace("\n", "<br/>") if desc_m else ""))
                kbl.addWidget(self._make_rich_lbl("<div style='line-height:155%%'>%s</div>" % "".join(slines)))
                self._detail_lay.addWidget(kb)

            talents = sk.get("talents") or []
            if talents:
                tlb, tlbl = self._make_card_box()
                tlbl.addWidget(self._section_label("天赋"))
                tlines = []
                for i, t in enumerate(talents, 1):
                    desc = t.get("e2") or t.get("e1") or ""
                    tlines.append("<div style='margin-bottom:5px;'><span style='color:%s;font-weight:700;'>%d. %s</span><br/>%s</div>"
                                  % (_C["text_bright"], i, esc(t.get("n") or ""), esc(desc).replace("\n", "<br/>")))
                tlbl.addWidget(self._make_rich_lbl("<div style='line-height:155%%'>%s</div>" % "".join(tlines)))
                self._detail_lay.addWidget(tlb)

        sidx = getattr(self._planner, "search_index", None)
        entry = sidx.entry(name) if sidx is not None else None
        alias = list((entry or {}).get("alias") or []) + list((entry or {}).get("en") or [])
        if alias:
            ab = QtWidgets.QLabel("别名 / 外文名：" + "、".join(alias))
            ab.setObjectName("encDim")
            ab.setFont(sans_font(11))
            ab.setWordWrap(True)
            self._detail_lay.addWidget(ab)

    # ---- 2. 策略详情 ---------------------------------------------------------
    def _render_strategy_detail(self, sid):
        s = self._strategies_by_id.get(sid)
        if not s:
            return
        nm = str(s.get("name") or sid)
        ini = str(s.get("initiator") or "")
        cat = str(s.get("category") or "general")
        hp = int(s.get("hp") or 0)
        pacts = list(s.get("pacts") or ())
        trigs = list(s.get("triggers") or ())
        acol = _C["accent_amber"] if cat == "bond" else _C["accent_cyan"]

        self._hdr_detail.lbl_cn.setText("【%s】" % nm)
        self._hdr_detail.lbl_en.setText("STRATEGY DOSSIER")

        box, bl = self._make_card_box()
        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(14)
        pic = QtWidgets.QLabel()
        pic.setFixedSize(78, 78)
        pic.setAlignment(QtCore.Qt.AlignCenter)
        pm = self._assets.strategy_pixmap(s.get("icon") or "", size=74, radius=8)
        if pm is not None:
            pic.setPixmap(pm)
        pic.setStyleSheet("border: 2px solid %s; border-radius: 8px; background: %s;" % (acol, _C["bg_well"]))
        hdr.addWidget(pic, 0, QtCore.Qt.AlignTop)

        mid = QtWidgets.QVBoxLayout()
        mid.setSpacing(6)
        trow = QtWidgets.QHBoxLayout()
        trow.setSpacing(8)
        nlbl = QtWidgets.QLabel("%s · 【%s】" % (ini, nm) if ini else "【%s】" % nm)
        nlbl.setFont(sans_font(20, bold=True))
        nlbl.setStyleSheet("color:%s; background:transparent;" % _C["text_bright"])
        trow.addWidget(nlbl)
        for pn in pacts:
            pid = self._planner._pact_id.get(pn, "")
            trow.addWidget(self._make_link_btn(
                pn, lambda x=pn: self.show_pact(x),
                icon_pm=self._assets.pact_pixmap(pid, size=15),
                obj_name="encPactChip",
                tip="点击跳转到「盟约」图鉴查看 %s" % pn,
            ))
        trow.addStretch(1)
        mid.addLayout(trow)

        meta_bits = [
            "盟约型策略" if cat == "bond" else "泛用型策略",
            "初始生命值 %d" % hp,
        ]
        if trigs:
            meta_bits.append("触发：" + " / ".join(_STRAT_TRIGGER_CN.get(t, t) for t in trigs))
        if not s.get("available_in_abyss", True):
            meta_bits.append("仅限联合模拟（终极模拟不可用）")
        mlbl = QtWidgets.QLabel("  ·  ".join(meta_bits))
        mlbl.setObjectName("encNote")
        mlbl.setFont(sans_font(14))
        mlbl.setWordWrap(True)
        mlbl.setMinimumWidth(0)
        mlbl.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        mid.addWidget(mlbl)

        hdr.addLayout(mid, 1)
        bl.addLayout(hdr)
        self._detail_lay.addWidget(box)

        esc = _html.escape
        desc = str(s.get("desc") or "").strip()
        if desc:
            eb, ebl = self._make_card_box()
            ebl.addWidget(self._section_label("策略效果"))
            dlines = []
            for ln in desc.splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                m = re.match(r"^([^：:]{2,10}[：:])(.*)$", ln)
                if m:
                    dlines.append(
                        "<div style='margin:2px 0;'><span style='color:%s;font-weight:700;'>%s</span>%s</div>"
                        % (acol, esc(m.group(1)), esc(m.group(2)))
                    )
                else:
                    dlines.append("<div style='margin:2px 0;'>%s</div>" % esc(ln))
            ebl.addWidget(self._make_rich_lbl("<div style='line-height:175%%'>%s</div>" % "".join(dlines), size=14))
            self._detail_lay.addWidget(eb)

        note = str(s.get("note") or "").strip()
        if note:
            nb, nbl = self._make_card_box()
            nbl.addWidget(self._section_label("机制详解与备注（PRTS）"))
            nlines = []
            for ln in note.splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                ln_clean = ln[1:].strip() if ln.startswith("※") else ln
                nlines.append("<div style='margin:3px 0;color:%s;'>• %s</div>" % (_C["text_secondary"], esc(ln_clean)))
            nbl.addWidget(self._make_rich_lbl("<div style='line-height:170%%'>%s</div>" % "".join(nlines), size=14))
            self._detail_lay.addWidget(nb)

        unlock = str(s.get("unlock") or "").strip()
        mode_note = str(s.get("mode_note") or "").strip()
        if unlock or mode_note:
            ub, ubl = self._make_card_box()
            ubl.addWidget(self._section_label("解锁与适用模式"))
            ulines = []
            if unlock:
                ulines.append("<span style='color:%s;'>解锁条件</span>　%s" % (_C["text_secondary"], esc(unlock)))
            if mode_note:
                col_m = _C["accent_amber"] if not s.get("available_in_abyss", True) else _C["accent_cyan"]
                ulines.append("<span style='color:%s;'>适用说明</span>　<span style='color:%s;'>%s</span>"
                              % (_C["text_secondary"], col_m, esc(mode_note)))
            ubl.addWidget(self._make_rich_lbl("<div style='line-height:165%%'>%s</div>" % "<br/>".join(ulines), size=14))
            self._detail_lay.addWidget(ub)

    # ---- 3. 敌人详情（终极模拟基准 · 完整面板/特性/免疫/悬赏，无出怪波次归属）----
    def _render_enemy_detail(self, cid):
        rec = self._enemies_by_cid.get(cid)
        if not rec:
            return
        nm, ek = rec["name"], rec["key"]
        boss, summon = rec.get("boss"), rec.get("summon")
        bounty = rec.get("bounty")
        ed = rec.get("detail") or {}
        eng = self._engine
        self._hdr_detail.lbl_cn.setText(nm)
        self._hdr_detail.lbl_en.setText(
            "BOSS DOSSIER" if boss else ("BOUNTY DOSSIER" if bounty else "HOSTILE DOSSIER")
        )

        box, bl = self._make_card_box()
        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(14)
        pic = QtWidgets.QLabel()
        pic.setFixedSize(76, 76)
        pm = self._assets.enemy_pixmap(ek, size=76, radius=8)
        if pm is not None:
            pic.setPixmap(pm)
        b_col = (
            "#F05A5A" if boss
            else (_C["accent_amber"] if (bounty or "special" in rec["roles"]) else _C["accent_cyan"])
        )
        pic.setStyleSheet("border: 2px solid %s; border-radius: 8px; background: %s;" % (b_col, _C["bg_well"]))
        hdr.addWidget(pic, 0, QtCore.Qt.AlignTop)

        mid = QtWidgets.QVBoxLayout()
        mid.setSpacing(5)
        nlbl = QtWidgets.QLabel(nm)
        nlbl.setFont(sans_font(18, bold=True))
        nlbl.setStyleSheet("color:%s; background:transparent;" % _C["text_bright"])
        mid.addWidget(nlbl)

        attrs, ov_note = observatory._enemy_display_attrs(eng, ek)

        meta_bits = []
        code = str((boss or {}).get("code") or ed.get("code") or "").strip()
        if code:
            meta_bits.append("代号 " + code)
        lvl = str(ed.get("level") or "").strip()
        if lvl and not boss:
            meta_bits.append("级别：" + lvl)

        if boss:
            if rec.get("is_r15"):
                meta_bits.append("R14 首领 / R15 隐秘核心（同局可重复遭遇）")
            else:
                meta_bits.append("R14 首领")
        elif summon:
            meta_bits.append("首领伴生 / 召唤单位")
        else:
            rnames = [observatory._ROLE_LABELS.get(r, r) for r in ("special", "elite", "normal", "fixed") if r in rec["roles"]]
            if bounty:
                rnames.append("悬赏敌人")
            if rnames:
                meta_bits.append("归类：" + " / ".join(rnames))

        meta_bits.append("空中单位" if rec.get("fly") else "地面单位")
        apply_way = str(ed.get("apply_way") or "").strip()
        if apply_way:
            meta_bits.append("攻击方式：" + apply_way)
        dmgs = (
            [_DMG_CODE_CN.get(x, x) for x in (boss.get("damage") or ())]
            if (boss and boss.get("damage"))
            else list(ed.get("damage") or ())
        )
        if dmgs:
            meta_bits.append("伤害：" + "/".join(dmgs))
        races = list(ed.get("races") or ())
        if races:
            meta_bits.append("种族：" + "/".join(races))

        mlbl = QtWidgets.QLabel("  ·  ".join(meta_bits))
        mlbl.setObjectName("encNote")
        mlbl.setFont(sans_font(12))
        mlbl.setWordWrap(True)
        mlbl.setMinimumWidth(0)
        mlbl.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        mid.addWidget(mlbl)

        if boss and boss.get("summary"):
            sl = QtWidgets.QLabel(str(boss["summary"]))
            sl.setWordWrap(True)
            sl.setMinimumWidth(0)
            sl.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
            sl.setFont(sans_font(12, bold=True))
            sl.setStyleSheet("color:%s; background:transparent;" % _C["accent_cyan"])
            mid.addWidget(sl)
        elif rec.get("parent_boss"):
            prow = QtWidgets.QHBoxLayout()
            plb = QtWidgets.QLabel("伴生首领：")
            plb.setObjectName("encDim")
            plb.setFont(sans_font(11))
            prow.addWidget(plb)
            pbn = rec["parent_boss"]
            prow.addWidget(self._make_link_btn(pbn, lambda x=pbn: self.show_enemy(x)))
            prow.addStretch(1)
            mid.addLayout(prow)
        hdr.addLayout(mid, 1)
        bl.addLayout(hdr)

        # 合并终极模拟数值：boss["stats"] > summon > seed-core/mob_overrides(attrs) > enemy-details.json(ed)
        st = {}
        if boss and isinstance(boss.get("stats"), dict):
            st.update(boss["stats"])
        elif summon:
            for k in ("hp", "atk", "def", "res"):
                if summon.get(k) is not None:
                    st[k] = summon[k]
        for k in ("hp", "atk", "def", "res", "factor"):
            if st.get(k) is None and attrs.get(k) is not None:
                st[k] = attrs[k]
        for k in (
            "hp", "atk", "def", "res", "ep_res", "ep_dmg_res",
            "interval", "speed", "weight", "range", "hp_regen",
            "life_cost", "block_cnt", "factor",
        ):
            if st.get(k) is None and ed.get(k) is not None:
                st[k] = ed[k]

        dim, hi, am = _C["text_dim"], _C["text_bright"], _C["accent_amber"]
        stat_fr = QtWidgets.QFrame()
        stat_fr.setObjectName("encStatBox")
        sfl = QtWidgets.QVBoxLayout(stat_fr)
        sfl.setContentsMargins(12, 8, 12, 8)
        if st:
            hp_v = st.get("hp")
            hp_disp = (
                "%s (%s)" % (observatory._fmt_boss_stat(hp_v), observatory._fmt_exact_int(hp_v))
                if (boss and hp_v is not None and float(hp_v) >= 10000)
                else observatory._fmt_boss_stat(hp_v)
            )
            core_items = [
                ("生命", hp_disp, am),
                ("攻击", observatory._fmt_boss_stat(st.get("atk")), hi),
                ("防御", observatory._fmt_boss_stat(st.get("def")), hi),
                ("法抗", observatory._fmt_boss_stat(st.get("res")), hi),
            ]
            if st.get("ep_res") and float(st["ep_res"]) > 0:
                core_items.append(("元素抗性", observatory._fmt_boss_stat(st["ep_res"]), _C["accent_cyan"]))
            if st.get("ep_dmg_res") and float(st["ep_dmg_res"]) > 0:
                core_items.append(("损伤抵抗", observatory._fmt_boss_stat(st["ep_dmg_res"]), _C["accent_cyan"]))
            s1 = " &nbsp;&nbsp; ".join(
                "<span style='white-space:nowrap;'><span style='color:%s;'>%s</span> "
                "<span style='color:%s;font-weight:700;'>%s</span></span>"
                % (dim, k, c, v)
                for k, v, c in core_items
            )

            extras = []
            if st.get("interval") is not None:
                extras.append(("攻击间隔", "%ss" % observatory._fmt_boss_stat(st["interval"]), hi))
            if st.get("speed") is not None:
                extras.append(("移速", observatory._fmt_boss_stat(st["speed"]), hi))
            if st.get("weight") is not None:
                extras.append(("重量", observatory._fmt_boss_stat(st["weight"]), hi))
            # 攻击距离 / 范围
            rng = st.get("range")
            if rng is not None and float(rng) > 0:
                extras.append(("攻击距离", "%s 格" % observatory._fmt_boss_stat(rng), _C["accent_cyan"]))
            elif apply_way in ("近战", "近战/远程", "不攻击"):
                extras.append(("攻击距离", apply_way, _C["text_secondary"]))
            if st.get("hp_regen") and float(st["hp_regen"]) > 0:
                extras.append(("生命回复", "%s/秒" % observatory._fmt_boss_stat(st["hp_regen"]), "#6BE585"))
            if st.get("block_cnt") and int(st["block_cnt"]) > 1:
                extras.append(("占用阻挡", str(int(st["block_cnt"])), am))
            if st.get("life_cost") is not None:
                extras.append(("目标生命扣除", str(int(st["life_cost"])), _C["text_secondary"]))
            if st.get("factor") is not None:
                extras.append(("数量系数", observatory._fmt_boss_stat(st["factor"]), _C["text_secondary"]))
            if eng is not None and ek and ek in eng.enemy_attrs:
                pw = eng.enemy_power(ek)
                if pw > 0:
                    extras.append(("战力分", observatory._fmt_boss_stat(round(pw)), _C["accent_cyan"]))

            if boss:
                html_s = (
                    "<span style='color:%s;font-weight:700;'>终极模拟 · R14 首领</span>"
                    " <span style='color:%s;'>（V3.1.1 正式服 · 4人共享血量，攻防为关卡基准）</span><br/>"
                    % (am, dim)
                ) + s1
            else:
                html_s = (
                    "<span style='color:%s;font-weight:700;'>终极模拟 · 卫戍基准面板</span>"
                    " <span style='color:%s;'>（实战逐回合叠加攻坚装备与移速加成）</span><br/>"
                    % (_C["accent_cyan"], dim)
                ) + s1
            if extras:
                s2 = " &nbsp;&nbsp; ".join(
                    "<span style='white-space:nowrap;'><span style='color:%s;'>%s</span> "
                    "<span style='color:%s;font-weight:700;'>%s</span></span>"
                    % (dim, k, c, v) for k, v, c in extras
                )
                html_s += "<br/>" + s2
            immunes = list(ed.get("immunes") or ())
            if immunes:
                html_s += (
                    "<br/><span style='color:%s;'>异常免疫</span> "
                    "<span style='color:%s;font-weight:700;'>%s</span>"
                    % (dim, _C["accent_pink"], " · ".join(_html.escape(x) for x in immunes))
                )
            ov_eff = ov_note or str(ed.get("override_note") or "").strip()
            if ov_eff and not boss:
                html_s += "<br/><span style='color:%s;'>• %s</span>" % (
                    _C["accent_cyan_bright"], _html.escape(ov_eff)
                )
            sec_st = (boss or {}).get("secret_stats") if boss else None
            if isinstance(sec_st, dict) and sec_st:
                shp = sec_st.get("hp")
                shp_disp = "%s (%s)" % (observatory._fmt_boss_stat(shp), observatory._fmt_exact_int(shp)) if shp else "—"
                html_s += (
                    "<br/><span style='color:%s;font-weight:700;'>终极模拟 · R15 隐秘核心</span><br/>"
                    "<span style='color:%s;'>生命</span> <span style='color:%s;font-weight:700;'>%s</span> &nbsp;&nbsp; "
                    "<span style='color:%s;'>攻击</span> <b>%s</b> &nbsp;&nbsp; "
                    "<span style='color:%s;'>防御</span> <b>%s</b> &nbsp;&nbsp; "
                    "<span style='color:%s;'>法抗</span> <b>%s</b>"
                    % (_C["accent_pink"], dim, _C["accent_pink"], shp_disp,
                       dim, observatory._fmt_boss_stat(sec_st.get("atk")),
                       dim, observatory._fmt_boss_stat(sec_st.get("def")),
                       dim, observatory._fmt_boss_stat(sec_st.get("res")))
                )
            if boss:
                html_s += (
                    "<br/><span style='color:%s;'>注：实战中所有敌人还会逐回合叠加「攻坚装备」攻血增益与高难移速加成。</span>"
                    % dim
                )
            sfl.addWidget(self._make_rich_lbl(html_s))
        else:
            sfl.addWidget(self._make_rich_lbl("<span style='color:%s;'>暂无基础数值数据</span>" % dim))
        bl.addWidget(stat_fr)
        self._detail_lay.addWidget(box)

        # 悬赏情报（110 名悬赏敌人）
        if bounty and (bounty.get("contracts") or ()):
            btb, btl = self._make_card_box()
            btl.addWidget(self._section_label(
                "悬赏情报（赏金 %s）" % _format_bounty_coin_badge(bounty), color=am
            ))
            esc = _html.escape
            clines = []
            for ct in bounty["contracts"]:
                c_title = esc(str(ct.get("title") or "悬赏"))
                c_coin = int(ct.get("coin") or 0)
                c_dur = esc(str(ct.get("duration") or ""))
                c_src = esc(str(ct.get("source") or ""))
                c_desc = esc(str(ct.get("desc") or ""))
                tags = []
                if c_coin > 0:
                    tags.append("<span style='color:%s;font-weight:700;'>+%d 资金</span>" % (am, c_coin))
                else:
                    tags.append("<span style='color:%s;'>0 资金</span>" % dim)
                if c_dur:
                    tags.append("<span style='color:%s;'>%s</span>" % (_C["accent_cyan"], c_dur))
                if c_src:
                    tags.append("<span style='color:%s;'>%s</span>" % (dim, c_src))
                clines.append(
                    "<div style='margin:3px 0;'><b>%s</b>　%s<br/>"
                    "<span style='color:%s;'>%s</span></div>"
                    % (c_title, " · ".join(tags), _C["text_secondary"], c_desc)
                )
            btl.addWidget(self._make_rich_lbl("<div style='line-height:155%%'>%s</div>" % "".join(clines)))
            self._detail_lay.addWidget(btb)

        if boss:
            if boss.get("mode_notes"):
                mb, mbl = self._make_card_box()
                mbl.addWidget(self._section_label("终极模拟与关卡修正"))
                mbl.addWidget(self._make_rich_lbl(
                    "<div style='line-height:155%%'>%s</div>"
                    % "".join("<div style='margin:2px 0;color:%s;'>• %s</div>"
                              % (_C["text_secondary"], observatory._fmt_boss_ability_html(n))
                              for n in boss["mode_notes"])
                ))
                self._detail_lay.addWidget(mb)
            if boss.get("description") or ed.get("description"):
                db, dbl = self._make_card_box()
                dbl.addWidget(self._section_label("档案简介"))
                dbl.addWidget(self._make_rich_lbl(
                    "<span style='color:%s;'>%s</span>"
                    % (_C["text_secondary"], _html.escape(str(boss.get("description") or ed.get("description") or "")))
                ))
                self._detail_lay.addWidget(db)
            if boss.get("abilities"):
                ab, abl = self._make_card_box()
                abl.addWidget(self._section_label("技能与特性"))
                abl.addWidget(self._make_rich_lbl(
                    "<div style='line-height:155%%'>%s</div>"
                    % "".join("<div style='margin:3px 0;'>• %s</div>" % observatory._fmt_boss_ability_html(a)
                              for a in boss["abilities"])
                ))
                self._detail_lay.addWidget(ab)
            if boss.get("secret_abilities"):
                sb, sbl = self._make_card_box()
                sbl.addWidget(self._section_label("隐秘核心强化（R15）", color=_C["accent_pink"]))
                sbl.addWidget(self._make_rich_lbl(
                    "<div style='line-height:155%%'>%s</div>"
                    % "".join("<div style='margin:3px 0;'>• %s</div>" % observatory._fmt_boss_ability_html(a)
                              for a in boss["secret_abilities"])
                ))
                self._detail_lay.addWidget(sb)
            if boss.get("summons"):
                smb, smbl = self._make_card_box()
                smbl.addWidget(self._section_label("伴生 / 召唤单位（点击查看详情）"))
                btns = []
                for sm in boss["summons"]:
                    snm = str(sm.get("name") or "")
                    skey = str(sm.get("icon") or sm.get("id") or "")
                    btns.append(self._make_link_btn(
                        "%s (HP %s)" % (snm, observatory._fmt_boss_stat(sm.get("hp"))),
                        lambda x=snm: self.show_enemy(x),
                        icon_pm=self._assets.enemy_pixmap(skey, size=20, radius=4),
                    ))
                smbl.addWidget(self._make_chip_grid(btns, cols=3))
                self._detail_lay.addWidget(smb)

            ef = self._enemy_waves.get("endgame_fixed_by_boss") or {}
            r14_f = [x for x in ((ef.get("14") or {}).get(nm) or ()) if x != nm]
            r15_f = [x for x in ((ef.get("15") or {}).get(nm) or ()) if x != nm]
            if r14_f or r15_f:
                fb, fbl = self._make_card_box()
                fbl.addWidget(self._section_label("终局固定伴随敌军"))
                for label, lst in (("R14 伴随", r14_f), ("R15 隐秘伴随", r15_f)):
                    if not lst:
                        continue
                    lb = QtWidgets.QLabel(label)
                    lb.setObjectName("encNote")
                    lb.setFont(sans_font(11, bold=True))
                    fbl.addWidget(lb)
                    fbtns = []
                    for fn in lst:
                        fcid = self._enemy_name_to_cid.get(fn)
                        if fcid:
                            frec = self._enemies_by_cid[fcid]
                            fbtns.append(self._make_link_btn(
                                fn, lambda x=fcid: self.show_enemy(x),
                                icon_pm=self._assets.enemy_pixmap(frec["key"], size=18, radius=3),
                            ))
                        else:
                            fl = QtWidgets.QLabel(fn)
                            fl.setObjectName("encNote")
                            fbtns.append(fl)
                    fbl.addWidget(self._make_chip_grid(fbtns, cols=3))
                self._detail_lay.addWidget(fb)
        else:
            # 非首领敌人：全面展示特性/技能与档案简介（不再出现“只有数值”的空白页，也不展示出怪波次归属）
            ab_list = []
            if summon and summon.get("abilities"):
                ab_list = list(summon["abilities"])
            elif ed.get("abilities"):
                ab_list = list(ed["abilities"])
            ab, abl = self._make_card_box()
            abl.addWidget(self._section_label("技能与特性"))
            if ab_list:
                alines = []
                for item in ab_list:
                    s_ab = str(item or "").strip()
                    if not s_ab:
                        continue
                    if len(s_ab) <= 10 and (s_ab.endswith("形态") or s_ab.endswith("阶段")):
                        alines.append(
                            "<div style='margin:6px 0 2px 0;color:%s;font-weight:700;'>【%s】</div>"
                            % (am, _html.escape(s_ab))
                        )
                    else:
                        alines.append("<div style='margin:3px 0;'>• %s</div>" % observatory._fmt_boss_ability_html(s_ab))
                abl.addWidget(self._make_rich_lbl("<div style='line-height:155%%'>%s</div>" % "".join(alines)))
            else:
                abl.addWidget(self._make_rich_lbl("<span style='color:%s;'>无特殊技能与机制（常规作战单位）。</span>" % dim))
            self._detail_lay.addWidget(ab)

            desc_txt = str(ed.get("description") or "").strip()
            brief_txt = str(ed.get("brief_desc") or "").strip()
            if desc_txt or brief_txt:
                db, dbl = self._make_card_box()
                dbl.addWidget(self._section_label("档案简介"))
                dparts = []
                if brief_txt and brief_txt != desc_txt:
                    dparts.append("<div style='margin-bottom:4px;'>%s</div>" % _html.escape(brief_txt))
                if desc_txt:
                    dparts.append("<div style='color:%s;'>%s</div>" % (_C["text_secondary"], _html.escape(desc_txt)))
                dbl.addWidget(self._make_rich_lbl("<div style='line-height:155%%'>%s</div>" % "".join(dparts)))
                self._detail_lay.addWidget(db)

    # ---- 4. 地图详情（不含战术备忘）------------------------------------------
    def _render_map_detail(self, mid):
        m = self._maps_by_id.get(mid)
        if not m:
            return
        label = observatory._stage_label(mid)
        self._hdr_detail.lbl_cn.setText("战场 " + label)
        self._hdr_detail.lbl_en.setText("BATTLEFIELD DOSSIER")

        w, tot, pct, in_pool = observatory._stage_weight_info(self._engine, mid)

        box, bl = self._make_card_box()
        hdr = QtWidgets.QHBoxLayout()
        tlbl = QtWidgets.QLabel("战场 " + label)
        tlbl.setFont(sans_font(18, bold=True))
        tlbl.setStyleSheet("color:%s; background:transparent;" % _C["text_bright"])
        hdr.addWidget(tlbl)
        hdr.addStretch(1)
        plbl = QtWidgets.QLabel(
            ("终极模拟随机池：%.2f%%（权重 %d/%d）" % (pct, w, tot)) if in_pool else "非终极模拟随机池"
        )
        plbl.setFont(condensed_font(12, bold=True))
        plbl.setStyleSheet("color:%s; background:transparent;"
                           % (_C["accent_amber"] if (in_pool and w <= 15) else (_C["accent_cyan"] if in_pool else _C["text_dim"])))
        hdr.addWidget(plbl)
        bl.addLayout(hdr)

        pm = self._assets.stage_pixmap(mid, width=608, height=342, radius=8)
        if pm is not None and not pm.isNull():
            img_lbl = QtWidgets.QLabel()
            img_lbl.setAlignment(QtCore.Qt.AlignCenter)
            img_lbl.setPixmap(pm)
            img_lbl.setStyleSheet("background:transparent; border:1px solid %s; border-radius:8px;"
                                  % _C["border_default"])
            bl.addWidget(img_lbl, 0, QtCore.Qt.AlignHCenter)

        stat_fr = QtWidgets.QFrame()
        stat_fr.setObjectName("encStatBox")
        sfl = QtWidgets.QHBoxLayout(stat_fr)
        sfl.setContentsMargins(12, 8, 12, 8)
        dim, hi, am = _C["text_dim"], _C["text_bright"], _C["accent_amber"]
        stats_html = " &nbsp;&nbsp;&nbsp; ".join([
            "<span style='color:%s;'>地面可部署</span> <span style='color:%s;font-weight:700;'>%d 格</span>"
            % (dim, hi, int(m.get("ground") or 0)),
            "<span style='color:%s;'>高台可部署</span> <span style='color:%s;font-weight:700;'>%d 格</span>"
            % (dim, _C["accent_cyan"] if m.get("high") else dim, int(m.get("high") or 0)),
            "<span style='color:%s;'>特殊地形格</span> <span style='color:%s;font-weight:700;'>%d 格</span>"
            % (dim, am if m.get("special") else dim, int(m.get("special") or 0)),
            "<span style='color:%s;'>地图编号</span> <span style='color:%s;font-weight:700;'>%s</span>"
            % (dim, _C["text_secondary"], mid.upper()),
        ])
        sfl.addWidget(self._make_rich_lbl(stats_html))
        bl.addWidget(stat_fr)
        self._detail_lay.addWidget(box)

        rules = m.get("terrain_rules") or []
        rb, rbl = self._make_card_box()
        rbl.addWidget(self._section_label("特殊地形规则"))
        if rules:
            rlines = [
                "<div style='margin:3px 0;'><span style='color:%s;font-weight:700;'>【%s ×%d】</span>　%s</div>"
                % (am, _html.escape(str(tr.get("name") or "")), int(tr.get("count") or 0),
                   _html.escape(str(tr.get("desc") or "")))
                for tr in rules
            ]
            rbl.addWidget(self._make_rich_lbl("<div style='line-height:155%%'>%s</div>" % "".join(rlines)))
        else:
            rbl.addWidget(self._make_rich_lbl("<span style='color:%s;'>无特殊地块机制（纯常规地面/高台地形）。</span>" % dim))
        self._detail_lay.addWidget(rb)

    # ---- 5. 盟约详情（分级换行效果 + 干员卡片含所属盟约 + 自选区分，无转职装备）
    def _build_pact_op_flow(self, op_names, cur_pact, is_diy_group=False):
        core = self._planner.core
        fbox = _EncFlowBox(min_col_w=114, max_col_w=134, gap=8, margins=(0, 2, 0, 4))
        for on in op_names:
            od = core.ops.get(on)
            if not od:
                continue
            pacts = list(od.get("pacts") or ())
            pids = [self._planner._pact_id.get(pn, "") for pn in pacts]
            meta = {
                "title": on,
                "tier": int(od.get("tier") or (5 if is_diy_group else 1)),
                "price": od.get("price", 0),
                "head": od.get("head") or "",
                "diy": bool(od.get("diy")),
                "pacts": pacts,
                "pact_ids": pids,
                "core_set": self._core_pact_names,
                "cur_pact": cur_pact,
            }
            card = _EncCardTile(on, "pact_op", meta, self._assets, height=144, parent=fbox)
            if is_diy_group:
                card.setToolTip("自选 6★ 干员 · 点击查看 5阶/6阶模组对比与详情")
            else:
                card.setToolTip("赛季预设干员 · 点击前往「配队」页定位该干员")
            card.clicked.connect(lambda x=on: self.show_operator(x))
            card.show()
            fbox._flow.addWidget(card)
        self._detail_flow_boxes.append(fbox)
        return fbox

    def _render_pact_detail(self, pact_name):
        core = self._planner.core
        pact = next((p for p in (core.data.get("pacts") or ()) if p.get("name") == pact_name), None)
        if not pact:
            return
        self._hdr_detail.lbl_cn.setText(pact_name)
        self._hdr_detail.lbl_en.setText("COVENANT DOSSIER")

        is_core = bool(pact.get("core"))
        preset_ops = list(self._pact_preset_ops.get(pact_name) or ())
        diy_ops = list(self._pact_diy_ops.get(pact_name) or ())
        diy_ops.sort(key=lambda n: (int((core.ops.get(n) or {}).get("tier") or 5), n))

        box, bl = self._make_card_box()
        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(14)
        pic = QtWidgets.QLabel()
        pic.setFixedSize(62, 62)
        pic.setAlignment(QtCore.Qt.AlignCenter)
        pm = self._assets.pact_pixmap(pact.get("id") or "", size=48)
        if pm is not None:
            pic.setPixmap(pm)
        pcol = _C["accent_amber"] if is_core else _C["accent_cyan"]
        pic.setStyleSheet("border: 2px solid %s; border-radius: 8px; background: %s;" % (pcol, _C["bg_well"]))
        hdr.addWidget(pic, 0, QtCore.Qt.AlignTop)

        mid = QtWidgets.QVBoxLayout()
        mid.setSpacing(5)
        nlbl = QtWidgets.QLabel(pact_name)
        nlbl.setFont(sans_font(18, bold=True))
        nlbl.setStyleSheet("color:%s; background:transparent;" % _C["text_bright"])
        mid.addWidget(nlbl)
        mlbl = QtWidgets.QLabel("核心盟约" if is_core else "次要盟约")
        mlbl.setObjectName("encNote")
        mlbl.setFont(sans_font(12))
        mid.addWidget(mlbl)
        hdr.addLayout(mid, 1)
        bl.addLayout(hdr)
        self._detail_lay.addWidget(box)

        eff_html = _format_pact_effect_html(pact)
        if eff_html:
            eb, ebl = self._make_card_box()
            ebl.addWidget(self._section_label("盟约效果"))
            ebl.addWidget(self._make_rich_lbl(eff_html))
            self._detail_lay.addWidget(eb)

        if preset_ops:
            ob, obl = self._make_card_box()
            obl.addWidget(self._section_label("赛季预设干员（点击前往配队页定位）"))
            obl.addWidget(self._build_pact_op_flow(preset_ops, pact_name, is_diy_group=False))
            self._detail_lay.addWidget(ob)

        if diy_ops:
            db, dbl = self._make_card_box()
            dbl.addWidget(self._section_label(
                "自选 6★ 干员（与预设干员区分 · 点击查看自选详情与模组对比）",
                color=_C["accent_amber"],
            ))
            dbl.addWidget(self._build_pact_op_flow(diy_ops, pact_name, is_diy_group=True))
            self._detail_lay.addWidget(db)

    # ---- 6. 波次特性详情 -----------------------------------------------------
    def _render_type_detail(self, type_name):
        t = self._types_by_name.get(type_name)
        if not t:
            return
        self._hdr_detail.lbl_cn.setText(type_name)
        self._hdr_detail.lbl_en.setText("WAVE TRAIT DOSSIER")

        box, bl = self._make_card_box()
        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(14)
        pic = QtWidgets.QLabel()
        pic.setFixedSize(58, 58)
        pic.setAlignment(QtCore.Qt.AlignCenter)
        pm = self._assets.type_pixmap(type_name, size=44)
        if pm is not None:
            pic.setPixmap(pm)
        pic.setStyleSheet("border: 2px solid %s; border-radius: 8px; background: %s;"
                          % (_C["accent_cyan"], _C["bg_well"]))
        hdr.addWidget(pic, 0, QtCore.Qt.AlignTop)

        mid = QtWidgets.QVBoxLayout()
        mid.setSpacing(5)
        nlbl = QtWidgets.QLabel("%s　[%s]" % (type_name, t.get("short") or t.get("code") or ""))
        nlbl.setFont(sans_font(18, bold=True))
        nlbl.setStyleSheet("color:%s; background:transparent;" % _C["text_bright"])
        mid.addWidget(nlbl)
        tip = str(t.get("tip") or "").strip()
        if tip:
            mid.addWidget(self._make_rich_lbl(
                "<span style='color:%s;'>%s</span>" % (_C["text_secondary"], _html.escape(tip)), size=13
            ))
        hdr.addLayout(mid, 1)
        bl.addLayout(hdr)
        self._detail_lay.addWidget(box)

        role_cn_map = {"S": "特训", "E": "精英", "N": "普通"}
        for hf, sec_title in (("first", "前半区波次（R1 ~ R7）"), ("second", "后半区波次（R8 ~ R15）")):
            groups = list(self._type_groups.get((type_name, hf)) or ())
            if not groups:
                continue
            gb, gbl = self._make_card_box()
            gbl.addWidget(self._section_label("%s · 共 %d 组（点击敌人查看详情）" % (sec_title, len(groups))))
            for grp in groups:
                sub_fr = QtWidgets.QFrame()
                sub_fr.setObjectName("encStatBox")
                sv = QtWidgets.QVBoxLayout(sub_fr)
                sv.setContentsMargins(10, 7, 10, 7)
                sv.setSpacing(5)

                gh = QtWidgets.QHBoxLayout()
                gn = QtWidgets.QLabel("#%d  %s" % (int(grp.get("group_index") or 0), grp.get("name") or ""))
                gn.setFont(sans_font(12, bold=True))
                gn.setStyleSheet("color:%s; background:transparent;" % _C["text_bright"])
                gh.addWidget(gn)
                gh.addStretch(1)
                gmeta = QtWidgets.QLabel("%s · 概率 %.1f%%" % (
                    grp.get("terrain") or "地面", float(grp.get("prob") or 0.0) * 100.0
                ))
                gmeta.setObjectName("encDim")
                gmeta.setFont(condensed_font(11))
                gh.addWidget(gmeta)
                sv.addLayout(gh)

                erow = QtWidgets.QHBoxLayout()
                erow.setSpacing(6)
                slots = grp.get("slots") or {}
                skeys = grp.get("slot_keys") or {}
                for sc in ("S", "E", "N"):
                    enm = str(slots.get(sc) or "").strip()
                    ek = str(skeys.get(sc) or "").strip()
                    if not enm:
                        continue
                    erow.addWidget(self._make_link_btn(
                        "%s %s" % (role_cn_map[sc], enm),
                        lambda x=ek or enm: self.show_enemy(x),
                        icon_pm=self._assets.enemy_pixmap(ek, size=18, radius=3),
                    ), 1)
                sv.addLayout(erow)
                gbl.addWidget(sub_fr)
            self._detail_lay.addWidget(gb)

    # ------------------------------------------------------------------ 主题与窗口事件
    def showEvent(self, ev):    # noqa: N802
        super().showEvent(ev)
        if getattr(self, "_theme_dirty", False):
            self._theme_dirty = False
            self._apply_style()
        QtCore.QTimer.singleShot(0, self._grid_box.sync_height)
        if self._detail_flow_boxes:
            QtCore.QTimer.singleShot(0, self._sync_detail_flows)

    def _parent_has_qss(self):
        try:
            p = self.parentWidget()
            return bool(p is not None and str(p.styleSheet() or "").strip())
        except Exception:
            return False

    def _apply_style(self, force=False):
        theme_sig = (_C["bg_canvas"], _C["accent_cyan"], _C["text_primary"])
        self._theme_dirty = False
        if not force and getattr(self, "_styled_theme_sig", None) == theme_sig:
            return
        self._styled_theme_sig = theme_sig
        self.setUpdatesEnabled(False)
        try:
            css = _QSS_ENC % _C
            if self._parent_has_qss():
                full_qss = scale_qss(css)
            else:
                full_qss = build_stylesheet() + "\n" + scale_qss(css)
            self.setStyleSheet(full_qss)

            hdr_rm = 56 if is_closure() else (44 if is_ursus() else 38)
            for _hl in (getattr(self, "_lay_f_hdr", None),
                        getattr(self, "_lay_g_hdr", None),
                        getattr(self, "_lay_d_hdr", None)):
                if _hl is not None:
                    _hl.setContentsMargins(0, 0, hdr_rm, 4)

            if getattr(self, "_hdr_filters", None) is not None:
                _fw = self._filter_panel.width() if getattr(self, "_filter_panel", None) is not None else 268
                self._hdr_filters.lbl_en.setVisible(_fw >= 228)
            for _w in (getattr(self, "_filter_rail", None), getattr(self, "btn_collapse_filter", None)):
                if _w is not None:
                    _w.update()
            for hdr in self.findChildren(ZoneHeader):
                if hasattr(hdr, "apply_theme"):
                    hdr.apply_theme()

            for cards in self._sub_shown_cards.values():
                for c in cards:
                    c.update()
            if getattr(self, "_prewarm_started", False) and not self._prewarm_stop.is_set():
                self._prewarm_done = False
                self._prewarm_render_tabs = ["diy", "strategies", "maps", "enemies", "pacts", "types"]
                self._prewarm_render_queue = []
                if self._prewarm_timer is not None and not self._prewarm_timer.isActive():
                    self._prewarm_timer.start()
            if self._current_detail is not None:
                st, iid = self._current_detail
                self.open_detail(st, iid, push_history=False)
        finally:
            self.setUpdatesEnabled(True)
        self.update()
