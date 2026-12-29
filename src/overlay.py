"""Windows desktop overlay for Helltides.com Hellwyrm spawn locations."""
import argparse
from contextlib import ExitStack, closing
import ctypes as ct
from ctypes import wintypes as wt
import logging
import math
import os
from pathlib import Path
import queue
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import font as tkfont, messagebox, ttk
import webbrowser

import cv2
import numpy as np

from bag_grid import RuneIconScanner
from icon_catalog import ensure_rune_templates, load_watched_runes
from build_window import create_build_panel
from diagnostics import sample_diagnostics, show_diagnostics
from event_timers import EventTimerStore
from helltides_data import CACHE, load_maps, read_image, stream_map_updates
from hotkeys import (
    DEFAULT_BINDINGS,
    HotkeyService,
    first_hotkey_conflict,
    format_hotkey_label,
    hotkey_from_tk_event,
    normalize_hotkey,
    resolve_hotkey_conflicts,
)
from gear_compare_live import GearCompareScanner
from hud_readout import HudSmoother, character_sidebar_tab, read_hud, right_sidebar_open
from minimap import MinimapTracker, minimap_bounds, terrain_patch
from skill_highlight import SkillTracking, ability_viewport, ability_x, skill_tab_active, target_markers
from paragon_highlight import ParagonTracking, paragon_tab_active
from settings import (
    CAPTURE_SCHEME_AUTO,
    CAPTURE_SCHEMES,
    load_settings,
    save_settings,
)
from tooltip_box import TooltipBoxTracker
from tray_icon import TrayIcon
from tracker import MapTracker
from translations import COPYRIGHT, REPOSITORY, TEXT
from res_scale import overlay_px, ui_dpi_scale
from ui_icons import build_legend_icons
from updates import check_latest_release
from win_overlay import LayeredCanvas, ScreenCapture
from world_data import REGION_SCALE
from world_legend import WORLD_MAP_HEADER_BOTTOM, world_legend_layout_for

VERSION = "0.7.10"
RENDER_INTERVAL = 1 / 60
RECOGNIZE_INTERVAL = 1 / 30
HELPERS_INTERVAL = 1 / 20
IDLE_WAIT_SECONDS = 0.15
OPENCV_THREAD_LIMIT = 2
NORMAL_PRIORITY_CLASS = 0x00000020
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
WORLD_DETAIL_MIN_ZOOM = 0.38
HELLTIDE_MARKER_KINDS = {"worm", "chest_mystery", "chest_steel", "helltide_event", "ritual"}
SIDEBAR_PILL_TEXT_WIDTH_FRAC = 0.12
SIDEBAR_POWER_SIZE_RATIO = 0.82
SIDEBAR_POWER_MIN_SIZE = 7
SIDEBAR_GEM_SIZE_RATIO = 0.86
SIDEBAR_GEM_MIN_SIZE = 7
SIDEBAR_EMPTY_GEM_LABELS = frozenset({"无镶嵌", "No gem"})
CLOSE_ACTION_MINIMIZE = "minimize"
CLOSE_ACTION_QUIT = "quit"
CLOSE_DIALOG_WRAP = 320
CLOSE_DIALOG_PAD = 16
CLOSE_DIALOG_GAP = 14
CLOSE_DIALOG_BUTTON_GAP = 8
CLOSE_DIALOG_OFFSET_X = 40
CLOSE_DIALOG_OFFSET_Y = 60
WINDOW_STATE_MINIMIZED = "iconic"
SIDEBAR_AFFIX_SIZE_RATIO = 0.72
SIDEBAR_AFFIX_MIN_SIZE = 6
SIDEBAR_AFFIX_LINE_RATIO = 1.12
SIDEBAR_AFFIX_GAP = 1
SIDEBAR_AFFIX_COLOR = "#d8cfc4"
SIDEBAR_MASTERWORK_COLOR = "#ffd266"
SIDEBAR_TEMPER_MARK_COLOR = "#c4b49a"
SIDEBAR_TEMPER_MARK_RATIO = 0.70
SIDEBAR_TEMPER_MARK_GAP = 3
SIDEBAR_TEMPER_TOP_RATIO = 0.28
SIDEBAR_TEMPER_BASE_RATIO = 0.22
SIDEBAR_TEMPER_STEM_RATIO = 0.28
SIDEBAR_TEMPER_BASE_INSET = 0.12
SIDEBAR_MARK_MIN_PX = 1
SIDEBAR_TEXT_SHADOW = "#0f0b0a"
SIDEBAR_TOOLTIP_PAD = 6
SIDEBAR_LEFT_SLOT_Y = (.113, .201, .283, .372, .459, .557)
SIDEBAR_RIGHT_SLOT_Y = (.206, .292, .379, .557)
SIDEBAR_EXTRA_SLOT_Y = (.440, .486)
SIDEBAR_LEFT_X_FRAC = .360
SIDEBAR_RIGHT_X_FRAC = .088
SIDEBAR_EXTRA_X_FRAC = .018

USER32 = ct.WinDLL("user32", use_last_error=True)
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True)
WINMM = ct.WinDLL("winmm")


def bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype, function.argtypes = result, arguments
    return function


foreground = bind(USER32, "GetForegroundWindow", wt.HWND)
get_cursor_pos = bind(USER32, "GetCursorPos", wt.BOOL, ct.POINTER(wt.POINT))
window_pid = bind(USER32, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ct.POINTER(wt.DWORD))
client_rect = bind(USER32, "GetClientRect", wt.BOOL, wt.HWND, ct.POINTER(wt.RECT))
client_screen = bind(USER32, "ClientToScreen", wt.BOOL, wt.HWND, ct.POINTER(wt.POINT))
open_process = bind(KERNEL32, "OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
close_handle = bind(KERNEL32, "CloseHandle", wt.BOOL, wt.HANDLE)
process_path = bind(KERNEL32, "QueryFullProcessImageNameW", wt.BOOL, wt.HANDLE, wt.DWORD,
                    wt.LPWSTR, ct.POINTER(wt.DWORD))
set_dpi = bind(USER32, "SetProcessDpiAwarenessContext", wt.BOOL, wt.HANDLE)
window_dpi = bind(USER32, "GetDpiForWindow", wt.UINT, wt.HWND)
begin_timer_period = bind(WINMM, "timeBeginPeriod", wt.UINT, wt.UINT)
end_timer_period = bind(WINMM, "timeEndPeriod", wt.UINT, wt.UINT)
current_process = bind(KERNEL32, "GetCurrentProcess", wt.HANDLE)
set_priority_class = bind(KERNEL32, "SetPriorityClass", wt.BOOL, wt.HANDLE, wt.DWORD)


def window_process(window):
    """Return the executable basename and any Win32 lookup error."""
    if not window:
        return None, None
    ct.set_last_error(0)
    pid = wt.DWORD()
    if not window_pid(window, ct.byref(pid)):
        return None, ct.get_last_error()
    process = open_process(0x1000, False, pid.value)
    if not process:
        return None, ct.get_last_error()
    try:
        buffer = ct.create_unicode_buffer(32768)
        length = wt.DWORD(len(buffer))
        if process_path(process, 0, buffer, ct.byref(length)):
            return Path(buffer.value).name, None
        return None, ct.get_last_error()
    finally:
        close_handle(process)


def is_game_process(name):
    name = (name or "").casefold()
    return name.endswith(".exe") and "diablo" in name


def client_bounds(window):
    rect, origin = wt.RECT(), wt.POINT()
    if not client_rect(window, ct.byref(rect)) or not client_screen(window, ct.byref(origin)):
        return None
    if rect.right < 640 or rect.bottom < 360:
        return None
    return origin.x, origin.y, rect.right, rect.bottom


def world_marker_radius(locks, height):
    # Use the median scale so adjacent regions keep the same marker size.
    scale = float(np.median([lock.matrix[0, 0] for lock in locks.values()]))
    radius = 8 + 1.4 * math.log2(scale / .35)
    return overlay_px(height, max(6, min(12, radius)) / 1.5, floor=4)


def timer_marker(width, height):
    x0, _y0, x1, y1 = minimap_bounds(width, height)
    scale = height / 720
    size = overlay_px(height, 8.5, floor=8)
    return x0, y1 + max(1, round(2 * scale)), size, ("timers", x1 - x0)


def overlay_capture_needed(overlay_visible, diagnose):
    """Keep capturing while the overlay is shown, or while diagnostics still need a frame."""
    if diagnose:
        return True
    return overlay_visible is None or overlay_visible.is_set()


def capture_mode_text(strings, mode, latency_ms=None):
    """Format the current capture backend and its per-frame latency for the control window."""
    key = {"dxgi": "capture_mode_dxgi", "gdi": "capture_mode_gdi"}.get(mode, "capture_mode_unknown")
    separator = "：" if strings["capture_mode"] == "采集模式" else ": "
    text = f"{strings['capture_mode']}{separator}{strings[key]}"
    if latency_ms is not None:
        text = f"{text} · {strings['capture_latency']} {latency_ms:.0f} ms"
    return text


def capture_scheme_label(strings, scheme):
    """Return the localized name of a capture scheme."""
    key = scheme if scheme in CAPTURE_SCHEMES else CAPTURE_SCHEME_AUTO
    return strings[f"capture_scheme_{key}"]


def capture_scheme_hint(strings, scheme):
    """Return the short description of a capture scheme."""
    key = scheme if scheme in CAPTURE_SCHEMES else CAPTURE_SCHEME_AUTO
    return strings[f"capture_scheme_{key}_hint"]


def capture_scheme_from_label(strings, label):
    """Map a combobox label back to a capture scheme key."""
    for scheme in CAPTURE_SCHEMES:
        if strings[f"capture_scheme_{scheme}"] == label:
            return scheme
    return CAPTURE_SCHEME_AUTO


def capture_fallback_text(strings, fallback_key):
    """Return the fallback warning for a failed capture scheme."""
    if not fallback_key:
        return ""
    return strings.get(f"capture_fallback_{fallback_key}", "")


def publish_capture_mode(diagnostic_state, capture):
    """Share the last used capture mode with the UI thread."""
    if diagnostic_state is None:
        return
    diagnostic_state["capture_mode"] = capture.active_mode or capture.backend
    diagnostic_state["capture_fallback"] = capture.fallback_key


def apply_process_priority(lower):
    """Drop D4Tools below the game while recognition is active; restore otherwise."""
    priority = BELOW_NORMAL_PRIORITY_CLASS if lower else NORMAL_PRIORITY_CLASS
    if set_priority_class(current_process(), priority):
        logging.info(
            "[D4Tools][Priority] 进程优先级更新 lowered=%s priority=0x%08x",
            lower, priority,
        )
        return True
    logging.warning(
        "[D4Tools][Priority] 进程优先级更新失败 lowered=%s err=%s 优先级未改",
        lower, ct.get_last_error(),
    )
    return False


def cursor_client_pos(left, top, width, height):
    pt = wt.POINT()
    if not get_cursor_pos(ct.byref(pt)):
        return None
    cx, cy = pt.x - left, pt.y - top
    if 0 <= cx < width and 0 <= cy < height:
        return cx, cy
    return None


def work(
    publish,
    stopping,
    selected_build,
    map_enabled,
    hud_enabled,
    timers_enabled,
    selected_build_aspects=lambda: None,
    english_enabled=lambda: False,
    bag_grid_enabled=None,
    sidebar_build_enabled=None,
    gear_compare_enabled=None,
    diagnostic_state=None,
    overlay_visible=None,
    capture_scheme=lambda: CAPTURE_SCHEME_AUTO,
):
    publish(None, None, [], "loading")
    map_updates = queue.SimpleQueue()
    threading.Thread(
        target=stream_map_updates, args=(map_updates.put, stopping),
        name="d4tools-map-data", daemon=True,
    ).start()
    tracker = minimap = None
    count = 0
    previous_window = previous_bounds = None
    game = world_visible = False
    capture_paused = False
    priority_lowered = False
    process_name = process_error = None
    retry_process_at = 0.0
    next_diagnostic_sample = 0.0
    last_build = None
    skill_tracking = SkillTracking()
    build_sidebar = False
    last_skill_tab = float("-inf")
    paragon_layout = None
    tracking_maps = False
    tooltip_box = TooltipBoxTracker()
    gear_compare_scanner = GearCompareScanner(asset_path("ocr"))
    hud_smoother = HudSmoother()
    rune_icons = RuneIconScanner()
    rune_icon_templates = {"ready": None}
    watched_runes = {"keys": frozenset(), "at": float("-inf")}

    def load_rune_icons():
        try:
            rune_icon_templates["ready"] = ensure_rune_templates()
        except Exception:
            logging.exception("Rune icon templates unavailable")
            rune_icon_templates["ready"] = []

    threading.Thread(target=load_rune_icons, name="d4tools-rune-icons", daemon=True).start()
    last_sidebar_tab = None
    sidebar_tab_streak = 0
    gray_slots = [None, None]
    gray_active = 0
    capture_latency = {"ema": None, "mode": None}

    def record_capture_latency(grab_ms):
        if diagnostic_state is None:
            return
        mode = capture.active_mode or capture.backend
        if capture_latency["ema"] is None or capture_latency["mode"] != mode:
            capture_latency["ema"] = grab_ms
        else:
            capture_latency["ema"] = capture_latency["ema"] * 0.8 + grab_ms * 0.2
        capture_latency["mode"] = mode
        diagnostic_state["capture_latency_ms"] = capture_latency["ema"]

    with (closing(skill_tracking), closing(ParagonTracking()) as paragon_tracking,
          ExitStack() as map_trackers, ScreenCapture(capture_scheme()) as capture):
        publish_capture_mode(diagnostic_state, capture)
        while not stopping.is_set():
            started = time.monotonic()
            wanted_scheme = capture_scheme()
            if wanted_scheme != capture.scheme:
                capture.apply_scheme(wanted_scheme)
            publish_capture_mode(diagnostic_state, capture)
            try:
                maps = map_updates.get_nowait()
            except queue.Empty:
                pass
            else:
                try:
                    with ExitStack() as prepared:
                        new_tracker = prepared.enter_context(closing(MapTracker(maps)))
                        new_minimap = prepared.enter_context(closing(MinimapTracker(maps)))
                        if not new_tracker.regions:
                            raise ValueError("Map snapshot has no usable terrain features")
                        new_count = sum(
                            sum(kind == "worm" for kind in entry[3]) if len(entry) > 3 else len(entry[2])
                            for entry in maps
                        )
                        map_trackers.close()
                        map_trackers.enter_context(prepared.pop_all())
                        tracker, minimap, count = new_tracker, new_minimap, new_count
                        world_visible = False
                except Exception:
                    logging.exception("Could not initialize map tracking; keeping other overlays active")
            window = foreground()
            changed_window = window != previous_window
            if changed_window or (process_error is not None and started >= retry_process_at):
                process_name, process_error = window_process(window)
                game = is_game_process(process_name)
                previous_window = window
                retry_process_at = started + 1
            bounds = client_bounds(window) if game else None
            diagnose = bool(diagnostic_state and diagnostic_state["open"])
            if diagnose and (changed_window or started >= next_diagnostic_sample):
                next_diagnostic_sample = started + .3
                diagnostic_state["foreground"] = (game, process_error)
                if process_error is not None:
                    diagnostic_state["errors"]["process_lookup_win32"] = process_error
                diagnostic_state["maps"] = len(tracker.regions) if tracker is not None else 0
                if game:
                    diagnostic_state["game"] = (process_name, bounds[2:] if bounds else None, window_dpi(window))
                    if not bounds:
                        diagnostic_state["capture"] = ("not_checked", None)
                        diagnostic_state["tabs"] = None
                    sample = bool(bounds)
                else:
                    sample = False
            else:
                sample = False
            if changed_window or bounds != previous_bounds:
                if tracker is not None:
                    tracker.reset()
                    minimap.reset()
                world_visible = False
                skill_tracking.reset()
                last_skill_tab = float("-inf")
                paragon_tracking.reset()
                tooltip_box.reset()
                gear_compare_scanner.reset()
                hud_smoother.reset()
                rune_icons.reset()
                last_sidebar_tab = None
                sidebar_tab_streak = 0
                previous_bounds = bounds
            enabled = map_enabled.is_set() and tracker is not None
            bag_on = bool(bag_grid_enabled and bag_grid_enabled.is_set())
            sidebar_build_on = bool(sidebar_build_enabled is None or sidebar_build_enabled.is_set())
            gear_compare_on = bool(gear_compare_enabled and gear_compare_enabled.is_set())
            if enabled != tracking_maps:
                if tracker is not None:
                    tracker.reset()
                    minimap.reset()
                world_visible = False
                tracking_maps = enabled
            build = selected_build()
            build_info_now = selected_build_aspects()
            capture_needed = overlay_capture_needed(overlay_visible, diagnose)
            want_low_priority = bool(game and capture_needed)
            if want_low_priority != priority_lowered and apply_process_priority(want_low_priority):
                priority_lowered = want_low_priority
            if not capture_needed:
                if not capture_paused:
                    logging.info("[D4Tools][Capture] 识别截屏跳过 overlayVisible=False")
                    capture_paused = True
                publish(None, None, [], "hidden", count)
                stopping.wait(IDLE_WAIT_SECONDS)
                continue
            if capture_paused:
                logging.info("[D4Tools][Capture] 识别截屏恢复 overlayVisible=True")
                capture_paused = False
            if (
                not diagnose and not enabled and not build and not build_info_now and not hud_enabled.is_set()
                and not timers_enabled.is_set() and not bag_on and not gear_compare_on
            ):
                publish(None, None, [], "worms_disabled", count)
                stopping.wait(IDLE_WAIT_SECONDS)
                continue
            if not bounds:
                publish(None, None, [], "waiting", count)
                stopping.wait(IDLE_WAIT_SECONDS)
                continue
            left, top, width, height = bounds
            grab_started = time.perf_counter()
            pixels = capture.grab(left, top, width, height)
            record_capture_latency((time.perf_counter() - grab_started) * 1000.0)
            publish_capture_mode(diagnostic_state, capture)
            if sample:
                sample_diagnostics(diagnostic_state, pixels, capture.last_error)
            if pixels is None:
                publish(window, None, [], "waiting", count)
                stopping.wait(IDLE_WAIT_SECONDS)
                continue

            def gray_frame():
                nonlocal gray_active
                gray_active ^= 1
                slot = gray_slots[gray_active]
                if slot is None or slot.shape != pixels.shape[:2]:
                    slot = np.empty(pixels.shape[:2], dtype=np.uint8)
                    gray_slots[gray_active] = slot
                cv2.cvtColor(pixels, cv2.COLOR_BGRA2GRAY, dst=slot)
                return slot

            if build is not last_build:
                skill_tracking.reset()
                last_skill_tab = float("-inf")
                paragon_tracking.reset()
                last_build = build
            nodes, ranks, boards, *extra = build if build else ((), {}, (), ())
            board_plan = extra[0] if extra else ()
            view, inset = ability_viewport(pixels) if build else (pixels, 0)
            view_h = view.shape[0]
            view_bounds = (left, top + inset, width, view_h)
            paragon_side = bool((boards or board_plan) and paragon_tab_active(view, sidebar=True))
            paragon_open = paragon_side or bool((boards or board_plan) and paragon_tab_active(view))
            if paragon_open:
                if paragon_layout != paragon_side:
                    skill_tracking.reset()
                    last_skill_tab = float("-inf")
                    paragon_tracking.reset()
                paragon_layout = paragon_side
                if boards:
                    full = gray_frame()[inset:inset + view_h]
                    board_view = cv2.resize(full, (round(width * 360 / view_h), 360),
                                            interpolation=cv2.INTER_AREA)
                    sx, sy = width / board_view.shape[1], view_h / board_view.shape[0]
                    markers = [(x*sx, y*sy, radius*min(sx, sy), "paragon")
                               for x, y, radius in paragon_tracking.update(board_view, boards, started, paragon_side)]
                else:
                    markers = []
                node_count = len(markers)
                if board_plan:
                    if paragon_side:
                        px = ability_x(width, view_h, .635, True)
                        py = round(view_h * .012)
                        psize = overlay_px(view_h, 9.5, floor=9)
                    else:
                        px = round(width * .988)
                        py = round(view_h * .145)
                        psize = overlay_px(view_h, 11.5, floor=11)
                    markers.append((px, py, psize, ("paragon_plan", tuple(board_plan))))
                publish(window, view_bounds, markers, "paragon_targets", node_count)
                stopping.wait(max(0, RECOGNIZE_INTERVAL - (time.monotonic() - started)))
                continue
            if paragon_layout is not None:
                paragon_tracking.reset()
                paragon_layout = None
            sidebar = bool(ranks and skill_tab_active(view, sidebar=True))
            skill_open = bool(ranks and (sidebar or skill_tab_active(view, sidebar=False)))
            if skill_open:
                last_skill_tab = started
            elif ranks and started - last_skill_tab < .25 and skill_tracking.transform:
                skill_open, sidebar = True, build_sidebar
            if not skill_open or sidebar != build_sidebar:
                skill_tracking.reset()
            build_sidebar = sidebar
            if skill_open:
                full = gray_frame()[inset:inset + view_h]
                tree = cv2.resize(full, (round(width * 720 / view_h), 720), interpolation=cv2.INTER_AREA)
                build_transform = skill_tracking.update(tree, nodes, sidebar, started)
                if build_transform:
                    markers = target_markers(tree, nodes, ranks, build_transform,
                                             width/tree.shape[1], view_h/tree.shape[0], sidebar)
                    publish(window, view_bounds, markers, "skill_targets", len(markers))
                else:
                    publish(window, view_bounds, [], "skill_targets", 0)
                stopping.wait(max(0, RECOGNIZE_INTERVAL - (time.monotonic() - started)))
                continue

            def collect_screen_helpers(hud_active, sidebar_open=False, minimap_matched=False, gray=None):
                extra_marks = []
                active_box = None
                english = english_enabled()
                cursor_xy = cursor_client_pos(left, top, width, height)
                if sidebar_open:
                    active_box = tooltip_box.update(
                        pixels, cursor_xy, started,
                    )
                if bag_on:
                    bag_gray = gray if gray is not None else gray_frame()
                    if rune_icon_templates["ready"] is not None:
                        rune_icons.set_templates(rune_icon_templates["ready"])
                        rune_icon_templates["ready"] = None
                    if sidebar_open and rune_icons.ready:
                        if started - watched_runes["at"] >= 2.0:
                            watched_runes["keys"] = load_watched_runes()
                            watched_runes["at"] = started
                        extra_marks.extend(rune_icons.markers(
                            bag_gray, watched=watched_runes["keys"], english=english, tooltip_box=active_box,
                        ))
                nonlocal last_sidebar_tab, sidebar_tab_streak
                if sidebar_open and sidebar_build_on and build_info_now and not minimap_matched:
                    sidebar_tab = character_sidebar_tab(pixels, sidebar_open=True)
                    if sidebar_tab:
                        sidebar_tab_streak = sidebar_tab_streak + 1 if sidebar_tab == last_sidebar_tab else 1
                        last_sidebar_tab = sidebar_tab
                    else:
                        sidebar_tab_streak = 0
                        last_sidebar_tab = None
                    panel_key = "sidebar_panel_en" if english else "sidebar_panel_zh"
                    panel_data = build_info_now.get(panel_key) or build_info_now.get("sidebar_panel")
                    if sidebar_tab and sidebar_tab_streak >= 2 and panel_data:
                        extra_marks.append((
                            width,
                            height,
                            overlay_px(height, 8.0, floor=8),
                            ("sidebar_build", sidebar_tab, panel_data, active_box),
                        ))
                else:
                    sidebar_tab_streak = 0
                    last_sidebar_tab = None
                if gear_compare_on and sidebar_open:
                    advice_mark = gear_compare_scanner.update(
                        pixels, cursor_xy, english=english,
                    )
                    if advice_mark is not None:
                        extra_marks.append(advice_mark)
                elif not gear_compare_on:
                    gear_compare_scanner.reset()
                return extra_marks

            if not enabled:
                sidebar_open = right_sidebar_open(pixels)
                need_hud = (hud_enabled.is_set() or timers_enabled.is_set()) and not sidebar_open
                hud_marks = hud_smoother.update(read_hud(pixels, sidebar_open=False), started) if need_hud else []
                markers = list(hud_marks) if hud_enabled.is_set() and not sidebar_open else []
                if timers_enabled.is_set() and not sidebar_open and hud_marks:
                    markers.append(timer_marker(width, height))
                helpers_gray = gray_frame() if bag_on else None
                markers.extend(collect_screen_helpers(
                    bool(hud_marks) and not sidebar_open,
                    sidebar_open=sidebar_open,
                    minimap_matched=False,
                    gray=helpers_gray,
                ))
                publish(window, bounds, markers, "worms_disabled", count)
                stopping.wait(max(0, HELPERS_INTERVAL - (time.monotonic() - started)))
                continue
            full = gray_frame()
            gray = full
            factor = min(1, 1152 / width, 850 / height)
            if factor < 1:
                gray = cv2.resize(gray, (round(width * factor), round(height * factor)),
                                  interpolation=cv2.INTER_AREA)
            points = tracker.update(gray)
            match = None
            if tracker.locks:
                if not world_visible:
                    minimap.reset()
                status = "world"
                sx, sy = width / gray.shape[1], height / gray.shape[0]
                radius = world_marker_radius(tracker.locks, height)
                markers = []
                for x, y, kind, region, lock_scale in points:
                    if not (radius < x * sx < width - radius and height * .13 < y * sy < height * .94):
                        continue
                    if kind in {"world_event", "cellar"}:
                        world_zoom = lock_scale * sx * (REGION_SCALE.get(region, 14.4) / 14.4)
                        if world_zoom < WORLD_DETAIL_MIN_ZOOM:
                            continue
                    markers.append((x * sx, y * sy, radius, ("map", kind, region)))
            else:
                x0, y0, x1, y1 = minimap_bounds(width, height)
                crop = full[y0:y1, x0:x1]
                match = minimap.locate(crop)
                status = "mini" if match else "searching"
                radius = overlay_px(height, 3, floor=4)
                markers = [(x0 + x, y0 + y, radius, ("map", kind, region))
                           for x, y, kind, region in minimap.project(crop, match)] if match else []
            world_visible = bool(tracker.locks)
            map_count = len(markers)
            if not world_visible:
                sidebar_open = right_sidebar_open(pixels)
                need_hud = (hud_enabled.is_set() or timers_enabled.is_set()) and not sidebar_open
                hud_marks = hud_smoother.update(read_hud(pixels, sidebar_open=False), started) if need_hud else []
                if hud_enabled.is_set() and not sidebar_open:
                    markers.extend(hud_marks)
                if timers_enabled.is_set() and not sidebar_open and (hud_marks or match):
                    markers.append(timer_marker(width, height))
                markers.extend(collect_screen_helpers(
                    bool(hud_marks) and not sidebar_open,
                    sidebar_open=sidebar_open,
                    minimap_matched=bool(match),
                    gray=full,
                ))
            else:
                sidebar_tab_streak = 0
                last_sidebar_tab = None
            publish(window, bounds, markers, status, count, map_count)
            stopping.wait(max(0, RECOGNIZE_INTERVAL - (time.monotonic() - started)))
        if priority_lowered:
            apply_process_priority(False)


class Overlay:
    def __init__(self, _root=None):
        self.surface = LayeredCanvas()
        self._world_legend_layout = world_legend_layout_for(self.surface.measure_text)
        self.bounds = None
        self.visible = False
        self._has_content = False

    def close(self):
        self.surface.close()

    def _draw_timers(self, x, y, size, max_width, entries):
        colors = {
            ("helltide", "active"): "#ff846b",
            ("helltide", "urgent"): "#ffb86c",
            ("helltide", "normal"): "#d9a594",
            ("boss", "active"): "#ffcf66",
            ("boss", "urgent"): "#ffcf66",
            ("boss", "normal"): "#e8d8be",
            ("legion", "active"): "#7be3ff",
            ("legion", "urgent"): "#7be3ff",
            ("legion", "normal"): "#c5d8e8",
        }
        # Shrink font slightly if needed so all badges stay on one tight row above the difficulty icon.
        fit_size = size
        while fit_size > 7:
            pad_x = max(3, round(fit_size * .35))
            gap_x = max(3, round(fit_size * .35))
            widths = [self.surface.measure_text(text, fit_size)[0] + 2 * pad_x for _k, text, _s in entries]
            total_w = sum(widths) + gap_x * max(0, len(widths) - 1)
            if total_w <= max_width:
                break
            fit_size -= 1
        pad_x = max(3, round(fit_size * .35))
        pad_y = max(1, round(fit_size * .14))
        gap_x = max(3, round(fit_size * .35))
        line_height = fit_size + 2 * pad_y + 2
        cursor_x = x
        for kind, text, state in entries:
            text_w, _ = self.surface.measure_text(text, fit_size)
            badge_w = text_w + 2 * pad_x
            color = "#8f857c" if state == "muted" else colors.get((kind, state), "#e8d8be")
            outline = "#7d5533" if state in {"active", "urgent"} else "#4c3e32"
            self.surface.draw_rect(
                cursor_x, y, cursor_x + badge_w, y + line_height,
                fill="#141010", outline=outline, width=1,
            )
            tx, ty = cursor_x + pad_x, y + pad_y + 1
            self.surface.draw_text(tx + 1, ty + 1, text, "#0f0b0a", fit_size, anchor="nw")
            self.surface.draw_text(tx, ty, text, color, fit_size, anchor="nw")
            cursor_x += badge_w + gap_x

    def _draw_map_marker(self, x, y, radius, kind):
        if kind == "chest_mystery":
            pts = (x, y - radius, x + radius, y, x, y + radius, x - radius, y)
            self.surface.draw_polygon(pts, outline="#332005", width=4)
            self.surface.draw_polygon(pts, outline="#ffd24d", width=2)
            self.surface.draw_oval(x - 2, y - 2, x + 2, y + 2, fill="#fff7cc")
            return
        if kind == "chest_steel":
            r = radius * .85
            self.surface.draw_rect(x - r, y - r, x + r, y + r, outline="#2b1203", width=4)
            self.surface.draw_rect(x - r, y - r, x + r, y + r, outline="#ff8c38", width=2)
            self.surface.draw_oval(x - 2, y - 2, x + 2, y + 2, fill="#ffe0c2")
            return
        if kind == "helltide_event":
            r = radius * .95
            pts = (x, y - radius, x + r, y + radius * .8, x - r, y + radius * .8)
            self.surface.draw_polygon(pts, outline="#072430", width=4)
            self.surface.draw_polygon(pts, outline="#54d6ff", width=2)
            return
        if kind == "ritual":
            pts = (x, y - radius, x + radius, y, x, y + radius, x - radius, y)
            self.surface.draw_polygon(pts, outline="#2e060a", width=4)
            self.surface.draw_polygon(pts, outline="#ff4d5a", width=2)
            dot = max(2, round(radius * .28))
            self.surface.draw_oval(x - dot, y - dot, x + dot, y + dot, fill="#ffd6d9")
            return
        if kind == "world_event":
            inner = max(2, radius - 1)
            self.surface.draw_oval(x - radius, y - radius, x + radius, y + radius, outline="#102330", width=4)
            self.surface.draw_oval(x - inner, y - inner, x + inner, y + inner, outline="#7cb8ff", width=2)
            return
        if kind == "cellar":
            r = radius * .78
            self.surface.draw_rect(x - r, y - r, x + r, y + r, outline="#0b261d", width=4)
            self.surface.draw_rect(x - r, y - r, x + r, y + r, outline="#5ce0a8", width=2)
            return
        inner = radius - 1
        self.surface.draw_oval(x - radius, y - radius, x + radius, y + radius, outline="#220b26", width=4)
        self.surface.draw_oval(x - inner, y - inner, x + inner, y + inner, outline="#ef76ff", width=2)
        self.surface.draw_oval(x - 2, y - 2, x + 2, y + 2, fill="#fff4ff")

    def _draw_gear_compare_banner(self, x, y, size, text, recommend_replace):
        pad_x = max(6, round(size * .5))
        pad_y = max(3, round(size * .25))
        text_w, _ = self.surface.measure_text(text, size)
        box_w = text_w + 2 * pad_x
        box_h = size + 2 * pad_y + 4
        left = max(0, x - box_w // 2)
        fill = "#123016" if recommend_replace else "#2b0e10"
        outline = "#76e86b" if recommend_replace else "#ff9e9e"
        self.surface.draw_rect(left, y, left + box_w, y + box_h, fill=fill, outline=outline, width=2)
        self.surface.draw_text(left + pad_x, y + pad_y + 1, text, outline, size, anchor="nw")

    def _draw_conflict_banner(self, x, y, size, text):
        pad_x = max(6, round(size * .5))
        pad_y = max(3, round(size * .25))
        text_w, _ = self.surface.measure_text(text, size)
        box_w = text_w + 2 * pad_x
        box_h = size + 2 * pad_y + 4
        self.surface.draw_rect(x, y, x + box_w, y + box_h, fill="#2b0e10", outline="#ff5c5c", width=2)
        self.surface.draw_text(x + pad_x + 1, y + pad_y + 2, text, "#120607", size, anchor="nw")
        self.surface.draw_text(x + pad_x, y + pad_y + 1, text, "#ff9e9e", size, anchor="nw")

    def _draw_paragon_plan(self, x_right, y_top, size, lines):
        pad_x = max(8, round(size * .7))
        pad_y = max(6, round(size * .5))
        row_gap = max(4, round(size * .35))
        line_h = round(size * 1.25)

        rot_lines = []
        pair_items = []
        for line in lines:
            matched = re.match(r"^(\d+[、.]\s*)(.+?)\s+-\s+(.+)$", line)
            if matched:
                pair_items.append(matched.groups())
            else:
                rot_lines.append(line)

        rot_w = max((self.surface.measure_text(line, size)[0] for line in rot_lines), default=0)
        cols = 1 if pair_items else 0
        pair_rows = len(pair_items)
        col_gap = max(14, round(size * 1.35))
        sep_w = self.surface.measure_text(" - ", size)[0] if pair_items else 0

        col_left_w = []
        col_right_w = []
        col_total_w = []
        for col in range(cols):
            items_in_col = [pair_items[i] for i in range(len(pair_items)) if i % cols == col]
            lw = max((self.surface.measure_text(f"{num}{left}", size)[0] for num, left, _r in items_in_col), default=0)
            rw = max((self.surface.measure_text(right, size)[0] for _n, _l, right in items_in_col), default=0)
            col_left_w.append(lw)
            col_right_w.append(rw)
            col_total_w.append(lw + sep_w + rw)

        table_w = sum(col_total_w) + col_gap * max(0, cols - 1)
        box_w = pad_x * 2 + max(rot_w, table_w)

        rot_h = len(rot_lines) * line_h + max(0, len(rot_lines) - 1) * row_gap
        sec_gap = max(7, round(size * .65)) if (rot_lines and pair_items) else 0
        pair_h = pair_rows * line_h + max(0, pair_rows - 1) * row_gap
        box_h = pad_y * 2 + rot_h + sec_gap + pair_h

        left = x_right - box_w
        self.surface.draw_rect(left, y_top, x_right, y_top + box_h, fill="#D8141010", outline="#7d5533", width=1)
        tx = left + pad_x
        cursor_y = y_top + pad_y
        for idx, line in enumerate(rot_lines):
            ty = cursor_y + idx * (line_h + row_gap)
            self.surface.draw_text(tx + 1, ty + 1, line, "#0f0b0a", size, anchor="nw")
            self.surface.draw_text(tx, ty, line, "#ffb347", size, anchor="nw")

        if pair_items:
            if rot_lines:
                div_y = cursor_y + rot_h + sec_gap * 0.5
                self.surface.draw_rect(tx, div_y, x_right - pad_x, div_y + 1, fill="#5c432d")
            table_y = cursor_y + rot_h + sec_gap
            col_offsets = []
            cx = tx
            for w_col in col_total_w:
                col_offsets.append(cx)
                cx += w_col + col_gap
            for idx, (num, left_name, right_glyph) in enumerate(pair_items):
                row = idx // cols
                col = idx % cols
                bx = col_offsets[col]
                by = table_y + row * (line_h + row_gap)
                left_txt = f"{num}{left_name}"
                self.surface.draw_text(bx + 1, by + 1, left_txt, "#0f0b0a", size, anchor="nw")
                self.surface.draw_text(bx, by, left_txt, "#ffd266", size, anchor="nw")
                sx = bx + col_left_w[col]
                self.surface.draw_text(sx, by, " - ", "#a8998a", size, anchor="nw")
                gx = sx + sep_w
                glyph_color = "#7a7068" if right_glyph in {"无", "None"} else "#8be0ff"
                self.surface.draw_text(gx + 1, by + 1, right_glyph, "#0f0b0a", size, anchor="nw")
                self.surface.draw_text(gx, by, right_glyph, glyph_color, size, anchor="nw")

    def _draw_world_legend(self, width, height, entries):
        size, items = self._world_legend_layout(width, height, entries)
        for kind, label, cx, cy, radius, tx, ty in items:
            self._draw_map_marker(cx, cy, radius, kind)
            self.surface.draw_text(tx + 1, ty + 1, label, "#0f0b0a", size, anchor="nw")
            self.surface.draw_text(tx, ty, label, "#efe7dc", size, anchor="nw")

    def _sidebar_overlaps_tooltip(self, px0, py0, px1, py1, tooltip_box):
        if not tooltip_box:
            return False
        bx, by, bw, bh = tooltip_box
        pad = SIDEBAR_TOOLTIP_PAD
        return not (px1 < bx - pad or px0 > bx + bw + pad or py1 < by - pad or py0 > by + bh + pad)

    def _fit_overlay_text(self, text, base_size, max_w, min_size):
        cur = base_size
        while cur > min_size and self.surface.measure_text(text, cur)[0] > max_w:
            cur -= 1
        return cur

    def _draw_shadow_text(self, x, y, text, fill, size, anchor="nw"):
        self.surface.draw_text(x + 1, y + 1, text, SIDEBAR_TEXT_SHADOW, size, anchor=anchor)
        self.surface.draw_text(x, y, text, fill, size, anchor=anchor)

    def _draw_temper_mark(self, x, y, size):
        """用小铁砧块表示回火词缀。"""
        mark = max(SIDEBAR_AFFIX_MIN_SIZE, round(size * SIDEBAR_TEMPER_MARK_RATIO))
        top_h = max(SIDEBAR_MARK_MIN_PX, round(mark * SIDEBAR_TEMPER_TOP_RATIO))
        base_h = max(SIDEBAR_MARK_MIN_PX, round(mark * SIDEBAR_TEMPER_BASE_RATIO))
        stem_w = max(SIDEBAR_MARK_MIN_PX, round(mark * SIDEBAR_TEMPER_STEM_RATIO))
        self.surface.draw_rect(x, y, x + mark, y + top_h, fill=SIDEBAR_TEMPER_MARK_COLOR)
        stem_x = x + (mark - stem_w) * 0.5
        self.surface.draw_rect(stem_x, y + top_h, stem_x + stem_w, y + mark - base_h, fill=SIDEBAR_TEMPER_MARK_COLOR)
        inset = mark * SIDEBAR_TEMPER_BASE_INSET
        self.surface.draw_rect(x + inset, y + mark - base_h, x + mark - inset, y + mark, fill=SIDEBAR_TEMPER_MARK_COLOR)
        return mark

    def _sidebar_affix_metrics(self, affix_rows, size, max_text_w):
        affix_size = max(SIDEBAR_AFFIX_MIN_SIZE, round(size * SIDEBAR_AFFIX_SIZE_RATIO))
        min_affix = SIDEBAR_AFFIX_MIN_SIZE
        mark_w = max(SIDEBAR_AFFIX_MIN_SIZE, round(affix_size * SIDEBAR_TEMPER_MARK_RATIO))
        lines = []
        max_w = 0
        total_h = 0
        for row in affix_rows or ():
            if not isinstance(row, dict) or not row.get("name"):
                continue
            name = row["name"]
            extra = (mark_w + SIDEBAR_TEMPER_MARK_GAP) if row.get("tempered") else 0
            font = self._fit_overlay_text(name, affix_size, max(1, max_text_w - extra), min_affix)
            tw, th = self.surface.measure_text(name, font)
            line_h = max(round(font * SIDEBAR_AFFIX_LINE_RATIO), th)
            lines.append((name, font, line_h, extra, bool(row.get("tempered")), bool(row.get("masterwork"))))
            max_w = max(max_w, tw + extra)
            total_h += line_h + SIDEBAR_AFFIX_GAP
        if lines:
            total_h -= SIDEBAR_AFFIX_GAP
        return lines, max_w, total_h

    def _draw_slot_affixes(self, tx, ty, lines):
        for name, font, line_h, extra, tempered, masterwork in lines:
            color = SIDEBAR_MASTERWORK_COLOR if masterwork else SIDEBAR_AFFIX_COLOR
            text_x = tx
            if tempered:
                mark = self._draw_temper_mark(tx, ty + max(0, (line_h - extra) * 0.5), font)
                text_x = tx + mark + SIDEBAR_TEMPER_MARK_GAP
            self._draw_shadow_text(text_x, ty, name, color, font, anchor="nw")
            ty += line_h + SIDEBAR_AFFIX_GAP
        return ty

    def _draw_slot_pill(self, anchor_x, cy, row, size, height, tooltip_box, align_right=False):
        slot_lbl, line1, gem_line, rarity = row[:4]
        affix_rows = row[4] if len(row) > 4 else ()
        if rarity == "empty":
            return
        rarity_colors = {
            "mythic": ("#ef76ff", "#f49bff"),
            "unique": ("#ffd266", "#ffd87d"),
            "legendary": ("#ff8c2b", "#ff9e42"),
            "empty": ("#4a423b", "#6e655d"),
        }
        power_size = max(SIDEBAR_POWER_MIN_SIZE, round(size * SIDEBAR_POWER_SIZE_RATIO))
        sub_size = max(SIDEBAR_GEM_MIN_SIZE, round(size * SIDEBAR_GEM_SIZE_RATIO))
        min_f1 = max(SIDEBAR_AFFIX_MIN_SIZE, round(power_size * SIDEBAR_AFFIX_SIZE_RATIO))
        min_f2 = max(SIDEBAR_AFFIX_MIN_SIZE, round(sub_size * .75))
        pad_x = max(5, round(size * .45))
        pad_y = max(3, round(size * .30))
        bar_w = max(2, round(size * .22))
        bar_gap = max(4, round(size * .32))
        max_text_w = max(48, round(height * SIDEBAR_PILL_TEXT_WIDTH_FRAC))
        prefix = f"{slot_lbl} · "
        gem_txt = gem_line[len(prefix):] if gem_line.startswith(prefix) else gem_line
        show_gem = bool(gem_txt) and gem_txt not in SIDEBAR_EMPTY_GEM_LABELS and gem_txt != slot_lbl
        f1 = self._fit_overlay_text(line1, power_size, max_text_w, min_f1)
        w1, h1 = self.surface.measure_text(line1, f1)
        f2 = w2 = h2 = line_h2 = 0
        if show_gem:
            f2 = self._fit_overlay_text(gem_txt, sub_size, max_text_w, min_f2)
            w2, h2 = self.surface.measure_text(gem_txt, f2)
            line_h2 = max(round(f2 * 1.18), h2)
        affix_lines, affix_w, affix_h = self._sidebar_affix_metrics(affix_rows, size, max_text_w)
        line_h1 = max(round(f1 * 1.20), h1)
        pill_w = pad_x * 2 + bar_w + bar_gap + max(w1, w2, affix_w)
        pill_h = pad_y * 2 + line_h1
        if show_gem:
            pill_h += line_h2 + 2
        if affix_lines:
            pill_h += SIDEBAR_AFFIX_GAP + affix_h
        px0 = (anchor_x - pill_w) if align_right else anchor_x
        px1 = px0 + pill_w
        py0 = round(cy - pill_h * 0.5)
        py1 = py0 + pill_h
        if self._sidebar_overlaps_tooltip(px0, py0, px1, py1, tooltip_box):
            return
        bar_col, text_col = rarity_colors.get(rarity, ("#c7beb5", "#e8dfd6"))
        self.surface.draw_rect(px0, py0, px1, py1, fill="#CC110E0D", outline="#4A3D32", width=1)
        bx0 = (px1 - pad_x - bar_w) if align_right else (px0 + pad_x * .6)
        self.surface.draw_rect(bx0, py0 + pad_y, bx0 + bar_w, py1 - pad_y, fill=bar_col)
        tx = (px0 + pad_x) if align_right else (bx0 + bar_w + bar_gap)
        ty1 = py0 + pad_y
        self._draw_shadow_text(tx, ty1, line1, text_col, f1)
        next_y = ty1 + line_h1
        if show_gem:
            gem_col = "#9be3ff" if " + " in gem_txt else "#d6e8c8"
            ty2 = next_y + 1
            self._draw_shadow_text(tx, ty2, gem_txt, gem_col, f2)
            next_y = ty2 + line_h2
        if affix_lines:
            self._draw_slot_affixes(tx, next_y + SIDEBAR_AFFIX_GAP, affix_lines)

    def _draw_sidebar_equip(self, width, height, size, panel_data, tooltip_box):
        left_rows = panel_data.get("left") or ()
        right_rows = panel_data.get("right") or ()
        if not left_rows and not right_rows:
            return
        left_x = round(width - height * SIDEBAR_LEFT_X_FRAC)
        for y_frac, row in zip(SIDEBAR_LEFT_SLOT_Y, left_rows):
            self._draw_slot_pill(left_x, round(height * y_frac), row, size, height, tooltip_box, align_right=False)
        right_x = round(width - height * SIDEBAR_RIGHT_X_FRAC)
        for y_frac, row in zip(SIDEBAR_RIGHT_SLOT_Y, right_rows[:4]):
            self._draw_slot_pill(right_x, round(height * y_frac), row, size, height, tooltip_box, align_right=True)
        extra_right_x = round(width - height * SIDEBAR_EXTRA_X_FRAC)
        for y_frac, row in zip(SIDEBAR_EXTRA_SLOT_Y, right_rows[4:]):
            self._draw_slot_pill(extra_right_x, round(height * y_frac), row, size, height, tooltip_box, align_right=True)

    def _sidebar_rows_for_draw(self, rows, show_affixes):
        """关闭词缀选项时只保留威能和宝石。"""
        if show_affixes:
            return rows
        return tuple(row[:4] if len(row) > 4 else row for row in rows)

    def _wrap_sidebar_charm(self, text, is_center=False):
        text = str(text or "").strip()
        if not text:
            return ()
        if any(ord(ch) > 127 for ch in text):
            limit = 9 if is_center else 6
            return (text,) if len(text) <= limit else (text[:limit], text[limit:limit * 2])
        limit = 15 if is_center else 11
        if len(text) <= limit or " " not in text:
            return (text,)
        words = text.split()
        mid = len(words) // 2
        return (" ".join(words[:mid]), " ".join(words[mid:]))

    def _draw_sidebar_talisman(self, width, height, size, panel_data, tooltip_box):
        talismans = panel_data.get("talismans") or ()
        if not talismans:
            return
        t_size = max(7, round(size * .86))
        min_ts = max(6, round(t_size * .72))
        pad_x = max(5, round(t_size * .42))
        pad_y = max(2, round(t_size * .22))
        max_w = max(52, round(height * .102))
        quality_colors = {
            "mythic": "#ef76ff",
            "set": "#48e660",
            "unique": "#ffd29d",
            "legendary": "#ff9438",
            "rare": "#ffe45e",
            "magic": "#6ea8ff",
        }
        anchors = (
            (width - height * .326, height * .398),
            (width - height * .326, height * .270),
            (width - height * .203, height * .338),
            (width - height * .203, height * .483),
            (width - height * .326, height * .548),
            (width - height * .450, height * .488),
            (width - height * .450, height * .342),
        )
        for idx, ((name, quality), (cx, y0)) in enumerate(zip(talismans[:7], anchors)):
            lines = self._wrap_sidebar_charm(name, is_center=(idx == 0))
            if not lines:
                continue
            fs = min(self._fit_overlay_text(ln, t_size, max_w, min_ts) for ln in lines)
            widths_heights = [self.surface.measure_text(ln, fs) for ln in lines]
            text_w = max(wh[0] for wh in widths_heights)
            line_h = max(round(fs * 1.15), max(wh[1] for wh in widths_heights))
            pill_w = text_w + pad_x * 2
            pill_h = len(lines) * line_h + pad_y * 2
            px0 = round(cx - pill_w * 0.5)
            py0 = round(y0)
            if self._sidebar_overlaps_tooltip(px0, py0, px0 + pill_w, py0 + pill_h, tooltip_box):
                continue
            col = quality_colors.get(str(quality or "").strip().lower(), "#d8cfc4")
            self.surface.draw_rect(px0, py0, px0 + pill_w, py0 + pill_h, fill="#D8120F0E", outline=col, width=1)
            for ln_idx, ln in enumerate(lines):
                ly = py0 + pad_y + ln_idx * line_h
                self._draw_shadow_text(cx, ly, ln, col, fs, anchor="n")

    def _draw_sidebar_build(self, width, height, size, tab_kind, panel_data, tooltip_box=None, show_affixes=True):
        if not isinstance(panel_data, dict):
            return
        if tab_kind == "equip":
            if not show_affixes:
                panel_data = {
                    "left": self._sidebar_rows_for_draw(panel_data.get("left") or (), False),
                    "right": self._sidebar_rows_for_draw(panel_data.get("right") or (), False),
                }
            self._draw_sidebar_equip(width, height, size, panel_data, tooltip_box)
            return
        if tab_kind == "talisman":
            self._draw_sidebar_talisman(width, height, size, panel_data, tooltip_box)

    def render(self, bounds, markers):
        if not bounds:
            if self.visible:
                self.surface.hide()
                self.visible = False
            self._has_content = False
            self.bounds = None
            return
        self.surface.ensure_surface(bounds[2], bounds[3])
        if not markers:
            if self.visible and (self._has_content or bounds != self.bounds):
                self.surface.clear()
                self.surface.present(*bounds)
                if bounds != self.bounds:
                    self.surface.ensure_topmost()
            self._has_content = False
            self.bounds = bounds
            return
        self.surface.clear()
        for x, y, radius, *rank in markers:
            if rank:
                if isinstance(rank[0], tuple):
                    if rank[0][0] == "map":
                        self._draw_map_marker(x, y, radius, rank[0][1])
                        continue
                    if rank[0][0] == "conflict":
                        self._draw_conflict_banner(x, y, radius, rank[0][1])
                        continue
                    if rank[0][0] == "diagnostic_test":
                        text = rank[0][1]
                        text_w, text_h = self.surface.measure_text(text, radius)
                        self.surface.draw_rect(x, y, x + text_w + 24, y + text_h + 16,
                                               fill="#18283b", outline="#65e5ff", width=2)
                        self.surface.draw_text(x + 12, y + 8, text, "#ffffff", radius, anchor="nw")
                        continue
                    if rank[0][0] == "legend":
                        entries = rank[0][1]
                        if entries:
                            self._draw_world_legend(bounds[2], bounds[3], entries)
                        continue
                    if rank[0][0] == "paragon_plan":
                        lines = rank[0][1]
                        if lines:
                            self._draw_paragon_plan(x, y, radius, lines)
                        continue
                    if rank[0][0] == "gear_compare":
                        self._draw_gear_compare_banner(x, y, radius, rank[0][1], rank[0][2])
                        continue
                    if rank[0][0] == "sidebar_build":
                        _, tab_kind, panel_data, tooltip_box = rank[0][:4]
                        show_affixes = rank[0][4] if len(rank[0]) > 4 else True
                        self._draw_sidebar_build(
                            x, y, radius, tab_kind, panel_data, tooltip_box, show_affixes=show_affixes,
                        )
                        continue
                    if rank[0][0] == "icon_label":
                        _, color, text = rank[0]
                        tw, _ = self.surface.measure_text(text, radius)
                        pill_w = tw + 6
                        pill_h = radius + 4
                        self.surface.draw_rect(x, y, x + pill_w, y + pill_h, fill="#DC141010", outline=color, width=1)
                        self.surface.draw_text(x + 3, y + 1, text, color, radius, anchor="nw")
                        continue
                    if rank[0][0] == "icon_watch":
                        _, bw, bh = rank[0]
                        self.surface.draw_rect(x, y, x + bw, y + bh, outline="#ffd54a", width=3)
                        continue
                    if rank[0][0] == "timers":
                        _, max_width, entries = rank[0]
                        if entries:
                            self._draw_timers(x, y, radius, max_width, entries)
                        continue
                    kind, value = rank[0]
                    if kind == "experience":
                        text = f"{value} %"
                        self.surface.draw_text(x + 1, y + 1, text, "#0d0a09", radius, anchor="w")
                        self.surface.draw_text(x, y, text, "#f0ede6", radius, anchor="w")
                        continue
                    color = {"life": "#ffb0aa", "resource": "#d2eaff"}[kind]
                    text = f"{value}%"
                    self.surface.draw_text(x + 1, y + 2, text, "#151013", radius)
                    self.surface.draw_text(x, y, text, color, radius)
                    continue
                if rank[0] == "paragon":
                    self.surface.draw_rect(x - radius, y - radius, x + radius, y + radius, outline="#ffca65", width=3)
                    continue
                self.surface.draw_rect(x - radius, y - radius, x + radius, y + radius, outline="#ffca65", width=3)
                self.surface.draw_text(x + radius + 5, y - radius, str(rank[0]), "#ffca65", 16, anchor="w")
                continue
            inner = radius - 1
            self.surface.draw_oval(x - radius, y - radius, x + radius, y + radius, outline="#220b26", width=4)
            self.surface.draw_oval(x - inner, y - inner, x + inner, y + inner, outline="#ef76ff", width=2)
            self.surface.draw_oval(x - 2, y - 2, x + 2, y + 2, fill="#fff4ff")
        self.surface.present(*bounds)
        if not self.visible:
            self.surface.show()
            self.visible = True
        elif bounds != self.bounds:
            self.surface.ensure_topmost()
        self.bounds = bounds
        self._has_content = True


def asset_path(name):
    """Return the path to a bundled asset file."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / name


def window_is_minimized(root):
    """托盘创建失败并退回任务栏最小化时，关闭请求直接退出。"""
    try:
        return str(root.state()) == WINDOW_STATE_MINIMIZED
    except tk.TclError:
        return False


def saved_close_action(value):
    """只接受已记住的最小化或关闭。"""
    if value in (CLOSE_ACTION_MINIMIZE, CLOSE_ACTION_QUIT):
        return value
    return ""


def ask_minimize_or_quit(parent, strings, dpi_scale=1.0):
    """关闭按钮提示：最小化到右下角托盘，或直接关闭。取消则返回空。"""
    choice = {"value": None}
    dialog = tk.Toplevel(parent)
    dialog.title(strings["close_title"])
    dialog.transient(parent)
    dialog.resizable(False, False)
    body = ttk.Frame(dialog, padding=CLOSE_DIALOG_PAD)
    body.pack(fill="both", expand=True)
    ttk.Label(
        body,
        text=strings["close_prompt"],
        wraplength=round(CLOSE_DIALOG_WRAP * dpi_scale),
        justify="left",
    ).pack(anchor="w")
    actions = ttk.Frame(body)
    actions.pack(fill="x", pady=(CLOSE_DIALOG_GAP, 0))

    def pick(value):
        choice["value"] = value
        dialog.destroy()

    ttk.Button(actions, text=strings["close_minimize"], command=lambda: pick(CLOSE_ACTION_MINIMIZE)).pack(side="left")
    ttk.Button(
        actions, text=strings["close_quit"], command=lambda: pick(CLOSE_ACTION_QUIT),
    ).pack(side="left", padx=(CLOSE_DIALOG_BUTTON_GAP, 0))
    ttk.Button(actions, text=strings["close_cancel"], command=dialog.destroy).pack(side="right")
    dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
    dialog.update_idletasks()
    dialog.geometry(
        f"+{parent.winfo_rootx() + CLOSE_DIALOG_OFFSET_X}+{parent.winfo_rooty() + CLOSE_DIALOG_OFFSET_Y}"
    )
    dialog.grab_set()
    dialog.focus_set()
    parent.wait_window(dialog)
    return choice["value"]


def request_app_close(root, language, dpi_scale, prompt_open, close_state, hide_to_tray):
    """有上次选择就直接执行；否则先询问最小化到托盘或关闭。"""
    if prompt_open["on"]:
        return
    if window_is_minimized(root):
        root.destroy()
        return
    action = saved_close_action(close_state.get("action"))
    if not action:
        prompt_open["on"] = True
        try:
            action = ask_minimize_or_quit(root, TEXT[language.get()], dpi_scale)
        finally:
            prompt_open["on"] = False
        action = saved_close_action(action)
        if not action:
            return
        previous = close_state.get("action") or ""
        close_state["action"] = action
        close_state["save"](action)
        logging.info("[UI] 关闭方式更新 closeAction=%s->%s", previous or "unset", action)
    if action == CLOSE_ACTION_MINIMIZE:
        hide_to_tray()
    elif action == CLOSE_ACTION_QUIT:
        root.destroy()


def apply_window_icon(root):
    """Set the application window icon and return the UI logo image if available."""
    ico = asset_path("logo.ico")
    if ico.is_file():
        try:
            root.iconbitmap(str(ico))
        except tk.TclError:
            logging.warning("Could not apply window iconbitmap", exc_info=True)
    ui_png = asset_path("logo-ui.png")
    if not ui_png.is_file():
        return None
    try:
        photo = tk.PhotoImage(master=root, file=str(ui_png))
        root.iconphoto(True, photo)
        root._icon_photo = photo
        return photo
    except tk.TclError:
        logging.warning("Could not apply window iconphoto", exc_info=True)
        return None


def make_collapsible_section(parent, expanded, *, on_change=None, padx=14, pady=(8, 0), body_padding=(8, 4, 8, 6)):
    """Build a clickable header + body frame. Returns (title_label, body, sync)."""
    outer = ttk.Frame(parent)
    outer.pack(fill="x", padx=padx, pady=pady)
    header = ttk.Frame(outer)
    header.pack(fill="x")
    arrow = ttk.Label(header, width=2, cursor="hand2")
    arrow.pack(side="left")
    title = ttk.Label(header, cursor="hand2")
    title.pack(side="left", fill="x", expand=True)
    body = ttk.Frame(outer, padding=body_padding)

    def sync():
        if expanded.get():
            if not body.winfo_manager():
                body.pack(fill="x", pady=(2, 0))
            arrow.configure(text="▼")
        else:
            body.pack_forget()
            arrow.configure(text="▶")

    def toggle(_event=None):
        expanded.set(not expanded.get())
        sync()
        if on_change is not None:
            on_change()

    for widget in (arrow, title):
        widget.bind("<Button-1>", toggle)
    sync()
    return title, body, sync


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", type=Path, help="Check map recognition against a saved screenshot")
    parser.add_argument("--probe-minimap", type=Path, help="Check minimap recognition on a game screenshot")
    args = parser.parse_args()
    cv2.setNumThreads(min(OPENCV_THREAD_LIMIT, os.cpu_count() or 1))
    CACHE.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=CACHE / "overlay.log", encoding="utf-8", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    if args.probe_minimap:
        full = read_image(args.probe_minimap)
        x0, y0, x1, y1 = minimap_bounds(full.shape[1], full.shape[0])
        crop = full[y0:y1, x0:x1]
        with closing(MinimapTracker(load_maps())) as minimap:
            match = minimap.search(terrain_patch(crop)[0])
            print(match, minimap.project(crop, match) if match else [])
        return
    if args.probe:
        with closing(MapTracker(load_maps())) as probe_tracker:
            gray = read_image(args.probe)
            factor = min(1, 1152 / gray.shape[1], 850 / gray.shape[0])
            if factor < 1:
                gray = cv2.resize(gray, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)
            locks = probe_tracker.find(gray, time.monotonic())
            print({name: len(lock.screen) for name, lock in locks.items()})
        return

    set_dpi(-4)
    root = tk.Tk()
    apply_window_icon(root)
    dpi_scale = ui_dpi_scale(root)
    try:
        default_linespace = tkfont.nametofont("TkDefaultFont", root=root).metrics("linespace")
    except tk.TclError:
        default_linespace = round(16 * dpi_scale)
    ttk.Style(root).configure(
        "Treeview",
        rowheight=max(round(24 * dpi_scale), default_linespace + round(8 * dpi_scale)),
    )
    legend_icons = build_legend_icons(root, size=max(22, round(20 * dpi_scale)))
    root._legend_icons = legend_icons
    settings_path = CACHE / "settings.json"
    prefs = load_settings(settings_path)
    preference = CACHE / "language.txt"
    saved = prefs.get("language", "")
    if saved not in TEXT:
        try:
            saved = preference.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            saved = ""
    language = tk.StringVar(value=saved if saved in TEXT else "简体中文")
    prefs["language"] = language.get()
    # Plain flag for the worker thread — do not call Tk StringVar from non-UI threads.
    english_ui = {"value": language.get() == "English"}
    capture_scheme_state = {"value": prefs.get("capture_scheme", CAPTURE_SCHEME_AUTO)}
    # Two feature columns + icons + section chrome + scrollbar must fit on 1K–4K DPI.
    GRID_PADX = round(4 * dpi_scale)
    GRID_PADY = round(4 * dpi_scale)
    GRID_MIN_COL = round(174 * dpi_scale)
    col_gap = round(12 * dpi_scale)
    CONTROL_W = round(440 * dpi_scale)
    CONTROL_H = round(525 * dpi_scale)
    BUILD_W = round(465 * dpi_scale)
    MIN_H = round(420 * dpi_scale)
    content = ttk.Frame(root)
    content.pack(fill="both", expand=True)
    menubar = tk.Menu(root)
    file_menu = tk.Menu(menubar, tearoff=0)
    help_menu = tk.Menu(menubar, tearoff=0)
    language_menu = tk.Menu(file_menu, tearoff=0)
    root.config(menu=menubar)

    left_host = ttk.Frame(content)
    left_host.pack(side="left", fill="both", expand=True)
    left_canvas = tk.Canvas(left_host, highlightthickness=0, borderwidth=0)
    left_scroll = ttk.Scrollbar(left_host, orient="vertical", command=left_canvas.yview)
    left_canvas.configure(yscrollcommand=left_scroll.set)
    left_scroll.pack(side="right", fill="y")
    left_canvas.pack(side="left", fill="both", expand=True)
    main_panel = ttk.Frame(left_canvas, padding=(0, 0, round(4 * dpi_scale), round(4 * dpi_scale)))
    main_window_id = left_canvas.create_window((0, 0), window=main_panel, anchor="nw")

    def sync_left_scroll(_event=None):
        bbox = left_canvas.bbox("all")
        if bbox:
            # Anchor the region at the origin and never let it be shorter than the viewport,
            # otherwise the canvas can be scrolled past the content, showing blank space.
            region_w = max(bbox[2], 1)
            region_h = max(bbox[3], left_canvas.winfo_height(), 1)
            left_canvas.configure(scrollregion=(0, 0, region_w, region_h))
            if bbox[3] <= left_canvas.winfo_height():
                left_canvas.yview_moveto(0)
        width = left_canvas.winfo_width()
        req = main_panel.winfo_reqwidth()
        if width > 1:
            # Never squeeze the two-column grid below its natural width (clips right-side icons).
            left_canvas.itemconfigure(main_window_id, width=max(width, req))

    def on_left_mousewheel(event):
        content_h = main_panel.winfo_reqheight()
        if content_h <= left_canvas.winfo_height():
            # Everything fits; nothing to scroll (avoids scrolling into blank space).
            left_canvas.yview_moveto(0)
            return "break"
        if getattr(event, "delta", 0):
            left_canvas.yview_scroll(int(-event.delta / 120), "units")
        elif getattr(event, "num", None) == 4:
            left_canvas.yview_scroll(-1, "units")
        elif getattr(event, "num", None) == 5:
            left_canvas.yview_scroll(1, "units")
        return "break"

    def bind_left_wheel(_event=None):
        left_canvas.bind_all("<MouseWheel>", on_left_mousewheel)
        left_canvas.bind_all("<Button-4>", on_left_mousewheel)
        left_canvas.bind_all("<Button-5>", on_left_mousewheel)

    def unbind_left_wheel(_event=None):
        left_canvas.unbind_all("<MouseWheel>")
        left_canvas.unbind_all("<Button-4>")
        left_canvas.unbind_all("<Button-5>")

    main_panel.bind("<Configure>", sync_left_scroll)
    left_canvas.bind("<Configure>", sync_left_scroll)
    left_host.bind("<Enter>", bind_left_wheel)
    left_host.bind("<Leave>", unbind_left_wheel)

    active_build = None
    active_build_aspects = None

    def select_build(build):
        nonlocal active_build
        active_build = build

    def select_build_aspects(info):
        nonlocal active_build_aspects
        active_build_aspects = info

    def persist_settings():
        prefs["language"] = language.get()
        prefs["worms_enabled"] = bool(worms_checked.get())
        prefs["chest_mystery_enabled"] = bool(chest_mystery_checked.get())
        prefs["chest_steel_enabled"] = bool(chest_steel_checked.get())
        prefs["helltide_events_enabled"] = bool(events_checked.get())
        prefs["rituals_enabled"] = bool(rituals_checked.get())
        prefs["active_zone_only"] = bool(active_zone_checked.get())
        prefs["world_events_enabled"] = bool(world_events_checked.get())
        prefs["cellars_enabled"] = bool(cellars_checked.get())
        prefs["hud_enabled"] = bool(hud_checked.get())
        prefs["timers_enabled"] = bool(timers_checked.get())
        prefs["timer_helltide"] = bool(timer_helltide.get())
        prefs["timer_boss"] = bool(timer_boss.get())
        prefs["timer_legion"] = bool(timer_legion.get())
        prefs["bag_grid_enabled"] = bool(bag_grid_checked.get())
        prefs["sidebar_build_enabled"] = bool(sidebar_build_checked.get())
        prefs["sidebar_affix_enabled"] = bool(sidebar_affix_checked.get())
        prefs["gear_compare_enabled"] = bool(gear_compare_checked.get())
        prefs["hotkeys_enabled"] = bool(hotkeys_checked.get())
        prefs["hotkey_toggle_overlay"] = hotkey_specs["toggle_overlay"]
        prefs["hotkey_toggle_map"] = hotkey_specs["toggle_map"]
        prefs["section_features_expanded"] = bool(features_expanded.get())
        prefs["section_layers_expanded"] = bool(layers_expanded.get())
        prefs["section_hotkeys_expanded"] = bool(hotkeys_expanded.get())
        prefs["capture_scheme"] = capture_scheme_state["value"]
        save_settings(settings_path, prefs)

    features_expanded = tk.BooleanVar(value=bool(prefs.get("section_features_expanded", True)))
    layers_expanded = tk.BooleanVar(value=bool(prefs.get("section_layers_expanded", True)))
    hotkeys_expanded = tk.BooleanVar(value=bool(prefs.get("section_hotkeys_expanded", True)))
    hotkeys_checked = tk.BooleanVar(value=bool(prefs.get("hotkeys_enabled", True)))
    hotkey_specs = {}
    for key, fallback in DEFAULT_BINDINGS.items():
        raw = prefs.get(f"hotkey_{key}", fallback)
        try:
            hotkey_specs[key] = normalize_hotkey(raw)
        except ValueError:
            hotkey_specs[key] = fallback

    resolve_hotkey_conflicts(hotkey_specs)

    def lock_left_column(width):
        """Keep the feature pane at a stable width so the build panel cannot squeeze it."""
        left_host.configure(width=width)
        left_host.pack_propagate(False)
        left_canvas.configure(width=max(1, width - left_scroll.winfo_reqwidth()))

    def unlock_left_column():
        left_host.pack_propagate(True)

    def measure_control_size():
        """Fit the control window to its content, clamped to the screen."""
        root.update_idletasks()
        need_w = max(CONTROL_W, main_panel.winfo_reqwidth() + left_scroll.winfo_reqwidth())
        # Show the whole panel when it fits; fall back to scrolling when it does not.
        need_h = max(CONTROL_H, main_panel.winfo_reqheight())
        screen_w = max(1, root.winfo_screenwidth() - round(48 * dpi_scale))
        screen_h = max(1, root.winfo_screenheight() - round(96 * dpi_scale))
        return min(need_w, screen_w), min(need_h, screen_h)

    def apply_default_window_size():
        unlock_left_column()
        need_w, need_h = measure_control_size()
        root.minsize(need_w, min(MIN_H, need_h))
        root.geometry(f"{need_w}x{need_h}")
        root.after_idle(sync_left_scroll)

    def after_section_toggle():
        persist_settings()
        root.update_idletasks()
        sync_left_scroll()

    # Fixed control-panel grid contract (future rows must follow this):
    # - Features / map layers: 2 content columns + 1 spacer, uniform column widths
    # - Each feature/layer cell: [control][text...][optional icon], sticky="ew"
    # - Hotkeys: 3-column table [label | chord button | reset], fixed button widths
    GRID_COLS = 2
    HOTKEY_CHORD_WIDTH = 16
    HOTKEY_RESET_WIDTH = 6
    section_padx = round(14 * dpi_scale)
    section_body_pad = (
        round(8 * dpi_scale), round(4 * dpi_scale), round(8 * dpi_scale), round(6 * dpi_scale),
    )

    def configure_two_column_grid(frame, uniform):
        frame.columnconfigure(0, weight=1, uniform=uniform, minsize=GRID_MIN_COL)
        frame.columnconfigure(1, minsize=col_gap)
        frame.columnconfigure(2, weight=1, uniform=uniform, minsize=GRID_MIN_COL)

    def place_two_column_item(frame, widget, index, *, sticky="ew"):
        row, col = divmod(index, GRID_COLS)
        widget.grid(
            row=row,
            column=0 if col == 0 else 2,
            sticky=sticky,
            padx=GRID_PADX,
            pady=GRID_PADY,
        )

    features_title, features, sync_features = make_collapsible_section(
        main_panel, features_expanded, on_change=after_section_toggle,
        padx=section_padx, pady=(round(10 * dpi_scale), 0), body_padding=section_body_pad,
    )
    configure_two_column_grid(features, "feature")
    map_enabled = threading.Event()
    worms_checked = tk.BooleanVar(value=bool(prefs.get("worms_enabled", True)))
    chest_mystery_checked = tk.BooleanVar(value=bool(prefs.get("chest_mystery_enabled", True)))
    chest_steel_checked = tk.BooleanVar(value=bool(prefs.get("chest_steel_enabled", True)))
    events_checked = tk.BooleanVar(value=bool(prefs.get("helltide_events_enabled", True)))
    rituals_checked = tk.BooleanVar(value=bool(prefs.get("rituals_enabled", True)))
    active_zone_checked = tk.BooleanVar(value=prefs["active_zone_only"])
    world_events_checked = tk.BooleanVar(value=bool(prefs.get("world_events_enabled", False)))
    cellars_checked = tk.BooleanVar(value=bool(prefs.get("cellars_enabled", False)))

    def sync_map_enabled():
        if any((
            worms_checked.get(),
            chest_mystery_checked.get(),
            chest_steel_checked.get(),
            events_checked.get(),
            rituals_checked.get(),
            world_events_checked.get(),
            cellars_checked.get(),
        )):
            map_enabled.set()
        else:
            map_enabled.clear()

    def toggle_map_layer():
        sync_map_enabled()
        persist_settings()

    sync_map_enabled()

    def make_icon_checkbutton(parent, variable, command, icon_key=None):
        cell = ttk.Frame(parent)
        cell.columnconfigure(1, weight=1)
        check = ttk.Checkbutton(cell, variable=variable, command=command)
        check.grid(row=0, column=0, sticky="w")
        icon = legend_icons.get(icon_key) if icon_key else None
        if icon is not None:
            badge = ttk.Label(cell, image=icon, cursor="hand2")
            badge.grid(row=0, column=1, sticky="w", padx=(round(2 * dpi_scale), round(2 * dpi_scale)))
            badge.bind("<Button-1>", lambda _e, target=check: target.invoke())
        return cell, check

    feature_entries = []

    def register_feature(cell_widget, text_widget, text_builder, sticky="ew"):
        idx = len(feature_entries)
        place_two_column_item(features, cell_widget, idx, sticky=sticky)
        feature_entries.append((idx + 1, text_widget, text_builder))

    worms_cell, worms = make_icon_checkbutton(features, worms_checked, toggle_map_layer, "worm")
    register_feature(worms_cell, worms, lambda strings: strings["worms"])

    hud_enabled = threading.Event()
    hud_checked = tk.BooleanVar(value=bool(prefs.get("hud_enabled", True)))
    if hud_checked.get():
        hud_enabled.set()

    def toggle_hud():
        if hud_checked.get():
            hud_enabled.set()
        else:
            hud_enabled.clear()
        persist_settings()

    hud_cell, hud_toggle = make_icon_checkbutton(features, hud_checked, toggle_hud, "hud")

    timers_enabled = threading.Event()
    timers_checked = tk.BooleanVar(value=bool(prefs.get("timers_enabled", True)))
    if timers_checked.get():
        timers_enabled.set()

    def toggle_timers():
        if timers_checked.get():
            timers_enabled.set()
        else:
            timers_enabled.clear()
        persist_settings()

    timers_cell, timers_toggle = make_icon_checkbutton(features, timers_checked, toggle_timers, "timers")
    timer_helltide = tk.BooleanVar(value=bool(prefs.get("timer_helltide", True)))
    timer_boss = tk.BooleanVar(value=bool(prefs.get("timer_boss", True)))
    timer_legion = tk.BooleanVar(value=bool(prefs.get("timer_legion", True)))
    timer_ht_cell, timer_ht_check = make_icon_checkbutton(features, timer_helltide, persist_settings, "timer_helltide")
    timer_boss_cell, timer_boss_check = make_icon_checkbutton(features, timer_boss, persist_settings, "timer_boss")
    timer_legion_cell, timer_legion_check = make_icon_checkbutton(features, timer_legion, persist_settings, "timer_legion")

    bag_grid_enabled = threading.Event()
    bag_grid_checked = tk.BooleanVar(value=bool(prefs.get("bag_grid_enabled", True)))
    if bag_grid_checked.get():
        bag_grid_enabled.set()

    def toggle_bag_grid():
        if bag_grid_checked.get():
            bag_grid_enabled.set()
        else:
            bag_grid_enabled.clear()
        persist_settings()

    bag_grid_cell, bag_grid_check = make_icon_checkbutton(
        features, bag_grid_checked, toggle_bag_grid, "bag_grid"
    )

    sidebar_build_enabled = threading.Event()
    sidebar_build_checked = tk.BooleanVar(value=bool(prefs.get("sidebar_build_enabled", True)))
    if sidebar_build_checked.get():
        sidebar_build_enabled.set()

    def toggle_sidebar_build():
        if sidebar_build_checked.get():
            sidebar_build_enabled.set()
        else:
            sidebar_build_enabled.clear()
        persist_settings()

    sidebar_build_cell, sidebar_build_check = make_icon_checkbutton(
        features, sidebar_build_checked, toggle_sidebar_build, "sidebar_build"
    )

    sidebar_affix_checked = tk.BooleanVar(value=bool(prefs.get("sidebar_affix_enabled", True)))

    def toggle_sidebar_affix():
        persist_settings()

    sidebar_affix_cell, sidebar_affix_check = make_icon_checkbutton(
        features, sidebar_affix_checked, toggle_sidebar_affix, "sidebar_affix"
    )

    gear_compare_enabled = threading.Event()
    gear_compare_checked = tk.BooleanVar(value=bool(prefs.get("gear_compare_enabled", False)))
    if gear_compare_checked.get():
        gear_compare_enabled.set()

    def toggle_gear_compare():
        previous = gear_compare_enabled.is_set()
        if gear_compare_checked.get():
            gear_compare_enabled.set()
        else:
            gear_compare_enabled.clear()
        logging.info(
            "[D4Tools][GearCompare] 装备对比建议开关更新 enabled=%s->%s",
            previous, gear_compare_enabled.is_set(),
        )
        persist_settings()

    gear_compare_cell, gear_compare_check = make_icon_checkbutton(
        features, gear_compare_checked, toggle_gear_compare, "gear_compare"
    )

    build_panel = create_build_panel(
        content, language, select_build, CACHE / "build-history.json",
        on_build_aspects=select_build_aspects,
    )

    def toggle_build_panel():
        if build_panel.winfo_manager():
            build_panel.pack_forget()
            sync_topmost = getattr(build_panel, "sync_topmost", None)
            if callable(sync_topmost):
                sync_topmost(False)
            left_host.pack_configure(side="left", fill="both", expand=True)
            apply_default_window_size()
        else:
            # Reserve the full control width on the left; grow the window for the build pane.
            control_w, control_h = measure_control_size()
            lock_left_column(control_w)
            left_host.pack_configure(side="left", fill="y", expand=False)
            build_panel.pack(side="right", fill="both", expand=True)
            sync_topmost = getattr(build_panel, "sync_topmost", None)
            if callable(sync_topmost):
                sync_topmost(True)
            total_w = min(control_w + BUILD_W, max(1, root.winfo_screenwidth() - round(48 * dpi_scale)))
            height = min(max(control_h, root.winfo_height()), max(1, root.winfo_screenheight() - round(96 * dpi_scale)))
            root.minsize(min(control_w + round(360 * dpi_scale), total_w), min(MIN_H, height))
            root.geometry(f"{total_w}x{height}")
            root.after_idle(sync_left_scroll)
        refresh_language()

    build_cell = ttk.Frame(features)
    build_cell.columnconfigure(0, weight=1)
    build_button = ttk.Button(
        build_cell,
        image=legend_icons.get("builds", ""),
        compound="right",
        padding=(8, 2),
        command=toggle_build_panel,
    )
    build_button.grid(row=0, column=0, sticky="ew")

    # Register features in strict 2-column incremental numbering order (1, 2 / 3, 4 / 5, 6 / 7, ...).
    register_feature(build_cell, build_button, lambda strings: strings["builds_close" if build_panel.winfo_manager() else "builds"])
    register_feature(hud_cell, hud_toggle, lambda strings: strings["hud"])
    register_feature(timers_cell, timers_toggle, lambda strings: strings["timers"])
    register_feature(timer_ht_cell, timer_ht_check, lambda strings: strings["timer_helltide"])
    register_feature(timer_boss_cell, timer_boss_check, lambda strings: strings["timer_boss"])
    register_feature(timer_legion_cell, timer_legion_check, lambda strings: strings["timer_legion"])
    register_feature(bag_grid_cell, bag_grid_check, lambda strings: strings["bag_grid"])
    register_feature(sidebar_build_cell, sidebar_build_check, lambda strings: strings["sidebar_build"])
    register_feature(sidebar_affix_cell, sidebar_affix_check, lambda strings: strings["sidebar_affix"])
    register_feature(gear_compare_cell, gear_compare_check, lambda strings: strings["gear_compare"])

    layers_title, layers_frame, sync_layers = make_collapsible_section(
        main_panel, layers_expanded, on_change=after_section_toggle,
        padx=section_padx, body_padding=section_body_pad,
    )
    configure_two_column_grid(layers_frame, "layer")

    layer_specs = (
        (chest_mystery_checked, "chest_mystery", toggle_map_layer, "chest_mystery"),
        (chest_steel_checked, "chest_steel", toggle_map_layer, "chest_steel"),
        (events_checked, "helltide_events", toggle_map_layer, "helltide_event"),
        (rituals_checked, "rituals", toggle_map_layer, "ritual"),
        (world_events_checked, "world_events", toggle_map_layer, "world_event"),
        (cellars_checked, "cellars", toggle_map_layer, "cellar"),
        (active_zone_checked, "active_zone_only", persist_settings, None),
    )
    layer_widgets = []
    for idx, (var, text_key, cmd, icon_key) in enumerate(layer_specs):
        cell, check = make_icon_checkbutton(layers_frame, var, cmd, icon_key)
        place_two_column_item(layers_frame, cell, idx, sticky="ew")
        layer_widgets.append((check, text_key))

    hotkeys_title, hotkeys_frame, sync_hotkeys_section = make_collapsible_section(
        main_panel, hotkeys_expanded, on_change=after_section_toggle,
        padx=section_padx, body_padding=section_body_pad,
    )
    # Same column contract as features/layers so the chord buttons line up with the right column.
    configure_two_column_grid(hotkeys_frame, "hotkey")
    hotkeys_toggle = ttk.Checkbutton(hotkeys_frame, variable=hotkeys_checked)
    hotkeys_toggle.grid(row=0, column=0, columnspan=3, sticky="w", padx=GRID_PADX, pady=(0, GRID_PADY))
    hotkey_rows = {}
    for offset, key in enumerate(("toggle_overlay", "toggle_map"), start=1):
        name_label = ttk.Label(hotkeys_frame)
        name_label.grid(row=offset, column=0, sticky="w", padx=GRID_PADX, pady=GRID_PADY)
        button_cell = ttk.Frame(hotkeys_frame)
        button_cell.grid(row=offset, column=2, sticky="w", padx=GRID_PADX, pady=GRID_PADY)
        chord_btn = ttk.Button(button_cell, width=HOTKEY_CHORD_WIDTH)
        chord_btn.grid(row=0, column=0, sticky="w")
        reset_btn = ttk.Button(button_cell, width=HOTKEY_RESET_WIDTH)
        reset_btn.grid(row=0, column=1, sticky="w", padx=(GRID_PADX, 0))
        hotkey_rows[key] = (name_label, chord_btn, reset_btn)
    hotkeys_status = ttk.Label(hotkeys_frame)
    hotkeys_status.grid(
        row=len(hotkey_rows) + 1, column=0, columnspan=3,
        sticky="w", padx=GRID_PADX, pady=(GRID_PADY, 0),
    )
    capture_scheme_row = ttk.Frame(main_panel)
    capture_scheme_row.pack(anchor="w", fill="x", padx=section_padx, pady=(GRID_PADY, 0))
    capture_scheme_label_widget = ttk.Label(capture_scheme_row)
    capture_scheme_label_widget.pack(side="left")
    capture_scheme_combo = ttk.Combobox(capture_scheme_row, state="readonly", width=16)
    capture_scheme_combo.pack(side="left", padx=(GRID_PADX, 0))
    capture_scheme_hint_label = ttk.Label(main_panel, wraplength=CONTROL_W - 2 * section_padx, justify="left")
    capture_scheme_hint_label.pack(anchor="w", padx=section_padx, pady=(GRID_PADY, 0))
    capture_fallback_label = ttk.Label(main_panel, wraplength=CONTROL_W - 2 * section_padx, justify="left")
    capture_fallback_label.pack(anchor="w", padx=section_padx)
    capture_mode_label = ttk.Label(main_panel)
    capture_mode_label.pack(anchor="w", padx=section_padx, pady=(GRID_PADY, round(6 * dpi_scale)))

    overlay = Overlay(root)
    timer_store = EventTimerStore()
    stopping = threading.Event()
    overlay_visible = threading.Event()
    overlay_visible.set()
    diagnostic_state = {"open": False, "errors": {}}
    test_deadline = test_until = 0.0
    test_window = None
    test_game = False

    def start_overlay_test():
        nonlocal test_deadline, test_until, test_window
        test_deadline, test_until = time.monotonic() + 30, 0.0
        test_window = None
        diagnostic_state["test"] = ("armed", None)

    def open_diagnostics():
        show_diagnostics(root, language.get() == "English", VERSION, diagnostic_state,
                         start_overlay_test, overlay_visible.is_set)
    map_labels_enabled = threading.Event()
    map_labels_enabled.set()
    updates = queue.Queue(maxsize=1)
    message = (None, None, [], "starting")
    hotkey_service = HotkeyService()
    capture_key = {"name": None}
    capture_bind_id = {"id": None}
    # Sticky status key shown by refresh_language: "conflict" | None
    hotkey_note = {"key": None}

    def refresh_hotkey_rows(strings=None):
        strings = strings or TEXT[language.get()]
        for key, (name_label, chord_btn, reset_btn) in hotkey_rows.items():
            name_label.configure(text=strings[f"hotkey_{key}"])
            if capture_key["name"] == key:
                chord_btn.configure(text="...")
            else:
                chord_btn.configure(text=format_hotkey_label(hotkey_specs[key]))
            reset_btn.configure(text=strings["hotkey_reset"])

    def show_about():
        strings = TEXT[language.get()]
        dialog = tk.Toplevel(root)
        dialog.title(strings["about_title"])
        dialog.transient(root)
        dialog.resizable(False, False)
        body = ttk.Frame(dialog, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="D4Tools", font=tkfont.nametofont("TkDefaultFont")).pack(anchor="w")
        ttk.Label(body, text=strings["version"].format(VERSION)).pack(anchor="w", pady=(4, 0))
        ttk.Label(body, text=strings["free"]).pack(anchor="w", pady=(2, 0))
        ttk.Label(body, text=strings["about_blurb"], wraplength=round(360 * dpi_scale), justify="left").pack(
            anchor="w", pady=(10, 0)
        )
        ttk.Label(body, text=COPYRIGHT).pack(anchor="w", pady=(10, 0))
        actions = ttk.Frame(body)
        actions.pack(fill="x", pady=(14, 0))
        ttk.Button(actions, text=strings["about_open_repo"], command=lambda: webbrowser.open(REPOSITORY)).pack(
            side="left"
        )
        ttk.Button(actions, text=strings["about_close"], command=dialog.destroy).pack(side="right")
        dialog.update_idletasks()
        dialog.geometry(f"+{root.winfo_rootx() + 40}+{root.winfo_rooty() + 60}")
        dialog.grab_set()
        dialog.focus_set()

    update_check_busy = {"on": False}

    def present_update_result(result):
        """Show the manual update-check result."""
        if not root.winfo_exists():
            return
        strings = TEXT[language.get()]
        status = result.get("status")
        if status == "update":
            latest = result.get("latest") or ""
            if messagebox.askyesno(
                strings["menu_check_updates"],
                strings["update_available"].format(latest, VERSION),
                parent=root,
            ):
                webbrowser.open(result.get("url") or REPOSITORY)
            return
        if status == "current":
            latest = result.get("latest") or VERSION
            messagebox.showinfo(
                strings["menu_check_updates"],
                strings["update_current"].format(latest),
                parent=root,
            )
            return
        messagebox.showwarning(
            strings["menu_check_updates"],
            strings["update_failed"].format(result.get("message") or "unknown"),
            parent=root,
        )

    def check_for_updates():
        if update_check_busy["on"]:
            return
        update_check_busy["on"] = True
        root.config(cursor="watch")
        root.update_idletasks()

        def worker():
            try:
                result = check_latest_release(VERSION)
            except Exception as exc:
                logging.info("Update check failed: %s", exc)
                result = {"status": "error", "message": str(exc)}

            def show():
                update_check_busy["on"] = False
                try:
                    root.config(cursor="")
                except tk.TclError:
                    return
                present_update_result(result)

            try:
                root.after(0, show)
            except tk.TclError:
                update_check_busy["on"] = False

        threading.Thread(target=worker, name="d4tools-update-check", daemon=True).start()

    def choose_language(name):
        language.set(name)
        english_ui["value"] = name == "English"
        refresh_language()
        persist_settings()
        try:
            preference.write_text(name, encoding="utf-8")
        except OSError:
            logging.warning("Could not save language preference", exc_info=True)

    def rebuild_menubar(strings):
        file_menu.delete(0, "end")
        help_menu.delete(0, "end")
        language_menu.delete(0, "end")
        for name in TEXT:
            language_menu.add_radiobutton(
                label=name,
                variable=language,
                value=name,
                command=lambda chosen=name: choose_language(chosen),
            )
        file_menu.add_cascade(label=strings["menu_language"], menu=language_menu)
        file_menu.add_separator()
        file_menu.add_command(label=strings["menu_exit"], command=root.destroy)
        help_menu.add_command(label=strings["menu_check_updates"], command=check_for_updates)
        help_menu.add_command(label=strings["menu_diagnostics"], command=open_diagnostics)
        help_menu.add_separator()
        help_menu.add_command(label=strings["menu_about"], command=show_about)
        menubar.delete(0, "end")
        menubar.add_cascade(label=strings["menu_file"], menu=file_menu)
        menubar.add_cascade(label=strings["menu_help"], menu=help_menu)

    def choose_capture_scheme(_event=None):
        strings = TEXT[language.get()]
        scheme = capture_scheme_from_label(strings, capture_scheme_combo.get())
        if scheme == capture_scheme_state["value"]:
            capture_scheme_hint_label.configure(text=capture_scheme_hint(strings, scheme))
            return
        previous = capture_scheme_state["value"]
        capture_scheme_state["value"] = scheme
        logging.info("[D4Tools][Capture] 采集方案选择更新 scheme=%s->%s", previous, scheme)
        persist_settings()
        capture_scheme_hint_label.configure(text=capture_scheme_hint(strings, scheme))

    capture_scheme_combo.bind("<<ComboboxSelected>>", choose_capture_scheme)

    def refresh_language():
        strings = TEXT[language.get()]
        root.title(strings["title"])
        rebuild_menubar(strings)
        features_title.configure(text=strings["features"])
        layers_title.configure(text=strings["map_layers"])
        hotkeys_title.configure(text=strings["hotkeys"])
        hotkeys_toggle.configure(text=strings["hotkeys_enabled"])
        refresh_hotkey_rows(strings)
        if capture_key["name"]:
            hotkeys_status.configure(text=strings["hotkey_listening"])
        elif hotkey_note["key"] == "failed" or hotkey_service.failed:
            hotkeys_status.configure(text=strings["hotkeys_failed"])
        elif hotkey_note["key"] == "conflict":
            hotkeys_status.configure(text=strings["hotkey_conflict"])
        else:
            hotkeys_status.configure(text="")
        capture_scheme_label_widget.configure(text=strings["capture_scheme"])
        capture_scheme_combo.configure(values=[capture_scheme_label(strings, scheme) for scheme in CAPTURE_SCHEMES])
        capture_scheme_combo.set(capture_scheme_label(strings, capture_scheme_state["value"]))
        capture_scheme_hint_label.configure(text=capture_scheme_hint(strings, capture_scheme_state["value"]))
        capture_fallback_label.configure(
            text=capture_fallback_text(strings, diagnostic_state.get("capture_fallback")),
        )
        capture_mode_label.configure(
            text=capture_mode_text(strings, diagnostic_state.get("capture_mode"), diagnostic_state.get("capture_latency_ms")),
        )
        for number, widget, text_builder in feature_entries:
            suffix = " " if widget is build_button else ""
            widget.configure(text=f"{number}. {text_builder(strings)}{suffix}")
        for check, text_key in layer_widgets:
            check.configure(text=strings[text_key])
        root.update_idletasks()
        sync_left_scroll()
        # Language switches change label widths; grow the window if icons would clip.
        if not build_panel.winfo_manager():
            need_w, need_h = measure_control_size()
            cur_w = max(root.winfo_width(), 1)
            cur_h = max(root.winfo_height(), 1)
            if cur_w < need_w or cur_h < need_h:
                root.geometry(f"{max(cur_w, need_w)}x{max(cur_h, need_h)}")

    def on_ui(callback):
        """Marshal hotkey callbacks onto the Tk thread."""
        try:
            root.after(0, callback)
        except tk.TclError:
            pass

    def toggle_overlay_visibility():
        if overlay_visible.is_set():
            overlay_visible.clear()
        else:
            overlay_visible.set()

    def toggle_map_labels():
        if map_labels_enabled.is_set():
            map_labels_enabled.clear()
        else:
            map_labels_enabled.set()

    def cancel_hotkey_capture(restart=True):
        name = capture_key["name"]
        capture_key["name"] = None
        bind_id = capture_bind_id["id"]
        capture_bind_id["id"] = None
        if bind_id is not None:
            try:
                root.unbind("<KeyPress>", bind_id)
            except tk.TclError:
                pass
        try:
            root.grab_release()
        except tk.TclError:
            pass
        if restart and hotkeys_checked.get():
            restart_hotkeys()
        else:
            refresh_language()
        return name

    def on_hotkey_capture(event):
        target = capture_key["name"]
        if not target:
            return None
        keysym = str(event.keysym or "").lower()
        strings = TEXT[language.get()]
        if keysym == "escape":
            cancel_hotkey_capture(restart=True)
            return "break"
        try:
            chord = hotkey_from_tk_event(event)
        except ValueError as exc:
            message = str(exc)
            if "modifier" in message:
                hotkeys_status.configure(text=strings["hotkey_need_modifier"])
            else:
                hotkeys_status.configure(text=strings["hotkey_unsupported"])
            return "break"
        if chord is None:
            return "break"
        for other, spec in hotkey_specs.items():
            if other != target and spec == chord:
                hotkeys_status.configure(text=strings["hotkey_conflict"])
                return "break"
        hotkey_specs[target] = chord
        cancel_hotkey_capture(restart=True)
        return "break"

    def begin_hotkey_capture(name):
        if capture_key["name"] == name:
            cancel_hotkey_capture(restart=True)
            return
        cancel_hotkey_capture(restart=False)
        hotkey_service.stop()
        capture_key["name"] = name
        capture_bind_id["id"] = root.bind("<KeyPress>", on_hotkey_capture, add="+")
        try:
            root.grab_set()
            root.focus_force()
        except tk.TclError:
            pass
        refresh_language()

    def reset_hotkey(name):
        cancel_hotkey_capture(restart=False)
        candidate = DEFAULT_BINDINGS[name]
        if first_hotkey_conflict({**hotkey_specs, name: candidate}) is not None:
            # Capture may have stopped the service — restore previous bindings.
            restart_hotkeys(note="conflict")
            return
        hotkey_specs[name] = candidate
        restart_hotkeys(note=None)

    def restart_hotkeys(note=None):
        if not hotkeys_checked.get():
            hotkey_service.stop()
            hotkey_note["key"] = None
            persist_settings()
            refresh_language()
            return
        # Repair duplicates before stop so capture/reset cannot leave hotkeys dead.
        repaired = resolve_hotkey_conflicts(hotkey_specs)
        hotkey_service.stop()
        hotkey_service.bind(1, hotkey_specs["toggle_overlay"], lambda: on_ui(toggle_overlay_visibility), "toggle_overlay")
        hotkey_service.bind(2, hotkey_specs["toggle_map"], lambda: on_ui(toggle_map_labels), "toggle_map")
        started = hotkey_service.start()
        if (sys.platform == "win32" and not started) or hotkey_service.failed:
            # Keep preference enabled so the next launch retries; registration beats conflict text.
            hotkey_note["key"] = "failed"
        elif note is not None:
            hotkey_note["key"] = note
        elif repaired:
            hotkey_note["key"] = "conflict"
        else:
            hotkey_note["key"] = None
        persist_settings()
        refresh_language()

    for key, (_name_label, chord_btn, reset_btn) in hotkey_rows.items():
        chord_btn.configure(command=lambda name=key: begin_hotkey_capture(name))
        reset_btn.configure(command=lambda name=key: reset_hotkey(name))
    hotkeys_toggle.configure(command=restart_hotkeys)
    refresh_language()
    if hotkeys_checked.get():
        restart_hotkeys()
    root.after_idle(apply_default_window_size)

    def publish(*result):
        try:
            updates.get_nowait()
        except queue.Empty:
            pass
        updates.put_nowait(result)

    def run():
        try:
            work(
                publish,
                stopping,
                lambda: active_build,
                map_enabled,
                hud_enabled,
                timers_enabled,
                selected_build_aspects=lambda: active_build_aspects,
                english_enabled=lambda: english_ui["value"],
                bag_grid_enabled=bag_grid_enabled,
                sidebar_build_enabled=sidebar_build_enabled,
                gear_compare_enabled=gear_compare_enabled,
                diagnostic_state=diagnostic_state,
                overlay_visible=overlay_visible,
                capture_scheme=lambda: capture_scheme_state["value"],
            )
        except Exception as exc:
            diagnostic_state["worker_error"] = True
            diagnostic_state["errors"]["recognition_worker"] = type(exc).__name__
            logging.exception("Overlay stopped")
            publish(None, None, [], "failed", CACHE / "overlay.log")

    next_frame = time.monotonic()
    next_render_retry = 0.0

    def poll():
        nonlocal message, next_frame, next_render_retry, test_deadline, test_until, test_window, test_game
        try:
            message = updates.get_nowait()
        except queue.Empty:
            pass
        game, bounds, markers, key, *values = message
        build_info = active_build_aspects
        english = language.get() == "English"
        capture_fallback_label.configure(
            text=capture_fallback_text(TEXT[language.get()], diagnostic_state.get("capture_fallback")),
        )
        capture_mode_label.configure(
            text=capture_mode_text(TEXT[language.get()], diagnostic_state.get("capture_mode"), diagnostic_state.get("capture_latency_ms")),
        )
        world_legend_added = False
        current_window = foreground()
        if not overlay_visible.is_set():
            bounds, markers = None, []
        elif game != current_window:
            bounds, markers = None, []
        elif key not in {"skill_targets", "paragon_targets"}:
            filtered = []
            enabled_map_kinds = {
                "worm": worms_checked.get(),
                "chest_mystery": chest_mystery_checked.get(),
                "chest_steel": chest_steel_checked.get(),
                "helltide_event": events_checked.get(),
                "ritual": rituals_checked.get(),
                "world_event": world_events_checked.get(),
                "cellar": cellars_checked.get(),
            }
            zone_filter = timer_store.active_helltide_zones() if active_zone_checked.get() else None
            map_visible_count = 0
            for mark in markers:
                if len(mark) == 4 and isinstance(mark[3], tuple):
                    tag = mark[3][0]
                    if tag == "map":
                        if not map_labels_enabled.is_set():
                            continue
                        _, kind, region = mark[3]
                        in_zone = zone_filter is None or kind not in HELLTIDE_MARKER_KINDS or region in zone_filter
                        if enabled_map_kinds.get(kind) and in_zone:
                            filtered.append((mark[0], mark[1], mark[2], ("map", kind)))
                            map_visible_count += 1
                    elif tag == "timers":
                        if timers_enabled.is_set():
                            entries = timer_store.snapshot(
                                english=english,
                                show_helltide=timer_helltide.get(),
                                show_boss=timer_boss.get(),
                                show_legion=timer_legion.get(),
                            )
                            if entries:
                                filtered.append((mark[0], mark[1], mark[2], ("timers", mark[3][1], entries)))
                    elif tag in {"icon_label", "icon_watch"}:
                        filtered.append(mark)
                    elif tag == "gear_compare":
                        if gear_compare_checked.get():
                            filtered.append(mark)
                    elif tag == "sidebar_build":
                        tab_kind, panel_data, tooltip_box = mark[3][1:4]
                        filtered.append((
                            mark[0], mark[1], mark[2],
                            ("sidebar_build", tab_kind, panel_data, tooltip_box, bool(sidebar_affix_checked.get())),
                        ))
                    elif hud_enabled.is_set():
                        filtered.append(mark)
                elif map_labels_enabled.is_set() and worms_checked.get():
                    filtered.append(mark)
            if key in {"world", "mini"} and len(values) >= 2:
                values = (values[0], map_visible_count, *values[2:])
            if key == "world" and bounds and map_labels_enabled.is_set():
                strings = TEXT[language.get()]
                legend_items = []
                for kind, label_key in (
                    ("worm", "worms"),
                    ("chest_mystery", "chest_mystery"),
                    ("chest_steel", "chest_steel"),
                    ("helltide_event", "helltide_events"),
                    ("ritual", "rituals"),
                    ("world_event", "world_events"),
                    ("cellar", "cellars"),
                ):
                    if enabled_map_kinds.get(kind):
                        legend_items.append((kind, strings[label_key]))
                if legend_items:
                    filtered.append((0, 0, 0, ("legend", tuple(legend_items))))
                    world_legend_added = True
            markers = filtered
        if bounds and overlay_visible.is_set() and build_info and build_info.get("duplicates"):
            scale = bounds[3] / 720
            alert_size = overlay_px(bounds[3], 11.5, floor=11)
            prefix = "⚠ Duplicate aspect: " if english else "⚠ 威能重复冲突："
            alert_y = round(18 * scale)
            if world_legend_added:
                alert_y = round(bounds[3] * WORLD_MAP_HEADER_BOTTOM) + round(6 * scale)
            markers = list(markers) + [(
                round(18 * scale), alert_y, alert_size,
                ("conflict", prefix + ", ".join(build_info["duplicates"])),
            )]
        now = time.monotonic()
        testing = False
        if test_deadline:
            if test_window != current_window:
                test_window = current_window
                test_game = is_game_process(window_process(current_window)[0])
            test_bounds = client_bounds(current_window) if test_game else None
            if test_bounds and now < test_deadline:
                if not test_until:
                    test_until = now + 5
                    test_deadline = test_until
                    next_render_retry = 0
                bounds = test_bounds
                text = "D4Tools · Overlay test" if english else "D4Tools · 浮层测试"
                size = overlay_px(bounds[3], 18, floor=16)
                markers = [(24, round(bounds[3] * .3), size, ("diagnostic_test", text))]
                testing = True
            elif now >= test_deadline:
                if not test_until:
                    diagnostic_state["test"] = ("timeout", None)
                test_deadline = 0.0
        if (overlay.bounds != bounds or markers != poll.markers) and (not bounds or now >= next_render_retry):
            try:
                overlay.render(bounds, markers)
            except (OSError, RuntimeError) as exc:
                error = getattr(exc, "winerror", None)
                diagnostic_state["render"] = ("failed", error)
                diagnostic_state["errors"]["render"] = error if error is not None else type(exc).__name__
                if testing:
                    diagnostic_state["test"] = ("failed", error)
                logging.exception("Overlay render failed")
                next_render_retry = now + 1
            else:
                poll.markers = markers
                if markers:
                    diagnostic_state["render"] = ("ok", None)
                if testing:
                    diagnostic_state["test"] = ("shown", None)
        next_frame += RENDER_INTERVAL
        now = time.monotonic()
        if next_frame <= now:
            next_frame = now + RENDER_INTERVAL
        root.after(max(1, round((next_frame - now) * 1000)), poll)

    poll.markers = []
    high_resolution_timer = begin_timer_period(1) == 0
    timer_store.start()
    threading.Thread(target=run, daemon=True).start()
    root.after_idle(poll)
    close_prompt_open = {"on": False}
    close_state = {"action": saved_close_action(prefs.get("close_action", ""))}

    def save_close_action(action):
        prefs["close_action"] = action
        save_settings(settings_path, prefs)

    close_state["save"] = save_close_action

    def show_from_tray():
        tray.hide()
        root.deiconify()
        root.lift()
        root.focus_force()

    def hide_to_tray():
        if tray.show():
            root.withdraw()
            return
        logging.warning("[UI] 托盘不可用，改为最小化到任务栏")
        root.iconify()

    tray_strings = TEXT[language.get()]
    tray = TrayIcon(
        asset_path("logo.ico"),
        "D4Tools",
        tray_strings["tray_show"],
        tray_strings["tray_quit"],
        lambda: root.after(0, show_from_tray),
        lambda: root.after(0, root.destroy),
    )
    root.protocol(
        "WM_DELETE_WINDOW",
        lambda: request_app_close(root, language, dpi_scale, close_prompt_open, close_state, hide_to_tray),
    )
    try:
        root.mainloop()
    finally:
        tray.close()
        stopping.set()
        hotkey_service.stop()
        timer_store.close()
        overlay.close()
        if high_resolution_timer:
            end_timer_period(1)


if __name__ == "__main__":
    main()
