# -*- coding: utf-8 -*-
"""搜索索引：正式名（子串 / 全拼前缀 / 首字母前缀）+ 别名 / 外文名（子串匹配）。

规则（按用户要求）：
  1. 正式名要松：「史尔特尔」用 se（首字母 setê -> 前缀 se）能搜到，用 shier / shierteer（全拼前缀）也能搜到，
     用英文名 surtr 也能搜到；装备还是原名子串。
  2. 别名表照抄社区那套：42 -> 史尔特尔，52 -> 乌尔比安，银老板 -> 凛御银灰……
  3. 别名**不**做拼音 / 首字母推导：小皇帝是冻河的别名，但不能用 xhd 搜到冻河，否则别名套别名没完没了。
     所以别名和外文名只做字面子串（大小写 / 空格 / 标点不敏感）。

索引数据（全拼、首字母、别名、外文名）由 dev/sync_prts_data.py 同步维护并写入 op_search_index.json，
运行时不依赖 pypinyin —— 干员表基本不变，为几百 KB 的拼音词典多背一个依赖不值。
"""
import json
import os
import sys
import unicodedata

INDEX_NAME = "op_search_index.json"
_ASCII_LETTERS = set("abcdefghijklmnopqrstuvwxyz")


def normalize(s):
    """只留小写字母 / 数字 / 汉字：'Blue Poison'、'blue-poison'、'blue poison' 视为同一个。

    先做 NFKC：中文输入法没切回来时打出来的是全角「ｓｅ」「４２」，
    以前这些字符全被白名单丢掉 → 查询归一化成空串 → match() 退化成"不过滤"，
    界面上表现为"一搜就把 213 张全列出来"，看着像搜坏了。
    """
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s)
    out = []
    for ch in s.lower():
        if ("0" <= ch <= "9") or ("a" <= ch <= "z") or ("一" <= ch <= "鿿"):
            out.append(ch)
    return "".join(out)


class Index:
    """搜索索引（干员 + 装备）。没有索引数据时自动退化成「原名子串」，不影响主功能。

    装备也有全拼/首字母（ver 2 起）：shoulei / sl 都能搜到「突袭手雷」。
    装备没有别名和外文名体系，所以这两项只对干员生效。
    """

    def __init__(self, ops=None, weapons=None):
        self.ops = ops or {}
        self.weapons = weapons or {}
        # 索引文件缺失/损坏时 load() 会退化成空索引：拼音（se/shier/sl）、别名（42/银老板）、
        # 外文名全部失效，只剩正式名子串能搜。退化是静默的，用户只会报"搜索变笨了"，
        # 所以留一个标志给 UI 提示「拼音/别名索引未加载」。
        self.broken = False
        # 预归一化别名与外文名，避免每次搜索重复 normalize()
        self._norm_aliases = {}
        for name, e in self.ops.items():
            if not isinstance(e, dict):
                continue
            al = []
            for a in (e.get("alias") or ()):
                na = normalize(a)
                if na:
                    al.append(na)
            for a in (e.get("en") or ()):
                na = normalize(a)
                if na:
                    al.append(na)
            if al:
                self._norm_aliases[name] = tuple(al)

    @classmethod
    def load(cls, path=None):
        if path is None:
            if getattr(sys, "frozen", False):
                base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
            else:
                base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            cand = os.path.join(base, "data", INDEX_NAME)
            path = cand if os.path.exists(cand) else os.path.join(base, INDEX_NAME)
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            return cls(raw.get("ops") or {}, raw.get("weapons") or {})
        except Exception:
            # 缺 data/op_search_index.json / JSON 损坏 / 被安全软件锁住：照旧退化成
            # 「原名子串」，但把 broken 置真让上层能提示，别再装没事。
            idx = cls()
            idx.broken = True
            return idx

    def __len__(self):
        # 保持历史语义：只数干员
        return len(self.ops)

    def entry(self, name):
        return self.ops.get(name)

    def _entry(self, name, kind):
        return ((self.ops if kind == "op" else self.weapons).get(name)) or {}

    # 匹配档位：数字越小排越前。搜「艾」时 艾丝黛尔/艾雅法拉/艾丽妮 必须排在
    # 纯烬艾雅法拉 前面 —— 前缀命中永远优先于"中间命中"。
    RANK_PREFIX = 0        # 正式名以查询开头
    RANK_NAME = 1          # 正式名中间命中
    RANK_PINYIN = 2        # 全拼 / 首字母**前缀**（se -> sete）
    RANK_PINYIN_SUB = 3    # 全拼 / 首字母**中间命中**（shoulei -> tuxishoulei、sl -> txsl）
    RANK_ALIAS = 4         # 别名 / 外文名命中
    RANK_OTHER = 5         # 兜底（不该出现：match 为真才有意义）

    # 单字母只做前缀匹配：否则 "a" 会在几乎所有全拼里"中间命中"，一搜就是一大片
    PINYIN_SUB_MIN = 2

    def pinyin_rank(self, name, kind, nq):
        """拼音命中档位；不命中返回 None。装备和干员同一套规则。"""
        if not nq or not set(nq) <= _ASCII_LETTERS:
            return None
        e = self._entry(name, kind)
        py = e.get("py") or ""
        ini = e.get("ini") or ""
        if py.startswith(nq) or ini.startswith(nq):
            return self.RANK_PINYIN
        if len(nq) >= self.PINYIN_SUB_MIN and (nq in py or nq in ini):
            return self.RANK_PINYIN_SUB
        return None

    def alias_rank(self, name, kind, nq):
        """别名 / 外文名命中档位；不命中返回 None（只有干员有别名体系）。"""
        if kind != "op":
            return None
        for na in self._norm_aliases.get(name, ()):
            if nq in na:
                return self.RANK_ALIAS
        return None

    def rank(self, name, kind, q):
        """命中档位，越小越靠前（只在 match() 已经为真时调用）。"""
        nq = normalize(q)
        if not nq:
            return self.RANK_PREFIX
        nn = normalize(name)
        if nn.startswith(nq):
            return self.RANK_PREFIX
        if nq in nn:
            return self.RANK_NAME
        r = self.pinyin_rank(name, kind, nq)
        if r is not None:
            return r
        if self.alias_rank(name, kind, nq) is not None:
            return self.RANK_ALIAS
        return self.RANK_OTHER

    def match(self, name, kind, q):
        """name 这个条目是否命中搜索词 q。kind: 'op' | 'wp'。"""
        if not (q or "").strip():
            return True                      # 空查询 = 不筛
        nq = normalize(q)
        if not nq:
            return False                     # 有查询却归一化成空（纯标点/怪字符）：谁都不匹配，
                                             # 别退化成"不过滤"把全部卡片倒出来
        if nq in normalize(name):
            return True
        # 全拼 / 首字母：装备和干员同一套（前缀 + 中间命中，见 pinyin_rank）
        if self.pinyin_rank(name, kind, nq) is not None:
            return True
        # 别名 / 外文名：只认字面（不做拼音推导，防套娃）
        return self.alias_rank(name, kind, nq) is not None


if __name__ == "__main__":
    idx = Index.load()
    if not idx:
        print("index missing:", INDEX_NAME)
        sys.exit(1)
    print("entries:", len(idx))
    for q in ("se", "shier", "shierteer", "surtr", "42", "52", "xhd", "xiaohuangdi",
              "donghe", "silverash", "银老板", "42jie", "jici"):
        hits = [n for n in idx.ops if idx.match(n, "op", q)]
        print("%-12s %s" % (q, hits))
    print("--- weapons (%d) ---" % len(idx.weapons))
    for q in ("shoulei", "sl", "duandao", "dd", "tuxi", "wszc", "重锤", "xitong"):
        hits = sorted((n for n in idx.weapons if idx.match(n, "wp", q)),
                      key=lambda n: idx.rank(n, "wp", q))
        print("%-12s %s" % (q, hits))
