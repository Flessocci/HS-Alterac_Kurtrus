"""高度数据表加载。

数据表为制表符（或空白）分隔的文本，每行：

    高度  生命值1  生命值2  生命值3 ...

生命值与高度是多对一关系：多个生命值可以对应同一个高度。
首列是高度，其后所有数值是该高度对应的生命值。
空单元格（例如某行只有两个生命值）会被自动跳过。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Set


@dataclass
class HeightTable:
    hp_to_height: Dict[int, int] = field(default_factory=dict)
    height_to_hps: Dict[int, List[int]] = field(default_factory=dict)

    @property
    def valid_hp(self) -> Set[int]:
        """所有出现在数据表中的合法生命值，用作识别白名单。"""
        return set(self.hp_to_height.keys())

    def get_height(self, hp: int):
        return self.hp_to_height.get(hp)

    @classmethod
    def load(cls, path: str) -> "HeightTable":
        table = cls()
        with open(path, "r", encoding="utf-8-sig") as f:
            for lineno, raw in enumerate(f, 1):
                line = raw.strip()
                if not line:
                    continue
                parts = line.replace(",", " ").split()
                try:
                    nums = [int(float(p)) for p in parts]
                except ValueError:
                    # 跳过含非数字的行（如表头）
                    continue
                if len(nums) < 2:
                    # 只有高度、没有生命值的行（如最高一档），记录高度但无映射
                    if nums:
                        table.height_to_hps.setdefault(nums[0], [])
                    continue
                height = nums[0]
                hps = nums[1:]
                table.height_to_hps.setdefault(height, [])
                for hp in hps:
                    if hp in table.hp_to_height and table.hp_to_height[hp] != height:
                        raise ValueError(
                            f"数据表第 {lineno} 行：生命值 {hp} 同时映射到 "
                            f"高度 {table.hp_to_height[hp]} 和 {height}，映射必须唯一。"
                        )
                    table.hp_to_height[hp] = height
                    if hp not in table.height_to_hps[height]:
                        table.height_to_hps[height].append(hp)
        return table

    def summary(self) -> str:
        heights = sorted(self.height_to_hps)
        return (f"高度档位 {len(heights)} 个（{min(heights) if heights else '-'}"
                f"~{max(heights) if heights else '-'}），"
                f"生命值映射 {len(self.hp_to_height)} 条。")

    def describe_lines(self) -> List[str]:
        """返回逐行的映射表文本（按高度分组），供运行时核对数据表读取是否正确。

        形如：
            高度 33 <- 80 16 53
            高度 32 <- 75 95 30
        """
        lines: List[str] = []
        for height in sorted(self.height_to_hps, reverse=True):
            hps = sorted(self.height_to_hps[height])
            if hps:
                lines.append("高度 %2d <- %s"
                             % (height, "  ".join("%2d" % hp for hp in hps)))
            else:
                lines.append("高度 %2d <- （无生命值映射）" % height)
        lines.append("合计：高度档位 %d 个、生命值映射 %d 条"
                     % (len(self.height_to_hps), len(self.hp_to_height)))
        return lines
