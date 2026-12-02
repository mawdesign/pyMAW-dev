# -*- coding: utf-8 -*-
"""Texture editor window for the brick / tile pattern tools.

Opened from the pattern dialog once the pattern and sizes are known. Edits a
brick_texture.TextureSettings and shows the result lit on the chosen colours,
always as a 2 x 2 tiling so seams show.

The window has two boxes: Texture (what is saved in the bump map) and Preview
(only how it is shown here: colours, lighting, show colour / show texture).

TODO (not implemented yet): the colour choices should offer recently used colours,
and connect to manufacturer colour lists, so brick and mortar colours can be picked
from real products. See ../TODO.md.
"""
from __future__ import division

import os
import time
import traceback

import clr
import wpf

clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")
clr.AddReference("WindowsBase")

from System import TimeSpan
from System.Windows import Window, Visibility
from System.Windows.Media import Color, SolidColorBrush
from System.Windows.Threading import DispatcherTimer
from pyrevit import forms

import brick_texture

XAML_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "texture_editor.xaml")
RENDER_DELAY_MS = 250       # wait for the user to stop dragging a slider before re-rendering
PREVIEW_MAX_PX = 1600       # atlas side; the 2 x 2 preview is twice this


def _brush(hex_text):
    rgb = brick_texture.parse_hex(hex_text)
    if rgb is None:
        return None
    return SolidColorBrush(Color.FromRgb(*[int(round(v * 255)) for v in rgb]))


class TextureEditor(Window):
    """Use: editor = TextureEditor(...); if editor.show(): settings = editor.settings."""

    _ready = False

    def __init__(self, pattern, mortar_mm, settings, apply_texture, tile_type=False):
        wpf.LoadComponent(self, XAML_PATH)
        self.pattern = pattern
        self.mortar_mm = mortar_mm
        self.settings = settings.copy()
        self.apply_texture = apply_texture
        self._key = None
        self._plan = None
        self._bump = None
        self._flat_key = None
        self._flat_plan = None
        self._flat_bump = None

        if tile_type:
            self.BrickLabel.Text = "Tile"
            self.MortarLabel.Text = "Grout joint"
        for key, label in brick_texture.MATERIALS:
            self.MaterialCombo.Items.Add(label)

        s = self.settings
        self.MaterialCombo.SelectedIndex = [k for k, _ in brick_texture.MATERIALS].index(s.material)
        self.PitsSlider.Value = s.pits
        self.ScratchSlider.Value = s.scratch
        self.SeedInput.Text = str(s.seed)
        self.DepthSlider.Value = round(s.joint_depth * 100)
        self.ReliefSlider.Value = round(s.relief * 100)
        self.BrickHex.Text = s.brick_hex
        self.MortarHex.Text = s.mortar_hex
        self._update_swatches()
        self._update_labels()

        if not apply_texture:
            # plain faces: only the joint depth and the preview colours matter
            self.NoteText.Visibility = Visibility.Visible
            self.TexturePanel.IsEnabled = False
            self.ShowTextureCheck.IsChecked = False
            self.ShowTextureCheck.IsEnabled = False

        self.timer = DispatcherTimer()
        self.timer.Interval = TimeSpan.FromMilliseconds(RENDER_DELAY_MS)
        self.timer.Tick += self.on_tick

        for slider in (self.PitsSlider, self.ScratchSlider, self.DepthSlider, self.ReliefSlider):
            slider.ValueChanged += self.on_changed
        self.ShowColourCheck.Click += self.on_show_changed
        self.ShowTextureCheck.Click += self.on_show_changed
        self.MaterialCombo.SelectionChanged += self.on_changed
        self.SeedInput.TextChanged += self.on_changed
        self.BrickHex.TextChanged += self.on_hex_changed
        self.MortarHex.TextChanged += self.on_hex_changed
        self.Closed += self.on_closed
        self._ready = True

    # ------------------------------------------------------------ public
    def show(self):
        self.refresh()
        return bool(self.ShowDialog())

    # ------------------------------------------------------------ state
    def read_settings(self):
        s = self.settings
        s.material = brick_texture.MATERIALS[max(0, self.MaterialCombo.SelectedIndex)][0]
        s.pits = int(self.PitsSlider.Value)
        s.scratch = int(self.ScratchSlider.Value)
        s.joint_depth = self.DepthSlider.Value / 100.0
        s.relief = self.ReliefSlider.Value / 100.0
        try:
            s.seed = int(self.SeedInput.Text)
        except ValueError:
            pass
        for box, attr in ((self.BrickHex, "brick_hex"), (self.MortarHex, "mortar_hex")):
            if brick_texture.parse_hex(box.Text):
                setattr(s, attr, brick_texture.normal_hex(box.Text, getattr(s, attr)))
        return s

    def _update_labels(self):
        self.PitsValue.Text = str(int(self.PitsSlider.Value))
        self.ScratchValue.Text = str(int(self.ScratchSlider.Value))
        self.DepthValue.Text = "{:d}%".format(int(self.DepthSlider.Value))
        self.ReliefValue.Text = "{:d}%".format(int(self.ReliefSlider.Value))

    def _update_swatches(self):
        for button, box in ((self.BrickSwatch, self.BrickHex), (self.MortarSwatch, self.MortarHex)):
            brush = _brush(box.Text)
            if brush is not None:
                button.Background = brush
        # red text marks a colour that cannot be read yet; the last good colour stays in use
        for box in (self.BrickHex, self.MortarHex):
            box.Foreground = SolidColorBrush(Color.FromRgb(0, 0, 0) if brick_texture.parse_hex(box.Text) else Color.FromRgb(200, 0, 0))

    # ------------------------------------------------------------ events
    def on_changed(self, sender, args):
        if not self._ready:
            return
        self._update_labels()
        self.timer.Stop()
        self.timer.Start()

    def on_show_changed(self, sender, args):
        """Show colour / show texture: at least one stays on, so the preview is never empty."""
        if not self.ShowColourCheck.IsChecked and not self.ShowTextureCheck.IsChecked:
            sender.IsChecked = True
        self.ColourGrid.IsEnabled = bool(self.ShowColourCheck.IsChecked)
        self.on_changed(sender, args)

    def on_hex_changed(self, sender, args):
        if not self._ready:
            return
        self._update_swatches()
        self.on_changed(sender, args)

    def on_tick(self, sender, args):
        self.timer.Stop()
        self.refresh()

    def BrickSwatch_Click(self, sender, e):
        self._pick(self.BrickHex)

    def MortarSwatch_Click(self, sender, e):
        self._pick(self.MortarHex)

    def _pick(self, box):
        current = brick_texture.normal_hex(box.Text, brick_texture.DEFAULT_BRICK_HEX)
        picked = forms.ask_for_color(default="#FF" + current[1:])
        if picked:
            box.Text = brick_texture.normal_hex(picked, current)

    def OkButton_Click(self, sender, e):
        self.timer.Stop()
        self.read_settings()
        self.DialogResult = True
        self.Close()

    def CancelButton_Click(self, sender, e):
        self.DialogResult = False
        self.Close()

    def on_closed(self, sender, args):
        self.timer.Stop()
        self._dispose_bump()

    # ------------------------------------------------------------ rendering
    def _dispose_bump(self):
        for name in ("_bump", "_flat_bump"):
            bmp = getattr(self, name)
            if bmp is not None:
                bmp.Dispose()
                setattr(self, name, None)

    def _textured_atlas(self, s):
        """(plan, bump) with the texture; rebuilt only when a texture setting changed."""
        key = (s.material, s.pits, s.scratch, s.seed, round(s.joint_depth, 4))
        if key != self._key or self._bump is None:
            if self._bump is not None:
                self._bump.Dispose()
            self._plan = brick_texture.make_plan(
                self.pattern, s, True, self.mortar_mm, ppm=2.0, max_px=PREVIEW_MAX_PX
            )
            self._bump = brick_texture.render_bump(self._plan, s)
            self._key = key
        return self._plan, self._bump

    def _flat_atlas(self, s):
        """(plan, bump) with plain faces, for showing the colours without the texture."""
        key = (s.material, round(s.joint_depth, 4))
        if key != self._flat_key or self._flat_bump is None:
            if self._flat_bump is not None:
                self._flat_bump.Dispose()
            self._flat_plan = brick_texture.make_plan(
                self.pattern, s, False, self.mortar_mm, ppm=2.0, max_px=PREVIEW_MAX_PX
            )
            self._flat_bump = brick_texture.render_bump(self._flat_plan, s)
            self._flat_key = key
        return self._flat_plan, self._flat_bump

    def refresh(self):
        """Render the preview: new bump atlases only when a texture setting changed."""
        self.StatusText.Text = "Rendering..."
        start = time.time()
        try:
            s = self.read_settings()
            show_colour = bool(self.ShowColourCheck.IsChecked)
            show_texture = bool(self.ShowTextureCheck.IsChecked) and self.apply_texture
            plan, bump = self._textured_atlas(s) if show_texture else self._flat_atlas(s)
            colour = brick_texture.render_colour(plan, bump, s, grey=not show_colour)
            tiled = brick_texture.tile_2x2(colour)
            self.PreviewImage.Source = brick_texture.to_wpf_image(tiled)
            colour.Dispose()
            tiled.Dispose()
            self.PlaceholderText.Visibility = Visibility.Collapsed

            width_mm, height_mm = plan.size_mm  # same with or without the texture
            self.SizeText.Text = "Revit bump size: {:.2f} x {:.2f} mm".format(width_mm, height_mm)
            self.StatusText.Text = "{}x{} px per tile, {}x{} repeats, {:.2f} px/mm   ({:.2f} s)".format(
                plan.width_px, plan.height_px, plan.repeats[0], plan.repeats[1], plan.ppm, time.time() - start,
            )
        except Exception as e:
            self.StatusText.Text = "Error: {}".format(e)
            print(traceback.format_exc())
