# -*- coding: utf-8 -*-
"""读屏认场景：回合胶囊 / 敌情弹窗 / 本局简报（盟约）. 只做识别，不落盘、不存状态。

原来这些函数长在 dataset_collector.py 里（那套还要存 rounds.csv 和截图）。数据采集整套去掉后
只剩识别这一层，交给 match_watch.MatchWatcher 组合成「认回合 → 提醒按 T → 认敌情」，结果直接
喂给观星（反推候选种子）。
"""

import json
import os
import re
import threading

import cv2
import numpy as np

import pacts_core


_ROMAN_ONLY_RE = re.compile(r"^[IVXLCDM]+$", re.IGNORECASE)
_BULLET_PREFIXES = ("·", "•", "・", "-", "*", "—", "※")
_WAVES_LOCK = threading.Lock()
_WAVES_CACHE = None


def _rec_ocr(crop, engine):
    if crop is None or crop.size == 0 or engine is None:
        return "", 0.0
    try:
        res, _ = engine(crop, use_det=False, use_cls=False, use_rec=True)
        if res and isinstance(res, list) and res[0]:
            return str(res[0][0] or "").strip(), float(res[0][1] or 0.0)
    except Exception:
        pass
    return "", 0.0


# ---- 局内视觉与 OCR 检测纯函数 ---------------------------------------------
def detect_enemy_preview_button(img):
    """<0.5ms 检测局内顶栏右上金色「[放大镜 >>]」查看出怪按钮。

    返回 dict(bbox=(x0,y0,x1,y1), rel=(...), center=(cx,cy), fill=float) 或 None。
    """
    if img is None or getattr(img, "size", 0) == 0:
        return None
    H, W = img.shape[:2]
    if H < 240 or W < 480:
        return None

    rx0, rx1 = int(0.67 * W), int(0.78 * W)
    ry0, ry1 = int(0.014 * H), int(0.072 * H)
    if rx1 - rx0 < 24 or ry1 - ry0 < 10:
        return None

    roi = img[ry0:ry1, rx0:rx1]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    gold = (
        (hsv[:, :, 0] >= 12) & (hsv[:, :, 0] <= 32)
        & (hsv[:, :, 1] >= 130) & (hsv[:, :, 2] >= 90)
    )
    fill = float(gold.mean())
    if fill < 0.045:
        return None

    gold_u8 = gold.astype(np.uint8)
    kw = max(5, int(round(0.012 * W))) | 1
    closed = cv2.morphologyEx(gold_u8, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (kw, 3)))
    num, labels, stats, _ = cv2.connectedComponentsWithStats(closed)
    best = None
    min_w, max_w = max(14, int(0.025 * W)), int(0.085 * W)
    min_h, max_h = max(8, int(0.016 * H)), int(0.055 * H)
    for i in range(1, num):
        x, y, w, h, _area = stats[i]
        if not (min_w <= w <= max_w and min_h <= h <= max_h):
            continue
        sub = (gold_u8[y:y + h, x:x + w] > 0) & (labels[y:y + h, x:x + w] == i)
        raw_area = int(sub.sum())
        if raw_area < max(40, int(0.25 * w * h)):
            continue
        if best is None or raw_area > best[4]:
            best = (int(x), int(y), int(w), int(h), raw_area)
    if best is None:
        return None
    x, y, w, h, _ = best
    bx0, by0, bx1, by1 = rx0 + x, ry0 + y, rx0 + x + w, ry0 + y + h
    return {
        "bbox": (bx0, by0, bx1, by1),
        "rel": (bx0 / float(W), by0 / float(H), bx1 / float(W), by1 / float(H)),
        "center": ((bx0 + bx1) * 0.5, (by0 + by1) * 0.5),
        "fill": fill,
    }


def locate_round_pill(img):
    """<0.5ms 定位顶栏「回合 [N]」中的浅灰数字胶囊并生成 32x16 灰度指纹。"""
    if img is None or getattr(img, "size", 0) == 0:
        return None
    H, W = img.shape[:2]
    if H < 240 or W < 480:
        return None
    rx0, rx1 = int(0.33 * W), int(0.44 * W)
    ry0, ry1 = int(0.015 * H), int(0.068 * H)
    if rx1 - rx0 < 24 or ry1 - ry0 < 10:
        return None

    roi = img[ry0:ry1, rx0:rx1]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    mask = ((hsv[:, :, 2] >= 150) & (hsv[:, :, 1] <= 50)).astype(np.uint8)
    num, _labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    best = None
    min_w, max_w = max(12, int(0.014 * W)), int(0.055 * W)
    min_h, max_h = max(8, int(0.012 * H)), int(0.042 * H)
    for i in range(1, num):
        x, y, w, h, area = stats[i]
        if not (min_w <= w <= max_w and min_h <= h <= max_h):
            continue
        aspect = w / float(max(1, h))
        if not (0.85 <= aspect <= 4.0):
            continue
        if area < 0.45 * w * h:
            continue
        if best is None or area > best[4]:
            best = (int(x), int(y), int(w), int(h), int(area))
    if best is None:
        return None
    x, y, w, h, _ = best
    px0, py0, px1, py1 = rx0 + x, ry0 + y, rx0 + x + w, ry0 + y + h
    inner = img[min(H - 1, py0 + 1):max(py0 + 2, py1 - 1), min(W - 1, px0 + 1):max(px0 + 2, px1 - 1)]
    if inner.size == 0:
        inner = img[py0:py1, px0:px1]
    small = cv2.resize(inner, (32, 16), interpolation=cv2.INTER_AREA)
    fp = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return {
        "bbox": (px0, py0, px1, py1),
        "fp": fp,
    }


def _parse_round_token(raw_text):
    t = str(raw_text or "").strip()
    if not t:
        return None
    if "?" in t or "？" in t:
        return SECRET_ROUND_NO          # 胶囊上是 "??" = 第 15 回合，键就是 15
    # 单数字常见 OCR 形近字容错（仅限去空后极短字符串）
    cl = "".join(ch for ch in t if not ch.isspace())
    if len(cl) <= 3:
        cl = cl.replace("O", "0").replace("o", "0").replace("I", "1").replace("l", "1").replace("|", "1").replace("一", "1")
    digits = "".join(ch for ch in cl if ch.isdigit())
    if not digits:
        return None
    try:
        val = int(digits)
    except ValueError:
        return None
    if 1 <= val <= 30:
        return val
    return None


def read_round_number(img, engine, pill=None):
    """读取当前回合号（1..30，隐秘回合给 15），失败返回 (None, raw_text)。"""
    if img is None or getattr(img, "size", 0) == 0 or engine is None:
        return None, ""
    if pill is None:
        pill = locate_round_pill(img)
    if pill is None:
        return None, ""
    H, W = img.shape[:2]
    px0, py0, px1, py1 = pill["bbox"]
    ix0, iy0 = min(W - 1, px0 + 1), min(H - 1, py0 + 1)
    ix1, iy1 = max(ix0 + 1, px1 - 1), max(iy0 + 1, py1 - 1)
    crop = img[iy0:iy1, ix0:ix1]
    if crop.size == 0:
        return None, ""

    up = cv2.resize(crop, None, fx=3.0, fy=3.0, interpolation=cv2.INTER_CUBIC)
    up_pad = cv2.copyMakeBorder(up, 12, 12, 24, 24, cv2.BORDER_REPLICATE)
    raw1, _ = _rec_ocr(up_pad, engine)
    parsed = _parse_round_token(raw1)
    if parsed is not None:
        return parsed, raw1

    # 二值化兜底（应对浅色背景下抗锯齿细笔画）
    try:
        g = cv2.cvtColor(up_pad, cv2.COLOR_BGR2GRAY)
        _, bw = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
        bw3 = cv2.cvtColor(bw, cv2.COLOR_GRAY2BGR)
        raw2, _ = _rec_ocr(bw3, engine)
        parsed2 = _parse_round_token(raw2)
        if parsed2 is not None:
            return parsed2, raw2
        return None, raw1 or raw2
    except Exception:
        return None, raw1


def detect_prep_phase(img, engine):
    """~5ms rec-only 判断顶栏中央是否处于准备期（「休息一下」）。"""
    if img is None or getattr(img, "size", 0) == 0 or engine is None:
        return False
    H, W = img.shape[:2]
    if H < 240 or W < 480:
        return False
    crop = img[int(0.016 * H):int(0.066 * H), int(0.46 * W):int(0.57 * W)]
    txt, _ = _rec_ocr(crop, engine)
    return ("休息" in txt) or ("体息" in txt)


def _popup_anchor_box(W, H, gold_btn):
    gx = float(gold_btn["center"][0]) if gold_btn else (0.714 * W)
    gy1 = float(gold_btn["bbox"][3]) if gold_btn else (0.058 * H)
    px0 = max(0, int(round(gx - 0.145 * W)))
    px1 = min(W, int(round(gx + 0.165 * W)))
    hy0 = max(0, int(round(gy1 + 0.028 * H)))
    hy1 = min(H, int(round(gy1 + 0.084 * H)))
    by0 = min(H - 1, hy1 + max(2, int(round(0.004 * H))))
    by1 = min(H, int(round(gy1 + 0.230 * H)))
    return gx, gy1, px0, px1, hy0, hy1, by0, by1


# 段标题条（如「敌人」）是一整条浅灰渐变横带：低饱和 + 中灰，横跨弹窗整宽；
# 实测弹窗内普通行占比 0~0.15，标题条 0.93~0.97，用"整行低饱和中灰占比"就能零 OCR 找出来。
_HDR_BAND_MIN_FRAC = 0.72
_HDR_BAND_MIN_H_R = 0.012
_HDR_BAND_MAX_H_R = 0.060
_HDR_BAND_MAX_TRIES = 4     # 最多对几条候选带跑 OCR 核实，避免稀奇画面下逐条 OCR
_HDR_MAX_REC_TRIES = 8      # 核实阶段的 rec 次数上限（每档扩边各一次，防穷举画面把一帧拖长）


def find_enemy_section_header(img, engine, gold_btn=None):
    """在右上弹窗里找「敌人」（浅灰带）或「领袖」（暗红带）段标题条。

    允许上方有悬赏/特邀敌人把「敌人」标题挤下去，也兼容 R14/R15 首领回合顶部出现的暗红底「领袖」区块。
    返回 {"bbox": (x0, y0, x1, y1), "y1": 标题条下沿, "text": txt, "kind": "enemy"|"boss"} 或 None。
    """
    if img is None or getattr(img, "size", 0) == 0 or engine is None:
        return None
    H, W = img.shape[:2]
    if H < 240 or W < 480:
        return None
    if gold_btn is None:
        gold_btn = detect_enemy_preview_button(img)
    if gold_btn is None:
        return None

    gx, gy1, px0, px1, _hy0, _hy1, _by0, _by1 = _popup_anchor_box(W, H, gold_btn)
    if px1 - px0 < 80:
        return None
    sy0 = max(0, int(round(gy1 + 0.008 * H)))
    sy1 = min(H, int(round(gy1 + 0.560 * H)))
    if sy1 - sy0 < 24:
        return None
    ix0 = min(px1 - 16, px0 + max(6, int(0.010 * W)))
    ix1 = max(ix0 + 24, px1 - max(6, int(0.010 * W)))
    roi = img[sy0:sy1, ix0:ix1]
    if roi.size == 0:
        return None
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    grey_band = ((hsv[:, :, 1] < 38)
                 & (hsv[:, :, 2] >= 38) & (hsv[:, :, 2] <= 150)).mean(axis=1)
    red_band = (((hsv[:, :, 0] <= 18) | (hsv[:, :, 0] >= 162))
                & (hsv[:, :, 1] >= 45) & (hsv[:, :, 2] >= 35) & (hsv[:, :, 2] <= 180)).mean(axis=1)
    min_h = max(8, int(round(_HDR_BAND_MIN_H_R * H)))
    max_h = max(min_h + 2, int(round(_HDR_BAND_MAX_H_R * H)))

    def _collect_runs(arr, kind):
        out_c = []
        start = None
        for i, val in enumerate(arr):
            if val >= _HDR_BAND_MIN_FRAC:
                if start is None:
                    start = i
            elif start is not None:
                y0, y1 = sy0 + start, sy0 + i
                if min_h <= (y1 - y0) <= max_h:
                    out_c.append((y0, y1, kind))
                start = None
        if start is not None:
            y0, y1 = sy0 + start, sy0 + len(arr)
            if min_h <= (y1 - y0) <= max_h:
                out_c.append((y0, y1, kind))
        return out_c

    cands = _collect_runs(red_band, "boss") + _collect_runs(grey_band, "enemy")
    if not cands:
        return None
    cands.sort(key=lambda item: item[0])
    # 标题条文字：图标右侧那一段，只有段标题会出现在这里
    tx0_en = max(px0, int(round(gx - 0.130 * W)))
    tx1_en = min(px1, max(tx0_en + 24, int(round(gx + 0.020 * W))))
    # 「领袖」左侧骷髅图标稍宽，右移一点避开图标防止 rec-only 把图标拼进字里
    tx0_bs = max(px0, int(round(gx - 0.112 * W)))
    tx1_bs = min(px1, max(tx0_bs + 24, int(round(gx - 0.020 * W))))
    tries = 0
    for y0, y1, kind in cands[:_HDR_BAND_MAX_TRIES]:
        bh = max(6, y1 - y0)
        if kind == "boss":
            for pad in (max(4, int(round(0.35 * bh))), 2):
                if tries >= _HDR_MAX_REC_TRIES:
                    return None
                cy0 = max(0, y0 - pad)
                cy1 = min(H, y1 + pad)
                crop = img[cy0:cy1, tx0_bs:tx1_bs]
                if crop.size == 0:
                    continue
                tries += 1
                txt, cf = _rec_ocr(crop, engine)
                _t = (txt or "").strip()
                ok = ("领袖" in _t) or (_t in ("领", "袖") and cf >= 0.65)
                if not ok:
                    ok = (len(_t) == 2 and cf >= 0.65 and _edit_dist(_t, "领袖") <= 1)
                if not ok and pad == 2:
                    # 暗红渐变底 rec-only 易混入边缘像素，退回小区域完整 OCR 复核（~15ms）
                    try:
                        full_crop = img[max(0, y0 - 4):min(H, y1 + 4), tx0_en:tx1_bs]
                        tries += 1
                        res_f, _ = engine(full_crop)
                        for _b, ftxt, fcf in (res_f or []):
                            ft = str(ftxt or "").strip()
                            if ("领袖" in ft) or (len(ft) == 2 and float(fcf or 0.0) >= 0.65 and _edit_dist(ft, "领袖") <= 1):
                                txt, ok = ft, True
                                break
                    except Exception:
                        pass
                if ok:
                    return {"bbox": (px0, y0, px1, y1), "y1": y1, "text": txt, "kind": "boss"}
            continue
        # 核实「敌人」浅灰候选带
        for pad in (max(10, int(round(1.5 * bh))), max(6, int(round(0.6 * bh))), 2):
            if tries >= _HDR_MAX_REC_TRIES:
                return None
            cy0 = max(0, y0 - pad)
            cy1 = min(H, y1 + pad)
            crop = img[cy0:cy1, tx0_en:tx1_en]
            if crop.size == 0:
                continue
            tries += 1
            txt, cf = _rec_ocr(crop, engine)
            _t = (txt or "").strip()
            ok = ("敌人" in _t) or (_t == "敌" and cf >= 0.60)
            if not ok:
                # 小字常被认成「政人 / 致人」这种一字之差：两字、只差一个字、且置信度够高就认
                ok = (len(_t) == 2 and cf >= 0.70 and _edit_dist(_t, "敌人") <= 1)
            if not ok and pad == 2:
                # 小字被渐变底吃掉时放大一次再认（标题条高度只有 ~0.03H）
                try:
                    up = cv2.resize(crop, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
                    up = cv2.copyMakeBorder(up, 8, 8, 8, 8, cv2.BORDER_REPLICATE)
                    tries += 1
                    txt2, cf2 = _rec_ocr(up, engine)
                    ok = ("敌人" in txt2) or (txt2.strip() == "敌" and cf2 >= 0.55)
                    if ok:
                        txt = txt2
                except Exception:
                    pass
            if ok:
                return {"bbox": (px0, y0, px1, y1), "y1": y1, "text": txt, "kind": "enemy"}
    return None


def detect_enemy_popup(img, engine, gold_btn=None):
    """检测右上角「敌人」出怪详情弹窗是否已打开（先零 OCR 找段标题条，只对候选条跑一次 rec）。

    弹窗顶部有时会先显示一块**悬赏（击败后获得 N 资金）**敌人信息，把「敌人」标题条整体往下挤，
    以前按"紧贴金币按钮下方固定位置"取标题就必然 OCR 到悬赏名字 → 整条链路判定为"没打开"，
    于是该回合既不提醒也不截图。现在改为在弹窗整段里按"整条浅灰横带 + OCR 核实敌人"定位标题条。

    返回 {"bbox": (px0, hdr_y0, px1, 列表下沿), "header_text": txt,
          "header_y0": y0, "header_y1": y1, "fp": fp} 或 None。
    """
    if img is None or getattr(img, "size", 0) == 0 or engine is None:
        return None
    H, W = img.shape[:2]
    if H < 240 or W < 480:
        return None
    if gold_btn is None:
        gold_btn = detect_enemy_preview_button(img)
    if gold_btn is None:
        return None

    hdr = find_enemy_section_header(img, engine, gold_btn=gold_btn)
    if hdr is None:
        return None
    _gx, _gy1, px0, px1, _hy0, _hy1, _by0, _by1 = _popup_anchor_box(W, H, gold_btn)
    hy0, hy1 = hdr["bbox"][1], hdr["y1"]
    # 只取标题条正下方那一小条（第一只怪的头像/名字区）：弹窗高度随敌人数量变化，
    # 取太深会在"只有 1 只怪"的短弹窗里吃到面板外的战场画面（实测 r2 就是这种情况）。
    by0 = min(H - 1, hy1 + 2)
    by1 = min(H, by0 + max(24, int(round(0.110 * H))))
    if px1 - px0 < 80 or by1 - by0 < 24:
        return None

    # 标题条下方必须是弹窗本体的暗底低饱和块（防别的界面凑出相似横带）
    body_roi = img[by0:by1, px0:px1]
    if body_roi.size == 0:
        return None
    body_hsv = cv2.cvtColor(body_roi, cv2.COLOR_BGR2HSV)
    b_dark = float((body_hsv[:, :, 2] < 60).mean())
    b_low_sat = float((body_hsv[:, :, 1] < 45).mean())
    # 弹窗是半透明的：雪原这种深底图 b_low_sat≈0.4，沙漠/亮地图只有 ≈0.26（整块被底色染黄），
    # 所以低饱和的门槛放到 0.18，主要靠 b_dark（暗底占比）当主判据。
    if b_dark < 0.45 or b_low_sat < 0.18:
        return None

    small = cv2.resize(body_roi, (48, 24), interpolation=cv2.INTER_AREA)
    fp = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return {
        "bbox": (px0, hy0, px1, by1),
        "header_text": hdr["text"],
        "header_y0": hy0,
        "header_y1": hy1,
        "kind": hdr.get("kind", "enemy"),
        "fp": fp,
    }


def _ocr_enemy_name_lines(engine, crop):
    """只识别「像敌人名字」的那几行，返回 [(bx0, bx1, by0, by1, txt, cf)]（都是 crop 像素坐标）。

    为什么要自己拆 det / rec（2026-11-29 实测，出怪弹窗 1920x1080）：
      * RapidOCR 的 `engine(crop)` 会把**每个检测框**都送进识别模型，而出怪弹窗里技能描述
        （浅灰小字）比名字还多（r12 实测 8 行里只有 3 行是名字）；
      * 更坑的是 `text_rec` 会把整批按**最宽那条**统一补齐宽度，一条 380px 的描述能把整批
        撑到 900px 宽 —— 单这一项就让识别从 ~0.3s 涨到 3.1s；
      * `__call__` 还顺带走一遍 180° 方向分类器，弹窗文字不可能倒着写，纯浪费。
    所以这里：只跑检测（实测 ~1.0s）→ 按「纯白粗字」预筛掉描述行 → 只识别剩下那几条
    （3 条 ≈ 0.3s），并跳过方向分类器。

    预筛只看亮度/尺寸，**不看左右列**：悬赏块那行「击败后获得 N 资金」也要被读出来
    （它决定上方那只悬赏怪要不要剔除），列位置判断留在调用方原有的那套里，语义不变。

    内部接口拿不到（换 RapidOCR 版本）就返回 None，调用方退回整段识别。
    """
    det = getattr(engine, "text_det", None)
    rec = getattr(engine, "text_rec", None)
    cutter = getattr(engine, "get_crop_img_list", None)
    if det is None or rec is None or cutter is None:
        return None
    try:
        # text_det 自己按输入尺寸做预处理并把框还原到输入坐标系 —— 框坐标就是 crop 像素
        boxes, _ = det(crop)
        if boxes is None or len(boxes) == 0:
            return []
        patches = cutter(crop, boxes)
    except Exception:
        return None
    if not patches:
        return []
    ch, cw = crop.shape[:2]
    keep_idx, keep_meta = [], []
    for i, (box, patch) in enumerate(zip(boxes, patches)):
        if patch is None or getattr(patch, "size", 0) == 0:
            continue
        xs = [float(pt[0]) for pt in box]
        ys = [float(pt[1]) for pt in box]
        bx0 = max(0, int(round(min(xs))))
        bx1 = min(cw, int(round(max(xs))))
        by0 = max(0, int(round(min(ys))))
        by1 = min(ch, int(round(max(ys))))
        if bx1 - bx0 < 8 or by1 - by0 < 8:
            continue
        # 敌人标题是纯白粗字（p90=255），技能描述是浅灰小字（p90<=135）：这一步就能干掉大半
        sv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)[:, :, 2]
        if float(np.percentile(sv, 90)) < 182.0:
            continue
        keep_idx.append(i)
        keep_meta.append((bx0, bx1, by0, by1))
    if not keep_idx:
        return []
    try:
        rec_res, _ = rec([patches[i] for i in keep_idx], False)
    except Exception:
        return None
    if not rec_res:
        return []
    out = []
    for (bx0, bx1, by0, by1), item in zip(keep_meta, rec_res):
        try:
            txt = str(item[0] or "").strip()
            cf = float(item[1] or 0.0)
        except Exception:
            continue
        out.append((bx0, bx1, by0, by1, txt, cf))
    return out


def extract_enemy_names_from_popup(img, engine, gold_btn=None, popup=None):
    """从已打开的「敌人」出怪弹窗提取按 UI 从上到下排列的敌人名称列表。

    只取「敌人」段标题条**下方**的内容：标题条上方可能是一块悬赏（击败后获得 N 资金）敌人，
    那只怪不属于本回合怪组，混进名单会污染 group / 怪组反查，必须整块跳过。
    """
    if img is None or getattr(img, "size", 0) == 0 or engine is None:
        return []
    H, W = img.shape[:2]
    if H < 240 or W < 480:
        return []
    if gold_btn is None:
        gold_btn = detect_enemy_preview_button(img)
    if gold_btn is None:
        return []
    gx, gy1, px0, px1, hy0, _hy1, _by0, _by1 = _popup_anchor_box(W, H, gold_btn)

    hdr_y1 = (popup or {}).get("header_y1")
    popup_kind = (popup or {}).get("kind") or ""
    if hdr_y1 is None:
        hdr = find_enemy_section_header(img, engine, gold_btn=gold_btn)
        hdr_y1 = hdr["y1"] if hdr else None
        if not popup_kind and hdr:
            popup_kind = hdr.get("kind") or ""
    base_y0 = int(round(gy1 + 0.088 * H))
    if hdr_y1 is None:
        # 找不到「敌人」段标题 = 面板被滚动、标题已经滚出可视区。这时上方那块悬赏也一定一起滚走了，
        # 所以从**面板标题带的起始**扫起，不能退回 base_y0 —— 那个位置紧贴标题带下方，
        # 会把第一个敌人名整行切掉（实测第 6 回合：魂灵涡流 y123 正好被 ey0=152 切掉）。
        ey0 = max(0, int(hy0) if hy0 is not None else base_y0)
    else:
        ey0 = max(0, int(hdr_y1) + 2)
    ey1 = min(H, int(round(gy1 + 0.680 * H)))
    ex0 = max(0, int(round(gx - 0.078 * W)))
    ex1 = min(W, int(round(gx + 0.158 * W)))
    if ex1 - ex0 < 48 or ey1 - ey0 < 24:
        return []

    # 曾经这里按"弹窗左右边框窄条变暗"去找面板下沿来截断，避免扫入下方棋盘文字 —— 已删除。
    # 那个判据对"多敌人 + 长描述"的面板是错的：第 6 回合实测它在 y=517 判出"下沿"，
    # 而面板其实一直到 y≈700，于是第三个敌人「注能魂灵法骸」（y519）正好被切掉；
    # m12 宫殿那次（砍成 24px、名单全丢）也是同一个判据。现在只靠下面这些逐行过滤挡杂字：
    # 纯白粗字 p90>=182、左边界落在敌人名字列、无句读、长度 <=18、悬赏关键词排除。
    # 多组回归图（含亮地图/悬赏/宫殿）均不引入误报。
    crop = img[ey0:ey1, ex0:ex1]
    if crop.size == 0:
        return []
    # 只识别"白粗字"那几行（见 _ocr_enemy_name_lines）；拿不到内部接口就退回整段识别
    lines = _ocr_enemy_name_lines(engine, crop)
    if lines is None:
        try:
            res, _ = engine(crop)
        except Exception:
            return []
        lines = []
        for box, raw_txt, cf in (res or []):
            xs = [float(pt[0]) for pt in box]
            ys = [float(pt[1]) for pt in box]
            lines.append((max(0, int(round(min(xs)))),
                          min(crop.shape[1], int(round(max(xs)))),
                          max(0, int(round(min(ys)))),
                          min(crop.shape[0], int(round(max(ys)))),
                          str(raw_txt or "").strip(), cf))
    if not lines:
        return []
    # engine(crop) 原来还过一道 text_score（默认 0.5）才进这个循环，拆开之后自己补上同样的门槛
    _min_cf = max(0.45, float(getattr(engine, "text_score", 0.5) or 0.5))

    cands = []
    bounty_ys = []      # 「击败后获得 N 资金」那一行的 y：它上面那一行就是悬赏怪的名字
    for bx0, bx1, by0_l, by1_l, txt, cf in lines:
        # 只认悬赏块自己的措辞。**绝对不能只看"获得"** —— 敌人技能描述里到处是"获得隐匿/获得护盾"，
        # 那样会把描述上方那个真正的敌人名当成悬赏怪扔掉（实测 R002 第 6 回合「潜水员」就这么丢的）。
        if txt and not txt.startswith(_BULLET_PREFIXES) and ("资金" in txt or "击败后获得" in txt):
            bounty_ys.append(ey0 + int(round(by0_l)))
        if not txt or float(cf or 0.0) < _min_cf:
            continue
        if txt.startswith(_BULLET_PREFIXES):
            continue
        if len(txt) > 18:
            continue
        if ("，" in txt or "," in txt or "。" in txt) and len(txt) > 10:
            continue
        if txt.isdigit() or _ROMAN_ONLY_RE.match(txt):
            continue
        if bx1 - bx0 < 8 or by1_l - by0_l < 8:
            continue
        # 敌人标题为纯白粗字（p90=255），技能描述为浅灰小字（p90<=135）
        sub = crop[by0_l:by1_l, bx0:bx1]
        sv = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)[:, :, 2]
        p90 = float(np.percentile(sv, 90))
        if p90 < 182.0:
            continue
        # 悬赏块里的「击败后获得 N 资金」及段内红标签「隐秘核心/领袖」不是敌人名字
        if txt in ("领袖", "敌人", "隐秘核心", "悬赏"):
            continue
        if any(k in txt for k in ("资金", "击败", "获得", "奖励", "额外")):
            continue
        # 校验左边界落在敌人名称列（紧贴头像右侧）
        abs_x0 = ex0 + bx0
        if not (-0.080 * W <= (abs_x0 - gx) <= 0.005 * W):
            continue
        cands.append((ey0 + by0_l, txt))

    cands.sort(key=lambda it: it[0])
    bounty_gap = max(36, int(round(0.060 * H)))
    out = []
    for _y, name in cands:
        # 悬赏怪的名字就贴在「击败后获得 N 资金」上方（这条只在"找不到敌人段标题、面板滚动了"时才可能扫到）：
        # 它在名字下方的 0.06*H 内（1080p≈65px, 2160p≈130px）就说明这是悬赏怪，不属于本回合怪组。
        if any(0 <= (by - _y) <= bounty_gap for by in bounty_ys):
            continue
        if name not in out:
            out.append(name)

    # 领袖面板（R14/R15）：RapidOCR 词表缺「铳」字（会把「假想敌：铳」读成「假想敌：」），
    # 直接用头像模板比对标题条下方左侧的首领方头像进行兜底/修正（<2ms）
    has_trunc_boss = any(
        (n.replace(":", "：").strip() in ("假想敌", "假想敌：")) for n in out
    )
    if popup_kind == "boss" or has_trunc_boss:
        try:
            import ban_tracker
            bx0 = max(0, int(round(px0)))
            bx1 = min(W, int(round(gx - 0.040 * W)))
            by0 = max(0, int(round(ey0 - 0.005 * H)))
            by1 = min(H, int(round(ey0 + 0.160 * H)))
            if bx1 - bx0 >= 32 and by1 - by0 >= 32:
                p_nm, _p_sc, _p_mg = ban_tracker.match_boss_portrait(
                    img[by0:by1, bx0:bx1],
                    expected_size_px=0.106 * H,
                    min_score=(0.55 if (not out or has_trunc_boss) else 0.65),
                    min_margin=(0.10 if (not out or has_trunc_boss) else 0.18),
                )
                if p_nm:
                    replaced = False
                    new_out = []
                    for n in out:
                        if (not replaced) and ("假想敌" in n or n == p_nm):
                            if p_nm not in new_out:
                                new_out.append(p_nm)
                            replaced = True
                        elif n not in new_out:
                            new_out.append(n)
                    if not replaced:
                        new_out.insert(0, p_nm)
                    out = new_out
        except Exception:
            pass
    return out


# 游戏里第 15 回合是「隐秘」回合，回合胶囊上显示 "??"（数据键统一为整数 15）。
SECRET_ROUND_NO = 15


def _is_secret_round(rk):
    """这一回合是不是隐秘回合（= 第 15 回合）。"""
    s = str(rk if rk is not None else "").strip()
    if s in ("??", "secret", "15", "15.0"):
        return True
    try:
        return int(s) == SECRET_ROUND_NO
    except Exception:
        return False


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
        cur = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            cur.append(min(cur[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = cur
    return prev[-1]


def load_enemy_waves(path=None):
    """加载 data/enemy-waves.json（9 种特训敌人 93 组波次反查表），缺失时返回空表。"""
    global _WAVES_CACHE
    if path is None and _WAVES_CACHE is not None:
        return _WAVES_CACHE

    def _read():
        p = path or pacts_core.data_file("enemy-waves.json")
        data = None
        try:
            if p and os.path.exists(p):
                with open(p, encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict) and isinstance(raw.get("groups"), list):
                    data = raw
        except Exception:
            data = None
        if data is None:
            data = {"version": 1, "enemy_types": [], "groups": [], "fixed_round_enemies": {}, "endgame_fixed_by_boss": {}}
        return data

    if path is not None:
        return _read()
    with _WAVES_LOCK:
        if _WAVES_CACHE is not None:
            return _WAVES_CACHE
        _WAVES_CACHE = _read()
        return _WAVES_CACHE


def enemy_name_vocab(waves_data=None):
    """已知敌人名全集：怪组表里的 N/E/S 槽位名 + 别名 + 固定回合敌人 + 终局首领。"""
    waves = waves_data if isinstance(waves_data, dict) else load_enemy_waves()
    out = set()

    def _add(s):
        s = str(s or "").strip()
        if 2 <= len(s) <= 18:
            out.add(s)

    for g in (waves.get("groups") or ()):
        for sc in ("N", "E", "S"):
            _add((g.get("slots") or {}).get(sc))
            for al in ((g.get("slot_aliases") or {}).get(sc) or ()):
                _add(al)
    for lst in (waves.get("fixed_round_enemies") or {}).values():
        for n in (lst or ()):
            for part in str(n).split("/"):
                _add(part)
    for bmap in (waves.get("endgame_fixed_by_boss") or {}).values():
        for bk, lst in (bmap or {}).items():
            _add(bk)
            for n in (lst or ()):
                for part in str(n).split("/"):
                    _add(part)
    return out


def correct_enemy_names(names, vocab=None, min_sim=0.72, allow_short=False):
    """把 OCR 读到的敌人名对回已知敌人名表，返回 (纠正后的名单, [{"raw","fixed"}, ...])。"""
    vocab = vocab if vocab is not None else enemy_name_vocab()
    fixed, changes = [], []
    for raw in (names or ()):
        name = str(raw or "").strip()
        if not name:
            continue
        if name in vocab:
            fixed.append(name)
            continue
        best, best_s, second_s = "", 0.0, 0.0
        for cand in vocab:
            if abs(len(cand) - len(name)) > 2:
                continue
            d = _edit_dist(name, cand)
            if d == 0:
                best, best_s = cand, 1.0
                break
            s = 1.0 - float(d) / float(max(len(name), len(cand)))
            if s > best_s:
                best, best_s, second_s = cand, s, best_s
            elif s > second_s:
                second_s = s
        _min_s = min_sim
        if allow_short and len(name) <= 2:
            _min_s = min(float(min_sim), 0.5)
        if best and best_s >= _min_s and (best_s - second_s) >= 0.10:
            fixed.append(best)
            changes.append({"raw": name, "fixed": best})
        else:
            fixed.append(name)
    return fixed, changes
