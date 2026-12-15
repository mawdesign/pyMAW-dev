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
    """Return a list of problems found in a settings object (empty when valid)."""
    if not isinstance(settings, dict):
        return ["The settings must be a JSON object {...}."]
    problems = []
    entries = settings.get("layer_elements", {})
    if not isinstance(entries, dict):
        return ["layer_elements must be an object {...}."]
    for name, entry in entries.items():
        if not isinstance(entry, dict):
            problems.append("'{}': the entry must be an object.".format(name))
            continue
        unknown = sorted(set(entry) - set(["insulation", "stud"]))
        if unknown:
            problems.append("'{}': unknown key(s) {}.".format(name, ", ".join(unknown)))
        if "insulation" in entry and not isinstance(entry["insulation"], basestring):
            problems.append("'{}': insulation must be text.".format(name))
        stud = entry.get("stud")
        if "stud" in entry:
            if not isinstance(stud, dict) or not (
                stud.get("family") and stud.get("type")
            ):
                problems.append(
                    '\'{}\': stud needs both "family" and "type".'.format(name)
                )
            elif "{depth}" not in stud["type"]:
                problems.append(
                    "'{}': the stud type should contain {{depth}}.".format(name)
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
    """The template legend to use, asking only if several exist and none is saved."""
    templates = find_template_legends(doc)
    if not templates:
        forms.alert(
            "No legend found with a name starting '{}'.".format(TEMPLATE_PREFIX),
            exitscript=True,
        )
    saved = [t for t in templates if t.Name == settings.get("template_name")]
    if saved:
        return saved[0]
    if len(templates) == 1:
        return templates[0]
    by_name = dict((t.Name, t) for t in templates)
    selected = forms.SelectFromList.show(
        sorted(by_name), title="Select template legend", button_name="Use template"
    )
    if not selected:
        script.exit()
    settings["template_name"] = selected
    save_settings(settings)
    return by_name[selected]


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

    Each layer is (offset from the exterior face, width, entry) for the layers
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
            layers.append((offset, layer.Width, entry))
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


def draw_insulation(doc, view, component, kind, bbox, layers, reference, warnings):
    """Copy the reference batting over each insulation layer; returns the number drawn."""
    insulated = [layer for layer in layers if layer[2].get("insulation")]
    if not insulated:
        return 0
    if reference is None:
        warnings.append("The template has no insulation batting line to copy.")
        return 0
    drawn = 0
    for offset, width, entry in insulated:
        if entry["insulation"] != BATTING_MARKER:
            warnings.append(
                "Insulation '{}' is not supported yet; only {} is.".format(
                    entry["insulation"], BATTING_MARKER
                )
            )
            continue
        new_ids = DB.ElementTransformUtils.CopyElement(doc, reference.Id, DB.XYZ())
        batting = doc.GetElement(new_ids[0])
        batting.GeometryCurve = batting_line(kind, bbox, offset, width)
        width_parameter = batting.get_Parameter(DB.BuiltInParameter.INSULATION_WIDTH)
        if width_parameter and not width_parameter.IsReadOnly:
            width_parameter.Set(width)
        drawn += 1
    return drawn


def find_stud_symbols(doc, family_name, cache, warnings):
    """Symbols of a Detail Item family as (name, symbol) pairs; [] with a warning."""
    key = family_name.lower()
    if key not in cache:
        symbols = []
        for symbol in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol):
            family = symbol.Family
            if family.Name.lower() != key:
                continue
            if family.FamilyPlacementType == DB.FamilyPlacementType.CurveBasedDetail:
                symbols = None
                break
            symbols.append((DB.Element.Name.__get__(symbol), symbol))
        cache[key] = symbols
        if symbols is None:
            warnings.append(
                "Stud family '{}' is line based, which is not supported yet.".format(
                    family_name
                )
            )
        elif not symbols:
            warnings.append(
                "Stud family '{}' is not loaded in the project.".format(family_name)
            )
    return cache[key] or []


def match_stud_symbol(symbols, pattern, depth_mm, warnings):
    """The symbol whose name fits `pattern` with the depth closest to `depth_mm`."""
    expression = re.compile(
        "^{}$".format(
            re.escape(pattern).replace(re.escape("{depth}"), r"(\d+(?:\.\d+)?)")
        )
    )
    candidates = []
    for name, symbol in symbols:
        found = expression.match(name)
        if found:
            candidates.append(
                (abs(float(found.group(1)) - depth_mm), float(found.group(1)), symbol)
            )
    if not candidates:
        warnings.append("No stud type matches '{}'.".format(pattern))
        return None
    difference, depth, symbol = min(candidates, key=lambda c: (c[0], c[1]))
    if difference > STUD_DEPTH_TOLERANCE_MM:
        warnings.append(
            "The closest stud for a {:.0f} mm layer is {:.0f} mm ('{}').".format(
                depth_mm, depth, pattern
            )
        )
    return symbol


def stud_point(kind, bbox, offset, width, base_offset):
    """Plan: centre of the layer and of the length. Section: base of the layer."""
    centre = offset + width / 2.0
    if kind == "plan":
        return DB.XYZ((bbox.Min.X + bbox.Max.X) / 2.0, bbox.Max.Y - centre, 0)
    return DB.XYZ(bbox.Max.X - centre, bbox.Min.Y + base_offset, 0)


def place_studs(doc, view, kind, bbox, layers, settings, cache, warnings):
    """Place a stud detail item per mapped layer; returns the number placed."""
    placed = 0
    base_offset = mm_to_ft(settings["section_stud_base_offset_mm"])
    for offset, width, entry in layers:
        stud = entry.get("stud")
        if not stud:
            continue
        symbols = find_stud_symbols(doc, stud["family"], cache, warnings)
        symbol = (
            match_stud_symbol(symbols, stud["type"], width * MM_PER_FOOT, warnings)
            if symbols
            else None
        )
        if symbol is None:
            continue
        if not symbol.IsActive:
            symbol.Activate()
            doc.Regenerate()
        point = stud_point(kind, bbox, offset, width, base_offset)
        instance = doc.Create.NewFamilyInstance(point, symbol, view)
        if kind == "plan":
            axis = DB.Line.CreateBound(point, point + DB.XYZ.BasisZ)
            DB.ElementTransformUtils.RotateElement(
                doc, instance.Id, axis, -math.pi / 2.0
            )
        try:
            DB.DetailElementOrderUtils.BringToFront(doc, view, instance.Id)
        except Exception:
            pass
        placed += 1
    return placed


def fill_page(doc, view, slots, wall_types, warnings, settings, layer_elements, seen):
    """Retype, align, tag, link, insulate and stud one legend.

    Returns (wall types placed, insulation layers drawn, studs placed). The template's reference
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
    placed = 0
    insulation_drawn = 0
    studs_placed = 0
    stud_cache = {}
    link_failed = False
    for slot, component, annotation, wall_type in assigned:
        try:
            align_to_slot(doc, view, component, slot)
            layers, total = get_mapped_layers(doc, wall_type, lookup, seen)
            if layers:
                bbox = component.get_BoundingBox(view)
                thickness = (
                    (bbox.Max.Y - bbox.Min.Y)
                    if slot.kind == "plan"
                    else (bbox.Max.X - bbox.Min.X)
                )
                if abs(thickness - total) > mm_to_ft(1.0):
                    warnings.append(
                        "{}: the component thickness differs from its layers; "
                        "layer elements may be misplaced.".format(
                            DB.Element.Name.__get__(wall_type)
                        )
                    )
                insulation_drawn += draw_insulation(
                    doc, view, component, slot.kind, bbox, layers, reference, warnings
                )
                studs_placed += place_studs(
                    doc, view, slot.kind, bbox, layers, settings, stud_cache, warnings
                )
            if annotation:
                tag_annotation(annotation, component, warnings)
                link_failed = (
                    not set_component_link(annotation, component) or link_failed
                )
            placed += 1
        except Exception as error:
            logger.error(
                "Failed to lay out {}: {}".format(
                    DB.Element.Name.__get__(wall_type), error
                )
            )
    if reference is not None:
        doc.Delete(reference.Id)
    if link_failed:
        warnings.append(
            "Some annotations have no {} parameter, so they are not linked "
            "and will use the closest component.".format(COMPONENT_ID_PARAM)
        )
    return placed, insulation_drawn, studs_placed
