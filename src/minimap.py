"""Locate the top-right minimap by matching its terrain at several zoom levels."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import math
import time

import cv2
import numpy as np

ATLAS_SCALE = .42
# Coarse cold search first; local refine restores the denser width ladder.
SEARCH_WIDTHS = (24, 29, 35, 41, 47, 57, 70, 85, 104, 127)
SEARCH_MARGIN = 21
TERRAIN_INSET = .035
MIN_NEEDLE_WIDTH = 22
ZOOM_REFINE_RATIO = .07
ZOOM_REFINE_MIN_STEP = 2
LOCKED_REFINE_RADIUS = 1
FULL_REFINE_SECONDS = .25


@dataclass(frozen=True)
class Match:
    region: str
    x: float
    y: float
    width: int
    score: float


def minimap_bounds(width, height):
    """Return the stock HUD parchment rectangle in capture pixels."""
    return (width - round(.292 * height), round(.044 * height),
            width - round(.020 * height), round(.242 * height))


def filtered(image, width):
    # Comparing local contrast reduces differences in the Helltide tint and
    # parchment shading between the live HUD and the reference images.
    sigma = width * .027
    return (cv2.GaussianBlur(image, (0, 0), max(.45, sigma * .13))
            - cv2.GaussianBlur(image, (0, 0), sigma))


def terrain_patch(image):
    h, w = image.shape
    dx, dy = round(w * TERRAIN_INSET), round(h * TERRAIN_INSET)
    return image[dy:h-dy, dx:w-dx], dx, dy


class MinimapTracker:
    def __init__(self, maps):
        self.maps = {}
        for region, image, markers, *extra in maps:
            kinds = extra[0] if extra else ("worm",) * len(markers)
            scaled = cv2.resize(image, None, fx=ATLAS_SCALE, fy=ATLAS_SCALE,
                                interpolation=cv2.INTER_AREA).astype(np.float32)
            self.maps[region] = (scaled, markers, kinds)
        self.atlas = {}
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="minimap")
        self.pending = None
        self.generation = 0
        self.match = None
        self.retry_at = 0.0
        self.last_full_refine = float("-inf")

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)

    def reset(self):
        self.match = None
        self.retry_at = 0.0
        self.last_full_refine = float("-inf")
        self.generation += 1
        if self.pending and self.pending.cancel():
            self.pending = None

    def needle(self, patch, width):
        height = round(width * patch.shape[0] / patch.shape[1])
        smaller = cv2.resize(patch, (width, height), interpolation=cv2.INTER_AREA)
        return filtered(smaller.astype(np.float32), width)

    def atlas_image(self, region, width):
        key = region, width
        if key not in self.atlas:
            self.atlas[key] = filtered(self.maps[region][0], width)
        return self.atlas[key]

    def compare(self, region, needle, previous=None):
        height, width = needle.shape
        if previous:
            # Use a small neighborhood for frame-to-frame tracking.
            image = self.maps[region][0]
            u, v = round(previous.x), round(previous.y)
            x = max(0, u - SEARCH_MARGIN)
            y = max(0, v - SEARCH_MARGIN)
            target = filtered(image[y:v + height + SEARCH_MARGIN,
                                    x:u + width + SEARCH_MARGIN], width)
        else:
            x = y = 0
            target = self.atlas_image(region, width)
        if target.shape[0] < height or target.shape[1] < width:
            return ()
        scores = cv2.matchTemplate(target, needle, cv2.TM_CCOEFF_NORMED)
        _, score, _, (u, v) = cv2.minMaxLoc(scores)
        # Fit the peak between pixels so icons move smoothly on large displays.
        dx = peak_offset(scores[v], u)
        dy = peak_offset(scores[:, u], v)
        # Exclude neighboring translations when checking for ambiguous matches.
        extent = max(6, round(width * .23))
        scores[max(0, v-extent):v+extent+1, max(0, u-extent):u+extent+1] = -1
        _, second, _, (p, q) = cv2.minMaxLoc(scores)
        return Match(region, x + u + dx, y + v + dy, width, score), Match(
            region, x + p, y + q, width, second
        )

    def refine(self, patch, previous, full=True):
        if full:
            step = max(ZOOM_REFINE_MIN_STEP, math.ceil(previous.width * ZOOM_REFINE_RATIO))
        else:
            step = LOCKED_REFINE_RADIUS
        results = []
        for width in range(max(MIN_NEEDLE_WIDTH, previous.width - step), previous.width + step + 1):
            matches = self.compare(previous.region, self.needle(patch, width), previous)
            results.extend(matches)
        return self.choose(results, .39, .045)

    @staticmethod
    def choose(matches, threshold, margin):
        if not matches:
            return None
        top = max(matches, key=lambda m: m.score)
        if top.score < threshold:
            return None
        for match in matches:
            distinct = (match.region != top.region or
                        math.hypot(match.x - top.x, match.y - top.y) > max(7, top.width * .27))
            if distinct and match.score > top.score - margin:
                return None
        return top

    def search(self, patch):
        results = []
        for width in SEARCH_WIDTHS:
            needle = self.needle(patch, width)
            for region in self.maps:
                results.extend(self.compare(region, needle))
        candidate = self.choose(results, .43, .085)
        if candidate:
            match = self.refine(patch, candidate)
            if match and match.score >= .46:
                return match
        return None

    def locate(self, image):
        patch, _, _ = terrain_patch(image)
        previous = self.match
        if previous is None and self.pending and self.pending.done():
            match = self.pending.result()
            self.pending = None
            if match[0] == self.generation:
                previous = match[1]
        now = time.monotonic()
        if previous:
            full = now - self.last_full_refine >= FULL_REFINE_SECONDS
            self.match = self.refine(patch, previous, full=full)
            if self.match is None and not full:
                self.match = self.refine(patch, previous, full=True)
                full = True
            if full and self.match:
                self.last_full_refine = now
        else:
            self.match = None
        if self.match is None and self.pending is None and now >= self.retry_at and patch.std() > 8:
            generation = self.generation
            self.retry_at = now + .9
            self.pending = self.executor.submit(self.search_frame, patch.copy(), generation)
        return self.match

    def search_frame(self, patch, generation):
        return generation, self.search(patch)

    def project(self, image, match):
        patch, left, top = terrain_patch(image)
        scale = patch.shape[1] / match.width
        _, markers, kinds = self.maps[match.region]
        if not len(markers):
            return []
        marker_atlas = markers * ATLAS_SCALE
        xy = (marker_atlas - (match.x, match.y)) * scale + (left, top)
        height, width = image.shape
        inset = max(4, round(width * .019))
        return [(x, y, kind, match.region) for (x, y), kind in zip(xy, kinds)
                if inset < x < width - inset and inset < y < height - inset]


def peak_offset(values, index):
    if not 0 < index < len(values) - 1:
        return 0.0
    left, middle, right = map(float, values[index-1:index+2])
    curvature = left + right - 2 * middle
    return (left - right) / (2 * curvature) if curvature < -1e-6 else 0.0
