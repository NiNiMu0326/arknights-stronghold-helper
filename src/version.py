# -*- coding: utf-8 -*-
"""应用版本号与 GitHub 开源仓库配置（单一真相源，主程序、更新器与打包脚本共用）。"""

APP_NAME = "卫戍助手"
APP_VERSION = "0.1.0"
APP_VERSION_TAG = "v" + APP_VERSION

# GitHub 开源仓库（也可在 settings.json 中通过 "github_repo" 覆盖）
GITHUB_REPO = "NiNiMu0326/arknights-stronghold-helper"
GITHUB_API_LATEST = "https://api.github.com/repos/%s/releases/latest"
GITHUB_RELEASES_URL = "https://github.com/%s/releases"
