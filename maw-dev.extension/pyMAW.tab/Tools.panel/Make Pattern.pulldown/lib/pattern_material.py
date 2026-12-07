# -*- coding: utf-8 -*-
"""Shared library for creating and updating Revit Materials, specifically for applying surface patterns and appearance assets (image and bump maps) with real-world scaling."""

# pyRevit Imports
from pyrevit import revit, forms, DB
from pyrevit.revit.db.transaction import Transaction

# .NET Imports
import clr
import System
import traceback  # <--- ADDED FOR DETAILED ERROR LOGGING

clr.AddReference("System.Core")
clr.AddReference("System")


def _get_material_by_name(doc, name):
    """Finds an existing material by name."""
    collector = DB.FilteredElementCollector(doc).OfClass(DB.Material)
    for mat in collector:
        if mat.Name == name:
            return mat
    return None


def _find_generic_asset_template(doc):
    """Finds a 'Generic' Asset to use as a template for creating new Appearance Assets.

    Searches Document assets first, then Application (library) assets.
    (Based on logic from material_tools.py).
    """
    # 1. Search Document Assets
    doc_assets = [
        elem.GetRenderingAsset()
        for elem in DB.FilteredElementCollector(doc)
        .OfClass(DB.AppearanceAssetElement)
        .ToElements()
    ]
    generic_asset_template = next(
        (a for a in doc_assets if a.FindByName(DB.Visual.Generic.GenericDiffuse)),
        None,
    )

    if generic_asset_template:
        return generic_asset_template

    # 2. Search Application (Library) Assets
    app_assets = doc.Application.GetAssets(DB.Visual.AssetType.Appearance)
    generic_asset_template = next(
        (a for a in app_assets if a.FindByName(DB.Visual.Generic.GenericDiffuse)),
        None,
    )

    if generic_asset_template:
        return generic_asset_template

    # 3. Fail
    return None


def _create_new_appearance_asset(doc, asset_name):
    """Creates a new AppearanceAssetElement by finding a "Generic" template and using it as a base.

    Returns the ElementId of the new asset.
    (Based on logic from material_tools.py).
    """
    # Find a "Generic" asset to use as a template
    generic_asset_template = _find_generic_asset_template(doc)

    if not generic_asset_template:
        forms.alert("Could not find any 'Generic' appearance asset to duplicate.")
        return DB.ElementId.InvalidElementId

    try:
        # Create the new AppearanceAssetElement
        new_asset_elem = DB.AppearanceAssetElement.Create(
            doc, asset_name, generic_asset_template
        )
        return new_asset_elem.Id
    except Exception as e:
        print("Error creating new appearance asset: {}".format(e))
        return DB.ElementId.InvalidElementId


def _set_bitmap(map_prop, path, width_ft, height_ft):
    """Connect a UnifiedBitmap to the property and set its file, real-world size and offset."""
    texture = map_prop.GetSingleConnectedAsset()
    if not texture:
        map_prop.AddConnectedAsset(DB.Visual.UnifiedBitmap.__name__)
        texture = map_prop.GetSingleConnectedAsset()
    if not texture:
        print("Could not create or find connected texture asset.")
        return

    source_prop = texture.FindByName(DB.Visual.UnifiedBitmap.UnifiedbitmapBitmap)
    if source_prop and source_prop.IsValidValue(path):
        source_prop.Value = path
    else:
        print("Warning: could not set texture path: {}".format(path))

    for name, value in (
        # image scale seems to be in inches
        (DB.Visual.UnifiedBitmap.TextureRealWorldScaleX, width_ft * 12),
        (DB.Visual.UnifiedBitmap.TextureRealWorldScaleY, height_ft * 12),
        (DB.Visual.UnifiedBitmap.TextureRealWorldOffsetX, 0.0),
        (DB.Visual.UnifiedBitmap.TextureRealWorldOffsetY, 0.0),
    ):
        prop = texture.FindByName(name)
        if prop:
            prop.Value = value
        else:
            print("Could not find texture property '{}'".format(name))


def create_or_update_material(
    doc,
    material_name,
    material_color,
    surface_pattern_element,
    bump_map_path,
    texture_real_world_width_int,
    texture_real_world_height_int,
    pattern_color=None,
    image_map_path=None,
    glossiness=0.5,
    reflectivity=(0.2, 0.5),
):
    """Creates a new material or updates an existing one with graphics and appearance properties.

    bump_map_path, image_map_path: either may be None. Without a bump map the bump channel
    is switched off; without an image map the diffuse is the plain material colour. The
    real-world size (decimal feet) applies to both and is only used when there is a map.
    pattern_color: DB.Color of the surface pattern lines (default black, as for roofing).
    glossiness (0-1), reflectivity (at 0 deg, at 90 deg): the finish; defaults suit metal roofing.
    """
    for label, path in (("Bump map", bump_map_path), ("Image map", image_map_path)):
        if path and not System.IO.File.Exists(path):
            return None, "{} file not found at path: {}".format(label, path)

    if not surface_pattern_element:
        return None, "Invalid surface pattern element provided."

    try:
        # --- 1. Get or Create Material ---
        material = _get_material_by_name(doc, material_name)
        is_new_material = False

        # All modifications, including material creation, must be inside.
        with Transaction("Create/Update Material: " + material_name) as rvt_transaction:
            if not material:
                material_id = DB.Material.Create(doc, material_name)
                material = doc.GetElement(material_id)
                is_new_material = True

            # --- 2. Set Graphics Properties ---
            material.UseRenderAppearanceForShading = (
                False  # For now so we can set the color property
            )
            material.Color = material_color
            # material.UseRenderAppearanceForShading = True
            material.SurfaceForegroundPatternId = surface_pattern_element.Id
            # Pattern lines are black unless a colour is given (e.g. mortar joints)
            material.SurfaceForegroundPatternColor = pattern_color or DB.Color(0, 0, 0)
            material.Transparency = 0

            # --- 3. Get or Create Appearance Asset ---
            appearance_asset_id = material.AppearanceAssetId
            if appearance_asset_id == DB.ElementId.InvalidElementId:
                # Material has no appearance, create one
                appearance_asset_id = _create_new_appearance_asset(
                    doc, material_name + " Appearance"
                )
                if appearance_asset_id != DB.ElementId.InvalidElementId:
                    material.AppearanceAssetId = appearance_asset_id
                else:
                    rvt_transaction.RollBack()
                    return None, "Failed to create new appearance asset."

            appearance_asset_elem = doc.GetElement(appearance_asset_id)
            appearance_asset_elem.GetRenderingAsset()

            # --- 4. Edit the Appearance Asset (The Hard Part) ---
            with DB.Visual.AppearanceAssetEditScope(doc) as edit_scope:
                # Start editing the asset
                editable_asset = edit_scope.Start(appearance_asset_id)

                # --- ADDED: Reset properties to default (from ref file) ---
                prop_bool = editable_asset.FindByName(
                    DB.Visual.Generic.CommonTintToggle
                )
                if prop_bool:
                    prop_bool.Value = False

                prop_bool = editable_asset.FindByName(DB.Visual.Generic.GenericIsMetal)
                if prop_bool:
                    prop_bool.Value = False

                prop_double = editable_asset.FindByName(
                    DB.Visual.Generic.GenericDiffuseImageFade
                )
                if prop_double and prop_double.IsEditable:
                    # share of the image shown over the plain colour
                    prop_double.Value = 1.0 if image_map_path else 0.0

                prop_double = editable_asset.FindByName(
                    DB.Visual.Generic.GenericBumpAmount
                )
                if prop_double and prop_double.IsEditable:
                    prop_double.Value = 3.0

                prop_double = editable_asset.FindByName(
                    DB.Visual.Generic.GenericTransparency
                )
                if prop_double and prop_double.IsEditable:
                    prop_double.Value = 0.0

                prop_double = editable_asset.FindByName(
                    DB.Visual.Generic.GenericGlossiness
                )
                if prop_double and prop_double.IsEditable:
                    prop_double.Value = glossiness

                prop_double = editable_asset.FindByName(
                    DB.Visual.Generic.GenericReflectivityAt0deg
                )
                if prop_double and prop_double.IsEditable:
                    prop_double.Value = reflectivity[0]

                prop_double = editable_asset.FindByName(
                    DB.Visual.Generic.GenericReflectivityAt90deg
                )
                if prop_double and prop_double.IsEditable:
                    prop_double.Value = reflectivity[1]

                prop_color = editable_asset.FindByName(
                    DB.Visual.Generic.CommonTintColor
                )
                if prop_color:
                    prop_color.SetValueAsColor(DB.Color(127, 127, 127))

                prop_color = editable_asset.FindByName(DB.Visual.Generic.GenericDiffuse)
                if prop_color:
                    prop_color.SetValueAsColor(material_color)
                    if image_map_path:
                        _set_bitmap(
                            prop_color,
                            image_map_path,
                            texture_real_world_width_int,
                            texture_real_world_height_int,
                        )
                    else:
                        # ensure no image from copied material asset
                        connected = prop_color.GetSingleConnectedAsset()
                        if connected:
                            bitmap_prop = connected.FindByName(
                                DB.Visual.UnifiedBitmap.UnifiedbitmapBitmap
                            )
                            if bitmap_prop:
                                bitmap_prop.Value = ""

                bump_map_prop = editable_asset.FindByName(
                    DB.Visual.Generic.GenericBumpMap
                )
                if bump_map_path:
                    if not bump_map_prop:
                        edit_scope.Cancel()
                        return None, "Could not find 'Generic.BumpMap' property"
                    _set_bitmap(
                        bump_map_prop,
                        bump_map_path,
                        texture_real_world_width_int,
                        texture_real_world_height_int,
                    )
                elif bump_map_prop and bump_map_prop.GetSingleConnectedAsset():
                    bump_map_prop.RemoveConnectedAsset()

                # Commit the changes to the asset
                edit_scope.Commit(True)

            status_msg = "Material '{}' created.".format(material_name)
            if not is_new_material:
                status_msg = "Material '{}' updated.".format(material_name)

            return material, status_msg

    except Exception as e:
        # --- ADDED FULL TRACEBACK LOGGING ---
        print("--- ERROR IN create_or_update_material ---")
        print(traceback.format_exc())
        print("--- END ERROR ---")
        return None, "Failed to create/update material: {}".format(e)


# --- TEST HARNESS ---
# This part only runs if you execute this script directly
if __name__ == "__main__":
    doc = revit.doc
    uidoc = revit.uidoc

    print("Running Material Generator Test...")

    # --- 1. Set Up Test Data ---
    TEST_MATERIAL_NAME = "Test Roofing Material"
    TEST_MATERIAL_COLOR = DB.Color(150, 150, 150)
    TEST_PATTERN_NAME = "Vertical"  # <--- MUST exist in your project
    TEST_TEXTURE_WIDTH_INT = 2.0  # 2.0 feet
    TEST_TEXTURE_HEIGHT_INT = 2.0  # 2.0 feet

    # --- 2. Get Test Fill Pattern ---
    test_pattern = DB.FillPatternElement.GetFillPatternElementByName(
        doc, DB.FillPatternTarget.Model, TEST_PATTERN_NAME
    )
    if not test_pattern:
        forms.alert(
            "Test aborted. Please create a Model Fill Pattern named '{}' to run this test.".format(
                TEST_PATTERN_NAME
            ),
            title="Test Setup Error",
            exitscript=True,
        )

    # --- 3. Get Test Bump Map ---
    # test_bump_path = forms.pick_file(
    # file_ext="png",
    # multi_file=False,
    # title="Select a PNG file to use as the test bump map",
    # )
    test_bump_path = r"C:\Users\warwickm\Downloads\Standing Seam-2@8_bump-24in.png"
    if not test_bump_path:
        forms.alert("Test aborted. No bump map selected.", title="Test Cancelled")
    else:
        print("Test Parameters:")
        print("  Material Name: {}".format(TEST_MATERIAL_NAME))
        print("  Pattern Name: {}".format(TEST_PATTERN_NAME))
        print("  Texture Path: {}".format(test_bump_path))
        print(
            "  Texture Size: {}' x {}'".format(
                TEST_TEXTURE_WIDTH_INT, TEST_TEXTURE_HEIGHT_INT
            )
        )

        # --- 4. Run the Function ---
        # Added try/except here as well to catch any errors
        try:
            # --- FIXED ARGUMENT LIST ---
            material, message = create_or_update_material(
                doc,
                TEST_MATERIAL_NAME,
                TEST_MATERIAL_COLOR,
                test_pattern,
                test_bump_path,
                TEST_TEXTURE_WIDTH_INT,
                TEST_TEXTURE_HEIGHT_INT,
            )
        except Exception as e:
            # --- ADDED FULL TRACEBACK LOGGING ---
            print("--- ERROR IN TEST HARNESS CALL ---")
            print(traceback.format_exc())
            print("--- END ERROR ---")
            material = None
            message = "Test harness caught an exception: {}".format(e)

        # --- 5. Report Results ---
        if material:
            print(message)
            forms.alert(message, title="Test Complete")
            # Select and show the new material in the project browser
            uidoc.Selection.SetElementIds(System.Array[DB.ElementId]([material.Id]))
            uidoc.ShowElements(material.Id)
        else:
            print("Test Failed: {}".format(message))
            forms.alert(message, title="Test Failed")

    print("Test finished.")
