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


def batting_chords(pieces, loop, factor):
    """Chords along a whole path that draw batting as continuous whole loops.

    Revit draws a batting line only as whole loops, so every chord is `factor`
    loops long (just over one) and each starts where the last ended, carrying on
    across the joins between pieces. Only the final chord is pulled back so that it
    ends on the end of the path. `loop` is one batting loop, width / scale ratio.
    """
    chord = loop * factor
    lengths = [piece.Length for piece in pieces]
    total = sum(lengths)

    def point(distance):
        for piece, length in zip(pieces, lengths):
            if distance <= length:
                return piece.Evaluate(distance / length, True)
            distance -= length
        return pieces[-1].GetEndPoint(1)

    def solve(fixed, low, high, ahead):
        """Distance along the path where the chord to `fixed` is chord long."""
        if point(high if ahead else low).DistanceTo(fixed) < chord:
            return None
        for _ in range(40):
            middle = (low + high) / 2.0
            reached = point(middle).DistanceTo(fixed) >= chord
            if reached == ahead:
                high = middle
            else:
                low = middle
        return (low + high) / 2.0

    chords = []
    start = 0.0
    while True:
        end = solve(point(start), start, min(total, start + 1.5 * chord), True)
        if end is None:
            break
        chords.append(DB.Line.CreateBound(point(start), point(end)))
        start = end
    if total - start >= loop / 2.0 and total >= chord:
        last = point(total)
        back = solve(last, max(0.0, total - 1.5 * chord), total, False)
        if back is not None:
            chords.append(DB.Line.CreateBound(point(back), last))
    return chords


def weave(points, x_min, x_max):
    """Tangent-arc S curves through points, clipped to x_min..x_max.

    `points` is [(x, y)] in ascending x. Each pair is joined by two arcs of equal
    radius with a horizontal tangent at both points. Level pairs become lines. The
    arcs either side of a point share a circle, so they are returned as one arc.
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
    merged = []
    for piece in pieces:
        if (
            merged
            and piece[0] == "arc"
            and merged[-1][0] == "arc"
            and merged[-1][6] == piece[6]
            and merged[-1][5] == piece[5]
        ):
            previous = merged.pop()
            piece = ("arc", previous[1], piece[2]) + piece[3:]
        merged.append(piece)
    pieces = merged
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
