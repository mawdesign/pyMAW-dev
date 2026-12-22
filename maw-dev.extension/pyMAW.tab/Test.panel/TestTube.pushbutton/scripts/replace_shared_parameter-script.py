# -*- coding: utf-8 -*-
"""Replace Shared Parameter.

Swaps a shared project parameter for another one from the shared parameter
file. The new parameter takes over the old one's categories, instance/type
binding, group and values, then the old parameter is deleted. Only new
parameters with a compatible data type are offered. The parameter can also be
changed between type and instance.

A project parameter whose name differs from the shared parameter file (same
GUID) is renamed by swapping it to a temporary parameter, deleting it, then
swapping the temporary parameter to the file's definition.
"""

# # -------------- Standard Library Imports --------------
import os
import tempfile
import traceback
import uuid
from contextlib import contextmanager

# # ------------------ pyRevit Imports -------------------
from pyrevit import forms, revit, script, DB, HOST_APP
from pyrevit.compat import get_elementid_value_func
from pyrevit.framework import List

logger = script.get_logger()
get_id_value = get_elementid_value_func()


def get_binding(doc, definition):
    return doc.ParameterBindings.get_Item(definition)


def binding_kind(binding):
    return "Type" if isinstance(binding, DB.TypeBinding) else "Instance"


def get_definitions(definition_file):
    for group in definition_file.Groups:
        for definition in group.Definitions:
            yield group, definition


def find_definition(definition_file, guid):
    for _, definition in get_definitions(definition_file):
        if definition.GUID == guid:
            return definition
    return None


def get_project_parameters(doc, definition_file):
    """Map a list label to each shared parameter bound in the project.

    Labels end with the shared parameter file's name for the parameter when it
    differs from the project's name.
    """
    file_names = {d.GUID: d.Name for _, d in get_definitions(definition_file)}
    options = {}
    for element in DB.FilteredElementCollector(doc).OfClass(DB.SharedParameterElement):
        definition = element.GetDefinition()
        binding = get_binding(doc, definition)
        if binding:
            label = "{} [{}]".format(definition.Name, binding_kind(binding))
            file_name = file_names.get(element.GuidValue)
            if file_name and file_name != definition.Name:
                label = "{} - SP File name: {}".format(label, file_name)
            options[label] = element
    return options


def pick_old_parameter(doc, definition_file):
    options = get_project_parameters(doc, definition_file)
    if not options:
        forms.alert("No bound shared parameters found.", warn_icon=True)
        return None
    selected = forms.SelectFromList.show(
        sorted(options),
        title="Shared parameter to replace",
        button_name="Select",
    )
    return options[selected] if selected else None


def open_definition_file():
    app = HOST_APP.app
    definition_file = (
        app.OpenSharedParameterFile() if app.SharedParametersFilename else None
    )
    if definition_file:
        return definition_file
    path = forms.pick_file(file_ext="txt", title="Select shared parameter file")
    if not path:
        return None
    app.SharedParametersFilename = path
    return app.OpenSharedParameterFile()


def is_compatible_data_type(old_type, new_type):
    """Check that values can move between two data types unchanged.

    Text, Multiline Text and URL are interchangeable. Different measurable specs
    are compatible when they share a unit, such as Length and Distance.
    Everything else must be the same data type.
    """
    if old_type.TypeId == new_type.TypeId:
        return True
    text_specs = (
        DB.SpecTypeId.String.Text,
        DB.SpecTypeId.String.MultilineText,
        DB.SpecTypeId.String.Url,
    )
    text_ids = {spec.TypeId for spec in text_specs}
    if old_type.TypeId in text_ids and new_type.TypeId in text_ids:
        return True
    if not all(DB.UnitUtils.IsMeasurableSpec(t) for t in (old_type, new_type)):
        return False
    new_units = {unit.TypeId for unit in DB.UnitUtils.GetValidUnits(new_type)}
    return any(
        unit.TypeId in new_units for unit in DB.UnitUtils.GetValidUnits(old_type)
    )


def pick_new_definition(definition_file, old_element):
    """Ask for a compatible definition, preselecting the one matching the old GUID.

    Falls back to a name match, then to a searchable list with no preselection.
    """
    options = {}
    matching_guid = None
    matching_name = None
    old_type = old_element.GetDefinition().GetDataType()
    for group, definition in get_definitions(definition_file):
        if not is_compatible_data_type(old_type, definition.GetDataType()):
            continue
        label = "{} : {}".format(group.Name, definition.Name)
        options[label] = definition
        if definition.GUID == old_element.GuidValue:
            matching_guid = label
        elif definition.Name == old_element.Name:
            matching_name = label
    if not options:
        forms.alert(
            "The shared parameter file has no parameter with a compatible data type.",
            warn_icon=True,
        )
        return None
    default = matching_guid or matching_name
    if default:
        selected = forms.ask_for_one_item(
            sorted(options),
            default=default,
            prompt="New shared parameter",
            title="Replace Shared Parameter",
        )
    else:
        selected = forms.SelectFromList.show(
            sorted(options),
            title="New shared parameter",
            button_name="Select",
        )
    return options[selected] if selected else None


def has_same_data_type(old_element, new_definition):
    old_type = old_element.GetDefinition().GetDataType()
    return old_type.TypeId == new_definition.GetDataType().TypeId


def find_name_clash(doc, old_element, new_definition):
    for element in DB.FilteredElementCollector(doc).OfClass(DB.SharedParameterElement):
        if element.Id == old_element.Id:
            continue
        if element.GuidValue == new_definition.GUID:
            return "The new parameter is already in the project."
        if element.Name == new_definition.Name:
            return "Another project parameter is already named '{}'.".format(
                new_definition.Name
            )
    return None


def read_value(parameter):
    storage = parameter.StorageType
    if storage == DB.StorageType.Double:
        return parameter.AsDouble()
    if storage == DB.StorageType.Integer:
        return parameter.AsInteger()
    if storage == DB.StorageType.ElementId:
        return parameter.AsElementId()
    return parameter.AsString()


def is_blank(value):
    return value is None or value in ("", DB.ElementId.InvalidElementId)


def collect_elements(doc, categories, element_types):
    category_ids = List[DB.ElementId]([c.Id for c in categories])
    if not category_ids.Count:
        return []
    collector = DB.FilteredElementCollector(doc).WherePasses(
        DB.ElementMulticategoryFilter(category_ids)
    )
    if element_types:
        return collector.WhereElementIsElementType()
    return collector.WhereElementIsNotElementType()


def read_values(doc, guid, binding):
    """Capture (element, storage type, value) for every element holding a value."""
    is_type = isinstance(binding, DB.TypeBinding)
    values = []
    for element in collect_elements(doc, binding.Categories, is_type):
        parameter = element.get_Parameter(guid)
        if parameter and parameter.HasValue:
            value = read_value(parameter)
            if not is_blank(value):
                values.append((element, parameter.StorageType, value))
    return values


def supports_type_binding(doc, categories):
    """Check that every category has element types. Rooms, for one, have none."""
    return all(
        DB.FilteredElementCollector(doc)
        .OfCategoryId(category.Id)
        .WhereElementIsElementType()
        .GetElementCount()
        for category in categories
    )


def to_instance_values(doc, categories, type_values):
    """Give every instance the value held by its type."""
    by_type = {
        get_id_value(element.Id): (storage, value)
        for element, storage, value in type_values
    }
    values = []
    for element in collect_elements(doc, categories, False):
        held = by_type.get(get_id_value(element.GetTypeId()))
        if held:
            values.append((element, held[0], held[1]))
    return values


def value_key(value):
    if isinstance(value, DB.ElementId):
        return get_id_value(value)
    if isinstance(value, float):
        return round(value, 9)
    return value


def choose_value(guid, element_type, instance_values, title):
    """Return the (storage type, value) a type should take, or None if cancelled."""
    candidates = {}
    for element, storage, value in instance_values:
        candidate = candidates.setdefault(
            value_key(value), [element, storage, value, 0]
        )
        candidate[3] += 1
    if len(candidates) == 1:
        _, storage, value, _ = list(candidates.values())[0]
        return storage, value

    options = {}
    for element, storage, value, count in candidates.values():
        parameter = element.get_Parameter(guid)
        text = parameter.AsValueString() or parameter.AsString()
        label = "{} ({} instances)".format(text, count)
        while label in options:
            label += " *"
        options[label] = (storage, value)
    selected = forms.SelectFromList.show(
        sorted(options),
        title="{}{} : {}".format(
            title, element_type.FamilyName, revit.query.get_name(element_type)
        ),
        button_name="Use value",
    )
    return options[selected] if selected else None


def to_type_values(doc, guid, instance_values):
    """Reduce instance values to one per type, asking where instances differ.

    Returns None if the user cancels.
    """
    by_type = {}
    for item in instance_values:
        type_id = item[0].GetTypeId()
        if type_id != DB.ElementId.InvalidElementId:
            by_type.setdefault(get_id_value(type_id), []).append(item)

    conflicts = [
        key
        for key, items in by_type.items()
        if len({value_key(value) for _, _, value in items}) > 1
    ]
    values = []
    for key, items in by_type.items():
        element_type = doc.GetElement(items[0][0].GetTypeId())
        title = ""
        if key in conflicts:
            title = "({} of {}) ".format(conflicts.index(key) + 1, len(conflicts))
        chosen = choose_value(guid, element_type, items, title)
        if not chosen:
            return None
        values.append((element_type, chosen[0], chosen[1]))
    return values


def write_values(guid, values):
    """Apply captured values to the new parameter; returns the elements written."""
    written = []
    for element, storage, value in values:
        parameter = element.get_Parameter(guid)
        if parameter and not parameter.IsReadOnly and parameter.StorageType == storage:
            parameter.Set(value)
            written.append(element)
    return written


def copy_categories(categories):
    copied = HOST_APP.app.Create.NewCategorySet()
    for category in categories:
        copied.Insert(category)
    return copied


def replace_parameter(doc, old_element, new_definition, is_type, vary, values=None):
    """Delete the old parameter and add the new one on the same categories.

    Pass values when the binding changes between type and instance. By default
    the old parameter's values are read and written back unchanged.

    Returns:
        tuple: values attempted, values skipped, category count, and whether
            Revit refused to let the values vary by group.
    """
    app = HOST_APP.app
    old_definition = old_element.GetDefinition()
    binding = get_binding(doc, old_definition)
    categories = copy_categories(binding.Categories)
    group = old_definition.GetGroupTypeId()
    if values is None:
        values = read_values(doc, old_element.GuidValue, binding)
    vary_refused = False
    written = []

    with revit.TransactionGroup("Replace shared parameter"):
        with revit.Transaction("Delete old parameter"):
            doc.Delete(old_element.Id)

        with revit.Transaction("Add new parameter"):
            new_binding = (
                app.Create.NewTypeBinding(categories)
                if is_type
                else app.Create.NewInstanceBinding(categories)
            )
            if not doc.ParameterBindings.Insert(new_definition, new_binding, group):
                raise Exception("Could not add '{}'.".format(new_definition.Name))
            new_element = DB.SharedParameterElement.Lookup(doc, new_definition.GUID)
            if new_element.Name != new_definition.Name:
                raise Exception(
                    "Revit kept the name '{}' instead of '{}'.".format(
                        new_element.Name, new_definition.Name
                    )
                )
            if vary and not is_type:
                try:
                    new_element.GetDefinition().SetAllowVaryBetweenGroups(doc, True)
                except Exception:
                    logger.warning(traceback.format_exc())
                    vary_refused = True

        if values:
            with revit.Transaction("Copy parameter values"):
                written = write_values(new_definition.GUID, values)
            if any(not e.get_Parameter(new_definition.GUID).HasValue for e in written):
                raise Exception("Revit rejected the copied values.")

    return len(values), len(values) - len(written), categories.Size, vary_refused


@contextmanager
def temporary_definition(name, data_type):
    """Yield a new definition from a throwaway shared parameter file.

    The user's shared parameter file is restored on exit, so definitions read
    from it beforehand should be looked up again.
    """
    app = HOST_APP.app
    original_path = app.SharedParametersFilename
    handle, path = tempfile.mkstemp(suffix=".txt")
    os.close(handle)
    try:
        app.SharedParametersFilename = path
        group = app.OpenSharedParameterFile().Groups.Create("Temporary")
        temp_name = "{}_TEMP_{}".format(name, uuid.uuid4().hex[:8])
        options = DB.ExternalDefinitionCreationOptions(temp_name, data_type)
        yield group.Definitions.Create(options)
    finally:
        app.SharedParametersFilename = original_path
        os.remove(path)


def replace_via_temporary(doc, old_element, new_guid, is_type, vary, values):
    """Replace a parameter with the file definition that shares its GUID.

    The old parameter has to be deleted before its GUID can be added again
    under the new name, so its values are held in a temporary parameter.
    """
    old_definition = old_element.GetDefinition()
    with revit.TransactionGroup("Replace shared parameter"):
        with temporary_definition(
            old_definition.Name, old_definition.GetDataType()
        ) as temp_definition:
            temp_guid = temp_definition.GUID
            total, skipped_out, category_count, _ = replace_parameter(
                doc, old_element, temp_definition, is_type, vary, values
            )
        temp_element = DB.SharedParameterElement.Lookup(doc, temp_guid)
        new_definition = find_definition(open_definition_file(), new_guid)
        _, skipped_in, _, vary_refused = replace_parameter(
            doc, temp_element, new_definition, is_type, vary
        )
    return total, skipped_out + skipped_in, category_count, vary_refused


def choose_binding(doc, old_element):
    """Ask how to bind the new parameter.

    Returns:
        tuple: whether it is a type parameter, and whether it varies by group.
    """
    definition = old_element.GetDefinition()
    binding = get_binding(doc, definition)
    is_type = isinstance(binding, DB.TypeBinding)
    vary = not is_type and definition.VariesAcrossGroups
    if not supports_type_binding(doc, binding.Categories):
        return is_type, vary

    kind = binding_kind(binding)
    other_kind = "Instance" if is_type else "Type"
    change = forms.alert(
        "'{}' is {} parameter.\n\nChange it to {} parameter?".format(
            definition.Name,
            "an Instance" if kind == "Instance" else "a Type",
            "an Instance" if other_kind == "Instance" else "a Type",
        ),
        title="Replace Shared Parameter",
        yes=True,
        no=True,
    )
    if not change:
        return is_type, vary
    if not is_type:
        return True, False
    vary = forms.alert(
        "Allow values to vary by group instance?",
        title="Replace Shared Parameter",
        yes=True,
        no=True,
    )
    return False, vary


def prepare_values(doc, old_element, is_type):
    """Capture the old values, converted to suit the new binding.

    Returns None if the user cancels.
    """
    binding = get_binding(doc, old_element.GetDefinition())
    values = read_values(doc, old_element.GuidValue, binding)
    if is_type == isinstance(binding, DB.TypeBinding):
        return values
    if is_type:
        return to_type_values(doc, old_element.GuidValue, values)
    return to_instance_values(doc, binding.Categories, values)


def replace_one():
    doc = revit.doc

    definition_file = open_definition_file()
    if not definition_file:
        forms.alert("Could not open a shared parameter file.", warn_icon=True)
        return False

    old_element = pick_old_parameter(doc, definition_file)
    if not old_element:
        return False

    new_definition = pick_new_definition(definition_file, old_element)
    if not new_definition:
        return False

    clash = find_name_clash(doc, old_element, new_definition)
    if clash:
        forms.alert(clash, title="Cannot Replace", warn_icon=True)
        return True

    old_name = old_element.Name
    new_name = new_definition.Name
    old_binding = get_binding(doc, old_element.GetDefinition())
    old_kind = binding_kind(old_binding)
    is_type, vary = choose_binding(doc, old_element)
    new_kind = "Type" if is_type else "Instance"

    if (
        old_element.GuidValue == new_definition.GUID
        and old_name == new_name
        and old_kind == new_kind
        and has_same_data_type(old_element, new_definition)
    ):
        forms.alert("There is nothing to change.", title="Replace Shared Parameter")
        return True

    values = prepare_values(doc, old_element, is_type)
    if values is None:
        return True

    changes = ""
    if not has_same_data_type(old_element, new_definition):
        changes += "\n\nThe data type changes from {} to {}.".format(
            DB.LabelUtils.GetLabelForSpec(old_element.GetDefinition().GetDataType()),
            DB.LabelUtils.GetLabelForSpec(new_definition.GetDataType()),
        )
    if old_kind != new_kind:
        changes += "\n\nThe parameter changes from {} to {}.".format(old_kind, new_kind)
    confirmed = forms.alert(
        "Replace '{}' with '{}'?\n\nValues will be copied across.{}\n\nSchedules, "
        "filters and tags that use the old parameter will lose it.".format(
            old_name, new_name, changes
        ),
        title="Replace Shared Parameter",
        yes=True,
        no=True,
    )
    if not confirmed:
        return True

    if old_element.GuidValue == new_definition.GUID:
        copied, skipped, category_count, vary_refused = replace_via_temporary(
            doc, old_element, new_definition.GUID, is_type, vary, values
        )
    else:
        copied, skipped, category_count, vary_refused = replace_parameter(
            doc, old_element, new_definition, is_type, vary, values
        )
    forms.alert(
        "Replaced '{}' with '{}'.\n\nCategories kept: {}\nValues copied: {}\n"
        "Values skipped: {}{}".format(
            old_name,
            new_name,
            category_count,
            copied - skipped,
            skipped,
            "\n\nRevit would not let this data type vary by group."
            if vary_refused
            else "",
        ),
        title="Complete",
    )
    return True


def main():
    try:
        while replace_one() and forms.alert(
            "Replace another parameter?", yes=True, no=True
        ):
            pass
    except Exception:
        print(traceback.format_exc())


if __name__ == "__main__":
    main()
