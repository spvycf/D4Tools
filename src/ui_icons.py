"""Generate crisp supersampled legend icons for the control window."""
import base64
import tkinter as tk

import cv2
import numpy as np


def _hex_bgra(color, alpha=255):
    value = int(color[1:], 16)
    return (value & 255, (value >> 8) & 255, (value >> 16) & 255, alpha)


def _render_icon(draw_fn, size=24, base=16, scale=6):
    hi = base * scale
    canvas = np.zeros((hi, hi, 4), dtype=np.uint8)
    draw_fn(canvas, hi, scale)
    return cv2.resize(canvas, (size, size), interpolation=cv2.INTER_AREA)


def _draw_ring(img, s, k, dark, bright, dot=None):
    c = s // 2
    cv2.circle(img, (c, c), round(5.5 * k), _hex_bgra(dark), round(2.4 * k), cv2.LINE_AA)
    cv2.circle(img, (c, c), round(5.2 * k), _hex_bgra(bright), round(1.3 * k), cv2.LINE_AA)
    if dot:
        cv2.circle(img, (c, c), round(1.4 * k), _hex_bgra(dot), -1, cv2.LINE_AA)


def _draw_diamond(img, s, k, dark, bright, dot=None):
    c = s // 2
    r = round(5.6 * k)
    pts = np.array([[c, c - r], [c + r, c], [c, c + r], [c - r, c]], dtype=np.int32)
    cv2.polylines(img, [pts], True, _hex_bgra(dark), round(2.4 * k), cv2.LINE_AA)
    cv2.polylines(img, [pts], True, _hex_bgra(bright), round(1.3 * k), cv2.LINE_AA)
    if dot:
        cv2.circle(img, (c, c), round(1.4 * k), _hex_bgra(dot), -1, cv2.LINE_AA)


def _draw_square(img, s, k, dark, bright, dot=None):
    c = s // 2
    r = round(4.8 * k)
    cv2.rectangle(img, (c - r, c - r), (c + r, c + r), _hex_bgra(dark), round(2.4 * k), cv2.LINE_AA)
    cv2.rectangle(img, (c - r, c - r), (c + r, c + r), _hex_bgra(bright), round(1.3 * k), cv2.LINE_AA)
    if dot:
        cv2.circle(img, (c, c), round(1.3 * k), _hex_bgra(dot), -1, cv2.LINE_AA)


def _draw_triangle(img, s, k, dark, bright):
    c = s // 2
    pts = np.array(
        [[c, round(2.2 * k)], [round(13.5 * k), round(13.2 * k)], [round(2.5 * k), round(13.2 * k)]],
        dtype=np.int32,
    )
    cv2.polylines(img, [pts], True, _hex_bgra(dark), round(2.4 * k), cv2.LINE_AA)
    cv2.polylines(img, [pts], True, _hex_bgra(bright), round(1.3 * k), cv2.LINE_AA)


def _draw_hud(img, _s, k):
    cv2.rectangle(img, (1 * k, 2 * k), (15 * k, 14 * k), _hex_bgra("#251d1b"), -1)
    cv2.rectangle(img, (1 * k, 2 * k), (15 * k, 14 * k), _hex_bgra("#6e5c4b"), round(0.8 * k))
    cv2.rectangle(img, (3 * k, 4 * k), (13 * k, 6 * k), _hex_bgra("#ff7a70"), -1)
    cv2.rectangle(img, (3 * k, 7 * k), (11 * k, 9 * k), _hex_bgra("#7cc6ff"), -1)
    cv2.rectangle(img, (3 * k, 10 * k), (12 * k, 12 * k), _hex_bgra("#eac079"), -1)


def _draw_timers(img, _s, k):
    cv2.rectangle(img, (1 * k, 3 * k), (15 * k, 13 * k), _hex_bgra("#141010"), -1)
    cv2.rectangle(img, (1 * k, 3 * k), (15 * k, 13 * k), _hex_bgra("#7d5533"), round(1.0 * k))
    cv2.circle(img, (5 * k, 8 * k), round(1.5 * k), _hex_bgra("#ff846b"), -1, cv2.LINE_AA)
    cv2.circle(img, (8 * k, 8 * k), round(1.5 * k), _hex_bgra("#ffcf66"), -1, cv2.LINE_AA)
    cv2.circle(img, (11 * k, 8 * k), round(1.5 * k), _hex_bgra("#7be3ff"), -1, cv2.LINE_AA)


def _draw_timer_badge(img, _s, k, color):
    cv2.rectangle(img, (2 * k, 4 * k), (14 * k, 12 * k), _hex_bgra("#141010"), -1)
    cv2.rectangle(img, (2 * k, 4 * k), (14 * k, 12 * k), _hex_bgra("#7d5533"), round(1.0 * k))
    cv2.rectangle(img, (4 * k, 7 * k), (12 * k, 9 * k), _hex_bgra(color), -1)


def _draw_builds(img, _s, k):
    cv2.rectangle(img, (2 * k, 2 * k), (10 * k, 10 * k), _hex_bgra("#33250a"), round(2.0 * k))
    cv2.rectangle(img, (2 * k, 2 * k), (10 * k, 10 * k), _hex_bgra("#ffca65"), round(1.2 * k))
    cv2.rectangle(img, (6 * k, 6 * k), (14 * k, 14 * k), _hex_bgra("#0b2a33"), round(2.0 * k))
    cv2.rectangle(img, (6 * k, 6 * k), (14 * k, 14 * k), _hex_bgra("#65e5ff"), round(1.2 * k))


def _draw_runes(img, s, k):
    c = s // 2
    pts = np.array([[c, 2 * k], [13 * k, c], [c, 14 * k], [3 * k, c]], dtype=np.int32)
    cv2.fillPoly(img, [pts], _hex_bgra("#2e1a18"))
    cv2.polylines(img, [pts], True, _hex_bgra("#c79256"), round(1.1 * k), cv2.LINE_AA)
    cv2.line(img, (c, 4 * k), (c, 12 * k), _hex_bgra("#ff9c66"), round(1.2 * k), cv2.LINE_AA)
    cv2.line(img, (c, 6 * k), (10 * k, 8 * k), _hex_bgra("#ff9c66"), round(1.1 * k), cv2.LINE_AA)


def _draw_bag_grid(img, _s, k):
    cv2.rectangle(img, (2 * k, 2 * k), (14 * k, 14 * k), _hex_bgra("#1d1a18"), -1)
    cv2.rectangle(img, (2 * k, 2 * k), (7 * k, 7 * k), _hex_bgra("#76e86b"), -1)
    cv2.rectangle(img, (9 * k, 2 * k), (14 * k, 7 * k), _hex_bgra("#3d3835"), -1)
    cv2.rectangle(img, (2 * k, 9 * k), (7 * k, 14 * k), _hex_bgra("#3d3835"), -1)
    cv2.rectangle(img, (9 * k, 9 * k), (14 * k, 14 * k), _hex_bgra("#ffd24d"), -1)


def _draw_sidebar_build(img, s, k):
    cv2.rectangle(img, (2 * k, 2 * k), (14 * k, 14 * k), _hex_bgra("#1d1a18"), -1)
    cv2.rectangle(img, (3 * k, 3 * k), (7 * k, 5 * k), _hex_bgra("#ffb347"), -1)
    cv2.rectangle(img, (9 * k, 3 * k), (13 * k, 5 * k), _hex_bgra("#ffd266"), -1)
    c = s // 2
    cv2.circle(img, (c, 10 * k), 3 * k, _hex_bgra("#48e660"), max(1, round(0.8 * k)), cv2.LINE_AA)
    cv2.circle(img, (c, 10 * k), max(1, round(1.1 * k)), _hex_bgra("#ff9438"), -1)


def _draw_sidebar_affix(img, _s, k):
    cv2.rectangle(img, (2 * k, 2 * k), (14 * k, 14 * k), _hex_bgra("#1d1a18"), -1)
    cv2.rectangle(img, (3 * k, 3 * k), (13 * k, 5 * k), _hex_bgra("#ff8c2b"), -1)
    cv2.line(img, (4 * k, 8 * k), (12 * k, 8 * k), _hex_bgra("#d8cfc4"), max(1, round(1.1 * k)), cv2.LINE_AA)
    cv2.line(img, (4 * k, 11 * k), (10 * k, 11 * k), _hex_bgra("#ffd266"), max(1, round(1.1 * k)), cv2.LINE_AA)


def _draw_gear_compare(img, _s, k):
    cv2.rectangle(img, (1 * k, 3 * k), (7 * k, 13 * k), _hex_bgra("#1d1a18"), -1)
    cv2.rectangle(img, (1 * k, 3 * k), (7 * k, 13 * k), _hex_bgra("#76e86b"), round(1.0 * k))
    cv2.rectangle(img, (9 * k, 3 * k), (15 * k, 13 * k), _hex_bgra("#1d1a18"), -1)
    cv2.rectangle(img, (9 * k, 3 * k), (15 * k, 13 * k), _hex_bgra("#ffd266"), round(1.0 * k))
    cv2.line(img, (7 * k, 8 * k), (9 * k, 8 * k), _hex_bgra("#f0a24a"), max(1, round(1.1 * k)), cv2.LINE_AA)


ICON_SPECS = {
    "worm": lambda i, s, k: _draw_ring(i, s, k, "#220b26", "#ef76ff", "#fff4ff"),
    "chest_mystery": lambda i, s, k: _draw_diamond(i, s, k, "#332005", "#ffd24d", "#fff7cc"),
    "chest_steel": lambda i, s, k: _draw_square(i, s, k, "#2b1203", "#ff8c38", "#ffe0c2"),
    "helltide_event": lambda i, s, k: _draw_triangle(i, s, k, "#072430", "#54d6ff"),
    "ritual": lambda i, s, k: _draw_diamond(i, s, k, "#2e060a", "#ff4d5a", "#ffd6d9"),
    "world_event": lambda i, s, k: _draw_ring(i, s, k, "#102330", "#7cb8ff"),
    "cellar": lambda i, s, k: _draw_square(i, s, k, "#0b261d", "#5ce0a8"),
    "hud": _draw_hud,
    "timers": _draw_timers,
    "timer_helltide": lambda i, s, k: _draw_timer_badge(i, s, k, "#ff846b"),
    "timer_boss": lambda i, s, k: _draw_timer_badge(i, s, k, "#ffcf66"),
    "timer_legion": lambda i, s, k: _draw_timer_badge(i, s, k, "#7be3ff"),
    "builds": _draw_builds,
    "runes": _draw_runes,
    "bag_grid": _draw_bag_grid,
    "sidebar_build": _draw_sidebar_build,
    "sidebar_affix": _draw_sidebar_affix,
    "gear_compare": _draw_gear_compare,
}


def build_legend_icons(master, size=24):
    """Build and return a mapping of feature key -> tk.PhotoImage."""
    icons = {}
    for key, draw_fn in ICON_SPECS.items():
        rgba = _render_icon(draw_fn, size=size)
        ok, buf = cv2.imencode(".png", rgba)
        if not ok:
            continue
        encoded = base64.b64encode(buf.tobytes()).decode("ascii")
        icons[key] = tk.PhotoImage(master=master, data=encoded)
    return icons
