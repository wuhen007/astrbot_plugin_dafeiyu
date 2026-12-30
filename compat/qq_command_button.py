"""QQ 官方「点击按钮 = 发送指令」兼容层。

AstrBot 公开的按钮组件（``astrbot.api.message_components.Button``）只支持
``CallbackAction`` 与 ``UrlAction``；QQ 官方适配器据此只能生成回调型 / 链接型按钮。
本插件希望点击按钮等价于发送一条指令文本（QQ 键盘 ``action.type=2`` 的指令按钮），
公开接口暂无该能力，因此在这里做一层受控兼容，替代此前散落在 ``main.py`` 的 monkey patch：

- 仅在能加载到 AstrBot QQ 官方适配器、且其私有键盘解析器 ``_parse_keyboard`` 可调用、
  签名仍接受单个消息链参数时才启用；
- 只改写 id 带本插件前缀、动作数据含 ``cmd``/``callback_data`` 的按钮；其余消息与其他
  插件的按钮原样交回原实现；
- 键盘限制（行数 / 每行按钮数 / 标签长度 / 动作数据字节）优先从适配器类读取，未提供时
  用 QQ 协议默认值；构造超限或抛错时回退原实现（官方回调按钮，``main.on_button`` 同样
  能分发点击），不影响发送；
- 幂等安装、可 ``uninstall()`` 还原；框架升级导致私有接口缺失或不匹配时自动不启用，
  不阻塞插件加载。
"""
from __future__ import annotations

import importlib
import inspect
from typing import Sequence

_TARGET_MODULE = "astrbot.core.platform.sources.qqofficial.qqofficial_message_event"
_TARGET_CLASS = "QQOfficialMessageEvent"

_DEFAULT_MAX_ROWS = 5
_DEFAULT_MAX_BUTTONS_PER_ROW = 5
_DEFAULT_LABEL_MAX = 10
_DEFAULT_MAX_ACTION_BYTES = 1024

_target = None
_original = None
_shim = None


def _load_target():
    try:
        module = importlib.import_module(_TARGET_MODULE)
    except Exception:
        return None
    return getattr(module, _TARGET_CLASS, None)


def _component_classes():
    try:
        from astrbot.api.message_components import ActionRow, Button
    except Exception:
        return None, None
    return ActionRow, Button


def _accepts_message_chain(func) -> bool:
    """私有解析器是否至少能接收一个位置参数（接口形状未变）。"""
    try:
        params = list(inspect.signature(func).parameters.values())
    except (TypeError, ValueError):
        return False
    return any(
        p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD, p.VAR_POSITIONAL)
        for p in params
    )


def _limits_from(target) -> dict:
    def limit(name: str, default: int) -> int:
        value = getattr(target, name, None)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
        return default

    return {
        "max_rows": limit("KEYBOARD_MAX_ROWS", _DEFAULT_MAX_ROWS),
        "max_buttons_per_row": limit(
            "KEYBOARD_MAX_BUTTONS_PER_ROW", _DEFAULT_MAX_BUTTONS_PER_ROW
        ),
        "label_max": limit("KEYBOARD_LABEL_MAX_CHARS", _DEFAULT_LABEL_MAX),
        "max_action_bytes": limit("KEYBOARD_ACTION_DATA_MAX_BYTES", _DEFAULT_MAX_ACTION_BYTES),
    }


def build_keyboard(
    rows_components,
    *,
    max_rows: int = _DEFAULT_MAX_ROWS,
    max_buttons_per_row: int = _DEFAULT_MAX_BUTTONS_PER_ROW,
    label_max: int = _DEFAULT_LABEL_MAX,
    max_action_bytes: int = _DEFAULT_MAX_ACTION_BYTES,
) -> dict:
    """把本插件的 ActionRow 列表构建为 QQ 指令按钮键盘（``action.type=2``）。

    纯本地构造，不写回调注册表。超出 QQ 键盘限制或动作数据缺失时抛 ``ValueError``，
    由调用方回退原逻辑。
    """
    style_cls = None
    try:
        from astrbot.api.message_components import Button

        style_cls = getattr(Button, "Style", None)
    except Exception:
        pass
    style_map = {}
    if style_cls is not None:
        style_map = {
            getattr(style_cls, name, None): value
            for name, value in (("DEFAULT", 0), ("PRIMARY", 3), ("SUCCESS", 1), ("DANGER", 0))
        }
        style_map.pop(None, None)

    rows = list(rows_components)
    if len(rows) > max_rows:
        raise ValueError("QQ inline keyboard rows exceed limit")
    out_rows = []
    for row in rows:
        buttons = list(getattr(row, "buttons", ()) or ())
        if len(buttons) > max_buttons_per_row:
            raise ValueError("QQ inline keyboard buttons per row exceed limit")
        out_buttons = []
        for btn in buttons:
            action_data = getattr(getattr(btn, "action", None), "data", None)
            if not isinstance(action_data, dict):
                raise ValueError("command button action data missing")
            cmd = str(action_data.get("cmd") or "")
            if not cmd:
                raise ValueError("command button missing cmd")
            if len(cmd.encode("utf-8")) > max_action_bytes:
                raise ValueError("command button action data too large")
            label = str(btn.label)[:label_max]
            out_buttons.append(
                {
                    "id": str(btn.id)[:64],
                    "render_data": {
                        "label": label,
                        "visited_label": label,
                        "style": style_map.get(getattr(btn, "style", None), 0),
                    },
                    "action": {
                        "type": 2,
                        "permission": {"type": 2},
                        "data": cmd,
                        "enter": True,
                        "unsupport_tips": f"请直接发送：{cmd}",
                    },
                }
            )
        out_rows.append({"buttons": out_buttons})
    if not out_rows:
        raise ValueError("QQ inline keyboard has no rows")
    return {"content": {"rows": out_rows}}


def _is_our_button(button, prefixes: Sequence[str]) -> bool:
    ident = str(getattr(button, "id", "") or "")
    if not ident.startswith(tuple(prefixes)):
        return False
    action_data = getattr(getattr(button, "action", None), "data", None)
    if not isinstance(action_data, dict):
        return False
    return bool(action_data.get("cmd") or action_data.get("callback_data"))


def _recover_original(current):
    """从旧版（或测试遗留）的 shim 上找回原始 ``_parse_keyboard``。"""
    previous = getattr(current, "_dfy_original", None)
    if callable(previous):
        return previous
    qualname = getattr(current, "__qualname__", "") or ""
    if qualname != "shim" and not qualname.endswith(".<locals>.shim"):
        return None
    code = getattr(current, "__code__", None)
    closure = getattr(current, "__closure__", None) or ()
    freevars = getattr(code, "co_freevars", ()) or ()
    for name, cell in zip(freevars, closure):
        if name != "original":
            continue
        try:
            value = cell.cell_contents
        except ValueError:
            continue
        if callable(value):
            return value
    return None


def install(prefixes: Sequence[str] = ("dfy:", "dfy:cb:")) -> bool:
    """安装指令按钮兼容补丁；返回是否处于启用状态。

    幂等；旧版遗留补丁会被识别并升级。任一前提不满足时返回 False，
    按钮回退为官方回调按钮（``main.on_button`` 仍可分发点击）。
    """
    global _target, _original, _shim
    from astrbot.api import logger

    target = _load_target()
    if target is None:
        return False
    current = getattr(target, "_parse_keyboard", None)
    if not callable(current) or not _accepts_message_chain(current):
        logger.warning("[肥鱼养成记] QQ 适配器缺少可用的键盘解析接口，跳过指令按钮兼容层")
        return False
    if _target is target and _shim is not None and getattr(_shim, "_dfy_active", False):
        return True

    original = current
    if getattr(target, "_dfy_cmd_patched", False):
        previous = _recover_original(current)
        if previous is None:
            logger.warning(
                "[肥鱼养成记] 检测到旧版/外来 QQ 键盘补丁且无法恢复原方法；请重启 AstrBot"
            )
            return False
        original = previous

    action_row_cls, button_cls = _component_classes()
    if action_row_cls is None or button_cls is None:
        return False
    limits = _limits_from(target)
    id_prefixes = tuple(prefixes)

    def shim(*args, **kwargs):
        if getattr(shim, "_dfy_active", False) and len(args) == 1 and not kwargs:
            message_chain = args[0]
            chain = getattr(message_chain, "chain", None) or ()
            rows = [
                c
                for c in chain
                if isinstance(c, action_row_cls) and getattr(c, "buttons", None)
            ]
            all_buttons = [b for r in rows for b in r.buttons]
            if all_buttons and all(_is_our_button(b, id_prefixes) for b in all_buttons):
                try:
                    payload = build_keyboard(rows, **limits)
                    logger.debug(f"[dafeiyu-compat] 本地构建指令键盘：{len(all_buttons)} 按钮")
                    return payload
                except Exception as exc:
                    logger.warning(f"[dafeiyu-compat] 本地构建失败({exc})，回退原键盘逻辑")
        return original(*args, **kwargs)

    shim._dfy_original = original
    shim._dfy_active = True
    try:
        target._parse_keyboard = staticmethod(shim)
        target._dfy_cmd_patched = True
    except Exception:
        logger.warning("[肥鱼养成记] 安装指令按钮兼容层失败，按钮将走官方回调")
        return False
    _target, _original, _shim = target, original, shim
    return True


def uninstall() -> None:
    """卸载兼容补丁并尽量还原原实现；重复调用安全。"""
    global _target, _original, _shim
    target, original, shim = _target, _original, _shim
    _target = _original = _shim = None
    if shim is not None:
        shim._dfy_active = False
    if target is None:
        return
    try:
        current = getattr(target, "_parse_keyboard", None)
        if original is not None and (current is shim or current is None):
            target._parse_keyboard = staticmethod(original)
        if getattr(target, "_dfy_cmd_patched", False):
            delattr(target, "_dfy_cmd_patched")
    except Exception:
        pass


def is_active() -> bool:
    return bool(_shim is not None and getattr(_shim, "_dfy_active", False))
