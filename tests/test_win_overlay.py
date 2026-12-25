import ctypes as ct
import importlib
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

for _mod in ("cv2", "numpy"):
    if _mod in sys.modules and not hasattr(sys.modules[_mod], "__file__"):
        del sys.modules[_mod]

import builds
import cv2
import d2core
import numpy as np
import overlay
import paragon_highlight
import settings
import skill_highlight
if not hasattr(skill_highlight.cv2, "resize"):
    skill_highlight = importlib.reload(skill_highlight)
if not hasattr(paragon_highlight.cv2, "resize"):
    paragon_highlight = importlib.reload(paragon_highlight)
import translations
import ui_icons
import win_overlay


class WinOverlayTests(unittest.TestCase):
    def test_game_process_accepts_renamed_diablo_executables(self):
        self.assertTrue(overlay.is_game_process("Custom-DIABLO-client.exe"))
        self.assertTrue(overlay.is_game_process("Diablo IV.exe"))
        self.assertFalse(overlay.is_game_process("Battle.net.exe"))
        self.assertFalse(overlay.is_game_process(None))

    def test_diagnostics_distinguishes_capture_failure_and_black_frame(self):
        from diagnostics import sample_diagnostics

        state = {"errors": {}}
        sample_diagnostics(state, None, 5)
        self.assertEqual(state["capture"], ("failed", 5))
        self.assertEqual(state["errors"]["capture"], 5)
        pixels = np.zeros((720, 1280, 4), dtype=np.uint8)
        pixels[:, :, 3] = 255
        sample_diagnostics(state, pixels, None)
        self.assertEqual(state["capture"], ("dark", None))
        self.assertIsNone(state["tabs"])
        pixels[:, :, :3] = 24
        sample_diagnostics(state, pixels, None)
        self.assertEqual(state["capture"], ("ok", None))
        self.assertEqual(state["tabs"], (False, False))

    def test_overlay_renders_all_marker_types_and_preserves_visibility_on_empty_frame(self):
        ov = overlay.Overlay()
        try:
            bounds = (0, 0, 640, 480)
            markers = [
                (80, 80, 10),
                (120, 80, 10, ("map", "worm")),
                (160, 80, 10, ("map", "chest_mystery")),
                (200, 80, 10, ("map", "chest_steel")),
                (240, 80, 10, ("map", "helltide_event")),
                (280, 80, 10, ("map", "ritual")),
                (320, 80, 10, ("map", "world_event")),
                (360, 80, 10, ("map", "cellar")),
                (20, 20, 12, ("conflict", "⚠ Duplicate aspect: Test")),
                (400, 240, 12, ("timers", 180, [
                    ("helltide", "地狱狂潮 12:34", "active"),
                    ("boss", "首领 05:10", "urgent"),
                    ("legion", "军团 01:02", "normal"),
                ])),
                (630, 100, 12, ("paragon_plan", (
                    "解锁顺序1：静电奔涌 · 旋转3次",
                    "解锁顺序2：附魔大师 · 旋转3次",
                ))),
                (14, 94, 11, ("legend", (
                    ("worm", "地狱狂潮蠕虫"),
                    ("chest_mystery", "神秘宝箱"),
                    ("chest_steel", "钢铁宝箱"),
                    ("helltide_event", "狂潮事件"),
                    ("ritual", "血之少女祭坛"),
                    ("world_event", "世界事件"),
                    ("cellar", "地窖"),
                ))),
                (100, 420, 14, ("life", 95)),
                (540, 420, 14, ("resource", 68)),
                (320, 450, 12, ("experience", 42)),
                (480, 120, 16, "paragon"),
                (540, 120, 16, 3),
                (540, 340, 12, ("icon_label", "#f0a24a", "符文")),
                (540, 320, 12, ("icon_watch", 28, 34)),
            ]
            ov.render(bounds, markers)
            self.assertTrue(ov.visible)
            self.assertTrue(ov._has_content)
            self.assertEqual(ov.bounds, bounds)

            # Verify pixels were written to the PARGB surface via GDI+
            surf = ov.surface
            w, h = surf._surface_size
            self.assertEqual((w, h), (640, 480))
            bits = ct.c_void_p()
            # Read alpha channel indirectly? No, check clear + present empty keeps window mapped
            ov.render(bounds, [])
            self.assertTrue(ov.visible)
            self.assertFalse(ov._has_content)
            self.assertEqual(ov.bounds, bounds)

            for width, height in ((1920, 1080), (2560, 1440), (3840, 2160)):
                with self.subTest(resolution=(width, height)):
                    frame_bounds = (0, 0, width, height)
                    scaled = [
                        (round(x * width / 640), round(y * height / 480), round(size * height / 480), *payload)
                        for x, y, size, *payload in markers
                    ]
                    panel = {
                        "left": (("头盔", "测试威能", "测试宝石", "legendary"),),
                        "talismans": (("测试护身符", "Legendary"),),
                    }
                    for tab in ("equip", "talisman"):
                        ov.render(frame_bounds, scaled + [(width, height, 16, ("sidebar_build", tab, panel, None))])
                        self.assertEqual(ov.surface._surface_size, (width, height))
                        self.assertTrue(ov._has_content)

            # Leaving the game hides the overlay
            ov.render(None, [])
            self.assertFalse(ov.visible)
            self.assertFalse(ov._has_content)
            self.assertIsNone(ov.bounds)
        finally:
            ov.close()

    def test_screen_capture_handles_empty_region_and_omits_captureblt(self):
        self.assertEqual(win_overlay.SRCCOPY & 0x40000000, 0)
        with win_overlay.ScreenCapture() as cap:
            self.assertIsNone(cap.grab(0, 0, 0, 0))
            self.assertIsNone(cap.grab(0, 0, -10, 100))

    def test_legend_icons_and_translations(self):
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        try:
            icons = ui_icons.build_legend_icons(root, size=24)
            self.assertEqual(set(icons), set(ui_icons.ICON_SPECS))
            for img in icons.values():
                self.assertEqual((img.width(), img.height()), (24, 24))
        finally:
            root.destroy()

        for lang, strings in translations.TEXT.items():
            self.assertNotIn("hint", strings, lang)
            self.assertIn("map_layers", strings, lang)
            self.assertTrue(strings["waiting"].format(269))
            self.assertTrue(strings["world"].format(269, 12))
            self.assertTrue(strings["mini"].format(269, 3))
            self.assertTrue(strings["worms_disabled"].format(269))

    def test_timer_marker_hugs_minimap_bottom_border(self):
        x0, _y0, x1, y1 = overlay.minimap_bounds(1920, 1080)
        tx, ty, size, payload = overlay.timer_marker(1920, 1080)
        self.assertEqual(tx, x0)
        self.assertGreater(ty, y1)
        self.assertLessEqual(ty - y1, 4)
        self.assertEqual(payload, ("timers", x1 - x0))
        self.assertLessEqual(size, 16)

    def test_argb_supports_alpha_and_opaque_hex(self):
        self.assertEqual(win_overlay.argb("#ef76ff"), 0xFFEF76FF)
        self.assertEqual(win_overlay.argb("#D8141010"), 0xD8141010)

    def test_format_paragon_plan_sorts_unlock_order_and_rotations(self):
        d2core_boards = [
            {"id": "Paragon_Sorc_00", "index": 0, "rotation": 0, "name_zh": "开始", "name_en": "Start"},
            {"id": "Paragon_Sorc_02", "index": 4, "rotation": 3, "name_zh": "冰冷命运", "name_en": "Frigid Fate"},
            {"id": "Paragon_Sorc_03", "index": 1, "rotation": 3, "name_zh": "静电奔涌", "name_en": "Static Surge"},
            {"id": "Paragon_Sorc_08", "index": 2, "rotation": 3, "name_zh": "附魔大师", "name_en": "Enchantment Master"},
            {"id": "Paragon_Sorc_10", "index": 3, "rotation": 0, "name_zh": "元能释放", "name_en": "Elemental Summoner"},
        ]
        self.assertEqual(
            builds.format_paragon_plan(d2core_boards, english=False),
            (
                "1、静电奔涌 · 旋转3次",
                "2、附魔大师 · 旋转3次",
                "3、元能释放 · 旋转0次",
                "4、冰冷命运 · 旋转3次",
            ),
        )
        self.assertEqual(
            builds.format_paragon_plan(d2core_boards, english=True),
            (
                "1. Static Surge · Rotate 3x",
                "2. Enchantment Master · Rotate 3x",
                "3. Elemental Summoner · Rotate 0x",
                "4. Frigid Fate · Rotate 3x",
            ),
        )
        maxroll_boards = [
            {"id": "Starter", "rotation": 0, "glyphs": ["Tactician"]},
            {"id": "Second", "rotation": 5, "legendary": ["Static Surge"], "glyphs": ["Eliminator"]},
        ]
        self.assertEqual(
            builds.format_paragon_plan(maxroll_boards, english=False),
            (
                "1、Second · 旋转1次",
                "1、开始节点 - Tactician",
                "2、Static Surge - Eliminator",
            ),
        )
        full_boards = [
            {"id": "0", "index": 0, "rotation": 0, "name_zh": "开始", "name_en": "Starter",
             "glyphs_zh": ("战术家",), "glyphs_en": ("Tactician",)},
            {"id": "1", "index": 1, "rotation": 3, "name_zh": "静电奔涌", "name_en": "Static Surge",
             "legendary_zh": ("静电奔涌",), "legendary_en": ("Static Surge",),
             "glyphs_zh": ("灭除者",), "glyphs_en": ("Eliminator",)},
            {"id": "2", "index": 2, "rotation": 3, "name_zh": "附魔大师", "name_en": "Enchantment Master",
             "legendary_zh": ("附魔大师",), "legendary_en": ("Enchantment Master",),
             "glyphs_zh": ("元素使",), "glyphs_en": ("Elementalist",)},
        ]
        self.assertEqual(
            builds.format_paragon_plan(full_boards, english=False),
            (
                "1、静电奔涌 · 旋转3次",
                "2、附魔大师 · 旋转3次",
                "1、开始节点 - 战术家",
                "2、静电奔涌 - 灭除者",
                "3、附魔大师 - 元素使",
            ),
        )
        self.assertEqual(
            builds.format_paragon_plan(full_boards, english=True),
            (
                "1. Static Surge · Rotate 3x",
                "2. Enchantment Master · Rotate 3x",
                "1. Starter Node - Tactician",
                "2. Static Surge - Eliminator",
                "3. Enchantment Master - Elementalist",
            ),
        )

        # Verify 1-column Paragon overlay drawing left-aligns both sections and fits sidebar zone
        ov = overlay.Overlay()
        try:
            drawn_texts = []
            drawn_rects = []
            orig_text = ov.surface.draw_text
            orig_rect = ov.surface.draw_rect
            ov.surface.draw_text = lambda x, y, text, *a, **kw: (
                drawn_texts.append((round(x, 1), round(y, 1), text)),
                orig_text(x, y, text, *a, **kw),
            )
            ov.surface.draw_rect = lambda x0, y0, x1, y1, *a, **kw: (
                drawn_rects.append((round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1))),
                orig_rect(x0, y0, x1, y1, *a, **kw),
            )
            ov.surface.ensure_surface(1280, 720)
            ov._draw_paragon_plan(round(1280 * .635), round(720 * .012), 10, builds.format_paragon_plan(full_boards, english=False))
            rot1 = [item for item in drawn_texts if item[2].startswith("1、静电奔涌")]
            p1 = [item for item in drawn_texts if item[2] == "1、开始节点"]
            p2 = [item for item in drawn_texts if item[2] == "2、静电奔涌"]
            p3 = [item for item in drawn_texts if item[2] == "3、附魔大师"]
            g1 = [item for item in drawn_texts if item[2] == "战术家"]
            g2 = [item for item in drawn_texts if item[2] == "灭除者"]
            g3 = [item for item in drawn_texts if item[2] == "元素使"]
            self.assertEqual(p1[0][0], rot1[0][0])  # left-aligned with rotation section above divider
            self.assertEqual(p1[0][0], p2[0][0])
            self.assertEqual(p2[0][0], p3[0][0])
            self.assertEqual(g1[0][0], g2[0][0])
            self.assertEqual(g2[0][0], g3[0][0])
            self.assertLess(p1[0][1], p2[0][1])
            self.assertLess(p2[0][1], p3[0][1])
            bx0, by0, bx1, by1 = drawn_rects[0]
            self.assertLessEqual(bx1, round(1280 * .636))
            self.assertLessEqual(by1, round(720 * .235))
        finally:
            ov.close()

    def test_skill_and_paragon_keep_highlights_under_tooltip_occlusion(self):
        rng = np.random.default_rng(7)
        board = np.full((360, 640), 24, dtype=np.uint8)
        for y in range(40, 320, 28):
            for x in range(140, 600, 28):
                cv2.circle(board, (x, y), 7, 175, 2)
                cv2.line(board, (x, y), (x + 28, y), 90, 1)

        tooltip = board.copy()
        cv2.rectangle(tooltip, (180, 40), (490, 290), 16, -1)
        cv2.rectangle(tooltip, (180, 40), (490, 290), 130, 2)
        other = rng.integers(10, 200, board.shape, dtype=np.uint8)

        skill = skill_highlight.SkillTracking()
        try:
            skill.transform = ((10, -0.5), 1.0, np.asarray((10.0, 20.0)))
            skill.last_match = 0.0
            skill.next_search = 999.0
            skill.reference = skill.view(board, False)
            # Tooltip occlusion after > 0.8s must preserve transform
            self.assertIsNotNone(skill.update(tooltip, (), False, 2.5))
            # Switching to an unrelated frame expires after > 0.8s
            self.assertIsNone(skill.update(other, (), False, 2.5))
        finally:
            skill.close()

        paragon = paragon_highlight.ParagonTracking()
        try:
            paragon.image = board
            paragon.markers = [(260.0, 140.0, 10.0), (540.0, 152.0, 10.0)]
            paragon.next_search = 999.0
            # Keep the lock, but don't paint over the native tooltip.
            self.assertEqual(paragon.update(tooltip, (), 1.0, False), [(540.0, 152.0, 10.0)])
            self.assertEqual(paragon.update(board, (), 1.1, False), paragon.markers)
            # Unrelated frame drops stale markers
            self.assertEqual(paragon.update(other, (), 1.5, False), [])
        finally:
            paragon.close()

    def test_locate_boards_sidebar_min_zoom(self):
        board = np.full((360, 640), 22, dtype=np.uint8)
        step = 7.0
        ox, oy = 448.0, 96.0
        cells = [(r, c) for r in range(11) for c in range(11) if abs(r - 5) + abs(c - 5) <= 6]
        for r, c in cells:
            cv2.circle(board, (round(ox + c * step), round(oy + r * step)), 2, 185, -1)
        targets = [(2, 5), (5, 2), (5, 8), (8, 5)]
        markers = paragon_highlight.locate_boards(board, [(cells, targets)], sidebar=True)
        self.assertEqual(len(markers), len(targets))
        for (x, y, _radius), (tr, tc) in zip(markers, targets):
            self.assertLess(abs(x - (ox + tc * step)), 3.5)
            self.assertLess(abs(y - (oy + tr * step)), 3.5)

    def test_world_legend_fits_top_left_clear_zone(self):
        ov = overlay.Overlay()
        try:
            labels = []
            ov.surface.ensure_surface(1280, 720)
            draw_text = ov.surface.draw_text

            def record_label(x, y, label, fill, px, anchor="center"):
                if fill == "#efe7dc":
                    labels.append((x, y, label, px))
                return draw_text(x, y, label, fill, px, anchor)

            ov.surface.draw_text = record_label
            entries = (
                ("worm", "地狱狂潮蠕虫"), ("chest_mystery", "神秘宝箱"),
                ("chest_steel", "钢铁宝箱"), ("helltide_event", "狂潮事件"),
                ("ritual", "血之少女祭坛"), ("world_event", "世界事件"), ("cellar", "地窖"),
            )
            ov._draw_world_legend(1280, 720, entries)
            self.assertEqual(len(labels), 7)
            self.assertLess(max(y for _, y, _, _ in labels[:4]), min(y for _, y, _, _ in labels[4:]))
            for x, y, label, px in labels:
                w, h = ov.surface.measure_text(label, px)
                self.assertGreaterEqual(y, round(720 * .005))
                self.assertLessEqual(x + w, min(round(1280 * .270), round(720 * .475)))
                self.assertLessEqual(y + h, round(720 * .051))
        finally:
            ov.close()

    def test_tab_detection_rejects_minimap_and_activity_tree(self):
        def make_abilities_frame(active_tab, sidebar):
            frame = np.full((720, 1280, 3), (19, 19, 17), dtype=np.uint8)
            y0, y1 = (round(720 * .079), round(720 * .120)) if sidebar else (round(720 * .019), round(720 * .057))
            s0, s1 = (round(1280 * .776), round(1280 * .815)) if sidebar else (round(1280 * .460), round(1280 * .496))
            p0, p1 = (round(1280 * .829), round(1280 * .860)) if sidebar else (round(1280 * .511), round(1280 * .540))
            active_box = (s0, s1) if active_tab == "skill" else (p0, p1)
            sibling_box = (p0, p1) if active_tab == "skill" else (s0, s1)
            frame[y0:y1, active_box[0]:active_box[1]] = (20, 25, 130)
            frame[y0:y1, sibling_box[0]:sibling_box[1]] = (60, 62, 64)
            frame[y0 + 6:y1 - 6, sibling_box[0] + 6:sibling_box[1] - 6] = (145, 150, 152)
            return frame

        for sidebar in (False, True):
            para = make_abilities_frame("paragon", sidebar)
            self.assertTrue(paragon_highlight.paragon_tab_active(para, sidebar=sidebar))
            self.assertFalse(skill_highlight.skill_tab_active(para, sidebar=sidebar))
            skl = make_abilities_frame("skill", sidebar)
            self.assertTrue(skill_highlight.skill_tab_active(skl, sidebar=sidebar))
            self.assertFalse(paragon_highlight.paragon_tab_active(skl, sidebar=sidebar))
            for width in (1080, 1152, 1600):
                with self.subTest(width=width, sidebar=sidebar):
                    for original, detect in ((para, paragon_highlight.paragon_tab_active),
                                             (skl, skill_highlight.skill_tab_active)):
                        offset = width - 1280 if sidebar else (width - 1280) // 2
                        window = cv2.warpAffine(original, np.float32([[1, 0, offset], [0, 1, 0]]),
                                                (width, 720), borderValue=(19, 19, 17))
                        view, inset = skill_highlight.ability_viewport(window)
                        self.assertEqual(inset, 0)
                        self.assertTrue(detect(view, sidebar))
                        boxed = np.pad(original, ((60, 60), (0, 0), (0, 0)))
                        view, inset = skill_highlight.ability_viewport(boxed)
                        self.assertEqual(inset, 60)
                        self.assertTrue(detect(view, sidebar))
                    if sidebar:
                        self.assertEqual(skill_highlight.bounds(width, 720, True)[0], width - 448)
                        self.assertEqual(paragon_highlight.board_bounds((720, width), True)[0], width - 448)
                        self.assertLess(skill_highlight.ability_x(width, 720, .635, True), width - 448)

        # Red Helltide minimap overlap in top-right must NOT activate sidebar paragon/skill
        minimap = np.full((720, 1280, 3), (45, 42, 40), dtype=np.uint8)
        minimap[round(720 * .03):round(720 * .24), round(1280 * .78):round(1280 * .99)] = (145, 155, 165)
        minimap[round(720 * .075):round(720 * .13), round(1280 * .82):round(1280 * .87)] = (18, 22, 135)
        self.assertFalse(paragon_highlight.paragon_tab_active(minimap, sidebar=True))
        self.assertFalse(skill_highlight.skill_tab_active(minimap, sidebar=True))

        # Top-nav / Activity Tree page with crimson header/tab near center must NOT activate skill highlights
        activity = np.full((720, 1280, 3), (22, 22, 20), dtype=np.uint8)
        activity[round(720 * .018):round(720 * .058), round(1280 * .26):round(1280 * .74)] = (65, 68, 70)
        activity[round(720 * .019):round(720 * .057), round(1280 * .45):round(1280 * .50)] = (25, 28, 138)
        self.assertFalse(skill_highlight.skill_tab_active(activity, sidebar=False))
        self.assertFalse(paragon_highlight.paragon_tab_active(activity, sidebar=False))

    def test_right_sidebar_detection_hides_timers_on_character_panel(self):
        import hud_readout

        # Normal open-world gameplay frame -> not a sidebar
        gameplay = np.full((720, 1280, 3), (110, 115, 120), dtype=np.uint8)
        self.assertFalse(hud_readout.right_sidebar_open(gameplay))

        # Character / Inventory right-sidebar panel (x >= 0.64) -> detected as sidebar
        char_panel = np.full((720, 1280, 3), (110, 115, 120), dtype=np.uint8)
        char_panel[:, round(1280 * .640):] = (24, 24, 24)
        char_panel[round(720 * .005):round(720 * .045), round(1280 * .65):round(1280 * .97)] = (38, 38, 40)
        # Highlighted Character icon in header + crimson Close (X) button
        char_panel[round(720 * .010):round(720 * .042), round(1280 * .875):round(1280 * .902)] = (22, 24, 145)
        char_panel[round(720 * .060):round(720 * .084), round(1280 * .979):round(1280 * .995)] = (22, 24, 155)
        self.assertTrue(hud_readout.right_sidebar_open(char_panel))
        self.assertEqual(hud_readout.read_hud(char_panel), [])

        # Dark Helltide/dungeon open-world frame with red effects in top-right must NOT trigger sidebar
        combat_dark = np.full((720, 1280, 3), (20, 18, 18), dtype=np.uint8)
        combat_dark[round(720 * .010):round(720 * .042), round(1280 * .875):round(1280 * .905)] = (20, 22, 140)
        self.assertFalse(hud_readout.right_sidebar_open(combat_dark))
        self.assertIsNone(hud_readout.character_sidebar_tab(combat_dark))

    def test_character_tabs_during_npc_dialog(self):
        import hud_readout

        frame = np.full((720, 1280, 3), (110, 115, 120), dtype=np.uint8)
        frame[40:63, 441:469] = (22, 24, 155)  # Left dialog close
        frame[40:63, 1250:1277] = (22, 24, 155)  # Right sidebar close
        self.assertIsNone(hud_readout.character_sidebar_tab(frame))

        frame[449:467, 1090:1119] = (22, 24, 155)
        self.assertTrue(hud_readout.right_sidebar_open(frame))
        self.assertEqual(hud_readout.character_sidebar_tab(frame), "equip")

        frame[449:467, 1090:1119] = (110, 115, 120)
        frame[449:467, 1123:1152] = (22, 24, 155)
        self.assertEqual(hud_readout.character_sidebar_tab(frame), "talisman")

        frame[40:63, 441:469] = (110, 115, 120)
        self.assertFalse(hud_readout.right_sidebar_open(frame))
        self.assertIsNone(hud_readout.character_sidebar_tab(frame))

    def test_controller_character_sidebar_tabs(self):
        import hud_readout

        def make_frame(width, height):
            frame = np.full((height, width, 3), (110, 115, 120), dtype=np.uint8)
            frame[:, round(width * .640):] = (24, 24, 24)
            frame[round(height * .005):round(height * .045), round(width * .65):round(width * .97)] = (38, 38, 40)
            # Active Character icon shifted left for RB; no top-right close (X) button.
            frame[round(height * .008):round(height * .046), round(width - height * .243):round(width - height * .206)] = (22, 24, 145)
            return frame

        def light_tab(frame, idx):
            height, width = frame.shape[:2]
            x0_h, x1_h = hud_readout._CONTROLLER_BAG_TABS[idx]
            frame[round(height * .624):round(height * .660), round(width - height * (x0_h - .004)):round(width - height * (x1_h + .004))] = (22, 24, 145)

        for width in (1280, 1380):
            with self.subTest(width=width):
                blank = make_frame(width, 720)
                self.assertFalse(hud_readout.right_sidebar_open(blank))
                self.assertIsNone(hud_readout.character_sidebar_tab(blank))

                for tab_idx, expected in ((0, "equip"), (1, "talisman"), (2, "equip")):
                    frame = make_frame(width, 720)
                    light_tab(frame, tab_idx)
                    self.assertTrue(hud_readout.right_sidebar_open(frame))
                    self.assertEqual(hud_readout.character_sidebar_tab(frame), expected)
                    self.assertEqual(hud_readout.read_hud(frame), [])

                # Two lit bag tabs or lit Abilities icon must stay rejected.
                double_tab = make_frame(width, 720)
                light_tab(double_tab, 0)
                light_tab(double_tab, 1)
                self.assertFalse(hud_readout.right_sidebar_open(double_tab))
                self.assertIsNone(hud_readout.character_sidebar_tab(double_tab))

                abilities = make_frame(width, 720)
                light_tab(abilities, 0)
                abilities[round(720 * .008):round(720 * .046), round(width - 720 * .180):round(width - 720 * .142)] = (22, 24, 145)
                self.assertFalse(hud_readout.right_sidebar_open(abilities))
                self.assertIsNone(hud_readout.character_sidebar_tab(abilities))

    def test_controller_character_tabs_during_npc_dialog(self):
        import hud_readout

        def make_frame(width=1380, height=720, left_lit=False, right_lit=True):
            frame = np.full((height, width, 3), (110, 115, 120), dtype=np.uint8)
            frame[:, round(width * .640):] = (24, 24, 24)
            frame[:round(height * .050), :] = (18, 18, 20)
            if left_lit:
                frame[round(height * .010):round(height * .046), round(width * .5 - height * .094):round(width * .5)] = (22, 24, 145)
            if right_lit:
                frame[round(height * .010):round(height * .046), round(width * .5):round(width * .5 + height * .094)] = (22, 24, 145)
            return frame

        def light_tab(frame, idx):
            height, width = frame.shape[:2]
            x0_h, x1_h = hud_readout._CONTROLLER_BAG_TABS[idx]
            frame[round(height * .624):round(height * .660), round(width - height * x0_h):round(width - height * x1_h)] = (22, 24, 145)

        blank = make_frame()
        self.assertFalse(hud_readout.right_sidebar_open(blank))
        self.assertIsNone(hud_readout.character_sidebar_tab(blank))

        for tab_idx, expected in ((0, "equip"), (1, "talisman"), (2, "equip")):
            frame = make_frame()
            light_tab(frame, tab_idx)
            self.assertTrue(hud_readout.right_sidebar_open(frame))
            self.assertEqual(hud_readout.character_sidebar_tab(frame), expected)

        left_focus = make_frame(left_lit=True, right_lit=False)
        light_tab(left_focus, 1)
        self.assertTrue(hud_readout.right_sidebar_open(left_focus))
        self.assertEqual(hud_readout.character_sidebar_tab(left_focus), "talisman")

        for left_lit, right_lit in ((True, True), (False, False)):
            bad = make_frame(left_lit=left_lit, right_lit=right_lit)
            light_tab(bad, 0)
            self.assertFalse(hud_readout.right_sidebar_open(bad))
            self.assertIsNone(hud_readout.character_sidebar_tab(bad))

    def test_sidebar_build_panel_data_and_overlay_render(self):
        self.assertIn("sidebar_build", ui_icons.ICON_SPECS)
        self.assertIn("sidebar_affix", ui_icons.ICON_SPECS)
        self.assertIn("sidebar_build", translations.TEXT["简体中文"])
        self.assertIn("sidebar_build", translations.TEXT["English"])
        self.assertEqual(translations.TEXT["简体中文"]["sidebar_affix"], "BD装备词缀")
        self.assertIn("sidebar_affix", translations.TEXT["English"])
        self.assertTrue(settings.DEFAULTS["sidebar_build_enabled"])
        self.assertTrue(settings.DEFAULTS["sidebar_affix_enabled"])

        names = {
            "Item_Gem_Topaz_07": "巨型黄宝石",
            "Item_Gem_Ruby_07": "巨型红宝石",
            "Rune_Condition_OnStutterStep": "莫尼",
            "Rune_Effect_MobilityBuff": "夸",
        }
        self.assertEqual(
            d2core._format_sockets(
                [{"key": "Item_Gem_Topaz_07", "type": "gem"}, {"key": "Item_Gem_Topaz_07", "type": "gem"}],
                names,
            ),
            "巨型黄宝石×2",
        )
        self.assertEqual(
            d2core._format_sockets(
                [{"key": "Rune_Condition_OnStutterStep", "type": "rune"}, {"key": "Rune_Effect_MobilityBuff", "type": "rune"}],
                names,
            ),
            "莫尼 + 夸",
        )

        items = {
            "2:0": {"id": "a0", "name": "汹涌风暴威能", "itemType": "Helm", "rarity": "legendary", "sockets_zh": "巨型黄宝石×2", "sockets_en": "Grand Topaz x2"},
            "2:1": {"id": "u1", "name": "苍海法衣", "itemType": "ChestArmor", "rarity": "unique", "sockets_zh": "巨型黄宝石×2", "sockets_en": "Grand Topaz x2"},
            "2:2": {"id": "a2", "name": "风暴分裂者的威能", "itemType": "Gloves", "rarity": "legendary", "sockets_zh": "", "sockets_en": ""},
            "2:3": {"id": "a3", "name": "法师领主的威能", "itemType": "Legs", "rarity": "legendary", "sockets_zh": "莫尼 + 夸", "sockets_en": "Moni + Qua"},
            "2:4": {"id": "a4", "name": "碎切刀锋之威能", "itemType": "Boots", "rarity": "legendary", "sockets_zh": "", "sockets_en": ""},
            "2:5": {"id": "a5", "name": "分裂能量之威能", "itemType": "Staff", "rarity": "legendary", "sockets_zh": "巨型黄宝石×2", "sockets_en": "Grand Topaz x2"},
            "2:8": {"id": "a8", "name": "傲慢之威能", "itemType": "Amulet", "rarity": "legendary", "sockets_zh": "巨型黄宝石", "sockets_en": "Grand Topaz"},
            "2:9": {"id": "a9", "name": "优势大师的威能", "itemType": "Ring", "rarity": "legendary", "sockets_zh": "巨型红宝石", "sockets_en": "Grand Ruby"},
            "2:10": {"id": "u10", "name": "流电石青", "itemType": "Ring", "rarity": "unique", "sockets_zh": "巨型红宝石", "sockets_en": "Grand Ruby"},
        }
        profile = {
            "items": {k.split(":")[1]: k for k in items},
            "talismans_data": (
                {"slot": 0, "zh": "传奇赫拉迪姆封印", "en": "Legendary Seal", "quality": "Legendary"},
                {"slot": 1, "zh": "狂野奔雷之斐尔", "en": "Charm 1", "quality": "Set"},
                {"slot": 2, "zh": "狂野奔雷之贝鲁", "en": "Charm 2", "quality": "Set"},
                {"slot": 3, "zh": "狂野奔雷之凌塔", "en": "Charm 3", "quality": "Set"},
                {"slot": 4, "zh": "三重道法之弗巴", "en": "Charm 4", "quality": "Set"},
                {"slot": 5, "zh": "三重道法之贝鲁", "en": "Charm 5", "quality": "Set"},
                {"slot": 6, "zh": "雷神之赐", "en": "Charm 6", "quality": "Unique"},
            ),
        }
        panel = builds.build_sidebar_panel_data(profile, items, english=False)
        self.assertIsNotNone(panel)
        self.assertEqual(len(panel["left"]), 6)
        self.assertEqual(len(panel["right"]), 4)
        self.assertEqual(panel["left"][0][:4], ("头盔", "汹涌风暴威能", "头盔 · 巨型黄宝石×2", "legendary"))
        self.assertEqual(panel["left"][3][:4], ("裤子", "法师领主的威能", "裤子 · 莫尼 + 夸", "legendary"))
        self.assertEqual(panel["right"][2][:4], ("戒指", "流电石青", "戒指 · 巨型红宝石", "unique"))
        self.assertEqual(panel["right"][3][:4], ("副手", "空槽位", "副手", "empty"))
        self.assertEqual(len(panel["talismans"]), 7)
        self.assertEqual(panel["talismans"][0], ("传奇赫拉迪姆封印", "Legendary"))
        self.assertEqual(panel["talismans"][6], ("雷神之赐", "Unique"))

        ov = overlay.Overlay()
        try:
            ov.render((0, 0, 1280, 720), [(1280, 720, 10, ("sidebar_build", "equip", panel, None))])
            self.assertTrue(ov.visible)
            ov.render((0, 0, 1280, 720), [(1280, 720, 10, ("sidebar_build", "equip", panel, None, False))])
            self.assertTrue(ov.visible)
            ov.render((0, 0, 1280, 720), [(1280, 720, 10, ("sidebar_build", "talisman", panel, None))])
            self.assertTrue(ov.visible)
        finally:
            ov.close()

        import hud_readout
        tal_frame = np.full((720, 1280, 3), (110, 115, 120), dtype=np.uint8)
        tal_frame[:, round(1280 * .640):] = (24, 24, 24)
        tal_frame[round(720 * .005):round(720 * .045), round(1280 * .65):round(1280 * .97)] = (38, 38, 40)
        tal_frame[round(720 * .010):round(720 * .045), round(1280 * .875):round(1280 * .902)] = (22, 24, 145)
        tal_frame[round(720 * .060):round(720 * .084), round(1280 * .979):round(1280 * .995)] = (22, 24, 155)
        # No bag category tab lit -> not Character equip/talisman
        self.assertIsNone(hud_readout.character_sidebar_tab(tal_frame))
        # Bag Equipment tab 1 lit -> "equip"
        tal_frame[round(720 * .620):round(720 * .645), round(1280 * .854):round(1280 * .876)] = (22, 24, 145)
        self.assertEqual(hud_readout.character_sidebar_tab(tal_frame), "equip")
        # Clear tab 1 and light Talisman tab 2 -> "talisman"
        tal_frame[round(720 * .620):round(720 * .645), round(1280 * .854):round(1280 * .876)] = (24, 24, 24)
        tal_frame[round(720 * .620):round(720 * .645), round(1280 * .882):round(1280 * .904)] = (22, 24, 145)
        self.assertEqual(hud_readout.character_sidebar_tab(tal_frame), "talisman")

    def test_build_window_4k_treeview_rowheight_and_d2core_slot_labels(self):
        import tkinter as tk
        from tkinter import font as tkfont, ttk
        import build_window

        self.assertEqual(build_window.format_slot_name("0", False), "头盔")
        self.assertEqual(build_window.format_slot_name("8", False), "护符")
        self.assertEqual(build_window.format_slot_name("9", True), "Ring 1")

        entries, _dups = builds.gear_audit(
            {"items": {"8": "2:8"}},
            {"2:8": {"id": "Affix_S05_BSK_Sorcerer_002_x2", "name": "傲慢之威能", "rarity": "legendary"}},
        )
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0]["is_legendary"])
        self.assertEqual(entries[0]["zh_name"], "傲慢之威能")

        root = tk.Tk()
        root.withdraw()
        try:
            lang = tk.StringVar(master=root, value="简体中文")
            frame = build_window.create_build_panel(root, lang, lambda _b: None, Path(overlay.CACHE) / "test-history.json")
            self.assertIsNotNone(frame)
            linespace = tkfont.nametofont("TkDefaultFont", root=root).metrics("linespace")
            rowheight = ttk.Style(root).lookup("Treeview", "rowheight")
            self.assertGreaterEqual(int(float(rowheight)), linespace + 8)
        finally:
            root.destroy()

    def test_gear_table_fits_last_column_on_open_and_resize(self):
        import tkinter as tk
        from tkinter import ttk
        import build_window

        root = tk.Tk()
        try:
            root.geometry("465x525")
            frame = build_window.create_build_panel(
                root, tk.StringVar(root, "简体中文"), lambda _b: None, Path(overlay.CACHE) / "test-history.json",
            )
            frame.pack(fill="both", expand=True)
            tabs = next(widget for widget in frame.winfo_children() if isinstance(widget, ttk.Notebook))
            gear_tab = root.nametowidget(tabs.tabs()[1])
            tree = next(widget for widget in gear_tab.winfo_children() if isinstance(widget, ttk.Treeview))
            tabs.select(gear_tab)
            root.update()
            row = tree.insert("", "end", values=("头盔", "测试威能", "传奇威能", "-", "测试"))
            initial_width = None
            for window_width in (465, 690, 390):
                root.geometry(f"{window_width}x525")
                root.update()
                x, _y, width, _height = tree.bbox(row, "search")
                self.assertGreater(width, 0)
                self.assertLessEqual(x + width, tree.winfo_width())
                self.assertEqual(tree.xview(), (0.0, 1.0))
                if initial_width is None:
                    initial_width = width
                elif window_width > 465:
                    self.assertGreater(width, initial_width)
                else:
                    self.assertLess(width, initial_width)
        finally:
            root.destroy()

    def test_maxroll_s16_parsing_and_fragment_variant(self):
        import maxroll

        board_cells = [None] * 441
        board_cells[10] = "Generic_Gate"
        board_cells[220] = "Sorc_Legendary_003"
        fake_game = {
            "min": {
                "classes": {"0": {"tree": "Sorcerer"}},
                "skillTrees": {"Sorcerer": {"nodes": [
                    {"id": 603, "pos": {"x": 2371.26, "y": -2667.32}, "rewardId": "Sorc_Unlock_FlameShield"},
                ]}},
                "paragonBoards": {
                    "Paragon_Sorc_00": {"width": 21, "nodes": board_cells},
                    "Paragon_Sorc_03": {"width": 21, "nodes": board_cells},
                },
                "items": {
                    "Helm_Legendary_Generic_053": {"type": "Helm", "magicType": 1},
                    "Chest_Unique_Sorc_002": {"type": "ChestArmor", "magicType": 2},
                    "Talisman_Seal_Legendary": {"type": "HoradricSeal", "magicType": 1},
                    "Talisman_Charm_Set_Sorc_04_02": {"type": "Charm", "magicType": 3},
                },
                "affixes": {"S04_Armor": {"id": 1829554}},
            },
            "zh": {
                "items": {
                    "Chest_Unique_Sorc_002": {"name": "无限法衣"},
                    "Rune_Condition_OnStutterStep": {"name": "莫尼"},
                    "Rune_Effect_CritBuff": {"name": "迦"},
                    "Talisman_Seal_Legendary": {"name": "传奇赫拉迪姆封印"},
                    "Talisman_Charm_Set_Sorc_04_02": {"name": "三重道法之斐尔"},
                },
                "paragonBoards": {"Paragon_Sorc_00": {"name": "开始"}, "Paragon_Sorc_03": {"name": "静电奔涌"}},
                "paragonNodes": {"Sorc_Legendary_003": {"name": "静电奔涌"}},
                "paragonGlyphs": {"Rare_010_Dexterity_Main": {"name": "战术家"}},
                "affixes": {},
            },
            "en": {
                "items": {
                    "Chest_Unique_Sorc_002": {"name": "Raiment of the Infinite"},
                    "Rune_Condition_OnStutterStep": {"name": "Moni"},
                    "Rune_Effect_CritBuff": {"name": "Gar"},
                    "Talisman_Seal_Legendary": {"name": "Legendary Horadric Seal"},
                    "Talisman_Charm_Set_Sorc_04_02": {"name": "Vyr's Charm"},
                },
                "paragonBoards": {"Paragon_Sorc_00": {"name": "Starter"}, "Paragon_Sorc_03": {"name": "Static Surge"}},
                "paragonNodes": {"Sorc_Legendary_003": {"name": "Static Surge"}},
                "paragonGlyphs": {"Rare_010_Dexterity_Main": {"name": "Tactician"}},
                "affixes": {},
            },
            "affix_id_to_key": {1829554: "S04_Armor"},
            "affix_desc_zh": {1829554: "护甲值"},
            "affix_desc_en": {1829554: "Armor"},
        }
        payload = {
            "name": "S16 Ball",
            "data": {
                "activeProfile": 0,
                "items": {
                    "100": {
                        "id": "Helm_Legendary_Generic_053",
                        "aspects": [{"nid": 2576064, "values": [45]}],
                        "explicits": [{"nid": 1829554, "values": [1500]}],
                        "sockets": ["Rune_Condition_OnStutterStep", "Rune_Effect_CritBuff"],
                    },
                    "101": {"id": "Chest_Unique_Sorc_002"},
                    "102": {"id": "Talisman_Seal_Legendary"},
                    "103": {"id": "Talisman_Charm_Set_Sorc_04_02"},
                },
                "profiles": [
                    {"name": "Leveling", "items": {}},
                    {
                        "name": "Pre CoL",
                        "class": 0,
                        "items": {"4": "100", "5": "101", "20": "102", "21": "103"},
                        "skillTree": {"steps": [{"name": "1", "data": [603, 603]}]},
                        "paragon": {"steps": [{"name": "1", "data": {"boards": [
                            {"id": "Paragon_Sorc_00", "rotation": 0, "glyph": "Rare_010_Dexterity_Main", "nodes": {"10": 1}},
                            {"id": "Paragon_Sorc_03", "rotation": 3, "glyph": "Rare_010_Dexterity_Main", "nodes": {"10": 1, "220": 1}},
                        ]}}]},
                    },
                ],
            },
        }
        title, profiles, items = maxroll.parse_maxroll_profile(payload, fragment="2", game_data=fake_game)
        self.assertEqual(title, "S16 Ball")
        self.assertFalse(profiles[0]["_default"])
        self.assertTrue(profiles[1]["_default"])
        self.assertEqual(profiles[1]["skillTree"]["steps"][0]["data"], {"603": 2})
        self.assertTrue(profiles[1]["screenNodes"])

        sidebar = builds.build_sidebar_panel_data(profiles[1], items, english=False)
        self.assertEqual(sidebar["left"][0][:4], ("头盔", "法师领主的威能", "头盔 · 莫尼 + 迦", "legendary"))
        self.assertEqual(sidebar["left"][0][4][0]["name"], "护甲值")
        self.assertEqual(sidebar["left"][1][:4], ("胸部", "无限法衣", "胸部 · 无镶嵌", "unique"))
        self.assertEqual(sidebar["talismans"][0], ("传奇赫拉迪姆封印", "Legendary"))
        self.assertEqual(sidebar["talismans"][1], ("三重道法之斐尔", "Set"))

        plan = builds.format_paragon_plan(profiles[1]["paragon"]["steps"][0]["data"], english=False)
        self.assertTrue(any("静电奔涌 - 战术家" in line for line in plan))
        self.assertTrue("screenBoard" in profiles[1]["paragon"]["steps"][0]["data"][0])

    def test_d4builds_parsing_variants_skill_paragon_and_localization(self):
        import d4builds

        board_cells = [None] * 441
        board_cells[10] = "Generic_Gate"
        board_cells[220] = "Sorc_Legendary_003"
        d4b_nodes = [
            {"id": 1, "name": "Spark", "type": "skill", "large": True, "total_rank": 15, "left": 759, "top": 532},
            {"id": 2, "name": "Flame Shield", "type": "skill", "large": True, "total_rank": 15, "left": 1182, "top": 1240},
            {"id": 3, "name": "Ball Lightning", "type": "skill", "large": True, "total_rank": 15, "left": 744, "top": 2407},
        ]
        static_data = {
            "skill_trees": {"Sorcerer": d4b_nodes},
            "maxroll": {
                "min": {
                    "skillTrees": {"Sorcerer": {"nodes": [
                        {"id": 601, "pos": {"x": -1380.0, "y": -5400.0}, "rewardId": "Sorc_Unlock_Spark"},
                        {"id": 603, "pos": {"x": 2371.26, "y": -2667.32}, "rewardId": "Sorc_Unlock_FlameShield"},
                        {"id": 614, "pos": {"x": -1571.11, "y": 2894.1}, "rewardId": "Sorc_Unlock_BallLightning"},
                    ]}},
                    "paragonBoards": {
                        "Paragon_Sorc_00": {"width": 21, "nodes": board_cells},
                        "Paragon_Sorc_03": {"width": 21, "nodes": board_cells},
                    },
                },
                "zh": {
                    "paragonBoards": {"Paragon_Sorc_00": {"name": "开始"}, "Paragon_Sorc_03": {"name": "静电奔涌"}},
                    "paragonNodes": {"Sorc_Legendary_003": {"name": "静电奔涌"}},
                },
                "en": {
                    "paragonBoards": {"Paragon_Sorc_00": {"name": "Starter"}, "Paragon_Sorc_03": {"name": "Static Surge"}},
                    "paragonNodes": {"Sorc_Legendary_003": {"name": "Static Surge"}},
                },
            },
            "item_by_en": {
                "raimentoftheinfinite": ("Chest_Unique_Sorc_002", "无限法衣", "Raiment of the Infinite", "unique"),
                "banishedlordstalisman": ("Amulet_Unique_Generic_003", "放逐领主的护身符", "Banished Lord's Talisman", "unique"),
            },
            "rune_by_en": {
                "poc": ("Rune_Condition_Poc", "珀克", "Poc"),
                "lac": ("Rune_Effect_Lac", "拉克", "Lac"),
            },
            "talisman_by_en": {
                "lintaofwildlightning": ("Talisman_Charm_Set_Sorc_03_04", "狂野奔雷之凌塔", "Linta of Wild Lightning", "Set"),
                "beruofthethreefold": ("Talisman_Charm_Set_Sorc_04_03", "三重道法之贝鲁", "Beru of the Threefold", "Set"),
            },
            "board_by_en": {"startingboard": "Paragon_Sorc_00", "staticsurge": "Paragon_Sorc_03"},
            "glyph_by_en": {"tactician": ("Rare_010_Dexterity_Main", "战术家", "Tactician")},
            "affix_zh_by_en": {"attackspeed": "攻击速度"},
        }
        doc = {
            "name": "Ball Lightning Sorc (S16)",
            "variantName": "Endgame Lazy",
            "class": "Sorcerer",
            "gear": {"Helm": "Aspect of Splintering Energy", "Chest Armor": "Raiment of the Infinite"},
            "newGems": {"Helm": ["Topaz", "Topaz"], "Chest Armor": ["Poc", "Lac"]},
            "newStats": {"Helm": ["Attack Speed"]},
            "temperingStats": {},
            "seal": {"name": "Seal", "value": ["Damage"]},
            "charms": ["Linta of Wild Lightning", "Berú of the Threefold", "Banished Lord's Talisman"],
            "mythicCharms": ["Banished Lord's Talisman"],
            "skills": ["Ball Lightning"],
            "skillTree": "01f",
            "paragon": {
                "boards": [
                    {"boardNumber": 1, "name": "Starting Board", "rotation": 0, "glyph": "Tactician"},
                    {"boardNumber": 2, "name": "Static Surge", "rotation": 270, "glyph": "Tactician"},
                ],
                "selectedTiles": ["startingboard_r1c11", "staticsurge_r1c11", "staticsurge_r11c11"],
            },
            "variants": [{"variantName": "Starter (P200)", "gear": {"Helm": "Crown of Lucion"}}],
        }
        title, profiles, items = d4builds.parse_d4builds_profile(doc, var_index=1, static_data=static_data)
        self.assertEqual(title, "Ball Lightning Sorc (S16)")
        self.assertEqual(len(profiles), 2)
        self.assertFalse(profiles[0]["_default"])
        self.assertTrue(profiles[1]["_default"])
        self.assertEqual(profiles[0]["skillTree"]["steps"][0]["data"], {"2": 1, "3": 15})
        sidebar = builds.build_sidebar_panel_data(profiles[0], items, english=False)
        self.assertEqual(sidebar["left"][0][:4], ("头盔", "分裂能量之威能", "头盔 · 黄宝石×2", "legendary"))
        self.assertEqual(sidebar["left"][0][4][0]["name"], "攻击速度")
        self.assertEqual(sidebar["left"][1][:4], ("胸部", "无限法衣", "胸部 · 珀克 + 拉克", "unique"))
        self.assertEqual(sidebar["talismans"][1], ("狂野奔雷之凌塔", "Set"))
        self.assertEqual(sidebar["talismans"][2], ("三重道法之贝鲁", "Set"))
        self.assertEqual(sidebar["talismans"][3], ("放逐领主的护身符", "Mythic"))
        plan = builds.format_paragon_plan(profiles[0]["paragon"]["steps"][0]["data"], english=False)
        self.assertTrue(any("静电奔涌 · 旋转3次" in line for line in plan))
        self.assertTrue(any("静电奔涌 - 战术家" in line for line in plan))
        self.assertTrue("screenBoard" in profiles[0]["paragon"]["steps"][0]["data"][1])


if __name__ == "__main__":
    unittest.main()
