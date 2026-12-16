# -*- coding: utf-8 -*-
"""种子引擎：卫戍协议敌情预测的正向推演与全空间候选反推（纯 Python/numpy 实现 + numba 并行扫描）。

  1) 607 格加法滞后 RNG（lag=334），状态格按需用 H(seed, idx) 哈希初始化；
     每 64 抽做一次 epoch：**只补未初始化的格**，已累加过的格保持原值，游标不动、计数清零。
  2) 战术简报：一条流上 5 次等权不放回抽样（首领 10 → 地图 9 → 特训 8 选 3 → 5 次要 → 5 核心）。
  3) 回合排布：15 格模板 [0,0,0,1,1,1,2,2,2,3*6] 用同一条流做 14 次 Fisher-Yates。
  4) 每回合敌人组：.NET System.Random(|seed|)，游标从 (1,32) 起、每回合各 +1，
     按 (特训类型 + 半区) 在怪组表里按 P 落段取 S/E/N。

前 607 抽有闭式（每抽用到的两个格都是首次使用）：
    d_k = (H(seed, 334-k) + H(seed, 607-k) + [k>273]·H(seed, 880-k)) >> 32 & 0x7FFFFFFF
k>273 那一项是「j 格在 k-273 抽当过 i 格、被累加过」。
"""
from collections import deque
import json
import os
import struct
import sys
import threading

import numpy as np

_GROUND_PASSABLE = frozenset("EScdfimorux")
_SPFA_DIRS = ((1, 0), (0, 1), (-1, 0), (0, -1))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _data_dir():
    """只读数据目录：源码运行是仓库 data/，打包后是 exe 解包出来的 data/。"""
    try:
        import pacts_core
        return os.path.join(pacts_core.resource_dir(), "data")
    except Exception:
        return os.path.join(ROOT, "data")


DATA_DIR = _data_dir()

M64 = (1 << 64) - 1
M31 = 0x7FFFFFFF
_C53 = (1 << 51) - (1 << 20)
_CELLS = 607
_STEP_BASE = 15          # 每局固定 15 抽（简报），再加「人数」抽

_SCAN_LOCK = threading.Lock()
try:                     # numba 只用于扫种子；缺了也能跑（只是扫不动 2^31）
    from numba import config as _numba_config
    from numba import get_num_threads, get_thread_id, njit, prange, set_num_threads
    _HAS_NUMBA = True
except Exception:        # pragma: no cover
    _numba_config = None
    _HAS_NUMBA = False

_MBIG = 2147483647
_MSEED = 161803398


def _dotnet_seed_array(sub):
    # C# .NET System.Random(Int32 Seed) 取绝对值（对 Int32.MinValue 经模 _MBIG 等价于 abs(-1)=1）
    sub = abs(int(sub)) % _MBIG
    sa = [0] * 56
    mj = (_MSEED - sub) % _MBIG
    sa[55] = mj
    mk = 1
    for i in range(1, 55):
        ii = (21 * i) % 55
        sa[ii] = mk
        mk = mj - mk
        if mk < 0:
            mk += _MBIG
        mj = sa[ii]
    for _ in range(4):
        for i in range(1, 56):
            sa[i] -= sa[1 + (i + 30) % 55]
            if sa[i] < 0:
                sa[i] += _MBIG
    return sa


class _Stream(object):
    """从第 skip 抽开始的正向流。"""

    def __init__(self, engine, seed, skip=0):
        self.e = engine
        self.seed = int(seed)
        self.k = int(skip)

    def next(self):
        self.k += 1
        return self.e.draw(self.seed, self.k)


def _bits(mask):
    n = 0
    while mask:
        mask &= mask - 1
        n += 1
    return n


def _pop_index(mask, idx, width):
    cnt = -1
    for i in range(width):
        if (mask >> i) & 1:
            cnt += 1
            if cnt == idx:
                return i
    return width - 1


def _sample_mask(nxt, mask, width, take, weight=10):
    """同权重不放回抽样（首领/盟约 10、特训 3）；使用精确 Go Int31n 拒绝采样，返回 (选中下标, 新 mask)。"""
    out = []
    for _ in range(take):
        total = _bits(mask) * weight
        lim = (1 << 31) - ((1 << 31) % total)
        d = nxt()
        while d >= lim:
            d = nxt()
        r = d % total
        idx = r // weight
        i = _pop_index(mask, idx, width)
        out.append(i)
        mask &= ~(1 << i)
    return out, mask


def _sample_weighted_mask(nxt, mask, weights, take):
    """不等权重不放回抽样（如 12-02 后的地图权重 m09/m12=10、其余=50）；精确 Go Int31n 拒绝采样。"""
    width = len(weights)
    out = []
    for _ in range(take):
        total = 0
        for i in range(width):
            if (mask >> i) & 1:
                total += int(weights[i])
        if total <= 0:
            break
        lim = (1 << 31) - ((1 << 31) % total)
        d = nxt()
        while d >= lim:
            d = nxt()
        r = d % total
        chosen = width - 1
        acc = 0
        for i in range(width):
            if (mask >> i) & 1:
                acc += int(weights[i])
                if r < acc:
                    chosen = i
                    break
        out.append(chosen)
        mask &= ~(1 << chosen)
    return out, mask


class SeedEngine(object):
    """正向推演 + 候选扫描。"""

    def __init__(self, data_dir=None):
        self.data_dir = data_dir or DATA_DIR
        with open(os.path.join(self.data_dir, "seed-core.json"), encoding="utf-8") as _f:
            core = json.load(_f)
        self.core = core
        self.bosses = core["bosses"]
        self.stages = core["stages"]
        self._stage_weights = [int(s.get("weight", 50)) for s in self.stages]
        self._stage_weights_arr = np.array(self._stage_weights, dtype=np.int64)
        self.types = core["types"]
        self.sec_bonds = core["sec_bonds"]
        self.core_bonds = core["core_bonds"]
        self.round_levels = {r["round"]: r["levels"] for r in core["rounds"]}
        self.levels = core["levels"]
        self.boards = core.get("boards") or {}
        self.enemy_names = core.get("enemy_names") or {}
        self.enemy_attrs = core.get("enemy_attrs") or {}
        self.const_data = core.get("const_data") or {}
        self.boss_enemy_ids = frozenset(core.get("boss_enemy_ids") or ())
        self.r14_boss_levels = core.get("r14_boss_levels") or {}
        self.r15_bosses = core.get("r15_bosses") or []
        self._r15_by_id = {x["id"]: x for x in self.r15_bosses}
        self._boss_by_id = {b["id"]: b for b in self.bosses}
        cd = self.const_data
        self._tpl_map = {
            cd.get("templateEnemyNormal", "enemy_1422_lrsldr"): ("normal", False),
            cd.get("templateEnemyElite", "enemy_1427_lrnazg"): ("elite", False),
            cd.get("templateEnemySpecial", "enemy_1425_lrcmra"): ("special", False),
            cd.get("templateEnemyNormalFly", "enemy_1005_yokai"): ("normal", True),
            cd.get("templateEnemyEliteFly", "enemy_1042_frostd"): ("elite", True),
            cd.get("templateEnemySpecialFly", "enemy_1040_bombd"): ("special", True),
        }
        self._spfa_cache = {}
        self._wave_cache = {}

        with open(os.path.join(self.data_dir, "seed-rng-table.bin"), "rb") as _f:
            raw = _f.read()
        recs = []
        c0 = np.zeros(_CELLS, np.uint64)
        w1 = np.zeros(_CELLS, np.uint64)
        w2 = np.zeros(_CELLS, np.uint64)
        w3 = np.zeros(_CELLS, np.uint64)
        for i in range(_CELLS):
            a, b, c, d = struct.unpack_from("<QIII", raw, 24 * i)
            recs.append((a, b, c, d))
            c0[i], w1[i], w2[i], w3[i] = a, b, c, d
        self._recs = recs
        self._c0, self._w1, self._w2, self._w3 = c0, w1, w2, w3

        self._waves = self._load_waves()
        self._boss_idx = {b["id"]: i for i, b in enumerate(self.bosses)}
        self._stage_idx = {s["id"]: i for i, s in enumerate(self.stages)}
        self._type_idx = {t["id"]: i for i, t in enumerate(self.types)}
        self._sec_idx = {b["id"]: i for i, b in enumerate(self.sec_bonds)}
        self._core_idx = {b["id"]: i for i, b in enumerate(self.core_bonds)}
        self._bond_names = {}
        for group in (self.sec_bonds, self.core_bonds):
            for b in group:
                self._bond_names[b["id"]] = b["name"]

    # ------------------------------------------------------------------ 数据
    def _load_waves(self):
        with open(os.path.join(self.data_dir, "enemy-waves.json"), encoding="utf-8") as _f:
            raw = json.load(_f)
        groups = {}
        for g in raw["groups"]:
            groups.setdefault((g["enemy_type"], g["half"]), []).append(g)
        for k in groups:
            groups[k].sort(key=lambda g: g["group_index"])
        return groups

    @staticmethod
    def active_slots(round_no):
        """该回合实际会在游戏中出怪的波次槽位（1-2、14-15 仅普通，3 普通+精英，4-13 特训+普通+精英）。"""
        r = int(round_no)
        if r <= 2 or r >= 14:
            return ("normal",)
        if r == 3:
            return ("normal", "elite")
        return ("special", "normal", "elite")

    def possible_round_options(self, round_no, brief_type_ids, round_filters=None):
        """按当前简报（3 个特训类型 + 特异）推算这一回合可能出现的特性与敌人。

        round_filters: 该回合已选字段 dict（可含 type / special / normal / elite），
        用于同回合联动收窄（选了普通怪后，精英/特训怪与特性自动收窄到包含该普通怪的怪组）。
        返回 (types_list, slot_rows)，其中 slot_rows = [(field, [enemy_name, ...]), ...]。
        """
        r = int(round_no)
        half = "first" if r <= 7 else "second"
        active = self.active_slots(r)
        type_names = []
        for tid in (brief_type_ids or ()):
            tn = self.type_name(tid)
            if tn and tn not in type_names:
                type_names.append(tn)
        if "特异" not in type_names:
            type_names.append("特异")

        all_groups = []
        for tn in type_names:
            for g in self._waves.get((tn, half), ()):
                if int(g.get("weight", 1)) <= 0:
                    continue
                slots = g.get("slots") or {}
                all_groups.append({
                    "type": tn,
                    "special": slots.get("S", ""),
                    "normal": slots.get("N", ""),
                    "elite": slots.get("E", ""),
                })

        rf = dict(round_filters or {})

        def _match_except(grp, skip_key):
            for k, v in rf.items():
                if k == skip_key or not v:
                    continue
                if grp.get(k) != v:
                    return False
            return True

        types_out = []
        for g in all_groups:
            if _match_except(g, "type") and g["type"] not in types_out:
                types_out.append(g["type"])

        slot_rows = []
        for field in active:
            names = []
            for g in all_groups:
                if not _match_except(g, field):
                    continue
                nm = g.get(field) or ""
                if nm and nm not in names:
                    names.append(nm)
            slot_rows.append((field, names))
        return types_out, slot_rows

    @staticmethod
    def _edit_dist(a, b):
        if a == b:
            return 0
        la, lb = len(a), len(b)
        if la < lb:
            a, b, la, lb = b, a, lb, la
        prev = list(range(lb + 1))
        for i, ca in enumerate(a, 1):
            cur = [i]
            for j, cb in enumerate(b, 1):
                cur.append(min(cur[-1] + 1, prev[j] + 1, prev[j - 1] + (0 if ca == cb else 1)))
            prev = cur
        return prev[-1]

    def match_round_enemies(self, round_no, brief_type_ids, raw_names):
        """把按 T 识别出的敌人名单匹配到该回合活跃槽位（normal / elite / special）。

        支持官方名与 enemy-waves.json 里的 slot_aliases，以及在该回合小词表内的严格容错纠偏。
        返回 (slot_dict, unmatched_names)。
        """
        r = int(round_no)
        half = "first" if r <= 7 else "second"
        active = self.active_slots(r)
        slot_code = {"normal": "N", "elite": "E", "special": "S"}

        if brief_type_ids and len(brief_type_ids) == 3:
            type_names = []
            for tid in brief_type_ids:
                tn = self.type_name(tid)
                if tn and tn not in type_names:
                    type_names.append(tn)
            if "特异" not in type_names:
                type_names.append("特异")
        else:
            type_names = list({k[0] for k in self._waves.keys()})

        # 建立 (field -> canonical_name) 与 alias -> canonical_name 索引
        alias_to_canon = {}       # (field, alias) -> canonical
        groups = []
        for tn in type_names:
            for g in self._waves.get((tn, half), ()):
                if int(g.get("weight", 1)) <= 0:
                    continue
                slots = g.get("slots") or {}
                aliases = g.get("slot_aliases") or {}
                g_rec = {}
                for f in active:
                    sc = slot_code[f]
                    cn = str(slots.get(sc) or "").strip()
                    if not cn:
                        continue
                    g_rec[f] = cn
                    alias_to_canon[(f, cn)] = cn
                    for al in (aliases.get(sc) or ()):
                        als = str(al or "").strip()
                        if als:
                            alias_to_canon[(f, als)] = cn
                if g_rec:
                    groups.append(g_rec)

        # 每个识别词 -> 可能命中的 (field, canonical_name) 候选集合
        all_alias_items = list(alias_to_canon.items())
        matched_per_raw = []
        unmatched = []
        for raw in (raw_names or ()):
            nm = str(raw or "").strip()
            if not nm or nm in _FIXED_IGNORE:
                continue
            exact = [(f, cn) for (f, al), cn in all_alias_items if al == nm]
            if exact:
                matched_per_raw.append(list(dict.fromkeys(exact)))
                continue
            # 回合小词表内严格纠偏（优先精确，其次高置信唯一最优）
            best_s, second_s = 0.0, 0.0
            best_al = ""
            seen_al = set()
            for (_f, al), _cn in all_alias_items:
                if al in seen_al:
                    continue
                seen_al.add(al)
                if abs(len(al) - len(nm)) > 2:
                    continue
                d = self._edit_dist(nm, al)
                s = 1.0 - float(d) / float(max(len(nm), len(al)))
                if s > best_s:
                    best_s, second_s, best_al = s, best_s, al
                elif s > second_s:
                    second_s = s
            min_s = 0.50 if len(nm) <= 2 else 0.72
            if best_al and best_s >= min_s and (best_s - second_s) >= 0.10:
                hits = [(f, cn) for (f, al), cn in all_alias_items if al == best_al]
                matched_per_raw.append(list(dict.fromkeys(hits)))
            else:
                unmatched.append(nm)

        # 用怪组联合打分消歧（同一只怪可能在不同怪组里分属 N 和 E）
        if not matched_per_raw:
            return {}, unmatched
        best_grp = None
        best_score = 0
        for g in groups:
            sc = 0
            for cands in matched_per_raw:
                if any(g.get(f) == cn for f, cn in cands):
                    sc += 1
            if sc > best_score:
                best_score = sc
                best_grp = g

        out = {}
        for cands in matched_per_raw:
            chosen = None
            if len(cands) == 1:
                chosen = cands[0]
            elif best_grp is not None:
                in_best = [(f, cn) for f, cn in cands if best_grp.get(f) == cn]
                if len(in_best) == 1:
                    chosen = in_best[0]
                elif in_best:
                    for f, cn in in_best:
                        if f not in out:
                            chosen = (f, cn)
                            break
            if chosen is not None and chosen[0] not in out:
                out[chosen[0]] = chosen[1]
        return out, unmatched

    def type_name(self, tid):
        if tid in (0, None):
            return "特异"      # 槽 3 的哨兵值：特异回合不对应任何特训类型
        for t in self.types:
            if t["id"] == tid:
                return t["name"]
        return str(tid)

    def boss_name(self, bid):
        b = self._boss_by_id.get(bid)
        if b:
            return b["name"]
        b15 = self._r15_by_id.get(bid)
        if b15:
            return b15["name"]
        return bid or ""

    def boss_icon_key(self, bid):
        b = self._boss_by_id.get(bid)
        if b:
            return b.get("icon") or b.get("enemy") or ""
        b15 = self._r15_by_id.get(bid)
        if b15:
            return b15.get("icon") or b15.get("enemy") or ""
        return ""

    def stage_name(self, sid):
        for s in self.stages:
            if s["id"] == sid:
                return s["short"]
        return sid or ""

    def bond_name(self, bid):
        return self._bond_names.get(bid, bid)

    def enemy_name(self, key):
        nm = self.enemy_names.get(key or "", "")
        return nm or (key or "").replace("enemy_", "")

    # -------------------------------------------------------- 波次数量与路线
    def enemy_power(self, key):
        a = self.enemy_attrs.get(key)
        if not a:
            return 0.0
        cd = self.const_data
        return (
            float(a["hp"]) * float(cd.get("enemyMaxHpFactor", 1.0))
            + float(a["atk"]) * float(cd.get("enemyAtkFactor", 5.0))
            + float(a["def"]) * float(cd.get("enemyDefFactor", 3.0))
            + float(a["res"]) * float(cd.get("enemyMagicResistanceFactor", 3.0))
        )

    def scale_enemy_count(self, base_count, tpl_key, rep_key):
        """按卫戍协议替换规则换算单波出怪数量（银行家舍入后限幅到 [1, 5]）。"""
        a0 = self.enemy_attrs.get(tpl_key)
        a1 = self.enemy_attrs.get(rep_key)
        if not a0 or not a1:
            return int(base_count)
        p0, f0 = self.enemy_power(tpl_key), float(a0.get("factor") or 1.0)
        p1, f1 = self.enemy_power(rep_key), float(a1.get("factor") or 1.0)
        if p1 <= 0.0 or f0 <= 0.0:
            return int(base_count)
        raw = float(base_count) * (p0 / f0) / (p1 / f1)
        cd = self.const_data
        lo = int(cd.get("minReplacedEnemyCount", 1))
        hi = int(cd.get("maxReplacedEnemyCount", 5))
        return max(lo, min(hi, int(round(raw))))

    def compute_level_counts(self, level_id, role_keys):
        """快速汇总某一关各槽位（special/normal/elite）出怪数与总怪数（不做寻路）。"""
        lv = self.levels.get(level_id)
        if not lv:
            return {}, 0
        n_key = role_keys.get("normal") or ""
        is_fly = bool((self.enemy_attrs.get(n_key) or {}).get("fly", False))
        slot_sum = {"special": 0, "normal": 0, "elite": 0}
        total = 0
        for act in lv.get("actions") or ():
            k = act["key"]
            tpl = self._tpl_map.get(k)
            if tpl is not None:
                role, tpl_fly = tpl
                if tpl_fly != is_fly:
                    continue
                rep_k = role_keys.get(role) or ""
                c1 = self.scale_enemy_count(int(act["count"]), k, rep_k) if rep_k else int(act["count"])
                slot_sum[role] = slot_sum.get(role, 0) + c1
                total += c1
            else:
                total += int(act["count"])
        return slot_sum, total

    @staticmethod
    def _tile_passable(grid, r, c, fly):
        if r < 0 or r >= len(grid) or c < 0 or c >= len(grid[r]):
            return False
        ch = grid[r][c]
        if fly:
            return ch not in (".", "?")
        return ch in _GROUND_PASSABLE

    def _spfa_field(self, cache_key, grid, fly, goal_r, goal_c):
        """基于网格的 SPFA 距离场 + Bresenham 视线下一跳压缩寻路。"""
        cached = self._spfa_cache.get(cache_key)
        if cached is not None:
            return cached
        H = len(grid)
        W = max((len(row) for row in grid), default=0)
        dist = [-1] * (H * W)
        nxt = [None] * (H * W)
        block = [False] * (H * W)
        for r in range(H):
            row = grid[r]
            for c in range(len(row)):
                if (not fly) and row[c] == "c":
                    block[r * W + c] = True

        if not self._tile_passable(grid, goal_r, goal_c, fly):
            res = (H, W, dist, nxt)
            self._spfa_cache[cache_key] = res
            return res

        in_q = [False] * (H * W)
        q = deque()
        gi = goal_r * W + goal_c
        dist[gi] = 0
        in_q[gi] = True
        q.append((goal_r, goal_c))

        while q:
            r, c = q.popleft()
            idx = r * W + c
            in_q[idx] = False
            base_d = dist[idx]
            for dr, dc in _SPFA_DIRS:
                nr, nc = r + dr, c + dc
                if not self._tile_passable(grid, nr, nc, fly):
                    continue
                ni = nr * W + nc
                nd = base_d + (1000 if block[ni] else 1)
                if dist[ni] < 0 or nd < dist[ni]:
                    dist[ni] = nd
                    nxt[ni] = (r, c)
                    if not in_q[ni]:
                        in_q[ni] = True
                        q.append((nr, nc))

        def cell_ok(rr, cc):
            if rr < 0 or rr >= H or cc < 0 or cc >= W:
                return False
            ii = rr * W + cc
            return dist[ii] >= 0 and (not block[ii])

        def can_shortcut(r0, c0, r1, c1):
            steep = abs(r0 - r1) > abs(c0 - c1)
            if steep:
                x0, y0, x1, y1 = r0, c0, r1, c1
            else:
                x0, y0, x1, y1 = c0, r0, c1, r1
            if x0 > x1:
                x0, x1 = x1, x0
                y0, y1 = y1, y0
            dy = abs(y1 - y0)
            if dy <= 1:
                rmin, rmax = (r0, r1) if r0 <= r1 else (r1, r0)
                cmin, cmax = (c0, c1) if c0 <= c1 else (c1, c0)
                for rr in range(rmin, rmax + 1):
                    for cc in range(cmin, cmax + 1):
                        if not cell_ok(rr, cc):
                            return False
            dx = x1 - x0
            ystep = 1 if y1 > y0 else -1
            err = -dx
            y = y0
            for x in range(x0, x1 + 1):
                rr, cc = (x, y) if steep else (y, x)
                if not cell_ok(rr, cc):
                    return False
                err += 2 * dy
                if x < x1 and err >= 0:
                    rr1, cc1 = (x, y + ystep) if steep else (y + ystep, x)
                    rr2, cc2 = (x + 1, y) if steep else (y, x + 1)
                    if (not cell_ok(rr1, cc1)) or (not cell_ok(rr2, cc2)):
                        return False
                    err -= 2 * dx
                    y += ystep
            return True

        for r in range(H):
            for c in range(W):
                ii = r * W + c
                cur = nxt[ii]
                if cur is None:
                    continue
                xr, xc = cur
                while True:
                    ni = xr * W + xc
                    nn = nxt[ni]
                    if nn is None:
                        break
                    nr, nc = nn
                    if not can_shortcut(r, c, nr, nc):
                        break
                    xr, xc = nr, nc
                nxt[ii] = (xr, xc)

        res = (H, W, dist, nxt)
        self._spfa_cache[cache_key] = res
        return res

    def _trace_leg(self, stage_id, is_boss_map, grid, fly, start_pt, goal_pt):
        ck = (stage_id, is_boss_map, fly, int(goal_pt[0]), int(goal_pt[1]))
        H, W, dist, nxt = self._spfa_field(ck, grid, fly, int(goal_pt[0]), int(goal_pt[1]))
        sr, sc = int(start_pt[0]), int(start_pt[1])
        if sr < 0 or sr >= H or sc < 0 or sc >= W or dist[sr * W + sc] < 0:
            return [[sr, sc]]
        out = [[sr, sc]]
        r, c = sr, sc
        gr, gc = int(goal_pt[0]), int(goal_pt[1])
        guard = 0
        while (r, c) != (gr, gc) and guard < 256:
            nn = nxt[r * W + c]
            if nn is None:
                break
            r, c = nn
            out.append([r, c])
            guard += 1
        return out

    def _compute_route_path(self, stage_id, is_boss_map, grid, rt):
        fly = bool(rt.get("fly", False))
        start = [int(rt["start"][0]), int(rt["start"][1])]
        end = [int(rt["end"][0]), int(rt["end"][1])]
        cps = rt.get("checkpoints") or ()
        legs = [[list(start)]]
        has_patrol = False
        patrol_pts = []
        cur = list(start)
        i = 0
        n_cp = len(cps)
        while i < n_cp:
            cp = cps[i]
            t = cp.get("type")
            if t == "MOVE":
                tgt = [int(cp["row"]), int(cp["col"])]
                seg = self._trace_leg(stage_id, is_boss_map, grid, fly, cur, tgt)
                if len(seg) > 1:
                    legs[-1].extend(seg[1:])
                    cur = list(seg[-1])
            elif t == "PATROL_MOVE":
                has_patrol = True
                while i < n_cp and cps[i].get("type") == "PATROL_MOVE":
                    patrol_pts.append([int(cps[i]["row"]), int(cps[i]["col"])])
                    i += 1
                for pt in patrol_pts + [patrol_pts[0]]:
                    seg = self._trace_leg(stage_id, is_boss_map, grid, fly, cur, pt)
                    if len(seg) > 1:
                        legs[-1].extend(seg[1:])
                        cur = list(seg[-1])
                break
            elif t == "APPEAR_AT_POS":
                cur = [int(cp["row"]), int(cp["col"])]
                legs.append([list(cur)])
            i += 1
        else:
            seg = self._trace_leg(stage_id, is_boss_map, grid, fly, cur, end)
            if len(seg) > 1:
                legs[-1].extend(seg[1:])

        stays = (len(legs) == 1 and len(legs[0]) <= 1)
        return {
            "fly": fly,
            "legs": legs,
            "patrol": has_patrol and (not stays),
            "stays": stays,
        }

    def round_wave(self, stage_id, round_row, boss_id=None, hidden_boss=None):
        """生成某一回合的精确出怪表、分入口时间轴与战场路线。"""
        if not round_row:
            return None
        rnd = int(round_row.get("round") or 0)
        if rnd == 15:
            b15 = self._r15_by_id.get(hidden_boss or "")
            lvl_id = b15["level"] if b15 else ""
        elif rnd == 14:
            lvl_id = self.r14_boss_levels.get(boss_id or "") or round_row.get("level") or ""
        else:
            lvl_id = round_row.get("level") or ""
        if not lvl_id or lvl_id not in self.levels:
            return None

        s_key = round_row.get("special_key") or ""
        n_key = round_row.get("normal_key") or ""
        e_key = round_row.get("elite_key") or ""
        cache_key = (stage_id or "", lvl_id, s_key, n_key, e_key)
        cached = self._wave_cache.get(cache_key)
        if cached is not None:
            return cached

        lv = self.levels[lvl_id]
        is_boss_map = bool(lv.get("map") and len(lv["map"][0]) > 9)
        board_pair = self.boards.get(stage_id or "")
        grid = board_pair[1 if is_boss_map else 0] if board_pair else list(lv.get("map") or ())
        role_keys = {"special": s_key, "normal": n_key, "elite": e_key}
        is_fly = bool((self.enemy_attrs.get(n_key) or {}).get("fly", False))
        rt_list = lv.get("routes") or ()
        rt_idx_map = lv.get("route_index") or ()

        raw_spawns = []
        for act in lv.get("actions") or ():
            k = act["key"]
            tpl = self._tpl_map.get(k)
            if tpl is not None:
                role, tpl_fly = tpl
                if tpl_fly != is_fly:
                    continue
                rep_k = role_keys.get(role) or ""
                c0 = int(act["count"])
                c1 = self.scale_enemy_count(c0, k, rep_k) if rep_k else c0
                iv = float(act["interval"]) * c0 / c1 if c1 > 0 else float(act["interval"])
                delay = float(act["pre"])
                last = delay + iv * max(0, c1 - 1)
                eff_key = rep_k or k
            else:
                role = "boss" if k in self.boss_enemy_ids else "fixed"
                c1 = int(act["count"])
                iv = float(act["interval"])
                delay = float(act["pre"])
                last = delay + iv * max(0, c1 - 1)
                eff_key = k

            raw_r = int(act.get("route", 0))
            ri = int(rt_idx_map[raw_r]) if 0 <= raw_r < len(rt_idx_map) else raw_r
            rt = rt_list[ri] if 0 <= ri < len(rt_list) else {"fly": False, "start": [0, 0], "end": [0, 0], "checkpoints": []}
            raw_spawns.append({
                "key": eff_key,
                "name": self.enemy_name(eff_key),
                "role": role,
                "count": c1,
                "fly": bool(rt.get("fly", False)),
                "delay": delay,
                "interval": iv,
                "last": last,
                "random": bool(act.get("random", False)),
                "rt_idx": ri,
                "rt": rt,
                "start": (int(rt["start"][0]), int(rt["start"][1])),
            })

        uniq_entries = sorted({sp["start"] for sp in raw_spawns}, key=lambda rc: (-rc[0], rc[1]))
        entry_map = {rc: idx for idx, rc in enumerate(uniq_entries)}
        paths = []
        path_sig_to_pi = {}
        rt_to_pi = {}
        for sp in raw_spawns:
            ri = sp["rt_idx"]
            if ri not in rt_to_pi:
                p_obj = self._compute_route_path(stage_id or "", is_boss_map, grid, sp["rt"])
                sig = (
                    p_obj["fly"],
                    tuple(tuple(tuple(pt) for pt in leg) for leg in p_obj["legs"]),
                    p_obj["patrol"],
                    p_obj["stays"],
                )
                pi = path_sig_to_pi.get(sig)
                if pi is None:
                    pi = len(paths)
                    path_sig_to_pi[sig] = pi
                    paths.append(p_obj)
                rt_to_pi[ri] = pi
        spawns = [
            {
                "key": sp["key"],
                "name": sp["name"],
                "role": sp["role"],
                "count": sp["count"],
                "entry": entry_map[sp["start"]],
                "fly": sp["fly"],
                "delay": sp["delay"],
                "interval": sp["interval"],
                "last": sp["last"],
                "random": sp["random"],
                "path": rt_to_pi[sp["rt_idx"]],
            }
            for sp in raw_spawns
        ]
        wave = {
            "level": lvl_id,
            "map": list(grid),
            "entries": [[r, c] for r, c in uniq_entries],
            "total": sum(s["count"] for s in spawns),
            "end": max((s["last"] for s in spawns), default=0.0),
            "spawns": spawns,
            "paths": paths,
        }
        self._wave_cache[cache_key] = wave
        return wave

    # ------------------------------------------------------------ 正向：简报
    def brief(self, seed, game=1, players=4):
        # 保留有符号 32 位种子（Go math/rand 对负种子取正模 % 2147483647，与 Python % 一致；切勿 & M64 破坏负数）
        seed = int(seed)
        skip = (int(game) - 1) * (_STEP_BASE + int(players))
        st = _Stream(self, seed, skip)
        nxt = st.next
        bosses = _sample_mask(nxt, (1 << len(self.bosses)) - 1, len(self.bosses), 1, 10)[0]
        stages = _sample_weighted_mask(nxt, (1 << len(self.stages)) - 1, self._stage_weights, 1)[0]
        types, _ = _sample_mask(nxt, (1 << len(self.types)) - 1, len(self.types), 3, 3)
        sec, _ = _sample_mask(nxt, (1 << len(self.sec_bonds)) - 1, len(self.sec_bonds), 5, 10)
        core, _ = _sample_mask(nxt, (1 << len(self.core_bonds)) - 1, len(self.core_bonds), 5, 10)
        return {
            "seed": int(seed),
            "game": int(game),
            "players": int(players),
            "boss": self.bosses[bosses[0]]["id"],
            "stage": self.stages[stages[0]]["id"],
            "types": [self.types[i]["id"] for i in types],
            "sec_bans": [self.sec_bonds[i]["id"] for i in sec],
            "core_bans": [self.core_bonds[i]["id"] for i in core],
        }

    # ------------------------------------------------------------ 正向：回合
    def _layout(self, seed):
        rng = _Stream(self, int(seed), 0)
        arr = [0, 0, 0, 1, 1, 1, 2, 2, 2, 3, 3, 3, 3, 3, 3]
        n = 15
        while n - 1 >= 1:
            d = rng.next() % n
            arr[n - 1], arr[d] = arr[d], arr[n - 1]
            n -= 1
        return arr

    def p_series(self, seed, n=15):
        # 切勿对负种子做 & M31：C# System.Random(seed) 取的是 |seed|（如 -860364514 -> 860364514）
        sa = _dotnet_seed_array(int(seed))
        out = []
        for r in range(n):
            i = r % 55 + 1
            j = (r + 31) % 55 + 1
            val = sa[i] - sa[j]
            if val == _MBIG:
                val -= 1
            if val < 0:
                val += _MBIG
            sa[i] = val
            out.append(val / _MBIG * 100.0)
        return out

    def game(self, seed, game=1, players=4, hidden_boss=None, with_counts=True):
        seed = int(seed)
        b = self.brief(seed, game, players)
        layout = self._layout(seed)
        ps = self.p_series(seed)
        rounds = []
        for r in range(15):
            rnd = r + 1
            slot = layout[r]
            # 槽 0/1/2 = 本局抽到的三个特训类型；槽 3 = 特异回合（不属于这三个类型之一）
            tid = b["types"][slot] if slot < 3 else 0
            tname = "特异" if slot >= 3 else self.type_name(tid)
            half = "first" if r < 7 else "second"
            p = ps[r]
            grp = None
            for g in self._waves.get((tname, half), ()):
                a, bb = g["p_range_pct"]
                if a <= p < bb:
                    grp = g
                    break
            slots = grp["slots"] if grp else {}
            skeys = (grp.get("slot_keys") or {}) if grp else {}
            role_keys = {
                "special": skeys.get("S", ""),
                "normal": skeys.get("N", ""),
                "elite": skeys.get("E", ""),
            }
            active = list(self.active_slots(rnd))
            levels = self.round_levels.get(rnd) or []
            if rnd == 14:
                lvl_id = self.r14_boss_levels.get(b["boss"]) or (levels[0] if levels else "")
            elif rnd == 15:
                b15 = self._r15_by_id.get(hidden_boss or "")
                lvl_id = b15["level"] if b15 else ""
            else:
                lvl_id = levels[0] if levels else ""

            counts = {}
            total_rng = None
            if with_counts and self.enemy_attrs:
                if lvl_id:
                    sc, tot = self.compute_level_counts(lvl_id, role_keys)
                    for f in active:
                        v = sc.get(f, 0)
                        if v > 0:
                            counts[f] = (v, v)
                    total_rng = (tot, tot)
                elif rnd == 15 and self.r15_bosses:
                    tots = []
                    per_f = {f: [] for f in active}
                    for b15 in self.r15_bosses:
                        sc, tot = self.compute_level_counts(b15["level"], role_keys)
                        tots.append(tot)
                        for f in active:
                            per_f[f].append(sc.get(f, 0))
                    for f in active:
                        vs = per_f[f]
                        if vs and max(vs) > 0:
                            counts[f] = (min(vs), max(vs))
                    if tots:
                        total_rng = (min(tots), max(tots))

            rounds.append({
                "round": rnd,
                "type_id": tid,
                "type": tname,
                "p": round(p, 2),
                "special": slots.get("S", ""),
                "normal": slots.get("N", ""),
                "elite": slots.get("E", ""),
                "special_key": role_keys["special"],
                "normal_key": role_keys["normal"],
                "elite_key": role_keys["elite"],
                "counts": counts,
                "total": total_rng,
                "terrain": grp.get("terrain", "") if grp else "",
                "group": grp["name"] if grp else "",
                "level": lvl_id,
                "active_slots": active,
            })
        b["rounds"] = rounds
        return b

    # ------------------------------------------------------------ 正向：单抽
    def H_scalar(self, seed, idx):
        c0, w1, w2, w3 = self._recs[idx]
        # Go math/rand Seed(): 对 2^31-1 取模，0 重映射到 89482311
        v = int(seed) % 2147483647
        if v == 0:
            v = 89482311
        x = (v * w2) & M64
        x = (x & M31) + (x >> 31)
        a = ((x << 20) - _C53) & M64 if x > 2147483646 else (x << 20) & M64
        h = a ^ c0
        y = (v * w1) & M64
        y = (y & M31) + (y >> 31)
        if y > 2147483646:
            y = (y + 1) & M64
        h ^= (y << 40) & M64
        z = (v * w3) & M64
        z = (z & M31) + (z >> 31)
        if z > 2147483646:
            z = (z - 2147483647) & M64
        return (h ^ z) & M64

    def draw(self, seed, k):
        s = self.H_scalar(seed, (334 - k) % _CELLS) + self.H_scalar(seed, (607 - k) % _CELLS)
        if k > 273:
            s += self.H_scalar(seed, (880 - k) % _CELLS)
        return (s & M64) >> 32 & M31

    # ------------------------------------------------------------ 反推：扫描
    def scan(self, boss=None, stage=None, types=None, sec_bans=None, core_bans=None,
             games=(1,), players=4, threads=None, progress=None, cancel=None,
             limit=0, seed_lo=0, seed_hi=1 << 31, chunk=1 << 22, include_negative=None):
        """在 [seed_lo, seed_hi) 里扫出符合约束的 (seed, game)。

        12-02 版本起每局都会重新生成有符号 32 位种子（[-2^31, 2^31-1]），默认仅扫描单局（games=(1,), skip=0）。
        Go math/rand 对负种子 s_neg = s - 2147483647 与正种子 s (1<=s<=2147483646) 产生完全相同的简报与回合特性，
        但 C# .NET System.Random 取 |seed| 会产出不同的波次怪组；因此全空间扫描时（include_negative 默认自动为 True）
        只需扫一次正半区，再对每个命中零开销成对补出 s - 2147483647，即可无遗漏覆盖全部 32 位有符号种子空间。
        传 None = 该字段未知（不约束）；progress(done, total) 每块回调；cancel 是 threading.Event。
        """
        seed_lo = int(seed_lo)
        seed_hi = int(seed_hi)
        if seed_lo < 0 or seed_hi > (1 << 31) or seed_lo >= seed_hi:
            raise ValueError("seed 扫描区间非法: [%d, %d)" % (seed_lo, seed_hi))
        if include_negative is None:
            include_negative = (seed_lo == 0 and seed_hi >= _MBIG)
        else:
            include_negative = bool(include_negative)
        # s == 2147483647 (_MBIG) 在 Go 与 .NET 两侧均与 s == 0 完全等价，全空间扫到 _MBIG 即可去重
        scan_hi = min(seed_hi, _MBIG) if (include_negative and seed_lo == 0 and seed_hi > _MBIG) else seed_hi
        if (len(self.bosses) != 10 or len(self.stages) != 9 or len(self.types) != 8
                or len(self.sec_bonds) != 11 or len(self.core_bonds) != 10):
            raise ValueError("seed-core.json 池子尺寸与扫描内核不匹配")
        want_boss = -1 if not boss else self._boss_idx[boss]
        want_stage = -1 if not stage else self._stage_idx[stage]
        type_mask = -1
        types_exact = False
        if types:
            uniq_t = set(types)
            if len(uniq_t) > 3:
                raise ValueError("types 最多给 3 个")
            type_mask = 0
            for t in uniq_t:
                type_mask |= 1 << self._type_idx[t]
            types_exact = (len(uniq_t) == 3)
        sec_mask = -1
        sec_exact = False
        if sec_bans:
            uniq_s = set(sec_bans)
            if len(uniq_s) > 5:
                raise ValueError("sec_bans 最多给 5 个")
            sec_mask = 0
            for b in uniq_s:
                sec_mask |= 1 << self._sec_idx[b]
            sec_exact = (len(uniq_s) == 5)
        core_mask = -1
        core_exact = False
        if core_bans:
            uniq_c = set(core_bans)
            if len(uniq_c) > 5:
                raise ValueError("core_bans 最多给 5 个")
            core_mask = 0
            for b in uniq_c:
                core_mask |= 1 << self._core_idx[b]
            core_exact = (len(uniq_c) == 5)

        games = list(games) or [1]
        total = (scan_hi - seed_lo) * len(games)
        done = 0
        found = []
        limit_n = max(0, int(limit or 0))
        cap = 8192
        self.overflow = False
        c0, w1, w2, w3 = self._c0, self._w1, self._w2, self._w3
        sw = self._stage_weights_arr
        sw_tot = int(sw.sum())
        out = None
        counts = None
        for game in games:
            skip = (int(game) - 1) * (_STEP_BASE + int(players))
            lo = seed_lo
            while lo < scan_hi:
                if cancel is not None and cancel.is_set():
                    found.sort()
                    return found
                hi = min(lo + chunk, scan_hi)
                with _SCAN_LOCK:
                    if cancel is not None and cancel.is_set():
                        found.sort()
                        return found
                    if threads:
                        try:
                            set_num_threads(int(threads))
                        except Exception:
                            pass
                    nthreads = 1
                    if _HAS_NUMBA:
                        try:
                            nthreads = int(get_num_threads())
                        except Exception:
                            nthreads = 1
                        try:
                            max_t = int(getattr(_numba_config, "NUMBA_NUM_THREADS", nthreads) or nthreads)
                            if max_t > nthreads:
                                nthreads = max_t
                        except Exception:
                            pass
                    buf_rows = max(1, nthreads)
                    if out is None or out.shape[0] < buf_rows:
                        out = np.zeros((buf_rows, cap), dtype=np.int64)
                        counts = np.zeros(buf_rows, dtype=np.int64)
                    else:
                        counts[:] = 0
                    _scan_chunk(lo, hi, c0, w1, w2, w3, skip,
                                want_boss, want_stage, sw, sw_tot,
                                type_mask, types_exact,
                                sec_mask, sec_exact,
                                core_mask, core_exact,
                                out, counts)
                    if (counts >= cap).any():
                        self.overflow = True
                    for t in range(out.shape[0]):
                        for i in range(int(counts[t])):
                            sv = int(out[t, i])
                            found.append((sv, int(game)))
                            if include_negative and 1 <= sv < _MBIG:
                                found.append((sv - _MBIG, int(game)))
                done += hi - lo
                lo = hi
                if progress is not None:
                    progress(min(total, done), total)
                if limit_n and len(found) >= limit_n:
                    found.sort()
                    return found[:limit_n]
        found.sort()
        return found


_FIXED_IGNORE = frozenset(("源石虫",))


def round_matches(pred, observed):
    """观测回合与预测回合是否对得上（按该回合实际活跃槽位匹配：1-2、14-15 回合仅普通，3 回合普通+精英，4-13 三槽）。"""
    obs = set(observed.get("names") or ())
    obs_wave = obs - _FIXED_IGNORE
    rnd = observed.get("round")
    rows = pred["rounds"]
    if rnd is not None:
        rows = [r for r in rows if r["round"] == int(rnd)]
    tid = observed.get("type_id")
    tname = observed.get("type")
    if not obs_wave:
        if tid is None and not tname:
            return True
        for r in rows:
            if tid is not None and int(tid) == int(r["type_id"]):
                return True
            if tname and str(tname) == str(r.get("type") or ""):
                return True
        return False
    for r in rows:
        active = r.get("active_slots") or SeedEngine.active_slots(r["round"])
        names = {r.get(f, "") for f in active}
        names.discard("")
        if not names:
            continue
        hit = len(obs_wave & names)
        need = min(2, len(names))
        if hit >= need:
            return True
        if hit >= 1 and len(obs_wave) == 1:
            return True
        if hit >= 1 and tid is not None and int(tid) == int(r["type_id"]):
            return True
        if hit >= 1 and tname and str(tname) == str(r.get("type") or ""):
            return True
    return False


# ------------------------------------------------------------------ numba 内核
_NUMBA_CACHE = not getattr(sys, "frozen", False)
if _HAS_NUMBA:
    try:
        _M64U = np.uint64(0xFFFFFFFFFFFFFFFF)
        _M31U = np.uint64(0x7FFFFFFF)
        _C53U = np.uint64((1 << 51) - (1 << 20))
        _BIG = np.uint64(2147483646)
        _LIM = np.uint64(2147483648)

        @njit(inline="always")
        def _h(v, idx, c0, w1, w2, w3):
            x = (v * w2[idx]) & _M64U
            x = (x & _M31U) + (x >> np.uint64(31))
            if x > _BIG:
                a = (x << np.uint64(20)) - _C53U
            else:
                a = x << np.uint64(20)
            h = a ^ c0[idx]
            y = (v * w1[idx]) & _M64U
            y = (y & _M31U) + (y >> np.uint64(31))
            if y > _BIG:
                y = y + np.uint64(1)
            h = h ^ (y << np.uint64(40))
            z = (v * w3[idx]) & _M64U
            z = (z & _M31U) + (z >> np.uint64(31))
            if z > _BIG:
                z = z - np.uint64(2147483647)
            return h ^ z

        @njit(inline="always")
        def _draw(v, k, c0, w1, w2, w3):
            i1 = (334 - k) % 607
            j1 = (607 - k) % 607
            if i1 < 0:
                i1 += 607
            if j1 < 0:
                j1 += 607
            s = _h(v, i1, c0, w1, w2, w3) + _h(v, j1, c0, w1, w2, w3)
            if k > 273:
                k3 = (880 - k) % 607
                if k3 < 0:
                    k3 += 607
                s += _h(v, k3, c0, w1, w2, w3)
            return (s >> np.uint64(32)) & _M31U

        @njit(inline="always")
        def _popcount(mask):
            n = 0
            while mask:
                mask &= mask - 1
                n += 1
            return n

        @njit(inline="always")
        def _sample(mask, width, weight, k, v, c0, w1, w2, w3):
            """同权重不放回抽一次（精确 Go Int31n 拒绝采样）：返回 (新 k, 选中的位下标, 新 mask)。"""
            total = np.uint64(_popcount(mask) * weight)
            lim = _LIM - (_LIM % total)
            while True:
                k += 1
                d = _draw(v, k, c0, w1, w2, w3)
                if d < lim:
                    break
            r = int(d % total)
            idx = r // weight
            cnt = -1
            chosen = width - 1
            for i in range(width):
                if (mask >> i) & 1:
                    cnt += 1
                    if cnt == idx:
                        chosen = i
                        break
            return k, chosen, mask & ~(1 << chosen)

        @njit(parallel=True, cache=_NUMBA_CACHE)
        def _scan_chunk(lo, hi, c0, w1, w2, w3, skip, want_boss, want_stage,
                        stage_weights, stage_total,
                        want_types, types_exact, want_sec, sec_exact,
                        want_core, core_exact, out, counts):
            sw_tot_u = np.uint64(stage_total)
            sw_lim = _LIM - (_LIM % sw_tot_u)
            for seed in prange(lo, hi):
                # Go math/rand Seed(): 对 2^31-1 取模，0 重映射到 89482311；
                # 常规扫描区间 [0, 2^31) 内用比较代替取模，避免内层循环除法开销
                v = np.uint64(seed)
                if v == np.uint64(0) or v == _M31U:
                    v = np.uint64(89482311)
                elif v > _M31U:
                    v = v % _M31U
                    if v == np.uint64(0):
                        v = np.uint64(89482311)
                k = skip
                k, idx, _ = _sample(0x3FF, 10, 10, k, v, c0, w1, w2, w3)
                if want_boss >= 0 and idx != want_boss:
                    continue
                while True:
                    k += 1
                    d = _draw(v, k, c0, w1, w2, w3)
                    if d < sw_lim:
                        break
                if want_stage >= 0:
                    r = int(d % sw_tot_u)
                    acc = 0
                    s_idx = 8
                    for i in range(9):
                        acc += int(stage_weights[i])
                        if r < acc:
                            s_idx = i
                            break
                    if s_idx != want_stage:
                        continue
                m = 0xFF
                tmask = 0
                ok = True
                for _ in range(3):
                    k, idx, m = _sample(m, 8, 3, k, v, c0, w1, w2, w3)
                    bit = 1 << idx
                    if types_exact and (want_types & bit) == 0:
                        ok = False
                        break
                    tmask |= bit
                if not ok:
                    continue
                if want_types >= 0 and (tmask & want_types) != want_types:
                    continue
                m = 0x7FF
                smask = 0
                for _ in range(5):
                    k, idx, m = _sample(m, 11, 10, k, v, c0, w1, w2, w3)
                    bit = 1 << idx
                    if sec_exact and (want_sec & bit) == 0:
                        ok = False
                        break
                    smask |= bit
                if not ok:
                    continue
                if want_sec >= 0 and (smask & want_sec) != want_sec:
                    continue
                m = 0x3FF
                cmask = 0
                for _ in range(5):
                    k, idx, m = _sample(m, 10, 10, k, v, c0, w1, w2, w3)
                    bit = 1 << idx
                    if core_exact and (want_core & bit) == 0:
                        ok = False
                        break
                    cmask |= bit
                if not ok:
                    continue
                if want_core >= 0 and (cmask & want_core) != want_core:
                    continue
                tid = get_thread_id()
                if 0 <= tid < out.shape[0] and counts[tid] < out.shape[1]:
                    out[tid, counts[tid]] = seed
                    counts[tid] += 1
    except Exception:  # pragma: no cover
        _HAS_NUMBA = False
if not _HAS_NUMBA:  # pragma: no cover
    def _scan_chunk(*a):
        raise RuntimeError("numba 不可用，无法扫描种子空间")
