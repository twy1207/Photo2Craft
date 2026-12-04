"""Locate persistent seams within a photo wall before matching it to the GLB."""
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

EDGE_RESOLUTION = 480


@dataclass(frozen=True)
class WallCut:
    parts: tuple
    line: list
    support: float
    score: float


def edge_image(photo):
    resized = ImageOps.contain(photo.convert('L'), (EDGE_RESOLUTION, EDGE_RESOLUTION), Image.Resampling.LANCZOS)
    return np.asarray(resized.filter(ImageFilter.GaussianBlur(.65)), dtype=float)


def polygon_area(points):
    x, y = np.asarray(points).T
    return abs(float(x @ np.roll(y, -1) - y @ np.roll(x, -1))) / 2


def cut_polygon(points, offset, slope, center_y):
    signed = points[:, 0] - offset - slope * (points[:, 1] - center_y)
    parts = ([], [])
    intersections = []
    for i, point in enumerate(points):
        previous = points[i - 1]
        first, second = signed[i - 1], signed[i]
        if first * second < 0:
            cross = previous + (point - previous) * first / (first - second)
            intersections.append(cross)
            for part in parts:
                part.append(cross)
        elif abs(second) < 1e-8:
            intersections.append(point)
        if second <= 0:
            parts[0].append(point)
        if second >= 0:
            parts[1].append(point)
    if len(intersections) != 2 or any(len(part) < 3 for part in parts):
        return None
    if min(polygon_area(part) for part in parts) < .22 * polygon_area(points):
        return None
    return parts, sorted(intersections, key=lambda point: point[1])


def strip_candidates(gray, polygon):
    height, width = gray.shape
    x0, y0 = np.floor(polygon.min(axis=0)).astype(int)
    x1, y1 = np.ceil(polygon.max(axis=0)).astype(int)
    span_x, span_y = x1 - x0, y1 - y0
    if span_x < 42 or span_y < 52:
        return []
    center_y = (y0 + y1) / 2
    near = 2
    inner = max(4, round(span_x * .035))
    outer = max(inner + 4, round(span_x * .10))
    offsets = np.arange(round(x0 + span_x * .21), round(x1 - span_x * .21) + 1)
    rows = np.arange(round(y0 + span_y * .08), round(y1 - span_y * .07) + 1, 2)
    canvas = Image.new('1', (width, height))
    ImageDraw.Draw(canvas).polygon([tuple(point) for point in np.rint(polygon).astype(int)], fill=1)
    region = np.asarray(canvas)
    integral = np.pad(gray.cumsum(axis=1), ((0, 0), (1, 0)))
    r = rows[:, None]
    candidates = []
    for slope in np.linspace(-.09, .09, 25):
        x = np.rint(offsets[None, :] + (r - center_y) * slope).astype(int)
        x = np.clip(x, outer, width - outer - 1)
        inside = region[r, x - inner] & region[r, x + inner]
        local = gray[r, x + near] - gray[r, x - near]
        right = integral[r, x + outer + 1] - integral[r, x + inner]
        left = integral[r, x - inner + 1] - integral[r, x - outer]
        contrast = (right - left) / (outer - inner + 1)
        direction = np.sign(np.sum(np.where(inside & (np.abs(local) >= 9), np.sign(local), 0), axis=0))
        narrow = inside & (local * direction >= 9)
        broad = narrow & (contrast * direction >= 8)
        support = narrow.mean(axis=0)
        sections = np.vstack([part.mean(axis=0) for part in np.array_split(narrow, 3)])
        broad_support = broad.mean(axis=0)
        qualified = ((support >= .56) & (sections.min(axis=0) >= .26)
                     & (broad_support >= .30) & (inside.mean(axis=0) >= .70))
        intensity = np.where(narrow, np.minimum(np.abs(local), 60), 0).mean(axis=0) / 60
        # Unobstructed spans need wide contrast. A balcony can hide it in other rows.
        score = .55 * support + .30 * broad_support + .15 * intensity
        for index in np.flatnonzero(qualified):
            candidates.append((float(score[index]), float(support[index]), int(offsets[index]), float(slope), center_y))
    return sorted(candidates, reverse=True)


def wall_cuts(gray, outline):
    size = np.asarray(gray.shape[::-1]) - 1
    polygon = np.asarray(outline, dtype=float) / 1000 * size
    if np.array_equal(polygon[0], polygon[-1]):
        polygon = polygon[:-1]
    selected = []
    for score, support, offset, slope, center_y in strip_candidates(gray, polygon):
        if any(abs(offset - previous) < max(5, .07 * np.ptp(polygon[:, 0])) for previous, _ in selected):
            continue
        cut = cut_polygon(polygon, offset, slope, center_y)
        if cut is None:
            continue
        parts, line = cut

        def normalized(points):
            return np.rint(np.asarray(points) / size * 1000).astype(int).tolist()

        selected.append((offset, WallCut(tuple(normalized(part) for part in parts), normalized(line), support, score)))
        if len(selected) == 2:
            break
    return [cut for _, cut in selected]
