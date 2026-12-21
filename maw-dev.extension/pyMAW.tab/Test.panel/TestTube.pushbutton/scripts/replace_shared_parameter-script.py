# -*- coding: utf-8 -*-
"""Replace Shared Parameter.

Swaps a shared project parameter for another one from the shared parameter
file. The new parameter takes over the old one's categories, instance/type
binding, group and values, then the old parameter is deleted. Only new
parameters with a compatible data type are offered.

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
from pyrevit.framework import List

logger = script.get_logger()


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
    if (
        old_element.GuidValue == new_definition.GUID
        and old_element.Name == new_definition.Name
        and has_same_data_type(old_element, new_definition)
    ):
        return "The project parameter already matches the shared parameter file."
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


def read_values(doc, guid, binding):
    """Capture (element, storage type, value) for every element holding a value."""
    category_ids = List[DB.ElementId]([c.Id for c in binding.Categories])
    if not category_ids.Count:
        return []
    collector = DB.FilteredElementCollector(doc).WherePasses(
        DB.ElementMulticategoryFilter(category_ids)
    )
    if isinstance(binding, DB.TypeBinding):
        collector = collector.WhereElementIsElementType()
    else:
        collector = collector.WhereElementIsNotElementType()
    values = []
    for element in collector:
        parameter = element.get_Parameter(guid)
        if parameter and parameter.HasValue:
            values.append((element, parameter.StorageType, read_value(parameter)))
    return values


def write_values(guid, values):
    """Apply captured values to the new parameter; returns the number skipped."""
    skipped = 0
    for element, storage, value in values:
        parameter = element.get_Parameter(guid)
        if not parameter or parameter.IsReadOnly or parameter.StorageType != storage:
            skipped += 1
            continue
        parameter.Set(value)
    return skipped


def copy_categories(categories):
    copied = HOST_APP.app.Create.NewCategorySet()
    for category in categories:
        copied.Insert(category)
    return copied


def replace_parameter(doc, old_element, new_definition):
    """Delete the old parameter and add the new one with the same binding."""
    app = HOST_APP.app
    old_definition = old_element.GetDefinition()
    binding = get_binding(doc, old_definition)
    is_type = isinstance(binding, DB.TypeBinding)
    categories = copy_categories(binding.Categories)
    group = old_definition.GetGroupTypeId()
    varies_across_groups = old_definition.VariesAcrossGroups
    values = read_values(doc, old_element.GuidValue, binding)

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
            if not is_type:
                new_element.GetDefinition().SetAllowVaryBetweenGroups(
                    doc, varies_across_groups
                )

        skipped = 0
        if values:
            with revit.Transaction("Copy parameter values"):
                skipped = write_values(new_definition.GUID, values)

    return len(values), skipped, categories.Size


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


def replace_via_temporary(doc, old_element, new_guid):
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
            total, skipped_out, category_count = replace_parameter(
                doc, old_element, temp_definition
            )
        temp_element = DB.SharedParameterElement.Lookup(doc, temp_guid)
        new_definition = find_definition(open_definition_file(), new_guid)
        _, skipped_in, _ = replace_parameter(doc, temp_element, new_definition)
    return total, skipped_out + skipped_in, category_count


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
    type_note = ""
    if not has_same_data_type(old_element, new_definition):
        type_note = "\n\nThe data type changes from {} to {}.".format(
            DB.LabelUtils.GetLabelForSpec(old_element.GetDefinition().GetDataType()),
            DB.LabelUtils.GetLabelForSpec(new_definition.GetDataType()),
        )
    confirmed = forms.alert(
        "Replace '{}' with '{}'?\n\nValues will be copied across.{}\n\nSchedules, "
        "filters and tags that use the old parameter will lose it.".format(
            old_name, new_name, type_note
        ),
        title="Replace Shared Parameter",
        yes=True,
        no=True,
    )
    if not confirmed:
        return True

    if old_element.GuidValue == new_definition.GUID:
        copied, skipped, category_count = replace_via_temporary(
            doc, old_element, new_definition.GUID
        )
    else:
        copied, skipped, category_count = replace_parameter(
            doc, old_element, new_definition
        )
    forms.alert(
        "Replaced '{}' with '{}'.\n\nCategories kept: {}\nValues copied: {}\n"
        "Values skipped: {}".format(
            old_name,
            new_name,
            category_count,
            copied - skipped,
            skipped,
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
