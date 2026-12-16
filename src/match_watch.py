# -*- coding: utf-8 -*-
"""游戏内观测：回合号 / 敌情弹窗 / 本局简报 → 喂给观星（反推）与游戏内 HUD。

原来这套逻辑长在 dataset_collector.DatasetCollector 里（已删）（那时还要落盘 dataset/rooms 的
rounds.csv 与截图）。数据采集整套去掉之后，只留下「认回合 + 认敌情 + 认简报 + 挂提醒卡」，
不再写任何文件：识别出来的东西全部进内存，交给观星窗口去排除候选种子。
"""
import threading
import time

import scene_ocr as dc

SECRET_ROUND_NO = dc.SECRET_ROUND_NO


class MatchWatcher(object):
    POLL_SEC = 0.5
    ROUND_OCR_SEC = 1.2
    ROUND_STALE_SEC = 60.0

    def __init__(self, log_fn=None, clock_fn=None):
        self._log = log_fn or (lambda *_a, **_k: None)
        self._clock = clock_fn or time.monotonic
        self._lock = threading.RLock()
        self.round = None
        self._round_t = -1e9
        self.in_prep = False
        self._last_poll = -1e9
        self._last_ocr = -1e9
        self._hud = {"visible": False, "kind": "idle", "title": "", "detail": "",
                     "target_rel": None, "ttl": 0.0, "round_label": ""}
        self._hud_until = 0.0
        self._pending = False
        self._task_active = False
        self._cands = 0
        self._round_reminded = set()
        self.last_enemies = []
        self.last_brief = None
        self.enabled = True

    # ---------------------------------------------------------------- 外部状态
    def set_task(self, active, candidates=0):
        """观星那边告诉这里：还有几个候选种子、要不要继续要敌情。"""
        with self._lock:
            self._task_active = bool(active)
            self._cands = int(candidates or 0)

    def needs_poll(self, now=None):
        now = self._clock() if now is None else float(now)
        with self._lock:
            return (now - self._last_poll) >= self.POLL_SEC

    # ---------------------------------------------------------------- HUD
    def _expire_hud_locked(self, now):
        if self._hud_until > 0.0 and now >= self._hud_until:
            self._clear_hud()

    def _set_hud(self, kind, title, detail="", target_rel=None, ttl=0.0, round_label=""):
        now = self._clock()
        with self._lock:
            self._hud = {"visible": True, "kind": kind, "title": title, "detail": detail,
                         "target_rel": target_rel, "ttl": float(ttl), "round_label": round_label}
            self._hud_until = (now + float(ttl)) if ttl > 0 else 0.0

    def _clear_hud(self):
        with self._lock:
            self._hud = {"visible": False, "kind": "idle", "title": "", "detail": "",
                         "target_rel": None, "ttl": 0.0, "round_label": ""}
            self._hud_until = 0.0

    def begin_manual_capture(self, round_no=None):
        with self._lock:
            self._pending = True
            rlbl = self._round_label(round_no if round_no is not None else self.round)
        self._set_hud("busy", "已截图（可切走） · 正在识别…",
                      "画面已截取，可立即关闭面板或切屏，后台几秒内出结果", round_label=rlbl)
        return self.get_hud_state()

    def end_manual_capture(self):
        with self._lock:
            self._pending = False
            if self._hud.get("kind") == "busy":
                self._clear_hud()

    def show_warn(self, title, detail="", ttl=3.5):
        with self._lock:
            self._pending = False
            rlbl = self._round_label(self.round)
        self._set_hud("warn", str(title or ""), str(detail or ""), ttl=float(ttl), round_label=rlbl)
        return self.get_hud_state()

    def get_hud_state(self):
        now = self._clock()
        with self._lock:
            self._expire_hud_locked(now)
            hud = dict(self._hud)
            if self._hud_until > 0.0 and hud.get("visible"):
                hud["ttl"] = max(0.0, self._hud_until - now)
            return hud

    def get_state_snapshot(self):
        with self._lock:
            return {
                "enabled": bool(self.enabled),
                "round": self.round,
                "round_label": self._round_label(self.round),
                "in_prep": self.in_prep,
                "task_active": self._task_active,
                "candidates": self._cands,
                "last_enemies": list(self.last_enemies),
                "last_event": self._hud.get("title") or "",
            }

    # ---------------------------------------------------------------- 工具
    @staticmethod
    def _round_label(rnd):
        if rnd is None:
            return "?"
        if dc._is_secret_round(rnd):
            return str(SECRET_ROUND_NO)
        return str(rnd)

    # ---------------------------------------------------------------- 回合
    def step_round(self, img, engine, row=None):
        """每帧（节流 0.5s）认一次回合号；回合变了且有候选没排掉就挂按 T 提示。"""
        _ = row
        if img is None or engine is None or not self.enabled:
            return None
        now = self._clock()
        with self._lock:
            self._expire_hud_locked(now)
            if self._pending:
                return None
            if (now - self._last_poll) < self.POLL_SEC:
                return None
            self._last_poll = now

        gold = dc.detect_enemy_preview_button(img)
        if gold is None:
            with self._lock:
                self.in_prep = False
                if self._hud.get("kind") == "remind":
                    self._clear_hud()
            return None
        pill = dc.locate_round_pill(img)
        if pill is None:
            return None
        with self._lock:
            last_ocr = self._last_ocr
            cur = self.round
        if cur is None or (now - last_ocr) >= self.ROUND_OCR_SEC:
            rnd = None
            try:
                rnd, _raw = dc.read_round_number(img, engine, pill=pill)
            except Exception as e:
                self._log("watcher round OCR EXC %r" % (e,))
            prep = False
            try:
                prep = dc.detect_prep_phase(img, engine)
            except Exception:
                pass
            with self._lock:
                self._last_ocr = now
                self.in_prep = bool(prep)
                if rnd is not None:
                    self._round_t = now
                    if rnd != self.round:
                        self.round = rnd
                        self._round_reminded.discard(rnd)

        with self._lock:
            self._expire_hud_locked(now)
            rnd = self.round
            active = self._task_active
            in_prep = self.in_prep
            cands = self._cands
            cur_kind = self._hud.get("kind")
            if rnd is None:
                return None
            if not (active and in_prep):
                if cur_kind == "remind":
                    self._clear_hud()
                return None
            # 不覆盖尚未过期的按 T 结果 / 警告 / 忙碌卡片，且同一回合已提醒/已采集过不再反复弹出
            if cur_kind in ("saved", "warn", "busy") and self._hud.get("visible"):
                return None
            if rnd in self._round_reminded:
                return None
            rlbl = self._round_label(rnd)
            self._round_reminded.add(rnd)
        self._set_hud("remind", "第 %s 回合：按 T 截取敌情" % rlbl,
                      "按 W 打开敌情面板，看清后按 T；还剩 %d 个候选种子" % max(1, cands),
                      target_rel=gold.get("rel"), round_label=rlbl)
        return None

    def on_match_ended(self, kind=""):
        with self._lock:
            self.round = None
            self._round_t = -1e9
            self.in_prep = False
            self._round_reminded.clear()
            self._clear_hud()

    # ---------------------------------------------------------------- 简报
    def on_brief_detected(self, img, ban_res, engine=None, manual=False):
        if ban_res is None:
            return None
        with self._lock:
            self.last_brief = dict(ban_res)
            rlbl = self._round_label(self.round)
        top_parts = []
        boss = str(ban_res.get("boss") or "").strip()
        if boss:
            top_parts.append("首领 %s" % boss)
        ets = [str(x).strip() for x in (ban_res.get("enemy_types") or ()) if str(x).strip()]
        if ets:
            top_parts.append("特训 %s" % " / ".join(ets))
        core_bans = [str(x).strip() for x in (
            ban_res.get("banned_core") or ban_res.get("covenants_core_banned") or ()
        ) if str(x).strip()]
        sec_bans = [str(x).strip() for x in (
            ban_res.get("banned_extra") or ban_res.get("covenants_extra_banned") or ()
        ) if str(x).strip()]
        lines = []
        if top_parts:
            lines.append(" ｜ ".join(top_parts))
        if core_bans:
            lines.append("核心禁：%s" % "、".join(core_bans))
        if sec_bans:
            lines.append("次要禁：%s" % "、".join(sec_bans))
        detail = "\n".join(lines)
        self._set_hud("saved", "本局简报已识别", detail, ttl=6.0, round_label=rlbl)
        return "观星：本局简报已识别（%s）" % (" ｜ ".join(lines) or "—")

    # ---------------------------------------------------------------- T 那一枪
    def manual_capture(self, img, engine=None, ban_res=None):
        """按 T 的一枪：自动识别是本局简报还是某一回合的敌人弹窗，并直接从当前帧读回合号。"""
        if img is None or engine is None:
            return None
        if ban_res is not None:
            return self.on_brief_detected(img, ban_res, engine, manual=True)
        # 1) 直接从当前按 T 的截屏读取回合号（避免依赖轮询缓存导致回合为空或停留在上一回合）
        rnd_now = None
        try:
            pill = dc.locate_round_pill(img)
            if pill is not None:
                rnd_now, _raw = dc.read_round_number(img, engine, pill=pill)
        except Exception as e:
            self._log("watcher capture round OCR EXC %r" % (e,))
        names = []
        try:
            gold = dc.detect_enemy_preview_button(img)
            popup = dc.detect_enemy_popup(img, engine, gold_btn=gold)
            if popup is not None:
                names = dc.extract_enemy_names_from_popup(img, engine, gold_btn=gold, popup=popup)
            names = [n for n in (names or []) if n]
            if names:
                try:
                    vocab = dc.enemy_name_vocab()
                    fixed, _changes = dc.correct_enemy_names(names, vocab, allow_short=False)
                    names = list(fixed or names)
                except Exception as ce:
                    self._log("watcher correct_enemy_names EXC %r" % (ce,))
        except Exception as e:
            self._log("watcher capture EXC %r" % (e,))
            names = []
        now = self._clock()
        with self._lock:
            if rnd_now is not None:
                self.round = rnd_now
                self._round_t = now
                rnd = rnd_now
            elif self.round is not None and (now - self._round_t) <= self.ROUND_STALE_SEC:
                rnd = self.round
            else:
                rnd = None
            self.last_enemies = list(names)
            if names and rnd is not None:
                self._round_reminded.add(rnd)
        if not names:
            # 返回 None = 这一枪什么都没认出来，由调用方给出"两条路怎么走"的完整提示
            self._set_hud("warn", "没认出敌情或简报",
                          "先按 W 打开「敌人」面板，或切到 1/3 的本局简报页，再按一次",
                          ttl=4.0, round_label=self._round_label(rnd))
            return None
        self._set_hud("saved", "第 %s 回合 · 已识别 %d 种敌人" % (self._round_label(rnd), len(names)),
                      " / ".join(names)[:90], ttl=3.5, round_label=self._round_label(rnd))
        return "observation", rnd, names

    def stop(self):
        with self._lock:
            self._clear_hud()
