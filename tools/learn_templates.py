"""从带标注的真实截图中学习数字模板。

两种用法：

1) 出厂模板构建（开发者）：
   用一个 JSON 清单指明截图文件名和 7 个槽位的真实生命值，自动切出数字字形：

       python tools/learn_templates.py --manifest tools/builtin_manifest.json \
           --output assets/builtin_templates.npz

2) 用户自学习（扩充模板，提升自己分辨率/主题下的识别率）：
   把若干张对战截图放进一个文件夹，并提供每张图 7 个槽位生命值的清单，
   追加合并到 assets/learned_templates.npz，程序启动时会自动叠加这些模板。

清单 JSON 格式：
{
  "samples": [
    {"image": "screenshots/sample1.png", "hp": [76, 21, 73, 15, 12, 83, 36]},
    {"image": "screenshots/sample2.png", "hp": [62, 14, 93, 60, 73, 46, 77]}
  ]
}

空槽位用 null 表示。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from hearth_height_overlay.recognizer import (  # noqa: E402
    DigitRecognizer,
    build_color_masks,
    extract_slot_glyphs,
    normalize_glyph,
)


def learn(manifest_path: str, output_path: str, merge: bool = False) -> None:
    base = os.path.dirname(os.path.abspath(manifest_path))
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    if merge and os.path.exists(output_path):
        recognizer = DigitRecognizer.load(output_path)
        print(f"已合并现有模板库：{output_path}")
    else:
        recognizer = DigitRecognizer()

    total_glyphs = 0
    for sample in manifest["samples"]:
        image_path = sample["image"]
        if not os.path.isabs(image_path):
            image_path = os.path.normpath(os.path.join(base, image_path))
        bgr = cv2.imread(image_path)
        if bgr is None:
            print(f"[跳过] 读不到图片：{image_path}")
            continue
        masks = build_color_masks(bgr)
        hp_list = sample["hp"]
        for slot in range(7):
            hp = hp_list[slot] if slot < len(hp_list) else None
            if hp is None:
                continue
            glyphs = extract_slot_glyphs(masks, slot)
            digits = str(hp)
            if len(glyphs) != len(digits):
                print(f"[警告] {os.path.basename(image_path)} 槽位{slot + 1} "
                      f"切出 {len(glyphs)} 个数字，期望 {len(digits)}（{hp}），已跳过")
                continue
            by_digit = {}
            for g, d in zip(glyphs, digits):
                by_digit.setdefault(d, []).append(
                    normalize_glyph((g > 0).astype(np.uint8))
                )
            recognizer.add_glyphs(by_digit)
            total_glyphs += len(digits)
        print(f"[完成] {os.path.basename(image_path)}")

    recognizer.save(output_path)
    counts = {d: len(g) for d, g in sorted(recognizer.templates.items())}
    print(f"\n共学习 {total_glyphs} 个数字字形，模板库 -> {output_path}")
    print("各数字样本数：", counts)


def main() -> None:
    # 控制台编码不匹配时不要因中文输出崩溃
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass

    ap = argparse.ArgumentParser(description="从标注截图学习炉石数字模板")
    ap.add_argument("--manifest", required=True, help="清单 JSON 路径")
    ap.add_argument("--output", required=True, help="输出 .npz 模板库路径")
    ap.add_argument("--merge", action="store_true", help="与已有模板库合并而非覆盖")
    args = ap.parse_args()
    learn(args.manifest, args.output, args.merge)


if __name__ == "__main__":
    main()
