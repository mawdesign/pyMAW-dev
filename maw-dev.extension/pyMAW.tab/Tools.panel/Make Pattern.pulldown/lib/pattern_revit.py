# -*- coding: utf-8 -*-
"""Revit fill pattern creation shared by the pattern tools (brick, roofing, wall).

create_model_fill_pattern()     any list of DB.FillGrid, created once per name
create_fill_pattern_from_pat()  from the text of a .pat pattern (see pat_text.py)

Filled region types are in pattern_utils, materials in pattern_material.
Both functions return (FillPatternElement or None, status message).
"""

# pyRevit Imports
from pyrevit import DB
from pyrevit.revit.db.transaction import Transaction

import pat_text


def find_model_fill_pattern(doc, pattern_name):
    return DB.FillPatternElement.GetFillPatternElementByName(
        doc, DB.FillPatternTarget.Model, pattern_name
    )


def create_model_fill_pattern(doc, pattern_name, grids):
    """Create a model fill pattern from DB.FillGrid objects, or return the one already named so.

    Returns (FillPatternElement, "created successfully" | "already exists") or (None, reason).
    """
    existing = find_model_fill_pattern(doc, pattern_name)
    if existing:
        return existing, "already exists"

    try:
        fill_pattern = DB.FillPattern(
            pattern_name,
            DB.FillPatternTarget.Model,
            DB.FillPatternHostOrientation.ToHost,
        )
        fill_pattern.SetFillGrids(grids)
        with Transaction("Create Fill Pattern: " + pattern_name):
            element = DB.FillPatternElement.Create(doc, fill_pattern)
        return element, "created successfully"
    except Exception as e:
        return None, str(e)


def fill_grids_from_pat(pat_definition):
    """DB.FillGrid list for a pat_text.PatDefinition (values are already in feet)."""
    grids = []
    for family in pat_definition.families:
        grid = DB.FillGrid()
        grid.Angle = family.angle
        grid.Origin = DB.UV(family.origin_x, family.origin_y)
        grid.Shift = family.shift
        grid.Offset = family.offset
        grid.SetSegments(family.segments)  # [] is a continuous line
        grids.append(grid)
    return grids


def create_fill_pattern_from_pat(doc, pat_content, pattern_name=None, units=None):
    """Create a model fill pattern from .pat text. pattern_name defaults to the name in the text.

    Returns (FillPatternElement or None, status message).
    """
    try:
        definition = pat_text.parse_pat(pat_content, units)
    except ValueError as e:
        return None, str(e)
    name = pattern_name or definition.name
    existing = find_model_fill_pattern(doc, name)
    if existing:
        return existing, "already exists"
    return create_model_fill_pattern(doc, name, fill_grids_from_pat(definition))
