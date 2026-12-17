#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "numpy",
# ]
# ///
"""Draw the fictional land-cover map behind the home page as SVG.

A flat, label-free map, 1440 x 640: ocean in the north, then a beach,
grassland with fields, a river and a city, and mountains in the south. No
streets, no labels. Every land-cover class is one ``<path>`` with the class
``lc-<name>``; the colors live in ``landCover.css``, which shows everything but
the water in grey and colors the active classes (HomeMap.vue and
MapBanner.vue inline the file). The result is ``docs/.vitepress/theme/lib/home-map.svg``. The seed is
fixed, so the output is reproducible.
"""

import argparse
from pathlib import Path

import numpy as np

WIDTH, HEIGHT = 1440, 640
STEP = 4  # sampling distance of the curves, in px


def wave(rng, x, octaves):
    """Sum of random sine waves along ``x``: a smooth, wavy offset."""
    out = np.zeros_like(x, dtype=float)
    for wavelength, amplitude in octaves:
        out += amplitude * np.sin(2 * np.pi * x / wavelength + rng.uniform(0, 2 * np.pi))
    return out


def ring(points):
    """One closed SVG subpath through ``points``."""
    head, *tail = points
    return (
        f"M{head[0]:.1f} {head[1]:.1f}"
        + "".join(f"L{x:.1f} {y:.1f}" for x, y in tail)
        + "Z"
    )


def band(x, top, bottom):
    """Polygon between two curves ``top`` and ``bottom`` sampled at ``x``."""
    return list(zip(x, top)) + list(zip(x[::-1], bottom[::-1]))


def clip(polygon, a, b, c):
    """Clip a convex polygon to the half-plane a*x + b*y <= c."""
    out = []
    for i, p in enumerate(polygon):
        q = polygon[(i + 1) % len(polygon)]
        fp, fq = a * p[0] + b * p[1] - c, a * q[0] + b * q[1] - c
        if fp <= 0:
            out.append(p)
        if (fp < 0) != (fq < 0) and fp != fq:
            t = fp / (fp - fq)
            out.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
    return out


def voronoi(seeds, box, stretch):
    """Voronoi cells of ``seeds`` inside ``box`` under a metric that weighs x
    by ``stretch``: cells are computed in stretched space and mapped back."""
    x0, y0, x1, y1 = box
    s = seeds * [stretch, 1]
    cells = []
    for i, p in enumerate(s):
        cell = [(x0 * stretch, y0), (x1 * stretch, y0), (x1 * stretch, y1), (x0 * stretch, y1)]
        for j, q in enumerate(s):
            if i != j and cell:
                d = q - p
                cell = clip(cell, d[0], d[1], (q @ q - p @ p) / 2)
        cells.append([(x / stretch, y) for x, y in cell])
    return cells


def river(x_of, y_from, y_to):
    """River outline: a centre line that widens towards the mouth."""
    t = np.linspace(0, 1, 300)
    y = y_from + t * (y_to - y_from)
    x = x_of(t)
    width = 5 + 9 * t**1.5
    dx, dy = np.gradient(x), np.gradient(y)
    norm = np.hypot(dx, dy)
    nx, ny = -dy / norm, dx / norm
    left = np.column_stack([x + nx * width / 2, y + ny * width / 2])
    right = np.column_stack([x - nx * width / 2, y - ny * width / 2])
    return [tuple(p) for p in left] + [tuple(p) for p in right[::-1]]


def build(seed):
    rng = np.random.default_rng(seed)
    x = np.arange(-STEP, WIDTH + 2 * STEP, STEP, dtype=float)
    coast = 100 + wave(rng, x, [(700, 22), (260, 10), (90, 4)])
    beach = coast + 7 + wave(rng, x, [(300, 3)]).clip(-2, None)
    mountain = 470 + wave(rng, x, [(800, 25), (300, 12), (110, 5)])
    tree_line = mountain + 38 + wave(rng, x, [(250, 12), (80, 5)])
    top = np.full_like(x, -STEP)
    bottom = np.full_like(x, HEIGHT + STEP)

    # Fields: a Voronoi patchwork; grass cells are left to the background.
    n = 170
    seeds = np.column_stack([rng.uniform(-40, WIDTH + 40, n), rng.uniform(80, 520, n)])
    kinds = rng.choice(["field", "meadow", "grass", "wood"], size=n, p=[0.6, 0.18, 0.12, 0.10])
    cells = {"field": [], "meadow": [], "wood": []}
    for kind, cell in zip(kinds, voronoi(seeds, (-STEP, 60, WIDTH + STEP, 560), 0.8)):
        if kind != "grass" and len(cell) >= 3:
            cells[kind].append(ring(cell))

    # City: an irregular, non-convex polygon with straight edges; every fourth
    # corner is pulled in, which cuts shallow notches into the outline.
    corners = 16
    theta = (np.arange(corners) + rng.uniform(-0.25, 0.25, corners)) * 2 * np.pi / corners
    radius = rng.uniform(0.92, 1.08, corners)
    radius[::4] = rng.uniform(0.72, 0.8, len(radius[::4]))
    city = np.column_stack(
        [820 + 175 * radius * np.cos(theta), 360 + 72 * radius * np.sin(theta)]
    )

    river_outline = river(
        lambda t: 1060 - 300 * t + 45 * np.sin(t * 9.0 + 0.4) + 20 * np.sin(t * 21.0 + 1.3),
        HEIGHT + 20,
        40,
    )

    # Painting order, background first. Wood (woodland cells and the forest
    # band below the tree line) and water (sea and river) take two paths.
    layers = [
        ("grass", [ring(band(x, top, bottom))]),
        ("meadow", cells["meadow"]),
        ("field", cells["field"]),
        ("wood", cells["wood"]),
        ("city", [ring(city)]),
        ("wood", [ring(band(x, mountain, bottom))]),
        ("rock", [ring(band(x, tree_line, bottom))]),
        ("beach", [ring(band(x, top, beach))]),
        ("water", [ring(band(x, top, coast))]),
        # Separate path: overlapping subpaths of one path would cancel out.
        ("water", [ring(river_outline)]),
    ]
    body = "\n".join(
        f'  <path class="lc lc-{name}" d="{"".join(rings)}"/>' for name, rings in layers if rings
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" '
        f'preserveAspectRatio="xMidYMin slice" class="home-map" aria-hidden="true">\n'
        f"{body}\n</svg>\n"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).parent.parent / "docs/.vitepress/theme/lib/home-map.svg",
    )
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    args.output.write_text(build(args.seed))
    print(f"wrote {args.output}")


if __name__ == "__main__":
    main()
