# -*- coding: utf-8 -*-
"""卫戍助手 · Release 一键构建脚本（主程序打包 + Windows .exe 安装程序生成）。

用法：
  python packaging/build_release.py                    # 自动检测 Inno Setup 或内置图形化安装器生成 release/卫戍助手-Setup-vX.Y.Z.exe
  python packaging/build_release.py --backend tk       # 强制使用内置图形化安装器（无需 Inno Setup）
  python packaging/build_release.py --skip-app-build   # 复用已构建好的 dist/卫戍助手/ 仅重新打安装程序
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import zipfile

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
PACK_DIR = os.path.join(ROOT_DIR, "packaging")
DIST_APP_DIR = os.path.join(ROOT_DIR, "dist", "卫戍助手")
RELEASE_DIR = os.path.join(ROOT_DIR, "release")
STAGE_DIR = os.path.join(ROOT_DIR, "build", "installer_stage")

sys.path.insert(0, SRC_DIR)
import version as _ver  # noqa: E402


def _find_iscc():
    found = shutil.which("ISCC")
    if found:
        return found
    for base in (
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("ProgramFiles"),
    ):
        if not base:
            continue
        cand = os.path.join(base, "Inno Setup 6", "ISCC.exe")
        if os.path.isfile(cand):
            return cand
    return None


def _run(cmd, cwd=ROOT_DIR):
    print(">>", " ".join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError("Command failed with exit code %d: %s" % (r.returncode, cmd))


def _build_main_app():
    spec = os.path.join(PACK_DIR, "build_exe.spec")
    _run([sys.executable, "-m", "PyInstaller", spec, "--noconfirm"])
    exe = os.path.join(DIST_APP_DIR, "卫戍助手.exe")
    if not os.path.isfile(exe):
        raise RuntimeError("Main app build output missing: " + exe)


def _build_inno_installer(iscc_path, ver_str):
    os.makedirs(RELEASE_DIR, exist_ok=True)
    iss = os.path.join(PACK_DIR, "installer.iss")
    _run([iscc_path, "/DMyAppVersion=" + ver_str, iss])
    return os.path.join(RELEASE_DIR, "卫戍助手-Setup-v%s.exe" % ver_str)


def _build_tk_installer(ver_str):
    os.makedirs(RELEASE_DIR, exist_ok=True)
    if os.path.isdir(STAGE_DIR):
        shutil.rmtree(STAGE_DIR)
    os.makedirs(STAGE_DIR, exist_ok=True)

    payload_zip = os.path.join(STAGE_DIR, "payload.zip")
    uncomp_bytes = 0
    file_cnt = 0
    print("[2/3] Compressing dist/app into payload.zip ...", flush=True)
    with zipfile.ZipFile(payload_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for dirpath, _dirnames, filenames in os.walk(DIST_APP_DIR):
            for fn in sorted(filenames):
                fp = os.path.join(dirpath, fn)
                rel = os.path.relpath(fp, DIST_APP_DIR).replace("\\", "/")
                uncomp_bytes += os.path.getsize(fp)
                zf.write(fp, rel)
                file_cnt += 1
    print("    payload.zip ready: %d files, %.1f MB -> %.1f MB" % (
        file_cnt, uncomp_bytes / (1024.0 ** 2), os.path.getsize(payload_zip) / (1024.0 ** 2),
    ), flush=True)

    meta_path = os.path.join(STAGE_DIR, "install_meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump({
            "app_name": _ver.APP_NAME,
            "version": ver_str,
            "version_tag": "v" + ver_str,
            "uncompressed_bytes": uncomp_bytes,
            "file_count": file_cnt,
        }, f, ensure_ascii=False, indent=2)

    icon_ico = os.path.join(ROOT_DIR, "assets", "app_icon.ico")
    out_name = "卫戍助手-Setup-v%s" % ver_str
    print("[3/3] Compiling standalone Windows Setup .exe ...", flush=True)
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--onefile", "--windowed", "--noconfirm", "--clean",
        "--name", out_name,
        "--distpath", RELEASE_DIR,
        "--workpath", os.path.join(STAGE_DIR, "work"),
        "--specpath", STAGE_DIR,
        "--icon", icon_ico,
        "--add-data", "%s;." % payload_zip,
        "--add-data", "%s;." % meta_path,
        "--add-data", "%s;." % icon_ico,
        "--exclude-module", "PyQt5",
        "--exclude-module", "cv2",
        "--exclude-module", "numpy",
        "--exclude-module", "numba",
        "--exclude-module", "llvmlite",
        "--exclude-module", "onnxruntime",
        "--exclude-module", "PIL",
        "--exclude-module", "rapidocr_onnxruntime",
        os.path.join(PACK_DIR, "installer_gui.py"),
    ]
    _run(cmd)
    return os.path.join(RELEASE_DIR, out_name + ".exe")


def main():
    ap = argparse.ArgumentParser(description="构建卫戍助手 Release .exe 安装包")
    ap.add_argument("--backend", choices=("auto", "tk", "inno"), default="auto")
    ap.add_argument("--skip-app-build", action="store_true", help="跳过主程序构建，直接复用 dist/卫戍助手/")
    args = ap.parse_args()

    ver_str = _ver.APP_VERSION
    print("=== Building %s v%s Release ===" % (_ver.APP_NAME, ver_str), flush=True)
    if not args.skip_app_build:
        print("[1/3] Building main application with PyInstaller ...", flush=True)
        _build_main_app()
    else:
        if not os.path.isfile(os.path.join(DIST_APP_DIR, "卫戍助手.exe")):
            raise RuntimeError("--skip-app-build specified but dist/卫戍助手/卫戍助手.exe does not exist")

    iscc = _find_iscc()
    if args.backend == "inno":
        if not iscc:
            raise RuntimeError("Inno Setup (ISCC.exe) not found on this machine")
        out_exe = _build_inno_installer(iscc, ver_str)
    elif args.backend == "auto" and iscc:
        out_exe = _build_inno_installer(iscc, ver_str)
    else:
        out_exe = _build_tk_installer(ver_str)

    if not os.path.isfile(out_exe):
        raise RuntimeError("Expected setup exe not found: " + out_exe)
    print("BUILD_OK:", out_exe, "(%.1f MB)" % (os.path.getsize(out_exe) / (1024.0 ** 2)), flush=True)


if __name__ == "__main__":
    main()
