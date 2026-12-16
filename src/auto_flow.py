# -*- coding: utf-8 -*-
"""卫戍协议自动化底层工具、对局结束被动监测（MatchEndWatcher）与商店自动 D 牌（AutoRollController）。

设计原则：
1. 自动 D 牌默认关闭，仅在用户于设置菜单主动开启后生效；开启时若当前非管理员权限，
   由 UI 弹窗引导「以管理员权限重启」（因明日方舟 PC 端要求管理员权限，普通权限点击会被 Windows UIPI 拦截）。
2. 纯读屏判断 + 标准 Win32 SendInput 点击（不改游戏内存、不注入进程）。
3. 仅在游戏/模拟器窗口处于前台且用户未在手动移动鼠标时点击，避免抢鼠标或误点其他软件。
4. 在非商店画面先做 <1ms 颜色/亮度预筛，仅命中候选时才跑一次 rec-only OCR（~8ms），用于被动监测对局结束。
"""
import ctypes
from ctypes import wintypes
import os
import random
import subprocess
import sys
import threading
import time

import cv2
import numpy as np


# ---- Windows 权限检测与管理员重启 -------------------------------------------
def is_admin():
    """当前进程是否具有管理员权限（Elevated）。"""
    if sys.platform != "win32":
        return True
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def build_relaunch_command(extra_args=None, frozen=None, executable=None, argv=None):
    """构造管理员重启所需的 (exe, params_str, workdir)，兼容源码与 PyInstaller 打包版。"""
    is_frozen = getattr(sys, "frozen", False) if frozen is None else bool(frozen)
    exe = executable or sys.executable
    args = list(argv if argv is not None else sys.argv)
    extra = [str(a) for a in (extra_args or ()) if a]

    # 剥离可能残留的旧重启参数，避免多次重启叠加重复标志
    _drop_exact = {
        "--relaunch-wait", "--enable-auto-roll", "--no-auto-elevate", "--elevate-tried",
    }
    rest = []
    for a in args[1:]:
        if a in _drop_exact:
            continue
        rest.append(a)

    if is_frozen:
        workdir = os.path.dirname(os.path.abspath(exe))
        params_list = rest + extra
    else:
        default_script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "planner_app.py")
        raw0 = str(args[0]).strip() if args and args[0] else ""
        if not raw0 or raw0.startswith("-"):
            script = default_script
        else:
            cand = os.path.abspath(raw0)
            script = cand if (argv is not None or os.path.isfile(cand)) else default_script
        workdir = os.path.dirname(script) or os.getcwd()
        params_list = [script] + rest + extra
    return exe, subprocess.list2cmdline(params_list), workdir


# ---- 模块级 Win32 DLL 单例缓存（避免高频轮询反复 WinDLL/LoadLibrary）----
_WIN32_LOCK = threading.Lock()
_WIN32_CACHE = None
_ADVAPI32_CACHE = None


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]


def _win32_dlls():
    """懒加载并缓存配置好完整 64 位 argtypes/restype 的 (user32, kernel32, shell32)。"""
    global _WIN32_CACHE
    if _WIN32_CACHE is not None:
        return _WIN32_CACHE
    if sys.platform != "win32":
        return None, None, None
    with _WIN32_LOCK:
        if _WIN32_CACHE is not None:
            return _WIN32_CACHE
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)

        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.WindowFromPoint.argtypes = [wintypes.POINT]
        user32.WindowFromPoint.restype = wintypes.HWND
        user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
        user32.GetAncestor.restype = wintypes.HWND
        user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
        user32.SendInput.restype = wintypes.UINT
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short

        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        shell32.ShellExecuteW.argtypes = [
            wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
            wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int,
        ]
        shell32.ShellExecuteW.restype = wintypes.HINSTANCE

        _WIN32_CACHE = (user32, kernel32, shell32)
        return _WIN32_CACHE


def _win32_advapi32():
    """懒加载并缓存配置好 64 位 OpenProcessToken 签名的 advapi32。"""
    global _ADVAPI32_CACHE
    if _ADVAPI32_CACHE is not None:
        return _ADVAPI32_CACHE
    if sys.platform != "win32":
        return None
    with _WIN32_LOCK:
        if _ADVAPI32_CACHE is not None:
            return _ADVAPI32_CACHE
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        advapi32.OpenProcessToken.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE),
        ]
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        _ADVAPI32_CACHE = advapi32
        return _ADVAPI32_CACHE


def relaunch_as_admin(extra_args=None, hwnd=None, log_fn=None):
    """通过 Windows UAC（ShellExecuteW 'runas'）以管理员权限启动新实例。

    返回 True 表示用户确认 UAC 且新进程已拉起；False 表示用户取消或拉起失败。
    """
    if sys.platform != "win32":
        return False
    exe, params, workdir = build_relaunch_command(extra_args=extra_args)
    try:
        _u32, _k32, shell32 = _win32_dlls()
        if shell32 is None:
            return False
        parent_hwnd = wintypes.HWND(int(hwnd)) if hwnd else None
        ctypes.set_last_error(0)
        rc = shell32.ShellExecuteW(parent_hwnd, "runas", exe, params, workdir, 1)
        err = ctypes.get_last_error()
        rc_i = int(rc or 0)
        ok = rc_i > 32
        if callable(log_fn):
            try:
                log_fn("relaunch_as_admin: ok=%s rc=%d err=%d exe=%r params=%r workdir=%r" % (
                    ok, rc_i, int(err or 0), exe, params, workdir))
            except Exception:
                pass
        return ok
    except Exception as _e:
        if callable(log_fn):
            try:
                log_fn("relaunch_as_admin: EXC %r exe=%r params=%r" % (_e, exe, params))
            except Exception:
                pass
        return False


# ---- 前台游戏窗口校验与安全点击（Win32 SendInput）----------------------------
# 严格按可执行文件名匹配游戏本体与常见安卓模拟器进程，绝不用窗口标题子串误放行
# 浏览器、编辑器、聊天软件、资源管理器或规划器自身窗口。
GAME_PROC_EXACT = frozenset((
    "arknights.exe",
    "mumuplayer.exe",
    "mumunxmain.exe",
    "nemuplayer.exe",
    "dnplayer.exe",
    "ldplayer.exe",
    "hd-player.exe",
    "bluestacks.exe",
    "nox.exe",
))
GAME_PROC_PREFIXES = (
    "mumuplayer",
    "mumunx",
    "nemuplayer",
    "ldbox",
    "dnplayer",
    "hd-player",
    "bluestacks",
)
GAME_PROC_EXCLUDE = (
    "installer",
    "updater",
    "uninstall",
    "manager",
    "helper",
    "launcher",
    "service",
    "daemon",
)
GAME_TITLE_EXACT = frozenset(("明日方舟", "arknights"))
SELF_TITLE_KEYWORDS = ("卫戍助手", "卫戍协议 · 阵容规划器", "阵容规划器")


def is_game_window(title, proc_name):
    """严格判断前台窗口是否为明日方舟本体或安卓模拟器（供热键与自动点击共用）。"""
    t = (title or "").strip()
    if any(k in t for k in SELF_TITLE_KEYWORDS):
        return False
    pl = os.path.basename((proc_name or "").strip()).lower()
    if pl:
        if pl in GAME_PROC_EXACT:
            return True
        if pl.endswith(".exe") and any(pl.startswith(p) for p in GAME_PROC_PREFIXES):
            return not any(ex in pl for ex in GAME_PROC_EXCLUDE)
        return False
    # 仅在系统无法查询进程名时，允许精确匹配完整标题（禁止子串匹配防误触）
    return t.lower() in GAME_TITLE_EXACT


def window_is_game_at(x, y):
    """屏幕点 (x, y) 正下方那个窗口是不是游戏本体/模拟器（前台不是游戏时的兜底判断）。

    为什么要这条：用户等房间时经常把焦点丢在规划器（或别的窗口）上，原先"前台必须是游戏"
    一刀切就把「准备就绪」这类点击全拒了 —— 实测 2026-11-30 00:03 两次尝试全被拒，用户以为功能
    根本没做。而只要**这个点本身**没被别的窗口盖住，点下去就是打在游戏窗口上（顺带把游戏切前台），
    是安全的；真被规划器盖住时必须继续拒绝（否则会点到规划器的复选框上）。
    本程序的 overlay 带 WS_EX_TRANSPARENT，WindowFromPoint 不会返回它，所以 HUD 不挡路。
    """
    if sys.platform != "win32":
        return False
    try:
        user32, kernel32, _s32 = _win32_dlls()
        if user32 is None:
            return False
        hwnd = user32.WindowFromPoint(wintypes.POINT(int(round(x)), int(round(y))))
        if not hwnd:
            return False
        root = user32.GetAncestor(hwnd, 2) or hwnd      # GA_ROOT=2：点到子窗口时退回顶层窗口
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(root, ctypes.byref(pid))
        if not pid.value or int(pid.value) == os.getpid():
            return False
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        hp = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not hp:
            return False
        try:
            sz = wintypes.DWORD(1024)
            pbuf = ctypes.create_unicode_buffer(1024)
            okq = kernel32.QueryFullProcessImageNameW(hp, 0, pbuf, ctypes.byref(sz))
            proc_name = os.path.basename(pbuf.value or "") if okq else ""
        finally:
            kernel32.CloseHandle(hp)
        return is_game_window("", proc_name)
    except Exception:
        return False


def get_foreground_info():
    """返回前台窗口信息 (is_game, title, proc_name)。"""
    if sys.platform != "win32":
        return False, "", ""
    try:
        user32, kernel32, _s32 = _win32_dlls()
        if user32 is None:
            return False, "", ""
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False, "", ""
        tlen = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if tlen > 0:
            buf = ctypes.create_unicode_buffer(tlen + 2)
            user32.GetWindowTextW(hwnd, buf, tlen + 1)
            title = buf.value or ""

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value and int(pid.value) == os.getpid():
            return False, title, ""

        proc_name = ""
        if pid.value:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            hp = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if hp:
                try:
                    sz = wintypes.DWORD(1024)
                    pbuf = ctypes.create_unicode_buffer(1024)
                    if kernel32.QueryFullProcessImageNameW(hp, 0, pbuf, ctypes.byref(sz)):
                        proc_name = os.path.basename(pbuf.value or "")
                finally:
                    kernel32.CloseHandle(hp)
        return is_game_window(title, proc_name), title, proc_name
    except Exception:
        return False, "", ""


def is_foreground_elevated_game():
    """检测当前前台是否为以管理员权限运行的游戏窗口（而本进程为普通权限）。

    在 Windows UIPI 机制下，普通权限进程调用 GetAsyncKeyState 无法读取高完整性（管理员）前台窗口的按键，
    导致游戏内按 T / R 热键完全收不到输入。这里仅做标准只读检测以向用户弹出明确提示。
    返回 (blocked: bool, proc_name: str, title: str)。
    """
    if sys.platform != "win32" or is_admin():
        return False, "", ""
    try:
        user32, kernel32, _s32 = _win32_dlls()
        if user32 is None:
            return False, "", ""
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False, "", ""
        tlen = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if tlen > 0:
            buf = ctypes.create_unicode_buffer(tlen + 2)
            user32.GetWindowTextW(hwnd, buf, tlen + 1)
            title = buf.value or ""
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value or int(pid.value) == os.getpid():
            return False, "", ""
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        hp = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        proc_name = ""
        open_err = ctypes.get_last_error() if not hp else 0
        if hp:
            try:
                sz = wintypes.DWORD(1024)
                pbuf = ctypes.create_unicode_buffer(1024)
                if kernel32.QueryFullProcessImageNameW(hp, 0, pbuf, ctypes.byref(sz)):
                    proc_name = os.path.basename(pbuf.value or "")
                if not is_game_window(title, proc_name):
                    return False, proc_name, title
                # 对更高完整性级别进程调用 OpenProcessToken(TOKEN_QUERY) 会稳定返回 ERROR_ACCESS_DENIED (5)
                advapi32 = _win32_advapi32()
                if advapi32 is None:
                    return False, proc_name, title
                TOKEN_QUERY = 0x0008
                htok = wintypes.HANDLE()
                ctypes.set_last_error(0)
                ok_tok = advapi32.OpenProcessToken(hp, TOKEN_QUERY, ctypes.byref(htok))
                if ok_tok:
                    kernel32.CloseHandle(htok)
                    return False, proc_name, title
                if ctypes.get_last_error() == 5:
                    return True, proc_name or title, title
            finally:
                kernel32.CloseHandle(hp)
        elif open_err == 5 and is_game_window(title, ""):
            return True, title, title
    except Exception:
        pass
    return False, "", ""


def get_cursor_pos():
    """获取当前物理屏幕鼠标坐标 (x, y)，失败返回 None。"""
    if sys.platform != "win32":
        return None
    try:
        user32, _k32, _s32 = _win32_dlls()
        if user32 is None:
            return None
        pt = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        pass
    return None


def _send_mouse_input(user32, ax, ay, flags):
    inp = _INPUT()
    inp.type = 0  # INPUT_MOUSE
    inp.u.mi = _MOUSEINPUT(ax, ay, 0, flags, 0, 0)
    return user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)) == 1


def _to_abs_desktop(user32, screen_x, screen_y):
    vx = user32.GetSystemMetrics(76)            # SM_XVIRTUALSCREEN
    vy = user32.GetSystemMetrics(77)            # SM_YVIRTUALSCREEN
    vw = max(1, user32.GetSystemMetrics(78))    # SM_CXVIRTUALSCREEN
    vh = max(1, user32.GetSystemMetrics(79))    # SM_CYVIRTUALSCREEN
    ax = max(0, min(65535, int(round((int(round(screen_x)) - vx) * 65535.0 / max(1, vw - 1)))))
    ay = max(0, min(65535, int(round((int(round(screen_y)) - vy) * 65535.0 / max(1, vh - 1)))))
    return ax, ay


def send_click(screen_x, screen_y, jitter=3, hold_sec=0.035):
    """用标准 Win32 SendInput 向物理坐标 (screen_x, screen_y) 发送一次左键点击。

    支持多显示器（VIRTUALDESK 坐标映射）；先移动并停顿 18ms 让 Unity UI 命中悬停，再按下并抬起。
    """
    if sys.platform != "win32":
        return False
    try:
        user32, _k32, _s32 = _win32_dlls()
        if user32 is None:
            return False
        jx = random.randint(-jitter, jitter) if jitter > 0 else 0
        jy = random.randint(-jitter, jitter) if jitter > 0 else 0
        ax, ay = _to_abs_desktop(user32, screen_x + jx, screen_y + jy)
        base = 0x8000 | 0x4000  # ABSOLUTE | VIRTUALDESK
        if not _send_mouse_input(user32, ax, ay, 0x0001 | base):
            return False
        time.sleep(0.018)
        if not _send_mouse_input(user32, ax, ay, 0x0002 | base):
            return False
        up_ok = False
        try:
            time.sleep(max(0.020, float(hold_sec)))
        finally:
            up_ok = bool(_send_mouse_input(user32, ax, ay, 0x0004 | base))
        return up_ok
    except Exception:
        return False


def send_move(screen_x, screen_y):
    """仅用 Win32 SendInput 将鼠标指针移动到物理坐标 (screen_x, screen_y)（不触发任何点击）。

    用于在点击刷新/买卡后将游戏内自绘大号光标移离按钮与卡槽，避免光标遮挡下一次识别。
    """
    if sys.platform != "win32":
        return False
    try:
        user32, _k32, _s32 = _win32_dlls()
        if user32 is None:
            return False
        ax, ay = _to_abs_desktop(user32, screen_x, screen_y)
        return _send_mouse_input(user32, ax, ay, 0x0001 | 0x8000 | 0x4000)
    except Exception:
        return False


def send_double_click(screen_x, screen_y, gap_sec=0.095):
    """在指定物理屏幕坐标连续点击两下（用于商店买卡：第一下切确认购买，第二下完成购买）。"""
    if not send_click(screen_x, screen_y, hold_sec=0.032):
        return False
    time.sleep(max(0.05, float(gap_sec)))
    return send_click(screen_x, screen_y, hold_sec=0.032)


# 拖拽（"把装备拖给干员"）的节奏：按住 → 分几步滑过去 → 在落点上停一下再松手。
# 松手太快游戏不认这个落点（实测会变成"取消拖拽"），所以 DRAG_DROP_SEC 不能省。
DRAG_STEPS = 5
DRAG_HOLD_SEC = 0.020
DRAG_MOVE_SEC = 0.085
DRAG_DROP_SEC = 0.045


def send_drag(screen_x0, screen_y0, screen_x1, screen_y1, steps=DRAG_STEPS):
    """按住左键从 (x0,y0) 拖到 (x1,y1) 再松手。返回是否把整套输入发出去了。

    游戏里的"使用装备"必须是真的按下-移动-抬起（点一下只会选中），所以这里手写 SendInput：
    先移过去停一下让 UI 吃到悬停，再按下，再分 steps 步滑到终点，停 DRAG_DROP_SEC 之后松手。
    """
    if sys.platform != "win32":
        return False
    try:
        user32, _k32, _s32 = _win32_dlls()
        if user32 is None:
            return False
        base = 0x8000 | 0x4000      # ABSOLUTE | VIRTUALDESK
        ax, ay = _to_abs_desktop(user32, screen_x0, screen_y0)
        if not _send_mouse_input(user32, ax, ay, 0x0001 | base):
            return False
        time.sleep(DRAG_HOLD_SEC)
        if not _send_mouse_input(user32, ax, ay, 0x0002 | base):   # LEFTDOWN
            return False
        up_ok = False
        try:
            n = max(1, int(steps))
            for i in range(1, n + 1):
                t = i / float(n)
                x = screen_x0 + (screen_x1 - screen_x0) * t
                y = screen_y0 + (screen_y1 - screen_y0) * t
                ax, ay = _to_abs_desktop(user32, x, y)
                _send_mouse_input(user32, ax, ay, 0x0001 | base)
                time.sleep(DRAG_MOVE_SEC / n)
            time.sleep(DRAG_DROP_SEC)
            ax, ay = _to_abs_desktop(user32, screen_x1, screen_y1)
        finally:
            up_ok = bool(_send_mouse_input(user32, ax, ay, 0x0004 | base))   # LEFTUP
        return up_ok
    except Exception:
        return False


def is_mouse_down(vk=0x01):
    """鼠标左键（默认）此刻是否按下 —— 挖矿模式"学一次拖拽"用，8~12ms 轮询足够。"""
    if sys.platform != "win32":
        return False
    try:
        user32, _k32, _s32 = _win32_dlls()
        if user32 is None:
            return False
        return bool(user32.GetAsyncKeyState(int(vk)) & 0x8000)
    except Exception:
        return False


# ---- 纯视觉检测（结算页按钮 / 点赞状态 / 同盟房间就绪人数）-------------------
def detect_br_teal_button(img):
    """快速检测右下角高饱和青绿色按钮（下一步 / 返回主页 / 回到同盟 / 可点的协议启动）。

    耗时 <1ms；在现有 70 张商店/战斗/桌面图上 0 误报。
    返回 dict(bbox=(x0,y0,x1,y1), center=(cx,cy), fill=float) 或 None。
    """
    if img is None or img.size == 0:
        return None
    H, W = img.shape[:2]
    if H < 180 or W < 320:
        return None
    rx0, ry0 = int(0.76 * W), int(0.86 * H)
    roi = img[ry0:H, rx0:W]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    mask = (
        (hsv[:, :, 0] >= 72) & (hsv[:, :, 0] <= 98)
        & (hsv[:, :, 1] >= 120) & (hsv[:, :, 2] >= 130)
    )
    fill = float(mask.mean())
    if fill < 0.16:
        return None
    num, _labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    best = None
    for i in range(1, num):
        x, y, w, h, area = stats[i]
        if w < int(0.11 * W) or h < int(0.042 * H):
            continue
        if best is None or area > best[4]:
            best = (x, y, w, h, area)
    if best is None:
        return None
    x, y, w, h, _ = best
    bx0, by0, bx1, by1 = rx0 + int(x), ry0 + int(y), rx0 + int(x + w), ry0 + int(y + h)
    return {
        "bbox": (bx0, by0, bx1, by1),
        "center": ((bx0 + bx1) / 2.0, (by0 + by1) / 2.0),
        "fill": fill,
    }


def _ocr_rec_text(crop, engine):
    """优先走 ~6ms rec-only OCR；置信度不足或空结果时回退 det+rec（若 det+rec 为空则保留首次 rec 候选）。"""
    if crop is None or crop.size == 0 or engine is None:
        return "", 0.0
    first_txt, first_cf = "", 0.0
    try:
        res, _ = engine(crop, use_det=False, use_cls=False, use_rec=True)
        if res and isinstance(res, list) and res[0]:
            first_txt = str(res[0][0] or "").strip()
            first_cf = float(res[0][1] or 0.0)
            if first_txt and first_cf >= 0.55:
                return first_txt, first_cf
    except Exception:
        pass
    try:
        res2, _ = engine(crop)
        if res2:
            # 按左边界从左到右拼接（如「下-」「步」->「下-步」）
            items = sorted(res2, key=lambda r: min(pt[0] for pt in r[0]))
            txt = "".join(str(r[1] or "").strip() for r in items)
            cf = min(float(r[2] or 0.0) for r in items)
            if txt:
                return txt, cf
    except Exception:
        pass
    return first_txt, first_cf


def classify_br_button_text(text):
    """把右下角按钮文字归类为 'next' | 'return' | 'start' | 'ready' | None。

    'ready' 是**房员视角**同盟房间右下角的绿色「准备就绪」（房主视角那里是「协议启动」）。
    「准备就绪」里没有「协议」「启动」，和 start 不冲突；但**已就绪后的「取消准备」绝不能归成
    ready**——点它等于把准备取消掉，会把队友一起坑了，所以见到「取消/终止/退出」直接当不认识的按钮。
    """
    t = re_clean(text)
    if not t:
        return None
    if "下一步" in t or ("下一" in t and "步" in t) or (t.startswith("下") and t.endswith("步") and len(t) <= 4):
        return "next"
    if ("返回" in t or "回到" in t) and ("主页" in t or "同盟" in t):
        return "return"
    if "协议启动" in t or ("协议" in t and "启动" in t):
        return "start"
    if "准备就绪" in t or ("准备" in t and "就绪" in t):
        if "取消" in t or "终止" in t or "退出" in t or "停止" in t:
            return None
        return "ready"
    return None


def re_clean(text):
    return "".join(ch for ch in str(text or "") if not ch.isspace() and ch not in "-_·.。，,")


def ocr_br_button(img, bbox, engine):
    """读取右下角按钮文字并归类，返回 (kind, text, conf)。"""
    H, W = img.shape[:2]
    x0, y0, x1, y1 = [int(v) for v in bbox]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(W, x1), min(H, y1)
    if x1 - x0 < 20 or y1 - y0 < 12:
        return None, "", 0.0
    crop = img[y0:y1, x0:x1]
    txt, cf = _ocr_rec_text(crop, engine)
    kind = classify_br_button_text(txt)
    if kind is None:
        # 按钮左侧带图标时 rec-only 偶发把图标读成噪字；裁掉左侧 28% 再试一次
        sub = crop[:, int((x1 - x0) * 0.25):]
        txt2, cf2 = _ocr_rec_text(sub, engine)
        kind2 = classify_br_button_text(txt2)
        if kind2 is not None:
            return kind2, txt2, cf2
    return kind, txt, cf


def _lobby_prefilter_pass(img):
    """<0.5ms 快速预筛：判断画面是否可能是同盟房间（按钮置灰、或房员视角只有「准备就绪」也要放行）。"""
    H, W = img.shape[:2]
    if H < 180 or W < 320:
        return False
    # 右上角「复制」按钮亮灰区域 (x=0.905..0.980, y=0.026..0.068)
    cp = img[int(0.026 * H):int(0.068 * H), int(0.905 * W):int(0.980 * W)]
    cp_hsv = cv2.cvtColor(cp, cv2.COLOR_BGR2HSV)
    cp_v = float(cp_hsv[:, :, 2].mean())
    cp_s = float(cp_hsv[:, :, 1].mean())
    if not (115.0 <= cp_v <= 240.0 and cp_s <= 30.0):
        # 房员视角的房间里**没有**右上角「同盟密钥 | 复制」那一栏（那是房主/邀请界面的东西），
        # 改成看顶部左侧「14:25 后同盟将自动销毁 / 当前延迟 33ms」那两行灰字：深色底 + 一行明亮灰字。
        # 这一步只负责“别在纯黑/战斗画面上白跑 OCR”，真正的确认仍然交给 detect_match_end_screen 的 OCR。
        tl_g = cv2.cvtColor(img[int(0.018 * H):int(0.060 * H), int(0.065 * W):int(0.260 * W)],
                            cv2.COLOR_BGR2GRAY)
        tl_ok = (tl_g.size > 0
                 and float(tl_g.mean()) >= 24.0
                 and float((tl_g > 150).mean()) >= 0.02)
        if not tl_ok:
            return False
    # 右下角「协议启动 / 准备就绪」所在区域（无论是灰色还是青绿色都有明显色块，不是纯黑）
    br = img[int(0.885 * H):int(0.975 * H), int(0.785 * W):int(0.990 * W)]
    br_v = float(cv2.cvtColor(br, cv2.COLOR_BGR2GRAY).mean())
    if br_v < 42.0:
        return False
    return True


def _is_briefing_or_prep_screen(img, engine=None):
    """检测当前画面是否为开局简报页 / 备战确认页（如「1/3 确认本局信息」、单人二选一等）。

    简报页右下角同样有一枚青绿「准备就绪」按钮，对局结束监测不能把简报页误当成回到同盟房间。
    """
    if img is None or img.size == 0:
        return False
    H, W = img.shape[:2]
    if H < 180 or W < 320:
        return False

    # 1) <1.5ms 纯像素几何预筛：命中核心盟约 + 附加盟约圆标排（终极模拟 / 极速模拟 / 单人二选一）
    try:
        import ban_tracker
        if ban_tracker.is_ban_screen_candidate(img) is not None:
            # 核心+附加圆标网格与 4 槽同盟房间完全互斥，直接命中免去一次 30~90ms OCR
            return True
    except Exception:
        pass

    if engine is None:
        return False

    # 2) 顶栏中部「1/3 确认本局信息 / 2/3 ... / 3/3 ...」（同盟房间该区域为深色背景，零 OCR 跳过）
    for rx0, rx1 in ((0.25, 0.52), (0.04, 0.32)):
        top_hdr = img[int(0.012 * H):int(0.088 * H), int(rx0 * W):int(rx1 * W)]
        if top_hdr.size > 0:
            tm_g = cv2.cvtColor(top_hdr, cv2.COLOR_BGR2GRAY)
            if float((tm_g > 140).mean()) >= 0.012:
                txt, _ = _ocr_rec_text(top_hdr, engine)
                cl = "".join(ch for ch in str(txt or "") if not ch.isspace())
                if any(k in cl for k in ("确认本局", "本局信息", "对局详情", "1/3", "2/3", "3/3", "简报")):
                    return True

    # 3) 左侧区块标题「核心盟约 / 附加盟约」（应对简报页滚动或动效帧）
    sec_hdr = img[int(0.14 * H):int(0.23 * H), int(0.05 * W):int(0.24 * W)]
    if sec_hdr.size > 0:
        sh_g = cv2.cvtColor(sec_hdr, cv2.COLOR_BGR2GRAY)
        if float((sh_g > 140).mean()) >= 0.012:
            txt2, _ = _ocr_rec_text(sec_hdr, engine)
            cl2 = "".join(ch for ch in str(txt2 or "") if not ch.isspace())
            if ("核心盟约" in cl2) or ("核心" in cl2 and "盟约" in cl2) or ("附加盟约" in cl2):
                return True

    return False


# ---- 对局结束被动监测（供自动清空本局禁用 / 本局有效自动 D 牌）------------------
def detect_match_end_screen(img, engine):
    """<1ms 预筛 + 单框 OCR 检测当前是否处于结算页（下一步/返回主页/回到同盟）或同盟房间。

    同盟房间两种按钮都算“已经出了本局”（进房间 = 上一局已结束）：房主看到「协议启动」（亮或置灰），
    房员看到「准备就绪」或已就绪后的「取消准备」。均按对局结束上报。
    """
    if img is None or img.size == 0 or engine is None:
        return None
    teal = detect_br_teal_button(img)
    if teal is not None:
        kind, txt, _cf = ocr_br_button(img, teal["bbox"], engine)
        if kind == "ready" and _is_briefing_or_prep_screen(img, engine):
            return None
        if kind in ("next", "return", "start", "ready"):
            return kind
        cl = re_clean(txt)
        if "取消" in cl and "准备" in cl and not _is_briefing_or_prep_screen(img, engine):
            return "ready"
    elif _lobby_prefilter_pass(img):
        H, W = img.shape[:2]
        br_bbox = (int(0.778 * W), int(0.878 * H), int(0.996 * W), int(0.985 * H))
        kind, txt, _cf = ocr_br_button(img, br_bbox, engine)
        cl = re_clean(txt)
        is_cancel_ready = (kind is None and "取消" in cl and "准备" in cl)
        if (kind in ("start", "ready") or is_cancel_ready) and not _is_briefing_or_prep_screen(img, engine):
            return kind or "ready"
    return None


class MatchEndWatcher:
    """后台轻量化监测对局结束（自动清空本局禁用、重置观星与本局有效自动 D 牌）。"""

    POLL_SEC = 0.60

    def __init__(self, clock_fn=None):
        self._clock = clock_fn or time.monotonic
        self._last_t = -1e9
        self._hits = 0
        self._fired_for_screen = False

    def reset_in_match(self):
        self._hits = 0
        self._fired_for_screen = False

    def needs_poll(self, active_watch):
        if not active_watch:
            return False
        return (self._clock() - self._last_t) >= self.POLL_SEC

    def step(self, img, engine, active_watch):
        if not active_watch or img is None or engine is None:
            return None
        now = self._clock()
        if (now - self._last_t) < self.POLL_SEC:
            return None
        self._last_t = now
        kind = detect_match_end_screen(img, engine)
        if kind is None:
            self._hits = 0
            self._fired_for_screen = False
            return None
        if self._fired_for_screen:
            return None
        self._hits += 1
        if self._hits >= 2:
            self._fired_for_screen = True
            return kind
        return None


# ---- 自动 D 牌（自动刷新商店 + 可选余额校验自动双击买卡）-------------------------
def detect_shop_refresh_button(img, row=None):
    """<1ms 定位商店右下角金黄色「刷新 (D)」按钮；返回 {bbox, center, rel} 或 None。

    抗游戏内自绘大号白色折纸光标遮挡：先提取高饱和金黄色掩膜（排除沙漠背景与灰按钮），
    再沿水平方向做形态学闭运算桥接被光标/黑图标斜劈开的左右两段黄色，并用原始掩膜的
    真实黄色面积与填充率双重校验防误报。
    """
    if img is None or img.size == 0:
        return None
    H, W = img.shape[:2]
    if H < 180 or W < 320:
        return None
    pitch = None
    if row is not None and row.get("pitch"):
        pitch = float(row["pitch"])
        rx0 = max(0, int(row["x1"] - 0.05 * pitch))
        rx1 = min(W, int(row["x1"] + 1.25 * pitch))
        ry0 = max(0, int(row["y0"] - 0.68 * pitch))
        ry1 = min(H, int(row["y0"] - 0.08 * pitch))
    else:
        rx0, rx1 = int(0.82 * W), W
        ry0, ry1 = int(0.56 * H), int(0.78 * H)
    if rx1 - rx0 < 40 or ry1 - ry0 < 24:
        return None
    roi = img[ry0:ry1, rx0:rx1]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    amask = (
        (hsv[:, :, 0] >= 14) & (hsv[:, :, 0] <= 32)
        & (hsv[:, :, 1] >= 155) & (hsv[:, :, 2] >= 120)
    )
    amask_u8 = amask.astype(np.uint8)
    # 水平桥接：将光标斜劈开的左右两段金黄重新连通为一个完整按钮，高度仅 3px 避免竖向粘连
    # 左右先补 pad 圈 0 再闭运算并裁回，避免 OpenCV 边界效应导致按钮右缘被膨胀外扩或被腐蚀截断
    kw = max(31, int(0.45 * pitch)) if pitch is not None else max(31, int(0.052 * W))
    kw = min(kw, max(31, (rx1 - rx0) // 2))
    pad = kw // 2 + 1
    padded = cv2.copyMakeBorder(amask_u8, 0, 0, pad, pad, cv2.BORDER_CONSTANT, value=0)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (kw, 3))
    bridged = cv2.morphologyEx(padded, cv2.MORPH_CLOSE, kernel)[:, pad:pad + amask_u8.shape[1]]

    num, labels, stats, _ = cv2.connectedComponentsWithStats(bridged)
    best = None
    # 当已知 row['pitch'] 时按卡距缩放尺寸下限，彻底适配桌面中的小窗口模拟器
    if pitch is not None:
        min_w = max(36, int(0.38 * pitch))
        min_h = max(18, int(0.16 * pitch))
        min_raw_area = max(320, int(0.022 * pitch * pitch))
    else:
        min_w = max(45, int(0.045 * W))
        min_h = max(24, int(0.035 * H))
        min_raw_area = max(750, int(0.00050 * W * H))
    for i in range(1, num):
        x, y, w, h, _area = stats[i]
        if w < min_w or h < min_h:
            continue
        sub_raw = (amask_u8[y:y + h, x:x + w] > 0) & (labels[y:y + h, x:x + w] == i)
        raw_area = int(sub_raw.sum())
        if raw_area < min_raw_area:
            continue
        ys, xs = np.where(sub_raw)
        tx0, tx1 = int(x + xs.min()), int(x + xs.max()) + 1
        ty0, ty1 = int(y + ys.min()), int(y + ys.max()) + 1
        tw, th = tx1 - tx0, ty1 - ty0
        if tw < min_w or th < min_h:
            continue
        if (raw_area / float(tw * th)) < 0.22:
            continue
        if best is None or raw_area > best[4]:
            best = (tx0, ty0, tw, th, raw_area)
    if best is None:
        return None
    x, y, w, h, _ = best
    bx0, by0, bx1, by1 = rx0 + int(x), ry0 + int(y), rx0 + int(x + w), ry0 + int(y + h)
    # 按钮上方带「1」金色六边形时会拉高 by0，点击纵坐标锚定在按钮主体中部，避免偏高蹭到六边形
    cx = (bx0 + bx1) / 2.0
    if pitch is not None and h > 0.33 * pitch:
        cy = float(by1) - min(h * 0.48, 0.16 * pitch)
    else:
        cy = (by0 + by1) / 2.0
    return {
        "bbox": (bx0, by0, bx1, by1),
        "center": (cx, cy),
        "rel": (bx0 / float(W), by0 / float(H), bx1 / float(W), by1 / float(H)),
    }


def detect_shop_free_refresh(img, row=None):
    """<0.3ms 纯视觉检测刷新按钮顶部「FREE xN」亮青绿霓虹免费刷新徽章。

    81 张全量实拍商店图实测：13 张 FREE 刷新图 neon_frac=0.041~0.043 / mint_frac=0.074~0.083，
    68 张非 FREE 图全部 <0.005（零交叉、零误报）。
    """
    if img is None or img.size == 0:
        return False
    H, W = img.shape[:2]
    if H < 180 or W < 320:
        return False
    if row is not None and row.get("pitch"):
        pitch = float(row["pitch"])
        x0 = max(0, int(row["x1"] + 0.25 * pitch))
        x1 = min(W, int(row["x1"] + 1.05 * pitch))
        y0 = max(0, int(row["y0"] - 0.72 * pitch))
        y1 = min(H, int(row["y0"] - 0.40 * pitch))
    else:
        x0, x1 = int(0.88 * W), int(0.99 * W)
        y0, y1 = int(0.60 * H), int(0.70 * H)
    if x1 - x0 < 24 or y1 - y0 < 12:
        return False
    roi = img[y0:y1, x0:x1]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    neon = float((
        (hsv[:, :, 0] >= 75) & (hsv[:, :, 0] <= 92)
        & (hsv[:, :, 1] >= 170) & (hsv[:, :, 2] >= 170)
    ).mean())
    if neon < 0.018:
        return False
    mint = float((
        (hsv[:, :, 0] >= 72) & (hsv[:, :, 0] <= 94)
        & (hsv[:, :, 1] >= 120) & (hsv[:, :, 2] >= 150)
    ).mean())
    dark = float((hsv[:, :, 2] < 45).mean())
    return (mint >= 0.035) and (dark >= 0.08)


def get_shop_park_pos(img, row=None):
    """计算点击刷新/买卡/收起后的安全停泊坐标 (px, py)（游戏画面坐标）。

    游戏内自绘大号白色折纸光标尖端位于 (px, py) 且主体向右下方展开 ~65×95px；
    将尖端停泊在游戏画面最右侧内沿（刷新按钮右边界之外、与刷新按钮等高），
    即可把整个光标主体移出按钮与商店卡槽区域，既零遮挡又不晃眼。
    """
    if img is None or img.size == 0:
        return None
    H, W = img.shape[:2]
    if H < 180 or W < 320:
        return None
    px = float(W - 4)
    if row is not None and row.get("pitch"):
        pitch = float(row["pitch"])
        py = float(row["y0"]) - 0.38 * pitch
        # 若窗口化布局刷新按钮未贴最右，则紧贴刷新按钮右外侧即可，无需多飞距离
        cand_x = float(row["x1"]) + 1.18 * pitch
        if cand_x < px:
            px = cand_x
    else:
        py = 0.67 * H
    px = max(8.0, min(float(W - 4), px))
    py = max(8.0, min(float(H - 8), py))
    return px, py


def read_shop_gold(img, engine, row=None):
    """读取商店右下角「收起」卡片上方黑底金框 `◆ N` 中的持有金币数；无法确认返回 None。"""
    if img is None or img.size == 0 or engine is None:
        return None
    H, W = img.shape[:2]
    if row is not None and row.get("pitch"):
        pitch = float(row["pitch"])
        # 紧贴最右侧卡槽右侧「收起」卡片上方的黑色胶囊，自适应 PC / MuMu / 窗口化
        gx0 = max(0, int(row["x1"] + 0.18 * pitch))
        gx1 = min(W, int(row["x1"] + 1.02 * pitch))
        gy0 = max(0, int(row["y0"] - 0.06 * pitch))
        gy1 = min(H, int(row["y0"] + 0.18 * pitch))
    else:
        gx0, gx1 = int(0.88 * W), int(0.99 * W)
        gy0, gy1 = int(0.71 * H), int(0.80 * H)
    if gx1 - gx0 < 24 or gy1 - gy0 < 14:
        return None
    crop = img[gy0:gy1, gx0:gx1]
    # 定位纯黑胶囊本体（V < 60），再裁掉左侧 40% 的金色菱形图标，保留清晰抗锯齿原字送 rec-only OCR
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    dark = hsv[:, :, 2] < 60
    ry = np.where(dark.mean(axis=1) > 0.25)[0]
    cx = np.where(dark.mean(axis=0) > 0.25)[0]
    if len(ry) >= 6 and len(cx) >= 20:
        pill = crop[int(ry[0]):int(ry[-1]) + 1, int(cx[0]):int(cx[-1]) + 1]
    else:
        pill = crop
    pw = pill.shape[1]
    if pw < 12:
        return None
    def _parse_gold_digits(raw_txt):
        if not raw_txt:
            return ""
        # 纯数字金币框内 RapidOCR 常将单独的 '0' 认成字母 'O'/'o'
        norm_txt = raw_txt.replace("O", "0").replace("o", "0")
        return "".join(c for c in norm_txt if c.isdigit())

    dig_roi = pill[:, int(pw * 0.40):]
    txt, _cf = _ocr_rec_text(dig_roi, engine)
    digits = _parse_gold_digits(txt)
    if not digits:
        # 兜底 1：保持 0.40 裁切避免吃到左侧菱形，2x 放大+留边可救回细小单字符 '0'
        try:
            up = cv2.resize(dig_roi, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
            up = cv2.copyMakeBorder(up, 6, 6, 10, 10, cv2.BORDER_REPLICATE)
            txt_up, _ = _ocr_rec_text(up, engine)
            digits = _parse_gold_digits(txt_up)
        except Exception:
            digits = ""
    if not digits:
        # 兜底 2：若 3 位数偏左，稍放宽左边界再读一次
        dig_roi2 = pill[:, int(pw * 0.30):]
        txt2, _ = _ocr_rec_text(dig_roi2, engine)
        digits = _parse_gold_digits(txt2)
    if not digits:
        return None
    try:
        val = int(digits)
        return val if 0 <= val <= 999 else None
    except ValueError:
        return None


def detect_shop_full_warning(img, engine, row=None):
    """检测商店卡牌行正上方橙色满位提示条：返回 'wp'(装备已满) | 'op'(干员已满) | None。

    先用 <1.2ms 橙色高饱和水平投影 + 白字占比预筛（普通沙漠/木板背景 0 误触发），
    仅命中橙色提示条时才做一次单行 rec-only OCR 区分装备已满 / 干员已满。
    """
    if img is None or img.size == 0 or engine is None:
        return None
    H, W = img.shape[:2]
    if H < 180 or W < 320:
        return None
    if row is not None and row.get("pitch"):
        pitch = float(row["pitch"])
        cx = 0.5 * (float(row["x0"]) + float(row["x1"]))
        rx0 = max(0, int(cx - 2.15 * pitch))
        rx1 = min(W, int(cx + 1.85 * pitch))
        ry0 = max(0, int(row["y0"] - 0.34 * pitch))
        ry1 = min(H, int(row["y0"] + 0.02 * pitch))
    else:
        pitch = W * 0.113
        rx0, rx1 = int(0.28 * W), int(0.72 * W)
        ry0, ry1 = int(0.68 * H), int(0.76 * H)
    if rx1 - rx0 < 100 or ry1 - ry0 < 16:
        return None

    roi = img[ry0:ry1, rx0:rx1]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    omask = (
        (hsv[:, :, 0] >= 13) & (hsv[:, :, 0] <= 24)
        & (hsv[:, :, 1] >= 165) & (hsv[:, :, 2] >= 165)
    )
    min_w = max(110, int(1.35 * pitch))
    row_counts = omask.sum(axis=1)
    active_rows = np.where(row_counts >= min_w)[0]
    min_h = max(10, int(0.08 * pitch))
    if len(active_rows) < min_h:
        return None
    # 取最长的连续行段，避免上方偶发橙色装饰干扰
    best_r0, best_r1 = int(active_rows[0]), int(active_rows[0])
    cur_r0, cur_r1 = best_r0, best_r0
    for r in active_rows[1:]:
        ri = int(r)
        if ri <= cur_r1 + 2:
            cur_r1 = ri
        else:
            if (cur_r1 - cur_r0) > (best_r1 - best_r0):
                best_r0, best_r1 = cur_r0, cur_r1
            cur_r0 = cur_r1 = ri
    if (cur_r1 - cur_r0) > (best_r1 - best_r0):
        best_r0, best_r1 = cur_r0, cur_r1
    y0_loc, y1_loc = best_r0, best_r1 + 1
    bh = y1_loc - y0_loc
    if bh < min_h or bh > max(64, int(0.32 * pitch)):
        return None

    band = omask[y0_loc:y1_loc, :]
    active_cols = np.where(band.mean(axis=0) >= 0.40)[0]
    if len(active_cols) < min_w:
        return None
    x0_loc, x1_loc = int(active_cols[0]), int(active_cols[-1]) + 1
    bw = x1_loc - x0_loc
    if bw < min_w or bw < bh * 4.5:
        return None

    sub_hsv = hsv[y0_loc:y1_loc, x0_loc:x1_loc]
    wfrac = float(((sub_hsv[:, :, 1] <= 70) & (sub_hsv[:, :, 2] >= 200)).mean())
    if not (0.015 <= wfrac <= 0.35):
        return None

    crop = roi[y0_loc:y1_loc, x0_loc:x1_loc]
    txt, _cf = _ocr_rec_text(crop, engine)
    if not txt:
        return None
    if "装备" in txt and ("满" in txt or "购买" in txt or "无法" in txt):
        return "wp"
    if "干员" in txt and ("满" in txt or "调度" in txt or "无法" in txt):
        return "op"
    return None


def get_shop_collapse_center(img, row=None):
    """计算商店右下角「收起 (A)」按钮的画面坐标 (cx, cy)，用于双击收起再展开以重置卡片确认/无法购买遮挡态。"""
    if img is None or img.size == 0:
        return None
    H, W = img.shape[:2]
    if H < 180 or W < 320:
        return None
    if row is not None and row.get("pitch"):
        pitch = float(row["pitch"])
        ch = max(40.0, float(row["y1"] - row["y0"]))
        cx = float(row["x1"]) + 0.56 * pitch
        cy = float(row["y0"]) + 0.68 * ch
    else:
        cx = 0.928 * W
        cy = 0.918 * H
    cx = max(4.0, min(float(W - 5), cx))
    cy = max(4.0, min(float(H - 5), cy))
    return cx, cy


def detect_shop_occluded_buy_state(img, engine, row, dets):
    """检测商店是否存在处于「确认购买」或「无法购买」遮挡态（导致原卡名无法识别）的卡槽。

    仅扫描 row['slots'] 中未被 dets 认出名字的槽位；全部槽位正常认出时 0ms 直接返回 None。
    返回 'confirm' | 'unbuyable' | None。
    """
    if img is None or img.size == 0 or engine is None or row is None:
        return None
    slots = row.get("slots") or []
    if not slots:
        return None
    H, W = img.shape[:2]
    y0, y1 = int(row["y0"]), int(row["y1"])
    ch = max(1, y1 - y0)
    det_cxs = [0.5 * (float(d["rect"][0]) + float(d["rect"][2])) for d in (dets or ())]
    pitch = float(row.get("pitch") or max(1, (slots[0]["x1"] - slots[0]["x0"])))

    for sl in slots:
        sx0, sx1 = int(sl["x0"]), int(sl["x1"])
        scx = 0.5 * (sx0 + sx1)
        if any(abs(scx - dcx) < 0.35 * pitch for dcx in det_cxs):
            continue
        cy0 = max(0, int(y0 + 0.72 * ch))
        cy1 = min(H, int(y0 + 0.93 * ch))
        cx0 = max(0, sx0 + int(0.06 * (sx1 - sx0)))
        cx1 = min(W, sx1 - int(0.06 * (sx1 - sx0)))
        if cx1 - cx0 < 20 or cy1 - cy0 < 12:
            continue
        crop = img[cy0:cy1, cx0:cx1]
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        v = hsv[:, :, 2]
        if int(v.max()) < 135 or float((v >= 130).mean()) < 0.012:
            continue
        txt, _cf = _ocr_rec_text(crop, engine)
        if not txt:
            continue
        if any(k in txt for k in ("确认购买", "确认购", "认购买")):
            return "confirm"
        if any(k in txt for k in ("无法购买", "无法购", "法购买")):
            return "unbuyable"
    return None


def detect_shop_pick_reward(img, row=None):
    """<1ms 检测碰牌合成二星后的「三选一」奖励商店（右侧「冻结」与「刷新」按钮同时呈暗灰禁用态）。

    普通商店即便 0 金币时「冻结(S)」按钮也保持亮青蓝色（f_teal > 0.25）；仅在三选一等强制自选奖励页，
    冻结与刷新两个按钮才会同时变灰（f_teal < 0.05 且两按钮区域灰像素占比均 >= 0.24）。
    """
    if img is None or img.size == 0 or row is None or not row.get("pitch"):
        return False
    H, W = img.shape[:2]
    if H < 180 or W < 320:
        return False
    pitch = float(row["pitch"])
    fx0 = max(0, int(row["x1"] - 0.85 * pitch))
    fx1 = min(W, int(row["x1"] + 0.08 * pitch))
    fy0 = max(0, int(row["y0"] - 0.78 * pitch))
    fy1 = min(H, int(row["y0"] - 0.16 * pitch))
    rx0 = max(0, int(row["x1"] + 0.05 * pitch))
    rx1 = min(W, int(row["x1"] + 1.15 * pitch))
    if fx1 - fx0 < 30 or rx1 - rx0 < 30 or fy1 - fy0 < 20:
        return False
    fhsv = cv2.cvtColor(img[fy0:fy1, fx0:fx1], cv2.COLOR_BGR2HSV)
    rhsv = cv2.cvtColor(img[fy0:fy1, rx0:rx1], cv2.COLOR_BGR2HSV)
    f_teal = float(((fhsv[:, :, 0] >= 82) & (fhsv[:, :, 0] <= 114)
                    & (fhsv[:, :, 1] >= 80) & (fhsv[:, :, 2] >= 75)).mean())
    if f_teal >= 0.06:
        return False
    f_gray = float(((fhsv[:, :, 1] <= 40) & (fhsv[:, :, 2] >= 45) & (fhsv[:, :, 2] <= 155)).mean())
    r_gray = float(((rhsv[:, :, 1] <= 40) & (rhsv[:, :, 2] >= 45) & (rhsv[:, :, 2] <= 155)).mean())
    r_amb = float(((rhsv[:, :, 0] >= 15) & (rhsv[:, :, 0] <= 30)
                   & (rhsv[:, :, 1] >= 150) & (rhsv[:, :, 2] >= 130)).mean())
    return (f_gray >= 0.24) and (r_gray >= 0.24) and (r_amb < 0.10)


class AutoRollController:
    """自动 D 牌控制器：支持两种启停模式、两档停止条件、满位保护、遮挡态收起恢复、稳态多帧确认与防连刷/防误买保护。"""

    # mining（挖矿）= 只买「见钱眼开玩偶」+ 买完立刻拖给干员用掉 + 继续免费刷新，
    # 走的是完全独立的一条快循环（mining_roll.MiningRoll），见该类顶部注释。
    MODES = ("single", "match", "mining")
    STOP_TIERS = ("any", "key")
    HIT_ACTIONS = ("stop", "buy")
    SPEED_TIERS = ("turbo", "balance", "safe")
    SPEED_LABELS = {"turbo": "快速", "balance": "均衡", "safe": "稳健"}

    # 点完点击后"至少等多久"的下限（秒）。真正的识别延迟不靠死等，而靠下面的自适应落定判据：
    # 每帧比一次卡牌行的 96x12 灰度指纹，连续两帧差 < settle_th 才算"翻牌动画已停"，
    # 停之前这一帧只等、不买也不刷新 —— 既不会把翻到一半的排当成"没目标"按 D，也不必为最坏情况死等。
    # 落定阈值是**实测**定的（user_data/diag.log 每帧 sig + autoroll settle 日志）：
    #   · 商店完全静止时的噪声底 1.5~10（高亮框淡入淡出被截进画面 / 卡槽 x0 抖 1~2px）
    #   · 翻牌动画 20~90
    # 所以阈值必须落在 10 附近；早期取 3~4 会被噪声底打成"永远在动"，每次都退化成 1.3~1.5s 的慢路径。
    SPEED_PROFILES = {
        #           刷新下限 买卡下限 收展下限 稳定帧 买卡停留 刷新停留 丢卡停留 落定帧 落定阈值 等待超时 金币缓存
        # refresh_gap 0.16 -> 0.10（2026-11-30）：防"旧帧当新店"靠的是 norm == _awaiting_refresh_from
        # 这条保护态 + 像素落定门，不靠这个固定等待；0.10 仍够盖住点击后抓到的那一两帧陈旧画面。
        "turbo":   dict(refresh_gap=0.10, buy_gap=0.28, collapse_gap=0.45, stable_frames=2,
                        stable_buy=0.10, stable_refresh=0.10, drop_hold=0.28,
                        settle_frames=1, settle_th=12.0, wait_timeout=1.20, gold_cache=0.70,
                        fb_frames=3, fb_dwell=0.22, pixel_gate=True),
        "balance": dict(refresh_gap=0.34, buy_gap=0.42, collapse_gap=0.58, stable_frames=2,
                        stable_buy=0.16, stable_refresh=0.18, drop_hold=0.42,
                        settle_frames=2, settle_th=10.0, wait_timeout=1.60, gold_cache=0.70,
                        fb_frames=3, fb_dwell=0.30, pixel_gate=True),
        # 稳健档 = **完全老版本行为**：关掉像素判定（不做落定/在动判断），固定 0.58s 死等 + 多帧稳态。
        # 留着它是给"新逻辑万一在这台机器上不灵"时的一个完全一致的对照/兜底。
        "safe":    dict(refresh_gap=0.58, buy_gap=0.48, collapse_gap=0.65, stable_frames=2,
                        stable_buy=0.18, stable_refresh=0.22, drop_hold=0.48,
                        settle_frames=0, settle_th=9.0, wait_timeout=1.60, gold_cache=0.0,
                        fb_frames=4, fb_dwell=0.34, pixel_gate=False),
    }
    # 翻牌动画期间"跳过这一帧的整排 OCR"：动画帧的识别结果必废，却要跑满 5 格 OCR（实测单帧 0.16~0.7s），
    # 一帧一帧等它跑完是最主要的耗时来源。跳过后按 60ms 轮询，动画一停立刻补一次正式识别。
    SKIP_OCR_MAX_FRAMES = 24        # 连续跳过上限（防极端画面一直"在动"把循环卡死）
    SKIP_OCR_TIMEOUT_RATIO = 0.85   # 距上次点 D 超过 wait_timeout 的这个比例就不再跳（让超时停手逻辑接手）
    SPEED_EXTRA_DELAY_MAX_MS = 600  # 手动"额外延迟"上限（叠加在刷新/买卡下限上）
    SETTLE_FP_SIZE = (96, 12)       # 落定指纹尺寸（和 Worker 的横幅指纹同口径，实测静止 <1.0 / 翻牌 20~90）
    SETTLE_OCR_FALLBACK = (3, 0.30)  # 落定兜底：同一排 OCR 连续 3 帧一致且停留 >=0.30s 就放行（防持续动效死等）
    SETTLE_MIN_GAP_SEC = 0.045    # 落定计数的时间门槛：与上一次"计入"的帧至少隔这么久才算新的一帧静止
    # 快速档（turbo）"连买后立刻按 D"时，两次双击之间 / 买完到按 D 之间留的间隔。
    # 太短会被购买动画吞掉第二次点击，太长就不"快速"了；0.14s 实测够用（也是原 turbo buy_gap 的一半）。
    BURST_BUY_GAP_SEC = 0.14
    # 「买买D」这一种例外要更松（用户 2026-11-30 报：第二张（干员）没买成，紧接着一个 D 就把它刷走了）：
    # 连买第二张之前、以及最后一张买完到按 D 之前都多留一点。**买D（一帧只买一张）不用动** ——
    # 那种情况从没见过失败，加延迟只会拖慢主要节奏。
    BURST_CHAIN_GAP_SEC = 0.24     # 连买里第二张双击之前的间隔（0.07 → 0.24）
    BURST_CHAIN_SETTLE_SEC = 0.24  # 连买最后一张买完 → 按 D 之间的间隔（0.14 → 0.24）

    MAX_COLLAPSE_RESETS = 2       # 同一卡面最多尝试收起展开恢复次数，避免异常死循环
    STABLE_FRAMES = 2             # 刷新/买卡前必须连续稳定识别至少 2 帧一致
    STABLE_BUY_SEC = 0.18         # 买卡前同排卡面需稳定持续的最短时间（= 稳健档）
    STABLE_REFRESH_SEC = 0.22     # 刷新前同排卡面需稳定持续的最短时间（避免翻牌未完漏认）
    DROP_HOLD_SEC = 0.48          # 存在未认出/丢弃槽位(drop>0)时，刷新前延长复核时间
    REFRESH_GAP_SEC = 0.58        # （稳健档）点完刷新后至少等待多久才接收新帧
    BUY_GAP_SEC = 0.48            # （稳健档）双击买卡后等待卡片消失与金币扣除落定
    COLLAPSE_RESET_GAP_SEC = 0.65 # （稳健档）双击右下角收起再展开后等待商店恢复再重新识别
    REFRESH_WAIT_TIMEOUT = 1.60   # 点刷新后若超过该时长商店仍未变化，则判定无变化安全停手（绝不连点二次刷新）
    HUD_ACTION_FLASH_SEC = 1.80   # 买卡/收起重置等瞬间动作在悬浮条上的展示时长
    HUD_STOP_TOAST_SEC = 2.60     # 自动停手后在游戏顶部留影展示原因的时长
    HUD_HOTKEY_STOP_SEC = 1.10    # 玩家按热键急停后的短暂确认反馈时长
    LEAVE_SHOP_DEBOUNCE_SEC = 0.85 # 连续不在商店超过该时长才切「待机中」，避免刷新翻牌动画单帧误闪

    def __init__(self, click_fn=None, dblclick_fn=None, collapse_fn=None,
                 move_fn=None, foreground_fn=None, clock_fn=None, log_fn=None,
                 drag_fn=None):
        self._lock = threading.Lock()
        self._enabled = False         # 总开关（需管理员权限，每次启动默认关闭）
        self._active = False          # 当前是否处于「自动 D 牌运行态」（快捷键一键启停）
        self._mode = "single"         # single(单次连续) | match(本局有效) | mining(挖矿)
        self._speed = "balance"       # turbo(快速) | balance(均衡) | safe(稳健)
        self._extra_delay_ms = 0      # 手动额外延迟（毫秒，叠加在刷新/买卡下限上，给"求稳"用户细调）
        self._stop_tier = "any"       # any(任意高亮) | key(仅关键卡)
        self._hit_action = "stop"     # stop(停下等手动) | buy(余额足够自动双击买卡)
        self._min_gold = 0            # 当前持有金币 <= min_gold 时停止自动刷新（默认 0）
        self._pending_buys = []       # 刚双击买过、还没核实"钱真的少了"的清单（防空手 D 走目标卡；同排连买不会互相覆盖）
        self._stop_full_wp = True     # 装备已满且刷到目标装备时停止（默认开启）
        self._stop_full_op = True     # 干员已满且刷到目标干员时停止（默认开启）
        self._hotkey_label = "R"

        self._click = click_fn or send_click
        self._dblclick = dblclick_fn or send_double_click
        self._drag = drag_fn or send_drag
        self._mining = None           # 懒加载的挖矿控制器（mining_roll.MiningRoll）
        self._collapse_dblclick = collapse_fn or (lambda x, y: send_double_click(x, y, gap_sec=0.22))
        self._move = move_fn if move_fn is not None else (send_move if click_fn is None else (lambda _x, _y: True))
        self._fg = foreground_fn or get_foreground_info
        self._clock = clock_fn or time.monotonic
        self._log = log_fn or (lambda _m: None)

        self._cooldown_until = 0.0
        self._awaiting_refresh_from = None
        self._refresh_sent_t = 0.0
        self._stable_norm = None
        self._stable_count = 0
        self._stable_since = 0.0
        self._collapse_reset_tries = 0
        self._collapse_reset_norm = None
        self._last_buy_sig = None
        self._bought_in_round = False
        self._last_wait_key = None
        self._run_gen = 0
        # 自适应落定追踪：卡牌行指纹 / 连续静止帧数 / 最近一次"画面在动"的时刻
        self._settle_fp = None
        self._settle_frames = 0
        self._settle_diff = -1.0
        self._settle_last_ft = None      # 上一帧的 frame_t（防同一帧被问两次把落定计数翻倍）
        self._settle_counted_ft = None   # 上一次"计入 still"或"判定在动"的 frame_t（落定判据的时间门槛基准）
        self._settle_last_moving = False
        self._skip_streak = 0            # 连续跳过 OCR 的帧数
        self._skipped_frames = 0         # 本轮（一次 D 之后）跳过的帧数，用于 diag
        self._gold_cache = (None, 0.0)   # (金币读数, 读取时刻)，min_gold=0 时复用以省每帧一次 rec OCR
        self._last_settle_ms = 0.0       # 上一次"等翻牌落定"的实际耗时（诊断/调档用）
        # 顶部动态 HUD 状态（供 Overlay 实时渲染，线程安全）
        self._hud_kind = "rolling"
        self._hud_title = ""
        self._hud_detail = ""
        self._hud_flash_title = ""
        self._hud_flash_detail = ""
        self._hud_flash_until = 0.0
        self._hud_stop_title = ""
        self._hud_stop_detail = ""
        self._hud_stop_until = 0.0
        self._leave_shop_since = None

    @property
    def enabled(self):
        with self._lock:
            return self._enabled

    @enabled.setter
    def enabled(self, val):
        mining_to_reset = None
        with self._lock:
            self._enabled = bool(val)
            if not self._enabled:
                self._active = False
                mining_to_reset = self._reset_run_locked()
                self._hud_stop_until = 0.0
                self._hud_flash_until = 0.0
        if mining_to_reset is not None:
            mining_to_reset.reset_run()

    @property
    def active(self):
        with self._lock:
            return self._enabled and self._active

    @property
    def mode(self):
        with self._lock:
            return self._mode

    @mode.setter
    def mode(self, m):
        if m in self.MODES:
            mining_to_reset = None
            with self._lock:
                if m != self._mode:
                    was_mining = (self._mode == "mining")
                    self._mode = m
                    if was_mining != (m == "mining"):
                        self._active = False
                    mining_to_reset = self._reset_run_locked()
            if mining_to_reset is not None:
                mining_to_reset.reset_run()

    @property
    def stop_tier(self):
        with self._lock:
            return self._stop_tier

    @stop_tier.setter
    def stop_tier(self, t):
        if t in self.STOP_TIERS:
            with self._lock:
                self._stop_tier = t

    @property
    def hit_action(self):
        with self._lock:
            return self._hit_action

    @hit_action.setter
    def hit_action(self, a):
        if a in self.HIT_ACTIONS:
            with self._lock:
                self._hit_action = a

    @property
    def speed(self):
        with self._lock:
            return self._speed

    @speed.setter
    def speed(self, val):
        if val in self.SPEED_TIERS:
            with self._lock:
                self._speed = val
                self._settle_fp = None
                self._settle_frames = 0
                self._settle_diff = -1.0
                self._settle_counted_ft = None

    @property
    def extra_delay_ms(self):
        with self._lock:
            return self._extra_delay_ms

    @extra_delay_ms.setter
    def extra_delay_ms(self, val):
        try:
            n = int(val or 0)
        except Exception:
            n = 0
        with self._lock:
            self._extra_delay_ms = max(0, min(self.SPEED_EXTRA_DELAY_MAX_MS, n))

    def _effective_speed_locked(self):
        """挖矿模式固定走快速档（turbo），其余模式按用户所选速度档位。调用方需持锁。"""
        return "turbo" if self._mode == "mining" else self._speed

    def _profile_locked(self):
        """当前档位的时间参数（已叠加手动额外延迟）。调用方需持锁。"""
        eff = self._effective_speed_locked()
        prof = dict(self.SPEED_PROFILES.get(eff) or self.SPEED_PROFILES["balance"])
        extra = self._extra_delay_ms / 1000.0
        if extra:
            prof["refresh_gap"] = prof["refresh_gap"] + extra
            prof["buy_gap"] = prof["buy_gap"] + extra
        return prof

    def profile(self):
        """线程安全的档位快照（给界面/测试看当前生效参数）。"""
        with self._lock:
            eff = self._effective_speed_locked()
            prof = self._profile_locked()
            prof["speed"] = eff
            prof["speed_label"] = self.SPEED_LABELS.get(eff, "")
            prof["extra_delay_ms"] = self._extra_delay_ms
            return prof

    @property
    def min_gold(self):
        with self._lock:
            return self._min_gold

    @min_gold.setter
    def min_gold(self, val):
        with self._lock:
            self._min_gold = max(0, min(99, int(val)))

    @property
    def stop_full_wp(self):
        with self._lock:
            return self._stop_full_wp

    @stop_full_wp.setter
    def stop_full_wp(self, val):
        with self._lock:
            self._stop_full_wp = bool(val)

    @property
    def stop_full_op(self):
        with self._lock:
            return self._stop_full_op

    @stop_full_op.setter
    def stop_full_op(self, val):
        with self._lock:
            self._stop_full_op = bool(val)

    def set_hotkey_label(self, label):
        with self._lock:
            self._hotkey_label = str(label or "R")

    def _reset_run_locked(self):
        self._run_gen += 1
        self._cooldown_until = 0.0
        self._awaiting_refresh_from = None
        self._refresh_sent_t = 0.0
        self._stable_norm = None
        self._stable_count = 0
        self._stable_since = 0.0
        self._collapse_reset_tries = 0
        self._collapse_reset_norm = None
        self._last_buy_sig = None
        self._bought_in_round = False
        self._pending_buys = []
        self._last_wait_key = None
        self._leave_shop_since = None
        self._settle_fp = None
        self._settle_frames = 0
        self._settle_diff = -1.0
        self._settle_counted_ft = None
        self._gold_cache = (None, 0.0)
        # 挖矿的标定（卡面模板 / 拖拽点）是长期数据，**只重置运行态**，绝不清标定；
        # 返回 self._mining 由调用方在释放 self._lock 后再调 reset_run()，杜绝与 MiningRoll._lock 的 AB-BA 死锁。
        return self._mining

    def _reset_stability(self):
        self._stable_norm = None
        self._stable_count = 0
        self._stable_since = 0.0

    def _reset_settle(self):
        self._settle_fp = None
        self._settle_frames = 0
        self._settle_diff = -1.0
        self._settle_last_ft = None
        self._settle_last_moving = False
        self._settle_counted_ft = None
        self._skip_streak = 0

    def _pending_buy_failed(self, gold_now):
        """核对"买过的每一张卡都真的扣了钱"，返回没扣钱的那条记录（全通过 / 清单为空 -> None）。

        清单按购买顺序存 {"text", "gold"(买之前读到的金币), "cost"(这一张的价)}：
        整批购买完成后的实测余额 gold_now 必须 <= 首条 gold - sum(cost)（若有未知价 cost<=0，
        则要求严格小于首条 gold - sum(已知 cost)）。金币读不到一律当失败（宁可停手也绝不按 D）。
        """
        pending = list(self._pending_buys)
        if not pending:
            return None
        if gold_now is None:
            return pending[0]
        try:
            obs = int(gold_now)
            start_gold = int(pending[0].get("gold"))
        except Exception:
            return pending[0]
        total_cost = 0
        has_unknown = False
        for e in pending:
            try:
                c = int(e.get("cost") or 0)
            except Exception:
                return e
            if c > 0:
                total_cost += c
            else:
                has_unknown = True
        if has_unknown:
            if obs >= start_gold - total_cost:
                return pending[0]
        elif obs > start_gold - total_cost:
            return pending[0]
        return None

    def _stop_pending_buy_failed(self, entry, gold_now, img, engine, row):
        """买卡后金币没少 -> 硬停（绝不能按 D：刚刷出来的目标卡会被刷走）。返回给界面的文案。"""
        full_kind = detect_shop_full_warning(img, engine, row)
        why = ("装备已满" if full_kind == "wp"
               else ("干员已满" if full_kind == "op" else "可能已满位"))
        if gold_now is None:
            why = "买卡后读不到金币"
        name = str((entry or {}).get("text") or "?")
        detail = "「%s」没买成（%s），已停手未刷新" % (name, why)
        # 必须硬停：装备/干员已满是持续状态，"暂停"下一帧就恢复、照样会把卡 D 走。
        self.stop_active("pending buy not verified: " + name,
                         hud_title="自动D牌已停下", hud_detail=detail)
        return "自动 D 牌: 购买「%s」没买成（%s，余额仍 %s），已停手未刷新（没有按 D，目标卡不会被刷走）" % (
            name, why, gold_now if gold_now is not None else "?")

    def _row_fp(self, img, row):
        """卡牌行缩略灰指纹（96x12，和 Worker 横幅指纹同口径）：用来判断翻牌动画是否落定，~0.3ms。"""
        if img is None or row is None:
            return None
        try:
            H, W = img.shape[:2]
            y0 = max(0, int(row["y0"]))
            y1 = min(H, int(row["y1"]))
            x0 = max(0, int(row["x0"]))
            x1 = min(W, int(row["x1"]))
            if y1 - y0 < 8 or x1 - x0 < 16:
                return None
            sub = img[y0:y1, x0:x1]
            if sub.size == 0:
                return None
            small = cv2.resize(sub, self.SETTLE_FP_SIZE, interpolation=cv2.INTER_AREA)
            return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
        except Exception:
            return None

    def _track_settle(self, img, row, prof, ft=None):
        """更新"连续静止帧数"：本帧与上一帧卡牌行指纹平均差 <= settle_th 才算一帧静止。

        实测（PC 全屏六格，diag 日志）：静止店噪声底 1.5~10（高亮框淡入淡出 + 卡槽抖动），
        翻牌动画 20~90 —— 阈值按档位落在 9~12。返回 True 表示这一帧和上一帧明显不同（画面还在动）。

        ft 相同则视为同一帧被问了两次（Worker 先探一次、step 再问一次），只算一次，避免落定计数翻倍。

        时间门槛（只改判据，不动轮询密度）：只有与上一次"计入"的帧（或上一次判定"在动"的帧）间隔
        >= SETTLE_MIN_GAP_SEC 才 +1。快速档 20ms 轮询时，模拟器 30fps（33ms/帧）常被截到同一张
        合成帧，逐像素差恒等于 0，逐对计数会立刻满足 settle_frames=1 而把翻到一半的排判成"落定"；
        加了门槛后 20ms 采样要跨过 3 次采集才算 1 帧落定、跨 5~6 次算 2 帧，而 60ms 以上的采样节奏
        与老逻辑完全一致（下一帧即 +1），不改变现有档位的实际等待时长。
        """
        if ft is not None and self._settle_last_ft is not None and abs(ft - self._settle_last_ft) < 1e-6:
            return bool(self._settle_last_moving)
        fp = self._row_fp(img, row)
        if fp is None:
            self._settle_fp = None
            self._settle_frames = 0
            self._settle_diff = -1.0
            self._settle_counted_ft = None
            moving = False
        else:
            prev = self._settle_fp
            self._settle_fp = fp
            if prev is None or prev.shape != fp.shape:
                self._settle_frames = 0
                self._settle_diff = -1.0
                self._settle_counted_ft = ft
                moving = False
            else:
                try:
                    d = float(np.abs(fp - prev).mean())
                except Exception:
                    d = -1.0
                self._settle_diff = d
                th = float(prof.get("settle_th") or 10.0)
                if d <= th:
                    base = self._settle_counted_ft
                    if ft is None or base is None or (ft - base) >= self.SETTLE_MIN_GAP_SEC:
                        self._settle_frames += 1
                        if ft is not None:
                            self._settle_counted_ft = ft
                    moving = False
                else:
                    self._settle_frames = 0
                    self._settle_counted_ft = ft      # 画面在动：静止必须从这一刻重新算起
                    moving = True
        if ft is not None:
            self._settle_last_ft = ft
            self._settle_last_moving = moving
        return moving

    def should_skip_ocr(self, img, row, frame_t=None):
        """翻牌动画期间要不要跳过这一帧的整排 OCR（Worker 每帧问一次）。

        只有"刚点过 D、正在等新商店落定"时才跳过；跳过的帧仍会更新落定指纹，
        所以动画一停就能在 60ms 内发现，再补一次正式识别。返回 True = 这一帧别跑 OCR。
        """
        with self._lock:
            if not (self._enabled and self._active):
                return False
            if self._awaiting_refresh_from is None:
                return False
            prof = self._profile_locked()
            if not prof.get("pixel_gate", True):
                return False        # 稳健档 = 老版本行为，不做像素判定
            now = self._clock()
            ft = now if frame_t is None else float(frame_t)
            # 兜底：拖太久就停止跳过，让 step() 的"刷新无变化"超时逻辑接手
            if (now - self._refresh_sent_t) > prof["wait_timeout"] * self.SKIP_OCR_TIMEOUT_RATIO:
                return False
            if self._skip_streak >= self.SKIP_OCR_MAX_FRAMES:
                return False
            moving = self._track_settle(img, row, prof, ft=ft)
            if moving:
                self._skip_streak += 1
                self._skipped_frames += 1      # 本轮（一次 D 之后）累计跳过的帧数，diag 的 sk= 用它
            else:
                self._skip_streak = 0
            return moving

    def _read_gold_quick(self, img, row, engine, ft, prof):
        """金币读数缓存：min_gold=0 时只有"刷新无变化/提示"用得上，没必要每帧跑一次 rec OCR。

        返回 (gold_or_None, fresh)。min_gold>0 的判定路径必须用 read_shop_gold 实时读，不走这里。
        """
        gold, t = self._gold_cache
        age = prof.get("gold_cache") or 0.0
        if age > 0.0 and gold is not None and (ft - t) < age:
            return gold, False
        g = read_shop_gold(img, engine, row)
        self._gold_cache = (g, ft)
        return g, True

    def _park_cursor(self, img, rect, row):
        """点击后把鼠标移到画面右侧安全停泊位，防止大号白色游戏光标遮挡按钮或新刷卡名。"""
        park = get_shop_park_pos(img, row)
        if park is None:
            return
        ox, oy = (int(rect[0]), int(rect[1])) if rect else (0, 0)
        try:
            self._move(ox + park[0], oy + park[1])
        except Exception:
            pass

    def _sleep_active(self, seconds):
        """分片 sleep：期间可被热键急停（别让一次长 sleep 把急停卡住）。返回是否仍然 active。

        计时用**真实**的 time.monotonic，不用注入的 clock_fn：验收脚本的 clock_fn 是"手动推进"的
        假时钟，用它计时会永远等不到时间到。
        """
        left = max(0.0, float(seconds))
        t0 = time.monotonic()
        while self.active:
            left = float(seconds) - (time.monotonic() - t0)
            if left <= 0:
                return True
            time.sleep(min(0.02, left))
        return False

    def _do_refresh_click(self, img, rect, row, ref, norm, prof, hud_detail, ref_rel,
                          is_free=False, tag="", run_gen=None):
        """真正按 D 并登记"刚刷新、等新商店落定"的保护态。返回 (msg, banner)。

        两条路共用这一份收尾：① 当前商店没目标（普通刷新）；② **快速档连买完立刻刷新**。
        保护态 / 冷却 / 各计数重置只在这里写一次——写漏一处就会二次连点 D，把刚刷出来的目标卡刷走。
        """
        with self._lock:
            if not (self._enabled and self._active):
                return None, None
            if run_gen is not None and self._run_gen != run_gen:
                return None, None
        ok, _warn = self._click_gate("点击刷新")
        if not ok:
            return _warn, None
        ox, oy = (int(rect[0]), int(rect[1])) if rect else (0, 0)
        rcx, rcy = ref["center"]
        ok = bool(self._click(ox + rcx, oy + rcy))
        if not ok:
            self.stop_active(
                "refresh click failed",
                hud_title="自动D牌已停下",
                hud_detail="点击刷新失败（请检查管理员权限）",
            )
            return "自动 D 牌: 点击刷新失败（请确认管理员权限）", None
        self._park_cursor(img, rect, row)
        sent_t = self._clock()
        with self._lock:
            if not (self._enabled and self._active) or (run_gen is not None and self._run_gen != run_gen):
                return None, None
            # 空店（norm == ()，一排买空或本帧 6 格全丢弃）也要进保护态：
            # "瞬态空帧绝不提前解除等待"就是靠这里存 () 才生效；存成 None 等于根本没有保护态，
            # 翻牌动画期间 OCR 继续返回空 → 稳态门就满足 → 随后二次按 D 把目标卡刷走。
            self._awaiting_refresh_from = norm
            self._refresh_sent_t = sent_t
            self._skip_streak = 0
            self._skipped_frames = 0
            self._bought_in_round = False
            self._pending_buys = []       # 已经按了 D：这一轮的买卡核实作废（新商店重新算）
            self._last_wait_key = None
            self._collapse_reset_tries = 0
            self._collapse_reset_norm = None
            self._reset_stability()
            self._settle_frames = 0
            self._settle_counted_ft = None
            self._gold_cache = (None, 0.0)
            self._cooldown_until = sent_t + prof["refresh_gap"]
        self._set_hud("rolling", "自动D牌中...", hud_detail)
        self._log("autoroll refresh%s%s at (%.0f,%.0f)"
                  % (" (FREE)" if is_free else "", (" [" + tag + "]") if tag else "",
                     ox + rcx, oy + rcy))
        return None, self.make_banner("rolling", ref_rel)

    def _click_gate(self, label):
        """点击前复查前台窗口：本帧识别要 0.16~0.7s，这期间用户切走窗口时绝不把点击送进别的前台。

        原来只在 step 入口查一次，期间切到另一个模拟器窗口就会把双击送进新前台。
        返回 (ok, 文案)；不 ok 时已经硬停。
        """
        try:
            is_game, _title, _proc = self._fg()
        except Exception:
            is_game = False
        if is_game:
            return True, None
        self.stop_active("foreground window changed before click (%s)" % label,
                         hud_title="自动D牌已停下", hud_detail="焦点窗口已切走，已停手")
        return False, "自动 D 牌: 焦点窗口已切走，已停手"

    def _mode_label_locked(self):
        return {"single": "单次连续", "match": "本局有效", "mining": "挖矿"}.get(self._mode, "")

    def _set_hud(self, kind, title, detail=""):
        with self._lock:
            self._hud_kind = str(kind or "rolling")
            self._hud_title = str(title or "")
            self._hud_detail = str(detail or "")

    def _flash_action(self, title, detail="", duration=None):
        dur = self.HUD_ACTION_FLASH_SEC if duration is None else float(duration)
        now = self._clock()
        with self._lock:
            self._hud_flash_title = str(title or "")
            self._hud_flash_detail = str(detail or "")
            self._hud_flash_until = now + max(0.2, dur)

    def _set_stop_toast_locked(self, title, detail="", duration=None):
        dur = self.HUD_STOP_TOAST_SEC if duration is None else float(duration)
        now = self._clock()
        self._hud_stop_title = str(title or "自动D牌已停下")
        self._hud_stop_detail = str(detail or "")
        self._hud_stop_until = now + max(0.2, dur)
        self._hud_flash_until = 0.0

    def awaiting_refresh(self):
        """是否正处在"刚按过 D、等新商店落定"的窗口里（Worker 据此复用上一帧的卡行位置）。"""
        with self._lock:
            return self._awaiting_refresh_from is not None

    def on_leave_shop(self):
        """不在商店界面时更新顶部悬浮提示为柔和待机态（切出游戏即时切；游戏内加防抖避开刷新翻牌瞬间）。"""
        with self._lock:
            if not (self._enabled and self._active):
                return
            hk = self._hotkey_label
            cool_until = self._cooldown_until
        is_game, _t, _p = self._fg()
        self._reset_stability()
        now = self._clock()
        if not is_game:
            self._leave_shop_since = None
            self._set_hud("standby", "自动D牌待机中", "切回游戏自动恢复 | %s关闭" % hk)
            return
        # 刷新/买卡/收起展开后的翻牌过渡动画常有 1~2 帧短暂 row=None：冷却期与防抖期内绝不误闪「待机中」
        if now < (cool_until + 0.35):
            self._leave_shop_since = None
            return
        if self._leave_shop_since is None:
            self._leave_shop_since = now
            return
        if (now - self._leave_shop_since) < self.LEAVE_SHOP_DEBOUNCE_SEC:
            return
        self._set_hud("standby", "自动D牌待机中", "进入商店自动继续 | %s关闭" % hk)

    def get_hud_state(self, now=None):
        """返回供游戏上方悬浮条实时渲染的结构化状态字典。"""
        t = self._clock() if now is None else float(now)
        with self._lock:
            if self._enabled and self._active:
                if self._hud_kind == "rolling" and t < self._hud_flash_until and self._hud_flash_title:
                    return {
                        "visible": True,
                        "kind": "action",
                        "title": self._hud_flash_title,
                        "detail": self._hud_flash_detail,
                        "ttl": max(0.0, self._hud_flash_until - t),
                    }
                title = self._hud_title or "自动D牌中..."
                detail = self._hud_detail
                if not detail and self._hud_kind == "rolling":
                    if self._mode == "mining":
                        detail = "挖矿 | 按 %s 急停" % self._hotkey_label
                    else:
                        detail = "%s·%s | 按 %s 急停" % (
                            self._mode_label_locked(),
                            self.SPEED_LABELS.get(self._speed, ""),
                            self._hotkey_label,
                        )
                return {
                    "visible": True,
                    "kind": self._hud_kind or "rolling",
                    "title": title,
                    "detail": detail,
                    "ttl": 0.0,
                }
            if t < self._hud_stop_until and self._hud_stop_title:
                return {
                    "visible": True,
                    "kind": "stopped",
                    "title": self._hud_stop_title,
                    "detail": self._hud_stop_detail,
                    "ttl": max(0.0, self._hud_stop_until - t),
                }
            return {"visible": False, "kind": "idle", "title": "", "detail": "", "ttl": 0.0}

    def toggle_active(self):
        """热键一键开始 / 急停。返回 (new_active, status_msg)。"""
        mining_to_reset = None
        with self._lock:
            if not self._enabled:
                return False, "自动 D 牌总开关未开启（请在右上角设置中开启）"
            self._active = not self._active
            mining_to_reset = self._reset_run_locked()
            hk = self._hotkey_label
            mode_zh = self._mode_label_locked()
            speed_zh = self.SPEED_LABELS.get(self._speed, "")
            mode_part = mode_zh if self._mode == "mining" else "%s·%s" % (mode_zh, speed_zh)
            if self._active:
                self._hud_stop_until = 0.0
                self._hud_flash_until = 0.0
                self._hud_kind = "rolling"
                self._hud_title = "挖矿中..." if self._mode == "mining" else "自动D牌中..."
                self._hud_detail = "%s | 按 %s 急停" % (mode_part, hk)
                res = (True, "自动 D 牌已启动（%s，按 %s 急停）" % (mode_part, hk))
            else:
                self._set_stop_toast_locked("自动D牌已急停", "按 %s 可随时重新启动" % hk, self.HUD_HOTKEY_STOP_SEC)
                res = (False, "自动 D 牌已急停")
        if mining_to_reset is not None:
            mining_to_reset.reset_run()
        return res

    def stop_active(self, reason="", hud_title=None, hud_detail=None):
        mining_to_reset = None
        with self._lock:
            was = self._active
            self._active = False
            mining_to_reset = self._reset_run_locked()
            if was and (hud_title or hud_detail):
                self._set_stop_toast_locked(hud_title or "自动D牌已停下", hud_detail or "")
        if mining_to_reset is not None:
            mining_to_reset.reset_run()
        if was and reason:
            self._log("autoroll stop: " + reason)
        return was

    def on_match_end(self):
        """本局结束：若处于「本局有效」或「单次连续」模式，自动关闭运行态。"""
        mining_to_reset = None
        msg = None
        with self._lock:
            if self._mode in ("match", "single", "mining") and self._active:
                self._active = False
                mining_to_reset = self._reset_run_locked()
                self._set_stop_toast_locked("自动D牌已关闭", "本局结束已自动停止")
                msg = "本局结束，已自动关闭自动 D 牌"
        if mining_to_reset is not None:
            mining_to_reset.reset_run()
        return msg

    # ---- 挖矿模式（mining）对外接口 -----------------------------------------
    @property
    def mining(self):
        """挖矿控制器（懒加载：只有真用到才去读 user_data/mining.json 里的标定）。"""
        if self._mining is None:
            with self._lock:
                if self._mining is None:
                    from mining_roll import MiningRoll
                    self._mining = MiningRoll(self)
        return self._mining

    @property
    def turbo_mode(self):
        """当前是不是"快速档"（Worker 据此允许整店复用卡行几何，省掉每轮 40~84ms 的整屏找行）。"""
        with self._lock:
            return bool(self._enabled and self._active
                        and (self._speed == "turbo" or self._mode == "mining"))

    @property
    def mining_mode(self):
        """当前触发模式是不是挖矿（Worker 据此切到 12ms 快循环、完全跳过整排 OCR）。"""
        with self._lock:
            return self._mode == "mining"

    def mining_step(self, img, rect, row, frame_t=None, engine=None):
        """挖矿态每帧推进（Worker 调用）。返回 (status_msg, banner)，与 step() 同一套协议。

        engine 是 Worker 的 RapidOCR 引擎：挖矿只在"卡面像玩偶"的候选上用它读一次卡名
        （防买错「精打细算玩偶」），平时一帧都不碰 OCR。
        """
        with self._lock:
            if not (self._enabled and self._active and self._mode == "mining"):
                return None, None
            ft = self._clock() if frame_t is None else float(frame_t)
        return self.mining.step(img, rect, row, ft, engine=engine)

    @staticmethod
    def mining_poll_ms():
        """挖矿态的轮询间隔（毫秒）。翻牌动画就那么短，12ms 一轮才抢得到。"""
        from mining_roll import POLL_MS
        return POLL_MS

    def mining_clear(self):
        """忘掉挖矿标定（卡面模板 + 拖拽点），下一次进商店重新手动标一次。"""
        return self.mining.clear_calibration()

    def mining_state_text(self):
        try:
            return self.mining.state_text()
        except Exception:
            return ""

    def make_banner(self, state="rolling", refresh_rel=None, note=""):
        with self._lock:
            if not (self._enabled and self._active):
                return None
            hk = self._hotkey_label
            mode_short = {"single": "单次", "match": "本局", "mining": "挖矿"}.get(self._mode, "")
        if state == "waiting":
            txt = note or ("等待选购 [%s关闭]" % hk)
        else:
            txt = "自动D牌中(%s) [%s急停]" % (mode_short, hk)
        return {"active": True, "state": state, "text": txt, "refresh_rel": refresh_rel}

    @staticmethod
    def _shop_norm(dets):
        return tuple(sorted((int(round(((d["rel"][0] + d["rel"][2]) * 0.5) * 100)), d["text"]) for d in dets))

    def step(self, img, rect, row, dets, pool, key_pool, price_map, engine, frame_t=None, dropped=0):
        """在商店帧推进自动 D 牌状态。返回 (status_msg_or_None, banner_dict_or_None)。

        frame_t: 该帧截图采集时刻（monotonic），用于严格拒绝点击冷却期内抓到的旧画面。
        dropped: 本帧商店识别中未能匹配词表而丢弃的槽位数，>0 时刷新前延长复核避免漏认。
        """
        with self._lock:
            if not (self._enabled and self._active):
                return None, None
            mode = self._mode
            stop_tier = self._stop_tier
            hit_action = self._hit_action
            min_gold = self._min_gold
            stop_full_wp = self._stop_full_wp
            stop_full_op = self._stop_full_op
            speed = self._speed          # 快速档要"连买+立刻 D"，档位在这里取一份快照
            hk = self._hotkey_label
            mode_zh = self._mode_label_locked()
            prof = self._profile_locked()
            speed_zh = self.SPEED_LABELS.get(self._speed, "")
            run_gen = self._run_gen

        if mode == "mining":
            # 挖矿模式一概不走这条 OCR 判定路线：Worker 会用 mining_step() 跑独立快循环
            return None, None

        roll_detail = "%s·%s | 按 %s 急停" % (mode_zh, speed_zh, hk)

        is_game, title, proc = self._fg()
        if not is_game:
            self._reset_stability()
            self._reset_settle()
            self._set_hud("standby", "自动D牌待机中", "切回游戏自动恢复 | %s关闭" % hk)
            return None, self.make_banner("waiting", None, "切回游戏恢复自动D牌 [%s关闭]" % hk)

        if row is None:
            self._reset_settle()
            self.on_leave_shop()
            return None, None
        self._leave_shop_since = None
        ref = detect_shop_refresh_button(img, row) if img is not None else None
        ref_rel = ref["rel"] if ref else None

        now = self._clock()
        ft = now if frame_t is None else float(frame_t)
        # 自适应落定追踪（每帧 ~0.3ms）：先记下"这一帧画面还在不在动"，冷却期内的帧也要记，
        # 否则翻牌动画停了以后还要再等两帧才能确认。稳健档关掉像素判定（=老版本行为）。
        pixel_gate = bool(prof.get("pixel_gate", True))
        moving = self._track_settle(img, row, prof, ft=ft) if pixel_gate else False
        # 严格按抓屏时刻校验冷却：上一次点击动画尚未开始前抓到的旧图绝不参与稳态累计或点击决策
        if ft < self._cooldown_until:
            self._set_hud("rolling", "自动D牌中...", roll_detail)
            return None, self.make_banner("rolling", ref_rel)

        # 筛选当前排命中的目标卡（关键档位 or 全部高亮）
        want_set = key_pool if stop_tier == "key" else pool
        targets = [d for d in (dets or ()) if d["text"] in want_set]
        norm = self._shop_norm(dets or ())

        # 多帧稳态追踪：同一排卡面（含买剩 0~1 张卡时的空 norm=()）均累计稳定帧与停留时长
        if self._stable_norm is not None and norm == self._stable_norm:
            self._stable_count += 1
        else:
            self._stable_norm = norm
            self._stable_count = 1
            self._stable_since = ft
        stable_dwell = max(0.0, ft - self._stable_since)

        # 落定兜底：同一排 OCR 连续 N 帧一致且停留够久 —— 防止商店存在持续动效（指纹一直抖）时永远等不到"静止"
        fb_frames = int(prof.get("fb_frames") or self.SETTLE_OCR_FALLBACK[0])
        fb_dwell = float(prof.get("fb_dwell") or self.SETTLE_OCR_FALLBACK[1])
        ocr_settled = (self._stable_count >= fb_frames and stable_dwell >= fb_dwell)

        # 若刚点过刷新，必须等待商店真正换牌：绝不对同一排旧商店二次连点刷新，也不在未换牌前误买；
        # 瞬态空帧（norm == ()）绝不提前解除等待态，防绕过等待超时停手机制。
        if self._awaiting_refresh_from is not None:
            if (not norm) or (norm == self._awaiting_refresh_from):
                if (now - self._refresh_sent_t) >= prof["wait_timeout"]:
                    with self._lock:
                        if not (self._enabled and self._active) or self._run_gen != run_gen:
                            return None, None
                    self.stop_active(
                        "refresh had no effect (likely out of gold)",
                        hud_title="自动D牌已停下",
                        hud_detail="刷新无变化（可能金币不足）",
                    )
                    return "自动 D 牌: 刷新后商店无变化（可能金币不足），已自动停止", None
                self._set_hud("rolling", "自动D牌中...", roll_detail)
                return None, self.make_banner("rolling", ref_rel)
            # 换牌了，但翻牌动画可能还在跑：动画期间这一帧绝不当成新商店（不清冷却、不买、不刷），
            # 否则"翻到一半只读出 2~3 张"会被误判成"没有目标"直接按 D 刷掉。
            if pixel_gate and self._settle_frames < int(prof["settle_frames"]) and not ocr_settled:
                self._last_settle_ms = round((ft - self._refresh_sent_t) * 1000.0, 0)
                self._set_hud("rolling", "自动D牌中...", "翻牌落定中 | 按 %s 急停" % hk)
                return None, self.make_banner("rolling", ref_rel)
            # 新商店已落定：解除等待态并从本帧重新开始稳态计数
            self._awaiting_refresh_from = None
            self._last_settle_ms = round((ft - self._refresh_sent_t) * 1000.0, 0)
            self._stable_norm, self._stable_count, self._stable_since = norm, 1, ft
            stable_dwell = 0.0
            ocr_settled = False
            self._log("autoroll settle %.0fms after refresh (diff=%.2f still_frames=%d sk=%d)"
                      % (self._last_settle_ms, self._settle_diff, self._settle_frames, self._skipped_frames))

        # 画面还在动（翻牌/进店滑动/商店持续动效）：本帧不参与任何点击决策，等它停；
        # 只有"OCR 连续 3 帧一致 + 停留 0.30s"这一层独立证据同时成立才放行（保证不死等）。
        if pixel_gate and moving and not ocr_settled:
            self._set_hud("rolling", "自动D牌中...", "画面变动中 | 按 %s 急停" % hk)
            return None, self.make_banner("rolling", ref_rel)

        def _wait_once(wkey, msg, note, hud_title="自动D牌已暂停", hud_detail=None):
            if not self.active:
                return None, None
            emit_msg = msg if self._last_wait_key != wkey else None
            self._last_wait_key = wkey
            self._set_hud("waiting", hud_title, hud_detail if hud_detail is not None else note)
            return emit_msg, self.make_banner("waiting", ref_rel, note)

        # ---- 0. 碰牌合成二星「三选一」奖励保护：冻结与刷新同时灰掉时立即停手，绝不擅自替用户选卡 ----
        if detect_shop_pick_reward(img, row):
            self._reset_stability()
            msg = "自动 D 牌: 检测到碰牌三选一奖励（刷新与冻结均已禁用），已停下交由你自选"
            if mode == "single":
                self.stop_active(
                    "triple pick-1 reward screen",
                    hud_title="自动D牌已停下",
                    hud_detail="碰牌三选一，交由你自选",
                )
                return msg, None
            return _wait_once(
                ("pick_reward",), msg, "三选一暂停 [%s关]" % hk,
                hud_title="自动D牌已暂停", hud_detail="碰牌三选一，等你自选 | %s关闭" % hk,
            )

        def _try_clear_occluded():
            """若存在「确认购买 / 无法购买」遮挡卡片，双击右下角收起再展开以恢复正常卡名再判断。"""
            occ = detect_shop_occluded_buy_state(img, engine, row, dets)
            if occ is None:
                self._collapse_reset_tries = 0
                self._collapse_reset_norm = None
                return None
            label = "确认购买" if occ == "confirm" else "无法购买"
            if self._collapse_reset_norm != norm:
                self._collapse_reset_norm = norm
                self._collapse_reset_tries = 0
            if self._collapse_reset_tries >= self.MAX_COLLAPSE_RESETS:
                self.stop_active(
                    "occluded card (%s) did not clear after collapse-expand" % label,
                    hud_title="自动D牌已停下",
                    hud_detail="「%s」遮挡未恢复，已安全停手" % label,
                )
                return ("自动 D 牌: 商店存在「%s」卡片且收起展开后仍未恢复，已安全停下" % label, None)
            cc = get_shop_collapse_center(img, row)
            if cc is None:
                self.stop_active(
                    "collapse button unavailable for occluded card",
                    hud_title="自动D牌已停下",
                    hud_detail="未定位到收起按钮，已停手",
                )
                return ("自动 D 牌: 检测到「%s」卡片但未定位到收起按钮，已停下" % label, None)
            if not self.active:
                return None, None
            ok, _warn = self._click_gate("双击收起")
            if not ok:
                return _warn, None
            ox, oy = (int(rect[0]), int(rect[1])) if rect else (0, 0)
            ok = bool(self._collapse_dblclick(ox + cc[0], oy + cc[1]))
            if not ok:
                self.stop_active(
                    "collapse-expand click failed",
                    hud_title="自动D牌已停下",
                    hud_detail="双击收起失败（请检查管理员权限）",
                )
                return ("自动 D 牌: 双击收起展开失败（请确认管理员权限）", None)
            self._park_cursor(img, rect, row)
            with self._lock:
                if not (self._enabled and self._active) or self._run_gen != run_gen:
                    return None, None
                self._collapse_reset_tries += 1
                self._last_wait_key = None
                self._reset_stability()
                self._settle_frames = 0
                self._settle_counted_ft = None
                self._cooldown_until = self._clock() + prof["collapse_gap"]
            self._set_hud("rolling", "自动D牌中...", roll_detail)
            self._flash_action("检测到「%s」遮挡" % label, "已收起再展开，恢复后重判")
            self._log("autoroll collapse-expand for %s at (%.0f,%.0f) try=%d"
                      % (label, ox + cc[0], oy + cc[1], self._collapse_reset_tries))
            return ("自动 D 牌: 检测到「%s」遮挡卡片，已双击收起再展开恢复后重判" % label,
                    self.make_banner("rolling", ref_rel))

        # ---- 1. 当前商店命中目标卡 ----
        if targets:
            # 满位停止条件：装备已满且刷到目标装备 / 干员已满且刷到目标干员（非破坏性停手，首帧即停）
            wp_targets = [d for d in targets if d.get("kind") == "wp"]
            op_targets = [d for d in targets if d.get("kind") == "op"]
            if (stop_full_wp and wp_targets) or (stop_full_op and op_targets):
                full_kind = detect_shop_full_warning(img, engine, row)
                if full_kind == "wp" and stop_full_wp and wp_targets:
                    names = "、".join(d["text"] for d in wp_targets)
                    msg = "自动 D 牌: 装备已满且刷到目标装备「%s」，已停下" % names
                    if mode == "single":
                        self.stop_active(
                            "full wp + target wp: " + names,
                            hud_title="自动D牌已停下",
                            hud_detail="装备已满，命中「%s」" % names,
                        )
                        return msg, None
                    return _wait_once(
                        ("full_wp", names), msg, "装备已满 暂停 [%s关]" % hk,
                        hud_title="自动D牌已暂停", hud_detail="装备已满，命中「%s」 | %s关闭" % (names, hk),
                    )
                if full_kind == "op" and stop_full_op and op_targets:
                    names = "、".join(d["text"] for d in op_targets)
                    msg = "自动 D 牌: 干员已满且刷到目标干员「%s」，已停下" % names
                    if mode == "single":
                        self.stop_active(
                            "full op + target op: " + names,
                            hud_title="自动D牌已停下",
                            hud_detail="干员已满，命中「%s」" % names,
                        )
                        return msg, None
                    return _wait_once(
                        ("full_op", names), msg, "干员已满 暂停 [%s关]" % hk,
                        hud_title="自动D牌已暂停", hud_detail="干员已满，命中「%s」 | %s关闭" % (names, hk),
                    )

            if hit_action == "stop":
                names = "、".join(d["text"] for d in targets)
                if mode == "single":
                    self.stop_active(
                        "hit targets: " + names,
                        hud_title="已命中目标",
                        hud_detail="命中「%s」，等你操作" % names,
                    )
                    return "自动 D 牌命中「%s」，已停下" % names, None
                return _wait_once(
                    ("hit", names), None, "命中 %s 等待操作 [%s关]" % (targets[0]["text"], hk),
                    hud_title="已命中目标", hud_detail="命中「%s」，等你操作 | %s关闭" % (names, hk),
                )

            # 自动买卡前必须通过连续稳定帧 + 稳态停留确认，绝不在翻牌动画未定型时误点槽位
            if self._stable_count < prof["stable_frames"] or stable_dwell < prof["stable_buy"]:
                self._set_hud("rolling", "自动D牌中...", roll_detail)
                return None, self.make_banner("rolling", ref_rel)

            # 买卡前先确认没有其他卡槽被「确认购买 / 无法购买」盖住名字，否则先收起再展开避免总价误判/漏卡
            occ_res = _try_clear_occluded()
            if occ_res is not None:
                return occ_res

            # hit_action == "buy": 计算当前排全部目标卡总价并核对持有金币
            total_cost = sum(int(price_map.get(d["text"], 0)) for d in targets)
            gold = read_shop_gold(img, engine, row)
            self._gold_cache = (gold, ft)
            if gold is None:
                if mode == "single":
                    self.stop_active(
                        "gold unreadable",
                        hud_title="自动D牌已停下",
                        hud_detail="未读出持有金币，交由你决策",
                    )
                    return "自动 D 牌: 无法读取持有金币，已停下交由手动决策", None
                return _wait_once(
                    ("gold_none", norm), "自动 D 牌: 未读出金币，暂停等待手动操作", "金币未读出 暂停 [%s关]" % hk,
                    hud_title="自动D牌已暂停", hud_detail="未读出金币，等你操作 | %s关闭" % hk,
                )
            if gold < total_cost:
                msg = "自动 D 牌: 金币不足(持有 %d / 本排目标共需 %d)，停下交由你决策" % (gold, total_cost)
                if mode == "single":
                    self.stop_active(
                        "insufficient gold %d < %d" % (gold, total_cost),
                        hud_title="自动D牌已停下",
                        hud_detail="金币不足 (持有 %d / 需 %d)" % (gold, total_cost),
                    )
                    return msg, None
                return _wait_once(
                    ("gold_low", gold, total_cost, norm), msg, "金币不足(%d/%d) 暂停 [%s关]" % (gold, total_cost, hk),
                    hud_title="自动D牌已暂停", hud_detail="金币不足 (持有 %d / 需 %d) | %s关闭" % (gold, total_cost, hk),
                )

            # 买下一张之前先核一次"上一张到底扣钱了没有"：同排刷出 A、B 两张目标卡时，A 若因
            # 装备/干员区满没买成（卡还在但不再高亮），这里必须先停手 —— 不能接着买 B 再按 D 把 A 刷走。
            bad = self._pending_buy_failed(gold)
            if bad is not None:
                return self._stop_pending_buy_failed(bad, gold, img, engine, row), None
            self._pending_buys = []      # 已全部核实通过

            # ---- 快速档的"同一帧能连买几张" ----
            # 用户 2026-11-29 明确：**装备不会三合一**，所以装备买完可以立刻买下一张（买买D）；
            # **干员可能三合一 → 三选一**，买到干员这一帧就必须收手——同一帧接着双击下一张卡
            # 会点到奖励屏上（等于替用户选卡）。于是能连买的只有"开头的连续装备"：
            #     装备 → 装备          → 买买D（两张都在这一帧买完再按 D）
            #     装备 → 干员 → 干员   → 买买，下一帧重新识别后再 买D
            #     干员 → …             → 买，下一帧再 买D
            # 连买依赖"商店买走一张后不会把后面的卡往回排"（固定格子），所以同帧只按原坐标点。
            turbo = (speed == "turbo" and ref is not None)
            if turbo:
                chain = []
                for d in targets:
                    chain.append(d)
                    if d.get("kind") != "wp":
                        break            # 买到干员：这一帧到此为止
            else:
                chain = [targets[0]]     # 均衡/稳健档：一帧只买一张（老行为）

            ox, oy = (int(rect[0]), int(rect[1])) if rect else (0, 0)
            gold_left = int(gold)
            sum_cost = 0
            bought = []
            first_sig = None
            for pick in chain:
                with self._lock:
                    if not (self._enabled and self._active) or self._run_gen != run_gen:
                        break
                px0, py0, px1, py1 = pick["rect"]
                cx = (px0 + px1) / 2.0
                cy = (py0 + py1) / 2.0
                buy_sig = (int(round(((pick["rel"][0] + pick["rel"][2]) * 0.5) * 100)), pick["text"])
                if first_sig is None:
                    first_sig = buy_sig
                    if buy_sig == self._last_buy_sig:
                        # 上一轮刚双击过同一槽位同一张卡却没买掉（如备战区满）-> 立即急停防死循环
                        self.stop_active(
                            "buy stuck on " + pick["text"],
                            hud_title="自动D牌已停下",
                            hud_detail="购买「%s」未生效（可能备战区已满）" % pick["text"],
                        )
                        return "自动 D 牌: 购买「%s」未生效（可能备战区已满），已自动停止" % pick["text"], None
                try:
                    cost_i = int(price_map.get(pick["text"], 0) or 0)
                except Exception:
                    cost_i = 0
                if cost_i <= 0 and len(targets) <= 1:
                    cost_i = int(total_cost)   # 价查不到时退化：本排只有这一张目标，总价即单价
                if gold_left < cost_i:
                    break                      # 钱不够买这一张：这一帧到此为止
                ok, _warn = self._click_gate("双击购买")
                if not ok:
                    return _warn, None
                if bought and not self._sleep_active(self.BURST_CHAIN_GAP_SEC):
                    # 连买第二张之前多等一会儿（原来只有 0.07s）：上一张的购买动画会吞掉这一次双击，
                    # 第二张（常常是干员）没买成、紧接着的 D 又把它刷走 —— 用户实测踩过（2026-11-30）。
                    return None, None
                ok = bool(self._dblclick(ox + cx, oy + cy))
                if not ok:
                    self.stop_active(
                        "dblclick failed",
                        hud_title="自动D牌已停下",
                        hud_detail="双击购买失败（请检查管理员权限）",
                    )
                    return "自动 D 牌: 双击购买失败（请确认管理员权限）", None
                self._park_cursor(img, rect, row)
                with self._lock:
                    if not (self._enabled and self._active) or self._run_gen != run_gen:
                        return None, None
                    self._bought_in_round = True
                    # 记下来等下一帧核对余额：装备/干员已满时双击是买不掉的，卡还在但可能不再高亮，
                    # 只看"还有没有目标"会漏判成"已经买完"。清单式记录：同帧连买也不会互相覆盖。
                    # gold 记"这一张买之前的余额"（同帧连买时逐张递减），cost 记这张自己的价——
                    # 记整排总价会被重复扣减、把"都买成了"误判成"没买成"（误停）。
                    self._pending_buys.append(
                        {"text": pick["text"], "gold": int(gold_left), "cost": cost_i, "t": ft})
                gold_left -= cost_i
                sum_cost += cost_i
                bought.append(pick)
                self._log("autoroll buy %s (gold=%d need=%d, %s %d/%d) at (%.0f,%.0f)" % (
                    pick["text"], gold, total_cost,
                    "turbo-chain" if turbo else "tier", len(bought), len(chain),
                    ox + cx, oy + cy))

            if not bought:
                # 一张都没买成（钱不够 / 中途急停）：什么都不做，下一帧重新识别
                self._set_hud("rolling", "自动D牌中...", roll_detail)
                return None, self.make_banner("rolling", ref_rel)
            chased_all = (len(bought) >= len(targets))
            with self._lock:
                if not (self._enabled and self._active) or self._run_gen != run_gen:
                    return None, None
                self._last_buy_sig = first_sig
                self._last_wait_key = None
                self._collapse_reset_tries = 0
                self._collapse_reset_norm = None
                self._reset_stability()
                self._settle_frames = 0
                self._settle_counted_ft = None
                # 冷却从最后一次双击真正结束的时刻开始算，杜绝把点击期间抓到的图算进冷却后
                self._cooldown_until = self._clock() + prof["buy_gap"]
                # 买完金币马上变了：把短缓存也更新成"买完后的余额"，否则"无目标卡 → 刷新"
                # 那条路（min_gold=0 时吃缓存）会拿着买之前的旧余额去判，照样按一次 D。
                self._gold_cache = (int(gold_left), ft)
            self._set_hud("rolling", "自动D牌中...", roll_detail)
            _names = "、".join(p["text"] for p in bought)
            if not turbo:
                # 均衡/稳健档：一帧买一张就回去重新识别（老行为，绝不在一帧里按 D）
                self._flash_action("已自动购买「%s」" % _names,
                                   "当前余额 %d 金 | 继续监测中" % int(gold_left))
                return ("自动 D 牌: 已双击购买「%s」（余额 %d）"
                        % (_names, int(gold_left))), self.make_banner("rolling", ref_rel)
            if not chased_all:
                # 这一帧买到了干员（或还有目标没买完）：收手，让下一帧重新识别——
                # 重新识别会先过「三选一奖励屏 / 确认购买遮挡」这些保护，避免点到奖励屏上
                self._flash_action("已买 %d 张：%s" % (len(bought), _names),
                                   "还剩 %d 张目标卡，下一帧重新检测（防三合一选错）"
                                   % (len(targets) - len(bought)))
                return ("自动 D 牌: 已买 %s（共 %d 张），还剩 %d 张目标卡，下一帧重新识别后再买"
                        % (_names, len(bought), len(targets) - len(bought))), self.make_banner("rolling", ref_rel)
            self._flash_action("已自动购买「%s」" % _names, "当前余额 %d 金 | 继续监测中" % int(gold_left))
            if mode == "single":
                # 单次模式：最后一张买完就停，**不按 D**（跟以前一样）
                self.stop_active(
                    "single round bought all targets",
                    hud_title="自动D牌已完成",
                    hud_detail="本排目标买完就停（快速档逐张买）",
                )
                return ("自动 D 牌: 本排目标已全部买完（快速档），已停下"), None

            # ---- 快速档最后一张：本帧买完立刻跟一个 D（唯一允许的"买D"）----
            # 按 D 之前先算"买完还剩多少钱"（快速档只能提前算，回读金币就等于慢档了）：
            # 这一帧已经把这张卡的钱花掉了，剩 gold - 这张卡的价；刷新还要再花 _ref_cost
            # （免费刷是 0）。判据跟均衡档一致：**刷完剩下的钱不能低于用户设的金币下限**（默认 0）。
            #   · 4 金买 4 金 → 剩 0，刷不起 → 不按 D（用户实测的纯多余操作）
            #   · 20 金买 19 金 → 剩 1，付费刷 1 金刚好够、下限 0 → **照常按 D**（用户明确要求）
            #   · 下限设成 2 时，剩 1 金刷完是 0 < 2 → 不按 D
            _is_free_now = detect_shop_free_refresh(img, row) if img is not None else False
            _ref_cost = 0 if _is_free_now else 1
            _left = int(gold) - int(sum_cost)
            _need = max(0, int(min_gold))
            if (_left - _ref_cost) < _need:
                if _left < _ref_cost:
                    _why = "买完只剩 %d 金，连刷新费 %d 金都不够" % (_left, _ref_cost)
                else:
                    _why = "刷完只剩 %d 金，低于你设的金币下限 %d" % (_left - _ref_cost, _need)
                self._pending_buys = []
                return _wait_once(
                    ("turbo_no_gold", _left, sum_cost, _ref_cost, _need, norm),
                    "自动 D 牌: 金币 %d 买完这 %d 张后剩 %d——%s，这次不按 D"
                    % (gold, len(bought), _left, _why),
                    "买完没钱刷新 暂停 [%s关]" % hk,
                    hud_title="自动D牌已暂停",
                    hud_detail="%s | %s关闭" % (_why, hk),
                )
            # 这一张马上就会被 D 刷走，核对"到底扣没扣钱"已经没有意义；留着这条待核清单
            # 反而会在下一轮（金币可能因为回合结算变多）被误判成"没买成"而硬停，所以清掉。
            self._pending_buys = []
            # 买完到按 D 之间留一个短间隔，避免刷新把这张卡的购买动画吞掉。
            # 连买（买买D）用更长的 BURST_CHAIN_SETTLE_SEC；一帧只买一张（买D）保持原来的 0.14s。
            _settle_gap = (self.BURST_CHAIN_SETTLE_SEC if len(bought) > 1
                           else self.BURST_BUY_GAP_SEC)
            if not self._sleep_active(_settle_gap):
                return None, None
            return self._do_refresh_click(
                img, rect, row, ref, norm, prof,
                "快速档买「%s」后刷新" % bought[-1]["text"], ref_rel,
                _is_free_now, "burst-buy", run_gen=run_gen)

        # ---- 2. 当前商店无目标卡 ----
        self._last_buy_sig = None
        if mode == "single" and self._bought_in_round:
            # 单次连续模式下本排目标卡已买完 -> 需确认稳态且无遮挡卡后再停，避免漏掉另一张被遮挡的目标卡
            if self._stable_count < prof["stable_frames"] or stable_dwell < prof["stable_buy"]:
                self._set_hud("rolling", "自动D牌中...", roll_detail)
                return None, self.make_banner("rolling", ref_rel)
            occ_res = _try_clear_occluded()
            if occ_res is not None:
                return occ_res
            self.stop_active(
                "single round bought all targets",
                hud_title="自动D牌已完成",
                hud_detail="本排目标已全部买完",
            )
            return "自动 D 牌: 本排目标已全部买完，已停下", None

        # 刷新前必须通过严格多帧稳态确认：杜绝翻牌未完/某格漏认就把目标卡刷掉；
        # 当商店买剩 0~1 张卡（norm == ()）时同样需要稳定持续 DROP_HOLD_SEC 后再刷新，避免空店假死。
        need_dwell = prof["drop_hold"] if (int(dropped or 0) > 0 or not norm) else prof["stable_refresh"]
        if self._stable_count < prof["stable_frames"] or stable_dwell < need_dwell:
            self._set_hud("rolling", "自动D牌中...", roll_detail)
            return None, self.make_banner("rolling", ref_rel)

        # 保险：若任意槽位处于「确认购买 / 无法购买」遮挡态，绝不直接刷新；先双击右下角收起再展开恢复后重判
        occ_res = _try_clear_occluded()
        if occ_res is not None:
            return occ_res

        # 保险 2：刚双击买过、目标卡却已经不在高亮里 —— 先确认"钱真的少了"再决定刷不刷。
        # 装备/干员区满时双击买不掉（游戏只弹一行"无法购买"，卡还在但不再高亮），
        # 这时若当成"买完了"直接按 D，就把刚刷出来的目标装备刷走了（实测踩过）。
        if self._pending_buys:
            gold_check = read_shop_gold(img, engine, row)
            self._gold_cache = (gold_check, ft)
            bad = self._pending_buy_failed(gold_check)
            if bad is not None:
                return self._stop_pending_buy_failed(bad, gold_check, img, engine, row), None
            for _pb in list(self._pending_buys):
                self._log("autoroll buy verified: %s gold %d -> %r" % (
                    _pb.get("text"), int(_pb.get("gold") or 0), gold_check))
            self._pending_buys = []      # 全部核实通过

        # 刷新前检查金币下限（排在 ref is None 之前：0 金币时普通刷新按钮变灰，须优先给出停手提示）：
        # - 免费刷新 (FREE xN) 费用为 0：当前金币 >= min_gold（如设 1 且当前 1 金）允许刷新；若已低于下限（如 0 < 1）则不刷。
        # - 付费刷新费用为 1：刷新后不得低于 min_gold，即需要 gold_now > min_gold（gold_now <= min_gold 时停下）。
        is_free_ref = detect_shop_free_refresh(img, row) if (ref is not None and img is not None) else False
        refresh_cost = 0 if is_free_ref else 1
        if min_gold > 0:
            # 金币下限必须实时判定，绝不套用缓存
            gold_now = read_shop_gold(img, engine, row)
            self._gold_cache = (gold_now, ft)
        else:
            # 下限为 0 时金币只用于提示与"刷新无变化"的停手原因，复用短缓存省掉每帧一次 rec OCR
            gold_now, _gold_fresh = self._read_gold_quick(img, row, engine, ft, prof)
        if gold_now is not None and (gold_now < min_gold or (gold_now - refresh_cost) < min_gold):
            if min_gold <= 0:
                msg = "自动 D 牌: 金币不足（%d 金），已停下" % gold_now
                hud_d = "金币不足（%d 金）" % gold_now
            elif gold_now < min_gold:
                msg = "自动 D 牌: 当前金币 %d < 下限 %d，已停下" % (gold_now, min_gold)
                hud_d = "金币 %d < 下限 %d" % (gold_now, min_gold)
            else:
                msg = "自动 D 牌: 当前金币 %d <= 下限 %d，已停下" % (gold_now, min_gold)
                hud_d = "金币 %d ≤ 下限 %d" % (gold_now, min_gold)
            if mode == "single":
                self.stop_active(
                    "gold %d / cost %d below min_gold %d" % (gold_now, refresh_cost, min_gold),
                    hud_title="自动D牌已停下",
                    hud_detail=hud_d,
                )
                return msg, None
            return _wait_once(
                ("min_gold", gold_now, min_gold, refresh_cost), msg,
                "%s 已停 [%s关]" % (hud_d, hk),
                hud_title="自动D牌已暂停", hud_detail="%s | %s关闭" % (hud_d, hk),
            )
        if gold_now is None and min_gold > 0:
            if mode == "single":
                self.stop_active(
                    "gold unreadable with min_gold > 0",
                    hud_title="自动D牌已停下",
                    hud_detail="未读出当前金币，已安全停手",
                )
                return "自动 D 牌: 无法读取当前金币，已停下", None
            return _wait_once(
                ("min_gold_none", norm), "自动 D 牌: 未读出金币，暂停刷新", "金币未读出 暂停 [%s关]" % hk,
                hud_title="自动D牌已暂停", hud_detail="未读出金币，暂停刷新 | %s关闭" % hk,
            )

        if ref is None:
            wkey = ("ref_none", norm)
            if self._last_wait_key != wkey:
                self._last_wait_key = wkey
                self._log("autoroll wait: refresh button not detected (gold=%r)" % (gold_now,))
            self._set_hud("waiting", "自动D牌已暂停", "未检测到刷新按钮，等待中 | %s关闭" % hk)
            return None, self.make_banner("waiting", None, "未检测到刷新按钮 等待中 [%s关]" % hk)

        return self._do_refresh_click(img, rect, row, ref, norm, prof,
                                      roll_detail, ref_rel, is_free_ref, run_gen=run_gen)
