# -*- coding: utf-8 -*-
"""Parse the text of one AutoCAD / Revit .pat pattern (pure Python, py2 and py3).

The pattern tools build .pat text from yaml templates. This turns that text into
numbers in Revit's internal units (decimal feet) that can be used to build a
Revit FillPattern, without needing Revit to test it.

Line format: angle, origin x, origin y, shift (along the line), spacing (across
the lines), then dash lengths (positive = line, negative = gap, 0 = dot).
"""
from __future__ import division

import math

MM_PER_FOOT = 304.8
INCHES_PER_FOOT = 12.0


class LineFamily(object):
    """One .pat line, converted to feet. angle is in radians."""

    def __init__(self, angle, origin_x, origin_y, shift, offset, segments):
        self.angle = angle
        self.origin_x = origin_x
        self.origin_y = origin_y
        self.shift = shift          # FillGrid.Shift
        self.offset = offset        # FillGrid.Offset (distance between parallel lines)
        self.segments = segments    # FillGrid.SetSegments; empty = continuous line


class PatDefinition(object):
    def __init__(self, name, description, families):
        self.name = name
        self.description = description
        self.families = families


def _unit_factor(units_text):
    """Feet per pattern unit from the ;%UNITS= value."""
    units = (units_text or "MM").strip().upper()
    if units.startswith("INCH"):
        return 1.0 / INCHES_PER_FOOT
    if units in ("MM", "MILLIMETERS", "MILLIMETRES"):
        return 1.0 / MM_PER_FOOT
    raise ValueError("Unsupported pattern units: {}".format(units_text))


def parse_pat(text, units=None):
    """Parse the first pattern in `text`. units overrides the ;%UNITS= line (default MM).

    Raises ValueError if there is no pattern, a line cannot be read, or a line has no spacing.
    """
    factor = None if units is None else _unit_factor(units)
    declared = None
    name = None
    description = ""
    families = []

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(";"):
            if line.upper().startswith(";%UNITS=") and declared is None:
                declared = line.split("=", 1)[1]
            continue
        if line.startswith("*"):
            if name is not None:
                break           # only the first pattern
            parts = line[1:].split(",", 1)
            name = parts[0].strip()
            description = parts[1].strip() if len(parts) > 1 else ""
            continue
        if name is None:
            continue
        try:
            nums = [float(p) for p in line.split(",") if p.strip() != ""]
        except ValueError:
            raise ValueError("Cannot read pattern line: {}".format(line))
        if len(nums) < 5:
            raise ValueError("Pattern line needs at least 5 values: {}".format(line))
        if factor is None:
            factor = _unit_factor(declared)
        angle, ox, oy, shift, spacing = nums[:5]
        if spacing == 0:
            raise ValueError("Pattern line has no spacing: {}".format(line))
        families.append(LineFamily(
            math.radians(angle), ox * factor, oy * factor, shift * factor, spacing * factor,
            [d * factor for d in nums[5:]],
        ))

    if name is None or not families:
        raise ValueError("No pattern lines found")
    return PatDefinition(name, description, families)
