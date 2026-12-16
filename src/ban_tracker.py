# -*- coding: utf-8 -*-
"""卫戍协议本局信息识别（禁用盟约 + 敌方领袖 + 特训敌人）与禁用干员推算模块。

核心流程（零重型依赖、开局自动锁定后停止扫描）：
1. is_ban_screen_candidate(img): <1.5ms 纯像素几何预筛，定位左侧核心/附加盟约圆标排。
2. verify_ban_header(img, engine): ~35ms 单框 rec-only OCR 核实「核心盟约 / 确认本局信息 / 对局详情」。
3. extract_pact_slots(img, layout): 按动态圆标间距测算每个槽位的薄荷绿占比（亮起 0.50~0.61，禁用精确 0.000）。
4. recognize_enemy_panel(img, engine): 与左侧盟约槽位并发对右侧敌情栏跑单次 OCR，锚定「敌方领袖」与「特训敌人」并用官方闭集纠偏。
5. recognize_ban_screen(img, engine, ...): 6 路并发 OCR 读取盟约与敌情，返回完整本局信息 dict。
6. compute_banned_operators(ops, core_pacts, banned_core, banned_extra):
   精确规则：有核心盟约的干员仅看全部核心是否均被禁；无核心盟约的干员看全部附加是否均被禁；装备不被禁。
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import threading
import time

import cv2
import numpy as np

import pacts_core


_GREEN_TH = 0.15
_GRAY_TH = 0.04

_FALLBACK_BOSSES = (
    {"name": "假想敌：胄", "aliases": []},
    {"name": "假想敌：铳", "aliases": []},
    {"name": "假想敌：管", "aliases": []},
    {"name": "假想敌：械", "aliases": []},
    {"name": "假想敌：茧", "aliases": []},
    {"name": "假想敌：鳍", "aliases": []},
    {"name": "“萨米的意志”", "aliases": ["萨米的意志"]},
    {"name": "盐风主教昆图斯", "aliases": ["昆图斯"]},
    {"name": "阿利斯泰尔，帝国余晖", "aliases": ["帝国余晖", "阿利斯泰尔"]},
    {"name": "矩兽", "aliases": []},
)
_FALLBACK_ENEMY_TYPES = (
    "致命", "隐匿", "元素", "频次", "折射", "复苏", "飞行", "持续", "特异",
)
_CACHE_LOCK = threading.Lock()
_ENEMY_INFO_CACHE = None
_BOSS_PORTRAIT_CACHE = None


def _load_boss_portrait_templates(bosses=None):
    """加载全部 10 位首领的官方头像内裁模板（54x54 BGR），用于解决「铳」等 RapidOCR 缺字或形近字误识。"""
    global _BOSS_PORTRAIT_CACHE
    if bosses is None and _BOSS_PORTRAIT_CACHE is not None:
        return _BOSS_PORTRAIT_CACHE
    entries = bosses if bosses is not None else (load_enemy_info().get("bosses") or _FALLBACK_BOSSES)
    res_dir = pacts_core.resource_dir()
    boss_dirs = (
        os.path.join(res_dir, "assets", "stronghold", "boss"),
        os.path.join(res_dir, "data", "obs_icons", "enemy"),
    )

    def _build():
        out = []
        for ent in entries:
            if not isinstance(ent, dict):
                continue
            name = str(ent.get("name") or "").strip()
            ek = str(ent.get("icon") or ent.get("id") or "").strip()
            if not name or not ek:
                continue
            img_t = None
            for bdir in boss_dirs:
                for ext in (".webp", ".png", ".jpg"):
                    cand = os.path.join(bdir, ek + ext)
                    if os.path.isfile(cand):
                        img_t = pacts_core.imread_unicode(cand)
                        if img_t is not None and getattr(img_t, "size", 0) > 0:
                            break
                if img_t is not None and getattr(img_t, "size", 0) > 0:
                    break
            if img_t is None or getattr(img_t, "size", 0) == 0:
                continue
            t64 = cv2.resize(img_t, (64, 64), interpolation=cv2.INTER_AREA)
            out.append((name, t64[5:59, 5:59].copy()))
        return out

    if bosses is not None:
        return _build()
    with _CACHE_LOCK:
        if _BOSS_PORTRAIT_CACHE is not None:
            return _BOSS_PORTRAIT_CACHE
        _BOSS_PORTRAIT_CACHE = _build()
        return _BOSS_PORTRAIT_CACHE


def match_boss_portrait(roi_bgr, expected_size_px, bosses=None, min_score=0.55, min_margin=0.10):
    """在 roi_bgr 内按多尺度模板匹配官方首领头像，返回 (boss_name, best_score, margin)。

    单次匹配 10 位首领耗时 <2ms，不依赖 OCR 词表（解决 RapidOCR 缺少「铳」字的问题）。
    """
    if roi_bgr is None or getattr(roi_bgr, "size", 0) == 0 or expected_size_px <= 16:
        return "", 0.0, 0.0
    tmpls = _load_boss_portrait_templates(bosses=None if bosses is None else bosses)
    if not tmpls:
        return "", 0.0, 0.0
    rh, rw = roi_bgr.shape[:2]
    if rh < 24 or rw < 24:
        return "", 0.0, 0.0
    best_by_name = {}
    for sc in (0.90, 1.00, 1.10):
        ratio = 64.0 / (float(expected_size_px) * sc)
        sw = int(round(rw * ratio))
        sh = int(round(rh * ratio))
        if sw < 54 or sh < 54 or sw > 320 or sh > 320:
            continue
        interp = cv2.INTER_AREA if ratio < 1.0 else cv2.INTER_LINEAR
        s_roi = cv2.resize(roi_bgr, (sw, sh), interpolation=interp)
        for name, tmpl in tmpls:
            try:
                res = cv2.matchTemplate(s_roi, tmpl, cv2.TM_CCOEFF_NORMED)
                val = float(res.max())
            except Exception:
                continue
            if val > best_by_name.get(name, -1.0):
                best_by_name[name] = val
    if not best_by_name:
        return "", 0.0, 0.0
    ranked = sorted(best_by_name.items(), key=lambda kv: kv[1], reverse=True)
    best_nm, best_s = ranked[0]
    second_s = ranked[1][1] if len(ranked) >= 2 else 0.0
    margin = best_s - second_s
    if best_s >= float(min_score) and margin >= float(min_margin):
        return best_nm, best_s, margin
    return "", best_s, margin
_MAP_MATCHER_CACHE = None
_ZH_ONLY_RE = re.compile(r"[\u4e00-\u9fff]+")
_TRAINING_SPLIT_RE = re.compile(r"特[训驯][敌致]人?")


def _get_map_matcher(enemy_info=None):
    """预计算 10 张作战地图的 90 点颜色指纹矩阵与 27 组归一化透视采样坐标。"""
    global _MAP_MATCHER_CACHE
    if enemy_info is None and _MAP_MATCHER_CACHE is not None:
        return _MAP_MATCHER_CACHE
    info = enemy_info if enemy_info is not None else load_enemy_info()
    cam = info.get("map_camera") or []
    maps = [m for m in (info.get("maps") or ()) if m.get("ref_rgb") and len(m["ref_rgb"]) == 90]
    if len(cam) != 4 or not maps:
        return None
    map_ids = [m["id"] for m in maps]
    id_to_name = {m["id"]: m["name"] for m in maps}
    ref_mat = np.stack([np.array(m["ref_rgb"], dtype=np.float32) for m in maps], axis=0)  # (M, 90, 3)

    grid_pts = np.array(
        [[c + sx, r + sy] for r in range(5) for c in range(-1, 8) for sx, sy in ((0.32, 0.72), (0.72, 0.32))],
        dtype=np.float32,
    )
    src_quad = np.array([[0.0, 0.0], [6.0, 0.0], [0.0, 4.0], [6.0, 4.0]], dtype=np.float32)
    base_q = np.array(cam, dtype=np.float32)

    rel_pts_list = []
    for sc in (1.02, 1.12, 1.24):
        for dx in (-0.06, -0.02, 0.02):
            for dy in (-0.02, 0.04, 0.10):
                q = (base_q - 0.5) * sc + 0.5 + np.array([dx, dy], dtype=np.float32)
                M = cv2.getPerspectiveTransform(src_quad, q)
                pts = cv2.perspectiveTransform(grid_pts.reshape(-1, 1, 2), M).reshape(-1, 2)
                rel_pts_list.append(pts)
    matcher = {
        "map_ids": map_ids,
        "id_to_name": id_to_name,
        "ref_mat": ref_mat,
        "rel_pts": np.stack(rel_pts_list, axis=0),  # (27, 90, 2)
    }
    if enemy_info is None:
        with _CACHE_LOCK:
            if _MAP_MATCHER_CACHE is None:
                _MAP_MATCHER_CACHE = matcher
            return _MAP_MATCHER_CACHE
    return matcher


def recognize_map_preview(img, enemy_info=None):
    """<3ms 识别本局信息页右上角 16:9 地图预览图（全 90 点 RGB 颜色指纹匹配 + 保留实拍缩略图）。

    返回 {"map_id": str, "map_name": str, "map_thumb": np.ndarray | None}。
    """
    empty = {"map_id": "", "map_name": "", "map_thumb": None}
    if img is None or img.size == 0:
        return empty
    H, W = img.shape[:2]
    if H < 240 or W < 480:
        return empty

    # 定位右上角地图缩略图（宽 0.231W，高 0.233H；自动兼容开局页 y0≈0.161 与局内弹窗 y0≈0.148）
    x0, x1 = int(0.701 * W), int(0.932 * W)
    if x1 - x0 < 64:
        return empty
    scan_y0, scan_y1 = int(0.132 * H), int(0.188 * H)
    band = cv2.cvtColor(img[scan_y0:scan_y1, x0:x1], cv2.COLOR_BGR2GRAY)
    rb = (band > 45).mean(axis=1)
    hits = np.where(rb > 0.58)[0]
    by0 = scan_y0 + (int(hits[0]) if len(hits) else int(0.026 * H))
    by1 = min(H, by0 + int(round(0.2333 * H)))
    if by1 - by0 < 40:
        return empty

    # 内缩 1px 去黑框，并保留原生高清地图原图（上限 960px 宽）供详情大弹窗高清查看
    raw_crop = img[by0 + 1:max(by0 + 2, by1 - 1), x0 + 1:max(x0 + 2, x1 - 1)]
    if raw_crop.size == 0:
        return empty
    # 校验预览框确实是一张彩色地图缩略图而非黑屏
    if float(cv2.cvtColor(raw_crop, cv2.COLOR_BGR2GRAY).mean()) < 32.0:
        return empty

    if raw_crop.shape[1] > 960:
        nh = max(1, int(round(raw_crop.shape[0] * (960.0 / raw_crop.shape[1]))))
        full_preview = cv2.resize(raw_crop, (960, nh), interpolation=cv2.INTER_AREA)
    else:
        full_preview = raw_crop.copy()

    thumb_bgr = cv2.resize(raw_crop, (240, 135), interpolation=cv2.INTER_AREA)
    matcher = _get_map_matcher(enemy_info)
    if matcher is None:
        return {"map_id": "", "map_name": "", "map_thumb": full_preview}

    rgb = cv2.cvtColor(thumb_bgr, cv2.COLOR_BGR2RGB).astype(np.float32)
    ch, cw = rgb.shape[:2]
    rel_pts = matcher["rel_pts"]
    ix = np.clip(np.round(rel_pts[:, :, 0] * cw).astype(int), 0, cw - 1)
    iy = np.clip(np.round(rel_pts[:, :, 1] * ch).astype(int), 0, ch - 1)
    samps = rgb[iy, ix]  # (27, 90, 3)

    # 预览图无干员遮挡，按全部 90 点欧氏距离均值排序以完整保留木箱/沼泽/红地板/隐匿格区分度
    diff = samps[:, None, :, :] - matcher["ref_mat"][None, :, :, :]
    full = np.linalg.norm(diff, axis=3).mean(axis=2)  # (27, M)
    best_per_map = full.min(axis=0)
    order = np.argsort(best_per_map)
    best_score = float(best_per_map[order[0]])
    gap = float(best_per_map[order[1]] - best_score) if len(order) > 1 else 99.0

    top1_id = matcher["map_ids"][int(order[0])]
    top2_id = matcher["map_ids"][int(order[1])] if len(order) > 1 else ""
    # m10 宫殿 与 m12 宫殿（蓝箭头）底色几乎一致，若前两名恰好为这二者则用中右侧亮蓝加速箭头精确决胜
    if best_score <= 82.0 and {top1_id, top2_id} == {"m10", "m12"}:
        sub_mid = thumb_bgr[int(0.22 * ch):int(0.76 * ch), int(0.46 * cw):int(0.78 * cw)]
        hsv_mid = cv2.cvtColor(sub_mid, cv2.COLOR_BGR2HSV)
        blue_arrow_frac = float((
            (hsv_mid[:, :, 0] >= 95) & (hsv_mid[:, :, 0] <= 118)
            & (hsv_mid[:, :, 1] >= 110) & (hsv_mid[:, :, 2] >= 135)
        ).mean())
        mid = "m12" if blue_arrow_frac >= 0.0025 else "m10"
        return {
            "map_id": mid,
            "map_name": matcher["id_to_name"].get(mid, ""),
            "map_thumb": full_preview,
        }

    if best_score <= 82.0 and gap >= 4.0:
        return {
            "map_id": top1_id,
            "map_name": matcher["id_to_name"].get(top1_id, ""),
            "map_thumb": full_preview,
        }
    return {"map_id": "", "map_name": "", "map_thumb": full_preview}


def load_enemy_info(path=None):
    """加载 data/enemy-info.json（含 10 位敌方领袖与 9 种特训敌人完整元数据），缺失时回退内置闭集。"""
    global _ENEMY_INFO_CACHE
    if path is None and _ENEMY_INFO_CACHE is not None:
        return _ENEMY_INFO_CACHE
    p = path or pacts_core.data_file("enemy-info.json")
    data = None
    try:
        if p and os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict) and raw.get("bosses") and raw.get("enemy_types"):
                data = raw
    except Exception:
        data = None
    if data is None:
        data = {
            "version": 1,
            "bosses": [
                {"id": "", "name": b["name"], "aliases": list(b["aliases"]), "damage": [],
                 "summary": "", "description": "", "abilities": [], "secret_abilities": [], "icon": ""}
                for b in _FALLBACK_BOSSES
            ],
            "enemy_types": [
                {"code": "", "name": n, "short": n, "tip": "", "icon": "", "first_half": [], "second_half": []}
                for n in _FALLBACK_ENEMY_TYPES
            ],
        }
    if path is None:
        with _CACHE_LOCK:
            if _ENEMY_INFO_CACHE is None:
                _ENEMY_INFO_CACHE = data
            return _ENEMY_INFO_CACHE
    return data


def _norm_enemy_key(s):
    return "".join(
        ch for ch in str(s or "")
        if not ch.isspace() and ch not in "“”\"'‘’：:·•._-—，,。！!？?[]()（）【】<>《》#"
    )


def match_boss_name(raw_text, bosses=None):
    """将 OCR 读出的敌方领袖名映射到官方 10 位 Boss 规范名；无法可信匹配返回 None。"""
    t = _norm_enemy_key(raw_text)
    if len(t) < 2:
        return None
    entries = bosses if bosses is not None else (load_enemy_info().get("bosses") or _FALLBACK_BOSSES)
    norm_to_canon = []
    for ent in entries:
        canon = ent["name"] if isinstance(ent, dict) else str(ent)
        aliases = (ent.get("aliases") or ()) if isinstance(ent, dict) else ()
        keys = [_norm_enemy_key(canon)] + [_norm_enemy_key(a) for a in aliases if a]
        norm_to_canon.append((canon, [k for k in keys if k]))

    # 1) 精确命中规范名或别名
    for canon, keys in norm_to_canon:
        if t in keys:
            return canon

    # 2) 「假想敌：X」特化：先精确匹配尾字，再允许 1 字形近误差
    if "假想敌" in t:
        tail = t.split("假想敌", 1)[1]
        if tail:
            for canon, keys in norm_to_canon:
                if "假想敌" in keys[0] and keys[0].endswith(tail[-1]):
                    return canon

    # 3) 子串命中（如「萨米的意志」/「帝国余晖」/「昆图斯」混入少量前后杂字符）
    sub_hits = []
    for canon, keys in norm_to_canon:
        for k in keys:
            if len(k) >= 2 and (k in t or (len(t) >= 3 and t in k)):
                sub_hits.append((abs(len(k) - len(t)), -len(k), canon))
                break
    if sub_hits:
        sub_hits.sort()
        if len(sub_hits) == 1 or sub_hits[0][2] == sub_hits[1][2] or sub_hits[0][0] < sub_hits[1][0]:
            return sub_hits[0][2]

    # 4) 编辑距离兜底（2 字名称如「矩兽」要求精确，3-4 字允许 1 字误差，5 字以上允许 2 字误差且唯一胜出）
    scored = []
    for canon, keys in norm_to_canon:
        best_d = 99
        best_len = 0
        for k in keys:
            d = _edit_dist(t, k)
            lim = 0 if len(k) <= 2 else (1 if len(k) <= 4 else 2)
            if d <= lim and d < best_d:
                best_d = d
                best_len = len(k)
        if best_d < 99:
            scored.append((best_d, abs(best_len - len(t)), canon))
    if scored:
        scored.sort()
        if len(scored) >= 2 and scored[0][0] == scored[1][0]:
            return None
        return scored[0][2]
    return None


def match_enemy_type(raw_text, valid_types=None):
    """将 OCR 读出的特训敌人后缀映射到官方 9 种特训敌人规范名；无法可信匹配返回 None。"""
    t = "".join(_ZH_ONLY_RE.findall(str(raw_text or "")))
    if not t:
        return None
    if valid_types is None:
        names = [e["name"] for e in (load_enemy_info().get("enemy_types") or ())] or list(_FALLBACK_ENEMY_TYPES)
    else:
        names = [e["name"] if isinstance(e, dict) else str(e) for e in valid_types]
    if t in names:
        return t
    sub_hits = [n for n in names if n in t]
    if len(sub_hits) == 1:
        return sub_hits[0]
    scored = []
    for n in names:
        d = _edit_dist(t, n)
        if d <= 1:
            scored.append((d, abs(len(n) - len(t)), n))
    if scored:
        scored.sort()
        if len(scored) >= 2 and scored[0][0] == scored[1][0]:
            return None
        return scored[0][2]
    return None


def _is_leader_anchor(text):
    t = _norm_enemy_key(text).replace("敌万", "敌方").replace("敌力", "敌方").replace("领抽", "领袖")
    if not t:
        return False
    if "敌方领袖" in t or ("敌方" in t and "领" in t):
        return True
    return len(t) <= 6 and _edit_dist(t, "敌方领袖") <= 1


def recognize_enemy_panel(img, engine, enemy_info=None):
    """识别本局信息页右侧栏的「敌方领袖」与「特训敌人」类型列表。

    返回 {"boss": str, "enemy_types": list[str]}；右侧栏被遮挡或非敌情页时返回空字段，绝不抛异常。
    """
    empty = {"boss": "", "enemy_types": []}
    if img is None or img.size == 0 or engine is None:
        return empty
    H, W = img.shape[:2]
    if H < 240 or W < 480:
        return empty
    info = enemy_info if enemy_info is not None else load_enemy_info()
    bosses = info.get("bosses") or _FALLBACK_BOSSES
    type_names = [e["name"] for e in (info.get("enemy_types") or ())] or list(_FALLBACK_ENEMY_TYPES)

    # 右侧敌情栏（排除最右 2% 竖排账号水印），兼容开局确认页、单人二选一与局内查看弹窗
    rx0, ry0 = int(0.66 * W), int(0.36 * H)
    rx1, ry1 = int(0.98 * W), int(0.80 * H)
    crop = img[ry0:ry1, rx0:rx1]
    if crop.size == 0:
        return empty
    try:
        res, _ = engine(crop)
    except Exception:
        return empty
    if not res:
        return empty

    items = []
    for box, txt, cf in res:
        s = str(txt or "").strip()
        if not s:
            continue
        xs = [float(pt[0]) + rx0 for pt in box]
        ys = [float(pt[1]) + ry0 for pt in box]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        items.append({
            "text": s,
            "conf": float(cf or 0.0),
            "x0": x0, "x1": x1, "y0": y0, "y1": y1,
            "cy": 0.5 * (y0 + y1),
            "h": max(1.0, y1 - y0),
        })
    if not items:
        return empty

    anchor = next((it for it in items if _is_leader_anchor(it["text"])), None)
    if anchor is not None:
        # 仅保留「敌方领袖」胶囊下方且位于名称列内的文本，天然过滤左侧 Boss 头像里的误读杂字
        min_x = anchor["x0"] - 0.040 * W
        filtered = [it for it in items if it["x0"] >= min_x and it["cy"] > anchor["cy"] + 0.35 * anchor["h"]]
    else:
        # 兜底：若鼠标恰好遮住「敌方领袖」胶囊但下方「特训敌人」可见，仍尽力救回
        tr_items = [it for it in items if _TRAINING_SPLIT_RE.search(it["text"])]
        if not tr_items:
            return empty
        min_x = min(it["x0"] for it in tr_items) - 0.035 * W
        filtered = [it for it in items if it["x0"] >= min_x]

    if not filtered:
        return empty

    # 按纵坐标聚成文本行，行内从左到右拼合
    filtered.sort(key=lambda it: it["cy"])
    rows = []
    for it in filtered:
        if rows:
            ref = rows[-1][0]
            if abs(it["cy"] - ref["cy"]) < 0.60 * max(it["h"], ref["h"]):
                rows[-1].append(it)
                continue
        rows.append([it])

    lines = [
        "".join(x["text"] for x in sorted(r, key=lambda it: it["x0"])).strip()
        for r in rows
    ]

    boss_lines = []
    enemy_types = []
    reading_types = False
    for line in lines:
        parts = _TRAINING_SPLIT_RE.split(line)
        if len(parts) == 1:
            if not reading_types:
                boss_lines.append(line)
            else:
                # 「特训敌人」标记之后的行：以前直接 continue 丢掉。类型列表若被折成多行、
                # 只有第一行带标记，后面几行就整段丢失。这里整行交给 match_enemy_type
                # 试一次，收不到就算了（也绝不回填 boss_lines——那已经不是领袖名区了）。
                tname = match_enemy_type(line, type_names)
                if tname and tname not in enemy_types:
                    enemy_types.append(tname)
            continue
        # 标记之前的同一行文本很可能就是敌方领袖名（Boss 名折行或与「特训敌人」胶囊
        # 被行聚类并成一行时，parts[0] 是「帝国余晖」这类残段），旧代码直接丢弃。
        pre = parts[0].strip()
        if pre and not reading_types:
            boss_lines.append(pre)
        reading_types = True
        for part in parts[1:]:
            tname = match_enemy_type(part, type_names)
            if tname and tname not in enemy_types:
                enemy_types.append(tname)

    boss_name = ""
    if boss_lines:
        # 先整体拼接匹配（兼容「阿利斯泰尔，\n帝国余晖」这类两行 Boss 名），再逐行兜底
        boss_name = match_boss_name("".join(boss_lines), bosses) or ""
        if not boss_name:
            for bl in boss_lines:
                m = match_boss_name(bl, bosses)
                if m:
                    boss_name = m
                    break
    # 头像匹配兜底/校验：RapidOCR 词表缺失「铳」字（会把「假想敌：铳」读成「假想敌：」），
    # 直接比对「敌方领袖」左侧的首领方头像可 100% 区分全部 10 位首领（<2ms）
    if not boss_name or any("假想敌" in bl for bl in boss_lines):
        if anchor is not None:
            px0 = max(0, int(round(anchor["x0"] - 0.22 * H)))
            px1 = max(px0 + 32, int(round(anchor["x0"] - 0.005 * H)))
            py0 = max(0, int(round(anchor["y0"] - 0.025 * H)))
            py1 = min(H, int(round(anchor["y0"] + 0.165 * H)))
        else:
            px0, px1 = int(0.68 * W), int(0.80 * W)
            py0, py1 = int(0.37 * H), int(0.56 * H)
        if px1 - px0 >= 32 and py1 - py0 >= 32:
            p_nm, p_sc, p_mg = match_boss_portrait(
                img[py0:py1, px0:px1],
                expected_size_px=0.124 * H,
                bosses=bosses,
                min_score=(0.55 if not boss_name else 0.65),
                min_margin=(0.10 if not boss_name else 0.18),
            )
            if p_nm:
                boss_name = p_nm
    return {"boss": boss_name, "enemy_types": enemy_types}


def _clean_text(s):
    return "".join(
        ch for ch in str(s or "")
        if not ch.isspace() and ch not in "-_·.。，,[]()（）【】#0123456789"
    )


def _edit_dist(a, b):
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if la == 0:
        return lb
    if lb == 0:
        return la
    prev = list(range(lb + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * lb
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (0 if ca == cb else 1))
        prev = cur
    return prev[lb]


def match_pact_name(raw_text, valid_names):
    """把 OCR 读出的盟约标签映射到官方盟约名；无法可信匹配返回 None。"""
    t = _clean_text(raw_text)
    if not t:
        return None
    names = list(valid_names)
    if t in names:
        return t
    # 子串命中（优先最长匹配，防「炎」误吞长串）
    sub_hits = [n for n in names if (len(n) >= 2 and (n in t or (len(t) >= 2 and t in n)))]
    if len(sub_hits) == 1:
        return sub_hits[0]
    if sub_hits:
        sub_hits.sort(key=lambda n: (abs(len(n) - len(t)), -len(n)))
        return sub_hits[0]
    # 编辑距离纠错：2-3 字允许 1 字误差，4 字以上允许 2 字误差（且不能与其他候选同分）
    scored = []
    for n in names:
        d = _edit_dist(t, n)
        lim = 0 if len(n) <= 1 else (1 if len(n) <= 3 else 2)
        if d <= lim:
            scored.append((d, abs(len(n) - len(t)), n))
    if scored:
        scored.sort()
        if len(scored) >= 2 and scored[0][0] == scored[1][0]:
            return None
        return scored[0][2]
    # 单字盟约兜底（如「炎」混入 1 个杂字时）：仅当长度 <= 2 且精确包含唯一单字盟约
    if len(t) <= 2:
        singles = [n for n in names if len(n) == 1 and n in t]
        if len(singles) == 1:
            return singles[0]
    return None


def _mint_green_mask(bgr):
    b = bgr[:, :, 0].astype(np.int16)
    g = bgr[:, :, 1].astype(np.int16)
    r = bgr[:, :, 2].astype(np.int16)
    return (g > 110) & ((g - r) > 35) & (b > 70)


def _find_icon_segments(bright_band, x_off, min_w, max_w):
    col_frac = bright_band.mean(axis=0)
    cols = []
    in_c = False
    xs = 0
    for x in range(len(col_frac)):
        if col_frac[x] > 0.12 and not in_c:
            in_c = True
            xs = x
        elif col_frac[x] <= 0.06 and in_c:
            in_c = False
            w = x - xs
            if min_w <= w <= max_w:
                cols.append((x_off + xs, x_off + x))
    if in_c:
        w = len(col_frac) - xs
        if min_w <= w <= max_w:
            cols.append((x_off + xs, x_off + len(col_frac)))
    return cols


def _split_glued_icon_band(row_frac, ys, ye, min_bh, max_bh, gap_frac=0.08, min_gap=3):
    """把「图标排 + 下方文字标签排」被背景亮度粘成一条的厚带沿内部暗缝切开。

    row_frac/ys/ye 都是半分辨率（行号 = (y - y_scan0) / 2）。带高 <= max_bh 时原样返回；
    否则从带底往上找第一条足够长、且能把图标排留在 [min_bh, max_bh] 高度里的暗缝，
    返回图标排的 (ys, ye)。找不到可信暗缝返回 None（调用方据此拒绝整帧）。
    """
    if (ye - ys) <= max_bh:
        return (ys, ye)
    i = ye - 1
    stop = ys + min_bh
    while i > stop:
        if row_frac[i] <= gap_frac:
            j = i
            while j > ys and row_frac[j - 1] <= gap_frac:
                j -= 1
            # 暗缝够长，且切出来的上半段正好是一个图标排的高度
            if (i - j + 1) >= min_gap and min_bh <= (j - ys) <= max_bh:
                return (ys, j)
            i = j - 1
            continue
        i -= 1
    return None


def is_ban_screen_candidate(img):
    """<1.5ms 纯像素预筛：定位「确认本局信息」左侧核心盟约与附加盟约圆标排。

    命中返回 layout dict（含各排位置、圆标间距、中心基准），未命中返回 None。
    """
    if img is None or img.size == 0:
        return None
    H, W = img.shape[:2]
    if H < 360 or W < 640:
        return None

    x0, x1 = int(0.04 * W), int(0.68 * W)
    y_scan0, y_scan1 = int(0.22 * H), int(0.86 * H)
    # 半分辨率扫描水平带（4× 提速，单帧纯预筛 ~2ms）
    sub_h = img[y_scan0:y_scan1:2, x0:x1:2]
    gray_h = cv2.cvtColor(sub_h, cv2.COLOR_BGR2GRAY)
    bright_h = (gray_h > 60).astype(np.uint8)
    row_frac = bright_h.mean(axis=1)

    # 检测高度 4.5%~11.0% H 的圆标水平带（半分辨率坐标需 ×2 还原；高于 11% H 的是干员方头像排，直接排除）
    min_bh = max(12, int(0.048 * H) // 2)
    max_bh = max(min_bh + 4, int(0.108 * H) // 2)
    raw_bands = []
    in_b = False
    ys = 0
    for i in range(len(row_frac)):
        if row_frac[i] > 0.06 and not in_b:
            in_b = True
            ys = i
        elif row_frac[i] <= 0.04 and in_b:
            in_b = False
            raw_bands.append((ys, i))
    if in_b:
        raw_bands.append((ys, len(row_frac)))

    min_iw = max(20, int(0.030 * W))
    max_iw = int(0.085 * W)

    # 「图标排 + 下方文字标签排」被背景亮度粘成一条厚带时（标签行与图标之间的暗缝亮度占比只有
    # 0.04~0.06，够不到 0.04 的断带阈值），带高会超过 max_bh 被整条丢弃 —— R007/game_01 附加盟约
    # 第二排（6 个图标、其中 5 个被禁）就是这样整排消失，简报里只剩第一排 10 个。这里先沿带内
    # 最下方的暗缝把图标排切出来；拆不开的厚带记进 unresolved，由附加盟约排数兜底拒绝整帧。
    bands = []
    unresolved = []
    for ys, ye in raw_bands:
        if (ye - ys) < min_bh:
            continue
        sp = _split_glued_icon_band(row_frac, ys, ye, min_bh, max_bh)
        by0, by1 = y_scan0 + ys * 2, min(y_scan1, y_scan0 + ye * 2)
        if sp is None:
            b_slice = (cv2.cvtColor(img[by0:by1, x0:x1], cv2.COLOR_BGR2GRAY) > 60).astype(np.uint8)
            if len(_find_icon_segments(b_slice, x0, min_iw, max_iw)) >= 2:
                unresolved.append((by0, by1))
            continue
        bands.append((y_scan0 + sp[0] * 2, min(y_scan1, y_scan0 + sp[1] * 2)))

    if len(bands) < 2:
        return None

    parsed = []
    for by0, by1 in bands:
        cy = (by0 + by1) / 2.0
        b_slice = (cv2.cvtColor(img[by0:by1, x0:x1], cv2.COLOR_BGR2GRAY) > 60).astype(np.uint8)
        segs = _find_icon_segments(b_slice, x0, min_iw, max_iw)
        if len(segs) < 2:
            continue
        # 仅在命中的圆标切片内计算薄荷绿占比，绝不整帧分配 int16 数组
        gfs = [float(_mint_green_mask(img[by0:by1, a:b]).mean()) for a, b in segs]
        cxs = [(a + b) / 2.0 for a, b in segs]
        pitches = [cxs[i + 1] - cxs[i] for i in range(len(cxs) - 1)]
        dx_med = float(np.median(pitches)) if pitches else 0.0
        green_idx = [i for i, gf in enumerate(gfs) if gf >= 0.30]
        parsed.append({
            "y0": by0,
            "y1": by1,
            "cy": cy,
            "h": by1 - by0,
            "segs": segs,
            "cxs": cxs,
            "gfs": gfs,
            "green_cnt": len(green_idx),
            "dx_med": dx_med,
        })

    def _fit_grid(ref_row, fallback_pitch):
        """按中位步距恢复真实列索引后再线性拟合 (pitch, x0_center)，容忍中间暗图标漏检。"""
        ref_cxs = ref_row["cxs"]
        ref_gfs = ref_row["gfs"]
        step = float(ref_row["dx_med"] or fallback_pitch or 1.0)
        base_x = float(ref_cxs[0])
        pts = [
            (int(round((cx - base_x) / step)), cx)
            for cx, gf in zip(ref_cxs, ref_gfs)
            if gf >= 0.30
        ]
        # 至少需要两个不同列号才拟合，防退化
        if len({p[0] for p in pts}) >= 2:
            idx_arr = np.array([p[0] for p in pts], dtype=np.float64)
            cx_arr = np.array([p[1] for p in pts], dtype=np.float64)
            pitch, x0_center = np.polyfit(idx_arr, cx_arr, 1)
            return float(pitch), float(x0_center)
        return float(fallback_pitch), float(base_x)

    # ---- 模式 A：单排核心盟约（终极模拟 10+16 / 极速模拟 8+10；开局页与局内弹窗通用）----
    core_cands = [b for b in parsed if 0.22 * H <= b["cy"] <= 0.38 * H and 6 <= len(b["segs"]) <= 11]
    extra_cands = [b for b in parsed if 0.48 * H <= b["cy"] <= 0.80 * H and 2 <= len(b["segs"]) <= 11]
    if core_cands and extra_cands:
        core_row = max(core_cands, key=lambda b: len(b["segs"]))
        extra_cands.sort(key=lambda b: b["cy"])
        ext0 = extra_cands[0]
        p_core = core_row["dx_med"]
        p_ext0 = ext0["dx_med"]
        if (len(ext0["segs"]) >= 6
                and 0.042 * W <= p_core <= 0.085 * W
                and 0.042 * W <= p_ext0 <= 0.085 * W
                and abs(p_core - p_ext0) <= max(8.0, 0.14 * p_core)):
            extra_rows = [ext0]
            # 若存在第二排附加（终极模拟 16 附加的第 2 排），行距必须 <= 0.22*H 且间距匹配，排除下方干员方头像排
            for cand in extra_cands[1:]:
                dy = cand["cy"] - ext0["cy"]
                if dy <= 0.22 * H and cand["h"] <= 0.105 * H:
                    if abs(cand["dx_med"] - p_ext0) <= max(10.0, 0.18 * p_ext0):
                        extra_rows.append(cand)
                        break
            # 附加盟约第一排下方还压着一条拆不开的图标厚带 → 多半是后面整排盟约没进布局
            # （缺的正是被禁的那几个），这种残缺帧宁可整张不认，也绝不写出「禁用 0 个」的假简报
            for by0, _by1 in unresolved:
                if by0 > ext0["y1"] and by0 - ext0["y1"] <= 0.25 * H:
                    return None
            total_green = core_row["green_cnt"] + sum(b["green_cnt"] for b in extra_rows)
            if total_green >= 6:
                ref_row = ext0 if ext0["green_cnt"] >= 6 else core_row
                pitch, x0_center = _fit_grid(ref_row, p_ext0)
                # 若基准排第 0 列因被禁偏暗漏检，x0_center 可能右偏到真实第 1 列；
                # 跨核心排与附加排核对最左检测列，若有列明显落在 -1 格则左移 1 格校正 col 0。
                if pitch > 1.0:
                    min_k = 0
                    for row_b in [core_row] + list(extra_rows):
                        for cx in row_b["cxs"]:
                            k = int(round((cx - x0_center) / pitch))
                            if -2 <= k < min_k and abs((cx - x0_center) - k * pitch) <= 0.35 * pitch:
                                min_k = k
                    if min_k < 0:
                        x0_center = float(x0_center + min_k * pitch)
                return {
                    "mode": "standard",
                    "core_row": core_row,
                    "extra_rows": extra_rows,
                    "pitch": pitch,
                    "x0_center": x0_center,
                }

    # ---- 模式 B：单人模拟开局二选一（核心盟约左右各 2×2 共两排×4标 + 底部一排 10 附加）----
    tc_core = [b for b in parsed if 0.25 * H <= b["cy"] <= 0.58 * H and len(b["segs"]) == 4]
    tc_extra = [b for b in parsed if 0.66 * H <= b["cy"] <= 0.84 * H and 6 <= len(b["segs"]) <= 11]
    if len(tc_core) >= 2 and tc_extra:
        tc_core.sort(key=lambda b: b["cy"])
        r1, r2 = tc_core[0], tc_core[1]
        ext0 = max(tc_extra, key=lambda b: len(b["segs"]))
        # 两排 4 图标的水平中心应上下对齐（误差 <= 18px），且下方附加排间距正常
        aligned = all(abs(a - b) <= max(18.0, 0.012 * W) for a, b in zip(r1["cxs"], r2["cxs"]))
        p_ext0 = ext0["dx_med"]
        total_green = r1["green_cnt"] + r2["green_cnt"] + ext0["green_cnt"]
        if aligned and 0.042 * W <= p_ext0 <= 0.085 * W and total_green >= 6:
            pitch, x0_center = _fit_grid(ext0, p_ext0)
            return {
                "mode": "two_choice",
                "core_rows": [r1, r2],
                "extra_rows": [ext0],
                "pitch": pitch,
                "x0_center": x0_center,
            }

    return None


def verify_ban_header(img, engine):
    """~30ms 单框 rec-only OCR 核实页面为本局禁用信息（兼容开局页、局内查看弹窗与单人二选一）。"""
    if img is None or engine is None:
        return False, ""
    H, W = img.shape[:2]
    # 1) 通用区块标题「核心盟约」（开局 1/3 页、单人二选一、局内查看弹窗全部位于该区域）
    crop_sec = img[int(0.14 * H):int(0.23 * H), int(0.05 * W):int(0.24 * W)]
    txt = ""
    try:
        res, _ = engine(crop_sec, use_det=False, use_cls=False, use_rec=True)
        if res and isinstance(res, list) and res[0]:
            txt = str(res[0][0] or "").strip()
    except Exception:
        txt = ""
    cl = _clean_text(txt)
    if "核心盟约" in cl or ("核心" in cl and "盟约" in cl):
        return True, txt

    # 2) 兜底：顶栏「1/3 确认本局信息 / 对局详情」
    for rx0, ry0, rx1, ry1 in ((0.25, 0.012, 0.52, 0.088), (0.04, 0.015, 0.32, 0.095)):
        crop = img[int(ry0 * H):int(ry1 * H), int(rx0 * W):int(rx1 * W)]
        try:
            res2, _ = engine(crop, use_det=False, use_cls=False, use_rec=True)
            if res2 and isinstance(res2, list) and res2[0]:
                t2 = str(res2[0][0] or "").strip()
                c2 = _clean_text(t2)
                if any(k in c2 for k in ("确认本局", "本局信息", "对局详情")):
                    return True, t2
        except Exception:
            pass
    return False, txt


def extract_pact_slots(img, layout):
    """按圆标网格切出每个盟约槽位，判定亮（可用）/灰（禁用）并给出文字裁剪框。"""
    H, W = img.shape[:2]
    pitch = float(layout["pitch"])
    x0_center = float(layout["x0_center"])
    rad = max(14, int(round(0.30 * pitch)))
    mode = layout.get("mode", "standard")

    def _build_slot(kind, idx, cx, cy, ty0, ty1):
        ix0, ix1 = max(0, cx - rad), min(W, cx + rad)
        iy0, iy1 = max(0, int(round(cy)) - rad), min(H, int(round(cy)) + rad)
        if ix1 - ix0 < 12 or iy1 - iy0 < 12:
            return None
        patch = img[iy0:iy1, ix0:ix1]
        gf = float(_mint_green_mask(patch).mean())
        if gf >= _GREEN_TH:
            grf = 0.0
            state = "enabled"
        else:
            pg = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
            ps = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)[:, :, 1]
            grf = float(((pg > 75) & (ps < 45)).mean())
            state = "banned" if grf >= _GRAY_TH else "unknown"
        tx0 = max(0, int(round(cx - 0.46 * pitch)))
        tx1 = min(W, int(round(cx + 0.46 * pitch)))
        return {
            "kind": kind,
            "idx": idx,
            "cx": cx,
            "cy": int(round(cy)),
            "green_frac": round(gf, 3),
            "gray_frac": round(grf, 3),
            "state": state,
            "label_bbox": (tx0, ty0, tx1, ty1),
        }

    slots = []
    if mode == "two_choice":
        # 二选一 2×2 核心盟约：按实测分段圆心提取，精准支持左右两组独立排布
        for r_idx, rinfo in enumerate(layout["core_rows"]):
            cy = float(rinfo["y1"]) - 0.39 * pitch
            ty0 = max(0, int(round(cy + 0.51 * pitch)))
            ty1 = min(H, int(round(cy + 0.80 * pitch)))
            for i, (sa, sb) in enumerate(rinfo["segs"]):
                cx = int(round((sa + sb) / 2.0))
                sl = _build_slot("core", r_idx * 4 + i, cx, cy, ty0, ty1)
                if sl is not None:
                    slots.append(sl)
        rows_spec = [("extra", r) for r in layout["extra_rows"]]
    else:
        rows_spec = [("core", layout["core_row"])] + [("extra", r) for r in layout["extra_rows"]]

    for kind, rinfo in rows_spec:
        cxs = rinfo.get("cxs") or []
        # 只认落在圆标网格上的亮段：鼠标指针、滚动条、面板高光都会被 _find_icon_segments 当成一段，
        # 以前拿最右一段的横坐标算列数，一行 6 个图标会被算成 9 个，末尾空格判成 unknown 让整帧作废
        # （R007/game_01 附加盟约第二排：指针在 1121px，被算成第 9 列）。实拍图标中心与
        # x0_center + k*pitch 的偏差 <= 3px，这里用 0.12*pitch（约 14px）一刀切。
        cols = []
        for cx in cxs:
            if pitch <= 1.0:
                break
            k = int(round((cx - x0_center) / pitch))
            if 0 <= k <= 10 and abs(cx - (x0_center + k * pitch)) <= 0.12 * pitch:
                cols.append(k)
        if cols:
            span_n = max(cols) + 1
        elif cxs and pitch > 1.0:
            span_n = int(round((cxs[-1] - x0_center) / pitch)) + 1
        else:
            span_n = 0
        n_icons = max(len(cols), min(11, span_n))
        cy = float(rinfo["y1"]) - 0.39 * pitch
        ty0 = max(0, int(round(cy + 0.51 * pitch)))
        ty1 = min(H, int(round(cy + 0.78 * pitch)))
        for i in range(n_icons):
            cx = int(round(x0_center + i * pitch))
            sl = _build_slot(kind, i, cx, cy, ty0, ty1)
            if sl is not None:
                slots.append(sl)
    return slots


def recognize_ban_screen(img, engine, core_names, extra_names, skip_header=False, executor=None):
    """识别开局「确认本局信息 / 对局详情」中的全部亮/禁盟约。

    未命中开局页或残缺帧返回 None；完整识别返回结构化 dict。
    """
    layout = is_ban_screen_candidate(img)
    if layout is None:
        return None
    header_txt = ""
    if not skip_header:
        ok_hdr, header_txt = verify_ban_header(img, engine)
        if not ok_hdr:
            return None

    slots = extract_pact_slots(img, layout)
    if not slots:
        return None
    # 有未知（被鼠标遮挡或非盟约图标）槽位时拒绝整帧，防止误判
    if any(s["state"] == "unknown" for s in slots):
        return None

    def _ocr_one(slot):
        x0, y0, x1, y1 = slot["label_bbox"]
        crop = img[y0:y1, x0:x1]
        if crop.size == 0:
            return ""
        try:
            res, _ = engine(crop, use_det=False, use_cls=False, use_rec=True)
            if res and isinstance(res, list) and res[0]:
                return str(res[0][0] or "").strip()
        except Exception:
            pass
        return ""

    def _read_right_panel():
        e = recognize_enemy_panel(img, engine)
        m = recognize_map_preview(img)
        return e, m

    if executor is not None:
        right_fut = executor.submit(_read_right_panel)
        raw_texts = list(executor.map(_ocr_one, slots))
        try:
            enemy_info, map_info = right_fut.result()
        except Exception:
            enemy_info = {"boss": "", "enemy_types": []}
            map_info = {"map_id": "", "map_name": "", "map_thumb": None}
    else:
        with ThreadPoolExecutor(max_workers=6) as pool:
            right_fut = pool.submit(_read_right_panel)
            raw_texts = list(pool.map(_ocr_one, slots))
            try:
                enemy_info, map_info = right_fut.result()
            except Exception:
                enemy_info = {"boss": "", "enemy_types": []}
                map_info = {"map_id": "", "map_name": "", "map_thumb": None}

    core_valid = list(core_names)
    extra_valid = list(extra_names)
    enabled_core, banned_core = [], []
    enabled_extra, banned_extra = [], []
    unmatched = 0

    for slot, raw in zip(slots, raw_texts):
        valid = core_valid if slot["kind"] == "core" else extra_valid
        name = match_pact_name(raw, valid)
        if name is None:
            unmatched += 1
            if slot["state"] == "banned":
                return None  # 被禁槽位必须全部认清，绝不漏禁
            continue
        if slot["kind"] == "core":
            lst = banned_core if slot["state"] == "banned" else enabled_core
            other = enabled_core if slot["state"] == "banned" else banned_core
        else:
            lst = banned_extra if slot["state"] == "banned" else enabled_extra
            other = enabled_extra if slot["state"] == "banned" else banned_extra
        if name in other:
            # 同一盟约不得同时出现在亮/禁两侧：若冲突且来自禁用位则优先拒绝整帧防误判
            if slot["state"] == "banned":
                return None
            continue
        if name not in lst:
            lst.append(name)

    total_core = len(enabled_core) + len(banned_core)
    total_extra = len(enabled_extra) + len(banned_extra)
    # 完整度门控：至少认出 7 个核心与 8 个附加，且总体未命中不超过 2 个
    if total_core < 7 or total_extra < 8 or unmatched > 2:
        return None

    return {
        "header": header_txt,
        "enabled_core": enabled_core,
        "banned_core": banned_core,
        "enabled_extra": enabled_extra,
        "banned_extra": banned_extra,
        "total_core": total_core,
        "total_extra": total_extra,
        "boss": enemy_info.get("boss", ""),
        "enemy_types": list(enemy_info.get("enemy_types") or ()),
        "map_id": map_info.get("map_id", ""),
        "map_name": map_info.get("map_name", ""),
        "map_thumb": map_info.get("map_thumb"),
    }


def _iter_banned_ops(ops_dict, core_pact_names, banned_core, banned_extra):
    """按卫戍协议精确禁用规则产出 (op_name, triggering_pacts) 二元组。"""
    core_set = set(core_pact_names or ())
    b_core = set(banned_core or ())
    b_extra = set(banned_extra or ())
    if not b_core and not b_extra:
        return
    for name, op in (ops_dict or {}).items():
        pacts = op.get("pacts") or ()
        if not pacts:
            continue
        oc = [p for p in pacts if p in core_set]
        if oc:
            if all(p in b_core for p in oc):
                yield name, oc
        else:
            oe = [p for p in pacts if p not in core_set]
            if oe and all(p in b_extra for p in oe):
                yield name, oe


def compute_banned_operators(ops_dict, core_pact_names, banned_core, banned_extra):
    """按卫戍协议精确禁用规则推算本局被禁干员集合。

    规则：
    - 有核心盟约的干员：仅检查核心盟约，全部核心均被禁时该干员被禁（忽略附加盟约）。
    - 无核心盟约的干员：检查附加盟约，全部附加盟约均被禁时该干员被禁。
    - 装备/武器不被禁。
    """
    return {name for name, _p in _iter_banned_ops(ops_dict, core_pact_names, banned_core, banned_extra)}


class BanAutoDetector:
    """后台非商店帧自动检测开局「确认本局信息」并 2 帧确认锁定。"""

    POLL_INTERVAL_SEC = 0.45
    CONFIRM_FRAMES = 2

    def __init__(self, core_names, extra_names, clock_fn=None, log_fn=None):
        self._core_names = list(core_names)
        self._extra_names = list(extra_names)
        self._clock = clock_fn or time.monotonic
        self._log = log_fn or (lambda _m: None)
        self._lock = threading.Lock()
        self._last_check_t = -1e9
        self._pending_sig = None
        self._pending_hits = 0
        self._locked_sig = None
        self._gen = 0
        self._closed = False
        self._pool = ThreadPoolExecutor(max_workers=6)

    def close(self):
        with self._lock:
            self._closed = True
            self._gen += 1
            pool = self._pool
            self._pool = None
        if pool is not None:
            try:
                pool.shutdown(wait=False)
            except Exception:
                pass

    def reset(self):
        with self._lock:
            self._gen += 1
            self._pending_sig = None
            self._pending_hits = 0
            self._locked_sig = None

    @staticmethod
    def _make_sig(banned_core, banned_extra, boss="", enemy_types=(), map_id=""):
        return (
            frozenset(banned_core or ()),
            frozenset(banned_extra or ()),
            str(boss or ""),
            frozenset(enemy_types or ()),
            str(map_id or ""),
        )

    def set_locked_manual(self, banned_core, banned_extra, boss="", enemy_types=(), map_id=""):
        """手动修改本局信息后同步锁定签名，避免 0.5s 后仍停留在信息页时被自动识别覆写。"""
        with self._lock:
            self._gen += 1
            self._pending_sig = None
            self._pending_hits = 0
            self._locked_sig = self._make_sig(banned_core, banned_extra, boss, enemy_types, map_id)

    def set_locked_result(self, res):
        """手动热键重识成功后同步锁定签名。"""
        if not isinstance(res, dict):
            return
        self.set_locked_manual(
            res.get("banned_core") or (),
            res.get("banned_extra") or (),
            res.get("boss") or "",
            res.get("enemy_types") or (),
            res.get("map_id") or "",
        )

    def needs_poll(self, now=None):
        with self._lock:
            if self._closed:
                return False
            t = self._clock() if now is None else float(now)
            return (t - self._last_check_t) >= self.POLL_INTERVAL_SEC

    def step(self, img, engine):
        """在非商店帧调用；仅当新局本局信息连续确认 2 帧后返回结果 dict，其余返回 None。"""
        if img is None or engine is None:
            return None
        now = self._clock()
        with self._lock:
            if self._closed:
                return None
            if (now - self._last_check_t) < self.POLL_INTERVAL_SEC:
                return None
            self._last_check_t = now
            pool = self._pool
            gen = self._gen

        try:
            res = recognize_ban_screen(img, engine, self._core_names, self._extra_names, executor=pool)
        except RuntimeError:
            return None
        if res is None:
            with self._lock:
                if self._gen == gen:
                    self._pending_sig = None
                    self._pending_hits = 0
            return None

        sig = self._make_sig(
            res["banned_core"], res["banned_extra"],
            res.get("boss", ""), res.get("enemy_types") or (), res.get("map_id", ""),
        )
        with self._lock:
            if self._closed or self._gen != gen:
                return None
            if sig == self._locked_sig:
                return None
            # 若盟约与已锁定结果完全一致，但本帧右侧敌情/地图因瞬时遮挡反而变少，忽略防退化
            if self._locked_sig is not None and sig[:2] == self._locked_sig[:2]:
                old_boss, old_types, old_map = self._locked_sig[2], self._locked_sig[3], self._locked_sig[4]
                new_boss, new_types, new_map = sig[2], sig[3], sig[4]
                if (old_boss and not new_boss) or (len(old_types) > len(new_types)) or (old_map and not new_map):
                    return None
            if sig == self._pending_sig:
                self._pending_hits += 1
            else:
                self._pending_sig = sig
                self._pending_hits = 1
            if self._pending_hits >= self.CONFIRM_FRAMES:
                self._locked_sig = sig
                self._pending_sig = None
                self._pending_hits = 0
                self._log("ban_tracker locked: map=%s core=%s extra=%s boss=%s types=%s"
                          % (res.get("map_name") or res.get("map_id") or "-",
                             ",".join(res["banned_core"]), ",".join(res["banned_extra"]),
                             res.get("boss") or "-", ",".join(res.get("enemy_types") or ())))
                return res
        return None
