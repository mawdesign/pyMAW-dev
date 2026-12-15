# -*- coding: utf-8 -*-
"""Tags Generic Annotations with data from Legend Components.

Select Generic Annotations, and optionally Legend Components. Each annotation is
populated from the Legend Component its LEGEND_COMPONENT_ID parameter points to.
An annotation with no valid link uses the nearest selected Legend Component and
has the link written for next time.
"""

# # -------------- Standard Library Imports --------------
import sys

# # ------------------ pyRevit Imports -------------------
from pyrevit import revit, DB, forms

# # ----------------- Autodesk Imports -------------------
from Autodesk.Revit.UI.Selection import ISelectionFilter

# # ------------------- module imports -------------------
from legend_tag_lib import (
    icon_path,
    get_id_value,
    get_linked_component,
    get_location,
    offer_component_id_parameter,
    set_component_link,
    tag_annotation,
)


class LegendAndAnnoFilter(ISelectionFilter):
    """Selection filter to restrict picks to Legends and Annotations only."""

    def AllowElement(self, el):
        if not el.Category:
            return False
        cat_id = get_id_value(el.Category.Id)
        return cat_id in [
            int(DB.BuiltInCategory.OST_LegendComponents),
            int(DB.BuiltInCategory.OST_GenericAnnotation),
        ]

    def AllowReference(self, ref, pt):
        return False


def parse_selection(elements):
    l_comps, a_comps = [], []
    for el in elements:
        if not el.Category:
            continue
        cat_id = get_id_value(el.Category.Id)
        if cat_id == int(DB.BuiltInCategory.OST_LegendComponents):
            l_comps.append(el)
        elif cat_id == int(DB.BuiltInCategory.OST_GenericAnnotation):
            a_comps.append(el)
    return l_comps, a_comps


def find_nearest(annotation, components):
    anno_loc = get_location(annotation)
    if not anno_loc:
        return None
    nearest, min_dist = None, float("inf")
    for component in components:
        location = get_location(component)
        if location and anno_loc.DistanceTo(location) < min_dist:
            nearest, min_dist = component, anno_loc.DistanceTo(location)
    return nearest


def main():
    legend_comps, annos = parse_selection(revit.get_selection().elements)

    if not annos:
        try:
            sel_refs = revit.pick_rectangle(
                message="Drag a box to select Generic Annotations "
                "(and Legend Components for any unlinked ones)",
                pick_filter=LegendAndAnnoFilter(),
            )
            legend_comps, annos = parse_selection(sel_refs)
        except Exception:
            sys.exit()  # User canceled pick operation

    if not annos:
        forms.alert(
            "You must select at least one Generic Annotation.",
            exitscript=True,
        )

    offer_component_id_parameter(annos)

    tagged_count = 0
    unlinked_count = 0
    unwritable_count = 0
    warnings = []

    with revit.Transaction("Tag Legend Components"):
        for anno in annos:
            component = get_linked_component(anno) or find_nearest(anno, legend_comps)
            if not component:
                unlinked_count += 1
                continue

            if tag_annotation(anno, component, warnings):
                tagged_count += 1
                if not set_component_link(anno, component):
                    unwritable_count += 1

    messages = []
    if unlinked_count:
        messages.append(
            "{} annotations have no link and no Legend Component was selected.".format(
                unlinked_count
            )
        )
    if unwritable_count:
        messages.append(
            "{} annotations have no LEGEND_COMPONENT_ID parameter, so they are not "
            "linked.".format(unwritable_count)
        )
    if warnings:
        messages.append(
            "WARNINGS (Mismatched Numeric Values):\n{}".format(
                "\n".join(sorted(set(warnings)))
            )
        )

    if messages:
        forms.alert(
            "Processed {} annotations.\n\n{}".format(
                tagged_count, "\n\n".join(messages)
            )
        )
    else:
        forms.toast(
            "Successfully processed {} Generic Annotations!".format(tagged_count),
            title="Legend Tagger",
            icon=icon_path(__file__),
        )


if __name__ == "__main__":
    main()
