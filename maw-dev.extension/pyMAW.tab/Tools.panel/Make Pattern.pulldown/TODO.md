# Make Pattern tools: TODO and shared-library notes

## Texture editor
- [ ] Colour selection: offer recently used colours (per user, stored in the pyRevit config).
- [ ] Colour selection: connect to manufacturer colour lists (brick, mortar, paver and
      block ranges) so a product can be picked by name; keep a user-editable list as the
      fallback. Hex boxes stay for pasting a value.
- [x] Normal map output, derived from the bump map on save. File only: it is never put
      into a Revit material (that needs a different base material schema).
- [ ] Per-pattern default texture material (e.g. tile patterns start on concrete).

## Next: pattern definitions
- [ ] Bring every pattern in `Make Brick Pattern.pushbutton/brick-raw.pat` into the yaml.
- [ ] Combine `lib/pattern_cells.yaml` with `brickpats.yaml`: one entry per pattern holds
      either its own `cells:` or an explicit reference to the entry that does (for example
      "English bond with mortar joints" -> `ENGLISH_SL`), which also allows other kinds of
      pattern (no-mortar tiles, basketweave) to link their line and cell definitions.

## Make Brick Pattern
- [ ] Fill the dimension boxes from a pattern's `defaults:` when it is selected.
- [ ] Add BASKETWEAVE and HERRINGBONE entries to brickpats.yaml with `cells_args`
      (see the comment at the top of that file) and their .pat templates.

## Shared library (lib/): see lib notes in the commit that added pattern_revit.py
- [x] Roofing tool now uses the lib versions of `db_color_*`, `hex_from_db_color`,
      `create_filled_region_type` and (through thin wrappers that pass its `IS_METRIC`)
      `dim_from_string` / `get_display_unit`. Its grid building stays in the tool and
      creation goes through `pattern_revit.create_model_fill_pattern`. Needs a test in Revit.
- [ ] `lib/pat_lib.py` uses an f-string, so it cannot be imported in IronPython 2.7 (only the
      CPython tester uses it). `pat_text.py` covers what the pattern tools need; decide
      whether pat_lib moves to py2 syntax or stays CPython-only.
- [ ] Map output helper (names from templates, one save dialog, normal + bump file names,
      "set the map size to ..." message, final summary). Roofing and brick both write this
      inline; a `pattern_output.py` would remove the duplication before a third tool copies it.
- [ ] Material: option to leave an existing material's colour alone.
- [ ] Material finish should be configurable, e.g. glossy porcelain tiles against matte raw
      brick. The brick tool now passes fixed matte values (`MATTE_GLOSSINESS`,
      `MATTE_REFLECTIVITY`); `create_or_update_material` already takes `glossiness` and
      `reflectivity`. Options: a finish choice in the texture editor, or a per-pattern default
      in the yaml. Bump amount (fixed at 3.0) could join it.

## Wall patterns tool (weatherboard, board and batten)
Would reuse: `pattern_cells` (cells for boards / battens), `texture_atlas` and `brick_texture`
(rename to something pattern-neutral when this lands), `texture_editor`, `pat_text`,
`pattern_revit`, `pattern_utils.create_filled_region_type`, `pattern_material`,
`pattern_config` naming templates.
Needs that does not exist yet:
- [ ] Cells that overlap (weatherboard laps, battens over boards). The atlas draws cells in
      list order, so later cells paint over earlier ones; the .pat side is plain parallel
      lines and needs no change.
- [ ] Cells with a fixed direction other than the long axis (vertical board and batten).
- [ ] Baked sheets for the surface material: the sheets so far are clay brick, concrete
      and block only. Weatherboards could be fibre cement or timber; decide the materials
      first, then bake them with `dev/bake_textures.py`.
- [ ] Roofing, brick and wall tools could share one dialog shell once the third exists.
