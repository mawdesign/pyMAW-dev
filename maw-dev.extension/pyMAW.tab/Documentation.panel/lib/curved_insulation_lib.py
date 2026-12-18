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
    """Straight segments that draw batting along an arc without gaps.

    Revit draws a batting line only as whole loops, so each segment is made at
    least `factor` loops long and starts one chord after the last. The segments
    overlap slightly, which draws as a continuous run. `loop` is the length of one
    batting loop, batting width / the line's scale ratio.
    """
    centre = arc.Center
    count = max(1, int(math.ceil(arc.Length / loop - 1e-6)))
    points = [arc.Evaluate(index / float(count), True) for index in range(count + 1)]
    segments = []
    for start, end in zip(points, points[1:]):
        chord = start.DistanceTo(end)
        middle = (start + end) / 2.0
        outward = (middle - centre).Normalize()
        sag = arc.Radius - middle.DistanceTo(centre)
        shift = outward.Multiply(sag / 2.0)
        direction = (end - start).Normalize()
        extra = max(loop * factor, chord) - chord
        segments.append(
            DB.Line.CreateBound(
                start + shift - direction.Multiply(extra / 2.0),
                end + shift + direction.Multiply(extra / 2.0),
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
