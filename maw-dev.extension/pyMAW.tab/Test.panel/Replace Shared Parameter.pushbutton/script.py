# -*- coding: utf-8 -*-
"""Replace Shared Parameter.

Swaps a shared project parameter for another one from the shared parameter
file. The new parameter takes over the old one's categories, instance/type
binding, group and values, then the old parameter is deleted.
"""

# # -------------- Standard Library Imports --------------
import traceback

# # ------------------ pyRevit Imports -------------------
from pyrevit import forms, revit, script, DB, HOST_APP
from pyrevit.framework import List

logger = script.get_logger()


def get_binding(doc, definition):
    return doc.ParameterBindings.get_Item(definition)


def binding_kind(binding):
    return "Type" if isinstance(binding, DB.TypeBinding) else "Instance"


def get_project_parameters(doc):
    """Map "Name [Instance|Type]" to each shared parameter bound in the project."""
    options = {}
    for element in DB.FilteredElementCollector(doc).OfClass(DB.SharedParameterElement):
        definition = element.GetDefinition()
        binding = get_binding(doc, definition)
        if binding:
            label = "{} [{}]".format(definition.Name, binding_kind(binding))
            options[label] = element
    return options


def pick_old_parameter(doc):
    options = get_project_parameters(doc)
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


def pick_new_definition():
    definition_file = open_definition_file()
    if not definition_file:
        forms.alert("Could not open a shared parameter file.", warn_icon=True)
        return None
    options = {}
    for group in definition_file.Groups:
        for definition in group.Definitions:
            options["{} : {}".format(group.Name, definition.Name)] = definition
    selected = forms.SelectFromList.show(
        sorted(options),
        title="New shared parameter",
        button_name="Select",
    )
    return options[selected] if selected else None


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


def replace_parameter(doc, old_element, new_definition, copy_values):
    """Delete the old parameter and add the new one with the same binding."""
    app = HOST_APP.app
    old_definition = old_element.GetDefinition()
    binding = get_binding(doc, old_definition)
    is_type = isinstance(binding, DB.TypeBinding)
    categories = copy_categories(binding.Categories)
    group = old_definition.GetGroupTypeId()
    varies_across_groups = old_definition.VariesAcrossGroups
    values = read_values(doc, old_element.GuidValue, binding) if copy_values else []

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
            if not is_type:
                new_element = DB.SharedParameterElement.Lookup(doc, new_definition.GUID)
                new_element.GetDefinition().SetAllowVaryBetweenGroups(
                    doc, varies_across_groups
                )

        skipped = 0
        if values:
            with revit.Transaction("Copy parameter values"):
                skipped = write_values(new_definition.GUID, values)

    return len(values), skipped, categories.Size


def replace_one():
    doc = revit.doc

    old_element = pick_old_parameter(doc)
    if not old_element:
        return False

    new_definition = pick_new_definition()
    if not new_definition:
        return False

    # if old_element.GuidValue == new_definition.GUID:
        # forms.alert("The old and new parameters are the same.", warn_icon=True)
        # return True

    clash = find_name_clash(doc, old_element, new_definition)
    if clash:
        forms.alert(clash, title="Cannot Replace", warn_icon=True)
        return True

    old_definition = old_element.GetDefinition()
    copy_values = (
        old_definition.GetDataType().TypeId == new_definition.GetDataType().TypeId
    )
    confirmed = forms.alert(
        "Replace '{}' with '{}'?\n\n{}\n\nSchedules, filters and tags that use "
        "the old parameter will lose it.".format(
            old_definition.Name,
            new_definition.Name,
            "Values will be copied across."
            if copy_values
            else "The parameter types differ, so values will NOT be copied.",
        ),
        title="Replace Shared Parameter",
        yes=True,
        no=True,
    )
    if not confirmed:
        return True

    copied, skipped, category_count = replace_parameter(
        doc, old_element, new_definition, copy_values
    )
    forms.alert(
        "Replaced '{}' with '{}'.\n\nCategories kept: {}\nValues copied: {}\n"
        "Values skipped: {}".format(
            old_definition.Name,
            new_definition.Name,
            category_count,
            copied - skipped,
            skipped,
        ),
        title="Complete",
    )
    return True


if __name__ == "__main__":
    try:
        while replace_one() and forms.alert(
            "Replace another parameter?", yes=True, no=True
        ):
            pass
    except Exception:
        print(traceback.format_exc())
