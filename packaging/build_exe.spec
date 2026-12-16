# -*- mode: python ; coding: utf-8 -*-
# 打包成「解压即用」的独立发行文件夹：python -m PyInstaller packaging/build_exe.spec --noconfirm
# 产物位于 <DISTPATH>/卫戍助手/卫戍助手.exe（朋友解压后双击即可运行，无需安装 Python）
import glob
import os
import shutil

from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

# SPECPATH 是 packaging/ 目录，项目根目录在上一层
_spec_dir = os.path.abspath(globals().get("SPECPATH") or os.getcwd())
_root = os.path.dirname(_spec_dir)
_src = os.path.join(_root, "src")

# 只带运行真正用到的静态数据与图片子目录（跳过网页版素材与未引用的 type/ 目录）
datas = [
    (os.path.join(_root, "data", "stronghold-data.json"), "data"),
    (os.path.join(_root, "data", "op_search_index.json"), "data"),
    (os.path.join(_root, "data", "op-skills.json"), "data"),
    (os.path.join(_root, "data", "enemy-info.json"), "data"),
    (os.path.join(_root, "data", "enemy-details.json"), "data"),
    (os.path.join(_root, "data", "enemy-waves.json"), "data"),
    (os.path.join(_root, "data", "strategies.json"), "data"),
    (os.path.join(_root, "data", "mining_doll_art.png"), "data"),   # 挖矿模式内置卡面模板
    (os.path.join(_root, "data", "seed-core.json"), "data"),        # 观星：种子池子 / 关卡几何
    (os.path.join(_root, "data", "seed-rng-table.bin"), "data"),    # 观星：H(seed,idx) 607x24B
    (os.path.join(_root, "assets", "app_icon.ico"), "assets"),
    (os.path.join(_root, "assets", "app_icon.png"), "assets"),
]
for sub in ("head", "weapon", "pact", "boss", "strategy"):
    for f in glob.glob(os.path.join(_root, "assets", "stronghold", sub, "*.*")):
        datas.append((f, os.path.join("assets", "stronghold", sub)))
# 观星界面图标（战场缩略图 / 特性图标 / 盟约图标 / 首领与敌人头像）
for sub in ("stage", "type", "bond", "enemy"):
    for f in glob.glob(os.path.join(_root, "data", "obs_icons", sub, "*.*")):
        datas.append((f, os.path.join("data", "obs_icons", sub)))

binaries = collect_dynamic_libs("onnxruntime")
hiddenimports = ["pygetwindow", "pyscreeze", "pytweening"]

# 观星反推要 numba 并行扫种子（llvmlite 与 numba 并行线程后端 DLL 必须一起打，缺失时显式报错）
d, b, h = collect_all("llvmlite")
datas += d
binaries += b
hiddenimports += h
binaries += collect_dynamic_libs("numba")
hiddenimports += [
    "numba", "numba.core", "numba.typed",
    "numba.np.ufunc.workqueue", "numba.np.ufunc.omppool",
    "numba.np.ufunc.tbbpool", "numba.np.ufunc._num_threads",
]

# RapidOCR 自带 onnx 模型和 config.yaml，必须整包收进来
d, b, h = collect_all("rapidocr_onnxruntime")
datas += d
binaries += b
hiddenimports += h

a = Analysis(
    [os.path.join(_src, "planner_app.py")],
    pathex=[_src, _root],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "torch", "torchvision", "torchaudio", "matplotlib", "pandas", "scipy",
        "sklearn", "IPython", "jupyter", "notebook", "pytest", "sphinx", "tensorflow", "keras",
        "tflite_runtime", "paddle", "paddleocr", "onnxruntime.quantization", "onnxruntime.backend",
        "onnxruntime.transformers", "tkinter", "pythonnet", "clr_loader", "setuptools", "wheel",
        "pkg_resources", "pymsgbox", "mouseinfo",
        "PyQt5.QtWebEngineWidgets", "PyQt5.QtQml", "PyQt5.QtQuick", "PyQt5.QtNetwork",
        "PyQt5.QtSvg", "PyQt5.QtDBus", "PyQt5.QtWebSockets", "PyQt5.QtPdf",
    ],
    noarchive=False,
)

# 裁剪 Conda / OpenCV 反向拖入的无用巨型二进制（节省 70+ MB，保留全部核心 Qt GUI/图片与 OCR 运行库）
_DROP_BIN_SUBSTRS = (
    "opencv_videoio_ffmpeg",
    "opengl32sw.dll",
    "libglesv2.dll",
    "libegl.dll",
    "d3dcompiler_",
    "qt5pdf",
    "qt5quick",
    "qt5qml",
    "qt5virtualkeyboard",
    "qt5websockets",
    "qt5dbus",
    "qt5svg",
    "qt5network",
    "qwebgl.dll",
    "qtvirtualkeyboardplugin.dll",
    "qpdf.dll",
    "qsvg.dll",
    "qsvgicon.dll",
)


def _keep_entry(entry):
    name = (entry[0] or "").replace("\\", "/").lower()
    if any(sub in name for sub in _DROP_BIN_SUBSTRS):
        return False
    if name.startswith("pythonnet/") or name.startswith("clr_loader/") or name.startswith("win32/"):
        return False
    return True


a.binaries = [e for e in a.binaries if _keep_entry(e)]
a.datas = [e for e in a.datas if _keep_entry(e)]

pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="卫戍助手",
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=False,
    icon=os.path.join(_root, "assets", "app_icon.ico"),
    # 关键：自带清单声明 DPI 感知，否则打包版会被 Windows 虚拟化（1920→1536），高亮框整体偏移
    manifest=os.path.join(_spec_dir, "app.manifest"),
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="卫戍助手")

# 这两份必须落在 exe 同级（pacts_core.user_dir() 在 frozen 下即 exe 所在目录）；
# 使用 PyInstaller 官方 DISTPATH，缺失时显式报错绝不静默丢文件。
_dist_root = os.path.abspath(globals().get("DISTPATH") or os.path.join(_root, "dist"))
_dst = os.path.join(_dist_root, "卫戍助手")
if not os.path.isdir(_dst):
    raise RuntimeError("PyInstaller COLLECT 输出目录不存在: " + _dst)
_readme_src = os.path.join(_root, "使用说明.txt")
if not os.path.isfile(_readme_src):
    raise RuntimeError("缺少发行必需文件: " + _readme_src)
shutil.copy2(_readme_src, os.path.join(_dst, "使用说明.txt"))

_ocr_fix_src = os.path.join(_root, "user_data", "ocr_fix.json")
_ocr_fix_dst = os.path.join(_dst, "ocr_fix.json")
if os.path.isfile(_ocr_fix_src):
    shutil.copy2(_ocr_fix_src, _ocr_fix_dst)
else:
    with open(_ocr_fix_dst, "w", encoding="utf-8", newline="\n") as _f:
        _f.write("{}\n")
