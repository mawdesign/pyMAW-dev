# -*- coding: utf-8 -*-
"""Tags Generic Annotations with data from nearby Legend Components.

Select Generic Annotations and Legend Components. Each annotation is matched to
the nearest Legend Component and populated by legend_tag_lib.tag_annotation.
"""

# # -------------- Standard Library Imports --------------
import sys

# # ------------------ pyRevit Imports -------------------
from pyrevit import revit, DB, forms

# # ----------------- Autodesk Imports -------------------
from Autodesk.Revit.UI.Selection import ISelectionFilter

# # ------------------- module imports -------------------
from legend_tag_lib import get_location, tag_annotation


class LegendAndAnnoFilter(ISelectionFilter):
    """Selection filter to restrict picks to Legends and Annotations only."""

    def AllowElement(self, el):
        if not el.Category:
            return False
        cat_id = el.Category.Id.IntegerValue
        return cat_id in [
            int(DB.BuiltInCategory.OST_LegendComponents),
            int(DB.BuiltInCategory.OST_GenericAnnotation),
        ]

    def AllowReference(self, ref, pt):
        return False


def main():
    selection = revit.get_selection().elements

    legend_comps = []
    annos = []

    def parse_selection(elements):
        l_comps, a_comps = [], []
        for el in elements:
            if not el.Category:
                continue
            cat_id = el.Category.Id.IntegerValue
            if cat_id == int(DB.BuiltInCategory.OST_LegendComponents):
                l_comps.append(el)
            elif cat_id == int(DB.BuiltInCategory.OST_GenericAnnotation):
                a_comps.append(el)
        return l_comps, a_comps

    legend_comps, annos = parse_selection(selection)

    if not legend_comps or not annos:
        try:
            sel_refs = revit.pick_rectangle(
                message="Drag a box to select Legend Components and Generic Annotations",
                pick_filter=LegendAndAnnoFilter(),
            )
            legend_comps, annos = parse_selection(sel_refs)
        except Exception:
            sys.exit()  # User canceled pick operation

    if not legend_comps or not annos:
        forms.alert(
            "You must select at least one Legend Component AND at least one Generic Annotation.",
            exitscript=True,
        )

    tagged_count = 0
    warnings = []

    with revit.Transaction("Tag Legend Components"):
        for anno in annos:
            anno_loc = get_location(anno)
            if not anno_loc:
                continue

            nearest_lc = None
            min_dist = float("inf")
            for lc in legend_comps:
                lc_loc = get_location(lc)
                if not lc_loc:
                    continue
                dist = anno_loc.DistanceTo(lc_loc)
                if dist < min_dist:
                    min_dist = dist
                    nearest_lc = lc

            if not nearest_lc:
                continue

            if tag_annotation(anno, nearest_lc, warnings):
                tagged_count += 1

    if warnings:
        unique_warns = []
        for w in warnings:
            if w not in unique_warns:
                unique_warns.append(w)
        forms.alert(
            "Processed {} annotations.\n\nWARNINGS (Mismatched Numeric Values):\n{}".format(
                tagged_count, "\n".join(unique_warns)
            )
        )
    else:
        forms.toast(
            "Successfully processed {} Generic Annotations!".format(tagged_count),
            title="Legend Tagger",
        )


if __name__ == "__main__":
    main()
