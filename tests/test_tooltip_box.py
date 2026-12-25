import importlib
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

for _mod in ("cv2", "numpy"):
    if _mod in sys.modules and not hasattr(sys.modules[_mod], "__file__"):
        del sys.modules[_mod]

import cv2
import numpy as np

import builds
import d2core
import tooltip_box

for _m in (tooltip_box,):
    if hasattr(_m, "cv2") and not hasattr(_m.cv2, "resize"):
        importlib.reload(_m)


class TooltipBoxAndBuildTargetTests(unittest.TestCase):
    def test_find_tooltip_box_beside_cursor(self):
        frame = np.full((720, 1280, 4), (140, 130, 120, 255), dtype=np.uint8)
        # Draw a Diablo-like dark tooltip card at x=620..860, y=180..470 beside cursor (890, 300)
        frame[180:470, 620:860, :3] = (18, 16, 16)
        cv2.rectangle(frame, (620, 180), (860, 470), (140, 110, 80), 2)
        for y in range(210, 430, 26):
            cv2.line(frame, (640, y), (810, y), (220, 215, 205), 2)

        box = tooltip_box.find_tooltip_box(frame, 880, 300)
        self.assertIsNotNone(box)
        bx, by, bw, bh = box
        self.assertTrue(200 <= bw <= 260)
        self.assertTrue(250 <= bh <= 310)

    def test_tooltip_box_over_dark_bag_panel_and_translucent_card(self):
        # 1. Tooltip overlapping dark right-side Inventory panel with warm rarity top header
        img = np.full((720, 1280, 4), (80, 88, 95, 255), dtype=np.uint8)
        img[:, 820:1280] = (18, 19, 21, 255)
        tx, ty, tw, th = 680, 160, 290, 420
        img[ty:ty + th, tx:tx + tw] = (16, 15, 17, 255)
        img[ty + 2:ty + 56, tx + 2:tx + tw - 2] = (24, 48, 96, 255)
        cv2.rectangle(img, (tx, ty), (tx + tw, ty + th), (95, 90, 82, 255), 1)
        for dy in (22, 40, 75, 98, 122, 150, 175, 200, 230, 260, 295, 330, 365):
            cv2.putText(img, "Sample Affix Line +85", (tx + 16, ty + dy), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (220, 215, 205, 255), 1)
        box = tooltip_box.find_tooltip_box(img, 1000, 480)
        self.assertIsNotNone(box)
        self.assertLessEqual(box[1], 170)
        self.assertGreaterEqual(box[3], 390)

        # 2. Semi-transparent tooltip (bright=60) over bright town floor
        img2 = np.full((720, 1280, 4), (130, 145, 160, 255), dtype=np.uint8)
        tx2, ty2, tw2, th2 = 560, 180, 290, 360
        img2[ty2:ty2 + th2, tx2:tx2 + tw2] = (54, 56, 60, 255)
        img2[ty2 + 2:ty2 + 52, tx2 + 2:tx2 + tw2 - 2] = (35, 65, 115, 255)
        cv2.rectangle(img2, (tx2, ty2), (tx2 + tw2, ty2 + th2), (95, 90, 82, 255), 1)
        for dy in (22, 40, 75, 98, 122, 150, 175, 200, 230):
            cv2.putText(img2, "Sample Affix Line +85", (tx2 + 16, ty2 + dy), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (230, 225, 215, 255), 1)
        self.assertIsNotNone(tooltip_box.find_tooltip_box(img2, 870, 450))


    def test_d2core_affix_cleaning_and_build_gear_targets(self):
        self.assertEqual(d2core._clean_affix_desc("+[8.0 - 10.0]% 攻击速度"), "攻击速度")
        self.assertEqual(d2core._clean_affix_desc("+[981 - 1,225] 护甲值"), "护甲值")
        self.assertEqual(d2core._clean_affix_desc("+[100 - 121] 点智力"), "智力")
        self.assertEqual(d2core._clean_affix_desc("+[100 - 121] 点力量"), "力量")
        self.assertEqual(d2core._clean_affix_desc("+[100 - 121] 点意力"), "意力")
        self.assertEqual(d2core._clean_affix_desc("+[100 - 121] 点敏捷"), "敏捷")
        self.assertEqual(d2core._clean_affix_desc("+100 点全属性"), "全属性")
        self.assertEqual(d2core._clean_affix_desc("点火焰抗性"), "火焰抗性")
        self.assertEqual(d2core._clean_affix_desc("x[13 - 25]% 暴击伤害增倍"), "暴击伤害增倍")
        self.assertEqual(d2core._clean_affix_desc("x40% 全伤害增倍"), "全伤害增倍")
        self.assertEqual(d2core._clean_affix_desc("x Critical Strike Damage Multiplier"), "Critical Strike Damage Multiplier")

        profile = {"items": {"0": "0:0", "1": "0:1"}}
        items = {
            "0:0": {
                "id": "Affix_legendary_druid_059_x2",
                "name": "汹涌风暴威能",
                "itemType": "Helm",
                "affixes_zh": ("智力", "生命上限", "冷却时间缩减"),
                "affixes_en": ("Intelligence", "Maximum Life", "Cooldown Reduction"),
            },
            "0:1": {
                "id": "Chest_Unique_Sorc_100_x2",
                "name": "苍海法衣",
                "itemType": "ChestArmor",
                "affixes_zh": ("智力",),
                "affixes_en": ("Intelligence",),
            },
        }
        slot_zh, slot_en, uniques = builds.build_gear_targets(profile, items)
        self.assertIn("helm", slot_zh)
        self.assertIn("冷却时间缩减", slot_zh["helm"])
        self.assertIn("Cooldown Reduction", slot_en["helm"])
        self.assertIn("苍海法衣", uniques)


if __name__ == "__main__":
    unittest.main()
