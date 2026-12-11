# -*- coding: utf-8 -*-
"""Layout Walls In Plan.

Draws the selected wall types into the active floor plan in a grid.
"""

# # -------------- Standard Library Imports --------------
# import os
# import sys
# import clr
import math

# # ------------------ pyRevit Imports -------------------
from pyrevit import script, forms
from pyrevit import revit
from pyrevit import DB


logger = script.get_logger()

GRID_SPACING_MM = 1000.0
WALL_LENGTH_MM = 900.0
WALL_HEIGHT_MM = 2500.0
LOCATION_LINE_FINISH_INTERIOR = 5


def mm_to_ft(mm):
    return mm / 304.8


class WallTypeChoice(object):
    def __init__(self, wall_type):
        self.wall_type = wall_type
        self.is_basic = wall_type.Kind == DB.WallKind.Basic
        name = DB.Element.Name.__get__(wall_type)
        self.name = name if self.is_basic else "{} [{}]".format(name, wall_type.Kind)


def pick_wall_types(doc):
    wall_types = (
        DB.FilteredElementCollector(doc)
        .OfClass(DB.WallType)
        .WhereElementIsElementType()
        .ToElements()
    )
    choices = sorted(
        (WallTypeChoice(wt) for wt in wall_types),
        key=lambda c: (not c.is_basic, c.name),
    )
    options = [
        forms.TemplateListItem(c, checked=c.is_basic, name_attr="name") for c in choices
    ]
    selected = forms.SelectFromList.show(
        options,
        title="Wall Types to Lay Out",
        multiselect=True,
        button_name="Lay Out",
    )
    if not selected:
        return []
    return [c.wall_type for c in selected]


def layout_walls_in_plan():
    doc = revit.doc
    view = doc.ActiveView

    # 1. Validate active view is a Floor Plan
    if view.ViewType != DB.ViewType.FloorPlan:
        forms.alert(
            "Please run this script from a Floor Plan view.",
            title="Invalid View",
            warn_icon=True,
        )
        return

    level = view.GenLevel
    if not level:
        forms.alert(
            "Active view does not have an associated Level.",
            title="Error",
            warn_icon=True,
        )
        return

    # 2. Select wall types
    wall_types = pick_wall_types(doc)

    if not wall_types:
        return

    # 3. Calculate Grid Dimensions
    total_walls = len(wall_types)
    cols = int(math.ceil(math.sqrt(total_walls)))

    spacing_ft = mm_to_ft(GRID_SPACING_MM)
    wall_len_ft = mm_to_ft(WALL_LENGTH_MM)
    offset_x_ft = (spacing_ft - wall_len_ft) / 2.0  # Center the wall in the grid column
    wall_height_ft = mm_to_ft(WALL_HEIGHT_MM)

    walls_created = 0

    with revit.Transaction("Layout Wall Types Grid"):
        for i, wt in enumerate(wall_types):
            col = i % cols
            row = i // cols

            # 4. Calculate coordinates
            # Grid origin is (0,0). Rows step down (-Y) to match reading order.
            cell_y = -row * spacing_ft

            # Start and End points (Drawing Left to Right)
            pt1 = DB.XYZ(col * spacing_ft + offset_x_ft, cell_y - wt.Width / 2.0, 0)
            pt2 = DB.XYZ(pt1.X + wall_len_ft, cell_y - wt.Width / 2.0, 0)

            # Placed right to left to make exterior side down
            line = DB.Line.CreateBound(pt2, pt1)

            try:
                # 5. Create Wall
                wall = DB.Wall.Create(
                    doc, line, wt.Id, level.Id, wall_height_ft, 0.0, False, False
                )

                # 6. Align Internal Face & Set Exterior Direction
                # Change location line to Finish Face: Interior (BuiltIn Enum 5)
                loc_param = wall.get_Parameter(DB.BuiltInParameter.WALL_KEY_REF_PARAM)
                if loc_param:
                    loc_param.Set(LOCATION_LINE_FINISH_INTERIOR)

                # Disallow joins
                DB.WallUtils.DisallowWallJoinAtEnd(wall, 0)
                DB.WallUtils.DisallowWallJoinAtEnd(wall, 1)

                # Re-apply the curve so the wall shifts to put the Internal face exactly on the line
                wall.Location.Curve = line

                # 7. Place Tag in the center of the grid cell
                center_pt = DB.XYZ(
                    col * spacing_ft + (spacing_ft / 2.0),
                    cell_y - (spacing_ft / 2.0),
                    0,
                )

                # Revit requires a reference to tag
                wall_ref = DB.Reference(wall)
                DB.IndependentTag.Create(
                    doc,
                    view.Id,
                    wall_ref,
                    False,  # addLeader
                    DB.TagMode.TM_ADDBY_CATEGORY,
                    DB.TagOrientation.Horizontal,
                    center_pt,
                )

                walls_created += 1

            except Exception as e:
                logger.error(
                    "Failed to layout wall type {}: {}".format(
                        DB.Element.Name.__get__(wt), e
                    )
                )

    forms.alert(
        "Successfully laid out {} wall types.".format(walls_created), title="Complete"
    )


if __name__ == "__main__":
    layout_walls_in_plan()
