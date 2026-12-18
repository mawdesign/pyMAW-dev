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


def s_curve(start, end):
    """Two tangent arcs forming an S between points, horizontal tangents at both.

    Returns [arc, arc], or [line] when the points are level.
    """
    rise = end.Y - start.Y
    if abs(rise) < 1e-6:
        return [DB.Line.CreateBound(start, end)]
    sign = 1.0 if rise > 0 else -1.0
    half_run = (end.X - start.X) / 2.0
    half_rise = abs(rise) / 2.0
    radius = (half_run**2 + half_rise**2) / (2.0 * half_rise)
    middle = DB.XYZ((start.X + end.X) / 2.0, (start.Y + end.Y) / 2.0, start.Z)
    drop = math.sqrt(radius**2 - (half_run / 2.0) ** 2)
    first_point = DB.XYZ(
        start.X + half_run / 2.0, (start.Y + sign * radius) - sign * drop, start.Z
    )
    second_point = DB.XYZ(
        end.X - half_run / 2.0, (end.Y - sign * radius) + sign * drop, start.Z
    )
    return [
        DB.Arc.Create(start, middle, first_point),
        DB.Arc.Create(middle, end, second_point),
    ]
