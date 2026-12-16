# -*- coding: utf-8 -*-
"""卫戍助手 · PRTS 官方解包表 & PRTS Wiki 一键数据同步工具。

统一规范：
  - 所有随难度浮动的数值，统一以「终极模拟（mode_multi_abyss）」为准。
  - 上游数据存放结构与维护流程详见 docs/DATA_SOURCES.md。

用法示例：
  python dev/sync_prts_data.py --fetch
  python dev/sync_prts_data.py --cache-dir <已下载torappu目录> --prts-dir <已下载wikitext目录>
"""
import argparse
import io
import json
import os
import re
import urllib.parse
import urllib.request
from PIL import Image

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT_DIR, "data")
HEAD_DIR = os.path.join(ROOT_DIR, "assets", "stronghold", "head")
STRAT_DIR = os.path.join(ROOT_DIR, "assets", "stronghold", "strategy")
OBS_ENEMY_DIR = os.path.join(DATA_DIR, "obs_icons", "enemy")

TORAPPU_BASE = "https://torappu.prts.wiki/gamedata/latest/"
TORAPPU_ASSETS = "https://torappu.prts.wiki/assets/"
PRTS_API = "https://prts.wiki/api.php"
UA = {"User-Agent": "StrongholdHelper/1.0"}

PROF_CN = {
    "PIONEER": "先锋",
    "WARRIOR": "近卫",
    "TANK": "重装",
    "SNIPER": "狙击",
    "CASTER": "术师",
    "MEDIC": "医疗",
    "SUPPORT": "辅助",
    "SPECIAL": "特种",
}

SP_TYPE_CN = {
    1: "自动回复", "INCREASE_WITH_TIME": "自动回复",
    2: "攻击回复", "INCREASE_WHEN_ATTACK": "攻击回复",
    4: "受击回复", "INCREASE_WHEN_TAKEN_DAMAGE": "受击回复",
    8: "被动", "PASSIVE": "被动",
}
SKILL_TYPE_CN = {
    0: "被动", "PASSIVE": "被动",
    1: "手动触发", "MANUAL": "手动触发",
    2: "自动触发", "AUTO": "自动触发",
}

APPLY_WAY_CN = {
    "MELEE": "近战",
    "RANGED": "远程",
    "ALL": "近战/远程",
    "NONE": "不攻击",
}

DAMAGE_TYPE_CN = {
    "PHYSIC": "物理",
    "MAGIC": "法术",
    "HEAL": "治疗",
    "NO_DAMAGE": "无伤害",
}

LEVEL_TYPE_CN = {
    "NORMAL": "普通",
    "ELITE": "精英",
    "BOSS": "领袖",
}

IMMUNE_FLAGS = (
    ("stunImmune", "晕眩"),
    ("silenceImmune", "沉默"),
    ("sleepImmune", "沉睡"),
    ("frozenImmune", "冻结"),
    ("levitateImmune", "浮空"),
    ("disarmedCombatImmune", "战栗"),
    ("fearedImmune", "恐惧"),
    ("palsyImmune", "麻痹"),
    ("attractImmune", "吸引"),
    ("teleportImmune", "传送"),
    ("groundBoundImmune", "缚地"),
    ("isolateImmune", "隔离"),
)

# 67 名自选 6★ 干员精确拼音、首字母与社区常用别名（无外部 pypinyin 依赖、零多音字误读）
DIY_PINYIN_ALIAS = {
    "凯尔希": ("kaierxi", "kex", ["凯太后", "老女人", "m3"]),
    "陈": ("chen", "c", ["老陈", "陈sir"]),
    "煌": ("huang", "h", ["大猫"]),
    "假日威龙陈": ("jiariweilongchen", "jrwlc", ["水陈", "水龙", "异陈"]),
    "予愿安洁莉娜": ("yuyuananjielina", "yyajln", ["异格洁哥", "异洁"]),
    "焰影苇草": ("yanyingweicao", "yywc", ["苇草", "焰苇", "异苇草"]),
    "百炼嘉维尔": ("bailianjiaweier", "bljwe", ["百嘉", "异嘉维尔"]),
    "缄默德克萨斯": ("jianmodekesasi", "jmdkss", ["异德", "德狗", "翼德"]),
    "麒麟R夜刀": ("qilinryedao", "qlryd", ["夜刀", "怪猎夜刀", "yato"]),
    "圣约送葬人": ("shengyuesongzangren", "syszr", ["圣葬", "异送葬"]),
    "琳琅诗怀雅": ("linlangshihuaiya", "llshy", ["异诗怀雅", "琳琅"]),
    "维什戴尔": ("weishidaier", "wsde", ["ew", "维神", "异w", "祖宗"]),
    "能天使": ("nengtianshi", "nts", ["阿能"]),
    "新约能天使": ("xinyuenengtianshi", "xynts", ["异能", "能2", "新能"]),
    "司霆惊蛰": ("sitingjingzhe", "stjz", ["异惊蛰", "司霆"]),
    "斩业星熊": ("zhanyexingxiong", "zyxx", ["异星熊", "火熊", "鬼姐"]),
    "焰狐龙梓兰": ("yanhulongzilan", "yhlzl", ["异梓兰", "梓兰"]),
    "赤刃明霄陈": ("chirenmixiaochen", "crmxc", ["异陈2", "明霄陈", "赤刃陈"]),
    "凯尔希·思衡托": ("kaierxisihengtuo", "kexsht", ["异凯", "思衡托"]),
    "推进之王": ("tuijinzhiwang", "tjzw", ["推王", "维娜"]),
    "伊芙利特": ("yifulite", "yflt", ["小火龙", "火龙"]),
    "星熊": ("xingxiong", "xx", ["鬼姐"]),
    "闪灵": ("shanling", "sl", []),
    "弑君者": ("shijunzhe", "sjz", ["红刀", "弑君"]),
    "银灰": ("yinhui", "yh", ["银老板", "真银斩"]),
    "早露": ("zaolu", "zl", []),
    "提丰": ("tifeng", "tf", ["大弓"]),
    "刻俄柏": ("keebai", "keb", ["小刻", "傻狗"]),
    "年": ("nian", "n", []),
    "令": ("ling", "l", ["龙姐"]),
    "重岳": ("chongyue", "cy", ["大哥"]),
    "望": ("wang", "w", ["二哥"]),
    "莫斯提马": ("mositima", "mstm", ["小莫", "莫妈"]),
    "风笛": ("fengdi", "fd", []),
    "阿": ("a", "a", ["榴莲"]),
    "塑心": ("suxin", "sx", ["阿尔图罗"]),
    "麦哲伦": ("maizhelun", "mzl", ["企鹅"]),
    "傀影": ("kuiying", "ky", ["小卢"]),
    "菲亚梅塔": ("feiyameita", "fymt", ["肥鸭", "凤凰"]),
    "泥岩": ("niyan", "ny", ["大泥"]),
    "黑": ("hei", "h", []),
    "嵯峨": ("cuoe", "ce", ["纳豆"]),
    "澄闪": ("chengshan", "cs", ["粉毛", "苏茜"]),
    "止颂": ("zhisong", "zs", []),
    "号角": ("haojiao", "hj", ["丽塔"]),
    "多萝西": ("duoluoxi", "dlx", []),
    "缇缇": ("titi", "tt", []),
    "林": ("lin", "l", ["鼠鼠", "林雨霞"]),
    "伊内丝": ("yineisi", "yns", ["14", "老太婆"]),
    "莱伊": ("laiyi", "ly", ["沙毕"]),
    "左乐": ("zuole", "zl", []),
    "艾拉": ("aila", "al", ["彩六", "ela"]),
    "阿斯卡纶": ("asikalun", "askl", ["大姐头"]),
    "娜仁图亚": ("narentuya", "nrty", ["娜娜"]),
    "玛露西尔": ("maluxier", "mlxe", ["迷宫饭", "玛露"]),
    "莫菲丝": ("mofeisi", "mfs", []),
    "丰川祥子": ("fengchuanxiangzi", "fcxz", ["大祥老师", "祥子", "mujica"]),
    "信仰搅拌机": ("xinyangjiaobanji", "xyjbj", ["搅拌机"]),
    "电弧": ("dianhu", "dh", ["raidian"]),
    "娜斯提": ("nasiti", "nst", []),
    "结城理": ("jiechengli", "jcl", ["p3r", "鬼太郎"]),
    "谬因": ("miuyin", "my", []),
    "珊比": ("shanbi", "sb", []),
    "国度": ("guodu", "gd", []),
    "死芒": ("simang", "sm", ["爱布拉娜", "黑蛇", "苇草姐"]),
    "灰烬": ("huijin", "hj", ["ash", "彩六"]),
    "琴柳": ("qinliu", "ql", ["大旗"]),
}

ATTR_CN = {
    "max_hp": "生命",
    "atk": "攻击",
    "def": "防御",
    "magic_resistance": "法抗",
    "attack_speed": "攻速",
    "cost": "费用",
    "block_cnt": "阻挡",
    "respawn_time": "再部署",
}


def _http_get(url, timeout=30):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _load_or_fetch_torappu(cache_dir, rel_path, fetch=False):
    os.makedirs(cache_dir, exist_ok=True)
    fp = os.path.join(cache_dir, os.path.basename(rel_path))
    if fetch or not os.path.isfile(fp):
        raw = _http_get(TORAPPU_BASE + rel_path, timeout=40)
        with open(fp, "wb") as f:
            f.write(raw)
    with open(fp, encoding="utf-8") as f:
        return json.load(f)


def _fetch_prts_wikitext(title, cache_path=None, fetch=False):
    if cache_path and not fetch and os.path.isfile(cache_path):
        with open(cache_path, encoding="utf-8") as f:
            return f.read()
    url = (
        PRTS_API
        + "?action=query&prop=revisions&rvprop=content&rvslots=main&formatversion=2&format=json&titles="
        + urllib.parse.quote(title)
    )
    data = json.loads(_http_get(url, timeout=25).decode("utf-8"))
    txt = data["query"]["pages"][0]["revisions"][0]["slots"]["main"]["content"]
    if cache_path:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            f.write(txt)
    return txt


def _clean_ak_markup(text):
    """把方舟富文本标记（<@ba.vup>...< / >、<$ba.stun>...</> 等）清洗为纯文本。"""
    if not text:
        return ""
    s = str(text).replace("\\n", "\n")
    s = re.sub(r"<[@$][^>]+>", "", s)
    s = s.replace("</>", "")
    return s.strip()


def _clean_wiki_markup(text):
    """清洗 PRTS Wikitext 备注里的常见模板语法为可读纯文本。"""
    if not text:
        return ""
    s = str(text)
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    # {{修正lite|新文案|原文=...|原因=...}} -> 新文案
    s = re.sub(r"\{\{修正lite\|([^|}]+)(?:\|[^}]*)?\}\}", r"\1", s)
    # {{color|...|text}} -> text
    for _ in range(3):
        s = re.sub(r"\{\{color\|[^|}]+\|([^{}]+)\}\}", r"\1", s)
    # {{术语|...|text}} / {{异常效果|text|...}} / {{特殊机制|text}}
    s = re.sub(r"\{\{术语\|[^|}]+\|([^|}]+)\}\}", r"\1", s)
    s = re.sub(r"\{\{(?:异常效果|特殊机制)\|([^|}]+)(?:\|[^}]*)?\}\}", r"【\1】", s)
    # {{popup|内容=...}} -> （...）
    s = re.sub(r"\{\{popup\|内容=([^{}]+)\}\}", r"（\1）", s)
    # [[page|display]] or [[page]]
    s = re.sub(r"\[\[[^|\]]+\|([^\]]+)\]\]", r"\1", s)
    s = re.sub(r"\[\[([^\]]+)\]\]", r"\1", s)
    s = re.sub(r"'''([^']+)'''", r"\1", s)
    s = re.sub(r"''([^']+)''", r"\1", s)
    return s.strip()


def _fmt_bb_value(val, fmt_spec):
    if val is None:
        return ""
    if fmt_spec == "0%":
        return "%d%%" % round(float(val) * 100)
    if fmt_spec in ("0.0%", "0.#%"):
        v = float(val) * 100
        return ("%d%%" % round(v)) if abs(v - round(v)) < 1e-6 else ("%.1f%%" % v)
    if fmt_spec == "0":
        return str(int(round(float(val))))
    if fmt_spec in ("0.0", "0.#"):
        v = float(val)
        return str(int(round(v))) if abs(v - round(v)) < 1e-6 else ("%.1f" % v)
    v = float(val)
    return str(int(round(v))) if abs(v - round(v)) < 1e-6 else ("%g" % v)


def _render_blackboard(desc, blackboard):
    """用 blackboard 数值替换方舟技能/模组文本里的 {key:fmt} 占位符。"""
    s = _clean_ak_markup(desc)
    if not s:
        return ""
    bb = {}
    for item in (blackboard or ()):
        k = str(item.get("key") or "").lower()
        if not k:
            continue
        bb[k] = item.get("valueStr") if item.get("valueStr") is not None else item.get("value")

    def _repl(m):
        neg = m.group(1) == "-"
        key = m.group(2).lower()
        fmt = m.group(3) or ""
        if key not in bb:
            return m.group(0)
        val = bb[key]
        if isinstance(val, str):
            return val
        if neg:
            val = -float(val)
        return _fmt_bb_value(val, fmt)

    s = re.sub(r"\{(-?)([A-Za-z0-9_.@]+)(?::([^}]+))?\}", _repl, s)
    return s.strip()


def _fmt_attr_diff(attr_bb):
    bits = []
    for a in (attr_bb or ()):
        k = str(a.get("key") or "")
        v = a.get("value")
        if v is None or abs(float(v)) < 1e-9:
            continue
        label = ATTR_CN.get(k, k)
        fv = float(v)
        sign = "+" if fv > 0 else ""
        num = str(int(round(fv))) if abs(fv - round(fv)) < 1e-6 else ("%g" % fv)
        bits.append("%s%s%s" % (label, sign, num))
    return " / ".join(bits)


def _extract_modules(char_id, ueq, beq):
    """提取干员全部非初始模组在 Stg.1（Ⅴ阶精锐）与 Stg.3（Ⅵ阶精锐）的属性与效果对比。"""
    eq_ids = (ueq.get("charEquip") or {}).get(char_id) or []
    equip_dict = ueq.get("equipDict") or {}
    out = []
    for eq_id in eq_ids:
        ed = equip_dict.get(eq_id) or {}
        if ed.get("type") == "INITIAL":
            continue
        be = beq.get(eq_id) or {}
        phases = {int(p.get("equipLevel") or 0): p for p in (be.get("phases") or [])}
        code = "-".join(x for x in (ed.get("typeName1"), ed.get("typeName2")) if x)

        def _parse_phase(lv):
            ph = phases.get(lv)
            if not ph:
                return {"attrs": "", "trait": "", "talents": []}
            attrs_s = _fmt_attr_diff(ph.get("attributeBlackboard"))
            traits = []
            talents = []
            for pt in (ph.get("parts") or []):
                od = pt.get("overrideTraitDataBundle") or {}
                cands = od.get("candidates") or []
                if cands:
                    # 取最高精英/潜能0基准候选（或第一条有文案的）
                    chosen = next((c for c in cands if int(c.get("requiredPotentialRank") or 0) == 0), cands[0])
                    raw_t = chosen.get("additionalDescription") or chosen.get("overrideDescripton") or ""
                    txt = _render_blackboard(raw_t, chosen.get("blackboard"))
                    if txt and txt not in traits:
                        traits.append(txt)
                ad = pt.get("addOrOverrideTalentDataBundle") or {}
                acands = ad.get("candidates") or []
                if acands:
                    # 选取潜能 0 对应的精二描述（避免多潜能重复列）
                    base_c = [c for c in acands if int(c.get("requiredPotentialRank") or 0) == 0]
                    chosen = base_c[-1] if base_c else acands[-1]
                    tname = str(chosen.get("name") or "").strip()
                    tdesc = _render_blackboard(chosen.get("upgradeDescription") or "", chosen.get("blackboard"))
                    if tdesc:
                        talents.append({"name": tname, "desc": tdesc})
            return {
                "attrs": attrs_s,
                "trait": "\n".join(traits),
                "talents": talents,
            }

        lv1 = _parse_phase(1)
        lv3 = _parse_phase(3)
        out.append({
            "id": eq_id,
            "name": str(ed.get("uniEquipName") or eq_id),
            "code": code,
            "lv1": lv1,
            "lv3": lv3,
        })
    return out


def _extract_op_skill_entry(char_id, ch, skill_table, ueq, beq):
    """构造与现有 data/op-skills.json 完全兼容的条目（并附带 modules 字段）。"""
    phases = ch.get("phases") or []
    p0 = (phases[0].get("attributesKeyFrames") or [{}])[0].get("data") or {}
    plast = (phases[-1].get("attributesKeyFrames") or [{}])[-1].get("data") or {}
    c0, c1 = p0.get("cost"), plast.get("cost")
    cost_s = ("%s→%s" % (c0, c1)) if (c0 is not None and c1 is not None and c0 != c1) else str(c1 if c1 is not None else "")
    aspd = plast.get("baseAttackTime")
    aspd_s = ("%gs" % aspd) if aspd is not None else ""
    block_s = str(plast.get("blockCnt")) if plast.get("blockCnt") is not None else ""
    sub_id = ch.get("subProfessionId") or ""
    branch = ((ueq.get("subProfDict") or {}).get(sub_id) or {}).get("subProfessionName") or sub_id
    trait_s = _clean_ak_markup(ch.get("description") or "")

    skills_out = []
    for sk_ref in (ch.get("skills") or []):
        sk_id = sk_ref.get("skillId")
        sk = skill_table.get(sk_id) if sk_id else None
        if not sk:
            continue
        lvs = sk.get("levels") or []
        if not lvs:
            continue
        lv7 = lvs[6] if len(lvs) > 6 else lvs[-1]
        lvm = lvs[9] if len(lvs) > 9 else lvs[-1]

        def _sp_line(lv):
            spd = lv.get("spData") or {}
            init_sp = int(spd.get("initSp") or 0)
            sp_cost = int(spd.get("spCost") or 0)
            dur = lv.get("duration")
            dur_s = str(int(round(dur))) if (dur is not None and abs(float(dur) - round(float(dur))) < 1e-6) else ("%g" % float(dur or 0))
            return "初始%d 消耗%d 持续%s" % (init_sp, sp_cost, dur_s)

        spd7 = lv7.get("spData") or {}
        t_parts = []
        st1 = SP_TYPE_CN.get(spd7.get("spType"))
        st2 = SKILL_TYPE_CN.get(lv7.get("skillType"))
        if st1:
            t_parts.append(st1)
        if st2 and st2 != st1:
            t_parts.append(st2)
        skills_out.append({
            "n": str(lv7.get("name") or sk_id),
            "t": " ".join(t_parts),
            "x7": _sp_line(lv7),
            "xm": _sp_line(lvm),
            "d7": _render_blackboard(lv7.get("description") or "", lv7.get("blackboard")),
            "dm": _render_blackboard(lvm.get("description") or "", lvm.get("blackboard")),
        })

    talents_out = []
    for tl in (ch.get("talents") or []):
        cands = tl.get("candidates") or []
        if not cands:
            continue
        e1_d, e2_d, tname = "", "", ""
        for c in cands:
            if int(c.get("requiredPotentialRank") or 0) != 0:
                continue
            ph = str((c.get("unlockCondition") or {}).get("phase") or "")
            if c.get("name"):
                tname = str(c["name"])
            d_txt = _render_blackboard(c.get("description") or "", c.get("blackboard"))
            if ph in ("PHASE_1", "1"):
                e1_d = d_txt
            elif ph in ("PHASE_2", "2"):
                e2_d = d_txt
            elif not e1_d:
                e1_d = d_txt
        if not tname and cands:
            tname = str(cands[-1].get("name") or "")
        if not e2_d and cands:
            base_c = [c for c in cands if int(c.get("requiredPotentialRank") or 0) == 0]
            e2_d = _render_blackboard((base_c[-1] if base_c else cands[-1]).get("description") or "",
                                     (base_c[-1] if base_c else cands[-1]).get("blackboard"))
        talents_out.append({"n": tname, "e1": e1_d, "e2": e2_d})

    return {
        "prof": PROF_CN.get(ch.get("profession") or "", ch.get("profession") or ""),
        "branch": branch,
        "star": "6",
        "block": block_s,
        "aspd": aspd_s,
        "cost": cost_s,
        "trait": trait_s,
        "skills": skills_out,
        "talents": talents_out,
        "modules": _extract_modules(char_id, ueq, beq),
    }


def _save_webp_from_bytes(raw_bytes, dst_path, size=128):
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    im = Image.open(io.BytesIO(raw_bytes)).convert("RGBA")
    if size and (im.width > size or im.height > size):
        im.thumbnail((size, size), Image.Resampling.LANCZOS)
    im.save(dst_path, "WEBP", quality=90, method=6)


def _fetch_strategy_image_urls():
    """通过 PRTS MediaWiki API 批量查询策略报告页中全部 61 位发起人的原图 URL。"""
    p_url = (
        PRTS_API
        + "?action=parse&page="
        + urllib.parse.quote("卫戍协议·规程/PRTS盟约记录/策略报告")
        + "&prop=images&format=json"
    )
    imgs = json.loads(_http_get(p_url, timeout=25).decode("utf-8"))["parse"]["images"]
    # 分批每批 25 张查 imageinfo
    name_to_url = {}
    for i in range(0, len(imgs), 25):
        batch = imgs[i:i + 25]
        titles = "|".join("File:" + fn for fn in batch)
        q_url = (
            PRTS_API
            + "?action=query&prop=imageinfo&iiprop=url&formatversion=2&format=json&titles="
            + urllib.parse.quote(titles)
        )
        res = json.loads(_http_get(q_url, timeout=25).decode("utf-8"))
        for pg in (res.get("query", {}).get("pages") or []):
            ii = (pg.get("imageinfo") or [{}])[0]
            u = ii.get("url")
            t = str(pg.get("title") or "")
            # "文件:卫戍协议：盟约 策略发起人 阿米娅.png" -> 发起人名 "阿米娅"
            m = re.search(r"策略发起人[ _](.+?)\.[A-Za-z0-9]+$", t)
            if m and u:
                name_to_url[m.group(1).strip()] = u
    return name_to_url


def _parse_prts_strategy_notes(wikitext):
    """解析 策略报告 wikitext 中每条策略的 |备注= 字段。"""
    notes = {}
    # 按 {{:卫戍协议/策略 分块
    blocks = wikitext.split("{{:卫戍协议/策略")
    for blk in blocks[1:]:
        end = blk.find("\n}}")
        body = blk[:end] if end >= 0 else blk
        m_ini = re.search(r"\|发起人\s*=\s*([^\n]+)", body)
        m_str = re.search(r"\|策略\s*=\s*([^\n]+)", body)
        m_rem = re.search(r"\|备注\s*=\s*(.+)", body, flags=re.S)
        if not m_ini:
            continue
        ini = m_ini.group(1).strip()
        sname = m_str.group(1).strip() if m_str else ""
        rem = _clean_wiki_markup(m_rem.group(1)) if m_rem else ""
        if rem:
            notes[ini] = rem
            if sname:
                notes[(ini, sname)] = rem
    return notes


def _build_enemy_detail_entry(ek, edb_map, ehb_data, race_map, rea_map, mob_overrides):
    """构建单个敌人在终极模拟基准下的完整详细档案。"""
    rea = rea_map.get(ek) or {}
    lv_want = int(rea.get("level") or 0)
    lv_list = edb_map.get(ek) or []
    lv0 = lv_list[0]["enemyData"] if lv_list else {}
    lvx = next((x["enemyData"] for x in lv_list if int(x.get("level") or 0) == lv_want), lv0)

    def _field(name, default=None):
        v = lvx.get(name)
        if isinstance(v, dict) and v.get("m_defined"):
            return v.get("m_value")
        v0 = lv0.get(name)
        if isinstance(v0, dict) and v0.get("m_defined"):
            return v0.get("m_value")
        return default

    attrs0 = lv0.get("attributes") or {}
    attrsx = lvx.get("attributes") or {}

    def _attr(name, default=None):
        v = attrsx.get(name)
        if isinstance(v, dict) and v.get("m_defined"):
            return v.get("m_value")
        v0 = attrs0.get(name)
        if isinstance(v0, dict) and v0.get("m_defined"):
            return v0.get("m_value")
        return default

    eh = ehb_data.get(ek) or {}
    ov = mob_overrides.get(ek) or {}
    ov_attrs = ov.get("attrs") if isinstance(ov.get("attrs"), dict) else {}

    hp = ov_attrs.get("hp") if ov_attrs.get("hp") is not None else _attr("maxHp")
    atk = ov_attrs.get("atk") if ov_attrs.get("atk") is not None else _attr("atk")
    df = ov_attrs.get("def") if ov_attrs.get("def") is not None else _attr("def")
    res = ov_attrs.get("res") if ov_attrs.get("res") is not None else _attr("magicResistance", 0.0)
    ep_res = _attr("epResistance", 0.0)
    ep_dmg_res = _attr("epDamageResistance", 0.0)
    interval = _attr("baseAttackTime")
    speed = _attr("moveSpeed")
    weight = _attr("massLevel", 0)
    hp_regen = _attr("hpRecoveryPerSec", 0.0)
    block_vol = _attr("blockVolume", 1)
    rng = _field("rangeRadius", -1.0)
    lpr = _field("lifePointReduce", 1)
    apply_way = _field("applyWay", "NONE")
    motion = _field("motion", "WALK")
    if rea.get("isFlyEnemy"):
        motion = "FLY"

    immunes = [cn for flag, cn in IMMUNE_FLAGS if bool(_attr(flag, False))]
    raw_tags = eh.get("enemyTags") or _field("enemyTags") or []
    races = [race_map.get(t, t) for t in raw_tags if t]
    dmgs = [DAMAGE_TYPE_CN.get(d, d) for d in (eh.get("damageType") or ())]

    abilities = []
    for ab in (eh.get("abilityList") or []):
        t = _clean_ak_markup(ab.get("text") or "")
        if t:
            abilities.append(t)
    # 若 handbook 没有 abilityList，尝试保留 enemy_database 里的战斗简介
    edb_desc = _clean_ak_markup(_field("description") or "")
    hb_desc = _clean_ak_markup(eh.get("description") or "")

    return {
        "key": ek,
        "name": str(eh.get("name") or _field("name") or ek).strip(),
        "code": str(eh.get("enemyIndex") or "").strip(),
        "level": LEVEL_TYPE_CN.get(eh.get("enemyLevel") or "", str(eh.get("enemyLevel") or "")),
        "motion": "空中" if motion == "FLY" else "地面",
        "fly": (motion == "FLY"),
        "apply_way": APPLY_WAY_CN.get(apply_way, str(apply_way or "")),
        "damage": dmgs,
        "races": races,
        "hp": int(round(hp)) if hp is not None else None,
        "atk": int(round(atk)) if atk is not None else None,
        "def": int(round(df)) if df is not None else None,
        "res": round(float(res), 1) if res is not None else 0,
        "ep_res": round(float(ep_res), 1) if ep_res else 0,
        "ep_dmg_res": round(float(ep_dmg_res), 1) if ep_dmg_res else 0,
        "interval": round(float(interval), 2) if interval is not None else None,
        "speed": round(float(speed), 2) if speed is not None else None,
        "weight": int(round(weight)) if weight is not None else 0,
        "range": round(float(rng), 2) if (rng is not None and float(rng) > 0) else None,
        "hp_regen": round(float(hp_regen), 1) if hp_regen else 0,
        "life_cost": int(round(lpr)) if lpr is not None else 1,
        "block_cnt": int(round(block_vol)) if (block_vol is not None and int(round(block_vol)) > 1) else 1,
        "factor": rea.get("enemyBattleEffectivenessFactor"),
        "immunes": immunes,
        "description": hb_desc or edb_desc,
        "brief_desc": edb_desc if (edb_desc and edb_desc != hb_desc) else "",
        "abilities": abilities,
        "override_note": str(ov.get("note") or "").strip(),
    }


def main():
    ap = argparse.ArgumentParser(description="同步 PRTS 卫戍协议·规程（终极模拟基准）数据到本地")
    ap.add_argument("--cache-dir", default=os.path.join(ROOT_DIR, "dev", "_prts_cache"))
    ap.add_argument("--prts-dir", default="")
    ap.add_argument("--season", default="act3autochess")
    ap.add_argument("--version", default="")
    ap.add_argument("--fetch", action="store_true", help="强制从 PRTS 重新拉取最新 JSON 与 Wikitext")
    ap.add_argument("--skip-images", action="store_true", help="跳过图片下载")
    args = ap.parse_args()

    prts_dir = args.prts_dir or args.cache_dir
    print("[1/7] Loading torappu game tables...")
    act = _load_or_fetch_torappu(args.cache_dir, "excel/activity_table.json", fetch=args.fetch)
    chars = _load_or_fetch_torappu(args.cache_dir, "excel/character_table.json", fetch=args.fetch)
    skill_table = _load_or_fetch_torappu(args.cache_dir, "excel/skill_table.json", fetch=args.fetch)
    ueq = _load_or_fetch_torappu(args.cache_dir, "excel/uniequip_table.json", fetch=args.fetch)
    beq = _load_or_fetch_torappu(args.cache_dir, "excel/battle_equip_table.json", fetch=args.fetch)
    ehb = _load_or_fetch_torappu(args.cache_dir, "excel/enemy_handbook_table.json", fetch=args.fetch)
    edb = _load_or_fetch_torappu(args.cache_dir, "levels/enemydata/enemy_database.json", fetch=args.fetch)

    ac_top = act["autoChessData"]
    season_dict = act["activity"]["AUTOCHESS"][args.season]
    ver = args.version or sorted(season_dict.keys())[-1]
    vdata = season_dict[ver]
    print(f"    Season={args.season}, Version={ver}, Mode=mode_multi_abyss (ultimate)")

    # ------------------------------------------------------------------
    # [2/7] 自选干员（6★ 非预设可获取干员）
    # ------------------------------------------------------------------
    print("[2/7] Building DIY 6-star operators & pact mappings...")
    preset_cids = {
        sc.get("tmplId") or sc.get("charId")
        for sc in (vdata.get("charShopChessDatas") or {}).values()
        if (sc.get("tmplId") or sc.get("charId"))
    }
    active_core_bonds = []
    for bid in (vdata.get("bondInfoDict") or {}):
        tb = (ac_top.get("bondInfoDict") or {}).get(bid) or {}
        if tb.get("bondType") == "SEASON":
            active_core_bonds.append((bid, tb["name"], set(tb.get("powerIdList") or [])))
    fallback_bid = (vdata.get("constData") or {}).get("fallbackBondId") or "emptyShip"
    fallback_bname = ((ac_top.get("bondInfoDict") or {}).get(fallback_bid) or {}).get("name") or "协防干员"

    diy_records = []
    for cid, ch in sorted(chars.items()):
        if not cid.startswith("char_"):
            continue
        if ch.get("rarity") != "TIER_6" or ch.get("isNotObtainable"):
            continue
        if cid in preset_cids:
            continue
        powers = set()
        for p in ([ch.get("mainPower")] + list(ch.get("subPower") or [])):
            if isinstance(p, dict):
                for fk in ("nationId", "groupId", "teamId"):
                    if p.get(fk):
                        powers.add(p[fk])
        matched = [bn for _, bn, pids in active_core_bonds if powers & pids]
        if not matched:
            matched = [fallback_bname]
        stem = cid[5:] if cid.startswith("char_") else cid
        diy_records.append({
            "char_id": cid,
            "name": str(ch["name"]).strip(),
            "art": stem,
            "head": stem,
            "tier": 5,
            "default_tier": 5,
            "pacts": matched,
            "price": 4,
            "when": [],
            "type": "自选干员",
            "proto": "",
            "prof": PROF_CN.get(ch.get("profession") or "", ch.get("profession") or ""),
            "n": "",
            "e": "",
            "diy": True,
            "appellation": str(ch.get("appellation") or "").strip(),
        })
    print(f"    DIY 6-star ops: {len(diy_records)}")

    # 写回 data/stronghold-data.json（保留全部预设干员，替换/追加 diy 干员）
    pact_data_path = os.path.join(DATA_DIR, "stronghold-data.json")
    with open(pact_data_path, encoding="utf-8") as f:
        pact_data = json.load(f)
    preset_ops = [o for o in (pact_data.get("ops") or []) if not o.get("diy")]
    preset_names = {o["name"] for o in preset_ops}
    diy_clean = []
    for r in diy_records:
        if r["name"] in preset_names:
            continue
        item = dict(r)
        item.pop("appellation", None)
        diy_clean.append(item)
    pact_data["ops"] = preset_ops + diy_clean
    with open(pact_data_path, "w", encoding="utf-8") as f:
        json.dump(pact_data, f, ensure_ascii=False, separators=(",", ":"))
    print(f"    Updated stronghold-data.json: {len(preset_ops)} preset + {len(diy_clean)} diy = {len(pact_data['ops'])} ops")

    # 下载缺失的 67 位自选干员头像 -> assets/stronghold/head/<stem>.webp
    if not args.skip_images:
        dl_cnt = 0
        for r in diy_records:
            dst = os.path.join(HEAD_DIR, r["head"] + ".webp")
            if os.path.isfile(dst):
                continue
            url = TORAPPU_ASSETS + "char_avatar/" + r["char_id"] + ".png"
            raw = _http_get(url, timeout=25)
            _save_webp_from_bytes(raw, dst, size=128)
            dl_cnt += 1
        print(f"    DIY heads downloaded: {dl_cnt} (total checked {len(diy_records)})")

    # ------------------------------------------------------------------
    # [3/7] 更新 data/op-skills.json（自选干员技能 + 天赋 + 模组 1/3 级对比）
    # ------------------------------------------------------------------
    print("[3/7] Updating op-skills.json with DIY skills & Stg.1/Stg.3 modules...")
    skills_path = os.path.join(DATA_DIR, "op-skills.json")
    with open(skills_path, encoding="utf-8") as f:
        op_skills = json.load(f)
    ops_sk_map = op_skills.setdefault("ops", {})
    for r in diy_records:
        cid = r["char_id"]
        ops_sk_map[r["name"]] = _extract_op_skill_entry(cid, chars[cid], skill_table, ueq, beq)
    with open(skills_path, "w", encoding="utf-8") as f:
        json.dump(op_skills, f, ensure_ascii=False, separators=(",", ":"))
    print(f"    Updated op-skills.json: {len(ops_sk_map)} total ops")

    # ------------------------------------------------------------------
    # [4/7] 更新 data/op_search_index.json（自选干员拼音/首字母/外文名/别名）
    # ------------------------------------------------------------------
    print("[4/7] Updating op_search_index.json...")
    sidx_path = os.path.join(DATA_DIR, "op_search_index.json")
    with open(sidx_path, encoding="utf-8") as f:
        sidx = json.load(f)
    s_ops = sidx.setdefault("ops", {})
    missing_py = []
    for r in diy_records:
        nm = r["name"]
        app = r["appellation"]
        if nm in DIY_PINYIN_ALIAS:
            py, ini, als = DIY_PINYIN_ALIAS[nm]
        else:
            missing_py.append(nm)
            py, ini, als = "", "", []
        en_list = [app] if app else []
        s_ops[nm] = {
            "py": py,
            "ini": ini,
            "alias": list(als),
            "en": en_list,
        }
    with open(sidx_path, "w", encoding="utf-8") as f:
        json.dump(sidx, f, ensure_ascii=False, separators=(",", ":"))
    print(f"    Updated op_search_index.json: {len(s_ops)} ops (missing_py={missing_py})")

    # ------------------------------------------------------------------
    # [5/7] 悬赏敌人 + 全量敌人详细档案（终极模拟基准）
    # ------------------------------------------------------------------
    print("[5/7] Building bounty enemies & full enemy-details.json (mode_multi_abyss)...")
    ehb_data = ehb.get("enemyData") or {}
    race_map = {k: str(v.get("raceName") or k) for k, v in (ehb.get("raceData") or {}).items()}
    edb_map = {e["Key"]: e["Value"] for e in (edb.get("enemies") or [])}
    rea_map = ac_top.get("randomEnemyAttributeDict") or {}

    einfo_path = os.path.join(DATA_DIR, "enemy-info.json")
    with open(einfo_path, encoding="utf-8") as f:
        einfo = json.load(f)
    mob_overrides = einfo.get("mob_overrides") or {}

    ei = vdata.get("effectInfoDataDict") or {}
    eb = vdata.get("effectBuffInfoDataDict") or {}

    bounty_by_enemy = {}
    for eid, eff in ei.items():
        bs = eb.get(eid) or []
        for bi in bs:
            if bi.get("key") != "add_enemy_kill_gain_coin":
                continue
            bb = {
                x["key"]: (x.get("valueStr") if x.get("valueStr") is not None else x.get("value"))
                for x in (bi.get("blackboard") or [])
            }
            en_id = str(bb.get("enemy_id") or "").strip()
            if not en_id:
                continue
            coin = int(round(float(bb.get("coin") or 0)))
            cnt = int(round(float(bb.get("count") or 1)))
            title = str(eff.get("effectName") or "").strip()
            desc = _clean_ak_markup(eff.get("effectDesc") or "")
            if "每场" in desc:
                dur = "后续每场"
            elif "两场" in desc:
                dur = "接下来两场"
            else:
                dur = "下场作战"
            # 提取悬赏分类（如 悬赏·飞行II -> 飞行）
            cat = ""
            m_cat = re.search(r"悬赏[·\s]*([^·\sIⅡⅢIV1-3]+)", title)
            if m_cat and m_cat.group(1) not in ("多轮",):
                c0 = m_cat.group(1)
                if c0 in ("飞行", "频次", "损伤", "持续", "隐匿", "折射", "特异", "元素", "致命", "复苏"):
                    cat = "元素" if c0 == "损伤" else c0
            entry = {
                "effect_id": eid,
                "title": title,
                "desc": desc,
                "coin": coin,
                "count": cnt,
                "duration": dur,
                "category": cat,
                "source": "机变阶段·悬赏轮选",
            }
            rec = bounty_by_enemy.setdefault(en_id, {
                "id": en_id,
                "name": str((ehb_data.get(en_id) or {}).get("name") or en_id).strip(),
                "icon": en_id,
                "min_coin": coin,
                "max_coin": coin,
                "contracts": [],
            })
            rec["min_coin"] = min(rec["min_coin"], coin)
            rec["max_coin"] = max(rec["max_coin"], coin)
            rec["contracts"].append(entry)

    # 补充鸭爵策略「“神秘顾客”」替换出的 4 名悬赏敌人说明
    duck_map = {
        "enemy_2001_duckmi": "鸭爵",
        "enemy_2002_bearmi": "高普尼克",
        "enemy_2034_sythef": "流泪小子",
        "enemy_2085_skzjxd": "圆仔",
    }
    for ek, dnm in duck_map.items():
        rec = bounty_by_enemy.setdefault(ek, {
            "id": ek, "name": dnm, "icon": ek,
            "min_coin": 1, "max_coin": 1, "contracts": [],
        })
        rec["min_coin"] = min(rec["min_coin"], 1)
        rec["max_coin"] = max(rec["max_coin"], 1)
        rec["contracts"].append({
            "effect_id": "aceffect_band_16",
            "title": "鸭爵策略·“神秘顾客”",
            "desc": "选择鸭爵策略【“神秘顾客”】时，从第5回合起可能替换部分敌人，击倒获得1资金（含联防阶段）",
            "coin": 1,
            "count": 1,
            "duration": "第5回合起随机替换",
            "category": "",
            "source": "策略·鸭爵",
        })

    bounties_list = sorted(
        bounty_by_enemy.values(),
        key=lambda r: (-int(r["max_coin"]), -int(r["min_coin"]), r["name"]),
    )
    einfo["bounties"] = bounties_list
    with open(einfo_path, "w", encoding="utf-8") as f:
        json.dump(einfo, f, ensure_ascii=False, separators=(",", ":"))
    print(f"    Updated enemy-info.json: {len(bounties_list)} unique bounty enemies")

    # 收集全项目用到的全部敌人 key（seed-core 全部 456 个 + 首领/伴生 + 悬赏）
    with open(os.path.join(DATA_DIR, "seed-core.json"), encoding="utf-8") as f:
        seed_core = json.load(f)
    all_enemy_keys = set((seed_core.get("enemy_attrs") or {}).keys())
    all_enemy_keys.update((seed_core.get("enemy_names") or {}).keys())
    for b in (einfo.get("bosses") or []):
        if b.get("id"):
            all_enemy_keys.add(b["id"])
        for sm in (b.get("summons") or []):
            if sm.get("id"):
                all_enemy_keys.add(sm["id"])
    for b in bounties_list:
        all_enemy_keys.add(b["id"])

    # 补下载缺失的敌人头像（如果有，优先检查 .webp/.png 并统一存为 .webp）
    if not args.skip_images:
        dl_en = 0
        for ek in sorted(all_enemy_keys):
            p_webp = os.path.join(OBS_ENEMY_DIR, ek + ".webp")
            p_png = os.path.join(OBS_ENEMY_DIR, ek + ".png")
            if os.path.isfile(p_webp) or os.path.isfile(p_png):
                continue
            try:
                raw = _http_get(TORAPPU_ASSETS + "enemy_icon/" + ek + ".png", timeout=20)
                _save_webp_from_bytes(raw, p_webp, size=128)
                dl_en += 1
            except Exception:
                pass
        print(f"    Missing enemy icons downloaded: {dl_en}")

    details_map = {}
    for ek in sorted(all_enemy_keys):
        if ek in edb_map or ek in ehb_data:
            details_map[ek] = _build_enemy_detail_entry(ek, edb_map, ehb_data, race_map, rea_map, mob_overrides)

    edetails_path = os.path.join(DATA_DIR, "enemy-details.json")
    with open(edetails_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "version": 1,
                "mode_id": "mode_multi_abyss",
                "mode_name": "终极模拟",
                "game_version": ver,
                "enemies": details_map,
            },
            f,
            ensure_ascii=False,
            separators=(",", ":"),
        )
    print(f"    Wrote enemy-details.json: {len(details_map)} full enemy dossiers")

    # ------------------------------------------------------------------
    # [6/7] 开局策略（全部 61 个策略 + PRTS 详细机制备注 + 发起人头像）
    # ------------------------------------------------------------------
    print("[6/7] Building data/strategies.json & downloading strategy portraits...")
    strat_wt = _fetch_prts_wikitext(
        "卫戍协议·规程/PRTS盟约记录/策略报告",
        cache_path=os.path.join(prts_dir, "strategies.wikitext"),
        fetch=args.fetch,
    )
    prts_notes = _parse_prts_strategy_notes(strat_wt)

    bdl = vdata.get("bandDataListDict") or {}
    bdd = ac_top.get("bandDataDict") or {}
    core_bond_names = [bn for _, bn, _ in active_core_bonds]
    strat_list = []
    for bid, b in sorted(bdl.items(), key=lambda kv: int(kv[1].get("sortId") or 999)):
        b0 = bdd.get(bid) or {}
        initiator = str(b0.get("bandName") or bid).strip()
        icon_id = str(b0.get("bandIconId") or bid).strip()
        raw_desc = str(b.get("bandDesc") or "")
        clean_desc = _clean_ak_markup(raw_desc)
        m_title = re.search(r"【([^】]+)】", clean_desc)
        sname = m_title.group(1).strip() if m_title else initiator
        body_desc = re.sub(r"^【[^】]+】\s*\n?", "", clean_desc).strip()

        btype = "bond" if b.get("bandType") == "BONDRELEVANT" else "general"
        triggers = []
        if "被动效果" in body_desc:
            triggers.append("passive")
        if "点击使用" in body_desc:
            triggers.append("click")
        if "拖拽使用" in body_desc:
            triggers.append("drag")
        if ("升级" in body_desc) or ("解锁" in body_desc) or ("效果替换为" in body_desc) or ("效果改为" in body_desc):
            triggers.append("evolve")
        if not triggers:
            triggers.append("passive")

        # 识别关联的核心盟约（盟约型策略优先）
        rel_pacts = []
        if btype == "bond":
            for pn in core_bond_names:
                if ("【%s】" % pn) in body_desc or ("【%s】" % pn) in str(b0.get("unlockDesc") or ""):
                    rel_pacts.append(pn)

        note = prts_notes.get((initiator, sname)) or prts_notes.get(initiator) or ""
        inactive = list(b.get("inactiveModeIdList") or ())
        mode_note = ""
        if "mode_single_1" in inactive and "mode_multi_abyss" not in inactive:
            mode_note = "仅限联合模拟使用（个人模拟不可用）"
        elif "mode_single_funny" in inactive and "mode_multi_abyss" not in inactive:
            mode_note = "终极模拟可用（极速模拟不可用）"

        strat_list.append({
            "id": bid,
            "sort": int(b.get("sortId") or 999),
            "initiator": initiator,
            "name": sname,
            "hp": int(b.get("totalHp") or 0),
            "category": btype,
            "triggers": triggers,
            "pacts": rel_pacts,
            "desc": body_desc,
            "unlock": str(b0.get("unlockDesc") or "").strip(),
            "note": note,
            "mode_note": mode_note,
            "icon": icon_id,
            "available_in_abyss": ("mode_multi_abyss" not in inactive),
        })

    if not args.skip_images:
        img_urls = _fetch_strategy_image_urls()
        dl_st = 0
        miss_st = []
        for s in strat_list:
            dst = os.path.join(STRAT_DIR, s["icon"] + ".webp")
            if os.path.isfile(dst):
                continue
            u = img_urls.get(s["initiator"])
            if not u:
                miss_st.append(s["initiator"])
                continue
            raw = _http_get(u, timeout=25)
            _save_webp_from_bytes(raw, dst, size=128)
            dl_st += 1
        print(f"    Strategy portraits downloaded: {dl_st} (missing={miss_st})")

    strat_path = os.path.join(DATA_DIR, "strategies.json")
    with open(strat_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "version": 1,
                "mode_id": "mode_multi_abyss",
                "mode_name": "终极模拟",
                "game_version": ver,
                "strategies": strat_list,
            },
            f,
            ensure_ascii=False,
            separators=(",", ":"),
        )
    print(f"    Wrote strategies.json: {len(strat_list)} strategies")
    print("[7/7] Sync complete.")


if __name__ == "__main__":
    main()
