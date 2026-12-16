# -*- coding: utf-8 -*-
"""挖矿模式（自动 D 牌的第四种「触发模式」）：免费刷新商店，只买「见钱眼开玩偶」，
买完立刻拖给干员用掉，然后继续刷 —— 327 层奇迹免费刷新时，每刷出一只玩偶就是翻倍的钱。

两条关键前提（用户 2026-11-29 明确）：
  · 卡面**永远不变**，就是 data/mining_doll_art.png 那张（从实拍商店图裁出来的），所以**不用学**；
  · 商店里还有一只长得像的「精打细算玩偶」，**绝不能买错** —— 所以卡面比中之后再花一次
    rec-only OCR 读那一格的卡名，只有读到「见钱眼开」才买（OCR 只在候选上跑，~45ms/次）。

速度：
  · 卡面比对是「72x90 等比缩放 → 去上沿 12%（星级角标）→ 高通 → 归一化互相关」，~0.4ms/格；
  · Worker 在挖矿态以 12ms 一轮跑（mining_roll.POLL_MS），完全不跑整排 OCR；
  · 判"这张不是玩偶"不再死等 1.2s：看到翻牌动效 + 卡槽有卡 + 停住 0.10s + 距按 D 至少 0.25s 就再刷。

金币预算（用户 2026-11-29 要求）：一只玩偶 1 金、刷新免费，所以**开挖前读一次金币**就够了 ——
"10 金 = 还能挖 10 只"，买满、用满就停手；之后不再回读金币（挖矿态不做任何金币核对）。

拖拽只学一次，而且**不用开界面**：程序自己刷到、自己买下第一只，然后等你把它拖到干员身上一次，
它记下"按住点 → 松手点"，之后每一只都照抄（0.15s 完成），再也不用识别干员。
标定结果（只有拖拽点/装备格取样框）落在 user_data/mining.json，界面可"重新学习拖拽"。
"""
import difflib
import json
import math
import os
import threading
import time

import cv2
import numpy as np

import auto_flow

try:
    import pacts_core
except Exception:      # 离线单测可以完全脱离 pacts_core
    pacts_core = None


# ---- 可调常量（速度与判定全在这几个数上）------------------------------------
POLL_MS = 12               # 挖矿态 Worker 的轮询间隔（毫秒）：12ms≈80fps，抢翻牌动画的时间
ART_SZ = (72, 90)          # 卡面统一缩到 (宽, 高) 再比，和窗口大小/DPI 解耦
ART_INSET_X = 0.085        # 卡面左右内缩（避开卡框描边高光）
ART_TOP = 0.06             # 卡面上沿内缩
ART_BOTTOM = 0.70          # 卡面下沿：再往下是卡名横幅
TOP_CUT = 0.12             # 卡面自己再裁上沿 12%：星级角标 + 稀有度，所有卡共用
HP_SIGMA = 9.0             # 高通半径（在 72x90 特征图上，抹掉共用的卡底渐变/水印）
ART_TH = 0.55              # 卡面相似度门槛（自匹配 1.0；同排别的卡 <=0.16，跨店 <=0.09）
ART_FALLBACK = 0.80        # OCR 完全读不出字时，卡面像到这个程度也认（用户要求别太保守）
NAME_INSET_X = 0.03        # 卡名带左右内缩
NAME_TOP, NAME_BOTTOM = 0.72, 0.88   # 卡名带上下（只在候选上跑 OCR 用）
NAME_CACHE_SEC = 0.60      # 同一格"不是玩偶"的 OCR 结论缓存这么久，别每帧重复跑
TPL_NAME = "mining_doll_art.png"
DOLL_WORDS = ("见钱眼开", "见钱眼", "钱眼开", "眼开", "见钱")
BAD_WORDS = ("精打细算", "打细算")
NAME_FUZZ = 0.55           # OCR 错成「见浅眼开玩偶」这种：和「见钱眼开玩偶」的相似度门槛
DOLL_COST = 1              # 一只玩偶的金币价（用户 2026-11-29：一个矿刚好一块钱）
BUDGET_READ_TRIES = 5      # 开局读金币最多试几次（读不到就不设上限，只靠 FREE 徽标兜底）
PRESENCE_TH = 8.0          # 装备格"有没有东西"的灰度平均差阈值（0~255）
PRESENCE_SIZE = (48, 48)   # 装备格取样统一缩到这个尺寸再比
BOX_HALF_W = 0.019         # 装备格取样框半宽（窗口宽的比例）
BOX_HALF_H = 0.030         # 装备格取样框半高（窗口高的比例）
DRAG_MIN_PX = 40           # 鼠标位移超过这个像素才算"拖拽"（否则算点击）
CLICK_GAP_SEC = 0.05       # 动作后的最短冷却：这段时间内抓到的旧画面不参与判定
AFTER_BUY_SEC = 0.34       # 买完兜底：等这么久还没看到道具也照拖
AFTER_USE_SEC = 0.34       # 拖完兜底：等这么久还没消失也算用掉了（然后核对/重拖）
FLIP_SETTLE_SEC = 0.10     # 卡槽画面连续这么久没有变化 = 新卡已落定
FLIP_MOVE_TH = 1.5         # 相邻两帧灰度平均差超过这个就算"还在动"
FLIP_MIN_SEC = 0.25        # 按 D 之后至少等这么久，才允许判"新卡不是玩偶 -> 再刷一次"
FLIP_TIMEOUT_SEC = 1.80    # 按 D 后若长时间既未动也未认出新卡，安全停手避免死锁在 flip 态
CARD_STD_MIN = 6.0         # 卡槽灰度标准差低于这个 = 根本还没有卡（空白格绝不当成"不是玩偶"）
REF_ARM_SEC = 0.30         # 开跑/学会拖拽后隔这么久才采"空装备格"基准（等消耗动画结束）
MAX_DRAG_RETRY = 1         # 同一只玩偶最多补拖几次


# ---- 特征与相似度 ------------------------------------------------------------
def _clamp_box(img, box_rel):
    """比例框 -> 像素框（已裁进画面内）。"""
    h, w = img.shape[:2]
    x0 = int(round(box_rel[0] * w))
    x1 = int(round(box_rel[2] * w))
    y0 = int(round(box_rel[1] * h))
    y1 = int(round(box_rel[3] * h))
    x0 = max(0, min(w - 8, x0))
    x1 = max(x0 + 8, min(w, x1))
    y0 = max(0, min(h - 8, y0))
    y1 = max(y0 + 8, min(h, y1))
    return x0, y0, x1, y1


def feat_from_gray(g):
    """灰度小图 -> 高通特征（抹掉所有卡共用的底纹，只留这张卡独有的图案）。"""
    f = g.astype(np.float32)
    return f - cv2.GaussianBlur(f, (0, 0), HP_SIGMA)


def card_feat(img, box_rel):
    """卡面比值特征：裁卡面 -> 去掉上沿 12% -> 缩到 72x90 -> 高通。"""
    if img is None or box_rel is None:
        return None
    x0, y0, x1, y1 = _clamp_box(img, box_rel)
    sub = img[y0:y1, x0:x1]
    if sub.size == 0:
        return None
    g = cv2.cvtColor(sub, cv2.COLOR_BGR2GRAY)
    yc = int(round(g.shape[0] * TOP_CUT))
    if yc > 0 and (g.shape[0] - yc) >= 12:
        g = g[yc:]
    g = cv2.resize(g, ART_SZ, interpolation=cv2.INTER_AREA)
    return feat_from_gray(g)


def slot_gray(img, box_rel, size=PRESENCE_SIZE):
    """装备格取样（纯灰度小图，不做高通）：用来判断"有没有东西"。"""
    if img is None or box_rel is None:
        return None
    x0, y0, x1, y1 = _clamp_box(img, box_rel)
    sub = img[y0:y1, x0:x1]
    if sub.size == 0:
        return None
    g = cv2.cvtColor(sub, cv2.COLOR_BGR2GRAY)
    return cv2.resize(g, size, interpolation=cv2.INTER_AREA).astype(np.float32)


def ncc(a, b):
    """两张同尺寸特征图的归一化互相关（等价 TM_CCOEFF_NORMED，但不用建结果图）。"""
    if a is None or b is None or a.shape != b.shape or a.size == 0:
        return -1.0
    a = a - float(a.mean())
    b = b - float(b.mean())
    d = math.sqrt(float((a * a).sum()) * float((b * b).sum())) + 1e-6
    return float((a * b).sum() / d)


def img_diff(a, b):
    """两张灰度小图的平均绝对差（0~255）。"""
    if a is None or b is None or a.shape != b.shape:
        return 999.0
    return float(np.abs(a - b).mean())


def _clean_name(text):
    return "".join(ch for ch in str(text or "") if not ch.isspace() and ch not in "-_·.。，,")


def _ratio(a, b):
    try:
        return difflib.SequenceMatcher(None, a, b).ratio()
    except Exception:
        return 0.0


def name_is_doll(text):
    """卡名 OCR 结果是不是「见钱眼开玩偶」。

    容 OCR 错字（用户 2026-11-29 要求：「见浅眼开玩偶」这种也得算）：先排掉「精打细算玩偶」
    —— 它跟见钱眼开只差两个字、整体还挺像，所以**否决**放在最前面，不能被模糊匹配翻过来。
    然后 ① 命中词表（含「眼开」「见钱」这种只错一半的）；② 和「见钱眼开(玩偶)」的相似度够高。
    """
    if not text:
        return False
    if any(w in text for w in BAD_WORDS):
        return False
    if any(w in text for w in DOLL_WORDS):
        return True
    return (_ratio(text, "见钱眼开玩偶") >= NAME_FUZZ
            or _ratio(text, "见钱眼开") >= NAME_FUZZ)


def _f4(v):
    try:
        out = [float(x) for x in v]
        return tuple(out) if len(out) == 4 else None
    except Exception:
        return None


def _f2(v):
    try:
        out = [float(x) for x in v]
        return tuple(out) if len(out) == 2 else None
    except Exception:
        return None


class MiningRoll:
    """挖矿模式：只买「见钱眼开玩偶」并立刻拖给干员，然后继续免费刷新。

    线程模型：状态机只在 Worker 线程里推进（step ~80Hz）；界面线程只读 state_text()、
    调 clear_calibration() —— 所以这里不加锁，靠"属性写是原子的 + 单线程推进"就够。
    """

    def __init__(self, ctrl, path_dir=None, mouse_down_fn=None, cursor_fn=None, ocr_name_fn=None,
                 gold_fn=None):
        self._c = ctrl
        self._lock = threading.RLock()
        self._run_gen = 0
        self._dir = path_dir or self._default_dir
        self._mouse_down = mouse_down_fn or auto_flow.is_mouse_down
        self._cursor = cursor_fn or auto_flow.get_cursor_pos
        self._ocr_name_fn = ocr_name_fn     # 单测可注入：(crop) -> (text, conf)
        self._gold_fn = gold_fn             # 单测可注入：(img, row) -> 金币数 | None
        self._engine = None                 # Worker 的 RapidOCR 引擎（挖矿态由 mining_step 传进来）

        self._tpl = None                    # 内置卡面模板（data/mining_doll_art.png 的高通特征）
        self._tpl_tried = False
        # 拖拽标定（持久化；卡面不用标定）
        self._src = None                    # 拖拽起点（帧内比例点）
        self._dst = None                    # 拖拽终点（帧内比例点）
        self._box = None                    # 装备格取样框（帧内比例框）

        # 运行态
        self._st = "idle"                   # idle / flip / item / use
        self._t0 = 0.0
        self._cool_until = 0.0
        self._rect = None
        self._row = None
        self._fw = 0
        self._fh = 0
        self._boxes = None                  # 每格卡面的比例框（从 row 算，按 row 缓存）
        self._boxes_key = None
        self._ref = None                    # 空装备格基准（灰度小图）
        self._ref_arm_at = None
        self._prev_g = None                 # 翻牌落定检测：上一帧整排灰度
        self._last_move_t = 0.0
        self._flip_moved = False
        self._retry = 0
        self._misses = 0
        self._last_score = -1.0
        self._last_ms = 0.0                 # 一次卡面比对的耗时（毫秒，诊断用）
        self._last_name = ""                # 最近一次卡名 OCR 读到的原文
        self._name_cache = None             # (slot, ok, t)
        self._unknown_names = 0             # OCR 读不出字的次数（HUD 提示用）
        self._arrive_ms = -1.0              # 买完到"看到道具"的耗时（-1=兜底超时）
        self._refreshes = 0
        self._buys = 0
        self._drags = 0
        # 金币预算：开挖前读一次金币（1 只玩偶 1 金、刷新免费），买满/用满就停
        self._budget = None                 # 还能挖几只（None = 还没读到 / 读不到）
        self._budget_tries = 0
        self._budget_next_t = 0.0
        # 学拖拽
        self._down = False
        self._press = None
        self._moved = 0.0
        self._learn_note = ""
        self._loaded = False

    # ---- 落盘（只有拖拽点要存，卡面是内置的）--------------------------------
    @staticmethod
    def _default_dir():
        if pacts_core is not None:
            try:
                return pacts_core.user_dir()
            except Exception:
                pass
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "user_data")

    def _json_path(self):
        return os.path.join(self._dir(), "mining.json")

    def load(self):
        """读回拖拽标定（幂等、线程安全）。成功返回 True。"""
        with self._lock:
            if self._loaded:
                return self.ready
            self._load_template()
            try:
                with open(self._json_path(), "r", encoding="utf-8") as f:
                    d = json.load(f)
            except Exception:
                self._loaded = True
                return False
            self._src = _f2(d.get("src"))
            self._dst = _f2(d.get("dst"))
            self._box = _f4(d.get("box"))
            if self._src is not None and self._ref is None and self._ref_arm_at is None:
                try:
                    now = self._c._clock()
                except Exception:
                    now = time.monotonic()
                self._ref_arm_at = now + REF_ARM_SEC
            self._loaded = True
            return self.ready

    def _save(self):
        with self._lock:
            src = list(self._src) if self._src else None
            dst = list(self._dst) if self._dst else None
            box = list(self._box) if self._box else None
            try:
                os.makedirs(self._dir(), exist_ok=True)
                d = {
                    "version": 2,
                    "src": src,
                    "dst": dst,
                    "box": box,
                    "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                p = self._json_path()
                folder = os.path.dirname(os.path.abspath(p)) or "."
                tmpj = os.path.join(folder, ".%s.%d.tmp" % (os.path.basename(p), os.getpid()))
                try:
                    with open(tmpj, "w", encoding="utf-8") as f:
                        json.dump(d, f, ensure_ascii=False, indent=1)
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(tmpj, p)
                except Exception:
                    try:
                        if os.path.exists(tmpj):
                            os.remove(tmpj)
                    except Exception:
                        pass
                    raise
                return True
            except Exception:
                return False

    def clear_calibration(self):
        """忘掉学会的拖拽（卡面是内置的，不用清）：下次程序会再买下第一只等你拖一次。"""
        with self._lock:
            self._run_gen += 1
            self._src = None
            self._dst = None
            self._box = None
            self._ref = None
            self._ref_arm_at = None
            self._st = "idle"
            self._name_cache = None
            self._loaded = True
            try:
                if os.path.exists(self._json_path()):
                    os.remove(self._json_path())
            except Exception:
                pass
            return True

    # ---- 内置卡面模板 -------------------------------------------------------
    def _load_template(self):
        if self._tpl is not None or self._tpl_tried:
            return self._tpl is not None
        self._tpl_tried = True
        try:
            path = pacts_core.data_file(TPL_NAME) if pacts_core is not None else ""
        except Exception:
            path = ""
        if not path or not os.path.exists(path):
            return False
        try:
            if pacts_core is not None and hasattr(pacts_core, "imread_unicode"):
                bgr = pacts_core.imread_unicode(path)
                if bgr is None:
                    return False
                g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            else:
                g = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
                if g is None:
                    return False
            if (int(g.shape[1]), int(g.shape[0])) != ART_SZ:
                g = cv2.resize(g, ART_SZ, interpolation=cv2.INTER_AREA)
            self._tpl = feat_from_gray(g)
            return True
        except Exception:
            return False

    # ---- 状态查询（界面线程用）-----------------------------------------------
    @property
    def ready(self):
        """拖拽标定好了没有（卡面是内置的，不需要标定）。"""
        return bool(self._src is not None and self._dst is not None)

    @property
    def has_template(self):
        if self._tpl is None:
            self._load_template()
        return self._tpl is not None

    def state_text(self):
        with self._lock:
            if not self._loaded:
                self.load()
            if not self.has_template:
                return "缺少内置卡面模板 data/%s（打包/安装不完整）" % TPL_NAME
            if not self.ready:
                return "拖拽未学习：开挖矿后程序会自己刷到并买下第一只玩偶，你把它拖到干员身上一次就好（只听一次）"
            src = "%.1f%%,%.1f%%" % (self._src[0] * 100.0, self._src[1] * 100.0) if self._src else "-"
            dst = "%.1f%%,%.1f%%" % (self._dst[0] * 100.0, self._dst[1] * 100.0) if self._dst else "-"
            return "已就绪：拖拽 %s → %s｜已刷 %d 次 / 已挖 %d 只" % (src, dst, self._refreshes, self._buys)

    def reset_run(self):
        """每次启停都重置一次运行态（拖拽标定绝不动）。"""
        with self._lock:
            self._run_gen += 1
            if not self._loaded:
                self.load()
            self._st = "idle"
            self._cool_until = 0.0
            self._down = False
            self._press = None
            self._moved = 0.0
            self._retry = 0
            self._misses = 0
            self._last_score = -1.0
            self._arrive_ms = -1.0
            self._refreshes = 0
            self._buys = 0
            self._drags = 0
            self._unknown_names = 0
            self._budget = None
            self._budget_tries = 0
            self._budget_next_t = 0.0
            self._name_cache = None
            self._ref = None
            self._prev_g = None
            self._last_move_t = 0.0
            self._flip_moved = False
            self._rect = None
            self._row = None
            self._boxes = None
            self._boxes_key = None
            try:
                now = self._c._clock()
            except Exception:
                now = time.monotonic()
            # 开跑先留 0.3s：既让 Worker 抓到稳定画面，也顺手采一次"空装备格"基准
            # （拖拽还没学时没有装备格可采，那时一律由 _learn_drag 负责挂这个基准）
            self._ref_arm_at = (now + REF_ARM_SEC) if self._src is not None else None
            self._t0 = now + REF_ARM_SEC

    # ---- 主入口 -------------------------------------------------------------
    def step(self, img, rect, row, ft=None, engine=None):
        """Worker 每帧调用（挖矿态）。返回 (status_msg_or_None, banner_or_None)。"""
        c = self._c
        if c is None or img is None or rect is None:
            return None, None
        if not c.active:
            return None, None
        with self._lock:
            if engine is not None:
                self._engine = engine
            if not self._loaded:
                self.load()
            if self._tpl is None:
                self._load_template()
            if self._tpl is None:
                return self._stop_msg(
                    "missing mining doll template",
                    "缺少内置玩偶卡面模板 data/%s" % TPL_NAME,
                    "自动 D 牌（挖矿）: 缺少内置玩偶模板，已停手",
                )
            self._fh, self._fw = img.shape[:2]
            rect_key = tuple(int(v) for v in tuple(rect)[:4])
            if self._rect != rect_key:
                self._rect = rect_key
                self._row = None          # 窗口动过：卡行几何作废，等 Worker 重新给
                self._boxes = None
            if row is not None:
                self._row = row
            now = c._clock()
            ft = now if ft is None else float(ft)
            if ft < self._cool_until:
                return None, self._banner()
            # 拖拽还没学过：只在已经买到玩偶（st == "item"）时监听一次游戏内拖拽，防止误学无关拖动
            msg = None
            if not self.ready and self._st == "item":
                msg = self._watch_drag(rect, now)
            return self._run(img, rect, now, msg)

    # ---- 学拖拽：只听鼠标 ---------------------------------------------------
    def _watch_drag(self, rect, now):
        """看鼠标有没有在游戏画面内"按住 → 移动 >40px → 松手"，有就把它记成固定拖拽。"""
        pos = self._cursor()
        if pos is None:
            return None
        try:
            is_game, _t, _p = self._c._fg()
        except Exception:
            is_game = True
        lx, ly = float(pos[0] - rect[0]), float(pos[1] - rect[1])
        in_frame = (0.0 <= lx <= float(self._fw) and 0.0 <= ly <= float(self._fh))
        down = bool(self._mouse_down())
        if down and not self._down:
            if not is_game or not in_frame:
                return None
            self._down = True
            self._press = (lx, ly)
            self._moved = 0.0
            return None
        if down:
            if self._press is not None:
                self._moved = max(self._moved, math.hypot(lx - self._press[0], ly - self._press[1]))
            return None
        if self._down:
            self._down = False
            moved = self._moved
            press = self._press
            self._press = None
            self._moved = 0.0
            if press is not None and moved >= DRAG_MIN_PX and is_game and in_frame:
                self._learn_drag(rect, press, (lx, ly), now)
                self._save()
                self._log("mining learn drag src=%s dst=%s" % (self._src, self._dst))
                return "自动 D 牌（挖矿）: 已记住这条拖拽，开始自动挖矿"
        return None

    def _learn_drag(self, rect, press, release, now):
        """学会"从装备格拖到干员"这条拖拽（按帧内比例存，窗口移动/缩放都跟得上）。"""
        fw = max(1.0, float(self._fw))
        fh = max(1.0, float(self._fh))
        self._src = (float(press[0]) / fw, float(press[1]) / fh)
        self._dst = (float(release[0]) / fw, float(release[1]) / fh)
        self._box = (self._src[0] - BOX_HALF_W, self._src[1] - BOX_HALF_H,
                     self._src[0] + BOX_HALF_W, self._src[1] + BOX_HALF_H)
        self._ref = None
        self._ref_arm_at = now + REF_ARM_SEC
        self._st = "idle"
        self._t0 = self._ref_arm_at
        self._cool_until = 0.0

    # ---- 运行 ---------------------------------------------------------------
    def _run(self, img, rect, now, msg=None):
        if self._ref_arm_at is not None and now >= self._ref_arm_at and self._src is not None:
            # 采"空装备格"基准：这时它应该是空的（刚启动 / 刚把上一只拖走）
            self._ref = slot_gray(img, self._box)
            self._ref_arm_at = None
            self._log("mining empty-ref armed at (%.0f,%.0f)"
                      % (self._src[0] * self._fw, self._src[1] * self._fh))
        st = self._st
        if st == "idle":
            if now < self._t0:
                return msg, self._banner()
            _bud = self._arm_budget(img, now)
            if _bud is not None:
                return _bud
            if self._budget is not None and self._buys >= self._budget:
                m, _b = self._stop_msg(
                    "mining budget done (%d/%d)" % (self._buys, self._budget),
                    "按金币预算挖完了 %d 只" % self._buys,
                    "自动 D 牌（挖矿）: 预算挖完，已停手")
                return m, None
            hit = self._scan(img, now, settled=True)
            if hit is not None:
                return self._buy(img, rect, hit, now)
            return self._refresh(img, rect, now)
        if st == "flip":
            # 只要有一帧认出来就买（翻牌动画还没完全落定也能买到，抢的就是这点时间）；
            # 认不出就看整排是不是"停下来了"——停下来就说明这张新卡不是玩偶，立刻再刷。
            hit = self._scan(img, now, settled=False)
            if hit is not None:
                return self._buy(img, rect, hit, now)
            cur_g = self._row_gray(img)
            if cur_g is None or self._prev_g is None:
                moving = True          # 取不到画面就当成"还在动"，绝不据此判定新卡已经定住
            else:
                moving = img_diff(cur_g, self._prev_g) > FLIP_MOVE_TH
            self._prev_g = cur_g
            if moving:
                self._last_move_t = now
                self._flip_moved = True
            # 判"不是玩偶、再刷一次"必须同时满足三条，少一条就可能把刚刷出来的玩偶刷掉：
            #   ① 这次按 D 之后确实看到过动（翻牌动效开始了）；
            #   ② 卡槽里确实有卡（空白格=还没渲染出来，不能当成"不是玩偶"）；
            #   ③ 动效停住 FLIP_SETTLE_SEC 且距按 D 至少 FLIP_MIN_SEC。
            filled = (cur_g is not None) and (float(cur_g.std()) >= CARD_STD_MIN)
            settled = (self._flip_moved and filled
                       and (now - self._last_move_t) >= FLIP_SETTLE_SEC
                       and (now - self._t0) >= FLIP_MIN_SEC)
            if settled:
                # 落定后再复核一次（清掉动画途中可能残留的短缓存，防止真玩偶因动效模糊被刷走）
                self._name_cache = None
                hit2 = self._scan(img, now, settled=True)
                if hit2 is not None:
                    return self._buy(img, rect, hit2, now)
                self._misses += 1
                self._log("mining new card is not the doll (score=%.2f miss=%d) -> refresh"
                          % (self._last_score, self._misses))
                if msg:
                    return msg, self._banner()
                return self._refresh(img, rect, now)
            if (now - self._t0) >= FLIP_TIMEOUT_SEC:
                m, _b = self._stop_msg(
                    "mining flip timeout (%.2fs)" % (now - self._t0),
                    "刷新后商店长时间未变化，已安全停手",
                    "自动 D 牌（挖矿）: 刷新无响应，已停手")
                return m, None
            return msg, self._banner()
        if st == "item":
            if not self.ready:
                # 还没学会拖拽：这一只就等你手动拖一次（别刷新，玩偶已经在装备格里了）
                self._hud("挖矿 · 等你拖一次",
                          "把刚买到的「见钱眼开玩偶」拖到干员身上（只听一次，之后全自动）")
                return msg, self._banner()
            if self._present(img):
                self._arrive_ms = (now - self._t0) * 1000.0
                return self._drag(img, rect)
            if (now - self._t0) > AFTER_BUY_SEC:
                self._arrive_ms = -1.0
                self._log("mining item not seen within %.2fs (ref=%s) -> drag anyway"
                          % (AFTER_BUY_SEC, "set" if self._ref is not None else "none"))
                return self._drag(img, rect)
            return msg, self._banner()
        # st == "use"
        # 若空装备格基准尚未采到，必须等满 AFTER_USE_SEC 确认消耗动画结束再采基准，不可仅过 50ms 就判消失
        if self._ref is not None and not self._present(img):
            consumed = True
        elif self._ref is None and (now - self._t0) >= AFTER_USE_SEC:
            self._ref = slot_gray(img, self._box)
            consumed = True
        else:
            consumed = False
        if consumed:
            self._retry = 0
            self._st = "idle"
            self._t0 = now
            if self._budget is not None and self._buys >= self._budget:
                m, _b = self._stop_msg(
                    "mining budget done (%d/%d)" % (self._buys, self._budget),
                    "按金币预算挖完了 %d 只（预算 %d）" % (self._buys, self._budget),
                    "自动 D 牌（挖矿）: 预算挖完，已停手")
                return m, None
            return self._refresh(img, rect, now)
        if self._ref is not None and (now - self._t0) > AFTER_USE_SEC:
            self._retry += 1
            if self._retry <= MAX_DRAG_RETRY:
                self._log("mining use timeout, retry drag %d" % self._retry)
                self._flash("玩偶好像没被用掉", "再拖一次（干员要有空装备格）")
                return self._drag(img, rect)
            m, _b = self._stop_msg(
                "doll never consumed after %d drags" % self._retry,
                "拖了 %d 次玩偶还在" % self._retry,
                "干员可能没有空装备格（或落点变了），挖矿停手")
            return m, None
        return msg, self._banner()

    # ---- 金币预算（开局读一次）----------------------------------------------
    def _arm_budget(self, img, now):
        """开挖前读一次金币：一只玩偶 1 金、刷新免费 → 金币数就是"还能挖几只"。

        用户 2026-11-29 明确：挖矿态全程不做金币核对，只在**开始**读一次，之后纯靠计数
        （买下 N 只用掉 N 只就停）。读不到就隔 1 秒再试，试满 BUDGET_READ_TRIES 次就放弃上限
        —— 那时只剩"FREE 徽标没了就停"这一道保险。

        返回 (status_msg, None) 表示"预算 0，已经停手"，否则 None。
        """
        if self._budget is not None or self._budget_tries >= BUDGET_READ_TRIES:
            return None
        if now < self._budget_next_t:
            return None
        self._budget_tries += 1
        self._budget_next_t = now + 1.0
        g = None
        try:
            if self._gold_fn is not None:
                g = self._gold_fn(img, self._row)
            elif self._engine is not None:
                g = auto_flow.read_shop_gold(img, self._engine, self._row)
        except Exception:
            g = None
        if g is None:
            self._log("mining gold unreadable (try %d/%d)" % (self._budget_tries, BUDGET_READ_TRIES))
            if self._budget_tries >= BUDGET_READ_TRIES:
                self._flash("读不到开局金币数量",
                            "这次不设预算上限，只靠 FREE 徽标决定什么时候收手")
            return None
        rem = max(0, int(g) // DOLL_COST)
        self._budget = self._buys + rem
        self._log("mining budget %d gold -> +%d dolls (total=%d)" % (int(g), rem, self._budget))
        if rem <= 0:
            return self._stop_msg("mining budget is 0 (%d gold)" % int(g),
                                  "当前只有 %d 金，买不起玩偶" % int(g),
                                  "自动 D 牌（挖矿）: 没有金币预算，已停手")
        self._hud("挖矿中 · 开刷", "预算 %d 只（当前 %d 金）" % (self._budget, int(g)))
        return None

    # ---- 认得那一格 ---------------------------------------------------------
    def _slot_boxes(self):
        """当前卡行每一格的"卡面比例框"（按 row 缓存，窗口/卡行不变就不用重算）。"""
        row = self._row
        if not row:
            return []
        slots = row.get("slots") or ()
        key = (
            int(row["y0"]),
            int(row["y1"]),
            tuple((int(sl["x0"]), int(sl["x1"])) for sl in slots),
            self._fw,
            self._fh,
        )
        if self._boxes is not None and self._boxes_key == key:
            return self._boxes
        y0, y1 = float(row["y0"]), float(row["y1"])
        out = [self._art_box(sl, y0, y1) for sl in slots]
        self._boxes, self._boxes_key = out, key
        return out

    def _art_box(self, slot, cy0, cy1):
        """一个卡槽 -> 卡面比例框（左右内缩、上下避开卡框与卡名横幅）。"""
        fw = max(1.0, float(self._fw))
        fh = max(1.0, float(self._fh))
        sx0, sx1 = float(slot["x0"]), float(slot["x1"])
        ix = (sx1 - sx0) * ART_INSET_X
        ch = max(1.0, cy1 - cy0)
        return ((sx0 + ix) / fw, (cy0 + ch * ART_TOP) / fh,
                (sx1 - ix) / fw, (cy0 + ch * ART_BOTTOM) / fh)

    def _scan(self, img, now, settled=False):
        """只看"最左那一格"卡面（游戏机制保证刷新出的装备就在这一格），命中再去读卡名。~0.4ms/帧。

        用户 2026-11-29 明确：机制上玩偶只会刷在最左那一格，整排扫多花的 1~2ms/帧没必要，
        **也不做"连续 N 次没认到就整排扫"的兜底**——刷十几次见不到玩偶是常态。
        返回 (slot, score) 或 None。
        """
        t0 = time.perf_counter()
        boxes = self._slot_boxes()
        best = None
        if boxes:
            sc = ncc(card_feat(img, boxes[0]), self._tpl)
            if sc >= ART_TH:
                best = (0, sc)
        self._last_ms = (time.perf_counter() - t0) * 1000.0
        if best is None:
            return None
        i, sc = best
        self._last_score = sc
        if not self._confirm_name(img, i, sc, now, settled=settled):
            return None
        return best

    def _name_crop(self, img, slot_i):
        row = self._row
        slots = (row or {}).get("slots") or []
        if slot_i < 0 or slot_i >= len(slots):
            return None
        H, W = img.shape[:2]
        sl = slots[slot_i]
        ch = max(1.0, float(row["y1"]) - float(row["y0"]))
        x0 = int(sl["x0"] + (sl["x1"] - sl["x0"]) * NAME_INSET_X)
        x1 = int(sl["x1"] - (sl["x1"] - sl["x0"]) * NAME_INSET_X)
        y0 = int(float(row["y0"]) + ch * NAME_TOP)
        y1 = int(float(row["y0"]) + ch * NAME_BOTTOM)
        x0, x1 = max(0, min(W - 8, x0)), max(8, min(W, x1))
        y0, y1 = max(0, min(H - 8, y0)), max(8, min(H, y1))
        if x1 - x0 < 24 or y1 - y0 < 10:
            return None
        return img[y0:y1, x0:x1]

    def _confirm_name(self, img, slot_i, score, now, settled=False):
        """读那一格的卡名，只认「见钱眼开」；「精打细算」或读不清一律不买。

        卡面像到 ART_FALLBACK 以上、而且 OCR 一个字都没读出来时也是认（那种情况极罕见）。
        """
        cache = self._name_cache
        if cache is not None and cache[0] == slot_i and (now - cache[2]) < NAME_CACHE_SEC:
            return cache[1]
        txt = ""
        try:
            crop = self._name_crop(img, slot_i)
            if crop is not None:
                if self._ocr_name_fn is not None:
                    txt, _cf = self._ocr_name_fn(crop)
                elif self._engine is not None:
                    txt, _cf = auto_flow._ocr_rec_text(crop, self._engine)
        except Exception:
            txt = ""
        t = _clean_name(txt)
        self._last_name = t
        if name_is_doll(t):
            ok = True
        elif not t and score >= ART_FALLBACK:
            ok = True                        # 一个字都没读出来但卡面几乎一模一样
            self._unknown_names += 1
            self._log("mining name unreadable but art=%.2f -> accept" % score)
        else:
            ok = False
            if not t:
                self._unknown_names += 1
            self._log("mining name reject: %r (art=%.2f)" % (t, score))
        # 翻牌未落定时若因动画模糊读空/拒识，不写入长负缓存（防止落定后误刷走真玩偶）；
        # 明确命中精打细算、已认出玩偶或已落定时才缓存
        if ok or settled or any(w in t for w in BAD_WORDS):
            self._name_cache = (slot_i, ok, now)
        return ok

    def _row_gray(self, img):
        """整排卡的缩略灰度（翻牌落定判定用）。"""
        row = self._row
        if not row:
            return None
        H, W = img.shape[:2]
        x0 = max(0, int(row["x0"])); x1 = min(W, int(row["x1"]))
        y0 = max(0, int(row["y0"])); y1 = min(H, int(row["y1"]))
        if x1 - x0 < 16 or y1 - y0 < 8:
            return None
        g = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
        return cv2.resize(g, (96, 12), interpolation=cv2.INTER_AREA).astype(np.float32)

    # ---- 单个动作 -----------------------------------------------------------
    def _refresh(self, img, rect, now):
        c = self._c
        row = self._row
        ref = auto_flow.detect_shop_refresh_button(img, row) if row is not None else None
        if ref is None:
            m, _b = self._stop_msg("refresh button not found", "没找到「刷新(D)」按钮",
                                   "可能已离开商店或界面变了，挖矿已停手")
            return m, None
        if not auto_flow.detect_shop_free_refresh(img, row):
            m, _b = self._stop_msg("mining needs free refresh", "当前不是免费刷新",
                                   "没看到 FREE 徽标，挖矿会烧金币，已停手")
            return m, None
        ok, warn = c._click_gate("挖矿点刷新")
        if not ok:
            return warn, None
        ox, oy = int(rect[0]), int(rect[1])
        rcx, rcy = ref["center"]
        if not c._click(ox + rcx, oy + rcy):
            m, _b = self._stop_msg("mining refresh click failed", "点击刷新失败",
                                   "请检查管理员权限")
            return m, None
        self._park(img, rect, row)
        self._cool_until = c._clock() + CLICK_GAP_SEC
        self._st = "flip"
        self._t0 = self._cool_until
        # 翻牌动效基准 = **按 D 之前**这一刻的整排：之后第一次和它不一样才算"动起来了"
        self._prev_g = self._row_gray(img)
        self._last_move_t = self._cool_until
        self._flip_moved = False
        self._name_cache = None
        self._refreshes += 1
        self._hud("挖矿中 · 等新卡", self._detail())
        self._log("mining refresh #%d" % self._refreshes)
        return None, self._banner()

    def _buy(self, img, rect, hit, now):
        c = self._c
        slot_i, score = hit
        ok, warn = c._click_gate("挖矿买玩偶")
        if not ok:
            return warn, None
        cx, cy = self._box_center(rect, slot_i)
        if not c._dblclick(cx, cy):
            m, _b = self._stop_msg("mining buy dblclick failed", "双击购买失败",
                                   "请检查管理员权限")
            return m, None
        self._park(img, rect, self._row)
        self._cool_until = c._clock() + CLICK_GAP_SEC
        self._st = "item"
        self._t0 = self._cool_until
        self._buys += 1
        self._misses = 0
        self._name_cache = None
        self._flash("刷到「见钱眼开玩偶」（卡面 %.2f，%s）" % (score, self._last_name or "?"),
                    "已买下，落进装备格就拖走")
        self._hud("挖矿中 · 拖拽使用", "第 %d 只：%s" % (self._buys, self._last_name or "见钱眼开玩偶"))
        self._log("mining buy #%d slot=%d score=%.3f name=%r" % (self._buys, slot_i, score, self._last_name))
        return None, self._banner()

    def _drag(self, img, rect):
        c = self._c
        ok, warn = c._click_gate("挖矿拖拽使用")
        if not ok:
            return warn, None
        if self._src is None or self._dst is None:
            m, _b = self._stop_msg("drag point missing", "还没学会拖拽", "请重新学习一次拖拽")
            return m, None
        sxy = self._abs(self._src, rect)
        dxy = self._abs(self._dst, rect)
        if not c._drag(sxy[0], sxy[1], dxy[0], dxy[1]):
            m, _b = self._stop_msg("mining drag failed", "拖拽失败（请检查管理员权限）",
                                   "拖拽输入没发出去")
            return m, None
        self._park(img, rect, self._row)
        self._cool_until = c._clock() + CLICK_GAP_SEC
        self._st = "use"
        self._t0 = self._cool_until
        self._drags += 1
        self._flash("已拖给干员", "用掉之后马上继续刷")
        self._log("mining drag #%d -> (%.0f,%.0f)" % (self._drags, dxy[0], dxy[1]))
        return None, self._banner()

    # ---- 小工具 -------------------------------------------------------------
    def _present(self, img):
        if self._ref is None:
            return False
        return img_diff(slot_gray(img, self._box), self._ref) > PRESENCE_TH

    def _abs(self, rel_pt, rect):
        return (int(round(rect[0] + rel_pt[0] * self._fw)),
                int(round(rect[1] + rel_pt[1] * self._fh)))

    def _box_center(self, rect, slot_i):
        boxes = self._slot_boxes()
        box = boxes[slot_i] if 0 <= slot_i < len(boxes) else (0.0, 0.0, 0.0, 0.0)
        cx = rect[0] + (box[0] + box[2]) * 0.5 * self._fw
        cy = rect[1] + (box[1] + box[3]) * 0.5 * self._fh
        return int(round(cx)), int(round(cy))

    def _detail(self):
        hk = getattr(self._c, "_hotkey_label", "R")
        if self._budget is None:
            parts = ["已刷 %d · 已挖 %d" % (self._refreshes, self._buys)]
        else:
            parts = ["已刷 %d · 已挖 %d/%d" % (self._refreshes, self._buys, self._budget)]
        if self._last_ms > 0:
            parts.append("卡面 %.1fms" % self._last_ms)
        if self._arrive_ms >= 0:
            parts.append("落位 %.0fms" % self._arrive_ms)
        if self._unknown_names:
            parts.append("名字没读清 %d" % self._unknown_names)
        parts.append("按 %s 急停" % hk)
        return " · ".join(parts)

    def _hud(self, title, detail=""):
        try:
            self._c._set_hud("rolling", title, detail)
        except Exception:
            pass

    def _flash(self, title, detail=""):
        try:
            self._c._flash_action(title, detail)
        except Exception:
            pass

    def _banner(self):
        return None

    def _log(self, msg):
        try:
            self._c._log("mining " + str(msg))
        except Exception:
            pass

    def _park(self, img, rect, row):
        try:
            self._c._park_cursor(img, rect, row)
        except Exception:
            pass

    def _stop_msg(self, reason, hud_detail, status=None):
        """停下挖矿（硬停）：返回给 Worker 播报的文案。"""
        try:
            self._c.stop_active(reason, hud_title="挖矿已停下", hud_detail=hud_detail)
        except Exception:
            pass
        self._st = "idle"
        self._log("stop: %s (%s)" % (reason, hud_detail))
        return (status or ("自动 D 牌（挖矿）: " + hud_detail)), None
