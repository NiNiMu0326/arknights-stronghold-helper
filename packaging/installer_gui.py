# -*- coding: utf-8 -*-
"""卫戍助手 · Windows 标准图形化 .exe 安装 / 升级 / 卸载向导（原生风格 tkinter/ttk）。

功能：
  - 默认安装路径：%LOCALAPPDATA%\\Programs\\卫戍助手（免管理员权限，覆盖升级自动保留用户存档）
  - 自选安装路径：支持手填或点击「浏览…」任选目录
  - 安装选项：仅保留「创建桌面快捷方式」一项，保持简洁无冗余
  - 系统卸载：自动复制卸载程序并注册到 HKCU\\...\\Uninstall，支持 Windows 设置/控制面板标准卸载
  - 静默与升级参数：支持 --dir "<目录>" / --silent / --no-shortcuts / --no-reg / --no-launch / --uninstall
"""
import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
import threading
import zipfile
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

try:
    import winreg
except ImportError:
    winreg = None

APP_NAME = "卫戍助手"
APP_EXE = "卫戍助手.exe"
UNINSTALL_EXE = "卸载卫戍助手.exe"
REG_UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\StrongholdHelper"

# 覆盖升级时保留的用户个人数据文件（绝不覆盖）
PRESERVE_FILES = frozenset((
    "squads.json",
    "squads.bak.json",
    "settings.json",
    "observatory.json",
    "name_cache.json",
    "mining_doll_tmpl.png",
    "diag.log",
    "diag.log.1",
    "error.log",
))


def _enable_dpi():
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _bundle_dir():
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))


def _load_meta():
    p = os.path.join(_bundle_dir(), "install_meta.json")
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    # 开发态兜底读取 src/version.py
    ver = "0.1.0"
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        sys.path.insert(0, os.path.join(root, "src"))
        import version as _v
        ver = str(getattr(_v, "APP_VERSION", ver))
    except Exception:
        pass
    return {
        "app_name": APP_NAME,
        "version": ver,
        "version_tag": "v" + ver,
        "uncompressed_bytes": 260 * 1024 * 1024,
    }


def default_install_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(base, "Programs", APP_NAME)


def _fmt_size(n):
    n = max(0, int(n or 0))
    if n >= 1024 * 1024 * 1024:
        return "%.2f GB" % (n / (1024.0 ** 3))
    if n >= 1024 * 1024:
        return "%.1f MB" % (n / (1024.0 ** 2))
    return "%.1f KB" % (n / 1024.0)


def _free_disk_bytes(path):
    p = os.path.abspath(path)
    while p and not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    try:
        return shutil.disk_usage(p).free
    except Exception:
        return -1


def _is_app_running():
    if sys.platform != "win32":
        return False
    try:
        r = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq %s" % APP_EXE, "/NH"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return APP_EXE.lower() in (r.stdout or "").lower()
    except Exception:
        return False


def _ps_quote(s):
    return "'" + str(s).replace("'", "''") + "'"


def _create_shortcut(lnk_path, target_exe, work_dir, desc=""):
    os.makedirs(os.path.dirname(lnk_path), exist_ok=True)
    script = (
        "$ws = New-Object -ComObject WScript.Shell;"
        "$sc = $ws.CreateShortcut(%s);"
        "$sc.TargetPath = %s;"
        "$sc.WorkingDirectory = %s;"
        "$sc.IconLocation = %s;"
        "$sc.Description = %s;"
        "$sc.Save()"
    ) % (
        _ps_quote(lnk_path),
        _ps_quote(target_exe),
        _ps_quote(work_dir),
        _ps_quote(target_exe + ",0"),
        _ps_quote(desc or APP_NAME),
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _desktop_dir():
    return os.path.join(os.path.expanduser("~"), "Desktop")


def _start_menu_dir():
    appdata = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    return os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", APP_NAME)


def _register_uninstall(install_dir, version_str, est_kb):
    if winreg is None:
        return
    uninst_exe = os.path.join(install_dir, UNINSTALL_EXE)
    app_exe = os.path.join(install_dir, APP_EXE)
    if os.path.isfile(uninst_exe):
        uninst_cmd = '"%s" --uninstall --dir "%s"' % (uninst_exe, install_dir)
    else:
        uninst_cmd = 'cmd /c rmdir /s /q "%s"' % install_dir
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_UNINSTALL_KEY) as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
            winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, str(version_str))
            winreg.SetValueEx(k, "Publisher", 0, winreg.REG_SZ, "ninimu")
            winreg.SetValueEx(k, "InstallLocation", 0, winreg.REG_SZ, install_dir)
            winreg.SetValueEx(k, "DisplayIcon", 0, winreg.REG_SZ, app_exe)
            winreg.SetValueEx(k, "UninstallString", 0, winreg.REG_SZ, uninst_cmd)
            winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, max(1, int(est_kb)))
            winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
    except Exception:
        pass


def _remove_uninstall_reg():
    if winreg is None:
        return
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REG_UNINSTALL_KEY)
    except OSError:
        pass


def _merge_ocr_fix(existing_path, bundled_bytes):
    """升级安装时将新版 ocr_fix.json 词条合并进用户已有修正表，不丢用户自定义条目。"""
    try:
        new_obj = json.loads(bundled_bytes.decode("utf-8"))
        with open(existing_path, encoding="utf-8") as f:
            old_obj = json.load(f)
        if isinstance(old_obj, dict) and isinstance(new_obj, dict):
            old_fix = old_obj.get("fix")
            new_fix = new_obj.get("fix")
            if isinstance(old_fix, dict) and isinstance(new_fix, dict):
                merged = dict(new_fix)
                merged.update(old_fix)
                old_obj["fix"] = merged
                tmp = existing_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(old_obj, f, ensure_ascii=False, indent=1)
                os.replace(tmp, existing_path)
                return
    except Exception:
        pass


def perform_install(payload_zip, install_dir, meta, create_desktop=True, create_start=False,
                    write_reg=True, on_progress=None):
    """核心安装流程（GUI 与 --silent 共用）。"""
    install_dir = os.path.abspath(install_dir)
    os.makedirs(install_dir, exist_ok=True)
    if not os.path.isfile(payload_zip):
        raise FileNotFoundError("安装载荷缺失：%s" % payload_zip)

    with zipfile.ZipFile(payload_zip, "r") as zf:
        infos = zf.infolist()
        total = max(1, len(infos))
        for idx, info in enumerate(infos, 1):
            rel = info.filename.replace("\\", "/").lstrip("/")
            if not rel or ".." in rel.split("/"):
                continue
            dst = os.path.join(install_dir, rel.replace("/", os.sep))
            if info.is_dir():
                os.makedirs(dst, exist_ok=True)
            else:
                base_low = os.path.basename(dst).lower()
                is_root_file = ("/" not in rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                if is_root_file and base_low in PRESERVE_FILES and os.path.isfile(dst):
                    pass  # 覆盖升级保留用户存档与偏好
                elif is_root_file and base_low == "ocr_fix.json" and os.path.isfile(dst):
                    _merge_ocr_fix(dst, zf.read(info))
                else:
                    with zf.open(info, "r") as src_f, open(dst, "wb") as out_f:
                        shutil.copyfileobj(src_f, out_f, 131072)
            if on_progress is not None and (idx % 6 == 0 or idx == total):
                on_progress(idx, total, rel)

    # 复制卸载程序到安装目录（打包态）
    if getattr(sys, "frozen", False):
        uninst_dst = os.path.join(install_dir, UNINSTALL_EXE)
        src_exe = os.path.abspath(sys.executable)
        if os.path.normcase(src_exe) != os.path.normcase(uninst_dst):
            try:
                shutil.copy2(src_exe, uninst_dst)
            except Exception:
                pass

    app_exe = os.path.join(install_dir, APP_EXE)
    if create_desktop and os.path.isfile(app_exe):
        try:
            _create_shortcut(
                os.path.join(_desktop_dir(), APP_NAME + ".lnk"),
                app_exe, install_dir, "明日方舟「卫戍协议：规程」桌面助手",
            )
        except Exception:
            pass
    if create_start and os.path.isfile(app_exe):
        try:
            sm = _start_menu_dir()
            _create_shortcut(
                os.path.join(sm, APP_NAME + ".lnk"),
                app_exe, install_dir, "明日方舟「卫戍协议：规程」桌面助手",
            )
            uninst_dst = os.path.join(install_dir, UNINSTALL_EXE)
            if os.path.isfile(uninst_dst):
                _create_shortcut(
                    os.path.join(sm, "卸载 %s.lnk" % APP_NAME),
                    uninst_dst, install_dir, "卸载 " + APP_NAME,
                )
        except Exception:
            pass
    if write_reg:
        est_kb = int((meta.get("uncompressed_bytes") or 0) // 1024)
        _register_uninstall(install_dir, meta.get("version") or "0.1.0", est_kb)


def perform_uninstall(install_dir, remove_user_data=False):
    install_dir = os.path.abspath(install_dir)
    for lnk in (os.path.join(_desktop_dir(), APP_NAME + ".lnk"),):
        try:
            if os.path.isfile(lnk):
                os.remove(lnk)
        except OSError:
            pass
    sm = _start_menu_dir()
    if os.path.isdir(sm):
        shutil.rmtree(sm, ignore_errors=True)
    _remove_uninstall_reg()

    if not os.path.isdir(install_dir):
        return
    self_exe = os.path.normcase(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False) else ""
    for name in os.listdir(install_dir):
        fp = os.path.join(install_dir, name)
        if not remove_user_data and name.lower() in (PRESERVE_FILES | {"ocr_fix.json"}):
            continue
        if self_exe and os.path.normcase(os.path.abspath(fp)) == self_exe:
            continue
        try:
            if os.path.isdir(fp):
                shutil.rmtree(fp, ignore_errors=True)
            else:
                os.remove(fp)
        except OSError:
            pass

    if remove_user_data and self_exe and os.path.normcase(os.path.dirname(self_exe)) == os.path.normcase(install_dir):
        # 延迟自删整个安装目录
        cmd = 'ping 127.0.0.1 -n 3 >nul & rmdir /s /q "%s"' % install_dir
        subprocess.Popen(
            ["cmd", "/c", cmd],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )


# ------------------------------------------------------------------ 标准 Windows 图形化安装向导
def _setup_native_style(root):
    """使用 Windows 原生浅色控件主题与系统字体。"""
    style = ttk.Style(root)
    for th in ("vista", "xpnative", "winnative", "clam"):
        if th in style.theme_names():
            try:
                style.theme_use(th)
                break
            except Exception:
                pass
    default_font = ("Microsoft YaHei UI", 9)
    root.option_add("*Font", default_font)
    style.configure(".", font=default_font)
    style.configure("TButton", padding=(10, 4))
    style.configure("TCheckbutton", background="#f0f0f0")
    return style


class InstallerApp(object):
    BG = "#f0f0f0"
    HDR_BG = "#ffffff"
    SEP = "#d9d9d9"
    FG = "#1f1f1f"
    DIM = "#606060"

    def __init__(self, meta, payload_zip, init_dir=""):
        self.meta = meta
        self.payload_zip = payload_zip
        self.root = tk.Tk()
        ver_tag = meta.get("version_tag") or ("v" + str(meta.get("version") or "0.1.0"))
        self.root.title("安装 - %s %s" % (APP_NAME, ver_tag))
        self.root.configure(bg=self.BG)
        self.root.resizable(False, False)

        for ico in (
            os.path.join(_bundle_dir(), "app_icon.ico"),
            os.path.join(os.path.dirname(_bundle_dir()), "assets", "app_icon.ico"),
        ):
            if os.path.isfile(ico):
                try:
                    self.root.iconbitmap(ico)
                    break
                except Exception:
                    pass

        self.var_dir = tk.StringVar(value=os.path.abspath(init_dir) if init_dir else default_install_dir())
        self.var_desktop = tk.BooleanVar(value=True)
        self._installing = False
        self._done = False
        self._build_ui(ver_tag)
        self._refresh_space()
        self.var_dir.trace_add("write", lambda *_: self._refresh_space())

        # 按当前 Windows DPI 实际控件尺寸居中定高，避免 125%/150% 缩放裁切底部按钮
        self.root.update_idletasks()
        w = max(580, self.root.winfo_reqwidth() + 24)
        h = max(320, self.root.winfo_reqheight() + 6)
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.root.geometry("%dx%d+%d+%d" % (w, h, max(0, (sw - w) // 2), max(0, (sh - h) // 2)))

    def _build_ui(self, ver_tag):
        _setup_native_style(self.root)

        # 顶部标准白底标题栏（自然撑开高度以适配任意 DPI）
        hdr = tk.Frame(self.root, bg=self.HDR_BG)
        hdr.pack(fill="x")
        tk.Label(
            hdr, text="%s %s 安装程序" % (APP_NAME, ver_tag),
            bg=self.HDR_BG, fg=self.FG, font=("Microsoft YaHei UI", 12, "bold"),
        ).pack(anchor="w", padx=20, pady=(14, 14))
        tk.Frame(self.root, bg=self.SEP, height=1).pack(fill="x")

        # 主体区（标准浅灰底）
        body = tk.Frame(self.root, bg=self.BG)
        body.pack(fill="both", expand=True, padx=20, pady=(14, 10))

        tk.Label(
            body, text="目标文件夹：", bg=self.BG, fg=self.FG,
            font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w", pady=(0, 5))

        prow = tk.Frame(body, bg=self.BG)
        prow.pack(fill="x", pady=(0, 6))
        self.ent_dir = ttk.Entry(prow, textvariable=self.var_dir)
        self.ent_dir.pack(side="left", fill="x", expand=True, ipady=2, padx=(0, 8))
        self.btn_browse = ttk.Button(prow, text="浏览…", command=self._browse_dir, width=9)
        self.btn_browse.pack(side="left")

        self.lbl_space = tk.Label(
            body, text="", bg=self.BG, fg=self.DIM, font=("Microsoft YaHei UI", 8),
        )
        self.lbl_space.pack(anchor="w", pady=(0, 14))

        # 仅保留一个简洁选项：桌面快捷方式
        self.chk_desktop = ttk.Checkbutton(
            body, text="创建桌面快捷方式", variable=self.var_desktop,
        )
        self.chk_desktop.pack(anchor="w", pady=(0, 14))

        # 进度条与状态
        # The status line is only shown once installation starts; a permanent
        # "ready" line above the bar is unusual in Windows installers.
        self.lbl_status = tk.Label(
            body, text="", bg=self.BG, fg=self.DIM, font=("Microsoft YaHei UI", 9),
        )
        self.pbar = ttk.Progressbar(body, maximum=100, value=0)
        self.pbar.pack(fill="x")

        # 底部标准按钮栏
        tk.Frame(self.root, bg=self.SEP, height=1).pack(fill="x")
        foot = tk.Frame(self.root, bg=self.BG)
        foot.pack(fill="x", padx=20, pady=11)
        self.btn_cancel = ttk.Button(foot, text="取消", command=self._on_cancel, width=10)
        self.btn_cancel.pack(side="right", padx=(8, 0))
        self.btn_install = ttk.Button(foot, text="安装", command=self._on_install, width=11)
        self.btn_install.pack(side="right")

    def _browse_dir(self):
        cur = self.var_dir.get().strip() or default_install_dir()
        init_d = cur if os.path.isdir(cur) else os.path.dirname(cur)
        picked = filedialog.askdirectory(parent=self.root, title="选择安装位置", initialdir=init_d)
        if not picked:
            return
        picked = os.path.abspath(picked)
        # 若所选目录已有其他文件且不是旧卫戍助手安装目录，则自动追加子目录「卫戍助手」防止铺满根目录
        base = os.path.basename(picked.rstrip("\\/"))
        is_existing = os.path.isfile(os.path.join(picked, APP_EXE))
        if base != APP_NAME and not is_existing:
            try:
                if os.path.isdir(picked) and os.listdir(picked):
                    picked = os.path.join(picked, APP_NAME)
            except OSError:
                picked = os.path.join(picked, APP_NAME)
        self.var_dir.set(picked)

    def _refresh_space(self):
        path = self.var_dir.get().strip()
        need = int(self.meta.get("uncompressed_bytes") or 0)
        free = _free_disk_bytes(path) if path else -1
        free_s = _fmt_size(free) if free >= 0 else "未知"
        upgrade_tag = "　（覆盖更新，保留个人存档）" if (
            path and os.path.isfile(os.path.join(path, APP_EXE))
        ) else ""
        self.lbl_space.config(text="所需空间：约 %s　可用空间：%s%s" % (_fmt_size(need), free_s, upgrade_tag))

    def _on_cancel(self):
        if self._installing:
            return
        self.root.destroy()

    def _on_install(self):
        if self._done:
            self.root.destroy()
            return
        if self._installing:
            return

        target = self.var_dir.get().strip()
        if not target:
            messagebox.showwarning("路径无效", "请选择有效的安装路径。", parent=self.root)
            return
        if _is_app_running():
            messagebox.showwarning(
                "程序正在运行",
                "检测到「%s」正在运行，请先关闭它后再继续安装。" % APP_NAME,
                parent=self.root,
            )
            return

        self._installing = True
        for w in (self.ent_dir, self.btn_browse, self.chk_desktop, self.btn_install, self.btn_cancel):
            w.config(state="disabled")
        self.lbl_status.pack(anchor="w", pady=(0, 4), before=self.pbar)
        self.lbl_status.config(fg=self.FG, text="正在安装，请稍候…")

        def _worker():
            try:
                def _prog(done, tot, rel):
                    pct = int(done * 100 // max(1, tot))
                    short = rel if len(rel) <= 44 else ("..." + rel[-41:])
                    self.root.after(0, lambda p=pct, s=short: self._update_prog(p, s))

                perform_install(
                    self.payload_zip, target, self.meta,
                    create_desktop=self.var_desktop.get(),
                    create_start=False,
                    write_reg=True,
                    on_progress=_prog,
                )
                self.root.after(0, lambda: self._on_install_ok(target))
            except Exception as e:
                self.root.after(0, lambda err=str(e): self._on_install_fail(err))

        threading.Thread(target=_worker, daemon=True).start()

    def _update_prog(self, pct, short_rel):
        self.pbar["value"] = pct
        self.lbl_status.config(text="正在安装 (%d%%)：%s" % (pct, short_rel))

    def _on_install_ok(self, target):
        self._installing = False
        self._done = True
        self.pbar["value"] = 100
        self.lbl_status.config(fg="#107c10", text="安装完成。")
        # Close on our own once the install is done, like a standard setup wizard.
        self.root.after(600, self.root.destroy)

    def _on_install_fail(self, err):
        self._installing = False
        for w in (self.ent_dir, self.btn_browse, self.chk_desktop, self.btn_install, self.btn_cancel):
            w.config(state="normal")
        self.lbl_status.config(fg="#c42b1c", text="安装失败：%s" % err)
        messagebox.showerror("安装失败", "安装过程出现错误：\n%s" % err, parent=self.root)

    def run(self):
        self.root.mainloop()


def _run_uninstall_ui(target_dir):
    root = tk.Tk()
    root.title("卸载 " + APP_NAME)
    root.configure(bg=InstallerApp.BG)
    root.resizable(False, False)
    _setup_native_style(root)
    for ico in (
        os.path.join(_bundle_dir(), "app_icon.ico"),
        os.path.join(os.path.dirname(_bundle_dir()), "assets", "app_icon.ico"),
    ):
        if os.path.isfile(ico):
            try:
                root.iconbitmap(ico)
                break
            except Exception:
                pass

    body = tk.Frame(root, bg=InstallerApp.BG)
    body.pack(fill="both", expand=True, padx=20, pady=(16, 10))
    tk.Label(
        body, text="确定要卸载 %s 吗？" % APP_NAME,
        bg=InstallerApp.BG, fg=InstallerApp.FG, font=("Microsoft YaHei UI", 11, "bold"),
    ).pack(anchor="w", pady=(0, 6))
    tk.Label(
        body, text="安装目录：%s" % target_dir,
        bg=InstallerApp.BG, fg=InstallerApp.DIM, font=("Microsoft YaHei UI", 8),
    ).pack(anchor="w", pady=(0, 12))
    var_rm_data = tk.BooleanVar(value=False)
    ttk.Checkbutton(
        body, text="同时删除个人小队存档与设置", variable=var_rm_data,
    ).pack(anchor="w")

    def _do():
        if _is_app_running():
            messagebox.showwarning("程序正在运行", "请先关闭「%s」后再卸载。" % APP_NAME, parent=root)
            return
        perform_uninstall(target_dir, remove_user_data=var_rm_data.get())
        messagebox.showinfo("卸载完成", "%s 已卸载完成。" % APP_NAME, parent=root)
        root.destroy()

    tk.Frame(root, bg=InstallerApp.SEP, height=1).pack(fill="x")
    row = tk.Frame(root, bg=InstallerApp.BG)
    row.pack(fill="x", padx=20, pady=10)
    ttk.Button(row, text="取消", command=root.destroy, width=10).pack(side="right", padx=(8, 0))
    ttk.Button(row, text="卸载", command=_do, width=10).pack(side="right")
    root.update_idletasks()
    w = max(460, root.winfo_reqwidth() + 24)
    h = max(180, root.winfo_reqheight() + 6)
    root.geometry("%dx%d+%d+%d" % (w, h, (root.winfo_screenwidth() - w) // 2, (root.winfo_screenheight() - h) // 2))
    root.mainloop()


def main():
    _enable_dpi()
    ap = argparse.ArgumentParser(description=APP_NAME + " 安装向导")
    ap.add_argument("--dir", default="", help="指定默认/目标安装路径")
    ap.add_argument("--silent", action="store_true", help="静默安装模式（不弹窗）")
    ap.add_argument("--no-shortcuts", action="store_true", help="不创建桌面/开始菜单快捷方式")
    ap.add_argument("--no-reg", action="store_true", help="不写入 Windows 卸载注册表")
    ap.add_argument("--no-launch", action="store_true", help="静默安装完成后不启动主程序")
    ap.add_argument("--uninstall", action="store_true", help="卸载模式")
    ap.add_argument("--payload", default="", help="自定义 payload.zip 路径（开发测试用）")
    args = ap.parse_args()

    if args.uninstall:
        tdir = os.path.abspath(args.dir) if args.dir else os.path.dirname(os.path.abspath(sys.executable))
        if args.silent:
            perform_uninstall(tdir, remove_user_data=False)
            return 0
        _run_uninstall_ui(tdir)
        return 0

    meta = _load_meta()
    payload = args.payload or os.path.join(_bundle_dir(), "payload.zip")

    if args.silent:
        target = os.path.abspath(args.dir) if args.dir else default_install_dir()
        perform_install(
            payload, target, meta,
            create_desktop=not args.no_shortcuts,
            create_start=False,
            write_reg=not args.no_reg,
        )
        if not args.no_launch:
            exe = os.path.join(target, APP_EXE)
            if os.path.isfile(exe):
                subprocess.Popen([exe], cwd=target, close_fds=True)
        return 0

    InstallerApp(meta, payload, init_dir=args.dir).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
