# 卫戍协议助手（卫戍助手）

> 明日方舟「卫戍协议：规程」Windows 桌面伴侣工具 —— 集 **阵容规划器 + 商店实时高亮 Overlay + 敌情预测（单局种子反推与 1~15 回合出怪路线）+ 全量游戏图鉴 + 自动化/挖矿** 于一体。

- **当前版本**：`v0.1.0`（数据已同步至国服 **2026-12-02 `V3_1_1`**，所有随难度变化数值统一以 **终极模拟 `mode_multi_abyss`** 为准）
- **数据覆盖**：`144` 赛季预设干员 + `67` 自选 6★ 干员（共 `211` 名） / `70` 件装备 / `26` 个盟约 / `61` 套开局策略 / `110` 名悬赏敌人 / `456` 份完整敌人档案 / `10` 张战场地图 / `93` 组波次表
- **安全声明**：本工具仅基于**屏幕像素读取**与标准 Windows 键鼠输入（自动化与自动 D 牌默认关闭，仅在游戏窗口前台生效），**不修改游戏文件、不读取或注入任何游戏内存**。

---

## 快速安装与使用（普通用户）

1. 前往本仓库右侧 **[Releases](../../releases)** 页面，下载最新的 Windows 安装包 `StrongholdHelper-Setup-vX.Y.Z.exe`。
2. 双击安装包，按向导选择 **默认安装路径**（`%LOCALAPPDATA%\Programs\卫戍助手`，无需管理员权限）或 **自选任意安装路径**，支持创建桌面快捷方式与 Windows 标准卸载。
3. 打开软件即可使用：
   - **默认小队**：首次启动自带空「默认小队」与「全干员全装备（测试）」两套编队，便于立即测试商店高亮识别。
   - **自动检测与一键更新**：每次启动时会在后台静默检查 GitHub 最新 Release——无新版本时零打扰，有新版本时在顶栏「高亮」按钮左侧直接展示新版本提示与一键更新按钮；也可随时打开「⚙ 系统设置」在最底部点击「**检查更新**」（按钮内直接显示查询/下载进度，无多余弹窗，升级过程**自动保留**小队存档、偏好设置与 OCR 修正表）。

---

## 核心功能

### 1. 配队与商店实时高亮（`配队`）
- **完整筛选与离线搜索**：左侧筛选栏顶部内置离线搜索框（支持中文名、全拼、首字母、英文名与社区别名，如 `42`、`wsde`、`水陈`），下方支持视图（全部 / 干员 / 装备）、来源（全部 / 预设 / 自选）、阶数（1~6 阶）、10 核心盟约、16 次要盟约与装备费用多维交集筛选；筛选栏可随时向左侧收起、右侧编队栏可随时向右侧收起，窄屏/分屏使用时更清爽。
- **多小队管理与装备转职**：右侧支持多套小队存档（原子写盘 + 坏档自动备份）、拖拽排序、干员穿戴装备（含「变形同构体」18 盟约转职实时计入）、两档高亮（「追踪」薄荷绿 / 「关键」亮金色）与单卡静音开关。
- **高效商店识别**：按分辨率自适应学习商店卡槽位置并逐格像素变化缓存；支持未拥有 6★ 占位原型卡通过羁绊反推原干员名高亮，并联动本局禁卡自动暗化受影响干员。

### 2. 敌情预测与单局种子反推（`敌情预测`）
- **自动填简报 + 按 `T` 收敛候选**：进入开局 `1/3 确认本局信息` 页面自动识别首领、战场地图、特训敌人与禁用盟约并启动 Numba 多线程反推；准备期按 `W` 打开敌情面板后按快捷键 `T` 自动识别本回合敌情收敛候选，或手动点选「可能的上怪」。
- **1~15 回合完整出怪表与路线**：锁定唯一种子后自动展示整局战场地图、全部 15 回合波次/数量/时间轴与出怪路线，支持 R15 隐秘核心切换查看。

### 3. 全量游戏图鉴（`图鉴`）
- **自选干员**：67 名自选 6★ 干员按盟约/职业筛选，展示五阶（Stg.1）与六阶（Stg.3）专属模组详细对比、7 级/专三合并技能与天赋。
- **策略**：61 套开局策略（泛用型 / 盟约型）大卡片浏览与核心盟约筛选，收录初始生命值、完整效果与 PRTS 机制备注。
- **敌人**：收录全部首领（含 R15 隐秘核心与伴生单位）、110 名悬赏敌人（选中「悬赏敌人」自动展开 `0~5 资金` 悬赏金额筛选）与全部波次/固定敌军，展示重量、攻距、攻击方式、伤害类型、异常免疫、悬赏情报与技能特性。
- **地图 / 盟约 / 波次特性**：10 张战场实拍与特殊地形规则；26 个盟约按核心/次要五列分组展示全部预设干员头像与分级换行效果；9 大波次特性大字号应对要点与前后半区怪组互跳。

### 4. 自动化、自动 D 牌与挖矿模式（设置 `⚙`）
- **三套主题实时切换**：「全能的」可露希尔 / 乌萨斯齐心团 / 卫戍协议终端。
- **自动化**（默认关闭，需管理员权限）：自动点赞返回房间、同盟房间自动点击「协议启动 / 准备就绪」（简报页与「取消准备」状态自动防误触）。
- **自动 D 牌 / 327 层奇迹挖矿**（热键默认 `R`）：支持单次连续、本局有效与「见钱眼开玩偶」模板极速挖矿模式，内置翻牌动画等待、满位停手、碰牌三选一停手与遮挡恢复。

---

## 目录结构

```text
arknights-stronghold-helper/
├─ README.md  使用说明.txt  LICENSE  .gitignore
├─ src/                                   # 运行时源码模块
│  ├─ version.py                          # 应用版本号（单一真相源）与 GitHub 仓库配置
│  ├─ updater.py                          # GitHub Releases 检查更新、流式下载与拉起安装
│  ├─ planner_app.py                      # PyQt5 主窗口、配队规划、设置弹窗、Overlay 与 Worker
│  ├─ pacts_core.py                       # 商店卡槽几何、逐格 OCR 缓存、原型卡反推与盟约计算
│  ├─ encyclopedia.py                     # 六大子图鉴（自选干员 / 策略 / 敌人 / 地图 / 盟约 / 波次特性）
│  ├─ observatory.py                      # 敌情预测工作区（单局种子反推 / 1~15 回合出怪表与路线）
│  ├─ seed_engine.py                      # Numba 并行 32 位 PRNG 种子扫描与波次推演引擎
│  ├─ ban_tracker.py                      # 本局简报（首领 / 地图 / 特训 / 26 盟约禁卡）识别
│  ├─ match_watch.py                      # 局内回合监听、热键识别状态机与游戏内 HUD
│  ├─ scene_ocr.py                        # 回合胶囊、准备期与敌情弹窗 OCR 校正
│  ├─ auto_flow.py                        # 自动点赞返回、同盟就绪与自动 D 牌控制器
│  ├─ mining_roll.py                      # 奇迹「见钱眼开玩偶」极速挖矿模式
│  ├─ hotkeys.py                          # 前台热键监听（R / T）与录键控件
│  ├─ op_search.py                        # 正式名 / 全拼 / 首字母 / 别名 / 外文名搜索索引
│  └─ ui_theme.py                         # 三套游戏内皮肤主题与自绘组件
├─ data/                                  # 只读静态游戏数据（随安装包打包）
│  ├─ stronghold-data.json                # 144 预设 + 67 自选干员 / 70 装备 / 26 盟约（V3_1_1）
│  ├─ op-skills.json                      # 干员技能、天赋与自选干员 Stg.1/Stg.3 模组
│  ├─ op_search_index.json                # 离线拼音与别名索引
│  ├─ strategies.json                     # 61 套开局策略与 PRTS 备注
│  ├─ enemy-info.json  enemy-details.json # 首领、110 悬赏敌人、456 全量敌人档案与地图规则
│  ├─ enemy-waves.json                    # 93 组波次表
│  ├─ seed-core.json  seed-rng-table.bin  # 种子池权重与 607-tap RNG 预计算表
│  └─ obs_icons/{stage,type,bond,enemy}/  # 战场 / 特性 / 盟约 / 敌人图标（WebP）
├─ assets/                                # 应用图标与干员头像 / 装备 / 盟约 / 策略立绘
├─ docs/DATA_SOURCES.md                   # PRTS 官方数据源结构、终极模拟口径与同步维护指南
├─ packaging/                             # PyInstaller 打包配置、.exe 安装包向导与发布脚本
│  ├─ build_exe.spec  app.manifest        # 主程序独立目录打包清单
│  ├─ installer_gui.py                    # Windows 图形化 .exe 安装/升级/卸载向导
│  ├─ installer.iss                       # 可选 Inno Setup 6 安装包脚本
│  └─ build_release.py                    # 一键构建 release/卫戍助手-Setup-vX.Y.Z.exe
├─ dev/sync_prts_data.py                  # PRTS 官方解包表与 Wiki 一键同步工具
└─ user_data/ocr_fix.json                 # 预置 OCR 误读修正词典（个人存档已加入 .gitignore）
```

> 仓库只包含运行所需的源码、静态游戏数据、资源与打包脚本。`参考项目/`、`tools/`、`dev/` 下除 `sync_prts_data.py` 之外的本地开发 / 测试脚本、`user_data/` 下的个人存档（`squads.json`、`settings.json`、日志等）、以及 `build/`、`dist/`、`release/` 构建产物和根目录的 `卫戍助手.exe` 均已写入 `.gitignore`，不随仓库分发。

---

## 开发者指南

### 1. 环境安装与源码运行

建议使用 Python 3.10+（64 位 Windows）：

```powershell
pip install opencv-python numpy numba rapidocr-onnxruntime pyautogui PyQt5 Pillow pyinstaller
python src/planner_app.py
```

### 2. 配置 GitHub 仓库与版本号

发布新版本前修改 [src/version.py](src/version.py) 中的 `APP_VERSION`（仓库地址默认已指向本仓库）：

```python
APP_VERSION = "0.1.0"
GITHUB_REPO = "NiNiMu0326/arknights-stronghold-helper"
```

### 3. 一键构建 Windows `.exe` 安装包

```powershell
python packaging/build_release.py
```

构建完成后将在 `release/` 下生成单文件安装程序 `卫戍助手-Setup-v0.1.0.exe`（支持默认路径安装、自选路径浏览、桌面快捷方式、控制面板卸载与保留存档覆盖升级）。上传到 GitHub Release 时资产名使用 ASCII 的 `StrongholdHelper-Setup-vX.Y.Z.exe`（GitHub 会去掉资产名中的非 ASCII 字符）。若本机或 CI 已安装 Inno Setup 6（`ISCC.exe`），脚本会自动优先使用 `packaging/installer.iss` 编译，否则自动使用内置图形化安装向导编译。

### 4. 游戏版本更新后同步最新数据

PRTS 数据表存放结构与终极模拟口径说明见 [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md)。版本更新后运行：

```powershell
python dev/sync_prts_data.py --fetch
```

---

## 致谢与免责声明

- 游戏数据与图标来源于 [PRTS Wiki](https://prts.wiki/) 与解包静态站 `torappu.prts.wiki`，版权归鹰角网络（Hypergryph）所有。
- 本项目为非营利玩家开源工具，仅作攻略规划与信息辅助用途。

---

## 许可

本项目以 [MIT License](LICENSE) 开源。游戏数据、图标与角色立绘的版权归其原作者 / 鹰角网络所有，不在本项目许可范围内。
