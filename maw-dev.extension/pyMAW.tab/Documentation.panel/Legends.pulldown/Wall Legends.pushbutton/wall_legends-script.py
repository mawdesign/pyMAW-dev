# -*- coding: utf-8 -*-
"""Layout Walls In Legend.

Duplicates a template legend (a legend named "_TEMPLATE WALL LEGEND ...") once per
page of selected wall types. Each template slot, a Legend Component with its paired
Generic Annotation, is retyped to a wall type and tagged by legend_tag_lib. Unused
slots are removed, and the legends can be placed on new sheets with the bottom
left corner of the legend box at a fixed point.
"""

# # -------------- Standard Library Imports --------------
import re
import traceback

# # --------------- .NET Imports ---------------
from System.Collections.Generic import List

# # ------------------ pyRevit Imports -------------------
from pyrevit import script, forms
from pyrevit import revit
from pyrevit import DB
from pyrevit.compat import get_elementid_value_func
from rpw.ui import forms as rpw_forms

# # ------------------- module imports -------------------
import wall_legend_lib as lib
from legend_tag_lib import icon_path

logger = script.get_logger()
get_id_value = get_elementid_value_func()

NO_TITLE_BLOCK_LABEL = "<No title block>"
DEFAULT_VIEWPORT_LABEL = "<Default viewport type>"
PREFERRED_VIEWPORT_TYPE = "No Title"
SAVED_KEYS = (
    "draw_insulation",
    "place_studs",
    "tag_layers",
    "dimension_layers",
    "dimension_core",
    "dimension_overall",
    "title_block_type",
    "viewport_type",
)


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


def get_title_block_options(doc):
    """Map "Family: Type" to title block type ElementId; none maps to invalid."""
    symbols = (
        DB.FilteredElementCollector(doc)
        .OfCategory(DB.BuiltInCategory.OST_TitleBlocks)
        .WhereElementIsElementType()
        .ToElements()
    )
    options = {NO_TITLE_BLOCK_LABEL: DB.ElementId.InvalidElementId}
    for symbol in symbols:
        options[symbol_label(symbol)] = symbol.Id
    return options


def label_for(options, value):
    for label, option in options.items():
        if option == value:
            return label
    return None


def default_title_block(options, saved):
    if saved in options:
        return saved
    labels = sorted(label for label in options if label != NO_TITLE_BLOCK_LABEL)
    return labels[0] if labels else NO_TITLE_BLOCK_LABEL


def find_viewport_types(doc):
    """Viewport types, found by category or family name as the category filter misses them."""
    viewports_category = int(DB.BuiltInCategory.OST_Viewports)
    return [
        t
        for t in DB.FilteredElementCollector(doc).OfClass(DB.ElementType)
        if (t.Category and get_id_value(t.Category.Id) == viewports_category)
        or t.FamilyName == "Viewport"
    ]


def get_viewport_type_options(doc):
    """Map viewport type names to ElementIds; the default label maps to invalid."""
    types = find_viewport_types(doc)
    options = {DEFAULT_VIEWPORT_LABEL: DB.ElementId.InvalidElementId}
    for viewport_type in types:
        options[DB.Element.Name.__get__(viewport_type)] = viewport_type.Id
    return options


def ask_parameters(doc, settings):
    """Show the legend and sheet form; return values or None."""
    title_block_options = get_title_block_options(doc)
    viewport_options = get_viewport_type_options(doc)
    viewport_default = DEFAULT_VIEWPORT_LABEL
    for candidate in (settings["viewport_type"], PREFERRED_VIEWPORT_TYPE):
        if candidate in viewport_options:
            viewport_default = candidate
            break
    components = [
        rpw_forms.Label("Legend Name:"),
        rpw_forms.TextBox("legend_name", Text=settings["legend_name"]),
        rpw_forms.Separator(),
        rpw_forms.Label("First Sheet Number (blank = no sheets):"),
        rpw_forms.TextBox("sheet_number", Text=settings["first_sheet_number"]),
        rpw_forms.Label("Sheet Name:"),
        rpw_forms.TextBox("sheet_name", Text=settings["sheet_name"]),
        rpw_forms.Label("Title Block:"),
        rpw_forms.ComboBox(
            "title_block",
            title_block_options,
            default=default_title_block(
                title_block_options, settings["title_block_type"]
            ),
        ),
        rpw_forms.Label("Viewport Type:"),
        rpw_forms.ComboBox("viewport_type", viewport_options, default=viewport_default),
        rpw_forms.Label("Legend Bottom Left on Sheet, X (mm):"),
        rpw_forms.TextBox("corner_x", Text=str(settings["sheet_origin_x_mm"])),
        rpw_forms.Label("Legend Bottom Left on Sheet, Y (mm):"),
        rpw_forms.TextBox("corner_y", Text=str(settings["sheet_origin_y_mm"])),
        rpw_forms.Separator(),
        rpw_forms.CheckBox(
            "draw_insulation",
            "Draw insulation batting",
            default=settings["draw_insulation"],
        ),
        rpw_forms.CheckBox(
            "place_studs", "Place studs", default=settings["place_studs"]
        ),
        rpw_forms.CheckBox(
            "tag_layers", "Tag wall layers", default=settings["tag_layers"]
        ),
        rpw_forms.CheckBox(
            "dimension_layers",
            "Dimension all layers",
            default=settings["dimension_layers"],
        ),
        rpw_forms.CheckBox(
            "dimension_core", "Dimension core", default=settings["dimension_core"]
        ),
        rpw_forms.CheckBox(
            "dimension_overall",
            "Dimension overall thickness",
            default=settings["dimension_overall"],
        ),
        rpw_forms.Button("Continue"),
    ]
    form = rpw_forms.FlexForm("Wall Legend Parameters", components)
    form.show()

    if not form.values:
        return None
    try:
        margin = float(settings["viewport_box_margin_mm"])
        corner = DB.XYZ(
            lib.mm_to_ft(float(form.values["corner_x"]) - margin),
            lib.mm_to_ft(float(form.values["corner_y"]) - margin),
            0,
        )
    except ValueError:
        forms.alert("Please enter valid numbers for the sheet position.")
        return None
    return {
        "corner": corner,
        "draw_insulation": form.values["draw_insulation"],
        "place_studs": form.values["place_studs"],
        "tag_layers": form.values["tag_layers"],
        "dimension_layers": form.values["dimension_layers"],
        "dimension_core": form.values["dimension_core"],
        "dimension_overall": form.values["dimension_overall"],
        "title_block_type": label_for(title_block_options, form.values["title_block"]),
        "viewport_type": label_for(viewport_options, form.values["viewport_type"]),
        "viewport_type_id": form.values["viewport_type"],
        "legend_name": form.values["legend_name"].strip() or settings["legend_name"],
        "sheet_number": form.values["sheet_number"].strip(),
        "sheet_name": form.values["sheet_name"].strip() or settings["sheet_name"],
        "title_block_id": form.values["title_block"],
    }


def activate_symbol(doc, symbol_id):
    if symbol_id == DB.ElementId.InvalidElementId:
        return
    symbol = doc.GetElement(symbol_id)
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()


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


def create_sheet_with_view(doc, view, number, name, params):
    """Create a sheet and place the legend with its box's bottom left on the corner.

    Note: params["corner"] already allows for the margin between the viewport box
    and the legend's contents.
    """
    sheet = DB.ViewSheet.Create(doc, params["title_block_id"])
    sheet.SheetNumber = number
    sheet.Name = name
    outline = sheet.Outline
    centre = DB.XYZ(
        (outline.Min.U + outline.Max.U) / 2.0, (outline.Min.V + outline.Max.V) / 2.0, 0
    )
    viewport = DB.Viewport.Create(doc, sheet.Id, view.Id, centre)
    if params["viewport_type_id"] != DB.ElementId.InvalidElementId:
        viewport.ChangeTypeId(params["viewport_type_id"])
    doc.Regenerate()
    corner = viewport.GetBoxOutline().MinimumPoint
    shift = DB.XYZ(params["corner"].X - corner.X, params["corner"].Y - corner.Y, 0)
    viewport.SetBoxCenter(viewport.GetBoxCenter() + shift)
    return sheet


def set_progress_title(progress, state):
    text = "Sheet {sheet} of {sheets}, wall {wall} of {walls}".format(**state)
    try:
        progress.Title = text
        progress.title = text
    except Exception:
        pass


def report(
    legend_count,
    placed,
    wall_type_count,
    sheet_count,
    insulation,
    studs,
    dimensions,
    tags,
    warnings,
):
    summary = (
        "{} legends, {} of {} wall types placed, {} insulation layers, "
        "{} studs, {} dimensions, {} layer tags, {} sheets".format(
            legend_count,
            placed,
            wall_type_count,
            insulation,
            studs,
            dimensions,
            tags,
            sheet_count,
        )
    )
    if tags:
        summary += (
            "\n\nThe layer tags are selected but not yet reading their materials. "
            "Press the left arrow once, the right arrow once, then Escape."
        )
    if warnings or placed != wall_type_count:
        forms.alert(
            "{}\n\nWARNINGS:\n{}".format(summary, "\n".join(sorted(set(warnings)))),
            title="Wall Legends: Completed With Warnings",
            warn_icon=True,
        )
    elif tags:
        forms.alert(summary, title="Wall Legends: Update Layer Tags")
    else:
        forms.toast(summary, title="Wall Legends", icon=icon_path(__file__))


def layout_walls_in_legend():
    doc = revit.doc

    lib.ensure_wall_legend_parameters()
    settings = lib.load_settings()
    template = lib.choose_template(doc, settings)
    lib.offer_template_link_parameter(doc, template)

    slots, warnings = lib.read_slots(doc, template)
    capacity = len([s for s in slots if s.usable])
    if not capacity:
        forms.alert(
            "The template '{}' has no plan or section legend components.".format(
                template.Name
            ),
            warn_icon=True,
            exitscript=True,
        )

    wall_types = pick_wall_types(doc)
    if not wall_types:
        return

    params = ask_parameters(doc, settings)
    if not params:
        return

    changed = False
    for key in SAVED_KEYS:
        if params[key] != settings[key]:
            settings[key] = params[key]
            changed = True

    pages = [wall_types[i : i + capacity] for i in range(0, len(wall_types), capacity)]

    sheet_numbers = []
    if params["sheet_number"]:
        sheet_numbers = resolve_sheet_numbers(doc, params["sheet_number"], len(pages))
        if sheet_numbers is None:
            return

    taken_view_names = set(
        v.Name for v in DB.FilteredElementCollector(doc).OfClass(DB.View)
    )
    legend_suffixes = sheet_numbers or next_legend_numbers(
        params["legend_name"], taken_view_names, len(pages)
    )
    placed = 0
    insulation = 0
    studs = 0
    dimensions = 0
    tags = 0
    tag_ids = []
    progress_steps = [0]
    materials_seen = set()
    layer_elements = lib.filter_layer_elements(
        settings["layer_elements"], params["draw_insulation"], params["place_studs"]
    )

    with revit.Transaction("Layout Wall Legends"):
        activate_symbol(doc, params["title_block_id"])

        total_steps = len(wall_types) + len(sheet_numbers)

        with forms.ProgressBar(
            title="Step {value} of {max_value}", cancellable=False
        ) as progress:

            def advance():
                progress_steps[0] += 1
                progress.update_progress(progress_steps[0], total_steps)
                set_progress_title(progress, state)

            def wall_done():
                state["wall"] += 1
                advance()

            state = {
                "sheet": 1,
                "sheets": len(pages),
                "wall": 0,
                "walls": len(wall_types),
            }
            set_progress_title(progress, state)
            for index, page in enumerate(pages):
                state.update(sheet=index + 1)
                view = duplicate_legend(
                    template,
                    "{} {}".format(params["legend_name"], legend_suffixes[index]),
                    taken_view_names,
                )
                page_placed, page_insulation, page_studs, page_dimensions, page_tags = (
                    lib.fill_page(
                        doc,
                        view,
                        slots,
                        page,
                        warnings,
                        settings,
                        layer_elements,
                        materials_seen,
                        wall_done,
                        tag_ids,
                    )
                )
                placed += page_placed
                insulation += page_insulation
                studs += page_studs
                dimensions += page_dimensions
                tags += page_tags

                if sheet_numbers:
                    create_sheet_with_view(
                        doc,
                        view,
                        sheet_numbers[index],
                        page_name(params["sheet_name"], index, len(pages)),
                        params,
                    )
                    advance()

    if tag_ids:
        revit.uidoc.Selection.SetElementIds(List[DB.ElementId](tag_ids))

    if params["draw_insulation"] and not insulation:
        warnings.append(lib.explain_no_insulation(layer_elements, materials_seen))

    if changed:
        lib.save_settings(settings)

    report(
        len(pages),
        placed,
        len(wall_types),
        len(sheet_numbers),
        insulation,
        studs,
        dimensions,
        tags,
        warnings,
    )


if __name__ == "__main__":
    try:
        layout_walls_in_legend()
    except Exception:
        print(traceback.format_exc())
