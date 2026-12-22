# -*- coding: utf-8 -*-
"""Edit the wall legend settings JSON stored in Project Information."""

# # -------------- Standard Library Imports --------------
import json
import os
import re

# # ------------------ .NET Imports ----------------------
import clr

clr.AddReference("PresentationCore")
from System.Windows.Media import Brushes  # noqa: E402

# # ------------------ pyRevit Imports -------------------
from pyrevit import revit, DB, forms, script

# # ------------------- module imports -------------------
import wall_legend_lib as lib
from legend_tag_lib import icon_path

HELP_TEXT = """\
WALL LEGEND SETTINGS - REFERENCE
================================

The settings are one JSON object saved in the Project Information parameter
WALL_LEGEND_SETTINGS. Text keys and values use "double quotes", entries are
separated by commas, and there is no comma after the last entry. Format checks
the JSON; Save refuses invalid settings.

GENERAL KEYS
------------
template_name              The template legend used last. Set automatically: with
                           several templates the tool always asks and offers
                           this one as the default. No need to edit it.
legend_name                Base name for generated legends, e.g. "WALL TYPES".
                           A sheet number or counter is appended.
sheet_name                 Name given to generated sheets.
first_sheet_number         Number of the first generated sheet, e.g. "A1.01".
                           Empty "" means no sheets are created.
viewport_box_margin_mm     Gap between the legend's viewport box and its
                           content. Measured as 7.3 in your template.
draw_insulation            true / false. Remembers the last "Draw insulation
                           batting" tick box.
sheet_origin_x_mm          Sheet position of the legend's bottom-left corner,
sheet_origin_y_mm          in mm. Remembers the last form values.
title_block_type           Last title block chosen on the form (its "Family: Type"
viewport_type              label) and last viewport type, used as the defaults.
snap_line                  Line-based detail "Family : Type" with a single invisible
                           line, placed at each layer boundary so dimensions can
                           snap to it. Default "DI__Generic_Line_WM : Invisible".
dimension_layers           true / false. Dimension every layer boundary, the core,
dimension_core             and the overall thickness. Remembers the form's tick
dimension_overall          boxes. Rows stack outward in that order.
dimension_offset_mm        Distance (sheet mm) from the component to the first
dimension_spacing_mm       dimension row, and between rows. Plan rows are on the
                           left of the component, section rows above it.
insulation_inset_mm        Batting is drawn this much narrower than its layer so
                           it does not cover the layer boundary lines.
insulation_min_width_mm    Layers narrower than this get no batting.
insulation_segment_factor  Length of each batting chord along a curve, in batting
                           loops, and the spacing between chords. Chords run on continuously
                           through the whole path, starting at one end. Revit only draws
                           whole loops, so it is just over 1 (default 1.05). Raise
                           it if gaps show on tight curves; lower it if lines
                           clash or extend.
path_line_style            Line style for the insulation path kept in the legend,
                           matched ignoring < >. Default "Thin Lines".
warning_text_type          Text note type for the warning notes written below a
                           wall in the legend. null uses the default text type.
warning_note_offset_mm     Gap, in sheet mm, between the wall and its warning
                           note.
tag_layers                 true / false. Remembers the "Tag wall layers" tick box.
material_tag               Material Tag "Family : Type" used to tag layers. It must
                           be loaded in the project. null leaves tagging off.
layer_tag_pitch_mm         Pitch (sheet mm) of tag rows above and below the wall
                           and of the arrows along it. The first arrow is one pitch
                           left of the text.
layer_tag_text_offset_mm   Distance (sheet mm) from the wall's right end to the tag
                           insertion point. Negative puts the text inside the
                           wall's length. Default -40.
layer_tag_arrow_inset_mm   Extra distance (sheet mm) the arrows sit left of the
                           text, before the pitch steps. Default 0.
layer_tag_text_rise_mm     How far (sheet mm) the tag's leader attaches above its
                           insertion point. The tag is lowered by this much so the
                           leader runs level into the text. Default 3.3.
place_studs                true / false. Remembers the last "Place studs" tick box.
section_stud_base_offset_mm
                           Extra distance, in mm, a stud sits above the base of
                           a section legend component. Default 0.

LAYER ELEMENTS
--------------
"layer_elements" maps a wall layer's material name to what is drawn over
that layer. The key must match the material name exactly (capitals ignored).
Check the "Project materials" tab for the names in this project. A material
may have insulation, a stud, or both:

  "layer_elements": {
    "Wood_Timber Framing_Untreated_Insulated": {
      "insulation": "<Insulation Batting Lines>",
      "stud": {"family": "DI_Framing_Timber_WM", "type": "{depth} x 45"}
    },
    "Metal_Steel_Galvanised_Studs": {
      "stud": {"family": "DI_Wall_Stud_C_section_WM", "type": "{depth}mm"}
    }
  }

insulation
    "<Insulation Batting Lines>" draws batting (the insulation line kind)
    across the layer's width. Typed exactly like that, including the angle
    brackets. Needs one reference batting line in the template legend, which
    is deleted from the generated legends. Do not map "Rigid Insulation"
    materials: they should not get batting.
    "Family : Type" places a line-based detail family along the layer centre,
    for other insulation such as polystyrene. If the instance has a writable
    "Insulation Width" or "Width" parameter, it is set to the layer width less
    insulation_inset_mm. Line-based insulation is sent to the back with batting.

stud
    A detail item placed in each framing layer, over the insulation.
    family   Detail Item family name.
    sizes    Optional list of valid stud depths in mm (see STAGGERED STUDS).
    type     Type name pattern. {depth} is replaced by the layer thickness in
             mm, then the closest type is chosen (ties go to the smaller). A
             warning is raised if the nearest type is more than 5 mm out.
             Timber: "{depth} x 45" (types 90 x 25, 90 x 45, 140 x 45)
             Steel / acoustic: "{depth}mm" (types 64mm, 76mm)
    In plan the stud is rotated 90 degrees clockwise and centred in the layer;
    in section it sits at the base of the component.
    A line-based stud family is placed instead as a line along the layer centre,
    the full length of the component, with no rotation and no width set.

Suggested stud families
    Metal_Steel_Galvanised_Acoustic Studs_Insulated -> DI_Wall_Stud_Acoustic_WM
    Metal_Steel_Galvanised_Studs (and _Insulated)    -> DI_Wall_Stud_C_section_WM
    Wood_Timber Framing_Untreated (and _Insulated)   -> DI_Framing_Timber_WM

STAGGERED STUDS
---------------
Set "staggered": true in a material's stud entry. Other stud keys:
    sizes       Valid stud depths in mm, e.g. [64, 76]. Only types with these
                depths are ever used, so a custom size is never picked. Leave out
                to allow every type that fits the pattern.
    spacing_mm  Spacing within each row. Default 600. Studs sit every half of it.

  "Metal_Steel_Galvanised_Staggered Studs_Insulated": {
    "insulation": "<Insulation Batting Lines>",
    "stud": {"family": "DI_Wall_Stud_C_section_WM", "type": "{depth}mm",
             "sizes": [64, 76], "staggered": true, "spacing_mm": 600}
  }

The stud type is chosen as usual, then reduced to the next smaller valid depth (a
150 layer with 140 and 90 types gets 90 studs). If there is no smaller size, the
layer is drawn as a regular wall and a warning is written.
Plan: two rows, flush to the layer faces. Studs are every spacing / 2 along the
length, centred, the first against the top (exterior) face, then alternating.
If the material also has "<Insulation Batting Lines>", batting (stud depth less
insulation_inset_mm wide) weaves between the studs along tangent arcs, continuing
past the first and last stud as if another stud stood beyond. The path is kept as
detail lines in path_line_style so it can be adjusted afterwards.
Section: one reduced stud at the base, against the interior (left) face.
Line-based stud families cannot be staggered; they are drawn as regular walls.

LAYER TAGS
----------
With "Tag wall layers" ticked and material_tag set, plan walls get a material tag
on every layer with a material, including zero-width layers. Neighbouring layers
of the same material share one tag. Layers whose centre is below the wall's
centreline are tagged below, the rest above. Text is left-aligned just right of the
wall, one row per tag stepping outward by layer_tag_pitch_mm, the layer nearest the
centreline in the row nearest the wall. Each leader steps out from an arrow at the
layer's centre; arrows sit one pitch further left per row (after
layer_tag_arrow_inset_mm) and stop at the wall's
left end (a warning asks you to check those by hand). The tag family decides which
material field the text shows.
Revit does not read the materials of API-made legend tags until they are touched,
so they show "?" at first. The tool leaves them selected: press the left arrow
once, the right arrow once, then Escape.

WARNINGS
--------
Anything that goes wrong for a wall is written as a text note just below it in the
legend (use warning_text_type to style it) and also listed in the dialog at the
end. Delete the notes once they are dealt with.

If layer_elements is empty, nothing is drawn, whatever the tick boxes say.
"""

ENTRY_TEMPLATES = {
    "insulation": {"insulation": lib.BATTING_MARKER},
    "stud": {"stud": {"family": "DI_Framing_Timber_WM", "type": "{depth} x 45"}},
}


def material_names(doc):
    return sorted(
        material.Name
        for material in DB.FilteredElementCollector(doc).OfClass(DB.Material)
    )


def format_json(settings):
    return json.dumps(settings, indent=2, sort_keys=True)


class SettingsWindow(forms.WPFWindow):
    def __init__(self, xaml_path, settings, names):
        forms.WPFWindow.__init__(self, xaml_path)
        self.saved = False
        self.settings = settings
        self.editor.Text = format_json(settings)
        self.help.Text = HELP_TEXT
        self.materials.Text = "\n".join(names) or "(no materials in this project)"

    def show_status(self, message, error=False):
        self.status.Text = message
        self.status.Foreground = Brushes.Firebrick if error else Brushes.DarkGreen

    def select_line(self, line):
        """Select and scroll to a zero-based editor line."""
        self.tabs.SelectedIndex = 0
        line = max(0, min(line, self.editor.LineCount - 1))
        start = self.editor.GetCharacterIndexFromLineIndex(line)
        self.editor.Focus()
        self.editor.Select(start, self.editor.GetLineLength(line))
        self.editor.ScrollToLine(line)

    def error_line(self, error):
        """Zero-based line of a JSON error, from its message."""
        message = str(error)
        found = re.search(r"line (\d+)", message)
        if found:
            return int(found.group(1)) - 1
        found = re.search(r"char (\d+)", message)
        if found:
            return self.editor.GetLineIndexFromCharacterIndex(int(found.group(1)))
        return 0

    def key_line(self, key):
        """Zero-based line holding a quoted JSON key, or None."""
        index = self.editor.Text.find(json.dumps(key))
        if index < 0:
            return None
        return self.editor.GetLineIndexFromCharacterIndex(index)

    def parse(self):
        try:
            settings = json.loads(self.editor.Text)
        except ValueError as error:
            line = self.error_line(error)
            self.show_status(
                "Invalid JSON near line {} (selected; the cause may be on the line "
                "above, e.g. a missing comma): {}".format(line + 1, error),
                True,
            )
            self.select_line(line)
            return None
        problems = lib.validate_settings(settings)
        if problems:
            self.show_status("\n".join(message for message, _ in problems), True)
            line = self.key_line(problems[0][1]) if problems[0][1] else None
            if line is not None:
                self.select_line(line)
            return None
        return settings

    def format_click(self, sender, args):
        settings = self.parse()
        if settings is not None:
            self.editor.Text = format_json(settings)
            self.show_status("JSON is valid.")

    def add_entry(self, kind):
        settings = self.parse()
        if settings is None:
            return
        entries = settings.setdefault("layer_elements", {})
        name = "New material name"
        while name in entries:
            name += " (2)"
        entries[name] = ENTRY_TEMPLATES[kind]
        self.editor.Text = format_json(settings)
        self.show_status(
            "Added '{}'. Rename it to a material from the Project materials "
            "tab.".format(name)
        )

    def add_insulation_click(self, sender, args):
        self.add_entry("insulation")

    def add_stud_click(self, sender, args):
        self.add_entry("stud")

    def reset_click(self, sender, args):
        if forms.alert(
            "Replace the text with the default settings? Nothing is saved until "
            "you press Save.",
            yes=True,
            no=True,
        ):
            self.editor.Text = format_json(lib.default_settings())

    def save_click(self, sender, args):
        settings = self.parse()
        if settings is None:
            return
        self.settings = settings
        self.saved = True
        self.Close()

    def cancel_click(self, sender, args):
        self.Close()


def edit_legend_settings():
    doc = revit.doc
    lib.ensure_wall_legend_parameters()
    xaml_path = os.path.join(os.path.dirname(__file__), "settings_window.xaml")
    window = SettingsWindow(xaml_path, lib.load_settings(), material_names(doc))
    window.show_dialog()
    if window.saved and lib.save_settings(window.settings):
        forms.toast(
            "Wall legend settings saved.",
            title="Legend Settings",
            icon=icon_path(__file__),
        )


if __name__ == "__main__":
    try:
        edit_legend_settings()
    except Exception:
        import traceback

        script.get_output().print_md("```\n{}\n```".format(traceback.format_exc()))
