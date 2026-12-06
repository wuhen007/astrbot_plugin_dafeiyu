"""引擎核心循环 / 成长 / 结算 / 重开 / 衰减 的单元测试。

时钟与随机数全部注入，测试完全确定。
"""

import random
import time

import pytest

from game import GameConfig, Pond, PondState, growth
from game.actions import RESCUE_KINDS
from game.engine import ActionResult
from game.state import UserInfo

H = 3600.0


class FakeClock:
    def __init__(self, now=1_700_000_000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds

    def advance_hours(self, hours):
        self.advance(hours * H)


def make_pond(**cfgkw):
    cfg = GameConfig(**cfgkw)
    if "rescue" not in cfgkw:
        cfg.rescue.chance = 0.0
    clock = FakeClock()
    rng = random.Random(42)
    pond = Pond.create("test:group:1", config=cfg, clock=clock, rng=rng)
    pond.handle("u1", "小明", "小游戏")
    return pond, clock


# ---------- 基础动作 ----------
def test_daily_menu_keeps_cooldowns_visible_and_suggests_other_interactions():
    pond, clock = make_pond(start_satiety=30)
    assert pond.handle("u1", "小明", "投喂").ok
    user = pond.state.users["u1"]
    for key in ("snack", "pet", "clean", "fishing"):
        user.cooldowns[key] = clock()

    daily = pond.handle("u1", "小明", "更多", "日常")
    commands = {button.command for button in daily.buttons}
    text = " ".join(daily.lines)

    for command in (
        "养鱼 投喂",
        "养鱼 加餐",
        "养鱼 逗鱼",
        "养鱼 净水",
        "养鱼 钓鱼",
    ):
        assert command in commands
    assert "你刚才陪我玩过" in text
    assert "其他鱼友也能继续陪我玩" in text
    assert "养鱼 签到" in commands
    assert "养鱼 许愿" in commands


def test_daily_menu_invitation_reflects_available_care_actions():
    pond, _ = make_pond(start_satiety=30, start_mood=20, start_clean=20)
    daily = pond.handle("u1", "小明", "更多", "日常")
    text = " ".join(daily.lines)

    assert "肚子有点空" in text
    assert "有点无聊" in text
    assert "想把水弄干净" in text


def test_daily_menu_suggests_shared_sign_in_and_fishing_options():
    pond, _ = make_pond(start_satiety=95, start_mood=95, start_clean=95)
    pond.handle("u1", "小明", "签到")
    user = pond.state.users["u1"]
    user.rice = 0
    daily = pond.handle("u1", "小明", "更多", "日常")
    text = " ".join(daily.lines)

    assert "我今天状态不错" in text
    assert "钓钓鱼" in text
    assert "许个愿" not in text


def test_group_menu_keeps_basic_actions_visible_when_one_user_is_on_cooldown():
    pond, clock = make_pond(start_satiety=30)
    pond.handle("u1", "小明", "投喂")

    result = pond.handle("u2", "小红", "更多", "日常")
    commands = {button.command for button in result.buttons}

    assert "养鱼 投喂" in commands
    assert "养鱼 加餐" in commands
    assert "养鱼 逗鱼" in commands
    assert "养鱼 净水" in commands
    assert "养鱼 钓鱼" in commands
    assert "养鱼 签到" in commands


def test_group_action_result_keeps_completed_action_if_another_user_can_use_it():
    pond, _ = make_pond(start_satiety=30)

    result = pond.handle("u1", "小明", "投喂")

    assert "养鱼 投喂" in {button.command for button in result.buttons}


def test_fishing_chest_reward_reports_the_rice_that_was_granted():
    pond, _ = make_pond()

    class ChestRng:
        @staticmethod
        def random():
            return 0.99

        @staticmethod
        def choice(items):
            return items[0]

    pond.rng = ChestRng()
    result = pond.handle("u1", "小明", "钓鱼")

    assert result.ok
    assert result.deltas["白饭"] == 4
    assert result.deltas["Token"] == 1
    assert any("白饭 ×3" in line for line in result.lines)


def test_returning_after_grace_period_ends_fish_before_care_action():
    pond, clock = make_pond(
        start_satiety=10,
        decay_satiety=1,
        decay_mood=0,
        decay_clean=0,
        regen_energy=0,
        hunger_zero_grace_hours=5,
    )
    clock.advance_hours(20)

    result = pond.handle("u1", "小明", "投喂")

    assert not result.ok
    assert result.event == "blocked"
    assert pond.state.status == "ended"


def test_expired_pending_guess_does_not_block_diary():
    pond, clock = make_pond()
    pond.handle("u1", "小明", "投喂")
    pond.state.pending_guess["u1"] = {
        "hidden": 4, "low": 1, "high": 10, "left": 3, "expires": clock() - 1
    }

    result = pond.handle("u1", "小明", "日记")

    assert result.title == "大肥鱼的今日手记"
    assert "u1" not in pond.state.pending_guess


def test_rescue_pauses_existing_minigame_deadlines_until_resolved():
    pond, clock = make_pond()
    now = clock()
    pond.state.pending_play = {
        "hidden": 1, "opened_by": "u1", "opened_by_name": "小明", "opened_at": now,
        "expires": now + 300,
        "boosted": False,
    }
    pond.state.pending_guess["u1"] = {
        "hidden": 4, "low": 1, "high": 10, "left": 3, "token": "guess",
        "expires": now + 300
    }
    pond.state.pending_travel = {
        "uid": "u1", "name": "小明", "steps": 3, "step": 1, "earned_rice": 0,
        "earned_tokens": 0, "button_token": "trip", "expires": now + 300,
    }
    pond.state.pending_rescue = {
        "kind": "泡泡", "text": "大肥鱼被泡泡困住了", "need": 2, "got": {},
        "started_at": now, "expires": now + 600,
    }
    clock.advance(400)

    pond.handle("u2", "小红", "更多")

    assert pond.state.pending_play is not None
    assert "u1" in pond.state.pending_guess
    assert pond.state.pending_travel is not None

    pond.state.pending_rescue["need"] = 2

    pond.handle("u1", "小明", "救援")
    pond.handle("u2", "小红", "救援")

    assert pond.state.pending_play["opened_at"] == now + 400
    assert pond.state.pending_play["expires"] == now + 700
    assert pond.state.pending_guess["u1"]["expires"] == now + 700
    assert pond.state.pending_travel["expires"] == now + 700


def test_expired_rescue_also_resumes_suspended_game_timeouts():
    pond, clock = make_pond()
    pond.handle("u1", "小明", "昵称", "小明")
    now = clock()
    pond.state.pending_guess["u1"] = {
        "hidden": 4, "low": 1, "high": 10, "left": 3, "token": "guess",
        "expires": now + 120
    }
    pond.state.pending_rescue = {
        "kind": "泡泡", "text": "救援", "need": 2, "got": {"u2": "小红"},
        "started_at": now, "expires": now + 600,
    }
    clock.advance(600)

    pond.handle("u1", "小明", "养鱼")

    assert pond.state.pending_rescue is None
    assert pond.state.pending_guess["u1"]["expires"] == now + 720


def test_new_travel_rewards_are_paid_only_on_return_and_report_totals():
    pond, clock = make_pond()
    user = UserInfo(display_name="小明", nick_set=True, travel_tickets=1, liangdi_seen=True)
    pond.state.users["u1"] = user
    user.rice = 0
    user.tokens = 0
    pond.state.pending_travel = {
        "uid": "u1", "name": "小明", "steps": 2, "step": 0, "earned_rice": 0,
        "earned_tokens": 0, "keepsakes": [], "rewards_staged": True,
        "button_token": "new-trip",
        "friend_encountered": True,
        "expires": clock() + 1800,
    }

    class NoEncounterRng:
        @staticmethod
        def random():
            return 0.99

        @staticmethod
        def randrange(stop):
            return 0

        @staticmethod
        def randint(a, b):
            return a

    pond.rng = NoEncounterRng()
    pond.state.users["u1"].liangdi_seen = True
    user.last_bonus_day = time.strftime("%Y-%m-%d", time.localtime(clock()))
    first = pond.handle("u1", "小明", "游历", "1@new-trip")
    assert first.title == "大肥鱼游历"
    assert user.rice == 0 and user.tokens == 0
    token = pond.state.pending_travel["button_token"]
    finished = pond.handle("u1", "小明", "游历", f"2@{token}")

    assert finished.title == "平安返塘"
    assert user.rice == 1 and user.tokens == 1
    assert finished.deltas == {"白饭": 1, "Token": 1}


def test_staged_travel_rewards_do_not_exceed_one_of_each_currency():
    pond, clock = make_pond()
    pond.state.users["u1"] = UserInfo(
        display_name="小明", nick_set=True, rice=0, tokens=0,
        last_bonus_day=time.strftime("%Y-%m-%d", time.localtime(clock())),
    )
    pond.state.pending_travel = {
        "uid": "u1", "name": "小明", "steps": 3, "step": 0,
        "earned_rice": 1, "earned_tokens": 1, "friend_encountered": True,
        "keepsakes": [], "rewards_staged": True, "button_token": "trip",
        "expires": clock() + 1800,
    }

    class NoEncounterRng:
        @staticmethod
        def random():
            return 0.99

        @staticmethod
        def randrange(stop):
            return 0

        @staticmethod
        def randint(a, b):
            return a

    pond.rng = NoEncounterRng()
    for _ in range(3):
        token = pond.state.pending_travel["button_token"]
        pond.handle("u1", "小明", "游历", f"1@{token}")

    assert pond.state.users["u1"].rice == 1
    assert pond.state.users["u1"].tokens == 1
    assert pond.state.pending_travel is None


def test_trip_meets_at_most_one_friend_and_pays_capped_rewards_on_return():
    pond, clock = make_pond()
    user = UserInfo(display_name="小明", nick_set=True, travel_tickets=1)
    pond.state.users["u1"] = user
    user.last_bonus_day = time.strftime("%Y-%m-%d", time.localtime(clock()))
    user.travel_tickets = 1
    user.rice = 0
    user.tokens = 0
    pond.state.pending_travel = {
        "uid": "u1", "name": "小明", "steps": 4, "step": 0,
        "earned_rice": 0, "earned_tokens": 0, "friend_encountered": False,
        "keepsakes": [], "rewards_staged": True, "button_token": "trip",
        "expires": clock() + 1800,
    }

    class EncounterRng:
        @staticmethod
        def random():
            return 0.0

        @staticmethod
        def randrange(stop):
            return 0

        @staticmethod
        def randint(a, b):
            return a

    pond.rng = EncounterRng()
    user.liangdi_seen = True
    outcomes = [pond.handle("u1", "小明", "游历", "1@trip")]
    assert user.rice == 0 and user.tokens == 0
    for pick in ("1", "2", "1"):
        token = pond.state.pending_travel["button_token"]
        outcomes.append(pond.handle("u1", "小明", "游历", f"{pick}@{token}"))

    text = " ".join(line for outcome in outcomes for line in outcome.lines)
    assert text.count("遇见老朋友") == 1
    assert user.keepsakes == {"Claude的旅行纪念": 1}
    assert user.rice == 1
    assert user.tokens == 1
    assert outcomes[-1].deltas == {"白饭": 1, "Token": 1}


def test_travel_friend_encounter_is_deferred_until_the_trip_returns():
    pond, clock = make_pond()
    user = UserInfo(display_name="小明", nick_set=True, travel_tickets=1)
    pond.state.users["u1"] = user
    user.last_bonus_day = time.strftime("%Y-%m-%d", time.localtime(clock()))
    user.travel_tickets = 1
    user.rice = 0
    user.tokens = 0
    pond.state.pending_travel = {
        "uid": "u1", "name": "小明", "steps": 2, "step": 0,
        "earned_rice": 0, "earned_tokens": 0, "friend_encountered": False,
        "keepsakes": [], "rewards_staged": True, "button_token": "trip",
        "expires": clock() + 1800,
    }

    class EncounterThenNoEncounterRng:
        calls = 0

        @classmethod
        def random(cls):
            cls.calls += 1
            return 0.0 if cls.calls == 1 else 0.99

        @staticmethod
        def choice(items):
            return items[0]

        @staticmethod
        def randrange(stop):
            return 0

        @staticmethod
        def randint(a, b):
            return a

    pond.rng = EncounterThenNoEncounterRng()
    first = pond.handle("u1", "小明", "游历", "1@trip")

    assert pond.state.pending_travel["friend_encountered"]
    assert user.rice == 0 and user.tokens == 0 and not user.keepsakes
    assert any("遇见老朋友" in line for line in first.lines)

    assert pond.state.pending_travel["earned_rice"] == 1
    assert pond.state.pending_travel["earned_tokens"] == 0
    token = pond.state.pending_travel["button_token"]
    finished = pond.handle("u1", "小明", "游历", f"1@{token}")

    assert finished.title == "平安返塘"
    assert user.rice == 1 and user.tokens == 0
    assert user.keepsakes == {"Claude的旅行纪念": 1}
    assert any("Claude" in line for line in pond.state.daily_diary["highlights"])
    assert "Claude" in " ".join(pond.handle("u1", "小明", "日记").lines)


def test_friend_currency_rewards_are_limited_even_after_multiple_route_rewards():
    pond, clock = make_pond()
    user = UserInfo(display_name="小明", nick_set=True, travel_tickets=1)
    pond.state.users["u1"] = user
    user.last_bonus_day = time.strftime("%Y-%m-%d", time.localtime(clock()))
    user.rice = 0
    user.tokens = 0
    pond.state.pending_travel = {
        "uid": "u1", "name": "小明", "steps": 3, "step": 0,
        "earned_rice": 0, "earned_tokens": 0, "friend_encountered": False,
        "keepsakes": [], "rewards_staged": True, "button_token": "trip",
        "expires": clock() + 1800,
    }

    class ClaudeRng:
        @staticmethod
        def random():
            return 0.0

        @staticmethod
        def randrange(stop):
            return 0

        @staticmethod
        def randint(a, b):
            return a

    pond.rng = ClaudeRng()
    pond.state.users["u1"].liangdi_seen = True
    pond.handle("u1", "小明", "游历", "1@trip")
    assert pond.state.pending_travel["friend_encountered"]
    assert pond.state.pending_travel["earned_rice"] == 1
    assert user.rice == user.tokens == 0

    for pick in ("1", "2"):
        token = pond.state.pending_travel["button_token"]
        result = pond.handle("u1", "小明", "游历", f"{pick}@{token}")

    assert result.title == "平安返塘"
    assert user.rice == 1
    assert user.tokens == 1
    assert user.keepsakes == {"Claude的旅行纪念": 1}


def test_travel_without_friend_awards_at_most_one_of_each_item_per_trip():
    pond, clock = make_pond()
    user = UserInfo(display_name="小明", nick_set=True, travel_tickets=1)
    pond.state.users["u1"] = user
    user.last_bonus_day = time.strftime("%Y-%m-%d", time.localtime(clock()))
    user.travel_tickets = 1
    user.rice = 0
    user.tokens = 0
    pond.state.pending_travel = {
        "uid": "u1", "name": "小明", "steps": 5, "step": 0,
        "earned_rice": 0, "earned_tokens": 0, "friend_encountered": False,
        "keepsakes": [], "rewards_staged": True, "button_token": "trip",
        "expires": clock() + 1800,
    }

    class NoEncounterRng:
        @staticmethod
        def random():
            return 0.99

        @staticmethod
        def randrange(stop):
            return 0

        @staticmethod
        def randint(a, b):
            return a

    pond.rng = NoEncounterRng()
    for _ in range(4):
        token = pond.state.pending_travel["button_token"]
        pond.handle("u1", "小明", "游历", f"1@{token}")
        assert user.rice == 0 and user.tokens == 0

    token = pond.state.pending_travel["button_token"]
    finished = pond.handle("u1", "小明", "游历", f"2@{token}")

    assert finished.title == "平安返塘"
    assert user.rice == 1 and user.tokens == 1


def test_new_daily_signin_only_banks_one_travel_ticket():
    pond, _ = make_pond()
    user = UserInfo(display_name="小明", nick_set=True)
    pond.state.users["u1"] = user
    user.travel_tickets = 0
    user.last_bonus_day = time.strftime("%Y-%m-%d", time.localtime(pond.clock()))
    pond.handle("u1", "小明", "签到")

    assert user.travel_tickets == 1
    assert pond.cfg.sign.ticket_cap == 1


def test_feed_basic():
    pond, clock = make_pond()
    r = pond.handle("u1", "小明", "投喂")
    assert r.ok
    labels = [button.label for button in r.buttons]
    assert "养鱼 投喂" in {button.command for button in r.buttons}
    assert any(label.endswith("更多") for label in labels)
    assert any(label.endswith("小游戏") for label in labels)
    assert r.deltas["饱腹"] == pytest.approx(22.0)
    assert 1.5 <= r.deltas["体重"] <= 3.5
    assert r.deltas["经验"] == 8
    assert pond.state.users["u1"].cooldowns["feed"] == clock.now
    r2 = pond.handle("u1", "小明", "投喂")  # 冷却内被拒
    assert not r2.ok
    clock.advance_hours(0.75)
    r3 = pond.handle("u1", "小明", "投喂")
    assert r3.ok


def test_sign_result_keeps_completed_action_visible_to_other_group_members():
    pond, _ = make_pond()
    result = pond.handle("u1", "小明", "签到")
    labels = [button.label for button in result.buttons]
    assert "📅 签到" in labels
    assert any(label.endswith("更多") for label in labels)
    assert any(label.endswith("小游戏") for label in labels)


def test_sign_result_shows_travel_button_before_minigames_are_unlocked():
    pond, _ = make_pond()
    pond.state.minigames_unlocked = False

    result = pond.handle("u1", "小明", "签到")

    assert pond.state.users["u1"].travel_tickets == 1
    assert "养鱼 游历" in {button.command for button in result.buttons}


def test_sign_result_travel_button_starts_trip_before_minigames_are_unlocked():
    pond, _ = make_pond()
    pond.state.minigames_unlocked = False
    pond.handle("u1", "小明", "签到")
    pond.state.users["u1"].liangdi_seen = True

    opened = pond.handle("u1", "小明", "游历")
    assert opened.ok and opened.title == "大肥鱼游历"
    assert pond.state.pending_travel["uid"] == "u1"

    card = opened
    pond.state.pending_travel["steps"] = 2
    for _ in range(2):
        card = pond.handle("u1", "小明", "游历", card.buttons[0].label)
    assert card.title == "平安返塘"
    assert pond.state.minigames_unlocked is False


def test_more_menu_folds_secondary_navigation_and_game_results_keep_daily_actions():
    pond, _ = make_pond()
    panel = pond.handle("u1", "小明", "养鱼")
    panel_commands = {button.command for button in panel.buttons}
    assert not panel_commands.intersection(
        {"养鱼 称重", "养鱼 排行", "养鱼 档案", "养鱼"}
    )

    more = pond.handle("u1", "小明", "更多")
    commands = [button.command for button in more.buttons]
    assert "养鱼 称重" in commands
    assert "养鱼 排行" in commands
    assert "养鱼 档案" in commands
    assert "养鱼" in commands
    assert "想看看我长了多重" in " ".join(more.lines)
    assert "继续日常互动和小游戏" in " ".join(more.lines)

    game_commands = [button.command for button in pond._game_result_buttons()]
    assert "养鱼 更多 日常" not in game_commands
    assert "养鱼 投喂" in game_commands


def test_game_result_menu_keeps_basic_group_actions_and_explains_other_choices():
    pond, _ = make_pond()
    pond.state.users["u1"] = UserInfo(
        display_name="小明", nick_set=True,
        last_bonus_day=time.strftime("%Y-%m-%d", time.localtime(pond.clock())),
    )
    pond.state.minigames_unlocked = True

    result = pond.handle("u1", "小明", "玩耍")
    result = pond.handle("u1", "小明", "玩耍", "1")
    commands = {button.command for button in result.buttons}
    text = " ".join(result.lines)

    assert {"养鱼 投喂", "养鱼 逗鱼", "养鱼 净水", "养鱼 小游戏", "养鱼 更多"} <= commands
    assert "刚才陪我玩了套圈" in text
    assert "我还可以" in text


def test_completed_adventure_menu_keeps_care_and_game_entry_buttons():
    pond, _ = make_pond()
    pond.state.users["u1"] = UserInfo(
        display_name="小明", nick_set=True,
        last_bonus_day=time.strftime("%Y-%m-%d", time.localtime(pond.clock())),
    )
    pond.handle("u1", "小明", "小游戏")
    pond.handle("u1", "小明", "奇遇")
    token = pond.state.pending_adventure["button_token"]

    result = pond.handle("u1", "小明", "奇遇", f"绕行@{token}")
    commands = {button.command for button in result.buttons}

    assert {"养鱼 投喂", "养鱼 逗鱼", "养鱼 净水", "养鱼 小游戏", "养鱼 更多"} <= commands
    assert any("还可以" in line for line in result.lines)


@pytest.mark.parametrize("command,arg", [("运动会", "助威"), ("建设", "水草角")])
def test_special_activity_results_keep_group_care_buttons(command, arg):
    pond, _ = make_pond()
    pond.state.users["u1"] = UserInfo(display_name="小明", nick_set=True, materials=1)

    result = pond.handle("u1", "小明", command, arg)

    assert result.ok
    commands = [button.command for button in result.buttons]
    assert {"养鱼 投喂", "养鱼 逗鱼", "养鱼 净水", "养鱼 签到", "养鱼 小游戏"} <= set(commands)
    assert len(commands) == len(set(commands))
    assert len(commands) <= 15


def test_completion_prompt_suggests_unfinished_actions_with_available_resources():
    pond, clock = make_pond()
    user = UserInfo(display_name="小明", nick_set=True, rice=0)
    pond.state.users["u1"] = user
    user.last_bonus_day = time.strftime("%Y-%m-%d", time.localtime(clock()))
    user.cooldowns["clean"] = clock()

    result = pond.handle("u1", "小明", "逗鱼")

    prompt = result.lines[-1]
    assert "签到" in prompt and "钓钓鱼" in prompt and "小游戏" in prompt
    assert "再陪我吃一口" not in prompt and "给我加点餐" not in prompt
    assert "帮我收拾下鱼塘" not in prompt


def test_missing_resources_menus_do_not_repeat_shared_actions():
    pond, _ = make_pond()
    pond.state.users["u1"] = UserInfo(display_name="小明", nick_set=True, rice=0)

    for command in ("投喂", "游历"):
        result = pond.handle("u1", "小明", command)
        commands = [button.command for button in result.buttons]
        assert not result.ok
        assert len(commands) == len(set(commands))
        assert "养鱼 签到" in commands


def test_more_menu_updates_fish_clock_and_keeps_archive_links_after_end():
    pond, clock = make_pond(
        start_satiety=10,
        decay_satiety=1,
        decay_mood=0,
        decay_clean=0,
        hunger_zero_grace_hours=5,
    )
    clock.advance_hours(20)

    result = pond.handle("u1", "小明", "更多")

    assert pond.state.status == "ended"
    assert result.title == "鱼塘往事"
    assert result.ok
    commands = {button.command for button in result.buttons}
    assert {"养鱼 排行", "养鱼 档案", "养鱼 纪念册"}.issubset(commands)
    assert "养鱼 更多" not in commands


def test_rescue_old_button_cannot_join_a_new_incident():
    pond, clock = make_pond()
    pond.state.pending_rescue = {
        "kind": "泡泡", "text": "旧救援", "need": 3, "got": {},
        "started_at": clock(), "token": "old-event", "expires": clock() + 600,
    }
    old_token = pond.state.pending_rescue["token"]
    pond.state.pending_rescue = {
        "kind": "陶罐", "text": "新救援", "need": 3, "got": {},
        "started_at": clock(), "token": "new-event", "expires": clock() + 1200,
    }

    result = pond.handle("u2", "小红", "救援", f"参与@{old_token}")

    assert not result.ok
    assert not pond.state.pending_rescue["got"]


def test_read_only_actions_do_not_count_toward_active_care_population():
    pond, clock = make_pond()
    pond.state.users["u1"] = UserInfo(display_name="投喂者", last_care_at=clock())
    pond.state.users["u2"] = UserInfo(display_name="访客一")
    pond.state.users["u3"] = UserInfo(display_name="访客二")
    pond.handle("u2", "访客一", "称重")
    pond.handle("u3", "访客二", "钓鱼")

    quest = pond._ensure_weekly("u4")

    assert quest["people"] == 2
    assert pond.state.users["u2"].last_care_at is None


def test_diary_waits_for_rescue_and_stays_hidden_from_all_entry_points():
    pond, clock = make_pond()
    pond.handle("u1", "小明", "投喂")
    pond.state.pending_rescue = {
        "kind": "泡泡",
        "text": "大肥鱼被泡泡困住了",
        "need": 2,
        "got": {},
        "expires": clock() + 600,
    }

    first = pond.handle("u1", "小明", "救援")
    assert first.title == "求援中"
    assert not any(button.command.startswith("养鱼 日记") for button in first.buttons)

    more = pond.handle("u1", "小明", "更多")
    assert not any(button.command.startswith("养鱼 日记") for button in more.buttons)

    diary = pond.handle("u1", "小明", "日记")
    assert diary.title == "先解救大肥鱼"
    assert not any(button.command.startswith("养鱼 日记") for button in diary.buttons)

    finished = pond.handle("u2", "小红", "救援")
    assert finished.title == "救援成功"
    assert any(button.command == "养鱼 日记" for button in finished.buttons)


def test_adventure_result_keeps_only_the_rescue_action_when_rescue_starts():
    pond, _ = make_pond()
    pond.cfg.rescue.chance = 1.0
    pond.cfg.rescue.need = 2
    pond.handle("u1", "小明", "奇遇")
    game = pond.state.pending_adventure

    result = pond.handle("u1", "小明", "奇遇", f"帮忙@{game['button_token']}")

    assert result.title == "奇遇归来"
    assert pond.state.pending_rescue is not None
    assert result.buttons[0].command == "养鱼 救援"


def test_pending_rescue_button_remains_available_for_group_relay():
    pond, clock = make_pond()
    pond.state.pending_rescue = {
        "kind": "泡泡",
        "text": "大肥鱼被困住了",
        "need": 2,
        "got": {},
        "expires": clock() + 600,
    }

    joined = pond.handle("u1", "小明", "救援")
    assert joined.buttons[0].command == "养鱼 救援"

    more = pond.handle("u2", "小红", "更多")
    assert more.title == "先解救大肥鱼"
    assert more.buttons[0].command == "养鱼 救援"


def test_active_rescue_locks_all_other_gameplay_until_resolved():
    pond, clock = make_pond()
    pond.state.pending_rescue = {
        "kind": "水草",
        "text": "大肥鱼被水草缠住了",
        "need": 2,
        "got": {},
        "expires": clock() + 600,
    }

    for command in ("投喂", "小游戏", "更多", "玩耍", "再养一条"):
        result = pond.handle("u1", "小明", command)
        assert not result.ok
        assert result.title == "先解救大肥鱼"
        assert result.buttons[0].command == "养鱼 救援"

    panel = pond.handle("u2", "小红", "养鱼")
    assert panel.buttons[0].command == "养鱼 救援"
    assert pond.state.pending_play is None

    pond.handle("u1", "小明", "救援")
    finished = pond.handle("u2", "小红", "救援")
    assert finished.title == "救援成功"
    assert pond.state.pending_rescue is None
    assert pond.handle("u1", "小明", "更多").title == "更多功能"


def test_rescue_command_without_active_incident_does_not_unlock_diary():
    pond, _ = make_pond()
    pond.handle("u1", "小明", "投喂")

    result = pond.handle("u1", "小明", "救援")

    assert result.title == "没有求援"
    assert result.ok is False
    assert not any(button.command == "养鱼 日记" for button in result.buttons)
    assert pond.state.daily_diary["counts"] == {"投喂": 1}


def test_rescue_incidents_include_five_new_scenarios_and_limit_helpers_to_two_or_three():
    new_kinds = {
        "风筝线",
        "旧渔网",
        "贝壳",
        "陶罐",
        "滚石",
    }
    assert new_kinds <= {kind for kind, _ in RESCUE_KINDS}

    pond, _ = make_pond()
    pond.cfg.rescue.chance = 1.0
    pond.cfg.rescue.need = 10
    pond._maybe_spawn_rescue(pond.clock(), [])
    assert pond.state.pending_rescue["need"] == 3

    pond.state.pending_rescue = None
    pond.cfg.rescue.need = 0
    pond._maybe_spawn_rescue(pond.clock(), [])
    assert pond.state.pending_rescue["need"] == 2


def test_daily_diary_unlocks_after_successful_interaction_and_uses_real_data():
    pond, _ = make_pond()
    before = pond.handle("u1", "小明", "养鱼")
    assert not any(button.command == "养鱼 日记" for button in before.buttons)

    feed = pond.handle("u1", "小明", "投喂")
    assert any(button.command == "养鱼 日记" for button in feed.buttons)
    assert pond.state.daily_diary["counts"] == {"投喂": 1}

    diary = pond.handle("u1", "小明", "日记")
    text = "\n".join(diary.lines)
    assert diary.title == "大肥鱼的今日手记"
    assert "投喂 1 次" in text
    assert f"饱腹 {round(pond.state.fish.satiety)}" in text
    assert 160 <= len(text) <= 260
    assert any(button.command == "养鱼 更多" for button in diary.buttons)


def test_failed_interaction_does_not_add_to_daily_diary():
    pond, _ = make_pond()
    pond.handle("u1", "小明", "投喂")
    result = pond.handle("u1", "小明", "投喂")
    assert not result.ok
    assert pond.state.daily_diary["counts"] == {"投喂": 1}


def test_daily_diary_unlocks_after_a_multistep_game_finishes():
    pond, _ = make_pond()
    menu = pond.handle("u1", "小明", "玩耍")
    assert not any(button.command == "养鱼 日记" for button in menu.buttons)

    result = pond.handle("u1", "小明", "玩耍", "①")
    assert any(button.command == "养鱼 日记" for button in result.buttons)


def test_travel_diary_unlocks_only_after_the_full_trip_returns():
    pond, _ = make_pond()
    pond.state.users["u1"] = UserInfo(
        display_name="小明", nick_set=True, travel_tickets=1, liangdi_seen=True
    )

    opened = pond.handle("u1", "小明", "游历")
    assert not any(button.command == "养鱼 日记" for button in opened.buttons)
    pond.state.pending_travel["steps"] = 3

    for step in range(3):
        token = pond.state.pending_travel["button_token"]
        result = pond.handle("u1", "小明", "游历", f"1@{token}")
        if step < 2:
            assert pond.state.pending_travel is not None
            assert not any(button.command == "养鱼 日记" for button in result.buttons)
        else:
            assert pond.state.pending_travel is None
            assert any(button.command == "养鱼 日记" for button in result.buttons)
    assert pond.state.daily_diary["counts"] == {"游历": 1}


def test_guess_diary_unlocks_only_after_guess_game_finishes():
    pond, _ = make_pond()
    opened = pond.handle("u1", "小明", "猜鱼")
    assert not any(button.command == "养鱼 日记" for button in opened.buttons)
    pond.state.pending_guess["u1"]["hidden"] = 10

    hint = pond.handle("u1", "小明", "猜鱼", "1")
    assert "u1" in pond.state.pending_guess
    assert not any(button.command == "养鱼 日记" for button in hint.buttons)

    finished = pond.handle("u1", "小明", "猜鱼", "10")
    assert "u1" not in pond.state.pending_guess
    assert any(button.command == "养鱼 日记" for button in finished.buttons)


def test_treasure_diary_unlocks_only_after_relay_is_complete():
    pond, _ = make_pond()
    opened = pond.handle("u1", "小明", "寻宝")
    assert not any(button.command == "养鱼 日记" for button in opened.buttons)

    first = pond.handle("u1", "小明", "寻宝", "探路")
    assert pond.state.pending_treasure is not None
    assert not any(button.command == "养鱼 日记" for button in first.buttons)
    second = pond.handle("u2", "小红", "寻宝", "搬石")
    assert pond.state.pending_treasure is not None
    assert not any(button.command == "养鱼 日记" for button in second.buttons)

    finished = pond.handle("u3", "小三", "寻宝", "开箱")
    assert pond.state.pending_treasure is None
    assert any(button.command == "养鱼 日记" for button in finished.buttons)


def test_adventure_diary_unlocks_after_explore_branch_ends():
    pond, _ = make_pond()
    opened = pond.handle("u1", "小明", "奇遇")
    assert not any(button.command == "养鱼 日记" for button in opened.buttons)
    token = pond.state.pending_adventure["button_token"]

    explored = pond.handle("u1", "小明", "奇遇", f"探索@{token}")
    assert pond.state.pending_adventure is not None
    assert not any(button.command == "养鱼 日记" for button in explored.buttons)

    current_token = pond.state.pending_adventure["button_token"]
    returned = pond.handle("u1", "小明", "奇遇", f"返回@{current_token}")
    assert pond.state.pending_adventure is None
    assert any(button.command == "养鱼 日记" for button in returned.buttons)


def test_daily_diary_stays_hidden_on_a_sports_strategy_prompt():
    pond, _ = make_pond()
    menu = pond.handle("u1", "小明", "运动会", "冲刺")
    assert menu.title.endswith("选择训练策略")
    assert not any(button.command == "养鱼 日记" for button in menu.buttons)
    assert pond.state.daily_diary is None


def test_daily_diary_stays_hidden_on_read_only_game_menus():
    for command in ("运动会", "建设"):
        pond, _ = make_pond()
        result = pond.handle("u1", "小明", command)
        assert not any(button.command == "养鱼 日记" for button in result.buttons)
        assert pond.state.daily_diary is None


def test_daily_diary_rolls_over_at_local_midnight():
    pond, clock = make_pond()
    pond.handle("u1", "小明", "逗鱼")
    old_day = pond.state.daily_diary["day"]
    clock.advance(24 * H)

    result = pond.handle("u1", "小明", "日记")

    assert "今天还没有互动" in "\n".join(result.lines)
    assert pond.state.daily_diary["day"] != old_day
    assert pond.state.daily_diary["counts"] == {}
    assert not any(button.command == "养鱼 日记" for button in result.buttons)


def test_daily_diary_keeps_only_a_bounded_set_of_notable_events():
    pond, _ = make_pond()
    result = ActionResult(
        lines=[f"遇见老朋友：{index}-{'鱼' * 120}" for index in range(8)]
    )

    pond._record_daily_diary("travel", result)

    highlights = pond.state.daily_diary["highlights"]
    assert len(highlights) == 5
    assert all(len(highlight) <= 100 for highlight in highlights)
    diary = pond.handle("u1", "小明", "日记")
    text = "\n".join(diary.lines)
    assert "遇见老朋友：0" in text
    assert "梁帝" not in text
    assert 160 <= len(text) <= 260


def test_daily_diary_stays_compact_with_many_interaction_types():
    pond, _ = make_pond()
    summary = pond._ensure_daily_diary()
    summary["counts"] = {
        label: 1
        for label in (
            "投喂", "加餐", "逗鱼", "净水", "玩耍", "Token陪玩", "称重", "签到", "钓鱼",
            "救援", "许愿", "运动会", "游历", "奇遇", "猜鱼", "寻宝", "建设",
        )
    }
    summary["stats"] = {
        "name": "团团", "satiety": 70, "mood": 70, "clean": 80, "energy": 80, "weight": 8.0
    }

    diary = pond.handle("u1", "小明", "日记")

    assert 160 <= len("\n".join(diary.lines)) <= 260


@pytest.mark.parametrize(
    "outcome,pick,clean,marker",
    [("win", "1", 100, "套中"), ("miss", "2", 100, "没套中"), ("dirty", "1", 0, "泥")],
)
def test_token_companion_has_scene_and_outcome_specific_copy(outcome, pick, clean, marker):
    pond, _ = make_pond()
    pond.state.users["u1"] = UserInfo(
        display_name="小明", nick_set=True, rice=5, tokens=1
    )
    pond.state.fish.energy = 100

    opened = pond.handle("u1", "小明", "Token陪玩")
    scene = pond.state.pending_play["token_scene"]
    assert any(scene in line for line in opened.lines)

    pond.state.pending_play["hidden"] = 0
    pond.state.fish.clean = clean
    result = pond.handle("u1", "小明", "玩耍", pick)

    assert any(marker in line for line in result.lines)
    assert result.deltas["Token"] == -1


def test_travel_buttons_offer_route_names_instead_of_tagged_commands():
    pond, _ = make_pond()
    card = pond._travel_card({"step": 1, "steps": 3})

    assert [(button.label, button.command) for button in card.buttons] == [
        ("翻开圆石", "养鱼 游历 翻开圆石"),
        ("跟小虾打招呼", "养鱼 游历 跟小虾打招呼"),
    ]


def test_adventure_buttons_offer_choices_and_reject_an_earlier_node():
    pond, _ = make_pond()
    opened = pond.handle("u1", "小明", "奇遇")
    assert [(button.label, button.command) for button in opened.buttons] == [
        ("帮忙", "养鱼 奇遇 帮忙"),
        ("探索", "养鱼 奇遇 探索"),
        ("绕行", "养鱼 奇遇 绕行"),
        ("更多", "养鱼 更多"),
    ]

    deep = pond.handle("u1", "小明", "奇遇", opened.buttons[1].label)
    assert deep.ok and pond.state.pending_adventure["node"] == "deep"
    assert [button.command for button in deep.buttons[:2]] == [
        "养鱼 奇遇 深入", "养鱼 奇遇 返回",
    ]

    # 起始节点的旧卡片：选项在深入节点无效，不扣活力
    energy = pond.state.fish.energy
    stale = pond.handle("u1", "小明", "奇遇", opened.buttons[0].label)
    assert not stale.ok and stale.title.startswith("鱼塘奇遇")
    assert pond.state.fish.energy == energy
    assert pond.state.pending_adventure["node"] == "deep"

    returned = pond.handle("u1", "小明", "奇遇", deep.buttons[1].label)
    assert returned.title == "平安归来"
    assert pond.state.pending_adventure is None


def test_installed_save_keeps_banked_travel_tickets_after_cap_changes():
    pond, _ = make_pond()
    pond.state.users["u1"] = UserInfo(
        display_name="小明", travel_tickets=3, nick_set=True, liangdi_seen=True,
        last_sign_day="2026-12-02",
    )
    pond.state.status = "ended"
    pond.handle("u1", "小明", "再养一条")
    pond.handle("u1", "小明", "签到")

    assert pond.state.users["u1"].travel_tickets == 3


def test_travel_accepts_route_names_from_buttons_and_plain_numbers():
    pond, _ = make_pond()
    pond.state.users["u1"] = UserInfo(
        display_name="小明", nick_set=True, travel_tickets=1, liangdi_seen=True
    )

    opened = pond.handle("u1", "小明", "游历")
    named = pond.handle("u1", "小明", "游历", opened.buttons[1].label)
    assert named.ok and pond.state.pending_travel["step"] == 1
    assert pond.state.pending_travel["earned_tokens"] == 1  # 右侧路线带回 Token

    numbered = pond.handle("u1", "小明", "游历", "1")
    assert numbered.ok and pond.state.pending_travel["step"] == 2
    assert pond.state.pending_travel["earned_rice"] == 1  # 左侧路线带回白饭


def test_travel_rejects_route_buttons_from_an_earlier_leg():
    pond, _ = make_pond()
    pond.state.users["u1"] = UserInfo(
        display_name="小明", nick_set=True, travel_tickets=1, liangdi_seen=True
    )

    opened = pond.handle("u1", "小明", "游历")
    first_route = opened.buttons[0].label
    legacy_pick = f"1@{pond.state.pending_travel['button_token']}"
    stepped = pond.handle("u1", "小明", "游历", first_route)
    assert stepped.ok and pond.state.pending_travel["step"] == 1

    stale = pond.handle("u1", "小明", "游历", first_route)
    assert not stale.ok
    assert stale.title == "这趟旅程已更新"
    # 旧版卡片以静默回调带阶段标记，换段后同样失效
    legacy = pond.handle("u1", "小明", "游历", legacy_pick)
    assert not legacy.ok and legacy.title == "这趟旅程已更新"
    assert pond.state.pending_travel["step"] == 1


def test_friend_currency_is_capped_across_route_and_friend_rewards():
    pond, clock = make_pond()
    pond.state.users["u1"] = UserInfo(display_name="小明", nick_set=True, rice=0, tokens=0)
    pond.state.users["u1"].last_bonus_day = time.strftime("%Y-%m-%d", time.localtime(clock()))
    pond.state.pending_travel = {
        "uid": "u1", "name": "小明", "steps": 2, "step": 0,
        "earned_rice": 1, "earned_tokens": 0, "friend_encountered": False,
        "keepsakes": [], "rewards_staged": True, "button_token": "trip",
        "expires": clock() + 1800,
    }

    class FriendRng:
        @staticmethod
        def random():
            return 0

        @staticmethod
        def randrange(stop):
            return 1 if stop > 1 else 0

    pond.rng = FriendRng()
    pond.state.pending_travel["friend_encountered"] = False
    pond.handle("u1", "小明", "游历", "2@trip")
    assert pond.state.pending_travel["earned_rice"] == 1
    assert pond.state.pending_travel["earned_tokens"] <= 1
    assert pond.state.users["u1"].rice == 0 and pond.state.users["u1"].tokens == 0

    token = pond.state.pending_travel["button_token"]
    pond.handle("u1", "小明", "游历", f"2@{token}")
    assert pond.state.users["u1"].rice == 1
    assert pond.state.users["u1"].tokens <= 1


def test_legacy_travel_reports_only_the_rewards_paid_on_the_final_leg():
    pond, clock = make_pond()
    pond.state.users["u1"] = UserInfo(display_name="小明", rice=1, tokens=0)
    pond.state.pending_travel = {
        "uid": "u1", "name": "小明", "steps": 2, "step": 1,
        "earned_rice": 1, "earned_tokens": 0, "button_token": "legacy-trip",
        "expires": clock() + 1800,
    }

    class NoEncounterRng:
        @staticmethod
        def random():
            return 0.99

    pond.rng = NoEncounterRng()

    result = pond.handle("u1", "小明", "游历", "2@legacy-trip")

    assert result.title == "平安返塘"
    assert result.deltas == {"白饭": 0, "Token": 1}
    assert pond.state.users["u1"].rice == 1
    assert pond.state.users["u1"].tokens == 1
    assert not any("道别" in line or "现在一起交给你" in line for line in result.lines)


def test_legacy_travel_includes_final_friend_rewards_in_deltas():
    pond, clock = make_pond()
    user = UserInfo(
        display_name="小明", rice=0, tokens=0,
        last_bonus_day=time.strftime("%Y-%m-%d", time.localtime(clock())),
    )
    pond.state.users["u1"] = user
    pond.state.pending_travel = {
        "uid": "u1", "name": "小明", "steps": 1, "step": 0,
        "earned_rice": 0, "earned_tokens": 0, "button_token": "legacy-trip",
        "expires": clock() + 1800,
    }

    class FriendRng:
        @staticmethod
        def random():
            return 0.0

        @staticmethod
        def randrange(stop):
            return 0

    pond.rng = FriendRng()
    result = pond.handle("u1", "小明", "游历", "2@legacy-trip")

    assert result.title == "平安返塘"
    assert result.deltas == {"白饭": user.rice, "Token": user.tokens}
    assert user.rice == 2 and user.tokens == 1


def test_shell_game_buttons_offer_plain_picks():
    pond, _ = make_pond()
    opened = pond.handle("u1", "小明", "玩耍")
    assert [(button.label, button.command) for button in opened.buttons] == [
        ("泡泡①", "养鱼 玩耍 1"),
        ("泡泡②", "养鱼 玩耍 2"),
        ("泡泡③", "养鱼 玩耍 3"),
        ("更多", "养鱼 更多"),
    ]
    resumed = pond.handle("u1", "小明", "玩耍")
    assert [(button.label, button.command) for button in resumed.buttons] == [
        ("泡泡①", "养鱼 玩耍 ①"),
        ("泡泡②", "养鱼 玩耍 ②"),
        ("泡泡③", "养鱼 玩耍 ③"),
        ("更多", "养鱼 更多"),
    ]

    # 按按钮文字发送即可结算
    hidden = pond.state.pending_play["hidden"] + 1
    resolved = pond.handle("u1", "小明", "玩耍", str(hidden))
    assert resolved.title == "套圈" and resolved.deltas["体重"] > 0


def test_no_game_button_carries_a_tag():
    def fresh():
        pond, _ = make_pond()
        pond.state.users["u1"] = UserInfo(
            display_name="小明", nick_set=True, travel_tickets=1, tokens=1, liangdi_seen=True
        )
        return pond

    cards = []
    pond = fresh()
    cards += [pond.handle("u1", "小明", "玩耍"), pond.handle("u1", "小明", "玩耍")]
    cards.append(fresh().handle("u1", "小明", "Token陪玩"))
    pond = fresh()
    cards.append(pond.handle("u1", "小明", "猜鱼"))
    pond.state.pending_guess["u1"]["hidden"] = 10
    cards.append(pond.handle("u1", "小明", "猜鱼", "1"))
    pond = fresh()
    cards += [
        pond.handle("u1", "小明", "寻宝"),
        pond.handle("u1", "小明", "寻宝", "探路"),
    ]
    pond = fresh()
    cards += [pond.handle("u1", "小明", "运动会"), pond.handle("u1", "小明", "运动会", "冲刺")]
    cards.append(fresh().handle("u1", "小明", "游历"))
    pond = fresh()
    cards += [pond.handle("u1", "小明", "奇遇"), pond.handle("u1", "小明", "奇遇", "探索")]
    pond = fresh()
    pond.state.pending_rescue = {
        "kind": "水草", "text": "大肥鱼被水草缠住了", "need": 2, "got": {},
        "expires": pond.clock() + 600,
    }
    cards.append(pond.handle("u1", "小明", "投喂"))

    tagged = [button.command for card in cards for button in card.buttons if "@" in button.command]

    assert all(card.buttons for card in cards)
    assert tagged == []


def test_stale_shell_round_button_cannot_resolve_the_next_round():
    pond, clock = make_pond()
    pond.handle("u1", "小明", "玩耍")
    first_token = pond.state.pending_play["token"]
    pond.handle("u1", "小明", "玩耍", f"1@{first_token}")
    clock.advance(60 * 60 + 1)
    pond.handle("u1", "小明", "玩耍")
    next_game = pond.state.pending_play.copy()
    energy = pond.state.fish.energy

    stale = pond.handle("u1", "小明", "玩耍", f"1@{first_token}")

    assert not stale.ok
    assert pond.state.pending_play == next_game
    assert pond.state.fish.energy == energy


def test_successful_shell_game_result_is_recorded_as_diary_highlight():
    pond, _ = make_pond()
    pond.handle("u1", "小明", "玩耍")
    pond.state.pending_play["hidden"] = 0

    pond.handle("u1", "小明", "玩耍", "1")

    assert any("套中目标" in line for line in pond.state.daily_diary["highlights"])


def test_pet_clean_snack():
    pond, clock = make_pond()
    r = pond.handle("u1", "小明", "逗鱼")
    assert r.deltas["心情"] == pytest.approx(6.0 + pond.cfg.heartwish.mood_gain)
    assert r.deltas["亲密"] == 1
    pond.state.fish.clean = 20.0  # 压低起点，避免 80+35 触顶截断
    clock.advance_hours(0.3)
    r = pond.handle("u1", "小明", "净水")
    assert r.deltas["洁净"] == pytest.approx(35.0)
    clock.advance_hours(0.3)
    r = pond.handle("u1", "小明", "加餐")  # 白饭 -1，今日补贴已领
    assert r.deltas["白饭"] == pytest.approx(-1.0)
    assert pond.state.users["u1"].rice == 5  # 5(初始) +1(补贴) -1(加餐)
    assert pond.state.users["u1"].snacks == 0  # 绝版海苔不参与新玩法


def test_snack_refuse_when_empty():
    pond, _ = make_pond()
    pond.state.users["u9"] = UserInfo(display_name="阿九", rice=0)
    r = pond.handle("u9", "阿九", "加餐")
    assert not r.ok


def test_overfeed():
    pond, _ = make_pond()
    fish = pond.state.fish
    fish.satiety = 95.0
    r = pond.handle("u1", "小明", "投喂")
    assert r.ok
    assert r.deltas["体重"] == pytest.approx(-1.0)
    assert r.deltas["心情"] == pytest.approx(-6.0)
    assert fish.satiety == pytest.approx(95.0)  # 撑到不涨饱腹
    assert r.deltas["经验"] == 2


def test_cooldown_pet():
    pond, clock = make_pond()
    assert pond.handle("u1", "小明", "逗鱼").ok
    clock.advance(5 * 60)
    assert not pond.handle("u1", "小明", "逗鱼").ok
    clock.advance(10 * 60 + 1)
    assert pond.handle("u1", "小明", "逗鱼").ok


def test_diminishing_returns():
    pond, clock = make_pond()
    r1 = pond.handle("u1", "小明", "逗鱼")
    assert r1.deltas["心情"] == pytest.approx(6.0 + pond.cfg.heartwish.mood_gain)
    clock.advance(15 * 60 + 1)
    r2 = pond.handle("u1", "小明", "逗鱼")
    assert r2.deltas["心情"] == pytest.approx(4.5)  # ×0.75
    clock.advance(15 * 60 + 1)
    r3 = pond.handle("u1", "小明", "逗鱼")
    # ×0.75² = 3.375，展示层四舍五入到 1 位小数
    assert r3.deltas["心情"] == pytest.approx(3.375, abs=0.05)


# ---------- 套圈小游戏 ----------
def test_play_success_and_miss():
    pond, clock = make_pond()
    r = pond.handle("u1", "小明", "玩耍")
    assert r.event == "game_open"
    assert pond.state.fish.energy == pytest.approx(60.0)  # 开局扣 20 活力
    pending = pond.state.pending_play
    assert pending is not None
    hidden = pending["hidden"]
    hit = pond.handle("u1", "小明", "玩耍", arg=str(hidden + 1))
    assert hit.deltas["体重"] == pytest.approx(3.0)
    assert hit.deltas["心情"] == pytest.approx(8.0)
    assert hit.deltas["经验"] == 12
    assert pond.state.pending_play is None
    # 冷却过后再开一局、猜错
    clock.advance(60 * 60 + 1)
    pond.handle("u1", "小明", "玩耍")
    hidden2 = pond.state.pending_play["hidden"]
    wrong = (hidden2 + 1) % 3 + 1
    miss = pond.handle("u1", "小明", "玩耍", arg=str(wrong))
    assert miss.deltas["心情"] == pytest.approx(3.0)
    assert "体重" not in miss.deltas


def test_play_dirty_water():
    pond, _ = make_pond()
    pond.state.fish.clean = 10.0
    pond.handle("u1", "小明", "玩耍")
    hidden = pond.state.pending_play["hidden"]
    r = pond.handle("u1", "小明", "玩耍", arg=str(hidden + 1))
    assert "体重" not in r.deltas  # 猜中也捞不到
    assert r.deltas["心情"] == pytest.approx(3.0)


def test_play_needs_energy():
    pond, _ = make_pond()
    pond.state.fish.energy = 10.0
    r = pond.handle("u1", "小明", "玩耍")
    assert not r.ok


def test_play_timeout():
    pond, clock = make_pond()
    pond.handle("u1", "小明", "玩耍")
    clock.advance(6 * 60 + 1)
    pond.handle("u1", "小明", "养鱼")  # touch 顺带清理超时
    assert pond.state.pending_play is None
    r = pond.handle("u1", "小明", "玩耍", arg="1")
    assert not r.ok


def test_play_pick_is_limited_to_the_opener():
    pond, _ = make_pond()
    pond.handle("u1", "小明", "玩耍")
    pending = pond.state.pending_play
    energy = pond.state.fish.energy

    second_open = pond.handle("u2", "小红", "玩耍")
    assert second_open.title == "套圈进行中"
    assert pond.state.pending_play == pending
    assert pond.state.fish.energy == energy

    stolen = pond.handle("u2", "小红", "玩耍", str(pending["hidden"] + 1))
    assert not stolen.ok
    assert pond.state.pending_play == pending
    assert pond.state.fish.energy == energy
    assert pond.state.users["u2"].intimacy == 0

    result = pond.handle("u1", "小明", "玩耍", str(pending["hidden"] + 1))
    assert result.ok and pond.state.pending_play is None


def test_action_cooldowns_are_per_user_and_legacy_group_cooldown_expires():
    pond, clock = make_pond()
    assert pond.handle("u1", "小明", "投喂").ok
    pond.state.fish.satiety = 40
    assert pond.handle("u2", "小红", "投喂").ok
    assert not pond.handle("u1", "小明", "投喂").ok

    migrated, migrated_clock = make_pond()
    migrated.state.fish.cooldowns["feed"] = migrated_clock.now
    assert not migrated.handle("u2", "小红", "投喂").ok
    migrated_clock.advance(45 * 60 + 1)
    assert migrated.handle("u2", "小红", "投喂").ok


def test_non_care_rewards_do_not_increase_intimacy():
    pond, _ = make_pond()
    user = pond.state.users.setdefault("u1", UserInfo(display_name="小明", nick_set=True))
    for command in ("称重", "钓鱼"):
        result = pond.handle("u1", "小明", command)
        assert "亲密" not in result.deltas
        assert user.intimacy == 0
        assert pond.state.round_stats["u1"].get("care", 0) == 0
    user.snacks = 10
    result = pond.handle("u1", "小明", "许愿")
    assert "亲密" not in result.deltas
    assert user.intimacy == 0
    assert pond.state.round_stats["u1"].get("care", 0) == 0


def test_rescue_requires_a_registered_name_before_joining():
    pond, _ = make_pond()
    pond.state.pending_rescue = {
        "kind": "test",
        "text": "求援",
        "need": 1,
        "got": {},
        "expires": pond.clock() + 600,
    }
    result = pond.handle("u9", "", "救援")
    assert result.event == "need_nick"
    assert not pond.state.pending_rescue["got"]
    pond.handle("u9", "", "昵称", "阿九")
    result = pond.handle("u9", "", "救援")
    assert result.event == "rescue"
    assert pond.state.pending_rescue is None
    assert pond.state.users["u9"].nick_set


# ---------- 成长与衰减 ----------
def test_levelup():
    pond, _ = make_pond()
    pond.state.fish.exp = 45
    r = pond.handle("u1", "小明", "投喂")
    assert pond.state.fish.exp == 53
    assert r.event == "levelup"
    assert any("进阶" in ln for ln in r.lines)


def test_decay_offline():
    pond, clock = make_pond()
    pond.handle("u1", "小明", "养鱼")  # 先 touch 一次对齐时钟
    clock.advance_hours(2)
    r = pond.handle("u1", "小明", "养鱼")
    fish = pond.state.fish
    assert fish.satiety == pytest.approx(70 - pond.cfg.decay_satiety * 2)
    assert fish.mood == pytest.approx(70 - pond.cfg.decay_mood * 2)
    assert fish.clean == pytest.approx(80 - pond.cfg.decay_clean * 2)
    assert fish.energy == pytest.approx(min(100.0, 80 + 6.0 * 2))
    assert r.data["offline"]["饱腹"] == pytest.approx(-pond.cfg.decay_satiety * 2)


def test_decay_stage_multiplier():
    pond, clock = make_pond()
    pond.state.fish.exp = 500  # Lv.6 → ×1.85
    clock.advance_hours(2)
    pond.handle("u1", "小明", "养鱼")
    assert pond.state.fish.satiety == pytest.approx(
        70 - pond.cfg.decay_satiety * 2 * pond.cfg.stage_decay_multiplier[-1]
    )


def test_pond_level_relief():
    pond, _ = make_pond()
    pond.state.community_exp = 199
    pond.handle("u1", "小明", "逗鱼")  # 第 200 次群互动
    assert pond.pond_level() == 1
    assert growth.decay_multiplier(1, 1, pond.cfg) == pytest.approx(0.96)


def test_dirty_growth_penalty():
    pond, _ = make_pond()
    pond.state.fish.clean = 10.0
    r = pond.handle("u1", "小明", "投喂")
    assert r.deltas["体重"] <= 3.5 * 0.5


# ---------- 出栏与重开 ----------
def _ready_fish(pond):
    fish = pond.state.fish
    fish.exp = 600
    fish.weight = 90.0
    fish.mood = 80.0
    fish.clean = 70.0


def test_graduate_gate():
    pond, _ = make_pond()
    pond.state.fish.exp = 600
    pond.state.fish.weight = 50.0
    r = pond.handle("u1", "小明", "出栏")
    assert not r.ok
    assert any("体重" in ln for ln in r.lines)


def test_graduate_and_rewards():
    pond, _ = make_pond()
    _ready_fish(pond)
    pond.state.users["u1"] = UserInfo(
        display_name="小明", intimacy=55, nick_set=True, snacks=5, rice=2
    )
    pond.state.users["u2"] = UserInfo(display_name="小红", intimacy=30, nick_set=True)
    pond.state.users["u3"] = UserInfo(display_name="阿三", intimacy=20, nick_set=True)
    r = pond.handle("u1", "小明", "出栏")
    assert r.event == "graduated"
    assert pond.state.status == "ended"
    s = pond.state.end_summary
    # 评分 = 90×0.4 + 80×0.25 + 70×0.15 + 55×0.2 = 77.5 → A
    assert s["score"] == pytest.approx(77.5)
    assert s["grade"] == "A"
    assert pond.state.archive[-1]["grade"] == "A"
    assert pond.state.users["u1"].rice == 14  # 第 1 名全额
    assert pond.state.users["u2"].rice == 6  # 第 2/3 名半额
    assert pond.state.users["u3"].rice == 6
    assert pond.state.users["u1"].snacks == 5  # 绝版海苔保持不变
    assert any(b.label == "再养一条" for b in r.buttons)


def test_blocked_after_end():
    pond, _ = make_pond()
    _ready_fish(pond)
    pond.handle("u1", "小明", "出栏")
    r = pond.handle("u1", "小明", "投喂")
    assert not r.ok
    assert r.event == "blocked"


def test_restart_keeps_archive_and_snacks():
    pond, _ = make_pond()
    _ready_fish(pond)
    pond.state.users["u1"] = UserInfo(
        display_name="小明", intimacy=55, nick_set=True, snacks=5, rice=2
    )
    pond.handle("u1", "小明", "出栏")
    pond.state.minigames_unlocked = True
    pond.state.daily_diary = {
        "day": "2026-11-22",
        "counts": {"投喂": 1},
        "highlights": [],
        "stats": {},
    }
    r = pond.handle("u1", "小明", "再养一条")
    assert r.ok
    st = pond.state
    assert st.status == "alive"
    assert st.fish.weight == pond.cfg.start_weight
    assert st.fish.exp == 0
    assert st.users["u1"].intimacy == 0  # 亲密跟着鱼走
    assert st.users["u1"].rice == 14  # 新奖励进入白饭钱包
    assert st.users["u1"].snacks == 5  # 旧海苔库存保留
    assert len(st.archive) == 1  # 图鉴保留
    assert st.daily_diary is None
    assert st.minigames_unlocked is False


def test_archive_keeps_only_the_latest_twenty_entries():
    pond, _ = make_pond()
    for index in range(25):
        pond.state.status = "alive"
        pond.state.fish.name = f"鱼{index}"
        pond._end("runaway", pond.clock(), force_grade="C")
    assert len(pond.state.archive) == 20
    assert [entry["fish_name"] for entry in pond.state.archive] == [f"鱼{i}" for i in range(5, 25)]
    restored = PondState.from_dict({"archive": [{"fish_name": f"旧鱼{i}"} for i in range(25)]})
    assert [entry["fish_name"] for entry in restored.archive] == [f"旧鱼{i}" for i in range(5, 25)]


def test_restart_refuse_when_alive():
    pond, _ = make_pond()
    r = pond.handle("u1", "小明", "再养一条")
    assert not r.ok


def test_runaway_by_hunger():
    pond, clock = make_pond()
    pond.state.fish.satiety = 5.0
    clock.advance_hours(40)  # 饱腹自然归零
    pond.handle("u1", "小明", "养鱼")  # 归零计时开始
    clock.advance_hours(37)  # 超过 36h 宽限
    r = pond.handle("u1", "小明", "养鱼")
    assert pond.state.status == "ended"
    assert pond.state.end_reason == "runaway"
    assert pond.state.end_summary["grade"] == "C"
    assert r.event == "runaway"


# ---------- 指令面 ----------
def test_alias_and_unknown():
    pond, _ = make_pond()
    assert pond.handle("u1", "小明", "排行榜").title == "贡献排行"
    assert pond.handle("u1", "小明", "图鉴").title == "出栏图鉴"
    assert pond.handle("u1", "小明", "瞎搞").title == "帮助"


def test_community_exp_and_rank():
    pond, _ = make_pond()
    pond.handle("u1", "小明", "投喂")
    pond.handle("u2", "小红", "逗鱼")
    assert pond.state.community_exp == 2
    r = pond.handle("u1", "小明", "排行")
    assert any("小明" in ln for ln in r.lines)


# ---------- 名号登记 ----------
def test_nickname_gate_then_register():
    """无平台昵称的新鱼友：照料被引导登记 → 昵称登记后放行，排行显示名号。"""
    pond, _ = make_pond()
    r = pond.handle("u9", "", "投喂")  # 无平台昵称
    assert not r.ok and r.event == "need_nick"
    assert any("昵称" in ln for ln in r.lines)
    r2 = pond.handle("u9", "", "昵称", "阿鱼")
    assert r2.ok and any("阿鱼" in ln for ln in r2.lines)
    assert pond.state.users["u9"].nick_set
    r3 = pond.handle("u9", "", "投喂")
    assert r3.ok  # 登记后放行
    pond.handle("u1", "小明", "逗鱼")
    rk = pond.handle("u9", "", "排行")
    assert any("阿鱼" in ln for ln in rk.lines)


def test_nickname_rename_and_limit():
    pond, _ = make_pond()
    assert pond.handle("u1", "小明", "昵称", "大明").ok  # 平台昵称也可改名
    r = pond.handle("u1", "", "昵称", "这个名字超过了十二个字的限制")  # 16 字
    assert not r.ok
    r2 = pond.handle("u1", "", "昵称")  # 缺参 → 提示当前名号
    assert not r2.ok and any("当前名号" in ln for ln in r2.lines)
    u = pond.state.users["u1"]
    assert u.nick_set and u.display_name == "大明"


def test_platform_name_autoregisters():
    """平台带真实昵称 → 自动登记，不引导。"""
    pond, _ = make_pond()
    r = pond.handle("u1", "小明", "投喂")
    assert r.ok
    assert pond.state.users["u1"].nick_set
    r2 = pond.handle("u7", "小红", "逗鱼")
    assert r2.ok


def test_panel_nick_gate():
    """未登记名号的用户发「养鱼」→ 面板先引导登记；登记后正常出面板。"""
    pond, _ = make_pond()
    r = pond.handle("u9", "", "养鱼")
    assert not r.ok and r.event == "need_nick"
    assert any("昵称" in ln for ln in r.lines)
    pond.handle("u9", "", "昵称", "阿鱼")
    r2 = pond.handle("u9", "", "养鱼")
    assert r2.ok and r2.event == "panel"
    assert r2.data["nick"] == "阿鱼" and r2.data["nick_set"]
