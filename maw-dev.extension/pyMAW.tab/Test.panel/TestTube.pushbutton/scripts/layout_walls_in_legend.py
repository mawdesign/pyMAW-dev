# -*- coding: utf-8 -*-
"""Layout Walls In Legend.

Uses the active legend (which must hold one legend component) as a template.
The selected wall types are laid out in a grid on duplicates of it, starting a
new legend whenever the rows x columns limit is reached. Each wall type gets a
generic annotation populated by legend_tag, or a type mark text note, and the
legends can be placed on new sheets.
"""

# # -------------- Standard Library Imports --------------
import os
import re
import sys
import traceback

# # ------------------ pyRevit Imports -------------------
from pyrevit import script, forms
from pyrevit import revit
from pyrevit import DB
from rpw.ui import forms as rpw_forms

# # ------------------- module imports -------------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.append(SCRIPT_DIR)

import legend_tag  # noqa: E402

logger = script.get_logger()

COLUMN_SPACING_MM = 1000.0
ROW_SPACING_MM = 1000.0
COLUMNS_PER_LEGEND = 10
ROWS_PER_LEGEND = 10
WALL_LENGTH_MM = 900.0
LEGEND_NAME = "WALL TYPES"
SHEET_NAME = "Wall Types"
FIRST_SHEET_NUMBER = ""
TEXT_NOTE_LABEL = "<Text note: type mark>"
NO_TITLE_BLOCK_LABEL = "<No title block>"


def mm_to_ft(mm):
    return mm / 304.8


class WallTypeChoice(object):
    def __init__(self, wall_type):
        self.wall_type = wall_type
        self.is_basic = wall_type.Kind == DB.WallKind.Basic
        name = DB.Element.Name.__get__(wall_type)
        self.name = name if self.is_basic else "{} [{}]".format(name, wall_type.Kind)
        self.sort_key = (wall_type.Kind != DB.WallKind.Basic, str(wall_type.Kind), name)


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


def symbol_label(symbol):
    type_name = DB.Element.Name.__get__(symbol)
    if type_name == symbol.FamilyName:
        return symbol.FamilyName
    return "{}: {}".format(symbol.FamilyName, type_name)


def get_symbol_options(doc, category, none_label):
    """Map "Family: Type" to type ElementId; the none label maps to invalid."""
    symbols = (
        DB.FilteredElementCollector(doc)
        .OfCategory(category)
        .WhereElementIsElementType()
        .ToElements()
    )
    options = {none_label: DB.ElementId.InvalidElementId}
    for symbol in symbols:
        options[symbol_label(symbol)] = symbol.Id
    return options


def default_title_block(options):
    labels = sorted(label for label in options if label != NO_TITLE_BLOCK_LABEL)
    return labels[0] if labels else NO_TITLE_BLOCK_LABEL


def ask_layout_parameters(doc):
    """Show the layout form seeded from the constants; return values or None."""
    annotation_options = get_symbol_options(
        doc, DB.BuiltInCategory.OST_GenericAnnotation, TEXT_NOTE_LABEL
    )
    title_block_options = get_symbol_options(
        doc, DB.BuiltInCategory.OST_TitleBlocks, NO_TITLE_BLOCK_LABEL
    )

    components = [
        rpw_forms.Label("Column Spacing (mm):"),
        rpw_forms.TextBox("col_space", Text=str(COLUMN_SPACING_MM)),
        rpw_forms.Label("Row Spacing (mm):"),
        rpw_forms.TextBox("row_space", Text=str(ROW_SPACING_MM)),
        rpw_forms.Label("Columns per Legend:"),
        rpw_forms.TextBox("cols", Text=str(COLUMNS_PER_LEGEND)),
        rpw_forms.Label("Rows per Legend:"),
        rpw_forms.TextBox("rows", Text=str(ROWS_PER_LEGEND)),
        rpw_forms.Label("Wall Length (mm):"),
        rpw_forms.TextBox("wall_len", Text=str(WALL_LENGTH_MM)),
        rpw_forms.Separator(),
        rpw_forms.Label("Label Annotation:"),
        rpw_forms.ComboBox("annotation", annotation_options, default=TEXT_NOTE_LABEL),
        rpw_forms.Label("Legend Name:"),
        rpw_forms.TextBox("legend_name", Text=LEGEND_NAME),
        rpw_forms.Separator(),
        rpw_forms.Label("First Sheet Number (blank = no sheets):"),
        rpw_forms.TextBox("sheet_number", Text=FIRST_SHEET_NUMBER),
        rpw_forms.Label("Sheet Name:"),
        rpw_forms.TextBox("sheet_name", Text=SHEET_NAME),
        rpw_forms.Label("Title Block:"),
        rpw_forms.ComboBox(
            "title_block",
            title_block_options,
            default=default_title_block(title_block_options),
        ),
        rpw_forms.Button("Continue"),
    ]
    form = rpw_forms.FlexForm("Wall Legend Parameters", components)
    form.show()

    if not form.values:
        return None

    try:
        params = {
            "col_space": mm_to_ft(float(form.values["col_space"])),
            "row_space": mm_to_ft(float(form.values["row_space"])),
            "cols": int(form.values["cols"]),
            "rows": int(form.values["rows"]),
            "wall_len": mm_to_ft(float(form.values["wall_len"])),
        }
    except ValueError:
        forms.alert("Please enter valid numeric values in the number fields.")
        return None

    if params["cols"] < 1 or params["rows"] < 1:
        forms.alert("Columns and rows per legend must be at least 1.")
        return None

    params["annotation_id"] = form.values["annotation"]
    params["legend_name"] = form.values["legend_name"].strip() or LEGEND_NAME
    params["sheet_number"] = form.values["sheet_number"].strip()
    params["sheet_name"] = form.values["sheet_name"].strip() or SHEET_NAME
    params["title_block_id"] = form.values["title_block"]
    return params


def find_base_component(doc, view):
    components = (
        DB.FilteredElementCollector(doc, view.Id)
        .OfCategory(DB.BuiltInCategory.OST_LegendComponents)
        .WhereElementIsNotElementType()
        .ToElements()
    )
    return components[0] if components else None


def get_centre(view, element):
    """Centre of a legend component; Location is unreliable so use its bounds."""
    bbox = element.get_BoundingBox(view)
    if not bbox:
        return None
    return DB.XYZ((bbox.Min.X + bbox.Max.X) / 2.0, (bbox.Min.Y + bbox.Max.Y) / 2.0, 0)


def activate_symbol(doc, symbol_id):
    if symbol_id == DB.ElementId.InvalidElementId:
        return None
    symbol = doc.GetElement(symbol_id)
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()
    return symbol


def unique_name(name, taken):
    candidate = name
    n = 2
    while candidate in taken:
        candidate = "{} ({})".format(name, n)
        n += 1
    taken.add(candidate)
    return candidate


def page_name(base, page, page_count):
    return base if page_count == 1 else "{} {}".format(base, page + 1)


def next_legend_numbers(base, taken_names, count):
    """Consecutive numbers continuing on from the highest "<base> <n>" view name."""
    pattern = re.compile(r"^{} (\d+)$".format(re.escape(base)))
    used = [int(m.group(1)) for m in (pattern.match(n) for n in taken_names) if m]
    start = max(used) + 1 if used else 1
    return [str(start + i) for i in range(count)]


def duplicate_legend(template, name, taken_names):
    duplicate_option = DB.ViewDuplicateOption.WithDetailing
    if not template.CanViewBeDuplicated(duplicate_option):
        duplicate_option = DB.ViewDuplicateOption.Duplicate
    new_view = revit.doc.GetElement(template.Duplicate(duplicate_option))
    new_view.Name = unique_name(name, taken_names)
    return new_view


def place_label(
    doc, view, wall_type, new_comp, text_pt, annotation, text_type, warnings
):
    if annotation:
        anno = doc.Create.NewFamilyInstance(text_pt, annotation, view)
        legend_tag.tag_annotation(anno, new_comp, warnings)
        return

    type_mark_param = wall_type.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_MARK)
    type_mark = (
        type_mark_param.AsString()
        if type_mark_param and type_mark_param.AsString()
        else DB.Element.Name.__get__(wall_type)
    )
    if text_type:
        DB.TextNote.Create(doc, view.Id, text_pt, type_mark, text_type.Id)


def place_wall_types(doc, view, wall_types, params, annotation, text_type, warnings):
    """Copy the view's base component into a grid for `wall_types`; return count."""
    base_comp = find_base_component(doc, view)
    base_loc = get_centre(view, base_comp) if base_comp else None
    if not base_loc:
        raise Exception(
            "No legend component found in duplicated view '{}'.".format(view.Name)
        )

    col_spacing = params["col_space"]
    row_spacing = params["row_space"]
    placed = 0

    for i, wt in enumerate(wall_types):
        col = i % params["cols"]
        row = i // params["cols"]
        cell_x = col * col_spacing
        cell_top = -row * row_spacing

        # Legend components are anchored by their centreline, so drop by half the width
        # to put the interior face flush with the top of the cell
        target_pt = DB.XYZ(cell_x + col_spacing / 2.0, cell_top - wt.Width / 2.0, 0)
        text_pt = DB.XYZ(cell_x + col_spacing / 2.0, cell_top - row_spacing / 2.0, 0)

        try:
            new_ids = DB.ElementTransformUtils.CopyElement(
                doc, base_comp.Id, target_pt - base_loc
            )
            new_comp = doc.GetElement(new_ids[0])

            comp_param = new_comp.get_Parameter(DB.BuiltInParameter.LEGEND_COMPONENT)
            if comp_param and not comp_param.IsReadOnly:
                comp_param.Set(wt.Id)

            view_param = new_comp.get_Parameter(
                DB.BuiltInParameter.LEGEND_COMPONENT_VIEW
            )
            if view_param and not view_param.IsReadOnly:
                view_param.Set(-8)

            length_param = new_comp.LookupParameter(
                "Host Length"
            ) or new_comp.LookupParameter("Component Length")
            if length_param and not length_param.IsReadOnly:
                length_param.Set(params["wall_len"])

            place_label(
                doc, view, wt, new_comp, text_pt, annotation, text_type, warnings
            )
            placed += 1

        except Exception as e:
            logger.error(
                "Failed to layout legend component for {}: {}".format(
                    DB.Element.Name.__get__(wt), e
                )
            )

    doc.Delete(base_comp.Id)
    return placed


def offset_sheet_number(number, offset):
    """First number as entered; later ones count up from its trailing digits."""
    if offset == 0:
        return number
    match = re.match(r"^(.*?)(\d+)$", number)
    if not match:
        return "{}-{}".format(number, offset + 1)
    prefix, digits = match.groups()
    return "{}{}".format(prefix, str(int(digits) + offset).zfill(len(digits)))


def resolve_sheet_numbers(doc, first_number, count):
    """Sheet numbers for `count` sheets, asking for a new one on each clash.

    Returns None if the user cancels.
    """
    reserved = [
        sheet.SheetNumber
        for sheet in DB.FilteredElementCollector(doc).OfClass(DB.ViewSheet)
    ]
    numbers = []
    for offset in range(count):
        candidate = offset_sheet_number(first_number, offset)
        if candidate in reserved:
            candidate = forms.ask_for_unique_string(
                reserved_values=reserved,
                default=candidate,
                prompt="Sheet number '{}' already exists.\nEnter a different number:".format(
                    candidate
                ),
                title="Sheet Number In Use",
            )
            if not candidate:
                return None
        reserved.append(candidate)
        numbers.append(candidate)
    return numbers


def create_sheet_with_view(doc, view, number, name, title_block_id):
    sheet = DB.ViewSheet.Create(doc, title_block_id)
    sheet.SheetNumber = number
    sheet.Name = name
    outline = sheet.Outline
    centre = DB.XYZ(
        (outline.Min.U + outline.Max.U) / 2.0, (outline.Min.V + outline.Max.V) / 2.0, 0
    )
    DB.Viewport.Create(doc, sheet.Id, view.Id, centre)
    return sheet


def report(legend_count, placed, sheet_count, warnings):
    lines = [
        "Legends created: {}".format(legend_count),
        "Wall types placed: {}".format(placed),
        "Sheets created: {}".format(sheet_count),
    ]
    if warnings:
        lines.append("\nWARNINGS (Mismatched Numeric Values):")
        lines.extend(sorted(set(warnings)))
    forms.alert("\n".join(lines), title="Complete")


def layout_walls_in_legend():
    doc = revit.doc
    template = doc.ActiveView

    if template.ViewType != DB.ViewType.Legend:
        forms.alert(
            "Please run this script from a Legend view.",
            title="Invalid View",
            warn_icon=True,
        )
        return

    if not find_base_component(doc, template):
        forms.alert(
            "The active legend is used as the template and must contain one legend "
            "component (of any type).\n\nPlace one manually, then run the script again.",
            title="Action Required",
            warn_icon=True,
        )
        return

    wall_types = pick_wall_types(doc)
    if not wall_types:
        return

    params = ask_layout_parameters(doc)
    if not params:
        return

    page_size = params["cols"] * params["rows"]
    pages = [
        wall_types[i : i + page_size] for i in range(0, len(wall_types), page_size)
    ]

    sheet_numbers = []
    if params["sheet_number"]:
        sheet_numbers = resolve_sheet_numbers(doc, params["sheet_number"], len(pages))
        if sheet_numbers is None:
            return

    text_type = DB.FilteredElementCollector(doc).OfClass(DB.TextNoteType).FirstElement()
    taken_view_names = set(
        v.Name for v in DB.FilteredElementCollector(doc).OfClass(DB.View)
    )
    legend_suffixes = sheet_numbers or next_legend_numbers(
        params["legend_name"], taken_view_names, len(pages)
    )
    warnings = []
    placed = 0

    with revit.Transaction("Layout Wall Legends"):
        annotation = activate_symbol(doc, params["annotation_id"])
        activate_symbol(doc, params["title_block_id"])

        for index, page in enumerate(pages):
            view = duplicate_legend(
                template,
                "{} {}".format(params["legend_name"], legend_suffixes[index]),
                taken_view_names,
            )
            placed += place_wall_types(
                doc, view, page, params, annotation, text_type, warnings
            )

            if sheet_numbers:
                create_sheet_with_view(
                    doc,
                    view,
                    sheet_numbers[index],
                    page_name(params["sheet_name"], index, len(pages)),
                    params["title_block_id"],
                )

    report(len(pages), placed, len(sheet_numbers), warnings)


if __name__ == "__main__":
    try:
        layout_walls_in_legend()
    except Exception:
        print(traceback.format_exc())
