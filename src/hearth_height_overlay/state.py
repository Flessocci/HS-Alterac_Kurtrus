"""每个随从槽位的高度状态跟踪。

识别流程每次得到 7 个槽位的生命值，本模块负责：
- 用生命值查高度表得到当前高度；
- 与该槽位上一次高度比较，得到下降量 / 上升量；
- 维护"是否首次识别"的标志（首次只显示高度，不显示变化量）。

槽位是按场上从左到右的位置（1~7）记忆的。随从移动或死亡后位置可能变化，
程序提供重置热键清空历史；普通使用中只要随从顺序稳定即可正确跟踪。

校准模式下的两种"历史保留"
--------------------------
1. **进来时回退一轮**（``enter_calibration()``）：按校准热键的那一刻，把状态退回到
   "本轮识别之前"，也就是**上一轮**的结果。因为校准的起因通常是刚这一轮读数可疑，
   若拿可疑的这轮当基准，调准前后都看不出落差；回退之后，校准中的新读数与上一轮
   做差，"有没有降、降了多少"才说明得了问题。

2. **本轮没识别到时沿用上一次结果**（``update(..., keep_previous_on_miss=True)``）：
   识别框还压在笔画边缘、置信度不够时不会把基准清掉，只把 ``stale`` 置位，
   界面用灰色区分；这样调准之后再识别仍有升降对比，而不是退回"首次"。

普通模式下两者都不生效：随从离场（本轮没识别到）即清空该槽历史。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Dict, Optional

from .height_table import HeightTable


def delta_indicator(delta: Optional[int], flat_symbol: str = "~~"):
    """把高度变化量转成提示符号。

    - 下降：返回 ("drop", "↓N")
    - 上升：返回 ("rise", "↑N")
    - 不变：返回 ("flat", flat_symbol)，默认 "~~"
    - 首次识别（delta 为 None）：返回 None（第二行不显示）
    """
    if delta is None:
        return None
    if delta < 0:
        return "drop", f"↓{-delta}"
    if delta > 0:
        return "rise", f"↑{delta}"
    return "flat", flat_symbol


@dataclass
class SlotState:
    hp: Optional[int] = None
    height: Optional[int] = None
    last_height: Optional[int] = None
    is_first: bool = True
    # 本轮没有识别到该槽，显示的仍是上一次的结果（只有校准模式下会被置位）。
    # 界面据此把"沿用缓存"渲染成灰色，避免把旧读数当成新读数。
    stale: bool = False
    # 进入校准模式时回退得到的"上一轮结果"，作为本次校准的对比基准。
    # 界面据此在第二行显示紫色的"基准"字样。
    basis: bool = False

    @property
    def delta(self) -> Optional[int]:
        """当前高度 - 上次高度。负数=下降，正数=上升，0=持平。"""
        if self.is_first or self.height is None or self.last_height is None:
            return None
        return self.height - self.last_height


def _has_result(slots: Dict[int, "SlotState"]) -> bool:
    """快照里是否至少有一个槽读到了高度（全空的快照没有回退价值）。"""
    return any(st.height is not None for st in slots.values())


class HeightState:
    def __init__(self, table: HeightTable):
        self.table = table
        self.slots: Dict[int, SlotState] = {i: SlotState() for i in range(7)}
        # "本轮识别之前"的状态快照：进入校准模式时回退到它（= 上一轮的结果）。
        # None 表示上一轮还没有读数（只识别过一轮或尚未识别），此时不回退、保持当前结果。
        self._prev_slots: Optional[Dict[int, SlotState]] = None

    def reset(self) -> None:
        self.slots = {i: SlotState() for i in range(7)}
        self._prev_slots = None

    def clear_stale(self) -> None:
        """清掉临时显示标记（"沿用上一次结果"与"校准基准"）。"""
        for st in self.slots.values():
            st.stale = False
            st.basis = False

    def enter_calibration(self) -> bool:
        """进入校准模式时把状态回退到上一轮结果，返回是否真的回退。

        校准的起因通常是刚这一轮读数可疑，所以基准要取**上一轮**的结果：
        回退后校准中的新读数与它做差，才能看出"调准了没有、降了多少"。
        只识别过一轮（或还没识别）时没有上一轮可退，保持当前结果不动。

        回退出来的槽会标记 ``basis``，界面第二行显示紫色"基准"，让用户知道
        当前显示的上一轮值、以及新的识别结果将和它比较。
        """
        prev = self._prev_slots
        self._prev_slots = None          # 只退一次：退出后再进是新一轮的回退
        if not prev or not _has_result(prev):
            return False
        self.slots = {
            i: replace(st, stale=False, basis=st.height is not None)
            for i, st in prev.items()
        }
        return True

    def update(self, hp_by_slot: Dict[int, Optional[int]],
               keep_previous_on_miss: bool = False) -> Dict[int, SlotState]:
        """传入本轮 {槽位: 生命值或None}，更新并返回全部状态。

        keep_previous_on_miss=True（校准模式用）：本轮没识别到的槽保留上一次的
        结果作基准并标记 ``stale``，而不是整体复位成"首次"；这样反复识别时升降
        提示始终有效（两次读数相同就该显示"不变"，不同就显示 ↓N / ↑N）。
        默认 False 保持原行为：空槽即复位，普通对局中随从离场不会留下旧高度。
        """
        # 先留下"本轮识别之前"的快照（= 上一轮的结果），供 enter_calibration 回退一轮。
        # 同时清掉临时显示标记：快照要还原成"结果"，不该带着沿用 / 基准的着色。
        before = {i: replace(st, stale=False, basis=False)
                  for i, st in self.slots.items()}

        for slot in range(7):
            state = self.slots[slot]
            hp = hp_by_slot.get(slot)
            if hp is None:
                if keep_previous_on_miss and state.height is not None:
                    # 保留上一次结果：只标记为"沿用缓存"，不破坏上一次的基准
                    state.stale = True
                    continue
                # 空槽：清空当前，但保留上次高度无意义，整体复位为空
                self.slots[slot] = SlotState()
                continue
            height = self.table.get_height(hp)
            if height is None:
                # 生命值不在表中，跳过本轮（不破坏历史）
                continue
            # 转移历史
            new_state = SlotState(hp=hp, height=height)
            if state.height is not None:
                new_state.last_height = state.height
                new_state.is_first = False
            else:
                new_state.is_first = True
            self.slots[slot] = new_state

        self._prev_slots = before if _has_result(before) else None
        return self.slots
