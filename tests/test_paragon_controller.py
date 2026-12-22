from concurrent.futures import Future
from pathlib import Path
import sys

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from paragon_highlight import ParagonTracking, locate_boards, paragon_view_shift, visible_paragon_markers


def board_image():
    image = np.full((360, 640), 24, dtype=np.uint8)
    rng = np.random.default_rng(17)
    for y in range(44, 317, 14):
        for x in range(150, 610, 14):
            if rng.random() > .84:
                continue
            cv2.circle(image, (x, y), 5, int(rng.integers(69, 210)), 1)
            cv2.line(image, (x-2, y-2), (x+int(rng.integers(0, 4)), y+2), int(rng.integers(90, 220)), 1)
    return image


def controller_ui(image):
    covered = image.copy()
    cv2.rectangle(covered, (130, 85), (346, 211), 40, -1)
    cv2.rectangle(covered, (130, 85), (346, 211), 215, 2)
    for y in range(103, 189, 13):
        cv2.line(covered, (138, y), (316 - (y % 31), y), 215, 2)
    cx, cy = 375, 180
    for u, v in [(0, -16), (16, 0), (0, 16), (-16, 0)]:
        p = np.array([(cx+u, cy+v), (cx+v//3+u//2, cy-u//3+v//2),
                      (cx-v//3+u//2, cy+u//3+v//2)])
        cv2.polylines(covered, [p], True, 255, 2)
    return covered


def test_controller_focus_and_tooltip_do_not_move_locked_board_or_draw_over_card():
    before = board_image()
    after = controller_ui(before)
    marks = [(248., 128., 5.), (374., 184., 6.), (486., 240., 5.), (570., 268., 5.)]
    tracker = ParagonTracking()
    try:
        tracker.image, tracker.markers = before, marks
        tracker.next_search = 999.
        assert tracker.update(after, (), 1., False) == marks[2:]
        assert tracker.update(before, (), 2., False) == marks
    finally:
        tracker.close()


def test_sparse_node_survives_dimming_but_not_a_flat_tooltip():
    board = np.full((360, 640), 24, dtype=np.uint8)
    cv2.circle(board, (400, 180), 7, 175, 1)
    marks = [(400., 180., 10.)]
    dimmed = board - 8
    assert visible_paragon_markers(board, dimmed, marks, (0., 0.), False) == marks
    dimmed[160:200, 380:420] = 16
    assert visible_paragon_markers(board, dimmed, marks, (0., 0.), False) == []


def test_delayed_board_lock_tracks_real_pan_with_controller_overlay():
    before = board_image()
    translated = cv2.warpAffine(before, np.float32([[1, 0, 8], [0, 1, -5]]), (640, 360), borderValue=24)
    after = controller_ui(translated)
    tracker = ParagonTracking()
    try:
        marks = [(248., 128., 5.), (486., 240., 5.), (570., 268., 5.)]
        pending = Future()
        pending.set_result(marks)
        tracker.pending = pending, tracker.generation, before
        tracker.next_search = 999.
        shown = tracker.update(after, (), 1., False)
        assert len(shown) == 2
        assert np.allclose(np.array(shown)[:, :2], [[494, 235], [578, 263]], atol=.7)
    finally:
        tracker.close()


def test_no_board_evidence_does_not_display_stale_marks():
    before = board_image()
    other = np.random.default_rng(9).integers(0, 255, before.shape, dtype=np.uint8)
    assert paragon_view_shift(before, other, False) is None
    assert visible_paragon_markers(before, other, [(400., 180., 5.)], (0., 0.), False) == []


def _draw_paragon_hint_boxes(image, marks):
    boxed = image.copy()
    for x, y, radius in marks:
        cx, cy, half = round(x), round(y), max(2, round(radius))
        cv2.rectangle(boxed, (cx - half, cy - half), (cx + half, cy + half), 210, 2)
    return boxed


def test_overlay_hint_boxes_do_not_hide_paragon_markers():
    before = np.full((360, 640), 24, dtype=np.uint8)
    step = 10
    radius = step * .41
    marks = [(300., 180., radius), (320., 180., radius), (340., 180., radius)]
    for x, y, _r in marks:
        cv2.circle(before, (round(x), round(y)), 3, 160, 1)
    boxed = _draw_paragon_hint_boxes(before, marks)
    assert visible_paragon_markers(before, boxed, marks, (0., 0.), False) == marks
    # Native tooltip covering one node must still hide that marker.
    cv2.rectangle(boxed, (310, 170), (330, 190), 40, -1)
    assert visible_paragon_markers(before, boxed, marks, (0., 0.), False) == [marks[0], marks[2]]


def _glyph_board():
    board = np.full((360, 640), 22, dtype=np.uint8)
    rng = np.random.default_rng(11)
    cells = [(r, c) for r in range(11) for c in range(11) if abs(r - 5) + abs(c - 5) <= 6]
    targets = [(2, 5), (5, 2), (5, 8), (8, 5), (5, 5)]
    ox, oy, step = 445.0, 102.0, 10.0
    for r, c in cells:
        x, y = round(ox + c * step), round(oy + r * step)
        cv2.circle(board, (x, y), 4, 185, -1)
        cv2.line(board, (x - 2, y - 1), (x + 2, y + 1), int(rng.integers(40, 90)), 1)
    return board, [(cells, targets)]


def _capture_overlay_boxes(base, marks):
    """Simulate a 1080p capture that still contains the gold hint boxes, then shrink to tracking size."""
    height, width = 1080, 1920
    big = cv2.resize(base, (width, height), interpolation=cv2.INTER_LINEAR)
    color = cv2.cvtColor(big, cv2.COLOR_GRAY2BGR)
    sx, sy = width / base.shape[1], height / base.shape[0]
    gold = (0x65, 0xCA, 0xFF)
    for x, y, radius in marks:
        rad = radius * min(sx, sy)
        cv2.rectangle(
            color,
            (round(x * sx - rad), round(y * sy - rad)),
            (round(x * sx + rad), round(y * sy + rad)),
            gold, 3, cv2.LINE_AA,
        )
    gray = cv2.cvtColor(color, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, (base.shape[1], base.shape[0]), interpolation=cv2.INTER_AREA)


def test_glyph_nodes_keep_hints_when_capture_includes_overlay_boxes():
    board, boards = _glyph_board()
    tracker = ParagonTracking()
    shown = []
    last = []
    try:
        for i in range(12):
            frame = board if not last else _capture_overlay_boxes(board, last)
            marks = tracker.update(frame, boards, i / 30, True)
            if tracker.pending is not None:
                tracker.pending[0].result(timeout=2)
                marks = tracker.update(frame, boards, i / 30, True)
            last = marks
            shown.append(len(marks))
    finally:
        tracker.close()
    locked = shown[1:]
    assert locked
    assert all(count == locked[0] and count > 0 for count in locked)


def test_locked_paragon_hints_stay_visible_when_capture_includes_overlay_boxes():
    board = np.full((360, 640), 22, dtype=np.uint8)
    step = 10.0
    ox, oy = 445.0, 102.0
    cells = [(r, c) for r in range(11) for c in range(11) if abs(r - 5) + abs(c - 5) <= 6]
    targets = [(2, 5), (5, 2), (5, 8), (8, 5), (5, 5)]
    for r, c in cells:
        cv2.circle(board, (round(ox + c * step), round(oy + r * step)), 4, 185, -1)
    boards = [(cells, targets)]
    tracker = ParagonTracking()
    shown = []
    last = []
    try:
        for i in range(12):
            frame = board if not last else _draw_paragon_hint_boxes(board, last)
            marks = tracker.update(frame, boards, i / 60, True)
            if tracker.pending is not None:
                tracker.pending[0].result(timeout=2)
            last = marks
            shown.append(len(marks))
    finally:
        tracker.close()
    locked = shown[1:]
    assert locked
    assert all(count == locked[0] and count > 0 for count in locked)


def test_ctrl_grid_outline_around_nodes_does_not_hide_paragon_markers():
    before = np.full((360, 640), 24, dtype=np.uint8)
    step = 10
    radius = step * .41
    marks = [(300., 180., radius), (320., 180., radius), (340., 180., radius)]
    for x, y, _r in marks:
        cv2.circle(before, (round(x), round(y)), 3, 160, 1)
    ctrl_held = before.copy()
    for x, y, _r in marks:
        cx, cy = round(x), round(y)
        cv2.rectangle(ctrl_held, (cx - step // 2, cy - step // 2), (cx + step // 2, cy + step // 2), 190, 1)
    assert visible_paragon_markers(before, ctrl_held, marks, (0., 0.), False) == marks
    # A solid tooltip covering one node must still hide that marker.
    cv2.rectangle(ctrl_held, (310, 170), (330, 190), 40, -1)
    assert visible_paragon_markers(before, ctrl_held, marks, (0., 0.), False) == [marks[0], marks[2]]


def test_locate_boards_prefers_full_aligned_board_over_shifted_edge_overlap():
    # Asymmetric 15x15 Paragon-like board with internal empty holes (~105 nodes)
    cells = []
    for r in range(15):
        for c in range(15):
            if abs(r - 7) + abs(c - 7) <= 7 and not (3 <= r <= 5 and 2 <= c <= 4) and not (9 <= r <= 12 and 10 <= c <= 12):
                cells.append((r, c))
            elif r == 0 and 4 <= c <= 10:
                cells.append((r, c))
            elif c == 0 and 5 <= r <= 9:
                cells.append((r, c))
    cells = sorted(set(cells))
    targets = [(0, 6), (4, 7), (7, 3), (7, 11), (11, 7)]
    board = np.full((360, 640), 22, dtype=np.uint8)
    step = 10.0
    ox, oy = 445.0, 102.0
    # Drop ~15% of nodes to mimic missed HoughCircles detections (allocated/glyph/legendary nodes).
    rng = np.random.default_rng(7)
    for r, c in cells:
        if (r, c) not in targets and rng.random() < 0.15:
            continue
        cv2.circle(board, (round(ox + c * step), round(oy + r * step)), 4, 185, -1)
    markers = locate_boards(board, [(cells, targets)], sidebar=True)
    assert len(markers) == len(targets)
    for (x, y, _radius), (tr, tc) in zip(markers, targets):
        assert abs(x - (ox + tc * step)) < 2.5
        assert abs(y - (oy + tr * step)) < 2.5
