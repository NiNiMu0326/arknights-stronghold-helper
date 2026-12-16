# 卫戍协议阵容规划器核心：数据 / 闭集匹配 / 羁绊计算 / 商店识别。
# 只读屏幕分析，不触碰游戏进程、不自动操作。
import base64
import json
import os
import re
import sys
import threading
import time
import zlib
import difflib
import cv2
import numpy as np

_SRC_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT_DIR = os.path.dirname(_SRC_DIR)


def resource_dir():
    """只读资源（数据 / 图片）所在根目录。

    打包成 exe 后：单文件模式是解包出来的 _MEIPASS，单目录模式是 exe 旁边那一份；开发时就是项目根目录。
    """
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    return _ROOT_DIR


def data_file(name):
    """查找只读数据 JSON：优先 <resource_dir>/data/<name>，兼容旧包根目录 <resource_dir>/<name>。"""
    base = resource_dir()
    p = os.path.join(base, "data", name)
    if os.path.exists(p):
        return p
    return os.path.join(base, name)


def sandbox_root():
    """开发/验收隔离根目录（环境变量 ARKPACTS_SANDBOX_ROOT）。

    设了它，user_dir() 与 app_dir() 全部改指到 <root>/user_data、<root>/app：
    跑 dev/ 下的脚本、一次性修数据脚本时，**物理上碰不到**正在用的 user_data/ 和 dataset/。
    没设就是原来的行为，运行时零影响。
    """
    root = (os.environ.get("ARKPACTS_SANDBOX_ROOT") or "").strip()
    if not root:
        return ""
    try:
        p = os.path.abspath(os.path.expanduser(root))
        os.makedirs(p, exist_ok=True)
        return p
    except Exception:
        return ""


def app_dir():
    """程序根目录：打包后是 exe 所在文件夹，开发时是项目根目录。

    给"数据集采集"这类既不是只读资源、也不该混进配置的成块数据用：
    开发态是 <repo>/dataset，打包后是 <exe 同级>/dataset —— 两种模式下的相对位置一致，
    也不用钻进 user_data/ 里翻（user_dir() 在开发态指向 user_data、打包后指向 exe 目录，
    两种模式路径不同，容易让人找不到采集到哪儿去了）。
    """
    _sb = sandbox_root()
    if _sb:
        d = os.path.join(_sb, "app")
        os.makedirs(d, exist_ok=True)
        return d
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return _ROOT_DIR


def user_dir():
    """可写目录（小队存档、偏好设置、OCR 修正表、运行日志）。

    故意不写 %APPDATA% / 注册表：
    - 打包后就是 exe 所在文件夹（单目录模式 = dist/ArknightsPacts/）；
    - 开发时放在项目根目录的 user_data/ 下，保持根目录整洁。
    这样"清理"只需要删掉整个文件夹，不会在系统里留垃圾。
    """
    _sb = sandbox_root()
    if _sb:
        d = os.path.join(_sb, "user_data")
        os.makedirs(d, exist_ok=True)
        return d
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    d = os.path.join(_ROOT_DIR, "user_data")
    os.makedirs(d, exist_ok=True)
    return d

# ---- 卡槽几何 -------------------------------------------------------------
# 旧实现是「OCR 文字中心 ± 固定半宽 + 固定 y 段」，框对不准，三个原因：
#   1. 名字贴卡内左侧排版（并非居中），文字中心比卡中心偏左 25~40px，名字越短偏得越多；
#   2. 卡间距随设备 UI 缩放而变（PC 全屏 219px / MuMu 全屏 243px，比例 0.114 / 0.127），
#      写死半宽必然两头不讨好；
#   3. 卡牌行右锚定，格子数 4~6 一变，左边跟着挪，固定比例更对不上。
# 现在每帧从像素量：自相关求卡间距 → 梳状相位求「左竖边 + 右竖边都在边上」的那一族 →
# 竖直方向按卡间距贴底外扩（PC / MuMu 缩放不同也成立）。
STRIP_Y0, STRIP_Y1 = 0.76, 0.96     # 测间距用的行带（卡片中部，避开上方棋盘和底部装饰）
PITCH_MIN_R, PITCH_MAX_R = 0.100, 0.140   # 卡间距搜索范围（相对宽度）
GRID_PITCH_LO, GRID_PITCH_HI = 0.105, 0.135   # 认定"这是商店"的卡间距区间（实测 0.1139 / 0.1265）
# 实测只有三档：PC 全屏 0.114、MuMu 全屏 0.1266、MuMu 最大化 0.1265。
# 下限从 0.085 收紧到 0.100：商店没开时的画面也能凑出 0.09 左右的假峰（比如 172px），
# 一旦把它当卡间距，画出来的框就锚在没有卡的地方。
CARD_W_RATIO = 0.932                # 卡宽 / 卡间距
DEFAULT_PITCH_R = 0.114             # 自相关失败时兜底（PC 1920 实测 0.114）
CARD_H_RATIO = 1.212                # 卡高 / 卡间距
# 竖边强度 / 中位数。实测真卡 3.5~11.7，空槽位 1.31~1.64；
# 但"买卡/变暗"的瞬间整行会灰掉，真卡也会掉到 1.2 左右——位置是学过的、可信的，
# 所以门槛只用来挡完全没边的格子（0.8），能出框就出框，别让它闪。
# 空槽位靠"名字认不出来"来排除，不靠这个分数。
MIN_SLOT_SCORE = 0.8

# ---- 槽位可信度 ------------------------------------------------------------
# 槽位竖边强度：真卡 6.3~13.6，「升级」面板/「收起」这类假槽 1.9~2.6。
# 低于这个分数就当作"这里没有卡"。
PHANTOM_SCORE_TH = 4.0
# 名字横幅纹理模板缓存已经**整个删掉**（2026-11-11）：那套东西靠"横幅长得像"直接给名字、
# 不跑 OCR，阈值一松就会把完全无关的画面（比如微信聊天窗口的一块深色区域）判成某张卡，
# 用户实际遇到过"在微信上凭空框出一大块、标着 W"。OCR 现在只要 ~100~140ms（六格并行），
# 不值得为了这点时间保留一套会乱认的缓存，所以每帧都老老实实读字。


# ---- OCR 误读修正表 --------------------------------------------------------
# 少数卡 OCR 会稳定读错，而且错得"很有信心"：陨星→陽星（0.64~0.71）、至简→至筒（0.83~0.89）。
# 换灰度/锐化有时救得回来、有时救不回来——因为根因不是画面质量，而是「简/筒」「陨/陽」
# 这种近似字形在小字号上的抖动：同一块图把裁切位置挪 3 个像素，读出来的字就变了。
# 与其每帧去赌"这次该用哪种锐化"，不如把结论记下来：一旦确认过「这一格被读成了 X、实际是 Y」，
# 就写进表里，以后直接查表（一次 dict 查询，比多跑两三次 OCR 又快又准）。
# 表存在程序目录 ocr_fix.json，纯文本，可以手工加，比如 {"陽星": "陨星"}。
def _default_user_dir_path():
    _sb = (os.environ.get("ARKPACTS_SANDBOX_ROOT") or "").strip()
    if _sb:
        return os.path.join(os.path.abspath(os.path.expanduser(_sb)), "user_data")
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.join(_ROOT_DIR, "user_data")


OCR_FIX_FILE = os.path.join(_default_user_dir_path(), "ocr_fix.json")
OCR_FIX_VER = 1
# 攒够 8 条再落盘：每次落盘是整表序列化 + fsync（表已 40KB+，杀软扫描下一次几十 ms），
# 以前每学到一条就写一次，一帧最多 6 格各写一遍，全在 OCR 线程里同步做。
# 关窗时 planner 会调 save_fixes(force=True)，force 直接绕开这个阈值，最后几条不会丢。
OCR_FIX_SAVE_EVERY = 8


def ocr_fix_file():
    """修正表路径（惰性求值，内部一律调它）。

    OCR_FIX_FILE 是 import 期常量：user_dir() 在 import 那一刻就被固定住，
    dev 脚本若晚于 import 才设 ARKPACTS_SANDBOX_ROOT 就会指到真实 user_data。
    常量仅作旧接口兼容保留，运行时读写路径统一走这个函数，保证跟着当前 user_dir() 走。
    """
    return os.path.join(user_dir(), "ocr_fix.json")


# 确认"读成 X 实际是 Y"的办法：同一格用几个不同裁切位置 + 预处理各认一次，
# 每次结果按"同位置同字"给候选干员投票（一字不差算 1 分，错一个字算 0.5 分），
# 明显胜出的那个就是答案，同时把那些错读记进表。
# 实测「至简」那格：正中裁切三种预处理一律读「至筒」，但上下/左右挪 2~4 像素就稳定读「至简」，
# 27 种裁切组合里 23 种是「至简」——多数票能把正确答案捞出来。
OCR_VOTE_OFFSETS = ((0, -2), (0, 2), (-4, 0), (4, 0))
OCR_VOTE_MIN = 1.4                  # 胜者累计分下限（≈"两次错一个字的支持"）
OCR_VOTE_MARGIN = 1.0               # 相对次优的领先量
# ---- 多格并行 OCR ----------------------------------------------------------
# 每格一次识别 35~45ms，六格串行 240~390ms；同一台机器上六格**同时**跑实测 101~136ms
# （onnxruntime 的 session.run 本身可重入，六路并发结果与串行逐字一致）。
# 总 CPU 工作量不变，只是把这堆小推理摊到多个核上，占用峰值更高但持续时间更短。
# 只有"像素变了"的那几格才跑 OCR（见下面的逐格缓存），所以这个突发不会持续。
OCR_PARALLEL = True
OCR_POOL_WORKERS = 6
# ---- 逐格 OCR 结果缓存 ------------------------------------------------------
# 名字只来自真正读出来的字：缓存里存的是"上一帧这一格 OCR 读出的名字"，而且每一帧都重新
# 比对这一格名字区的像素——像素没变才复用，变了就重认。这和已删除的"横幅纹理模板"完全不同：
# 那套是"纹理像就给名字、连 OCR 都不跑、也不要求找到卡牌行"，所以在微信窗口上凭空框出 W。
# 这套缓存只在 find_card_row 已经确认是商店、几何已经定位之后才查，非商店画面一格格都进不来。
# 比对用名字区缩到固定小图的灰度指纹：真换一个干员，字形差异平均差几十；高亮反解残差/压缩噪声 ~1。
# 缩到固定尺寸是为了容忍几何抖动——实测连续两帧同一商店，框位来源会在 row/detect 间跳、
# 卡间距差 0.8px、每格 x0 挪 1~2px、名字区高度差 1px。按"第几格"+固定尺寸指纹比内容，
# 这些抖动都不影响命中；只有名字真的变了才重认。
SLOT_FP_SIZE = (64, 16)     # 名字区指纹缩到的固定尺寸（宽, 高）
SLOT_FP_MEAN_TH = 2.0       # 指纹平均差超过它 = 这一格变了，要重认
SLOT_FP_AREA_TH = 0.008     # 或者"明显变了的像素"占比超过它（抓只改一个字的稀疏变化）
SLOT_FP_PIX_TH = 40         # 单像素差超过它才算"明显变了"
# 跨店卡名缓存（2026-11-30 加）：上面那套逐格缓存只活"同一排商店"，一按 D 整排变 ≥3 格就整排作废，
# 所以"上一家店卖过这张卡"这件事一次都用不上。这里再存一层**按名字区内容**索引的
# {粗量化指纹桶: [(指纹, 卡名)]}，命中就不跑这一格的 OCR（16~35ms/格）。
# 只收"认得准 + 不在占位卡/词表外"的名字（那两类要靠羁绊区/模糊匹配另行校验，不缓存）。
NAME_CACHE_MIN_CONF = 0.55  # 卡名缓存只收置信度 >= 它的结果
NAME_CACHE_BUCKET = 10.0    # 指纹粗量化步长（粗桶只用来缩小候选，最终仍用 _fp_same 复核）
NAME_CACHE_MAX = 600        # 桶数上限（卡池就几十张；超了说明数据异常，整表清空重来）
NAME_CACHE_FILE = "name_cache.json"   # 落在 user_data/ 下，重开软件不用重新"预热"十几家店
NAME_CACHE_VER = 1
NAME_CACHE_SAVE_EVERY = 20  # 新增这么多条就落一次盘（原子写，~150KB）


def name_cache_file():
    """跨店卡名缓存的落盘路径（user_data/name_cache.json）。"""
    try:
        return os.path.join(user_dir(), NAME_CACHE_FILE)
    except Exception:
        return ""
_OCR_POOL = None
_OCR_POOL_LOCK = threading.Lock()


def _ocr_pool(workers):
    global _OCR_POOL
    with _OCR_POOL_LOCK:
        if _OCR_POOL is None:
            from concurrent.futures import ThreadPoolExecutor
            _OCR_POOL = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ocr")
        return _OCR_POOL


def shutdown_ocr_pool():
    """退出时显式关闭全局 OCR 线程池，避免进程收尾残留非守护线程。"""
    global _OCR_POOL
    with _OCR_POOL_LOCK:
        pool = _OCR_POOL
        _OCR_POOL = None
    if pool is not None:
        try:
            pool.shutdown(wait=False)
        except Exception:
            pass


def load_data():
    with open(data_file("stronghold-data.json"), encoding="utf-8") as f:
        return json.load(f)


def imread_unicode(path):
    try:
        buf = np.fromfile(path, dtype=np.uint8)
        if buf.size == 0:
            return None
        return cv2.imdecode(buf, cv2.IMREAD_COLOR)
    except Exception:
        return None


def _smooth(a, k):
    if k <= 1 or len(a) < k:
        return a
    return np.convolve(a, np.ones(k, np.float32) / k, mode="same")


def _card_pitch(dx, W):
    """自相关求卡间距（像素）。dx 为列向梯度剖面。"""
    v = dx - dx.mean()
    ac = np.correlate(v, v, mode="full")[len(v) - 1:]
    if ac[0] <= 1e-6:
        return DEFAULT_PITCH_R * W
    ac = ac / ac[0]
    lo, hi = int(PITCH_MIN_R * W), min(int(PITCH_MAX_R * W), len(ac) - 2)
    if hi - lo < 8:
        return DEFAULT_PITCH_R * W
    i = lo + int(np.argmax(ac[lo:hi]))
    if ac[i] < 0.06:
        return DEFAULT_PITCH_R * W
    if 0 < i < len(ac) - 1:
        a, b, c = ac[i - 1], ac[i], ac[i + 1]
        d = a - 2 * b + c
        # 仅在真正局部极大值（非边界单调坡）上做抛物线插值，防止边界处 d≈0 或正曲率把间距打飞
        if b >= a and b >= c and d < -1e-9:
            i = i + 0.5 * (a - c) / d
    return float(i)


def _grid_lefts(dx, pitch, W):
    """梳状搜相位，并把「左竖边」和「左竖边+卡宽」都对上竖边的那一族认成卡左边界。

    相邻两张卡之间有两根竖边（前卡右边界 / 后卡左边界，相距约 15px），只按单根边梳状搜会
    认错那一族；这里用 min(左边强度, 右边强度) 打分，错的那一族右边落在卡面中间，分数很低。
    """
    n = int(W / max(pitch, 1.0)) + 3
    w = CARD_W_RATIO * pitch
    best_score, best = -1.0, None
    for off in np.arange(0.0, pitch, 1.0):
        xs = off + pitch * np.arange(n)
        xs = xs[(xs >= 0.06 * W) & (xs + w <= 0.97 * W)]
        if len(xs) < 3:
            continue
        li = np.clip(np.round(xs).astype(int), 0, len(dx) - 1)
        ri = np.clip(np.round(xs + w).astype(int), 0, len(dx) - 1)
        sc = float(np.mean(np.minimum(dx[li], dx[ri])))
        if sc > best_score:
            best_score, best = sc, xs
    return [] if best is None else [float(x) for x in best]


def _card_band(pitch, H):
    """卡牌上下边：按「贴屏幕底 + 卡高比」计算。"""
    bottom = H - 1
    top = int(round(bottom - CARD_H_RATIO * pitch))
    return int(np.clip(top, 0, H - 2)), int(np.clip(bottom, 1, H - 1))


# ---- 位置预计算 ------------------------------------------------------------
# 同一分辨率下，卡间距、相位（左边界对间距取模）、卡牌上下边都是**不变的**（只有格子数会变，
# 而卡牌行是右锚定的，所以槽位都能用「相位 + k×间距」直接算出来）。
# 于是第一次（或分辨率变了）量一次，之后每帧只做算术 + 局部微调，不再跑最贵的自相关。
# 框位**学一次、记下来、之后只按它画**，不再逐帧重测（也不做 ±3px 微调）。
#   1. 同一分辨率下卡间距 / 相位 / 上下边是常量（卡牌行右锚定，格子数变化只改变"哪几格有卡"）；
#   2. 高亮层是置顶透明窗口，截屏会把它一起截进来——逐帧重测就会锁到自己画的框上，越锁越歪
#      （用户复现过：真卡 803px、框画在 755px，差 48px 且一直保持）；
#   3. 所以：只认「看起来确实是商店」的帧来学习（见 _measure 的校验），攒够几帧取中位数定案；
#      定案后每 GRID_CHECK_EVERY 帧复测一次做自检，只有连续几次都和记下的框位不一致（说明记错了
#      或者改了 UI 缩放）才改，平时一律用记下的位置。
_GRID_CHECK_EVERY = 12         # 每 N 帧复测一次（自检漂移；12 帧约省掉 2/3 的周期性自相关尖峰）
_GRID_FRAMES = 3               # 攒够几帧"像真商店"的测量才定案
_GRID_VOTES = 3                # 连续几次复测都和记下的不一致 -> 认为记错了，改成新的
_GRID_KEEP = 8                 # 最近保留几次测量
_STATE = {}                    # (W, H) -> {"grid", "cand", "votes", "age"}


def _state_for(W, H):
    st = _STATE.get((W, H))
    if st is None:
        st = {"grid": None, "cand": [], "votes": 0, "age": 0}
        _STATE[(W, H)] = st
    return st


def forget_grid(W=None, H=None):
    """丢掉学到的框位（换了设备 / 改了 UI 缩放 / 学歪了 都能靠它重来）。"""
    if W is None:
        _STATE.clear()
    else:
        _STATE.pop((W, H), None)


def _gen_lefts(phase, pitch, W):
    """由相位直接生成所有候选左边界（纯算术，微秒级）。"""
    if phase is None:
        return []
    n = int(W / pitch) + 2
    out = []
    for k in range(-1, n):
        x = phase + k * pitch
        if 0.06 * W <= x <= 0.97 * W - CARD_W_RATIO * pitch:
            out.append(x)
    return out


def _measure(dx, W, H):
    """量一次候选框位；顺便判断这一帧像不像真商店（不像就返回 None，不参与学习）。

    判据：卡间距落在实测区间内，且至少 3 格左右两条竖边都够强（空槽位/LEVEL/收起 达不到）。
    这样"没开商店时的画面""棋盘在动的画面"都不会把框位带歪。
    """
    pitch = _card_pitch(dx, W)
    if not (PITCH_MIN_R * W <= pitch <= PITCH_MAX_R * W):
        return None
    if not (GRID_PITCH_LO * W <= pitch <= GRID_PITCH_HI * W):
        return None            # 实测只有 0.1139 / 0.1265 / 0.1266 三档，离得远的不是商店
    lefts = _grid_lefts(dx, pitch, W)
    if not lefts:
        return None
    med = float(np.median(dx)) + 1e-6
    w = CARD_W_RATIO * pitch
    strong = 0
    for xl in lefts:
        li, ri = int(round(xl)), int(round(xl + w))
        if 0 <= li < len(dx) and 0 <= ri < len(dx):
            if (float(dx[li]) + float(dx[ri])) / 2.0 / med >= PHANTOM_SCORE_TH:
                strong += 1
    if strong < 3:
        return None            # 至少 3 格左右两侧都有真卡那种强度的竖边，才算"这是商店"
    cand = {"pitch": float(pitch), "phase": float(min(lefts) % pitch)}
    # 再验一道：这个候选框位必须真的铺出 ≥2 个槽位（防止动画帧把卡间距量成别的值）
    probe = dict(cand)
    probe["y0"], probe["y1"] = _card_band(probe["pitch"], H)
    if len(_cells_from_grid(probe, dx, W)) < 2:
        return None
    return cand


def _grid_from(cands, H):
    """几次测量取中位数定案。相位是"对间距取模"的，先用圆周均值选参考点再取中位，防止首帧离群值锁死。"""
    pitch = float(np.median([c["pitch"] for c in cands]))
    angles = [2.0 * np.pi * (c["phase"] / pitch) for c in cands]
    p0 = (float(np.arctan2(np.mean(np.sin(angles)), np.mean(np.cos(angles)))) / (2.0 * np.pi) * pitch) % pitch
    ds = [((c["phase"] - p0 + pitch / 2.0) % pitch) - pitch / 2.0 for c in cands]
    phase = float((p0 + float(np.median(ds))) % pitch)
    y0, y1 = _card_band(pitch, H)
    return {"pitch": pitch, "phase": phase, "y0": y0, "y1": y1}


def _differs(m, g):
    """这次测到的框位和记下的是不是明显不一样。"""
    dp = abs(m["pitch"] - g["pitch"]) / g["pitch"]
    dph = abs((((m["phase"] - g["phase"] + g["pitch"] / 2.0) % g["pitch"]) - g["pitch"] / 2.0)) / g["pitch"]
    return dp > 0.02 or dph > 0.05


def _cells_from_grid(grid, dx, W):
    """把记下的网格铺成槽位：位置完全按网格算（不再逐帧微调），只用竖边强度筛掉空槽/假槽。"""
    pitch = grid["pitch"]
    med = float(np.median(dx)) + 1e-6
    w = CARD_W_RATIO * pitch
    out = []
    for xl in _gen_lefts(grid["phase"], pitch, W):
        li = int(round(xl))
        ri = int(round(xl + w))
        if li < 0 or ri > len(dx) - 1:
            continue
        # 和以前一样用「左右两条边都要有」的平均强度：空槽位（那格没卡）只有一条边，分很低
        score = (float(dx[li]) + float(dx[ri])) / 2.0 / med
        if score < MIN_SLOT_SCORE:
            continue
        out.append({"x0": li, "x1": ri, "score": round(score, 2)})
    return out


def detect_slots(img, banner_y=None):
    """量当前帧商店卡槽的位置（像素坐标）。

    返回 {"pitch": 卡间距, "y0"/"y1": 卡牌上下边,
          "slots": [{"x0", "x1", "score"}, ...]，slots 从左到右}。
    第一次见这个分辨率时攒几帧"像真商店"的测量定案，之后每帧直接用记下的框位。
    """
    H, W = img.shape[:2]
    y0s, y1s = int(STRIP_Y0 * H), int(STRIP_Y1 * H)
    if (y1s - y0s) < 8 or W < 64:
        return {"pitch": DEFAULT_PITCH_R * W, "y0": int(H * 0.74), "y1": max(1, H - 1), "slots": []}
    band = cv2.cvtColor(img[y0s:y1s], cv2.COLOR_BGR2GRAY)
    # uint8 absdiff 与 float32 abs(diff) 数值完全一致（max_diff=0.0），但实测 3.13ms -> 0.72ms
    dx = _smooth(cv2.absdiff(band[:, 1:], band[:, :-1]).mean(axis=0, dtype=np.float32), 3)

    st = _state_for(W, H)
    st["age"] += 1
    grid = st["grid"]
    m = None
    if grid is None or st["age"] % _GRID_CHECK_EVERY == 0:
        m = _measure(dx, W, H)
        if m is not None:
            st["cand"].append(m)
            st["cand"] = st["cand"][-_GRID_KEEP:]
            if grid is None:
                if len(st["cand"]) >= _GRID_FRAMES:
                    grid = _grid_from(st["cand"][-_GRID_FRAMES:], H)
                    st["grid"] = grid
            elif _differs(m, grid):
                st["votes"] += 1
                if st["votes"] >= _GRID_VOTES:
                    # 连续几次都对不上：多半是记错了 / 改了游戏 UI 缩放，改成新测到的
                    grid = _grid_from(st["cand"][-_GRID_VOTES:], H)
                    st["grid"] = grid
                    st["votes"] = 0
            else:
                st["votes"] = 0
    if grid is None:
        # 还没定案：只在当前帧确实量到候选时才临时出框，不拿旧帧残留顶数
        if m is None:
            return {"pitch": round(DEFAULT_PITCH_R * W, 2), "y0": int(H * 0.74), "y1": H - 1, "slots": []}
        grid = _grid_from([m], H)

    slots = _cells_from_grid(grid, dx, W)
    # 上下边一律用"学一次"记下的值：
    # 以前还会拿 OCR 名字横幅的中心来校正，但横幅里混着"升级/收起/阵营"这些文字，
    # 一平均就把卡顶拉低十几像素（实测 814 → 833），用户看到的就是"框变矮了"。
    return {"pitch": round(float(grid["pitch"]), 2), "y0": grid["y0"], "y1": grid["y1"],
            "slots": slots}


# ---- 在整屏截图里找「卡牌行」 ----------------------------------------------
# 上面 detect_slots 的前提是「整张图就是游戏画面」，所以卡牌行固定在 STRIP_Y0~STRIP_Y1 那一条里。
# 窗口化玩（MuMu 窗口外面还套着微信/浏览器）时整屏截图一进来这个前提就不成立：卡牌行可能落在
# 屏幕任何位置，而且只占宽度的一部分。find_card_row 干的就是先在全图里把这一排卡找出来，
# 再把坐标交给 detect_slots / 裁给 OCR。思路全复用上面的那套（自相关求间距 + 梳状求相位族），
# 只把「固定的行带」换成「滑窗」：
#   1. 先缩一半（1920x1080 -> 960x540），后面全在半图上算，最后坐标乘回去——25ms 的预算主要花在这；
#   2. 用「每行竖边能量的峰」挑几个行候选（窗口高 0.15H，比一张卡矮，保证窗口落在卡内）；
#   3. 窗口内对每个候选卡间距 p 折叠梳状：位置 i 的分数 = min(左边竖边, 右边界区最强竖边)，
#      按 i mod p 折叠累加再平均 -> 一趟拿到「所有相位下每格的平均竖边强度」，取最强相位；
#   4. 右边界给成区间（0.85p~0.97p）而不是写死 CARD_W_RATIO：卡宽/卡间距并非常量，
#      PC 全屏实测 0.932、MuMu 窗口实测 0.89（卡间留了 20px 空隙），写死就会把右边扫到空隙里；
#   5. 竖向校验：卡的左右边是通高的（竖边连续高度 ≈ 1.0 倍卡高），棋盘格子/窗口边框远不到，
#      实测卡 0.95~1.0、棋盘 0.05~0.25——「棋盘也有一堆竖边」全靠这一条挡；
#   6. conf 由竖边强度、竖边连续比例、竖向高度吻合度合成，不到 0.5 就返回 None，不乱指。
ROW_PITCH_LO_FAST = 0.088           # 常规档：整屏游戏 219/1920 = 0.114、MuMu 窗口 180/1920 = 0.094
ROW_PITCH_LO, ROW_PITCH_HI = 0.045, 0.140   # 卡间距搜索范围（相对图宽）。比 GRID_PITCH_LO/HI 宽：
# 整屏里卡牌行只占一部分宽度，MuMu 窗口实测 180/1920 = 0.094，落在 GRID_PITCH 区间外面。
# 下探到 0.045（1920 宽时 86px）是为了「模拟器窗口开得很小」：0.62 倍的窗口卡间距
# 只有 136/1920 = 0.071，原来的 0.088 下限直接搜不到。再小就没有识别意义了。
ROW_PITCH_MIN_PX = 24               # 缩半之后的最小间距（像素），防止小图上扫出纯噪声的间距
ROW_BAND_FRAC = 0.15                # 滑窗高度 / 图高
ROW_BAND_N = 4                      # 常规：只看最强的那几条横带（每条一次折叠梳状，~1ms）
ROW_RETRY_MIN_CONF = 0.60           # 兜底搜索的门槛：放宽搜索范围不等于降低标准
ROW_BAND_N_WIDE = 10                # 一条都没找到时再看这么多条：商店上方是战场/大地图时，
                                    # 卡牌行的竖边总量会被背景压出前 4 名（实测 230 行比它强），
                                    # 但它的"折叠梳状"得分反而最高（7.8 vs 背景 1.4~2.8）。
ROW_ZONE_LO, ROW_ZONE_HI = 0.85, 0.97   # 卡右边界容许区间（卡宽 / 卡间距）
ROW_CELL_SCORE = 2.0                # 认成「这一格是实打实的卡」的竖边强度（和 slots 的 score 同量纲）。
# 实测真卡 6.4~16，「升级 / LEVEL」面板只有 0.1~0.25 —— 那块面板宽 0.73×卡间距、根本不在卡间距网格上，
# 只有右边一根边（detect_slots 之所以把它算成一格，是因为它的分数用的是 (左+右)/2，右半边是下一张卡的亮边）。
# 门槛只用来定「哪一段算这一行」：首尾两格必须 >= 2.0，中间夹着的（变暗的占位卡，实测 0.25）一律保留。
ROW_MIN_CELLS = 4                   # 至少这么多格才认（商店一行 4~6 格）
ROW_MAX_CELLS = 7                   # 最多这么多格才认（6 张卡最多带 1 个边角假格；战斗底部 8~13 格待部署干员栏直接挡掉，避免 10 格 OCR 卡顿 1 秒）
ROW_HEIGHT_LO = 0.55                # 竖边连续高度 / 卡高 的下限（挡棋盘/窗口边框）；
# 上限方向不设硬门槛，靠 conf 里的「差多少给多少」，太高的那段（1.9 倍卡高）自动掉到 0
ROW_MIN_CONF = 0.5                  # 低于这个就当「这不是商店」直接返回 None
ROW_EARLY_CONF = 0.7                # 一个行带已经这么把握就不再试别的行带（负样本最高只到 0.45），省一半时间


def _row_gray(img, scale=2):
    """缩一半取灰度（图本身不大就不缩）。返回 (uint8 灰度, scale)。

    全程留在 uint8：1920x1080 转 float32 就是 500k 个元素、白花 1.5ms，
    而这里只用到「差值的平均值」和「最大值」，uint8 的量化误差落在 %1 级别的量纲里无所谓。
    """
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    H, W = g.shape[:2]
    if scale > 1 and W >= 960 and H >= 540:
        return cv2.resize(g, (W // scale, H // scale), interpolation=cv2.INTER_AREA), scale
    return g, 1


_KERNELS = {}


def _max_fwd(a, taps):
    """前向滑窗最大值：out[i] = max(a[i : i+taps])。"""
    t = max(1, int(taps))
    k = _KERNELS.get(t)
    if k is None:
        k = _KERNELS[t] = np.ones((1, t), np.float32)
    return cv2.dilate(np.ascontiguousarray(a, dtype=np.float32).reshape(1, -1), k,
                      anchor=(0, 0)).ravel()


def _row_zone(dxn, p):
    """间距 p 下的「右边界区最强竖边」剖面。返回 (mx, al, wn)；图太窄则 mx 为 None。"""
    n = dxn.shape[0]
    al = int(round(ROW_ZONE_LO * p))
    wn = max(3, int(round((ROW_ZONE_HI - ROW_ZONE_LO) * p)))
    if n - al - wn < 8:
        return None, 0, 0
    return _max_fwd(dxn, wn), al, wn


def _row_fold(dxn, mx, al, wn, p):
    """折叠梳状：返回 (每格平均竖边强度, 最强相位)。

    把「每格分数」按 i mod p 折起来求和 —— 其实就是 reshape 成 (格数, p) 再按列求和，
    比 np.bincount 快一倍多，而且每个相位格的格数完全一样，不用再除计数。
    """
    hi = dxn.shape[0] - al - wn
    nk = hi // p
    if nk < 3:
        return -1.0, 0
    s = np.minimum(dxn[:nk * p], mx[al:al + nk * p])
    tot = s.reshape(nk, p).sum(axis=0)
    o = int(np.argmax(tot))
    return float(tot[o]) / nk, o


def _row_scan_band(dxn, lo_ratio=None, hi_ratio=None):
    """一个行带内找最优 (每格平均竖边强度, 卡间距, 相位)。

    间距必须**逐个整数**扫：这个评分对间距极其敏感（实测 PC 全屏 216→3.06、218→5.62、
    222→3.01），隔一个跳着扫就会从尖峰旁边漏过去。单次折叠已经压到 8us 级，全扫也就 1ms。
    lo_ratio/hi_ratio：卡间距区间（相对图宽），不传就用默认区间。
    """
    W2 = dxn.shape[0]
    plo = max(int((ROW_PITCH_LO if lo_ratio is None else lo_ratio) * W2), ROW_PITCH_MIN_PX)
    phi = int((ROW_PITCH_HI if hi_ratio is None else hi_ratio) * W2)
    if phi - plo < 6:
        return None
    best = None
    # wn 在 50 个候选间距里只取 ~7 个离散值，按 wn 缓存 dilate 结果（结果逐比特一致，少调 7 倍）
    mx_cache = {}
    for p in range(plo, phi + 1):
        al = int(round(ROW_ZONE_LO * p))
        wn = max(3, int(round((ROW_ZONE_HI - ROW_ZONE_LO) * p)))
        if W2 - al - wn < 8:
            continue
        mx = mx_cache.get(wn)
        if mx is None:
            mx = mx_cache[wn] = _max_fwd(dxn, wn)
        sc, o = _row_fold(dxn, mx, al, wn, p)
        if best is None or sc > best[0]:
            best = (sc, p, o)
    return best


def _row_cells_at(dxn, mx, al, wn, p, l0, snap=3):
    """以 l0 为锚按间距 p 铺出整行的 (左边, 竖边分数)。

    每一格再在 ±snap 内做一次局部对齐：卡左边是一条 2~4px 的亮线，整族相位差 2~3px 时
    细边（比如「升级」面板那圈框）就被扫空了，分数会掉到 0.1 —— 局部对齐才量得准。
    右边界取 0.85p~0.97p 区间最强的那根；最右贴到 0.97W 的那格（「收起」按钮）不算卡。
    """
    n = dxn.shape[0]
    hi = n - al - wn
    if hi < 8:
        return []
    lim = 0.97 * n - CARD_W_RATIO * p
    out = []
    for k in range(int(np.ceil((0.0 - l0) / p)), int(np.floor((lim - l0) / p)) + 1):
        li = int(round(l0 + k * p))
        if li < 0 or li > hi - 1:
            continue
        a = max(0, li - int(snap))
        b = min(n - 1, li + int(snap))
        j = a + int(np.argmax(dxn[a:b + 1]))
        rj = j + al
        ss = float(min(dxn[j], mx[rj])) if rj < n else float(dxn[j])
        out.append((float(j), ss))
    return out


def _row_fit(dxn, mx, al, wn, p0, off0):
    """以最强的一格为锚，交替微调左边位置（±4）和间距（±2，0.5 步），各两轮。

    卡间距不是整数：差 0.5px 一路累积到第 5 格就是 2.5px，整族的左边界会一起偏
    （实测 PC 全屏只按整数间距铺，5 张卡会整体差 5px）。
    先相位后间距、各两轮（4 次爬山）比「间距 x 相位」全交叉快 6 倍，结果一样。
    """
    n = dxn.shape[0]
    cells = _row_cells_at(dxn, mx, al, wn, float(p0), float(off0))
    if not cells:
        return float(p0), float(off0)
    anchor = max(cells, key=lambda c: c[1])[0]
    hi_max = n - al - wn - 1
    # 转成 python list：下面一次要评 40 多组、每组取十来个值，list 取值比 log 层 numpy 标量快一个数量级
    dl = dxn.tolist()
    ml = mx.tolist()
    lim_hi = 0.97 * n

    def eval_at(p, l0):
        """这组 (间距, 相位) 下每格竖边强度的平均值。"""
        lim = lim_hi - CARD_W_RATIO * p
        x = l0 % p                      # 退到第一个 >= 0 的格子（相位对间距取模）
        tot = 0.0
        cnt = 0
        while x <= lim:
            j = int(x + 0.5)
            if j <= hi_max:
                v = dl[j]
                r = ml[j + al]
                tot += v if v < r else r
                cnt += 1
            x += p
        return tot / cnt if cnt >= 3 else -1.0

    best = (eval_at(float(p0), anchor), float(p0), anchor)
    # 先调相位（±4），再调间距（±2，0.5 步），交替两轮——先快照 l_base 防止原地改 best[2] 跳过 anchor
    for _ in range(2):
        l_base = best[2]
        for d in range(-4, 5):
            sc = eval_at(best[1], l_base + d)
            if sc > best[0]:
                best = (sc, best[1], l_base + d)
        p_base = best[1]
        for dp in np.arange(-2.0, 2.0001, 0.5):
            p = p_base + float(dp)
            if p < 8:
                continue
            sc = eval_at(p, best[2])
            if sc > best[0]:
                best = (sc, p, best[2])
    return best[1], best[2]


def _refit_pitch(strong, p):
    """用「强格实测左边」反推更准的卡间距（跨度 / 格数），偏太多就不要。

    _row_fit 的爬山只有「相位 ±4、间距 ±2」各两轮，锚点本身略偏时它会停在
    「头几格对齐、尾格越走越歪」的解上，实测 PC 全屏拟合出 216（真值 218.5，−1.1%）、
    214（真值 219，−2.3%）。间距小 1~2% 到第 5 格就累积 10~20px，那一格的竖边被扫空：
      · 5 格商店 → row 只报 4 格 → clamp_to_row 用它的右边界把第 5 张真卡切掉；
      · 4 格商店 → 强格数 3 < ROW_MIN_CELLS(4) → 整行被判「不是商店」→ 一个框都不出。
    强格位置是量出来的，用「首尾跨度 ÷ 格数」反推间距没有累积误差。
    """
    xs = sorted(float(x) for x, s in strong)
    if len(xs) < 3:
        return None
    # 相邻差取中位数（不能拿首尾跨度：尾格早被偏小的间距拖歪了，跨度里带着累积误差）。
    # 中间漏一格时差会变成 2p/3p，按 p 折回去；折不回去的（混进假格）直接丢掉。
    steps = []
    for v in np.diff(xs):
        k = max(1, int(round(v / max(p, 1.0))))
        if k <= 3:
            steps.append(v / float(k))
    if len(steps) < 2:
        return None
    p2 = float(np.median(steps))
    if not (0.5 * p < p2 < 1.5 * p) or abs(p2 - p) / p > 0.06:
        return None                     # 差得太多：多半混进了假格，别乱改
    return p2


def _row_y_span(dxr, lefts, al, wn):
    """卡牌行的上下边：沿着找到的那几格看竖边「从哪一行到哪一行是连续的」。

    卡的左右边界是通高的，棋盘格子只有一格高、窗口边框常常只有一条线，这一条很吃得开。
    返回 (首行, 末行, 每行强度剖面) 或 None。
    """
    n_rows = dxr.shape[0]
    L = np.array([int(round(x)) for x in lefts])
    L = L[(L >= 0) & (L < dxr.shape[1])]
    if L.size == 0:
        return None
    per = np.empty((L.size, n_rows), np.float32)
    for j in range(L.size):
        # 每行也带 ±2px 容差：整族相位和单行的真实边界差 1~2px 是常态（卡的亮边有 3~4px 宽）
        a = max(0, int(L[j]) - 2)
        segL = dxr[:, a:int(L[j]) + 3]
        segR = dxr[:, int(L[j]) + al:int(L[j]) + al + wn]
        if segL.shape[1] == 0 or segR.shape[1] == 0:
            per[j] = 0.0
            continue
        per[j] = np.minimum(segL.max(axis=1), segR.max(axis=1))
    e = per.mean(axis=0)
    e = np.convolve(e, np.ones(5, np.float32) / 5.0, mode="same")
    peak = float(e.max())
    if peak <= 1e-6:
        return None
    # 阈值取峰值的 1/5：卡顶那道横边会让峰值比卡身高一倍，用 1/2 会把整段卡身截掉
    thr = max(0.2 * peak, 2.0)
    c = int(np.argmax(e))
    a = c
    while a > 0 and e[a - 1] > thr:
        a -= 1
    b = c
    while b < n_rows - 1 and e[b + 1] > thr:
        b += 1
    return a, b, e


def find_card_row(img, min_conf=None, fallback_conf=None, fallback_pitch=None,
                  fallback_y0=None, hint_y=None):
    """在整屏截图里找商店那一排卡牌。找到返回 dict，不像商店就返回 None。

    返回 {"x0","x1","y0","y1","pitch","slots":[{"x0","x1","score"}],"conf"}
      x0/x1 = 卡牌行左右边界（整张卡，含左右竖边），y0/y1 = 卡牌行上下边界，
      pitch = 卡间距，slots 从左到右，score 是竖边强度（除以该行带竖边中位数，和 MIN_SLOT_SCORE 同一口径）。
      y0/y1 按 pitch 定：卡高 = CARD_H_RATIO * pitch，y1 落地在卡片底边。
    fallback_conf / fallback_pitch / fallback_y0：若常规阈值未过但找到一个卡间距（±15%）与纵坐标
      （±0.35 卡高）均贴近最近已确认真商店的候选，在同一次扫描里放行，避免战场上方假行混入。
    hint_y：最近已确认真商店的纵坐标中心（物理像素），优先单带极速复核，命中高置信直接返回。

    不依赖窗口位置/比例：先在整屏上滑窗找哪一条横带里存在「通高、等距、左右成对」的竖边族。
    """
    H, W = img.shape[:2]
    if W < 320 or H < 200:
        return None
    g, sc = _row_gray(img)
    H2, W2 = g.shape[:2]
    dxr = cv2.absdiff(g[:, 1:], g[:, :-1])          # uint8 竖边强度
    # 抽样求「典型竖边强度」：全量 np.median 要 6ms，隔 4 抽 1 只要 0.3ms，量级一样
    gmed = float(np.median(dxr[::4, ::4])) + 1e-6
    # 竖边"够不够真"的掩码：只用来算竖边连续比例，绝对阈值就够（和行带中位数无关，窗口边框骗不了）
    cont = dxr > max(3.0 * gmed, 6.0)
    band_h = max(12, int(ROW_BAND_FRAC * H2))
    k_sm = max(3, band_h // 3)
    row_e = np.convolve(dxr.mean(axis=1, dtype=np.float32), np.ones(k_sm, np.float32) / k_sm, mode="same")
    order = np.argsort(row_e)[::-1]
    # 先把宽的候选表算出来（纯索引运算，不碰图像，几乎不花时间）；
    # 常规路径只用前 ROW_BAND_N 条，失败了才用整张表。
    centers_all = []
    for y in order:
        if all(abs(int(y) - c) > band_h // 2 for c in centers_all):
            centers_all.append(int(y))
        if len(centers_all) >= ROW_BAND_N_WIDE:
            break

    # 第一遍：每个行候选只做「折叠梳状找间距/相位」（约 1ms/个），按强弱排序
    # 每条横带的纵向梯度剖面与横带扫描结果跨档复用，避免窄档前 4 带和宽档区间被重复算两遍
    dxn_cache = {}
    scan_cache = {}
    eval_seen = {}

    def _band_dxn(ya, yb):
        key = (ya, yb)
        v = dxn_cache.get(key)
        if v is None:
            v = np.convolve(dxr[ya:yb].mean(axis=0, dtype=np.float32),
                            np.ones(3, np.float32) / 3.0, mode="same")
            v = v / (float(np.median(v)) + 1e-6)
            dxn_cache[key] = v
        return v

    def _locate(lo_ratio, n_bands=None, hi_ratio=None, custom_centers=None):
        """在一个卡间距区间里找这一行；找不到或不够可信返回 None。

        为什么要分两档区间：整屏游戏和常规窗口的卡间距都在 0.088~0.140（相对图宽），
        常规档覆盖全部 ROW_BAND_N_WIDE 条横带按折叠梳状分排序，避免碎边密集的雪原战场/冻结按钮
        靠 row_e 排在前面把底部真商店挤出搜索范围；只有「模拟器窗口缩到 0.6 倍以下」时卡间距才窄到
        0.045~0.088，常规档搜不到时才补扫低间距段（不再重扫常规档区间）。
        """
        hi_r = ROW_PITCH_HI if hi_ratio is None else hi_ratio
        band_centers = custom_centers if custom_centers is not None else centers_all[:n_bands or ROW_BAND_N]
        scanned = []
        for cy in band_centers:
            yb = min(H2, cy + band_h // 2)
            ya = max(0, yb - band_h)
            dxn = _band_dxn(ya, yb)
            skey = (ya, yb, lo_ratio, hi_r)
            picked = scan_cache.get(skey)
            if picked is None and skey not in scan_cache:
                picked = scan_cache[skey] = _row_scan_band(dxn, lo_ratio, hi_r)
            if picked is not None:
                scanned.append((picked[0], ya, yb, dxn, picked[1], picked[2]))
        if not scanned:
            return None
        scanned.sort(key=lambda t: -t[0])

        best = None
        plo_px = max(int(lo_ratio * W2), ROW_PITCH_MIN_PX)

        def _pick_contiguous_run(strong_list, cells_list, p_val):
            """把强格按间隔 <= 2.2*p 切成连续段，取最强的合法段（4~7 格），防小窗口混进远端桌面杂边拉超上限，同时挡掉连续 ≥8 格的战斗部署栏。"""
            if len(strong_list) < ROW_MIN_CELLS:
                return None, None
            runs = [[strong_list[0]]]
            for item in strong_list[1:]:
                if item[0] - runs[-1][-1][0] <= 2.2 * p_val:
                    runs[-1].append(item)
                else:
                    runs.append([item])
            best_pair = None
            best_sum = -1.0
            for run in runs:
                if len(run) < ROW_MIN_CELLS:
                    continue
                x_lo_, x_hi_ = run[0][0], run[-1][0]
                row_c = [(x, s) for x, s in cells_list if x_lo_ - 0.5 <= x <= x_hi_ + 0.5]
                if not (ROW_MIN_CELLS <= len(row_c) <= ROW_MAX_CELLS):
                    continue
                tot_s = sum(s for _x, s in run)
                if tot_s > best_sum:
                    best_sum = tot_s
                    best_pair = (run, row_c)
            return best_pair if best_pair is not None else (None, None)

        def _eval_candidate(p, l0):
            """给一组 (间距, 相位) 把这一族竖边评一遍，成了返回完整结果，不成返回 None。

            ya/yb/dxn 是外层循环变量（同一个行带），闭包里直接用。
            """
            mx_, al_, wn_ = _row_zone(dxn, p)
            if mx_ is None:
                return None
            cells_ = _row_cells_at(dxn, mx_, al_, wn_, p, l0)
            strong_ = [(x, s) for x, s in cells_ if s >= ROW_CELL_SCORE]
            # 拟合出的间距常系统性偏小 1~2%，尾格会被扫空（见 _refit_pitch 的注释）。
            # 拿强格实测位置反推一次间距再重铺：这一步让 4 格商店不再被整行拒掉。
            p2 = _refit_pitch(strong_, p)
            if p2 is not None:
                z2 = _row_zone(dxn, p2)
                if z2[0] is not None:
                    cells2 = _row_cells_at(dxn, z2[0], z2[1], z2[2], p2, strong_[0][0] - p2)
                    strong2 = [(x, s) for x, s in cells2 if s >= ROW_CELL_SCORE]
                    run1_ok = _pick_contiguous_run(strong_, cells_, p)[0] is not None
                    run2_ok = _pick_contiguous_run(strong2, cells2, p2)[0] is not None
                    # 只在重铺"确实更好且不破坏合法格数上限"时才采纳，保证严格单调
                    if run2_ok and (not run1_ok or len(strong2) > len(strong_) or (
                            len(strong2) == len(strong_) and len(strong2) > 1
                            and float(np.mean([s for _x, s in strong2]))
                            > float(np.mean([s for _x, s in strong_])) + 0.15)):
                        p, cells_, strong_ = p2, cells2, strong2
                        mx_, al_, wn_ = z2
            strong_, row_ = _pick_contiguous_run(strong_, cells_, p)
            if strong_ is None:
                return None
            contp = np.convolve(cont[ya:yb].mean(axis=0, dtype=np.float32),
                                np.ones(3, np.float32) / 3.0, mode="same")
            cvals = []
            for x, _s in strong_:
                li = int(round(x))
                cvals.append(float(min(contp[max(0, li - 1):li + 2].max(),
                                        contp[li + al_:li + al_ + wn_].max())))
            ys = _row_y_span(dxr, [x for x, _s in strong_], al_, wn_)
            if ys is None:
                return None
            e = ys[2]
            # 这一段竖边必须是一条"带"：带内强、带外（上下）明显掉下去。
            # 棋盘格子也有等距竖边，但它的格子是铺满整屏的，带外一样强——实测卡牌行 2.2~5.6、棋盘 0.8~1.3。
            q_in = float(e[ys[0]:ys[1] + 1].mean())
            q_out = np.concatenate([e[:max(0, ys[0] - 3)], e[min(e.size, ys[1] + 4):]])
            q_band = q_in / max(float(q_out.max()) if q_out.size else 0.0, 1.0)
            ya_px, yb_px = ys[0] * sc, ys[1] * sc
            height = CARD_H_RATIO * p * sc
            if height <= 1:
                return None
            ratio = (yb_px - ya_px + sc) / height
            if ratio < ROW_HEIGHT_LO:
                return None         # 竖边只有一小截：棋盘格子 / 窗口边框，不是卡
            s_score = float(np.clip((float(np.mean([s for _x, s in strong_])) - 1.0) / 6.0, 0.0, 1.0))
            c_score = float(np.clip((float(np.mean(cvals)) - 0.45) / 0.45, 0.0, 1.0))
            q_score = float(np.clip((q_band - 1.2) / 2.0, 0.0, 1.0))
            # 竖向高度要"恰好一张卡"：太矮是格子/边框，太高说明这段竖边根本不是卡（实测棋盘左边那块
            # 竖边连续 1.9 倍卡高 -> 被这一项压到 0）
            r_score = float(np.clip(1.0 - abs(ratio - 1.0) / 0.45, 0.0, 1.0))
            # 竖边强度 30% + 竖边连续比例 25% + 「像不像一条带」25% + 竖向高度吻合 20%
            # 权重是按三张真图 + 棋盘/噪声/桌面裁剪三类负样本实测分的：真图 0.72~0.99，负样本 <= 0.45
            conf = 0.30 * s_score + 0.25 * c_score + 0.25 * q_score + 0.20 * r_score
            if ys[1] >= H2 - 1:
                # 这一排卡顶到截图底边（最常见的「卡牌行贴屏幕底」）：按底边锚，卡高用 pitch 推
                y1 = H - 1
                y0 = int(round(y1 - height))
            else:
                center = (ya_px + yb_px + sc) / 2.0
                y0 = int(round(center - height / 2.0))
                y1 = int(round(y0 + height))
            y0 = int(np.clip(y0, 0, max(0, H - 2)))
            y1 = int(np.clip(y1, y0 + 1, H - 1))
            slots = [{"x0": int(round(x * sc)), "x1": int(round((x + CARD_W_RATIO * p) * sc)),
                      "score": round(float(s), 2)} for x, s in row_]
            return {"x0": slots[0]["x0"], "x1": slots[-1]["x1"], "y0": y0, "y1": y1,
                    "pitch": round(float(p * sc), 2), "slots": slots, "conf": round(float(conf), 2)}

        # 第二遍：细算最强的候选；仅按有效评估数限流（宽带重试最多评估全部 n_bands 条带，避免被前 3 条假峰饿死）
        valid_evals = 0
        total_evals = 0
        max_total = max(4, int(n_bands or ROW_BAND_N))
        for _sc0, ya, yb, dxn, p0, off0 in scanned:
            if best is not None and best["conf"] >= ROW_EARLY_CONF:
                break
            if valid_evals >= 3 or total_evals >= max_total:
                break
            ekey = (ya, yb, p0, off0, plo_px)
            if ekey in eval_seen:
                res = eval_seen[ekey]
            else:
                total_evals += 1
                mx, al, wn = _row_zone(dxn, p0)
                if mx is None:
                    eval_seen[ekey] = None
                    continue
                p, l0 = _row_fit(dxn, mx, al, wn, p0, off0)
                res = _eval_candidate(p, l0)
                if res is None or res["conf"] < th:
                    # 竖向校验不过或置信度偏低，最常见原因是折叠梳状锁到了 2p/3p 倍数解；退到 p/2、p/3 再评
                    for div in (2, 3):
                        q = p / float(div)
                        if q < plo_px:
                            continue
                        zq = _row_zone(dxn, q)
                        if zq[0] is None:
                            continue
                        qq, lq = _row_fit(dxn, zq[0], zq[1], zq[2], q, l0 % q)
                        res2 = _eval_candidate(qq, lq)
                        if res2 is not None and (res is None or res2["conf"] > res["conf"]):
                            res = res2
                            if res["conf"] >= th:
                                break
                eval_seen[ekey] = res
            if res is None:
                continue
            valid_evals += 1
            if best is not None and res["conf"] <= best["conf"]:
                continue
            best = res
        return best

    th = ROW_MIN_CONF if min_conf is None else float(min_conf)
    fb_c = float(fallback_conf) if (fallback_conf is not None and fallback_pitch is not None) else None
    fb_p = float(fallback_pitch) if fb_c is not None else None
    fb_y0 = float(fallback_y0) if (fb_c is not None and fallback_y0 is not None) else None
    best_fb = None

    def _track_fb(cand):
        nonlocal best_fb
        if (cand is not None and fb_c is not None and cand["conf"] >= fb_c
                and abs(cand["pitch"] - fb_p) <= 0.15 * fb_p):
            if fb_y0 is not None:
                ch = max(40.0, float(cand["y1"] - cand["y0"]))
                if abs(float(cand["y0"]) - fb_y0) > 0.35 * ch:
                    return
            if best_fb is None or cand["conf"] > best_fb["conf"]:
                best_fb = cand

    # 1. 极速稳态直达：若最近已确认真商店纵坐标，优先单带复核；命中高置信直接返回（~3-6ms，免受上方战场干扰）
    best = None
    if hint_y is not None:
        hcy = int(np.clip(round(float(hint_y) / float(sc)), band_h // 2, max(band_h // 2, H2 - 1)))
        if fb_p is not None and (fb_p / float(W)) < ROW_PITCH_LO_FAST * 1.05:
            h_lo, h_hi = ROW_PITCH_LO, ROW_PITCH_LO_FAST + 0.002
        else:
            h_lo, h_hi = ROW_PITCH_LO_FAST, ROW_PITCH_HI
        cand_h = _locate(h_lo, 1, h_hi, custom_centers=[hcy])
        _track_fb(cand_h)
        if cand_h is not None and cand_h["conf"] >= ROW_EARLY_CONF:
            return cand_h
        if cand_h is not None and cand_h["conf"] >= th:
            best = cand_h

    # 2. 快速路径先扫前 ROW_BAND_N 条横带；仅在达到 ROW_EARLY_CONF (0.70) 时才提前返回！
    #    若只拿到擦边分（如雪原战场「冻结」假行 0.54 < 0.70），必须继续补扫后 6 条横带（复用前 4 条缓存），
    #    让被碎边挤出前 4 名的底部真商店（0.71+）稳稳胜出，杜绝冻结假行抢跑引发高亮框闪烁。
    cand_fast = _locate(ROW_PITCH_LO_FAST, ROW_BAND_N, ROW_PITCH_HI)
    _track_fb(cand_fast)
    if cand_fast is not None and (best is None or cand_fast["conf"] > best["conf"]):
        best = cand_fast

    if best is None or best["conf"] < ROW_EARLY_CONF:
        cand_wide = _locate(ROW_PITCH_LO_FAST, ROW_BAND_N_WIDE, ROW_PITCH_HI)
        _track_fb(cand_wide)
        if cand_wide is not None and (best is None or cand_wide["conf"] > best["conf"]):
            best = cand_wide

    # 3. 常规窄间距档仍未过阈值时，补扫低间距段 0.045~0.090（救回 0.6 倍以下小窗口；维持 ROW_RETRY_MIN_CONF 挡负样本）
    if best is None or best["conf"] < th:
        th_retry = max(th, ROW_RETRY_MIN_CONF)
        cand_lo = _locate(ROW_PITCH_LO, ROW_BAND_N_WIDE, ROW_PITCH_LO_FAST + 0.002)
        _track_fb(cand_lo)
        if cand_lo is not None and cand_lo["conf"] >= th_retry \
                and (best is None or cand_lo["conf"] > best["conf"]):
            best = cand_lo

    if best is not None and best["conf"] >= th:
        return best
    if best_fb is not None:
        return best_fb
    return None


# ---- 把 find_card_row 的结果接成普通 geo ------------------------------------
# find_card_row 报的 x0 是"竖直梯度最大"的那一列，比卡片框线最亮那列偏左 3~4px
# （差的正是框线自身的宽度）。画框/裁名字都要以框线为准，所以按卡间距补一点点。
# 实测 219px 间距补 3px 后与 gt_rects.json 记的 585/804/1023/1242/1461 对齐（误差 ≤1px）。
ROW_X_SNAP_R = 0.014


def row_disagrees(geo, row, H):
    """detect_slots 的结论和"整屏找到的那一行"对不上时，听行的。

    场景：窗口被拖动/缩放、带 48px 任务栏的最大化窗口或横向相位偏移后，detect_slots 还拿着
    贴底/旧相位假设。比较卡间距（4%）、纵向卡顶（相对卡高 8%，约 21px）与横向圆周相位（6%）。
    """
    slots = geo.get("slots") or []
    if not any(s["score"] >= PHANTOM_SCORE_TH for s in slots):
        return True
    p = float(row["pitch"])
    gp = float(geo.get("pitch") or p)
    if gp > 0 and abs(p - gp) > 0.04 * p:
        return True
    card_h = max(1.0, CARD_H_RATIO * p)
    if abs(int(row["y0"]) - int(geo.get("y0") or 0)) > max(18.0, 0.08 * card_h):
        return True
    row_x0 = float(row["x0"]) + ROW_X_SNAP_R * p
    geo_x0 = float(slots[0]["x0"])
    dph = abs(((geo_x0 - row_x0 + p / 2.0) % p) - p / 2.0) / max(p, 1.0)
    return dph > 0.06


def clamp_to_row(geo, row):
    """把 detect_slots 出的格子裁到"整屏找到的那一行"的横向范围内。

    为什么需要：detect_slots 的梳状会多出一格在真卡左边（那一格是背景，竖边强度 1.2~1.6，
    但因为右边吃到下一张卡的边，总分会勉强过 MIN_SLOT_SCORE）。留在里面有两个坏处：
    那一格偶尔会把背景上的字母读成"W"/"G"这种一两个字的真干员名，于是画出一个没有卡的框。
    反正整屏那一行的左右边界已经是可信的，超出范围的格子直接扔掉。
    """
    p = float(row["pitch"])
    lo = float(row["x0"]) - 0.30 * p
    hi = float(row["x1"]) + 0.30 * p
    slots = [s for s in (geo.get("slots") or [])
             if lo <= (s["x0"] + s["x1"]) / 2.0 <= hi]
    if len(slots) < 2 or len(slots) == len(geo.get("slots") or []):
        return geo
    out = dict(geo)
    out["slots"] = slots
    return out


def geo_from_row(row):
    """find_card_row 的结果 -> 和 detect_slots 同构的 geo（pitch / y0 / y1 / slots）。"""
    pitch = float(row["pitch"])
    dx = int(round(ROW_X_SNAP_R * pitch))
    slots = [{"x0": int(round(s["x0"])) + dx, "x1": int(round(s["x1"])) + dx,
              "score": float(s.get("score", 0.0))} for s in row.get("slots") or []]
    return {"pitch": pitch, "y0": int(round(row["y0"])), "y1": int(round(row["y1"])),
            "slots": slots}


# ---- 把自己画上去的高亮框从截屏里还原掉（仅旧系统未启用 WDA_EXCLUDEFROMCAPTURE 时回退使用）----
OVERLAY_ALPHA = {"op": 42.0 / 255.0, "wp": 42.0 / 255.0, "key": 56.0 / 255.0}
OVERLAY_BGR = {
    "op": np.array([138, 232, 0], np.float32),     # 追踪干员 RGB(0,232,138)
    "wp": np.array([255, 185, 0], np.float32),     # 追踪装备 RGB(0,185,255)
    "key": np.array([34, 179, 243], np.float32),   # 关键档位亮金 RGB(243,179,34)
}
OVERLAY_EDGE = 7                    # 描边 + 抗锯齿 + 圆角，边缘一圈向内补齐


def undo_overlay(img, marks):
    """把上一帧画的高亮框从画面里去掉（就地改 img，Worker 每帧都给它一个新副本）。

    marks: [(x0, y0, x1, y1, kind), ...]，像素坐标（截屏坐标系）。
    """
    if not marks:
        return img
    H, W = img.shape[:2]
    for x0, y0, x1, y1, kind in marks:
        k = kind if kind in OVERLAY_BGR else "op"
        col = OVERLAY_BGR[k]
        a = OVERLAY_ALPHA[k]
        x0, x1 = max(0, int(x0)), min(W, int(x1))
        y0, y1 = max(0, int(y0)), min(H, int(y1))
        if x1 - x0 < 3 * OVERLAY_EDGE or y1 - y0 < 3 * OVERLAY_EDGE:
            continue
        reg = img[y0:y1, x0:x1].astype(np.float32)
        base = (reg - col * a) / (1.0 - a)          # 反解半透明填充
        np.clip(base, 0.0, 255.0, out=base)
        r = base.astype(np.uint8)
        e = OVERLAY_EDGE
        r[:, :e] = r[:, e:e + 1]                    # 抹掉左/右/上/下描边（顺带覆盖四角）
        r[:, -e:] = r[:, -e - 1:-e]
        r[:e, :] = r[e:e + 1, :]
        r[-e:, :] = r[-e - 1:-e, :]
        img[y0:y1, x0:x1] = r
    return img


class Core:
    def __init__(self):
        self.data = load_data()
        self.ops = {o["name"]: o for o in sorted(self.data["ops"], key=lambda x: int(x.get("tier") or 0))}
        self.weapons = {w["name"]: w for w in sorted(self.data["weapons"], key=lambda x: int(x.get("tier") or 0))}
        # 显示文本 -> 类型。只认真实干员名与装备名。
        # 注意：proto 是「原型代号」（Stormeye / Touch / Sharp / Pith / 预备干员-* …）。
        # 未拥有某非赠送 6★ 干员时，商店卡面会换成对应的占位原型；单独看 proto 无法区分原干员，
        # 但结合卡面上的羁绊集合（67/67 零冲突）即可唯一反推出原干员。
        self.display = {}
        for o in self.data["ops"]:
            self.display[o["name"]] = "op"
        for w in self.data["weapons"]:
            self.display[w["name"]] = "wp"
        self.vocab = list(self.display)
        # 盟约名集合：用于防误学/防误匹配，也用于占位卡羁绊反推
        self.pact_names = {p["name"] for p in self.data.get("pacts", []) if p.get("name")}
        # 排序键必须带上名字做次级键：只按 len 排的话，同长度盟约名的先后取决于 set 迭代顺序，
        # 而 str 的 hash 受 PYTHONHASHSEED 随机化 —— 同一张图「远见精准」这种多命中格
        # 会在不同进程里给出不同答案（"上次能认这次认不出"）。(-len, 名字) 完全确定。
        # _pacts_multi 与 _parse_stitched_pacts 的切分顺序都跟着这个列表走，口径一致。
        self._pacts_by_len = sorted(self.pact_names, key=lambda n: (-len(n), n))
        self._pacts_multi = [p for p in self._pacts_by_len if len(p) >= 2]
        # 原型代号反推索引：数据实测 67 个带 proto 的干员里 (proto, set(pacts)) 严格 67/67 一一对应
        self.proto_lower = {o["proto"].strip().lower() for o in self.data["ops"] if o.get("proto")}
        self._proto_norm_map = {}   # 规范化 proto（去空白/标点/小写） -> 原始 proto 名
        self._proto_ops = {}        # 原始 proto 名 -> [op_dict, ...]
        for o in self.data["ops"]:
            pr = (o.get("proto") or "").strip()
            if not pr:
                continue
            self._proto_norm_map[self._norm_proto(pr)] = pr
            self._proto_ops.setdefault(pr, []).append(o)
        self._proto_norms = list(self._proto_norm_map.keys())
        # Sharp 与 领主·Sharp 合并 15 人羁绊同样零冲突（兜底卡面省略前缀或 OCR 漏读「领主·」）
        self._sharp_family_ops = list(self._proto_ops.get("Sharp", [])) + list(self._proto_ops.get("领主·Sharp", []))
        # 预备干员-* 合并 11 人仅 1 组同羁绊（瑕光 T3 vs 耀骑士临光 T6），可借底条阶数色消歧
        self._reserve_ops = [o for pr, lst in self._proto_ops.items() if pr.startswith("预备干员") for o in lst]
        # 多格并行 OCR 时会同时有多条线程改修正表，_lock 保护内存字典，_io_lock 串行化落盘避免持内存锁 fsync
        self._lock = threading.RLock()
        self._io_lock = threading.Lock()
        self.fixes = {}             # OCR 错读 -> 真名（见 OCR_FIX_FILE）
        self._fix_dirty = 0
        # 修正表写盘失败过（目录只读 / 被安全软件锁住）：置真后由 planner 提示用户
        # 「本次学习不会保存」。不清零——这次会话里只要失败过一次，就该说出来。
        self._fix_write_failed = False
        self._load_fixes()
        self.last_mode = "ocr"      # ocr / none / weak（模板缓存已删；名字始终来自 OCR）
        self.last_geo = "detect"    # 框位来源：detect_slots（游戏全屏）还是 find_card_row（窗口化）
        self.last_dropped = 0       # 上一帧有几个 OCR 名字没匹配到任何干员/装备（被丢掉）
        self.last_drop_log = []     # 上一帧被丢弃槽位的原始 OCR 文本（仅新跑 OCR 的槽，避免静态兜底刷屏）
        self.last_proto_hits = 0    # 本帧通过「占位原型 + 羁绊」反推成功的干员数
        self.last_proto_log = []    # 本帧占位卡反推明细（如 "Pith(奥术+萨尔贡)->异客"），供 diag.log 排查
        # 逐格 OCR 结果缓存：slot idx -> (名字区指纹, 羁绊区指纹或None, 识别名, 置信度, 是否校验羁绊指纹, 占位日志或None)。
        # _cache_sig 变了（分辨率/格子数）就整排作废；force_ocr=True 也整排重认。
        self._slot_cache = {}
        self._cache_sig = None
        self.last_ocr_slots = 0     # 本帧真正跑了 OCR 的格子数（0 = 全部命中缓存；诊断/测速用）
        # 跨店卡名缓存：{粗量化指纹桶: [(名字区指纹, 卡名), ...]}，跨 "按 D 换整排商店" 依然有效
        self._name_cache = {}
        self.last_cache_hits = 0    # 本帧有多少格是靠跨店卡名缓存直接拿到名字的（诊断/测速用）
        self._name_cache_dirty = 0
        self.name_cache_loaded = 0  # 启动时从磁盘读回多少条（0 = 冷启动，要重新预热）
        try:
            self.name_cache_loaded = self._load_name_cache()
        except Exception:
            self.name_cache_loaded = 0

    def is_diy(self, name):
        """是否为自选编队 6★ 干员（非赛季预设干员，统一按五阶编队）。"""
        o = self.ops.get(name)
        return bool(o and o.get("diy"))

    _PROTO_STRIP_RE = re.compile(r"[\s\-·•._#!！,，：:]+")

    @classmethod
    def _norm_proto(cls, text):
        return cls._PROTO_STRIP_RE.sub("", str(text or "")).lower()

    def match_proto(self, text):
        """把 OCR 读出的名字匹配到规范原型代号（如 '预备干员近卫'→'预备干员-近卫'、'Shark'→'Sharp'）。

        不会抢占真实干员/装备名或已确认的误读修正；单独调用 match() 仍返回 None。
        """
        t = "".join(str(text or "").split())
        if not t or t in self.display or t in self.pact_names:
            return None
        if self.fixes.get(t) in self.display:
            return None
        n = self._norm_proto(t)
        if len(n) < 3:
            return None
        canon = self._proto_norm_map.get(n)
        if canon is not None:
            return canon
        # 截断成「预备干员」本身（丢了职业后缀）：落入通用预备干员池再按羁绊+阶数反推
        if n == "预备干员" or (len(n) <= 5 and difflib.SequenceMatcher(None, n, "预备干员").ratio() >= 0.75):
            return "预备干员"
        # 原型名尾部带 1~2 个杂字符（如 Stormeye1 / Mechanist# / 郁金香#）
        for pn, pr in self._proto_norm_map.items():
            if len(pn) >= 3 and n.startswith(pn) and len(n) - len(pn) <= 2:
                return pr
        m = difflib.get_close_matches(n, self._proto_norms, n=2, cutoff=0.65)
        if not m:
            return None
        r0 = difflib.SequenceMatcher(None, n, m[0]).ratio()
        # 英文原型要求 >=0.72（Shark/Sharp=0.80, Plth/Pith=0.75）；3字中文（郁金香）允许错1字（2/3=0.667）
        min_r = 0.65 if (len(m[0]) == 3 and not m[0].isascii()) else 0.72
        if r0 < min_r:
            return None
        r1 = difflib.SequenceMatcher(None, n, m[1]).ratio() if len(m) > 1 else 0.0
        if r1 == 0.0 or r0 - r1 >= 0.05:
            return self._proto_norm_map[m[0]]
        if all(self._proto_norm_map[x].startswith("预备干员") for x in m):
            return "预备干员"
        if all(self._proto_norm_map[x] in ("Sharp", "领主·Sharp") for x in m):
            return "Sharp"
        return None

    def match(self, text, cutoff=0.6):
        """OCR 文本 -> 数据里的名字。

        三级：①一模一样 ②difflib 近似（错/漏一个字）③**位置对齐**的逐字比对。
        ③是为「陨星」这种准备的：OCR 会把它读成「陽星」，difflib 的相似度只有 0.5（它只看
        "集合上像不像"，两个字的词错一个字就掉到 0.5，永远过不了阈值）。而按位置比：
        陽星 vs 陨星 同位置命中 1/2 = 0.5，陽星 vs 星源 同位置命中 0 → 唯一最优，可以放心收。
        为了防止把不认识的卡硬塞成某个干员，③还要求"最优明显领先次优"。
        """
        t = "".join(str(text or "").split())
        if not t:
            return None, 0
        if t in self.display:
            return t, 1.0
        if t in self.pact_names:
            return None, 0
        fix = self.fixes.get(t)
        if fix and fix in self.display:
            # 以前确认过的错读（陽星→陨星、至筒→至简 …）：直接给真名，不用再猜
            return fix, 1.0
        if t.lower() in self.proto_lower or self.match_proto(t):
            return None, 0
        m = difflib.get_close_matches(t, self.vocab, n=1, cutoff=cutoff)
        if m:
            return m[0], difflib.SequenceMatcher(None, t, m[0]).ratio()
        # ③ 位置对齐：同位置相同字符数 / 较长长度
        best, best_name, second = 0.0, None, 0.0
        lt = len(t)
        for name in self.vocab:
            ln = len(name)
            if abs(ln - lt) > 1:
                continue
            same = sum(1 for a, b in zip(t, name) if a == b)
            sc = same / float(max(lt, ln))
            if sc > best:
                second = best
                best, best_name = sc, name
            elif sc > second:
                second = sc
        if best_name is not None and best >= 0.5 and second <= best - 0.25:
            # 防止其他长词条的截断子串（如「谢拉格」截自「谢拉格不融冰」、「维式」截自「维式重锤」）被硬塞给无关短名
            if not any(nm != best_name and t in nm for nm in self.vocab):
                return best_name, round(best, 2)
        return None, 0

    def pool_display(self, op_names, weapon_names):
        pool = set()
        for n in op_names:
            o = self.ops.get(n)
            if not o:
                continue
            pool.add(o["name"])
        pool.update(weapon_names)
        return pool

    # ---- 干员装备上限、变形同构体转职映射与盟约统计 -------------------------
    TRANSFORM_ITEM = "变形同构体"
    TRANSFER_WEAPON_PACTS = {
        "灵巧涡轮手套": "灵巧",
        "不屈弹射器": "不屈",
        "卡西米尔竞技旗": "卡西米尔",
        "萨尔贡浓茶": "萨尔贡",
        "聚合急救箱": "聚合",
        "叙拉古正装": "叙拉古",
        "精准狙击镜": "精准",
        "炎国短刀": "炎",
        "迅捷作战粮": "迅捷",
        "阿戈尔重刃": "阿戈尔",
        "奥术法阵": "奥术",
        "突袭手雷": "突袭",
        "乌萨斯呼吸器": "乌萨斯",
        "伊比利亚骨刺刀": "伊比利亚",
        "莱塔尼亚小鼓": "莱塔尼亚",
        "谢拉格不融冰": "谢拉格",
        "坚守盾牌": "坚守",
    }

    @classmethod
    def max_equip_slots(cls, op_name):
        """干员可同时携带装备上限：除「暴躁铁皮」不限（返回 None）外，其余均为 2 件。"""
        if "暴躁铁皮" in str(op_name or ""):
            return None
        return 2

    @classmethod
    def transfer_pact_for_weapon(cls, weapon_name):
        """若该装备配合「变形同构体」可赋予盟约，返回对应盟约名；否则返回空串。"""
        w = str(weapon_name or "").strip()
        if not w:
            return ""
        if "维式重锤" in w:
            return "维多利亚"
        return cls.TRANSFER_WEAPON_PACTS.get(w, "")

    @classmethod
    def extra_pacts_for_op(cls, op_name, equips, base_pacts=None):
        """计算干员通过「变形同构体 + 特定转职装备」新获得的盟约（不含其原本已有的盟约）。"""
        eq = [str(x or "").strip() for x in (equips or ()) if x]
        if cls.TRANSFORM_ITEM not in eq:
            return []
        have = set(base_pacts or ())
        out = []
        for w in eq:
            if w == cls.TRANSFORM_ITEM:
                continue
            pact = cls.transfer_pact_for_weapon(w)
            if pact and pact not in have and pact not in out:
                out.append(pact)
        return out

    def compute_pacts(self, op_names, op_equips=None):
        counts = {}
        eq_map = op_equips if isinstance(op_equips, dict) else {}
        for n in dict.fromkeys(op_names):
            o = self.ops.get(n)
            if not o:
                continue
            eff = list(o["pacts"])
            extra = self.extra_pacts_for_op(n, eq_map.get(n), base_pacts=eff)
            if extra:
                eff.extend(extra)
            for p in dict.fromkeys(eff):
                counts[p] = counts.get(p, 0) + 1

        # 调和激活时，所有已有干员的核心盟约计数 +1（且可能借此达到激活门槛）
        harmony_need = 1
        for p in self.data["pacts"]:
            if p["name"] == "调和":
                harmony_need = int(p.get("need") or 1)
                break
        harmony_active = counts.get("调和", 0) >= harmony_need

        out = []
        for p in self.data["pacts"]:
            pname = p["name"]
            is_core = bool(p.get("core"))
            base_c = counts.get(pname, 0)
            if base_c == 0:
                continue
            c = base_c + (1 if (harmony_active and is_core) else 0)
            need = int(p["need"])
            out.append({
                "name": pname,
                "count": c,
                "base_count": base_c,
                "need": need,
                "active": c >= need,
                "core": is_core,
                "harmony_bonus": bool(harmony_active and is_core),
                "harmony_source": bool(harmony_active and pname == "调和"),
            })
        out.sort(key=lambda x: (x["active"], x["count"]), reverse=True)
        return out

    # ---- OCR 误读修正表 ------------------------------------------------------
    def _load_fixes(self):
        """读回修正表（坏文件当没有，绝不影响启动）。"""
        path = ocr_fix_file()
        try:
            if not os.path.exists(path):
                return
            if os.path.getsize(path) > 1024 * 1024:
                return
            with open(path, encoding="utf-8") as f:
                blob = json.load(f)
            fix = blob.get("fix") if isinstance(blob, dict) else None
            if not isinstance(fix, dict):
                return
            # 只收"像同一个名字的误读"且不会撞车盟约名/其他词条子串的条目。
            self.fixes = {}
            for k, v in fix.items():
                k, v = "".join(str(k).split()), str(v).strip()
                if self._is_fix_safe(k, v):
                    self.fixes[k] = v
        except Exception:
            self.fixes = {}

    def save_fixes(self, force=False):
        """把修正表写到本地。严格统一单向锁序（_io_lock -> 短持 _lock 取快照），杜绝 AB-BA 死锁与旧快照覆盖。"""
        with self._io_lock:
            with self._lock:
                if not self.fixes:
                    return False
                if not force and self._fix_dirty < OCR_FIX_SAVE_EVERY:
                    return False
                snap = dict(self.fixes)
                self._fix_dirty = 0
            path = ocr_fix_file()
            tmp = "%s.%d.tmp" % (path, os.getpid())
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"version": OCR_FIX_VER, "fix": snap}, f,
                              ensure_ascii=False, indent=1, sort_keys=True)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, path)
                self._fix_write_failed = False
                return True
            except Exception:
                # 只读目录/被占用：除了把 dirty 加回去下次重试，还要留下"写不进去"这个事实，
                # 否则本会话学到的修正全丢而用户毫无察觉（ocr_fix.json 是识别率的核心资产）。
                self._fix_write_failed = True
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except Exception:
                    pass
                with self._lock:
                    self._fix_dirty += 1
                return False

    @staticmethod
    def _fix_plausible(raw, name):
        """这条「错读 -> 真名」像不像同一个名字的误读。

        要求至少两个字、而且和真名**按位置**有 40% 以上的字相同：
          陽星→陨星 0.50、至筒→至简 0.50、青帜→青枳 0.50、拜松#→拜松 0.67、
          罗比塔→罗比菈塔 0.50、卡湿利安→卡涅利安 0.75、Miss.Cristine→Miss.Christine 0.87。
        背景上模糊读出来的单字（"A" / "?" / "出"）和任何真名都过不了这一关，
        正是它们以前在别人的窗口上框出「W」。
        """
        t = "".join(str(raw or "").split())
        n = str(name or "").strip()
        # 单字名字（W、余）一律不收：任何噪声都"像"它，收了就等于让它在任何画面出现
        if len(t) < 2 or len(n) < 2:
            return False
        same = sum(1 for a, b in zip(t, n) if a == b)
        return same / float(max(len(t), len(n))) >= 0.4

    def _is_fix_safe(self, raw, name):
        """在字形相似的基础上，排除盟约名、占位原型、以及其他合法词条的子串/歧义前缀。"""
        t = "".join(str(raw or "").split())
        n = str(name or "").strip()
        if not t or n not in self.display or t == n or t in self.display:
            return False
        if t in self.pact_names or t.lower() in self.proto_lower or self.match_proto(t):
            return False
        if not self._fix_plausible(t, n):
            return False
        # 若 t 是另一个合法干员/装备的子串（如「谢拉格不」之于「谢拉格不融冰」、「维式」之于「维式重锤」、
        # 「汲取者之」之于「汲取者之心/镰」），绝不能固化成指向 n 的映射，否则会永久错认
        if any(nm != n and t in nm for nm in self.vocab):
            return False
        return True

    def learn_fix(self, raw, name):
        """记住「OCR 把 name 读成了 raw」这条误读。新学到返回 True。"""
        t = "".join(str(raw or "").split())
        n = str(name or "").strip()
        if not self._is_fix_safe(t, n):
            return False
        need_save = False
        with self._lock:
            if self.fixes.get(t) == n:
                return False
            self.fixes[t] = n
            self._fix_dirty += 1
            need_save = (self._fix_dirty >= OCR_FIX_SAVE_EVERY)
        # 严格在释放 _lock 之后落盘，避免与 save_fixes() 的 _io_lock -> _lock 锁序冲突或阻塞并行 OCR
        if need_save:
            self.save_fixes()
        return True

    # 名字在卡牌里的相对位置（实测：纵向 0.72~0.84，横向从 0.24 起，下面留了余量）。
    # 有了精确框位就不必让检测模型在全宽图里找文字：直接把这一小块喂给识别模型。
    NAME_Y = (0.700, 0.860)
    NAME_X = (0.17, 0.95)
    # 羁绊文字在卡牌里的相对位置（底对齐紧贴名字栏上方，行距恒为 0.092×卡高，跨 PC/MuMu/窗口一致）。
    # PACT_TEXT_X 从 0.135 起跳过左侧羁绊图标，彻底避免把图标误读进文字（如 派坚守 / #坚守）。
    PACT_ROW_YS = ((0.605, 0.703), (0.513, 0.611), (0.421, 0.519))
    PACT_TEXT_X = (0.135, 0.560)
    PACT_ICON_X = (0.012, 0.145)
    PACT_FP_Y = (0.420, 0.705)
    # 涵盖左侧羁绊图标区（0.012起）：避免鼠标曾遮挡图标导致漏行后移开不失效缓存
    PACT_FP_X = (0.012, 0.560)
    PACT_FP_SIZE = (48, 24)
    PACT_STITCH_MAX_W = 260        # 覆盖全部 2 羁绊（一次 rec 完成），仅 3 羁绊超宽拆行，避免 >400px 扩图慢路径
    _UI_SKIP_TEXTS = frozenset((
        "收起", "升级", "刷新", "冻结", "确认购买",
        "已招募", "已购买", "已售罄", "售罄", "已拥有", "已满",
        "锁定", "已锁定", "招募", "购买", "商店", "部署", "撤退", "暂停", "倍速",
    ))
    _HAS_WORD_CHAR_RE = re.compile(r"[\u4e00-\u9fffA-Za-z]")

    def _name_crop(self, img, slot, geo, dx=0, dy=0):
        """名字那一小块。dx/dy 用来在投票时挪一两个像素（见 OCR_VOTE_OFFSETS）。"""
        h = max(1, geo["y1"] - geo["y0"])
        w = max(1, slot["x1"] - slot["x0"])
        y0 = max(0, int(geo["y0"] + dy + self.NAME_Y[0] * h))
        y1 = min(img.shape[0], int(geo["y0"] + dy + self.NAME_Y[1] * h))
        x0 = max(0, int(slot["x0"] + dx + self.NAME_X[0] * w))
        x1 = min(img.shape[1], int(slot["x0"] + dx + self.NAME_X[1] * w))
        if y1 - y0 < 8 or x1 - x0 < 16:
            return None
        return img[y0:y1, x0:x1]

    # ---- 跨店卡名缓存 -------------------------------------------------------
    @staticmethod
    def _name_cache_key(fp):
        """名字区指纹 -> 粗量化桶键。粗桶只用来缩小候选，最终仍要 _fp_same 复核（防抗锯齿噪声全 miss）。"""
        if fp is None:
            return None
        q = np.clip(np.asarray(fp, dtype=np.float32) / float(NAME_CACHE_BUCKET), 0, 25).astype(np.uint8)
        return q.tobytes()

    def _load_name_cache(self):
        """读回落盘的跨店卡名缓存（坏文件当没有，绝不影响启动）。返回载入条数。"""
        path = name_cache_file()
        if not path or not os.path.isfile(path):
            return 0
        try:
            if os.path.getsize(path) > 8 * 1024 * 1024:
                return 0
            with open(path, encoding="utf-8") as f:
                blob = json.load(f)
        except Exception:
            return 0
        if not isinstance(blob, dict) or int(blob.get("version") or 0) != NAME_CACHE_VER:
            return 0
        if list(blob.get("fp_size") or []) != list(SLOT_FP_SIZE):
            return 0                    # 指纹尺寸改过（代码升级）：旧缓存作废，重新预热
        n = 0
        for ent in (blob.get("entries") or []):
            try:
                pix_b64, name, conf = str(ent[0]), str(ent[1]), float(ent[2])
            except Exception:
                continue
            if not name or name not in self.display:
                continue                # 词表变了（改名/删卡）：这条丢掉，别拿旧名字买错卡
            try:
                raw = zlib.decompress(base64.b64decode(pix_b64.encode("ascii")))
                fp = np.frombuffer(raw, dtype=np.uint8).reshape(
                    SLOT_FP_SIZE[1], SLOT_FP_SIZE[0]).astype(np.float32)
            except Exception:
                continue
            self._name_cache_put(fp, name, max(conf, NAME_CACHE_MIN_CONF))
            n += 1
        self._name_cache_dirty = 0      # 读回来的不算"新学的"
        return n

    def save_name_cache(self, force=False):
        """把跨店卡名缓存落盘（user_data/name_cache.json）。原子写，全程在 _io_lock 下串行化，失败不抛。"""
        with self._io_lock:
            with self._lock:
                if not force and self._name_cache_dirty < NAME_CACHE_SAVE_EVERY:
                    return False
                dirty_snap = self._name_cache_dirty
                buckets_snap = [list(b) for b in self._name_cache.values()]
                self._name_cache_dirty = 0
            entries = []
            for bucket in buckets_snap:
                for fp, name in bucket:
                    q = np.clip(np.asarray(fp, dtype=np.float32), 0, 255).astype(np.uint8)
                    entries.append([base64.b64encode(zlib.compress(q.tobytes(), 6)).decode("ascii"),
                                    name, 1.0])
            if not entries:
                return False
            path = name_cache_file()
            if not path:
                with self._lock:
                    self._name_cache_dirty = max(self._name_cache_dirty, dirty_snap)
                return False
            tmp = "%s.%d.tmp" % (path, os.getpid())
            try:
                d = os.path.dirname(path)
                if d:
                    os.makedirs(d, exist_ok=True)
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"version": NAME_CACHE_VER, "fp_size": list(SLOT_FP_SIZE),
                               "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                               "entries": entries}, f, ensure_ascii=False)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, path)
                return True
            except Exception:
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except Exception:
                    pass
                with self._lock:
                    self._name_cache_dirty = max(self._name_cache_dirty, dirty_snap)
                return False

    def _name_cache_get(self, fp):
        """查跨店卡名缓存：同一张卡的"名字区像素"认过就直接给名字。返回卡名或 None。"""
        k = self._name_cache_key(fp)
        if k is None:
            return None
        with self._lock:
            bucket = list(self._name_cache.get(k) or ())
        for ent_fp, name in bucket:
            if self._fp_same(ent_fp, fp):
                return name
        return None

    def _name_cache_put(self, fp, name, conf):
        """写入跨店卡名缓存：只收认得准、且不需要额外校验（羁绊区/词表外）的普通卡名。"""
        if not name or fp is None or float(conf or 0.0) < NAME_CACHE_MIN_CONF:
            return
        k = self._name_cache_key(fp)
        if k is None:
            return
        fp_arr = np.asarray(fp, dtype=np.float32)
        with self._lock:
            bucket = self._name_cache.setdefault(k, [])
            for ent_fp, ent_name in bucket:
                if ent_name == name and self._fp_same(ent_fp, fp_arr):
                    return                  # 已经存过这张卡（同桶同内容）
            if len(self._name_cache) >= NAME_CACHE_MAX:
                self._name_cache.clear()    # 卡池就几十张，能到这个量说明认飞了：整表清空重来
                bucket = self._name_cache.setdefault(k, [])
            if len(bucket) >= 6:
                bucket.pop(0)
            bucket.append((fp_arr, str(name)))
            self._name_cache_dirty += 1
    def _slot_fp(self, img, slot, geo):
        """这一格名字区的灰度指纹（缩到固定尺寸，容忍框位 1~2px 抖动）。缓存靠它判断字变没变。"""
        crop = self._name_crop(img, slot, geo)
        if crop is None:
            return None
        small = cv2.resize(crop, SLOT_FP_SIZE, interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)

    def _pact_fp(self, img, slot, geo):
        """占位卡羁绊区的灰度指纹：防止 D 卡刷新成同占位名不同干员（如同阶 Stormeye）时误命中旧缓存。"""
        h = max(1, geo["y1"] - geo["y0"])
        w = max(1, slot["x1"] - slot["x0"])
        y0 = max(0, int(geo["y0"] + self.PACT_FP_Y[0] * h))
        y1 = min(img.shape[0], int(geo["y0"] + self.PACT_FP_Y[1] * h))
        x0 = max(0, int(slot["x0"] + self.PACT_FP_X[0] * w))
        x1 = min(img.shape[1], int(slot["x0"] + self.PACT_FP_X[1] * w))
        if y1 - y0 < 12 or x1 - x0 < 12:
            return None
        small = cv2.resize(img[y0:y1, x0:x1], self.PACT_FP_SIZE, interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)

    @staticmethod
    def _fp_same(a, b):
        """两帧指纹是否"没变"。阈值按卡片亮度/对比度自适应，防止暗卡 2 字换人（如 瑕光→夜莺）误命中旧缓存。"""
        if a is None or b is None or a.shape != b.shape:
            return False
        d = np.abs(a - b)
        rng = max(float(np.percentile(a, 98) - np.percentile(a, 20)),
                  float(np.percentile(b, 98) - np.percentile(b, 20)))
        mean_th = max(1.1, min(float(SLOT_FP_MEAN_TH), 0.025 * rng))
        if float(d.mean()) > mean_th:
            return False
        pix_th = max(14.0, min(float(SLOT_FP_PIX_TH), 0.35 * rng))
        return float((d > pix_th).mean()) < SLOT_FP_AREA_TH

    @staticmethod
    def _crop_has_text(crop):
        """快速判断名字区是否有字（~0.02ms）：用 p99 照顾单字干员（W/山/夕 笔画占比 ~1.5%），同时拦下空卡背（实测 17.0 < 20.0）。"""
        if crop is None or crop.size == 0:
            return False
        g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        return float(np.percentile(g, 99) - np.percentile(g, 20)) >= 20.0

    def _pact_row_stats(self, img, slot, geo, ry):
        """单行羁绊的亮度自适应占位特征：(文字区对比度 tc, 图标区横向梯度 ig)。"""
        h = max(1, geo["y1"] - geo["y0"])
        w = max(1, slot["x1"] - slot["x0"])
        y0 = max(0, int(geo["y0"] + ry[0] * h))
        y1 = min(img.shape[0], int(geo["y0"] + ry[1] * h))
        ix0 = max(0, int(slot["x0"] + self.PACT_ICON_X[0] * w))
        ix1 = min(img.shape[1], int(slot["x0"] + self.PACT_ICON_X[1] * w))
        tx0 = max(0, int(slot["x0"] + self.PACT_TEXT_X[0] * w))
        # 收窄到 0.34w + 用 p98：让单字盟约「炎」笔画占比稳超 5%，不再贴近 p96 的 4% 边界漏行
        tx1 = min(img.shape[1], int(slot["x0"] + 0.34 * w))
        if y1 - y0 < 6 or ix1 - ix0 < 4 or tx1 - tx0 < 8:
            return 0.0, 0.0
        ip = cv2.cvtColor(img[y0:y1, ix0:ix1], cv2.COLOR_BGR2GRAY)
        tp = cv2.cvtColor(img[y0:y1, tx0:tx1], cv2.COLOR_BGR2GRAY)
        tc = float(np.percentile(tp, 98) - np.percentile(tp, 25))
        ig = float(np.abs(np.diff(ip.astype(np.float32), axis=1)).mean())
        return tc, ig

    def _active_pact_strips(self, img, slot, geo, max_rows=3):
        """裁出这张卡所有实际存在的羁绊文字条（底→顶，1~3 条），同时精确数出羁绊行数防子集误判。"""
        h = max(1, geo["y1"] - geo["y0"])
        w = max(1, slot["x1"] - slot["x0"])
        tc0, _ig0 = self._pact_row_stats(img, slot, geo, self.PACT_ROW_YS[0])
        if tc0 < 12.0:
            return [], 0.0
        # 图标梯度门槛按卡面整体亮度 tc0 缩放（不再受第 0 行图标自身复杂度波动）：
        # 亮卡（tc0>=60）保持 3.3 门槛，暗卡（tc0<=40）下探到 2.2 放行暗卡「萨尔贡」(ig=2.97) 且稳拒暗空行 (<=0.92)。
        ig_th = max(2.2, min(3.3, 3.3 * tc0 / 60.0))
        strips = []
        for ri in range(min(max_rows, len(self.PACT_ROW_YS))):
            ry = self.PACT_ROW_YS[ri]
            if ri > 0:
                tc, ig = self._pact_row_stats(img, slot, geo, ry)
                if not (tc >= max(12.0, 0.42 * tc0) and ig >= ig_th):
                    break
            y0 = max(0, int(geo["y0"] + ry[0] * h))
            y1 = min(img.shape[0], int(geo["y0"] + ry[1] * h))
            x0 = max(0, int(slot["x0"] + self.PACT_TEXT_X[0] * w))
            x1 = min(img.shape[1], int(slot["x0"] + self.PACT_TEXT_X[1] * w))
            if y1 - y0 >= 6 and x1 - x0 >= 12:
                strips.append(img[y0:y1, x0:x1])
        return strips, tc0

    @staticmethod
    def _trim_pact_strip(st, tc0):
        """裁掉羁绊条右侧纯背景空白，让 2 羁绊横拼后宽度贴近 rec 192px 一次识别。"""
        g = cv2.cvtColor(st, cv2.COLOR_BGR2GRAY)
        bg = float(np.percentile(g, 25))
        col_hi = np.percentile(g, 95, axis=0) - bg
        active = np.where(col_hi >= max(12.0, 0.35 * tc0))[0]
        if active.size == 0:
            return st
        r = min(st.shape[1], int(active[-1]) + 4)
        return st[:, :max(r, 18)]

    @staticmethod
    def _is_tier6_bar(img, slot, geo):
        """检测名字栏底条是否为六阶橙红配色（亮度归一化，暗卡同样成立；极暗无法判断返回 None）。"""
        h = max(1, geo["y1"] - geo["y0"])
        w = max(1, slot["x1"] - slot["x0"])
        y0 = max(0, int(geo["y0"] + 0.72 * h))
        y1 = min(img.shape[0], int(geo["y0"] + 0.85 * h))
        x0 = max(0, int(slot["x0"] + 0.78 * w))
        x1 = min(img.shape[1], int(slot["x0"] + 0.94 * w))
        patch = img[y0:y1, x0:x1]
        if patch.size == 0:
            return None
        b, g, r = [float(v) for v in np.median(patch.reshape(-1, 3), axis=0)]
        if r < 28.0:
            return None
        return (r - b) >= 22.0 and (r - b) / r >= 0.38 and (r - g) / r >= 0.24

    _PACT_NOISE_RE = re.compile(r"^[0-9a-zA-Z#·.\-_]+|[0-9a-zA-Z#·.\-_]+$")

    def _match_single_pact(self, tx):
        """单行羁绊 OCR 文本 -> 26 个合法羁绊名之一，失败返回 None。"""
        t = "".join(str(tx or "").split())
        if not t:
            return None
        if t in self.pact_names:
            return t
        for pn in self._pacts_multi:
            if pn in t:
                return pn
        if "炎" in t and len(t) <= 2:
            return "炎"
        t2 = self._PACT_NOISE_RE.sub("", t)
        if t2 in self.pact_names:
            return t2
        if len(t2) >= 2:
            pref = [p for p in self._pacts_multi if p.startswith(t2) or t2 in p]
            if len(pref) == 1:
                return pref[0]
            m = difflib.get_close_matches(t2, self._pacts_multi, n=1, cutoff=0.55)
            if m:
                return m[0]
        return None

    def _parse_stitched_pacts(self, raw_text, expected_n):
        """从横拼单次 OCR 文本中按最长优先切出所有羁绊名（如 '远见精准' -> ['精准', '远见']）。"""
        rem = "".join(str(raw_text or "").split())
        if not rem:
            return []
        found = []
        for pn in self._pacts_multi:
            if pn in rem:
                found.append(pn)
                rem = rem.replace(pn, "|", 1)
        if "炎" in rem and "炎" not in found:
            found.append("炎")
            rem = rem.replace("炎", "|", 1)
        if len(found) < expected_n:
            cands = [p for p in self._pacts_multi if p not in found]
            for seg in rem.split("|"):
                seg = self._PACT_NOISE_RE.sub("", seg)
                if len(seg) < 2:
                    continue
                pref = [p for p in cands if p.startswith(seg) or seg in p]
                if len(pref) == 1:
                    found.append(pref[0])
                    cands.remove(pref[0])
                else:
                    m = difflib.get_close_matches(seg, cands, n=1, cutoff=0.55)
                    if m:
                        found.append(m[0])
                        cands.remove(m[0])
        return found

    def _lookup_proto_op(self, primary, fallback, pacts_set, expected_n, is_t6, allow_partial=False):
        """按 (原型候选池, 羁绊集合, 实际羁绊行数) 反推唯一原干员。严格校验行数防止漏读子集误判。"""
        pools = [primary] if primary else []
        if fallback and fallback is not primary:
            pools.append(fallback)
        for pool in pools:
            exact = [o for o in pool
                     if len(o["pacts"]) == expected_n and frozenset(o["pacts"]) == pacts_set]
            if len(exact) == 1:
                return exact[0]["name"]
            if len(exact) > 1 and is_t6 is not None:
                by_t6 = [o for o in exact if (o["tier"] == 6) == is_t6]
                if len(by_t6) == 1:
                    return by_t6[0]["name"]
        if allow_partial and pacts_set and len(pacts_set) == expected_n - 1:
            # 某一行被遮挡/糊掉时：仅在同原型、同行数下严格唯一超集才救回；跨族兜底时不允许违背已知阶数色
            for pi, pool in enumerate(pools):
                sup = [o for o in pool
                       if len(o["pacts"]) == expected_n and pacts_set.issubset(o["pacts"])]
                if pi > 0 and is_t6 is not None:
                    sup = [o for o in sup if (o["tier"] == 6) == is_t6]
                if len(sup) == 1:
                    return sup[0]["name"]
                if len(sup) > 1 and is_t6 is not None:
                    by_t6 = [o for o in sup if (o["tier"] == 6) == is_t6]
                    if len(by_t6) == 1:
                        return by_t6[0]["name"]
        return None

    def _resolve_proto(self, img, slot, geo, proto, engine):
        """占位原型卡反推原干员，返回 (原干员名或None, 置信度, 日志串)。不直接改共享状态，保证并发线程安全。"""
        primary = self._proto_ops.get(proto) or []
        if proto in ("Sharp", "领主·Sharp"):
            fallback = self._sharp_family_ops
        elif proto.startswith("预备干员"):
            fallback = self._reserve_ops
        else:
            fallback = primary
        pool_all = fallback or primary
        if not pool_all:
            return None, 0.0, None
        # 已知具体职业的预备干员（近卫/先锋/重装）和 领主·Sharp 最多 2 羁绊，不扫第 3 行防误增行
        row_pool = primary if (primary and proto in ("领主·Sharp", "预备干员-近卫", "预备干员-先锋", "预备干员-重装")) else pool_all
        max_rows = max(len(o["pacts"]) for o in row_pool)
        strips, tc0 = self._active_pact_strips(img, slot, geo, max_rows=max_rows)
        if not strips:
            return None, 0.0, "%s(no_pacts)->MISS" % proto
        expected_n = len(strips)
        is_t6 = self._is_tier6_bar(img, slot, geo)

        # ① 快速路径：1 行直认；2 行裁边后横拼一次 rec；3 行超宽时先拼前 2 行 + 第 3 行（2 次代替 3 次）
        trimmed = [self._trim_pact_strip(st, tc0) for st in strips]
        mh = min(st.shape[0] for st in trimmed)
        sc = min(2.0, 48.0 / max(1, mh))
        pad_w = 5
        est_w = (sum(st.shape[1] for st in trimmed) + pad_w * (len(trimmed) - 1)) * sc
        if len(trimmed) == 1 or est_w <= self.PACT_STITCH_MAX_W:
            if len(trimmed) == 1:
                stitched = trimmed[0]
            else:
                bg_bgr = np.median(strips[0][:, -6:].reshape(-1, 3), axis=0).astype(np.uint8)
                pad = np.broadcast_to(bg_bgr, (mh, pad_w, 3)).copy()
                parts = []
                for k, st in enumerate(trimmed):
                    if k > 0:
                        parts.append(pad)
                    parts.append(st[:mh])
                stitched = np.concatenate(parts, axis=1)
            raw_p, cf_p = self._rec_one(engine, stitched, "raw", sc)
            pacts = self._parse_stitched_pacts(raw_p, expected_n)
            if len(pacts) == expected_n:
                hit = self._lookup_proto_op(primary, fallback, frozenset(pacts), expected_n, is_t6)
                if hit:
                    return hit, max(cf_p, 0.85), "%s(%s)->%s" % (proto, "+".join(pacts), hit)
        elif len(trimmed) == 3:
            est2 = (trimmed[0].shape[1] + trimmed[1].shape[1] + pad_w) * sc
            if est2 <= self.PACT_STITCH_MAX_W:
                bg_bgr = np.median(strips[0][:, -6:].reshape(-1, 3), axis=0).astype(np.uint8)
                pad = np.broadcast_to(bg_bgr, (mh, pad_w, 3)).copy()
                st01 = np.concatenate([trimmed[0][:mh], pad, trimmed[1][:mh]], axis=1)
                raw01, cf01 = self._rec_one(engine, st01, "raw", sc)
                raw2, cf2 = self._rec_one(engine, trimmed[2], "raw", sc)
                pacts = self._parse_stitched_pacts(raw01, 2)
                p2 = self._match_single_pact(raw2)
                if p2 and p2 not in pacts:
                    pacts.append(p2)
                if len(pacts) == expected_n:
                    hit = self._lookup_proto_op(primary, fallback, frozenset(pacts), expected_n, is_t6)
                    if hit:
                        return hit, max(min(cf01, cf2), 0.85), "%s(%s)->%s" % (proto, "+".join(pacts), hit)

        # ② 逐行路径（3 羁绊过宽 或 横拼解析不足 expected_n）：每条都很窄，绝不触发 192px 外扩
        pacts_row = []
        confs = []
        for st in strips:
            sc_r = min(2.0, 48.0 / max(1, st.shape[0]))
            tx, cf = self._rec_one(engine, st, "raw", sc_r)
            pm = self._match_single_pact(tx)
            if pm is None:
                tx2, cf2 = self._rec_one(engine, st, "unsharp", sc_r)
                pm = self._match_single_pact(tx2)
                if pm is not None:
                    cf = cf2
            if pm is not None and pm not in pacts_row:
                pacts_row.append(pm)
                confs.append(cf)
        if not pacts_row:
            return None, 0.0, "%s(n=%d,empty)->MISS" % (proto, expected_n)
        hit = self._lookup_proto_op(primary, fallback, frozenset(pacts_row),
                                    expected_n, is_t6, allow_partial=True)
        if hit:
            return hit, (min(confs) if confs else 0.85), "%s(%s)->%s" % (proto, "+".join(pacts_row), hit)
        return None, 0.0, "%s(n=%d,%s)->MISS" % (proto, expected_n, "+".join(pacts_row))

    @staticmethod
    def _rec_one(engine, crop, prep="raw", scale=2.0):
        """跑一次"只识别"。prep: raw | gray | unsharp。"""
        if prep == "gray":
            crop = cv2.cvtColor(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        elif prep == "unsharp":
            g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
            crop = cv2.cvtColor(cv2.addWeighted(g, 1.8, cv2.GaussianBlur(g, (0, 0), 1.2), -0.8, 0),
                                cv2.COLOR_GRAY2BGR)
        z = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        try:
            # 优先直调 engine.text_rec([z])，省掉 RapidOCR.__call__ 的 LoadImage/结果包装开销
            text_rec = getattr(engine, "text_rec", None)
            if text_rec is not None:
                res, _ = text_rec([z])
                if res:
                    item = res[0]
                    if isinstance(item, (list, tuple)) and len(item) >= 2:
                        return str(item[0]), float(item[1])
                return None, 0.0
            res, _ = engine(z, use_det=False, use_cls=False, use_rec=True)
        except Exception:
            return None, 0.0
        for item in (res or []):
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                return str(item[0]), float(item[1])
        return None, 0.0

    def _soft_scores(self, text):
        """"OCR 文本 ↔ 干员名"的同位置同字得分（一字不差 1.0，错一个字 0.5 …）。

        不用 difflib：它只看"集合上像不像"，两个字的词错一个字就掉到 0.5 以下，
        用来投票会把「陽星/陨星」「至筒/至简」这种该合并的情况拆开。
        """
        t = "".join(str(text or "").split())
        if not t or t in self.pact_names or t.lower() in self.proto_lower or self.match_proto(t):
            return {}
        lt = len(t)
        # 若 t 不是合法全名、但本身是某些合法词条的子串（如截断的「谢拉格不」「灵鲨」「维式」），
        # 只允许为包含 t 的词条（或在 t 是单字时放过）计分，绝不给无关的短词条投票。
        holders = {nm for nm in self.vocab if t in nm} if (lt >= 2 and t not in self.display) else None
        out = {}
        for name in self.vocab:
            ln = len(name)
            if abs(ln - lt) > 1:
                continue
            if holders and name not in holders:
                continue
            same = sum(1 for a, b in zip(t, name) if a == b)
            if same:
                out[name] = same / float(max(lt, ln))
        return out

    def _tally(self, readings):
        """多次识别的结果按"同位置同字"累加：-> (每个名字的分, 一字不差的次数, 置信度)"""
        tally, exact, confs = {}, {}, {}
        for tx, cf in readings:
            for nm, sc in self._soft_scores(tx).items():
                if sc < 0.5:
                    continue
                tally[nm] = tally.get(nm, 0.0) + sc
                if sc >= 0.99:
                    exact[nm] = exact.get(nm, 0) + 1
                    confs[nm] = max(confs.get(nm, 0.0), cf)
        return tally, exact, confs

    def _decide(self, readings, need_exact=True):
        """多次识别的结果投票 -> (真名, 置信度) 或 None。

        readings: [(文本, 置信度), ...]，同一格用不同裁切位置/预处理各认了一次。
        判据：胜者累计分够高、明显领先次优；need_exact=True 时还要求至少有一次"一字不差"。
        need_exact=False 是更宽的"共识"判据：几次都指向同一个名字、而且没有任何别的名字来抢，
        就认下来（「至筒」这种每次都差一个字的，靠它一次定案，然后把错读记进修正表）。
        """
        tally, exact, confs = self._tally(readings)
        if not tally:
            return None
        order = sorted(tally, key=lambda n: (tally[n], exact.get(n, 0)), reverse=True)
        top = order[0]
        runner = tally[order[1]] if len(order) > 1 else 0.0
        if need_exact and exact.get(top, 0) < 1:
            return None
        if tally[top] < OCR_VOTE_MIN or tally[top] - runner < OCR_VOTE_MARGIN:
            return None
        if not need_exact and runner > 0.0:
            return None                     # 没人跟它抢才算"共识"，否则再想办法
        return top, (confs.get(top, 0.0) or max([c for _t, c in readings] or [0.0]))

    # PP-OCRv4 在 18px 游戏字体下对极少数生僻单字存在稳定字形偏向（词表里不存在「铜/钢」）；
    # 仅在商店卡槽经单字紧裁切确认字宽为单字时做定向回查，不放宽 _fix_plausible 的通用单字禁令。
    _SINGLE_CHAR_ALIASES = {
        "铜": "锏",
        "钢": "锏",
    }

    @staticmethod
    def _tight_name_crop(crop):
        """对单字名字条按白字实际边界紧裁切（去掉左侧职业角标与右侧大段空白横幅）。

        仅当横幅内白字位于左侧且水平跨度符合单字宽度时返回紧裁切图；多字名或空槽返回 None。
        """
        if crop is None or crop.size == 0:
            return None
        h, w = crop.shape[:2]
        if h < 12 or w < 32:
            return None
        y0 = max(1, int(round(h * 0.16)))
        y1 = min(h - 1, int(round(h * 0.84)))
        x_start = max(2, int(round(w * 0.08)))
        if y1 - y0 < 6 or w - x_start < 16:
            return None
        band = crop[y0:y1, :]
        hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
        wm = (hsv[:, :, 2] >= 180) & (hsv[:, :, 1] <= 90)
        col_cnt = wm.sum(axis=0)
        min_col = max(2, int(round((y1 - y0) * 0.08)))
        xs = [x for x in range(x_start, w) if col_cnt[x] >= min_col]
        if not xs:
            return None
        gap_max = max(6, int(round(h * 0.25)))
        gx0 = xs[0]
        gx1 = xs[0]
        for x in xs[1:]:
            if x - gx1 <= gap_max:
                gx1 = x
            else:
                tail = [tx for tx in xs if tx >= x]
                if len(tail) >= max(4, int(round(h * 0.18))):
                    return None
                break
        span = gx1 - gx0 + 1
        if span < max(5, int(round(h * 0.22))) or span > min(int(round(w * 0.30)), int(round(h * 0.95))):
            return None
        pad_x = max(6, int(round(span * 0.55)))
        pad_y = max(3, int(round(h * 0.14)))
        cx0 = max(x_start // 2, gx0 - pad_x)
        cx1 = min(w, gx1 + pad_x + 1)
        cy0 = max(0, y0 - pad_y)
        cy1 = min(h, y1 + pad_y)
        if cy1 - cy0 < 10 or cx1 - cx0 < 12:
            return None
        return crop[cy0:cy1, cx0:cx1]

    def _is_ui_skip(self, text):
        t = "".join(str(text or "").split())
        return bool(t) and (t in self._UI_SKIP_TEXTS or "购买" in t)

    def _ocr_slot(self, img, slot, geo, engine):
        """识别一个格子的名字，返回 (名字或None, 置信度, 是否占位原型卡, 占位日志或None)。"""
        crop = self._name_crop(img, slot, geo)
        if crop is None or not self._crop_has_text(crop):
            return None, 0.0, False, None
        text, conf = self._rec_one(engine, crop, "raw", 2.0)
        if text:
            t_clean = "".join(str(text).split())
            if self._is_ui_skip(t_clean) and conf >= 0.70:
                return None, 0.0, False, None
            if len(t_clean) >= 2 and not self._HAS_WORD_CHAR_RE.search(t_clean) and conf >= 0.85:
                return None, 0.0, False, None
            proto = self.match_proto(text) if conf >= 0.55 else None
            if proto is not None:
                op_name, op_cf, plog = self._resolve_proto(img, slot, geo, proto, engine)
                return op_name, op_cf, True, plog
            _n, score = self.match(text)
            if _n and score >= 0.99 and conf >= 0.60:
                return _n, conf, False, None
        readings = [(text, conf)] if text else []
        # raw 完全读不出字时（已购空槽/背景）跳过 gray，只补一次 unsharp（仍可救回极暗卡）
        preps = ("unsharp",) if not text else ("gray", "unsharp")
        for prep in preps:
            t2, c2 = self._rec_one(engine, crop, prep, 2.0)
            if t2:
                if self._is_ui_skip(t2) and c2 >= 0.70:
                    return None, 0.0, False, None
                readings.append((t2, c2))
                # 仅在 raw 与 gray 一致高置信且与词表/占位名连 2 字子串都零重叠时跳过 unsharp
                if prep == "gray" and text and t2 == text and conf >= 0.90 and c2 >= 0.90:
                    tc2 = "".join(str(t2).split())
                    if (len(tc2) >= 2 and not self._soft_scores(tc2)
                            and not self.match_proto(tc2) and not self.match(tc2)[0]
                            and not any(tc2[:2] in nm or tc2[-2:] in nm for nm in self.vocab)):
                        return t2, c2, False, None
        if not readings:
            return None, 0.0, False, None          # 空槽位/没名字：别为它做投票
        # 按置信度从高到低选最可信的占位原型（如 预备干员-近卫(0.95) 优于 预备干员(0.58)）
        for tx, cf in sorted(readings, key=lambda x: (-x[1], -len(str(x[0])))):
            if cf >= 0.55:
                proto = self.match_proto(tx)
                if proto is not None:
                    op_name, op_cf, plog = self._resolve_proto(img, slot, geo, proto, engine)
                    return op_name, op_cf, True, plog
        exact_hit = False
        got = self._decide(readings)                       # ① 严格：要有一字不差的支持
        if got is not None:
            exact_hit = True
        else:
            got = self._decide(readings, need_exact=False)  # ② 共识：都指向同一个名字、没人抢
        if got is None:
            # 单字干员救回：常规全宽裁切右侧大段空白横幅会拉偏单字识别（如「黍→泰」），
            # 且 18px 生僻单字（如「锏→铜/钢」）无法走多字模糊匹配。仅在常规未命中且当前读数均很短时触发。
            if all(len("".join(str(tx).split())) <= 2 for tx, _cf in readings):
                tight = self._tight_name_crop(crop)
                if tight is not None:
                    tight_reads = []
                    for tp in ("raw", "gray"):
                        tt, tc = self._rec_one(engine, tight, tp, 2.0)
                        if tt:
                            tt_clean = "".join(str(tt).split())
                            tight_reads.append((tt_clean, tc))
                            if len(tt_clean) == 1 and tc >= 0.55:
                                cand = tt_clean if tt_clean in self.display else (
                                    tt_clean.upper() if tt_clean.upper() in self.display else None
                                )
                                if cand is not None:
                                    return cand, tc, False, None
                    # 经紧裁切确认确为单字名后，再查定向生僻单字形近白名单（如 铜/钢 -> 锏）
                    for tt_clean, tc in sorted(tight_reads + [
                        ("".join(str(tx).split()), cf) for tx, cf in readings
                    ], key=lambda x: -x[1]):
                        if tc >= 0.55 and tt_clean in self._SINGLE_CHAR_ALIASES:
                            alias_nm = self._SINGLE_CHAR_ALIASES[tt_clean]
                            if alias_nm in self.display:
                                return alias_nm, tc, False, None
            tally, _e, _c = self._tally(readings)
            # 生僻字 OOV 保护仅限单字高置信重复（如「折桠→折」）：2 字竞争组（乌啾/乌有、陨星/吉星）必须走偏移投票
            same_single_hi = (len(readings) >= 3
                              and len("".join(readings[0][0].split())) <= 1
                              and all(tx == readings[0][0] and cf >= 0.95 for tx, cf in readings))
            if tally and max(tally.values()) >= 1.0 and not same_single_hi:
                for dx, dy in OCR_VOTE_OFFSETS:
                    c = self._name_crop(img, slot, geo, dx, dy)
                    if c is None:
                        continue
                    t3, c3 = self._rec_one(engine, c, "gray", 2.0)
                    if t3:
                        t3c = "".join(str(t3).split())
                        if c3 >= 0.55:
                            pr3 = self.match_proto(t3c)
                            if pr3 is not None:
                                op_name, op_cf, plog = self._resolve_proto(img, slot, geo, pr3, engine)
                                return op_name, op_cf, True, plog
                        readings.append((t3, c3))
                        # 偏移裁切以足够置信度凑出精确胜者就提前收工，不必跑完剩余偏移
                        if c3 >= 0.55 and t3c in self.display:
                            got = self._decide(readings)
                            if got is not None:
                                exact_hit = True
                                break
                if got is None:
                    got = self._decide(readings)
                    if got is not None:
                        exact_hit = True
                    else:
                        # 补测之后同样要给"共识判据"一次机会：它专治"每次都差一个字"
                        got = self._decide(readings, need_exact=False)
        if got is not None:
            name, c = got
            if exact_hit:
                for tx, _cf in readings:
                    self.learn_fix(tx, name)
            return name, c, False, None
        cands = sorted(((self.match(t)[1], c, t) for t, c in readings if t), reverse=True)
        return (cands[0][2], cands[0][1], False, None) if cands else (text, conf, False, None)

    def _ocr_names(self, img, slots, geo, engine, todo=None):
        """只对需要的格子做「文字识别」（不做检测，也不做整条）。"""
        idx = list(range(len(slots))) if todo is None else list(todo)
        out = [(None, 0.0, False, None)] * len(idx)
        if not idx:
            return out
        if not OCR_PARALLEL or len(idx) == 1:
            for j, i in enumerate(idx):
                out[j] = self._ocr_slot(img, slots[i], geo, engine)
            return out
        try:
            pool = _ocr_pool(min(OCR_POOL_WORKERS, 8))
            futs = [pool.submit(self._ocr_slot, img, slots[i], geo, engine) for i in idx]
        except Exception:
            futs = None
        if futs is not None:
            for j, f in enumerate(futs):
                try:
                    out[j] = f.result()
                except Exception:
                    for g in futs:
                        g.cancel()
                    out[j] = self._ocr_slot(img, slots[idx[j]], geo, engine)
            return out
        for j, i in enumerate(idx):
            out[j] = self._ocr_slot(img, slots[i], geo, engine)
        return out

    def _det(self, name, slot, geo, W, H):
        s0, s1 = slot["x0"], slot["x1"]
        return {"text": name, "kind": self.display[name], "score": 0.99, "slot": (s0, s1),
                "rect": (s0, geo["y0"], s1, geo["y1"]),
                "rel": (s0 / W, geo["y0"] / H, s1 / W, geo["y1"] / H),
                "x": ((s0 + s1) / 2.0) / W,
                "geo": {"pitch": geo["pitch"], "y0": geo["y0"], "y1": geo["y1"]}}

    def recognize(self, img, engine, force_ocr=False, row=None):
        """识别卡牌行：名字只来自 OCR，逐格缓存只省"像素没变的那几格"的重复识别。

        每格只识别名字那一小块（一格 ~16~35ms，六格并行 ~50~100ms）；若名字命中占位原型
        （Stormeye / Sharp / Pith / 预备干员-* 等），仅对该格额外裁切羁绊区反推原干员，
        对已拥有干员零额外开销。逐格缓存对普通卡只比名字区指纹，对占位卡同时校验羁绊区指纹，
        防止刷新成同占位名不同干员时误命中旧缓存。
        """
        H, W = img.shape[:2]
        self.last_dropped = 0
        self.last_drop_log = []
        self.last_ocr_slots = 0
        self.last_cache_hits = 0
        self.last_proto_hits = 0
        self.last_proto_log = []
        if row is None:
            self.last_geo = "none"
            self.last_mode = "none"
            return []
        geo = detect_slots(img)
        self.last_geo = "detect"
        if row_disagrees(geo, row, H):
            geo = geo_from_row(row)      # 窗口化 / 窗口被拖动过：用整屏找到的那一行
            self.last_geo = "row"
        else:
            geo = clamp_to_row(geo, row)  # 几何一致：只借它的左右边界，扔掉卡行外的假格子
        slots = geo.get("slots") or []
        if not slots:
            self.last_mode = "none"     # 不然 last_mode 还是上一帧的 "ocr"，界面标签会误导
            return []
        self.last_mode = "ocr"
        # 逐格缓存：按"第几格"存（框位 x0 会抖 1~2px，不能当键）；分辨率或格子数变了才整排作废
        # （格子数一变，第 i 格指向的卡就错位了）。卡间距/框位来源的小抖动不作废——指纹比的是内容。
        sig = (W, H, len(slots))
        if force_ocr or sig != self._cache_sig:
            self._slot_cache = {}
            self._cache_sig = sig
        fps = [self._slot_fp(img, s, geo) for s in slots]
        results = [None] * len(slots)
        # 整排刷新保护：≥3 格（或 4 格店里 ≥2 格）同时失效说明刚刚按 D 换了整排商店。
        # 这时**整排帧缓存作废**（彻底杜绝暗卡 2 字换人、如 瑕光→夜莺 串到上一排缓存）；
        # 但下面那层"跨店卡名缓存"只按名字区内容校验，与"第几格"无关，可以继续用。
        _n_changed = 0
        for i in range(len(slots)):
            ent = self._slot_cache.get(i)
            if ent is None or not self._fp_same(ent[0], fps[i]):
                _n_changed += 1
        if _n_changed >= (3 if len(slots) >= 5 else 2):
            self._slot_cache = {}

        todo = []
        for i in range(len(slots)):
            ent = self._slot_cache.get(i)
            if ent is not None and self._fp_same(ent[0], fps[i]):
                if ent[4]:  # 占位卡或未命中词表的槽必须同时确认羁绊区没变，防同占位名刷新串缓存
                    pfp = self._pact_fp(img, slots[i], geo)
                    if self._fp_same(ent[1], pfp):
                        results[i] = (ent[2], ent[3], ent[5], None)
                    else:
                        todo.append(i)
                else:
                    results[i] = (ent[2], ent[3], False, None)  # 像素没变：复用上一帧真读出来的名字
                continue
            # 跨店卡名缓存：这张卡的名字区像素以前认过（哪怕中间按过 D 换过整排）就直接用，省一格 OCR
            if not force_ocr:
                _hit = self._name_cache_get(fps[i])
                if _hit:
                    results[i] = (_hit, 1.0, False, None)
                    self.last_cache_hits += 1
                    self._slot_cache[i] = (fps[i], None, _hit, 1.0, False, False)
                    continue
            todo.append(i)
        todo_set = set(todo)
        # 同屏重复卡去重：一排商店刷出两张完全相同的卡（如双慕斯/双哈洛德/双森蚺 Sharp）时，
        # 名字区与羁绊区像素都一致的槽只跑一次 OCR 并复用结果，避免无谓消耗 ONNX 并发预算。
        unique_todo = []
        dup_of = {}                 # slot idx -> 已排进 unique_todo 的同图 slot idx
        if len(todo) >= 2:
            pfps_todo = {}
            for i in todo:
                matched_src = None
                for src in unique_todo:
                    if not self._fp_same(fps[i], fps[src]):
                        continue
                    p_src = pfps_todo.get(src)
                    if p_src is None:
                        p_src = pfps_todo[src] = self._pact_fp(img, slots[src], geo)
                    p_i = pfps_todo.get(i)
                    if p_i is None:
                        p_i = pfps_todo[i] = self._pact_fp(img, slots[i], geo)
                    if self._fp_same(p_i, p_src):
                        matched_src = src
                        break
                if matched_src is not None:
                    dup_of[i] = matched_src
                else:
                    unique_todo.append(i)
        else:
            unique_todo = list(todo)
        got = self._ocr_names(img, slots, geo, engine, todo=unique_todo) if unique_todo else []
        got_by_idx = {}
        for j, i in enumerate(unique_todo):
            got_by_idx[i] = got[j]
        pending_name_cache = []
        for i in todo:
            src = dup_of.get(i, i)
            name_i, conf_i, is_proto_i, plog_i = got_by_idx[src]
            results[i] = (name_i, conf_i, is_proto_i, plog_i)
            # 占位卡反推 MISS 绝不写进缓存（避免偶发遮挡/抖动永久锁死不再重试）；
            # 未命中词表的槽（含偶发漏认的占位名）同样绑定羁绊指纹，刷新即失效。
            if is_proto_i and not name_i:
                self._slot_cache.pop(i, None)
            else:
                need_pfp = bool(is_proto_i or (name_i and name_i not in self.display))
                pfp_i = self._pact_fp(img, slots[i], geo) if need_pfp else None
                if not need_pfp and name_i:
                    # 暂存，待通过商店终审闸门后再写入跨店缓存，杜绝非商店/弱帧污染磁盘缓存
                    pending_name_cache.append((fps[i], name_i, conf_i))
                self._slot_cache[i] = (fps[i], pfp_i, name_i, conf_i, need_pfp, bool(is_proto_i))
        self.last_ocr_slots = len(unique_todo)
        dets = []
        for i, (text, conf, is_proto, plog) in enumerate(results):
            if plog:
                self.last_proto_log.append(plog)
            if not text:
                continue
            if is_proto:
                if text in self.display:
                    self.last_proto_hits += 1
                    dets.append(self._det(text, slots[i], geo, W, H))
                continue
            flat = "".join(str(text).split()).lower()
            if flat and (flat in self.proto_lower or self.match_proto(text)):
                self._slot_cache.pop(i, None)
                continue                    # 未反推成功的占位原型卡：不显示、不框、不锁缓存
            if self._is_ui_skip(text):
                continue
            best, score = self.match(text)
            if not best or score < 0.5:
                self.last_dropped += 1      # 不在数据里的卡（别的模式才有）：认不出就不框
                if i in todo_set:
                    raw_short = "".join(str(text).split())[:12]
                    self.last_drop_log.append("%s(%.2f)" % (raw_short, float(conf or 0.0)))
                continue
            dets.append(self._det(best, slots[i], geo, W, H))
        dets.sort(key=lambda d: d["x"])
        # 最后一道闸：真商店一行有 4~6 张卡，认出 2 个以上名字才算数；
        # 全是单字名时还要再数个数：W / 山 / 夕 / 余 / 望 是数据里真实存在的单字干员，
        # 一排放三个以上是正常商店，必须放行。但 1~2 个单字仍然拦下——单个字母最容易被
        # 别处的图标/水印蹭上来（以前「W」就在别人的窗口里凭空框出来过）。
        single_only = not any(len(d["text"]) >= 2 for d in dets)
        if len(dets) < 2 or (single_only and len(dets) < 3):
            self.last_mode = "weak"
            # 这里别再 += len(dets)：dets 是**已经匹配成功**的，算进 dropped 会让
            # diag 里 drop=6 其实只有 3 个真丢弃（排查时会误判词汇表/修正表有问题）。
            return []
        for fp_i, nm_i, cf_i in pending_name_cache:
            self._name_cache_put(fp_i, nm_i, cf_i)
        # 学到的新卡名攒够一批就落盘（默认 20 条，原子写 ~150KB），重开软件不用重新预热
        try:
            self.save_name_cache()
        except Exception:
            pass
        return dets