# -*- coding: utf-8 -*-
"""Curved insulation helpers shared by the wall legend tools.

The batting loop length (width / scale ratio) follows mikaeldeity/CurvedInsulation
(Mikael Santrolli), MIT License, as used by the Curved Insulation tool.
"""

# # -------------- Standard Library Imports --------------
import math

# # ------------------ pyRevit Imports -------------------
from pyrevit import DB

MIN_CURVE_LENGTH_FT = 0.003


def batting_segments(arc, loop, factor):
    """Chords along an arc that draw batting as continuous whole loops.

    Revit draws a batting line only as whole loops, so every chord is `factor`
    loops long (just over one). Chords start one chord after the last, so their
    ends meet, and the final chord is pulled back to end on the arc end, overlapping
    its neighbour. `loop` is the length of one batting loop, width / scale ratio.
    Arcs shorter than one chord get none.
    """
    radius = arc.Radius
    chord = loop * factor
    if chord >= 2.0 * radius:
        return []
    step = 2.0 * math.asin(chord / (2.0 * radius))
    total = arc.Length / radius
    if step > total:
        return []
    count = int(math.ceil(total / step - 1e-6))
    starts = [index * step for index in range(count - 1)] + [total - step]
    segments = []
    for start in starts:
        segments.append(
            DB.Line.CreateBound(
                arc.Evaluate(start / total, True),
                arc.Evaluate((start + step) / total, True),
            )
        )
    return segments


def weave(points, x_min, x_max):
    """Tangent-arc S curves through points, clipped to x_min..x_max.

    `points` is [(x, y)] in ascending x. Each pair is joined by two arcs of equal
    radius with a horizontal tangent at both points. Level pairs become lines.
    Returns the Lines and Arcs, in order.
    """
    pieces = []
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        rise = y1 - y0
        if abs(rise) < 1e-6:
            pieces.append(("line", x0, x1, y0, 0.0, 0.0, 0.0))
            continue
        sign = 1.0 if rise > 0 else -1.0
        half_run = (x1 - x0) / 2.0
        half_rise = abs(rise) / 2.0
        radius = (half_run**2 + half_rise**2) / (2.0 * half_rise)
        middle = (x0 + x1) / 2.0
        pieces.append(("arc", x0, middle, y0 + sign * radius, radius, -sign, x0))
        pieces.append(("arc", middle, x1, y1 - sign * radius, radius, sign, x1))
    curves = []
    for kind, start, end, level, radius, side, centre_x in pieces:
        start, end = max(start, x_min), min(end, x_max)
        if end - start < MIN_CURVE_LENGTH_FT:
            continue
        if kind == "line":
            curves.append(
                DB.Line.CreateBound(DB.XYZ(start, level, 0), DB.XYZ(end, level, 0))
            )
            continue
        middle = (start + end) / 2.0
        arc_points = [
            DB.XYZ(
                x,
                level + side * math.sqrt(max(radius**2 - (x - centre_x) ** 2, 0.0)),
                0,
            )
            for x in (start, end, middle)
        ]
        curves.append(DB.Arc.Create(*arc_points))
    return curves
