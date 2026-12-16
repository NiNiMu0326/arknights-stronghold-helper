# 卫戍助手 · PRTS 数据源与版本更新指南

本文档记录「卫戍助手」所依赖的 PRTS Wiki 与 PRTS 官方解包 CDN 数据结构、计算口径以及版本更新时的一键同步流程。

---

## 一、核心数值口径规范（必须严格遵守）

1. **难度基准统一为「终极模拟」**：
   - 凡是存在随难度模式浮动变化的数值（如首领生命值、隐秘核心生命值、关卡覆写属性、敌军随机池、可用盟约与策略池等），**一律统一采用联合模拟最高难度 ——「终极模拟」（`modeId = "mode_multi_abyss"`，模拟强度 +20）**。
   - 常规/波次/悬赏敌人的单怪基础面板取自官方 `enemy_database.json` 对应等级（`randomEnemyAttributeDict[enemyKey].level`，当前全部为 Lv.0），再叠加卫戍协议正式服关卡覆写（`mob_overrides`）；实战中逐回合叠加的「攻坚装备」全局增益在界面中另作说明，不篡改基础面板。
2. **版本基准**：当前对应正式服 **《卫戍协议·规程》序列Ⅰ · V3.1.1（2026-12-02 更新）**，在 `activity_table.json` 中路径为 `activity.AUTOCHESS.act3autochess.V3_1_1`。

---

## 二、PRTS Wiki 与官方解包 CDN 数据存放位置

### 1. PRTS 官方解包 JSON（主力结构化数据源）

基础前缀：`https://torappu.prts.wiki/gamedata/latest/`

| 文件路径 | 存放内容 | 本项目用到的核心字段 |
|---|---|---|
| `excel/activity_table.json` | 活动与常驻玩法主表 | `autoChessData`（全局表）与 `activity.AUTOCHESS.act3autochess.<VER>`（当前版本表） |
| `excel/character_table.json` | 全部干员基础档案 | `rarity`、`isNotObtainable`、`profession`、`subProfessionId`、`mainPower`、`subPower`、`phases`、`skills`、`talents`、`appellation`、`description` |
| `excel/char_patch_table.json` | 升变干员表（医疗阿米娅等） | `patchChars` |
| `excel/skill_table.json` | 全部技能各等级数值与文案 | `levels[6]`（7 级）、`levels[9]`（专三）的 `description`、`spData`、`duration`、`blackboard` |
| `excel/uniequip_table.json` | 全部模组目录与子职业中文名 | `subProfDict`（分支中文名）、`charEquip`（干员模组 ID 列表）、`equipDict`（模组名称/类型） |
| `excel/battle_equip_table.json` | 全部模组 1~3 级战斗效果 | `phases` 中 `equipLevel == 1`（Ⅴ阶精锐）与 `equipLevel == 3`（Ⅵ阶精锐）的 `attributeBlackboard` 与 `parts`（特性变化/天赋强化） |
| `excel/enemy_handbook_table.json` | 敌人图鉴档案 | `enemyData[key]` 的 `name`、`enemyIndex`、`enemyLevel`、`damageType`、`description`、`abilityList`、`enemyTags`；`raceData`（种族中文名） |
| `levels/enemydata/enemy_database.json` | 敌人完整战斗数值 | `enemies[key].Value[lv].enemyData` 的 `attributes`（`maxHp`/`atk`/`def`/`magicResistance`/`epResistance`/`epDamageResistance`/`baseAttackTime`/`moveSpeed`/`massLevel`/`hpRecoveryPerSec`/`blockVolume` 及全部 12 项异常免疫开关）、`applyWay`、`motion`、`rangeRadius`、`lifePointReduce` |
| `levels/activities/act3autochess/level_act3autochess_*.json` | 各回合关卡配置 | `enemyDbRefs`（检查是否存在关卡级 `overwrittenData` 属性覆写） |

#### `activity_table.json` 内部关键路径速查

- **全局配置 `autoChessData`**：
  - `bondInfoDict[bondId]`：`bondType`（`SEASON` 核心盟约 / `REGULAR` 附加盟约）、`powerIdList`（势力映射 ID 列表，决定自选干员归属哪个核心盟约）。
  - `bandDataDict[bandId]`：策略发起人名称（`bandName`）、图标 ID（`bandIconId`）、解锁条件（`unlockDesc`）。
  - `randomEnemyAttributeDict[enemyKey]`：敌人在卫戍协议中的等级（`level`）、空中标记（`isFlyEnemy`）、数量系数（`enemyBattleEffectivenessFactor`）。
- **当期版本表 `activity.AUTOCHESS.act3autochess.<VER>`（当前 `<VER> = V3_1_1`）**：
  - `charShopChessDatas` / `charChessDataDict`：全部预设干员（非 `diy`）以及 `diy` 槽位（`chess_char_5_diy1_a/b` 与 `chess_char_6_diy1_a/b`）。
  - `diyChessDict`：自选编队 12 个配置槽（Ⅴ阶 6 槽 + Ⅵ阶 6 槽，均限定 `TIER_6` 6★干员；`constData.diyCharLimitForLevels = {"5": 2, "6": 2}`）。
  - `shopCharChessInfoData`：1~6 阶初始/精锐养成等级与价格（**Ⅴ阶精锐 `equipLevel=1`，Ⅵ阶精锐 `equipLevel=3`，购买价均为 4 资金**）。
  - `constData.fallbackBondId`：`"emptyShip"`（协防干员），无匹配核心盟约的自选干员默认归入此盟约。
  - `bondInfoDict`：当前版本激活的 26 个盟约（10 核心 + 16 附加）。
  - `bandDataListDict[bandId]`：全部 61 个策略的 `sortId`、`bandType`（`GENERAL` 泛用 / `BONDRELEVANT` 盟约型）、`totalHp`（初始目标生命）、`bandDesc`（完整策略与指令文案）、`inactiveModeIdList`。
  - `effectInfoDataDict` + `effectBuffInfoDataDict`：
    - `add_enemy_kill_gain_coin` 词条即为全部**悬赏敌人**（`blackboard` 含 `enemy_id`、`coin`、`count`，`effectName` 为悬赏名称，`effectDesc` 为单轮/两轮/多轮规则）；
    - `band_ducklord` 关联 `aceffect_band_16` 的 `enemylist`（鸭爵/高普尼克/流泪小子/圆仔，击倒获得 1 资金）。
  - `modeDataDict["mode_multi_abyss"]`：终极模拟配置（`activeBondIdList`、`inactiveEnemyKey`、`battleDataDict["mode_multi_abyss"]`）。

---

### 2. PRTS Wiki MediaWiki 页面与 API（机制补充备注 & 策略发起人高清头像）

MediaWiki API：`https://prts.wiki/api.php`

- 拉取页面 Wikitext：
  `GET https://prts.wiki/api.php?action=query&prop=revisions&rvprop=content&rvslots=main&formatversion=2&format=json&titles=<页面名>`
- 关键页面：
  - `卫戍协议·规程`：赛季时间轴、等阶养成状态表（含 Ⅰ~Ⅵ 阶初始/精锐等级、技能等级与模组等级）、自选编队规则。
  - `卫戍协议·规程/PRTS盟约记录/策略报告`：全部 61 个策略的 `{{:卫戍协议/策略|...}}` 模板，提供官方解包文本之外的 **`|备注=`（`※` 详细机制与隐藏计算公式）**，以及全部 61 张策略发起人头像文件（`文件:卫戍协议：盟约_策略发起人_<发起人>.png`）。
  - `卫戍协议·规程/PRTS盟约记录/机变阶段`：`===机变阶段·敌人轮选===` 表格（与解包表 `add_enemy_kill_gain_coin` 交叉校验悬赏名单与赏金）。
  - `卫戍协议·规程/PRTS盟约记录/敌方资料`：各难度首领血量表（含 12 月 2 日热更前后对比，项目取「终极模拟」列及隐秘核心红色数值）与小怪覆写日志。
  - `卫戍协议·规程/PRTS盟约记录/干员数据库` & `盟约报告` & `更新记录`：预设干员、盟约与版本热更日志。

### 3. 图片资源 CDN 路径

| 资源类型 | 上游来源 | 本地保存路径 |
|---|---|---|
| 自选 6★ 干员头像 | `https://torappu.prts.wiki/assets/char_avatar/{charId}.png` | `assets/stronghold/head/{stem}.webp`（128×128 WEBP，其中 `stem = charId.removeprefix("char_")`） |
| 敌人 / 悬赏敌人头像 | `https://torappu.prts.wiki/assets/enemy_icon/{enemyKey}.png` | `data/obs_icons/enemy/{enemyKey}.png` |
| 开局策略发起人头像 | MediaWiki `action=parse&page=卫戍协议·规程/PRTS盟约记录/策略报告&prop=images` → `action=query&prop=imageinfo&iiprop=url` | `assets/stronghold/strategy/{bandIconId}.webp`（128×128 WEBP） |
| 战场高清原图（10 张） | MediaWiki `文件:卫戍协议规程 战场{01..12} 场地1 地图.png`（`910×512`） | `data/obs_icons/stage/m{01..12}.webp`（WEBP quality=92） |

---

## 三、关键计算逻辑说明

### 1. 自选干员名单与盟约判定公式
1. 从 `character_table.json` 筛选满足 `charId.startswith("char_")`、`rarity == "TIER_6"`、且 `not isNotObtainable` 的全部可获取 6★ 干员；
2. 排除已在当前版本 `charShopChessDatas` 中作为预设干员登场的 `charId`（与 `tmplId`）；
3. 收集干员的势力集合：`powers = {mainPower[k], subPower[i][k] for k in ("nationId", "groupId", "teamId")}`；
4. 与当前版本 `bondInfoDict` 中全部已激活核心盟约（`bondType == "SEASON"`）的 `autoChessData.bondInfoDict[bid].powerIdList` 求交集：
   - 若命中 1 个或多个核心盟约，则拥有全部命中的核心盟约（例如：`缄默德克萨斯 → [炎, 叙拉古]`、`弑君者 → [叙拉古, 乌萨斯]`、`煌 → [炎, 维多利亚]`）；
   - 若均未命中，则按 `constData.fallbackBondId` 自动归属 `["协防干员"]`。
5. 自选干员无卫戍专属特质，默认配置为 **Ⅴ阶（4 费，精锐 1 级模组 Stg.1）**，玩家可在配队页或图鉴自选干员页自由切换为 **Ⅵ阶（4 费，精锐 3 级模组 Stg.3）**。

---

## 四、未来版本更新时的快速同步步骤

当《卫戍协议·规程》发布新小版本（如 `V3_1_2`）或新序列（如 `act3autochess` → `V3_2`）时：

1. 直接运行一键同步脚本（自动从 PRTS 拉取最新解包表、维基备注与缺失头像）：
   ```powershell
   python dev/sync_prts_data.py --fetch
   ```
   - 如需指定新版本键名（默认自动选 `act3autochess` 最新版本）：
     ```powershell
     python dev/sync_prts_data.py --fetch --season act3autochess --version V3_1_2
     ```
   - 若已将 JSON 缓存到本地目录，可用 `--cache-dir <dir>` 离线重生成全部本地数据文件。
2. 脚本会自动更新/校验以下产物（均严格按「终极模拟」口径）：
   - `data/stronghold-data.json`（保留预设干员并刷新全部自选干员及其盟约）
   - `data/op-skills.json`（补全技能、天赋与模组 1 级 / 3 级差异）
   - `data/op_search_index.json`（补全拼音、首字母、外文名与别名）
   - `data/enemy-info.json`（更新 `bounties` 悬赏敌人清单）
   - `data/enemy-details.json`（更新全部敌人完整战斗面板、攻击距离/方式、种族、异常免疫与特性）
   - `data/strategies.json`（更新全部策略、解锁条件与 PRTS 机制备注）
   - `assets/stronghold/head/`、`assets/stronghold/strategy/`、`data/obs_icons/enemy/`（仅补下载缺失头像）
3. 若新版本新增了尚未在 `dev/sync_prts_data.py` 拼音表中的 6★ 自选干员，脚本会在控制台明确列出缺失拼音的干员名，补充进 `DIY_PINYIN_ALIAS` 字典后重跑即可。
