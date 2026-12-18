# -*- coding: utf-8 -*-
"""Curved insulation helpers shared by the wall legend tools.

split_arc is translated from mikaeldeity/CurvedInsulation (Mikael Santrolli),
MIT License, as used by the Curved Insulation tool.
"""

# # -------------- Standard Library Imports --------------
import math

# # ------------------ pyRevit Imports -------------------
from pyrevit import DB


def split_arc(curve, width, ratio):
    """Straight segments that follow an arc for a batting line of the given width."""
    offset_arc = curve.CreateOffset(width / 2.0, curve.Normal)
    radius = offset_arc.Radius
    chord = 1.1 * (width / ratio)
    angle = 2.0 * math.asin(chord / (2.0 * radius))
    arc_angle = offset_arc.Length / offset_arc.Radius
    divisions = int(math.ceil(arc_angle / angle))
    points = [
        offset_arc.Evaluate(index * (1.0 / divisions), True)
        for index in range(divisions + 1)
    ]
    lines = []
    for index in range(len(points) - 1):
        line = DB.Line.CreateBound(points[index], points[index + 1])
        lines.append(line.CreateOffset(width / 2.0, curve.Normal.Negate()))
    return lines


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
        if end - start < 1e-4:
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
