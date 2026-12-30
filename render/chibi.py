"""DeepSeek 拟人 Q 版换装模特：底图 + 部位图层合成 / 全套盛装图。

素材规格：640×640 透明 PNG，同画布同坐标（assets/chibi/）：
- base.png          底图（无服饰）
- items/<id>.png    各部位服饰透明图层，直接按坐标叠加
- fullset.png       穿齐主推五件套时的专用全套盛装图
部分穿戴 = base + 已穿部位图层（按 costumes.DRAW_ORDER 叠放）；
全部穿戴 = 主推五件套齐 → fullset.png。
素材缺失时静默返回 None，由调用方回退。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Dict, Optional, Tuple

if __package__ and "." in __package__:
    from ..game import costumes
else:
    from game import costumes

ASSET_DIR = Path(__file__).resolve().parent.parent / "assets" / "chibi"


def _load(path: Path):
    try:
        from PIL import Image
    except ImportError:
        return None
    if not path.is_file():
        return None
    try:
        return Image.open(path).convert("RGBA")
    except Exception:
        return None


@lru_cache(maxsize=64)
def _compose_cached(outfit_key: Tuple[Tuple[str, str], ...]):
    outfit = {slot: item for slot, item in outfit_key if item}
    if costumes.is_full_set(outfit):
        full = _load(ASSET_DIR / "fullset.png")
        if full is not None:
            return full
    base = _load(ASSET_DIR / "base.png")
    if base is None:
        return None
    img = base.copy()
    for slot in costumes.DRAW_ORDER:
        item = outfit.get(slot)
        if not item:
            continue
        layer = _load(ASSET_DIR / "items" / f"{item}.png")
        if layer is not None:
            img.alpha_composite(layer)
    return img


def available() -> bool:
    return (ASSET_DIR / "base.png").is_file()


def has_fullset_asset() -> bool:
    return (ASSET_DIR / "fullset.png").is_file()


def compose(outfit: Optional[Dict[str, str]]):
    """返回装扮合成图（PIL RGBA 640×640 的副本）；素材缺失或未装 Pillow 返回 None。"""
    clean = costumes.normalize_outfit(outfit or {})
    key = tuple((slot, clean.get(slot, "")) for slot in costumes.SLOT_KEYS)
    img = _compose_cached(key)
    return img.copy() if img is not None else None
