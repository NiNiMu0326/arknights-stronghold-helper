# -*- coding: utf-8 -*-
"""全局快捷键解析、录制弹窗与轻量前台监听（支持单键 / 组合键 / 鼠标侧键，零第三方依赖）。

仅在游戏窗口位于前台时响应触发，绝不全局吞键，不影响聊天、浏览器或规划器内输入。
"""
import ctypes
import sys
import threading
import time

from PyQt5 import QtCore, QtWidgets

import auto_flow
from ui_theme import TOKENS

DEFAULT_HOTKEYS = {
    "autoroll": "R",
    "capture": "T",      # 按 T 截取当前画面（观星识别：回合敌情 / 本局简报都走它）
}

_MOD_VK = {
    "Ctrl": 0x11,
    "Alt": 0x12,
    "Shift": 0x10,
}
_WIN_MOD_VKS = (0x5B, 0x5C)  # VK_LWIN / VK_RWIN：按下 Win+R 等系统快捷键时绝不误触默认热键

_KEY_TO_VK = {
    "Mouse3": 0x04,
    "Mouse4": 0x05,
    "Mouse5": 0x06,
    "Space": 0x20,
    "Tab": 0x09,
    "Backtick": 0xC0,
    "Minus": 0xBD,
    "Equal": 0xBB,
    "BracketLeft": 0xDB,
    "BracketRight": 0xDD,
    "Semicolon": 0xBA,
    "Quote": 0xDE,
    "Comma": 0xBC,
    "Period": 0xBE,
    "Slash": 0xBF,
    "Backslash": 0xDC,
    "Insert": 0x2D,
    "Delete": 0x2E,
    "Home": 0x24,
    "End": 0x23,
    "PageUp": 0x21,
    "PageDown": 0x22,
}
for _ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    _KEY_TO_VK[_ch] = ord(_ch)
for _ch in "0123456789":
    _KEY_TO_VK[_ch] = ord(_ch)
for _n in range(1, 13):
    _KEY_TO_VK["F%d" % _n] = 0x6F + _n

_DISPLAY_MAP = {
    "Mouse3": "鼠标中键",
    "Mouse4": "鼠标侧键1",
    "Mouse5": "鼠标侧键2",
    "Backtick": "`",
    "Minus": "-",
    "Equal": "=",
    "BracketLeft": "[",
    "BracketRight": "]",
    "Semicolon": ";",
    "Quote": "'",
    "Comma": ",",
    "Period": ".",
    "Slash": "/",
    "Backslash": "\\",
}

_QT_KEY_TO_NAME = {
    QtCore.Qt.Key_Space: "Space",
    QtCore.Qt.Key_Tab: "Tab",
    QtCore.Qt.Key_QuoteLeft: "Backtick",
    QtCore.Qt.Key_Minus: "Minus",
    QtCore.Qt.Key_Equal: "Equal",
    QtCore.Qt.Key_BracketLeft: "BracketLeft",
    QtCore.Qt.Key_BracketRight: "BracketRight",
    QtCore.Qt.Key_Semicolon: "Semicolon",
    QtCore.Qt.Key_Apostrophe: "Quote",
    QtCore.Qt.Key_Comma: "Comma",
    QtCore.Qt.Key_Period: "Period",
    QtCore.Qt.Key_Slash: "Slash",
    QtCore.Qt.Key_Backslash: "Backslash",
    QtCore.Qt.Key_Insert: "Insert",
    QtCore.Qt.Key_Delete: "Delete",
    QtCore.Qt.Key_Home: "Home",
    QtCore.Qt.Key_End: "End",
    QtCore.Qt.Key_PageUp: "PageUp",
    QtCore.Qt.Key_PageDown: "PageDown",
}
for _i in range(26):
    _QT_KEY_TO_NAME[QtCore.Qt.Key_A + _i] = chr(ord("A") + _i)
for _i in range(10):
    _QT_KEY_TO_NAME[QtCore.Qt.Key_0 + _i] = chr(ord("0") + _i)
for _i in range(1, 13):
    _QT_KEY_TO_NAME[getattr(QtCore.Qt, "Key_F%d" % _i)] = "F%d" % _i

# Windows 物理虚拟键码反查表（支持 Shift+1 / Shift+- 等移位符号键直接录键）
_VK_TO_NAME = {vk: name for name, vk in _KEY_TO_VK.items() if not name.startswith("Mouse")}


def normalize_hotkey(spec, fallback=""):
    """规范化热键字符串，如 'alt+p' -> 'Alt+P'，'mouse4' -> 'Mouse4'；无效或多主键返回 fallback。"""
    if not spec or not isinstance(spec, str):
        return fallback
    parts = [p.strip() for p in spec.replace(" ", "").split("+") if p.strip()]
    if not parts:
        return fallback
    mods = []
    main = None
    ci_lookup = {k.lower(): k for k in _KEY_TO_VK}
    for p in parts:
        pl = p.lower()
        if pl in ("ctrl", "control"):
            if "Ctrl" not in mods:
                mods.append("Ctrl")
        elif pl == "alt":
            if "Alt" not in mods:
                mods.append("Alt")
        elif pl == "shift":
            if "Shift" not in mods:
                mods.append("Shift")
        elif pl in ci_lookup:
            if main is not None:
                return fallback
            main = ci_lookup[pl]
        else:
            return fallback
    if not main:
        return fallback
    ordered_mods = [m for m in ("Ctrl", "Alt", "Shift") if m in mods]
    return "+".join(ordered_mods + [main])


def parse_hotkey(spec):
    """解析规范化热键为 (mod_vks_tuple, main_vk)；无效返回 None。"""
    norm = normalize_hotkey(spec)
    if not norm:
        return None
    parts = norm.split("+")
    main_vk = _KEY_TO_VK.get(parts[-1])
    if main_vk is None:
        return None
    mod_vks = tuple(_MOD_VK[m] for m in parts[:-1] if m in _MOD_VK)
    return mod_vks, main_vk


def resolve_bindings(mapping, log_fn=None):
    """把「可能撞键」的绑定表解析成实际生效的绑定。

    同一组 (修饰键, 主键) 绑给两个 action 时，同一次按键会触发两件事（UI 的 set_hotkey 拦得住，
    手改 settings.json 绕得过）。这里按「默认热键表顺序优先」去重：先到先得，后来者回落到它
    自己的默认键；默认键也被占了就干脆不绑（宁可不响应，也不要按 R 同时开自动 D 牌 + 观星截图）。

    返回 (specs, parsed)：
      specs  —— act -> 规范化后的按键字符串（已回落 / 已清空），UI 应该显示这个而不是配置文件原值
      parsed —— act -> (mod_vks, main_vk)，直接喂给监听器
    """
    mapping = mapping or {}
    order = list(DEFAULT_HOTKEYS) + [a for a in mapping if a not in DEFAULT_HOTKEYS]
    used = {}                 # parsed -> 已占用它的 action
    specs, parsed_out = {}, {}
    for act in order:
        if act not in mapping:
            continue
        spec = mapping[act]
        pr = parse_hotkey(spec)
        if pr is not None and pr in used:
            alt = DEFAULT_HOTKEYS.get(act) or ""
            alt_pr = parse_hotkey(alt) if alt else None
            if log_fn is not None:
                try:
                    log_fn("hotkey dedupe: %s=%s 与 %s 撞键，回落默认 %s"
                           % (act, spec, used[pr], alt or "不绑定"))
                except Exception:
                    pass
            if alt_pr is not None and alt_pr not in used:
                pr = alt_pr
                specs[act] = normalize_hotkey(alt, "")
            else:
                pr = None
                specs[act] = ""
        else:
            specs[act] = normalize_hotkey(spec, "")
        if pr is not None:
            parsed_out[act] = pr
            used[pr] = act
    return specs, parsed_out


def format_hotkey_label(spec):
    """返回用户易读的热键显示文案。"""
    norm = normalize_hotkey(spec)
    if not norm:
        return "未设置"
    parts = norm.split("+")
    parts[-1] = _DISPLAY_MAP.get(parts[-1], parts[-1])
    return "+".join(parts)


class GlobalHotkeyWatcher(QtCore.QObject):
    """独立线程轮询 Win32 键盘/鼠标侧键主键上升沿，仅在游戏窗口前台且修饰键匹配时触发。

    为什么不用 GUI 线程上的 QTimer（2026-11-29 改）：GUI 线程只要被一次长调用卡住
    （重建房间列表、写盘、兜底 OCR…），那个 16ms 定时器就整段停摆 —— 用户按 T 一点反应都没有，
    而 Worker 线程照常在 diag.log 里刷 poll 行，日志上完全看不出热键已经死了。
    改到独立线程后，GUI 再怎么卡也不影响按 T；轮询也压到 8ms（轻点不会漏）。

    只有一套通道：triggered（主动热键 R/T）。数据集采集曾经还有一个
    "被动观察关敌情面板键（W）"的通道，因为改成了"只提醒 + 玩家按 T"就整体删掉了。
    """

    triggered = QtCore.pyqtSignal(str)
    POLL_INTERVAL_SEC = 0.004     # 4ms 采样一次（平均 ~2ms 捕获按键上升沿，CPU 占用可忽略）
    STUCK_MOD_SEC = 3.0           # 修饰键连续"按下"超过这么久 = 卡键（Windows 吞掉 keyup 的经典状况）
    REJECT_LOG_GAP_SEC = 2.0      # "这次按键为什么没触发"的日志最小间隔，防刷屏

    def __init__(self, parent=None, foreground_fn=None, log_fn=None):
        super().__init__(parent)
        self._fg = foreground_fn or auto_flow.get_foreground_info
        self._log = log_fn or (lambda _m: None)
        self._lock = threading.Lock()
        self._bindings = {}       # action -> (mod_vks, main_vk)
        self._effective = {}      # action -> 生效的按键串（给人看/日志用）
        self._sync_hooks = {}     # action -> fn()，在热键线程确认前台为游戏后、emit 前立即同步执行（如按 T 瞬时冻帧）
        self._prev_main_down = {} # action -> bool（仅记录主键按下态，防 Ctrl+R 先松 Ctrl 误触 R）
        self._mod_since = {}      # mod_vk -> 第一次看到它"按着"的时刻（判卡键用）
        self._last_reject_log = 0.0
        self._stop_evt = threading.Event()
        self._thread = None
        self._user32 = ctypes.WinDLL("user32", use_last_error=True) if sys.platform == "win32" else None
        if self._user32 is not None:
            self._user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
            self._user32.GetAsyncKeyState.restype = ctypes.c_short

    def set_sync_hook(self, action, fn):
        """注册某个热键动作的同步前置钩子（运行在 hotkey-watch 线程，零 GUI/Worker 排队延迟）。"""
        with self._lock:
            if fn is None:
                self._sync_hooks.pop(action, None)
            else:
                self._sync_hooks[action] = fn

    def set_bindings(self, mapping):
        # 撞键去重与回落规则统一在 resolve_bindings 里（UI 侧也要用同一份结果，别写两遍）
        _specs, parsed = resolve_bindings(mapping, log_fn=self._log)
        init_down = {
            act: (self._is_vk_down(mvk) if self._user32 is not None else False)
            for act, (_m, mvk) in parsed.items()
        }
        with self._lock:
            self._prev_main_down = init_down
            self._bindings = dict(parsed)
            self._effective = dict(_specs)

    def start(self):
        if self._user32 is None:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._loop, name="hotkey-watch", daemon=True)
        self._thread.start()
        with self._lock:
            eff_snap = dict(self._effective)
        self._log("hotkey watcher started (thread): %s" % (eff_snap or {},))

    def stop(self):
        self._stop_evt.set()
        th, self._thread = self._thread, None
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=0.6)

    def _is_vk_down(self, vk):
        return bool(self._user32.GetAsyncKeyState(int(vk)) & 0x8000)

    def _loop(self):
        while not self._stop_evt.is_set():
            try:
                self._poll()
            except Exception as e:      # 任何意外都不许把监听线程打死（打死 = 热键全哑）
                try:
                    self._log("hotkey poll EXC %r" % (e,))
                except Exception:
                    pass
            self._stop_evt.wait(self.POLL_INTERVAL_SEC)

    def _log_reject(self, msg):
        """按键到了但没触发：按最小间隔记一条，下次排查直接看 diag.log 就知道卡在哪一步。"""
        now = time.monotonic()
        if (now - self._last_reject_log) < self.REJECT_LOG_GAP_SEC:
            return
        self._last_reject_log = now
        self._log(msg)

    def _poll(self):
        if self._user32 is None:
            return
        with self._lock:
            bindings = dict(self._bindings)
        if not bindings:
            return
        now = time.monotonic()
        all_mods = (0x11, 0x12, 0x10)
        # 记录每个修饰键"从什么时候开始一直按着"：按住超过 STUCK_MOD_SEC 判为卡键。
        # Alt+Tab / 切窗口时 Windows 偶尔吞掉 keyup，Alt 会永远显示"按着"，
        # 而这里要求"没绑的修饰键必须松开"，于是 T/R 全部静默失效（用户实际踩到过）。
        mod_down = {}
        for m in all_mods:
            d = self._is_vk_down(m)
            mod_down[m] = d
            if d:
                self._mod_since.setdefault(m, now)
            else:
                self._mod_since.pop(m, None)

        def _mods_ok(mod_vks):
            for m in all_mods:
                down = mod_down[m]
                if m in mod_vks:
                    if not down:
                        return False
                elif down and (now - self._mod_since.get(m, now)) < self.STUCK_MOD_SEC:
                    return False      # 刚按下的修饰键仍然严格排斥（组合键语义不变）
            return True

        win_down = any(self._is_vk_down(m) for m in _WIN_MOD_VKS)
        cur_down = {act: self._is_vk_down(main_vk) for act, (_m, main_vk) in bindings.items()}
        fired = []
        rejected_mods = []
        with self._lock:
            for act, (mod_vks, main_vk) in bindings.items():
                if self._bindings.get(act) != (mod_vks, main_vk):
                    continue
                main_down = cur_down[act]
                was_main_down = self._prev_main_down.get(act, False)
                self._prev_main_down[act] = main_down
                # 仅在主键自身刚按下（False -> True）且修饰键匹配（且未按 Win 键）时触发
                if main_down and not was_main_down and not win_down:
                    if _mods_ok(mod_vks):
                        fired.append(act)
                    else:
                        rejected_mods.append(act)
        if not fired and not rejected_mods:
            return
        try:
            is_game, fg_title, fg_proc = self._fg()
        except Exception:
            is_game, fg_title, fg_proc = False, "", ""
        if not fired:
            if is_game and rejected_mods:
                self._log_reject("hotkey %s ignored: 有别的修饰键正按着（Ctrl/Alt/Shift）"
                                 % ",".join(rejected_mods))
            return
        if not is_game:
            self._log_reject("hotkey %s ignored: 前台不是游戏 title=%r proc=%r"
                             % (",".join(fired), fg_title, fg_proc))
            return
        with self._lock:
            sync_hooks = dict(self._sync_hooks)
        for act in fired:
            hook = sync_hooks.get(act)
            if hook is not None:
                try:
                    hook()
                except Exception as e:
                    self._log("hotkey sync hook EXC %s: %r" % (act, e))
            self._log("hotkey fired: %s proc=%s title=%s" % (act, fg_proc, fg_title))
            self.triggered.emit(act)


class HotkeyCaptureButton(QtWidgets.QPushButton):
    """点击后录入任意单键、组合键或鼠标侧键（Esc 取消录入）。"""

    hotkey_changed = QtCore.pyqtSignal(str)

    def __init__(self, spec="", parent=None):
        super().__init__(parent)
        self._spec = normalize_hotkey(spec)
        self._capturing = False
        self.setFixedHeight(32)
        self.setMinimumWidth(180)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self._refresh_text()

    def spec(self):
        return self._spec

    def set_spec(self, spec):
        self._spec = normalize_hotkey(spec)
        self._capturing = False
        self._refresh_text()

    def _refresh_text(self, hint=""):
        if self._capturing:
            self.setText(hint or "请按下按键 / 组合键 / 鼠标侧键…")
            self.setStyleSheet(
                "border: 1.5px solid %s; color: %s;" % (TOKENS["accent_amber"], TOKENS["accent_amber"])
            )
        else:
            self.setText(format_hotkey_label(self._spec))
            self.setStyleSheet("")

    def _mods_from_qt(self, qt_mods):
        out = []
        if qt_mods & QtCore.Qt.ControlModifier:
            out.append("Ctrl")
        if qt_mods & QtCore.Qt.AltModifier:
            out.append("Alt")
        if qt_mods & QtCore.Qt.ShiftModifier:
            out.append("Shift")
        return out

    def mousePressEvent(self, e):
        btn = e.button()
        if not self._capturing:
            if btn == QtCore.Qt.LeftButton:
                self._capturing = True
                self.setFocus()
                self._refresh_text()
                e.accept()
                return
            super().mousePressEvent(e)
            return
        mouse_map = {
            QtCore.Qt.MiddleButton: "Mouse3",
            QtCore.Qt.XButton1: "Mouse4",
            QtCore.Qt.XButton2: "Mouse5",
        }
        if btn in mouse_map:
            mods = self._mods_from_qt(e.modifiers())
            self._spec = normalize_hotkey("+".join(mods + [mouse_map[btn]]))
            self._capturing = False
            self._refresh_text()
            self.hotkey_changed.emit(self._spec)
            e.accept()
            return
        if btn == QtCore.Qt.RightButton:
            self._capturing = False
            self._refresh_text()
            e.accept()
            return
        e.accept()

    def event(self, e):
        # 录键态下拦截 Tab/Backtab，防止被 Qt 焦点切换提前消费导致 Tab 无法录入
        if self._capturing and e.type() == QtCore.QEvent.KeyPress:
            if e.key() in (QtCore.Qt.Key_Tab, QtCore.Qt.Key_Backtab):
                self.keyPressEvent(e)
                return True
        return super().event(e)

    def keyPressEvent(self, e):
        if not self._capturing:
            super().keyPressEvent(e)
            return
        key = e.key()
        if key == QtCore.Qt.Key_Escape:
            self._capturing = False
            self._refresh_text()
            e.accept()
            return
        if key in (QtCore.Qt.Key_Control, QtCore.Qt.Key_Alt, QtCore.Qt.Key_Shift, QtCore.Qt.Key_Meta):
            e.accept()
            return
        name = self._name_from_event(e)
        if not name:
            # Enter / 方向键 / 小键盘键这类键：表里没有对应名字，以前既不录入也不退出录键态，
            # 按钮一直停在"请按下按键…"，用户以为程序卡住。现在保持录键态（可以直接接着按
            # 别的键），但按钮上明说这个键不支持；Esc / 右键仍然照常退出。
            self._refresh_text("这个键不支持，换个键或按 Esc 取消")
            e.accept()
            return
        mods = self._mods_from_qt(e.modifiers())
        self._spec = normalize_hotkey("+".join(mods + [name]))
        self._capturing = False
        self._refresh_text()
        self.hotkey_changed.emit(self._spec)
        e.accept()

    @staticmethod
    def _name_from_event(e):
        """按键事件 -> 键名；本程序不支持的键（Enter/方向键/小键盘键等）返回 None。

        Windows 下优先读物理虚拟键码（Shift+1 / Shift+- 等移位符号键也能准确录入），
        拿不到再回退 Qt key。
        """
        key = e.key()
        # 小键盘键一律算"不支持"：数字小键盘在 Qt 里报主键盘同码（Key_0..9），
        # 录成 "0" 之后监听侧查的是主键盘 VK（0x30），按小键盘永远触发不了——
        # 与其录一个不响应的键，不如当场说不支持（主键盘那排数字照常能录）。
        if e.modifiers() & QtCore.Qt.KeypadModifier:
            return None
        if sys.platform == "win32":
            try:
                nvk = int(e.nativeVirtualKey() or 0)
                if nvk in _VK_TO_NAME:
                    return _VK_TO_NAME[nvk]
            except Exception:
                pass
        return "Tab" if key == QtCore.Qt.Key_Backtab else _QT_KEY_TO_NAME.get(key)

    def focusOutEvent(self, e):
        if self._capturing:
            self._capturing = False
            self._refresh_text()
        super().focusOutEvent(e)
