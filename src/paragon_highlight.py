"""Align D2Core board layouts to the visible in-game Paragon grid."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import cv2
import numpy as np

from skill_highlight import abilities_tab_active, ability_x, unchanged_fraction

PATCH_DIFF_LEVEL = 24
PATCH_CHANGE_FRACTION = 0.22
CORE_MATCH_MIN = 0.70
CORE_FLAT_STD = 1.0
CORE_RADIUS_RATIO = 0.75
CORE_MIN_SIDE = 2
CORE_MIN_CONTRAST = 12
CORE_CONTRAST_KEEP_RATIO = 0.35
HINT_BOX_CORE_INSET = 2
MARKER_PAD_MIN = 2


class ParagonTracking:
    def __init__(self):
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="paragon")
        self.pending = None
        self.reset()

    def reset(self):
        self.generation = object()
        self.image = None
        self.markers = []
        self.next_search = 0

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)

    def update(self, image, boards, now, sidebar):
        if self.pending is not None and self.pending[0].done():
            future, generation, reference = self.pending
            self.pending = None
            marks = future.result()
            if generation is self.generation and reference.shape == image.shape:
                # A late board search may describe a view before a controller pan.
                # Accept only frames with independent agreement outside the focus UI.
                shift = paragon_view_shift(reference, image, sidebar)
                if shift is not None and (marks or not self.markers):
                    self.image, self.markers = reference, marks

        displayed = []
        changed = False
        if self.markers:
            if self.image is None or self.image.shape != image.shape:
                self.image, self.markers = None, []
            else:
                shift = paragon_view_shift(self.image, image, sidebar)
                if shift is not None:
                    displayed = visible_paragon_markers(self.image, image, self.markers, shift, sidebar)
                    changed = max(map(abs, shift)) > .75
                else:
                    # Don't display the old positions on an unverified canvas.
                    changed = True
        if self.pending is None and (not self.markers or changed) and now >= self.next_search:
            self.pending = self.executor.submit(locate_boards, image, boards, sidebar), self.generation, image
            # Hold longer between searches once a board lock is stable.
            self.next_search = now + (.12 if not self.markers else .55)
        return displayed


def paragon_view_shift(reference, image, sidebar):
    """Verify board travel from surviving corners, not from the focus/tooltip card."""
    left, top, right, bottom = board_bounds(reference.shape, sidebar)
    before = reference[top:bottom, left:right]
    after = image[top:bottom, left:right]
    if min(before.shape) < 24:
        return None
    stable = unchanged_fraction(before, after)
    if stable >= .72:
        return 0.0, 0.0

    points = cv2.goodFeaturesToTrack(before, 100, .016, 7, blockSize=5)
    if points is not None and len(points) >= 8:
        lk = dict(winSize=(19, 19), maxLevel=2)
        forward, good, err = cv2.calcOpticalFlowPyrLK(before, after, points, None, **lk)
        if forward is not None:
            back, good_back, _ = cv2.calcOpticalFlowPyrLK(after, before, forward, None, **lk)
            if back is not None:
                src = points.reshape(-1, 2)
                dst = forward.reshape(-1, 2)
                keep = ((good.ravel() != 0) & (good_back.ravel() != 0)
                        & (err.ravel() < 20) & (np.linalg.norm(back.reshape(-1, 2) - src, axis=1) < 1.25)
                        & (dst[:, 0] > 5) & (dst[:, 1] > 5)
                        & (dst[:, 0] < before.shape[1] - 5) & (dst[:, 1] < before.shape[0] - 5))
                starts = src[keep]
                delta = dst[keep] - starts
                if len(delta) >= 8:
                    proximity = np.max(np.abs(delta[:, None] - delta[None, :]), axis=2) <= 1.6
                    winners = proximity[int(proximity.sum(axis=1).argmax())]
                    if np.count_nonzero(winners) >= max(8, .62 * len(delta)):
                        spread = np.ptp(starts[winners], axis=0)
                        dx, dy = map(float, np.median(delta[winners], axis=0))
                        if min(spread) >= 14 and max(spread) >= 30 and max(abs(dx), abs(dy)) < 35:
                            return (0.0, 0.0) if max(abs(dx), abs(dy)) < .75 else (dx, dy)
    # A static board may be largely hidden by a card. Leave independently
    # stationary patches in place rather than using motion from the card.
    return (0.0, 0.0) if stable >= .26 else None


def _core_matches(before, after):
    """Return True when the node core still looks like the locked reference."""
    if before.size == 0 or after.shape != before.shape:
        return False
    before_std = float(before.std())
    after_std = float(after.std())
    if before_std < CORE_FLAT_STD:
        return after_std < CORE_FLAT_STD and abs(float(after.mean()) - float(before.mean())) <= PATCH_DIFF_LEVEL
    if min(before.shape) < 2:
        return float(np.mean(np.abs(before.astype(np.int16) - after.astype(np.int16)))) <= PATCH_DIFF_LEVEL
    score = cv2.matchTemplate(after.astype(np.float32), before.astype(np.float32), cv2.TM_CCOEFF_NORMED)[0, 0]
    return bool(np.isfinite(score) and float(score) >= CORE_MATCH_MIN)


def visible_paragon_markers(reference, image, markers, shift, sidebar):
    """Omit markers when the local node patch is covered by native focus UI."""
    dx, dy = shift
    left, top, right, bottom = board_bounds(image.shape, sidebar)
    if dx or dy:
        transform = np.float32([[1, 0, dx], [0, 1, dy]])
        aligned = cv2.warpAffine(reference, transform, (image.shape[1], image.shape[0]))
    else:
        aligned = reference
    diff = cv2.absdiff(aligned, image)
    visible = []
    for x, y, radius in markers:
        px, py = x + dx, y + dy
        if not (left + radius < px < right - radius and top + radius < py < bottom - radius):
            continue
        cx, cy = round(px), round(py)
        pad = max(MARKER_PAD_MIN, round(radius + 1))
        area = np.s_[max(top, cy-pad):min(bottom, cy+pad+1), max(left, cx-pad):min(right, cx+pad+1)]
        patch = diff[area]
        if not patch.size:
            continue
        if float((patch > PATCH_DIFF_LEVEL).mean()) > PATCH_CHANGE_FRACTION:
            # Hint boxes and Ctrl grids change the rim; keep the mark while the node core still matches.
            core = max(CORE_MIN_SIDE, round(radius * CORE_RADIUS_RATIO))
            core = min(core, max(CORE_MIN_SIDE, round(radius) - HINT_BOX_CORE_INSET))
            inner = np.s_[max(top, cy-core):min(bottom, cy+core+1), max(left, cx-core):min(right, cx+core+1)]
            inner_before = cv2.meanStdDev(aligned[inner])[1].item() if aligned[inner].size else 0.0
            if inner_before < CORE_MIN_CONTRAST or not _core_matches(aligned[inner], image[inner]):
                continue
        # A dark tooltip can erase a sparse node while barely changing its background.
        before_contrast = cv2.meanStdDev(aligned[area])[1].item()
        if before_contrast >= CORE_MIN_CONTRAST and cv2.meanStdDev(image[area])[1].item() < before_contrast * CORE_CONTRAST_KEEP_RATIO:
            continue
        visible.append((px, py, radius))
    return visible


def rotate_cell(row, column, turns):
    for _ in range(turns % 4):
        row, column = column, 20 - row
    return row, column


def prepare_board(board, rows):
    rotation = int(board.get("rotation") or 0) % 4
    cells, targets = set(), set()
    for y, row in enumerate(rows):
        for x, value in enumerate(row.split(",")):
            if value:
                cells.add(rotate_cell(y, x, rotation))
    for key in board["nodes"]:
        parts = key.split("_", 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            cell = rotate_cell(int(parts[0]), int(parts[1]), rotation)
            if cell in cells:
                targets.add(cell)
    return tuple(sorted(cells)), tuple(sorted(targets))


def board_bounds(shape, sidebar):
    h, w = shape[:2]
    x, y, right, bottom = (.65, .22, .986, .785) if sidebar else (.205, .07, .98, .94)
    if sidebar:
        return (max(0, ability_x(w, h, x, True)), round(h*y),
                ability_x(w, h, right, True), round(h*bottom))
    return round(w*x), round(h*y), round(w*right), round(h*bottom)


@lru_cache(maxsize=256)
def _board_template(cells, step):
    ys, xs = zip(*cells)
    y0, y1 = min(ys), max(ys)
    x0, x1 = min(xs), max(xs)
    cell_set = set(cells)
    shape = (round((y1 - y0) * step) + 1, round((x1 - x0) * step) + 1)
    occupied = np.zeros(shape, np.float32)
    empty = np.zeros(shape, np.float32)
    for y in range(y0, y1 + 1):
        ry = round((y - y0) * step)
        for x in range(x0, x1 + 1):
            rx = round((x - x0) * step)
            if (y, x) in cell_set:
                occupied[ry, rx] = 1
            else:
                empty[ry, rx] = 1
    return x0, y0, occupied, empty


@lru_cache(maxsize=256)
def _visible_counts(ch, cw, pad, cells, step):
    _x0, _y0, occupied, _empty = _board_template(cells, step)
    if occupied.shape[0] > ch + 2 * pad or occupied.shape[1] > cw + 2 * pad:
        return None
    visible = np.zeros((ch + 2 * pad, cw + 2 * pad), dtype=np.float32)
    visible[pad:pad + ch, pad:pad + cw] = 1
    return cv2.matchTemplate(visible, occupied, cv2.TM_CCORR)


def locate_boards(gray, boards, sidebar=False):
    left, top, right, bottom = board_bounds(gray.shape, sidebar)
    crop = gray[top:bottom, left:right]
    image = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 6)).apply(crop)
    smooth = cv2.medianBlur(image, 3)
    passes = ((5, 2, 4, 6), (7, 3, 7, 8), (7, 6, 10, 12), (7, 9, 15, 12))
    circles = [cv2.HoughCircles(smooth, cv2.HOUGH_GRADIENT, 1, min_dist, param1=68,
                                param2=threshold, minRadius=lo, maxRadius=hi)
               for min_dist, lo, hi, threshold in passes]
    groups = [group[0] for group in circles if group is not None]
    if not groups:
        return []
    ch, cw = crop.shape
    pad = 160
    markers = []
    best = [None for _ in boards]
    points = np.concatenate(groups)
    delta = np.abs(points[:, None, :2] - points[None, :, :2])
    gaps = np.concatenate((delta[:, :, 0][delta[:, :, 1] < 2],
                           delta[:, :, 1][delta[:, :, 0] < 2]))
    gaps = gaps[(gaps >= 6) & (gaps < 34)]
    if not len(gaps):
        return []
    weights = np.bincount(np.rint(gaps * 2).astype(int), minlength=70)
    pitches = sorted(range(12, 68), key=lambda k: weights[k], reverse=True)[:5]
    pitch_groups = [tuple(pitch / 2 + off for off in (0, -.25, .25)) for pitch in pitches]
    pitch_groups.append((12.25, 12.5, 12.75, 13.0))

    norm_boards = [(tuple(cells), targets) for cells, targets in boards]
    seen_steps = set()
    for step_group in pitch_groups:
        for step in step_group:
            if step in seen_steps or step <= 0:
                continue
            seen_steps.add(step)
            min_ratio, max_ratio = (.28, .52) if step < 9.5 else (.33, .49)
            matched_pts = points[(points[:, 2] >= step * min_ratio) & (points[:, 2] <= step * max_ratio)]
            if len(matched_pts) < 18:
                continue
            stamp_r = 2 if step < 9.5 else 3
            min_scores = 90 if step < 9.5 else 150
            scores = np.zeros((ch + 2 * pad, cw + 2 * pad), dtype=np.float32)
            for x, y, _radius in matched_pts:
                cv2.circle(scores, (round(x) + pad, round(y) + pad), stamp_r, 1, -1)
            if np.count_nonzero(scores) < min_scores:
                continue
            for i, (cells, targets) in enumerate(norm_boards):
                if not cells or not targets:
                    continue
                x0, y0, occupied, empty = _board_template(cells, step)
                if any(a > b for a, b in zip(occupied.shape, scores.shape)):
                    continue
                hits = cv2.matchTemplate(scores, occupied, cv2.TM_CCORR)
                if float(hits.max()) < 17.0:
                    continue
                count = _visible_counts(ch, cw, pad, cells, step)
                if count is None:
                    continue
                # Penalize real nodes landing on holes inside the board template, and smooth
                # small edge overlaps so they cannot beat a full-board alignment.
                false_hits = cv2.matchTemplate(scores, empty, cv2.TM_CCORR) if empty.any() else 0.0
                net = hits - 0.65 * false_hits
                valid = (hits >= 17) & (count >= 18)
                peak_score = np.where(valid, net / (count + 15.0), 0.0)
                _, best_peak, _, (u, v) = cv2.minMaxLoc(peak_score)
                if best_peak <= 0:
                    continue
                hits_at_peak = float(hits[v, u])
                count_at_peak = float(count[v, u])
                net_at_peak = float(net[v, u])
                ratio = hits_at_peak / max(count_at_peak, 18.0)
                net_ratio = net_at_peak / max(count_at_peak, 18.0)
                confidence = net_ratio * min(1.0, hits_at_peak / 35.0)
                threshold = .53 if len(cells) < 90 else .55
                if ratio >= threshold and net_ratio >= threshold - .12 and (best[i] is None or confidence > best[i][0]):
                    best[i] = confidence, step, u - pad - x0 * step + left, v - pad - y0 * step + top
        if any(m is not None and m[0] >= .75 for m in best):
            break
    accepted = []
    candidates = sorted((match[0], i, match) for i, match in enumerate(best) if match is not None)
    for _, i, (_, step, x0, y0) in reversed(candidates):
        cells, targets = boards[i]
        projected = np.asarray([(x0+x*step, y0+y*step) for y,x in cells])
        overlaps = False
        for other in accepted:
            distance = projected[:, None, :] - other[None, :, :]
            if ((distance**2).sum(axis=2).min(axis=1) < (step*.55)**2).sum() >= 6:
                overlaps = True
                break
        if overlaps:
            continue
        accepted.append(projected)
        radius = step*.41
        for y, x in targets:
            px, py = x0+x*step, y0+y*step
            if left+radius < px < right-radius and top+radius < py < bottom-radius:
                markers.append((px,py,radius))
    return markers


def paragon_tab_active(frame, sidebar=False):
    return abilities_tab_active(frame, "paragon", sidebar)
