"""《肥鱼养成记》游戏引擎。

纯逻辑模块：不 import 任何机器人框架；时钟与随机数均可注入，
单元测试与终端模拟器直接复用。

一座鱼塘（Pond）= 一个会话（群/私聊）共养的一条鱼。
并发约定：插件层需保证同一会话串行调用（如 asyncio 锁）。
"""

from __future__ import annotations

import math
import random
import re
import secrets
import time
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple

from . import actions, costumes, growth, travel
from .adventures import STORIES
from .config import FISH_NAMES, STAGE_NAMES, GameConfig
from .decorations import DECORATIONS, completed
from .state import ARCHIVE_LIMIT, FishState, PondState, UserInfo

# 指令名 -> 处理器（不含机器人唤醒前缀；插件层负责解析）
COMMANDS: Dict[str, str] = {
    "养鱼": "panel",
    "面板": "panel",
    "投喂": "feed",
    "加餐": "snack",
    "逗鱼": "pet",
    "净水": "clean",
    "玩耍": "play",
    "Token陪玩": "play_token",
    "称重": "weigh",
    "排行": "rank",
    "排行榜": "rank",
    "档案": "archive",
    "图鉴": "archive",
    "出栏": "graduate",
    "再养一条": "restart",
    "昵称": "nickname",
    "改名": "nickname",
    "签到": "sign",
    "打卡": "sign",
    "钓鱼": "fishing",
    "更多": "more",
    "救援": "rescue",
    "许愿": "wish",
    "小游戏": "games",
    "猜鱼": "guess",
    "寻宝": "treasure",
    "奇遇": "adventure",
    "游历": "travel",
    "心愿": "heartwish",
    "纪念物": "keepsakes",
    "建设": "build",
    "装修": "build",
    "纪念册": "memorial",
    "合影": "memorial",
    "运动会": "sports",
    "性格": "personality",
    "委托": "weekly",
    "周报": "weekly_reports",
    "日记": "diary",
    "商店": "shop",
    "服饰": "shop",
    "换装": "outfit",
    "试衣间": "outfit",
    "衣柜": "outfit",
    "穿上": "equip",
    "脱下": "unequip",
    "帮助": "help",
}

_DIARY_ACTION_LABELS = {
    "feed": "投喂",
    "snack": "加餐",
    "pet": "逗鱼",
    "clean": "净水",
    "play": "玩耍",
    "play_token": "Token陪玩",
    "weigh": "称重",
    "sign": "签到",
    "fishing": "钓鱼",
    "rescue": "救援",
    "wish": "许愿",
    "sports": "运动会",
    "travel": "游历",
    "adventure": "奇遇",
    "guess": "猜鱼",
    "treasure": "寻宝",
    "build": "建设",
}
_DIARY_EVENT_MARKERS = (
    "遇见老朋友", "梁帝", "找到宝藏", "发现宝藏", "猜中了", "套圈成功", "套中目标",
    "精准命中", "泡泡应声而破", "战利品", "旅行纪念",
)
# 游历机会来自签到、按钮也随签到出现，不要求先打开「小游戏」入口。
_MINIGAME_HANDLERS = {"play", "play_token", "guess", "treasure", "adventure", "sports"}
_RESCUE_ALLOWED_HANDLERS = {"rescue", "panel", "help", "nickname"}

HELP_LINES = (
    "【肥鱼养成记】全群共养一条鱼，把它喂成「大肥鱼」再风光出栏！",
    "· 自动采用平台昵称；未收到昵称时再登记，也可「养鱼 昵称 名字」自定义名号",
    "· 投喂/加餐补饱腹，逗鱼补心情，净水补洁净，玩耍赚体重但耗体力",
    "· 属性随现实时间自然衰减；同一动作连用收益递减，要换着花样来",
    "· 每日「签到」和「钓鱼」可获得白饭、Token；「许愿」消耗白饭换增益",
    "· 求援事件：鱼儿被困时全群点「救援」，凑齐人数有奖励，没人救它会难过",
    "· 「小游戏」查看新玩法：「猜鱼」猜数字（每人冷却30分钟）；「寻宝」三人依次探路/搬石/开箱（全塘冷却60分钟）",
    "· 「奇遇」每天每人一次，选路线收集「纪念物」；「心愿」查看今日全塘共同目标，照料时自动推进",
    "· 「建设」捐材料共建永久装饰；心愿完成时参与者、成功奇遇各得1份材料；「纪念册」翻看历史合影",
    "· 「性格」由本轮照料习惯形成；「运动会」每周参加一次，选项目比拼鱼的状态",
    "· 「委托」查看本周全塘共同目标，照料自动累计；「周报」翻看最近八期已完成记录",
    "· 「商店」用白饭/Token 买新年服饰，「换装」给大肥鱼换装；穿齐主推五件（财神帽、喜庆腮红、红围巾、红披风、小灯笼）切换全套盛装造型",
    "· 毕业出栏按贡献发放奖励；体重≥80 且心情≥60 且养成「大肥鱼」即可出栏",
    "· 饿太久或闷太久它会离家出走——记得常回来看看",
)

END_HINT = {
    "graduated": "大肥鱼已经风光出栏啦。发「再养一条」开始新的养成！",
    "runaway": "这条鱼不辞而别了……发「再养一条」重新开始。",
}

PERIOD_FLAVOR = {
    "清晨": "水面泛着薄薄的金光，它迎着第一缕光游了个早泳。",
    "上午": "阳光晒得水面暖洋洋的，泡泡一串串往上冒。",
    "中午": "它趴在浅水区打了个长长的哈欠。",
    "下午": "水面漂着云的影子，它追着影子啃了两口。",
    "傍晚": "晚霞把水染成了橘子汽水色。",
    "晚上": "水里静悄悄，只剩它吐泡泡的声音。",
    "深夜": "月亮倒映在水里，被它一尾巴拍碎。",
}


@dataclass
class Button:
    """按钮：label 是显示文字，command 是点击后发出的指令文本。"""

    label: str
    command: str


@dataclass
class ActionResult:
    ok: bool = True
    event: str = "message"  # message/panel/game_open/levelup/graduated/runaway/blocked/restart
    title: str = ""
    lines: List[str] = field(default_factory=list)
    deltas: Dict[str, float] = field(default_factory=dict)  # 显示名 -> 变化量
    buttons: List[Button] = field(default_factory=list)
    data: Dict = field(default_factory=dict)


def _period(now_ts: float) -> Tuple[str, str]:
    h = time.localtime(now_ts).tm_hour
    if 5 <= h < 10:
        return "清晨", PERIOD_FLAVOR["清晨"]
    if 10 <= h < 12:
        return "上午", PERIOD_FLAVOR["上午"]
    if 12 <= h < 14:
        return "中午", PERIOD_FLAVOR["中午"]
    if 14 <= h < 18:
        return "下午", PERIOD_FLAVOR["下午"]
    if 18 <= h < 20:
        return "傍晚", PERIOD_FLAVOR["傍晚"]
    if 20 <= h < 23:
        return "晚上", PERIOD_FLAVOR["晚上"]
    return "深夜", PERIOD_FLAVOR["深夜"]


def _note(offline: Dict[str, float], label: str, delta: float) -> None:
    """把衰减记进面板用的"离线变化"，小于 0.5 的抖动忽略。"""
    if abs(delta) >= 0.5:
        offline[label] = round(offline.get(label, 0.0) + delta, 1)


class Pond:
    """一座鱼塘。"""

    def __init__(
        self,
        state: PondState,
        config: Optional[GameConfig] = None,
        clock: Optional[Callable[[], float]] = None,
        rng: Optional[random.Random] = None,
        store: Optional[object] = None,
    ):
        self.state = state
        self.cfg: GameConfig = config or GameConfig()
        self.clock: Callable[[], float] = clock or time.time
        self.rng: random.Random = rng or random.Random()
        self.store = store  # 传入则每次 handle 后自动落盘（鸭子类型，有 .save 即可）

    # -------------------------------------------------- 构造
    @classmethod
    def create(
        cls,
        session_key: str,
        config: Optional[GameConfig] = None,
        clock: Optional[Callable[[], float]] = None,
        rng: Optional[random.Random] = None,
        store: Optional[object] = None,
    ) -> "Pond":
        cfg = config or GameConfig()
        clock = clock or time.time
        rng = rng or random.Random()
        now = clock()
        fish = FishState(
            name=actions.choice(rng, FISH_NAMES),
            weight=cfg.start_weight,
            satiety=cfg.start_satiety,
            mood=cfg.start_mood,
            clean=cfg.start_clean,
            energy=cfg.start_energy,
            born_at=now,
            last_tick=now,
        )
        return cls(PondState(session_key=session_key, fish=fish), cfg, clock, rng, store)

    # -------------------------------------------------- 对外入口
    def handle(
        self, user_id: str, display_name: str, command: str, arg: Optional[str] = None
    ) -> ActionResult:
        handler_key = COMMANDS.get((command or "").strip())
        pending_rescue = self._active_rescue()
        if pending_rescue and handler_key not in _RESCUE_ALLOWED_HANDLERS:
            participants = pending_rescue.get("got", {})
            progress = len(participants)
            need = pending_rescue.get("need", 2)
            lines = [f"🆘 {pending_rescue.get('text', '大肥鱼遇到了突发情况')}"]
            if user_id in participants:
                lines.append(f"你已经来帮忙啦，当前进度 {progress}/{need}，等其他鱼友接力。")
            else:
                lines.append(f"当前救援进度 {progress}/{need}，点下方按钮加入救援。")
            lines.append("大肥鱼脱困前，养成和小游戏暂时暂停。")
            result = ActionResult(
                ok=False,
                title="先解救大肥鱼",
                lines=lines,
                buttons=[Button("🛟 救援", "养鱼 救援")],
            )
        elif handler_key is None:
            result = self._do_help()
        elif handler_key in _MINIGAME_HANDLERS and not self.state.minigames_unlocked:
            result = ActionResult(
                ok=False,
                title="先打开小游戏",
                lines=["请先打开「🎮 小游戏」入口，再选择想玩的项目。"],
                buttons=[Button("🎮 打开小游戏", "养鱼 小游戏"), Button("📚 更多", "养鱼 更多")],
            )
        else:
            result = getattr(self, f"_do_{handler_key}")(user_id, display_name, arg)

        active_rescue = self._active_rescue()
        if active_rescue:
            # 按钮把纯指令填进输入框；带标记的救援指令只用于校验旧版卡片。
            result.buttons = [Button("🛟 救援", "养鱼 救援")]
        elif self.state.pending_rescue is not None:
            result.buttons = [
                button for button in result.buttons if button.command != "养鱼 救援"
            ]
        if result.ok and self._diary_action_completed(handler_key, arg, result, user_id):
            self._record_daily_diary(handler_key, result)
            self._append_next_step_prompt(handler_key, arg, user_id, result)
            if not self._has_incomplete_interaction() and not any(
                button.command == "养鱼 日记" for button in result.buttons
            ):
                result.buttons.append(Button("📔 大肥鱼日记", "养鱼 日记"))
        if self.store is not None:
            self.store.save(self.state)
        return result

    def _active_rescue(self) -> Optional[Dict]:
        rescue = self.state.pending_rescue
        if rescue and self.state.status == "alive" and self.clock() < rescue.get("expires", 0):
            return rescue
        return None

    def _diary_action_completed(
        self, handler_key: Optional[str], arg: Optional[str], result, user_id: str
    ) -> bool:
        if handler_key not in _DIARY_ACTION_LABELS:
            return False
        if handler_key == "rescue":
            return result.title == "救援成功"
        if handler_key == "play_token":
            return False
        if handler_key == "play":
            return bool(arg) and self.state.pending_play is None
        if handler_key == "guess":
            return bool(arg) and user_id not in self.state.pending_guess
        if handler_key == "treasure":
            return bool(arg) and self.state.pending_treasure is None
        if handler_key == "travel":
            return self.state.pending_travel is None and (
                bool(arg) or result.title == "隐藏游历：梁帝"
            )
        if handler_key == "adventure":
            return bool(arg) and self.state.pending_adventure is None
        if handler_key == "sports":
            return bool(arg) and not result.title.endswith("选择训练策略")
        if handler_key == "build":
            return bool(arg)
        return True

    def _has_incomplete_interaction(self) -> bool:
        state = self.state
        now = self.clock()
        return bool(
            (state.pending_play and now - state.pending_play.get("opened_at", 0)
             <= self.cfg.play.pending_timeout_min * 60)
            or any(game.get("expires", 0) > now for game in state.pending_guess.values())
            or (state.pending_treasure and state.pending_treasure.get("expires", 0) > now)
            or self._active_rescue()
            or (state.pending_adventure and state.pending_adventure.get("expires", 0) > now)
            or (state.pending_travel and state.pending_travel.get("expires", 0) > now)
        )

    def _ensure_daily_diary(self) -> Dict:
        today = time.strftime("%Y-%m-%d", time.localtime(self.clock()))
        summary = self.state.daily_diary
        if (
            not isinstance(summary, dict)
            or summary.get("day") != today
            or not isinstance(summary.get("counts"), dict)
            or not isinstance(summary.get("highlights"), list)
            or not isinstance(summary.get("stats"), dict)
        ):
            summary = {"day": today, "counts": {}, "highlights": [], "stats": {}}
            self.state.daily_diary = summary
        return summary

    def _record_daily_diary(self, handler_key: str, result: ActionResult) -> None:
        summary = self._ensure_daily_diary()
        label = _DIARY_ACTION_LABELS[handler_key]
        summary["counts"][label] = summary["counts"].get(label, 0) + 1
        fish = self.state.fish
        summary["stats"] = {
            "name": fish.name,
            "satiety": round(fish.satiety),
            "mood": round(fish.mood),
            "clean": round(fish.clean),
            "energy": round(fish.energy),
            "weight": round(fish.weight, 1),
        }
        highlights = summary["highlights"]
        for line in result.lines:
            if any(marker in line for marker in _DIARY_EVENT_MARKERS):
                highlight = str(line)[:100]
                if highlight not in highlights and len(highlights) < 5:
                    highlights.append(highlight)

    def _do_diary(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        if self.state.status == "ended":
            return self._settlement_result()
        if self._has_incomplete_interaction():
            return ActionResult(
                ok=False,
                title="互动还没结束",
                lines=["当前还有互动正在进行，先把它完成，日记会在流程结束后出现。"],
                buttons=self._main_buttons(uid),
            )
        summary = self._ensure_daily_diary()
        counts = summary["counts"]
        if not counts:
            return ActionResult(
                ok=False,
                title="大肥鱼的今日手记",
                lines=["今天还没有互动，等鱼友来陪我玩一会儿吧。"],
                buttons=[Button("📚 更多", "养鱼 更多")],
            )

        stats = summary["stats"]
        total = sum(counts.values())
        action_items = list(counts.items())
        actions_text = "、".join(
            f"{label} {count} 次" for label, count in action_items[:3]
        )
        if len(action_items) > 3:
            other_count = sum(count for _, count in action_items[3:])
            actions_text += f"、其他玩法 {other_count} 次"
        if summary["highlights"]:
            memory = "最让我记住的是：" + "；".join(
                highlight[:20] for highlight in summary["highlights"][:2]
            )
        else:
            memory = "今天没有特别事件，大家的陪伴也很珍贵。"
        mood = stats["mood"]
        feeling = "现在心情很不错" if mood >= 75 else "现在心情还算平静" if mood >= 40 else "现在有点低落"
        lines = [
            f"今天的鱼塘很热闹，我是「{stats['name']}」。大家一共和我互动了 {total} 次：{actions_text}。每次熟悉的脚步停在池边，我都会摇摇尾巴，欢迎大家来陪我。",
            f"{memory} 我把这些真实发生的小事收进今天的记忆里。鱼塘的日子不一定每天都轰轰烈烈，能和大家一起慢慢长大，对我来说就已经很珍贵。",
            f"最后一次互动时，我的状态是：饱腹 {stats['satiety']}，心情 {mood}，水质 {stats['clean']}，活力 {stats['energy']}，体重 {stats['weight']}。{feeling}。谢谢大家今天来看我，明天也欢迎来鱼塘打个招呼。",
        ]
        return ActionResult(
            title="大肥鱼的今日手记",
            lines=lines,
            buttons=[Button("📚 更多", "养鱼 更多")],
        )

    def chat_reward(self, user_id: str, display_name: str) -> Optional[str]:
        """对已触发聊天互动的鱼友抽奖；返回奖励名，未中奖返回 None。"""
        user = self._user(user_id, display_name)
        now = self.clock()
        day = datetime.fromtimestamp(now).date().isoformat()
        if user.chat_reward_day != day:
            user.chat_reward_day = day
            user.chat_reward_count = 0
        reward = None
        last = user.last_chat_attempt_at
        if user.chat_reward_count < 2 and (last is None or now - last >= 1800):
            user.last_chat_attempt_at = now
            if self.rng.random() < 0.2:
                reward = self.rng.choice(("rice", "token"))
                if reward == "rice":
                    user.rice += 1
                else:
                    user.tokens += 1
                user.chat_reward_count += 1
        if self.store is not None:
            self.store.save(self.state)
        return reward

    def pond_level(self) -> int:
        step = self.cfg.pond_level_exp_step
        if step <= 0:
            return 0
        return min(self.cfg.pond_level_max, self.state.community_exp // step)

    # -------------------------------------------------- 时间推进
    def _touch(self) -> Dict[str, float]:
        """推进自然衰减，检查离家出走与玩耍超时。返回这段时间的属性变化。"""
        st = self.state
        fish = st.fish
        now = self.clock()
        last_tick = fish.last_tick
        previous_satiety = fish.satiety
        previous_mood = fish.mood
        satiety_decay = 0.0
        mood_decay = 0.0
        rescue = st.pending_rescue
        rescue_active = bool(
            rescue and st.status == "alive" and now < rescue.get("expires", 0)
        )
        offline: Dict[str, float] = {}
        if st.status == "alive":
            dt_h = max(0.0, (now - last_tick) / 3600.0)
            if dt_h > 0:
                mult = growth.decay_multiplier(
                    growth.level_from_exp(fish.exp), self.pond_level(), self.cfg
                )
                satiety_decay = self.cfg.decay_satiety * mult
                mood_decay = self.cfg.decay_mood * mult
                b = fish.satiety
                fish.satiety = actions.clamp(fish.satiety - self.cfg.decay_satiety * dt_h * mult)
                _note(offline, "饱腹", fish.satiety - b)
                b = fish.mood
                fish.mood = actions.clamp(fish.mood - self.cfg.decay_mood * dt_h * mult)
                _note(offline, "心情", fish.mood - b)
                b = fish.clean
                fish.clean = actions.clamp(fish.clean - self.cfg.decay_clean * dt_h * mult)
                _note(offline, "洁净", fish.clean - b)
                b = fish.energy
                fish.energy = actions.clamp(fish.energy + self.cfg.regen_energy * dt_h)
                _note(offline, "活力", fish.energy - b)
        if st.status == "alive":
            if fish.satiety <= 0:
                if fish.hunger_zero_since is None:
                    fish.hunger_zero_since = (
                        last_tick + previous_satiety / satiety_decay * 3600
                        if previous_satiety > 0 and satiety_decay > 0
                        else last_tick
                    )
            else:
                fish.hunger_zero_since = None
            if fish.mood <= 0:
                if fish.mood_zero_since is None:
                    fish.mood_zero_since = (
                        last_tick + previous_mood / mood_decay * 3600
                        if previous_mood > 0 and mood_decay > 0
                        else last_tick
                    )
            else:
                fish.mood_zero_since = None
            if (
                fish.hunger_zero_since is not None
                and now - fish.hunger_zero_since >= self.cfg.hunger_zero_grace_hours * 3600
            ):
                self._end("runaway", now, force_grade="C")
            elif (
                fish.mood_zero_since is not None
                and now - fish.mood_zero_since >= self.cfg.mood_zero_grace_hours * 3600
            ):
                self._end("runaway", now, force_grade="C")
        # 求援事件过期：无人救援，鱼心情受挫
        if rescue and not rescue_active:
            rescue_end = rescue.get("expires", now)
            self._resume_pending_interactions(rescue, rescue_end)
            st.pending_rescue = None
            if st.status == "alive":
                b = fish.mood
                fish.mood = actions.clamp(fish.mood - self.cfg.rescue.expire_mood_loss)
                _note(offline, "心情", fish.mood - b)
        if not rescue_active:
            if (
                st.pending_play
                and now >= st.pending_play.get(
                    "expires",
                    st.pending_play.get("opened_at", 0) + self.cfg.play.pending_timeout_min * 60,
                )
            ):
                st.pending_play = None
            for uid, game in list(st.pending_guess.items()):
                if now >= game["expires"]:
                    del st.pending_guess[uid]
            if st.pending_treasure and now >= st.pending_treasure["expires"]:
                st.pending_treasure = None
            if st.pending_adventure and now >= st.pending_adventure["expires"]:
                st.pending_adventure = None
            if st.pending_travel and now >= st.pending_travel["expires"]:
                st.pending_travel = None
        fish.last_tick = now
        return offline

    def _resume_pending_interactions(self, rescue: Dict, rescue_end: float) -> None:
        started_at = rescue.get(
            "started_at", rescue.get("expires", rescue_end) - self.cfg.rescue.expire_min * 60
        )
        paused = max(0.0, rescue_end - started_at)
        if self.state.pending_play:
            game = self.state.pending_play
            opened_at = game.get("opened_at", started_at)
            game["opened_at"] = opened_at + paused
            game["expires"] = game.get(
                "expires", opened_at + self.cfg.play.pending_timeout_min * 60
            ) + paused
        for game in (
            *self.state.pending_guess.values(),
            self.state.pending_treasure,
            self.state.pending_adventure,
            self.state.pending_travel,
        ):
            if game:
                game["expires"] = game.get("expires", rescue_end) + paused

    # -------------------------------------------------- 小工具
    def _user(self, uid: str, name: str) -> UserInfo:
        u = self.state.users.get(uid)
        if u is None:
            # 收到平台昵称直接登记，缺失时才引导。
            u = UserInfo(display_name=name or "", nick_set=bool(name), rice=self.cfg.start_rice)
            self.state.users[uid] = u
        elif name and not u.nick_set:
            u.display_name = name  # 平台后来补了昵称且未主动登记 → 采用
            u.nick_set = True
        return u

    def _nick_gate(self, user: UserInfo) -> Optional[ActionResult]:
        if user.nick_set:
            return None
        r = ActionResult(
            ok=False,
            event="need_nick",
            title="初次见面",
            lines=[
                "第一次见面，先登记一下～",
                "直接回复你的名字就行（12 字以内），",
                "也可以发「养鱼 昵称 名字」。",
                "之后喂养和排行榜都记在这个名字下。",
            ],
        )
        r.buttons = [Button("养鱼", "养鱼"), Button("帮助", "养鱼 帮助")]
        return r

    def _top_keeper(self) -> Optional[Tuple[str, int]]:
        best = None
        for u in self.state.users.values():
            if u.intimacy > 0 and (best is None or u.intimacy > best[1]):
                best = (u.display_name or "匿名鱼友", u.intimacy)
        return best

    def _eligible(self) -> bool:
        fish = self.state.fish
        return (
            growth.level_from_exp(fish.exp) >= len(STAGE_NAMES)
            and fish.weight >= self.cfg.graduate_weight
            and fish.mood >= self.cfg.graduate_mood
        )

    def _daily_cooldown_labels(self, uid: str) -> List[str]:
        cooldowns = (
            ("投喂", "feed", self.cfg.feed.cooldown_min),
            ("加餐", "snack", self.cfg.snack.cooldown_min),
            ("逗鱼", "pet", self.cfg.pet.cooldown_min),
            ("净水", "clean", self.cfg.clean.cooldown_min),
            ("钓鱼", "fishing", self.cfg.fishing.cooldown_min),
        )
        return [
            label
            for label, key, minutes in cooldowns
            if uid in self.state.users
            and self._cooldown_left(key, minutes, self.state.users[uid]) > 0
        ]

    def _daily_buttons(
        self,
        uid: Optional[str] = None,
        exclude: Optional[str] = None,
        include_minigames: bool = True,
    ) -> List[Button]:
        user = self.state.users.get(uid) if uid else None
        buttons = [
            Button("🍚 投喂", "养鱼 投喂"),
            Button("🍙 加餐", "养鱼 加餐"),
            Button("🫧 逗鱼", "养鱼 逗鱼"),
            Button("💧 净水", "养鱼 净水"),
            Button("📅 签到", "养鱼 签到"),
            Button("🎣 钓鱼", "养鱼 钓鱼"),
            Button("✨ 许愿", "养鱼 许愿"),
        ]

        if include_minigames and self.state.minigames_unlocked:
            buttons.extend([
                Button("🎯 玩耍", "养鱼 玩耍"),
                Button("🎮 Token陪玩", "养鱼 Token陪玩"),
            ])
        if include_minigames and any(
            candidate.travel_tickets > 0
            for candidate in ([user] if user else self.state.users.values())
        ):
            buttons.append(Button("🧭 游历", "养鱼 游历"))

        if exclude:
            buttons = [button for button in buttons if button.command != f"养鱼 {exclude}"]
        return buttons

    def _main_buttons(
        self, uid: Optional[str] = None, exclude: Optional[str] = None
    ) -> List[Button]:
        btns = self._daily_buttons(uid, exclude=exclude)
        btns.extend([
            Button("🏮 商店", "养鱼 商店"),
            Button("📚 更多", "养鱼 更多"),
        ])
        pr = self.state.pending_rescue
        if self.state.status == "alive" and pr and (not uid or uid not in pr.get("got", {})):
            btns.append(Button("🛟 救援", "养鱼 救援"))
        if self._eligible():
            btns.append(Button("🎓 出栏", "养鱼 出栏"))
        return btns

    def _game_result_buttons(self) -> List[Button]:
        return [
            *self._daily_buttons(),
            Button("🎮 小游戏", "养鱼 小游戏"),
            Button("📚 更多", "养鱼 更多"),
        ]

    def _result_buttons(self, completed: str, uid: Optional[str] = None) -> List[Button]:
        """Keep shared actions visible after one member uses an interaction."""
        return self._main_buttons()

    def _post_interaction_prompt(self, completed: str, uid: str) -> Optional[str]:
        buttons = self._main_buttons()
        commands = {button.command for button in buttons}
        done = {
            "feed": "刚才陪我吃了饭",
            "snack": "刚才给我加了餐",
            "pet": "刚才逗得我直摇尾巴",
            "clean": "刚才帮我把水换清了",
            "play": "刚才陪我玩了套圈",
            "play_token": "刚才用 Token 陪我玩了套圈",
            "guess": "刚才一起猜了我的小心思",
            "treasure": "刚才和鱼友们一起找了宝箱",
            "travel": "刚才带我出去逛了一圈",
            "adventure": "刚才陪我经历了一场奇遇",
            "sports": "刚才陪我在运动会上热闹了一场",
            "sign": "刚才来给我签到了",
            "fishing": "刚才陪我钓了钓鱼",
            "wish": "刚才和我一起许了个愿",
            "rescue": "刚才帮我从麻烦里脱身",
            "build": "刚才帮鱼塘添了新东西",
        }.get(completed)
        completed_command = {
            "feed": "养鱼 投喂",
            "snack": "养鱼 加餐",
            "pet": "养鱼 逗鱼",
            "clean": "养鱼 净水",
            "sign": "养鱼 签到",
            "fishing": "养鱼 钓鱼",
            "wish": "养鱼 许愿",
        }.get(completed)
        group_users = list(self.state.users.values())
        cooldowns = self._cooldown_minutes()
        available = [
            label
            for command, label, key, rice_cost in (
                ("养鱼 投喂", "再陪我吃一口", "feed", self.cfg.feed.rice_cost),
                ("养鱼 加餐", "给我加点餐", "snack", self.cfg.snack.cost),
                ("养鱼 逗鱼", "再逗我玩一会儿", "pet", 0),
                ("养鱼 净水", "帮我收拾下鱼塘", "clean", 0),
            )
            if command in commands and command != completed_command
            and any(
                user.rice >= rice_cost and self._cooldown_left(key, cooldowns[key], user) <= 0
                for user in group_users
            )
        ]
        today = time.strftime("%Y-%m-%d", time.localtime(self.clock()))
        if completed_command != "养鱼 签到" and (
            not group_users or any(user.last_sign_day != today for user in group_users)
        ):
            available.insert(0, "和还没签到的鱼友签个到，攒下游历机会")
        if completed_command != "养鱼 钓鱼" and (
            not group_users
            or any(
                self._cooldown_left("fishing", self.cfg.fishing.cooldown_min, user) <= 0
                for user in group_users
            )
        ):
            available.append("陪我去钓钓鱼，看看今天能捞到什么")
        if completed_command != "养鱼 许愿" and any(
            user.rice >= self.cfg.wish.cost for user in group_users
        ):
            available.append("用白饭陪我许个愿")
        if "养鱼 更多" in commands:
            if not self.state.minigames_unlocked:
                available.append("点更多里的小游戏先打开入口，再挑一种玩法试试看")
            else:
                available.append("点更多里的小游戏看看猜鱼、寻宝或奇遇还能怎么玩")
        if completed == "travel" and self.state.pending_travel is None and any(
            user.travel_tickets > 0 for user in group_users
        ):
            available.insert(0, "再带我出门游历")
        if completed == "adventure":
            user = self.state.users.get(uid)
            if user and user.last_adventure_day != time.strftime(
                "%Y-%m-%d", time.localtime(self.clock())
            ):
                available.insert(0, "带我去看看今天会遇到什么奇遇")
            elif user and self.state.pending_adventure is None:
                available.insert(0, "虽然今天的奇遇讲完啦，我们还可以去钓鱼、玩耍或照料鱼塘")
        if not done or not available:
            return None
        return f"{done}。我还可以{'、'.join(available[:3])}，点上面的按钮继续陪我玩吧～"

    def _append_next_step_prompt(
        self, handler_key: Optional[str], arg: Optional[str], uid: str, result
    ) -> None:
        if handler_key == "play":
            completed = bool(arg) and self.state.pending_play is None
        elif handler_key == "guess":
            completed = bool(arg) and uid not in self.state.pending_guess
        elif handler_key == "treasure":
            completed = bool(arg) and self.state.pending_treasure is None
        elif handler_key == "travel":
            completed = self.state.pending_travel is None and (
                bool(arg) or result.title == "隐藏游历：梁帝"
            )
        elif handler_key == "adventure":
            completed = bool(arg) and self.state.pending_adventure is None
        elif handler_key == "sports":
            completed = bool(arg) and not result.title.endswith("选择训练策略")
        elif handler_key == "build":
            completed = bool(arg)
        elif handler_key == "sign":
            completed = result.title == "每日打卡"
        elif handler_key == "rescue":
            completed = result.title == "救援成功"
        else:
            completed = handler_key in _DIARY_ACTION_LABELS and handler_key not in {
                "play_token", "guess", "treasure", "travel", "adventure", "sports", "build"
            }
        if completed and not self._active_rescue():
            prompt = self._post_interaction_prompt(handler_key, uid)
            if prompt:
                result.lines.append(prompt)

    def _do_more(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        if self.state.status == "ended":
            return self._ended_more()
        if (arg or "").strip() == "日常":
            buttons = self._daily_buttons()
            cooling = self._daily_cooldown_labels(uid)
            if cooling:
                lines = [
                    f"你刚才陪我玩过「{'、'.join(cooling)}」，先歇一小会儿～",
                    "照料、小游戏和游历入口都在按钮上，其他鱼友也能继续陪我玩！",
                ]
            else:
                needs = []
                if self.state.fish.satiety < 85:
                    needs.append("肚子有点空")
                if self.state.fish.mood < 85:
                    needs.append("有点无聊")
                if self.state.fish.clean < 85:
                    needs.append("想把水弄干净")

                if needs:
                    lines = [f"我现在{'、'.join(needs)}，来陪我做点什么吧～按钮还在，大家都可以来试试！"]
                else:
                    today = time.strftime("%Y-%m-%d", time.localtime(self.clock()))
                    group_users = list(self.state.users.values())
                    available = []
                    if not group_users or any(user.last_sign_day != today for user in group_users):
                        available.append("还没签到的鱼友可以来签个到")
                    if self._cooldown_left("fishing", self.cfg.fishing.cooldown_min) <= 0:
                        available.append("陪我钓钓鱼")
                    if any(user.rice >= self.cfg.wish.cost for user in group_users):
                        available.append("和我许个愿")
                    if self.state.minigames_unlocked:
                        available.append("去小游戏看看新玩法")
                    if available:
                        lines = [f"我今天状态不错，{ '、'.join(available) }，还想继续和大家玩～"]
                    else:
                        lines = [
                            "我今天状态不错，暂时没有急着照料的地方，去小游戏看看还能怎么玩吧～"
                        ]
            buttons.extend([
                Button("🎮 小游戏", "养鱼 小游戏"),
                Button("📚 更多", "养鱼 更多"),
            ])
            return ActionResult(title="日常互动", lines=lines, buttons=buttons)

        buttons = [
            Button("⚖️ 称重", "养鱼 称重"),
            Button("🏆 排行", "养鱼 排行"),
            Button("📖 档案", "养鱼 档案"),
            Button("🐟 看看鱼塘", "养鱼"),
            Button("🏮 新衣铺", "养鱼 商店"),
            Button("🧥 换装", "养鱼 换装"),
        ]
        diary = self.state.daily_diary or {}
        today = time.strftime("%Y-%m-%d", time.localtime(self.clock()))
        if (
            not self._has_incomplete_interaction()
            and diary.get("day") == today
            and diary.get("counts")
        ):
            buttons.append(Button("📔 大肥鱼日记", "养鱼 日记"))
        buttons.extend([
            Button("🍚 日常互动", "养鱼 更多 日常"),
            Button("🎮 小游戏", "养鱼 小游戏"),
        ])
        return ActionResult(
            title="更多功能",
            lines=[
                "想看看我长了多重、谁最常来陪我，或翻翻以前的鱼塘故事？"
                "入口都在这里，也可以从下面继续日常互动和小游戏～"
            ],
            buttons=buttons,
        )

    def _end_buttons(self) -> List[Button]:
        return [
            Button("再养一条", "养鱼 再养一条"),
            Button("更多", "养鱼 更多"),
        ]

    def _ended_more(self) -> ActionResult:
        return ActionResult(
            title="鱼塘往事",
            lines=["这一轮已经收进鱼塘记录，想回看大家的陪伴，或开始新的故事？"],
            buttons=[
                Button("🏆 排行", "养鱼 排行"),
                Button("📖 档案", "养鱼 档案"),
                Button("📚 纪念册", "养鱼 纪念册"),
                Button("🐟 再养一条", "养鱼 再养一条"),
            ],
        )

    def _ended_gate(self) -> Optional[ActionResult]:
        if self.state.status == "ended":
            r = ActionResult(
                ok=False,
                event="blocked",
                title="这段故事已经完结",
                lines=[END_HINT.get(self.state.end_reason or "", END_HINT["runaway"])],
            )
            r.buttons = self._end_buttons()
            return r
        return None

    def _care_gate(self, uid: str, name: str) -> Tuple[Optional[UserInfo], Optional[ActionResult]]:
        self._touch()
        gate = self._ended_gate()
        if gate is not None:
            return None, gate
        user = self._user(uid, name)
        gate = self._nick_gate(user)
        if gate is not None:
            return None, gate
        self._ensure_heartwish(uid)
        return user, None

    def _cooldown_minutes(self) -> Dict[str, int]:
        c = self.cfg
        return {
            "feed": c.feed.cooldown_min,
            "snack": c.snack.cooldown_min,
            "pet": c.pet.cooldown_min,
            "clean": c.clean.cooldown_min,
            "play": c.play.cooldown_min,
            "weigh": c.weigh.cooldown_min,
            "fishing": c.fishing.cooldown_min,
            "treasure": c.treasure.cooldown_min,
        }

    def _cooldown_left(self, key: str, minutes: int, user: Optional[UserInfo] = None) -> float:
        if minutes <= 0:
            return 0.0
        last = self.state.fish.cooldowns.get(key, 0.0)
        if user is not None:
            last = max(last, user.cooldowns.get(key, 0.0))
        return max(0.0, minutes * 60 - (self.clock() - last))

    def _cd_busy(self, label: str, remain_sec: float) -> ActionResult:
        minutes = max(1, math.ceil(remain_sec / 60))
        flavor = {
            "投喂": "我刚吃完这口，先让我慢慢消化吧。",
            "加餐": "小肚子要休息一下，吃太急会撑到的。",
            "逗鱼": "刚刚被你逗得尾巴都摇酸啦。",
            "净水": "刚换好水，等水草和泡泡安静一下。",
            "玩耍": "刚才玩得太投入了，让我躺一会儿吧。",
            "称重": "刚称过啦，我想先躲开秤一会儿。",
            "钓鱼": "鱼竿还在水里晃呢，等浮漂安静下来。",
            "猜鱼": "刚刚动了太多脑筋，我得缓缓。",
            "寻宝": "刚探过路啦，让宝箱再准备一会儿。",
        }.get(label, "我先歇一小会儿，等会儿再继续。")
        r = ActionResult(
            ok=False,
            title="大肥鱼的悄悄话",
            lines=[
                flavor,
                f"再等约 {minutes} 分钟就可以「{label}」啦。",
                "你可以先看看鱼塘，或者去小游戏玩一局。",
            ],
        )
        r.buttons = [Button("📚 更多", "养鱼 更多"), Button("🎮 小游戏", "养鱼 小游戏")]
        return r

    def _repeat_mult(self, key: str) -> float:
        fish = self.state.fish
        same = fish.last_action == key
        return actions.repeat_multiplier(self.cfg, fish.repeat_count if same else 0)

    def _maybe_spawn_rescue(self, now: float, lines: List[str]) -> None:
        """照料动作后按概率刷出求援事件（同一时间只有一个）。"""
        rc = self.cfg.rescue
        if rc.chance <= 0 or self.state.pending_rescue is not None or self.state.status != "alive":
            return
        if self.rng.random() >= rc.chance:
            return
        kind, text = actions.choice(self.rng, actions.RESCUE_KINDS)
        need = min(3, max(2, int(rc.need)))
        self.state.pending_rescue = {
            "kind": kind,
            "text": text,
            "need": need,
            "got": {},
            "started_at": now,
            "token": secrets.token_hex(8),
            "expires": now + rc.expire_min * 60,
        }
        lines.append(
            f"🆘 突发事件：{text}！需要 {need} 位鱼友救援"
            f"（{rc.expire_min} 分钟内点「救援」参与）"
        )

    def _commit(
        self,
        user: UserInfo,
        key: str,
        deltas: Dict[str, float],
        lines: List[str],
        exp_gain: int,
        title: str,
        event: str = "message",
        intimacy_gain: float = 1.0,
    ) -> ActionResult:
        """照料动作的公共收尾：冷却/递减/群进度/亲密/补贴/升级/按钮。"""
        fish = self.state.fish
        now = self.clock()
        uid = next(k for k, u in self.state.users.items() if u is user)
        stats = self.state.round_stats.setdefault(uid, {})
        category = {
            "clean": "clean",
            "adventure": "adventure",
            "feed": "feed",
            "snack": "feed",
            "pet": "pet",
            "play": "play",
        }.get(key)
        did_care = bool(
            category and any(deltas.get(k, 0) > 0 for k in ("饱腹", "心情", "洁净", "体重"))
        )
        if did_care:
            stats["care"] = stats.get("care", 0) + 1
            stats[category] = stats.get(category, 0) + 1
        if did_care:
            user.last_care_at = now
        self._progress_weekly(uid, key, deltas, lines)
        self._progress_heartwish(user, key, deltas, lines)
        if self._cooldown_minutes().get(key, 0):
            user.cooldowns[key] = now
        if fish.last_action == key:
            fish.repeat_count += 1
        else:
            fish.last_action, fish.repeat_count = key, 1
        self.state.community_exp += 1
        user.total_interactions += 1
        if intimacy_gain:
            user.intimacy += intimacy_gain
            deltas["亲密"] = deltas.get("亲密", 0.0) + intimacy_gain
        self._maybe_spawn_rescue(now, lines)
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        if user.last_bonus_day != day:
            user.last_bonus_day = day
            user.rice += self.cfg.daily_bonus_snacks
            deltas["白饭"] = deltas.get("白饭", 0.0) + self.cfg.daily_bonus_snacks
            lines.append(f"顺手领了今日喂鱼补贴：白饭 +{self.cfg.daily_bonus_snacks}")
        lv_before = growth.level_from_exp(fish.exp)
        if exp_gain:
            fish.exp += int(exp_gain)
            deltas["经验"] = float(exp_gain)
        lv_after = growth.level_from_exp(fish.exp)
        if lv_after > lv_before:
            lines.append(f"叮！进阶成「{growth.stage_name(lv_after)}」啦！")
            event = "levelup"
        if self._eligible():
            lines.append("它已经养成了大肥鱼！随时可以「出栏」毕业。")
        r = ActionResult(
            ok=True,
            event=event,
            title=title,
            lines=lines,
            deltas={k: round(v, 1) for k, v in deltas.items()},
        )
        r.buttons = self._result_buttons(key, uid)
        return r

    # -------------------------------------------------- 面板
    def _do_panel(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        offline = self._touch()
        st = self.state
        if st.status == "ended":
            return self._settlement_result()
        user = self._user(uid, name)
        gate = self._nick_gate(user)
        if gate is not None:
            return gate
        fish = st.fish
        lv = growth.level_from_exp(fish.exp)
        stage = growth.stage_name(lv)
        cur, need = growth.exp_progress(fish.exp)
        pname, pflavor = _period(self.clock())
        step = self.cfg.pond_level_exp_step
        keeper = self._top_keeper()
        r = ActionResult(event="panel", title=f"{fish.name} · {stage}", lines=[pflavor])
        personality = self._personality()
        r.lines.append("性格：" + (personality or "慢慢熟悉中"))
        quest = self._ensure_weekly(uid)
        r.lines.append(
            f"本周委托：{'已完成' if quest['done'] else '进行中'}，发「委托」查看剩余目标。"
        )
        wish = self._ensure_heartwish(uid)
        r.lines.append(
            f"💭 {wish['title']}（{len(wish['got'])}/{wish['goal']}，{'已完成' if wish['done'] else '进行中'}）"
        )
        if st.pending_adventure:
            r.lines.append(
                f"🌊 {st.pending_adventure['name']}的奇遇进行中，点「更多 → 小游戏 → 鱼塘奇遇」查看。"
            )
        me = self.state.users.get(uid)
        if me:
            r.lines.append(f"你的道具：白饭 {me.rice} · Token {me.tokens} · 绝版海苔 {me.snacks}")
            r.lines.append(f"游历机会：{me.travel_tickets} 次（签到存满 {self.cfg.sign.ticket_cap} 次后不再新增，旧机会保留）")
        outfit = costumes.normalize_outfit(getattr(st, "outfit", None))
        if outfit:
            r.lines.append("🏮 当前装扮：" + costumes.outfit_summary(outfit))
        else:
            r.lines.append("🏮 当前装扮：还没换装，发「商店」逛逛新衣铺")
        pr = st.pending_rescue
        if pr and st.status == "alive":
            r.lines.append(
                f"🆘 求援进行中：{pr['text']}"
                f"（{len(pr.get('got', {}))}/{pr['need']}）点「救援」参与"
            )
        r.data = {
            "name": fish.name,
            "level": lv,
            "stage": stage,
            "exp_cur": cur,
            "exp_need": need,
            "satiety": round(fish.satiety),
            "mood": round(fish.mood),
            "clean": round(fish.clean),
            "energy": round(fish.energy),
            "weight": round(fish.weight, 1),
            "max_weight": self.cfg.max_weight,
            "period": pname,
            "pond_level": self.pond_level(),
            "pond_exp_cur": st.community_exp % step if step else 0,
            "pond_exp_need": step,
            "offline": offline,
            "nick": me.display_name if me else "",
            "nick_set": bool(me.nick_set) if me else False,
            "top_keeper": keeper[0] if keeper else None,
            "top_intimacy": keeper[1] if keeper else 0,
            "eligible": self._eligible(),
        }
        r.buttons = self._main_buttons(uid)
        return r

    # -------------------------------------------------- 照料动作
    def _do_feed(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        user, gate = self._care_gate(uid, name)
        if gate is not None:
            return gate
        f = self.cfg.feed
        fish = self.state.fish
        remain = self._cooldown_left("feed", f.cooldown_min, user)
        if remain:
            return self._cd_busy("投喂", remain)
        if user.rice < f.rice_cost:
            r = ActionResult(
                ok=False,
                title="白饭不够了",
                lines=[f"投喂需要白饭 ×{f.rice_cost}，签到后去「游历」或「钓鱼」都能获得。"],
            )
            r.buttons = self._main_buttons()
            return r
        user.rice -= f.rice_cost
        deltas: Dict[str, float] = {}
        deltas["白饭"] = -float(f.rice_cost)
        lines: List[str] = []
        if fish.satiety >= f.overfeed_threshold:
            fish.weight = max(0.0, fish.weight - f.overfeed_weight_loss)
            fish.mood = actions.clamp(fish.mood - f.overfeed_mood_loss)
            deltas["体重"] = -f.overfeed_weight_loss
            deltas["心情"] = -f.overfeed_mood_loss
            lines.append(actions.choice(self.rng, actions.FEED_OVER))
            exp_gain = f.overfeed_exp
        else:
            mult = self._repeat_mult("feed")
            before = fish.satiety
            fish.satiety = actions.clamp(fish.satiety + f.satiety_gain * mult)
            deltas["饱腹"] = fish.satiety - before
            before_e = fish.energy
            fish.energy = actions.clamp(fish.energy + f.energy_gain)
            deltas["活力"] = fish.energy - before_e
            dirty = fish.clean < self.cfg.dirty_clean_threshold
            wg = round(
                self.rng.uniform(f.weight_min, f.weight_max)
                * mult
                * (self.cfg.dirty_growth_penalty if dirty else 1.0),
                1,
            )
            fish.weight = min(self.cfg.max_weight, fish.weight + wg)
            deltas["体重"] = wg
            lines.append(actions.choice(self.rng, actions.FEED_OK))
            if dirty:
                lines.append("（水有点脏，它胃口打了对折——先「净水」吧）")
            exp_gain = f.exp
        return self._commit(user, "feed", deltas, lines, exp_gain, title="投喂")

    def _do_snack(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        user, gate = self._care_gate(uid, name)
        if gate is not None:
            return gate
        s = self.cfg.snack
        remain = self._cooldown_left("snack", s.cooldown_min, user)
        if remain:
            return self._cd_busy("加餐", remain)
        if user.rice < s.cost:
            r = ActionResult(
                ok=False,
                title="库存不足",
                lines=[f"白饭不够了……加餐需要白饭 {s.cost} 份，可通过签到、钓鱼和游历获得。"],
            )
            r.buttons = self._main_buttons()
            return r
        user.rice -= s.cost
        mult = self._repeat_mult("snack")
        fish = self.state.fish
        bs, bm = fish.satiety, fish.mood
        fish.satiety = actions.clamp(fish.satiety + s.satiety_gain * mult)
        fish.mood = actions.clamp(fish.mood + s.mood_gain * mult)
        deltas = {"饱腹": fish.satiety - bs, "心情": fish.mood - bm, "白饭": -float(s.cost)}
        lines = [actions.choice(self.rng, actions.SNACK_OK)]
        return self._commit(user, "snack", deltas, lines, s.exp, title="加餐")

    def _do_pet(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        user, gate = self._care_gate(uid, name)
        if gate is not None:
            return gate
        p = self.cfg.pet
        remain = self._cooldown_left("pet", p.cooldown_min, user)
        if remain:
            return self._cd_busy("逗鱼", remain)
        mult = self._repeat_mult("pet")
        fish = self.state.fish
        bm = fish.mood
        fish.mood = actions.clamp(fish.mood + p.mood_gain * mult)
        deltas = {"心情": fish.mood - bm}
        lines = [actions.choice(self.rng, actions.PET_OK)]
        return self._commit(user, "pet", deltas, lines, p.exp, title="逗鱼")

    def _do_clean(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        user, gate = self._care_gate(uid, name)
        if gate is not None:
            return gate
        c = self.cfg.clean
        remain = self._cooldown_left("clean", c.cooldown_min, user)
        if remain:
            return self._cd_busy("净水", remain)
        mult = self._repeat_mult("clean")
        fish = self.state.fish
        bc = fish.clean
        fish.clean = actions.clamp(fish.clean + c.clean_gain * mult)
        deltas = {"洁净": fish.clean - bc}
        lines = [actions.choice(self.rng, actions.CLEAN_OK)]
        return self._commit(user, "clean", deltas, lines, c.exp, title="净水")

    def _do_play(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        user, gate = self._care_gate(uid, name)
        if gate is not None:
            return gate
        p = self.cfg.play
        fish = self.state.fish
        if arg is not None and arg.strip():
            return self._play_pick(user, arg.strip())
        if self.state.pending_play:
            pending = self.state.pending_play
            if pending.get("opened_by") == uid:
                buttons = [
                    Button(f"泡泡{i}", f"养鱼 玩耍 {i}")
                    for i in ("①", "②", "③")
                ]
                buttons.append(Button("更多", "养鱼 更多"))
            else:
                buttons = self._main_buttons()
            return ActionResult(
                title="套圈进行中",
                lines=[f"{pending.get('opened_by_name', '鱼友')}正在选泡泡，先让这一局结束。"],
                buttons=buttons,
            )
        remain = self._cooldown_left("play", p.cooldown_min, user)
        if remain:
            return self._cd_busy("玩耍", remain)
        if fish.energy < p.vitality_cost:
            r = ActionResult(
                ok=False,
                title="游不动了",
                lines=[
                    f"体力只剩 {fish.energy:.0f}，玩套圈要 {p.vitality_cost:.0f}。先「投喂」补补体力。"
                ],
            )
            r.buttons = self._main_buttons()
            return r
        fish.energy = actions.clamp(fish.energy - p.vitality_cost)  # 开局先耗体力
        opened_at = self.clock()
        self.state.pending_play = {
            "hidden": self.rng.randrange(3),
            "opened_by": uid,
            "opened_by_name": user.display_name,
            "opened_at": opened_at,
            "expires": opened_at + p.pending_timeout_min * 60,
            "token": secrets.token_hex(8),
            "boosted": False,
        }
        user.cooldowns["play"] = opened_at
        r = ActionResult(
            event="game_open",
            title="套圈小游戏",
            lines=[actions.choice(self.rng, actions.PLAY_OPEN)],
        )
        r.deltas = {"活力": -p.vitality_cost}
        r.buttons = [
            Button("泡泡①", "养鱼 玩耍 1"),
            Button("泡泡②", "养鱼 玩耍 2"),
            Button("泡泡③", "养鱼 玩耍 3"),
            Button("更多", "养鱼 更多"),
        ]
        r.data = {"game": "shells", "opened_by": user.display_name}
        return r

    def _do_play_token(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        user, gate = self._care_gate(uid, name)
        if gate is not None:
            return gate
        if self.state.pending_play:
            return ActionResult(
                ok=False,
                title="先完成当前玩耍",
                lines=["一局还没结束，完成后再开 Token 陪玩。"],
                buttons=self._main_buttons(),
            )
        if user.tokens < 1:
            return ActionResult(
                ok=False,
                title="Token 不够了",
                lines=["Token 可以从钓鱼和游历中获得。"],
                buttons=[Button("钓鱼", "养鱼 钓鱼"), Button("游历", "养鱼 游历")],
            )
        result = self._do_play(uid, name, None)
        if result.event == "game_open":
            self.state.pending_play["boosted"] = True
            scene_name = actions.choice(self.rng, tuple(actions.TOKEN_PLAY_SCENES))
            self.state.pending_play["token_scene"] = scene_name
            result.title = f"Token陪玩 · {scene_name}"
            result.lines = [
                f"【{scene_name}】{actions.TOKEN_PLAY_SCENES[scene_name]['open']}",
                "选中藏着鱼粮的泡泡，Token 的陪玩加成就会生效。",
            ]
        return result

    def _play_pick(self, user: UserInfo, arg: str) -> ActionResult:
        p = self.cfg.play
        pending = self.state.pending_play
        pick, _, token = arg.partition("@")
        if not pending:
            r = ActionResult(
                ok=False, title="没有开局", lines=["现在没有进行中的套圈。先发「玩耍」开局。"]
            )
            r.buttons = self._main_buttons()
            return r
        # 升级前的旧按钮带标记；标记不符说明点的是已经结束的那一局。
        if token and token != pending.get("token"):
            return ActionResult(
                ok=False,
                title="这局套圈已结束",
                lines=["这是旧按钮啦，发「玩耍」查看当前正在进行的套圈。"],
                buttons=self._main_buttons(),
            )
        uid = next(k for k, candidate in self.state.users.items() if candidate is user)
        if pending.get("opened_by") and pending["opened_by"] != uid:
            return ActionResult(
                ok=False,
                title="这是别人的套圈",
                lines=["请让开局的鱼友选择泡泡，避免替别人结算。"],
                buttons=self._main_buttons(),
            )
        if pick in ("1", "2", "3"):
            n = int(pick)
        elif pick in ("①", "②", "③"):
            n = "①②③".index(pick) + 1
        else:
            r = ActionResult(ok=False, title="没听懂", lines=["要猜泡泡编号：1 / 2 / 3。"])
            r.buttons = self._main_buttons()
            return r
        if pending.get("boosted"):
            if user.tokens < 1:
                return ActionResult(
                    ok=False,
                    title="Token 不够了",
                    lines=["这局尚未结算，Token 不足，无法使用加成。"],
                    buttons=self._main_buttons(),
                )
            user.tokens -= 1
        self.state.pending_play = None
        fish = self.state.fish
        deltas: Dict[str, float] = {}
        lines: List[str] = []
        token_scene = (
            actions.TOKEN_PLAY_SCENES.get(pending.get("token_scene"))
            if pending.get("boosted")
            else None
        )
        if pending.get("boosted"):
            deltas["Token"] = -1.0
        if n - 1 == pending["hidden"]:
            if fish.clean < self.cfg.dirty_clean_threshold:
                fish.mood = actions.clamp(fish.mood + p.fail_mood)
                deltas["心情"] = p.fail_mood
                if token_scene:
                    lines.append(token_scene["dirty"])
                else:
                    lines.append(actions.choice(self.rng, actions.PLAY_DIRTY))
                    lines.append("（水太脏，鱼粮都馊了——「净水」之后再来）")
            else:
                before_weight = fish.weight
                weight_gain = p.success_weight + (
                    p.token_weight_bonus if pending.get("boosted") else 0
                )
                fish.weight = min(self.cfg.max_weight, fish.weight + weight_gain)
                bm = fish.mood
                mood_gain = p.success_mood + (p.token_mood_bonus if pending.get("boosted") else 0)
                fish.mood = actions.clamp(fish.mood + mood_gain)
                deltas["体重"] = fish.weight - before_weight
                deltas["心情"] = fish.mood - bm
                lines.append(
                    token_scene["win"]
                    if token_scene
                    else actions.choice(self.rng, actions.PLAY_WIN)
                )
                lines.append("套中目标啦！")
                if pending.get("boosted"):
                    lines.append("Token 的陪玩加成生效，这一圈玩得格外尽兴！")
        else:
            fish.mood = actions.clamp(fish.mood + p.fail_mood)
            deltas["心情"] = p.fail_mood
            if token_scene:
                lines.append(token_scene["miss"].format(answer=pending["hidden"] + 1))
            else:
                lines.append(actions.choice(self.rng, actions.PLAY_MISS))
                lines.append(f"（鱼粮其实藏在 {pending['hidden'] + 1} 号泡泡）")
        return self._commit(user, "play", deltas, lines, p.exp, title="套圈")

    def _do_weigh(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        user, gate = self._care_gate(uid, name)
        if gate is not None:
            return gate
        w = self.cfg.weigh
        remain = self._cooldown_left("weigh", w.cooldown_min, user)
        if remain:
            return self._cd_busy("称重", remain)
        fish = self.state.fish
        lv = growth.level_from_exp(fish.exp)
        cur, need = growth.exp_progress(fish.exp)
        exp_txt = f"{cur}/{need}" if need else f"{cur}（已满阶）"
        filled = int(fish.weight // 10)
        bar = "▰" * filled + "▱" * (10 - filled)
        lines = [
            f"当前体重：{bar} {fish.weight:.1f} / {self.cfg.max_weight:.0f}",
            f"成长：Lv.{lv} {growth.stage_name(lv)} · 经验 {exp_txt}",
        ]
        tips = []
        if fish.clean < self.cfg.dirty_clean_threshold:
            tips.append("水太脏，增重减半，先「净水」。")
        if fish.mood < 40:
            tips.append("它有点闷闷不乐，多「逗鱼」。")
        if fish.energy < self.cfg.play.vitality_cost:
            tips.append("体力不足，玩耍前先「投喂」。")
        if not tips:
            tips.append("状态不错，保持节奏！")
        lines += tips
        return self._commit(user, "weigh", {}, lines, w.exp, title="称重", intimacy_gain=0)

    # -------------------------------------------------- 名号登记
    def _do_nickname(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        """登记/修改名号：养鱼 昵称 名字。不算照料动作（无经验/亲密/群进度）。"""
        self._touch()
        user = self._user(uid, name)
        new = (arg or "").strip()
        if not new:
            cur = user.display_name or "（未登记）"
            r = ActionResult(
                ok=False,
                title="名号登记",
                lines=[f"当前名号：{cur}", "发「养鱼 昵称 名字」登记或改名（不超过 12 字）。"],
            )
            r.buttons = self._main_buttons()
            return r
        if len(new) > 12:
            r = ActionResult(ok=False, title="太长了", lines=["名号最多 12 个字，换一个吧。"])
            r.buttons = self._main_buttons()
            return r
        old = user.display_name or "（未登记）"
        user.display_name = new
        user.nick_set = True
        r = ActionResult(
            event="nick",
            title="名号登记",
            lines=[f"「{old}」→「{new}」", "排行和档案以后就显示这个名字啦！"],
        )
        r.buttons = self._main_buttons(uid)
        return r

    # -------------------------------------------------- 玩法扩展：签到/钓鱼/救援/许愿
    def _do_sign(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        """每日打卡：每自然日一次，连续天数递进奖励白饭和 Token（用户级，跨鱼）。"""
        self._touch()
        user = self._user(uid, name)
        now = self.clock()
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        if user.last_sign_day == day:
            r = ActionResult(
                ok=False,
                title="已打卡",
                lines=[f"今天已经打过卡啦（连续 {user.sign_streak} 天）", "明天再来～"],
            )
            r.buttons = self._main_buttons()
            return r
        yesterday = time.strftime("%Y-%m-%d", time.localtime(now - 86400))
        streak = user.sign_streak + 1 if user.last_sign_day == yesterday else 1
        sc = self.cfg.sign
        reward = sc.base
        if streak >= 7:
            reward += sc.streak7
        elif streak >= 3:
            reward += sc.streak3
        user.last_sign_day = day
        user.sign_streak = streak
        user.rice += reward
        ticket_gain = int(user.travel_tickets < self.cfg.sign.ticket_cap)
        user.travel_tickets += ticket_gain
        token_reward = 1 if streak >= 7 else 0
        user.tokens += token_reward
        greeting = (
            "大肥鱼听见熟悉的脚步声，马上游到池边摇尾巴迎接你。"
            if streak == 1
            else "它已经记住你来打卡的时间，远远看见你就开始吐泡泡。"
            if streak < 7
            else "连续这么多天都来陪它，大肥鱼把脑袋轻轻靠在池边，像是在说：你又来啦。"
        )
        r = ActionResult(
            event="sign",
            title="每日打卡",
            lines=[greeting, f"打卡成功，连续 {streak} 天！", f"白饭 +{reward}"]
            + ([f"🔥 连续 {streak} 天，追加白饭 +{reward - sc.base}"] if reward > sc.base else []),
        )
        r.deltas = {"白饭": float(reward)}
        r.deltas["游历机会"] = float(ticket_gain)
        if token_reward:
            r.deltas["Token"] = float(token_reward)
            r.lines.append("连续签到奖励：Token +1")
        r.lines.append(f"游历机会：{user.travel_tickets} 次（签到存满 {self.cfg.sign.ticket_cap} 次后不再新增，旧机会保留）")
        r.buttons = self._result_buttons("sign", uid)
        return r

    def _do_fishing(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        """一键钓鱼：冷却 30 分钟，五档随机奖励（概率表见 FishingAction）。"""
        user, gate = self._care_gate(uid, name)
        if gate is not None:
            return gate
        fcfg = self.cfg.fishing
        remain = self._cooldown_left("fishing", fcfg.cooldown_min, user)
        if remain:
            return self._cd_busy("钓鱼", remain)
        roll = self.rng.random()
        deltas: Dict[str, float] = {}
        lines: List[str] = []
        cum = fcfg.p_rice
        if roll < cum:
            user.rice += 1
            deltas["白饭"] = 1.0
            lines.append("鱼钩捞起一团白饭，正好能喂大肥鱼。")
        elif roll < (cum := cum + fcfg.p_token):
            user.tokens += 1
            deltas["Token"] = 1.0
            lines.append("浮漂钓起一枚 Token，收好了！")
        elif roll < (cum := cum + fcfg.p_bundle):
            user.rice += 2
            deltas["白饭"] = 2.0
            lines.append("钓到饭盒，里面装着白饭 ×2。")
        else:
            user.rice += 3
            user.tokens += 1
            deltas["白饭"] = 3.0
            deltas["Token"] = 1.0
            lines.append("宝箱打开了：白饭 ×3、Token ×1！")
        return self._commit(user, "fishing", deltas, lines, fcfg.exp, title="钓鱼", intimacy_gain=0)

    def _do_rescue(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        """求援事件：全群点按钮协作，凑齐人数发奖励；过期鱼心情受挫。"""
        self._touch()
        if self.state.status == "ended":
            return self._settlement_result()
        pr = self.state.pending_rescue
        token = pr.get("token") if pr else None
        _, _, expected_token = (arg or "").partition("@")
        if pr and expected_token and expected_token != token:
            return ActionResult(
                ok=False,
                title="这场救援已结束",
                lines=["这是上一场救援的按钮，当前救援进度没有改变。"],
                buttons=self._main_buttons(uid),
            )
        if not pr:
            r = ActionResult(
                ok=False,
                title="没有求援",
                lines=["现在没有进行中的求援事件。", "平时照料鱼儿时可能会突发，留意群里消息～"],
            )
            r.buttons = self._main_buttons()
            return r
        if uid in pr.get("got", {}):
            r = ActionResult(
                ok=False, title="已救援", lines=["你已经救过一次了，把机会让给别人吧！"]
            )
            r.buttons = self._main_buttons()
            return r
        user = self._user(uid, name)
        gate = self._nick_gate(user)
        if gate is not None:
            return gate
        rc = self.cfg.rescue
        pr.setdefault("got", {})[uid] = user.display_name or "匿名鱼友"
        fish = self.state.fish
        got_names = list(pr["got"].values())
        if len(pr["got"]) >= pr["need"]:
            for ruid, rname in pr["got"].items():
                self._user(ruid, rname).rice += rc.reward_snacks
            bm = fish.mood
            fish.mood = actions.clamp(fish.mood + rc.reward_mood)
            lv_before = growth.level_from_exp(fish.exp)
            fish.exp += 8
            lv_after = growth.level_from_exp(fish.exp)
            self._resume_pending_interactions(pr, self.clock())
            self.state.pending_rescue = None
            rescue_flavor = {
                "水草": "缠住它的水草终于松开了，它绕着大家游了一圈，开心地甩甩尾巴。",
                "泡泡": "困住它的大泡泡啪地散开，它赶紧贴到大家身边蹭了蹭。",
                "石缝": "卡住的东西终于取出来了，它松了口气，围着大家转了个圈。",
                "风筝线": "大家小心解开缠住尾巴的风筝线，大肥鱼甩甩尾巴，绕着大家游了一圈。",
                "旧渔网": "几位鱼友慢慢撑开旧渔网，大肥鱼从网眼里游出来，蹭了蹭大家。",
                "贝壳": "大家托住贝壳边缘让它脱身，大肥鱼摆摆尾巴游回鱼塘中间。",
                "陶罐": "大家稳住小陶罐、轻轻挪开，大肥鱼终于能转身出来了。",
                "滚石": "石块被大家合力抬起，大肥鱼赶紧抽出鱼鳍，围着大家游了一圈。",
            }.get(pr.get("kind"), "大肥鱼终于脱困，立刻游到大家身边蹭了蹭。")
            lines = [
                rescue_flavor,
                f"救援成功！{'、'.join(got_names)} 把鱼儿解救了出来。",
                f"参与者：白饭 +{rc.reward_snacks}",
                f"鱼儿：心情 +{rc.reward_mood:.0f} · 经验 +8",
            ]
            if lv_after > lv_before:
                lines.append(f"叮！进阶成「{growth.stage_name(lv_after)}」啦！")
            r = ActionResult(
                event="rescue",
                title="救援成功",
                lines=lines,
                deltas={"心情": fish.mood - bm, "经验": 8.0},
            )
            r.buttons = self._main_buttons()
            return r
        r = ActionResult(
            event="rescue",
            title="求援中",
            lines=[
                "大肥鱼看见你赶来帮忙，紧张地摆动鱼鳍，努力朝安全的地方游。",
                f"🛟 {pr['text']}——已就位 {len(pr['got'])}/{pr['need']}（{'、'.join(got_names)}）",
                f"还差 {pr['need'] - len(pr['got'])} 位：点下方按钮参与！",
            ],
        )
        r.buttons = self._main_buttons()
        return r

    def _do_wish(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        """许愿池：花白饭随机换增益（心情/活力/体重/返还）。"""
        user, gate = self._care_gate(uid, name)
        if gate is not None:
            return gate
        w = self.cfg.wish
        fish = self.state.fish
        if user.rice < w.cost:
            r = ActionResult(
                ok=False,
                title="白饭不够",
                lines=[
                    f"许愿需要白饭 {w.cost} 份，你现在有 {user.rice} 份。",
                    "签到、钓鱼、毕业奖励都能攒～",
                ],
            )
            r.buttons = self._main_buttons()
            return r
        user.rice -= w.cost
        deltas: Dict[str, float] = {"白饭": -float(w.cost)}
        lines: List[str] = []
        roll = self.rng.randrange(4)
        if roll == 0:
            bm = fish.mood
            fish.mood = actions.clamp(fish.mood + w.mood_gain)
            deltas["心情"] = fish.mood - bm
            lines.append(actions.choice(self.rng, actions.WISH_MOOD))
        elif roll == 1:
            be = fish.energy
            fish.energy = actions.clamp(fish.energy + w.energy_gain)
            deltas["活力"] = fish.energy - be
            lines.append(actions.choice(self.rng, actions.WISH_ENERGY))
        elif roll == 2:
            fish.weight = min(self.cfg.max_weight, fish.weight + w.weight_gain)
            deltas["体重"] = w.weight_gain
            lines.append(actions.choice(self.rng, actions.WISH_WEIGHT))
        else:
            user.rice += w.refund
            deltas["白饭"] = deltas.get("白饭", 0.0) + w.refund
            lines.append(actions.choice(self.rng, actions.WISH_THANKS))
        return self._commit(user, "wish", deltas, lines, w.exp, title="许愿池", intimacy_gain=0)

    # -------------------------------------------------- 互动小游戏
    def _personality(self) -> Optional[str]:
        totals = {
            key: sum(stats.get(key, 0) for stats in self.state.round_stats.values())
            for key in ("feed", "pet", "clean", "adventure", "play")
        }
        if sum(totals.values()) < 5:
            return None
        totals["adventure"] += totals.pop("play")
        key = max(totals, key=totals.get)
        return {"feed": "贪吃", "pet": "黏人", "clean": "爱干净", "adventure": "好奇"}[key]

    def _do_personality(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        personality = self._personality()
        lines = [
            f"这轮它是「{personality}」"
            if personality
            else "它还在认识大家。再多一些有效照料，性格会根据本轮习惯自然显现。",
            "性格由群体有效照料次数最多的类型决定，只影响描述和奇遇文案，不改变数值。",
        ]
        return ActionResult(
            title="肥鱼性格",
            lines=lines,
            buttons=[Button("运动会", "养鱼 运动会"), Button("更多", "养鱼 更多")],
        )

    def _do_sports(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        gate = self._ended_gate()
        if gate is not None:
            return gate
        user = self._user(uid, name)
        gate = self._nick_gate(user)
        if gate is not None:
            return gate
        today = datetime.fromtimestamp(self.clock())
        iso = today.isocalendar()
        week = f"{iso.year}-W{iso.week:02}"
        day = today.date().isoformat()
        game = self.state.sports_week
        if not game or game.get("week") != week:
            game = {"week": week, "entries": {}, "cheers": {}, "views": {}}
            self.state.sports_week = game
        choices = {
            "冲刺": ("energy", "爆发", "活力"),
            "绕水草": ("clean", "灵巧", "洁净"),
            "顶泡泡": ("mood", "稳健", "心情"),
        }
        # 按钮文字不带周标记；旧按钮和手输的「项目@策略@周」仍按周校验。
        raw = [part for part in re.split(r"[@\s]+", (arg or "").strip()) if part]
        if raw and re.fullmatch(r"\d{4}-W\d{2}", raw[-1]):
            if raw[-1] != week:
                return ActionResult(
                    ok=False,
                    title="本周赛事已更新",
                    lines=["请重新打开运动会，使用本周按钮。"],
                    buttons=[Button("运动会", "养鱼 运动会")],
                )
            raw = raw[:-1]
        pick = raw[0] if raw else ""
        notice = []
        if pick == "助威":
            if game["cheers"].get(uid) == day:
                return ActionResult(
                    ok=False, title="今天已助威", lines=["每人每天一次，明天再来为大家加油吧。"]
                )
            game["cheers"][uid] = day
            notice.append(
                f"{user.display_name}为鱼友们加油！看台上的泡泡跟着欢呼声一起升了起来。"
            )
            notice.append("今日助威已记录（仅作应援展示）。")
        elif pick:
            if pick not in choices:
                return ActionResult(
                    ok=False,
                    title="鱼塘运动会",
                    lines=["项目：冲刺、绕水草、顶泡泡；也可发送「运动会 助威」。"],
                )
            if uid in game["entries"]:
                return ActionResult(
                    ok=False, title="本周已参赛", lines=["每位鱼友每周参加一次，成绩已记录。"]
                )
            stat, matched, stat_name = choices[pick]
            if len(raw) < 2:
                game.setdefault("views", {})[uid] = pick
                scene = {
                    "冲刺": "大肥鱼在起跑线前蹦跶了两下，尾巴已经蓄势待发。",
                    "绕水草": "水草赛道弯弯绕绕，大肥鱼先探出脑袋观察路线。",
                    "顶泡泡": "彩色泡泡飘到眼前，大肥鱼仰起头，认真瞄准目标。",
                }[pick]
                return ActionResult(
                    title=f"{pick} · 选择训练策略",
                    lines=[
                        scene,
                        f"参考鱼当前{stat_name}，推荐{matched}策略。",
                        "得分 = 对应状态×0.7 + 策略匹配20分 + 随机0～10分。",
                        "本次免费，不扣属性；选定策略即参赛，本周不能重赛。",
                    ],
                    buttons=[
                        Button(strategy, f"养鱼 运动会 {pick} {strategy}")
                        for strategy in ("稳健", "灵巧", "爆发")
                    ],
                )
            strategy = raw[1]
            if len(raw) != 2 or strategy not in ("稳健", "灵巧", "爆发"):
                return ActionResult(
                    ok=False, title="策略无效", lines=["请从运动会项目按钮重新选择策略。"]
                )
            # 旧版靠周标记识别旧卡片；现在只认本周看过该项目策略卡片的鱼友。
            if game.get("views", {}).get(uid) != pick:
                return ActionResult(
                    ok=False,
                    title="本周赛事已更新",
                    lines=["请重新打开运动会，使用本周按钮。"],
                    buttons=[Button("运动会", "养鱼 运动会")],
                )
            score = round(
                getattr(self.state.fish, stat) * 0.7
                + (20 if strategy == matched else 0)
                + self.rng.random() * 10,
                1,
            )
            game["entries"][uid] = {
                "name": user.display_name,
                "project": pick,
                "strategy": strategy,
                "score": score,
            }
            user.sports_badges += 1
            self._round_event(f"{user.display_name}参加鱼塘运动会：{pick}，得分{score}")
            finish_flavor = {
                "冲刺": "哨声一响，大肥鱼像枚小炮弹似的冲过终点，水花溅了满场。",
                "绕水草": "它贴着水草灵巧地绕行，最后还得意地转身摆了摆尾巴。",
                "顶泡泡": "它稳稳顶起泡泡，泡泡晃了几下，竟然一路没有掉下来。",
            }[pick]
            notice.extend(
                [finish_flavor, f"参赛完成，纪念奖章 +1；本次成绩 {score:.1f} 分！"]
            )
        entries = game["entries"]
        total = sum(entry["score"] for entry in entries.values())
        lines = notice + [
            f"本周鱼塘运动会 · {week}",
            "周一按服务器自然周刷新；每人每周参赛一次，不限人数，换鱼也不重置机会。",
            f"全塘 {len(entries)} 人 · 合计 {total:.1f} 分 · 共同目标60分{'（已达成）' if total >= 60 else ''}",
            f"你的永久纪念奖章 {user.sports_badges} 枚 · 今日助威 {sum(d == day for d in game['cheers'].values())} 人",
            "最近10位参赛鱼友：",
        ]
        for entry in list(entries.values())[-10:]:
            lines.append(
                f"{entry['name']} · {entry['project']} · {entry['strategy']} · {entry['score']:.1f}分"
            )
        buttons = [
            Button(project, f"养鱼 运动会 {project}")
            for project in choices
            if uid not in entries
        ]
        buttons.extend(
            [
                Button("助威", "养鱼 运动会 助威"),
                Button("看性格", "养鱼 性格"),
                Button("更多", "养鱼 更多"),
            ]
        )
        if pick:
            buttons.extend(self._daily_buttons(include_minigames=False))
            buttons.append(Button("🎮 小游戏", "养鱼 小游戏"))
        return ActionResult(title="鱼塘运动会", lines=lines, buttons=buttons)

    def _ensure_weekly(self, uid: str) -> Dict:
        now = self.clock()
        iso = datetime.fromtimestamp(now).isocalendar()
        week = f"{iso.year}-W{iso.week:02}"
        quest = self.state.weekly_quest
        if quest and quest["week"] == week:
            return quest
        active = {
            k
            for k, user in self.state.users.items()
            if user.last_care_at is not None and 0 <= now - user.last_care_at <= 7 * 86400
        }
        active.add(uid)
        people = min(3, max(1, len(active)))
        quest = {
            "week": week,
            "people": people,
            "done": False,
            "goals": {"food": 3 * people, "clean": 2 * people, "pet": 3 * people},
            "progress": {"food": 0, "clean": 0, "pet": 0},
            "contributors": {},
        }
        self.state.weekly_quest = quest
        return quest

    def _progress_weekly(self, uid: str, key: str, deltas: Dict, lines: List[str]) -> None:
        kind, stat = {
            "feed": ("food", "饱腹"),
            "snack": ("food", "饱腹"),
            "clean": ("clean", "洁净"),
            "pet": ("pet", "心情"),
        }.get(key, (None, None))
        # Check the action itself before a completed heartwish can add mood.
        if kind is None or deltas.get(stat, 0) <= 0:
            return
        quest = self._ensure_weekly(uid)
        if quest["done"]:
            return
        needs_people = len(quest["contributors"]) < quest["people"]
        if quest["progress"][kind] >= quest["goals"][kind] and not (
            needs_people and uid not in quest["contributors"]
        ):
            return
        day = datetime.fromtimestamp(self.clock()).date().isoformat()
        contributor = quest["contributors"].setdefault(uid, {"count": 0, "day": day, "daily": {}})
        if contributor["day"] != day:
            contributor["day"], contributor["daily"] = day, {}
        if contributor["daily"].get(kind, 0) >= 2:
            return
        contributor["daily"][kind] = contributor["daily"].get(kind, 0) + 1
        contributor["count"] += 1
        quest["progress"][kind] = min(quest["goals"][kind], quest["progress"][kind] + 1)
        labels = {"food": "投喂/加餐", "clean": "净水", "pet": "逗鱼"}
        lines.append(f"本周委托 · {labels[kind]} {quest['progress'][kind]}/{quest['goals'][kind]}")
        if len(quest["contributors"]) < quest["people"] or any(
            quest["progress"][k] < goal for k, goal in quest["goals"].items()
        ):
            return
        quest["done"] = True
        people = []
        for member, contribution in quest["contributors"].items():
            user = self.state.users[member]
            user.materials += 2
            user.keepsakes["周委托纪念章"] = user.keepsakes.get("周委托纪念章", 0) + 1
            people.append(
                {"uid": member, "name": user.display_name, "count": contribution["count"]}
            )
        report = {
            "week": quest["week"],
            "completed_at": self.clock(),
            "goals": dict(quest["goals"]),
            "people": people,
        }
        self.state.weekly_reports.append(report)
        self.state.weekly_reports[:] = self.state.weekly_reports[-8:]
        self._round_event(f"鱼友们完成了{quest['week']}周委托")
        lines.append("本周委托完成！所有贡献者各获建设材料 +2、周委托纪念章 +1，已自动到账。")

    def _do_weekly(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        user = self._user(uid, name)
        gate = self._nick_gate(user)
        if gate is not None:
            return gate
        quest = self._ensure_weekly(uid)
        lines = [
            f"{quest['week']} · {'已完成，奖励已到账' if quest['done'] else '进行中'}",
            f"本周档位：{quest['people']}人 · 已有{len(quest['contributors'])}位贡献者",
            "有效投喂/加餐、净水、逗鱼自动计入，每人每类每天最多2次；目标满后不再累计，但人数不足时新鱼友仍可补位。",
        ]
        for key, label in (("food", "投喂/加餐"), ("clean", "净水"), ("pet", "逗鱼")):
            lines.append(f"{label}：{quest['progress'][key]}/{quest['goals'][key]}")
        lines.extend(
            [
                "档位按生成时近7天实际照料人数（含当前鱼友）定为1～3人，整周固定。",
                "全部目标达成且贡献者达到档位人数时，每位贡献者自动获材料2份和纪念章1枚。",
                "周一按服务器本地自然周刷新；换鱼保留进度，未完成目标不顺延。",
            ]
        )
        return ActionResult(
            title="每周鱼塘委托",
            lines=lines,
            buttons=[
                Button("投喂", "养鱼 投喂"),
                Button("净水", "养鱼 净水"),
                Button("逗鱼", "养鱼 逗鱼"),
                Button("历期周报", "养鱼 周报"),
                Button("建设", "养鱼 建设"),
                Button("更多", "养鱼 更多"),
            ],
        )

    def _do_weekly_reports(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        lines = []
        for report in reversed(self.state.weekly_reports):
            people = report["people"]
            lines.append(
                f"{report['week']}委托完成 · {len(people)}位贡献者 · 共{sum(p['count'] for p in people)}次"
            )
            lines.append("共同完成：" + "、".join(f"{p['name']}({p['count']})" for p in people[:8]))
            if len(people) > 8:
                lines.append(f"另有{len(people) - 8}位鱼友，完整署名已保存。")
        return ActionResult(
            title="鱼塘周报 · 最近八期",
            lines=lines or ["还没有完成的周委托，平时照料就能一起推进。"],
            buttons=[
                Button("本周委托", "养鱼 委托"),
                Button("纪念物", "养鱼 纪念物"),
                Button("更多", "养鱼 更多"),
            ],
        )

    def _do_games(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        gate = self._ended_gate()
        if gate is not None:
            return gate
        self.state.minigames_unlocked = True
        g, t = self.cfg.guess, self.cfg.treasure
        lines = [
            f"猜鱼心思｜猜1～10，{g.attempts}次机会，冷却{g.cooldown_min}分钟。",
            f"合力寻宝｜三人接力探路、搬石、开箱，{t.expire_min}分钟内完成。",
            "大肥鱼游历｜每天签到得1次机会，走完路线后带回最多白饭×1和Token×1。",
            "Token陪玩｜消耗1枚Token，猜中后获得额外成长。",
            "鱼塘奇遇｜每天每人一次，选择路线，带回故事与纪念物。",
            "今日心愿｜正常照料就能共同完成，每天一个小目标。",
            "纪念物｜查看个人收藏，换鱼后继续保留。",
            "共建鱼塘｜捐材料建装饰，让大家的鱼塘慢慢变样。",
            "纪念册｜收藏每一轮合影，回看鱼友们的陪伴。",
            "运动会｜每周选项目和策略参赛，也能每日助威。",
            "肥鱼性格｜照料习惯养出不同性格，仅影响描述。",
            "每周委托｜平时照料累计进度，完成获得材料和纪念章。",
            "历期周报｜回顾最近八期完成记录与贡献者署名。",
        ]
        if self.state.pending_treasure:
            lines.append(
                f"寻宝接力进行中：已完成 {len(self.state.pending_treasure['got'])}/3 步，快来搭把手！"
            )
        return ActionResult(
            title="鱼塘小游戏",
            lines=lines,
            buttons=[
                Button("猜鱼", "养鱼 猜鱼"),
                Button("寻宝", "养鱼 寻宝"),
                Button("游历", "养鱼 游历"),
                Button("陪玩", "养鱼 Token陪玩"),
                Button("奇遇", "养鱼 奇遇"),
                Button("心愿", "养鱼 心愿"),
                Button("纪念物", "养鱼 纪念物"),
                Button("共建鱼塘", "养鱼 建设"),
                Button("纪念册", "养鱼 纪念册"),
                Button("运动会", "养鱼 运动会"),
                Button("性格", "养鱼 性格"),
                Button("每周委托", "养鱼 委托"),
                Button("历期周报", "养鱼 周报"),
                Button("更多", "养鱼 更多"),
            ],
        )

    def _ensure_heartwish(self, uid: str) -> Dict:
        now = self.clock()
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        wish = self.state.daily_heartwish
        if wish and wish["day"] == day:
            return wish
        cfg, fish = self.cfg.heartwish, self.state.fish
        active = {
            key
            for key, u in self.state.users.items()
            if u.last_care_at is not None and 0 <= now - u.last_care_at <= cfg.active_days * 86400
        }
        active.add(uid)
        goal = max(1, min(cfg.max_people, len(active)))
        if fish.clean < 50:
            kind, title, goal = "clean", "想在清清的水里打个滚：请一位鱼友净水", 1
        elif fish.satiety < 55:
            kind, title, goal = "food", "肚子有点空：请一位鱼友投喂或加餐", 1
        else:
            kind, title = "pet", f"想被 {goal} 位不同鱼友摸摸头：一起逗鱼吧"
        wish = {"day": day, "kind": kind, "title": title, "goal": goal, "got": [], "done": False}
        self.state.daily_heartwish = wish
        return wish

    def _progress_heartwish(self, user: UserInfo, key: str, deltas: Dict, lines: List[str]) -> None:
        wish = self.state.daily_heartwish
        if not wish or wish["done"]:
            return
        eligible = {
            "pet": ("pet", "心情"),
            "clean": ("clean", "洁净"),
            "feed": ("food", "饱腹"),
            "snack": ("food", "饱腹"),
        }
        kind, stat = eligible.get(key, (None, None))
        if kind != wish["kind"] or deltas.get(stat, 0) <= 0:
            return
        uid = next(k for k, u in self.state.users.items() if u is user)
        if uid in wish["got"]:
            return
        wish["got"].append(uid)
        lines.append(f"💭 今日心愿进度：{len(wish['got'])}/{wish['goal']} 位鱼友")
        if len(wish["got"]) >= wish["goal"]:
            wish["done"] = True
            for member in wish["got"]:
                self.state.users[member].materials += 1
            lines.append("参与心愿的鱼友各获建设材料 +1，可在「建设」捐给公共装饰。")
            self._round_event("大家完成了心愿：" + wish["title"])
            before = self.state.fish.mood
            self.state.fish.mood = actions.clamp(before + self.cfg.heartwish.mood_gain)
            deltas["心情"] = deltas.get("心情", 0) + self.state.fish.mood - before
            lines.append("心愿完成！它开心地绕着大家游了一圈，收下了今天的陪伴。")

    def _do_heartwish(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        user, gate = self._care_gate(uid, name)
        if gate is not None:
            return gate
        wish = self.state.daily_heartwish
        command = {"pet": "逗鱼", "clean": "净水", "food": "投喂"}[wish["kind"]]
        return ActionResult(
            title="今日小心愿",
            lines=[
                wish["title"],
                f"{'已完成' if wish['done'] else '进行中'} · {len(wish['got'])}/{wish['goal']} 位鱼友",
                "完成后参与者各获1份建设材料，用于共建永久装饰。",
                f"不同鱼友各计一次，有效照料自动推进；完成后鱼心情 +{self.cfg.heartwish.mood_gain:g}（上限100）。",
                "按服务器自然日刷新，今日目标固定；换鱼不会重领奖励。",
            ],
            buttons=[
                Button(command, f"养鱼 {command}"),
                Button("小游戏", "养鱼 小游戏"),
                Button("更多", "养鱼 更多"),
            ],
        )

    def _travel_card(self, game: Dict, lines: Optional[List[str]] = None) -> ActionResult:
        scene, left, right = travel.SCENES[game["step"] % len(travel.SCENES)]
        step = game["step"] + 1
        text = lines or [f"第 {step}/{game['steps']} 段：来到{scene}，选一条路继续。"]
        text.append("我已经探出脑袋张望啦，点一条路陪我继续逛逛吧～")
        # 路线按钮把路线名填进输入框；同趟旅程里路线名不重复，据此识别旧卡片。
        buttons = [
            Button(left, f"养鱼 游历 {left}"),
            Button(right, f"养鱼 游历 {right}"),
        ]
        return ActionResult(
            event="game_open",
            title="大肥鱼游历",
            lines=text,
            buttons=buttons,
            data={"step": step, "steps": game["steps"]},
        )

    def _do_travel(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        user, gate = self._care_gate(uid, name)
        if gate is not None:
            return gate
        game = self.state.pending_travel
        if not game:
            if arg:
                return ActionResult(
                    ok=False,
                    title="游历已结束",
                    lines=["发「游历」开始新的旅程。"],
                    buttons=self._main_buttons(),
                )
            if user.travel_tickets < 1:
                return ActionResult(
                    ok=False,
                    title="还没有游历机会",
                    lines=["签到可获得今天的一次游历机会，走完整趟旅程后再领取带回来的道具。"],
                    buttons=self._main_buttons(),
                )
            user.travel_tickets -= 1
            game = {
                "uid": uid,
                "name": user.display_name,
                "steps": self.rng.randint(3, 5),
                "step": 0,
                "earned_rice": 0,
                "earned_tokens": 0,
                "rewards_staged": True,
                "keepsakes": [],
                "friend_encountered": False,
                "button_token": secrets.token_hex(4),
                "expires": self.clock() + 1800,
            }
            self.state.pending_travel = game
            if not user.liangdi_seen and self.rng.random() < 0.0005:
                user.liangdi_seen = True
                self.state.pending_travel = None
                rice_gain, token_gain = 99, 99
                user.rice += rice_gain
                user.tokens += token_gain
                return ActionResult(
                    title="隐藏游历：梁帝",
                    lines=[
                        "梁帝突然现身，挥手赏下满满一袋道具！我替你把这趟旅程直接结算啦。",
                        "白饭 +99 · Token +99（此隐藏事件每位鱼友仅能遇见一次）",
                    ],
                    deltas={"白饭": rice_gain, "Token": token_gain},
                    buttons=self._main_buttons(),
                )
            return self._travel_card(
                game, [f"{game['name']}带着大肥鱼出发了，这趟要经历 {game['steps']} 段旅程。"]
            )

        if game["uid"] != uid:
            return ActionResult(
                ok=False,
                title="这是别人的旅程",
                lines=[f"由 {game['name']} 带队，等他完成这趟游历。"],
                buttons=self._main_buttons(),
            )
        pick, _, trip_token = (arg or "").strip().partition("@")
        scene, left, right = travel.SCENES[game["step"] % len(travel.SCENES)]
        # 旧版卡片以回调带阶段标记；路线名不在本段可选路线里，说明点的也是旧卡片。
        stale_token = bool(trip_token) and trip_token != game.get("button_token", game.get("token"))
        stale_route = pick in travel.ROUTE_STORIES and pick not in (left, right)
        if stale_token or stale_route:
            return ActionResult(
                ok=False,
                title="这趟旅程已更新",
                lines=["这是上一段旅程的按钮，发「游历」查看当前路线。"],
                buttons=self._main_buttons(),
            )
        if not pick:
            return self._travel_card(game)
        pick = {left: "1", right: "2"}.get(pick, pick)
        if pick not in ("1", "2"):
            result = self._travel_card(game, ["请选择按钮上的路线继续。"])
            result.ok = False
            return result

        rice_gain = 1 if pick == "1" else 0
        token_gain = 1 if pick == "2" else 0
        if game.get("rewards_staged"):
            rice_gain = min(rice_gain, max(0, 1 - game["earned_rice"]))
            token_gain = min(token_gain, max(0, 1 - game["earned_tokens"]))
        if not game.get("rewards_staged"):
            user.rice += rice_gain
            user.tokens += token_gain
        game["earned_rice"] += rice_gain
        game["earned_tokens"] += token_gain
        route = left if pick == "1" else right
        lines = [
            f"{scene}·{route}：{travel.ROUTE_STORIES[route]}",
            "这段路顺利走完，我把沿途发现的小东西放进行囊里啦。",
        ]
        met_friend = game.get("friend_encountered") or bool(game.get("keepsakes"))
        # 旧旅程未保存遇友记录；走过的部分无法重建，继续时不再抽朋友。
        untracked_history = not game.get("rewards_staged") and game.get("step", 0) > 0
        if met_friend:
            lines.append("刚刚遇见的朋友已经在前面和我们道别啦，我们继续往家游～")
        elif not untracked_history and self.rng.random() < 0.20:
            friend = actions.choice(self.rng, list(travel.FRIENDS))
            flavor, rice, tokens = travel.FRIENDS[friend]
            game["friend_encountered"] = True
            if game.get("rewards_staged"):
                possible_rice, possible_tokens = rice, tokens
                rice = min(rice, max(0, 1 - game["earned_rice"]))
                tokens = min(tokens, max(0, 1 - game["earned_tokens"]))
                if (rice, tokens) != (possible_rice, possible_tokens):
                    flavor = "它把还能带回的礼物交给我，这份心意我会一起放进行囊。"
            game["earned_rice"] += rice
            game["earned_tokens"] += tokens
            if not game.get("rewards_staged"):
                user.rice += rice
                user.tokens += tokens
                rice_gain += rice
                token_gain += tokens
            lines.append(f"遇见老朋友 {friend}！{travel.FRIEND_DIALOGUE[friend]}")
            lines.append(flavor)
            keepsake = f"{friend}的旅行纪念"
            game.setdefault("keepsakes", []).append(keepsake)
            if not game.get("rewards_staged"):
                user.keepsakes[keepsake] = user.keepsakes.get(keepsake, 0) + 1
                lines.append(f"「{keepsake}」和这段路的奖励已经放进你的收藏和背包啦。")
            else:
                lines.append(f"我把「{keepsake}」和小礼物收进行囊，回塘后再一起交给你～")
        else:
            lines.append("这段路静悄悄的，我还留着一点力气，继续逛逛吧～")
        game["step"] += 1
        game["button_token"] = secrets.token_hex(4)
        if game["step"] >= game["steps"]:
            self.state.pending_travel = None
            if game.get("rewards_staged"):
                user.rice += game["earned_rice"]
                user.tokens += game["earned_tokens"]
                for keepsake in game.get("keepsakes", []):
                    user.keepsakes[keepsake] = user.keepsakes.get(keepsake, 0) + 1
            lines.append("鱼塘的轮廓出现在前方，我摇着尾巴带你们回家啦。")
            lines.append(
                f"本趟收获：白饭 +{game['earned_rice']} · Token +{game['earned_tokens']}。"
            )
            if game.get("keepsakes"):
                lines.append("这趟与朋友留下的回忆：" + "、".join(game["keepsakes"]) + "。")
            if game.get("rewards_staged"):
                lines.append(
                    f"一路带回的白饭 ×{game['earned_rice']}、Token ×{game['earned_tokens']}，现在一起交给你啦！"
                )
            else:
                lines.append("这是更新前开始的旅程，沿途奖励已经逐段放进背包，不会再重复发放啦。")
            result = ActionResult(
                title="平安返塘",
                lines=lines,
                buttons=self._game_result_buttons(),
                deltas=(
                    {"白饭": game["earned_rice"], "Token": game["earned_tokens"]}
                    if game.get("rewards_staged")
                    else {"白饭": rice_gain, "Token": token_gain}
                ),
            )
            return result
        return self._travel_card(game, lines)

    def _adventure_card(self, game: Dict, lines: Optional[List[str]] = None) -> ActionResult:
        cfg = self.cfg.adventure
        title, intro, _, item = STORIES[game["story"]]
        personality = self._personality()
        if personality:
            intro = f"{intro}「{personality}」的它格外认真。"
        if game["node"] == "start":
            choices = ("帮忙", "探索", "绕行")
            hints = [
                f"帮忙：活力 -{cfg.help_energy:g}，我会试着帮帮忙；",
                f"探索：活力 -{cfg.explore_energy:g}，跟我一起看看盒子里藏着什么；",
                "绕行：结束本次奇遇，无额外收益或消耗。",
            ]
        else:
            choices = ("深入", "返回")
            hints = [
                "细沙里有旧贝壳，也有滑溜溜的青苔。",
                f"深入：再耗 {cfg.deep_energy:g} 活力，{cfg.success_chance:.0%} 概率找到「{item}」并增加心情 {cfg.mood_gain:g}；",
                f"否则心情 -{cfg.fail_mood_loss:g}。返回：安全结束，不再消耗活力。",
            ]
        # 选项按钮把选项名填进输入框；两个节点的选项互不重叠，旧卡片的选项在另一节点自然无效。
        return ActionResult(
            event="game_open",
            title=f"鱼塘奇遇 · {title}",
            lines=(lines or [intro])
            + hints
            + [
                f"由 {game['name']} 带我出发，{cfg.expire_min} 分钟内一起把这段故事走完吧。",
                "今天每人都能陪我来一次，先听故事再选下一步；平安返回或把事情办完才算结束。",
            ],
            buttons=[Button(choice, f"养鱼 奇遇 {choice}") for choice in choices]
            + [Button("更多", "养鱼 更多")],
        )

    def _do_adventure(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        user, gate = self._care_gate(uid, name)
        if gate is not None:
            return gate
        cfg, fish = self.cfg.adventure, self.state.fish
        game = self.state.pending_adventure
        pick, _, token = (arg or "").strip().partition("@")
        if not game:
            if pick:
                return ActionResult(
                    ok=False,
                    title="奇遇已结束",
                    lines=["先发「奇遇」查看今日机会。"],
                    buttons=self._main_buttons(),
                )
            day = time.strftime("%Y-%m-%d", time.localtime(self.clock()))
            if user.last_adventure_day == day:
                return ActionResult(
                    ok=False,
                    title="今日已经出游",
                    lines=["每天每人一次，明天再来；「纪念物」可查看收藏。"],
                    buttons=self._main_buttons(),
                )
            if fish.energy < min(cfg.help_energy, cfg.explore_energy):
                return ActionResult(
                    ok=False,
                    title="先休息一下",
                    lines=["活力不足以帮忙或探索，休息后再出游，不扣今日次数。"],
                    buttons=self._main_buttons(),
                )
            pool = [
                key
                for key in STORIES
                if key != "crab_return" or "crab_helped" in self.state.story_flags
            ]
            story = actions.choice(self.rng, pool)
            game = {
                "story": story,
                "uid": uid,
                "name": user.display_name,
                "node": "start",
                "button_token": secrets.token_hex(4),
                "expires": self.clock() + cfg.expire_min * 60,
            }
            self.state.pending_adventure = game
            user.last_adventure_day = day
        if not pick:
            return self._adventure_card(game)
        current_button_token = game.get("button_token", game.get("token"))
        if game["uid"] != uid or (token and token != current_button_token):
            return ActionResult(
                ok=False,
                title="请让发起者选择",
                lines=["这条路线只由当前发起者决定，旧奇遇按钮也不能操作新故事。"],
                buttons=[Button("查看奇遇", "养鱼 奇遇")],
            )
        valid = ("帮忙", "探索", "绕行") if game["node"] == "start" else ("深入", "返回")
        if pick not in valid:
            result = self._adventure_card(game, ["请选择当前路线：" + " / ".join(valid)])
            result.ok = False
            return result
        cost = {"帮忙": cfg.help_energy, "探索": cfg.explore_energy, "深入": cfg.deep_energy}.get(
            pick, 0
        )
        if fish.energy < cost:
            result = self._adventure_card(
                game, [f"当前活力 {fish.energy:.0f}，这条路线需要 {cost:g}；可等恢复或选安全离开。"]
            )
            result.ok = False
            return result
        fish.energy -= cost
        if pick == "探索":
            game["node"] = "deep"
            game["button_token"] = secrets.token_hex(4)
            result = self._adventure_card(game, ["它沿着线索游到石缝前，发现里面藏着一个旧盒子。"])
            result.deltas = {"活力": -cost}
            return result
        self.state.pending_adventure = None
        if pick in ("绕行", "返回"):
            result = ActionResult(
                title="平安归来",
                lines=["我记住了这处风景，甩甩尾巴游回鱼塘。今天的奇遇到这里就结束啦。"],
                buttons=self._game_result_buttons(),
            )
            return result
        won = pick == "帮忙" or self.rng.random() < cfg.success_chance
        _, _, help_text, item = STORIES[game["story"]]
        before = fish.mood
        fish.mood = actions.clamp(before + (cfg.mood_gain if won else -cfg.fail_mood_loss))
        lines = [
            help_text
            if pick == "帮忙"
            else (
                "旧盒子里藏着一件闪亮的小礼物！"
                if won
                else "脚下一滑，盒子溜进石缝。它有点失落，空手游了回来。"
            )
        ]
        if won:
            user.materials += 1
            self._round_event(f"{user.display_name}在奇遇中带回了{item}")
            lines.append("建设材料 +1，可在「建设」捐给公共装饰。")
            user.keepsakes[item] = user.keepsakes.get(item, 0) + 1
            lines.append(f"🎁 纪念物「{item}」+1，收藏跨鱼保留。")
        if (
            game["story"] == "crab"
            and pick == "帮忙"
            and "crab_helped" not in self.state.story_flags
        ):
            self.state.story_flags.append("crab_helped")
            lines.append("小蟹记住了你们的鱼塘，以后也许会来串门。")
        result = self._commit(
            user,
            "adventure",
            {"活力": -cost, "心情": fish.mood - before},
            lines,
            cfg.exp,
            title="奇遇归来",
        )
        return result

    def _do_keepsakes(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        user = self._user(uid, name)
        gate = self._nick_gate(user)
        if gate is not None:
            return gate
        lines = [f"{item} ×{count}" for item, count in user.keepsakes.items()]
        return ActionResult(
            title=f"{user.display_name}的纪念物",
            lines=lines or ["还没有收藏。发「奇遇」去发现小故事吧！"],
            buttons=[Button("奇遇", "养鱼 奇遇"), Button("更多", "养鱼 更多")],
        )

    def _guess_buttons(self, game: Dict) -> List[Button]:
        return [
            Button(str(n), f"养鱼 猜鱼 {n}")
            for n in range(game["low"], game["high"] + 1)
        ] + [
            Button("更多", "养鱼 更多")
        ]

    def _do_guess(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        user, gate = self._care_gate(uid, name)
        if gate is not None:
            return gate
        cfg, fish = self.cfg.guess, self.state.fish
        game = self.state.pending_guess.get(uid)
        pick, _, token = (arg or "").strip().partition("@")
        if not pick:
            if game:
                return ActionResult(
                    title="猜鱼心思",
                    lines=[
                        f"它心里的数字在 {game['low']}～{game['high']}，还剩 {game['left']} 次机会。"
                    ],
                    buttons=self._guess_buttons(game),
                )
            if user.last_guess_at is not None:
                remain = cfg.cooldown_min * 60 - (self.clock() - user.last_guess_at)
                if remain > 0:
                    return self._cd_busy("猜鱼", remain)
            if fish.energy < cfg.energy_cost:
                return ActionResult(
                    ok=False,
                    title="游不动了",
                    lines=[f"猜鱼需要 {cfg.energy_cost:g} 活力，先投喂或等它休息吧。"],
                    buttons=self._main_buttons(),
                )
            fish.energy -= cfg.energy_cost
            user.last_guess_at = self.clock()
            game = {
                "hidden": self.rng.randrange(10) + 1,
                "low": 1,
                "high": 10,
                "left": cfg.attempts,
                "token": secrets.token_hex(8),
                "expires": self.clock() + cfg.expire_min * 60,
            }
            self.state.pending_guess[uid] = game
            return ActionResult(
                event="game_open",
                title="猜鱼心思",
                lines=[
                    "它偷偷想了一个 1～10 的数字！",
                    f"机会：{cfg.attempts}次 · 时限：{cfg.expire_min}分钟",
                    "操作：点数字按钮，或发送「猜鱼 数字」。",
                    "提示：猜错会告诉你大了还是小了。",
                    f"猜中：白饭 +{cfg.reward_snacks}、心情 +{cfg.mood_win:g}",
                    f"机会用完：心情 +{cfg.mood_miss:g}",
                ],
                deltas={"活力": -cfg.energy_cost},
                buttons=self._guess_buttons(game),
            )
        if not game:
            return ActionResult(
                ok=False,
                title="没有开局",
                lines=["先发「猜鱼」开局；超时的游戏已结束。"],
                buttons=self._main_buttons(),
            )
        # 升级前的旧按钮带标记；标记不符说明点的是已经结束的那一轮。
        if token and token != game.get("token"):
            return ActionResult(
                ok=False,
                title="这轮猜鱼已结束",
                lines=["这是旧按钮啦，发「猜鱼」查看当前进度。"],
                buttons=self._main_buttons(),
            )
        if pick not in {str(n) for n in range(game["low"], game["high"] + 1)}:
            return ActionResult(
                ok=False,
                title="换个数字",
                lines=[f"请输入 {game['low']}～{game['high']} 的整数，这次不扣机会。"],
                buttons=self._guess_buttons(game),
            )
        n = int(pick)
        game["left"] -= 1
        won = n == game["hidden"]
        if not won and game["left"] > 0:
            if n < game["hidden"]:
                game["low"] = n + 1
            else:
                game["high"] = n - 1
            return ActionResult(
                title="猜鱼心思",
                lines=[
                    f"{'小了' if n < game['hidden'] else '大了'}！大肥鱼故意憋着笑，吐了个泡泡给你提示。",
                    f"还剩 {game['left']} 次，范围 {game['low']}～{game['high']}。"
                ],
                buttons=self._guess_buttons(game),
            )
        del self.state.pending_guess[uid]
        before = fish.mood
        fish.mood = actions.clamp(fish.mood + (cfg.mood_win if won else cfg.mood_miss))
        deltas = {"心情": fish.mood - before}
        if won:
            user.rice += cfg.reward_snacks
            deltas["白饭"] = cfg.reward_snacks
        lines = [
            f"猜中了！它惊讶得吐了个爱心泡泡。答案就是 {game['hidden']}。"
            if won
            else f"机会用完啦！它悄悄告诉你：答案是 {game['hidden']}。蹭蹭手指，下次再猜～"
        ]
        return self._commit(user, "guess", deltas, lines, cfg.exp, title="猜鱼结算")

    def _do_treasure(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        user, gate = self._care_gate(uid, name)
        if gate is not None:
            return gate
        cfg, fish = self.cfg.treasure, self.state.fish
        game = self.state.pending_treasure
        step, _, relay_token = (arg or "").strip().partition("@")
        # 升级前的旧按钮带标记；标记不符说明点的是已经结束的那一轮。
        if relay_token:
            if not game or relay_token != game.get("token"):
                return ActionResult(
                    ok=False,
                    title="这轮寻宝已结束",
                    lines=["这是上一轮的接力按钮，当前寻宝进度没有改变。"],
                    buttons=self._main_buttons(),
                )
        roles = ("探路", "搬石", "开箱")
        if not game:
            if step:
                return ActionResult(
                    ok=False,
                    title="没有寻宝队伍",
                    lines=["先发「寻宝」查看并开启接力。"],
                    buttons=self._main_buttons(),
                )
            remain = self._cooldown_left("treasure", cfg.cooldown_min)
            if remain:
                return self._cd_busy("寻宝", remain)
            game = {
                "got": {},
                "token": secrets.token_hex(8),
                "expires": self.clock() + cfg.expire_min * 60,
            }
            self.state.pending_treasure = game
            fish.cooldowns["treasure"] = self.clock()
        expected = roles[len(game["got"])]
        buttons = [
            Button(f"接力：{expected}", f"养鱼 寻宝 {expected}"),
            Button("更多", "养鱼 更多"),
        ]
        if not step:
            return ActionResult(
                title="合力寻宝",
                lines=[
                    f"池底发现神秘宝箱！{cfg.expire_min} 分钟内由三位不同鱼友依次探路 → 搬石 → 开箱。",
                    f"成功后每人白饭 +{cfg.reward_snacks}，鱼心情 +{cfg.reward_mood:g}；超时无奖励、不扣道具。",
                    f"进度 {len(game['got'])}/3，下一步发「寻宝 {expected}」。",
                ],
                buttons=buttons,
            )
        if uid in game["got"] or step != expected:
            return ActionResult(
                ok=False,
                title="接力等你",
                lines=[
                    f"下一步是「寻宝 {expected}」，需要尚未参与的鱼友来完成；每人只能接力一次。"
                ],
                buttons=buttons,
            )
        game["got"][uid] = user.display_name
        if len(game["got"]) < len(roles):
            next_role = roles[len(game["got"])]
            next_token = secrets.token_hex(8)
            game["token"] = next_token
            return ActionResult(
                title="寻宝接力",
                lines=[
                    f"{user.display_name} 完成了{step}！进度 {len(game['got'])}/3，等另一位鱼友「寻宝 {next_role}」。"
                ],
                buttons=[
                    Button(f"接力：{next_role}", f"养鱼 寻宝 {next_role}"),
                    Button("更多", "养鱼 更多"),
                ],
            )
        self.state.pending_treasure = None
        for participant in game["got"]:
            keeper = self.state.users[participant]
            keeper.rice += cfg.reward_snacks
            if participant != uid:
                keeper.intimacy += 1
                keeper.total_interactions += 1
                self.state.community_exp += 1
        before = fish.mood
        fish.mood = actions.clamp(fish.mood + cfg.reward_mood)
        return self._commit(
            user,
            "treasure_finish",
            {"心情": fish.mood - before, "白饭": cfg.reward_snacks},
            [
                "宝箱打开，白饭哗啦啦飘了出来！",
                f"感谢 {'、'.join(game['got'].values())}：每人白饭 +{cfg.reward_snacks}、亲密 +1。",
            ],
            cfg.exp,
            title="寻宝成功",
        )

    # -------------------------------------------------- 群玩法
    def _do_rank(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        users = sorted(
            (u for u in self.state.users.values() if u.intimacy > 0), key=lambda u: -u.intimacy
        )[:5]
        lines = []
        if not users:
            lines.append("还没有鱼友照顾过它。发「投喂」抢先登榜！")
        medals = ["🥇", "🥈", "🥉", "4.", "5."]
        for i, u in enumerate(users):
            lines.append(
                f"{medals[i]} {u.display_name} · 亲密 {u.intimacy} · 累计 {u.total_interactions} 次"
            )
        r = ActionResult(title="贡献排行", lines=lines)
        r.buttons = self._main_buttons()
        return r

    def _round_event(self, text: str) -> None:
        self.state.round_events.append(text)
        self.state.round_events[:] = self.state.round_events[-6:]

    # -------------------------------------------------- 新衣铺与换装
    @staticmethod
    def _costume_buttons_back() -> List[Button]:
        return [Button("↩ 回新衣铺", "养鱼 商店"), Button("📖 更多", "养鱼 更多")]

    def _wallet_text(self, user: UserInfo) -> str:
        return f"白饭 {user.rice} · Token {user.tokens}"

    @staticmethod
    def _parse_slot(text: str) -> Optional[str]:
        value = (text or "").strip()
        for key, slot_name in costumes.SLOTS:
            if value in (key, slot_name):
                return key
        return None

    def _shop_menu_buttons(self) -> List[Button]:
        buttons = [Button(slot_name, f"养鱼 商店 {slot_name}") for _, slot_name in costumes.SLOTS]
        buttons.append(Button("🧥 换装", "养鱼 换装"))
        buttons.append(Button("📖 更多", "养鱼 更多"))
        return buttons

    def _shop_home(self, user: UserInfo) -> ActionResult:
        owned = set(user.wardrobe)
        outfit = costumes.normalize_outfit(self.state.outfit)
        featured_owned = sum(1 for item in costumes.FEATURED.values() if item in owned)
        featured_worn = sum(
            1 for slot, item in costumes.FEATURED.items() if outfit.get(slot) == item
        )
        lines = [
            f"新衣铺开张啦！用白饭和 Token 给大肥鱼添新衣。当前余额：{self._wallet_text(user)}",
            "每个部位同时只能穿一件，换装免费，衣柜永久保留、换鱼也不丢。",
            f"🏮 当前装扮：{costumes.outfit_summary(outfit) if outfit else '还没换装'}",
            "主推五件套（" + "、".join(costumes.FEATURED_NAMES) + f"）：已拥有 {featured_owned}/5，"
            f"已穿齐 {featured_worn}/5；五件穿齐可解锁全套盛装造型。",
            "点一个部位看看在售服饰吧～",
        ]
        return ActionResult(
            title="新衣铺",
            lines=lines,
            buttons=self._shop_menu_buttons(),
            data={"outfit_preview": True},
        )

    def _shop_slot(self, user: UserInfo, slot: str) -> ActionResult:
        slot_name = costumes.SLOT_NAMES[slot]
        items = costumes.items_for_slot(slot)
        owned = set(user.wardrobe)
        outfit = costumes.normalize_outfit(self.state.outfit)
        lines = [
            f"{slot_name}·共 {len(items)} 件；当前余额：{self._wallet_text(user)}",
            "未拥有的点按钮就能买，已拥有的可以点「穿上」。",
        ]
        buttons: List[Button] = []
        for costume in items:
            price = costumes.price_text(costume)
            if costume.id in owned:
                if outfit.get(slot) == costume.id:
                    lines.append(f"· {costume.name}（{price}）—— 正穿在身上｜{costume.desc}")
                else:
                    lines.append(f"· {costume.name}（{price}）—— 已拥有｜{costume.desc}")
                    buttons.append(
                        Button(f"穿上{costume.name}", f"养鱼 穿上 {costume.name}")
                    )
            else:
                lines.append(f"· {costume.name}（{price}）｜{costume.desc}")
                buttons.append(
                    Button(f"买{costume.name}", f"养鱼 商店 买 {costume.name}")
                )
        buttons.extend(self._costume_buttons_back())
        return ActionResult(
            title=f"新衣铺 · {slot_name}",
            lines=lines,
            buttons=buttons,
            data={"outfit_preview": True},
        )

    def _shop_confirm(self, user: UserInfo, item_name: str) -> ActionResult:
        costume = costumes.BY_NAME.get(item_name)
        if costume is None:
            return ActionResult(
                ok=False,
                title="没有这件衣服",
                lines=[
                    f"新衣铺里没有「{item_name or '（空）'}」这件。",
                    "可以发「养鱼 商店」看看在售服饰。",
                ],
                buttons=self._shop_menu_buttons(),
                data={"outfit_preview": True},
            )
        if costume.id in user.wardrobe:
            return ActionResult(
                ok=False,
                title="已经拥有",
                lines=[f"「{costume.name}」已经在你的衣柜里啦，直接换上就好。"],
                buttons=[
                    Button(f"穿上{costume.name}", f"养鱼 穿上 {costume.name}"),
                    Button("↩ 回新衣铺", "养鱼 商店"),
                ],
                data={"outfit_preview": True},
            )
        unit = "白饭" if costume.currency == "rice" else "Token"
        wallet = user.rice if costume.currency == "rice" else user.tokens
        if wallet < costume.price:
            return ActionResult(
                ok=False,
                title="余额不够",
                lines=[
                    f"「{costume.name}」要 {unit}×{costume.price}，你现在只有 {unit}×{wallet}。",
                    "签到、钓鱼、游历、许愿都能攒资源～",
                ],
                buttons=[
                    Button("↩ 回新衣铺", "养鱼 商店"),
                    Button("📅 签到", "养鱼 签到"),
                    Button("🎣 钓鱼", "养鱼 钓鱼"),
                ],
                data={"outfit_preview": True},
            )
        lines = [
            f"确认花 {unit}×{costume.price} 买下「{costume.name}」"
            f"（{costumes.SLOT_NAMES[costume.slot]}·{costume.rarity}）吗？",
            costume.desc,
            f"买下后余额：{unit}×{wallet - costume.price}；衣柜永久保留，换鱼也不丢。",
        ]
        return ActionResult(
            title="确认购买",
            lines=lines,
            buttons=[
                Button("✅ 确认购买", f"养鱼 商店 确认 {costume.name}"),
                Button("🤔 再想想", f"养鱼 商店 {costumes.SLOT_NAMES[costume.slot]}"),
            ],
            data={"outfit_preview": True},
        )

    def _shop_buy(self, user: UserInfo, item_name: str) -> ActionResult:
        costume = costumes.BY_NAME.get(item_name)
        if costume is None:
            return ActionResult(
                ok=False,
                title="没有这件衣服",
                lines=[f"新衣铺里没有「{item_name or '（空）'}」这件。"],
                buttons=self._shop_menu_buttons(),
                data={"outfit_preview": True},
            )
        if costume.id in user.wardrobe:
            return ActionResult(
                ok=False,
                title="已经拥有",
                lines=[f"「{costume.name}」已经在你的衣柜里啦，不用重复购买。"],
                buttons=[
                    Button(f"穿上{costume.name}", f"养鱼 穿上 {costume.name}"),
                    Button("↩ 回新衣铺", "养鱼 商店"),
                ],
                data={"outfit_preview": True},
            )
        if costume.currency == "rice":
            if user.rice < costume.price:
                return ActionResult(
                    ok=False,
                    title="余额不够",
                    lines=[f"白饭不够买「{costume.name}」：需要 {costume.price}，现在 {user.rice}。"],
                    buttons=[Button("↩ 回新衣铺", "养鱼 商店"), Button("📅 签到", "养鱼 签到")],
                    data={"outfit_preview": True},
                )
            user.rice -= costume.price
        else:
            if user.tokens < costume.price:
                return ActionResult(
                    ok=False,
                    title="余额不够",
                    lines=[f"Token 不够买「{costume.name}」：需要 {costume.price}，现在 {user.tokens}。"],
                    buttons=[Button("↩ 回新衣铺", "养鱼 商店"), Button("🎣 钓鱼", "养鱼 钓鱼")],
                    data={"outfit_preview": True},
                )
            user.tokens -= costume.price
        user.wardrobe.append(costume.id)
        lines = [
            f"「{costume.name}」到手啦！已放进你的衣柜，换鱼也会保留。",
            costume.flavor,
            f"当前余额：{self._wallet_text(user)}",
        ]
        return ActionResult(
            title="买好了",
            lines=lines,
            buttons=[
                Button("👗 马上穿上", f"养鱼 穿上 {costume.name}"),
                Button("↩ 回新衣铺", "养鱼 商店"),
                Button("🧥 换装", "养鱼 换装"),
            ],
            data={"outfit_preview": True},
        )

    def _do_shop(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        if self.state.status == "ended":
            return self._ended_more()
        user = self._user(uid, name)
        gate = self._nick_gate(user)
        if gate is not None:
            return gate
        text = (arg or "").strip()
        if not text:
            return self._shop_home(user)
        if text.startswith("买 "):
            return self._shop_confirm(user, text[2:].strip())
        if text.startswith("确认 "):
            return self._shop_buy(user, text[3:].strip())
        slot = self._parse_slot(text)
        if slot:
            return self._shop_slot(user, slot)
        return ActionResult(
            ok=False,
            title="新衣铺",
            lines=[
                "没看明白要买哪件。可以点下面的部位按钮逛逛，或发「养鱼 商店 买 商品名」。",
                f"当前余额：{self._wallet_text(user)}",
            ],
            buttons=self._shop_menu_buttons(),
            data={"outfit_preview": True},
        )

    def _do_outfit(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        if self.state.status == "ended":
            return self._ended_more()
        user = self._user(uid, name)
        gate = self._nick_gate(user)
        if gate is not None:
            return gate
        outfit = costumes.normalize_outfit(self.state.outfit)
        slot = self._parse_slot(arg or "")
        if slot:
            return self._outfit_slot(user, slot, outfit)
        owned = set(user.wardrobe)
        lines = ["试衣间开张～这是大肥鱼现在的装扮，点部位就能换上你衣柜里的服饰。"]
        for key, slot_name in costumes.SLOTS:
            costume = costumes.BY_ID.get(outfit.get(key, ""))
            owned_count = sum(1 for item in costumes.items_for_slot(key) if item.id in owned)
            lines.append(
                f"{slot_name}：{costume.name if costume else '—'}"
                f"（你已拥有 {owned_count}/{len(costumes.items_for_slot(key))}）"
            )
        if costumes.is_full_set(outfit):
            lines.append("🎉 主推五件套穿齐，当前展示的是「全套盛装」造型！")
        else:
            lines.append(
                "套装提示：" + " + ".join(costumes.FEATURED_NAMES) + " 穿齐可解锁全套盛装。"
            )
        if not outfit:
            lines.append("还没换过装？先去新衣铺逛逛，或者点部位试试衣柜里的衣服。")
        buttons = [Button(slot_name, f"养鱼 换装 {slot_name}") for _, slot_name in costumes.SLOTS]
        buttons += [Button("🏮 新衣铺", "养鱼 商店"), Button("📖 更多", "养鱼 更多")]
        return ActionResult(
            title="换装试衣间",
            lines=lines,
            buttons=buttons,
            data={"outfit_preview": True},
        )

    def _outfit_slot(self, user: UserInfo, slot: str, outfit: Dict[str, str]) -> ActionResult:
        slot_name = costumes.SLOT_NAMES[slot]
        owned = set(user.wardrobe)
        items = [costume for costume in costumes.items_for_slot(slot) if costume.id in owned]
        if not items:
            return ActionResult(
                ok=False,
                title=f"换装 · {slot_name}",
                lines=[f"你在{slot_name}还没有衣服。", "去新衣铺看看新年服饰吧～"],
                buttons=[Button("🏮 新衣铺", "养鱼 商店"), Button("↩ 回试衣间", "养鱼 换装")],
                data={"outfit_preview": True},
            )
        current = outfit.get(slot, "")
        current_name = costumes.BY_ID[current].name if current in costumes.BY_ID else "—"
        lines = [f"{slot_name}·你已拥有 {len(items)} 件；当前：{current_name}"]
        buttons: List[Button] = []
        for costume in items:
            if costume.id == current:
                lines.append(f"· {costume.name}（已穿）｜{costume.desc}")
            else:
                lines.append(f"· {costume.name}｜{costume.desc}")
                buttons.append(Button(f"穿上{costume.name}", f"养鱼 穿上 {costume.name}"))
        if current:
            buttons.append(Button(f"脱下{slot_name}", f"养鱼 脱下 {slot_name}"))
        buttons += [Button("↩ 回试衣间", "养鱼 换装"), Button("🏮 新衣铺", "养鱼 商店")]
        return ActionResult(
            title=f"换装 · {slot_name}",
            lines=lines,
            buttons=buttons,
            data={"outfit_preview": True},
        )

    def _do_equip(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        if self.state.status == "ended":
            return self._ended_more()
        user = self._user(uid, name)
        gate = self._nick_gate(user)
        if gate is not None:
            return gate
        target = (arg or "").strip()
        costume = costumes.BY_NAME.get(target)
        if costume is None:
            return ActionResult(
                ok=False,
                title="没找到这件衣服",
                lines=[
                    f"没有叫「{target or '（空）'}」的服饰。",
                    "可以点下面的「换装」看看能穿什么。",
                ],
                buttons=[Button("🧥 换装", "养鱼 换装"), Button("🏮 新衣铺", "养鱼 商店")],
                data={"outfit_preview": True},
            )
        if costume.id not in user.wardrobe:
            slot_name = costumes.SLOT_NAMES[costume.slot]
            return ActionResult(
                ok=False,
                title="还没有这件衣服",
                lines=[
                    f"「{costume.name}」还没入手，去新衣铺看看（{costumes.price_text(costume)}）。"
                ],
                buttons=[
                    Button("🏮 新衣铺", "养鱼 商店"),
                    Button(f"看{slot_name}", f"养鱼 商店 {slot_name}"),
                ],
                data={"outfit_preview": True},
            )
        outfit = costumes.normalize_outfit(self.state.outfit)
        if outfit.get(costume.slot) == costume.id:
            return ActionResult(
                ok=False,
                title="已经穿着啦",
                lines=[f"大肥鱼身上正穿着「{costume.name}」呢。", costume.flavor],
                buttons=[Button("🧥 换装", "养鱼 换装"), Button("🏮 新衣铺", "养鱼 商店")],
                data={"outfit_preview": True},
            )
        outfit[costume.slot] = costume.id
        self.state.outfit = outfit
        slot_name = costumes.SLOT_NAMES[costume.slot]
        lines = [f"{user.display_name}给大肥鱼换上了「{costume.name}」（{slot_name}）。", costume.flavor]
        if costumes.is_full_set(outfit):
            lines.append("🎉 主推五件套穿齐！大肥鱼换上了全套盛装造型，快看看效果～")
        buttons = [
            Button("🧥 换装", "养鱼 换装"),
            Button(f"脱下{slot_name}", f"养鱼 脱下 {slot_name}"),
            Button("🏮 新衣铺", "养鱼 商店"),
        ]
        return ActionResult(
            title=f"换装 · {costume.name}",
            lines=lines,
            buttons=buttons,
            data={"outfit_preview": True},
        )

    def _do_unequip(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        if self.state.status == "ended":
            return self._ended_more()
        user = self._user(uid, name)
        gate = self._nick_gate(user)
        if gate is not None:
            return gate
        outfit = costumes.normalize_outfit(self.state.outfit)
        slot = self._parse_slot(arg or "")
        if slot is None:
            wearing = [
                Button(
                    f"脱下{costumes.SLOT_NAMES[key]}",
                    f"养鱼 脱下 {costumes.SLOT_NAMES[key]}",
                )
                for key in costumes.SLOT_KEYS
                if key in outfit
            ]
            lines = [
                "想脱哪一件？点下面按钮就行。"
                if wearing
                else "大肥鱼现在什么都没穿，不用脱啦～"
            ]
            buttons = wearing + [Button("🧥 换装", "养鱼 换装"), Button("🏮 新衣铺", "养鱼 商店")]
            return ActionResult(
                ok=False,
                title="换装",
                lines=lines,
                buttons=buttons,
                data={"outfit_preview": True},
            )
        if slot not in outfit:
            return ActionResult(
                ok=False,
                title="这个部位没穿衣服",
                lines=[f"{costumes.SLOT_NAMES[slot]}空着呢。"],
                buttons=[Button("🧥 换装", "养鱼 换装"), Button("🏮 新衣铺", "养鱼 商店")],
                data={"outfit_preview": True},
            )
        old = costumes.BY_ID.get(outfit.pop(slot))
        self.state.outfit = outfit
        old_name = old.name if old else "服饰"
        lines = [f"把「{old_name}」脱下来收回衣柜了。"]
        return ActionResult(
            title="换装",
            lines=lines,
            buttons=[Button("🧥 换装", "养鱼 换装"), Button("🏮 新衣铺", "养鱼 商店")],
            data={"outfit_preview": True},
        )

    def _do_build(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        user = self._user(uid, name)
        gate = self._nick_gate(user)
        if gate is not None:
            return gate
        lines = []
        target = (arg or "").strip()
        if target:
            if target not in DECORATIONS:
                return ActionResult(
                    ok=False, title="建设", lines=["请选择水草角、贝壳小屋或月亮灯。"]
                )
            donors = self.state.decorations.setdefault(target, {})
            if sum(donors.values()) >= DECORATIONS[target]:
                return ActionResult(
                    ok=False,
                    title="已经建好啦",
                    lines=["材料未扣除，换个项目继续建设吧。"],
                    buttons=[Button("建设", "养鱼 建设")],
                )
            if user.materials < 1:
                return ActionResult(
                    ok=False,
                    title="还缺材料",
                    lines=["完成今日心愿、周委托或成功奇遇可获材料，每次捐1份。"],
                    buttons=[Button("心愿", "养鱼 心愿"), Button("奇遇", "养鱼 奇遇")],
                )
            user.materials -= 1
            donors[uid] = donors.get(uid, 0) + 1
            lines.append("材料刚放进池塘，大肥鱼就游来闻了闻，像是在检查新家。")
            lines.append(f"{user.display_name}为{target}捐出1份材料，谢谢搭把手！")
            if sum(donors.values()) == DECORATIONS[target]:
                built_flavor = {
                    "水草角": "新长出的水草轻轻摇晃，大肥鱼立刻钻进去玩了一圈。",
                    "贝壳小屋": "贝壳小屋在水底闪闪发亮，大肥鱼探头探脑地看了好久。",
                    "月亮灯": "月亮灯亮起柔和的光，大肥鱼在光影里慢慢游了一圈。",
                }[target]
                lines.append(built_flavor)
                lines.append(f"{target}建成！已加入鱼塘场景，换鱼后继续保留。")
                if self.state.status == "alive":
                    self._round_event(f"鱼友们一起建成了{target}")
        lines.extend(
            [
                f"你的建设材料：{user.materials}份。每次点击捐1份材料。",
                "心愿完成时参与者、成功奇遇各得1份材料；周委托贡献者各得2份。装饰与进度跨鱼保留，仅改变外观。",
            ]
        )
        buttons = []
        for decor, cost in DECORATIONS.items():
            donors = self.state.decorations.get(decor, {})
            total = sum(donors.values())
            lines.append(f"{decor}：{'已建成' if total >= cost else f'{total}/{cost}'}")
            if donors:
                top = sorted(donors.items(), key=lambda kv: -kv[1])[:3]
                lines.append(
                    "  共建鱼友："
                    + "、".join(f"{self.state.users[k].display_name}({v})" for k, v in top)
                )
            if total < cost:
                buttons.append(Button(f"捐给{decor}·1份", f"养鱼 建设 {decor}"))
        buttons.extend([Button("纪念册", "养鱼 纪念册"), Button("更多", "养鱼 更多")])
        if target:
            buttons.extend(self._daily_buttons(include_minigames=False))
            buttons.append(Button("🎮 小游戏", "养鱼 小游戏"))
        return ActionResult(title="共建鱼塘", lines=lines, buttons=buttons)

    def _memorial_snapshot(self) -> Dict:
        # Freeze both names and scenery before the next fish or nickname changes them.
        return deepcopy(
            {
                "fish": self.state.fish.to_dict(),
                "decorations": self.state.decorations,
                "outfit": self.state.outfit,
                "personality": self._personality(),
                "participants": [
                    {"uid": uid, "name": self.state.users[uid].display_name, **stats}
                    for uid, stats in self.state.round_stats.items()
                ],
                "events": self.state.round_events,
            }
        )

    def _do_memorial(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        total = len(self.state.archive)
        if not total:
            return ActionResult(
                title="鱼塘纪念册",
                lines=["还没有合影。毕业或离别时会自动保存这一轮的故事。"],
                buttons=[Button("更多", "养鱼 更多")],
            )
        try:
            number = int(arg) if arg else total
        except ValueError:
            number = 0
        if not 1 <= number <= total:
            return ActionResult(
                ok=False,
                title="选择纪念页",
                lines=[f"请输入「养鱼 纪念册 序号」，范围1～{total}。"],
            )
        page = deepcopy(self.state.archive[number - 1])
        lines = memorial_lines(page)
        buttons = []
        if number > 1:
            buttons.append(Button("上一页", f"养鱼 纪念册 {number - 1}"))
        if number < total:
            buttons.append(Button("下一页", f"养鱼 纪念册 {number + 1}"))
        buttons.extend([Button("更多", "养鱼 更多")])
        return ActionResult(
            title=f"鱼塘纪念册 · {number}/{total}",
            lines=lines,
            data={"memorial": page},
            buttons=buttons,
        )

    def _do_archive(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        arc = self.state.archive
        lines = []
        if not arc:
            lines.append("图鉴还是空的。把鱼养成大肥鱼并「出栏」，就能在这里留名！")
        else:
            lines.append(f"已收录 {len(arc)} 条档案（最近 8 条）：")
            for e in arc[-8:]:
                mark = "🏆" if e.get("reason") == "graduated" else "💔"
                lines.append(
                    f"{mark} {e.get('fish_name', '?')} · {e.get('grade', 'C')} 级 · "
                    f"体重 {e.get('weight', 0)} · 相伴 {e.get('days', 0)} 天"
                )
        personality = self._personality()
        if personality:
            lines.insert(0, f"本轮性格：{personality}")
        r = ActionResult(title="出栏图鉴", lines=lines)
        r.buttons = [
            Button("最新合影", "养鱼 纪念册"),
            Button("建设", "养鱼 建设"),
            *self._main_buttons()[:9],
        ]
        return r

    # -------------------------------------------------- 结束与重开
    def _do_graduate(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        if self.state.status == "ended":
            return self._settlement_result()
        user = self._user(uid, name)
        gate = self._nick_gate(user)
        if gate is not None:
            return gate
        miss = growth.graduate_missing(self.state.fish, self.cfg)
        if miss:
            r = ActionResult(
                ok=False,
                title="还差一点",
                lines=["出栏条件未满足：" + "、".join(miss), "再养一养吧。"],
            )
            r.buttons = self._main_buttons()
            return r
        self._end("graduated", self.clock())
        return self._settlement_result()

    def _do_restart(self, uid: str, name: str, arg: Optional[str]) -> ActionResult:
        self._touch()
        user = self._user(uid, name)
        gate = self._nick_gate(user)
        if gate is not None:
            return gate
        if self.state.status != "ended":
            r = ActionResult(
                ok=False, title="还活着呢", lines=["这条鱼还活蹦乱跳，可不能说换就换～"]
            )
            r.buttons = self._main_buttons()
            return r
        now = self.clock()
        cfg = self.cfg
        fish = FishState(
            name=actions.choice(self.rng, FISH_NAMES),
            weight=cfg.start_weight,
            satiety=cfg.start_satiety,
            mood=cfg.start_mood,
            clean=cfg.start_clean,
            energy=cfg.start_energy,
            born_at=now,
            last_tick=now,
        )
        self.state.fish = fish
        self.state.status = "alive"
        self.state.end_reason = None
        self.state.end_at = None
        self.state.end_summary = None
        self.state.pending_play = None
        self.state.pending_guess.clear()
        self.state.pending_treasure = None
        self.state.pending_rescue = None
        self.state.pending_adventure = None
        self.state.pending_travel = None
        self.state.round_stats.clear()
        self.state.round_events.clear()
        self.state.daily_diary = None
        self.state.minigames_unlocked = False
        for u in self.state.users.values():
            u.intimacy = 0  # 亲密跟着鱼走；钱包和累计次数保留
            u.cooldowns.clear()
        r = ActionResult(
            event="restart",
            title="新的一生",
            lines=[
                actions.choice(self.rng, actions.NEW_FISH),
                f"这一尾叫「{fish.name}」。档案、白饭、Token、海苔、材料、装饰、衣柜和装扮都还在，接着加油！",
            ],
        )
        r.buttons = self._main_buttons()
        return r

    def _do_help(
        self, uid: Optional[str] = None, name: Optional[str] = None, arg: Optional[str] = None
    ) -> ActionResult:
        r = ActionResult(title="帮助", lines=list(HELP_LINES))
        r.buttons = self._main_buttons()
        return r

    # -------------------------------------------------- 结算
    def _end(self, reason: str, now: float, force_grade: Optional[str] = None) -> None:
        if self.state.status == "ended":
            return
        fish = self.state.fish
        keeper = self._top_keeper()
        score_val = growth.score(fish, keeper[1] if keeper else 0.0, self.cfg)
        grade_val = force_grade or growth.grade(score_val, self.cfg)
        days = round(max(0.0, now - fish.born_at) / 86400.0, 1)
        rewards: List[Tuple[str, int]] = []
        if reason == "graduated":
            ranked = sorted(
                (u for u in self.state.users.values() if u.intimacy > 0), key=lambda u: -u.intimacy
            )
            base = growth.reward_for_grade(grade_val, self.cfg)
            if ranked and base > 0:
                first = ranked[0]
                first.rice += base
                rewards.append((first.display_name or "匿名鱼友", base))
                half = base // 2
                for u in ranked[1:3]:
                    if half > 0:
                        u.rice += half
                        rewards.append((u.display_name or "匿名鱼友", half))
        self.state.end_summary = {
            "reason": reason,
            "fish_name": fish.name,
            "grade": grade_val,
            "score": score_val,
            "weight": round(fish.weight, 1),
            "mood": round(fish.mood),
            "clean": round(fish.clean),
            "days": days,
            "top_keeper": keeper[0] if keeper else None,
            "top_intimacy": keeper[1] if keeper else 0,
            "rewards": rewards,
            "ended_at": now,
        }
        self.state.end_reason = reason
        self.state.end_at = now
        self.state.status = "ended"
        self.state.pending_adventure = None
        self.state.pending_travel = None
        self.state.pending_play = None
        self.state.pending_guess.clear()
        self.state.pending_treasure = None
        self.state.archive.append(
            {
                "fish_name": fish.name,
                "reason": reason,
                "grade": grade_val,
                "score": score_val,
                "weight": round(fish.weight, 1),
                "days": days,
                "ended_at": now,
                "memorial": self._memorial_snapshot(),
            }
        )
        self.state.archive[:] = self.state.archive[-ARCHIVE_LIMIT:]

    def _settlement_result(self) -> ActionResult:
        s = self.state.end_summary or {}
        if self.state.end_reason == "graduated":
            lines = [
                f"锣声一响，「{s.get('fish_name', '')}」风光出栏！",
                f"综合评分 {s.get('score', 0)} —— 评级 {s.get('grade', 'C')}",
                f"体重 {s.get('weight', 0)} · 心情 {s.get('mood', 0)} · 洁净 {s.get('clean', 0)}",
                f"相伴 {s.get('days', 0)} 天 · 最上心的鱼友：{s.get('top_keeper') or '暂无'}",
            ]
            for name, amount in s.get("rewards") or []:
                lines.append(f"感谢 {name} 的悉心照料：白饭 +{amount}")
            lines.append("它游进了更宽阔的池塘，档案已收录进图鉴。")
            event, title = "graduated", "出栏大典"
        else:
            lines = [
                f"饿了太久，「{s.get('fish_name', '')}」收拾小包袱游向了大海……",
                f"综合评分 {s.get('score', 0)} —— 评级 C（遗憾收场）",
                f"相伴 {s.get('days', 0)} 天。下次记得常回家看看。",
            ]
            event, title = "runaway", "不辞而别"
        r = ActionResult(event=event, title=title, lines=lines)
        r.data = {"summary": s, "status": "ended"}
        if self.state.archive and self.state.archive[-1].get("memorial"):
            r.data["memorial"] = deepcopy(self.state.archive[-1])
        r.buttons = self._end_buttons()
        return r


def memorial_lines(page: Dict) -> List[str]:
    lines = [
        f"{page.get('fish_name', '?')} · {'毕业合影' if page.get('reason') == 'graduated' else '离别留念'}",
        f"{page.get('grade', 'C')}级 · 体重{page.get('weight', 0)} · 相伴{page.get('days', 0)}天",
    ]
    snapshot = page.get("memorial")
    if not isinstance(snapshot, dict):
        return lines + ["旧版档案：当时未记录合影、参与者与故事。"]
    if snapshot.get("personality"):
        lines.append("本轮性格：" + snapshot["personality"])
    raw_people = snapshot.get("participants")
    people = (
        [person for person in raw_people if isinstance(person, dict)]
        if isinstance(raw_people, list)
        else []
    )
    lines.append(f"本轮参与照料：{len(people)}位鱼友")
    if people:
        lines.append("首次照料：" + people[0].get("name", "匿名鱼友"))
        for key, title in (
            ("care", "照料担当"),
            ("clean", "净水担当"),
            ("adventure", "奇遇发现者"),
        ):
            leader = max(people, key=lambda p: p.get(key, 0))
            if leader.get(key, 0):
                lines.append(f"{title}：{leader.get('name', '匿名鱼友')}（{leader[key]}次）")
        lines.append("合影签名：" + "、".join(p.get("name", "匿名鱼友") for p in people[:12]))
        if len(people) > 12:
            lines.append(f"还有{len(people) - 12}位鱼友，完整名单已保存在档案中。")
    else:
        lines.append("本轮暂无参与记录；旧存档升级前的照料未补记。")
    decorations = snapshot.get("decorations")
    built = completed(decorations) if isinstance(decorations, dict) else []
    lines.append("合影装饰：" + ("、".join(built) or "自然鱼塘"))
    events = snapshot.get("events")
    lines.extend(
        events if isinstance(events, list) and events else ["平凡的陪伴，也是值得收藏的一页。"]
    )
    return lines
