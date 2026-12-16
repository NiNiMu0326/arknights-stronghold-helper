# -*- coding: utf-8 -*-
# 卫戍协议阵容规划器（类云顶之弈布局）+ 商店高亮 overlay。
# 用法: python src/planner_app.py
# 左侧：类型 / 核心盟约 / 附加盟约 / 阶数 四行筛选 → 卡片网格；右侧：阵容与盟约实时统计。
# 小队：多套队伍存在 squads.json（顶栏第二行切换 / 新建 / 重命名 / 删除，改动自动保存）。
# overlay 透明置顶穿透，D 卡时高亮池内条目。仅读屏分析，不修改游戏、不自动点击。
from collections import Counter
import difflib
import html as _html
import json
import math
import os
import queue
import re
import shutil
import sys
import threading
import time

import cv2
import numpy as np
import pyautogui
from PyQt5 import QtCore, QtGui, QtWidgets
from rapidocr_onnxruntime import RapidOCR

import auto_flow
import ban_tracker
import encyclopedia
import hotkeys
import match_watch
import observatory
import op_search
import pacts_core
from pacts_core import Core, data_file, imread_unicode, resource_dir, user_dir
import updater
import version
from ui_theme import (
    DEFAULT_THEME,
    SPACE,
    THEME_NAMES,
    THEME_ORDER,
    TIER_COLORS,
    TOKENS,
    ArknightsCanvas,
    CollapsedSideRail,
    HighlightCheckBox,
    PactProgressWidget,
    PriorityBadge,
    SidebarCollapseButton,
    SkewFilterButton,
    TopHazardBar,
    ZoneHeader,
    ZoneSurface,
    apply_palette,
    apply_window_chrome_theme,
    build_stylesheet,
    chamfer_path,
    condensed_font,
    current_theme,
    draw_diagonal_stripes,
    draw_rivet,
    draw_sparkle,
    draw_y2k_bar,
    ensure_fonts,
    font_px,
    install_line_edit_arrow_nav,
    is_closure,
    is_ursus,
    lerp_color,
    normalize_theme,
    pixel_font,
    qss_px,
    sans_font,
    scale_px,
    set_theme,
    set_ui_scale,
)

RES_DIR = resource_dir()
HEAD_DIR = os.path.join(RES_DIR, "assets", "stronghold", "head")
WEAPON_DIR = os.path.join(RES_DIR, "assets", "stronghold", "weapon")
APP_NAME = "卫戍助手"
APP_ICON_ICO = os.path.join(RES_DIR, "assets", "app_icon.ico")
APP_ICON_PNG = os.path.join(RES_DIR, "assets", "app_icon.png")
_APP_ICON_CACHE = None


def load_app_icon():
    """加载应用多分辨率图标（优先 .ico，回退 .png），用于窗口标题栏、弹窗与 Windows 任务栏。"""
    global _APP_ICON_CACHE
    if _APP_ICON_CACHE is not None:
        return _APP_ICON_CACHE
    icon = QtGui.QIcon()
    for p in (APP_ICON_ICO, APP_ICON_PNG):
        if os.path.isfile(p):
            ic = QtGui.QIcon(p)
            if not ic.isNull():
                icon = ic
                break
    _APP_ICON_CACHE = icon
    return icon

# 阵容不设上限：用户要求"所有东西全选都可以"。游戏里 8 格是战斗限制，规划阶段不限制更灵活。

# 干员图鉴紧凑竖卡（贴近 72×72 原图分辨率避免拉伸发糊）：主网格 88×112，右侧编队槽基准 84×104（动态等比例缩放）
CARD_W, CARD_H = 88, 112
SQUAD_CARD_W, SQUAD_CARD_H = 84, 104
SQUAD_CARD_ASPECT = 1.16
AVATAR = 72
GRID_GAP = 8
RIGHT_W = 452
LEFT_W = 268


def compute_squad_grid_metrics(avail_w, gap=6):
    """按编队视口可用宽度计算列数与等比例卡片尺寸 (cols, cw, ch)，铺满宽度且不拉伸变形。"""
    avail_w = max(160, int(avail_w))
    max_cw = 104
    min_cw = 66
    cols = max(2, int(math.ceil((avail_w + gap) / float(max_cw + gap))))
    # 常规编队栏宽度下（约 306~440px）优先保持经典 4 列（保证单卡宽 >= 72px）
    if cols == 3 and (avail_w - 3 * gap) // 4 >= 72:
        cols = 4
    while cols > 2 and (avail_w - (cols - 1) * gap) // cols < min_cw:
        cols -= 1
    cw = max(min_cw, (avail_w - (cols - 1) * gap) // cols)
    ch = max(76, int(round(cw * SQUAD_CARD_ASPECT)))
    return cols, cw, ch
POLL_MS = 60                 # 轮询间隔：只截一条 44px 高的指纹带（PC 实测 BitBlt <1ms），按 D 刷新响应更快

# ---- 小队存档（squads.json，UTF-8）------------------------------------------
DATA_DIR = user_dir()
SQUAD_FILE = os.path.join(DATA_DIR, "squads.json")
SQUAD_BAK = os.path.join(DATA_DIR, "squads.bak.json")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
SQUAD_VERSION = 1
SQUAD_SAVE_DELAY = 300       # 选区变化后多久落盘（毫秒，防抖：连点卡片只写一次）

TIER_NAMES = {1: "一阶", 2: "二阶", 3: "三阶", 4: "四阶", 5: "五阶", 6: "六阶"}


_PM_CACHE = {}


def asset_pix(kind, stem):
    """头像/装备原图缓存。kind: 'op' | 'wp'

    缓存 key 带主题 id：缺图时的占位底色是按 TOKENS["bg_surface"] 涂的，不分区就会在切主题后
    继续返回上一个主题的底色。
    """
    try:
        _tid = current_theme()
    except Exception:
        _tid = ""
    key = (kind, stem, _tid)
    pm = _PM_CACHE.get(key)
    if pm is not None:
        return pm
    folder = HEAD_DIR if kind == "op" else WEAPON_DIR
    path = os.path.join(folder, (stem or "") + ".webp") if stem else ""
    pm = QtGui.QPixmap(path) if (path and os.path.isfile(path)) else QtGui.QPixmap()
    if pm.isNull() and kind in ("op", "wp"):
        pm = QtGui.QPixmap(AVATAR, AVATAR)
        pm.fill(QtGui.QColor(TOKENS["bg_surface"]))
    _PM_CACHE[key] = pm
    return pm


def _clear_layout(lay):
    while lay.count():
        item = lay.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()


def _build_full_test_squad(core=None):
    """构建内置「全干员全装备（测试）」编队（含全部预设干员 + 全部自选 6★ 干员 + 全部装备）。"""
    if core is not None:
        ops_list = sorted(
            core.ops.values(),
            key=lambda o: (int(o.get("tier") or 1), 1 if o.get("diy") else 0, str(o.get("name") or "")),
        )
        wps_list = sorted(
            core.weapons.values(),
            key=lambda w: (int(w.get("tier") or 1), str(w.get("name") or "")),
        )
    else:
        ops_list, wps_list = [], []
        try:
            with open(data_file("stronghold-data.json"), encoding="utf-8") as f:
                raw = json.load(f)
            ops_list = sorted(
                raw.get("ops") or [],
                key=lambda o: (int(o.get("tier") or 1), 1 if o.get("diy") else 0, str(o.get("name") or "")),
            )
            wps_list = sorted(
                raw.get("weapons") or [],
                key=lambda w: (int(w.get("tier") or 1), str(w.get("name") or "")),
            )
        except Exception:
            pass
    op_names = list(dict.fromkeys(str(o["name"]) for o in ops_list if o.get("name")))
    wp_names = list(dict.fromkeys(str(w["name"]) for w in wps_list if w.get("name")))
    return {
        "id": "s_test_all",
        "name": "全干员全装备（测试）",
        "ops": op_names,
        "weapons": wp_names,
        "order": op_names + wp_names,
        "equips": {},
        "muted": [],
        "keys": [],
    }


def default_squad_data(core=None):
    """第一次启动 / 存档重建时的内容：默认空小队 + 全干员全装备（测试）编队（含全部自选干员）。"""
    return {
        "version": SQUAD_VERSION,
        "current": "s1",
        "squads": [
            {"id": "s1", "name": "默认小队", "ops": [], "weapons": [],
             "order": [], "equips": {}, "muted": [], "keys": []},
            _build_full_test_squad(core),
        ],
    }


def _squad_id_at(i):
    return "s%d" % (i + 1)


def normalize_squad_data(data):
    """把读到的任意 dict 收拾成合法结构；完全不合法返回 None（由调用方重建）。"""
    if not isinstance(data, dict):
        return None
    squads = data.get("squads")
    if not isinstance(squads, list) or not squads:
        return None
    out, seen = [], set()
    for i, s in enumerate(squads):
        if not isinstance(s, dict):
            continue
        sid = s.get("id")
        sid = str(sid) if sid else _squad_id_at(i)
        while sid in seen:
            sid += "_"
        name = s.get("name")
        name = str(name).strip() if name else "小队 %d" % (i + 1)
        ops = list(dict.fromkeys(n for n in (s.get("ops") or []) if isinstance(n, str)))
        wps = list(dict.fromkeys(n for n in (s.get("weapons") or []) if isinstance(n, str)))
        member_set = set(ops) | set(wps)
        raw_order = [n for n in (s.get("order") or []) if isinstance(n, str) and n in member_set]
        order = list(dict.fromkeys(raw_order))
        for n in ops + wps:
            if n not in order:
                order.append(n)
        raw_eq = s.get("equips") if isinstance(s.get("equips"), dict) else {}
        equips = {}
        op_set = set(ops)
        for op_n, wlist in raw_eq.items():
            if not isinstance(op_n, str) or op_n not in op_set or not isinstance(wlist, list):
                continue
            clean_w = [w for w in wlist if isinstance(w, str) and w.strip()]
            lim = Core.max_equip_slots(op_n)
            if lim is not None:
                clean_w = clean_w[:lim]
            if clean_w:
                equips[op_n] = clean_w
        # muted: 阵容里"临时关掉高亮"的名字（不影响阵容本身和盟约统计）。
        # keys: 阵容里标为「关键」档位（金色重点高亮）的名字；未标者默认「追踪」档位。
        muted = [n for n in (s.get("muted") or []) if isinstance(n, str)]
        keys = [n for n in (s.get("keys") or []) if isinstance(n, str)]
        seen.add(sid)
        out.append({"id": sid, "name": name,
                    "ops": ops,
                    "weapons": wps,
                    "order": order,
                    "equips": equips,
                    "muted": list(dict.fromkeys(muted)),
                    "keys": list(dict.fromkeys(keys))})
    if not out:
        return None
    cur = data.get("current")
    ids = [s["id"] for s in out]
    if cur not in ids:
        cur = ids[0]
    return {"version": SQUAD_VERSION, "current": cur, "squads": out}


def load_squads(path=None, backup=None, core=None):
    """读小队存档，返回 (data, status)，status ∈ {'ok', 'created', 'recovered'}。

    文件不存在 → 默认内容（created）；JSON 坏了 / 结构不对 → 先备份成 .bak.json
    再给默认内容（recovered）。任何情况都不抛异常，界面不会因为存档炸掉。
    """
    path = path or SQUAD_FILE
    backup = backup or SQUAD_BAK
    if not os.path.exists(path):
        return default_squad_data(core), "created"
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        data = normalize_squad_data(raw)
        if data is None:
            raise ValueError("bad squad data")
        return data, "ok"
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeDecodeError):
        # JSON 坏了 / 结构不对：这才是「坏档」，备份后用默认档重建
        try:
            shutil.copyfile(path, backup)
        except Exception:
            pass
        return default_squad_data(core), "recovered"
    except OSError:
        # 读不了（被别的程序独占、权限、网络盘断线）**不是**坏档：
        # 绝不能备份失败后还拿默认档把原文件覆盖掉 —— 那会一次性毁掉用户所有小队。
        return default_squad_data(core), "ioerror"
    except Exception:
        # 未预期的异常同样按"读不出来"处理（宁可本次不保存，也不覆盖用户的档）
        return default_squad_data(core), "ioerror"


def write_json_atomic(path, data):
    """先写同目录带 PID 的临时文件再 os.replace：写一半断电不会坏档，且避免双进程临时文件撞名。"""
    folder = os.path.dirname(os.path.abspath(path)) or "."
    tmp = os.path.join(folder, ".%s.%d.tmp" % (os.path.basename(path), os.getpid()))
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        raise


def load_settings(path=None):
    """读取用户偏好（逐字段独立容错，单个字段损坏不连坐其余正常配置）。

    自动 D 牌仅保存总开关（auto_roll），运行态（active）每次启动恒为待机，需游戏内按热键触发。
    """
    p = path or SETTINGS_FILE
    out = {
        "run_as_admin": False,
        "auto_roll": False,
        "observatory_enabled": True,
        "obs_round_hud": True,
        "active_tab": "observatory",
        "theme": DEFAULT_THEME,
        "autoroll_mode": "single",
        "autoroll_stop_tier": "any",
        "autoroll_hit_action": "stop",
        "autoroll_speed": "balance",
        "autoroll_show_indicator": True,
        "hotkey_autoroll": hotkeys.DEFAULT_HOTKEYS["autoroll"],
        "hotkey_capture": hotkeys.DEFAULT_HOTKEYS["capture"],
        "window_geometry": "",
        "window_size": "",
        "settings_dialog_geometry": "",
    }
    try:
        if not os.path.exists(p):
            return out
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return out
    if not isinstance(raw, dict):
        return out

    for bk in ("run_as_admin", "auto_roll", "observatory_enabled", "obs_round_hud", "autoroll_show_indicator"):
        if bk in raw:
            out[bk] = bool(raw[bk])
    for _gk in ("window_geometry", "window_size", "settings_dialog_geometry"):
        if _gk in raw:
            out[_gk] = str(raw.get(_gk) or "")
    if "theme" in raw:
        out["theme"] = normalize_theme(raw["theme"])
    if raw.get("active_tab") in ("roster", "observatory", "encyclopedia"):
        out["active_tab"] = raw["active_tab"]
    _mode_raw = raw.get("autoroll_mode")
    if _mode_raw == "always":          # 旧的"持续开关"模式已去掉，按"本局有效"接
        _mode_raw = "match"
    if _mode_raw in auto_flow.AutoRollController.MODES:
        out["autoroll_mode"] = _mode_raw
    if raw.get("autoroll_stop_tier") in auto_flow.AutoRollController.STOP_TIERS:
        out["autoroll_stop_tier"] = raw["autoroll_stop_tier"]
    if raw.get("autoroll_hit_action") in auto_flow.AutoRollController.HIT_ACTIONS:
        out["autoroll_hit_action"] = raw["autoroll_hit_action"]
    _spd_raw = raw.get("autoroll_speed")
    if _spd_raw == "fast":             # 旧的"快速"档已去掉，合并进"极速→快速"（turbo）档
        _spd_raw = "turbo"
    if _spd_raw in auto_flow.AutoRollController.SPEED_TIERS:
        out["autoroll_speed"] = _spd_raw
    for _hk_key, _hk_act in (("hotkey_autoroll", "autoroll"), ("hotkey_capture", "capture")):
        if _hk_key in raw:
            _raw_hk = raw.get(_hk_key)
            if isinstance(_raw_hk, str) and not _raw_hk.strip():
                out[_hk_key] = ""
            else:
                out[_hk_key] = hotkeys.normalize_hotkey(
                    _raw_hk, hotkeys.DEFAULT_HOTKEYS[_hk_act]
                )
    return out


def needs_auto_elevate(cfg_or_path=None):
    """是否需要在启动前按需自动提权（开启了「默认以管理员身份运行」或「自动 D 牌」）。"""
    cfg = cfg_or_path if isinstance(cfg_or_path, dict) else load_settings(cfg_or_path)
    return bool(cfg.get("run_as_admin") or cfg.get("auto_roll"))


def _settings_file_broken(p):
    """settings.json「存在但读不出来」（编码错/JSON 坏/非对象/被独占）→ True。

    load_settings 把"文件不存在（该用默认值）"和"文件在但读不出（绝不能用默认值）"合并成
    同一份默认字典返回，而 save_settings 是"读-改-整份写回"。两者一配，就是一次读失败把
    主题/热键/自动化开关/窗口位置全部覆盖成默认值（关窗必然写一次，所以必踩）。
    写盘前先单独判一次：读不出来就一个字都不写。
    """
    try:
        if not os.path.exists(p):
            return False
    except OSError:
        return False
    try:
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
        return not isinstance(raw, dict)
    except Exception:
        return True


_SETTINGS_BAK_DONE = set()


def _settings_backup_broken(p):
    """坏档只备份一次（settings.json.bad-<时间>），别每次操作都堆一份。"""
    try:
        key = os.path.abspath(p)
    except Exception:
        key = str(p)
    if key in _SETTINGS_BAK_DONE:
        return ""
    _SETTINGS_BAK_DONE.add(key)
    try:
        dst = "%s.bad-%s" % (key, time.strftime("%Y%m%d-%H%M%S"))
        shutil.copyfile(key, dst)
        return dst
    except Exception:
        return ""


def save_settings(patch, path=None):
    p = path or SETTINGS_FILE
    try:
        if _settings_file_broken(p):
            # 坏档/被占用：宁可这次不保存，也绝不拿默认值覆盖用户的配置
            _settings_backup_broken(p)
            return False
        cur = load_settings(p)
        if isinstance(patch, dict):
            if "run_as_admin" in patch:
                cur["run_as_admin"] = bool(patch["run_as_admin"])
            if "auto_roll" in patch:
                cur["auto_roll"] = bool(patch["auto_roll"])
            if "observatory_enabled" in patch:
                cur["observatory_enabled"] = bool(patch["observatory_enabled"])
            if "obs_round_hud" in patch:
                cur["obs_round_hud"] = bool(patch["obs_round_hud"])
            if patch.get("active_tab") in ("roster", "observatory", "encyclopedia"):
                cur["active_tab"] = patch["active_tab"]
            if "theme" in patch:
                cur["theme"] = normalize_theme(patch["theme"])
            if patch.get("autoroll_mode") in auto_flow.AutoRollController.MODES:
                cur["autoroll_mode"] = patch["autoroll_mode"]
            if patch.get("autoroll_stop_tier") in auto_flow.AutoRollController.STOP_TIERS:
                cur["autoroll_stop_tier"] = patch["autoroll_stop_tier"]
            if patch.get("autoroll_hit_action") in auto_flow.AutoRollController.HIT_ACTIONS:
                cur["autoroll_hit_action"] = patch["autoroll_hit_action"]
            if patch.get("autoroll_speed") in auto_flow.AutoRollController.SPEED_TIERS:
                cur["autoroll_speed"] = patch["autoroll_speed"]
            if "autoroll_show_indicator" in patch:
                cur["autoroll_show_indicator"] = bool(patch["autoroll_show_indicator"])
            for _hk_key, _hk_act in (("hotkey_autoroll", "autoroll"), ("hotkey_capture", "capture")):
                if _hk_key in patch:
                    _raw_hk = patch.get(_hk_key)
                    if isinstance(_raw_hk, str) and not _raw_hk.strip():
                        cur[_hk_key] = ""
                    else:
                        cur[_hk_key] = hotkeys.normalize_hotkey(
                            _raw_hk, hotkeys.DEFAULT_HOTKEYS[_hk_act]
                        )
            for _gk in ("window_geometry", "window_size", "settings_dialog_geometry"):
                if _gk in patch:
                    cur[_gk] = str(patch.get(_gk) or "")
        write_json_atomic(p, cur)
        return True
    except Exception as _e:
        try:
            Worker._diag("save_settings EXC %r" % (_e,))
        except Exception:
            pass
        return False


# ---- 字号缩放系数 ------------------------------------------------------------
# 界面里所有字号都是"设计尺寸 × ui_theme.UI_SCALE"，不是写死的 px。系数在启动时算一次：
#   · 显示器因子 min(屏宽/1920, 屏高/1080)   —— 4K 上文字不会变针尖，1366x768 上不会挤爆
#   · 窗口因子：上次用的窗口窄于 1200 时再缩到 0.95（紧凑布局里别把文字裁掉）
#   · 结果夹在 0.90 ~ 1.25（保守区间：界面里还有很多写死的固定高度），且只影响字号；
#     布局该 reflow 还是按断点走（大窗口 = 更多内容，而不是更大的字）
def compute_ui_scale(screen_w=1920, screen_h=1080, window_w=1600):
    """字号缩放系数（显示器 + 常用窗口宽度的加权）。"""
    try:
        disp = min(float(screen_w) / 1920.0, float(screen_h) / 1080.0)
    except Exception:
        disp = 1.0
    disp = max(0.90, min(1.25, disp))
    win = 0.95 if (window_w and float(window_w) < 1200.0) else 1.0
    return max(0.90, min(1.25, disp * win))


def parse_window_size(text, default=(1600, 900)):
    """"1600x900" 这种记录 -> (1600, 900)；坏值回落默认。"""
    try:
        w, h = str(text or "").lower().split("x")
        return max(320, int(w)), max(240, int(h))
    except Exception:
        return default


# ---- 窗口几何记忆（位置 / 大小 / 是否最大化）--------------------------------
# 存进 settings.json：QWidget.saveGeometry() 的 base64 串。restoreGeometry 自己会把
# "上次在副屏、这台机器副屏没了" 这类越界位置夹回可见区域，所以不做额外校验。
def save_window_geometry(widget, key, path=None):
    """把某个窗口的几何写进设置文件（位置/大小/最大化）。失败静默，绝不影响关窗流程。"""
    try:
        blob = bytes(widget.saveGeometry().toBase64()).decode("ascii")
    except Exception:
        return False
    return save_settings({key: blob}, path)


def restore_window_geometry(widget, cfg, key, default_size=None):
    """按设置文件里的记录恢复窗口几何；没有记录（或恢复失败）就用 default_size。"""
    blob = str(((cfg or {}).get(key)) or "")
    ok = False
    if blob:
        try:
            ok = bool(widget.restoreGeometry(QtCore.QByteArray.fromBase64(blob.encode("ascii"))))
        except Exception:
            ok = False
    if not ok and default_size:
        widget.resize(*default_size)
    return ok


# ---- 干员技能 / 天赋（悬停详情用）-----------------------------------------
# 数据来源：由 dev/sync_prts_data.py 从 PRTS 官方解包表同步生成 data/op-skills.json。
OPSKILL_FILE = data_file("op-skills.json")


def load_op_skills():
    """读技能表；文件缺失/坏掉就返回空表（界面只是少一段，不会崩）。"""
    try:
        if not os.path.exists(OPSKILL_FILE):
            return {}
        with open(OPSKILL_FILE, encoding="utf-8") as f:
            blob = json.load(f)
        ops = blob.get("ops") if isinstance(blob, dict) else None
        return ops if isinstance(ops, dict) else {}
    except Exception:
        return {}


# ---- 流式布局：chip 多时自动折行（附加盟约 16 个折成 2 行） ----------------
class FlowLayout(QtWidgets.QLayout):
    def __init__(self, parent=None, margin=0, h_spacing=6, v_spacing=6,
                 stretch_cols=False, min_col_w=200, max_col_w=284):
        super().__init__(parent)
        self._items = []
        self._h, self._v = h_spacing, v_spacing
        self._stretch_cols = bool(stretch_cols)
        self._min_col_w = int(min_col_w)
        self._max_col_w = int(max_col_w)
        self._cached_item_h = 0
        self._last_geo_sig = None
        self.setContentsMargins(margin, margin, margin, margin)

    @staticmethod
    def _item_h(item):
        """读取子控件真实推荐高度：隐藏控件的 QWidgetItem.sizeHint() 会返回 0，不能直接采信。"""
        w = item.widget() if item is not None else None
        if w is not None:
            h = int(w.sizeHint().height())
            if h <= 1:
                h = max(int(w.minimumHeight()), int(w.height()))
            return max(1, h)
        return max(1, int(item.sizeHint().height()))

    def addItem(self, item):
        self._items.append(item)
        if self._stretch_cols and self._cached_item_h <= 1:
            h = self._item_h(item)
            if h > 1:
                self._cached_item_h = h
        self._last_geo_sig = None

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        if 0 <= i < len(self._items):
            return self._items[i]
        return None

    def takeAt(self, i):
        if 0 <= i < len(self._items):
            it = self._items.pop(i)
            if not self._items:
                self._cached_item_h = 0
            self._last_geo_sig = None
            return it
        return None

    def expandingDirections(self):
        return QtCore.Qt.Orientations(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QtCore.QRect(0, 0, int(width), 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        m = self.contentsMargins()
        if self._stretch_cols:
            if not self._items:
                return QtCore.QSize(m.left() + m.right(), m.top() + m.bottom())
            h = self._cached_item_h if self._cached_item_h > 1 else self._item_h(self._items[0])
            return QtCore.QSize(self._min_col_w + m.left() + m.right(), h + m.top() + m.bottom())
        s = QtCore.QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s + QtCore.QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect, test_only):
        m = self.contentsMargins()
        n = len(self._items)
        if n == 0:
            return m.top() + m.bottom()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        if self._stretch_cols:
            h0 = self._cached_item_h if self._cached_item_h > 1 else self._item_h(self._items[0])
            if h0 > 1:
                self._cached_item_h = h0
            col_w = self._min_col_w
            if eff.width() > 0:
                avail = max(1, eff.width())
                ncols = max(1, (avail + self._h) // (self._min_col_w + self._h))
                col_w = min(self._max_col_w, max(self._min_col_w, (avail - (ncols - 1) * self._h) // ncols))
                if col_w > avail:
                    col_w = avail
                row_cols = max(1, (avail + self._h) // (col_w + self._h))
            else:
                row_cols = 1
            nrows = (n + row_cols - 1) // row_cols
            total_h = m.top() + nrows * h0 + max(0, nrows - 1) * self._v + m.bottom()
            if test_only:
                return total_h
            geo_sig = (eff.x(), eff.y(), eff.width(), n, col_w, h0)
            if geo_sig == self._last_geo_sig:
                return total_h
            self._last_geo_sig = geo_sig
            x0, y0 = eff.x(), eff.y()
            step_x, step_y = col_w + self._h, h0 + self._v
            sz = QtCore.QSize(col_w, h0)
            for i, it in enumerate(self._items):
                r, c = divmod(i, row_cols)
                it.setGeometry(QtCore.QRect(QtCore.QPoint(x0 + c * step_x, y0 + r * step_y), sz))
            return total_h
        x, y, line_h = eff.x(), eff.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            w = hint.width()
            h = hint.height()
            if line_h > 0 and x + w > eff.right() + 1:
                x = eff.x()
                y += line_h + self._v
                line_h = 0
            if not test_only:
                it.setGeometry(QtCore.QRect(QtCore.QPoint(x, y), QtCore.QSize(w, h)))
            x += w + self._h
            line_h = max(line_h, h)
        return y + line_h - rect.y() + m.bottom()


class FlowBox(QtWidgets.QWidget):
    """承载 FlowLayout 的容器：按自身宽度把高度锁成折行后的实际高度。"""

    def __init__(self, h_spacing=6, v_spacing=6, grid_bg=False,
                 stretch_cols=False, min_col_w=116, max_col_w=146, parent=None):
        super().__init__(parent)
        self._flow = FlowLayout(
            self, 0, h_spacing, v_spacing,
            stretch_cols=stretch_cols, min_col_w=min_col_w, max_col_w=max_col_w,
        )
        self._grid_bg = bool(grid_bg)
        sp = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        sp.setHeightForWidth(True)
        self.setSizePolicy(sp)
        self._syncing = False

    def paintEvent(self, e):
        if not self._grid_bg:
            super().paintEvent(e)
            return
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor(0, 0, 0, 0))
        p.end()

    def add_widget(self, w):
        self._flow.addWidget(w)

    def heightForWidth(self, width):
        """折行后的总高度（含本容器的上下 contentsMargins）。"""
        m = self.contentsMargins()
        inner = max(1, int(width) - m.left() - m.right())
        return self._flow.heightForWidth(inner) + m.top() + m.bottom()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.sync_height()

    def sync_height(self):
        if self._syncing:
            return
        w = self.width()
        if w <= 1:
            return
        self._syncing = True
        try:
            h = max(24, self.heightForWidth(w))
            if h != self.minimumHeight() or h != self.maximumHeight():
                self.setMinimumHeight(h)
                self.setMaximumHeight(h)
        finally:
            self._syncing = False


class _SquadFlowLayout(QtWidgets.QLayout):
    """编队槽位原地等比例网格布局：列数切换（3↔4↔5↔6↔7）时直接重排坐标与尺寸，绝不销毁重建已有干员卡片，零闪烁。"""

    def __init__(self, parent=None, gap=6):
        super().__init__(parent)
        self._items = []
        self._gap = int(gap)
        self._cols = 4
        self._cw = SQUAD_CARD_W
        self._ch = SQUAD_CARD_H
        self._last_geo_sig = None
        self.setContentsMargins(0, 0, 2, 0)

    def set_metrics(self, cols, cw, ch):
        cols, cw, ch = max(1, int(cols)), max(56, int(cw)), max(66, int(ch))
        if (cols, cw, ch) != (self._cols, self._cw, self._ch):
            self._cols, self._cw, self._ch = cols, cw, ch
            self._last_geo_sig = None

    def addItem(self, item):
        self._items.append(item)
        self._last_geo_sig = None

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        if 0 <= i < len(self._items):
            return self._items[i]
        return None

    def takeAt(self, i):
        if 0 <= i < len(self._items):
            self._last_geo_sig = None
            return self._items.pop(i)
        return None

    def remove_widget_item(self, w):
        for i, it in enumerate(self._items):
            if it.widget() is w:
                self._items.pop(i)
                self._last_geo_sig = None
                return it
        return None

    def expandingDirections(self):
        return QtCore.Qt.Orientations(0)

    def total_height(self):
        m = self.contentsMargins()
        n = len(self._items)
        if n <= 0:
            return m.top() + m.bottom()
        cols = max(1, self._cols)
        nrows = (n + cols - 1) // cols
        return m.top() + nrows * self._ch + max(0, nrows - 1) * self._gap + m.bottom()

    def sizeHint(self):
        m = self.contentsMargins()
        cols = max(1, self._cols)
        w = m.left() + cols * self._cw + max(0, cols - 1) * self._gap + m.right()
        return QtCore.QSize(w, self.total_height())

    def minimumSize(self):
        return QtCore.QSize(140, self.total_height())

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect)

    def relayout_now(self, rect):
        self._last_geo_sig = None
        self._do_layout(rect)

    def _do_layout(self, rect):
        n = len(self._items)
        if n <= 0:
            return
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        cols = max(1, self._cols)
        cw, ch, gap = self._cw, self._ch, self._gap
        row_span = cols * cw + max(0, cols - 1) * gap
        x0 = eff.x() + max(0, (eff.width() - row_span) // 2)
        y0 = eff.y()
        sig = (x0, y0, n, cols, cw, ch)
        if sig == self._last_geo_sig:
            return
        self._last_geo_sig = sig
        step_x = cw + gap
        step_y = ch + gap
        for i, it in enumerate(self._items):
            r, c = divmod(i, cols)
            w = it.widget()
            if w is not None and hasattr(w, "set_slot_size"):
                w.set_slot_size(cw, ch, resize_now=False)
            it.setGeometry(QtCore.QRect(x0 + c * step_x, y0 + r * step_y, cw, ch))


# ---- 卡片 -------------------------------------------------------------------
class _SquadPopupDelegate(QtWidgets.QStyledItemDelegate):
    """编队下拉列表项自绘代理：统一三套主题视觉 + 当前编队强调条 + 右侧六点拖拽把手。"""

    def sizeHint(self, option, index):
        sh = super().sizeHint(option, index)
        return QtCore.QSize(sh.width(), max(32, sh.height() + 8))

    def paint(self, painter, option, index):
        view = self.parent()
        combo = getattr(view, "_combo", None)
        row = index.row()
        total = index.model().rowCount() if index.model() is not None else 0
        is_cur = (combo is not None and combo.currentIndex() == row)
        is_hover = bool(option.state & (QtWidgets.QStyle.State_Selected | QtWidgets.QStyle.State_MouseOver))
        is_drag_src = bool(getattr(view, "_dragging", False) and getattr(view, "_drag_src_row", -1) == row)

        r = QtCore.QRectF(option.rect)
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)

        if is_drag_src:
            bg = QtGui.QColor(TOKENS["bg_well"])
            bg.setAlpha(150)
            painter.fillRect(r, bg)
            pen = QtGui.QPen(QtGui.QColor(TOKENS["border_default"]), 1.0, QtCore.Qt.DashLine)
            painter.setPen(pen)
            painter.setBrush(QtCore.Qt.NoBrush)
            painter.drawRect(r.adjusted(2.0, 1.5, -2.0, -1.5))
        elif is_hover and not getattr(view, "_dragging", False):
            painter.fillRect(r, QtGui.QColor(TOKENS["bg_surface_active"]))
        elif is_cur:
            c_cur = QtGui.QColor(TOKENS["bg_surface"])
            c_cur.setAlpha(190)
            painter.fillRect(r, c_cur)
        else:
            painter.fillRect(r, QtGui.QColor(TOKENS["bg_panel_alt"]))

        # 当前激活编队的左侧强调条
        if is_cur and not is_drag_src:
            painter.fillRect(
                QtCore.QRectF(r.left() + 2.0, r.top() + 5.0, 3.0, max(6.0, r.height() - 10.0)),
                QtGui.QColor(TOKENS["accent_cyan"]),
            )

        # 右侧六点拖拽把手（多于 1 个编队时显示）
        show_grip = (total > 1)
        right_pad = 28.0 if show_grip else 10.0
        text_rect = QtCore.QRectF(r.left() + 12.0, r.top(), max(20.0, r.width() - 12.0 - right_pad), r.height())
        txt = str(index.data(QtCore.Qt.DisplayRole) or "")
        f = sans_font(13, bold=is_cur)
        painter.setFont(f)
        if is_drag_src:
            fg = QtGui.QColor(TOKENS["text_dim"])
        elif is_cur or (is_hover and not getattr(view, "_dragging", False)):
            fg = QtGui.QColor(TOKENS["accent_cyan_bright"] if is_cur else TOKENS["text_bright"])
        else:
            fg = QtGui.QColor(TOKENS["text_primary"])
        painter.setPen(fg)
        el = QtGui.QFontMetrics(f).elidedText(txt, QtCore.Qt.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, el)

        if show_grip:
            gcol = QtGui.QColor(
                TOKENS["accent_cyan"] if (is_hover or is_drag_src) else TOKENS["text_dim"]
            )
            if not (is_hover or is_drag_src):
                gcol.setAlpha(150)
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(gcol)
            gx = r.right() - 15.0
            cy = r.center().y()
            for dy in (-4.5, 0.0, 4.5):
                for dx in (-2.5, 2.5):
                    painter.drawEllipse(QtCore.QPointF(gx + dx, cy + dy), 1.25, 1.25)

        painter.restore()


class _SquadPopupView(QtWidgets.QListView):
    """支持鼠标上下拖拽调整顺序的编队下拉列表视图（纯指针追踪，不走 QDrag 防止弹出窗被关闭）。"""

    reordered = QtCore.pyqtSignal(int, int)

    def __init__(self, combo, parent=None):
        super().__init__(parent)
        self._combo = combo
        self._drag_src_row = -1
        self._drag_press_pos = None
        self._dragging = False
        self._drag_insert_row = -1
        self._drag_cur_y = 0
        self.setUniformItemSizes(True)
        self.setSpacing(0)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.setItemDelegate(_SquadPopupDelegate(self))

    def reset_drag_state(self):
        was = self._dragging or self._drag_src_row >= 0
        self._drag_src_row = -1
        self._drag_press_pos = None
        self._dragging = False
        self._drag_insert_row = -1
        self._drag_cur_y = 0
        try:
            self.viewport().unsetCursor()
        except Exception:
            pass
        if was:
            self.viewport().update()

    def _compute_insert_row(self, y):
        model = self.model()
        n = model.rowCount() if model is not None else 0
        if n <= 0:
            return 0
        for r in range(n):
            rect = self.visualRect(model.index(r, 0))
            if not rect.isValid():
                continue
            if y < rect.center().y():
                return r
        return n

    def _insert_line_y(self, insert_row):
        model = self.model()
        n = model.rowCount() if model is not None else 0
        if n <= 0:
            return 2.0
        if insert_row <= 0:
            rect = self.visualRect(model.index(0, 0))
            return float(max(2, rect.top() + 1)) if rect.isValid() else 2.0
        if insert_row >= n:
            rect = self.visualRect(model.index(n - 1, 0))
            return float(min(self.viewport().height() - 2, rect.bottom())) if rect.isValid() else float(self.viewport().height() - 2)
        rect = self.visualRect(model.index(insert_row, 0))
        return float(rect.top()) if rect.isValid() else 2.0

    def eventFilter(self, obj, ev):
        if obj is self.viewport():
            et = ev.type()
            if et == QtCore.QEvent.MouseButtonPress and ev.button() == QtCore.Qt.LeftButton:
                idx = self.indexAt(ev.pos())
                if idx.isValid():
                    self._drag_src_row = idx.row()
                    self._drag_press_pos = QtCore.QPoint(ev.pos())
                    self._dragging = False
                    self._drag_insert_row = -1
                    self._drag_cur_y = ev.pos().y()
                else:
                    self.reset_drag_state()
                return False
            if et == QtCore.QEvent.MouseMove and self._drag_src_row >= 0:
                if not (ev.buttons() & QtCore.Qt.LeftButton):
                    self.reset_drag_state()
                    return False
                n = self.model().rowCount() if self.model() is not None else 0
                if not self._dragging and n > 1 and self._drag_press_pos is not None:
                    if abs(ev.pos().y() - self._drag_press_pos.y()) >= 6:
                        self._dragging = True
                        self.viewport().setCursor(QtCore.Qt.ClosedHandCursor)
                if self._dragging:
                    y = ev.pos().y()
                    vh = self.viewport().height()
                    sb = self.verticalScrollBar()
                    if sb is not None and sb.maximum() > sb.minimum():
                        if y < 18:
                            sb.setValue(sb.value() - 8)
                        elif y > vh - 18:
                            sb.setValue(sb.value() + 8)
                    self._drag_cur_y = max(0, min(vh, y))
                    self._drag_insert_row = self._compute_insert_row(y)
                    self.viewport().update()
                    return True
                return False
            if et == QtCore.QEvent.MouseButtonRelease and ev.button() == QtCore.Qt.LeftButton:
                if self._dragging:
                    src = self._drag_src_row
                    ins = self._drag_insert_row
                    n = self.model().rowCount() if self.model() is not None else 0
                    self.reset_drag_state()
                    if n > 1 and 0 <= src < n and 0 <= ins <= n:
                        dst = (ins - 1) if ins > src else ins
                        dst = max(0, min(n - 1, dst))
                        if dst != src:
                            self.reordered.emit(src, dst)
                            if self.model() is not None and 0 <= dst < self.model().rowCount():
                                self.setCurrentIndex(self.model().index(dst, 0))
                    # 吞掉本次释放，保持下拉列表展开便于连续调整顺序或再点选编队
                    return True
                self.reset_drag_state()
                return False
            if et in (QtCore.QEvent.Hide, QtCore.QEvent.Leave):
                if et == QtCore.QEvent.Hide:
                    self.reset_drag_state()
        return super().eventFilter(obj, ev)

    def paintEvent(self, ev):
        super().paintEvent(ev)
        if not self._dragging or self._drag_src_row < 0:
            return
        model = self.model()
        if model is None or not (0 <= self._drag_src_row < model.rowCount()):
            return
        p = QtGui.QPainter(self.viewport())
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        vw = float(self.viewport().width())

        # 1) 跟随鼠标的半透明编队拖影条（先画，保证插入指示线始终压在最上层清晰可见）
        nm = str(model.index(self._drag_src_row, 0).data(QtCore.Qt.DisplayRole) or "")
        gh = 30.0
        gy = max(2.0, min(float(self.viewport().height()) - gh - 2.0, float(self._drag_cur_y) - gh / 2.0))
        gr = QtCore.QRectF(6.0, gy, max(40.0, vw - 12.0), gh)
        bg = QtGui.QColor(TOKENS["bg_surface_active"])
        bg.setAlpha(218)
        p.setBrush(bg)
        p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["accent_cyan"]), 1.2))
        p.drawRoundedRect(gr, 5.0, 5.0)
        f = sans_font(13, bold=True)
        p.setFont(f)
        p.setPen(QtGui.QColor(TOKENS["text_bright"]))
        tr = gr.adjusted(10.0, 0.0, -10.0, 0.0)
        el = QtGui.QFontMetrics(f).elidedText(nm, QtCore.Qt.ElideRight, int(tr.width()))
        p.drawText(tr, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, el)

        # 2) 目标插入位置高亮指示线（画在最上层）
        if self._drag_insert_row >= 0:
            ly = self._insert_line_y(self._drag_insert_row)
            col = QtGui.QColor(TOKENS["accent_cyan"])
            p.setPen(QtGui.QPen(col, 2.5))
            p.drawLine(QtCore.QPointF(8.0, ly), QtCore.QPointF(max(12.0, vw - 8.0), ly))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(col)
            p.drawEllipse(QtCore.QPointF(7.0, ly), 3.2, 3.2)
            p.drawEllipse(QtCore.QPointF(max(12.0, vw - 7.0), ly), 3.2, 3.2)
        p.end()


class SquadCombo(QtWidgets.QComboBox):
    """小队下拉框：自绘战术下箭头，下拉列表支持鼠标上下拖动调整编队顺序。"""

    reordered = QtCore.pyqtSignal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._popup_view = _SquadPopupView(self, self)
        self._popup_view.reordered.connect(self.reordered)
        self.setView(self._popup_view)

    def showPopup(self):
        self._popup_view.reset_drag_state()
        super().showPopup()
        # 在 super().showPopup() 后重新置顶安装事件过滤器，确保先于 QComboBoxPrivateContainer 收到拖动与松手事件
        vp = self._popup_view.viewport()
        vp.removeEventFilter(self._popup_view)
        vp.installEventFilter(self._popup_view)

    def hidePopup(self):
        self._popup_view.reset_drag_state()
        super().hidePopup()

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        col = QtGui.QColor(TOKENS["accent_cyan"] if self.underMouse() else TOKENS["text_secondary"])
        p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["border_subtle"]), 1.0))
        p.drawLine(self.width() - 21, 4, self.width() - 21, self.height() - 4)
        pen = QtGui.QPen(col, 1.5)
        pen.setCapStyle(QtCore.Qt.SquareCap)
        pen.setJoinStyle(QtCore.Qt.MiterJoin)
        p.setPen(pen)
        x, y = self.width() - 10.5, self.height() / 2.0
        path = QtGui.QPainterPath()
        path.moveTo(x - 3.5, y - 1.5)
        path.lineTo(x, y + 2.0)
        path.lineTo(x + 3.5, y - 1.5)
        p.drawPath(path)
        p.end()


_SCALED_COVER_CACHE = {}
_PACT_PM_CACHE = {}
_PACT_SCALED_CACHE = {}


def _scaled_cover(pm, kind, w, h):
    """Cached smooth cover/contain scaling so full-bleed portrait repaints stay instant."""
    if pm is None or pm.isNull() or w <= 0 or h <= 0:
        return pm
    key = (int(pm.cacheKey()), kind, int(w), int(h))
    cached = _SCALED_COVER_CACHE.get(key)
    if cached is not None:
        return cached
    if kind == "op":
        sc = pm.scaled(w, h, QtCore.Qt.KeepAspectRatioByExpanding, QtCore.Qt.SmoothTransformation)
    else:
        side = max(16, int(min(w, h) * 0.78))
        sc = pm.scaled(side, side, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
    # 纯缓存，正确性不依赖它：窗口宽度每跨一档就会新增一批条目（88~96 九档 × 150 张 ≈ 50MB），
    # 所以给个上限，超了就整体清空重来（比 LRU 简单，且这里重建一次只要几毫秒）。
    if len(_SCALED_COVER_CACHE) > 512:
        _SCALED_COVER_CACHE.clear()
    _SCALED_COVER_CACHE[key] = sc
    return sc


def _pact_pm(path, size=None):
    if not path:
        return None
    pm = _PACT_PM_CACHE.get(path)
    if pm is None:
        pm = QtGui.QPixmap(path) if os.path.exists(path) else QtGui.QPixmap()
        _PACT_PM_CACHE[path] = pm
    if size is None or pm.isNull():
        return pm
    sz = int(size)
    key = (path, sz)
    sc = _PACT_SCALED_CACHE.get(key)
    if sc is None:
        sc = pm.scaled(sz, sz, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        _PACT_SCALED_CACHE[key] = sc
    return sc


_CARD_MIME = "application/x-arkpacts-card"


def _parse_card_mime(mime_data):
    if mime_data is None or not mime_data.hasFormat(_CARD_MIME):
        return None
    try:
        raw = bytes(mime_data.data(_CARD_MIME)).decode("utf-8")
        obj = json.loads(raw)
        if isinstance(obj, dict) and obj.get("name") and obj.get("kind") in ("op", "wp"):
            return obj
    except Exception:
        pass
    return None


class EmptySquadSlot(QtWidgets.QWidget):
    """Dashed/striped empty formation slot placeholder with a '+' prompt."""

    clicked = QtCore.pyqtSignal()
    card_dropped = QtCore.pyqtSignal(str, str, str)

    def __init__(self, slot_idx, parent=None):
        super().__init__(parent)
        self._idx = slot_idx
        self._hover = False
        self._drag_over = False
        self._slot_w = SQUAD_CARD_W
        self._slot_h = SQUAD_CARD_H
        self.setMinimumSize(56, 66)
        self.setMaximumSize(16777215, 16777215)
        self.resize(self._slot_w, self._slot_h)
        self.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setAcceptDrops(True)
        self.setToolTip("空编队位 %02d（点击聚焦搜索栏，或直接拖入干员/装备）" % (slot_idx + 1))

    def sizeHint(self):
        return QtCore.QSize(self._slot_w, self._slot_h)

    def set_slot_size(self, w, h, resize_now=True):
        w, h = max(56, int(w)), max(66, int(h))
        changed = (w != self._slot_w or h != self._slot_h)
        self._slot_w, self._slot_h = w, h
        if resize_now and (self.width() != w or self.height() != h):
            self.resize(w, h)
        if changed:
            self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def dragEnterEvent(self, e):
        if _parse_card_mime(e.mimeData()) is not None:
            self._drag_over = True
            self.update()
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if _parse_card_mime(e.mimeData()) is not None:
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragLeaveEvent(self, e):
        self._drag_over = False
        self.update()
        super().dragLeaveEvent(e)

    def dropEvent(self, e):
        self._drag_over = False
        self.update()
        payload = _parse_card_mime(e.mimeData())
        if payload is not None:
            e.acceptProposedAction()
            self.card_dropped.emit(
                str(payload["name"]),
                str(payload["kind"]),
                str(payload.get("source") or "squad"),
            )
        else:
            e.ignore()

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(e)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r = QtCore.QRectF(1.0, 1.0, w - 2.0, h - 2.0)

        if is_closure():
            path = QtGui.QPainterPath()
            path.addRoundedRect(r, 5.0, 5.0)
            p.save()
            p.setClipPath(path)
            p.fillRect(r, QtGui.QColor(16, 18, 42, 185))
            # Subtle cyan grid inside empty slot
            p.setRenderHint(QtGui.QPainter.Antialiasing, False)
            p.setPen(QtGui.QPen(QtGui.QColor(0, 232, 248, 16), 1.0))
            for gx in range(12, int(w), 14):
                p.drawLine(gx, 0, gx, int(h))
            for gy in range(12, int(h), 14):
                p.drawLine(0, gy, int(w), gy)
            p.restore()
            pen = QtGui.QPen(
                QtGui.QColor(TOKENS["accent_cyan"] if (self._hover or self._drag_over) else "#3a4074"),
                1.8 if self._drag_over else 1.3, QtCore.Qt.SolidLine if self._drag_over else QtCore.Qt.DashLine,
            )
            p.setPen(pen)
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(path)
            cx, cy = w / 2.0, h / 2.0
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["accent_cyan"] if self._hover else TOKENS["text_dim"]), 2.0))
            p.drawLine(QtCore.QPointF(cx - 7.0, cy), QtCore.QPointF(cx + 7.0, cy))
            p.drawLine(QtCore.QPointF(cx, cy - 7.0), QtCore.QPointF(cx, cy + 7.0))
            p.setFont(pixel_font(11, bold=True))
            p.setPen(QtGui.QColor(TOKENS["accent_cyan"] if self._hover else TOKENS["text_dim"]))
            p.drawText(QtCore.QRectF(4, h - 18, w - 8, 14), QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                       "%02d" % (self._idx + 1))
            p.end()
            return

        if is_ursus():
            clip = chamfer_path(r, 0.0, 0.0, 8.0, 0.0)
            p.save()
            p.setClipPath(clip)
            p.fillRect(r, QtGui.QColor(25, 20, 17, 195))
            draw_diagonal_stripes(p, r, QtGui.QColor(214, 72, 40, 18), spacing=10, stripe_w=3)
            p.restore()
            pen = QtGui.QPen(
                QtGui.QColor(TOKENS["rust_hi"] if self._hover else "#4a3e34"),
                1.2, QtCore.Qt.DashLine,
            )
            p.setPen(pen)
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(clip)
            cx, cy = w / 2.0, h / 2.0
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["rust_hi"] if self._hover else TOKENS["text_dim"]), 2.0))
            p.drawLine(QtCore.QPointF(cx - 7.0, cy), QtCore.QPointF(cx + 7.0, cy))
            p.drawLine(QtCore.QPointF(cx, cy - 7.0), QtCore.QPointF(cx, cy + 7.0))
            p.setFont(condensed_font(11, True, italic=True))
            p.setPen(QtGui.QColor(TOKENS["rust_hi"] if self._hover else TOKENS["text_dim"]))
            p.drawText(QtCore.QRectF(4, h - 18, w - 10, 14), QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                       "%02d" % (self._idx + 1))
            p.end()
            return

        p.fillRect(r, QtGui.QColor(17, 19, 21, 185))
        draw_diagonal_stripes(p, r, QtGui.QColor(34, 227, 178, 12), spacing=10, stripe_w=2)

        pen = QtGui.QPen(
            QtGui.QColor(TOKENS["accent_cyan"] if self._hover else "#303438"),
            1.2, QtCore.Qt.DashLine,
        )
        p.setPen(pen)
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRect(r)

        # Centered '+'
        cx, cy = w / 2.0, h / 2.0
        p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["accent_cyan"] if self._hover else TOKENS["text_dim"]), 2.0))
        p.drawLine(QtCore.QPointF(cx - 7.0, cy), QtCore.QPointF(cx + 7.0, cy))
        p.drawLine(QtCore.QPointF(cx, cy - 7.0), QtCore.QPointF(cx, cy + 7.0))

        # Subtle slot number bottom-right
        p.setFont(condensed_font(11, True))
        p.setPen(QtGui.QColor(TOKENS["text_dim"]))
        p.drawText(QtCore.QRectF(4, h - 18, w - 8, 14), QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                   "%02d" % (self._idx + 1))
        p.end()


class CardTile(QtWidgets.QWidget):
    """Arknights 游戏内干员列表风格竖向立绘卡片（主网格 116x168 / 编队槽 ~82x108）。

    全幅平滑立绘填充 + 底部深色渐变遮罩 + 底部粗阶数色条 + 左上大阶数 +
    右上黑底切角费用标签 + 左侧协议图标竖列；无多余内框线。
    """

    clicked = QtCore.pyqtSignal(str)
    entered = QtCore.pyqtSignal(str)
    left = QtCore.pyqtSignal(str)
    highlight_toggled = QtCore.pyqtSignal(str)
    priority_toggled = QtCore.pyqtSignal(str)
    removed = QtCore.pyqtSignal(str)
    context_menu_requested = QtCore.pyqtSignal(str, QtCore.QPoint)
    reorder_dropped = QtCore.pyqtSignal(str, str, str, str, bool)
    equip_dropped = QtCore.pyqtSignal(str, str, str)

    def __init__(self, name, kind, tier, price, pixmap, pact_icons=None, pacts=None,
                 compact=False, readonly=False, diy=False, parent=None):
        super().__init__(parent)
        self.name = name
        self.kind = kind
        self.tier = tier or 1
        self.price = price or 0
        self._pm = pixmap
        self._pact_icons = list(pact_icons or [])
        self._pacts = list(pacts or [])
        self._equips = []          # [(weapon_name, QPixmap, is_transfer_active), ...]
        self._compact = bool(compact)
        self._readonly = bool(readonly)
        self._diy = bool(diy)
        self._selected = False
        self._highlighted = True
        self._is_key = False
        self._banned = False
        self._hover = False
        self._hover_t = 0.0
        self._hover_anim = None
        self._drag_start_pos = None
        self._drag_started = False
        self._drop_mode = ""       # "" | "before" | "after" | "equip"
        self._idle_cache_key = None
        self._idle_cache_pm = None

        self.chk_hl = HighlightCheckBox(checked=True, parent=self)
        self.chk_hl.setToolTip("切换「%s」的商店高亮显示（不移出阵容）" % name)
        self.chk_hl.clicked.connect(lambda: self.highlight_toggled.emit(self.name))

        self._slot_w = SQUAD_CARD_W
        self._slot_h = SQUAD_CARD_H

        self.btn_rm = None
        self.btn_pri = None
        if self._compact and not self._readonly:
            self.setMinimumSize(56, 66)
            self.setMaximumSize(16777215, 16777215)
            self.resize(self._slot_w, self._slot_h)
            self.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
            self.btn_pri = PriorityBadge(is_key=False, parent=self)
            self.btn_pri.clicked.connect(lambda: self.priority_toggled.emit(self.name))
            self.btn_rm = QtWidgets.QToolButton(self)
            self.btn_rm.setObjectName("rm")
            self.btn_rm.setText("×")
            self.btn_rm.setFixedSize(18, 18)
            self.btn_rm.setCursor(QtCore.Qt.PointingHandCursor)
            self.btn_rm.setToolTip("从当前编队移除「%s」" % name)
            self.btn_rm.clicked.connect(lambda: self.removed.emit(self.name))
            self.chk_hl.setVisible(True)
            self.setCursor(QtCore.Qt.PointingHandCursor)
            self.setAcceptDrops(True)
        elif self._readonly:
            self.setFixedSize(SQUAD_CARD_W, SQUAD_CARD_H)
            self.chk_hl.setVisible(False)
            self.setCursor(QtCore.Qt.ArrowCursor)
        else:
            self.setFixedHeight(CARD_H)
            self.setMinimumWidth(CARD_W)
            self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            self.chk_hl.setVisible(False)
            self.setCursor(QtCore.Qt.PointingHandCursor)

        self._layout_children()

    def set_slot_size(self, w, h, resize_now=True):
        """编队槽等比例缩放（保持头像与名牌比例协调，不触发销毁重建）。"""
        if not self._compact or self._readonly:
            return
        w, h = max(56, int(w)), max(66, int(h))
        changed = (w != self._slot_w or h != self._slot_h)
        if changed:
            self._slot_w, self._slot_h = w, h
            self._idle_cache_key = None
        if resize_now and (self.width() != w or self.height() != h):
            self.resize(w, h)
            self._layout_children()
            self.update()
        elif changed and not resize_now:
            self._layout_children()

    def sizeHint(self):
        if self._compact and not self._readonly:
            return QtCore.QSize(self._slot_w, self._slot_h)
        return QtCore.QSize(SQUAD_CARD_W if self._compact else CARD_W,
                            SQUAD_CARD_H if self._compact else CARD_H)

    def minimumSizeHint(self):
        if self._compact and not self._readonly:
            return QtCore.QSize(self._slot_w, self._slot_h)
        return QtCore.QSize(66 if self._compact else CARD_W,
                            SQUAD_CARD_H if self._compact else CARD_H)

    def avatar_rect(self):
        """Return full-bleed portrait rect (used by layout & verification tests)."""
        return QtCore.QRect(0, 0, self.width() or (self._slot_w if self._compact else CARD_W),
                            self.height() or (self._slot_h if self._compact else CARD_H))

    def _layout_children(self):
        w = self.width() or (self._slot_w if self._compact else CARD_W)
        tight = self._compact and w < 76
        self.chk_hl.move(3 if tight else 4, 3 if tight else 4)
        if self.btn_rm is not None:
            self.btn_rm.move(max(0, w - 19), 1)
        if self.btn_pri is not None:
            left_x = 19 if tight else 20
            avail = max(26, (w - 19) - left_x)
            pw = min(max(50, scale_px(50)), avail)
            px = left_x + max(0, (avail - pw) // 2)
            ph = max(18 if tight else 20, scale_px(18 if tight else 20))
            self.btn_pri.setFixedSize(pw, ph)
            self.btn_pri.move(px, 2)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._layout_children()

    def set_selected(self, on):
        on = bool(on)
        if on != self._selected:
            self._selected = on
            if not self._compact and not self._readonly:
                self.chk_hl.setVisible(on)
            self._layout_children()
            self.update()

    def set_highlighted(self, on):
        on = bool(on)
        self._highlighted = on
        self.chk_hl.set_checked(on)
        if self.btn_pri is not None:
            self.btn_pri.set_muted(not on)
        self.update()

    def set_key(self, on):
        on = bool(on)
        if on != self._is_key:
            self._is_key = on
            if self.btn_pri is not None:
                self.btn_pri.set_key(on)
            self.update()
        elif self.btn_pri is not None:
            self.btn_pri.set_key(on)

    def is_key(self):
        return self._is_key

    def set_banned(self, on):
        on = bool(on)
        if on != self._banned:
            self._banned = on
            self.update()

    def is_banned(self):
        return self._banned

    def set_equips(self, equips):
        self._equips = list(equips or [])
        self.update()

    def _classify_drop(self, payload, pos):
        if payload is None or not self._compact or self._readonly:
            return ""
        d_name = str(payload.get("name") or "")
        d_kind = str(payload.get("kind") or "")
        src = str(payload.get("source") or "squad")
        if src == "squad" and d_name == self.name:
            return ""
        w = max(1.0, float(self.width()))
        rx = float(pos.x()) / w
        if d_kind == "wp" and self.kind == "op":
            if src == "catalog":
                return "equip"
            if 0.20 <= rx <= 0.80:
                return "equip"
            return "before" if rx < 0.20 else "after"
        return "before" if rx < 0.5 else "after"

    def dragEnterEvent(self, e):
        mode = self._classify_drop(_parse_card_mime(e.mimeData()), e.pos())
        if mode:
            self._drop_mode = mode
            self.update()
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        mode = self._classify_drop(_parse_card_mime(e.mimeData()), e.pos())
        if mode != self._drop_mode:
            self._drop_mode = mode
            self.update()
        if mode:
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragLeaveEvent(self, e):
        if self._drop_mode:
            self._drop_mode = ""
            self.update()
        super().dragLeaveEvent(e)

    def dropEvent(self, e):
        payload = _parse_card_mime(e.mimeData())
        mode = self._classify_drop(payload, e.pos())
        self._drop_mode = ""
        self.update()
        if not mode or payload is None:
            e.ignore()
            return
        e.acceptProposedAction()
        d_name = str(payload["name"])
        d_kind = str(payload["kind"])
        src = str(payload.get("source") or "squad")
        if mode == "equip":
            self.equip_dropped.emit(d_name, self.name, src)
        else:
            self.reorder_dropped.emit(d_name, d_kind, src, self.name, mode == "after")

    def _animate_hover(self, target):
        if self._hover_anim is None:
            anim = QtCore.QVariantAnimation(self)
            anim.setDuration(TOKENS["anim_ms"])
            anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
            anim.valueChanged.connect(self._on_hover_step)
            self._hover_anim = anim
        self._hover_anim.stop()
        self._hover_anim.setStartValue(float(self._hover_t))
        self._hover_anim.setEndValue(float(target))
        self._hover_anim.start()

    def _on_hover_step(self, val):
        self._hover_t = float(val)
        self.update()

    def hideEvent(self, e):
        if self._hover_anim is not None and self._hover_anim.state() == QtCore.QAbstractAnimation.Running:
            self._hover_anim.stop()
        self._hover = False
        self._hover_t = 0.0
        super().hideEvent(e)

    def _in_child_btn(self, pos):
        if self.btn_rm is not None and self.btn_rm.isVisible() and self.btn_rm.geometry().contains(pos):
            return True
        if self.btn_pri is not None and self.btn_pri.isVisible() and self.btn_pri.geometry().contains(pos):
            return True
        if self.chk_hl.isVisible() and self.chk_hl.geometry().contains(pos):
            return True
        return False

    def mousePressEvent(self, e):
        if not self._readonly:
            if e.button() == QtCore.Qt.RightButton and self._compact and self.kind == "op":
                self.left.emit(self.name)
                self.context_menu_requested.emit(self.name, e.globalPos())
                e.accept()
                return
            if e.button() == QtCore.Qt.LeftButton and not self._in_child_btn(e.pos()):
                self._drag_start_pos = e.pos()
                self._drag_started = False
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if (not self._readonly
                and (e.buttons() & QtCore.Qt.LeftButton)
                and self._drag_start_pos is not None
                and not self._drag_started):
            dist = (e.pos() - self._drag_start_pos).manhattanLength()
            if dist >= max(6, QtWidgets.QApplication.startDragDistance()):
                self._drag_started = True
                self._drag_start_pos = None
                self.left.emit(self.name)
                drag = QtGui.QDrag(self)
                mime = QtCore.QMimeData()
                payload = json.dumps({
                    "name": self.name,
                    "kind": self.kind,
                    "source": "squad" if self._compact else "catalog",
                }, ensure_ascii=False).encode("utf-8")
                mime.setData(_CARD_MIME, QtCore.QByteArray(payload))
                drag.setMimeData(mime)
                try:
                    pm = self.grab()
                    if not pm.isNull():
                        pm = pm.scaledToHeight(78, QtCore.Qt.SmoothTransformation)
                        ghost = QtGui.QPixmap(pm.size())
                        ghost.fill(QtCore.Qt.transparent)
                        gp = QtGui.QPainter(ghost)
                        gp.setOpacity(0.82)
                        gp.drawPixmap(0, 0, pm)
                        gp.end()
                        drag.setPixmap(ghost)
                        drag.setHotSpot(QtCore.QPoint(ghost.width() // 2, ghost.height() // 2))
                except Exception:
                    pass
                drag.exec_(QtCore.Qt.MoveAction | QtCore.Qt.CopyAction)
                self._drag_started = False
                return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if not self._readonly and e.button() == QtCore.Qt.LeftButton:
            had_press = (self._drag_start_pos is not None)
            was_drag = self._drag_started
            self._drag_start_pos = None
            self._drag_started = False
            if had_press and not was_drag and self.rect().contains(e.pos()) and not self._in_child_btn(e.pos()):
                if self._compact:
                    self.highlight_toggled.emit(self.name)
                else:
                    self.clicked.emit(self.name)
        super().mouseReleaseEvent(e)

    def enterEvent(self, e):
        self._hover = True
        self._animate_hover(1.0)
        self.entered.emit(self.name)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self._animate_hover(0.0)
        self.left.emit(self.name)
        super().leaveEvent(e)

    def _paint_equips_badge(self, p, w, h, strip_y):
        """在选人池自选干员卡绘制静态「自选」角标；在编队干员卡头像底部绘制已穿戴装备缩略图标。"""
        if self._diy and not self._compact and self.kind == "op":
            df = sans_font(9, True)
            dw = QtGui.QFontMetrics(df).horizontalAdvance("自选") + 10
            rx = w - dw - (16.0 if self._selected else 4.0)
            dr = QtCore.QRectF(max(4.0, float(rx)), max(24.0, float(strip_y - 19)), float(dw), 16.0)
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["accent_amber"]), 1.1))
            p.setBrush(QtGui.QColor(38, 26, 8, 234))
            p.drawRoundedRect(dr, 4.0, 4.0)
            p.setFont(df)
            p.setPen(QtGui.QColor(TOKENS["accent_amber"]))
            p.drawText(dr, QtCore.Qt.AlignCenter, "自选")
        if not (self._compact and self.kind == "op" and self._equips):
            return
        sz = 20
        gap = 2
        y = max(42, strip_y - sz - 3)
        items = self._equips
        show = items[:3] if len(items) <= 3 else items[:2]
        x = 4
        for _wname, wpm, is_tr in show:
            r = QtCore.QRectF(float(x), float(y), float(sz), float(sz))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(12, 14, 24, 232))
            p.drawRoundedRect(r, 3.5, 3.5)
            if wpm is not None and not wpm.isNull():
                sc = wpm.scaled(sz - 2, sz - 2, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
                p.drawPixmap(int(x + (sz - sc.width()) // 2), int(y + (sz - sc.height()) // 2), sc)
            bcol = QtGui.QColor(TOKENS["accent_amber"]) if is_tr else QtGui.QColor(TOKENS["accent_cyan"])
            p.setPen(QtGui.QPen(bcol, 1.3 if is_tr else 1.0))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawRoundedRect(r, 3.5, 3.5)
            x += sz + gap
        if len(items) > 3:
            extra = len(items) - 2
            r = QtCore.QRectF(float(x), float(y), float(sz), float(sz))
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["accent_amber"]), 1.1))
            p.setBrush(QtGui.QColor(18, 20, 32, 235))
            p.drawRoundedRect(r, 3.5, 3.5)
            p.setFont(condensed_font(10, True))
            p.setPen(QtGui.QColor(TOKENS["accent_amber"]))
            p.drawText(r, QtCore.Qt.AlignCenter, "+%d" % extra)

    def _paint_drop_overlay(self, p, w, h):
        """拖拽排序插入线 / 拖拽装备穿戴高亮提示。"""
        if not self._drop_mode:
            return
        if self._drop_mode == "equip":
            p.fillRect(QtCore.QRectF(1.0, 1.0, w - 2.0, h - 2.0), QtGui.QColor(243, 179, 34, 48))
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["accent_amber"]), 2.5))
            p.drawRoundedRect(QtCore.QRectF(1.5, 1.5, w - 3.0, h - 3.0), 5.0, 5.0)
            br = QtCore.QRectF(w * 0.5 - 24.0, h * 0.42 - 11.0, 48.0, 22.0)
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["accent_amber"]), 1.2))
            p.setBrush(QtGui.QColor(16, 18, 34, 232))
            p.drawRoundedRect(br, 6.0, 6.0)
            p.setFont(sans_font(11, True))
            p.setPen(QtGui.QColor(TOKENS["accent_amber"]))
            p.drawText(br, QtCore.Qt.AlignCenter, "装上")
        elif self._drop_mode == "before":
            p.fillRect(QtCore.QRectF(0.0, 2.0, 4.0, h - 4.0), QtGui.QColor(TOKENS["accent_cyan_bright"]))
        elif self._drop_mode == "after":
            p.fillRect(QtCore.QRectF(w - 4.0, 2.0, 4.0, h - 4.0), QtGui.QColor(TOKENS["accent_cyan_bright"]))

    def _paint_banned_overlay(self, p, w, h, strip_y):
        """本局被禁用干员：仅保留暗淡遮罩（配合外层红框），不遮挡头像。"""
        if not self._banned:
            return
        p.fillRect(0, 0, w, strip_y, QtGui.QColor(18, 6, 10, 152))
        p.fillRect(0, strip_y, w, h - strip_y, QtGui.QColor(24, 8, 12, 110))

    def _paint_closure(self, p, w, h):
        """可露希尔主题卡片：圆角靛蓝框 + 清晰近原尺寸头像 + 倾斜等阶铭牌 + 亮白高对比名牌条 + 四角星芒。"""
        ht = self._hover_t
        tcol = QtGui.QColor(TIER_COLORS.get(self.tier, TOKENS["text_secondary"]))
        active_sel = self._selected and not self._compact
        muted_slot = self._compact and not self._highlighted

        small_compact = self._compact and w < 78
        stripe_h = 3 if small_compact else 4
        name_h = (20 if small_compact else 24) if self._compact else 26
        strip_y = h - stripe_h - name_h
        art_h = max(32, strip_y)

        outer = QtCore.QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(outer, 5.0, 5.0)
        p.save()
        p.setClipPath(clip)

        # 1. Backdrop + crisp portrait framed cleanly above nameplate (avoids 2.3x over-stretching 72px art)
        p.fillRect(0, 0, w, h, QtGui.QColor("#141632"))
        if self.kind == "op":
            sc = _scaled_cover(self._pm, "op", w, art_h)
            if sc is not None and not sc.isNull():
                sx = (w - sc.width()) // 2
                sy = min(0, (art_h - sc.height()) // 3)
                p.drawPixmap(sx, sy, sc)
        else:
            p.setPen(QtCore.Qt.NoPen)
            bg_g = QtGui.QLinearGradient(0, 0, w, art_h)
            bg_g.setColorAt(0.0, QtGui.QColor("#1e224d"))
            bg_g.setColorAt(1.0, QtGui.QColor("#10122a"))
            p.fillRect(0, 0, w, art_h, bg_g)
            draw_diagonal_stripes(p, QtCore.QRectF(0, 0, w, art_h),
                                  QtGui.QColor(0, 232, 248, 12), spacing=14, stripe_w=4)
            sc = _scaled_cover(self._pm, "wp", w, art_h)
            if sc is not None and not sc.isNull():
                sx = (w - sc.width()) // 2
                sy = max(4, (art_h - sc.height()) // 2)
                p.drawPixmap(sx, sy, sc)

        if ht > 0.01:
            p.fillRect(0, 0, w, h, QtGui.QColor(255, 255, 255, int(22 * ht)))
        if active_sel:
            p.fillRect(0, 0, w, h, QtGui.QColor(0, 232, 248, 22))
        if muted_slot:
            p.fillRect(0, 0, w, h, QtGui.QColor(10, 11, 26, 158))

        # 2. Tilted -10deg dark tier plaque (Closure signature)
        roman = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI"}.get(self.tier, str(self.tier))
        if self._compact:
            px, py, pw, ph, fpx = (3.0, 21.0, 22.0, 15.0, 10) if small_compact else (4.0, 25.0, 24.0, 17.0, 11)
        elif active_sel:
            px, py, pw, ph, fpx = 22.0, 4.0, 26.0, 19.0, 12
        else:
            px, py, pw, ph, fpx = 5.0, 4.0, 26.0, 19.0, 12
        p.save()
        p.translate(px + pw / 2.0, py + ph / 2.0)
        p.rotate(-10.0)
        plaque = QtCore.QRectF(-pw / 2.0, -ph / 2.0, pw, ph)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(16, 18, 42, 232))
        p.drawRoundedRect(plaque, 4.0, 4.0)
        if self.tier == 6 and not muted_slot:
            g6 = QtGui.QLinearGradient(plaque.left(), 0, plaque.right(), 0)
            g6.setColorAt(0.0, QtGui.QColor(TOKENS["accent_pink"]))
            g6.setColorAt(1.0, QtGui.QColor(TOKENS["accent_cyan"]))
            p.setPen(QtGui.QPen(QtGui.QBrush(g6), 1.6))
        else:
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["text_dim"]) if muted_slot else tcol, 1.4))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRoundedRect(plaque, 4.0, 4.0)
        p.setFont(pixel_font(fpx, bold=True, tracking=0.0))
        p.setPen(QtGui.QColor(TOKENS["text_dim"]) if muted_slot
                 else (QtGui.QColor(TOKENS["accent_cyan_bright"]) if self.tier == 6 else tcol))
        p.drawText(plaque, QtCore.Qt.AlignCenter, roman)
        p.restore()
        if not muted_slot and not self._compact and self.tier in (5, 6):
            draw_sparkle(p, px + pw + 1.0, py + 2.0, 3.2,
                         TOKENS["accent_cyan"] if self.tier == 6 else TOKENS["accent_amber"], tilt_deg=0.0)

        # 3. Top-right rounded indigo cost pill
        if not self._compact:
            tw, th = 26.0, 20.0
            cr = QtCore.QRectF(w - tw - 4.0, 4.0, tw, th)
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["win_edge"]), 1.0))
            p.setBrush(QtGui.QColor(16, 18, 42, 228))
            p.drawRoundedRect(cr, 10.0, 10.0)
            p.setFont(condensed_font(13, True))
            p.setPen(QtGui.QColor(TOKENS["accent_amber"]))
            p.drawText(cr, QtCore.Qt.AlignCenter, str(self.price))
        else:
            tw, th, cy_p = (20.0, 15.0, 21.0) if small_compact else (22.0, 17.0, 24.0)
            cr = QtCore.QRectF(w - tw - 3.0, cy_p, tw, th)
            p.setPen(QtGui.QPen(QtGui.QColor("#3a4074"), 1.0))
            p.setBrush(QtGui.QColor(16, 18, 42, 220))
            p.drawRoundedRect(cr, th / 2.0, th / 2.0)
            p.setFont(condensed_font(10 if small_compact else 11, True))
            p.setPen(QtGui.QColor(TOKENS["accent_amber"] if not muted_slot else TOKENS["text_dim"]))
            p.drawText(cr, QtCore.Qt.AlignCenter, str(self.price))

        # 4. Left pact icons (non-compact cards, neatly fitted inside art_h)
        if not self._compact and self._pact_icons:
            iy = 23
            for ip in self._pact_icons[:3]:
                sc_i = _pact_pm(ip, 11)
                if sc_i is None or sc_i.isNull():
                    continue
                ir = QtCore.QRectF(4.0, float(iy), 15.0, 15.0)
                p.setPen(QtGui.QPen(QtGui.QColor("#3a4074"), 1.0))
                p.setBrush(QtGui.QColor(16, 18, 42, 215))
                p.drawRoundedRect(ir, 3.5, 3.5)
                p.drawPixmap(6, iy + 2, sc_i)
                iy += 17

        # 5. Signature Closure light high-contrast bottom name strip + tier edge
        tr_g = QtGui.QLinearGradient(0, strip_y - 12, 0, strip_y)
        tr_g.setColorAt(0.0, QtGui.QColor(10, 11, 26, 0))
        tr_g.setColorAt(1.0, QtGui.QColor(10, 11, 26, 115))
        p.fillRect(0, max(0, strip_y - 12), w, 12, tr_g)

        if muted_slot:
            p.fillRect(0, strip_y, w, name_h, QtGui.QColor(22, 24, 48, 232))
            name_col = QtGui.QColor(TOKENS["text_dim"])
        else:
            p.fillRect(0, strip_y, w, name_h, QtGui.QColor(242, 244, 255, 240))
            p.fillRect(0, strip_y, w, 1, QtGui.QColor(255, 255, 255, 255))
            name_col = QtGui.QColor(TOKENS["card_name_fg"])

        nr = QtCore.QRectF(4.0, float(strip_y), w - 8.0, float(name_h))
        name_px = (11 if w < 74 else 12) if (self._compact and w < 88) else 13
        p.setFont(sans_font(name_px, True))
        p.setPen(name_col)
        fm = QtGui.QFontMetrics(p.font())
        p.drawText(nr, QtCore.Qt.AlignHCenter | QtCore.Qt.AlignVCenter,
                   fm.elidedText(self.name, QtCore.Qt.ElideRight, int(nr.width())))

        sr = QtCore.QRectF(0.0, float(h - stripe_h), float(w), float(stripe_h))
        if muted_slot:
            p.fillRect(sr, QtGui.QColor("#3a4074"))
        elif self.tier == 6:
            draw_y2k_bar(p, sr)
        else:
            p.fillRect(sr, tcol)

        # （已移除可露希尔卡片右下角粉色四角星红点，保持画面干净）
        self._paint_equips_badge(p, w, h, strip_y)
        self._paint_banned_overlay(p, w, h, strip_y)
        p.restore()

        # 7. Crisp outer frame
        if active_sel:
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor("#e83b56" if self._banned else TOKENS["accent_cyan"]), 2.0))
            p.drawRoundedRect(QtCore.QRectF(1.0, 1.0, w - 2.0, h - 2.0), 5.0, 5.0)
            p.setPen(QtGui.QPen(QtGui.QColor("#ffbcc7" if self._banned else "#ffffff"), 1.0))
            p.drawRoundedRect(QtCore.QRectF(2.5, 2.5, w - 5.0, h - 5.0), 4.0, 4.0)
            tri = QtGui.QPolygonF([
                QtCore.QPointF(w - 18.0, h - stripe_h),
                QtCore.QPointF(float(w - 1), h - stripe_h),
                QtCore.QPointF(float(w - 1), h - stripe_h - 18.0),
            ])
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor("#d92b45" if self._banned else TOKENS["accent_pink"]))
            p.drawPolygon(tri)
            ck = QtGui.QPainterPath()
            ck.moveTo(w - 9.5, h - stripe_h - 5.5)
            ck.lineTo(w - 7.2, h - stripe_h - 3.3)
            ck.lineTo(w - 3.4, h - stripe_h - 8.0)
            cpen = QtGui.QPen(QtGui.QColor("#ffffff"), 1.6)
            cpen.setCapStyle(QtCore.Qt.SquareCap)
            cpen.setJoinStyle(QtCore.Qt.MiterJoin)
            p.setPen(cpen)
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(ck)
        elif self._banned:
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor("#e83b56"), 1.6))
            p.drawRoundedRect(outer, 5.0, 5.0)
        elif self._compact and self._highlighted and self._is_key:
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor("#ffd24c" if ht > 0.02 else "#f3b322"), 2.0))
            p.drawRoundedRect(QtCore.QRectF(1.0, 1.0, w - 2.0, h - 2.0), 5.0, 5.0)
        elif ht > 0.02:
            bcol = lerp_color(QtGui.QColor("#3a4074"), QtGui.QColor(TOKENS["accent_cyan"]), ht)
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(bcol, 1.6))
            p.drawRoundedRect(outer, 5.0, 5.0)
        elif self._compact and self._highlighted:
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["win_edge"]), 1.2))
            p.drawRoundedRect(outer, 5.0, 5.0)
        else:
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor("#2c3160" if muted_slot else "#3a4074"), 1.0))
            p.drawRoundedRect(outer, 5.0, 5.0)
        self._paint_drop_overlay(p, w, h)

    def _paint_ursus(self, p, w, h):
        """乌萨斯齐心团卡片：右下切角做旧海报框 + 清晰近原尺寸头像 + 扁长工业等阶牌 + 深青灰斜切名牌条。"""
        ht = self._hover_t
        tcol = QtGui.QColor(TIER_COLORS.get(self.tier, TOKENS["text_secondary"]))
        active_sel = self._selected and not self._compact
        muted_slot = self._compact and not self._highlighted

        small_compact = self._compact and w < 78
        stripe_h = 3 if small_compact else 4
        name_h = (20 if small_compact else 24) if self._compact else 26
        strip_y = h - stripe_h - name_h
        art_h = max(32, strip_y)

        outer = QtCore.QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        clip = chamfer_path(outer, 0.0, 0.0, 6.0 if not self._compact else 5.0, 0.0)
        p.save()
        p.setClipPath(clip)

        # 1. Warm espresso-parchment backdrop + crisp portrait framed above nameplate
        p.fillRect(0, 0, w, h, QtGui.QColor("#1c1613"))
        if self.kind == "op":
            sc = _scaled_cover(self._pm, "op", w, art_h)
            if sc is not None and not sc.isNull():
                sx = (w - sc.width()) // 2
                sy = min(0, (art_h - sc.height()) // 3)
                p.drawPixmap(sx, sy, sc)
        else:
            p.fillRect(0, 0, w, art_h, QtGui.QColor("#231c18"))
            draw_diagonal_stripes(p, QtCore.QRectF(0, 0, w, art_h),
                                  QtGui.QColor(214, 72, 40, 14), spacing=14, stripe_w=4)
            sc = _scaled_cover(self._pm, "wp", w, art_h)
            if sc is not None and not sc.isNull():
                sx = (w - sc.width()) // 2
                sy = max(4, (art_h - sc.height()) // 2)
                p.drawPixmap(sx, sy, sc)

        if ht > 0.01:
            p.fillRect(0, 0, w, h, QtGui.QColor(240, 228, 200, int(20 * ht)))
        if active_sel:
            p.fillRect(0, 0, w, h, QtGui.QColor(214, 72, 40, 26))
        if muted_slot:
            p.fillRect(0, 0, w, h, QtGui.QColor(17, 13, 11, 165))

        # 2. Flat wide industrial tier plaque
        roman = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI"}.get(self.tier, str(self.tier))
        if self._compact:
            px, py, pw, ph, fpx = (3.0, 21.0, 22.0, 15.0, 10) if small_compact else (4.0, 25.0, 24.0, 16.0, 11)
        elif active_sel:
            px, py, pw, ph, fpx = 22.0, 4.0, 27.0, 18.0, 12
        else:
            px, py, pw, ph, fpx = 4.0, 4.0, 27.0, 18.0, 12
        plaque = QtGui.QPolygonF([
            QtCore.QPointF(px + 3.0, py),
            QtCore.QPointF(px + pw, py),
            QtCore.QPointF(px + pw - 3.0, py + ph),
            QtCore.QPointF(px, py + ph),
        ])
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(23, 18, 15, 235))
        p.drawPolygon(plaque)
        p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["text_dim"]) if muted_slot else tcol, 1.4))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawPolygon(plaque)
        p.setFont(condensed_font(fpx, bold=True, italic=True))
        p.setPen(QtGui.QColor(TOKENS["text_dim"]) if muted_slot else tcol)
        p.drawText(QtCore.QRectF(px, py, pw, ph), QtCore.Qt.AlignCenter, roman)

        # 3. Slanted top-right cost badge with rust accent
        if not self._compact:
            tw, th = 27.0, 21.0
            tag_poly = QtGui.QPolygonF([
                QtCore.QPointF(w - tw + 4.5, 0.0),
                QtCore.QPointF(float(w), 0.0),
                QtCore.QPointF(float(w), th),
                QtCore.QPointF(w - tw, th),
            ])
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(23, 18, 15, 235))
            p.drawPolygon(tag_poly)
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["rust"]), 1.8))
            p.drawLine(QtCore.QPointF(w - tw + 4.5, 0.0), QtCore.QPointF(w - tw, th))
            p.setFont(condensed_font(13, True, italic=True))
            p.setPen(QtGui.QColor(TOKENS["accent_amber"]))
            p.drawText(QtCore.QRectF(w - tw + 4.0, 0.0, tw - 4.0, th), QtCore.Qt.AlignCenter, str(self.price))
        else:
            tw, th, cy_p = (20.0, 15.0, 21.0) if small_compact else (22.0, 17.0, 24.0)
            tag_poly = QtGui.QPolygonF([
                QtCore.QPointF(w - tw + 3.5, cy_p),
                QtCore.QPointF(float(w), cy_p),
                QtCore.QPointF(float(w), cy_p + th),
                QtCore.QPointF(w - tw, cy_p + th),
            ])
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(23, 18, 15, 225))
            p.drawPolygon(tag_poly)
            p.setFont(condensed_font(10 if small_compact else 11, True, italic=True))
            p.setPen(QtGui.QColor(TOKENS["accent_amber"] if not muted_slot else TOKENS["text_dim"]))
            p.drawText(QtCore.QRectF(w - tw + 3.0, cy_p, tw - 4.0, th), QtCore.Qt.AlignCenter, str(self.price))

        # 4. Left pact icons
        if not self._compact and self._pact_icons:
            iy = 23
            for ip in self._pact_icons[:3]:
                sc_i = _pact_pm(ip, 11)
                if sc_i is None or sc_i.isNull():
                    continue
                p.setPen(QtGui.QPen(QtGui.QColor("#4a3e34"), 1.0))
                p.setBrush(QtGui.QColor(23, 18, 15, 215))
                p.drawRect(4, iy, 15, 15)
                p.drawPixmap(6, iy + 2, sc_i)
                iy += 17

        # 5. Signature Ursus slanted deep teal-slate (#3e4b4e) nameplate + cream text
        tr_g = QtGui.QLinearGradient(0, strip_y - 12, 0, strip_y)
        tr_g.setColorAt(0.0, QtGui.QColor(17, 13, 11, 0))
        tr_g.setColorAt(1.0, QtGui.QColor(17, 13, 11, 145))
        p.fillRect(0, max(0, strip_y - 12), w, 12, tr_g)

        p.fillRect(0, strip_y, w, name_h, QtGui.QColor("#2a221d" if muted_slot else "#c7baa0"))
        bar_poly = QtGui.QPolygonF([
            QtCore.QPointF(0.0, float(strip_y)),
            QtCore.QPointF(w * 0.91, float(strip_y)),
            QtCore.QPointF(w * 0.85, float(strip_y + name_h)),
            QtCore.QPointF(0.0, float(strip_y + name_h)),
        ])
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor("#221b17" if muted_slot else "#3e4b4e"))
        p.drawPolygon(bar_poly)
        if not muted_slot:
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["rust"]), 1.6))
            p.drawLine(QtCore.QPointF(w * 0.91, float(strip_y)),
                       QtCore.QPointF(w * 0.85, float(strip_y + name_h)))

        nr = QtCore.QRectF(5.0, float(strip_y), w - 12.0, float(name_h))
        name_px = (11 if w < 74 else 12) if (self._compact and w < 88) else 13
        p.setFont(sans_font(name_px, True))
        p.setPen(QtGui.QColor(TOKENS["text_dim"] if muted_slot else TOKENS["card_name_fg"]))
        fm = QtGui.QFontMetrics(p.font())
        p.drawText(nr, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                   fm.elidedText(self.name, QtCore.Qt.ElideRight, int(nr.width())))

        p.fillRect(QtCore.QRectF(0.0, float(h - stripe_h), float(w), float(stripe_h)),
                   QtGui.QColor("#4a3e34") if muted_slot else tcol)
        self._paint_equips_badge(p, w, h, strip_y)
        self._paint_banned_overlay(p, w, h, strip_y)
        p.restore()

        # 6. Outer constructivist frame
        if active_sel:
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor("#e83b56" if self._banned else TOKENS["rust_hi"]), 2.0))
            p.drawPath(clip)
            p.setPen(QtGui.QPen(QtGui.QColor("#ffbcc7" if self._banned else TOKENS["cream"]), 1.0))
            p.drawRect(QtCore.QRectF(2.5, 2.5, w - 5.0, h - 5.0))
            tri = QtGui.QPolygonF([
                QtCore.QPointF(w - 19.0, h - stripe_h),
                QtCore.QPointF(float(w - 1), h - stripe_h),
                QtCore.QPointF(float(w - 1), h - stripe_h - 19.0),
            ])
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor("#d92b45" if self._banned else TOKENS["rust"]))
            p.drawPolygon(tri)
            ck = QtGui.QPainterPath()
            ck.moveTo(w - 9.8, h - stripe_h - 5.8)
            ck.lineTo(w - 7.3, h - stripe_h - 3.5)
            ck.lineTo(w - 3.3, h - stripe_h - 8.2)
            cpen = QtGui.QPen(QtGui.QColor(TOKENS["cream"]), 1.7)
            cpen.setCapStyle(QtCore.Qt.SquareCap)
            cpen.setJoinStyle(QtCore.Qt.MiterJoin)
            p.setPen(cpen)
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(ck)
        elif self._banned:
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor("#e83b56"), 1.6))
            p.drawPath(clip)
        elif self._compact and self._highlighted and self._is_key:
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor("#ffd24c" if ht > 0.02 else "#f3b322"), 2.0))
            p.drawPath(clip)
        elif ht > 0.02:
            bcol = lerp_color(QtGui.QColor("#4a3e34"), QtGui.QColor(TOKENS["rust_hi"]), ht)
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(bcol, 1.5))
            p.drawPath(clip)
        elif self._compact and self._highlighted:
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["rust"] if self._hover else "#6e4c3a"), 1.1))
            p.drawPath(clip)
        else:
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor("#3e342c"), 1.0))
            p.drawPath(clip)
        self._paint_drop_overlay(p, w, h)

    def _ensure_idle_cache(self, w, h, dpr):
        eq_sig = tuple((wn, bool(tr)) for wn, _pm, tr in self._equips) if self._equips else ()
        ck = (
            w, h, round(dpr, 2),
            TOKENS["bg_surface"], TOKENS["accent_cyan"],
            self.tier, self._diy,
            self._selected, self._highlighted, self._is_key, self._banned, self._compact,
            eq_sig,
        )
        pm = self._idle_cache_pm if self._idle_cache_key == ck else None
        if pm is None:
            pw = max(1, int(round(w * dpr)))
            ph = max(1, int(round(h * dpr)))
            pm = QtGui.QPixmap(pw, ph)
            pm.setDevicePixelRatio(dpr)
            pm.fill(QtCore.Qt.transparent)
            bp = QtGui.QPainter(pm)
            bp.setRenderHint(QtGui.QPainter.Antialiasing, True)
            bp.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
            self._paint_body(bp, w, h)
            bp.end()
            self._idle_cache_key = ck
            self._idle_cache_pm = pm
        return pm

    def prewarm_render(self, target_w=None):
        """空闲分片提前完成离屏缩放与静态态卡片缓存，消除首次切到配队页时的重绘卡顿。"""
        want_h = SQUAD_CARD_H if self._compact else CARD_H
        if target_w is not None:
            tw = max(48, int(target_w))
            if self.width() != tw or self.height() != want_h:
                self.resize(tw, want_h)
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        dpr = float(self.devicePixelRatioF() or 1.0)
        self._ensure_idle_cache(w, h, dpr)

    def paintEvent(self, e):
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        # 静态态（无悬停动画、无拖拽叠加）使用 HiDPI 离屏 QPixmap 缓冲，切页/滚动时 40+ 卡片单次贴图 <2ms
        if self._hover_t <= 0.005 and not self._hover and not self._drop_mode:
            dpr = float(self.devicePixelRatioF() or 1.0)
            pm = self._ensure_idle_cache(w, h, dpr)
            p = QtGui.QPainter(self)
            p.drawPixmap(0, 0, pm)
            p.end()
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        self._paint_body(p, w, h)
        p.end()

    def _paint_body(self, p, w, h):
        if is_closure():
            self._paint_closure(p, w, h)
            return
        if is_ursus():
            self._paint_ursus(p, w, h)
            return
        ht = self._hover_t
        tcol = QtGui.QColor(TIER_COLORS.get(self.tier, TOKENS["text_secondary"]))
        active_sel = self._selected and not self._compact
        muted_slot = self._compact and not self._highlighted

        small_compact = self._compact and w < 78
        stripe_h = 3 if small_compact else 4
        name_h = (20 if small_compact else 24) if self._compact else 26
        strip_y = h - stripe_h - name_h
        art_h = max(32, strip_y)

        # 1. Crisp portrait / weapon backdrop framed cleanly above nameplate
        p.fillRect(0, 0, w, h, QtGui.QColor("#11151c"))
        if self.kind == "op":
            sc = _scaled_cover(self._pm, "op", w, art_h)
            if sc is not None and not sc.isNull():
                sx = (w - sc.width()) // 2
                sy = min(0, (art_h - sc.height()) // 3)
                p.drawPixmap(sx, sy, sc)
        else:
            draw_diagonal_stripes(p, QtCore.QRectF(0, 0, w, art_h),
                                  QtGui.QColor(255, 255, 255, 7), spacing=14, stripe_w=5)
            sc = _scaled_cover(self._pm, "wp", w, art_h)
            if sc is not None and not sc.isNull():
                sx = (w - sc.width()) // 2
                sy = max(4, (art_h - sc.height()) // 2)
                p.drawPixmap(sx, sy, sc)

        if ht > 0.01:
            p.fillRect(0, 0, w, h, QtGui.QColor(255, 255, 255, int(24 * ht)))
        if active_sel:
            p.fillRect(0, 0, w, h, QtGui.QColor(34, 227, 178, 28))
        if muted_slot:
            p.fillRect(0, 0, w, h, QtGui.QColor(11, 12, 13, 155))

        # 2. Dark bottom gradient scrim + Terminal mint nameplate wash
        scrim_y = max(0, strip_y - 16)
        grad = QtGui.QLinearGradient(0, scrim_y, 0, strip_y)
        grad.setColorAt(0.0, QtGui.QColor(11, 12, 13, 0))
        grad.setColorAt(1.0, QtGui.QColor(11, 12, 13, 185))
        p.fillRect(0, scrim_y, w, strip_y - scrim_y, grad)
        p.fillRect(0, strip_y, w, name_h, QtGui.QColor("#131719" if muted_slot else "#152622"))
        if not muted_slot:
            p.fillRect(0, strip_y, w, 1, QtGui.QColor(34, 227, 178, 105))

        # 3. Top-left big tier number
        if self._compact:
            tier_x, tier_y, tier_px = (3.0, 21.0, 13) if small_compact else (4.0, 25.0, 15)
        elif active_sel:
            tier_x, tier_y, tier_px = 22.0, 2.0, 18
        else:
            tier_x, tier_y, tier_px = 5.0, 2.0, 19
        p.setFont(condensed_font(tier_px, True))
        p.setPen(QtGui.QColor(0, 0, 0, 210))
        p.drawText(QtCore.QRectF(tier_x + 1.0, tier_y + 1.0, 24.0, 24.0),
                   QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop, str(self.tier))
        p.setPen(tcol if not muted_slot else QtGui.QColor(TOKENS["text_dim"]))
        p.drawText(QtCore.QRectF(tier_x, tier_y, 24.0, 24.0),
                   QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop, str(self.tier))

        # 4. Top-right black chamfered cost tag
        if not self._compact:
            tw, th = 27.0, 22.0
            tag_poly = QtGui.QPolygonF([
                QtCore.QPointF(w - tw, 0.0),
                QtCore.QPointF(float(w), 0.0),
                QtCore.QPointF(float(w), th),
                QtCore.QPointF(w - tw + 5.0, th),
                QtCore.QPointF(w - tw, th - 5.0),
            ])
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(8, 10, 14, 230))
            p.drawPolygon(tag_poly)
            p.setFont(condensed_font(14, True))
            p.setPen(QtGui.QColor(TOKENS["accent_amber"]))
            p.drawText(QtCore.QRectF(w - tw + 3.0, 0.0, tw - 4.0, th),
                       QtCore.Qt.AlignCenter, str(self.price))
        else:
            tw, th, cy_p = (20.0, 15.0, 21.0) if small_compact else (22.0, 17.0, 24.0)
            tag_poly = QtGui.QPolygonF([
                QtCore.QPointF(w - tw, cy_p),
                QtCore.QPointF(float(w), cy_p),
                QtCore.QPointF(float(w), cy_p + th),
                QtCore.QPointF(w - tw + 4.0, cy_p + th),
            ])
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(8, 10, 14, 215))
            p.drawPolygon(tag_poly)
            p.setFont(condensed_font(10 if small_compact else 11, True))
            p.setPen(QtGui.QColor(TOKENS["accent_amber"] if not muted_slot else TOKENS["text_dim"]))
            p.drawText(QtCore.QRectF(w - tw + 3.0, cy_p, tw - 4.0, th),
                       QtCore.Qt.AlignCenter, str(self.price))

        # 5. Pact icons column along left edge
        if not self._compact and self._pact_icons:
            iy = 23
            for ip in self._pact_icons[:3]:
                sc_i = _pact_pm(ip, 11)
                if sc_i is None or sc_i.isNull():
                    continue
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor(8, 10, 14, 195))
                p.drawRect(4, iy, 15, 15)
                p.drawPixmap(6, iy + 2, sc_i)
                iy += 17

        # 6. Crisp name on bottom bar
        nr = QtCore.QRectF(4.0, float(strip_y), w - 8.0, float(name_h))
        name_px = (11 if w < 74 else 12) if (self._compact and w < 88) else 13
        p.setFont(sans_font(name_px, True))
        p.setPen(QtGui.QColor(TOKENS["text_dim"] if muted_slot else "#ffffff"))
        fm = QtGui.QFontMetrics(p.font())
        p.drawText(nr, QtCore.Qt.AlignHCenter | QtCore.Qt.AlignVCenter,
                   fm.elidedText(self.name, QtCore.Qt.ElideRight, int(nr.width())))

        # 7. Thick colored tier stripe along bottom edge
        stripe_col = QtGui.QColor(TOKENS["text_dim"] if muted_slot else tcol)
        p.fillRect(QtCore.QRectF(0.0, h - stripe_h, float(w), float(stripe_h)), stripe_col)

        self._paint_equips_badge(p, w, h, strip_y)
        self._paint_banned_overlay(p, w, h, strip_y)

        # 8. Hover sliding accent bottom bar (160ms)
        if ht > 0.02 and not active_sel and not self._banned:
            p.fillRect(QtCore.QRectF(0.0, h - stripe_h - 2.0, float(w) * ht, 2.0),
                       QtGui.QColor("#ffd24c" if (self._compact and self._is_key and self._highlighted) else TOKENS["accent_cyan"]))
            bcol = QtGui.QColor("#ffd24c" if (self._compact and self._is_key and self._highlighted) else TOKENS["accent_cyan"])
            bcol.setAlpha(int(210 * ht))
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(bcol, 1.5))
            p.drawRect(QtCore.QRectF(0.75, 0.75, w - 1.5, h - 1.5))

        # 9. Selected / banned / key frame + bottom-right cyan corner triangle
        if active_sel:
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor("#e83b56" if self._banned else "#ffffff"), 2.0))
            p.drawRect(QtCore.QRectF(1.0, 1.0, w - 2.0, h - 2.0))
            p.setPen(QtGui.QPen(QtGui.QColor("#ff9aaa" if self._banned else TOKENS["accent_cyan"]), 1.5))
            p.drawRect(QtCore.QRectF(2.5, 2.5, w - 5.0, h - 5.0))

            tri = QtGui.QPolygonF([
                QtCore.QPointF(w - 19.0, h - stripe_h),
                QtCore.QPointF(float(w), h - stripe_h),
                QtCore.QPointF(float(w), h - stripe_h - 19.0),
            ])
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor("#d92b45" if self._banned else TOKENS["accent_cyan"]))
            p.drawPolygon(tri)

            ck = QtGui.QPainterPath()
            ck.moveTo(w - 9.8, h - stripe_h - 5.8)
            ck.lineTo(w - 7.3, h - stripe_h - 3.5)
            ck.lineTo(w - 3.3, h - stripe_h - 8.2)
            cpen = QtGui.QPen(QtGui.QColor("#ffffff" if self._banned else "#090b0e"), 1.7)
            cpen.setCapStyle(QtCore.Qt.SquareCap)
            cpen.setJoinStyle(QtCore.Qt.MiterJoin)
            p.setPen(cpen)
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(ck)
        elif self._banned:
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor("#e83b56"), 1.6))
            p.drawRect(QtCore.QRectF(0.75, 0.75, w - 1.5, h - 1.5))
        elif self._compact and self._highlighted and self._is_key:
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor("#ffd24c" if ht > 0.02 else "#f3b322"), 2.0))
            p.drawRect(QtCore.QRectF(1.0, 1.0, w - 2.0, h - 2.0))
        elif self._compact and self._highlighted:
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["accent_cyan_dim"] if not self._hover else TOKENS["accent_cyan"]), 1.0))
            p.drawRect(QtCore.QRectF(0.5, 0.5, w - 1.0, h - 1.0))
        self._paint_drop_overlay(p, w, h)


_SKILL_NUM_RE = re.compile(r"[+\-*]?\d+(?:\.\d+)?%?s?")
_SKILL_TOK_RE = re.compile(r"[+\-*]?\d+(?:\.\d+)?%?s?|[A-Za-z0-9_]+|.")


def _merge_skill_7_m3(s7, sm):
    """以 7 级描述为主干，把专三有差异的数值/词句用括号标注在后（如 +70%(+90%)、200%(250%)）。"""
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


class HoverCard(QtWidgets.QWidget):
    """鼠标停在卡片上时弹出的详情浮层：Header（头像+名字+统一配色羁绊+阶数）/ Body（效果与合并技能）/ Footer（触发与别名）。"""

    WIDTH = 540
    PAD = 14

    @property
    def BG(self):
        return TOKENS["bg_panel_alt"]

    @property
    def BORDER(self):
        if is_closure():
            return TOKENS["win_edge"]
        if is_ursus():
            return TOKENS["border_hover"]
        return TOKENS["border_default"]

    def __init__(self):
        super().__init__(None, QtCore.Qt.ToolTip | QtCore.Qt.FramelessWindowHint)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setFixedWidth(self.WIDTH)
        pad = self.PAD

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(pad, pad, pad, pad)
        root.setSpacing(10)

        # ---- Header: Avatar + Name + Uniform Pacts + Tier + Meta ----
        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(12)
        self.pic = QtWidgets.QLabel(self)
        self.pic.setFixedSize(60, 60)
        self.pic.setScaledContents(True)
        hdr.addWidget(self.pic, 0, QtCore.Qt.AlignTop)

        hcol = QtWidgets.QVBoxLayout()
        hcol.setSpacing(4)
        trow = QtWidgets.QHBoxLayout()
        trow.setSpacing(6)
        self.title = QtWidgets.QLabel(self)
        self.title.setWordWrap(False)
        self.title.setSizePolicy(QtWidgets.QSizePolicy.Maximum, QtWidgets.QSizePolicy.Preferred)
        self.header_pacts_host = QtWidgets.QWidget(self)
        self.header_pacts_host.setStyleSheet("background: transparent;")
        self.header_pacts_lay = QtWidgets.QHBoxLayout(self.header_pacts_host)
        self.header_pacts_lay.setContentsMargins(0, 0, 0, 0)
        self.header_pacts_lay.setSpacing(5)
        self.tier_tag = QtWidgets.QLabel(self)
        self.tier_tag.setFont(condensed_font(13, True))
        self.tier_tag.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        trow.addWidget(self.title, 0, QtCore.Qt.AlignVCenter)
        trow.addWidget(self.header_pacts_host, 0, QtCore.Qt.AlignVCenter)
        trow.addStretch(1)
        trow.addWidget(self.tier_tag, 0, QtCore.Qt.AlignVCenter)
        hcol.addLayout(trow)

        self.meta = QtWidgets.QLabel(self)
        self.meta.setWordWrap(True)
        hcol.addWidget(self.meta)
        hdr.addLayout(hcol, 1)
        root.addLayout(hdr)

        self._sep1 = QtWidgets.QFrame(self)
        self._sep1.setFixedHeight(1)
        root.addWidget(self._sep1)

        # ---- Body: Skills & Effects ----
        self.body = QtWidgets.QLabel(self)
        self.body.setWordWrap(True)
        self.body.setTextFormat(QtCore.Qt.RichText)
        root.addWidget(self.body)

        # ---- Footer: Pact Chips + Trigger / Aliases ----
        self.footer_sep = QtWidgets.QFrame(self)
        self.footer_sep.setFixedHeight(1)
        root.addWidget(self.footer_sep)

        self.footer_box = QtWidgets.QWidget(self)
        fl = QtWidgets.QVBoxLayout(self.footer_box)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(6)
        self.footer_chips = FlowBox(6, 5, parent=self.footer_box)
        fl.addWidget(self.footer_chips)
        self.footer_alias = QtWidgets.QLabel(self.footer_box)
        self.footer_alias.setWordWrap(True)
        fl.addWidget(self.footer_alias)
        root.addWidget(self.footer_box)
        self.apply_theme()
        self.hide()

    def apply_theme(self):
        rad = "border-radius:4px;" if is_closure() else ""
        self.pic.setStyleSheet("border: 1px solid %s; background: %s; %s" % (
            TOKENS["border_default"], TOKENS["bg_well"], rad))
        # 字号统一走 qss_px()（内联样式表绕过 build_stylesheet()，写死 px 会在 4K 上比例跑掉）
        self.title.setStyleSheet(
            "color:%s; %s font-weight:700; background:transparent;"
            % (TOKENS["text_bright"], qss_px(18))
        )
        self.meta.setStyleSheet(
            "color:%s; %s font-weight:600; background:transparent;"
            % (TOKENS["accent_cyan"], qss_px(14))
        )
        self._sep1.setStyleSheet("background:%s; border:none;" % TOKENS["border_default"])
        self.body.setStyleSheet("color:%s; %s background:transparent;"
                                % (TOKENS["text_primary"], qss_px(14)))
        self.footer_sep.setStyleSheet("background:%s; border:none;" % TOKENS["border_default"])
        self.footer_alias.setStyleSheet("color:%s; %s background:transparent;"
                                        % (TOKENS["text_dim"], qss_px(13)))
        self.update()

    def paintEvent(self, e):
        """实心深底浮层：可露希尔为 6px 圆角蓝框 + 3px Y2K 虹彩顶条；终端为切角战术框。"""
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        if is_closure():
            r = QtCore.QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
            path = QtGui.QPainterPath()
            path.addRoundedRect(r, 6.0, 6.0)
            p.save()
            p.setClipPath(path)
            p.fillPath(path, QtGui.QColor(self.BG))
            # 3px signature Y2K rainbow top strip (y=0.75..3.75, keeps y=5 pure opaque BG)
            draw_y2k_bar(p, QtCore.QRectF(r.left(), r.top(), r.width(), 3.0))
            p.restore()
            p.setPen(QtGui.QPen(QtGui.QColor(self.BORDER), 1.5))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(path)
            p.end()
            return
        if is_ursus():
            # Constructivist riveted metal plate: opaque warm espresso + 3px rust-red top hazard bar + corner rivets
            r = QtCore.QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
            path = chamfer_path(r, tl=0.0, tr=0.0, br=12.0, bl=0.0)
            p.save()
            p.setClipPath(path)
            p.fillPath(path, QtGui.QColor(self.BG))
            draw_diagonal_stripes(p, QtCore.QRectF(r.left(), r.top(), r.width(), 3.0),
                                  QtGui.QColor(TOKENS["rust"]), spacing=10, stripe_w=4)
            p.fillRect(QtCore.QRectF(r.left(), r.bottom() - 2.5, r.width(), 2.5), QtGui.QColor(TOKENS["rust"]))
            p.restore()
            p.setPen(QtGui.QPen(QtGui.QColor(self.BORDER), 1.2))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(path)
            draw_rivet(p, 9.0, 10.0, 2.5)
            draw_rivet(p, self.width() - 9.0, 10.0, 2.5)
            p.end()
            return
        r = QtCore.QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        path = chamfer_path(r, tl=0.0, tr=12.0, br=0.0, bl=12.0)
        p.fillPath(path, QtGui.QColor(self.BG))
        p.setPen(QtGui.QPen(QtGui.QColor(self.BORDER), 1.0))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawPath(path)
        p.setPen(QtGui.QPen(QtGui.QColor(TOKENS["accent_cyan"]), 2.0))
        p.drawLine(QtCore.QPointF(r.left(), r.top() + 12), QtCore.QPointF(r.left(), r.top()))
        p.drawLine(QtCore.QPointF(r.left(), r.top()), QtCore.QPointF(r.left() + 14, r.top()))
        p.drawLine(QtCore.QPointF(r.right() - 14, r.bottom()), QtCore.QPointF(r.right(), r.bottom()))
        p.drawLine(QtCore.QPointF(r.right(), r.bottom() - 12), QtCore.QPointF(r.right(), r.bottom()))
        p.end()

    def show_for(self, title, meta, body, pixmap=None, tier=1, header_pacts=None, footer_tags=None, alias_text=""):
        self.title.setText(title)
        self.meta.setText(meta)
        self.body.setText(body)
        tcol = TIER_COLORS.get(tier or 1, TOKENS["text_secondary"])
        pill_r = "border-radius:9px;" if is_closure() else ""
        self.tier_tag.setText("T%d · %s" % (tier or 1, TIER_NAMES.get(tier or 1, "")))
        self.tier_tag.setStyleSheet(
            "color:%s; background:%s; border:1px solid %s; padding:1px 7px; %s" % (
                tcol, TOKENS["bg_well"], tcol, pill_r
            )
        )
        # 名字右侧统一配色的羁绊标签（不再按核心/激活等颜色区分）
        _clear_layout(self.header_pacts_lay)
        hp_list = [str(x).strip() for x in (header_pacts or ()) if str(x).strip()]
        uniform_pact_qss = (
            "color:%s; background:%s; border:1px solid %s; padding:1px 7px; %s"
            % (TOKENS["text_primary"], TOKENS["bg_surface"], TOKENS["border_default"], pill_r)
        )
        for ptxt in hp_list:
            pc = QtWidgets.QLabel(ptxt, self.header_pacts_host)
            pc.setFont(sans_font(12, bold=True))
            pc.setStyleSheet(uniform_pact_qss)
            self.header_pacts_lay.addWidget(pc)
        self.header_pacts_host.setVisible(bool(hp_list))

        if pixmap is not None and not pixmap.isNull():
            self.pic.setPixmap(pixmap)
            self.pic.show()
        else:
            self.pic.hide()

        _clear_layout(self.footer_chips._flow)
        tags = list(footer_tags or [])
        uniform_tag_qss = (
            "color:%s; background:%s; border:1px solid %s; padding:2px 8px; %s"
            % (TOKENS["text_secondary"], TOKENS["bg_well"], TOKENS["border_subtle"], pill_r)
        )
        for tag in tags:
            text = tag.get("text", "")
            if not text:
                continue
            chip = QtWidgets.QLabel(text, self.footer_chips)
            chip.setFont(sans_font(12))
            chip.setStyleSheet(uniform_tag_qss)
            self.footer_chips.add_widget(chip)
        self.footer_chips.setVisible(bool(tags))
        if alias_text:
            self.footer_alias.setText(alias_text)
            self.footer_alias.show()
        else:
            self.footer_alias.hide()
        has_footer = bool(tags or alias_text)
        self.footer_sep.setVisible(has_footer)
        self.footer_box.setVisible(has_footer)
        if tags:
            self.footer_chips._flow.invalidate()
            self.footer_chips.setMinimumWidth(self.WIDTH - 2 * self.PAD)
            self.footer_chips.sync_height()

        self.adjustSize()
        try:
            h = self.layout().heightForWidth(self.WIDTH)
            if h and h > 0:
                self.setFixedHeight(int(h))
        except Exception:
            pass
        pos = QtGui.QCursor.pos()
        scr = QtWidgets.QApplication.screenAt(pos) or QtWidgets.QApplication.primaryScreen()
        if scr is None:
            self.move(int(pos.x() + 18), int(pos.y() + 14))
        else:
            geo = scr.availableGeometry()
            x = pos.x() + 18
            y = pos.y() + 14
            if x + self.width() > geo.right():
                x = pos.x() - self.width() - 14
            if y + self.height() > geo.bottom():
                y = max(geo.top() + 4, geo.bottom() - self.height() - 6)
            self.move(int(max(geo.left(), x)), int(y))
        self.show()
        self.raise_()


# ---- 快速抓屏 ---------------------------------------------------------------
# pyautogui 的截图实测：整屏 42ms、一条 47px 高的带子也要 37ms（它内部总是先抓整屏再裁）。
# 直接 BitBlt + GetDIBits 到 numpy：整屏 30ms、带子 6ms，内容完全一致。
# 轮询只截那一条带，从 37ms 降到 6ms —— 这是"平时也卡"的主要原因。
class _FastGrab(object):
    SRCCOPY = 0x00CC0020
    _MAX_SLOTS = 3  # 保留 3 组 (w, h) 位图（指纹带 + 全屏 + 行带），LRU 淘汰避免频繁重建 8MB 位图

    def __init__(self):
        self.ok = False
        self._lock = threading.Lock()
        self.hdc_mem = None
        self._orig_bmp = None
        self._slots = {}   # (w, h) -> (hbitmap, buf)（Python 3.7+ 按插入/访问序作为 LRU）
        try:
            import ctypes
            from ctypes import wintypes
            self.ctypes = ctypes
            self.wintypes = wintypes
            self._HGDI_ERROR = ctypes.c_void_p(-1).value

            class BMIH(ctypes.Structure):
                _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                            ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                            ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                            ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                            ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                            ("biClrImportant", wintypes.DWORD)]

            self._BMIH = BMIH
            self.user32 = ctypes.WinDLL("user32", use_last_error=True)
            self.gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
            # 显式声明 64 位 Windows 句柄签名，避免 ctypes 默认 c_int 截断 64 位 HDC/HBITMAP
            self.user32.GetDC.argtypes = [wintypes.HWND]
            self.user32.GetDC.restype = wintypes.HDC
            self.user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
            self.user32.ReleaseDC.restype = ctypes.c_int
            self.gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
            self.gdi32.CreateCompatibleDC.restype = wintypes.HDC
            self.gdi32.DeleteDC.argtypes = [wintypes.HDC]
            self.gdi32.DeleteDC.restype = wintypes.BOOL
            self.gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
            self.gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
            self.gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
            self.gdi32.SelectObject.restype = wintypes.HGDIOBJ
            self.gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
            self.gdi32.DeleteObject.restype = wintypes.BOOL
            self.gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                          ctypes.c_int, wintypes.HDC, ctypes.c_int, ctypes.c_int,
                                          wintypes.DWORD]
            self.gdi32.BitBlt.restype = wintypes.BOOL
            self.gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT,
                                             wintypes.UINT, ctypes.c_void_p, ctypes.POINTER(BMIH),
                                             wintypes.UINT]
            self.gdi32.GetDIBits.restype = ctypes.c_int

            hdc = self.user32.GetDC(None)
            self.hdc_mem = self.gdi32.CreateCompatibleDC(hdc) if hdc else None
            if hdc:
                self.user32.ReleaseDC(None, hdc)
            self.ok = bool(self.hdc_mem)
        except Exception:
            self.ok = False

    def close(self):
        with self._lock:
            if not self.ok:
                return
            self.ok = False
            try:
                if self.hdc_mem and self._orig_bmp:
                    self.gdi32.SelectObject(self.hdc_mem, self._orig_bmp)
                for bmp, _ in list(self._slots.values()):
                    if bmp:
                        self.gdi32.DeleteObject(bmp)
                self._slots.clear()
                if self.hdc_mem:
                    self.gdi32.DeleteDC(self.hdc_mem)
                    self.hdc_mem = None
            except Exception:
                pass

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def _get_slot(self, hdc_screen, w, h):
        key = (w, h)
        slot = self._slots.get(key)
        if slot is not None:
            # LRU 刷新：移到 dict 尾部，防止全屏 8MB 位图被行带微抖淘汰
            del self._slots[key]
            self._slots[key] = slot
            return slot
        if len(self._slots) >= self._MAX_SLOTS:
            old_key = next(iter(self._slots))
            old_bmp, _ = self._slots.pop(old_key)
            if old_bmp:
                self.gdi32.DeleteObject(old_bmp)
        bmp = self.gdi32.CreateCompatibleBitmap(hdc_screen, w, h)
        if not bmp:
            return None
        buf = np.empty((h, w, 4), np.uint8)
        self._slots[key] = (bmp, buf)
        return bmp, buf

    def grab(self, x, y, w, h):
        """返回 BGR 副本；失败返回 None（调用方退回 pyautogui）。"""
        w, h = int(w), int(h)
        if not self.ok or w <= 0 or h <= 0:
            return None
        with self._lock:
            if not self.ok:
                return None
            hdc_screen = None
            try:
                ctypes = self.ctypes
                hdc_screen = self.user32.GetDC(None)
                if not hdc_screen:
                    return None
                slot = self._get_slot(hdc_screen, w, h)
                if slot is None:
                    return None
                bmp, buf = slot
                prev = self.gdi32.SelectObject(self.hdc_mem, bmp)
                if not prev or prev == self._HGDI_ERROR:
                    return None
                if self._orig_bmp is None:
                    self._orig_bmp = prev
                try:
                    if not self.gdi32.BitBlt(self.hdc_mem, 0, 0, w, h, hdc_screen, int(x), int(y), self.SRCCOPY):
                        return None
                finally:
                    # 遵守 GDI 契约：调用 GetDIBits 前必须把 bmp 从 hdc_mem 选出
                    self.gdi32.SelectObject(self.hdc_mem, self._orig_bmp)
                bi = self._BMIH()
                bi.biSize = ctypes.sizeof(self._BMIH)
                bi.biWidth = w
                bi.biHeight = -h          # 负数 = 自上而下，和屏幕顺序一致
                bi.biPlanes = 1
                bi.biBitCount = 32
                bi.biCompression = 0
                lines = self.gdi32.GetDIBits(hdc_screen, bmp, 0, h,
                                             buf.ctypes.data_as(ctypes.c_void_p), ctypes.byref(bi), 0)
                if not lines:
                    return None
                return cv2.cvtColor(buf, cv2.COLOR_BGRA2BGR)
            except Exception:
                return None
            finally:
                if hdc_screen:
                    try:
                        self.user32.ReleaseDC(None, hdc_screen)
                    except Exception:
                        pass


_FAST_GRAB = None
_FAST_GRAB_LOCK = threading.Lock()
_CAP_FAST_GRAB = None
_CAP_FAST_GRAB_LOCK = threading.Lock()
_INSTANT_U32 = None
_INSTANT_U32_LOCK = threading.Lock()


def _get_instant_user32():
    """显式声明 64 位签名的 Win32 user32 句柄，供按 T 瞬时截屏快速读取屏幕/前台窗口矩形。"""
    global _INSTANT_U32
    u32 = _INSTANT_U32
    if u32 is None and sys.platform == "win32":
        with _INSTANT_U32_LOCK:
            if _INSTANT_U32 is None:
                import ctypes
                from ctypes import wintypes
                dll = ctypes.WinDLL("user32", use_last_error=True)
                dll.GetSystemMetrics.argtypes = [ctypes.c_int]
                dll.GetSystemMetrics.restype = ctypes.c_int
                dll.GetForegroundWindow.argtypes = []
                dll.GetForegroundWindow.restype = wintypes.HWND
                dll.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
                dll.GetWindowThreadProcessId.restype = wintypes.DWORD
                dll.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
                dll.GetWindowRect.restype = wintypes.BOOL
                _INSTANT_U32 = (dll, ctypes, wintypes)
            u32 = _INSTANT_U32
    return u32


def fast_grab(x, y, w, h):
    """区域截图（BGR）。优先 BitBlt，失败退回 pyautogui。"""
    w, h = int(w), int(h)
    if w <= 0 or h <= 0:
        return None
    global _FAST_GRAB
    fg = _FAST_GRAB
    if fg is None:
        with _FAST_GRAB_LOCK:
            if _FAST_GRAB is None:
                _FAST_GRAB = _FastGrab()
            fg = _FAST_GRAB
    img = fg.grab(x, y, w, h)
    if img is None:
        try:
            shot = pyautogui.screenshot(region=(int(x), int(y), w, h))
            return cv2.cvtColor(np.array(shot), cv2.COLOR_RGB2BGR)
        except Exception:
            return None
    return img


def fast_grab_instant(x, y, w, h):
    """按 T 专用的独立 BitBlt 截图通道：不与 Worker 60ms 轮询共用 _FastGrab 锁，按下瞬间零等待冻帧。"""
    w, h = int(w), int(h)
    if w <= 0 or h <= 0:
        return None
    global _CAP_FAST_GRAB
    fg = _CAP_FAST_GRAB
    if fg is None:
        with _CAP_FAST_GRAB_LOCK:
            if _CAP_FAST_GRAB is None:
                _CAP_FAST_GRAB = _FastGrab()
            fg = _CAP_FAST_GRAB
    img = fg.grab(x, y, w, h)
    if img is None:
        try:
            shot = pyautogui.screenshot(region=(int(x), int(y), w, h))
            return cv2.cvtColor(np.array(shot), cv2.COLOR_RGB2BGR)
        except Exception:
            return None
    return img


def prewarm_instant_grab():
    """提前初始化 _CAP_FAST_GRAB 及主屏位图槽位，消除第一次按 T 时的 GDI 首次分配耗时。"""
    if sys.platform != "win32":
        return
    try:
        u32_pack = _get_instant_user32()
        if not u32_pack:
            return
        u32, _ct, _wt = u32_pack
        sw, sh = int(u32.GetSystemMetrics(0)), int(u32.GetSystemMetrics(1))
        if sw <= 0 or sh <= 0:
            return
        global _CAP_FAST_GRAB
        fg = _CAP_FAST_GRAB
        if fg is None:
            with _CAP_FAST_GRAB_LOCK:
                if _CAP_FAST_GRAB is None:
                    _CAP_FAST_GRAB = _FastGrab()
                fg = _CAP_FAST_GRAB
        if not fg.ok:
            return
        with fg._lock:
            hdc = fg.user32.GetDC(None)
            if hdc:
                try:
                    fg._get_slot(hdc, sw, sh)
                finally:
                    fg.user32.ReleaseDC(None, hdc)
    except Exception:
        pass


# ---- 自动样本采集（异步零阻塞落盘）------------------------------------------
# 在实战遇到尚未收录测试图的占位原型组合、稳态反推 MISS 或已购/丢弃槽位样本时，
# 后台线程异步保存干净原图（已反解高亮框）到 dev/test_data/proto_auto/，
# 识别线程仅做内存 copy + 非阻塞入队（<0.5ms），绝不影响按 D 刷新速度。
class _AutoCapture:
    MAX_SESSION_FILES = 30
    MAX_DIR_FILES = 120
    MAX_MISS_SESSION = 5
    MAX_DROP_SESSION = 5
    MISS_COOLDOWN_SEC = 2.0
    DROP_COOLDOWN_SEC = 5.0
    _PROTO_LOG_RE = re.compile(r"^(.+?)\(([^)]*)\)->(.+)$")
    _SAFE_NAME_RE = re.compile(r'[\\/:*?"<>|\s]+')
    # dev/fixtures 与 dev/test_data/proto 已有真机实拍覆盖的 (proto, op) 组合，跳过重复采集
    _COVERED_PROTO_OPS = frozenset((
        ("Stormeye", "空弦"),
        ("Stormeye", "W"),
        ("郁金香", "缪尔赛思"),
        ("郁金香", "忍冬"),
        ("预备干员-近卫", "山"),
        ("Mechanist", "涤火杰西卡"),
        ("Mechanist", "斥罪"),
        ("Pith", "黑键"),
        ("Pith", "异客"),
        ("Sharp", "森蚺"),
    ))

    def __init__(self, save_dir=None, enabled=None, seed_covered=True):
        if enabled is None:
            env = os.environ.get("ARKPACTS_AUTO_CAP")
            if env == "0":
                enabled = False
            elif env == "1":
                enabled = True
            else:
                enabled = (not getattr(sys, "frozen", False))
        self.enabled = bool(enabled)
        self.save_dir = save_dir or os.path.join(resource_dir(), "dev", "test_data", "proto_auto")
        self._seen_hits = set(self._COVERED_PROTO_OPS) if seed_covered else set()
        self._seen_miss = set()
        self._seen_drop = set()
        self._saved = 0
        self._miss_saved = 0
        self._drop_saved = 0
        self._dir_count = 0
        self._last_miss_t = 0.0
        self._last_drop_t = 0.0
        self._q = None
        self._thread = None
        self._loaded_dir = False

    def _ensure_started(self):
        if not self._loaded_dir:
            self._loaded_dir = True
            self._scan_existing()
        if self._thread is None:
            q = queue.Queue(maxsize=4)
            self._q = q
            self._thread = threading.Thread(target=self._writer_loop, args=(q,), name="autocap", daemon=True)
            self._thread.start()

    def _scan_existing(self):
        if not os.path.isdir(self.save_dir):
            return
        try:
            self._dir_count = sum(1 for f in os.listdir(self.save_dir) if f.lower().endswith(".png"))
        except OSError:
            self._dir_count = 0
        mf = os.path.join(self.save_dir, "manifest.jsonl")
        if not os.path.exists(mf):
            return
        try:
            with open(mf, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(rec, dict):
                        continue
                    for item in rec.get("proto_log") or ():
                        m = self._PROTO_LOG_RE.match(str(item))
                        if m and m.group(3) != "MISS":
                            self._seen_hits.add((m.group(1), m.group(3)))
        except OSError:
            pass

    @classmethod
    def _safe(cls, text):
        return cls._SAFE_NAME_RE.sub("_", str(text or "")).strip("_")[:28] or "x"

    def _writer_loop(self, q):
        while True:
            item = q.get()
            if item is None:
                q.task_done()
                return
            img, fname, meta = item
            try:
                os.makedirs(self.save_dir, exist_ok=True)
                path = os.path.join(self.save_dir, fname)
                ok, buf = cv2.imencode(".png", img)
                if ok:
                    buf.tofile(path)
                    mf = os.path.join(self.save_dir, "manifest.jsonl")
                    with open(mf, "a", encoding="utf-8") as f:
                        f.write(json.dumps(meta, ensure_ascii=False) + "\n")
            except Exception:
                pass
            finally:
                q.task_done()

    def maybe_capture(self, img, row, geo_src, mode, dets, proto_log, drop_log):
        """在识别线程调用：未触发时微秒级返回；触发时只做一次内存 copy 并异步入队。"""
        if not self.enabled or row is None or mode != "ocr":
            return None
        if self._saved >= self.MAX_SESSION_FILES:
            return None
        if not proto_log and not drop_log:
            return None
        conf = float(row.get("conf") or 0.0)
        if geo_src != "detect" and conf < 0.60:
            return None
        if not self._loaded_dir:
            self._loaded_dir = True
            self._scan_existing()
        if self._dir_count + self._saved >= self.MAX_DIR_FILES:
            return None

        reason = None
        tag = None
        commit_key = None
        new_hits = []
        misses = []
        for entry in (proto_log or ()):
            m = self._PROTO_LOG_RE.match(str(entry))
            if not m:
                continue
            pr, _, rhs = m.group(1), m.group(2), m.group(3)
            if rhs == "MISS":
                misses.append(pr)
            elif (pr, rhs) not in self._seen_hits:
                new_hits.append((pr, rhs))

        now = time.monotonic()
        if new_hits:
            reason = "proto_hit"
            tag = "HIT_%s_%s" % (self._safe(new_hits[0][0]), self._safe(new_hits[0][1]))
            commit_key = new_hits
        elif (misses and geo_src == "detect" and conf >= 0.70
              and self._miss_saved < self.MAX_MISS_SESSION
              and now - self._last_miss_t >= self.MISS_COOLDOWN_SEC):
            mkey = (tuple(sorted(misses)), tuple(d["text"] for d in dets))
            if mkey not in self._seen_miss:
                reason = "proto_miss"
                tag = "MISS_%s" % self._safe(misses[0])
                commit_key = mkey
        elif (drop_log and geo_src == "detect" and conf >= 0.70
              and self._drop_saved < self.MAX_DROP_SESSION
              and now - self._last_drop_t >= self.DROP_COOLDOWN_SEC):
            dkey = tuple(sorted(str(x).split("(")[0] for x in drop_log))
            if dkey not in self._seen_drop:
                reason = "drop"
                tag = "DROP_n%d_d%d" % (len(dets), len(drop_log))
                commit_key = dkey

        if reason is None:
            return None

        self._ensure_started()
        ts = time.strftime("%Y%m%d_%H%M%S")
        fname = "%s_%s_%02d.png" % (tag, ts, self._saved + 1)
        meta = {
            "file": fname,
            "reason": reason,
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "geo": geo_src,
            "conf": round(conf, 2),
            "dets": [d["text"] for d in dets],
            "proto_log": list(proto_log or ()),
            "drop_log": list(drop_log or ()),
        }
        try:
            self._q.put_nowait((img.copy(), fname, meta))
        except queue.Full:
            return None
        # 入队成功后才提交去重表与配额，避免队列满时把未落盘的组合永久标成已采
        self._saved += 1
        if reason == "proto_hit":
            for k in commit_key:
                self._seen_hits.add(k)
        elif reason == "proto_miss":
            self._seen_miss.add(commit_key)
            self._miss_saved += 1
            self._last_miss_t = now
        elif reason == "drop":
            self._seen_drop.add(commit_key)
            self._drop_saved += 1
            self._last_drop_t = now
        return fname

    def stop(self, timeout=1.5):
        t, q = self._thread, self._q
        if t is None or q is None:
            return
        self._thread = None
        self._q = None
        try:
            try:
                q.put(None, timeout=0.3)
            except queue.Full:
                # 队列满时腾出一个槽位放入退出哨兵，确保后台线程能及时收敛退出
                try:
                    q.get_nowait()
                    q.task_done()
                except queue.Empty:
                    pass
                q.put(None, timeout=0.3)
            t.join(timeout=timeout)
        except Exception:
            pass


# ---- 既有逻辑：截屏 worker / 高亮 overlay（未改动） --------------------------
class Worker(QtCore.QThread):
    # dets, 截屏区域(屏幕坐标 x,y,w,h)：overlay 要按这个区域把相对坐标还原到屏幕上
    detections = QtCore.pyqtSignal(list, tuple)
    auto_status = QtCore.pyqtSignal(str)
    ban_detected = QtCore.pyqtSignal(dict)
    match_ended = QtCore.pyqtSignal(str)
    autoroll_active_changed = QtCore.pyqtSignal(bool)
    autoroll_hud_changed = QtCore.pyqtSignal(dict)
    dataset_hud_changed = QtCore.pyqtSignal(dict)
    dataset_state_changed = QtCore.pyqtSignal(dict)
    brief_observed = QtCore.pyqtSignal(dict)          # 识别到本局简报 -> 观星反推页
    round_observed = QtCore.pyqtSignal(int, list)      # 按 T 识别到某一回合的敌情 -> 排除候选

    def __init__(self, core, engine):
        super().__init__()
        self.core, self.engine = core, engine
        self.pool = set()
        self.key_pool = set()
        self.has_match_bans = False
        self.running = True
        self.mode = "live"          # live | test
        self.test_path = None
        self.active_window = False
        self.overlay_on = True      # 高亮层开着时才需要把它从截屏里还原掉
        # 整屏里自动找到的"卡牌行"（模拟器窗口化时 detect_slots 的比例假设不成立，靠它兜底）
        self._row = None
        self._row_rect = None
        self._row_t = -1e9          # 上次成功找到卡行的时间（monotonic；自动 D 等落定期内复用，省掉每帧全屏找行）
        self._row_mode = False      # 上一帧的框位是不是来自 find_card_row
        self._row_good = None       # 最近一次找到的可信行（{conf,pitch,t}），窗口被挡住时用来放宽重找
        # 快速档"整店复用卡行几何"的开关：上一帧确实读出了商店卡行才算几何还有效（见 run() 里的 _turbo_reuse）
        self._turbo_reuse_ok = False
        self._sig_mode = None       # 上一次 grab_sig 采样的模式（"full" / "row"），防止跨区域比指纹造出假尖峰
        self._manual_cap_gen = 0    # GUI 线程递增，Worker 线程立即对当前游戏画面执行一次补截
        self.use_row = True
        self._autocap = _AutoCapture()
        self.match_watcher = auto_flow.MatchEndWatcher()
        self.autoroll = auto_flow.AutoRollController(log_fn=self._diag)
        self.watcher = match_watch.MatchWatcher(log_fn=self._diag)
        self.capture_hotkey_label = hotkeys.format_hotkey_label(hotkeys.DEFAULT_HOTKEYS["capture"])
        self._price_map = {}
        for _n, _d in core.ops.items():
            self._price_map[_n] = int(_d.get("price") or 0)
        for _n, _d in core.weapons.items():
            self._price_map[_n] = int(_d.get("price") or 0)
        self._last_roll_active_emitted = False
        self._last_roll_hud_key = None
        self._mining_was = False       # 上一次循环是否处于"挖矿快循环"（切进/切出时各做一次收尾）
        self._last_ds_hud_key = None
        self._last_ds_state_key = None
        self._ds_sig_lock = threading.Lock()   # 观星 HUD/状态信号的去重键：Worker 与截图线程共用
        self._cap_lock = threading.Lock()      # 按 T 瞬时抓屏与后台识别的并发互斥锁
        self._cap_grabbing = False             # 正在执行瞬时 BitBlt 抓帧
        self._cap_thread = None                # 「按 T 截图」的后台识别线程
        self._bg_engine_obj = None             # 后台识别线程专用的 RapidOCR 引擎（见 _bg_engine）
        self._bg_engine_lock = threading.Lock()
        self._uipi_warned = bool(auto_flow.is_admin())
        self._uipi_last_chk = 0.0
        _pacts = core.data.get("pacts", [])
        self._ban_core_names = [p["name"] for p in _pacts if p.get("core")]
        self._ban_extra_names = [p["name"] for p in _pacts if not p.get("core")]
        self.ban_auto_enabled = True
        self.ban_detector = ban_tracker.BanAutoDetector(
            self._ban_core_names,
            self._ban_extra_names,
            log_fn=self._diag,
        )

    # ---- 手动截图（T）的后台识别线程 ----------------------------------------
    def _manual_capture_async(self, m_img):
        """把 T 那一枪的识别（ban 面板 + 回合/简报，实测 2~3 秒）丢到独立线程跑。

        为什么必须异步：这段原来在 Worker 主循环里同步跑，识别期间循环整段停摆——用户按完 T
        马上按 R（或挖矿的 R），开关是开了，但真正的 D 牌要等识别完才开始。
        线程只做"读图 + 落盘 + 发信号"，不碰 Worker 的帧状态（哪一帧、卡行几何都只在 Worker 里）。
        """
        self._cap_thread = threading.Thread(
            target=self._manual_capture_task, args=(m_img,), name="dataset-capture", daemon=True)
        self._cap_thread.start()

    def _bg_thread_busy(self):
        t = getattr(self, "_cap_thread", None)
        return bool(getattr(self, "_cap_grabbing", False) or (t is not None and t.is_alive()))

    def _instant_capture_rect(self):
        """纯 Win32 读取当前截屏矩形（<0.05ms，不经过 pyautogui，线程安全）。"""
        u32_pack = _get_instant_user32()
        if u32_pack is not None:
            u32, ctypes_mod, wintypes_mod = u32_pack
            if self.active_window:
                try:
                    hwnd = u32.GetForegroundWindow()
                    if hwnd:
                        pid = wintypes_mod.DWORD(0)
                        u32.GetWindowThreadProcessId(hwnd, ctypes_mod.byref(pid))
                        if int(pid.value or 0) != os.getpid():
                            rc = wintypes_mod.RECT()
                            if u32.GetWindowRect(hwnd, ctypes_mod.byref(rc)):
                                w, h = int(rc.right - rc.left), int(rc.bottom - rc.top)
                                if w >= 320 and h >= 240:
                                    return (int(rc.left), int(rc.top), w, h)
                except Exception:
                    pass
            try:
                sw, sh = int(u32.GetSystemMetrics(0)), int(u32.GetSystemMetrics(1))
                if sw > 0 and sh > 0:
                    return (0, 0, sw, sh)
            except Exception:
                pass
        ss = pyautogui.size()
        return (0, 0, int(ss.width), int(ss.height))

    def grab_instant(self):
        """按 T 瞬时抓屏：使用独立 _CAP_FAST_GRAB 通道，完全不阻塞在 Worker 循环或 _FAST_GRAB 锁上。"""
        if self.mode == "test":
            return self.grab("test")
        try:
            rect = self._instant_capture_rect()
            img = fast_grab_instant(*rect)
            return (img, rect) if img is not None else (None, None)
        except Exception:
            return None, None

    def instant_manual_capture(self, obs_enabled=True):
        """在热键触发瞬间直接抓屏并拉起后台识别线程，返回 (status, grab_ms)。

        status ∈ {'disabled', 'busy', 'grab_failed', 'captured'}。
        整个 BitBlt 冻帧在按键后 ~10ms 内完成，玩家按完 T 可立刻关面板或切屏，
        不必等 GUI 队列或 Worker 主循环当前帧结束。
        """
        if not obs_enabled or not self.running:
            return "disabled", 0.0
        with self._cap_lock:
            t = getattr(self, "_cap_thread", None)
            if self._cap_grabbing or (t is not None and t.is_alive()):
                return "busy", 0.0
            self._cap_grabbing = True
        t0 = time.monotonic()
        try:
            m_img, _ = self.grab_instant()
            grab_ms = (time.monotonic() - t0) * 1000.0
            if m_img is None:
                self.auto_status.emit("没抓到游戏画面：确认游戏在前台、没被别的窗口挡住")
                self.watcher.show_warn(
                    "没抓到游戏画面", "确认游戏在前台、没被别的窗口挡住", ttl=3.5
                )
                self._sync_dataset_signals()
                return "grab_failed", grab_ms
            self._diag("manual_capture instant grab: %dx%d in %.1fms" % (
                int(m_img.shape[1]), int(m_img.shape[0]), grab_ms))
            _busy = self.watcher.begin_manual_capture()
            if _busy is not None:
                self._sync_dataset_signals()
            self.auto_status.emit("观星：已截图（%.0fms，可立即切走），正在识别…" % grab_ms)
            self._manual_capture_async(m_img)
            return "captured", grab_ms
        finally:
            with self._cap_lock:
                self._cap_grabbing = False

    def _bg_engine(self):
        """后台识别线程专用的 RapidOCR 引擎（线程安全，支持启动后后台预热）。

        为什么另起一份：Worker 主循环几乎每帧都在用共享的 self.engine（商店 OCR / ban 探测 /
        全屏扫行）。后台线程同时喂同一份实例，就是在赌 RapidOCR 内部没有共享可变状态；
        赌输了的代价是回合号、敌人名读成垃圾并写进 rounds.csv。模型很小，多一份内存换彻底隔离。
        """
        eng = getattr(self, "_bg_engine_obj", None)
        if eng is not None:
            return eng
        with self._bg_engine_lock:
            eng = getattr(self, "_bg_engine_obj", None)
            if eng is None:
                try:
                    eng = RapidOCR(intra_op_num_threads=2, rec_img_shape=[3, 48, 192])
                except Exception:
                    eng = self.engine      # 起不来就退回共用引擎（宁可慢也别整枪不认）
                self._bg_engine_obj = eng
        return eng

    def prewarm_bg_capture_pipeline(self):
        """启动后在后台守护线程预热按 T 识别链路（GDI 抓屏句柄 + 首领头像模板 + 独立 RapidOCR 实例）。"""
        try:
            prewarm_instant_grab()
        except Exception:
            pass
        try:
            ban_tracker._load_boss_portrait_templates()
        except Exception:
            pass
        try:
            self._bg_engine()
        except Exception:
            pass

    def _manual_capture_task(self, m_img):
        engine = self._bg_engine()
        try:
            m_ban = None
            spoke = False
            if m_img is not None and ban_tracker.is_ban_screen_candidate(m_img) is not None:
                try:
                    m_ban = ban_tracker.recognize_ban_screen(
                        m_img, engine, self._ban_core_names, self._ban_extra_names,
                        executor=None,     # 用自己的临时线程池，别跟 Worker 的 ban 池抢
                    )
                except Exception as _be:
                    m_ban = None
                    self._diag("manual_capture ban_screen EXC %r" % (_be,))
                if m_ban is not None:
                    self.ban_detector.set_locked_result(m_ban)
                    self.ban_detected.emit(m_ban)
            _mc = self.watcher.manual_capture(m_img, engine, ban_res=m_ban)
            # 先同步 watcher 的基础识别 HUD，再发出 brief_observed / round_observed，
            # 这样观星自动填入或锁定种子后的最终 HUD 不会被旧状态覆盖。
            self._sync_dataset_signals()
            if m_ban is not None and self.watcher.enabled:
                self.brief_observed.emit(dict(m_ban))
                spoke = True
            if isinstance(_mc, tuple) and len(_mc) == 3 and _mc[0] == "observation":
                _rnd, _names = int(_mc[1] or 0), list(_mc[2])
                self.round_observed.emit(_rnd, _names)
                self.auto_status.emit("第 %s 回合：识别到 %d 种敌人（%s）" % (
                    _rnd or "?", len(_names), " / ".join(_names)[:48] or "—"))
                spoke = True
            elif _mc:
                self.auto_status.emit(_mc)
                spoke = True
            if not spoke:
                # 两条路（敌情面板 / 本局简报页）都没认出来：必须说清楚这两条怎么走，
                # 否则用户只知道"按了没反应"。
                _hk = getattr(self, "capture_hotkey_label", "T") or "T"
                self.auto_status.emit(
                    "没认出内容：先按 W 打开「敌人」面板，或切到 1/3 的本局简报页，再按 %s" % _hk)
        except Exception as _e:
            # 不静默 pass：日志留根因，游戏内 Overlay 明确提示这一枪被跳过了
            self._diag("dataset manual_capture EXC %r" % (_e,))
            self.auto_status.emit("截图识别失败，已跳过这一次")
            try:
                self.watcher.show_warn("截图识别失败", "已跳过这一次，请稍后再按 T 重试", ttl=3.5)
            except Exception:
                pass
        finally:
            # 「正在识别」只是过渡态：这一枪成没成都必须收掉，否则会永久挂在画面上
            try:
                self.watcher.end_manual_capture()
            except Exception:
                pass
            self._sync_dataset_signals()

    def _sync_dataset_signals(self):
        # 去重键（_last_ds_hud_key/_last_ds_state_key）现在被 Worker 和"按 T 截图"的后台识别线程
        # 共同读写，必须包一层锁，否则两边同时写会互相顶掉、把变化信号吞掉。
        with self._ds_sig_lock:
            hud = self.watcher.get_hud_state()
            hkey = (
                bool(hud.get("visible")), hud.get("kind"), hud.get("title"),
                hud.get("detail"), hud.get("target_rel"), hud.get("round_label"),
            )
            if hkey != self._last_ds_hud_key:
                self._last_ds_hud_key = hkey
                self.dataset_hud_changed.emit(hud)
            st = self.watcher.get_state_snapshot()
            # 判据 = 整个快照的稳定序列化。原来手写字段清单必然漏字段（rounds/last_enemies 就是这么漏的：
            # 同一回合重采、名单变了但回合号集合没变 -> 不发信号 -> 面板悬停提示还是旧名单）。
            # 用快照本身做判据后，快照加字段不用再来这里同步；default=str 兜底任何非 JSON 原生对象。
            try:
                skey = json.dumps(st, sort_keys=True, ensure_ascii=False, default=str)
            except Exception:
                skey = repr(st)
            if skey != self._last_ds_state_key:
                self._last_ds_state_key = skey
                self.dataset_state_changed.emit(st)

    def request_dataset_manual_capture(self):
        """线程安全地请求 Worker 立即补截当前画面。"""
        self._manual_cap_gen += 1

    def _sync_roll_active(self):
        cur = bool(self.autoroll.active)
        if cur != self._last_roll_active_emitted:
            self._last_roll_active_emitted = cur
            self.autoroll_active_changed.emit(cur)
        hud = self.autoroll.get_hud_state()
        hkey = (bool(hud.get("visible")), hud.get("kind"), hud.get("title"), hud.get("detail"))
        if hkey != self._last_roll_hud_key:
            self._last_roll_hud_key = hkey
            self.autoroll_hud_changed.emit(hud)

    # 自己的窗口标题：勾了"截焦点窗口"时，焦点落在助手自己身上就不能去截自己
    PLANNER_TITLES = ("卫戍助手", "卫戍协议 · 阵容规划器", "阵容规划器")

    def active_rect(self):
        """勾了"截焦点窗口"时，返回焦点窗口的屏幕矩形；不该截的时候返回 None（退回整屏）。

        这个开关的本意是"只截游戏那个窗口"：图更小（抓屏更快）、也没有桌面/边框干扰。
        但直接用 getActiveWindow() 有个坑——你把焦点切回规划器点干员时，焦点窗口就变成规划器自己，
        程序会去识别规划器界面，框全没了。所以这里把"自己的窗口"和"小得不像游戏"的窗口排掉。
        """
        try:
            win = pyautogui.getActiveWindow()
        except Exception:
            return None
        if win is None:
            return None
        title = (getattr(win, "title", "") or "")
        if any(t in title for t in self.PLANNER_TITLES):
            return None
        w, h = int(getattr(win, "width", 0) or 0), int(getattr(win, "height", 0) or 0)
        if w < 320 or h < 240:
            return None                       # 小窗口当浮窗/工具条处理，别当游戏
        return (int(win.left), int(win.top), w, h)

    def grab(self, mode=None):
        """返回 (BGR 图, 该图在屏幕上的区域)。区域用于把相对坐标映射回屏幕。"""
        m = self.mode if mode is None else mode
        if m == "test":
            if not self.test_path:
                return None, None
            try:
                key = (self.test_path, os.path.getmtime(self.test_path))
            except OSError:
                key = (self.test_path, 0)
            # 缓存：测试图是静态文件，Worker 每轮重解码一张 2MB 的 PNG 纯属白烧 CPU
            if self._test_key != key or self._test_img is None:
                self._test_key, self._test_img = key, imread_unicode(self.test_path)
            img = self._test_img
            if img is None:
                return None, None
            h, w = img.shape[:2]
            return img.copy(), (0, 0, w, h)
        try:
            rect = self.active_rect() if self.active_window else None
            if rect is None:
                ss = pyautogui.size()
                rect = (0, 0, ss.width, ss.height)
            img = fast_grab(*rect)
            return (img, rect) if img is not None else (None, None)
        except Exception:
            return None, None

    # 名字横幅缩略纹理指纹：RapidOCR 一帧 1.7~2.5 秒，商店没变就没必要重跑（否则 CPU 白烧）。
    # 实测：真换商店 mean≈14，被改变的面积占比≈30%；鼠标指针/任务栏图标这类小亮点 mean≈2.4、
    # 面积占比 <1%。所以用「平均差」+「变化面积占比」双判据，不用 max（max 会被一个像素骗到）。
    SIG_ROWS = (0.918, 0.962)
    # 阈值是拿真实截图量出来的：换一个商店，横幅指纹的平均差只有 0.7~5.5（面积占比 0.011~0.017），
    # 以前写 8.0 / 6% 几乎永远不触发 —— 用户按 D 刷新后"根本没重新识别"就是这个原因。
    SIG_MEAN_TH = 1.2
    SIG_AREA_TH = 0.004
    SIG_STRONG_TH = 8.0     # 整排都变了（换主题/换光照）→ 整排强制重认
    FULL_EVERY = 50         # 每 50 次轮询（50×60ms=3 秒）无条件走一遍完整识别，兜住指纹没动的情况。
# 模板缓存删掉后这一遍要真跑 OCR（实测店里一帧 ~114ms、非商店 ~52ms），所以从 1.5 秒放宽到 3 秒：
# 店里空转从约 8.5% 单核降到 4%，指纹那一遍（每 150ms 一次、约 6ms）不变。

    @staticmethod
    def banner_sig(img):
        h, w = img.shape[:2]
        y0, y1 = int(Worker.SIG_ROWS[0] * h), int(Worker.SIG_ROWS[1] * h)
        small = cv2.resize(img[y0:y1], (96, 12), interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)

    def _flip_poll_ms(self):
        """翻牌动画期间的轮询间隔：快速档少睡一点，落定能早 20~40ms 被发现。

        只在"已按 D、等新商店落定"的窗口里生效，动的是采样密度，不是判定依据。
        """
        try:
            tier = self.autoroll.speed
        except Exception:
            tier = "balance"
        return 20 if tier == "turbo" else POLL_MS

    @staticmethod
    def sig_strong(a, b):
        """变化够大 = 整排都换了（换主题/换光照那种）。"""
        if a is None or b is None:
            return True
        return float(np.abs(a - b).mean()) > Worker.SIG_STRONG_TH

    @staticmethod
    def sig_changed(a, b):
        if a is None or b is None:
            return True
        d = np.abs(a - b)
        if float(d.mean()) > Worker.SIG_MEAN_TH:
            return True
        return float((d > 40).mean()) >= Worker.SIG_AREA_TH

    GRID_EMPTY_LIMIT = 40       # 连续这么多帧都认不出任何卡 -> 认为框位学歪了，自动重学（约 5 秒）
    SIG_ROWS_CARD = (0.70, 0.86)  # 行模式下：名字带在卡片高度里的位置（和 Core.NAME_Y 一致）

    def grab_sig(self):
        """只截「名字横幅」那一条（约 44px 高，实测 <1ms）算指纹，用来判断商店变没变。"""
        try:
            rect = self.active_rect() if self.active_window else None
            if rect is not None:
                x, y, w, h = rect
            else:
                ss = pyautogui.size()
                x, y, w, h = 0, 0, ss.width, ss.height
            row = self._row
            row_mode = self._row_mode
            row_rect = self._row_rect
            if row is not None and row_mode and row_rect == (x, y, w, h):
                # 行模式（窗口化模拟器）：名字带在卡片里，位置跟"整屏比例"没关系
                ch = max(8, int(row["y1"] - row["y0"]))
                by0 = int(y + row["y0"] + self.SIG_ROWS_CARD[0] * ch)
                bh = max(8, int((self.SIG_ROWS_CARD[1] - self.SIG_ROWS_CARD[0]) * ch))
                band = fast_grab(int(x + row["x0"]), by0,
                                 max(8, int(row["x1"] - row["x0"])), bh)
                mode_tag = "row"
            else:
                by0 = int(y + self.SIG_ROWS[0] * h)
                bh = max(8, int((self.SIG_ROWS[1] - self.SIG_ROWS[0]) * h))
                band = fast_grab(x, by0, int(w), bh)
                mode_tag = "full"
            if band is None:
                return None
            self._sig_mode = mode_tag
            small = cv2.resize(band, (96, 12), interpolation=cv2.INTER_AREA)
            return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
        except Exception:
            return None

    CONFIRM_POLLS = 1       # 仅对“卡片消失/单格抖动”（鼠标划过变暗）做二次确认；真刷出新卡首帧直出
    CONFIRM_SLEEP_MS = 35   # 需要复核抖动时的短等待（毫秒），不再白睡整轮 POLL_MS
    NONE_BACKOFF_RUN = 4          # 连续这么多帧无商店（进入战斗/切屏）后启用非商店退避，避免每 60ms 全屏扫行
    NONE_BACKOFF_SEC = 0.28       # 非商店弱变化（战斗背景粒子）的扫描间隔
    NONE_BACKOFF_STRONG_SEC = 0.15  # 非商店强变化（技能特效/切回商店）的扫描间隔；一旦检测到商店立即归零恢复 60ms
    TEST_POLL_MS = 400      # 测试截图是静态文件，不用 60ms 一次；每轮还要重解码 2MB PNG，越快越白烧
    marks_getter = None     # 由 Planner 注入：返回高亮层"此刻真正画着"的框（见 Overlay.drawn_marks）
    _test_img = None        # 测试图解码缓存（按 路径+mtime 失效），别每轮 imread 一次
    _test_key = None

    @staticmethod
    def _diag(msg):
        """帧级诊断日志：源码开发期默认开启（设 ARKPACTS_DIAG=0 可关），打包发行版默认关闭（设 =1 可排障）。"""
        env = os.environ.get("ARKPACTS_DIAG")
        if env == "0" or (env != "1" and getattr(sys, "frozen", False)):
            return
        with _DIAG_LOCK:
            try:
                _rotate_log(os.path.join(user_dir(), "diag.log"))
                with open(os.path.join(user_dir(), "diag.log"), "a", encoding="utf-8") as f:
                    f.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
            except Exception:
                pass

    @staticmethod
    def _norm(dets):
        """识别结果的"身份"：每格中心（量化到 4px 一档，容忍几何抖动）+ 名字。

        用来判断这一帧和上一帧是不是同一个结果——只有"真的变了"才需要再确认一次。
        """
        def q(d):
            rel = d.get("rel") or (0.0, 0.0, 0.0, 0.0)
            return int(round((float(rel[0]) + float(rel[2])) / 2.0 * 250.0))
        return tuple(sorted((q(d), str(d["text"])) for d in dets))

    def run(self):
        last_sig, last_sig_mode, last_norm, last_dets = None, None, None, []
        pending_norm, pending_polls = None, 0
        pending_proto_log = []
        mark_rect, empty_run = None, 0
        none_run, last_none_scan = 0, 0.0
        seen_manual_cap = self._manual_cap_gen
        last_run_mode = None
        poll, force = 0, False
        try:
            _ncl = int(getattr(self.core, "name_cache_loaded", 0) or 0)
            self._diag("name cache loaded from disk: %d entries" % _ncl)
        except Exception:
            pass
        prewarm_instant_grab()
        while self.running:
            poll += 1
            self._sync_roll_active()
            self._sync_dataset_signals()
            # 兜底响应手动截屏请求（常规按 T 已走 hotkey-watch 线程瞬时截屏）
            cur_mcap = self._manual_cap_gen
            if cur_mcap != seen_manual_cap:
                seen_manual_cap = cur_mcap
                _st, _ms = self.instant_manual_capture(obs_enabled=True)
                if _st == "busy":
                    self.auto_status.emit("上一张截图还在识别，稍等一下再按 T")
            # 每轮只快照一次 mode，避免 live/test 切换竞态把测试图送进 undo_overlay 或 proto_auto
            mode = self.mode
            if last_run_mode is not None and mode != last_run_mode:
                pacts_core.forget_grid()
                self.core._slot_cache = {}
                self.core._cache_sig = None
                self._row = None
                self._row_rect = None
                self._row_mode = False
                self._row_good = None
                last_sig, last_sig_mode, mark_rect = None, None, None
                none_run, empty_run, pending_norm, pending_polls = 0, 0, None, 0
                pending_proto_log = []
                if mode == "test" and not self.test_path:
                    last_norm, last_dets = self._norm([]), []
                    self.detections.emit([], (0, 0, 1, 1))
            last_run_mode = mode
            band_sig = None if mode == "test" else self.grab_sig()
            sig_mode = "test" if mode == "test" else (self._sig_mode if band_sig is not None else "full")
            # 采样区域在全屏横幅与行模式之间切换时，两张指纹来自不同区域不可直接相减
            cmp_sig = last_sig if sig_mode == last_sig_mode else None
            force_now = force
            changed = force_now or (mode == "test") or self.sig_changed(band_sig, cmp_sig)
            force = False
            roll_active = (mode == "live" and self.autoroll.active)
            ban_due = (mode == "live" and self._row is None and self.ban_auto_enabled
                       and self.ban_detector.needs_poll())
            data_due = (mode == "live" and self.watcher.enabled and self.watcher.needs_poll())
            watch_end = (mode == "live" and self._row is None
                         and (self.has_match_bans or self.autoroll.active or self.watcher.enabled))
            end_due = (watch_end and self.match_watcher.needs_poll(True))
            if (not changed and poll % self.FULL_EVERY != 0
                    and not ban_due and not end_due and not data_due and not roll_active):
                self.msleep(POLL_MS)      # 商店没变：不截整屏、不识别，直接睡
                continue
            # 战斗/非商店退避：连续确认不在商店时，战斗画面底部特效会持续抖动指纹；
            # 没必要每 60ms 截整屏跑全屏扫行（一旦扫到商店立即归零恢复 60ms 响应）。
            if (mode != "test" and not force_now and not ban_due
                    and not end_due and not data_due and not roll_active
                    and none_run >= self.NONE_BACKOFF_RUN and band_sig is not None):
                need = (self.NONE_BACKOFF_STRONG_SEC if self.sig_strong(cmp_sig, band_sig)
                        else self.NONE_BACKOFF_SEC)
                if (time.monotonic() - last_none_scan) < need:
                    self.msleep(POLL_MS)
                    continue
            frame_t = time.monotonic()
            img, rect = self.grab(mode)
            if img is None:
                force = force_now         # 偶发抓屏失败不丢掉待复核的 force 标志
                self.msleep(POLL_MS)
                continue
            # 仅在未启用 WDA_EXCLUDEFROMCAPTURE 的旧系统上才需要反解高亮框；Win10 2004+/Win11 返回 []
            try:
                marks = self.marks_getter() if (self.overlay_on and self.marks_getter) else []
            except Exception:
                marks = []
            if marks and rect == mark_rect and mode != "test":
                img = pacts_core.undo_overlay(img, marks)
            prev = cmp_sig
            last_sig = self.banner_sig(img) if band_sig is None else band_sig
            last_sig_mode = "full" if band_sig is None else sig_mode
            strong = self.sig_strong(prev, last_sig)
            # 整屏里找一下"商店那一排卡"（~9~20ms）。30 秒内曾找到过商店时，把放宽条件
            # （min_conf=0.45 且间距 ±15%）合进同一趟扫描里，不再在非商店帧重复全屏扫两遍。
            row = None
            t_row0 = time.perf_counter()
            # 刚按过 D、正在等新商店落定：这一段里卡行位置不可能变（新卡是在原来那六个格子里翻出来的），
            # 直接复用上一帧找到的行，省掉每帧 ~50ms 的全屏找行 —— 落定判定因此快一档（不影响判定依据，
            # 因为落定看的是这一排的像素差异，格子框没动过）。
            _reuse_row = None
            # 挖矿态额外允许"一直复用"：它只认一格卡面，卡行几何只用来在标定/找刷新按钮时定位，
            # 每帧再扫一遍整屏（9~20ms）就是白白把 12ms 的节奏拖成 30ms。离开商店由挖矿自己
            # 用"刷新按钮还在不在"判定，不依赖这里的 row 重扫。
            _mine_reuse = bool(roll_active and self.autoroll.mining_mode)
            # 快速档额外允许"整店复用卡行几何"：一整轮 买/刷/等落定 只有 ~0.6~1s，1.2s 的窗口
            # 会在轮次边界上过期，害得落定后那一帧白扫一遍整屏（实测 40~84ms，偶发 253ms）。
            # 只在"上一帧确实读到过商店卡行"（core.last_mode == "ocr"）时复用；一旦认不出（离开商店、
            # 三选一奖励屏等）立刻作废，绝不拿着过期几何去点 D。
            # 10s 上限当安全阀：复用期间 _row_t 不更新，超过 10s 就强制重扫一次（一次 40ms，可忽略），
            # 防止某次误判之后一直拿着一份过期几何点 D。
            _turbo_reuse = bool(roll_active and self._turbo_reuse_ok
                                and (frame_t - self._row_t) < 10.0)
            if (roll_active and self._row is not None and self._row_rect == rect
                    and (_mine_reuse or _turbo_reuse
                         or ((frame_t - self._row_t) < 1.2
                             and self.autoroll.awaiting_refresh()))):
                _reuse_row = self._row
            if _reuse_row is not None:
                row = _reuse_row
            else:
                try:
                    row_good = self._row_good
                    use_good = (row_good is not None and (frame_t - row_good["t"]) < 30.0
                                and row_good.get("rect") == rect)
                    fb_conf = 0.45 if use_good else None
                    fb_pitch = row_good["pitch"] if use_good else None
                    fb_y0 = row_good.get("y0") if use_good else None
                    fb_cy = row_good.get("cy") if use_good else None
                    row = (pacts_core.find_card_row(
                        img, fallback_conf=fb_conf, fallback_pitch=fb_pitch,
                        fallback_y0=fb_y0, hint_y=fb_cy,
                    ) if self.use_row else None)
                except Exception as _fe:
                    row = None
                    self._diag("find_card_row EXC %r" % (_fe,))
            row_ms = (time.perf_counter() - t_row0) * 1000.0
            if row is not None and _reuse_row is None:
                self._row_t = frame_t
            if row is None:
                none_run += 1
                last_none_scan = frame_t
            else:
                none_run = 0
            self._row = row
            self._row_rect = rect
            if row is not None:
                self.match_watcher.reset_in_match()
            elif mode == "live":
                if self.autoroll.active:
                    self.autoroll.on_leave_shop()
                    self._sync_roll_active()
                if watch_end:
                    try:
                        _ekind = self.match_watcher.step(img, self.engine, True)
                    except Exception as _ee:
                        _ekind = None
                        self._diag("match_end EXC %r" % (_ee,))
                    if _ekind is not None:
                        self.ban_detector.reset()
                        self.watcher.on_match_ended(_ekind)
                        _m_off = self.autoroll.on_match_end()
                        if _m_off:
                            self.auto_status.emit(_m_off)
                        self._sync_roll_active()
                        self.match_ended.emit(_ekind)
                if self.ban_auto_enabled:
                    try:
                        _bres = self.ban_detector.step(img, self.engine)
                    except Exception as _be:
                        _bres = None
                        self._diag("ban_tracker EXC %r" % (_be,))
                    if _bres is not None:
                        self.ban_detected.emit(_bres)
                        if self.watcher.enabled:
                            try:
                                _db_msg = self.watcher.on_brief_detected(img, _bres, self.engine)
                            except Exception as _dbe:
                                _db_msg = None
                                self._diag("dataset brief EXC %r" % (_dbe,))
                            # 先同步 watcher 基础识别 HUD，再发出 brief_observed，避免覆盖观星最终 HUD 提示
                            self._sync_dataset_signals()
                            self.brief_observed.emit(dict(_bres))
                            if _db_msg:
                                self.auto_status.emit(_db_msg)
            # ---- 挖矿模式：整排 OCR 一次都不做（只比一格卡面 0.2ms）----
            # 普通自动 D 牌一帧要跑整排 OCR（0.16~0.7s），挖矿拼的是手速（327 层奇迹免费刷新养
            # 「见钱眼开玩偶」，每刷出一只都是翻倍的钱，楼层时间一到没花掉的钱就带不走）。
            # 这里换成"12ms 一轮 + 一格卡面模板比对"，一整轮 买→拖→刷新 约 0.6s。
            # 因为它不走 OCR，本分支直接 continue：不发 detections（挖矿没有卡名结果，进分支时
            # 先清一次高亮框）、也不跑观星回合提醒（要识别回合请先按热键关掉挖矿）。
            if (mode == "live" and row is not None and roll_active
                    and self.autoroll.mining_mode):
                if not self._mining_was:
                    self._mining_was = True
                    self.detections.emit([], rect)
                    self._diag("mining: enter fast loop (row conf=%.2f, reuse=%d)"
                               % (float(row.get("conf") or 0.0), 1 if _reuse_row is not None else 0))
                try:
                    _mmsg, _ = self.autoroll.mining_step(
                        img, rect, row, frame_t=frame_t, engine=self.engine)
                except Exception as _me:
                    _mmsg = None
                    self._diag("mining EXC %r" % (_me,))
                if _mmsg:
                    self.auto_status.emit(_mmsg)
                self._sync_roll_active()
                self.msleep(self.autoroll.mining_poll_ms())
                continue
            if self._mining_was:
                self._mining_was = False
                self._diag("mining: leave fast loop")
            if mode == "live" and self.watcher.enabled:
                try:
                    _dmsg = self.watcher.step_round(img, self.engine, row=row)
                except Exception as _de:
                    _dmsg = None
                    self._diag("dataset step_round EXC %r" % (_de,))
                if _dmsg:
                    self.auto_status.emit(_dmsg)
                self._sync_dataset_signals()
            # 翻牌动画期间整排卡面一直在变：这一帧的 OCR 结果必废，却要跑满 5 格（实测 0.16~0.7s/帧）。
            # 直接跳过、按 60ms 轮询等它停下，动画一停立刻补一次正式识别 —— 自动 D 牌一轮能省掉 0.5~1.0s。
            if (mode == "live" and row is not None and roll_active):
                try:
                    _skip_ocr = self.autoroll.should_skip_ocr(img, row, frame_t=frame_t)
                except Exception:
                    _skip_ocr = False
                if _skip_ocr:
                    self._diag("poll=%d skip-ocr during flip (row=%.0fms)" % (poll, row_ms))
                    self.msleep(self._flip_poll_ms())
                    continue
            # 非管理员运行时检测明日方舟 PC 端是否以管理员权限处于前台（UIPI 会拦截游戏内按 T 热键）：
            # 每 2 秒轻查一次，命中后全生命周期只弹一次明确引导，绝不刷屏。
            if (mode == "live" and self.watcher.enabled and not self._uipi_warned
                    and (frame_t - self._uipi_last_chk) >= 2.0):
                self._uipi_last_chk = frame_t
                try:
                    _blk, _bproc, _btitle = auto_flow.is_foreground_elevated_game()
                except Exception:
                    _blk, _bproc, _btitle = False, "", ""
                if _blk:
                    self._uipi_warned = True
                    _hk = getattr(self, "capture_hotkey_label", "T") or "T"
                    self._diag("uipi: 检测到 %s 以管理员权限运行而卫戍助手为普通权限，按 %s 热键将被系统拦截"
                               % (_bproc or _btitle or "游戏", _hk))
                    try:
                        self.watcher.show_warn(
                            "普通权限下按 %s 会被系统拦截" % _hk,
                            "明日方舟 PC 端以管理员运行：请点「设置」右上角「以管理员重启」（高亮不受影响）",
                            ttl=7.0,
                        )
                        self._sync_dataset_signals()
                    except Exception:
                        pass
            # 仅因后台轮询唤醒、画面静止且当前已无高亮框时，跳过冗余商店 OCR
            if (row is None and mode == "live"
                    and (ban_due or end_due or data_due)
                    and not changed and not force_now and poll % self.FULL_EVERY != 0 and not last_dets):
                self.msleep(POLL_MS)
                continue
            t0 = time.perf_counter()
            errored = False
            try:
                dets = self.core.recognize(img, self.engine, row=row)
            except Exception as _e:
                dets = []
                errored = True
                if not getattr(self, "_exc_logged", False):
                    self._exc_logged = True
                    import traceback as _tb
                    _log_crash("recognize 异常（后续同类异常不再重复记录）\n" + _tb.format_exc())
                self._diag("recognize EXC %r" % (_e,))
            # 仅在真正 OCR 认出合法商店卡且几何可信时刷新 _row_good，绝不让战场假行污染 hint_y / fallback_y0
            if (not errored and row is not None and dets
                    and row["conf"] >= pacts_core.ROW_MIN_CONF):
                self._row_good = {
                    "conf": row["conf"], "pitch": row["pitch"],
                    "y0": row["y0"], "cy": (row["y0"] + row["y1"]) / 2.0,
                    "rect": rect, "t": frame_t,
                }
            new_row_mode = (getattr(self.core, "last_geo", "detect") == "row")
            self._row_mode = new_row_mode
            # 快速档整店复用几何的判据：**这一帧确实读出了商店卡行**（last_mode=="ocr"）才算几何有效；
            # 一旦认不出（离开商店 / 三选一奖励屏 / 卡行被挡）立刻作废，下一帧整屏重扫。
            try:
                self._turbo_reuse_ok = bool(
                    row is not None and not errored
                    and getattr(self.core, "last_mode", "") == "ocr"
                    and self.autoroll.turbo_mode)
            except Exception:
                self._turbo_reuse_ok = False
            # 若本帧刚切进/切出行模式，提前用当前帧对齐新模式基准指纹，防止下帧 0ms 空转强变化
            if mode != "test" and new_row_mode != (last_sig_mode == "row"):
                if new_row_mode and row is not None:
                    ch = max(8, int(row["y1"] - row["y0"]))
                    by0 = max(0, int(row["y0"] + self.SIG_ROWS_CARD[0] * ch))
                    by1 = min(img.shape[0], by0 + max(8, int((self.SIG_ROWS_CARD[1] - self.SIG_ROWS_CARD[0]) * ch)))
                    bx0 = max(0, int(row["x0"]))
                    bx1 = min(img.shape[1], max(bx0 + 8, int(row["x1"])))
                    sub = img[by0:by1, bx0:bx1]
                    if sub.size > 0:
                        sm = cv2.resize(sub, (96, 12), interpolation=cv2.INTER_AREA)
                        last_sig = cv2.cvtColor(sm, cv2.COLOR_BGR2GRAY).astype(np.float32)
                        last_sig_mode = "row"
                else:
                    last_sig = self.banner_sig(img)
                    last_sig_mode = "full"
            ms = (time.perf_counter() - t0) * 1000.0
            norm = self._norm(dets)
            if norm == pending_norm:
                pending_polls += 1
            else:
                pending_norm, pending_polls = norm, 0
            # 智能防抖：按卡名多重集算新增数（不受 1/250 坐标量化边界跳变影响），
            # 刷出 ≥2 张新卡或强变化出新卡首帧直出；卡片消失/弱变化单格抖动走 35ms 二次复核。
            old_counts = Counter(d["text"] for d in last_dets)
            new_counts = Counter(d["text"] for d in dets)
            added = sum((new_counts - old_counts).values())
            instant_refresh = (added >= 2) or (added >= 1 and strong) or (not last_dets and len(dets) >= 2)
            skipped = (last_norm is not None and norm != last_norm
                       and not instant_refresh
                       and pending_polls < self.CONFIRM_POLLS)
            sig_diff = ("%.2f" % float(np.abs(last_sig - prev).mean())) if (
                prev is not None and last_sig is not None and prev.shape == last_sig.shape) else "-"
            ocr_slots = getattr(self.core, "last_ocr_slots", 0)
            proto_hits = getattr(self.core, "last_proto_hits", 0)
            proto_log = getattr(self.core, "last_proto_log", None) or []
            drop_log = getattr(self.core, "last_drop_log", None) or []
            if skipped and proto_log:
                # 暂存 HOLD 帧产生的占位日志，避免复核帧命中缓存后 _AutoCapture 漏采新组合
                pending_proto_log = list(proto_log)
            cap_file = None
            if mode == "live" and not errored and not skipped:
                merged_proto_log = proto_log or pending_proto_log
                pending_proto_log = []
                cap_file = self._autocap.maybe_capture(
                    img, row, getattr(self.core, "last_geo", "?"),
                    getattr(self.core, "last_mode", "?"), dets, merged_proto_log, drop_log)
            # 静止兜底帧且 0 OCR、结果无变化时不刷屏；刷新/真跑 OCR/结果变动/占位反推/异常必记
            if changed or ocr_slots > 0 or norm != last_norm or proto_log or drop_log or skipped or errored:
                p_tail = (" | proto:" + ";".join(proto_log)) if proto_log else ""
                d_tail = (" | drop:" + ";".join(drop_log)) if drop_log else ""
                c_tail = (" | cap:" + cap_file) if cap_file else ""
                self._diag("poll=%d chg=%d str=%d sig=%s row=%.0fms rec=%.0fms ocr=%d cch=%d mode=%s geo=%s%s n=%d proto=%d %sdrop=%d | %s%s%s%s"
                           % (poll, 1 if changed else 0, 1 if strong else 0,
                              sig_diff, row_ms, ms, ocr_slots,
                              getattr(self.core, "last_cache_hits", 0),
                              getattr(self.core, "last_mode", "?"),
                              getattr(self.core, "last_geo", "?"),
                              ("(conf=%.2f)" % row["conf"]) if row else "(none)",
                              len(dets), proto_hits, "HOLD " if skipped else "",
                              self.core.last_dropped,
                              ",".join(d["text"] for d in dets), p_tail, d_tail, c_tail))
            if skipped:
                # 疑似抖动（鼠标划过变暗漏读一格）：先不改界面，35ms 后再复核一眼。
                force = True
                self.msleep(self.CONFIRM_SLEEP_MS)
                continue
            last_norm, last_dets = norm, dets
            if errored or row is None:
                empty_run = 0          # 异常或战斗/非商店画面绝不能冲掉已学好的全屏框位
            else:
                empty_run = empty_run + 1 if not dets else 0
            if empty_run >= self.GRID_EMPTY_LIMIT:
                empty_run = 0
                pacts_core.forget_grid(img.shape[1], img.shape[0])   # 扫到商店行却一直认不出卡：重学框位
            self.detections.emit(dets, rect)
            mark_rect = rect
            if mode == "live" and not errored and row is not None and self.autoroll.active:
                try:
                    _rmsg, _ = self.autoroll.step(
                        img, rect, row, dets,
                        set(self.pool), set(self.key_pool),
                        self._price_map, self.engine,
                        frame_t=frame_t,
                        dropped=int(getattr(self.core, "last_dropped", 0)),
                    )
                except Exception as _re:
                    _rmsg = None
                    self._diag("autoroll EXC %r" % (_re,))
                if _rmsg:
                    self.auto_status.emit(_rmsg)
            self._sync_roll_active()
            if mode == "test":
                # 静态图：一轮认完就够了，没必要 60ms 一次地重跑（否则单核跑满、风扇起飞）
                self.msleep(self.TEST_POLL_MS)

    def stop(self):
        """停止后台线程。返回 True 表示正常退出，False 表示超时被迫 terminate（调用方应避免再抢其锁）。"""
        self.running = False
        clean = True
        if self.isRunning():
            if not self.wait(3000):
                clean = False
                self.terminate()
                self.wait(2000)
        # 后台按 T 识别线程：等待其安全收尾后再清理共享状态
        cap_t = getattr(self, "_cap_thread", None)
        if cap_t is not None and cap_t.is_alive():
            cap_t.join(10.0)
        self._autocap.stop()
        self.watcher.stop()
        self.ban_detector.close()
        # 仅在 Worker 正常退出时落盘"跨店卡名缓存"，若被迫 terminate 跳过锁操作防退出死锁
        if clean:
            try:
                self.core.save_name_cache(force=True)
            except Exception:
                pass
        return clean


# ---- 高亮层淡入淡出 ---------------------------------------------------------
# 单帧抖动防抖已经前移到 Worker（CONFIRM_POLLS=1 + 35ms 复核）且高亮层已对截屏隐身，
# 这里不再硬留 900ms 幽灵框：消失立刻走 FADE_MS 淡出；同槽位换了新卡（即便新卡不在高亮池）0ms 瞬清。
FADE_MS = 90                # 淡入/淡出时长（顺滑且按 D 后跟手）
HOLD_MS = 0                 # 取消历史 900ms 留手：不留买后/关店幽灵框，也不让旧卡框挂在新卡上
FADE_STEP_MS = 20           # 渐变步长（50 fps）


class Overlay(QtWidgets.QWidget):
    """只显示、不吃鼠标的高亮层。

    坑：WA_TransparentForMouseEvents 只影响 Qt 自己的事件派发，对**顶层窗口**没用——
    系统照样把点击送到这个窗口的 HWND，后面点什么都点不到。
    真穿透要 Qt.WindowTransparentForInput（Qt 会据此给窗口加 WS_EX_TRANSPARENT），
    再加 WindowDoesNotAcceptFocus 免得抢焦点。
    """

    def __init__(self):
        super().__init__(
            None,
            QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.WindowTransparentForInput
            | QtCore.Qt.WindowDoesNotAcceptFocus
            | QtCore.Qt.Tool,
        )
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        self.dets, self.pool = [], set()
        self.key_pool = set()       # 标为「关键」档位的名字（金色重点框 + 四角 L 括弧 + 金底标签）
        self._cards_enabled = True              # 是否绘制商店卡牌高亮框（不影响采集提醒独立显示）
        self._autoroll_active = False           # 自动 D 牌是否处于启用中（无论是否在商店均保持同步）
        self._autoroll_indicator_enabled = True # 设置项：是否在游戏上方显示自动 D 牌实时状态提示（默认开）
        self._autoroll_hud = {"visible": False, "kind": "idle", "title": "", "detail": "", "ttl": 0.0}
        self._autoroll_hud_until = 0.0          # 限时留影/动作闪报的截止时刻（monotonic）
        self._hud_timer = QtCore.QTimer(self)
        self._hud_timer.setInterval(40)
        self._hud_timer.timeout.connect(self._tick_hud)
        self._dataset_hud = {
            "visible": False, "kind": "idle", "title": "", "detail": "",
            "target_rel": None, "ttl": 0.0, "round_label": "",
            "items": (), "type_icon": None,
        }
        self._dataset_hud_until = 0.0
        self._hud_pm_cache = {}
        self._dataset_timer = QtCore.QTimer(self)
        self._dataset_timer.setInterval(50)
        self._dataset_timer.timeout.connect(self._tick_dataset_hud)
        self._dataset_dirty_rect = QtCore.QRect()  # 上一帧实际画到的区域（提醒卡+脉冲+标签），见 _tick_dataset_hud
        self._last_dets = []        # 保留最近一帧完整识别结果（含非池内卡），改阵容/切小队时 0ms 即时重算高亮
        self.src = None             # 截屏区域(物理像素: x,y,w,h)，None 时按整屏铺开
        # Windows 10 2004+ / Win11 原生排除截屏标志（WDA_EXCLUDEFROMCAPTURE）：
        # 高亮层对人眼正常显示，但对 BitBlt / 截屏完全透明，彻底杜绝自绘绿框污染识别与自激闪烁。
        self.capture_excluded = False
        self._wda_logged = False
        # 抗闪烁：每个框记下"最后一次被认出来的时刻"和当前透明度，见 update_dets
        # _lock 保护 _items 在 GUI 线程（update_dets/_tick/paintEvent）与 Worker 线程（drawn_marks）间的并发读写
        self._lock = threading.Lock()
        self._items = {}            # key -> {"d","text","kind","t","a","live"}
        self._anim = QtCore.QTimer(self)
        self._anim.setInterval(FADE_STEP_MS)
        self._anim.timeout.connect(self._tick)
        scr = QtWidgets.QApplication.primaryScreen()
        # 多屏：只按主屏铺的话，画在副屏上的坐标全落在窗口外 → 一个框都看不见。
        # 虚拟桌面会变（插拔显示器 / 改分辨率 / 把游戏挪到新屏），窗口不会自己跟着变，
        # 所以不能只在构造时算一次：后面接着连屏幕信号重铺（见 _refresh_screen_geometry）。
        self._screens_geo = QtCore.QRect()
        self._refresh_screen_geometry()
        # 不接这些信号的话，笔记本插上外接屏后 screen_rect 算出的坐标全落在旧窗口外，
        # 一个高亮框都看不见（不崩、无提示，只能重启）。只连 bound method：PyQt 在该 QObject
        # 销毁时会自动断开，_on_screen_layout_changed 里再 catch RuntimeError 兜底（回调晚到）。
        _app = QtWidgets.QApplication.instance()
        if _app is not None:
            for _sig in (_app.screenAdded, _app.screenRemoved):
                try:
                    _sig.connect(self._on_screen_layout_changed)
                except Exception:
                    pass
        try:
            for _s in QtWidgets.QApplication.screens():
                _s.geometryChanged.connect(self._on_screen_layout_changed)
        except Exception:
            pass
        self.dpr = float(scr.devicePixelRatio() or 1.0) if scr is not None else 1.0   # Qt 上报的缩放（DPI 未感知时是 1.0，不可靠）
        self.scale = self.dpr      # 真正用它：物理像素 / 逻辑像素，启动时实测（见 measure_scale）

    def _refresh_screen_geometry(self):
        """按当前所有屏幕的并集重铺窗口；返回并集是否变化。

        overlay 是铺满整个虚拟桌面的自绘层：虚拟桌面一变（插拔显示器、改分辨率、
        把游戏挪到新屏），窗口必须跟着重铺，否则 screen_rect 算出的坐标落在窗口外。
        """
        geo = None
        try:
            for _s in QtWidgets.QApplication.screens():
                _g = _s.geometry()
                geo = _g if geo is None else geo.united(_g)
        except Exception:
            geo = None
        if geo is None:
            scr = QtWidgets.QApplication.primaryScreen()
            if scr is None:
                return False
            geo = scr.geometry()
        old = getattr(self, "_screens_geo", QtCore.QRect())
        if geo == old:
            return False
        self._screens_geo = QtCore.QRect(geo)
        try:
            self.setGeometry(geo)
        except RuntimeError:
            return False          # C++ 对象已销毁（回调晚到）
        Worker._diag("overlay 屏幕并集变化 -> %dx%d @%d,%d"
                     % (geo.width(), geo.height(), geo.left(), geo.top()))
        return True

    def _on_screen_layout_changed(self, *args):
        """屏幕增删 / 分辨率变化回调（各信号参数签名不同，统一吃掉）。"""
        try:
            self._refresh_screen_geometry()
        except RuntimeError:
            pass                  # Overlay 已销毁，回调晚到：忽略
        except Exception:
            pass

    def measure_scale(self):
        """实测「物理像素 / Qt 逻辑像素」的缩放系数。

        打包后的 exe 默认不是 DPI 感知进程，Windows 会把画面按 125% 虚拟化：Qt 认为屏幕是
        1536 宽，而 pyautogui 截出来的是 1920。取一张整屏截图，用「截图宽 / overlay 逻辑宽」
        就能得到真实缩放（125% -> 1.25），画框前除一下即可。源码直接跑时这个值是 1.0。
        """
        try:
            shot = pyautogui.screenshot()
            # pyautogui.screenshot() 在 Windows 上只截主屏；多显示器下 self.width() 是所有屏幕并集宽度，
            # 必须除以主屏逻辑宽度，否则主/副屏分辨率不同或高 DPI 时缩放系数会算错。
            scr = QtWidgets.QApplication.primaryScreen()
            w = float((scr.geometry().width() if scr is not None else self.width()) or 0)
            s = shot.width / w if w else 1.0
            self.scale = s if 0.5 < s < 4.0 else 1.0
        except Exception:
            self.scale = 1.0
        Worker._diag("overlay=%dx%d dpr=%.2f scale=%.3f  scale125=(363->%.1f)"
                     % (self.width(), self.height(), self.dpr, self.scale, 363 / self.scale))
        return self.scale

    def _apply_capture_exclusion(self):
        """在 Windows 10 2004+ / Win11 上将高亮层设为对截屏隐身（WDA_EXCLUDEFROMCAPTURE=0x11）。"""
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            from ctypes import wintypes
            WDA_EXCLUDEFROMCAPTURE = 0x00000011
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
            user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
            user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            user32.GetWindowDisplayAffinity.restype = wintypes.BOOL
            hwnd = int(self.winId())
            ok = bool(user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE))
            got = wintypes.DWORD(0)
            ok_get = bool(user32.GetWindowDisplayAffinity(hwnd, ctypes.byref(got)))
            self.capture_excluded = bool(ok and ok_get and got.value == WDA_EXCLUDEFROMCAPTURE)
        except Exception:
            self.capture_excluded = False
        if not self._wda_logged:
            self._wda_logged = True
            Worker._diag("overlay WDA_EXCLUDEFROMCAPTURE=%d" % int(self.capture_excluded))
        return self.capture_excluded

    def showEvent(self, e):
        super().showEvent(e)
        # Qt 的 WindowDoesNotAcceptFocus 在 Windows 上不一定落到 WS_EX_NOACTIVATE，
        # 这里直接补一次：既不抢焦点，也不出现在 Alt+Tab / 任务栏里（显式声明 64 位 HWND 签名）。
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes
                GWL_EXSTYLE, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW = -20, 0x08000000, 0x00000080
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
                user32.GetWindowLongW.restype = wintypes.LONG
                user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
                user32.SetWindowLongW.restype = wintypes.LONG
                hwnd = int(self.winId())
                ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
            except Exception:
                pass
            self._apply_capture_exclusion()

    def set_pool(self, new_pool, new_keys=None):
        """阵容/高亮开关/关键档位变动时立即按最近一帧结果重算高亮（静止商店 0ms 响应）。"""
        with self._lock:
            self.pool = set(new_pool)
            if new_keys is not None:
                self.key_pool = set(new_keys)
            snap = list(self._last_dets)
        self.update_dets(snap)

    def set_autoroll_hud(self, hud):
        """更新游戏上方悬浮动态状态（支持运行/买卡动作/暂停原因/待机/停手留影）。"""
        if not isinstance(hud, dict):
            hud = {"visible": False, "kind": "idle", "title": "", "detail": "", "ttl": 0.0}
        vis = bool(hud.get("visible"))
        kind = str(hud.get("kind") or ("rolling" if vis else "idle"))
        title = str(hud.get("title") or "")
        detail = str(hud.get("detail") or "")
        ttl = max(0.0, float(hud.get("ttl") or 0.0))
        now = time.monotonic()
        with self._lock:
            self._autoroll_hud = {
                "visible": vis,
                "kind": kind,
                "title": title,
                "detail": detail,
                "ttl": ttl,
            }
            self._autoroll_hud_until = (now + ttl) if (vis and ttl > 0.0) else 0.0
            if vis and kind not in ("stopped", "idle"):
                self._autoroll_active = True
            elif not vis or kind == "stopped":
                self._autoroll_active = False
        if vis and ttl > 0.0:
            if not self._hud_timer.isActive():
                self._hud_timer.start()
        elif self._hud_timer.isActive():
            self._hud_timer.stop()
        self.update()

    def _tick_hud(self):
        now = time.monotonic()
        stop_timer = False
        with self._lock:
            until = self._autoroll_hud_until
            kind = self._autoroll_hud.get("kind")
            if until <= 0.0 or now >= until:
                self._autoroll_hud_until = 0.0
                if kind == "stopped":
                    self._autoroll_hud = {"visible": False, "kind": "idle", "title": "", "detail": "", "ttl": 0.0}
                elif kind == "action" and self._autoroll_active:
                    self._autoroll_hud = {
                        "visible": True,
                        "kind": "rolling",
                        "title": "自动D牌中...",
                        "detail": "",
                        "ttl": 0.0,
                    }
                stop_timer = True
        if stop_timer and self._hud_timer.isActive():
            self._hud_timer.stop()
        self.update()

    def set_autoroll_indicator_enabled(self, enabled):
        """同步自动 D 牌顶部状态大字显示开关（默认开启）。"""
        enabled = bool(enabled)
        with self._lock:
            if enabled == self._autoroll_indicator_enabled:
                return
            self._autoroll_indicator_enabled = enabled
        self.update()

    def set_cards_enabled(self, enabled):
        """切换商店卡牌高亮框显示（关闭商店高亮时仍可独立显示数据集采集提醒）。"""
        enabled = bool(enabled)
        with self._lock:
            if enabled == self._cards_enabled:
                return
            self._cards_enabled = enabled
        self.update()

    def set_dataset_hud(self, hud):
        """更新游戏内数据集采集悬浮提醒、回合带图敌情播报与「查看出怪」目标按钮框选状态。"""
        if not isinstance(hud, dict):
            hud = {"visible": False, "kind": "idle", "title": "", "detail": "", "target_rel": None, "ttl": 0.0, "round_label": ""}
        vis = bool(hud.get("visible"))
        kind = str(hud.get("kind") or "idle")
        title = str(hud.get("title") or "")
        detail = str(hud.get("detail") or "")
        trel = hud.get("target_rel")
        trel = tuple(float(v) for v in trel) if (isinstance(trel, (tuple, list)) and len(trel) == 4) else None
        ttl = max(0.0, float(hud.get("ttl") or 0.0))
        rlbl = str(hud.get("round_label") or "")
        raw_items = hud.get("items")
        items = tuple(dict(it) for it in raw_items if isinstance(it, dict)) if raw_items else ()
        type_icon = hud.get("type_icon")
        if not isinstance(type_icon, QtGui.QPixmap) or type_icon.isNull():
            type_icon = None
        now = time.monotonic()
        with self._lock:
            self._dataset_hud = {
                "visible": vis,
                "kind": kind,
                "title": title,
                "detail": detail,
                "target_rel": trel,
                "ttl": ttl,
                "round_label": rlbl,
                "items": items,
                "type_icon": type_icon,
            }
            self._dataset_hud_until = (now + ttl) if (vis and ttl > 0.0) else 0.0
        # busy（已截图·正在识别）没有 ttl，但要靠这个 50ms 定时器转省略号，所以也得让它跑起来
        if vis and (ttl > 0.0 or (kind == "remind" and trel is not None) or kind == "busy"):
            if not self._dataset_timer.isActive():
                self._dataset_timer.start()
        elif self._dataset_timer.isActive():
            self._dataset_timer.stop()
        self.update()

    def _scaled_hud_pixmap(self, pm, size, crop=True):
        """缓存缩放后的敌人/特性图标，避免 20fps 淡出重绘时重复 SmoothTransformation。"""
        if not isinstance(pm, QtGui.QPixmap) or pm.isNull():
            return None
        sz = max(12, int(size))
        ck = (int(pm.cacheKey()), sz, bool(crop))
        hit = self._hud_pm_cache.get(ck)
        if hit is not None:
            return hit
        if len(self._hud_pm_cache) > 96:
            self._hud_pm_cache.clear()
        mode = QtCore.Qt.KeepAspectRatioByExpanding if crop else QtCore.Qt.KeepAspectRatio
        sc = pm.scaled(sz, sz, mode, QtCore.Qt.SmoothTransformation)
        self._hud_pm_cache[ck] = sc
        return sc

    def _tick_dataset_hud(self):
        now = time.monotonic()
        stop_timer = False
        with self._lock:
            until = self._dataset_hud_until
            vis = bool(self._dataset_hud.get("visible"))
            kind = self._dataset_hud.get("kind")
            trel = self._dataset_hud.get("target_rel")
            if not vis:
                stop_timer = True
            elif until > 0.0 and now >= until:
                self._dataset_hud_until = 0.0
                self._dataset_hud = {
                    "visible": False, "kind": "idle", "title": "", "detail": "",
                    "target_rel": None, "ttl": 0.0, "round_label": "",
                    "items": (), "type_icon": None,
                }
                stop_timer = True
            elif until <= 0.0 and not (kind == "remind" and trel is not None) and kind != "busy":
                stop_timer = True
        if stop_timer and self._dataset_timer.isActive():
            self._dataset_timer.stop()
        # 只重绘「提醒卡 + 呼吸脉冲外框 + 出怪按钮标签」这一小块：remind 挂着（ttl=0）时这个 50ms
        # 定时器会跑好几分钟，整窗 update() 等于一直 20fps 重画所有卡牌框，白抢 Worker 的 OCR CPU。
        # 脏矩形由 _paint_dataset_indicator 绘制时累积，这里取走后清零（下一帧 paintEvent 再写回）。
        _dr = self._dataset_dirty_rect
        self._dataset_dirty_rect = QtCore.QRect()
        if _dr.isNull() or _dr.isEmpty():
            self.update()          # 还没画过 / 画到空区域：退回整窗，宁可贵一点也不要残影
        else:
            self.update(_dr)

    def _paint_dataset_indicator(self, p, hud=None, alpha=1.0):
        """在敌人弹窗左侧（右上区域）绘制主题适配采集提醒卡，并在「remind」态高亮右上角出怪按钮。"""
        hud = hud or {}
        if not hud.get("visible"):
            return
        _geo = self.geometry()
        if self.src:
            gx, gy, gw, gh = self.screen_rect(
                (0.0, 0.0, 1.0, 1.0), self.src, self.scale,
                self.width(), self.height(), _geo.left(), _geo.top(),
            )
        else:
            scr = QtWidgets.QApplication.primaryScreen()
            sg = scr.geometry() if scr is not None else _geo
            gx = float(sg.left() - _geo.left())
            gy = float(sg.top() - _geo.top())
            gw = float(sg.width())
            gh = float(sg.height())

        kind = str(hud.get("kind") or "remind")
        title = str(hud.get("title") or "")
        detail = str(hud.get("detail") or "")
        trel = hud.get("target_rel")
        eff_alpha = max(0.0, min(1.0, float(alpha)))
        if eff_alpha <= 0.01:
            return

        cl = is_closure()
        ur = is_ursus()
        is_warn = (kind in ("remind", "brief_remind", "warn"))
        is_busy = (kind == "busy")
        is_forecast = (kind == "forecast")
        if is_warn:
            accent = QtGui.QColor("#ffbe3d")
            bg = QtGui.QColor(22, 16, 10, 224) if not cl else QtGui.QColor(18, 15, 36, 226)
            title_col = QtGui.QColor("#ffe38e")
            detail_col = QtGui.QColor("#f5ead0")
        elif is_busy:
            # 蓝青 = "程序在干活"（绿色留给已保存、金色留给提醒，一眼能分出三种状态）
            accent = QtGui.QColor("#4dc3ff" if not cl else "#8ab4ff")
            bg = QtGui.QColor(8, 16, 26, 228) if not cl else QtGui.QColor(10, 14, 36, 230)
            title_col = QtGui.QColor("#bfe9ff")
            detail_col = QtGui.QColor("#e6f4ff")
        elif is_forecast:
            # 回合开始短暂出怪提示：冷静清晰的青蓝主题色，居中悬于游戏画面上方
            accent = QtGui.QColor("#2ce5c2" if not cl else "#4cc9ff")
            if ur:
                accent = QtGui.QColor("#f08a4b")
            bg = QtGui.QColor(10, 16, 22, 220) if not cl else QtGui.QColor(14, 16, 40, 224)
            title_col = QtGui.QColor("#c8fff4" if not ur else "#ffe2c6")
            detail_col = QtGui.QColor("#eef7f5")
        else:
            accent = QtGui.QColor("#00e89b" if not ur else "#48d89c")
            bg = QtGui.QColor(8, 18, 16, 224) if not cl else QtGui.QColor(10, 16, 38, 226)
            title_col = QtGui.QColor("#a6ffdf")
            detail_col = QtGui.QColor("#dff5ee")

        p.save()
        p.setOpacity(eff_alpha)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)

        _pulse_dirty = None        # 本次画到的「脉冲外框 + 出怪按钮标签」窗口区域，供脏矩形重绘用
        items = hud.get("items") or ()
        type_icon = hud.get("type_icon")
        if not isinstance(type_icon, QtGui.QPixmap) or type_icon.isNull():
            type_icon = None

        if is_forecast and items:
            # 带敌人头像的回合出怪悬浮条：标题行（含特性图标）+ 横排敌人头像卡片（头像 + 槽位徽标/数量 + 名字）
            tpx = max(16, min(24, int(round(gh * 0.020))))
            npx = max(14, min(20, int(round(gh * 0.0165))))
            mpx = max(12, min(16, int(round(gh * 0.013))))
            tfont = sans_font(tpx, bold=True, italic=ur)
            nfont = sans_font(npx, bold=True)
            mfont = sans_font(mpx, bold=True)
            cfont = condensed_font(mpx + 2, bold=True)
            tfm = QtGui.QFontMetricsF(tfont)
            nfm = QtGui.QFontMetricsF(nfont)
            mfm = QtGui.QFontMetricsF(mfont)
            cfm = QtGui.QFontMetricsF(cfont)

            ico_s = max(40, min(56, int(round(gh * 0.045))))
            tico_s = max(18, min(26, int(round(tpx * 1.05))))
            pad_x, pad_r, pad_y = 16.0, 14.0, 10.0
            hdr_gap = 9.0
            cpad_x, cpad_y, ico_gap, chip_gap = 8.0, 6.0, 9.0, 10.0
            chip_h = max(float(ico_s) + cpad_y * 2.0, mfm.height() + nfm.height() + 5.0 + cpad_y * 2.0)

            role_colors = {
                "boss": QtGui.QColor("#FF5B6B"),
                "special": QtGui.QColor("#FFBF3C"),
                "elite": QtGui.QColor("#FF7CA8"),
                "normal": QtGui.QColor("#3CE6C8" if not cl else "#5AD2FF") if not ur else QtGui.QColor("#E8B27A"),
            }

            chip_specs = []
            for it in items:
                role = str(it.get("role") or "normal")
                tag = str(it.get("tag") or "")
                nm = str(it.get("name") or "")
                cnt = str(it.get("count") or "")
                pm = it.get("pixmap")
                if not isinstance(pm, QtGui.QPixmap) or pm.isNull():
                    pm = None
                tag_w = (mfm.width(tag) + 10.0) if tag else 0.0
                cnt_w = (cfm.width(cnt) + 6.0) if cnt else 0.0
                top_w = tag_w + cnt_w
                txt_w = max(top_w, nfm.width(nm), 62.0)
                chip_specs.append({
                    "role": role, "tag": tag, "name": nm, "count": cnt, "pixmap": pm,
                    "rcol": role_colors.get(role, accent),
                    "tag_w": tag_w, "cnt_w": cnt_w, "txt_w": txt_w,
                })

            fixed_chip_extra = cpad_x * 2.0 + float(ico_s) + ico_gap
            max_w = max(520.0, gw * 0.74)
            avail_inner = max(260.0, max_w - pad_x - pad_r)
            natural_chips_w = sum(fixed_chip_extra + sp["txt_w"] for sp in chip_specs) + chip_gap * max(0, len(chip_specs) - 1)
            if natural_chips_w > avail_inner and chip_specs:
                total_fixed = fixed_chip_extra * len(chip_specs) + chip_gap * max(0, len(chip_specs) - 1)
                avail_txt = max(54.0 * len(chip_specs), avail_inner - total_fixed)
                sum_txt = max(1.0, sum(sp["txt_w"] for sp in chip_specs))
                scale_t = avail_txt / sum_txt
                for sp in chip_specs:
                    sp["txt_w"] = max(54.0, sp["txt_w"] * scale_t)
                chips_total_w = sum(fixed_chip_extra + sp["txt_w"] for sp in chip_specs) + chip_gap * max(0, len(chip_specs) - 1)
            else:
                chips_total_w = natural_chips_w

            hdr_ico_w = (float(tico_s) + 7.0) if type_icon is not None else 0.0
            hdr_h = max(tfm.height(), float(tico_s) if type_icon is not None else 0.0)
            content_w = max(hdr_ico_w + tfm.width(title), chips_total_w)
            card_w = min(max_w, max(260.0, content_w + pad_x + pad_r))
            card_h = pad_y + hdr_h + hdr_gap + chip_h + pad_y

            bx = gx + (gw - card_w) * 0.5
            by = gy + max(58.0, gh * 0.068)
            bx = max(gx + 8.0, min(bx, gx + gw - card_w - 8.0))
            crect = QtCore.QRectF(bx, by, card_w, card_h)

            # 外框背景 + 左侧强调竖条
            p.setBrush(bg)
            b_pen = QtGui.QColor(accent)
            b_pen.setAlpha(225)
            p.setPen(QtGui.QPen(b_pen, 1.6))
            rad = 7.0 if cl else 6.0
            p.drawRoundedRect(crect, rad, rad)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(accent)
            p.drawRoundedRect(QtCore.QRectF(bx + 2.0, by + 5.0, 4.0, card_h - 10.0), 2.0, 2.0)

            # 顶部标题行（特性图标 + 回合标题）
            tx0 = bx + pad_x
            if type_icon is not None:
                tpm = self._scaled_hud_pixmap(type_icon, tico_s, crop=False)
                if tpm is not None:
                    ty = by + pad_y + (hdr_h - tpm.height()) * 0.5
                    p.drawPixmap(int(round(tx0)), int(round(ty)), tpm)
                tx0 += hdr_ico_w
            t_avail = max(80.0, bx + card_w - pad_r - tx0)
            title_txt = title if tfm.width(title) <= t_avail else tfm.elidedText(title, QtCore.Qt.ElideRight, t_avail)
            p.setFont(tfont)
            p.setPen(title_col)
            p.drawText(
                QtCore.QRectF(tx0, by + pad_y, t_avail, hdr_h + 1.0),
                QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                title_txt,
            )

            # 横排敌人头像卡片
            cx = bx + pad_x
            cy = by + pad_y + hdr_h + hdr_gap
            tile_bg = QtGui.QColor(255, 255, 255, 16) if not cl else QtGui.QColor(28, 34, 72, 165)
            well_bg = QtGui.QColor(14, 18, 26, 235)
            for sp in chip_specs:
                cw = fixed_chip_extra + sp["txt_w"]
                rcol = sp["rcol"]
                c_rect = QtCore.QRectF(cx, cy, cw, chip_h)

                p.setBrush(tile_bg)
                tbd = QtGui.QColor(rcol)
                tbd.setAlpha(115)
                p.setPen(QtGui.QPen(tbd, 1.1))
                p.drawRoundedRect(c_rect, 6.0, 6.0)

                # 敌人头像框（圆角裁切 + 角色色边框）
                ix = cx + cpad_x
                iy = cy + (chip_h - float(ico_s)) * 0.5
                irect = QtCore.QRectF(ix, iy, float(ico_s), float(ico_s))
                p.save()
                clip_p = QtGui.QPainterPath()
                clip_p.addRoundedRect(irect, 5.0, 5.0)
                p.setClipPath(clip_p)
                p.fillRect(irect, well_bg)
                sc_pm = self._scaled_hud_pixmap(sp["pixmap"], ico_s, crop=True)
                if sc_pm is not None:
                    dx = ix + (float(ico_s) - sc_pm.width()) * 0.5
                    dy = iy + (float(ico_s) - sc_pm.height()) * 0.5
                    p.drawPixmap(int(round(dx)), int(round(dy)), sc_pm)
                else:
                    p.setFont(condensed_font(max(16, int(ico_s * 0.48)), bold=True))
                    p.setPen(rcol)
                    p.drawText(irect, QtCore.Qt.AlignCenter, "?")
                p.restore()
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(QtGui.QPen(rcol, 1.4))
                p.drawRoundedRect(irect, 5.0, 5.0)

                # 右侧两行文字：上行 [槽位标签 + ×数量]，下行 [敌人名称]
                rx0 = ix + float(ico_s) + ico_gap
                r_avail = max(40.0, sp["txt_w"])
                row_h1 = mfm.height() + 3.0
                row_h2 = nfm.height() + 2.0
                ry_top = cy + (chip_h - (row_h1 + 3.0 + row_h2)) * 0.5

                cur_x = rx0
                if sp["tag"]:
                    tw_p = sp["tag_w"]
                    pill_r = QtCore.QRectF(cur_x, ry_top, tw_p, row_h1)
                    pbg = QtGui.QColor(rcol)
                    pbg.setAlpha(42)
                    pbd = QtGui.QColor(rcol)
                    pbd.setAlpha(170)
                    p.setBrush(pbg)
                    p.setPen(QtGui.QPen(pbd, 1.0))
                    p.drawRoundedRect(pill_r, 4.0, 4.0)
                    p.setFont(mfont)
                    p.setPen(rcol)
                    p.drawText(pill_r, QtCore.Qt.AlignCenter, sp["tag"])
                    cur_x += tw_p + 6.0

                if sp["count"]:
                    p.setFont(cfont)
                    p.setPen(QtGui.QColor("#FFE58F" if sp["role"] != "boss" else "#FF9AA6"))
                    p.drawText(
                        QtCore.QRectF(cur_x, ry_top - 1.0, max(20.0, rx0 + r_avail - cur_x + 4.0), row_h1 + 2.0),
                        QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                        sp["count"],
                    )

                nm_show = sp["name"] if nfm.width(sp["name"]) <= r_avail else nfm.elidedText(
                    sp["name"], QtCore.Qt.ElideRight, r_avail)
                p.setFont(nfont)
                p.setPen(detail_col)
                p.drawText(
                    QtCore.QRectF(rx0, ry_top + row_h1 + 3.0, r_avail, row_h2),
                    QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                    nm_show,
                )
                cx += cw + chip_gap
        else:
            # 1) 右上战术提醒卡：紧贴敌人弹窗左侧那片空白（弹窗不一定开着，所以按固定几何锚定），
            #    字号放大到能一眼看清「识别出了哪几只怪」，正文最多折两行；宽度上限仍是 gw*0.34。
            tpx = max(17, min(26, int(round(gh * 0.021))))      # 1080p ≈ 22px 标题
            dpx = max(15, min(23, int(round(gh * 0.017))))      # 1080p ≈ 18px 正文/敌人名单
            tfont = sans_font(tpx, bold=True, italic=ur)
            dfont = sans_font(dpx)
            tfm = QtGui.QFontMetricsF(tfont)
            dfm = QtGui.QFontMetricsF(dfont)
            pad_x = 14.0                 # 文本左缩进（让开左侧 4px 强调竖条）
            pad_y = 10.0
            inset = pad_x + 10.0         # 文本区占掉的左右总宽（左 14 / 右 10）
            dline_gap = 2.5
            max_w = max(280.0, gw * 0.42)
            # busy 的标题后面挂着会动的省略号：卡宽按「最长那一帧」量，否则卡片会随点数抖动
            _title_measure = title
            if is_busy:
                _title_measure = title.rstrip("…").rstrip() + "..."
            raw_paras = [ln.strip() for ln in detail.splitlines() if ln.strip()] if detail else []
            max_para_w = max((dfm.width(ln) for ln in raw_paras), default=0.0)
            content_w = max(tfm.width(_title_measure), max_para_w)
            card_w = min(max_w, max(240.0, content_w + inset))
            tw_avail = max(96.0, card_w - inset)

            def _hud_wrap_lines(paras, max_lines=5):
                """支持显式换行与自动折行（至多 max_lines 行），优先在「、，,｜ /」后断开，完整展示简报与全部禁用盟约。"""
                lines = []
                for para in paras:
                    rem = para
                    while rem:
                        if len(lines) == max_lines - 1:
                            lines.append(
                                dfm.elidedText(rem, QtCore.Qt.ElideRight, tw_avail)
                                if dfm.width(rem) > tw_avail else rem
                            )
                            return lines
                        if dfm.width(rem) <= tw_avail:
                            lines.append(rem)
                            break
                        best = 0
                        for cpos in [i + 1 for i, ch in enumerate(rem) if ch in "、，,｜/ "]:
                            if dfm.width(rem[:cpos]) <= tw_avail:
                                best = cpos
                            else:
                                break
                        if best <= 0:
                            _lo, _hi = 0, len(rem)
                            while _lo < _hi:
                                _mid = (_lo + _hi + 1) // 2
                                if dfm.width(rem[:_mid]) <= tw_avail:
                                    _lo = _mid
                                else:
                                    _hi = _mid - 1
                            best = max(1, _lo)
                        head = rem[:best].rstrip(" 、，,｜/")
                        tail = rem[best:].lstrip(" 、，,｜/")
                        if head:
                            lines.append(head)
                        rem = tail
                return lines

            dlines = _hud_wrap_lines(raw_paras, max_lines=5)
            # 卡高按真实行数算（标题 + 0/1/2 行正文），不写死
            card_h = pad_y * 2.0 + tfm.height() + (
                (4.0 + len(dlines) * dfm.height() + max(0, len(dlines) - 1) * dline_gap) if dlines else 0.0
            )
            if is_forecast:
                # 回合出怪短暂提示条：居中位于游戏画面上方（避开顶部回合数条），不遮挡战场主体
                bx = gx + (gw - card_w) * 0.5
                by = gy + max(62.0, gh * 0.072)
            elif gw >= 1280.0:
                # 右边缘锚在 0.552gw（敌人弹窗左沿），上边缘 0.075gh（弹窗标题条高度；也在出怪按钮 ~0.053gh 之下）
                bx = gx + gw * 0.552 - card_w
                by = gy + gh * 0.075
            else:
                # 窄窗口（游戏区 < 1280 宽）退回左上：两行大字卡放右边会压住画面中央
                bx = gx + gw * 0.072
                by = gy + max(72.0, gh * 0.078)
            bx = max(gx + 8.0, min(bx, gx + gw - card_w - 8.0))   # 始终夹在屏幕内
            crect = QtCore.QRectF(bx, by, card_w, card_h)

            p.setBrush(bg)
            b_pen = QtGui.QColor(accent)
            b_pen.setAlpha(220)
            _bw = 1.6
            if is_busy:
                # 边框呼吸 + 省略号一起动：两三秒的等待里能看出程序还活着，不是卡死
                _bp = 0.5 + 0.5 * math.sin(time.monotonic() * 5.0)
                b_pen.setAlpha(int(round(150 + 95 * _bp)))
                _bw = 1.6 + 0.9 * _bp
            p.setPen(QtGui.QPen(b_pen, _bw))
            p.drawRoundedRect(crect, 6.0 if not cl else 7.0, 6.0 if not cl else 7.0)
            # 左侧主题强调竖条
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(accent)
            p.drawRoundedRect(QtCore.QRectF(bx + 2.0, by + 4.0, 4.0, card_h - 8.0), 2.0, 2.0)

            tx0 = bx + pad_x
            _title_show = title
            if is_busy:
                # 、. . . 逐点增长（1→3 循环），配合边框呼吸当"进度指示"
                _base = title.rstrip("…").rstrip()
                _title_show = _base + "." * (1 + int(time.monotonic() * 2.5) % 3)
            title_txt = _title_show if tfm.width(_title_show) <= tw_avail else tfm.elidedText(
                _title_show, QtCore.Qt.ElideRight, tw_avail)
            p.setFont(tfont)
            p.setPen(title_col)
            p.drawText(
                QtCore.QRectF(tx0, by + pad_y, tw_avail, tfm.height() + 2.0),
                QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                title_txt,
            )
            if dlines:
                p.setFont(dfont)
                p.setPen(detail_col)
                dy0 = by + pad_y + tfm.height() + 4.0
                dstep = dfm.height() + dline_gap
                for _li, _ln in enumerate(dlines):
                    p.drawText(
                        QtCore.QRectF(tx0, dy0 + _li * dstep, tw_avail, dfm.height() + 2.0),
                        QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                        _ln,
                    )

        # 2) 「remind」态：在右上角金色 [🔍 >>] 按钮外侧绘温和呼吸脉冲框 + 小巧「查看出怪 (W)」标签
        if is_warn and isinstance(trel, (tuple, list)) and len(trel) == 4:
            rx, ry, rw, rh = self.screen_rect(
                trel, self.src, self.scale,
                self.width(), self.height(), _geo.left(), _geo.top(),
            )
            if rw >= 8.0 and rh >= 8.0:
                pulse = 0.5 + 0.5 * math.sin(time.monotonic() * 6.0)
                outer = QtCore.QRectF(rx - 5.0, ry - 5.0, rw + 10.0, rh + 10.0)
                halo = QtGui.QColor(24, 14, 0, int(round((170 + 60 * pulse) * eff_alpha)))
                ring = QtGui.QColor(255, 200, 56, int(round((185 + 70 * pulse) * eff_alpha)))
                hi = QtGui.QColor(255, 240, 168, int(round((190 + 65 * pulse) * eff_alpha)))
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(QtGui.QPen(halo, 5.4))
                p.drawRoundedRect(outer, 7.0, 7.0)
                p.setPen(QtGui.QPen(ring, 2.8))
                p.drawRoundedRect(outer, 7.0, 7.0)

                clen = max(7.0, min(13.0, min(outer.width(), outer.height()) * 0.34))
                ox0, oy0, ox1, oy1 = outer.left(), outer.top(), outer.right(), outer.bottom()
                cpen = QtGui.QPen(hi, 2.2)
                cpen.setCapStyle(QtCore.Qt.SquareCap)
                p.setPen(cpen)
                p.drawLine(QtCore.QPointF(ox0, oy0), QtCore.QPointF(ox0 + clen, oy0))
                p.drawLine(QtCore.QPointF(ox0, oy0), QtCore.QPointF(ox0, oy0 + clen))
                p.drawLine(QtCore.QPointF(ox1, oy0), QtCore.QPointF(ox1 - clen, oy0))
                p.drawLine(QtCore.QPointF(ox1, oy0), QtCore.QPointF(ox1, oy0 + clen))
                p.drawLine(QtCore.QPointF(ox0, oy1), QtCore.QPointF(ox0 + clen, oy1))
                p.drawLine(QtCore.QPointF(ox0, oy1), QtCore.QPointF(ox0, oy1 - clen))
                p.drawLine(QtCore.QPointF(ox1, oy1), QtCore.QPointF(ox1 - clen, oy1))
                p.drawLine(QtCore.QPointF(ox1, oy1), QtCore.QPointF(ox1, oy1 - clen))

                badge_txt = "查看出怪 (W)"
                bfont = sans_font(max(11, min(14, int(round(gh * 0.012)))), bold=True)
                bfm = QtGui.QFontMetricsF(bfont)
                bw = bfm.width(badge_txt) + 16.0
                bh = bfm.height() + 6.0
                bcx = rx + rw * 0.5
                blx = max(gx + 6.0, min(gx + gw - bw - 6.0, bcx - bw * 0.5))
                bly = ry + rh + max(20.0, rh * 0.55)
                brect = QtCore.QRectF(blx, bly, bw, bh)
                p.setPen(QtGui.QPen(halo, 2.4))
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawRoundedRect(brect, 5.0, 5.0)
                p.setPen(QtGui.QPen(ring, 1.4))
                p.setBrush(QtGui.QColor(250, 186, 40, int(round(242 * eff_alpha))))
                p.drawRoundedRect(brect, 5.0, 5.0)
                p.setFont(bfont)
                p.setPen(QtGui.QColor(22, 14, 0, int(round(255 * eff_alpha))))
                p.drawText(brect, QtCore.Qt.AlignCenter, badge_txt)
                _pulse_dirty = outer.toAlignedRect().united(brect.toAlignedRect())

        p.restore()
        # 记下这一帧实际画到的区域（提醒卡 + 脉冲外框 + 标签），_tick_dataset_hud 只重绘这一块。
        # 补 -8/-8/+8/+8 余量挡住抗锯齿边和描边残影；跨帧并集累积，_tick_dataset_hud 取走后清零。
        _dr = crect.toAlignedRect()
        if _pulse_dirty is not None:
            _dr = _dr.united(_pulse_dirty)
        self._dataset_dirty_rect = self._dataset_dirty_rect.united(_dr.adjusted(-8, -8, 8, 8))

    def _paint_autoroll_indicator(self, p, hud=None, alpha=1.0):
        """在游戏画面上方居中绘制跟随当前主题的动态大字提示（主标题 + 实时状态副行）。"""
        _geo = self.geometry()
        if self.src:
            gx, gy, gw, gh = self.screen_rect(
                (0.0, 0.0, 1.0, 1.0), self.src, self.scale,
                self.width(), self.height(), _geo.left(), _geo.top(),
            )
        else:
            scr = QtWidgets.QApplication.primaryScreen()
            sg = scr.geometry() if scr is not None else _geo
            gx = float(sg.left() - _geo.left())
            gy = float(sg.top() - _geo.top())
            gw = float(sg.width())
            gh = float(sg.height())

        hud = hud or {}
        kind = str(hud.get("kind") or "rolling")
        txt = str(hud.get("title") or "自动D牌中...")
        detail = str(hud.get("detail") or "")

        px = max(24, min(36, int(round(gh * 0.030))))
        cl = is_closure()
        ur = is_ursus()
        font = sans_font(px, bold=True, italic=ur)
        fm = QtGui.QFontMetricsF(font)
        tw = fm.width(txt)
        asc = fm.ascent()
        top_y = gy + max(56.0, gh * 0.058)
        cx = gx + gw * 0.5
        tx = cx - tw * 0.5
        base_y = top_y + asc

        path = QtGui.QPainterPath()
        path.addText(tx, base_y, font, txt)

        eff_alpha = max(0.0, min(1.0, float(alpha)))
        if kind == "standby":
            eff_alpha *= 0.72

        p.save()
        p.setOpacity(eff_alpha)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)

        # 按语义状态决定主色阶：waiting=醒目暖金警示 / stopped=柔和结案色 / rolling&action&standby=主题招牌色
        is_warn = (kind == "waiting")
        is_stop = (kind == "stopped")
        is_act = (kind == "action")

        if cl:
            sh_col = (QtGui.QColor(255, 145, 30, 215) if is_warn
                      else QtGui.QColor(150, 170, 225, 175) if is_stop
                      else QtGui.QColor(255, 61, 168, 210))
            p.fillPath(path.translated(2.2, 2.2), sh_col)
            outline = QtGui.QPen(QtGui.QColor(9, 11, 32, 240), 4.4, QtCore.Qt.SolidLine,
                                 QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
            p.strokePath(path, outline)
            grad = QtGui.QLinearGradient(0.0, top_y, 0.0, base_y + 4.0)
            if is_warn:
                grad.setColorAt(0.0, QtGui.QColor("#fff8dc"))
                grad.setColorAt(0.5, QtGui.QColor("#ffd15c"))
                grad.setColorAt(1.0, QtGui.QColor("#ff9d1c"))
            elif is_stop:
                grad.setColorAt(0.0, QtGui.QColor("#f5f8ff"))
                grad.setColorAt(1.0, QtGui.QColor("#b8d8ff"))
            else:
                grad.setColorAt(0.0, QtGui.QColor("#ffffff"))
                grad.setColorAt(0.45, QtGui.QColor("#7ff6ff"))
                grad.setColorAt(1.0, QtGui.QColor("#00d8f8"))
            p.fillPath(path, grad)
            bar_w = tw * 0.86
            if is_warn:
                p.fillRect(QtCore.QRectF(cx - bar_w * 0.5, base_y + 6.0, bar_w, 2.8),
                           QtGui.QColor("#ffb830"))
            else:
                draw_y2k_bar(p, QtCore.QRectF(cx - bar_w * 0.5, base_y + 6.0, bar_w, 2.8))
            sp_l = "#ffb830" if is_warn else TOKENS["accent_pink"]
            sp_r = "#ffe082" if is_warn else TOKENS["win_cyan"]
            draw_sparkle(p, tx - 16.0, top_y + asc * 0.52, 6.8, sp_l, tilt_deg=-10.0)
            draw_sparkle(p, tx + tw + 16.0, top_y + asc * 0.52, 6.8, sp_r, tilt_deg=10.0)
            pill_accent = QtGui.QColor("#ffb830" if is_warn else ("#ff55b8" if is_act else "#00e0ff"))
            pill_bg = QtGui.QColor(12, 14, 38, 205)
        elif ur:
            sh_col = (QtGui.QColor(218, 128, 22, 235) if is_warn
                      else QtGui.QColor(112, 92, 74, 210) if is_stop
                      else QtGui.QColor(214, 72, 40, 235))
            p.fillPath(path.translated(3.0, 2.6), sh_col)
            outline = QtGui.QPen(QtGui.QColor(17, 13, 11, 245), 4.6, QtCore.Qt.SolidLine,
                                 QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
            p.strokePath(path, outline)
            grad = QtGui.QLinearGradient(0.0, top_y, 0.0, base_y + 4.0)
            if is_warn:
                grad.setColorAt(0.0, QtGui.QColor("#fff8dd"))
                grad.setColorAt(1.0, QtGui.QColor("#ffbe45"))
            elif is_stop:
                grad.setColorAt(0.0, QtGui.QColor("#f5eee2"))
                grad.setColorAt(1.0, QtGui.QColor("#cbb89c"))
            else:
                grad.setColorAt(0.0, QtGui.QColor("#fffaf0"))
                grad.setColorAt(1.0, QtGui.QColor("#f0d8a8"))
            p.fillPath(path, grad)
            bar_w = tw * 0.90
            rule = QtGui.QPolygonF([
                QtCore.QPointF(cx - bar_w * 0.5 + 5.0, base_y + 6.0),
                QtCore.QPointF(cx + bar_w * 0.5 + 5.0, base_y + 6.0),
                QtCore.QPointF(cx + bar_w * 0.5, base_y + 9.5),
                QtCore.QPointF(cx - bar_w * 0.5, base_y + 9.5),
            ])
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor("#ffb830" if is_warn else TOKENS["rust"]))
            p.drawPolygon(rule)
            pill_accent = QtGui.QColor("#ffb830" if is_warn else ("#f07c48" if is_act else TOKENS["rust_hi"]))
            pill_bg = QtGui.QColor(24, 18, 14, 212)
        else:
            p.fillPath(path.translated(1.5, 2.2), QtGui.QColor(0, 0, 0, 175))
            outline = QtGui.QPen(QtGui.QColor(8, 10, 12, 242), 4.4, QtCore.Qt.SolidLine,
                                 QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
            p.strokePath(path, outline)
            grad = QtGui.QLinearGradient(0.0, top_y, 0.0, base_y + 4.0)
            if is_warn:
                grad.setColorAt(0.0, QtGui.QColor("#fff6d6"))
                grad.setColorAt(0.50, QtGui.QColor("#ffd257"))
                grad.setColorAt(1.0, QtGui.QColor("#f59e0b"))
                accent_rgb = QtGui.QColor(245, 180, 36, 228)
            elif is_stop:
                grad.setColorAt(0.0, QtGui.QColor("#f0f5f7"))
                grad.setColorAt(1.0, QtGui.QColor("#a8c4c0"))
                accent_rgb = QtGui.QColor(155, 196, 188, 210)
            else:
                grad.setColorAt(0.0, QtGui.QColor("#c8fff1"))
                grad.setColorAt(0.50, QtGui.QColor("#5ef5cf"))
                grad.setColorAt(1.0, QtGui.QColor("#22e3b2"))
                accent_rgb = QtGui.QColor(34, 227, 178, 220)
            p.fillPath(path, grad)
            bpen = QtGui.QPen(accent_rgb, 2.2)
            bpen.setCapStyle(QtCore.Qt.SquareCap)
            p.setPen(bpen)
            lx = tx - 14.0
            rx = tx + tw + 14.0
            by0, by1 = top_y + 4.0, base_y + 3.0
            p.drawLine(QtCore.QPointF(lx, by0), QtCore.QPointF(lx + 7.0, by0))
            p.drawLine(QtCore.QPointF(lx, by0), QtCore.QPointF(lx, by1))
            p.drawLine(QtCore.QPointF(lx, by1), QtCore.QPointF(lx + 7.0, by1))
            p.drawLine(QtCore.QPointF(rx, by0), QtCore.QPointF(rx - 7.0, by0))
            p.drawLine(QtCore.QPointF(rx, by0), QtCore.QPointF(rx, by1))
            p.drawLine(QtCore.QPointF(rx, by1), QtCore.QPointF(rx - 7.0, by1))
            bar_w = tw * 0.84
            p.fillRect(QtCore.QRectF(cx - bar_w * 0.5, base_y + 6.0, bar_w, 2.2), accent_rgb)
            pill_accent = accent_rgb
            pill_bg = QtGui.QColor(10, 14, 16, 208)

        # 第 2 行：紧凑高对比副状态胶囊（仅当有具体动态文案时绘制，绝不挡战场）
        if detail:
            spx = max(12, min(16, int(round(gh * 0.0135))))
            sfont = sans_font(spx, bold=True)
            sfm = QtGui.QFontMetricsF(sfont)
            stw = sfm.width(detail)
            sth = sfm.height()
            pad_x, pad_y = 12.0, 3.5
            pw = stw + pad_x * 2.0
            ph = sth + pad_y * 2.0
            py_top = base_y + 13.0
            prect = QtCore.QRectF(cx - pw * 0.5, py_top, pw, ph)
            p.setBrush(pill_bg)
            bcol = QtGui.QColor(pill_accent)
            bcol.setAlpha(215 if (is_warn or is_act) else 155)
            p.setPen(QtGui.QPen(bcol, 1.4 if (is_warn or is_act) else 1.1))
            p.drawRoundedRect(prect, 4.0 if not cl else ph * 0.5, 4.0 if not cl else ph * 0.5)
            p.setFont(sfont)
            tcol = (QtGui.QColor("#ffe8a3") if is_warn
                    else QtGui.QColor("#ffffff") if is_act
                    else QtGui.QColor("#e8f4f2"))
            p.setPen(tcol)
            p.drawText(prect, QtCore.Qt.AlignCenter, detail)

        p.restore()

    @staticmethod
    def _key(d):
        """同一张卡在不同帧里的身份：用相对坐标的中点（取整到千分之一屏宽）。

        不用 slot 的像素 x0：换一帧几何会有 1~3px 抖动，那样每帧都当新卡、每帧都重画。
        """
        r = d.get("rel") or (0.0, 0.0, 0.0, 0.0)
        return int(round((float(r[0]) + float(r[2])) / 2.0 * 1000.0))

    @staticmethod
    def _cx(d):
        r = d.get("rel") or (0.0, 0.0, 0.0, 0.0)
        return (float(r[0]) + float(r[2])) / 2.0

    # 同一张卡在 detect_slots / find_card_row 切换时中心可能漂移 2~30px（0.001~0.016 屏宽），
    # 远小于相邻两张卡间距（~0.114）；落在该容差内的旧框直接就地复用，绝不同时画两个重叠框。
    _MATCH_CX_TOL = 0.045

    def update_dets(self, dets, rect=None):
        """新一帧的识别结果 -> 画什么。"""
        now = time.monotonic()
        # 兜底：屏幕布局变了（插拔显示器/改分辨率）先重铺窗口，否则下面按 self.width() 算的
        # 坐标会落在窗口外（screenAdded / geometryChanged 信号之外的保险）
        self._refresh_screen_geometry()
        src_changed = (rect is not None and rect != self.src)
        if rect is not None:
            self.src = rect
        # 按卡间距动态缩放槽位匹配容差：小窗口模拟器的相邻卡距可窄至 0.045，防跨格抢占
        tol = self._MATCH_CX_TOL
        if dets:
            geo0 = dets[0].get("geo") if isinstance(dets[0], dict) else None
            p_px = float(geo0.get("pitch") or 0.0) if isinstance(geo0, dict) else 0.0
            sw = float(self.src[2]) if self.src else float(self.width()) * float(self.scale or 1.0)
            if p_px > 0 and sw > 0:
                tol = min(self._MATCH_CX_TOL, 0.35 * p_px / sw)
        with self._lock:
            self._last_dets = list(dets)
            pool = set(self.pool)
            key_pool = set(self.key_pool)
            items, consumed, changed = {}, set(), src_changed
            all_seen = [(self._cx(d), d["text"]) for d in dets]
            pool_dets = [d for d in dets if d["text"] in pool]
            active_cxs = [self._cx(d) for d in pool_dets]
            # 先做精确 key 匹配，再做容差匹配，防止新卡抢走相邻未变卡的旧框引发闪烁
            matched_old = {}
            unmatched_idx = []
            for idx, d in enumerate(pool_dets):
                k = self._key(d)
                if k in self._items and k not in consumed:
                    consumed.add(k)
                    matched_old[idx] = self._items[k]
                else:
                    unmatched_idx.append(idx)
            for idx in unmatched_idx:
                d = pool_dets[idx]
                cx = self._cx(d)
                best_dist = tol
                old_k, old = None, None
                for ek, ev in self._items.items():
                    if ek in consumed:
                        continue
                    dist = abs(cx - self._cx(ev["d"]))
                    if dist <= best_dist:
                        best_dist = dist
                        old_k, old = ek, ev
                if old_k is not None:
                    consumed.add(old_k)
                    matched_old[idx] = old
            for idx, d in enumerate(pool_dets):
                k = self._key(d)
                old = matched_old.get(idx)
                is_key = d["text"] in key_pool
                if old is not None and old["text"] == d["text"] and old["kind"] == d["kind"] \
                        and old["d"] == d and bool(old.get("is_key")) == is_key:
                    old["t"] = now
                    old["live"] = True
                    items[k] = old                 # 一模一样：连重画都不需要（除非 src 变了）
                    continue
                items[k] = {"d": d, "text": d["text"], "kind": d["kind"], "is_key": is_key, "t": now,
                            "a": (old["a"] if old else 0.0), "live": True}
                changed = True                     # 新卡 / 换卡 / 档位切换 / 坐标微调 -> 要重画
            for ek, old in self._items.items():
                if ek in items or ek in consumed:
                    continue
                # 被静音/移出阵容的卡立刻清掉，不空转淡出定时器
                if old["text"] not in pool:
                    changed = True
                    continue
                old_cx = self._cx(old["d"])
                # 若同槽位已明确刷出另一张卡（无论新卡是否在高亮池），0ms 立即撤掉旧框，绝不挂在新卡头上
                if any(abs(old_cx - acx) <= tol for acx in active_cxs) or any(
                        abs(old_cx - scx) <= tol and stxt != old["text"]
                        for scx, stxt in all_seen):
                    changed = True
                    continue
                old["live"] = False
                if old["a"] > 0.001:
                    items[ek] = old
                else:
                    changed = True
            if set(items) != set(self._items):
                changed = True
            self._items = items
            need_anim = self._needs_anim_locked(now)
        if need_anim and self.isVisible():
            self._ensure_anim()
        if changed and self.isVisible():
            self.update()

    @staticmethod
    def _target(it, now):
        """这个框现在该是"完全显示"还是"该淡出"（HOLD_MS=0 时消失立刻淡出）。"""
        if it.get("live"):
            return 1.0
        if HOLD_MS <= 0:
            return 0.0
        return 1.0 if now - it["t"] <= HOLD_MS / 1000.0 else 0.0

    def _needs_anim_locked(self, now):
        # 只要还有 live=False 的框（无论在留手期还是淡出期），定时器就必须保持运行，
        # 否则留手期结束后永远不会触发淡出。
        return any((not it.get("live")) or abs(it["a"] - self._target(it, now)) > 1e-6
                   for it in self._items.values())

    def _ensure_anim(self):
        if not self._anim.isActive():
            self._anim.start()

    def _tick(self):
        step = FADE_STEP_MS / float(FADE_MS)
        now = time.monotonic()
        dirty = False
        with self._lock:
            for k, it in list(self._items.items()):
                target = self._target(it, now)
                a = it["a"]
                if a < target:
                    a = min(target, a + step)
                elif a > target:
                    a = max(target, a - step)
                if abs(a - it["a"]) > 1e-6:
                    it["a"] = a
                    dirty = True
                if target <= 0.0 and a <= 0.001:
                    self._items.pop(k, None)
                    dirty = True
            keep = self._needs_anim_locked(now)
        if dirty:
            self.update()
        if not keep:
            self._anim.stop()

    def drawn_marks(self):
        """当前真正画在屏幕上的框（物理像素）。

        若系统已生效 WDA_EXCLUDEFROMCAPTURE（高亮层对截屏彻底隐身），截屏本身就不含任何高亮框，
        直接返回 [] —— 绝不对干净画面调用 undo_overlay（否则会抹掉卡槽左右竖边引发误检）。
        仅在旧系统回退时才返回需要反解的框列表。
        """
        if self.capture_excluded or not self._cards_enabled:
            return []
        out = []
        with self._lock:
            snap = list(self._items.values())
            pool = set(self.pool)
        for it in snap:
            if it["a"] < 0.85:
                continue                       # 还在渐变的先不管（残留极淡）
            d = it["d"]
            # 和 paintEvent 保持同一个过滤：被"关掉高亮"的干员其实没画，就不能去反解它
            # （反解一个不存在的框 = 把卡面染色）
            if d["text"] not in pool:
                continue
            out.append((d["rect"][0], d["rect"][1], d["rect"][2], d["rect"][3], d.get("kind")))
        return out

    @staticmethod
    def screen_rect(rel, src, dpr, overlay_w, overlay_h, win_x=0.0, win_y=0.0):
        """把「相对截图的坐标」换算成 overlay 窗口里的 Qt 逻辑坐标（可单测）。

        截图是物理像素、overlay 是逻辑像素，所以：
            物理屏幕坐标 = 截屏区域原点 + rel × 截屏尺寸
            逻辑坐标     = 物理屏幕坐标 ÷ DPI 缩放
        win_x/win_y 是 overlay 窗口自己的左上角（多屏时可能不是 0），
        因为 QPainter 画的是**窗口内**坐标，必须再减掉窗口原点。
        src 为 None 时按整屏处理。
        """
        if rel is None:
            return (0.0, 0.0, 0.0, 0.0)
        if src:
            ox, oy, sw, sh = [float(v) for v in src]
        else:
            dpr = float(dpr or 1.0)
            ox, oy = 0.0, 0.0
            sw, sh = float(overlay_w) * dpr, float(overlay_h) * dpr
        k = 1.0 / float(dpr or 1.0)
        x0, y0, x1, y1 = rel
        return ((ox + x0 * sw) * k - float(win_x or 0.0),
                (oy + y0 * sh) * k - float(win_y or 0.0),
                (x1 - x0) * sw * k, (y1 - y0) * sh * k)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        # 截图是「物理像素」坐标，overlay 窗口是 Qt 的「逻辑像素」坐标，正确换算是：
        #     物理屏幕坐标 = 截屏区域原点 + rel × 截屏尺寸
        #     逻辑坐标     = 物理屏幕坐标 ÷ DPI 缩放
        # 之前用「窗口宽 / 截图宽」当缩放系数，整屏时恰好等于 1/缩放 所以看不出问题，
        # 但「截焦点窗口」时把窗口偏移又乘了一次，框会整体偏移（偏移量正好等于窗口左边距）。
        with self._lock:
            snap = list(self._items.values())
            pool = set(self.pool)
            key_pool = set(self.key_pool)
            cards_on = bool(self._cards_enabled)
            hud_snap = dict(self._autoroll_hud)
            hud_until = float(self._autoroll_hud_until)
            ind_on = bool(self._autoroll_indicator_enabled)
            roll_act = bool(self._autoroll_active)
            ds_hud = dict(self._dataset_hud)
            ds_until = float(self._dataset_hud_until)
        hud_alpha = 1.0
        show_roll_indicator = False
        if ind_on:
            if hud_snap.get("visible"):
                if hud_snap.get("kind") == "stopped" and hud_until > 0.0:
                    rem = hud_until - time.monotonic()
                    if rem > 0.0:
                        show_roll_indicator = True
                        if rem < 0.55:
                            hud_alpha = max(0.0, rem / 0.55)
                else:
                    show_roll_indicator = True
            elif roll_act:
                show_roll_indicator = True
                hud_snap = {"visible": True, "kind": "rolling", "title": "自动D牌中...", "detail": ""}
        ds_alpha = 1.0
        show_ds_indicator = False
        if ds_hud.get("visible"):
            if ds_until > 0.0:
                drem = ds_until - time.monotonic()
                if drem > 0.0:
                    show_ds_indicator = True
                    if drem < 0.45:
                        ds_alpha = max(0.0, drem / 0.45)
            else:
                show_ds_indicator = True
        _exp = QtCore.QRectF(e.rect())   # 本次要重绘的区域（脏矩形；整窗重绘时就是整窗）
        for it in (snap if cards_on else ()):
            d = it["d"]
            a = float(it.get("a", 1.0))
            if a <= 0.01 or d["text"] not in pool:
                continue
            is_key = (d["text"] in key_pool) or bool(it.get("is_key"))
            _geo = self.geometry()
            x, y, w, h = self.screen_rect(d["rel"], self.src, self.scale,
                                          self.width(), self.height(),
                                          _geo.left(), _geo.top())
            r = QtCore.QRectF(x, y, w, h)
            # 只重绘提醒卡那一小块时，完全不在其中的卡直接跳过：框/四角括弧/名字标签一个像素都
            # 落不进去（左右 96 / 上下 64 的余量足够覆盖比卡面还宽的名字标签）。
            # 整窗重绘时 _exp 就是整窗，这里恒不跳过，行为与旧版完全一致。
            if not _exp.intersects(r.adjusted(-96.0, -64.0, 96.0, 64.0)):
                continue
            if is_key:
                # 第一档「关键」：醒目亮金外框 + 深底描边防亮底吃色 + 四角 L 括弧 + 实心金底黑字标签
                col = QtGui.QColor(243, 179, 34)
                hi_col = QtGui.QColor(255, 232, 138, int(max(0, min(255, 255 * a))))
                halo = QtGui.QColor(24, 14, 0, int(max(0, min(255, 195 * a))))
                fill = QtGui.QColor(243, 179, 34, int(max(0, min(255, 56 * a))))
                pen = QtGui.QColor(243, 179, 34, int(max(0, min(255, 255 * a))))
                p.setPen(QtGui.QPen(halo, 6.2))
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawRoundedRect(r, 8, 8)
                p.setPen(QtGui.QPen(pen, 3.6))
                p.setBrush(fill)
                p.drawRoundedRect(r, 8, 8)

                # 四角高对比亮金 L 括弧
                cl = max(10.0, min(18.0, min(w, h) * 0.16))
                ins = 4.5
                x0, y0, x1, y1 = x + ins, y + ins, x + w - ins, y + h - ins
                cpen = QtGui.QPen(hi_col, 2.5)
                cpen.setCapStyle(QtCore.Qt.SquareCap)
                p.setPen(cpen)
                p.drawLine(QtCore.QPointF(x0, y0), QtCore.QPointF(x0 + cl, y0))
                p.drawLine(QtCore.QPointF(x0, y0), QtCore.QPointF(x0, y0 + cl))
                p.drawLine(QtCore.QPointF(x1, y0), QtCore.QPointF(x1 - cl, y0))
                p.drawLine(QtCore.QPointF(x1, y0), QtCore.QPointF(x1, y0 + cl))
                p.drawLine(QtCore.QPointF(x0, y1), QtCore.QPointF(x0 + cl, y1))
                p.drawLine(QtCore.QPointF(x0, y1), QtCore.QPointF(x0, y1 - cl))
                p.drawLine(QtCore.QPointF(x1, y1), QtCore.QPointF(x1 - cl, y1))
                p.drawLine(QtCore.QPointF(x1, y1), QtCore.QPointF(x1, y1 - cl))

                label_txt = "★ 关键 " + d["text"]
                fpx = max(14, min(20, int(round(w * 0.088))))
                max_tw = max(w * 1.12, w + 24.0)
                while fpx > 12:
                    p.setFont(sans_font(fpx, bold=True))
                    if p.fontMetrics().width(label_txt) <= max_tw:
                        break
                    fpx -= 1
                p.setFont(sans_font(fpx, bold=True))
                fm = p.fontMetrics()
                tw, th = fm.width(label_txt), fm.height()
                cx = x + w / 2.0
                box = QtCore.QRectF(cx - tw / 2.0 - 11, y - th - 12, tw + 22, th + 8)
                p.setPen(QtGui.QPen(halo, 3.0))
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawRoundedRect(box, 6, 6)
                p.setPen(QtGui.QPen(hi_col, 1.5))
                p.setBrush(QtGui.QColor(243, 179, 34, int(max(0, min(255, 246 * a)))))
                p.drawRoundedRect(box, 6, 6)
                p.setPen(QtGui.QColor(24, 14, 0, int(max(0, min(255, 255 * a)))))
                p.drawText(box, QtCore.Qt.AlignCenter, label_txt)
            else:
                # 第二档「追踪」：清脆薄荷绿（干员）/ 天青蓝（装备）实线框 + 高对比大字标签
                col = QtGui.QColor(0, 232, 138) if d["kind"] == "op" else QtGui.QColor(0, 185, 255)
                fill = QtGui.QColor(col)
                fill.setAlpha(int(max(0, min(255, 42 * a))))
                pen = QtGui.QColor(col)
                pen.setAlpha(int(max(0, min(255, 255 * a))))
                p.setPen(QtGui.QPen(pen, 3.0))
                p.setBrush(fill)
                p.drawRoundedRect(r, 8, 8)
                # 名字显示在框的上方居中（位于所有识别区域之外）。
                label_txt = "追踪 " + d["text"]
                fpx = max(14, min(19, int(round(w * 0.084))))
                max_tw = max(w * 1.12, w + 22.0)
                while fpx > 12:
                    p.setFont(sans_font(fpx, bold=True))
                    if p.fontMetrics().width(label_txt) <= max_tw:
                        break
                    fpx -= 1
                p.setFont(sans_font(fpx, bold=True))
                fm = p.fontMetrics()
                tw, th = fm.width(label_txt), fm.height()
                cx = x + w / 2.0
                box = QtCore.QRectF(cx - tw / 2.0 - 11, y - th - 11, tw + 22, th + 7)
                p.setPen(QtGui.QPen(pen, 1.8))
                p.setBrush(QtGui.QColor(6, 10, 14, int(max(0, min(255, 240 * a)))))
                p.drawRoundedRect(box, 5, 5)
                txt_col = QtGui.QColor(158, 255, 214) if d["kind"] == "op" else QtGui.QColor(168, 234, 255)
                txt_col.setAlpha(int(max(0, min(255, 255 * a))))
                p.setPen(txt_col)
                p.drawText(box, QtCore.Qt.AlignCenter, label_txt)

        # 自动 D 牌实时状态：在游戏画面上方居中显示动态主标题 + 精简状态原因（不受是否在商店影响）
        if show_roll_indicator:
            self._paint_autoroll_indicator(p, hud=hud_snap, alpha=hud_alpha)
        if show_ds_indicator:
            self._paint_dataset_indicator(p, hud=ds_hud, alpha=ds_alpha)


class _SettingCheckBox(QtWidgets.QCheckBox):
    """自绘矢量勾选符号的主题复选框，确保三套暗色主题下对勾清晰锐利。"""

    def paintEvent(self, e):
        super().paintEvent(e)
        if not self.isChecked():
            return
        opt = QtWidgets.QStyleOptionButton()
        self.initStyleOption(opt)
        r = self.style().subElementRect(QtWidgets.QStyle.SE_CheckBoxIndicator, opt, self)
        if not r.isValid():
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        ink = QtGui.QColor(TOKENS["cream"] if is_ursus() else TOKENS["accent_ink"])
        pen = QtGui.QPen(ink, 2.2, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
        p.setPen(pen)
        cx, cy = r.center().x(), r.center().y()
        ck = QtGui.QPainterPath()
        ck.moveTo(cx - 4.0, cy + 0.2)
        ck.lineTo(cx - 1.2, cy + 3.2)
        ck.lineTo(cx + 4.4, cy - 3.2)
        p.drawPath(ck)
        p.end()


class SettingsDialog(QtWidgets.QDialog):
    """统一设置弹窗：界面主题、自动 D 牌全项参数、敌情预测与游戏内快捷键一站配置。"""

    def __init__(self, planner):
        super().__init__(planner)
        self.setWindowFlags(self.windowFlags() & ~QtCore.Qt.WindowContextHelpButtonHint)
        self._planner = planner
        self.setWindowTitle("设置")
        self._theme_dirty = False
        self._ever_shown = False
        self.setMinimumSize(640, 560)
        self._geom_cfg = load_settings(getattr(planner, "_settings_path", None))
        restore_window_geometry(self, self._geom_cfg, "settings_dialog_geometry", default_size=(740, 860))

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 10)
        root.setSpacing(7)

        # Header
        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(8)
        self._lbl_title = QtWidgets.QLabel("系统设置")
        self._lbl_title.setFont(sans_font(17, bold=True))
        self._lbl_admin = QtWidgets.QLabel("")
        self._lbl_admin.setFont(sans_font(12, bold=True))
        self._btn_elevate_now = QtWidgets.QPushButton("以管理员重启")
        self._btn_elevate_now.setObjectName("miniBtn")
        self._btn_elevate_now.setFixedHeight(28)
        self._btn_elevate_now.setCursor(QtCore.Qt.PointingHandCursor)
        self._btn_elevate_now.setToolTip(
            "以管理员权限重新启动卫戍助手（明日方舟 PC 端以管理员运行时，普通权限下按 T / 自动 D 牌会被 Windows 拦截）"
        )
        self._btn_elevate_now.clicked.connect(self._planner.relaunch_as_admin_now)
        self._btn_elevate_now.hide()
        self._btn_clear_elev = QtWidgets.QPushButton("取消自动提权")
        self._btn_clear_elev.setObjectName("miniBtn")
        self._btn_clear_elev.setFixedHeight(28)
        self._btn_clear_elev.setCursor(QtCore.Qt.PointingHandCursor)
        self._btn_clear_elev.setToolTip("清除已保存的自动提权设置（默认管理员运行 / 自动 D 牌），下次启动不再请求管理员权限")
        self._btn_clear_elev.clicked.connect(self._planner.clear_saved_auto_toggles)
        self._btn_clear_elev.hide()
        hdr.addWidget(self._lbl_title)
        hdr.addStretch(1)
        hdr.addWidget(self._lbl_admin)
        hdr.addWidget(self._btn_elevate_now)
        hdr.addWidget(self._btn_clear_elev)
        root.addLayout(hdr)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        body = QtWidgets.QWidget()
        bv = QtWidgets.QVBoxLayout(body)
        bv.setContentsMargins(0, 0, 2, 2)
        bv.setSpacing(6)

        def _make_card(en_title, extra_widget=None):
            card = QtWidgets.QFrame()
            card.setObjectName("settingsCard")
            cv = QtWidgets.QVBoxLayout(card)
            cv.setContentsMargins(13, 7, 13, 8)
            cv.setSpacing(5)
            ch = QtWidgets.QHBoxLayout()
            ch.setSpacing(8)
            lbl = QtWidgets.QLabel(en_title)
            lbl.setObjectName("groupLabel")
            lbl.setFont(sans_font(12, bold=True))
            ch.addWidget(lbl)
            ch.addStretch(1)
            if extra_widget is not None:
                ch.addWidget(extra_widget)
            cv.addLayout(ch)
            bv.addWidget(card)
            return cv

        # ---- 1. 界面主题 ----
        cv_theme = _make_card("APPEARANCE // 界面主题")
        tr = QtWidgets.QHBoxLayout()
        tr.setSpacing(8)
        self.theme_btns = {}
        for tid in THEME_ORDER:
            b = QtWidgets.QPushButton(THEME_NAMES[tid])
            b.setObjectName("optBtn")
            b.setCheckable(True)
            b.setFixedHeight(34)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, t=tid: self._planner.set_theme_id(t))
            self.theme_btns[tid] = b
            tr.addWidget(b, 1)
        cv_theme.addLayout(tr)

        # ---- 2. 自动 D 牌设置 ----
        self._lbl_roll_state = QtWidgets.QLabel("")
        self._lbl_roll_state.setFont(sans_font(12, bold=True))
        cv_roll = _make_card("AUTO ROLL // 自动 D 牌设置", self._lbl_roll_state)

        self.chk_auto_roll = _SettingCheckBox("启用自动 D 牌总开关")
        self.chk_auto_roll.setObjectName("settingCheck")
        self.chk_auto_roll.setCursor(QtCore.Qt.PointingHandCursor)
        self.chk_auto_roll.clicked.connect(lambda c: self._planner.set_auto_roll(c, prompt_admin=True))
        cv_roll.addWidget(self.chk_auto_roll)

        self.chk_roll_indicator = _SettingCheckBox("游戏上方显示状态提示（自动D牌启用中...）")
        self.chk_roll_indicator.setObjectName("settingCheck")
        self.chk_roll_indicator.setCursor(QtCore.Qt.PointingHandCursor)
        self.chk_roll_indicator.setToolTip("开启后只要处于自动 D 牌启用态，就会一直在游戏顶部以当前主题风格显示大字提示")
        self.chk_roll_indicator.clicked.connect(lambda c: self._planner.set_autoroll_show_indicator(c))
        cv_roll.addWidget(self.chk_roll_indicator)

        # Mode row
        mr = QtWidgets.QHBoxLayout()
        mr.setSpacing(8)
        lbl_m = QtWidgets.QLabel("触发模式")
        lbl_m.setFixedWidth(108)
        lbl_m.setFont(sans_font(13, bold=True))
        mr.addWidget(lbl_m)
        self.mode_btns = {}
        _grp_mode = QtWidgets.QButtonGroup(self)
        _grp_mode.setExclusive(True)
        for mk, txt, tip in (
            ("single", "单次连续", "按快捷键后自动 D 一轮，命中或停下后自动关闭"),
            ("match", "本局有效", "按快捷键开启后整局持续有效，对局结束后自动关闭"),
            ("mining", "挖矿（只买见钱眼开）",
             "327 层奇迹免费刷新刷「见钱眼开玩偶」：只盯商店同一格卡面，刷到就买、买完立刻拖给干员用掉，"
             "然后继续刷（钱越滚越多）。第一次开挖矿后程序会自己刷到并买下第一只玩偶，你把它拖给干员一次就学会，"
             "之后按快捷键即可全自动。本模式默认快速刷牌，停止条件为矿。"),
        ):
            b = QtWidgets.QPushButton(txt)
            b.setObjectName("optBtn")
            b.setCheckable(True)
            b.setFixedHeight(32)
            b.setToolTip(tip)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, m=mk: self._planner.set_autoroll_mode(m))
            _grp_mode.addButton(b)
            self.mode_btns[mk] = b
            mr.addWidget(b, 1)
        cv_roll.addLayout(mr)

        def _make_sub_row(spacing=8):
            w = QtWidgets.QWidget()
            w.setObjectName("rollSubRow")
            w.setStyleSheet("QWidget#rollSubRow { background: transparent; }")
            hl = QtWidgets.QHBoxLayout(w)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(spacing)
            return w, hl

        # 挖矿：标定状态 + 一键清除标定（默认隐藏，仅在触发模式为挖矿时显示）
        self._row_mine, mine_row = _make_sub_row(spacing=6)
        self.lbl_mine = QtWidgets.QLabel("")
        self.lbl_mine.setFont(sans_font(12))
        self.lbl_mine.setWordWrap(True)
        self.lbl_mine.setStyleSheet("color:%s;" % TOKENS["text_dim"])
        btn_mine_clear = QtWidgets.QPushButton("重新学习拖拽")
        btn_mine_clear.setObjectName("miniBtn")
        btn_mine_clear.setFixedHeight(28)
        btn_mine_clear.setCursor(QtCore.Qt.PointingHandCursor)
        btn_mine_clear.setToolTip(
            "忘掉学会的那条拖拽（卡面是内置的，不用重学）：换干员/挪了位置时点它，"
            "下一次开挖矿时程序会自己买下第一只玩偶，等你把它拖到新位置一次")
        btn_mine_clear.clicked.connect(lambda: self._planner.clear_mining_calibration())
        mine_row.addWidget(self.lbl_mine, 1)
        mine_row.addWidget(btn_mine_clear)
        self._row_mine.setVisible(False)
        cv_roll.addWidget(self._row_mine)

        # Speed row（D 牌速度档位；挖矿模式隐藏并默认快速）
        self._row_speed, spr = _make_sub_row(spacing=8)
        lbl_sp = QtWidgets.QLabel("D牌速度")
        lbl_sp.setFixedWidth(108)
        lbl_sp.setFont(sans_font(13, bold=True))
        spr.addWidget(lbl_sp)
        self.speed_btns = {}
        _grp_speed = QtWidgets.QButtonGroup(self)
        _grp_speed.setExclusive(True)
        for sk, txt, tip in (
            ("turbo", "快速", "刷新下限 0.16s + 一帧画面静止即拍板。最快，适合机器快、网络稳；命中/漏认仍靠多帧确认兜底"),
            ("balance", "均衡（推荐）", "刷新下限 0.34s + 两帧画面静止 + 稳态确认。速度与安全折中"),
            ("safe", "稳健", "刷新下限 0.58s，与老版本完全一致的保守死等。最不容易 D 错牌"),
        ):
            b = QtWidgets.QPushButton(txt)
            b.setObjectName("optBtn")
            b.setCheckable(True)
            b.setFixedHeight(32)
            b.setToolTip(tip)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, s=sk: self._planner.set_autoroll_speed(s))
            _grp_speed.addButton(b)
            self.speed_btns[sk] = b
            spr.addWidget(b, 1)
        cv_roll.addWidget(self._row_speed)

        # Stop tier row（挖矿模式隐藏）
        self._row_tier, sr = _make_sub_row(spacing=8)
        lbl_s = QtWidgets.QLabel("停止条件")
        lbl_s.setFixedWidth(108)
        lbl_s.setFont(sans_font(13, bold=True))
        sr.addWidget(lbl_s)
        self.tier_btns = {}
        _grp_tier = QtWidgets.QButtonGroup(self)
        _grp_tier.setExclusive(True)
        for tk, txt in (("any", "有任意高亮即停"), ("key", "仅出现关键卡才停")):
            b = QtWidgets.QPushButton(txt)
            b.setObjectName("optBtn")
            b.setCheckable(True)
            b.setFixedHeight(32)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, t=tk: self._planner.set_autoroll_stop_tier(t))
            _grp_tier.addButton(b)
            self.tier_btns[tk] = b
            sr.addWidget(b, 1)
        cv_roll.addWidget(self._row_tier)

        # Hit action row（挖矿模式隐藏）
        self._row_hit, hr = _make_sub_row(spacing=8)
        lbl_h = QtWidgets.QLabel("命中动作")
        lbl_h.setFixedWidth(108)
        lbl_h.setFont(sans_font(13, bold=True))
        hr.addWidget(lbl_h)
        self.hit_btns = {}
        _grp_hit = QtWidgets.QButtonGroup(self)
        _grp_hit.setExclusive(True)
        for hk, txt in (("stop", "停下等待手动操作"), ("buy", "余额足够自动双击买卡")):
            b = QtWidgets.QPushButton(txt)
            b.setObjectName("optBtn")
            b.setCheckable(True)
            b.setFixedHeight(32)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, a=hk: self._planner.set_autoroll_hit_action(a))
            _grp_hit.addButton(b)
            self.hit_btns[hk] = b
            hr.addWidget(b, 1)
        cv_roll.addWidget(self._row_hit)

        # ---- 3. 敌情预测设置 ----
        self._lbl_obs_state = QtWidgets.QLabel("")
        self._lbl_obs_state.setFont(sans_font(12, bold=True))
        cv_obs = _make_card("FORECAST // 敌情预测设置", self._lbl_obs_state)

        self.chk_obs_enabled = _SettingCheckBox("启用敌情预测总开关（自动识别本局简报、支持游戏内按 T 识别回合敌情）")
        self.chk_obs_enabled.setObjectName("settingCheck")
        self.chk_obs_enabled.setCursor(QtCore.Qt.PointingHandCursor)
        self.chk_obs_enabled.setToolTip(
            "启动或关闭敌情预测游戏内联动：启动后自动识别本局简报、支持按快捷键截屏识别回合敌人收敛候选种子"
        )
        self.chk_obs_enabled.setChecked(bool(getattr(planner, "obs_enabled", True)))
        self.chk_obs_enabled.clicked.connect(lambda c: self._planner.set_observatory_enabled(c))
        cv_obs.addWidget(self.chk_obs_enabled)

        self.chk_obs_round_hud = _SettingCheckBox("游戏内显示当前回合敌人（新回合开始时在游戏上方短暂展示本回合出怪与头像）")
        self.chk_obs_round_hud.setObjectName("settingCheck")
        self.chk_obs_round_hud.setCursor(QtCore.Qt.PointingHandCursor)
        self.chk_obs_round_hud.setToolTip(
            "锁定种子且开启敌情预测时，每当进入新回合会在游戏顶部短暂展示本回合的敌人与数量（约 6 秒自动淡出，不会常驻遮挡画面）"
        )
        self.chk_obs_round_hud.setChecked(bool(getattr(planner, "obs_round_hud", True)))
        self.chk_obs_round_hud.clicked.connect(lambda c: self._planner.set_obs_round_hud(c))
        cv_obs.addWidget(self.chk_obs_round_hud)

        _obs_th, _obs_auto = planner.get_obs_settings()
        self.chk_obs_auto = _SettingCheckBox("简报填满后自动开始反推")
        self.chk_obs_auto.setObjectName("settingCheck")
        self.chk_obs_auto.setCursor(QtCore.Qt.PointingHandCursor)
        self.chk_obs_auto.setChecked(bool(_obs_auto))
        self.chk_obs_auto.clicked.connect(lambda c: self._planner.set_obs_auto(c))
        cv_obs.addWidget(self.chk_obs_auto)

        obs_tr = QtWidgets.QHBoxLayout()
        obs_tr.setSpacing(8)
        lbl_ot = QtWidgets.QLabel("计算线程")
        lbl_ot.setFont(sans_font(13, bold=True))
        obs_tr.addWidget(lbl_ot)
        obs_tr.addStretch(1)
        self.step_obs_threads = observatory.Stepper(1, 32, _obs_th, "%d 线程", width=74)
        self.step_obs_threads.changed.connect(self._planner.set_obs_threads)
        obs_tr.addWidget(self.step_obs_threads)
        cv_obs.addLayout(obs_tr)

        # ---- 5. 游戏内快捷键 ----
        btn_reset_hk = QtWidgets.QPushButton("恢复默认 (R / T)")
        btn_reset_hk.setObjectName("miniBtn")
        btn_reset_hk.setFixedHeight(28)
        btn_reset_hk.setCursor(QtCore.Qt.PointingHandCursor)
        btn_reset_hk.clicked.connect(self._reset_hotkeys)
        cv_hk = _make_card("HOTKEYS // 游戏内快捷键", btn_reset_hk)

        hk_grid = QtWidgets.QGridLayout()
        hk_grid.setHorizontalSpacing(12)
        hk_grid.setVerticalSpacing(7)

        lbl_hk1 = QtWidgets.QLabel("自动 D 牌 一键开始 / 急停")
        lbl_hk1.setFont(sans_font(13, bold=True))
        self.cap_autoroll = hotkeys.HotkeyCaptureButton(planner.hotkeys.get("autoroll", "R"))
        self.cap_autoroll.setFixedHeight(32)
        self.cap_autoroll.hotkey_changed.connect(lambda s: self._planner.set_hotkey("autoroll", s))
        hk_grid.addWidget(lbl_hk1, 0, 0)
        hk_grid.addWidget(self.cap_autoroll, 0, 1)

        lbl_hk3 = QtWidgets.QLabel("敌情预测截图（敌人面板 / 本局简报页）")
        lbl_hk3.setFont(sans_font(13, bold=True))
        lbl_hk3.setToolTip(
            "游戏内按这个键（默认 T，需先启动敌情预测）识别当前画面，两条路都认：\n"
            "· 按 W 打开的「敌人」面板 → 认出这一回合的敌人名单，直接排除候选种子；\n"
            "· 1/3 的本局简报页（Boss / 特训 / 禁用盟约）→ 认出简报，自动反推种子。\n"
            "按下去会先在游戏上方挂一张「已按下 T · 正在截图」，接着是「已截图 · 正在识别」，"
            "最后显示认出了什么、是否已锁定种子。")
        self.cap_capture = hotkeys.HotkeyCaptureButton(planner.hotkeys.get("capture", hotkeys.DEFAULT_HOTKEYS["capture"]))
        self.cap_capture.setFixedHeight(32)
        self.cap_capture.hotkey_changed.connect(lambda s: self._planner.set_hotkey("capture", s))
        hk_grid.addWidget(lbl_hk3, 1, 0)
        hk_grid.addWidget(self.cap_capture, 1, 1)

        hk_grid.setColumnStretch(0, 1)
        cv_hk.addLayout(hk_grid)

        # ---- 5. 启动与权限 ----
        cv_sys = _make_card("SYSTEM // 启动与权限")
        self.chk_run_as_admin = _SettingCheckBox("默认以管理员身份运行（下次启动自动请求管理员权限，确保 PC 端按 T 与自动 D 牌生效）")
        self.chk_run_as_admin.setObjectName("settingCheck")
        self.chk_run_as_admin.setCursor(QtCore.Qt.PointingHandCursor)
        self.chk_run_as_admin.setToolTip(
            "开启后每次打开卫戍助手都会在加载前自动请求管理员权限（UAC），"
            "避免明日方舟 PC 端运行时游戏内按 T 热键或自动 D 牌被 Windows 拦截"
        )
        self.chk_run_as_admin.setChecked(bool(getattr(planner, "run_as_admin", False)))
        self.chk_run_as_admin.clicked.connect(lambda c: self._planner.set_run_as_admin(c, prompt_restart=True))
        cv_sys.addWidget(self.chk_run_as_admin)

        # 所有后续新增的设置卡片均追加到 self._settings_body_lay（即上方 bv），
        # 确保下方独立固定的「检查更新」按钮永远保持在设置弹窗的最底部。
        self._settings_body_lay = bv
        bv.addStretch(1)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        # ---- 固定最底部：检查更新（内联按钮，无弹窗，永远位于所有设置项最下方） + 完成 ----
        foot = QtWidgets.QHBoxLayout()
        foot.setContentsMargins(0, 2, 0, 0)
        foot.setSpacing(10)
        self.btn_check_update = updater.InlineUpdateButton("检查更新", compact=False)
        self.btn_check_update.setMinimumWidth(124)
        self.btn_check_update.setToolTip("当前版本 %s · 点击从 GitHub 检查更新" % version.APP_VERSION_TAG)
        self.btn_check_update.clicked.connect(self._planner.on_settings_update_clicked)
        self._lbl_app_version = QtWidgets.QLabel("当前版本 %s" % version.APP_VERSION_TAG)
        self._lbl_app_version.setFont(sans_font(12))
        btn_close = QtWidgets.QPushButton("完成")
        btn_close.setObjectName("miniBtn")
        btn_close.setFixedSize(90, 34)
        btn_close.setCursor(QtCore.Qt.PointingHandCursor)
        btn_close.clicked.connect(self.close)
        foot.addWidget(self.btn_check_update)
        foot.addWidget(self._lbl_app_version, 0, QtCore.Qt.AlignVCenter)
        foot.addStretch(1)
        foot.addWidget(btn_close)
        root.addLayout(foot)

        self.apply_theme()
        self.sync_update_ui()

    def restore_geometry_now(self):
        """每次打开前重新读设置并套一次位置（构造那次可能被 WM 的居中/级联覆盖掉）。"""
        try:
            cfg = load_settings(getattr(self._planner, "_settings_path", None))
        except Exception:
            cfg = {}
        blob = str((cfg or {}).get("settings_dialog_geometry") or "")
        if not blob:
            return False
        ok = restore_window_geometry(self, cfg, "settings_dialog_geometry")
        if ok:
            self.setAttribute(QtCore.Qt.WA_Moved, True)
        return ok

    def closeEvent(self, e):
        # 仅在弹窗实际展示过后才保存位置/大小，防止后台预建的隐藏弹窗误覆盖用户几何
        if getattr(self, "_ever_shown", False) and not getattr(self, "_skip_geom_save", False):
            save_window_geometry(self, "settings_dialog_geometry",
                                 getattr(self._planner, "_settings_path", None))
        super().closeEvent(e)

    def _reset_hotkeys(self):
        self._planner.reset_hotkeys_default()

    def showEvent(self, e):
        self._ever_shown = True
        super().showEvent(e)
        if getattr(self, "_theme_dirty", False):
            self._theme_dirty = False
            self.apply_theme()
            return
        apply_window_chrome_theme(self)
        self.refresh()

    def apply_theme(self):
        self._theme_dirty = False
        self.setUpdatesEnabled(False)
        try:
            self.setStyleSheet(
                build_stylesheet()
                + "\nQDialog { background: %s; }\n" % TOKENS["bg_canvas"]
            )
            self._lbl_title.setStyleSheet("color:%s;" % TOKENS["text_bright"])
            if getattr(self, "_lbl_app_version", None) is not None:
                self._lbl_app_version.setStyleSheet("color:%s;" % TOKENS["text_dim"])
            if getattr(self, "btn_check_update", None) is not None:
                self.btn_check_update.apply_accent_style()
            self.refresh()
            self.sync_update_ui()
        finally:
            self.setUpdatesEnabled(True)
        self.update()
        if self.testAttribute(QtCore.Qt.WA_WState_Created):
            apply_window_chrome_theme(self)

    def refresh(self):
        pl = self._planner
        is_adm = bool(pl._is_admin_fn())
        if is_adm:
            self._lbl_admin.setText("管理员权限：已就绪")
            self._lbl_admin.setStyleSheet("color:%s;" % TOKENS["accent_cyan"])
            self._btn_elevate_now.hide()
            self._btn_clear_elev.hide()
        else:
            saved_cfg = load_settings(pl._settings_path)
            if saved_cfg.get("auto_roll"):
                self._lbl_admin.setText("普通权限（已暂缓上次自动 D 牌开关）")
                self._btn_clear_elev.show()
            elif saved_cfg.get("run_as_admin"):
                self._lbl_admin.setText("普通权限（已跳过本次管理员启动）")
                self._btn_clear_elev.show()
            else:
                self._lbl_admin.setText("普通权限（PC 端按 T / 自动 D 牌需管理员权限）")
                self._btn_clear_elev.hide()
            self._btn_elevate_now.show()
            self._lbl_admin.setStyleSheet("color:%s;" % TOKENS["accent_amber"])

        for tid, b in self.theme_btns.items():
            b.blockSignals(True)
            b.setChecked(tid == pl.theme_id)
            b.blockSignals(False)

        ar_lbl = hotkeys.format_hotkey_label(pl.hotkeys.get("autoroll", "R"))
        self.chk_auto_roll.blockSignals(True)
        self.chk_auto_roll.setText("启用自动 D 牌总开关（游戏内按 %s 一键启停）" % ar_lbl)
        self.chk_auto_roll.setChecked(bool(pl.worker.autoroll.enabled))
        self.chk_auto_roll.blockSignals(False)

        if pl.worker.autoroll.active:
            self._lbl_roll_state.setText("当前状态：启用中")
            self._lbl_roll_state.setStyleSheet("color:%s;" % TOKENS["accent_amber"])
        elif pl.worker.autoroll.enabled:
            self._lbl_roll_state.setText("当前状态：待机（按 %s 启动）" % ar_lbl)
            self._lbl_roll_state.setStyleSheet("color:%s;" % TOKENS["accent_cyan"])
        else:
            self._lbl_roll_state.setText("当前状态：未开启")
            self._lbl_roll_state.setStyleSheet("color:%s;" % TOKENS["text_dim"])

        self.chk_roll_indicator.blockSignals(True)
        self.chk_roll_indicator.setChecked(bool(pl.autoroll_show_indicator))
        self.chk_roll_indicator.blockSignals(False)

        for mk, b in self.mode_btns.items():
            b.blockSignals(True)
            b.setChecked(mk == pl.autoroll_mode)
            b.blockSignals(False)

        is_mining = (pl.autoroll_mode == "mining")
        self._row_mine.setVisible(is_mining)
        self._row_speed.setVisible(not is_mining)
        self._row_tier.setVisible(not is_mining)
        self._row_hit.setVisible(not is_mining)

        try:
            _mine_txt = pl.worker.autoroll.mining_state_text()
        except Exception:
            _mine_txt = ""
        if _mine_txt:
            self.lbl_mine.setText("挖矿：" + _mine_txt)
            self.lbl_mine.setStyleSheet(
                "color:%s;" % (TOKENS["accent_cyan"] if ("已标定" in _mine_txt or "已就绪" in _mine_txt) else TOKENS["text_dim"]))

        for tk, b in self.tier_btns.items():
            b.blockSignals(True)
            b.setChecked(tk == pl.autoroll_stop_tier)
            b.blockSignals(False)

        for hk, b in self.hit_btns.items():
            b.blockSignals(True)
            b.setChecked(hk == pl.autoroll_hit_action)
            b.blockSignals(False)

        for sk, b in self.speed_btns.items():
            b.blockSignals(True)
            b.setChecked(sk == pl.autoroll_speed)
            b.blockSignals(False)

        if not self.cap_autoroll._capturing:
            self.cap_autoroll.set_spec(pl.hotkeys.get("autoroll", hotkeys.DEFAULT_HOTKEYS["autoroll"]))
        if not self.cap_capture._capturing:
            self.cap_capture.set_spec(pl.hotkeys.get("capture", hotkeys.DEFAULT_HOTKEYS["capture"]))

        _obs_th, _obs_auto = pl.get_obs_settings()
        _obs_on = bool(getattr(pl, "obs_enabled", True))
        cap_lbl = hotkeys.format_hotkey_label(pl.hotkeys.get("capture", hotkeys.DEFAULT_HOTKEYS["capture"]))
        self.chk_obs_enabled.blockSignals(True)
        self.chk_obs_enabled.setText("启用敌情预测总开关（自动识别本局简报、支持按 %s 识别回合敌情）" % cap_lbl)
        self.chk_obs_enabled.setChecked(_obs_on)
        self.chk_obs_enabled.blockSignals(False)
        if _obs_on:
            self._lbl_obs_state.setText("当前状态：已启用")
            self._lbl_obs_state.setStyleSheet("color:%s;" % TOKENS["accent_cyan"])
        else:
            self._lbl_obs_state.setText("当前状态：未开启")
            self._lbl_obs_state.setStyleSheet("color:%s;" % TOKENS["text_dim"])
        self.step_obs_threads.set_value(_obs_th)
        self.chk_obs_auto.blockSignals(True)
        self.chk_obs_auto.setChecked(bool(_obs_auto))
        self.chk_obs_auto.blockSignals(False)
        self.chk_obs_round_hud.blockSignals(True)
        self.chk_obs_round_hud.setChecked(bool(getattr(pl, "obs_round_hud", True)))
        self.chk_obs_round_hud.blockSignals(False)
        self.chk_run_as_admin.blockSignals(True)
        self.chk_run_as_admin.setChecked(bool(getattr(pl, "run_as_admin", False)))
        self.chk_run_as_admin.blockSignals(False)
        self.sync_update_ui()

    def sync_update_ui(self):
        ctrl = getattr(self._planner, "_update_ctrl", None)
        btn = getattr(self, "btn_check_update", None)
        if ctrl is None or btn is None:
            return
        st = ctrl.state
        rel = ctrl.release or {}
        tag = rel.get("tag") or ""
        if st == "checking" and not ctrl.silent:
            btn.set_inline_state("正在查询…", spinning=True, accent=False, tooltip="正在从 GitHub 查询最新版本…")
        elif st == "no_update":
            btn.set_inline_state("没有新版本", spinning=False, accent=False,
                                 tooltip="当前已是最新版本（%s），再次点击可重新检查" % version.APP_VERSION_TAG)
        elif st == "error":
            btn.set_inline_state("检查失败", spinning=False, accent=False,
                                 tooltip=(ctrl.error_msg or "检查更新失败") + "\n点击重试")
        elif st == "available":
            btn.set_inline_state("更新至 %s" % (tag or "新版"), spinning=False, accent=True,
                                 tooltip=ctrl.format_release_tooltip())
        elif st == "downloading":
            txt = ("正在下载 %d%%" % ctrl.dl_pct) if ctrl.dl_pct >= 0 else "正在下载…"
            btn.set_inline_state(txt, spinning=True, accent=True, tooltip="正在下载安装包，完成后自动启动安装")
        elif st == "ready":
            btn.set_inline_state("正在启动安装…", spinning=False, accent=True, tooltip="安装包已就绪，点击可重新启动安装")
        elif st == "dl_failed":
            btn.set_inline_state("下载失败·重试", spinning=False, accent=True,
                                 tooltip=(ctrl.error_msg or "下载失败") + "\n点击重新下载")
        else:
            btn.set_inline_state("检查更新", spinning=False, accent=False,
                                 tooltip="当前版本 %s · 点击从 GitHub 检查更新" % version.APP_VERSION_TAG)



class Planner(QtWidgets.QMainWindow):
    def __init__(self, core, engine, start_worker=True, squad_path=None,
                 settings_path=None, shared_mem=None,
                 init_auto_roll=False, init_theme=None):
        super().__init__()
        ensure_fonts()
        self.core = core
        self.engine = engine
        self._settings_path = settings_path or SETTINGS_FILE
        self._shared_mem = shared_mem
        self._is_admin_fn = auto_flow.is_admin
        self._relaunch_fn = auto_flow.relaunch_as_admin
        self._auto_status_msg = ""
        self._auto_status_t = 0.0
        _cfg = load_settings(self._settings_path)
        # 字号缩放：必须先于 _build_ui()（界面里所有字体都在那一步建出来）
        try:
            _scr = QtWidgets.QApplication.primaryScreen()
            _sg = _scr.availableGeometry() if _scr is not None else None
            _sw, _sh = (_sg.width(), _sg.height()) if _sg is not None else (1920, 1080)
        except Exception:
            _sw, _sh = 1920, 1080
        _win_w = parse_window_size(_cfg.get("window_size"), default=(1600, 900))[0]
        self._ui_scale = set_ui_scale(compute_ui_scale(_sw, _sh, _win_w))
        self.theme_id = normalize_theme(_cfg.get("theme", DEFAULT_THEME) if init_theme is None else init_theme)
        set_theme(self.theme_id)
        apply_palette()
        self.autoroll_mode = _cfg.get("autoroll_mode", "single")
        self.autoroll_stop_tier = _cfg.get("autoroll_stop_tier", "any")
        self.autoroll_hit_action = _cfg.get("autoroll_hit_action", "stop")
        self.autoroll_speed = _cfg.get("autoroll_speed", "balance")
        if self.autoroll_speed not in auto_flow.AutoRollController.SPEED_TIERS:
            self.autoroll_speed = "balance"
        self.autoroll_show_indicator = bool(_cfg.get("autoroll_show_indicator", True))
        self.hotkeys = {
            "autoroll": _cfg.get("hotkey_autoroll", hotkeys.DEFAULT_HOTKEYS["autoroll"]),
            "capture": _cfg.get("hotkey_capture", hotkeys.DEFAULT_HOTKEYS["capture"]),
        }
        # 手改 settings.json 可能让两个功能绑同一个键（watcher 里会去重，但 UI 显示的是配置文件里的原始值，
        # 那就会出现"界面写着 R、按 R 却不响应"）。这里直接以 watcher 的解析结果为准，顺便自我修复配置。
        try:
            _eff_specs, _ = hotkeys.resolve_bindings(self.hotkeys)
            if _eff_specs and _eff_specs != self.hotkeys:
                self.hotkeys = {k: _eff_specs.get(k, v) for k, v in self.hotkeys.items()}
                save_settings({
                    "hotkey_autoroll": self.hotkeys["autoroll"],
                    "hotkey_capture": self.hotkeys["capture"],
                }, self._settings_path)
        except Exception:
            pass
        self.run_as_admin = bool(_cfg.get("run_as_admin", False))
        self.obs_enabled = bool(_cfg.get("observatory_enabled", True))
        self.obs_round_hud = bool(_cfg.get("obs_round_hud", True))
        self.active_tab = _cfg.get("active_tab", "observatory")
        if self.active_tab not in ("roster", "observatory", "encyclopedia"):
            self.active_tab = "observatory"
        self._settings_dlg = None
        self._update_ctrl = updater.UpdateController(
            repo_provider=self._get_update_repo,
            on_before_install=lambda: QtCore.QTimer.singleShot(150, self.close),
            on_status_msg=self._status_msg,
            parent=self,
        )
        self._update_ctrl.state_changed.connect(self._sync_update_ui)
        self.obs_panel = None
        self.enc_panel = None
        self._obs_dlg = None
        self.sel_ops = []
        self.sel_wp = []
        self.squad_order = []         # 编队内干员与装备的混合自由排序
        self.op_equips = {}           # {op_name: [wp_name, ...]} 编队干员穿戴的装备
        # 阵容里"这一局先不要高亮"的名字：只影响 overlay，不影响阵容 / 盟约统计。
        # 按小队各自保存，下一把点「全开」就全回来了。
        self.muted = set()
        # 阵容里标为「关键」档位（商店金色重点高亮）的名字；默认未标均为「追踪」档位，按小队各自保存。
        self.keys = set()
        # 本局信息（作战地图 + 敌方领袖 + 特训敌人 + 禁用盟约 + 推算出的禁用干员；对局态，不写入小队存档）
        self._enemy_info = ban_tracker.load_enemy_info()
        self._bosses = list(self._enemy_info.get("bosses") or ())
        self._boss_by_name = {b["name"]: b for b in self._bosses}
        self._enemy_types_meta = list(self._enemy_info.get("enemy_types") or ())
        self._enemy_type_by_name = {e["name"]: e for e in self._enemy_types_meta}
        self._maps = list(self._enemy_info.get("maps") or ())
        self._map_by_id = {m["id"]: m for m in self._maps}
        self.match_map_id = ""
        self.match_boss = ""
        self.match_enemy_types = []
        self.banned_core = set()
        self.banned_extra = set()
        self.banned_ops = set()
        self.view = "all"                 # all | op | wp
        self.f_pool = "all"               # all | preset | diy
        self.f_pacts = set()
        self.f_tiers = set()
        self.f_prices = set()
        self.query = ""
        self._tiles = {}                  # name -> CardTile（仅当前网格里的）
        self._tile_pool = {}              # name -> CardTile（全量缓存，筛选时复用，不销毁重建）
        self._tile_order = []             # 网格顺序（行优先）
        self._ncols = 0
        self._stretch_col = -1
        self._relayout_pending = False
        self._search_timer = None
        self._bp_compact = None
        self._bp_left_w = None
        self._bp_right_w = None
        self._left_collapsed = False
        self._right_collapsed = False
        self._ws_collapsed = False
        self._ws_toggling = False
        self._ws_saved_geom = None
        self._ws_was_max = False
        self._topbar_brand_mode = None
        self._roster_cols = 4
        self._roster_card_w = SQUAD_CARD_W
        self._roster_card_h = SQUAD_CARD_H
        self._roster_wide_mode = False
        self._roster_relayout_busy = False
        self._roster_card_widgets = []
        self._roster_empty_widgets = []
        # 搜索索引：全拼 / 首字母 / 别名 / 外文名（数据见 data/op_search_index.json）
        self.search_index = op_search.Index.load(data_file(op_search.INDEX_NAME))

        # ---- 小队存档 ----
        # self.squads: list[dict]（每项 {id, name, ops, weapons}）
        # self.cur_squad: int，当前小队在 self.squads 里的下标
        self._squad_path = squad_path or SQUAD_FILE
        self._squad_backup = ((os.path.splitext(squad_path)[0] + ".bak.json")
                              if squad_path else SQUAD_BAK)
        self._squad_loading = False      # 载入小队时别把「载入」当成用户编辑再写回
        self._save_timer = None
        self._tab_save_timer = None
        self._last_flow_w = 0
        self._save_ok = True
        squad_data, self._squad_status = load_squads(self._squad_path, self._squad_backup, core=core)
        # 存档读不出来（不是坏了，是被占用/无权限）：本次只读，不写回、不覆盖
        self._squad_readonly = (self._squad_status == "ioerror")
        self.squads = squad_data["squads"]
        _ids = [s["id"] for s in self.squads]
        self.cur_squad = _ids.index(squad_data["current"]) if squad_data["current"] in _ids else 0

        pacts = core.data.get("pacts", [])
        self._pacts_core = [p for p in pacts if p.get("core")]
        self._pacts_extra = [p for p in pacts if not p.get("core")]
        self._pact_effect = {p["name"]: p.get("effect", "") for p in pacts}
        self._pact_id = {p["name"]: p.get("id", "") for p in pacts}
        self._pact_is_core = {p["name"]: bool(p.get("core")) for p in pacts}
        self._prices = sorted({w.get("price", 0) for w in core.weapons.values() if w.get("price")})

        self.setWindowTitle("%s %s" % (APP_NAME, version.APP_VERSION_TAG))
        _ic = load_app_icon()
        if not _ic.isNull():
            self.setWindowIcon(_ic)
        self.resize(1600, 900)
        self.setMinimumSize(640, 620)
        self.setStyleSheet(build_stylesheet())

        self.worker = Worker(core, engine)
        self.worker.autoroll.mode = self.autoroll_mode
        self.worker.autoroll.stop_tier = self.autoroll_stop_tier
        self.worker.autoroll.hit_action = self.autoroll_hit_action
        self.worker.autoroll.speed = self.autoroll_speed
        # 满位停止恒开（原来设置里那两个开关已去掉，用户要求"默认一直开启"），
        # 额外延迟参数也已去掉（控制器默认 0）。
        self.worker.autoroll.stop_full_wp = True
        self.worker.autoroll.stop_full_op = True
        self.worker.autoroll.extra_delay_ms = 0
        self.worker.autoroll.set_hotkey_label(hotkeys.format_hotkey_label(self.hotkeys["autoroll"]))
        self.worker.capture_hotkey_label = hotkeys.format_hotkey_label(self.hotkeys["capture"])
        self.worker.watcher.enabled = self.obs_enabled
        self.overlay = Overlay()
        self.overlay.measure_scale()   # 先量显示缩放，overlay 画框才对得上物理像素
        self.overlay.set_autoroll_indicator_enabled(self.autoroll_show_indicator)
        self.worker.detections.connect(self.on_dets)
        self.worker.auto_status.connect(self.on_auto_status)
        self.worker.ban_detected.connect(self.on_ban_detected)
        self.worker.match_ended.connect(self.on_match_ended)
        self.worker.autoroll_active_changed.connect(self._on_autoroll_active_changed)
        self.worker.autoroll_hud_changed.connect(self._on_autoroll_hud_changed)
        self.worker.dataset_hud_changed.connect(self._on_dataset_hud_changed)
        self.worker.dataset_state_changed.connect(self._on_dataset_state_changed)
        self.worker.brief_observed.connect(self._on_brief_observed)
        self.worker.round_observed.connect(self._on_round_observed)
        self._instant_cap_lock = threading.Lock()
        self._instant_cap_result = None
        self.hotkey_watcher = hotkeys.GlobalHotkeyWatcher(self, log_fn=self.worker._diag)
        self.hotkey_watcher.set_bindings(self._hotkey_bindings())
        self.hotkey_watcher.set_sync_hook("capture", self._on_capture_hotkey_sync)
        self.hotkey_watcher.triggered.connect(self._on_global_hotkey)
        # Worker 每帧要把"高亮层正在画的框"从截屏里反解掉；问 overlay 才准（含抗闪烁暂时保留的框）
        self.worker.marks_getter = self.overlay.drawn_marks
        self.hover_card = HoverCard()      # 鼠标停在卡片上弹出的详情浮层
        self._hover_name = None
        self._hover_timer = None
        self.skills = load_op_skills()      # 干员技能 / 天赋（op-skills.json）
        self._worker_started = bool(start_worker)

        self._build_ui()
        self.apply_theme()
        self._update_responsive_layout()
        self._ensure_save_timer()
        self._sync_chips()
        self._rebuild_grid()
        self._sync_squad_combo()
        if self._squad_status in ("created", "recovered"):
            # 首次启动（没有文件）/ 坏档重建：立刻落一份，别让用户白配一次才发现没存
            # ioerror 故意不落：原文件还在，写下去就是覆盖
            self.save_squads()
        self._load_current_squad()
        # 默认就把高亮层打开：overlay 是鼠标穿透 + 不抢焦点，不会挡住游戏操作
        self.btn_overlay.setChecked(True)
        self._sync_overlay_visibility()
        self._sync_dataset_ui()
        self.set_active_tab(self.active_tab, save=False)
        # 窗口位置/大小/最大化：上次退出时的样子（没有记录才用 1600x900）
        restore_window_geometry(self, _cfg, "window_geometry", default_size=(1600, 900))
        # 管理员权限下自动恢复上次开启的自动 D 牌开关（及重启参数指定的开关）；
        # 普通权限下暂缓激活且绝不覆盖用户保存的偏好（例如取消 UAC 降级打开时）。
        _want_roll = bool(init_auto_roll or _cfg.get("auto_roll", False))
        if _want_roll and self._is_admin_fn():
            self.set_auto_roll(True, prompt_admin=False)
            if not _cfg.get("auto_roll", False):
                save_settings({"auto_roll": True}, self._settings_path)
        # 启动成功不再往顶栏刷「高亮已开启 | 已开启自动…」那一长条（用户 2026-12-01 要求去掉）。
        # 只有文件坏了这种必须让用户知道的情况才提示。
        _warn = []
        if self._squad_status == "recovered":
            _warn.append("存档损坏已重建")
        elif self._squad_status == "ioerror":
            _warn.append("存档读不出来（被占用？）本次改动不会保存")
        if _settings_file_broken(self._settings_path):
            # settings.json 存在但读不出来（编码/损坏/被独占）：save_settings 已拒绝写入，
            # 所以主题/热键/自动化开关这次全是默认值，且本次的改动不会保存。
            _bak = _settings_backup_broken(self._settings_path)
            _warn.append("settings.json 读不出来，本次不保存偏好"
                         + (("（已备份 %s）" % os.path.basename(_bak)) if _bak else ""))
        if getattr(self.search_index, "broken", False):
            _warn.append("拼音/别名搜索索引未加载，仅支持名称直搜")
        if _warn:
            self._status_msg(" | ".join(_warn))
        self._app_prewarm_started = False
        self._app_prewarm_done = False
        self._app_prewarm_stop = threading.Event()
        self._app_prewarm_timer = None
        self._app_prewarm_stage = 0
        self._app_prewarm_roster_tiles = []
        self._app_prewarm_roster_w = CARD_W
        self._ocr_prewarm_started = False
        self._ocr_prewarm_thread = None

        Worker._diag("startup: is_admin=%s active_tab=%s theme=%s" % (
            bool(self._is_admin_fn()), self.active_tab, self.theme_id))
        QtCore.QTimer.singleShot(0, self._sync_flows)
        if getattr(self, "enc_panel", None) is not None:
            QtCore.QTimer.singleShot(220, self.enc_panel.start_background_prewarm)
        QtCore.QTimer.singleShot(420, self.start_app_prewarm)
        if self._worker_started:
            self.worker.start()
            self.hotkey_watcher.start()
            QtCore.QTimer.singleShot(1100, self._start_bg_ocr_prewarm)
        # 每次正常启动时在后台静默检查更新（无新版本零提示，有新版本在顶栏高亮按钮左侧显示）
        if not os.environ.get("ARKPACTS_SANDBOX_ROOT"):
            QtCore.QTimer.singleShot(2500, self._start_silent_update_check)

    # ---- 界面搭建：Arknights In-Game 3-Zone Studio --------------------------
    def _build_ui(self):
        central = ArknightsCanvas()
        central.setObjectName("root")
        self.setCentralWidget(central)
        root = QtWidgets.QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._topbar = self._build_topbar()
        root.addWidget(self._topbar)

        body_host = QtWidgets.QWidget()
        body_outer = QtWidgets.QVBoxLayout(body_host)
        body_outer.setContentsMargins(SPACE + 4, SPACE, SPACE + 4, SPACE)
        body_outer.setSpacing(0)

        self._body_lay = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.LeftToRight)
        self._body_lay.setSpacing(SPACE + 4)

        # 左侧+中间合并为主工作区：Tab 0 = 配队（筛选栏 + 卡片网格），Tab 1 = 敌情预测，Tab 2 = 图鉴
        self._workspace_stack = QtWidgets.QStackedWidget()
        self._workspace_stack.setStyleSheet("background: transparent;")

        self._roster_page = QtWidgets.QWidget()
        self._roster_page.setStyleSheet("background: transparent;")
        self._roster_lay = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.LeftToRight, self._roster_page)
        self._roster_lay.setContentsMargins(0, 0, 0, 0)
        self._roster_lay.setSpacing(SPACE + 4)
        self._left_panel = self._build_filters()
        self._left_rail = CollapsedSideRail("筛选", side="left", tooltip="点击展开左侧筛选与搜索栏")
        self._left_rail.clicked.connect(lambda: self.set_filter_collapsed(False))
        self._left_rail.hide()
        self._center_panel = self._build_grid()
        self._roster_lay.addWidget(self._left_panel, 0)
        self._roster_lay.addWidget(self._left_rail, 0)
        self._roster_lay.addWidget(self._center_panel, 1)
        self._workspace_stack.addWidget(self._roster_page)

        self.obs_panel = observatory.ObservatoryPanel(self, embedded=True, parent=self._workspace_stack)
        self._obs_dlg = self.obs_panel
        self._workspace_stack.addWidget(self.obs_panel)

        self.enc_panel = encyclopedia.EncyclopediaPanel(self, parent=self._workspace_stack)
        self._workspace_stack.addWidget(self.enc_panel)

        self.right_panel = self._build_right()
        self._right_rail = CollapsedSideRail("编队", side="right", tooltip="点击展开右侧编队栏")
        self._right_rail.clicked.connect(lambda: self.set_squad_collapsed(False))
        self._right_rail.hide()
        self._ws_rail = CollapsedSideRail("主区", side="left", tooltip="点击展开配队 / 敌情预测 / 图鉴主工作区")
        self._ws_rail.clicked.connect(lambda: self.set_workspace_collapsed(False))
        self._ws_rail.hide()
        self._body_lay.addWidget(self._ws_rail, 0)
        self._body_lay.addWidget(self._workspace_stack, 1)
        self._body_lay.addWidget(self.right_panel, 0)
        self._body_lay.addWidget(self._right_rail, 0)
        body_outer.addLayout(self._body_lay, 1)
        root.addWidget(body_host, 1)

    def _build_topbar(self):
        bar = TopHazardBar()
        bar.setObjectName("topbar")
        bar.setFixedHeight(56)
        h = QtWidgets.QHBoxLayout(bar)
        h.setContentsMargins(SPACE * 2, 6, SPACE * 2, 5)
        h.setSpacing(SPACE + 4)

        # Left: Slim title block
        lead = QtWidgets.QHBoxLayout()
        lead.setContentsMargins(0, 0, 0, 0)
        lead.setSpacing(SPACE)
        self._brand_tag = QtWidgets.QLabel("CLOSURE // OS" if is_closure() else "RHODES // PRTS")
        self._brand_tag.setObjectName("brandTag")
        self._brand_tag.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        self._brand_title = QtWidgets.QLabel()
        self._brand_title.setTextFormat(QtCore.Qt.RichText)
        self._brand_title.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        lead.addWidget(self._brand_tag, 0, QtCore.Qt.AlignVCenter)
        lead.addWidget(self._brand_title, 0, QtCore.Qt.AlignVCenter)
        h.addLayout(lead, 0)

        # Workspace primary tabs: 配队 | 敌情预测 | 图鉴 + 收起主工作区按钮（迷你编队模式）
        self._ws_tabs_box = QtWidgets.QWidget()
        self._ws_tabs_box.setStyleSheet("background: transparent;")
        tab_row = QtWidgets.QHBoxLayout(self._ws_tabs_box)
        tab_row.setContentsMargins(10, 0, 0, 0)
        tab_row.setSpacing(6)
        self._ws_tab_group = QtWidgets.QButtonGroup(self)
        self._ws_tab_group.setExclusive(True)
        self._ws_tabs = {}
        for key, label, w_px, tip in (
            ("roster", "配队", 88, "筛选干员与装备，点击卡片加入右侧编队"),
            ("observatory", "敌情预测", 108, "自动识别简报并预测 1~15 回合出怪表与战场路线"),
            ("encyclopedia", "图鉴", 84, "查阅自选干员、策略、敌人、地图、盟约与波次特性图鉴"),
        ):
            b = SkewFilterButton(label, center_text=True, folder_tab=True)
            b.setFixedHeight(34)
            b.setFixedWidth(w_px)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, k=key: self.set_active_tab(k))
            self._ws_tab_group.addButton(b)
            self._ws_tabs[key] = b
            tab_row.addWidget(b, 0, QtCore.Qt.AlignVCenter)
        self.btn_collapse_ws = SidebarCollapseButton("left", "向左收起主工作区（切换为迷你编队模式）")
        self.btn_collapse_ws.clicked.connect(lambda: self.set_workspace_collapsed(True))
        tab_row.addWidget(self.btn_collapse_ws, 0, QtCore.Qt.AlignVCenter)
        h.addWidget(self._ws_tabs_box, 0)

        # 配队搜索框已移至左侧筛选栏顶部；顶栏仅保留品牌、一级页签与高亮/设置按钮，窄窗下不再拥挤
        h.addStretch(1)

        # Right: 新版本提示（仅检测到更新时显示在「高亮」按钮左侧） + Overlay Toggle + Settings
        self.status = None
        # 顶栏瞬时提示（见 _show_toast）：打包版 diag.log 是 no-op，用户能看到的反馈只有这个
        self.lbl_toast = None
        self._toast_serial = 0
        self.btn_dataset = None
        self.btn_update = None

        self._upd_notice_box = QtWidgets.QWidget()
        self._upd_notice_box.setStyleSheet("background: transparent;")
        _un_lay = QtWidgets.QHBoxLayout(self._upd_notice_box)
        _un_lay.setContentsMargins(0, 0, 0, 0)
        _un_lay.setSpacing(6)
        self._lbl_upd_notice = QtWidgets.QLabel("")
        self._lbl_upd_notice.setFont(sans_font(12, bold=True))
        self.btn_top_update = updater.InlineUpdateButton("立即更新", compact=True)
        self.btn_top_update.setMinimumWidth(82)
        self.btn_top_update.clicked.connect(self.on_topbar_update_clicked)
        _un_lay.addWidget(self._lbl_upd_notice, 0, QtCore.Qt.AlignVCenter)
        _un_lay.addWidget(self.btn_top_update, 0, QtCore.Qt.AlignVCenter)
        self._upd_notice_box.hide()

        self.btn_overlay = QtWidgets.QPushButton("开启高亮")
        self.btn_overlay.setObjectName("overlayBtn")
        self.btn_overlay.setCheckable(True)
        self.btn_overlay.setFixedHeight(34)
        self.btn_overlay.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_overlay.toggled.connect(self.toggle_overlay)

        self.btn_settings = QtWidgets.QPushButton("⚙")
        self.btn_settings.setObjectName("iconBtnCyan")
        self.btn_settings.setFixedSize(34, 34)
        self.btn_settings.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_settings.setToolTip("打开设置（界面主题 / 自动 D 牌 / 敌情预测 / 快捷键 / 检查更新）")
        self.btn_settings.clicked.connect(self.open_settings_dialog)

        h.addWidget(self._upd_notice_box)
        h.addWidget(self.btn_overlay)
        h.addWidget(self.btn_settings)
        return bar

    def _mini(self, text, danger=False):
        b = QtWidgets.QToolButton()
        b.setObjectName("miniDanger" if danger else "mini")
        b.setText(text)
        b.setCursor(QtCore.Qt.PointingHandCursor)
        b.setFixedHeight(27)
        return b

    def _group_heading(self, text):
        lbl = QtWidgets.QLabel(text.upper())
        lbl.setObjectName("groupLabel")
        lbl.setFont(sans_font(12, bold=True))
        return lbl

    # ---- Zone 1: Left Filter Sidebar -----------------------------------------
    def _build_filters(self):
        panel = ZoneSurface(watermark="FILTER", wm_align="tl", bg_rgba=(12, 14, 19, 175))
        panel.setObjectName("panel")
        panel.setFixedWidth(LEFT_W)
        v = QtWidgets.QVBoxLayout(panel)
        v.setContentsMargins(SPACE, SPACE + 2, SPACE, SPACE + 2)
        v.setSpacing(6)
        self._lay_filters_v = v

        # Zone 1 header + 向左收起按钮
        hdr_row = QtWidgets.QHBoxLayout()
        hdr_row.setSpacing(4)
        self._hdr_filters = ZoneHeader("筛选", "FILTERS")
        hdr_row.addWidget(self._hdr_filters)
        hdr_row.addStretch(1)
        self.btn_collapse_left = SidebarCollapseButton("left", "向左收起筛选栏")
        self.btn_collapse_left.clicked.connect(lambda: self.set_filter_collapsed(True))
        hdr_row.addWidget(self.btn_collapse_left, 0, QtCore.Qt.AlignVCenter)
        self.btn_reset_filters = None
        self._lay_filters_hdr = hdr_row
        v.addLayout(hdr_row)

        # 搜索框置于筛选栏最顶部（固定在筛选滚动区上方，随时可搜）
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("搜索干员/装备 (拼音·别名)")
        self.search.setMinimumWidth(0)
        self.search.setFixedHeight(32)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._on_search)
        v.addWidget(self.search)

        # Frameless scroll container keeps larger filter chips comfortable on any window height
        fscroll = QtWidgets.QScrollArea()
        fscroll.setWidgetResizable(True)
        fscroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        fscroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        fbody = QtWidgets.QWidget()
        fv = QtWidgets.QVBoxLayout(fbody)
        fv.setContentsMargins(0, 2, 2, 4)
        fv.setSpacing(7)

        # View tabs
        fv.addWidget(self._group_heading("VIEW"))
        view_row = QtWidgets.QHBoxLayout()
        view_row.setSpacing(3)
        self.type_chips = {}
        group = QtWidgets.QButtonGroup(self)
        group.setExclusive(True)
        n_diy = sum(1 for o in self.core.ops.values() if o.get("diy"))
        n_preset = len(self.core.ops) - n_diy
        counts = (("all", "全部", "全部（共 %d 项）" % (len(self.core.ops) + len(self.core.weapons))),
                  ("op", "干员", "干员（预设 %d + 自选 %d）" % (n_preset, n_diy)),
                  ("wp", "装备", "装备（共 %d 件）" % len(self.core.weapons)))
        for key, label, tip in counts:
            b = SkewFilterButton(label, center_text=True, folder_tab=True)
            b.setToolTip(tip)
            b.setFixedHeight(33)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.clicked.connect(lambda _=False, k=key: self._on_view(k))
            group.addButton(b)
            self.type_chips[key] = b
            view_row.addWidget(b, 1)
        fv.addLayout(view_row)

        # Operator pool filter (全部 / 预设 / 自选) — 置于 VIEW 下方，不破坏盟约网格对称性
        self.lbl_pool = self._group_heading("POOL // 来源")
        fv.addWidget(self.lbl_pool)
        self.pool_holder = QtWidgets.QWidget()
        pool_row = QtWidgets.QHBoxLayout(self.pool_holder)
        pool_row.setContentsMargins(0, 0, 0, 0)
        pool_row.setSpacing(3)
        self.pool_chips = {}
        pool_group = QtWidgets.QButtonGroup(self)
        pool_group.setExclusive(True)
        pool_defs = (
            ("all", "全部", "显示预设干员与自选干员（共 %d 名）" % len(self.core.ops)),
            ("preset", "预设", "仅显示赛季预设干员（共 %d 名）" % n_preset),
            ("diy", "自选", "仅显示自选 6★ 干员（统一五阶，共 %d 名）" % n_diy),
        )
        for pkey, plabel, ptip in pool_defs:
            b = SkewFilterButton(plabel, center_text=True)
            b.setToolTip(ptip)
            b.setFixedHeight(29)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.clicked.connect(lambda _=False, k=pkey: self._on_pool(k))
            pool_group.addButton(b)
            self.pool_chips[pkey] = b
            pool_row.addWidget(b, 1)
        fv.addWidget(self.pool_holder)

        # Tiers (3x2 badges)
        fv.addWidget(self._group_heading("TIER"))
        tier_grid = QtWidgets.QGridLayout()
        tier_grid.setContentsMargins(0, 0, 0, 0)
        tier_grid.setSpacing(4)
        self.tier_chips = {}
        for idx, t in enumerate((1, 2, 3, 4, 5, 6)):
            b = SkewFilterButton("%d阶" % t, dot_color=TIER_COLORS[t])
            b.setFixedHeight(31)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.toggled.connect(lambda c, tt=t: self._on_tier(tt, c))
            self.tier_chips[t] = b
            tier_grid.addWidget(b, idx // 3, idx % 3)
        fv.addLayout(tier_grid)

        # Core Pacts (2-col icon-led chips) / Price in weapon view
        r2_hdr = QtWidgets.QHBoxLayout()
        r2_hdr.setSpacing(4)
        self.lbl_row2_en = self._group_heading("CORE PACTS")
        self.btn_clear_core = self._mini("清除")
        self.btn_clear_core.clicked.connect(lambda: self._clear_set("pacts"))
        r2_hdr.addWidget(self.lbl_row2_en)
        r2_hdr.addStretch(1)
        r2_hdr.addWidget(self.btn_clear_core)
        fv.addLayout(r2_hdr)

        self.core_holder = QtWidgets.QWidget()
        cg = QtWidgets.QGridLayout(self.core_holder)
        cg.setContentsMargins(0, 0, 0, 0)
        cg.setSpacing(4)
        self.core_chips = {}
        for idx, p in enumerate(self._pacts_core):
            b = SkewFilterButton(p["name"], icon_path=self._pact_icon(p), core=True)
            b.setFixedHeight(31)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.setToolTip("%s · 需 %d 人\n%s" % (p["name"], p.get("need", 0), self._pact_effect.get(p["name"], "")))
            b.toggled.connect(lambda c, n=p["name"]: self._on_pact(n, c))
            self.core_chips[p["name"]] = b
            cg.addWidget(b, idx // 2, idx % 2)
        fv.addWidget(self.core_holder)

        self.price_holder = QtWidgets.QWidget()
        pg = QtWidgets.QGridLayout(self.price_holder)
        pg.setContentsMargins(0, 0, 0, 0)
        pg.setSpacing(4)
        self.price_chips = {}
        for idx, pr in enumerate(self._prices):
            b = SkewFilterButton("%d 费" % pr, center_text=True)
            b.setFixedHeight(31)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.toggled.connect(lambda c, p=pr: self._on_price(p, c))
            self.price_chips[pr] = b
            pg.addWidget(b, idx // 3, idx % 3)
        fv.addWidget(self.price_holder)

        # Extra Pacts (2-col icon-led chips)
        self.lbl_row3_box = QtWidgets.QWidget()
        r3_hdr = QtWidgets.QHBoxLayout(self.lbl_row3_box)
        r3_hdr.setContentsMargins(0, 0, 0, 0)
        r3_hdr.setSpacing(4)
        self.lbl_row3 = self._group_heading("SUB PACTS")
        self.btn_clear_extra = self._mini("清除")
        self.btn_clear_extra.clicked.connect(lambda: self._clear_set("extra"))
        r3_hdr.addWidget(self.lbl_row3)
        r3_hdr.addStretch(1)
        r3_hdr.addWidget(self.btn_clear_extra)
        fv.addWidget(self.lbl_row3_box)

        self.extra_holder = QtWidgets.QWidget()
        eg = QtWidgets.QGridLayout(self.extra_holder)
        eg.setContentsMargins(0, 0, 0, 0)
        eg.setSpacing(4)
        self.extra_chips = {}
        for idx, p in enumerate(self._pacts_extra):
            b = SkewFilterButton(p["name"], icon_path=self._pact_icon(p), core=False)
            b.setFixedHeight(30)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.setToolTip("%s · 需 %d 人\n%s" % (p["name"], p.get("need", 0), self._pact_effect.get(p["name"], "")))
            b.toggled.connect(lambda c, n=p["name"]: self._on_pact(n, c))
            self.extra_chips[p["name"]] = b
            eg.addWidget(b, idx // 2, idx % 2)
        fv.addWidget(self.extra_holder)
        fv.addStretch(1)
        fscroll.setWidget(fbody)
        v.addWidget(fscroll, 1)
        return panel

    def _pact_icon(self, pact):
        return os.path.join(RES_DIR, "assets", "stronghold", "pact", (pact.get("id") or "") + ".webp")

    # ---- Zone 2: Center Full-Bleed Portrait Operator Grid --------------------
    def _build_grid(self):
        panel = ZoneSurface(watermark="OPERATOR", wm_align="tr", bg_rgba=(13, 16, 22, 130), left_divider=True)
        panel.setObjectName("panel")
        v = QtWidgets.QVBoxLayout(panel)
        v.setContentsMargins(SPACE + 4, SPACE + 2, SPACE, SPACE + 2)
        v.setSpacing(SPACE)
        self._lay_grid_v = v

        h = QtWidgets.QHBoxLayout()
        h.setSpacing(SPACE)
        self._hdr_grid = ZoneHeader("配队", "SQUAD BUILDER")
        self.lbl_result = QtWidgets.QLabel("")
        self.lbl_result.setObjectName("result")
        h.addWidget(self._hdr_grid)
        h.addStretch(1)
        h.addWidget(self.lbl_result, 0, QtCore.Qt.AlignVCenter)
        self._lay_grid_hdr = h
        v.addLayout(h)

        sc = QtWidgets.QScrollArea()
        sc.setObjectName("gridScroll")
        sc.setWidgetResizable(True)
        sc.setFrameShape(QtWidgets.QFrame.NoFrame)
        sc.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        sc.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        sc.viewport().setStyleSheet("background: transparent;")
        self.grid_box = FlowBox(
            GRID_GAP, GRID_GAP, grid_bg=False,
            stretch_cols=True, min_col_w=CARD_W, max_col_w=96,
        )
        self.grid_box.setStyleSheet("background: transparent;")
        self.grid_box.setContentsMargins(6, 6, 8, 10)
        self.grid = self.grid_box._flow
        sc.setWidget(self.grid_box)
        self.grid_scroll = sc
        v.addWidget(sc, 1)

        self.empty = QtWidgets.QLabel("没有符合条件的卡片")
        self.empty.setObjectName("emptyHint")
        self.empty.setAlignment(QtCore.Qt.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setVisible(False)
        v.addWidget(self.empty)
        return panel

    # ---- Zone 3: In-Game "编队" Squad Panel + Diamond Pact Progress ----------
    def _build_right(self):
        panel = ZoneSurface(watermark="SQUAD", wm_align="br", bg_rgba=(14, 17, 23, 195), left_divider=True)
        panel.setObjectName("panel")
        panel.setFixedWidth(RIGHT_W)
        self.right_panel = panel
        v = QtWidgets.QVBoxLayout(panel)
        v.setContentsMargins(SPACE + 6, SPACE + 2, SPACE + 4, SPACE + 2)
        v.setSpacing(SPACE)
        self._lay_right_v = v

        # Zone 3 Title + 向右收起按钮
        top = QtWidgets.QHBoxLayout()
        top.setSpacing(6)
        self._hdr_right = ZoneHeader("编队", "SQUAD FORMATION")
        top.addWidget(self._hdr_right)
        top.addStretch(1)
        self.btn_collapse_right = SidebarCollapseButton("right", "向右收起编队栏")
        self.btn_collapse_right.clicked.connect(lambda: self.set_squad_collapsed(True))
        top.addWidget(self.btn_collapse_right, 0, QtCore.Qt.AlignVCenter)
        self.lbl_save = None
        self._lay_right_hdr = top
        v.addLayout(top)

        # Squad Save / Load / Duplicate / Rename / Delete Bar
        sq = QtWidgets.QHBoxLayout()
        sq.setSpacing(4)
        self.squad_combo = SquadCombo()
        self.squad_combo.setObjectName("squadCombo")
        self.squad_combo.setFixedHeight(32)
        self.squad_combo.setToolTip("切换编队（展开下拉列表后可上下拖动调整编队顺序）")
        self.squad_combo.currentIndexChanged.connect(self.switch_squad)
        self.squad_combo.reordered.connect(self.reorder_squad)
        self.btn_squad_new = QtWidgets.QPushButton("＋")
        self.btn_squad_new.setObjectName("miniBtn")
        self.btn_squad_new.setFixedSize(32, 32)
        self.btn_squad_new.setToolTip("新建小队")
        self.btn_squad_new.clicked.connect(self._on_new_squad)
        self.btn_squad_dup = QtWidgets.QPushButton("复制")
        self.btn_squad_dup.setObjectName("miniBtn")
        self.btn_squad_dup.setFixedHeight(32)
        self.btn_squad_dup.setToolTip("复制当前小队（保留全部成员、顺序、装备与标记，同名便于改名微调）")
        self.btn_squad_dup.clicked.connect(self._on_duplicate_squad)
        self.btn_squad_ren = QtWidgets.QPushButton("改名")
        self.btn_squad_ren.setObjectName("miniBtn")
        self.btn_squad_ren.setFixedHeight(32)
        self.btn_squad_ren.setToolTip("重命名当前小队")
        self.btn_squad_ren.clicked.connect(self._on_rename_squad)
        self.btn_squad_del = QtWidgets.QPushButton("删除")
        self.btn_squad_del.setObjectName("dangerBtn")
        self.btn_squad_del.setFixedHeight(32)
        self.btn_squad_del.setToolTip("删除当前小队")
        self.btn_squad_del.clicked.connect(self._on_delete_squad)
        sq.addWidget(self.squad_combo, 1)
        sq.addWidget(self.btn_squad_new)
        sq.addWidget(self.btn_squad_dup)
        sq.addWidget(self.btn_squad_ren)
        sq.addWidget(self.btn_squad_del)
        v.addLayout(sq)

        # （已移除原橙色 TOTAL COST / OPS / GEAR / PACT KPI 统计框，释放编队与盟约区域高度）
        self._kpi_box = None
        self._kpi_cost = None
        self._sep_kpi = None
        self._kpi_ops = None
        self._kpi_wp = None
        self._kpi_pact = None

        # Squad Slot Grid + Pact Summary split
        self._right_lay = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.TopToBottom)
        self._right_lay.setSpacing(SPACE)

        roster_sec = QtWidgets.QWidget()
        self._roster_sec = roster_sec
        rv = QtWidgets.QVBoxLayout(roster_sec)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(5)
        rh = QtWidgets.QHBoxLayout()
        rh.setSpacing(4)
        self._lbl_form_hdr = self._group_heading("FORMATION // 编队槽位")
        rh.addWidget(self._lbl_form_hdr)
        self.lbl_squad_ban_warn = None
        rh.addStretch(1)
        self.btn_mute_all = self._mini("全亮")
        self.btn_mute_all.setToolTip("恢复全部成员的商店高亮")
        self.btn_mute_all.clicked.connect(self.unmute_all)
        self.btn_mute_none = self._mini("全暗")
        self.btn_mute_none.setToolTip("关闭全部成员的商店高亮")
        self.btn_mute_none.clicked.connect(self.mute_all)
        self.btn_clear_all = self._mini("清空", danger=True)
        self.btn_clear_all.clicked.connect(self.clear_all)
        rh.addWidget(self.btn_mute_all)
        rh.addWidget(self.btn_mute_none)
        rh.addWidget(self.btn_clear_all)
        rv.addLayout(rh)

        sc1 = QtWidgets.QScrollArea()
        sc1.setWidgetResizable(True)
        sc1.setFrameShape(QtWidgets.QFrame.NoFrame)
        sc1.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        sc1.viewport().installEventFilter(self)
        self._roster_scroll = sc1
        host1 = QtWidgets.QWidget()
        host1.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self._roster_host = host1
        self.roster_box = _SquadFlowLayout(host1, gap=6)
        sc1.setWidget(host1)
        rv.addWidget(sc1, 1)
        self._right_lay.addWidget(roster_sec, 3)

        # Pact Threshold Summary (bold horizontal bars + black diamond icons)
        pact_sec = QtWidgets.QWidget()
        self._pact_sec = pact_sec
        pv = QtWidgets.QVBoxLayout(pact_sec)
        pv.setContentsMargins(0, 0, 0, 0)
        pv.setSpacing(5)
        ph = QtWidgets.QHBoxLayout()
        ph.setSpacing(6)
        ph.addWidget(self._group_heading("PACTS // 盟约进度"))
        ph.addStretch(1)
        self.lbl_pact_sub = QtWidgets.QLabel("0 激活")
        self.lbl_pact_sub.setObjectName("panelSub")
        ph.addWidget(self.lbl_pact_sub)
        pv.addLayout(ph)

        sc2 = QtWidgets.QScrollArea()
        sc2.setWidgetResizable(True)
        sc2.setFrameShape(QtWidgets.QFrame.NoFrame)
        host2 = QtWidgets.QWidget()
        self.pact_box = QtWidgets.QVBoxLayout(host2)
        self.pact_box.setSizeConstraint(QtWidgets.QLayout.SetMinimumSize)
        self.pact_box.setContentsMargins(0, 0, 2, 0)
        self.pact_box.setSpacing(4)
        sc2.setWidget(host2)
        pv.addWidget(sc2, 1)
        self._right_lay.addWidget(pact_sec, 2)

        v.addLayout(self._right_lay, 1)
        return panel

    def _make_kpi(self, parent_lay, label, val, color=None):
        col = QtWidgets.QVBoxLayout()
        col.setSpacing(0)
        v_lbl = QtWidgets.QLabel(val)
        v_lbl.setObjectName("kpiVal")
        if color:
            v_lbl.setStyleSheet("color:%s;" % color)
        k_lbl = QtWidgets.QLabel(label)
        k_lbl.setObjectName("kpiLabel")
        col.addStretch(1)
        col.addWidget(v_lbl)
        col.addWidget(k_lbl)
        parent_lay.addLayout(col, 1)
        return v_lbl

    def set_theme_id(self, theme_id, persist=True):
        tid = normalize_theme(theme_id)
        self.theme_id = tid
        set_theme(tid)
        self.apply_theme()
        if persist:
            save_settings({"theme": tid}, self._settings_path)
            Worker._diag("ui: 已切换主题：%s" % THEME_NAMES.get(tid, tid))

    def showEvent(self, e):
        super().showEvent(e)
        apply_window_chrome_theme(self)

    def changeEvent(self, e):
        if e.type() in (QtCore.QEvent.ActivationChange, QtCore.QEvent.WindowStateChange):
            if not self.isActiveWindow() or self.isMinimized():
                self._hide_hover()
                _obs = getattr(self, "obs_panel", None)
                if _obs is not None:
                    _obs._hide_all_hovers()
        if (
            e.type() == QtCore.QEvent.WindowStateChange
            and getattr(self, "_ws_collapsed", False)
            and not getattr(self, "_ws_toggling", False)
            and self.isMaximized()
        ):
            QtCore.QTimer.singleShot(30, self._expand_workspace_on_maximize)
        super().changeEvent(e)

    def _expand_workspace_on_maximize(self):
        """收起主区（迷你编队模式）时用户点击最大化：自动展开主工作区进入完整最大化视图。"""
        if (
            getattr(self, "_ws_collapsed", False)
            and not getattr(self, "_ws_toggling", False)
            and self.isMaximized()
        ):
            self.set_workspace_collapsed(False, keep_maximized=True)

    def eventFilter(self, obj, ev):
        sc1 = getattr(self, "_roster_scroll", None)
        if sc1 is not None and obj is sc1.viewport() and ev.type() == QtCore.QEvent.Resize:
            if not getattr(self, "_roster_relayout_busy", False):
                self._sync_roster_grid_layout()
        return super().eventFilter(obj, ev)

    def apply_theme(self):
        """同步全局调色板、局部 QSS、Windows 原生标题栏与所有自绘子控件（跳过 400+ 自绘卡片以提速热切换）。"""
        apply_palette()
        qss = build_stylesheet()
        cl = is_closure()
        ur = is_ursus()

        # 若设置弹窗当前可见，优先切换弹窗主题让用户点击立即反馈
        _sdlg = getattr(self, "_settings_dlg", None)
        if _sdlg is not None:
            if _sdlg.isVisible():
                _sdlg.apply_theme()
            else:
                _sdlg._theme_dirty = True

        self.setUpdatesEnabled(False)
        try:
            # 局部 QSS：仅作用于真正使用 QSS 的区域，避开中间图鉴 400+ 全自绘 CardTile / CheckBox 控件
            for w in (
                getattr(self, "_topbar", None),
                getattr(self, "_left_panel", None),
                getattr(self, "right_panel", None),
                getattr(self, "_hdr_grid", None),
                getattr(self, "lbl_result", None),
                getattr(self, "empty", None),
                self.grid_scroll.verticalScrollBar() if getattr(self, "grid_scroll", None) is not None else None,
            ):
                if w is not None:
                    w.setStyleSheet(qss)

            self._refresh_brand_title()
            self._sync_update_ui()

            # 三栏面板统一嵌入 38px 主题标题条，并按右侧装饰宽度留白（Closure 56 / Ursus 44 / Terminal 38）
            hdr_rm = 56 if cl else (44 if ur else 38)
            _cur_lw = int(self._bp_left_w or LEFT_W)
            for lay_v, lay_h, hdr, hide_en in (
                (getattr(self, "_lay_filters_v", None), getattr(self, "_lay_filters_hdr", None),
                 getattr(self, "_hdr_filters", None), _cur_lw < 228),
                (getattr(self, "_lay_grid_v", None), getattr(self, "_lay_grid_hdr", None),
                 getattr(self, "_hdr_grid", None), False),
                (getattr(self, "_lay_right_v", None), getattr(self, "_lay_right_hdr", None),
                 getattr(self, "_hdr_right", None), False),
            ):
                if hdr is not None:
                    hdr.apply_theme()
                    hdr.lbl_en.setVisible(not hide_en)
                if lay_v is not None:
                    lay_v.setContentsMargins(SPACE + 2, 4, SPACE + 4, SPACE + 3)
                if lay_h is not None:
                    lay_h.setContentsMargins(0, 0, hdr_rm, 4)

            if getattr(self, "_hdr_right", None) is not None:
                self._hdr_right.lbl_en.setText("SQUAD")
            if getattr(self, "_hdr_grid", None) is not None:
                self._hdr_grid.lbl_en.setText("SQUAD BUILDER")

            # 阶数筛选点颜色同步当前主题等阶色板
            for t, chip in (getattr(self, "tier_chips", None) or {}).items():
                chip._dot_color = QtGui.QColor(TIER_COLORS[t])

            if getattr(self, "_kpi_pact", None) is not None:
                self._kpi_pact.setStyleSheet("color:%s;" % TOKENS["accent_cyan_bright"])
            if getattr(self, "_sep_kpi", None) is not None:
                sep_c = "rgba(223,153,43,95)" if cl else ("rgba(214,72,40,120)" if ur else "rgba(34,227,178,75)")
                self._sep_kpi.setStyleSheet("background:%s; border:none;" % sep_c)
            if getattr(self, "hover_card", None) is not None:
                self.hover_card.apply_theme()
            if getattr(self, "lbl_save", None) is not None and self._save_ok:
                self.lbl_save.setStyleSheet("")
        finally:
            self.setUpdatesEnabled(True)

        if self.testAttribute(QtCore.Qt.WA_WState_Created):
            apply_window_chrome_theme(self)

        # 内嵌观星 / 图鉴面板：按主题签名去重，未变主题绝不打脏标记（消除首次切页白跑整树 QSS）
        _theme_sig = (TOKENS["bg_canvas"], TOKENS["accent_cyan"], TOKENS["text_primary"])
        _obs = getattr(self, "obs_panel", None)
        if _obs is not None:
            if getattr(_obs, "_styled_theme_sig", None) != _theme_sig:
                if getattr(self, "active_tab", "roster") == "observatory":
                    _obs._apply_style()
                else:
                    _obs._theme_dirty = True
            else:
                _obs._theme_dirty = False
        _enc = getattr(self, "enc_panel", None)
        if _enc is not None:
            if getattr(_enc, "_styled_theme_sig", None) != _theme_sig:
                if getattr(self, "active_tab", "roster") == "encyclopedia":
                    _enc._apply_style()
                else:
                    _enc._theme_dirty = True
            else:
                _enc._theme_dirty = False
        for _tb in (getattr(self, "_ws_tabs", None) or {}).values():
            _tb.update()
        for _w in (
            getattr(self, "_left_rail", None),
            getattr(self, "_right_rail", None),
            getattr(self, "_ws_rail", None),
            getattr(self, "btn_collapse_left", None),
            getattr(self, "btn_collapse_right", None),
            getattr(self, "btn_collapse_ws", None),
        ):
            if _w is not None:
                _w.update()

        if getattr(self, "overlay", None) is not None:
            self.overlay.update()
        # 整窗级单次 update 即可覆盖所有可见自绘区（无需逐一遍历 500+ 离屏子控件）
        cw = self.centralWidget()
        if cw is not None:
            cw.update()
        if getattr(self, "grid_scroll", None) is not None:
            self.grid_scroll.viewport().update()
        self.update()

    # ---- 状态 --------------------------------------------------------------
    def _status_msg(self, msg):
        """一行操作反馈：写 diag.log + 顶栏弹一条瞬时提示。

        以前这里只写 diag.log，而 _diag 在打包版（sys.frozen 且没设 ARKPACTS_DIAG=1）直接 return ——
        等于「快捷键冲突被静默还原」「已开启自动D牌」这类 30 多条反馈在发行版里全部不可见。
        """
        if not msg:
            return
        Worker._diag("ui: " + str(msg))
        self._show_toast(str(msg))

    def _show_toast(self, text, msec=3800):
        """窗口顶部居中的一行瞬时提示（鼠标穿透，3.8 秒后自己消失）。"""
        try:
            lbl = getattr(self, "lbl_toast", None)
            if lbl is None:
                lbl = QtWidgets.QLabel(self)
                lbl.setObjectName("toastLbl")
                lbl.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
                lbl.setAlignment(QtCore.Qt.AlignCenter)
                lbl.setVisible(False)
                self.lbl_toast = lbl
            t = str(text or "").strip()
            if len(t) > 96:
                t = t[:95] + "…"
            lbl.setFont(sans_font(13, bold=True))
            lbl.setText(t)
            lbl.setStyleSheet(
                "background:%s; color:%s; border:1px solid %s; border-radius:4px;"
                " padding:5px 12px;" % (TOKENS["bg_surface"], TOKENS["text_bright"],
                                        TOKENS["border_accent"]))
            # 设置弹窗开着的时候把提示挂在弹窗上：用户正盯着录键框，提示得出现在他眼前
            host = self
            _dlg = getattr(self, "_settings_dlg", None)
            try:
                if _dlg is not None and _dlg.isVisible():
                    host = _dlg
            except Exception:
                host = self
            if lbl.parent() is not host:
                lbl.setParent(host)
            lbl.adjustSize()
            _hw = max(160, host.width() - 48)
            w = max(120, min(lbl.width(), _hw))
            lbl.resize(w, lbl.height())
            lbl.move(max(8, (host.width() - w) // 2), 6)
            lbl.setVisible(True)
            lbl.raise_()
            self._toast_serial = int(getattr(self, "_toast_serial", 0)) + 1
            serial = self._toast_serial

            def _hide_toast():
                # 只清自己那一条：期间又来新提示的话 serial 已经变了，别把新提示一起关掉
                if getattr(self, "_toast_serial", 0) == serial:
                    try:
                        lbl.setVisible(False)
                    except Exception:
                        pass

            QtCore.QTimer.singleShot(max(800, int(msec)), _hide_toast)
        except Exception as _te:
            Worker._diag("toast EXC %r" % (_te,))

    def _sync_flows(self):
        if getattr(self, "grid_box", None) is not None:
            self._last_flow_w = self.grid_box.width()
            self.grid_box.sync_height()

    # ---- 筛选状态 -----------------------------------------------------------
    def _visible_items(self):
        out = []
        q = (self.query or "").strip()
        # 装备没有盟约：只要选了盟约，就不该出现装备（哪怕是"全部"视图）。
        # 但"装备"视图下盟约行是隐藏的、不参与筛选，此时装备照常显示。
        pact_on = bool(self.f_pacts) and self.view != "wp"
        pool_on = (self.f_pool != "all") and self.view != "wp"
        if self.view in ("all", "op"):
            for name, o in self.core.ops.items():
                is_diy = bool(o.get("diy"))
                if self.f_pool == "preset" and is_diy:
                    continue
                if self.f_pool == "diy" and not is_diy:
                    continue
                if q and not self.search_index.match(name, "op", q):
                    continue
                if self.f_tiers and o.get("tier") not in self.f_tiers:
                    continue
                # 盟约两行共用 f_pacts，多选 = 交集：选「炎 + 精准」只留同时带这两个盟约的干员。
                if self.f_pacts and not self.f_pacts.issubset(set(o.get("pacts", []))):
                    continue
                out.append((name, "op"))
        if self.view in ("all", "wp") and not pact_on and not pool_on:
            price_on = bool(self.f_prices) and self.view == "wp"
            for name, w in self.core.weapons.items():
                if q and not self.search_index.match(name, "wp", q):
                    continue
                if self.f_tiers and w.get("tier") not in self.f_tiers:
                    continue
                if price_on and w.get("price") not in self.f_prices:
                    continue
                out.append((name, "wp"))
        # 始终按「干员在前、装备在后，组内按阶数 1→6 升序、同阶预设在前自选在后」稳定排序
        out.sort(key=lambda it: (
            0 if it[1] == "op" else 1,
            int((self.core.ops if it[1] == "op" else self.core.weapons)[it[0]].get("tier") or 0),
            (1 if (it[1] == "op" and self.core.ops[it[0]].get("diy")) else 0),
        ))
        if q:
            # 搜索时按相关度排：前缀命中 > 名字中间命中 > 拼音/首字母 > 别名/外文名。
            # sorted 是稳定排序，同档位里保持按阶数升序。
            out.sort(key=lambda it: self.search_index.rank(it[0], it[1], q))
        return out

    # ---- 悬停详情（鼠标停在卡片上弹的浮层）--------------------------------
    HOVER_DELAY = 500        # 鼠标停这么久才弹：挪一下鼠标就弹出来太吵，扫过整排还会一路闪

    def _hide_hover(self):
        self._hover_name = None
        if self._hover_timer is not None and self._hover_timer.isActive():
            self._hover_timer.stop()
        if getattr(self, "hover_card", None) is not None:
            self.hover_card.hide()

    def _hover_enter(self, name):
        if self._hover_timer is None:
            self._hover_timer = QtCore.QTimer(self)
            self._hover_timer.setSingleShot(True)
            self._hover_timer.timeout.connect(self._hover_show)
        self._hover_name = name
        self._hover_timer.start(self.HOVER_DELAY)

    def _hover_leave(self, name):
        # 仅当离开的是当前聚焦的卡片时才停表隐藏，避免跨卡移动时旧卡 leaveEvent 误杀新卡计时器
        if name != self._hover_name:
            return
        self._hide_hover()

    def _detail_title(self, name, kind):
        """标题行的两段：第一段名字，第二段"阶数 · 类型 · 职业 · 费用"。"""
        d = self.core.ops[name] if kind == "op" else self.core.weapons[name]
        bits = [TIER_NAMES.get(d.get("tier"), "")]
        if kind == "op":
            if d.get("type"):
                bits.append(d["type"])
            if d.get("prof"):
                bits.append(d["prof"])
        else:
            bits.append("装备")
        bits.append("%s 费" % d.get("price", 0))
        return name, "　".join(b for b in bits if b)

    def _skill_rows(self, name):
        """技能 + 天赋那几行。数据来自 op-skills.json（135/143 有；其余是特殊单位）。"""
        sk = self.skills.get(name) or {}
        if not sk:
            return []
        esc = _html.escape
        c_hdr = TOKENS["accent_cyan"]
        c_sec = TOKENS["text_secondary"]
        hdr_tpl = "<span style='color:%s;font-weight:700'>// %%s</span>" % c_hdr
        rows = []
        extra = []
        for key, label in (("branch", "分支"), ("trait", "特性")):
            v = (sk.get(key) or "").strip()
            if v:
                extra.append("%s %s" % (label, esc(v)))
        stats = []
        if sk.get("block"):
            stats.append("阻挡 " + esc(str(sk["block"])))
        if sk.get("aspd"):
            stats.append("攻速 " + esc(str(sk["aspd"])))
        if sk.get("cost"):
            stats.append("费用 " + esc(str(sk["cost"])))
        if stats:
            extra.append("　".join(stats))
        if extra:
            rows.append("<span style='color:%s'>资料</span> %s" % (c_sec, "　".join(extra)))

        skills = sk.get("skills") or []
        if skills:
            rows.append(hdr_tpl % "技能")
            for i, s in enumerate(skills, 1):
                head = "%d. %s" % (i, esc(s.get("n") or ""))
                meta_bits = []
                if s.get("t"):
                    meta_bits.append(esc(s["t"]))
                sp_merged = _merge_skill_7_m3(s.get("x7"), s.get("xm"))
                if sp_merged:
                    meta_bits.append(esc(sp_merged))
                if meta_bits:
                    head += "　<span style='color:%s'>%s</span>" % (c_sec, "　".join(meta_bits))
                rows.append(head)
                desc_merged = _merge_skill_7_m3(s.get("d7"), s.get("dm"))
                if desc_merged:
                    rows.append("　" + esc(desc_merged))

        for i, t in enumerate(sk.get("talents") or [], 1):
            if i == 1:
                rows.append(hdr_tpl % "天赋")
            line = "%d. %s" % (i, esc(t.get("n") or ""))
            rows.append(line)
            if t.get("e2"):
                rows.append("　" + esc(t["e2"]))
            elif t.get("e1"):
                rows.append("　" + esc(t["e1"]))
        return rows

    def _detail_body(self, name, kind):
        """详情正文：效果 / 精英效果 / 技能 / 天赋 / 装备说明（盟约标签放在 Footer）。

        注意转义：数据里的效果文案带 <…> 尖括号（比如 <危殆·中>转职…），
        直接塞进富文本会被当成标签吃掉，所以一律 _html.escape。
        """
        esc = _html.escape
        c_sec = TOKENS["text_secondary"]
        c_dim = TOKENS["text_dim"]
        d = self.core.ops[name] if kind == "op" else self.core.weapons[name]
        rows = []
        trait_rows = []
        for key, label in (("n", "效果"), ("e", "精英")):
            txt = (d.get(key) or "").strip()
            if txt:
                trait_rows.append("<span style='color:%s'>%s</span> %s"
                                  % (c_sec, label, esc(txt).replace("\n", "<br/>")))
        if trait_rows:
            rows.append("<span style='color:%s;font-weight:700'>// 特质</span>" % TOKENS["accent_cyan"])
            rows.extend(trait_rows)
        elif kind == "op" and d.get("diy"):
            rows.append("<span style='color:%s;font-weight:700'>// 自选编队规则</span>" % TOKENS["accent_amber"])
            rows.append(
                "<span style='color:%s'>无卫戍专属特质；统一按 <b>Ⅴ阶</b> 编队（精锐状态：精二Lv.60 / 技7 / 解锁 <b>Stg.1（1级模组）</b>）</span>"
                % c_sec
            )
            sk_mod = (self.skills.get(name) or {}).get("modules") or []
            if sk_mod:
                rows.append("<span style='color:%s;font-weight:700'>// 模组（Stg.1）</span>" % TOKENS["accent_cyan"])
                for m in sk_mod[:3]:
                    ph = m.get("lv1") or {}
                    m_hdr = "%s [%s]" % (esc(m.get("name") or ""), esc(m.get("code") or ""))
                    if ph.get("attrs"):
                        m_hdr += "　<span style='color:%s'>%s</span>" % (TOKENS["accent_amber"], esc(ph["attrs"]))
                    rows.append(m_hdr)
                    if ph.get("trait"):
                        rows.append("　" + esc(ph["trait"]).replace("\n", "<br/>　"))
                    for mt in (ph.get("talents") or ()):
                        tn = esc(mt.get("name") or "")
                        td = esc(mt.get("desc") or "").replace("\n", "<br/>　")
                        rows.append(("　[%s] %s" % (tn, td)) if tn else ("　" + td))
        if kind == "op":
            rows.extend(self._skill_rows(name))
        if kind == "wp":
            desc = (d.get("desc") or "").strip()
            if desc:
                rows.append("<span style='color:%s'>说明</span> %s" % (c_sec, esc(desc)))
        inner = "<br>".join(rows) or ("<span style='color:%s'>（暂无更多资料）</span>" % c_dim)
        return "<div style='line-height:145%%'>%s</div>" % inner

    def _detail_header_pacts(self, name, kind):
        """名字右侧的羁绊列表（统一配色，含编队中因变形同构体转职获得的额外羁绊）。"""
        if kind != "op":
            return []
        d = self.core.ops.get(name) or {}
        pacts = list(d.get("pacts") or [])
        eqs = (getattr(self, "op_equips", None) or {}).get(name) or []
        if eqs:
            for ep in self.core.extra_pacts_for_op(name, eqs, base_pacts=pacts):
                pacts.append("%s(转)" % ep)
        return pacts

    def _detail_footer(self, name, kind):
        """详情 Footer：触发/装备状态/合成信息 + 搜索别名（盟约已移至名字右侧）。"""
        d = self.core.ops[name] if kind == "op" else self.core.weapons[name]
        tags = []
        if kind == "op":
            eqs = (getattr(self, "op_equips", None) or {}).get(name) or []
            if eqs:
                tags.append({"text": "已装备: " + "、".join(eqs)})
            for w in (d.get("when") or []):
                tags.append({"text": "触发: " + w})
        else:
            tags.append({"text": "装备 · %d 费" % d.get("price", 0)})
            tp = self.core.transfer_pact_for_weapon(name)
            if tp:
                tags.append({"text": "同构体转职 → " + tp})
            if d.get("into"):
                tags.append({"text": "合成 → " + d["into"]})
        entry = self.search_index.entry(name) or {}
        alias = list(entry.get("alias") or []) + list(entry.get("en") or [])
        alias_text = ("别名：" + "、".join(alias)) if alias else ""
        return tags, alias_text

    def _hover_show(self):
        name = self._hover_name
        if not name:
            return
        kind = "op" if name in self.core.ops else "wp"
        d = self.core.ops[name] if kind == "op" else self.core.weapons[name]
        stem = d.get("head") if kind == "op" else d.get("icon")
        title, meta = self._detail_title(name, kind)
        header_pacts = self._detail_header_pacts(name, kind)
        tags, alias_text = self._detail_footer(name, kind)
        self.hover_card.show_for(
            title, meta, self._detail_body(name, kind),
            asset_pix(kind, stem), tier=d.get("tier", 1),
            header_pacts=header_pacts, footer_tags=tags, alias_text=alias_text,
        )

    def _rebuild_grid(self):
        """只有改筛选 / 改搜索才走这里；选中/取消绝不重建。"""
        # 控件被 hide() 或重排时 Qt 不会补发 leaveEvent，浮层会一直挂在那儿显示上一个干员
        self._hide_hover()

        items = self._visible_items()
        new_order = [name for name, _ in items]
        new_names = set(new_order)
        prev_tiles = self._tiles
        n = len(items)

        # 结果顺序与当前完全一致时（例如重复点击当前视图按钮），跳过布局重排
        if new_order != self._tile_order or not self._tile_pool:
            # 批量冻结布局与重绘：避免循环里逐个 addWidget/show 触发 200+ 次增量重排与脏区合并
            self.grid_box.setUpdatesEnabled(False)
            self.grid.setEnabled(False)
            try:
                while self.grid.count():
                    self.grid.takeAt(0)
                # 差量隐藏：只隐藏上一轮显示、但本轮被筛掉的卡片（防止停在旧坐标继续画形成残影）
                for name, t in prev_tiles.items():
                    if name not in new_names:
                        t.hide()
                self._tiles = {}
                self._tile_order = []
                for name, kind in items:
                    data = self.core.ops[name] if kind == "op" else self.core.weapons[name]
                    t = self._tile_pool.get(name)
                    if t is None:
                        stem = data.get("head") if kind == "op" else data.get("icon")
                        pacts = data.get("pacts") if kind == "op" else []
                        pact_icons = [self._pact_icon({"id": self._pact_id.get(pn, "")}) for pn in pacts]
                        t = CardTile(name, kind, data.get("tier", 1), data.get("price", 0),
                                     asset_pix(kind, stem), pact_icons=pact_icons, pacts=pacts,
                                     compact=False, diy=bool(data.get("diy")), parent=self.grid_box)
                        # 详情交给自绘浮层（系统 tooltip 延迟大、不会换行、会自己消失）
                        t.entered.connect(self._hover_enter)
                        t.left.connect(self._hover_leave)
                        t.clicked.connect(self.toggle_name)
                        t.highlight_toggled.connect(self.toggle_highlight)
                        self._tile_pool[name] = t
                    self.grid.addWidget(t)
                    if name not in prev_tiles or t.isHidden():
                        t.show()
                    self._tiles[name] = t
                    self._tile_order.append(name)
            finally:
                self.grid.setEnabled(True)
                self.grid.activate()
                try:
                    self.grid_box.sync_height()
                except Exception:
                    pass
                self.grid_box.setUpdatesEnabled(True)

        if n == 0 and self.query:
            self.empty.setText("没有匹配「%s」的卡片\n（支持拼音、首字母、别名，例如 se / shier / surtr / 42）"
                               % self.query)
        elif n == 0 and self.f_pacts and self.view != "wp":
            picks = "」「" .join(sorted(self.f_pacts))
            self.empty.setText("没有干员同时带「%s」%s\n（盟约是多选取交集，减少勾选可放宽）"
                               % (picks, "，且阶数/搜索也满足" if (self.f_tiers or self.query) else ""))
        else:
            self.empty.setText("没有符合条件的卡片")
        self.empty.setVisible(n == 0)
        hint = " · 已选盟约，不含装备" if (self.f_pacts and self.view == "all") else ""
        self.lbl_result.setText("共 %d 张%s" % (n, hint))
        self._sync_card_selection()

    def _relayout_grid(self):
        """窗口宽度变了：FlowLayout 自己会重新折行，这里只需要把容器高度同步过去。"""
        self._relayout_pending = False
        self._sync_flows()

    def _refresh_brand_title(self):
        cl = is_closure()
        ur = is_ursus()
        mode = self._topbar_brand_mode or "full"
        if getattr(self, "_brand_tag", None) is not None:
            self._brand_tag.setText("CLOSURE // OS" if cl else ("УРСУС" if ur else "RHODES // PRTS"))
            self._brand_tag.setVisible(mode != "minimal")
        if getattr(self, "_brand_title", None) is not None:
            if cl:
                title_col, sub_col, sub_txt = TOKENS["text_bright"], TOKENS["win_ink"], "  CLOSURE EDITION"
            elif ur:
                title_col, sub_col, sub_txt = TOKENS["cream"], TOKENS["text_secondary"], "  URSUS UNION"
            else:
                title_col, sub_col, sub_txt = TOKENS["text_bright"], TOKENS["accent_cyan"], "  STRONGHOLD TERMINAL"
            if mode == "full":
                self._brand_title.setText(
                    "<span style='color:%s;font-size:%dpx;font-weight:700;%s'>卫戍助手</span>"
                    "<span style='color:%s;font-size:%dpx;font-weight:600;letter-spacing:1.2px;%s'>%s</span>"
                    % (title_col, font_px(20), "font-style:italic;" if ur else "", sub_col,
                       font_px(12), "font-style:italic;" if ur else "", sub_txt)
                )
            else:
                self._brand_title.setText(
                    "<span style='color:%s;font-size:%dpx;font-weight:700;%s'>卫戍助手</span>"
                    % (title_col, font_px(20), "font-style:italic;" if ur else "")
                )

    def set_filter_collapsed(self, collapsed):
        """向左收起 / 展开配队页左侧筛选栏（默认展开，不会默认收起）。"""
        on = bool(collapsed)
        if self._left_collapsed == on:
            return
        self._left_collapsed = on
        if getattr(self, "_left_panel", None) is not None:
            self._left_panel.setVisible(not on)
        if getattr(self, "_left_rail", None) is not None:
            self._left_rail.setVisible(on)
        self._update_responsive_layout()
        QtCore.QTimer.singleShot(0, self._relayout_grid)

    def set_squad_collapsed(self, collapsed):
        """向右收起 / 展开右侧编队栏（默认展开，不会默认收起；主工作区已收起时禁止同时收起编队）。"""
        on = bool(collapsed)
        if on and self._ws_collapsed:
            return
        if self._right_collapsed == on:
            return
        self._right_collapsed = on
        if getattr(self, "right_panel", None) is not None:
            self.right_panel.setVisible(not on)
        if getattr(self, "_right_rail", None) is not None:
            self._right_rail.setVisible(on)
        self._update_responsive_layout()
        QtCore.QTimer.singleShot(0, self._relayout_grid)
        enc = getattr(self, "enc_panel", None)
        if enc is not None and getattr(self, "active_tab", "roster") == "encyclopedia":
            enc.sync_after_layout_change()

    def _set_right_wide_mode(self, wide):
        """迷你编队窗口手动拉宽（>=720px）时切换为左编队右盟约双栏，防止卡片与盟约条被无限拉长。"""
        wide = bool(wide)
        if wide == getattr(self, "_roster_wide_mode", False):
            return
        self._roster_wide_mode = wide
        rlay = getattr(self, "_right_lay", None)
        psec = getattr(self, "_pact_sec", None)
        if rlay is None:
            return
        if wide:
            rlay.setDirection(QtWidgets.QBoxLayout.LeftToRight)
            rlay.setStretch(0, 16)
            rlay.setStretch(1, 9)
            if psec is not None:
                psec.setMinimumWidth(260)
                psec.setMaximumWidth(380)
        else:
            rlay.setDirection(QtWidgets.QBoxLayout.TopToBottom)
            rlay.setStretch(0, 3)
            rlay.setStretch(1, 2)
            if psec is not None:
                psec.setMinimumWidth(0)
                psec.setMaximumWidth(16777215)

    def _roster_avail_width(self):
        """计算编队网格视口的稳定可用宽度（统一预留 6px 垂直滚动条槽位，消除滚动条显隐引起的宽度抖动）。"""
        sc1 = getattr(self, "_roster_scroll", None)
        if sc1 is not None and sc1.isVisible() and sc1.width() >= 180:
            w_sc = sc1.width() - (sc1.frameWidth() * 2) - 8
            vp_w = sc1.viewport().width()
            if vp_w >= 180:
                w_sc = min(w_sc, vp_w - 2)
            return max(160, int(w_sc))
        if getattr(self, "_ws_collapsed", False):
            rw = max(290, int(self.width()) - CollapsedSideRail.RAIL_W - 36)
            if getattr(self, "_roster_wide_mode", False):
                pw = min(380, max(260, int(rw * 0.36)))
                return max(160, rw - pw - SPACE - 34)
            return max(160, rw - 34)
        return max(160, int(self._bp_right_w or RIGHT_W) - 34)

    def _sync_empty_slots(self, cols, cw, ch):
        """仅按列数增量增删末尾空槽，绝不触碰或重建已有的编队干员卡片（消除列数切换时的闪烁）。"""
        n_cards = len(self._roster_card_widgets)
        slots_total = max(cols * 2, ((n_cards + cols - 1) // cols) * cols if n_cards else cols * 2)
        want_empty = max(0, slots_total - n_cards)
        while len(self._roster_empty_widgets) > want_empty:
            es = self._roster_empty_widgets.pop()
            self.roster_box.remove_widget_item(es)
            es.hide()
            es.deleteLater()
        while len(self._roster_empty_widgets) < want_empty:
            idx = n_cards + len(self._roster_empty_widgets)
            es = EmptySquadSlot(idx, parent=self._roster_host)
            es.set_slot_size(cw, ch, resize_now=False)
            es.clicked.connect(self._focus_roster_search)
            es.card_dropped.connect(self._on_empty_slot_dropped)
            self.roster_box.addWidget(es)
            es.show()
            self._roster_empty_widgets.append(es)

    def _apply_roster_flow_geometry(self, avail_w, cols, cw, ch):
        host = getattr(self, "_roster_host", None)
        sc1 = getattr(self, "_roster_scroll", None)
        if host is None:
            return
        self.roster_box.set_metrics(cols, cw, ch)
        tot_h = max(ch, self.roster_box.total_height())
        if host.minimumHeight() != tot_h or host.maximumHeight() != tot_h:
            host.setMinimumHeight(tot_h)
            host.setMaximumHeight(tot_h)
        vp_w = sc1.viewport().width() if (sc1 is not None and sc1.viewport().width() >= 160) else avail_w
        lay_w = max(avail_w, vp_w)
        self.roster_box.relayout_now(QtCore.QRect(0, 0, lay_w, tot_h))

    def _sync_roster_grid_layout(self, force_refresh=False):
        """按当前编队区真实宽度原地重排所有槽位坐标与尺寸：列数变化（3↔4↔5↔6↔7）全程复用原卡片，零闪烁。"""
        if getattr(self, "_roster_relayout_busy", False) or getattr(self, "roster_box", None) is None:
            return
        if force_refresh:
            self._refresh_roster()
            return
        self._roster_relayout_busy = True
        try:
            avail_w = self._roster_avail_width()
            cols, cw, ch = compute_squad_grid_metrics(avail_w, gap=6)
            if getattr(self, "_lbl_form_hdr", None) is not None:
                self._lbl_form_hdr.setText("FORMATION // 编队槽位" if avail_w >= 310 else "编队槽位")
            sc1 = getattr(self, "_roster_scroll", None)
            vp = sc1.viewport() if sc1 is not None else None
            host = getattr(self, "_roster_host", None)
            if vp is not None:
                vp.setUpdatesEnabled(False)
            if host is not None:
                host.setUpdatesEnabled(False)
            try:
                self.roster_box.setEnabled(False)
                self._roster_cols = cols
                self._roster_card_w = cw
                self._roster_card_h = ch
                self._sync_empty_slots(cols, cw, ch)
                self.roster_box.setEnabled(True)
                self._apply_roster_flow_geometry(avail_w, cols, cw, ch)
            finally:
                self.roster_box.setEnabled(True)
                if host is not None:
                    host.setUpdatesEnabled(True)
                if vp is not None:
                    vp.setUpdatesEnabled(True)
        finally:
            self._roster_relayout_busy = False

    def set_workspace_collapsed(self, collapsed, keep_maximized=False):
        """向左收起 / 展开主工作区（配队 / 敌情预测 / 图鉴）：收起后自动缩窄为迷你编队窗口，展开恢复原宽。"""
        on = bool(collapsed)
        if self._ws_collapsed == on:
            return
        self._hide_hover()
        obs = getattr(self, "obs_panel", None)
        if obs is not None:
            obs._hide_all_hovers()

        scr = None
        try:
            scr = QtWidgets.QApplication.screenAt(self.frameGeometry().center()) or QtWidgets.QApplication.primaryScreen()
        except Exception:
            scr = None
        avail = scr.availableGeometry() if scr is not None else QtCore.QRect(0, 0, 1920, 1080)

        self._ws_toggling = True
        try:
            if on:
                self._ws_was_max = bool(self.isMaximized())
                ng = self.normalGeometry() if self._ws_was_max else self.geometry()
                self._ws_saved_geom = (ng.x(), ng.y(), ng.width(), ng.height())
                if self._ws_was_max:
                    self.showNormal()
                if self._right_collapsed:
                    self.set_squad_collapsed(False)
                self._ws_collapsed = True
                if getattr(self, "_workspace_stack", None) is not None:
                    self._workspace_stack.hide()
                if getattr(self, "_ws_tabs_box", None) is not None:
                    self._ws_tabs_box.hide()
                if getattr(self, "btn_collapse_right", None) is not None:
                    self.btn_collapse_right.hide()
                if getattr(self, "_ws_rail", None) is not None:
                    self._ws_rail.show()
                if getattr(self, "right_panel", None) is not None:
                    self.right_panel.setMinimumWidth(290)
                    self.right_panel.setMaximumWidth(16777215)
                self._body_lay.setStretch(1, 0)
                self._body_lay.setStretch(2, 1)
                dock_w = max(436, min(492, int(self._bp_right_w or 392) + CollapsedSideRail.RAIL_W + 38))
                old_x, old_y, old_w, old_h = self._ws_saved_geom
                nx = max(avail.left(), min(avail.right() - dock_w + 1, old_x + old_w - dock_w))
                ny = max(avail.top(), min(avail.bottom() - 200, old_y))
                self.setMinimumWidth(350)
                self.setGeometry(nx, ny, dock_w, old_h)
                self._update_responsive_layout()
                QtCore.QTimer.singleShot(0, self._sync_roster_grid_layout)
            else:
                self._ws_collapsed = False
                self._set_right_wide_mode(False)
                if getattr(self, "_ws_rail", None) is not None:
                    self._ws_rail.hide()
                if getattr(self, "_workspace_stack", None) is not None:
                    self._workspace_stack.show()
                if getattr(self, "_ws_tabs_box", None) is not None:
                    self._ws_tabs_box.show()
                if getattr(self, "btn_collapse_right", None) is not None:
                    self.btn_collapse_right.show()
                self._body_lay.setStretch(1, 1)
                self._body_lay.setStretch(2, 0)
                self._bp_right_w = None
                if keep_maximized:
                    # Windows 下若窗宽尚在最大化过渡中 (<640)，避免立刻 setMinimumWidth 触发 resize 冲掉最大化尺寸
                    if self.width() >= 640:
                        self.setMinimumWidth(640)
                    else:
                        QtCore.QTimer.singleShot(
                            80, lambda: (not self._ws_collapsed) and self.setMinimumWidth(640)
                        )
                    if not self.isMaximized():
                        self.showMaximized()
                elif self._ws_was_max:
                    self.setMinimumWidth(640)
                    self.showMaximized()
                elif self._ws_saved_geom is not None:
                    self.setMinimumWidth(640)
                    _ox, _oy, ow, _oh = self._ws_saved_geom
                    cur_g = self.geometry()
                    nx = max(avail.left(), min(avail.right() - ow + 1, cur_g.x() + cur_g.width() - ow))
                    ny = max(avail.top(), min(avail.bottom() - 200, cur_g.y()))
                    self.setGeometry(nx, ny, max(640, ow), cur_g.height())
                else:
                    self.setMinimumWidth(640)
                self._update_responsive_layout()
                QtCore.QTimer.singleShot(0, self._relayout_grid)
                QtCore.QTimer.singleShot(0, self._sync_roster_grid_layout)
                enc = getattr(self, "enc_panel", None)
                if enc is not None and getattr(self, "active_tab", "roster") == "encyclopedia":
                    enc.sync_after_layout_change()
        finally:
            self._ws_toggling = False

    def _update_responsive_layout(self):
        """始终保持左右并排布局（不再窄屏纵向堆叠压扁中间网格），并按窗宽/收起态自适应栏宽与顶栏品牌展示。"""
        w = max(self.width(), 1)
        if getattr(self, "_ws_collapsed", False):
            brand_mode = "minimal"
            if brand_mode != self._topbar_brand_mode:
                self._topbar_brand_mode = brand_mode
                self._refresh_brand_title()
            if getattr(self, "right_panel", None) is not None:
                rw = self.right_panel.width()
                if rw < 200:
                    rw = max(290, w - CollapsedSideRail.RAIL_W - 36)
                self._set_right_wide_mode(rw >= 720)
                self._sync_roster_grid_layout()
            if getattr(self, "_lbl_upd_notice", None) is not None and getattr(self, "_upd_notice_box", None) is not None:
                if self._upd_notice_box.isVisible():
                    self._lbl_upd_notice.setVisible(False)
            return

        self._set_right_wide_mode(False)
        brand_mode = "full" if w >= 920 else ("no_sub" if w >= 720 else "minimal")
        if brand_mode != self._topbar_brand_mode:
            self._topbar_brand_mode = brand_mode
            self._refresh_brand_title()
            self._sync_update_ui()

        if w >= 1400:
            left_w = LEFT_W
            right_w = RIGHT_W
        elif w >= 1140:
            left_w = 244
            right_w = 392
        elif w >= 940:
            left_w = 228
            right_w = 360
        else:
            left_w = 236 if self._right_collapsed else 204
            if self._left_collapsed or getattr(self, "active_tab", "roster") != "roster":
                right_w = 352 if w >= 760 else 316
            else:
                right_w = 316

        if getattr(self, "_left_panel", None) is not None and left_w != self._bp_left_w:
            self._bp_left_w = left_w
            self._left_panel.setFixedWidth(left_w)
            if getattr(self, "_hdr_filters", None) is not None:
                self._hdr_filters.lbl_en.setVisible(left_w >= 228)
            if getattr(self, "enc_panel", None) is not None:
                self.enc_panel.set_filter_width(left_w)

        if getattr(self, "right_panel", None) is not None and right_w != self._bp_right_w:
            self._bp_right_w = right_w
            self.right_panel.setFixedWidth(right_w)
            self._sync_roster_grid_layout()

        if getattr(self, "_hdr_grid", None) is not None:
            eff_l = CollapsedSideRail.RAIL_W if self._left_collapsed else int(self._bp_left_w or left_w)
            eff_r = CollapsedSideRail.RAIL_W if self._right_collapsed else int(self._bp_right_w or right_w)
            est_c = w - eff_l - eff_r - 48
            self._hdr_grid.lbl_en.setVisible(est_c >= 310)
        if getattr(self, "_lbl_upd_notice", None) is not None and getattr(self, "_upd_notice_box", None) is not None:
            if self._upd_notice_box.isVisible():
                self._lbl_upd_notice.setVisible(w >= 860)

    def resizeEvent(self, e):
        if (
            getattr(self, "_ws_collapsed", False)
            and not getattr(self, "_ws_toggling", False)
            and self.isMaximized()
            and self.width() >= 640
        ):
            self._expand_workspace_on_maximize()
        self._update_responsive_layout()
        super().resizeEvent(e)
        if not self._relayout_pending:
            self._relayout_pending = True
            QtCore.QTimer.singleShot(60, self._relayout_grid)

    # ---- 选中 --------------------------------------------------------------
    def _sync_card_selection(self):
        sel_set = set(self.sel_ops) | set(self.sel_wp)
        muted = self.muted
        banned = self.banned_ops
        for name, tile in self._tiles.items():
            sel = name in sel_set
            tile.set_selected(sel)
            tile.set_banned(name in banned)
            if sel:
                tile.set_highlighted(name not in muted)

    def _sync_order_invariants(self):
        """保持 squad_order 与 sel_ops / sel_wp 集合一致，并清理已移出干员的装备表。"""
        op_set = set(self.sel_ops)
        wp_set = set(self.sel_wp)
        keep = op_set | wp_set
        new_order = [n for n in self.squad_order if n in keep]
        seen = set(new_order)
        for n in self.sel_ops + self.sel_wp:
            if n not in seen:
                new_order.append(n)
                seen.add(n)
        self.squad_order = new_order
        clean_eq = {}
        for op_n, wlist in (self.op_equips or {}).items():
            if op_n not in op_set:
                continue
            ws = [w for w in (wlist or ()) if w in self.core.weapons]
            lim = self.core.max_equip_slots(op_n)
            if lim is not None:
                ws = ws[:lim]
            if ws:
                clean_eq[op_n] = ws
        self.op_equips = clean_eq

    def toggle_name(self, name):
        if name in self.sel_ops:
            self.sel_ops.remove(name)
            self.squad_order = [n for n in self.squad_order if n != name]
            self.op_equips.pop(name, None)
        elif name in self.sel_wp:
            self.sel_wp.remove(name)
            self.squad_order = [n for n in self.squad_order if n != name]
        else:
            if name in self.core.ops:
                self.sel_ops.append(name)
                if name not in self.squad_order:
                    self.squad_order.append(name)
            elif name in self.core.weapons:
                self.sel_wp.append(name)
                if name not in self.squad_order:
                    self.squad_order.append(name)
            else:
                return
        self._on_selection_changed()

    def select_ops(self, names):
        for n in (names or []):
            if n in self.core.ops and n not in self.sel_ops:
                self.sel_ops.append(n)
                if n not in self.squad_order:
                    self.squad_order.append(n)
        self._on_selection_changed()

    def select_weapons(self, names):
        for n in (names or []):
            if n in self.core.weapons and n not in self.sel_wp:
                self.sel_wp.append(n)
                if n not in self.squad_order:
                    self.squad_order.append(n)
        self._on_selection_changed()

    def clear_all(self):
        self.sel_ops = []
        self.sel_wp = []
        self.squad_order = []
        self.op_equips = {}
        self._on_selection_changed()

    def _on_selection_changed(self):
        self._sync_order_invariants()
        # 静音表与关键标记只对"还在阵容里"的名字有意义：从阵容里去掉的人顺手剪掉
        keep = set(self.sel_ops) | set(self.sel_wp)
        self.muted &= keep
        self.keys &= keep
        self._refresh_roster()
        self._sync_pacts()
        self._sync_card_selection()
        if getattr(self, "enc_panel", None) is not None:
            self.enc_panel.sync_squad_buttons()
        self._sync_pool()
        self._mark_dirty()

    def _sync_pool(self):
        """高亮池 = 阵容成员（含干员已穿戴装备）- 临时关闭高亮 - 本局被禁干员。"""
        equipped_wps = {w for ws in (self.op_equips or {}).values() for w in ws if w in self.core.weapons}
        all_wps = list(dict.fromkeys(list(self.sel_wp) + sorted(equipped_wps)))
        active_pool = (self.core.pool_display(self.sel_ops, all_wps) - set(self.muted)) - set(self.banned_ops)
        active_keys = active_pool & set(self.keys)
        self.worker.pool = set(active_pool)
        self.worker.key_pool = set(active_keys)
        self.overlay.set_pool(active_pool, active_keys)

    # ---- 编队自由排序 & 干员穿戴装备（含变形同构体转职）-----------------------
    def reorder_squad_item(self, drag_name, drag_kind, source, target_name=None, insert_after=False):
        """把编队内（或图鉴中）的干员/装备拖到指定位置，支持干员与装备完全自由混排。"""
        if drag_kind == "op":
            if drag_name not in self.core.ops:
                return
            if drag_name not in self.sel_ops:
                self.sel_ops.append(drag_name)
        elif drag_kind == "wp":
            if drag_name not in self.core.weapons:
                return
            if drag_name not in self.sel_wp:
                self.sel_wp.append(drag_name)
        else:
            return

        self._sync_order_invariants()
        order = [n for n in self.squad_order if n != drag_name]
        if target_name and target_name in order:
            idx = order.index(target_name)
            if insert_after:
                idx += 1
            order.insert(idx, drag_name)
        else:
            order.append(drag_name)
        self.squad_order = order
        self.sel_ops = [n for n in order if n in self.core.ops]
        self.sel_wp = [n for n in order if n in self.core.weapons]
        self._on_selection_changed()

    def _on_empty_slot_dropped(self, drag_name, drag_kind, source):
        self.reorder_squad_item(drag_name, drag_kind, source, target_name=None, insert_after=True)

    def equip_weapon_on_op(self, op_name, wp_name):
        """给编队中的干员穿戴装备（除「暴躁铁皮」外最多 2 件），自动联动变形同构体转职与盟约进度。"""
        if op_name not in self.sel_ops or wp_name not in self.core.weapons:
            return False
        cur = list(self.op_equips.get(op_name) or [])
        lim = self.core.max_equip_slots(op_name)
        if lim is not None and len(cur) >= lim:
            self._status_msg("「%s」最多同时装备 %d 件装备（右键该干员可卸下）" % (op_name, lim))
            return False
        cur.append(wp_name)
        self.op_equips[op_name] = cur
        self._on_selection_changed()
        extra = self.core.extra_pacts_for_op(op_name, cur, base_pacts=(self.core.ops[op_name].get("pacts") or ()))
        if extra:
            Worker._diag("ui: 「%s」穿戴「%s」（同构体转职：%s）" % (op_name, wp_name, "、".join(extra)))
        else:
            Worker._diag("ui: 「%s」穿戴「%s」" % (op_name, wp_name))
        return True

    def unequip_weapon_on_op(self, op_name, idx):
        cur = list(self.op_equips.get(op_name) or [])
        if not (0 <= idx < len(cur)):
            return False
        cur.pop(idx)
        if cur:
            self.op_equips[op_name] = cur
        else:
            self.op_equips.pop(op_name, None)
        self._on_selection_changed()
        return True

    def clear_op_equips(self, op_name):
        if op_name in self.op_equips:
            self.op_equips.pop(op_name, None)
            self._on_selection_changed()

    def _on_equip_dropped(self, wp_name, op_name, _source):
        self.equip_weapon_on_op(op_name, wp_name)

    def _open_op_equip_menu(self, op_name, global_pos):
        """右键编队干员：查看/卸下已穿戴装备、快捷穿戴转职装或任意 1~6 阶装备。"""
        if op_name not in self.sel_ops:
            return
        cur = list(self.op_equips.get(op_name) or [])
        lim = self.core.max_equip_slots(op_name)
        full = (lim is not None and len(cur) >= lim)
        cap_txt = ("%d/%d" % (len(cur), lim)) if lim is not None else ("%d/不限" % len(cur))

        menu = QtWidgets.QMenu(self)
        menu.setStyleSheet(build_stylesheet())

        hdr = menu.addAction("%s · 装备 (%s)" % (op_name, cap_txt))
        hdr.setEnabled(False)
        base_pacts = list((self.core.ops.get(op_name) or {}).get("pacts") or [])
        extra_pacts = self.core.extra_pacts_for_op(op_name, cur, base_pacts=base_pacts)
        if extra_pacts:
            tr_act = menu.addAction("同构体转职：%s" % "、".join(extra_pacts))
            tr_act.setEnabled(False)

        if cur:
            menu.addSeparator()
            for idx, wn in enumerate(cur):
                wmeta = self.core.weapons.get(wn) or {}
                ico = QtGui.QIcon(asset_pix("wp", wmeta.get("icon")))
                tp = self.core.transfer_pact_for_weapon(wn)
                lbl = "卸下「%s」%s" % (wn, ("（%s）" % tp) if tp else "")
                act = menu.addAction(ico, lbl)
                act.triggered.connect(lambda _=False, op=op_name, i=idx: self.unequip_weapon_on_op(op, i))
            if len(cur) > 1:
                act_clr = menu.addAction("清空全部装备")
                act_clr.triggered.connect(lambda _=False, op=op_name: self.clear_op_equips(op))

        menu.addSeparator()
        if full:
            tip_full = menu.addAction("装备槽已满（先卸下一件后再穿戴）")
            tip_full.setEnabled(False)

        def _add_wp_action(parent_menu, wn, suffix=""):
            wmeta = self.core.weapons.get(wn) or {}
            ico = QtGui.QIcon(asset_pix("wp", wmeta.get("icon")))
            act = parent_menu.addAction(ico, wn + suffix)
            act.setEnabled(not full)
            act.triggered.connect(lambda _=False, op=op_name, w=wn: self.equip_weapon_on_op(op, w))

        # 1) 编队内已有装备快捷入口
        if self.sel_wp:
            sub_sq = menu.addMenu("穿戴编队内装备")
            sub_sq.setStyleSheet(build_stylesheet())
            for wn in self.sel_wp:
                tp = self.core.transfer_pact_for_weapon(wn)
                _add_wp_action(sub_sq, wn, (" → %s" % tp) if tp else "")

        # 2) 变形同构体 + 全部转职装备快捷入口
        if self.core.TRANSFORM_ITEM in self.core.weapons:
            _add_wp_action(menu, self.core.TRANSFORM_ITEM, "（配合转职装备）")
        sub_tr = menu.addMenu("穿戴转职装备（配合变形同构体）")
        sub_tr.setStyleSheet(build_stylesheet())
        for w in self.core.data.get("weapons", []):
            wn = w["name"]
            tp = self.core.transfer_pact_for_weapon(wn)
            if tp:
                _add_wp_action(sub_tr, wn, " → %s" % tp)

        # 3) 全部装备（按阶数 1~6 分组）
        sub_all = menu.addMenu("穿戴全部装备")
        sub_all.setStyleSheet(build_stylesheet())
        by_tier = {}
        for w in self.core.data.get("weapons", []):
            by_tier.setdefault(int(w.get("tier") or 1), []).append(w["name"])
        for t in sorted(by_tier):
            tm = sub_all.addMenu("%s（%d 件）" % (TIER_NAMES.get(t, "%d阶" % t), len(by_tier[t])))
            tm.setStyleSheet(build_stylesheet())
            for wn in by_tier[t]:
                tp = self.core.transfer_pact_for_weapon(wn)
                _add_wp_action(tm, wn, (" → %s" % tp) if tp else "")

        menu.exec_(global_pos)

    # ---- 单个 / 全部 高亮开关与两档优先级（都不影响阵容本身）----------------
    def highlight_on(self, name):
        return name in (set(self.sel_ops) | set(self.sel_wp)) and name not in self.muted

    def is_key(self, name):
        return name in self.keys and name in (set(self.sel_ops) | set(self.sel_wp))

    def toggle_key(self, name):
        if name not in (set(self.sel_ops) | set(self.sel_wp)):
            return
        if name in self.keys:
            self.keys.discard(name)
            Worker._diag("ui: 已将「%s」切换为追踪高亮" % name)
        else:
            self.keys.add(name)
            Worker._diag("ui: 已将「%s」设为关键高亮" % name)
        self._on_selection_changed()

    def toggle_highlight(self, name):
        if not self.highlight_on(name):
            self.muted.discard(name)
        else:
            self.muted.add(name)
        self._on_selection_changed()
        Worker._diag("ui: 已%s「%s」的高亮" % ("关闭" if name in self.muted else "开启", name))

    def mute_all(self):
        """全暗：阵容里的干员全部关掉高亮。想只高亮个别干员时，先全暗再逐个点亮。"""
        names = set(self.sel_ops) | set(self.sel_wp)
        if not names:
            return
        new = names - set(self.muted)
        if not new:
            return
        self.muted |= names
        self._on_selection_changed()
        Worker._diag("ui: 已关掉全部 %d 个的高亮" % len(names))

    def unmute_all(self):
        """全亮：把这一局临时关掉的高亮一次性恢复（下一把开局点一下就行）。"""
        if not self.muted:
            return
        cnt = len(self.muted)
        self.muted.clear()
        self._on_selection_changed()
        Worker._diag("ui: 已恢复 %d 个的高亮" % cnt)

    def _roster_item(self, name, kind):
        data = self.core.ops[name] if kind == "op" else self.core.weapons[name]
        stem = data.get("head") if kind == "op" else data.get("icon")
        pacts = data.get("pacts") if kind == "op" else []
        pact_icons = [self._pact_icon({"id": self._pact_id.get(pn, "")}) for pn in pacts]
        card = CardTile(
            name, kind, data.get("tier", 1), data.get("price", 0),
            asset_pix(kind, stem), pact_icons=pact_icons, pacts=pacts,
            compact=True, diy=bool(data.get("diy")),
        )
        card.set_selected(True)
        card.set_highlighted(self.highlight_on(name))
        card.set_key(name in self.keys)
        card.set_banned(name in self.banned_ops)
        if kind == "op":
            eq_names = list((self.op_equips or {}).get(name) or ())
            has_tf = self.core.TRANSFORM_ITEM in eq_names
            extra_set = set(self.core.extra_pacts_for_op(name, eq_names, base_pacts=pacts))
            eq_items = []
            for wn in eq_names:
                wmeta = self.core.weapons.get(wn) or {}
                wpm = asset_pix("wp", wmeta.get("icon"))
                tp = self.core.transfer_pact_for_weapon(wn)
                is_tr = bool(has_tf and (wn == self.core.TRANSFORM_ITEM or (tp and tp in extra_set)))
                eq_items.append((wn, wpm, is_tr))
            card.set_equips(eq_items)
            card.context_menu_requested.connect(self._open_op_equip_menu)
            card.equip_dropped.connect(self._on_equip_dropped)
        card.reorder_dropped.connect(self.reorder_squad_item)
        card.highlight_toggled.connect(self.toggle_highlight)
        card.priority_toggled.connect(self.toggle_key)
        card.removed.connect(self.toggle_name)
        card.entered.connect(self._hover_enter)
        card.left.connect(self._hover_leave)
        return card

    def roster_tiles(self):
        """Return currently displayed compact CardTile widgets in the right squad grid."""
        out = []
        for i in range(self.roster_box.count()):
            w = self.roster_box.itemAt(i).widget()
            if isinstance(w, CardTile):
                out.append(w)
        return out

    def _refresh_roster(self):
        self._hide_hover()
        self._sync_order_invariants()
        avail_w = self._roster_avail_width()
        cols, cw, ch = compute_squad_grid_metrics(avail_w, gap=6)
        self._roster_cols = cols
        self._roster_card_w = cw
        self._roster_card_h = ch
        if getattr(self, "_lbl_form_hdr", None) is not None:
            self._lbl_form_hdr.setText("FORMATION // 编队槽位" if avail_w >= 310 else "编队槽位")
        sc1 = getattr(self, "_roster_scroll", None)
        vp = sc1.viewport() if sc1 is not None else None
        host = getattr(self, "_roster_host", None)
        if vp is not None:
            vp.setUpdatesEnabled(False)
        if host is not None:
            host.setUpdatesEnabled(False)
        try:
            self.roster_box.setEnabled(False)
            _clear_layout(self.roster_box)
            self._roster_card_widgets = []
            self._roster_empty_widgets = []
            items = [(n, "op" if n in self.core.ops else "wp") for n in self.squad_order]
            total_cost = 0
            for _idx, (name, kind) in enumerate(items):
                d = (self.core.ops if kind == "op" else self.core.weapons).get(name) or {}
                total_cost += int(d.get("price") or 0)
                c = self._roster_item(name, kind)
                c.set_slot_size(cw, ch, resize_now=False)
                self.roster_box.addWidget(c)
                c.show()
                self._roster_card_widgets.append(c)
            self._sync_empty_slots(cols, cw, ch)
            self.roster_box.setEnabled(True)
            self._apply_roster_flow_geometry(avail_w, cols, cw, ch)
        finally:
            self.roster_box.setEnabled(True)
            if host is not None:
                host.setUpdatesEnabled(True)
            if vp is not None:
                vp.setUpdatesEnabled(True)
        if getattr(self, "_kpi_ops", None) is not None:
            self._kpi_ops.setText(str(len(self.sel_ops)))
            self._kpi_wp.setText(str(len(self.sel_wp)))
            self._kpi_cost.setText(str(total_cost))
        if getattr(self, "_right_rail", None) is not None:
            cnt = len(self.squad_order)
            self._right_rail.set_badge_text(str(cnt) if cnt > 0 else "")
            sq_name = ""
            if 0 <= int(getattr(self, "cur_squad", 0)) < len(getattr(self, "squads", ())):
                sq_name = str(self.squads[self.cur_squad].get("name") or "")
            tip = "点击展开右侧编队栏" + (("（当前：%s · %d 项）" % (sq_name, cnt)) if sq_name else "")
            self._right_rail.setToolTip(tip)

    def pact_rows(self):
        return [
            (p["name"], p["count"], p["need"], p["active"])
            for p in self.core.compute_pacts(self.sel_ops, op_equips=self.op_equips)
        ]

    def _sync_pacts(self):
        host = self.pact_box.parentWidget()
        if host is not None:
            host.setUpdatesEnabled(False)
        try:
            _clear_layout(self.pact_box)
            full_rows = self.core.compute_pacts(self.sel_ops, op_equips=self.op_equips)
            self._rows_cache = [(p["name"], p["count"], p["need"], p["active"]) for p in full_rows]
            act = 0
            for p in full_rows:
                name, count, need, active = p["name"], p["count"], p["need"], p["active"]
                if active:
                    act += 1
                is_core = self._pact_is_core.get(name, False)
                ip = self._pact_icon({"id": self._pact_id.get(name, "")})
                btag = "调和+1" if p.get("harmony_bonus") else ("核心+1" if p.get("harmony_source") else "")
                w = PactProgressWidget(name, count, need, active=active, core=is_core,
                                       icon_path=ip, bonus_tag=btag)
                tip_parts = ["%s · %d/%d" % (name, count, need)]
                if p.get("harmony_bonus"):
                    tip_parts.append("含「调和」激活提供的核心盟约计数 +1（原 %d 人）" % int(p.get("base_count", count - 1)))
                elif p.get("harmony_source"):
                    tip_parts.append("已激活：场上核心盟约计数 +1")
                eff = self._pact_effect.get(name, "")
                if eff:
                    tip_parts.append(eff)
                w.setToolTip("\n".join(tip_parts))
                self.pact_box.addWidget(w)
            if not full_rows:
                tip = QtWidgets.QLabel("加入干员后自动统计盟约进度")
                tip.setObjectName("hint")
                self.pact_box.addWidget(tip)
            self.pact_box.addStretch(1)
        finally:
            self.pact_box.invalidate()
            self.pact_box.activate()
            if host is not None:
                host.updateGeometry()
                host.setUpdatesEnabled(True)
        self.lbl_pact_sub.setText("%d 激活" % act)
        if getattr(self, "_kpi_pact", None) is not None:
            self._kpi_pact.setText(str(act))

    # ---- 筛选回调 -----------------------------------------------------------
    def _on_view(self, key):
        self.view = key
        self._sync_chips()
        self._rebuild_grid()

    def _on_pool(self, key):
        self.f_pool = key if key in ("all", "preset", "diy") else "all"
        self._sync_chips()
        self._rebuild_grid()

    def _on_pact(self, name, checked):
        if checked:
            self.f_pacts.add(name)
        else:
            self.f_pacts.discard(name)
        self._sync_chips()
        self._rebuild_grid()

    def _update_reset_btn(self):
        has_f = bool(self.f_pacts or self.f_tiers or self.f_prices or self.query
                     or self.view != "all" or self.f_pool != "all")
        if getattr(self, "btn_reset_filters", None) is not None:
            self.btn_reset_filters.setEnabled(has_f)
        if getattr(self, "_left_rail", None) is not None:
            self._left_rail.set_active_dot(has_f)

    def _on_tier(self, tier, checked):
        if checked:
            self.f_tiers.add(tier)
        else:
            self.f_tiers.discard(tier)
        self._update_reset_btn()
        self._rebuild_grid()

    def _on_price(self, price, checked):
        if checked:
            self.f_prices.add(price)
        else:
            self.f_prices.discard(price)
        self._update_reset_btn()
        self._rebuild_grid()

    def _on_search(self, text):
        self.query = (text or "").strip()
        self._update_reset_btn()
        if self._search_timer is None:
            self._search_timer = QtCore.QTimer(self)
            self._search_timer.setSingleShot(True)
            self._search_timer.setInterval(160)
            self._search_timer.timeout.connect(self._rebuild_grid)
        self._search_timer.start()

    def _clear_all_filters(self):
        if self._search_timer is not None and self._search_timer.isActive():
            self._search_timer.stop()
        self.view = "all"
        self.f_pool = "all"
        self.f_pacts.clear()
        self.f_tiers.clear()
        self.f_prices.clear()
        if self.search.text():
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
            self.query = ""
        self._sync_chips()
        self._rebuild_grid()

    def _clear_set(self, which):
        # 以前两个分支都是 f_pacts.clear()：点附加行的「清除」会把核心盟约一起清掉。
        if which == "pacts":
            self.f_pacts -= set(self.core_chips)
        elif which == "extra":
            self.f_pacts -= set(self.extra_chips)
        self._sync_chips()
        self._rebuild_grid()

    def _sync_chips(self):
        """把筛选状态刷到 chip 上（blockSignals，别让程序改动又被当成用户点击）。"""
        for key, b in self.type_chips.items():
            b.blockSignals(True)
            b.setChecked(key == self.view)
            b.blockSignals(False)
        for key, b in (getattr(self, "pool_chips", None) or {}).items():
            b.blockSignals(True)
            b.setChecked(key == self.f_pool)
            b.blockSignals(False)
        for name, b in self.core_chips.items():
            b.blockSignals(True)
            b.setChecked(name in self.f_pacts)
            b.blockSignals(False)
        for name, b in self.extra_chips.items():
            b.blockSignals(True)
            b.setChecked(name in self.f_pacts)
            b.blockSignals(False)
        for t, b in self.tier_chips.items():
            b.blockSignals(True)
            b.setChecked(t in self.f_tiers)
            b.blockSignals(False)
        for pr, b in self.price_chips.items():
            b.blockSignals(True)
            b.setChecked(pr in self.f_prices)
            b.blockSignals(False)
        # 装备视图：来源行隐藏，行 2 换成价格，行 3 隐藏
        wp = self.view == "wp"
        if getattr(self, "lbl_pool", None) is not None:
            self.lbl_pool.setVisible(not wp)
        if getattr(self, "pool_holder", None) is not None:
            self.pool_holder.setVisible(not wp)
        if getattr(self, "lbl_row2_en", None) is not None:
            self.lbl_row2_en.setText("COST" if wp else "CORE PACTS")
        self.core_holder.setVisible(not wp)
        self.price_holder.setVisible(wp)
        self.btn_clear_core.setVisible(not wp)
        self.lbl_row3_box.setVisible(not wp)
        self.extra_holder.setVisible(not wp)
        self._update_reset_btn()
        QtCore.QTimer.singleShot(0, self._sync_flows)

    def apply_filter(self, view=None, pool=None, pacts=None, tiers=None, prices=None, query=None):
        """验收/脚本用：一次性设置筛选条件。"""
        if view is not None:
            self.view = view
        if pool is not None:
            self.f_pool = pool
        if pacts is not None:
            self.f_pacts = set(pacts)
        if tiers is not None:
            self.f_tiers = set(tiers)
        if prices is not None:
            self.f_prices = set(prices)
        if query is not None:
            if self._search_timer is not None and self._search_timer.isActive():
                self._search_timer.stop()
            self.query = (query or "").strip()
            self.search.blockSignals(True)
            self.search.setText(self.query)
            self.search.blockSignals(False)
        self._sync_chips()
        self._rebuild_grid()

    # ---- 网格查询（验收接口）------------------------------------------------
    def grid_names(self):
        return list(self._tile_order)

    def grid_tile(self, name):
        return self._tiles.get(name)

    # ---- overlay -----------------------------------------------------------
    def _sync_overlay_visibility(self):
        cards_on = bool(self.btn_overlay.isChecked())
        ds_on = bool(getattr(self, "obs_enabled", False))
        hud_on = bool((getattr(self.overlay, "_dataset_hud", None) or {}).get("visible"))
        roll_ind = bool(getattr(self.overlay, "_autoroll_indicator_enabled", True))
        roll_hud = getattr(self.overlay, "_autoroll_hud", None) or {}
        roll_on = roll_ind and (
            bool(getattr(self.overlay, "_autoroll_active", False))
            or bool(roll_hud.get("visible"))
        )
        need_show = cards_on or ds_on or hud_on or roll_on
        if need_show:
            self.overlay.setVisible(True)
            self.overlay.update()
        else:
            self.overlay.setVisible(False)
            if self.overlay._anim.isActive():
                self.overlay._anim.stop()
            if self.overlay._hud_timer.isActive():
                self.overlay._hud_timer.stop()
            if self.overlay._dataset_timer.isActive():
                self.overlay._dataset_timer.stop()

    def toggle_overlay(self, on):
        on = bool(on)
        self.overlay.set_cards_enabled(on)
        self.worker.overlay_on = on
        if not on and self.overlay._anim.isActive():
            self.overlay._anim.stop()
        self._sync_overlay_visibility()
        self.btn_overlay.setText("关闭高亮" if on else "开启高亮")

    # ---- 自动 D 牌管理员提权检查（默认关闭，开启时按需检查管理员权限）----
    def _ensure_admin_for_auto(self, feature_key, feature_label):
        """需要管理员权限的功能被开启时触发：非管理员则弹窗提示并提供一键管理员重启。"""
        if self._is_admin_fn():
            return True
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Information)
        box.setWindowTitle("需要管理员权限")
        box.setText("开启「%s」需要以管理员权限运行卫戍助手。" % feature_label)
        box.setInformativeText(
            "明日方舟 PC 端以管理员权限启动，普通权限下系统会拦截自动点击。\n"
            "点击下方按钮将以管理员权限重新打开卫戍助手并自动开启该功能（当前阵容存档会保留）。"
        )
        btn_restart = box.addButton("以管理员权限重新启动", QtWidgets.QMessageBox.AcceptRole)
        box.addButton("取消", QtWidgets.QMessageBox.RejectRole)
        box.setDefaultButton(btn_restart)
        apply_window_chrome_theme(box)
        box.exec_()
        if box.clickedButton() is not btn_restart:
            return False

        # 重启前先落盘最新存档与修正表；自动 D 牌开关本身留待管理员新实例成功启动后再写入，
        # 避免用户在系统 UAC 弹窗点「否」取消重启时把开关误写为 True。
        if self._save_timer is not None and self._save_timer.isActive():
            self._save_timer.stop()
            self.save_squads()
        try:
            self.core.save_fixes(force=True)
        except Exception:
            pass

        extra = ["--relaunch-wait", "--elevate-tried", "--no-auto-elevate"]
        if self.worker.autoroll.enabled or feature_key == "roll":
            extra.append("--enable-auto-roll")

        if self._call_relaunch(extra):
            # 标记正在为管理员重启关窗，交由 closeEvent 停完 Worker 后再释放单实例锁，避免新旧进程并发写盘
            self._closing_for_relaunch = True
            self.close()
        else:
            Worker._diag("ui: 已取消管理员权限重启")
        return False

    def _call_relaunch(self, extra):
        """调用管理员重启钩子（实机走 auto_flow.relaunch_as_admin 时附带父窗口句柄与日志，兼容单参测试替身）。"""
        fn = self._relaunch_fn
        if fn is auto_flow.relaunch_as_admin:
            try:
                hwnd = int(self.winId()) if self.isVisible() else None
            except Exception:
                hwnd = None
            return bool(fn(extra, hwnd=hwnd, log_fn=Worker._diag))
        return bool(fn(extra))

    def relaunch_as_admin_now(self):
        """设置页右上角一键以管理员权限重启（供明日方舟 PC 端恢复按 T / 自动 D 牌）。"""
        if self._is_admin_fn():
            return True
        if self._save_timer is not None and self._save_timer.isActive():
            self._save_timer.stop()
            self.save_squads()
        try:
            self.core.save_fixes(force=True)
        except Exception:
            pass
        extra = ["--relaunch-wait", "--elevate-tried", "--no-auto-elevate"]
        if self.worker.autoroll.enabled:
            extra.append("--enable-auto-roll")
        if self._call_relaunch(extra):
            self._closing_for_relaunch = True
            self.close()
            return True
        Worker._diag("ui: 已取消管理员权限重启")
        return False

    def set_run_as_admin(self, on, prompt_restart=True):
        """设置是否默认以管理员身份启动；当前为普通权限且刚开启时，询问是否立即提权重启。"""
        on = bool(on)
        self.run_as_admin = on
        save_settings({"run_as_admin": on}, self._settings_path)
        self._sync_settings_dialog()
        Worker._diag("ui: 默认以管理员身份运行已%s" % ("开启" if on else "关闭"))
        if on and prompt_restart and not self._is_admin_fn():
            box = QtWidgets.QMessageBox(self)
            box.setIcon(QtWidgets.QMessageBox.Information)
            box.setWindowTitle("默认以管理员身份运行")
            box.setText("已开启「默认以管理员身份运行」，下次打开将自动请求管理员权限。")
            box.setInformativeText("当前为普通权限，是否立即以管理员权限重新启动？")
            btn_now = box.addButton("立即以管理员重启", QtWidgets.QMessageBox.AcceptRole)
            box.addButton("稍后", QtWidgets.QMessageBox.RejectRole)
            box.setDefaultButton(btn_now)
            apply_window_chrome_theme(box)
            box.exec_()
            if box.clickedButton() is btn_now:
                self.relaunch_as_admin_now()

    def clear_saved_auto_toggles(self):
        """普通权限降级打开时允许用户一键清空已保存的自动提权开关，避免下次双击继续弹 UAC。"""
        self.run_as_admin = False
        save_settings({"run_as_admin": False, "auto_roll": False}, self._settings_path)
        self._sync_settings_dialog()
        Worker._diag("ui: 已取消下次自动提权（默认管理员运行与自动 D 牌开关已恢复默认关闭）")

    # ---- 全局冷启动空闲预热（敌情预测 / 悬浮卡 / 配队首屏卡片 / 设置弹窗 / 后台 OCR）----
    def start_app_prewarm(self):
        """窗口显示后在主线程空闲分片（每片 <=8ms）预热未展示页面与弹窗，消除首次切页卡顿。"""
        if self._app_prewarm_started or self._app_prewarm_stop.is_set():
            return
        self._app_prewarm_started = True
        self._app_prewarm_done = False
        self._app_prewarm_stage = 0
        self._app_prewarm_roster_tiles = []
        if self._app_prewarm_timer is None:
            t = QtCore.QTimer(self)
            t.setInterval(14)
            t.timeout.connect(self._app_prewarm_step)
            self._app_prewarm_timer = t
        self._app_prewarm_timer.start()

    def stop_app_prewarm(self):
        self._app_prewarm_stop.set()
        t = getattr(self, "_app_prewarm_timer", None)
        if t is not None:
            try:
                t.stop()
            except Exception:
                pass

    def _start_bg_ocr_prewarm(self):
        """在守护线程静默初始化按 T 专用的独立 RapidOCR 实例与首领头像模板（省去首按 T ~0.4s 冷启动）。"""
        if self._ocr_prewarm_started or self._app_prewarm_stop.is_set():
            return
        self._ocr_prewarm_started = True
        th = threading.Thread(
            target=self.worker.prewarm_bg_capture_pipeline,
            name="ocr-bg-prewarm",
            daemon=True,
        )
        self._ocr_prewarm_thread = th
        th.start()

    def _estimate_roster_card_width(self):
        ws = getattr(self, "_workspace_stack", None)
        if ws is not None and ws.width() >= 300:
            ws_w = int(ws.width())
        else:
            ws_w = max(640, int(self.width()) - 460)
        lp = getattr(self, "_left_panel", None)
        if getattr(self, "_left_collapsed", False):
            lw = CollapsedSideRail.RAIL_W
        else:
            lw = int(lp.width() if (lp is not None and lp.isVisible() and lp.width() > 60)
                     else (lp.minimumWidth() if (lp is not None and lp.minimumWidth() > 60) else 268))
        # _roster_lay 间距 SPACE+4；_center_panel 左右边距 + 垂直滚动条 6px
        box_w = max(240, ws_w - lw - (SPACE + 4) - 2 * (SPACE + 4) - 4)
        gb = getattr(self, "grid_box", None)
        fl = getattr(self, "grid", None)
        if fl is None:
            return box_w, CARD_W
        gm = gb.contentsMargins() if gb is not None else QtCore.QMargins()
        fm = fl.contentsMargins()
        avail = max(1, box_w - gm.left() - gm.right() - fm.left() - fm.right())
        gap = fl._h
        ncols = max(1, (avail + gap) // (fl._min_col_w + gap))
        col_w = min(fl._max_col_w, max(fl._min_col_w, (avail - (ncols - 1) * gap) // ncols))
        return box_w, min(col_w, avail)

    def _app_prewarm_step(self):
        if self._app_prewarm_stop.is_set():
            if self._app_prewarm_timer is not None:
                self._app_prewarm_timer.stop()
            return
        t0 = time.perf_counter()
        budget_sec = 0.0085

        # Stage 0: 敌情预测页主体 + 出怪表控件几何对齐与 polish
        if self._app_prewarm_stage == 0:
            self._app_prewarm_stage = 1
            obs = getattr(self, "obs_panel", None)
            if obs is not None:
                obs.prewarm_ui(phase=0)
            return

        # Stage 1: 敌情预测三类悬浮详情卡（首领 / 敌人 / 地图）预建与 polish
        if self._app_prewarm_stage == 1:
            self._app_prewarm_stage = 2
            obs = getattr(self, "obs_panel", None)
            if obs is not None:
                obs.prewarm_ui(phase=1)
            return

        # Stage 2: 配队页几何对齐 + 筛选区 polish + 收集首屏待预渲染 CardTile
        if self._app_prewarm_stage == 2:
            self._app_prewarm_stage = 3
            rp = getattr(self, "_roster_page", None)
            ws = getattr(self, "_workspace_stack", None)
            if rp is not None and not rp.isVisible():
                try:
                    if ws is not None and ws.width() >= 300 and ws.height() >= 200:
                        rp.setGeometry(ws.rect())
                        if rp.layout() is not None:
                            rp.layout().activate()
                    rp.ensurePolished()
                    for w in (getattr(self, "_left_panel", None),
                              getattr(self, "_center_panel", None),
                              getattr(self, "grid_scroll", None),
                              getattr(self, "grid_box", None)):
                        if w is not None:
                            w.ensurePolished()
                    if getattr(self, "_left_panel", None) is not None:
                        for b in self._left_panel.findChildren(QtWidgets.QAbstractButton):
                            b.ensurePolished()
                    box_w, col_w = self._estimate_roster_card_width()
                    gb = getattr(self, "grid_box", None)
                    if gb is not None and gb._flow.count() > 0:
                        h = max(gb._flow.heightForWidth(box_w), 40)
                        gb.setMinimumHeight(h)
                        gb.setMaximumHeight(h)
                        gb.resize(box_w, h)
                        gb._flow.setGeometry(QtCore.QRect(0, 0, box_w, h))
                        self._last_flow_w = box_w
                    self._app_prewarm_roster_w = col_w
                    self._app_prewarm_roster_tiles = [
                        self._tiles[nm] for nm in (self._tile_order[:48] if self._tile_order else ())
                        if nm in self._tiles
                    ]
                except Exception:
                    self._app_prewarm_roster_tiles = []
            return

        # Stage 3: 分片预渲染配队页首屏 48 张 CardTile（每次 <=8.5ms）
        if self._app_prewarm_stage == 3:
            tw = self._app_prewarm_roster_w
            while self._app_prewarm_roster_tiles:
                tile = self._app_prewarm_roster_tiles.pop(0)
                try:
                    tile.ensurePolished()
                    tile.prewarm_render(target_w=tw)
                except RuntimeError:
                    pass
                if (time.perf_counter() - t0) >= budget_sec:
                    return
            self._app_prewarm_stage = 4
            return

        # Stage 4: 提前构造隐藏的「设置」弹窗并完成 polish（未 show，不会写几何）
        if self._app_prewarm_stage == 4:
            self._app_prewarm_stage = 5
            if self._settings_dlg is None:
                try:
                    dlg = SettingsDialog(self)
                    dlg.ensurePolished()
                    for child in dlg.findChildren(QtWidgets.QAbstractButton):
                        child.ensurePolished()
                    self._settings_dlg = dlg
                except Exception:
                    pass
            return

        self._app_prewarm_done = True
        if self._app_prewarm_timer is not None:
            self._app_prewarm_timer.stop()

    def _get_update_repo(self):
        cfg = load_settings(self._settings_path)
        return str(cfg.get("github_repo") or version.GITHUB_REPO).strip() or version.GITHUB_REPO

    def _start_silent_update_check(self):
        if getattr(self, "_update_ctrl", None) is not None:
            self._update_ctrl.start_check(silent=True)

    def on_settings_update_clicked(self):
        if getattr(self, "_update_ctrl", None) is not None:
            self._update_ctrl.on_settings_btn_clicked()

    def on_topbar_update_clicked(self):
        if getattr(self, "_update_ctrl", None) is not None:
            self._update_ctrl.on_topbar_btn_clicked()

    def _sync_update_ui(self):
        ctrl = getattr(self, "_update_ctrl", None)
        if ctrl is None:
            return
        box = getattr(self, "_upd_notice_box", None)
        lbl = getattr(self, "_lbl_upd_notice", None)
        btn = getattr(self, "btn_top_update", None)
        if box is not None and lbl is not None and btn is not None:
            show_top = ctrl.has_visible_update()
            if show_top:
                rel = ctrl.release or {}
                tag = rel.get("tag") or "新版"
                tip = ctrl.format_release_tooltip()
                lbl.setText("有新版本 %s" % tag)
                lbl.setStyleSheet("color:%s; background:transparent;" % (
                    TOKENS["accent_amber"] if not is_ursus() else TOKENS["rust_hi"]))
                lbl.setToolTip(tip)
                lbl.setVisible(self.width() >= 860)
                st = ctrl.state
                if st == "downloading":
                    txt = ("下载 %d%%" % ctrl.dl_pct) if ctrl.dl_pct >= 0 else "下载中…"
                    btn.set_inline_state(txt, spinning=True, accent=True, tooltip="正在下载安装包…")
                elif st == "ready":
                    btn.set_inline_state("启动安装", spinning=False, accent=True, tooltip="安装包已就绪，点击可重新启动安装")
                elif st == "dl_failed":
                    btn.set_inline_state("重试更新", spinning=False, accent=True,
                                         tooltip=(ctrl.error_msg or "下载失败") + "\n点击重新下载")
                else:
                    btn.set_inline_state("立即更新", spinning=False, accent=True, tooltip=tip)
                btn.apply_accent_style()
            if box.isVisible() != show_top:
                box.setVisible(show_top)
        sdlg = getattr(self, "_settings_dlg", None)
        if sdlg is not None and hasattr(sdlg, "sync_update_ui"):
            sdlg.sync_update_ui()

    def open_settings_dialog(self):
        if self._settings_dlg is None:
            self._settings_dlg = SettingsDialog(self)
        else:
            self._settings_dlg.refresh()
        try:
            self._settings_dlg.restore_geometry_now()
        except Exception:
            pass
        self._settings_dlg.show()
        self._settings_dlg.raise_()
        self._settings_dlg.activateWindow()

    def _sync_settings_dialog(self):
        if getattr(self, "_update_ctrl", None) is not None:
            try:
                self._update_ctrl.shutdown()
            except Exception:
                pass
        if getattr(self, "_settings_dlg", None) is not None:
            self._settings_dlg.refresh()

    # ---- 主工作区 Tab 切换（配队 / 敌情预测 / 图鉴）与敌情预测联动 ----------------
    def _schedule_tab_save(self):
        if self._tab_save_timer is None:
            t = QtCore.QTimer(self)
            t.setSingleShot(True)
            t.timeout.connect(self._flush_tab_save)
            self._tab_save_timer = t
        self._tab_save_timer.start(400)

    def _flush_tab_save(self):
        try:
            save_settings({"active_tab": self.active_tab}, self._settings_path)
        except Exception:
            pass

    def set_active_tab(self, tab_key, save=True):
        """切换主工作区一级 Tab（'roster'=配队 / 'observatory'=敌情预测 / 'encyclopedia'=图鉴），编队栏保持不动。"""
        if tab_key not in ("roster", "observatory", "encyclopedia"):
            tab_key = "roster"
        self._hide_hover()
        obs = getattr(self, "obs_panel", None)
        if obs is not None and tab_key != "observatory":
            obs._hide_all_hovers()

        self.active_tab = tab_key
        for k, b in (getattr(self, "_ws_tabs", None) or {}).items():
            want_chk = (k == tab_key)
            if b.isChecked() != want_chk:
                b.blockSignals(True)
                b.setChecked(want_chk)
                b.blockSignals(False)

        tab_idx = {"roster": 0, "observatory": 1, "encyclopedia": 2}[tab_key]
        if getattr(self, "_workspace_stack", None) is not None:
            if self._workspace_stack.currentIndex() != tab_idx:
                self._workspace_stack.setCurrentIndex(tab_idx)
        self._update_responsive_layout()

        if tab_key == "observatory" and obs is not None:
            if getattr(obs, "_theme_dirty", False):
                obs._theme_dirty = False
                obs._apply_style()
            obs.sync_enabled_state(self.obs_enabled)
            obs.sync_live_round(force=True, refresh=False)
            obs.ensure_visible_fresh()
        elif tab_key == "encyclopedia":
            enc = getattr(self, "enc_panel", None)
            if enc is not None:
                if getattr(enc, "_theme_dirty", False):
                    enc._theme_dirty = False
                    enc._apply_style()
                enc.sync_squad_buttons()
        elif tab_key == "roster":
            gb = getattr(self, "grid_box", None)
            if gb is not None and gb.width() != getattr(self, "_last_flow_w", 0):
                QtCore.QTimer.singleShot(0, self._sync_flows)

        if save:
            self._schedule_tab_save()

    def set_obs_round_hud(self, on):
        on = bool(on)
        self.obs_round_hud = on
        save_settings({"obs_round_hud": on}, self._settings_path)
        if not on:
            try:
                cur_hud = getattr(self.overlay, "_dataset_hud", None) or {}
                if cur_hud.get("kind") == "forecast":
                    self.overlay.set_dataset_hud({
                        "visible": False, "kind": "idle", "title": "", "detail": "",
                        "target_rel": None, "ttl": 0.0, "round_label": "",
                    })
                    self._sync_overlay_visibility()
            except Exception:
                pass
        self._sync_settings_dialog()
        Worker._diag("ui: 游戏内当前回合敌人提示已%s" % ("开启" if on else "关闭"))

    def show_round_forecast_hud(self, title, detail, round_label="", ttl=6.0, items=None, type_icon=None):
        """在游戏上方短暂展示本回合出怪头像、名称与数量（不常驻，默认约 6 秒后平滑淡出）。"""
        if not getattr(self, "obs_enabled", False) or not getattr(self, "obs_round_hud", True):
            return False
        try:
            self.overlay.set_dataset_hud({
                "visible": True,
                "kind": "forecast",
                "title": str(title or ""),
                "detail": str(detail or ""),
                "target_rel": None,
                "ttl": float(ttl),
                "round_label": str(round_label or ""),
                "items": list(items) if items else [],
                "type_icon": type_icon,
            })
            self._sync_overlay_visibility()
            Worker._diag("obs forecast: %s | %s" % (title, detail))
            return True
        except Exception:
            return False

    def open_encyclopedia_map(self, stage_id):
        """切到「图鉴」→「地图」并定位到指定战场详情。"""
        if getattr(self, "_ws_collapsed", False):
            self.set_workspace_collapsed(False)
        self.set_active_tab("encyclopedia")
        enc = getattr(self, "enc_panel", None)
        if enc is not None:
            enc.show_map(stage_id)

    def open_encyclopedia_enemy(self, key_or_name):
        """切到「图鉴」→「敌人」并定位到指定敌人详情。"""
        if getattr(self, "_ws_collapsed", False):
            self.set_workspace_collapsed(False)
        self.set_active_tab("encyclopedia")
        enc = getattr(self, "enc_panel", None)
        if enc is not None:
            enc.show_enemy(key_or_name)

    def _focus_roster_search(self):
        if getattr(self, "_ws_collapsed", False):
            self.set_workspace_collapsed(False)
        if getattr(self, "active_tab", "roster") != "roster":
            self.set_active_tab("roster")
        if getattr(self, "_left_collapsed", False):
            self.set_filter_collapsed(False)
        if getattr(self, "search", None) is not None:
            self.search.setFocus()

    def get_obs_settings(self):
        obs = self._ensure_obs()
        return int(getattr(obs, "threads", 8)), bool(getattr(obs, "auto", True))

    def set_obs_threads(self, v):
        obs = self._ensure_obs()
        obs.set_threads(v)

    def set_obs_auto(self, on):
        obs = self._ensure_obs()
        obs.set_auto(on)

    def _ensure_obs(self):
        if self.obs_panel is None:
            self.obs_panel = observatory.ObservatoryPanel(
                self, embedded=True, parent=getattr(self, "_workspace_stack", None)
            )
            self._obs_dlg = self.obs_panel
            self.obs_panel.sync_enabled_state(self.obs_enabled)
        return self.obs_panel

    def open_dataset_dialog(self):
        """切到主界面「观星」Tab，并同步当前实时回合。"""
        self.set_active_tab("observatory")
        self.raise_()
        self.activateWindow()

    def set_observatory_enabled(self, on, save=True):
        """启动 / 关闭观星的游戏内自动识别与联动。"""
        on = bool(on)
        was_on = bool(getattr(self, "obs_enabled", False))
        self.obs_enabled = on
        self.worker.watcher.enabled = on
        if not on:
            try:
                self.worker.watcher.stop()
            except Exception:
                pass
            try:
                self.overlay.set_dataset_hud({
                    "visible": False, "kind": "idle", "title": "", "detail": "",
                    "target_rel": None, "ttl": 0.0, "round_label": "",
                })
            except Exception:
                pass
        else:
            # 开启观星时若本局已有识别到的简报（不含地图），且观星当前局尚未填简报，则顺手填入
            if (self.match_boss or self.match_enemy_types or self.banned_core or self.banned_extra):
                try:
                    obs = self._ensure_obs()
                    if not obs._brief():
                        obs.feed_brief_from_ban_res({
                            "boss": self.match_boss,
                            "map_id": self.match_map_id,
                            "enemy_types": list(self.match_enemy_types),
                            "banned_core": list(self.banned_core),
                            "banned_extra": list(self.banned_extra),
                        })
                except Exception as _oe:
                    Worker._diag("obs enable feed EXC %r" % (_oe,))
        if save:
            save_settings({"observatory_enabled": on}, self._settings_path)
        self._sync_overlay_visibility()
        self._sync_dataset_ui()
        if getattr(self, "obs_panel", None) is not None:
            try:
                self.obs_panel.sync_enabled_state(on)
                self.obs_panel._sync_task()
            except Exception:
                pass
        if on != was_on:
            Worker._diag("ui: " + ("已启动观星（自动识别本局简报并联动反推）" if on else "已关闭观星"))

    def _on_brief_observed(self, res):
        if not getattr(self, "obs_enabled", False):
            return
        try:
            st = self._ensure_obs().feed_brief_from_ban_res(res)
            if st == "kept":
                Worker._diag("ui: 观星：本局简报未变化，已保留当前种子与「可能的上怪」记录")
            elif st == "updated":
                Worker._diag("ui: 观星：已识别本局简报，正在反推种子…")
        except Exception as e:
            self._status_msg("观星：简报处理失败 %r" % (e,))

    def _on_round_observed(self, rnd, names):
        if not getattr(self, "obs_enabled", False):
            return
        try:
            self._ensure_obs().feed_round(rnd, names)
        except Exception as e:
            self._status_msg("观星：回合敌情处理失败 %r" % (e,))

    def _on_dataset_hud_changed(self, hud):
        if not getattr(self, "obs_enabled", False):
            hud = {"visible": False, "kind": "idle", "title": "", "detail": "",
                   "target_rel": None, "ttl": 0.0, "round_label": ""}
        self.overlay.set_dataset_hud(hud)
        self._sync_overlay_visibility()

    def _on_dataset_state_changed(self, _st):
        self._sync_dataset_ui()

    def _sync_dataset_ui(self):
        st = self.worker.watcher.get_state_snapshot()
        on = bool(getattr(self, "obs_enabled", False))
        obs = getattr(self, "obs_panel", None)
        if obs is not None:
            try:
                obs.sync_enabled_state(on)
                obs.sync_live_round(
                    st.get("round") if on else None,
                    force=False,
                    refresh=(getattr(self, "active_tab", "roster") == "observatory"),
                )
            except Exception:
                pass
        self._sync_settings_dialog()

    # ---- 自动 D 牌设置与全局快捷键 ------------------------------------------
    def set_auto_roll(self, on, prompt_admin=True):
        on = bool(on)
        was_on = self.worker.autoroll.enabled
        blocked = False
        if on and prompt_admin and not self._ensure_admin_for_auto("roll", "自动 D 牌"):
            if getattr(self, "_closing_for_relaunch", False):
                return
            on = False
            blocked = True
        self.worker.autoroll.enabled = on
        if prompt_admin and not blocked:
            save_settings({"auto_roll": on}, self._settings_path)
        if not on:
            self.overlay.set_autoroll_hud(self.worker.autoroll.get_hud_state())
            self._sync_overlay_visibility()
        self._sync_settings_dialog()
        hk = hotkeys.format_hotkey_label(self.hotkeys["autoroll"])
        if on:
            Worker._diag("ui: 已开启自动 D 牌总开关（热键 %s）" % hk)
        elif was_on and prompt_admin:
            Worker._diag("ui: 已关闭自动 D 牌")

    def set_autoroll_show_indicator(self, on):
        on = bool(on)
        self.autoroll_show_indicator = on
        self.overlay.set_autoroll_indicator_enabled(on)
        self._sync_overlay_visibility()
        save_settings({"autoroll_show_indicator": on}, self._settings_path)
        self._sync_settings_dialog()
        Worker._diag("ui: 游戏上方自动 D 牌状态提示已%s" % ("开启" if on else "关闭"))

    def set_autoroll_mode(self, mode):
        if mode not in auto_flow.AutoRollController.MODES:
            return
        self.autoroll_mode = mode
        self.worker.autoroll.mode = mode
        save_settings({"autoroll_mode": mode}, self._settings_path)
        self._sync_settings_dialog()

    def clear_mining_calibration(self):
        """忘掉挖矿的拖拽标定（卡面是内置模板，不用重学）：下次开挖矿时再拖一次即可。"""
        try:
            self.worker.autoroll.mining_clear()
        except Exception:
            pass
        self._sync_settings_dialog()
        Worker._diag("ui: 已忘掉挖矿的拖拽标定")

    def set_autoroll_stop_tier(self, tier):
        if tier not in auto_flow.AutoRollController.STOP_TIERS:
            return
        self.autoroll_stop_tier = tier
        self.worker.autoroll.stop_tier = tier
        save_settings({"autoroll_stop_tier": tier}, self._settings_path)
        self._sync_settings_dialog()

    def set_autoroll_hit_action(self, action):
        if action not in auto_flow.AutoRollController.HIT_ACTIONS:
            return
        self.autoroll_hit_action = action
        self.worker.autoroll.hit_action = action
        save_settings({"autoroll_hit_action": action}, self._settings_path)
        self._sync_settings_dialog()

    def set_autoroll_speed(self, tier):
        if tier not in auto_flow.AutoRollController.SPEED_TIERS:
            return
        changed = (tier != self.autoroll_speed or self.worker.autoroll.speed != tier)
        self.autoroll_speed = tier
        self.worker.autoroll.speed = tier
        save_settings({"autoroll_speed": tier}, self._settings_path)
        # 必须回写界面：这几个档位按钮是"单选"，不同步的话点过的按钮会一直亮着（看着像多选）
        self._sync_settings_dialog()
        if changed:
            prof = self.worker.autoroll.profile()
            Worker._diag("ui: 自动 D 牌速度：%s（刷新下限 %.2fs / 买卡下限 %.2fs）"
                         % (prof.get("speed_label", tier), prof["refresh_gap"], prof["buy_gap"]))

    def _hotkey_bindings(self):
        """主动热键表（R / T）。"""
        return dict(self.hotkeys)

    def set_hotkey(self, action, spec):
        if action not in ("autoroll", "capture"):
            return
        norm = hotkeys.normalize_hotkey(spec, hotkeys.DEFAULT_HOTKEYS[action])
        clash = [self.hotkeys.get(k) for k in self.hotkeys if k != action]
        if norm and norm in clash:
            self._sync_settings_dialog()
            self._status_msg("快捷键冲突：「%s」已被另一功能占用，请换一个按键" % hotkeys.format_hotkey_label(norm))
            return
        self.hotkeys[action] = norm
        self.hotkey_watcher.set_bindings(self._hotkey_bindings())
        ar_lbl = hotkeys.format_hotkey_label(self.hotkeys["autoroll"])
        cp_lbl = hotkeys.format_hotkey_label(self.hotkeys["capture"])
        self.worker.autoroll.set_hotkey_label(ar_lbl)
        self.worker.capture_hotkey_label = cp_lbl
        save_settings({
            "hotkey_autoroll": self.hotkeys["autoroll"],
            "hotkey_capture": self.hotkeys["capture"],
        }, self._settings_path)

        self._sync_settings_dialog()
        Worker._diag("ui: 快捷键已保存：自动D牌=%s / 截图识别=%s" % (ar_lbl, cp_lbl))

    def reset_hotkeys_default(self):
        """一次性恢复全部默认快捷键（单次写盘 + 单次弹窗刷新）。"""
        self.hotkeys["autoroll"] = hotkeys.DEFAULT_HOTKEYS["autoroll"]
        self.hotkeys["capture"] = hotkeys.DEFAULT_HOTKEYS["capture"]
        self.hotkey_watcher.set_bindings(self._hotkey_bindings())
        ar_lbl = hotkeys.format_hotkey_label(self.hotkeys["autoroll"])
        cp_lbl = hotkeys.format_hotkey_label(self.hotkeys["capture"])
        self.worker.autoroll.set_hotkey_label(ar_lbl)
        self.worker.capture_hotkey_label = cp_lbl
        save_settings({
            "hotkey_autoroll": self.hotkeys["autoroll"],
            "hotkey_capture": self.hotkeys["capture"],
        }, self._settings_path)

        self._sync_settings_dialog()
        Worker._diag("ui: 快捷键已恢复默认：自动D牌=%s / 截图识别=%s" % (ar_lbl, cp_lbl))

    def _on_autoroll_active_changed(self, _active):
        # 始终直接拉取 AutoRollController 锁内最新权威 HUD 状态，彻底免疫跨线程信号乱序卡死
        self.overlay.set_autoroll_hud(self.worker.autoroll.get_hud_state())
        self._sync_overlay_visibility()
        self._sync_settings_dialog()

    def _on_autoroll_hud_changed(self, _hud):
        self.overlay.set_autoroll_hud(self.worker.autoroll.get_hud_state())
        self._sync_overlay_visibility()

    def _on_global_hotkey(self, action):
        if action == "autoroll":
            _new_active, msg = self.worker.autoroll.toggle_active()
            if msg:
                Worker._diag("ui: " + str(msg))
            self.overlay.set_autoroll_hud(self.worker.autoroll.get_hud_state())
            self._sync_overlay_visibility()
            self._sync_settings_dialog()
        elif action == "capture":
            # 游戏内按 T 立即补截当前画面（出怪弹窗 / 简报页 / 任意兜底截图）
            self.dataset_manual_capture()

    def on_match_ended(self, _kind):
        if (self.banned_core or self.banned_extra or self.match_boss
                or self.match_enemy_types or self.match_map_id):
            self.clear_match_bans()
            Worker._diag("ui: 检测到对局结束，已自动清空本局信息")
        if not self.worker.autoroll.active:
            self.overlay.set_autoroll_hud(self.worker.autoroll.get_hud_state())
            self._sync_overlay_visibility()
            self._sync_settings_dialog()

    def _on_capture_hotkey_sync(self):
        """运行在 hotkey-watch 线程：按下 T 瞬间零排队执行 BitBlt 冻帧并启动后台识别。"""
        status, grab_ms = self.worker.instant_manual_capture(
            obs_enabled=bool(getattr(self, "obs_enabled", False))
        )
        with self._instant_cap_lock:
            self._instant_cap_result = (status, float(grab_ms), time.monotonic())

    def dataset_manual_capture(self):
        """游戏内按 T：立刻补截当前画面（敌情弹窗 / 本局简报页都走这条）。

        正常由热键触发时，hotkey-watch 线程已在按下瞬间（~10ms 内）通过
        _on_capture_hotkey_sync() 完成 BitBlt 冻帧并拉起后台识别线程；
        这里只需确认 HUD 可见状态与未启用时的明确提醒，不再等 GUI 或 Worker 循环。
        """
        hk = hotkeys.format_hotkey_label(self.hotkeys.get("capture", ""))
        pre = None
        with self._instant_cap_lock:
            if self._instant_cap_result is not None:
                _st, _ms, _ts = self._instant_cap_result
                self._instant_cap_result = None
                if (time.monotonic() - _ts) <= 2.0:
                    pre = (_st, _ms)
        if pre is not None:
            st, grab_ms = pre
            if st == "captured":
                self._sync_overlay_visibility()
                Worker._diag("ui: 观星：已按 %s（瞬时截屏 %.1fms），正在后台识别" % (hk, grab_ms))
                return
            if st == "busy":
                Worker._diag("ui: 上一张截图还在识别，忽略重复按 %s" % hk)
                return
            if st == "grab_failed":
                self._sync_overlay_visibility()
                return
            # st == "disabled" 继续往下弹「敌情预测未启动」提示
        if not getattr(self, "obs_enabled", False):
            # 绝不静默：游戏全屏时顶栏被挡住，必须在游戏内 overlay 明确提示用户
            try:
                self.overlay.set_dataset_hud({
                    "visible": True, "kind": "warn",
                    "title": "敌情预测未启动（按 %s 无效）" % hk,
                    "detail": "请先在卫戍助手 →「设置」中开启「启用敌情预测总开关」",
                    "target_rel": None, "ttl": 3.5, "round_label": "",
                })
                self._sync_overlay_visibility()
            except Exception as _he:
                Worker._diag("manual capture warn hud EXC %r" % (_he,))
            Worker._diag("ui: 敌情预测未启动：按 %s 无效" % hk)
            return
        # 非热键直接调用时的兜底路径：同样走瞬时抓屏，不等 Worker 循环
        st, grab_ms = self.worker.instant_manual_capture(obs_enabled=True)
        if st == "busy":
            Worker._diag("ui: 上一张截图还在识别，忽略重复按 %s" % hk)
            return
        self._sync_overlay_visibility()
        if st == "captured":
            Worker._diag("ui: 观星：已按 %s（瞬时截屏 %.1fms），正在后台识别" % (hk, grab_ms))

    def on_auto_status(self, msg):
        if not msg:
            return
        self._auto_status_msg = msg
        self._auto_status_t = time.monotonic()
        Worker._diag("ui: " + str(msg))

    def on_dets(self, dets, rect=None):
        self.overlay.update_dets(dets, rect)

    # ---- 本局信息（作战地图 + 敌方领袖 + 特训敌人 + 禁用盟约与干员联动）--------
    @staticmethod
    def _short_boss_label(name):
        if not name:
            return ""
        if "帝国余晖" in name:
            return "帝国余晖"
        return name.strip("“”\"'")

    def on_ban_detected(self, res):
        if not isinstance(res, dict):
            return
        self.set_match_bans(
            res.get("banned_core") or [],
            res.get("banned_extra") or [],
            boss=res.get("boss", ""),
            enemy_types=res.get("enemy_types") or [],
            map_id=res.get("map_id", ""),
            source="auto",
        )

    def set_match_bans(self, banned_core, banned_extra, boss=None, enemy_types=None,
                       map_id=None, map_thumb=None, clear_map_thumb=False, source="manual"):
        _ = (map_thumb, clear_map_thumb)
        valid_core = {p["name"] for p in self._pacts_core}
        valid_extra = {p["name"] for p in self._pacts_extra}
        new_core = {n for n in (banned_core or ()) if n in valid_core}
        new_extra = {n for n in (banned_extra or ()) if n in valid_extra}
        same_pacts = (new_core == self.banned_core and new_extra == self.banned_extra)
        self.banned_core = new_core
        self.banned_extra = new_extra

        if boss is not None:
            bn = str(boss or "")
            bn = bn if bn in self._boss_by_name else ""
            if source == "auto" and same_pacts and not bn and self.match_boss:
                pass
            else:
                self.match_boss = bn

        if enemy_types is not None:
            clean_et = []
            for t in (enemy_types or ()):
                if t in self._enemy_type_by_name and t not in clean_et:
                    clean_et.append(t)
            if source == "auto" and same_pacts and not clean_et and self.match_enemy_types:
                pass
            else:
                self.match_enemy_types = clean_et

        if map_id is not None:
            mid = str(map_id or "")
            mid = mid if mid in self._map_by_id else ""
            if source == "auto" and same_pacts and not mid and self.match_map_id:
                pass
            else:
                self.match_map_id = mid

        has_any = bool(
            self.banned_core or self.banned_extra or self.match_boss
            or self.match_enemy_types or self.match_map_id
        )
        self.banned_ops = ban_tracker.compute_banned_operators(
            self.core.ops, valid_core, self.banned_core, self.banned_extra
        )
        if source == "manual":
            try:
                self.worker.ban_detector.set_locked_manual(
                    self.banned_core, self.banned_extra,
                    self.match_boss, self.match_enemy_types, self.match_map_id,
                )
            except Exception:
                pass
        self._sync_ban_ui()
        if has_any:
            seg = []
            m_meta = self._map_by_id.get(self.match_map_id)
            if m_meta is not None:
                seg.append("地图 %s" % m_meta["name"])
            if self.match_boss:
                seg.append("领袖 %s" % self._short_boss_label(self.match_boss))
            if self.match_enemy_types:
                seg.append("敌人 %s" % "/".join(self.match_enemy_types))
            if self.banned_core or self.banned_extra:
                seg.append("核心禁 %d / 附加禁 %d（共 %d 干员）"
                           % (len(self.banned_core), len(self.banned_extra), len(self.banned_ops)))
            Worker._diag(
                "ui: 本局信息已更新（%s）：%s"
                % ("自动识别" if source == "auto" else "手动调整", " | ".join(seg))
            )

    def clear_match_bans(self):
        self.match_map_id = ""
        self.match_boss = ""
        self.match_enemy_types = []
        self.banned_core.clear()
        self.banned_extra.clear()
        self.banned_ops.clear()
        try:
            self.worker.ban_detector.reset()
        except Exception:
            pass
        self._sync_ban_ui()
        Worker._diag("ui: 已清空本局信息")

    def _sync_ban_ui(self):
        has_bans = bool(self.banned_core or self.banned_extra)
        m_meta = self._map_by_id.get(self.match_map_id)
        active = bool(has_bans or self.match_boss or self.match_enemy_types or m_meta)
        self.worker.has_match_bans = active
        self._sync_card_selection()
        self._refresh_roster()
        self._sync_pool()


    # ---- 小队存档 ----------------------------------------------------------
    def squad_names(self):
        return [s["name"] for s in self.squads]

    def _ensure_save_timer(self):
        if self._save_timer is None:
            self._save_timer = QtCore.QTimer(self)
            self._save_timer.setSingleShot(True)
            self._save_timer.setInterval(SQUAD_SAVE_DELAY)
            self._save_timer.timeout.connect(self.save_squads)

    def _flush_current_squad_in_memory(self):
        if not self.squads:
            return
        self._sync_order_invariants()
        cur = self.squads[self.cur_squad]
        cur["ops"] = list(self.sel_ops)
        cur["weapons"] = list(self.sel_wp)
        cur["order"] = list(self.squad_order)
        cur["equips"] = {k: list(v) for k, v in (self.op_equips or {}).items() if v}
        cur["muted"] = sorted(self.muted)
        cur["keys"] = sorted(self.keys)

    def _mark_dirty(self):
        if self._squad_loading or not self.squads or getattr(self, "_squad_readonly", False):
            return
        self._flush_current_squad_in_memory()
        if self.lbl_save is not None:
            self.lbl_save.setText("保存中…")
            self.lbl_save.setStyleSheet("color:%s;" % TOKENS["accent_amber"])
        self._ensure_save_timer()
        self._save_timer.start()

    def save_squads(self):
        self._flush_current_squad_in_memory()
        data = {"version": SQUAD_VERSION,
                "current": self.squads[self.cur_squad]["id"],
                "squads": [{"id": s["id"], "name": s["name"],
                            "ops": list(s.get("ops") or []),
                            "weapons": list(s.get("weapons") or []),
                            "order": list(s.get("order") or []),
                            "equips": {k: list(v) for k, v in (s.get("equips") or {}).items() if v},
                            "muted": list(s.get("muted") or []),
                            "keys": list(s.get("keys") or [])}
                           for s in self.squads]}
        if getattr(self, "_squad_readonly", False):
            if self.lbl_save is not None:
                self.lbl_save.setText("只读未保存")
                self.lbl_save.setStyleSheet("color:%s;" % TOKENS["accent_amber"])
            return False
        try:
            write_json_atomic(self._squad_path, data)
        except Exception as e:
            # 以前这里静默 return False，标签永远停在「保存中…」，用户以为存上了。
            self._save_ok = False
            if self.lbl_save is not None:
                self.lbl_save.setText("保存失败")
                self.lbl_save.setStyleSheet("color:%s;" % TOKENS["accent_danger"])
            self._status_msg("存档写入失败：%s（改动只在内存里）" % e)
            return False
        self._save_ok = True
        if self.lbl_save is not None:
            self.lbl_save.setText("已保存 " + time.strftime("%H:%M"))
            self.lbl_save.setStyleSheet("")
        return True

    def _sync_squad_combo(self):
        self.squad_combo.blockSignals(True)
        # 数量一致时原地更新文案，拖拽调整顺序期间不会关闭或闪动已展开的下拉列表
        if self.squad_combo.count() == len(self.squads):
            for idx, s in enumerate(self.squads):
                if self.squad_combo.itemText(idx) != s["name"]:
                    self.squad_combo.setItemText(idx, s["name"])
        else:
            self.squad_combo.clear()
            for s in self.squads:
                self.squad_combo.addItem(s["name"])
        self.squad_combo.setCurrentIndex(self.cur_squad)
        self.squad_combo.blockSignals(False)
        self.btn_squad_del.setEnabled(len(self.squads) > 1)

    def reorder_squad(self, src, dst):
        """拖拽编队下拉列表项调整小队顺序：保持当前选中编队不变并立即持久化。"""
        n = len(self.squads)
        src, dst = int(src), int(dst)
        if not (0 <= src < n and 0 <= dst < n) or src == dst:
            return False
        if self._save_timer is not None and self._save_timer.isActive():
            self._save_timer.stop()
        self._flush_current_squad_in_memory()
        cur_id = self.squads[self.cur_squad]["id"]
        moved = self.squads.pop(src)
        self.squads.insert(dst, moved)
        for idx, s in enumerate(self.squads):
            if s["id"] == cur_id:
                self.cur_squad = idx
                break
        self._sync_squad_combo()
        self.save_squads()
        Worker._diag("ui: 已调整编队顺序「%s」 %d -> %d" % (moved["name"], src + 1, dst + 1))
        return True

    def _load_current_squad(self):
        s = self.squads[self.cur_squad]
        self._squad_loading = True
        try:
            self.sel_ops = [n for n in (s.get("ops") or []) if n in self.core.ops]
            self.sel_wp = [n for n in (s.get("weapons") or []) if n in self.core.weapons]
            keep = set(self.sel_ops) | set(self.sel_wp)
            raw_ord = [n for n in (s.get("order") or []) if n in keep]
            self.squad_order = list(dict.fromkeys(raw_ord))
            for n in self.sel_ops + self.sel_wp:
                if n not in self.squad_order:
                    self.squad_order.append(n)
            raw_eq = s.get("equips") if isinstance(s.get("equips"), dict) else {}
            self.op_equips = {}
            op_set = set(self.sel_ops)
            for op_n, wlist in raw_eq.items():
                if op_n in op_set and isinstance(wlist, list):
                    ws = [w for w in wlist if w in self.core.weapons]
                    lim = self.core.max_equip_slots(op_n)
                    if lim is not None:
                        ws = ws[:lim]
                    if ws:
                        self.op_equips[op_n] = ws
        finally:
            self._squad_loading = False
        # 静音表与关键标记跟着小队走；已经不在阵容里的名字直接丢掉
        keep = set(self.sel_ops) | set(self.sel_wp)
        self.muted = {n for n in (s.get("muted") or []) if n in keep}
        self.keys = {n for n in (s.get("keys") or []) if n in keep}
        self._refresh_roster()
        self._sync_pacts()
        self._sync_card_selection()
        if getattr(self, "enc_panel", None) is not None:
            self.enc_panel.sync_squad_buttons()
        self._sync_pool()

    def switch_squad(self, i):
        if i is None or i < 0 or i >= len(self.squads) or i == self.cur_squad:
            return
        if self._save_timer is not None and self._save_timer.isActive():
            self._save_timer.stop()
        self._flush_current_squad_in_memory()
        self.cur_squad = i
        self._load_current_squad()
        # 走防抖落盘而非同步 fsync，连续翻切小队不会阻塞 UI 线程（关窗 closeEvent 会兜底落盘）
        self._mark_dirty()
        Worker._diag("ui: 已切到「%s」" % self.squads[i]["name"])

    def _alloc_squad_id(self):
        used = {s.get("id") for s in self.squads}
        i = 1
        while _squad_id_at(i) in used:
            i += 1
        return _squad_id_at(i)

    def new_squad(self, name=None):
        nm = (name or "小队 %d" % (len(self.squads) + 1)).strip() or "小队"
        if self._save_timer is not None and self._save_timer.isActive():
            self._save_timer.stop()
        self._flush_current_squad_in_memory()
        self.squads.append({"id": self._alloc_squad_id(), "name": nm, "ops": [], "weapons": [],
                            "order": [], "equips": {}, "muted": [], "keys": []})
        self.cur_squad = len(self.squads) - 1
        self._sync_squad_combo()
        self._load_current_squad()
        self.save_squads()
        Worker._diag("ui: 已新建「%s」" % nm)
        return self.cur_squad

    def duplicate_squad(self, i=None):
        """复制指定（默认当前）编队：完整克隆成员、排序、装备与高亮标记，名称保持与原编队相同。"""
        idx = self.cur_squad if i is None else int(i)
        if not (0 <= idx < len(self.squads)):
            return self.cur_squad
        if self._save_timer is not None and self._save_timer.isActive():
            self._save_timer.stop()
        self._flush_current_squad_in_memory()
        src = self.squads[idx]
        clone = {
            "id": self._alloc_squad_id(),
            "name": src["name"],
            "ops": list(src.get("ops") or []),
            "weapons": list(src.get("weapons") or []),
            "order": list(src.get("order") or []),
            "equips": {k: list(v) for k, v in (src.get("equips") or {}).items() if v},
            "muted": list(src.get("muted") or []),
            "keys": list(src.get("keys") or []),
        }
        ins = idx + 1
        self.squads.insert(ins, clone)
        self.cur_squad = ins
        self._sync_squad_combo()
        self._load_current_squad()
        self.save_squads()
        Worker._diag("ui: 已复制编队「%s」" % clone["name"])
        return self.cur_squad

    def _on_duplicate_squad(self):
        self.duplicate_squad()

    def rename_squad(self, i, name):
        if 0 <= i < len(self.squads):
            nm = (name or "").strip()
            if nm:
                self.squads[i]["name"] = nm
                self._sync_squad_combo()
                self.save_squads()

    def delete_squad(self, i):
        if len(self.squads) <= 1 or not (0 <= i < len(self.squads)):
            return
        if self._save_timer is not None and self._save_timer.isActive():
            self._save_timer.stop()
        self.squads.pop(i)
        if i < self.cur_squad:
            self.cur_squad -= 1
        elif self.cur_squad >= len(self.squads):
            self.cur_squad = len(self.squads) - 1
        self._sync_squad_combo()
        self._load_current_squad()
        self.save_squads()

    def _on_new_squad(self):
        self.new_squad()

    def _on_rename_squad(self):
        cur = self.squads[self.cur_squad]
        name, ok = QtWidgets.QInputDialog.getText(self, "重命名小队", "新名字：",
                                                  QtWidgets.QLineEdit.Normal, cur["name"])
        if ok:
            self.rename_squad(self.cur_squad, name)

    def _on_delete_squad(self):
        cur = self.squads[self.cur_squad]
        if len(self.squads) <= 1:
            self._status_msg("至少要留一个小队")
            return
        r = QtWidgets.QMessageBox.question(self, "删除小队", "确定删除「%s」？" % cur["name"],
                                           QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
        if r == QtWidgets.QMessageBox.Yes:
            self.delete_squad(self.cur_squad)

    # ---- 关闭 --------------------------------------------------------------
    def closeEvent(self, e):
        # 关窗前先停热键监听、合并写盘、断开 Worker 信号，再保存防抖存档与停止后台线程
        _close_patch = {
            "window_size": "%dx%d" % (self.width(), self.height()),
            "active_tab": self.active_tab,
        }
        if getattr(self, "_tab_save_timer", None) is not None and self._tab_save_timer.isActive():
            self._tab_save_timer.stop()
        try:
            _close_patch["window_geometry"] = bytes(self.saveGeometry().toBase64()).decode("ascii")
        except Exception:
            pass
        _sdlg = getattr(self, "_settings_dlg", None)
        if _sdlg is not None and getattr(_sdlg, "_ever_shown", False):
            try:
                _close_patch["settings_dialog_geometry"] = bytes(_sdlg.saveGeometry().toBase64()).decode("ascii")
                _sdlg._skip_geom_save = True
            except Exception:
                pass
        try:
            save_settings(_close_patch, self._settings_path)
        except Exception:
            pass
        self._hide_hover()
        try:
            self.hotkey_watcher.stop()
        except Exception:
            pass
        for sig, slot in (
            (self.hotkey_watcher.triggered, self._on_global_hotkey),
            (self.worker.detections, self.on_dets),
            (self.worker.auto_status, self.on_auto_status),
            (self.worker.ban_detected, self.on_ban_detected),
            (self.worker.match_ended, self.on_match_ended),
            (self.worker.autoroll_active_changed, self._on_autoroll_active_changed),
            (self.worker.autoroll_hud_changed, self._on_autoroll_hud_changed),
            (self.worker.dataset_hud_changed, self._on_dataset_hud_changed),
            (self.worker.dataset_state_changed, self._on_dataset_state_changed),
            (self.worker.brief_observed, self._on_brief_observed),
            (self.worker.round_observed, self._on_round_observed),
        ):
            try:
                sig.disconnect(slot)
            except Exception:
                pass
        if self._save_timer is not None and self._save_timer.isActive():
            self._save_timer.stop()
            self.save_squads()
        # 先停 Worker 再落盘修正表并释放 GDI 句柄；若被迫 terminate（可能持锁），跳过锁操作防死锁
        clean_stop = self.worker.stop()
        if clean_stop:
            try:
                self.core.save_fixes(force=True)       # OCR 错读修正表（陽星→陨星 …）落盘
            except Exception:
                pass
            for _fg_obj in (_FAST_GRAB, _CAP_FAST_GRAB):
                if _fg_obj is not None:
                    try:
                        _fg_obj.close()
                    except Exception:
                        pass
            try:
                pacts_core.shutdown_ocr_pool()
            except Exception:
                pass
        # Worker 已完全停止并落盘后，再释放单实例共享内存锁供管理员新进程接管
        if self._shared_mem is not None:
            try:
                self._shared_mem.detach()
            except Exception:
                pass
            self._shared_mem = None
        try:
            self.hover_card.close()
        except Exception:
            pass
        if getattr(self, "_update_ctrl", None) is not None:
            try:
                self._update_ctrl.shutdown()
            except Exception:
                pass
        if getattr(self, "_settings_dlg", None) is not None:
            try:
                self._settings_dlg.close()
            except Exception:
                pass
        if getattr(self, "obs_panel", None) is not None:
            try:
                self.obs_panel.shutdown()
            except Exception:
                pass
        if getattr(self, "enc_panel", None) is not None:
            try:
                self.enc_panel.stop_background_prewarm()
            except Exception:
                pass
        try:
            self.stop_app_prewarm()
        except Exception:
            pass
        try:
            if self.overlay._anim.isActive():
                self.overlay._anim.stop()
            if self.overlay._hud_timer.isActive():
                self.overlay._hud_timer.stop()
            if self.overlay._dataset_timer.isActive():
                self.overlay._dataset_timer.stop()
        except Exception:
            pass
        self.overlay.close()
        e.accept()
        # 关窗口就把进程收干净：QThread 还在跑会让 python 退不掉、在后台空转占 CPU
        QtWidgets.QApplication.instance().quit()


# ---- 启动 -------------------------------------------------------------------
LOG_MAX_BYTES = 4 * 1024 * 1024
_DIAG_LOCK = threading.Lock()


def _rotate_log(path, limit=LOG_MAX_BYTES):
    """日志超过上限就滚一份 .1 出来。Windows 下直接 os.replace 原子覆盖，不先删 .1 防失败丢备份。"""
    try:
        if os.path.exists(path) and os.path.getsize(path) > limit:
            os.replace(path, path + ".1")
    except OSError:
        pass


def _log_crash(exc_text):
    """把崩溃信息写到程序目录的 error.log：打包成 exe 后没有控制台，靠它定位问题。"""
    with _DIAG_LOCK:
        try:
            path = os.path.join(user_dir(), "error.log")
            _rotate_log(path)
            with open(path, "a", encoding="utf-8") as f:
                f.write("\n===== %s =====\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
                f.write(exc_text)
        except Exception:
            pass


def _enable_dpi_awareness():
    """让进程按物理像素工作，免得高 DPI 下 overlay 与截图对不上。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _install_crash_hooks():
    """把未捕获异常写进 error.log。

    PyQt5 中"槽函数里抛异常"会走 qFatal/abort（不经过这里），但工作线程里的异常、以及启动过程中的
    异常都会经过这两个钩子。打包版是 console=False，没有日志的话用户只会看到"双击没反应"。
    """
    def _hook(exc_type, exc, tb):
        try:
            import traceback
            _log_crash("".join(traceback.format_exception(exc_type, exc, tb)))
        except Exception:
            pass

    try:
        sys.excepthook = _hook
    except Exception:
        pass
    try:
        import threading

        def _thook(args):
            try:
                import traceback
                _log_crash("thread %s crashed: %s" % (
                    getattr(getattr(args, "thread", None), "name", "?"),
                    "".join(traceback.format_exception(
                        args.exc_type, args.exc_value, args.exc_traceback))))
            except Exception:
                pass

        threading.excepthook = _thook
    except Exception:
        pass


def _parse_cli_flags(argv):
    flags = {
        "relaunch_wait": False,
        "enable_auto_roll": False,
        "no_auto_elevate": False,
        "elevate_tried": False,
    }
    for a in (argv or [])[1:]:
        if a == "--relaunch-wait":
            flags["relaunch_wait"] = True
        elif a == "--enable-auto-roll":
            flags["enable_auto_roll"] = True
        elif a == "--no-auto-elevate":
            flags["no_auto_elevate"] = True
        elif a == "--elevate-tried":
            flags["elevate_tried"] = True
    return flags


def _should_auto_elevate(cli, cfg, is_admin_val):
    """判断启动阶段是否应自动发起一次 UAC 提权。

    - 常规路径：非管理员 + needs_auto_elevate(cfg) + 未传 --no-auto-elevate；
    - 旧启动器兜底：若由旧版根目录启动器无条件附带 --no-auto-elevate（但未传 --elevate-tried /
      --relaunch-wait），且 run_as_admin=True、auto_roll=False（旧启动器从未检查过 run_as_admin），
      则仍补弹一次 UAC，防止「默认以管理员身份运行」被旧启动器静默吞掉。
    """
    if is_admin_val or not needs_auto_elevate(cfg):
        return False
    if not (cli or {}).get("no_auto_elevate"):
        return True
    if (not (cli or {}).get("elevate_tried")
            and not (cli or {}).get("relaunch_wait")
            and bool((cfg or {}).get("run_as_admin"))
            and not bool((cfg or {}).get("auto_roll"))):
        return True
    return False


def _set_windows_app_id():
    """设置独立 Windows AppUserModelID，避免源码通过 pythonw 启动时任务栏显示默认 Python 图标。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Arknights.WeishuHelper.App")
    except Exception:
        pass


def main():
    _enable_dpi_awareness()
    _install_crash_hooks()
    _set_windows_app_id()
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, False)
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    # 全局：所有输入框（筛选搜索 / 重命名编队 / 图鉴搜索 / 种子输入等）↑ 光标到开头、↓ 光标到末尾
    install_line_edit_arrow_nav(app)
    _ic = load_app_icon()
    if not _ic.isNull():
        app.setWindowIcon(_ic)
    cli = _parse_cli_flags(sys.argv)

    # 单实例：重复双击不会再开第二个（共享内存锁 + 提示）。
    # 若是由「以管理员权限重启」拉起的新实例（--relaunch-wait），等待最多 16 秒让旧实例释放锁（覆盖 Worker/OCR 退出耗时）。
    shared = QtCore.QSharedMemory("stronghold-helper-planner")
    acquired = shared.create(1)
    if not acquired and cli["relaunch_wait"]:
        for _ in range(160):
            time.sleep(0.1)
            shared = QtCore.QSharedMemory("stronghold-helper-planner")
            if shared.create(1):
                acquired = True
                break
    if not acquired:
        QtWidgets.QMessageBox.information(None, "已经在运行", "卫戍助手已经开着了，别开第二个。")
        return 0
    # 源码正在被修改（我改 src/ 时会在 user_data/ 放一个 .dev_editing 标记）：
    # 这时候启动会加载"半成品"代码，采集/自动 D 都可能写坏数据。默认拒绝，用户可显式继续。
    try:
        _edit_mark = os.path.join(pacts_core.user_dir(), ".dev_editing")
    except Exception:
        _edit_mark = ""
    if _edit_mark and os.path.isfile(_edit_mark):
        _note = ""
        try:
            with open(_edit_mark, encoding="utf-8") as _f:
                _note = _f.read().strip()
        except Exception:
            pass
        _box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Warning, "源码正在被修改",
                                     "检测到源码正在被修改（user_data/.dev_editing 存在），"
                                     "现在启动会加载半成品代码，可能把采集数据写坏。\n\n"
                                     + (_note or "等改完再来开。"))
        _b_quit = _box.addButton("退出（等改完再开）", QtWidgets.QMessageBox.RejectRole)
        _b_go = _box.addButton("我确定要启动", QtWidgets.QMessageBox.AcceptRole)
        _box.setDefaultButton(_b_quit)
        _box.exec_()
        if _box.clickedButton() is not _b_go:
            if shared is not None and shared.isAttached():
                shared.detach()
            return 1
    # 按需自动提权（在加载耗时的 Core / RapidOCR 之前执行，避免启动两遍）：
    # 若用户开启了「默认以管理员身份运行」或「自动 D 牌」但当前非管理员，直接弹一次 UAC 一步提权；
    # 若用户在 UAC 点「否」取消，则优雅降级以普通权限继续启动，绝不报错或二次弹窗。
    _boot_cfg = load_settings(SETTINGS_FILE)
    _boot_adm = auto_flow.is_admin()
    _want_elev = _should_auto_elevate(cli, _boot_cfg, _boot_adm)
    Worker._diag(
        "boot: is_admin=%s want_elev=%s run_as_admin=%s auto_roll=%s "
        "no_auto_elev=%s elevate_tried=%s relaunch_wait=%s argv=%r" % (
            _boot_adm, _want_elev,
            bool(_boot_cfg.get("run_as_admin")), bool(_boot_cfg.get("auto_roll")),
            bool(cli["no_auto_elevate"]), bool(cli["elevate_tried"]),
            bool(cli["relaunch_wait"]), list(sys.argv),
        )
    )
    if _want_elev:
        if shared is not None and shared.isAttached():
            shared.detach()
        if auto_flow.relaunch_as_admin(
            ["--relaunch-wait", "--elevate-tried", "--no-auto-elevate"],
            log_fn=Worker._diag,
        ):
            return 0
        Worker._diag("boot: auto-elevate cancelled or failed, continuing as non-admin")
        shared = QtCore.QSharedMemory("stronghold-helper-planner")
        if not shared.create(1):
            QtWidgets.QMessageBox.information(None, "已经在运行", "卫戍助手已经开着了，别开第二个。")
            return 0
    try:
        core = Core()
        # rec 宽度 320→192：固定 192 宽让 ONNXRuntime 复用常驻内存计划；intra_op=3 配合 6 路并发
        # （3×6=18 线程，匹配 16 核 PC 避免 4×6=24 线程争抢），15 张实拍图零回归且 PC 端再提速 ~7%。
        engine = RapidOCR(intra_op_num_threads=3, rec_img_shape=[3, 48, 192])
        w = Planner(
            core, engine,
            shared_mem=shared,
            init_auto_roll=cli["enable_auto_roll"],
        )
        # 用 Start-Process / 计划任务启动时，Windows 会按启动信息执行第一次 ShowWindow，
        # 窗口可能一上来就是最小化的；显式恢复 + 前置。
        w.setWindowState(w.windowState() & ~QtCore.Qt.WindowMinimized | QtCore.Qt.WindowActive)
        w.show()
        w.raise_()
        w.activateWindow()
        return app.exec_()
    except Exception as e:
        import traceback
        _log_crash(traceback.format_exc())
        # exe 是 console=False：只 raise 的话双击之后"什么都不发生"，用户只会反复双击。
        try:
            QtWidgets.QMessageBox.critical(
                None, "启动失败",
                "卫戍助手没能启动：\n%s\n\n详细信息已写入程序目录的 error.log" % (e,))
        except Exception:
            pass
        return 1
    finally:
        if shared is not None and shared.isAttached():
            shared.detach()


if __name__ == "__main__":
    sys.exit(main())
