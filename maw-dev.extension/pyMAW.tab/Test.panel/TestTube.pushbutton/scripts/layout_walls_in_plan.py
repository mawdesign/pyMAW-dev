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
from rpw.ui import forms as rpw_forms


logger = script.get_logger()

COLUMN_SPACING_MM = 1000.0
ROW_SPACING_MM = 1000.0
COLUMNS_PER_ROW = 0
DEFAULT_TAG_LABEL = "<Default wall tag>"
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
        self.sort_key = (wall_type.Kind != DB.WallKind.Basic, str(wall_type.Kind), name)


def get_wall_tag_options(doc):
    """Map "Family: Type" to the wall tag type ElementId; default maps to invalid."""
    symbols = (
        DB.FilteredElementCollector(doc)
        .OfCategory(DB.BuiltInCategory.OST_WallTags)
        .WhereElementIsElementType()
        .ToElements()
    )
    options = {DEFAULT_TAG_LABEL: DB.ElementId.InvalidElementId}
    for symbol in symbols:
        type_name = DB.Element.Name.__get__(symbol)
        label = (
            symbol.FamilyName
            if type_name == symbol.FamilyName
            else "{}: {}".format(symbol.FamilyName, type_name)
        )
        options[label] = symbol.Id
    return options


def ask_layout_parameters(doc):
    """Show the layout form seeded from the constants; return values or None."""
    components = [
        rpw_forms.Label("Column Spacing (mm):"),
        rpw_forms.TextBox("col_space", Text=str(COLUMN_SPACING_MM)),
        rpw_forms.Label("Row Spacing (mm):"),
        rpw_forms.TextBox("row_space", Text=str(ROW_SPACING_MM)),
        rpw_forms.Label("Columns per Row (0 = square grid):"),
        rpw_forms.TextBox("cols", Text=str(COLUMNS_PER_ROW)),
        rpw_forms.Separator(),
        rpw_forms.Label("Wall Tag:"),
        rpw_forms.ComboBox("tag", get_wall_tag_options(doc), default=DEFAULT_TAG_LABEL),
        rpw_forms.Separator(),
        rpw_forms.Label("Wall Length (mm):"),
        rpw_forms.TextBox("wall_len", Text=str(WALL_LENGTH_MM)),
        rpw_forms.Label("Wall Height (mm):"),
        rpw_forms.TextBox("wall_height", Text=str(WALL_HEIGHT_MM)),
        rpw_forms.Button("Continue"),
    ]
    form = rpw_forms.FlexForm("Wall Layout Parameters", components)
    form.show()

    if not form.values:
        return None

    try:
        return {
            "col_space": mm_to_ft(float(form.values["col_space"])),
            "row_space": mm_to_ft(float(form.values["row_space"])),
            "cols": int(form.values["cols"]),
            "wall_len": mm_to_ft(float(form.values["wall_len"])),
            "wall_height": mm_to_ft(float(form.values["wall_height"])),
            "tag_type_id": form.values["tag"],
        }
    except ValueError:
        forms.alert("Please enter valid numeric values in the number fields.")
        return None


def pick_wall_types(doc):
    wall_types = (
        DB.FilteredElementCollector(doc)
        .OfClass(DB.WallType)
        .WhereElementIsElementType()
        .ToElements()
    )
    choices = sorted(
        (WallTypeChoice(wt) for wt in wall_types), key=lambda c: c.sort_key
    )
    options = [forms.TemplateListItem(c, name_attr="name") for c in choices]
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

    # 3. Layout parameters
    params = ask_layout_parameters(doc)

    if not params:
        return

    col_spacing_ft = params["col_space"]
    row_spacing_ft = params["row_space"]
    wall_len_ft = params["wall_len"]
    wall_height_ft = params["wall_height"]
    tag_type_id = params["tag_type_id"]
    cols = params["cols"] or int(math.ceil(math.sqrt(len(wall_types))))
    offset_x_ft = (col_spacing_ft - wall_len_ft) / 2.0  # Center the wall in the column

    walls_created = 0

    with revit.Transaction("Layout Wall Types Grid"):
        for i, wt in enumerate(wall_types):
            col = i % cols
            row = i // cols

            # 4. Calculate coordinates
            # Grid origin is (0,0). Rows step down (-Y) to match reading order.
            cell_y = -row * row_spacing_ft

            # Start and End points (Drawing Left to Right)
            pt1 = DB.XYZ(col * col_spacing_ft + offset_x_ft, cell_y - wt.Width / 2.0, 0)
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
                    col * col_spacing_ft + (col_spacing_ft / 2.0),
                    cell_y - (row_spacing_ft / 2.0),
                    0,
                )

                # Revit requires a reference to tag
                wall_ref = DB.Reference(wall)
                tag = DB.IndependentTag.Create(
                    doc,
                    view.Id,
                    wall_ref,
                    False,  # addLeader
                    DB.TagMode.TM_ADDBY_CATEGORY,
                    DB.TagOrientation.Horizontal,
                    center_pt,
                )
                if tag_type_id != DB.ElementId.InvalidElementId:
                    tag.ChangeTypeId(tag_type_id)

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
