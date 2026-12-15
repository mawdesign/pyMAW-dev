# -*- coding: utf-8 -*-
"""Shared helpers for the legend tag tools.

tag_annotation populates a Generic Annotation from the family type a Legend
Component shows, finding that type's model instances and filling the
annotation's parameters based on prefixes:
'TYPE <param>', 'ITEM <param>', 'COUNT', and 'HOST <param>'.
It also supports layered element parsing using 'STRUCTURE' and 'STRUCTURE TEMPLATE'.
"""

# # -------------- Standard Library Imports --------------
import re

# # -------------- Standard Library Imports --------------
import os.path as op

# # ------------------ pyRevit Imports -------------------
from pyrevit import revit, DB, forms, script, HOST_APP
from pyrevit.compat import get_elementid_value_func

from System import Guid, Int64

# Get current document and pyRevit script engine
doc = revit.doc
logger = script.get_logger()
get_id_value = get_elementid_value_func()

PARAMETER_FILE = op.join(op.dirname(__file__), "legend_tag_parameters.txt")
COMPONENT_ID_PARAM = "LEGEND_COMPONENT_ID"
COMPONENT_ID_GUID = "be69c29f-2cc2-46b3-89eb-01411f623284"


def icon_path(script_file):
    """The icon.png beside a pushbutton script, or None."""
    path = op.join(op.dirname(script_file), "icon.png")
    return path if op.exists(path) else None


def find_parameter(element, name, guid):
    return element.get_Parameter(Guid(guid)) or element.LookupParameter(name)


def get_bound_parameter_names():
    names = set()
    iterator = doc.ParameterBindings.ForwardIterator()
    while iterator.MoveNext():
        names.add(iterator.Key.Name)
    return names


def ensure_parameters(required):
    """Add any missing shared parameters from PARAMETER_FILE to the project.

    Args:
        required: list of (parameter name, BuiltInCategory) pairs. Each is bound
            as an instance parameter to its category.
    """
    bound = get_bound_parameter_names()
    missing = [(name, cat) for name, cat in required if name not in bound]
    if not missing:
        return
    app = HOST_APP.app
    previous_file = app.SharedParametersFilename
    app.SharedParametersFilename = PARAMETER_FILE
    try:
        definitions = dict(
            (d.Name, d)
            for group in app.OpenSharedParameterFile().Groups
            for d in group.Definitions
        )
        with revit.Transaction("Legend Tag: Add parameters"):
            for name, built_in_category in missing:
                categories = app.Create.NewCategorySet()
                category = doc.Settings.Categories.get_Item(built_in_category)
                categories.Insert(category)
                binding = app.Create.NewInstanceBinding(categories)
                doc.ParameterBindings.Insert(
                    definitions[name], binding, DB.GroupTypeId.Data
                )
    finally:
        app.SharedParametersFilename = previous_file


def make_element_id(value):
    """Builds an ElementId from a Python int.

    Note: Revit 2024+ ElementId has Int32 and Int64 constructors, and IronPython
    cannot choose between them for a plain int.
    """
    return DB.ElementId(Int64(value))


def get_linked_component_id(annotation):
    """Element Id value stored on an annotation, or None."""
    parameter = find_parameter(annotation, COMPONENT_ID_PARAM, COMPONENT_ID_GUID)
    if not parameter or not parameter.HasValue:
        return None
    text = (parameter.AsString() or "").strip()
    return int(text) if text.isdigit() else None


def get_linked_component(annotation):
    """The Legend Component in the annotation's view that it is linked to, or None."""
    value = get_linked_component_id(annotation)
    if not value:
        return None
    element = doc.GetElement(make_element_id(value))
    if (
        element
        and element.Category
        and get_id_value(element.Category.Id)
        == int(DB.BuiltInCategory.OST_LegendComponents)
        and element.OwnerViewId == annotation.OwnerViewId
    ):
        return element
    return None


class OverwriteFamilyOptions(DB.IFamilyLoadOptions):
    """Load options that replace the family already in the project.

    Note: the out parameters keep their defaults, which keep the project's
    existing type values and load the family rather than a shared copy.
    """

    def OnFamilyFound(self, familyInUse, overwriteParameterValues):
        return True

    def OnSharedFamilyFound(
        self, sharedFamily, familyInUse, source, overwriteParameterValues
    ):
        return True


def add_component_id_parameter(family):
    """Add LEGEND_COMPONENT_ID to a family and reload it without saving to disk."""
    app = HOST_APP.app
    previous_file = app.SharedParametersFilename
    family_doc = doc.EditFamily(family)
    try:
        manager = family_doc.FamilyManager
        if manager.get_Parameter(COMPONENT_ID_PARAM) is None:
            app.SharedParametersFilename = PARAMETER_FILE
            definitions = [
                d
                for group in app.OpenSharedParameterFile().Groups
                for d in group.Definitions
                if d.Name == COMPONENT_ID_PARAM
            ]
            if not definitions:
                raise Exception(
                    "{} is not in the parameter file.".format(COMPONENT_ID_PARAM)
                )
            with revit.Transaction("Add {}".format(COMPONENT_ID_PARAM), doc=family_doc):
                manager.AddParameter(definitions[0], DB.GroupTypeId.Data, True)
        family_doc.LoadFamily(doc, OverwriteFamilyOptions())
    finally:
        app.SharedParametersFilename = previous_file
        family_doc.Close(False)


def offer_component_id_parameter(annotations):
    """Warn about annotations lacking LEGEND_COMPONENT_ID and offer to add it.

    The parameter is added to each family in a background copy that is loaded back
    into the project; nothing is saved to disk. Must be called outside any
    transaction. Returns True if any family was changed.
    """
    families = {}
    for annotation in annotations:
        if find_parameter(annotation, COMPONENT_ID_PARAM, COMPONENT_ID_GUID) is None:
            family = annotation.Symbol.Family
            families[family.Name] = family
    if not families:
        return False
    names = sorted(families)
    for name in names:
        logger.warning(
            "Annotation family '{}' has no {} parameter.".format(
                name, COMPONENT_ID_PARAM
            )
        )
    add = forms.alert(
        "These annotation families have no {} parameter:\n\n{}\n\nAdd it to them "
        "now? They are changed in the project only and not saved to disk. If not, "
        "the closest legend component is used.".format(
            COMPONENT_ID_PARAM, "\n".join(names)
        ),
        title="Annotation Link Parameter Missing",
        yes=True,
        no=True,
    )
    if not add:
        return False
    for name in names:
        if not families[name].IsEditable:
            logger.warning("Family '{}' cannot be edited.".format(name))
            continue
        add_component_id_parameter(families[name])
    return True


def set_component_link(annotation, component):
    """Store the component's Id on the annotation; False if it cannot be written."""
    parameter = find_parameter(annotation, COMPONENT_ID_PARAM, COMPONENT_ID_GUID)
    if not parameter or parameter.IsReadOnly:
        return False
    parameter.Set(str(get_id_value(component.Id)))
    return True


def get_location(elem):
    """Safely gets the center location of an element."""
    if hasattr(elem, "Location") and isinstance(elem.Location, DB.LocationPoint):
        return elem.Location.Point
    # Fallback to bounding box center
    bbox = elem.get_BoundingBox(doc.ActiveView)
    if bbox:
        return (bbox.Min + bbox.Max) / 2.0
    return None


def get_source_values(elements, param_name, storage_type, target_is_type=False):
    """Extracts unique parameter values from elements, matching the target storage type."""
    values = []
    for el in elements:
        p = None
        if target_is_type:
            if hasattr(el, "GetTypeId"):
                type_id = el.GetTypeId()
                if type_id != DB.ElementId.InvalidElementId:
                    elem_type = doc.GetElement(type_id)
                    if elem_type:
                        p = elem_type.LookupParameter(param_name)
            if not p:
                p = el.LookupParameter(param_name)
        else:
            p = el.LookupParameter(param_name)
            if not p and hasattr(el, "GetTypeId"):
                type_id = el.GetTypeId()
                if type_id != DB.ElementId.InvalidElementId:
                    elem_type = doc.GetElement(type_id)
                    if elem_type:
                        p = elem_type.LookupParameter(param_name)

        if not p:
            continue

        val = None
        if storage_type == DB.StorageType.String:
            val = (
                p.AsString()
                if p.StorageType == DB.StorageType.String
                else p.AsValueString()
            )
            if val and val not in values:
                values.append(val)
        elif storage_type == DB.StorageType.Double:
            val = p.AsDouble()
            if val is not None and val not in values:
                values.append(val)
        elif storage_type == DB.StorageType.Integer:
            val = p.AsInteger()
            if val is not None and val not in values:
                values.append(val)
        elif storage_type == DB.StorageType.ElementId:
            val = p.AsElementId()
            if val is not None and val not in values:
                values.append(val)

    return values


def get_param_val_as_string(elem, param_name):
    """Simple helper to strictly pull a parameter as a string (mostly for materials)."""
    if not elem:
        return ""
    p = elem.LookupParameter(param_name)
    if not p:
        return ""
    val = p.AsString() if p.StorageType == DB.StorageType.String else p.AsValueString()
    return val if val else ""


def get_host(inst):
    """Attempts to find the host element of a given instance."""
    if hasattr(inst, "Host") and inst.Host:
        return inst.Host
    if hasattr(inst, "HostId") and inst.HostId != DB.ElementId.InvalidElementId:
        return doc.GetElement(inst.HostId)
    return None


def format_width(width, doc):
    """Safely format Revit internal units (decimal feet) into the project's default length format."""
    units = doc.GetUnits()
    try:  # Revit 2022+
        return DB.UnitFormatUtils.Format(units, DB.SpecTypeId.Length, width, False)
    except AttributeError:
        try:  # Revit 2021
            return DB.UnitFormatUtils.Format(
                units, DB.UnitType.UT_Length, width, False, False
            )
        except Exception:  # Hard Fallback
            return str(round(width * 304.8, 1)) + " mm"


def format_structure_template(struct, template, doc):
    """Parses the STRUCTURE TEMPLATE parameter against the layer data of a compound structure."""
    if not struct:
        return ""
    layers = struct.GetLayers()
    if not layers:
        return ""

    cb1 = struct.GetFirstCoreLayerIndex()
    cb2 = struct.GetLastCoreLayerIndex()

    template = template.replace("\\n", "\n").replace("\\t", "\t")
    result_lines = []

    for i, layer in enumerate(layers):
        layer_text = template

        # Handle conditional brackets [ ] for end of sequence
        if i == len(layers) - 1:
            layer_text = re.sub(r"\[(.*?)\]", "", layer_text)
        else:
            layer_text = re.sub(r"\[(.*?)\]", r"\1", layer_text)

        def replace_brace(match, layer=layer, i=i):
            inner = match.group(1)
            # Split by colons that are not escaped
            parts = re.split(r"(?<!\\):", inner)
            keyword = parts[0].strip()

            def unescape(s):
                return s.replace("\\:", ":")

            if keyword == "Thickness":
                return format_width(layer.Width, doc)

            elif keyword == "Material":
                mat = doc.GetElement(layer.MaterialId)
                if len(parts) > 1:
                    param_name = unescape(parts[1]).strip()
                    return get_param_val_as_string(mat, param_name)
                return mat.Name if mat else ""

            elif keyword == "Core Boundary":
                is_boundary = (i == cb1 - 1) or (i == cb2)
                t_val = unescape(parts[1]) if len(parts) > 1 else ""
                f_val = unescape(parts[2]) if len(parts) > 2 else ""
                return t_val if is_boundary else f_val

            elif keyword == "Wraps":
                is_wraps = layer.LayerCapFlag
                t_val = unescape(parts[1]) if len(parts) > 1 else "Wraps"
                f_val = unescape(parts[2]) if len(parts) > 2 else ""
                return t_val if is_wraps else f_val

            elif keyword == "Structural Material":
                is_struct = struct.StructuralMaterialIndex == i
                t_val = unescape(parts[1]) if len(parts) > 1 else "Structural Material"
                f_val = unescape(parts[2]) if len(parts) > 2 else ""
                return t_val if is_struct else f_val

            elif keyword == "Variable":
                is_var = struct.VariableLayerIndex == i
                t_val = unescape(parts[1]) if len(parts) > 1 else "Variable"
                f_val = unescape(parts[2]) if len(parts) > 2 else ""
                return t_val if is_var else f_val

            return match.group(0)  # Unrecognized

        layer_text = re.sub(r"\{(.+?)\}", replace_brace, layer_text)
        result_lines.append(layer_text)

    return "".join(result_lines)


instances_cache = {}


def get_instances(type_elem):
    """Model instances of a type, cached per type id."""
    t_id = get_id_value(type_elem.Id)
    if t_id in instances_cache:
        return instances_cache[t_id]
    cat_id = type_elem.Category.Id
    all_cat_instances = (
        DB.FilteredElementCollector(doc)
        .OfCategoryId(cat_id)
        .WhereElementIsNotElementType()
        .ToElements()
    )
    matched = [i for i in all_cat_instances if get_id_value(i.GetTypeId()) == t_id]
    instances_cache[t_id] = matched
    return matched


def tag_annotation(anno, legend_comp, warnings):
    """Populate a Generic Annotation from the type a Legend Component shows.

    Must be called inside a transaction. Numeric mismatches are appended to
    `warnings`. Returns False if the legend component has no usable type.
    """
    lc_param = legend_comp.get_Parameter(DB.BuiltInParameter.LEGEND_COMPONENT)
    if not lc_param:
        return False

    target_type_id = lc_param.AsElementId()
    if target_type_id == DB.ElementId.InvalidElementId:
        return False

    target_type = doc.GetElement(target_type_id)
    if not target_type:
        return False

    instances = get_instances(target_type)

    for param in anno.Parameters:
        if param.IsReadOnly:
            continue
        p_name = param.Definition.Name

        # Rule: STRUCTURE Template Parsing
        if p_name == "STRUCTURE":
            anno_type = doc.GetElement(anno.GetTypeId())
            if anno_type:
                template_param = anno_type.LookupParameter("STRUCTURE TEMPLATE")
                if template_param and template_param.AsString():
                    struct = (
                        target_type.GetCompoundStructure()
                        if hasattr(target_type, "GetCompoundStructure")
                        else None
                    )
                    if struct:
                        param.Set(
                            format_structure_template(
                                struct, template_param.AsString(), doc
                            )
                        )
                    else:
                        if param.StorageType == DB.StorageType.String:
                            param.Set("")
            continue

        # Rule: COUNT
        if p_name == "COUNT":
            if param.StorageType == DB.StorageType.Integer:
                param.Set(len(instances))
            elif param.StorageType == DB.StorageType.Double:
                param.Set(float(len(instances)))
            else:
                param.Set(str(len(instances)))
            continue

        target_param = ""
        sources = []
        source_type_label = ""
        target_is_type = False
        is_handled = False

        # Prefix Rules Check
        if p_name.startswith("TYPE "):
            (
                target_param,
                sources,
                source_type_label,
                target_is_type,
                is_handled,
            ) = p_name[5:], [target_type], "TYPE", True, True
        elif p_name.startswith("ITEM TYPE "):
            (
                target_param,
                sources,
                source_type_label,
                target_is_type,
                is_handled,
            ) = p_name[10:], instances, "ITEM TYPE", True, True
        elif p_name.startswith("ITEM "):
            (
                target_param,
                sources,
                source_type_label,
                target_is_type,
                is_handled,
            ) = p_name[5:], instances, "ITEM", False, True
        elif p_name.startswith("HOST TYPE "):
            sources = [h for h in (get_host(i) for i in instances) if h]
            target_param, source_type_label, target_is_type, is_handled = (
                p_name[10:],
                "HOST TYPE",
                True,
                True,
            )
        elif p_name.startswith("HOST "):
            sources = [h for h in (get_host(i) for i in instances) if h]
            target_param, source_type_label, target_is_type, is_handled = (
                p_name[5:],
                "HOST",
                False,
                True,
            )

        # Extract, Convert, and Set
        if is_handled and target_param:
            vals = (
                get_source_values(
                    sources, target_param, param.StorageType, target_is_type
                )
                if sources
                else []
            )
            if vals:
                if param.StorageType == DB.StorageType.String:
                    param.Set(", ".join(sorted([str(v) for v in vals])))
                else:
                    if len(vals) > 1:
                        t_name = target_type.get_Parameter(
                            DB.BuiltInParameter.SYMBOL_NAME_PARAM
                        )
                        t_name_str = (
                            t_name.AsString()
                            if t_name
                            else getattr(target_type, "Name", "Unknown")
                        )
                        warnings.append(
                            "- [{}] {}: '{}' found {} numeric variations. First value applied.".format(
                                t_name_str,
                                source_type_label,
                                target_param,
                                len(vals),
                            )
                        )
                    param.Set(vals[0])
            else:
                # Blank out the value cleanly if the requested parameter is empty/doesn't exist
                if param.StorageType == DB.StorageType.String:
                    param.Set("")

    return True
