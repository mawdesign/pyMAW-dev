# -*- coding: utf-8 -*-
"""Shared helpers for the wall legend tools.

Settings are stored as one line of JSON in the Project Information parameter
named by SETTINGS_PARAM. A template is a legend view whose name starts with
TEMPLATE_PREFIX. It holds one Legend Component per slot, each paired with a
Generic Annotation, and generated legends are duplicates of it.
"""

# # -------------- Standard Library Imports --------------
import json
import math
import re

# # ------------------ pyRevit Imports -------------------
from pyrevit import revit, DB, forms, script
from pyrevit.framework import List

# # ------------------- module imports -------------------
from curved_insulation_lib import MIN_CURVE_LENGTH_FT, batting_chords, weave

# # ------------------- module imports -------------------
from legend_tag_lib import (
    COMPONENT_ID_PARAM,
    ensure_parameters,
    find_parameter,
    get_id_value,
    get_linked_component_id,
    offer_component_id_parameter,
    set_component_link,
    tag_annotation,
)

logger = script.get_logger()

SETTINGS_PARAM = "WALL_LEGEND_SETTINGS"
SETTINGS_GUID = "3e861186-b229-4b51-8162-b40110d97daa"
TEMPLATE_PREFIX = "_TEMPLATE WALL LEGEND"
MM_PER_FOOT = 304.8
MOVE_TOLERANCE_FT = 1e-4
BATTING_MARKER = "<Insulation Batting Lines>"
STUD_DEPTH_TOLERANCE_MM = 5.0
COPY_AWAY_FT = 100.0
DEFAULT_STAGGER_SPACING_MM = 600.0
STUD_KEYS = ("family", "type", "sizes", "staggered", "spacing_mm")
LINE_WIDTH_PARAMETERS = ("Insulation Width", "Width")
DIMENSION_KEYS = ("dimension_layers", "dimension_core", "dimension_overall")


def default_settings():
    return {
        "template_name": None,
        "legend_name": "WALL TYPES",
        "sheet_name": "Wall Types",
        "first_sheet_number": "",
        "viewport_box_margin_mm": 7.3,
        "draw_insulation": True,
        "sheet_origin_x_mm": 0.0,
        "sheet_origin_y_mm": 0.0,
        "place_studs": True,
        "tag_layers": False,
        "material_tag": None,
        "layer_tag_pitch_mm": 5.0,
        "layer_tag_text_offset_mm": 10.0,
        "path_line_style": "Thin Lines",
        "warning_text_type": None,
        "warning_note_offset_mm": 2.0,
        "title_block_type": None,
        "viewport_type": None,
        "snap_line": "DI__Generic_Line_WM : Invisible",
        "insulation_inset_mm": 5.0,
        "insulation_segment_factor": 1.05,
        "insulation_min_width_mm": 10.0,
        "dimension_layers": False,
        "dimension_core": False,
        "dimension_overall": False,
        "dimension_offset_mm": 10.0,
        "dimension_spacing_mm": 7.0,
        "section_stud_base_offset_mm": 0.0,
        "layer_elements": {},
    }


def mm_to_ft(mm):
    return mm / MM_PER_FOOT


def ensure_wall_legend_parameters():
    ensure_parameters([(SETTINGS_PARAM, DB.BuiltInCategory.OST_ProjectInformation)])


def load_settings():
    settings = default_settings()
    parameter = find_parameter(
        revit.doc.ProjectInformation, SETTINGS_PARAM, SETTINGS_GUID
    )
    if not parameter or not parameter.HasValue:
        return settings
    try:
        settings.update(json.loads(parameter.AsString()))
    except ValueError:
        forms.alert(
            "The {} parameter does not hold valid JSON, so default settings are "
            "used.".format(SETTINGS_PARAM),
            warn_icon=True,
        )
    return settings


def validate_settings(settings):
    """Return (message, key) problems found in a settings object (empty when valid).

    The key is the JSON key the problem is about, or None.
    """
    if not isinstance(settings, dict):
        return [("The settings must be a JSON object {...}.", None)]
    problems = []
    snap_line = settings.get("snap_line")
    if snap_line and ":" not in snap_line:
        problems.append(('snap_line must be "Family : Type".', "snap_line"))
    material_tag = settings.get("material_tag")
    if material_tag and ":" not in material_tag:
        problems.append(('material_tag must be "Family : Type".', "material_tag"))
    entries = settings.get("layer_elements", {})
    if not isinstance(entries, dict):
        return [("layer_elements must be an object {...}.", "layer_elements")]
    for name, entry in entries.items():
        if not isinstance(entry, dict):
            problems.append(("'{}': the entry must be an object.".format(name), name))
            continue
        unknown = sorted(set(entry) - set(["insulation", "stud"]))
        if unknown:
            problems.append(
                ("'{}': unknown key(s) {}.".format(name, ", ".join(unknown)), name)
            )
        if "insulation" in entry and not isinstance(entry["insulation"], basestring):
            problems.append(("'{}': insulation must be text.".format(name), name))
        elif entry.get("insulation") and (
            entry["insulation"] != BATTING_MARKER and ":" not in entry["insulation"]
        ):
            problems.append(
                (
                    "'{}': insulation must be {} or \"Family : Type\".".format(
                        name, BATTING_MARKER
                    ),
                    name,
                )
            )
        stud = entry.get("stud")
        if "stud" in entry:
            if not isinstance(stud, dict) or not (
                stud.get("family") and stud.get("type")
            ):
                problems.append(
                    ('\'{}\': stud needs both "family" and "type".'.format(name), name)
                )
            elif set(stud) - set(STUD_KEYS):
                problems.append(
                    (
                        "'{}': unknown stud key(s) {}.".format(
                            name, ", ".join(sorted(set(stud) - set(STUD_KEYS)))
                        ),
                        name,
                    )
                )
            elif "sizes" in stud and not (
                isinstance(stud["sizes"], list)
                and stud["sizes"]
                and all(isinstance(size, (int, float)) for size in stud["sizes"])
            ):
                problems.append(
                    ("'{}': stud sizes must be a list of numbers.".format(name), name)
                )
            elif "spacing_mm" in stud and not (
                isinstance(stud["spacing_mm"], (int, float)) and stud["spacing_mm"] > 0
            ):
                problems.append(
                    (
                        "'{}': stud spacing_mm must be a number above 0.".format(name),
                        name,
                    )
                )
            elif "{depth}" not in stud["type"]:
                problems.append(
                    (
                        "'{}': the stud type should contain {{depth}}.".format(name),
                        name,
                    )
                )
    return problems


def save_settings(settings):
    parameter = find_parameter(
        revit.doc.ProjectInformation, SETTINGS_PARAM, SETTINGS_GUID
    )
    if not parameter or parameter.IsReadOnly:
        forms.alert("The {} parameter is not available.".format(SETTINGS_PARAM))
        return False
    text = json.dumps(settings, sort_keys=True, separators=(",", ":"))
    try:
        with revit.Transaction("Wall Legends: Save settings"):
            parameter.Set(text)
    except Exception as error:
        forms.alert(
            "Could not save settings. Another user may be editing Project "
            "Information.\n\n{}".format(error)
        )
        return False
    return True


def find_template_legends(doc):
    prefix = TEMPLATE_PREFIX.lower()
    return [
        view
        for view in DB.FilteredElementCollector(doc).OfClass(DB.View)
        if view.ViewType == DB.ViewType.Legend
        and not view.IsTemplate
        and view.Name.lower().startswith(prefix)
    ]


def choose_template(doc, settings):
    """The template legend to use; with several, ask every time, defaulting to the last."""
    templates = find_template_legends(doc)
    if not templates:
        forms.alert(
            "No legend found with a name starting '{}'.".format(TEMPLATE_PREFIX),
            exitscript=True,
        )
    if len(templates) == 1:
        return templates[0]
    last_used = settings.get("template_name")
    by_name = dict((template.Name, template) for template in templates)
    names = sorted(by_name, key=lambda name: name.lower())
    selected = forms.ask_for_one_item(
        names,
        default=last_used if last_used in by_name else names[0],
        prompt="Select the template legend to use:",
        title="Wall Legends: Template",
    )
    if not selected:
        script.exit()
    template = by_name[selected]
    if template.Name != last_used:
        settings["template_name"] = template.Name
        save_settings(settings)
    return template


def collect_in_view(doc, view, category):
    return list(
        DB.FilteredElementCollector(doc, view.Id)
        .OfCategory(category)
        .WhereElementIsNotElementType()
    )


def offer_template_link_parameter(doc, view):
    annotations = collect_in_view(doc, view, DB.BuiltInCategory.OST_GenericAnnotation)
    return offer_component_id_parameter(annotations)


def get_element_point(view, element):
    """Insertion point of an annotation or centre of a component's bounds."""
    location = element.Location
    if isinstance(location, DB.LocationPoint):
        return DB.XYZ(location.Point.X, location.Point.Y, 0)
    bbox = element.get_BoundingBox(view)
    if not bbox:
        return None
    return DB.XYZ((bbox.Min.X + bbox.Max.X) / 2.0, (bbox.Min.Y + bbox.Max.Y) / 2.0, 0)


def get_view_kind(component):
    """Return the component's view as plan, section or elevation (None if unknown)."""
    parameter = component.get_Parameter(DB.BuiltInParameter.LEGEND_COMPONENT_VIEW)
    text = ((parameter.AsValueString() if parameter else "") or "").lower()
    for kind in ("elevation", "section", "plan"):
        if kind in text:
            return kind
    return None


class Slot(object):
    """One template position: a Legend Component and its paired annotation.

    Note: top and right are the component's bounds in the template. The exterior
    face is the top in plan and the right in section, and replacement components
    are moved so that face lands where the template's did.
    """

    def __init__(self, view, component, annotation, kind):
        bbox = component.get_BoundingBox(view)
        self.kind = kind
        self.usable = kind in ("plan", "section")
        self.component_point = get_element_point(view, component)
        self.annotation_point = (
            get_element_point(view, annotation) if annotation else None
        )
        self.has_annotation = annotation is not None
        self.top = bbox.Max.Y
        self.right = bbox.Max.X
        self.height = bbox.Max.Y - bbox.Min.Y


def pair_annotations(view, components, annotations):
    """Pair each component with an annotation by link, then by nearest unused."""
    by_id = dict((get_id_value(c.Id), c) for c in components)
    paired = {}
    for annotation in annotations:
        linked = by_id.get(get_linked_component_id(annotation))
        if linked is not None and get_id_value(linked.Id) not in paired:
            paired[get_id_value(linked.Id)] = annotation
    unused = [a for a in annotations if a not in paired.values()]
    for component in components:
        key = get_id_value(component.Id)
        if key in paired or not unused:
            continue
        point = get_element_point(view, component)
        nearest = min(
            unused, key=lambda a: point.DistanceTo(get_element_point(view, a))
        )
        paired[key] = nearest
        unused.remove(nearest)
    return paired


def order_slots(slots):
    """Reading order: rows from the top, each row left to right."""
    tolerance = max(min(s.height for s in slots) * 0.5, MOVE_TOLERANCE_FT)
    ordered = sorted(slots, key=lambda s: -s.component_point.Y)
    rows, row_y = [], None
    for slot in ordered:
        if row_y is None or slot.component_point.Y < row_y - tolerance:
            rows.append([])
            row_y = slot.component_point.Y
        rows[-1].append(slot)
    return [s for row in rows for s in sorted(row, key=lambda s: s.component_point.X)]


def read_slots(doc, view):
    """Slots of a template legend in reading order, plus warnings."""
    components = collect_in_view(doc, view, DB.BuiltInCategory.OST_LegendComponents)
    annotations = collect_in_view(doc, view, DB.BuiltInCategory.OST_GenericAnnotation)
    paired = pair_annotations(view, components, annotations)
    warnings, slots = [], []
    for component in components:
        kind = get_view_kind(component)
        if kind is None:
            warnings.append("A template component has an unrecognised view; plan used.")
            kind = "plan"
        annotation = paired.get(get_id_value(component.Id))
        if kind == "elevation":
            warnings.append("Template elevation components are skipped.")
        elif annotation is None:
            warnings.append("A template component has no annotation to pair with.")
        slots.append(Slot(view, component, annotation, kind))
    return (order_slots(slots) if slots else []), sorted(set(warnings))


def nearest_to(view, point, elements):
    if not elements:
        return None
    return min(elements, key=lambda e: point.DistanceTo(get_element_point(view, e)))


def bind_slots(doc, slots, view):
    """Match template slots to the identically placed elements of a duplicate."""
    components = collect_in_view(doc, view, DB.BuiltInCategory.OST_LegendComponents)
    annotations = collect_in_view(doc, view, DB.BuiltInCategory.OST_GenericAnnotation)
    bound = []
    for slot in slots:
        component = nearest_to(view, slot.component_point, components)
        annotation = (
            nearest_to(view, slot.annotation_point, annotations)
            if slot.has_annotation
            else None
        )
        if component is None:
            raise Exception(
                "No legend component found in duplicated view '{}'.".format(view.Name)
            )
        bound.append((slot, component, annotation))
    return bound


def align_to_slot(doc, view, component, slot):
    """Move a retyped component so its exterior face sits where the template's did."""
    bbox = component.get_BoundingBox(view)
    if slot.kind == "plan":
        offset = DB.XYZ(0, slot.top - bbox.Max.Y, 0)
    else:
        offset = DB.XYZ(slot.right - bbox.Max.X, 0, 0)
    if offset.GetLength() > MOVE_TOLERANCE_FT:
        DB.ElementTransformUtils.MoveElement(doc, component.Id, offset)


def filter_layer_elements(layer_elements, insulation, studs):
    """The mapping reduced to the element kinds switched on."""
    filtered = {}
    for name, entry in layer_elements.items():
        kept = dict(
            (key, value)
            for key, value in entry.items()
            if (key == "insulation" and insulation) or (key == "stud" and studs)
        )
        if kept:
            filtered[name] = kept
    return filtered


def explain_no_insulation(layer_elements, materials_seen):
    """Why nothing was drawn: no mapping, or no mapped material among the layers."""
    mapped = sorted(
        name for name, entry in layer_elements.items() if entry.get("insulation")
    )
    if not mapped:
        return (
            "No insulation was drawn: there are no insulation entries in "
            "layer_elements in the {} parameter.".format(SETTINGS_PARAM)
        )
    return (
        "No insulation was drawn: none of the mapped materials ({}) matched a layer "
        "material in the placed wall types ({}).".format(
            "; ".join(mapped[:10]), "; ".join(sorted(materials_seen)[:20])
        )
    )


def find_batting_reference(doc, view):
    """The reference insulation batting line a template holds for copying, or None."""
    for curve in DB.FilteredElementCollector(doc, view.Id).OfClass(DB.CurveElement):
        if (
            isinstance(curve, DB.DetailCurve)
            and curve.CurveElementType == DB.CurveElementType.Insulation
        ):
            return curve
    return None


def get_mapped_layers(doc, wall_type, layer_lookup, materials_seen):
    """Return (layers, total width) for a wall type.

    Each layer is (offset from the exterior face, width, entry, material name)
    for the layers
    whose material has an insulation or stud entry in the mapping. Material names
    of every layer are added to `materials_seen`.
    """
    structure = wall_type.GetCompoundStructure()
    if structure is None:
        return [], 0.0
    layers, offset = [], 0.0
    for layer in structure.GetLayers():
        material = doc.GetElement(layer.MaterialId)
        entry = layer_lookup.get(material.Name.lower()) if material else None
        if material and layer.Width > 0:
            materials_seen.add(material.Name)
        if layer.Width > 0 and entry and (entry.get("insulation") or entry.get("stud")):
            layers.append((offset, layer.Width, entry, material.Name))
        offset += layer.Width
    return layers, offset


def batting_line(kind, bbox, offset, width):
    """Centre line of a layer: along the length, measured in from the exterior face."""
    centre = offset + width / 2.0
    if kind == "plan":
        y = bbox.Max.Y - centre
        return DB.Line.CreateBound(DB.XYZ(bbox.Min.X, y, 0), DB.XYZ(bbox.Max.X, y, 0))
    x = bbox.Max.X - centre
    return DB.Line.CreateBound(DB.XYZ(x, bbox.Min.Y, 0), DB.XYZ(x, bbox.Max.Y, 0))


def place_line_instance(doc, view, symbol, curve, width=None):
    """Place a line-based detail instance; sets a Width parameter when it has one."""
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()
    instance = doc.Create.NewFamilyInstance(curve, symbol, view)
    if width is not None:
        for name in LINE_WIDTH_PARAMETERS:
            parameter = instance.LookupParameter(name)
            if (
                parameter
                and not parameter.IsReadOnly
                and parameter.StorageType == DB.StorageType.Double
            ):
                parameter.Set(width)
                break
    return instance


def get_line_symbol(doc, text, cache, warnings):
    """find_line_symbol, remembered so each family is searched for once.

    Its warnings are repeated on every call so each affected wall reports them.
    """
    key = text.lower()
    if key not in cache:
        found = []
        cache[key] = (find_line_symbol(doc, text, found), found)
    symbol, messages = cache[key]
    warnings.extend(messages)
    return symbol


def copy_batting(doc, reference, curve, width, warnings, batting_ids):
    """Copy the reference batting onto a curve; a failed copy is deleted again.

    The copy is made well away from the reference, so Revit cannot join its ends to
    the reference's ends and drag them along when the copy's curve is set.
    """
    new_ids = DB.ElementTransformUtils.CopyElement(
        doc, reference.Id, DB.XYZ(0, COPY_AWAY_FT, 0)
    )
    batting = doc.GetElement(new_ids[0])
    try:
        batting.GeometryCurve = curve
    except Exception as error:
        doc.Delete(batting.Id)
        warnings.append("A batting segment could not be drawn: {}".format(error))
        return False
    width_parameter = batting.get_Parameter(DB.BuiltInParameter.INSULATION_WIDTH)
    if width_parameter and not width_parameter.IsReadOnly:
        width_parameter.Set(width)
    batting_ids.append(batting.Id)
    return True


def draw_insulation(
    doc, view, kind, bbox, layers, reference, settings, warnings, batting_ids, cache
):
    """Draw insulation over each insulation layer; returns the number drawn.

    "<Insulation Batting Lines>" copies the template's batting line. "Family : Type"
    places a line-based detail family along the layer centre. Both are drawn
    `insulation_inset_mm` narrower than the layer so they do not cover its boundary
    lines, and layers narrower than `insulation_min_width_mm` are skipped.
    """
    drawn = 0
    minimum = mm_to_ft(settings["insulation_min_width_mm"])
    inset = mm_to_ft(settings["insulation_inset_mm"])
    for offset, width, entry, _ in layers:
        setting = entry.get("insulation")
        if not setting or width < minimum:
            continue
        curve = batting_line(kind, bbox, offset, width)
        if setting == BATTING_MARKER:
            if reference is None:
                warnings.append("The template has no insulation batting line to copy.")
                continue
            if not copy_batting(
                doc, reference, curve, width - inset, warnings, batting_ids
            ):
                continue
        elif ":" in setting:
            symbol = get_line_symbol(doc, setting, cache, warnings)
            if symbol is None:
                continue
            instance = place_line_instance(doc, view, symbol, curve, width - inset)
            batting_ids.append(instance.Id)
        else:
            warnings.append(
                "Insulation '{}' must be {} or \"Family : Type\".".format(
                    setting, BATTING_MARKER
                )
            )
            continue
        drawn += 1
    return drawn


def find_stud_symbols(doc, family_name, cache, warnings):
    """Return ([(type name, symbol)], line based) for a Detail Item family.

    The list is empty, with a warning, when the family is not loaded.
    """
    key = family_name.lower()
    if key not in cache:
        symbols = []
        line_based = False
        for symbol in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol):
            family = symbol.Family
            if family.Name.lower() != key:
                continue
            line_based = (
                family.FamilyPlacementType == DB.FamilyPlacementType.CurveBasedDetail
            )
            symbols.append((DB.Element.Name.__get__(symbol), symbol))
        message = (
            None
            if symbols
            else "Stud family '{}' is not loaded in the project.".format(family_name)
        )
        cache[key] = (symbols, line_based, message)
    symbols, line_based, message = cache[key]
    if message:
        warnings.append(message)
    return symbols, line_based


def match_stud_symbol(symbols, stud, depth_mm, warnings, step_down=False):
    """Return (symbol, depth mm, reducible) for a stud entry and layer width.

    The type name must fit the entry's pattern and, when the entry lists sizes, be
    one of them. The closest depth to `depth_mm` is used; with `step_down` the next
    smaller depth is used instead, and `reducible` says whether there was one.
    Returns (None, None, False) with a warning when nothing matches.
    """
    pattern = stud["type"]
    sizes = stud.get("sizes")
    expression = re.compile(
        "^{}$".format(
            re.escape(pattern).replace(re.escape("{depth}"), r"(\d+(?:\.\d+)?)")
        )
    )
    candidates = []
    for name, symbol in symbols:
        found = expression.match(name)
        if not found:
            continue
        depth = float(found.group(1))
        if sizes is None or any(abs(depth - size) < 0.01 for size in sizes):
            candidates.append((abs(depth - depth_mm), depth, symbol))
    if not candidates:
        warnings.append(
            "No stud type matches '{}'{}.".format(
                pattern, " in the sizes {}".format(sizes) if sizes else ""
            )
        )
        return None, None, False
    difference, depth, symbol = min(candidates, key=lambda c: (c[0], c[1]))
    if difference > STUD_DEPTH_TOLERANCE_MM:
        warnings.append(
            "The closest stud for a {:.0f} mm layer is {:.0f} mm ('{}').".format(
                depth_mm, depth, pattern
            )
        )
    if not step_down:
        return symbol, depth, True
    smaller = [c for c in candidates if c[1] < depth]
    if not smaller:
        return symbol, depth, False
    _, depth, symbol = max(smaller, key=lambda c: c[1])
    return symbol, depth, True


def is_staggered(entry):
    return bool(entry.get("stud", {}).get("staggered"))


def stud_point(kind, bbox, offset, width, base_offset, left_depth=None):
    """Plan: centre of the layer and of the length. Section: base of the layer.

    With `left_depth` a section stud of that depth is placed against the interior
    (left) face of the layer instead of at its centre.
    """
    centre = offset + width / 2.0
    if kind == "plan":
        return DB.XYZ((bbox.Min.X + bbox.Max.X) / 2.0, bbox.Max.Y - centre, 0)
    if left_depth is not None:
        return DB.XYZ(
            bbox.Max.X - offset - width + left_depth / 2.0, bbox.Min.Y + base_offset, 0
        )
    return DB.XYZ(bbox.Max.X - centre, bbox.Min.Y + base_offset, 0)


def get_stud_symbol(doc, entry, width, cache, warnings, step_down=False):
    """Return (symbol, depth mm, line based, reducible) for a stud entry."""
    stud = entry["stud"]
    symbols, line_based = find_stud_symbols(doc, stud["family"], cache, warnings)
    if not symbols:
        return None, None, False, False
    symbol, depth, reducible = match_stud_symbol(
        symbols, stud, width * MM_PER_FOOT, warnings, step_down
    )
    return symbol, depth, line_based, reducible


def create_stud(doc, view, symbol, point, rotate):
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()
    instance = doc.Create.NewFamilyInstance(point, symbol, view)
    if rotate:
        axis = DB.Line.CreateBound(point, point + DB.XYZ.BasisZ)
        DB.ElementTransformUtils.RotateElement(doc, instance.Id, axis, -math.pi / 2.0)
    return instance


def place_studs(doc, view, kind, bbox, layers, settings, cache, warnings, stud_ids):
    """Place one stud detail item per layer with a stud entry; returns the number."""
    start = len(stud_ids)
    base_offset = mm_to_ft(settings["section_stud_base_offset_mm"])
    for offset, width, entry, _ in layers:
        if not entry.get("stud"):
            continue
        symbol, _, line_based, _ = get_stud_symbol(doc, entry, width, cache, warnings)
        if symbol is None:
            continue
        if line_based:
            instance = place_line_instance(
                doc, view, symbol, batting_line(kind, bbox, offset, width)
            )
        else:
            point = stud_point(kind, bbox, offset, width, base_offset)
            instance = create_stud(doc, view, symbol, point, kind == "plan")
        stud_ids.append(instance.Id)
    return len(stud_ids) - start


def staggered_choice(doc, layer, cache, warnings):
    """Return (symbol, depth mm) to stagger a layer with, or None to draw it regular.

    A warning says why when it cannot be staggered.
    """
    _, width, entry, _ = layer
    symbol, depth, line_based, reducible = get_stud_symbol(
        doc, entry, width, cache, warnings, True
    )
    if symbol is None:
        return None
    if line_based:
        warnings.append(
            "A line-based stud family cannot be staggered; drawn as a regular wall."
        )
        return None
    if not reducible:
        warnings.append(
            "The {:.0f} mm layer is too narrow to stagger studs (smallest valid stud "
            "{:.0f} mm); drawn as a regular wall.".format(width * MM_PER_FOOT, depth)
        )
        return None
    return symbol, depth


def place_section_stagger(doc, view, bbox, layer, choice, settings, stud_ids):
    """One reduced stud at the base of a section layer, against its interior face."""
    offset, width, _, _ = layer
    symbol, depth = choice
    point = stud_point(
        "section",
        bbox,
        offset,
        width,
        mm_to_ft(settings["section_stud_base_offset_mm"]),
        mm_to_ft(depth),
    )
    stud_ids.append(create_stud(doc, view, symbol, point, False).Id)


def stagger_positions(length, spacing):
    """Stud positions along a length: one every spacing / 2, centred on the length."""
    step = spacing / 2.0
    count = max(1, int(length / step + 1e-6))
    first = (length - (count - 1) * step) / 2.0
    return [first + index * step for index in range(count)]


def get_path_style(doc, settings, cache, warnings):
    """The line style for staggered insulation paths, matched ignoring < >."""
    if "path style" not in cache:
        wanted = settings["path_line_style"].strip("<> ").lower()
        lines = doc.Settings.Categories.get_Item(DB.BuiltInCategory.OST_Lines)
        style = None
        for sub in lines.SubCategories:
            if sub.Name.strip("<> ").lower() == wanted:
                style = sub.GetGraphicsStyle(DB.GraphicsStyleType.Projection)
                break
        message = (
            None
            if style
            else "Line style '{}' was not found; insulation paths use the default.".format(
                settings["path_line_style"]
            )
        )
        cache["path style"] = (style, message)
    style, message = cache["path style"]
    if message:
        warnings.append(message)
    return style


def weave_path(bbox, top, bottom, batting_width, xs, step):
    """Pieces of the insulation centreline weaving between the studs.

    The batting stays inside the layer: at a top stud the path hugs the bottom face
    and at a bottom stud the top face. Tangent arcs continue past both ends as if
    another stud stood one step beyond, and are clipped to the component.
    """
    half = batting_width / 2.0

    def level(index):
        return bottom + half if index % 2 == 0 else top - half

    points = [(xs[0] - step, level(-1))]
    points += [(x, level(index)) for index, x in enumerate(xs)]
    points.append((xs[-1] + step, level(len(xs))))
    return weave(
        [(bbox.Min.X + x, y) for x, y in points],
        bbox.Min.X,
        bbox.Max.X,
    )


def draw_woven_insulation(
    doc, view, pieces, reference, batting_width, settings, style, warnings, batting_ids
):
    """Keep the path as detail curves and copy batting along them."""
    ratio = reference.get_Parameter(DB.BuiltInParameter.INSULATION_SCALE).AsDouble()
    loop = batting_width / ratio if ratio > 0 else 0.0
    for piece in pieces:
        path = doc.Create.NewDetailCurve(view, piece)
        if style is not None:
            path.LineStyle = style
    if loop <= MIN_CURVE_LENGTH_FT:
        warnings.append("The batting line's scale ratio is not usable.")
        return
    for chord in batting_chords(pieces, loop, settings["insulation_segment_factor"]):
        copy_batting(doc, reference, chord, batting_width, warnings, batting_ids)


def place_staggered(
    doc,
    view,
    bbox,
    layer,
    choice,
    reference,
    settings,
    line_cache,
    warnings,
    stud_ids,
    batting_ids,
):
    """Staggered studs and woven insulation for one plan layer.

    Returns the layer to treat as an ordinary layer afterwards, or None when done.
    """
    offset, width, entry, name = layer
    symbol, depth = choice
    top = bbox.Max.Y - offset
    bottom = top - width
    depth_ft = mm_to_ft(depth)
    step = mm_to_ft(entry["stud"].get("spacing_mm", DEFAULT_STAGGER_SPACING_MM)) / 2.0
    xs = stagger_positions(bbox.Max.X - bbox.Min.X, step * 2.0)
    for index, x in enumerate(xs):
        y = top - depth_ft / 2.0 if index % 2 == 0 else bottom + depth_ft / 2.0
        point = DB.XYZ(bbox.Min.X + x, y, 0)
        stud_ids.append(create_stud(doc, view, symbol, point, True).Id)

    setting = entry.get("insulation")
    if not setting:
        return None
    batting_width = depth_ft - mm_to_ft(settings["insulation_inset_mm"])
    if setting != BATTING_MARKER:
        warnings.append(
            "{}: line-based insulation is placed straight in staggered layers.".format(
                name
            )
        )
        return (offset, width, {"insulation": setting}, name)
    if reference is None:
        warnings.append("The template has no insulation batting line to copy.")
        return None
    draw_woven_insulation(
        doc,
        view,
        weave_path(bbox, top, bottom, batting_width, xs, step),
        reference,
        batting_width,
        settings,
        get_path_style(doc, settings, line_cache, warnings),
        warnings,
        batting_ids,
    )
    return None


def find_line_symbol(doc, snap_line, warnings):
    """The line-based detail symbol named "Family : Type", or None with a warning."""
    family_name, _, type_name = snap_line.partition(":")
    family_name, type_name = family_name.strip().lower(), type_name.strip().lower()
    for symbol in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol):
        if (
            symbol.Family.Name.lower() == family_name
            and DB.Element.Name.__get__(symbol).lower() == type_name
        ):
            if symbol.Family.FamilyPlacementType != (
                DB.FamilyPlacementType.CurveBasedDetail
            ):
                warnings.append("'{}' is not a line-based family.".format(snap_line))
                return None
            return symbol
    warnings.append("Snap line '{}' is not loaded in the project.".format(snap_line))
    return None


def get_boundaries(wall_type):
    """Return (all layer boundary offsets, core boundary offsets, total width).

    Offsets are measured from the exterior face. Core offsets are empty when the
    wall type has no core.
    """
    structure = wall_type.GetCompoundStructure()
    if structure is None:
        return [], [], 0.0
    widths = [layer.Width for layer in structure.GetLayers()]
    running = [0.0]
    for width in widths:
        running.append(running[-1] + width)
    boundaries = []
    for offset in running:
        if not boundaries or offset - boundaries[-1] > MOVE_TOLERANCE_FT:
            boundaries.append(offset)
    first = structure.GetFirstCoreLayerIndex()
    last = structure.GetLastCoreLayerIndex()
    core = []
    if 0 <= first <= last < len(widths):
        core = [running[first], running[last + 1]]
    return boundaries, core, running[-1]


def dimension_rows(boundaries, core, total, settings):
    """Offset lists to dimension, innermost row first."""
    rows = []
    if settings["dimension_layers"]:
        rows.append(boundaries)
    if settings["dimension_core"] and core:
        rows.append(core)
    if settings["dimension_overall"]:
        rows.append([0.0, total])
    return [row for row in rows if len(row) > 1]


def snap_curve(kind, bbox, offset):
    if kind == "plan":
        y = bbox.Max.Y - offset
        return DB.Line.CreateBound(DB.XYZ(bbox.Min.X, y, 0), DB.XYZ(bbox.Max.X, y, 0))
    x = bbox.Max.X - offset
    return DB.Line.CreateBound(DB.XYZ(x, bbox.Min.Y, 0), DB.XYZ(x, bbox.Max.Y, 0))


def place_snap_lines(doc, view, kind, bbox, rows, symbol):
    """Place one snap line per distinct offset; returns {offset key: instance}."""
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()
    lines = {}
    for row in rows:
        for offset in row:
            key = round(offset, 6)
            if key not in lines:
                lines[key] = doc.Create.NewFamilyInstance(
                    snap_curve(kind, bbox, offset), symbol, view
                )
    return lines


def get_line_reference(view, instance):
    """The reference of a snap line instance, or None."""
    for reference_type in (
        DB.FamilyInstanceReferenceType.StrongReference,
        DB.FamilyInstanceReferenceType.WeakReference,
    ):
        references = instance.GetReferences(reference_type)
        if references.Count:
            return references[0]
    options = DB.Options()
    options.ComputeReferences = True
    options.View = view
    for geometry in instance.get_Geometry(options):
        if isinstance(geometry, DB.GeometryInstance):
            for part in geometry.GetInstanceGeometry():
                if isinstance(part, DB.Curve) and part.Reference:
                    return part.Reference
        elif isinstance(geometry, DB.Curve) and geometry.Reference:
            return geometry.Reference
    return None


def create_dimensions(doc, view, kind, bbox, rows, lines, settings, warnings):
    """Dimension each row of snap lines, stacking rows outward; returns the count."""
    count = 0
    scale = float(view.Scale)
    for index, row in enumerate(rows):
        references = DB.ReferenceArray()
        for offset in row:
            reference = get_line_reference(view, lines[round(offset, 6)])
            if reference is None:
                warnings.append(
                    "The snap line family has no reference line, so nothing can "
                    "be dimensioned to it."
                )
                return count
            references.Append(reference)
        distance = (
            mm_to_ft(
                settings["dimension_offset_mm"]
                + index * settings["dimension_spacing_mm"]
            )
            * scale
        )
        if kind == "plan":
            x = bbox.Min.X - distance
            line = DB.Line.CreateBound(
                DB.XYZ(x, bbox.Max.Y - row[0], 0), DB.XYZ(x, bbox.Max.Y - row[-1], 0)
            )
        else:
            y = bbox.Max.Y + distance
            line = DB.Line.CreateBound(
                DB.XYZ(bbox.Max.X - row[0], y, 0), DB.XYZ(bbox.Max.X - row[-1], y, 0)
            )
        doc.Create.NewDimension(view, line, references)
        count += 1
    return count


def find_material_tag(doc, text, warnings):
    """The Material Tag type named "Family : Type", or None with a warning."""
    if not text or ":" not in text:
        warnings.append('Set material_tag ("Family : Type") to tag wall layers.')
        return None
    family_name, _, type_name = text.partition(":")
    family_name, type_name = family_name.strip().lower(), type_name.strip().lower()
    tags_category = int(DB.BuiltInCategory.OST_MaterialTags)
    for symbol in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol):
        if (
            symbol.Category
            and get_id_value(symbol.Category.Id) == tags_category
            and symbol.Family.Name.lower() == family_name
            and DB.Element.Name.__get__(symbol).lower() == type_name
        ):
            if not symbol.IsActive:
                symbol.Activate()
                doc.Regenerate()
            return symbol
    warnings.append("Material tag '{}' is not loaded in the project.".format(text))
    return None


def get_tag_groups(doc, wall_type):
    """Layer runs to tag, exterior first, as dicts.

    Every layer with a material counts, zero-width ones included. Neighbouring
    layers of the same material are one run; `occurrence` says which layer of that
    material the run starts at.
    """
    structure = wall_type.GetCompoundStructure()
    if structure is None:
        return []
    groups, offset, seen = [], 0.0, {}
    for layer in structure.GetLayers():
        key = get_id_value(layer.MaterialId)
        if key > 0:
            occurrence = seen.get(key, 0)
            seen[key] = occurrence + 1
            if groups and groups[-1]["key"] == key:
                groups[-1]["width"] += layer.Width
            else:
                groups.append(
                    {
                        "key": key,
                        "material": layer.MaterialId,
                        "offset": offset,
                        "width": layer.Width,
                        "occurrence": occurrence,
                    }
                )
        offset += layer.Width
    return groups


def get_material_faces(component, view):
    """[(material id value, height, face)] for faces of a component with references."""
    options = DB.Options()
    options.View = view
    options.ComputeReferences = True
    solids = []

    def collect(geometry):
        for item in geometry:
            if isinstance(item, DB.GeometryInstance):
                collect(item.GetInstanceGeometry())
            elif isinstance(item, DB.Solid):
                solids.append(item)

    geometry = component.get_Geometry(options)
    if geometry:
        collect(geometry)
    faces = []
    for solid in solids:
        for face in solid.Faces:
            if face.Reference is None:
                continue
            box = face.GetBoundingBox()
            middle = DB.UV((box.Min.U + box.Max.U) / 2.0, (box.Min.V + box.Max.V) / 2.0)
            faces.append(
                (get_id_value(face.MaterialElementId), face.Evaluate(middle).Y, face)
            )
    return faces


def tag_layers(doc, view, component, bbox, wall_type, symbol, settings, warnings):
    """Material-tag each layer run of a plan wall; returns the number of tags.

    Runs below the wall centreline are tagged below, the rest above. Rows stack
    outward from the wall, the run nearest the centreline in the first row. Leaders
    step out: up or down from the arrow at the layer centre, then across to the
    text. Arrows sit one pitch further left for each row, starting one pitch left
    of the text, and stop at the wall's left end.
    """
    groups = get_tag_groups(doc, wall_type)
    if not groups:
        return 0
    faces = get_material_faces(component, view)
    if not faces:
        warnings.append(
            "Layer tags: the legend component exposed no faces with references."
        )
        return 0
    pitch = mm_to_ft(settings["layer_tag_pitch_mm"]) * view.Scale
    text_x = bbox.Max.X + mm_to_ft(settings["layer_tag_text_offset_mm"]) * view.Scale
    middle_y = (bbox.Min.Y + bbox.Max.Y) / 2.0
    above, below = [], []
    for group in groups:
        group["y"] = bbox.Max.Y - (group["offset"] + group["width"] / 2.0)
        (below if group["y"] < middle_y - MOVE_TOLERANCE_FT else above).append(group)
    above.sort(key=lambda group: group["y"])
    below.sort(key=lambda group: -group["y"])
    count = 0
    clamped = False
    for rows, direction in ((above, 1), (below, -1)):
        for index, group in enumerate(rows):
            row = index + 1
            name = doc.GetElement(group["material"]).Name
            candidates = sorted(
                [face for face in faces if face[0] == group["key"]],
                key=lambda face: -face[1],
            )
            if group["occurrence"] >= len(candidates):
                warnings.append("Layer tags: no face found to tag '{}'.".format(name))
                continue
            reference = candidates[group["occurrence"]][2].Reference
            arrow_x = text_x - row * pitch
            if arrow_x < bbox.Min.X:
                arrow_x = bbox.Min.X
                clamped = True
            row_y = (
                bbox.Max.Y if direction > 0 else bbox.Min.Y
            ) + direction * row * pitch
            head = DB.XYZ(text_x, row_y, 0)
            try:
                tag = DB.IndependentTag.Create(
                    doc,
                    symbol.Id,
                    view.Id,
                    reference,
                    True,
                    DB.TagOrientation.Horizontal,
                    head,
                )
                tag.LeaderEndCondition = DB.LeaderEndCondition.Free
                # API-QUIRK: the leader end and elbow are set per tagged reference after the leader is made free
                tag.SetLeaderEnd(reference, DB.XYZ(arrow_x, group["y"], 0))
                tag.SetLeaderElbow(reference, DB.XYZ(arrow_x, row_y, 0))
                tag.TagHeadPosition = head
                count += 1
            except Exception as error:
                warnings.append(
                    "Layer tag for '{}' could not be created: {}".format(name, error)
                )
    if clamped:
        warnings.append(
            "Layer tag arrows were stopped at the wall's left end; check them by hand."
        )
    return count


def get_note_type_id(doc, settings, cache, warnings):
    """The text type for warning notes: the named one, else the default."""
    if "note type" not in cache:
        name = settings.get("warning_text_type")
        type_id = doc.GetDefaultElementTypeId(DB.ElementTypeGroup.TextNoteType)
        if name:
            for note_type in DB.FilteredElementCollector(doc).OfClass(DB.TextNoteType):
                if DB.Element.Name.__get__(note_type).lower() == name.lower():
                    type_id = note_type.Id
                    break
            else:
                warnings.append(
                    "Text type '{}' was not found; warning notes use the default "
                    "text type.".format(name)
                )
        cache["note type"] = type_id
    return cache["note type"]


def write_wall_warnings(
    doc, view, wall_name, bbox, messages, settings, cache, warnings
):
    """Add a wall's warnings to the run's list and as a text note below the wall."""
    unique = []
    for message in messages:
        if message not in unique:
            unique.append(message)
    if not unique:
        return
    warnings.extend("{}: {}".format(wall_name, message) for message in unique)
    gap = mm_to_ft(settings["warning_note_offset_mm"]) * view.Scale
    try:
        DB.TextNote.Create(
            doc,
            view.Id,
            DB.XYZ(bbox.Min.X, bbox.Min.Y - gap, 0),
            "\n".join("WARNING: {}".format(message) for message in unique),
            get_note_type_id(doc, settings, cache, warnings),
        )
    except Exception as error:
        warnings.append(
            "{}: the warning note could not be created: {}".format(wall_name, error)
        )


def fill_page(
    doc, view, slots, wall_types, warnings, settings, layer_elements, seen, step
):
    """Retype, align, tag, link, insulate, stud and dimension one legend.

    Returns (wall types placed, insulation layers drawn, studs placed, dimensions
    created, layer tags placed). `step` is called after each wall type. The template's reference
    batting line is always removed from the duplicate.
    """
    unused = List[DB.ElementId]()
    assigned = []
    remaining = list(wall_types)
    for slot, component, annotation in bind_slots(doc, slots, view):
        if not slot.usable or not remaining:
            unused.Add(component.Id)
            if annotation:
                unused.Add(annotation.Id)
            continue
        parameter = component.get_Parameter(DB.BuiltInParameter.LEGEND_COMPONENT)
        if not parameter or parameter.IsReadOnly:
            raise Exception("A legend component's type cannot be changed.")
        wall_type = remaining.pop(0)
        parameter.Set(wall_type.Id)
        assigned.append((slot, component, annotation, wall_type))
    if unused.Count:
        doc.Delete(unused)
    doc.Regenerate()

    reference = find_batting_reference(doc, view)
    lookup = dict((name.lower(), entry) for name, entry in layer_elements.items())
    tag_symbol = None
    if settings["tag_layers"]:
        tag_symbol = find_material_tag(doc, settings["material_tag"], warnings)
    tags_placed = 0
    snap_symbol = None
    if any(settings[key] for key in DIMENSION_KEYS):
        snap_symbol = find_line_symbol(doc, settings["snap_line"], warnings)
    placed = 0
    insulation_drawn = 0
    stud_ids = []
    batting_ids = []
    pending = []
    reports = []
    stud_cache = {}
    line_cache = {}
    link_failed = False
    for slot, component, annotation, wall_type in assigned:
        wall_warnings = []
        bbox = None
        try:
            align_to_slot(doc, view, component, slot)
            bbox = component.get_BoundingBox(view)
            layers, _ = get_mapped_layers(doc, wall_type, lookup, seen)
            boundaries, core, total = get_boundaries(wall_type)
            rows = []
            if snap_symbol:
                rows = dimension_rows(boundaries, core, total, settings)
            if layers or rows:
                thickness = (
                    (bbox.Max.Y - bbox.Min.Y)
                    if slot.kind == "plan"
                    else (bbox.Max.X - bbox.Min.X)
                )
                if abs(thickness - total) > mm_to_ft(1.0):
                    wall_warnings.append(
                        "The component thickness differs from its layers; layer "
                        "elements may be misplaced."
                    )
            regular = []
            staggered = []
            for layer in layers:
                choice = None
                if is_staggered(layer[2]):
                    choice = staggered_choice(doc, layer, stud_cache, wall_warnings)
                if choice is None:
                    regular.append(layer)
                else:
                    staggered.append((layer, choice))
            for layer, choice in staggered:
                if slot.kind == "plan":
                    before = len(batting_ids)
                    leftover = place_staggered(
                        doc,
                        view,
                        bbox,
                        layer,
                        choice,
                        reference,
                        settings,
                        line_cache,
                        wall_warnings,
                        stud_ids,
                        batting_ids,
                    )
                    insulation_drawn += 1 if len(batting_ids) > before else 0
                    if leftover is not None:
                        regular.append(leftover)
                else:
                    place_section_stagger(
                        doc, view, bbox, layer, choice, settings, stud_ids
                    )
                    if layer[2].get("insulation"):
                        regular.append(
                            (
                                layer[0],
                                layer[1],
                                {"insulation": layer[2]["insulation"]},
                                layer[3],
                            )
                        )
            if regular:
                insulation_drawn += draw_insulation(
                    doc,
                    view,
                    slot.kind,
                    bbox,
                    regular,
                    reference,
                    settings,
                    wall_warnings,
                    batting_ids,
                    line_cache,
                )
                place_studs(
                    doc,
                    view,
                    slot.kind,
                    bbox,
                    regular,
                    settings,
                    stud_cache,
                    wall_warnings,
                    stud_ids,
                )
            if tag_symbol is not None and slot.kind == "plan":
                tags_placed += tag_layers(
                    doc,
                    view,
                    component,
                    bbox,
                    wall_type,
                    tag_symbol,
                    settings,
                    wall_warnings,
                )
            report = [DB.Element.Name.__get__(wall_type), bbox, wall_warnings]
            reports.append(report)
            if rows:
                lines = place_snap_lines(doc, view, slot.kind, bbox, rows, snap_symbol)
                pending.append((slot.kind, bbox, rows, lines, wall_warnings))
            if annotation:
                tag_annotation(annotation, component, wall_warnings)
                link_failed = (
                    not set_component_link(annotation, component) or link_failed
                )
            placed += 1
        except Exception as error:
            wall_warnings.append("Layout failed: {}".format(error))
            if bbox is not None and not any(r[2] is wall_warnings for r in reports):
                reports.append(
                    [DB.Element.Name.__get__(wall_type), bbox, wall_warnings]
                )
            logger.error(
                "Failed to lay out {}: {}".format(
                    DB.Element.Name.__get__(wall_type), error
                )
            )
        step()
    if reference is not None:
        doc.Delete(reference.Id)
    if batting_ids or stud_ids:
        doc.Regenerate()
        try:
            if batting_ids:
                DB.DetailElementOrderUtils.SendToBack(
                    doc, view, List[DB.ElementId](batting_ids)
                )
            doc.Regenerate()
            if stud_ids:
                DB.DetailElementOrderUtils.BringToFront(
                    doc, view, List[DB.ElementId](stud_ids)
                )
        except Exception as error:
            warnings.append("Draw order could not be changed: {}".format(error))
    dimensions = 0
    if pending:
        doc.Regenerate()
        for kind, bbox, rows, lines, wall_warnings in pending:
            try:
                dimensions += create_dimensions(
                    doc, view, kind, bbox, rows, lines, settings, wall_warnings
                )
            except Exception as error:
                wall_warnings.append(
                    "A dimension could not be created: {}".format(error)
                )
    for wall_name, bbox, wall_warnings in reports:
        write_wall_warnings(
            doc, view, wall_name, bbox, wall_warnings, settings, line_cache, warnings
        )
    if link_failed:
        warnings.append(
            "Some annotations have no {} parameter, so they are not linked "
            "and will use the closest component.".format(COMPONENT_ID_PARAM)
        )
    return placed, insulation_drawn, len(stud_ids), dimensions, tags_placed
