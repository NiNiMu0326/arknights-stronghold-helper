# -*- coding: utf-8 -*-
"""卫戍助手 · GitHub Releases 后台静默检测、内联按钮状态机与流式下载更新模块。"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import webbrowser

from PyQt5 import QtCore, QtGui, QtWidgets

from ui_theme import TOKENS, is_closure, is_ursus
from version import APP_VERSION, APP_VERSION_TAG, GITHUB_API_LATEST, GITHUB_RELEASES_URL, GITHUB_REPO

_VER_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


def parse_version(tag):
    """解析语义化版本号（如 'v0.2.1' / '0.2.1-beta'）为 (major, minor, patch) 三元组。"""
    m = _VER_RE.search(str(tag or ""))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def is_newer_version(remote_tag, current_version=APP_VERSION):
    return parse_version(remote_tag) > parse_version(current_version)


def is_repo_configured(repo):
    r = str(repo or "").strip()
    return bool(r and "/" in r and not r.upper().startswith("OWNER/"))


def pick_release_asset(assets):
    """从 GitHub Release assets 中优先挑选 Windows .exe 安装包，其次 .zip 压缩包。"""
    items = [a for a in (assets or ()) if isinstance(a, dict) and a.get("browser_download_url")]
    if not items:
        return None
    exes = [a for a in items if str(a.get("name") or "").lower().endswith(".exe")]
    for a in exes:
        nm = str(a.get("name") or "").lower()
        if "setup" in nm or "install" in nm:
            return a
    if exes:
        return exes[0]
    zips = [a for a in items if str(a.get("name") or "").lower().endswith(".zip")]
    if zips:
        return zips[0]
    return items[0]


def _fmt_bytes(n):
    n = max(0, int(n or 0))
    if n >= 1024 * 1024:
        return "%.1f MB" % (n / (1024.0 * 1024.0))
    if n >= 1024:
        return "%.1f KB" % (n / 1024.0)
    return "%d B" % n


def launch_installer(path, on_before_install=None):
    """启动已下载的 Windows 安装包（打包态自动携带当前安装目录）；非 exe 则打开所在目录。"""
    low = str(path or "").lower()
    if low.endswith(".exe"):
        args = [path]
        if getattr(sys, "frozen", False):
            cur_dir = os.path.dirname(os.path.abspath(sys.executable))
            args.extend(["--dir", cur_dir])
        subprocess.Popen(args, close_fds=True)
        if callable(on_before_install):
            on_before_install()
        return True
    try:
        os.startfile(os.path.dirname(path))
    except Exception:
        pass
    return True


class CheckUpdateThread(QtCore.QThread):
    """后台请求 GitHub Releases Latest API，不阻塞主界面。"""

    checked = QtCore.pyqtSignal(dict)
    failed = QtCore.pyqtSignal(str)

    def __init__(self, repo, parent=None):
        super().__init__(parent)
        self._repo = str(repo or "").strip()

    def run(self):
        if not is_repo_configured(self._repo):
            self.failed.emit("尚未配置 GitHub 仓库地址（%s）" % (self._repo or "空"))
            return
        url = GITHUB_API_LATEST % self._repo
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "StrongholdHelper/%s" % APP_VERSION,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                self.failed.emit("暂未发布 GitHub Release（HTTP 404）")
            elif e.code == 403:
                self.failed.emit("GitHub API 请求受限（HTTP 403），请稍后再试")
            else:
                self.failed.emit("检查更新失败（HTTP %d）" % e.code)
            return
        except Exception as e:
            self.failed.emit("无法连接 GitHub：%s" % e)
            return

        tag = str(data.get("tag_name") or "").strip()
        name = str(data.get("name") or tag).strip()
        body = str(data.get("body") or "").strip()
        html_url = str(data.get("html_url") or (GITHUB_RELEASES_URL % self._repo)).strip()
        published = str(data.get("published_at") or "").replace("T", " ").replace("Z", "").strip()
        asset = pick_release_asset(data.get("assets") or [])
        self.checked.emit({
            "repo": self._repo,
            "tag": tag,
            "name": name,
            "body": body,
            "html_url": html_url,
            "published_at": published,
            "has_update": is_newer_version(tag, APP_VERSION),
            "asset": asset,
        })


class DownloadUpdateThread(QtCore.QThread):
    """流式下载 Release 安装包至临时目录，支持进度汇报与中途取消。"""

    progress = QtCore.pyqtSignal(int, int)
    finished_ok = QtCore.pyqtSignal(str)
    failed = QtCore.pyqtSignal(str)

    def __init__(self, url, filename, parent=None):
        super().__init__(parent)
        self._url = str(url)
        self._filename = os.path.basename(str(filename or "update.exe"))
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        dl_dir = os.path.join(tempfile.gettempdir(), "stronghold_update")
        os.makedirs(dl_dir, exist_ok=True)
        dst = os.path.join(dl_dir, self._filename)
        tmp = dst + ".part"
        req = urllib.request.Request(
            self._url,
            headers={"User-Agent": "StrongholdHelper/%s" % APP_VERSION},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                last_emit = 0.0
                with open(tmp, "wb") as f:
                    while True:
                        if self._cancel:
                            break
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        now = time.monotonic()
                        if (now - last_emit) >= 0.08 or (total > 0 and done >= total):
                            last_emit = now
                            self.progress.emit(done, total)
            if self._cancel:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                self.failed.emit("已取消下载")
                return
            if os.path.exists(dst):
                os.remove(dst)
            os.replace(tmp, dst)
            self.finished_ok.emit(dst)
        except Exception as e:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            self.failed.emit("下载更新包失败：%s" % e)


class InlineUpdateButton(QtWidgets.QPushButton):
    """内置平滑转圈动画的更新按钮（无弹窗，直接在按钮内展示查询/下载/新版本状态）。"""

    def __init__(self, text="检查更新", compact=False, parent=None):
        super().__init__(text, parent)
        self.setObjectName("miniBtn")
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFixedHeight(30 if compact else 34)
        self._compact = bool(compact)
        self._spinning = False
        self._accent = False
        self._raw_text = str(text or "")
        self._angle = 0
        self._spin_timer = QtCore.QTimer(self)
        self._spin_timer.setInterval(40)
        self._spin_timer.timeout.connect(self._tick)

    def _tick(self):
        self._angle = (self._angle + 18) % 360
        self.update()

    def set_inline_state(self, text, spinning=False, accent=False, tooltip=None):
        self._raw_text = str(text or "")
        spin = bool(spinning)
        acc = bool(accent)
        disp = ("    " + self._raw_text) if spin else self._raw_text
        if self.text() != disp:
            super().setText(disp)
        if self._spinning != spin:
            self._spinning = spin
            if spin:
                self._angle = 0
                self._spin_timer.start()
            else:
                self._spin_timer.stop()
            self.setCursor(QtCore.Qt.BusyCursor if spin else QtCore.Qt.PointingHandCursor)
            self.update()
        if self._accent != acc:
            self._accent = acc
            self.apply_accent_style()
        if tooltip is not None:
            self.setToolTip(str(tooltip))

    def apply_accent_style(self):
        if not self._accent:
            if self.styleSheet():
                self.setStyleSheet("")
            return
        if is_closure():
            self.setStyleSheet(
                "QPushButton#miniBtn { background: qlineargradient(x1:0,y1:0,x2:0,y2:1,"
                " stop:0 #ffd56b, stop:1 #d98d1a); color: #191206; border: 1px solid #ffe49c;"
                " font-weight: 700; padding: 0 12px; }"
                "QPushButton#miniBtn:hover { background: #ffe08a; }"
            )
        elif is_ursus():
            self.setStyleSheet(
                "QPushButton#miniBtn { background: #d64828; color: #f7eedb;"
                " border: 1px solid #f08262; font-weight: 700; padding: 0 12px; }"
                "QPushButton#miniBtn:hover { background: #e65836; }"
            )
        else:
            self.setStyleSheet(
                "QPushButton#miniBtn { background: %s; color: #0a1412;"
                " border: 1px solid %s; font-weight: 700; padding: 0 12px; }"
                "QPushButton#miniBtn:hover { background: %s; }"
                % (TOKENS["accent_cyan"], TOKENS["accent_cyan_bright"], TOKENS["accent_cyan_bright"])
            )

    def paintEvent(self, e):
        super().paintEvent(e)
        if not self._spinning:
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        fm = self.fontMetrics()
        tw = fm.width(self.text())
        # Place the 12x12 spinner neatly inside the leading space before text
        sz = 12.0
        sx = max(8.0, (self.width() - tw) / 2.0 + 1.0)
        sy = (self.height() - sz) / 2.0
        rect = QtCore.QRectF(sx, sy, sz, sz)
        ring_col = QtGui.QColor("#191206" if (self._accent and not is_ursus()) else TOKENS["accent_cyan"])
        bg_col = QtGui.QColor(ring_col)
        bg_col.setAlpha(60)
        p.setPen(QtGui.QPen(bg_col, 1.8))
        p.drawEllipse(rect)
        pen = QtGui.QPen(ring_col, 2.0)
        pen.setCapStyle(QtCore.Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(rect, int(-self._angle * 16), int(105 * 16))
        p.end()


class UpdateController(QtCore.QObject):
    """统一更新状态机：驱动设置底部的内联按钮 + 顶栏新版本提示条，全程无弹窗。

    状态流转：
      idle -> checking -> no_update (3.5s后自动回 idle；期间再点立即重查)
                       -> error     (4s后自动回 idle；期间再点立即重查)
                       -> available -> downloading -> ready (自动拉起安装包并退出)
                                                   -> dl_failed (再点重试下载)
    """

    state_changed = QtCore.pyqtSignal()

    def __init__(self, repo_provider, on_before_install=None, on_status_msg=None, parent=None):
        super().__init__(parent)
        self._repo_provider = repo_provider
        self._on_before_install = on_before_install
        self._on_status_msg = on_status_msg

        self._state = "idle"
        self._silent = False
        self._release = None
        self._error_msg = ""
        self._dl_done = 0
        self._dl_total = 0
        self._dl_pct = -1
        self._downloaded_path = ""
        self._check_thread = None
        self._dl_thread = None

        self._revert_timer = QtCore.QTimer(self)
        self._revert_timer.setSingleShot(True)
        self._revert_timer.timeout.connect(self._on_revert_idle)

    @property
    def state(self):
        return self._state

    @property
    def silent(self):
        return self._silent

    @property
    def release(self):
        return self._release

    @property
    def error_msg(self):
        return self._error_msg

    @property
    def dl_pct(self):
        return self._dl_pct

    @property
    def dl_done(self):
        return self._dl_done

    @property
    def dl_total(self):
        return self._dl_total

    def has_visible_update(self):
        return self._state in ("available", "downloading", "ready", "dl_failed") and bool(
            (self._release or {}).get("has_update")
        )

    def _current_repo(self):
        try:
            r = str(self._repo_provider() or "").strip()
        except Exception:
            r = ""
        return r or GITHUB_REPO

    def _on_revert_idle(self):
        if self._state in ("no_update", "error"):
            self._state = "idle"
            self._error_msg = ""
            self.state_changed.emit()

    def start_check(self, silent=False):
        if self._state == "downloading":
            return False
        if self._check_thread is not None and self._check_thread.isRunning():
            # 若后台正在静默检测，用户主动点按钮时直接转为可见转圈并复用该次请求
            if (not silent) and self._silent:
                self._silent = False
                self.state_changed.emit()
            return False
        self._revert_timer.stop()
        self._silent = bool(silent)
        self._state = "checking"
        self._error_msg = ""
        self.state_changed.emit()

        th = CheckUpdateThread(self._current_repo(), self)
        th.checked.connect(self.handle_check_result)
        th.failed.connect(self.handle_check_error)
        self._check_thread = th
        th.start()
        return True

    def handle_check_result(self, info):
        self._release = dict(info or {})
        self._revert_timer.stop()
        if self._release.get("has_update"):
            self._state = "available"
            self._silent = False
            self._error_msg = ""
            self.state_changed.emit()
            return
        if self._silent:
            self._state = "idle"
            self._silent = False
            self.state_changed.emit()
            return
        self._state = "no_update"
        self._silent = False
        self.state_changed.emit()
        self._revert_timer.start(3500)

    def handle_check_error(self, msg):
        self._error_msg = str(msg or "检查更新失败")
        self._revert_timer.stop()
        if self._silent:
            self._state = "idle"
            self._silent = False
            self.state_changed.emit()
            return
        self._state = "error"
        self._silent = False
        self.state_changed.emit()
        self._revert_timer.start(4000)

    def on_settings_btn_clicked(self):
        """设置页底部「检查更新」按钮点击处理。"""
        if self._state == "checking":
            if self._silent:
                self._silent = False
                self.state_changed.emit()
            return
        if self._state == "downloading":
            return
        if self._state in ("idle", "no_update", "error"):
            self.start_check(silent=False)
            return
        if self._state in ("available", "dl_failed", "ready"):
            self.start_update()

    def on_topbar_btn_clicked(self):
        """顶栏「立即更新」按钮点击处理。"""
        if self._state == "downloading":
            return
        if self._state in ("available", "dl_failed", "ready"):
            self.start_update()

    def start_update(self):
        if self._dl_thread is not None and self._dl_thread.isRunning():
            return False
        if self._downloaded_path and os.path.isfile(self._downloaded_path):
            self._launch_now(self._downloaded_path)
            return True
        rel = self._release or {}
        asset = rel.get("asset")
        if not asset or not asset.get("browser_download_url"):
            url = rel.get("html_url") or (GITHUB_RELEASES_URL % self._current_repo())
            try:
                webbrowser.open(url)
            except Exception:
                pass
            return False

        self._revert_timer.stop()
        self._state = "downloading"
        self._error_msg = ""
        self._dl_done = 0
        self._dl_total = int(asset.get("size") or 0)
        self._dl_pct = 0 if self._dl_total > 0 else -1
        self.state_changed.emit()

        th = DownloadUpdateThread(asset["browser_download_url"], asset.get("name") or "update.exe", self)
        th.progress.connect(self._on_dl_progress)
        th.finished_ok.connect(self._on_dl_done)
        th.failed.connect(self._on_dl_failed)
        self._dl_thread = th
        th.start()
        return True

    def _on_dl_progress(self, done, total):
        self._dl_done = int(done or 0)
        self._dl_total = int(total or 0)
        self._dl_pct = min(100, int(self._dl_done * 100 // self._dl_total)) if self._dl_total > 0 else -1
        self.state_changed.emit()

    def _on_dl_done(self, path):
        self._downloaded_path = str(path or "")
        self._dl_pct = 100
        self._state = "ready"
        self.state_changed.emit()
        self._launch_now(self._downloaded_path)

    def _on_dl_failed(self, msg):
        self._error_msg = str(msg or "下载更新失败")
        self._state = "dl_failed"
        self.state_changed.emit()
        if callable(self._on_status_msg):
            self._on_status_msg(self._error_msg)

    def _launch_now(self, path):
        try:
            launch_installer(path, on_before_install=self._on_before_install)
        except Exception as e:
            self._error_msg = "启动安装程序失败：%s" % e
            self._state = "dl_failed"
            self.state_changed.emit()
            if callable(self._on_status_msg):
                self._on_status_msg(self._error_msg)

    def format_release_tooltip(self):
        rel = self._release or {}
        tag = rel.get("tag") or ""
        asset = rel.get("asset")
        head = "发现新版本 %s（当前 %s）" % (tag, APP_VERSION_TAG)
        if asset:
            head += "\n安装包：%s (%s)" % (asset.get("name") or "", _fmt_bytes(asset.get("size")))
        body = (rel.get("body") or "").strip()
        if body:
            snippet = body if len(body) <= 220 else (body[:220].rstrip() + "…")
            head += "\n\n" + snippet
        return head

    def shutdown(self):
        try:
            self._revert_timer.stop()
        except Exception:
            pass
        if self._dl_thread is not None and self._dl_thread.isRunning():
            try:
                self._dl_thread.cancel()
                self._dl_thread.wait(800)
            except Exception:
                pass
        if self._check_thread is not None and self._check_thread.isRunning():
            try:
                self._check_thread.quit()
                self._check_thread.wait(300)
            except Exception:
                pass
