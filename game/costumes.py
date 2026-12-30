"""新衣铺服饰目录：五个部位、十八件新年服饰与主推五件套。

纯数据模块：价格、文案、部位归属全部集中在这里，引擎与渲染不写死任何商品。
素材约定：每件服饰对应 assets/chibi/items/<id>.png（640×640 透明图层，与 base.png 同画布）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class Costume:
    id: str        # 素材文件名与存档键
    name: str      # 展示名（全局唯一，文字指令按此匹配）
    slot: str      # 部位 key
    rarity: str    # 普通 / 精品
    currency: str  # rice / token
    price: int
    desc: str      # 图鉴描述
    flavor: str    # 穿上时的大肥鱼口吻文案


SLOTS: Tuple[Tuple[str, str], ...] = (
    ("head", "头饰"),
    ("face", "面饰"),
    ("neck", "颈饰"),
    ("body", "衣装"),
    ("charm", "挂饰"),
)
SLOT_NAMES: Dict[str, str] = dict(SLOTS)
SLOT_KEYS: Tuple[str, ...] = tuple(key for key, _ in SLOTS)
# 叠穿顺序：先外衣，再颈饰、面饰、头饰，最后挂饰
DRAW_ORDER: Tuple[str, ...] = ("body", "neck", "face", "head", "charm")

COSTUMES: Tuple[Costume, ...] = (
    # ---- 头饰 ----
    Costume(
        "red_pompom", "红绒球帽", "head", "普通", "rice", 18,
        "红绒针织小圆帽，帽顶一颗白绒球，戴上就暖呼呼。",
        "红绒球帽戴上，帽顶的毛球一晃一晃的，像挂着个小汤圆～",
    ),
    Costume(
        "fu_douli", "福字斗笠", "head", "普通", "rice", 28,
        "竹编斗笠，正中一张红纸金字「福」，走亲戚也体面。",
        "斗笠一扣，福字朝前——今年红包要收双份！",
    ),
    Costume(
        "caishen_hat", "财神帽", "head", "精品", "token", 5,
        "红底金边，顶上一锭金元宝，两侧金翅招财。",
        "财神帽一戴，我就是这条街最会招财的鱼！",
    ),
    Costume(
        "lion_head", "醒狮头", "head", "精品", "token", 10,
        "红白醒狮头，金角绒边，威风又喜庆。",
        "醒狮头一戴，咚咚锵！我能在鱼塘里舞一整年～",
    ),
    # ---- 面饰 ----
    Costume(
        "blush", "喜庆腮红", "face", "普通", "rice", 12,
        "两团红扑扑的喜庆红晕，一照面就讨喜。",
        "脸蛋红扑扑的，来给我拜年的人都多给一把白饭！",
    ),
    Costume(
        "gold_glasses", "金丝圆镜", "face", "普通", "rice", 22,
        "金丝细边圆框眼镜，斯斯文文过新年。",
        "戴上金丝圆镜，我念祝福词都显得有学问～",
    ),
    Costume(
        "caishen_mustache", "财神胡", "face", "精品", "token", 4,
        "两撇翘起来的黑色八字胡，财神亲传整活款。",
        "贴上这两撇小胡子——像不像财神爷下凡来发压岁钱？",
    ),
    # ---- 颈饰 ----
    Costume(
        "red_scarf", "红围巾", "neck", "普通", "rice", 20,
        "红色毛线围巾，一端垂在胸前，坠着金色小流苏。",
        "红围巾绕上脖子，暖和得我直想吐泡泡～",
    ),
    Costume(
        "chinese_knot", "中国结", "neck", "普通", "rice", 30,
        "正红中国结，金边勾勒，垂下小流苏，结在领口。",
        "中国结挂在领口，寓意年年有余，我们鱼最懂这个！",
    ),
    Costume(
        "longevity_lock", "长命金锁", "neck", "精品", "token", 4,
        "金色如意长命锁，挂在红绳上，祈求长命百岁。",
        "长命金锁挂上，我要健健康康陪大家很多很多年！",
    ),
    # ---- 衣装 ----
    Costume(
        "nianhua_dudou", "年画肚兜", "body", "普通", "rice", 24,
        "大红金边年画肚兜，绣金鲤与莲花，系在腰间。",
        "年画肚兜一系，我就像从年画里游出来的一样！",
    ),
    Costume(
        "red_jacket", "红棉袄", "body", "普通", "rice", 30,
        "大红色金边小棉袄，白绒滚边，前襟敞开，露出里面的女仆装。",
        "红棉袄一披，拜年时谁见了都想塞我两把白饭～",
    ),
    Costume(
        "red_cape", "红披风", "body", "精品", "token", 6,
        "红色金边短披风，金盘扣系在领口，走起路来带风。",
        "红披风一甩，我就是鱼塘里最威风的小福星！",
    ),
    Costume(
        "koi_robe", "金鳞锦鲤袍", "body", "精品", "token", 12,
        "红金锦鲤袍，满身金鳞与锦鲤纹，华丽镇店。",
        "金鳞袍一穿，锦鲤附体——今天运气必须旺！",
    ),
    # ---- 挂饰 ----
    Costume(
        "red_envelopes", "红包串", "charm", "普通", "rice", 16,
        "三个红包用金线串成一串，悬在身侧，年味十足。",
        "红包串挂在身边，看着就想起收压岁钱的快乐～",
    ),
    Costume(
        "small_lantern", "小灯笼", "charm", "普通", "rice", 26,
        "红灯笼金穗子，悬在身旁，照亮整片鱼塘。",
        "小灯笼一点亮，走夜路都不怕黑了～",
    ),
    Costume(
        "firecrackers", "鞭炮串", "charm", "精品", "token", 4,
        "一串红鞭炮，金引线，喜庆响当当。",
        "鞭炮串挂好——噼里啪啦！吓我一跳，尾巴都翘起来了！",
    ),
    Costume(
        "gold_ingot", "元宝", "charm", "精品", "token", 8,
        "一锭圆润金元宝，悬在身旁，财气外露。",
        "身旁飘着金元宝，今年一定招财进宝、年年有余！",
    ),
)

BY_ID: Dict[str, Costume] = {costume.id: costume for costume in COSTUMES}
BY_NAME: Dict[str, Costume] = {costume.name: costume for costume in COSTUMES}

# 主推五件套：五个部位各一件。穿齐这五件时展示 assets/chibi/fullset.png。
FEATURED: Dict[str, str] = {
    "head": "caishen_hat",
    "face": "blush",
    "neck": "red_scarf",
    "body": "red_cape",
    "charm": "small_lantern",
}
FEATURED_NAMES: Tuple[str, ...] = tuple(BY_ID[item].name for item in FEATURED.values())

_CURRENCY_UNIT = {"rice": "白饭", "token": "Token"}


def items_for_slot(slot: str) -> List[Costume]:
    return [costume for costume in COSTUMES if costume.slot == slot]


def price_text(costume: Costume) -> str:
    return f"{_CURRENCY_UNIT.get(costume.currency, costume.currency)}×{costume.price}"


def is_full_set(outfit: Optional[Dict[str, str]]) -> bool:
    """五个部位恰好各穿主推款时返回 True（切换全套盛装图）。"""
    data = outfit or {}
    return all(data.get(slot) == item for slot, item in FEATURED.items())


def normalize_outfit(outfit: Optional[Dict[str, str]]) -> Dict[str, str]:
    """过滤未知部位/物品，返回干净的装扮字典（兼容旧存档脏数据）。"""
    result: Dict[str, str] = {}
    for slot, item in (outfit or {}).items():
        if not isinstance(item, str):
            continue
        costume = BY_ID.get(item)
        if costume is not None and costume.slot == slot:
            result[slot] = item
    return result


def normalize_wardrobe(wardrobe: Optional[List[str]]) -> List[str]:
    """去重并丢弃未知 id，保留顺序（兼容旧存档脏数据）。"""
    result: List[str] = []
    for item in wardrobe or []:
        if item in BY_ID and item not in result:
            result.append(item)
    return result


def outfit_summary(outfit: Optional[Dict[str, str]]) -> str:
    """按部位列出当前装扮；空部位写「—」。"""
    data = normalize_outfit(outfit)
    parts = []
    for slot in SLOT_KEYS:
        costume = BY_ID.get(data.get(slot, ""))
        parts.append(f"{SLOT_NAMES[slot]}{costume.name if costume else '—'}")
    return " · ".join(parts)
