"""ALC-1: frame sources share animation sampling, not storage format."""
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PIL import Image
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtWidgets import QApplication

import app


class FrameSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="mpe_alc1_")
        self.root = Path(self.tmp.name)
        self.red = self.root / "frame2.png"
        self.blue = self.root / "frame10.png"
        Image.new("RGBA", (32, 32), (240, 20, 20, 128)).save(self.red)
        Image.new("RGBA", (32, 32), (20, 30, 240, 255)).save(self.blue)
        self.sheet = self.root / "sheet.png"
        sheet = Image.new("RGBA", (64, 32))
        sheet.paste(Image.open(self.red), (0, 0))
        sheet.paste(Image.open(self.blue), (32, 0))
        sheet.save(self.sheet)
        self.editor = app.MangaEditor()
        self.editor.autosave_timer.stop()
        self.editor.recovery_path = self.root / "recovery.json"
        self.editor.set_page_size(420, 500)

    def tearDown(self):
        self.editor.stop_animation()
        with patch.object(self.editor, "_has_unsaved_changes", return_value=False):
            self.editor.close()
        QApplication.processEvents()
        self.tmp.cleanup()

    def sequence(self):
        return app.create_frame_package(self.root / "sequence.mpeanim",
                                        [self.red, self.red, self.blue], [70, 30, 200])

    def sprite(self):
        return app.create_frame_package(self.root / "sheet.mpeanim",
                                        [self.sheet], [50, 100, 150],
                                        grid=(1, 2), order=[1, 0, 1])

    def test_sequence_deduplication_variable_holds_and_lazy_decode(self):
        self.assertEqual(app.natural_frame_order([self.blue, self.red]), [self.red, self.blue])
        self.assertEqual(sum(app.frame_durations_for_fps(12, 12)), 1000)
        path = self.sequence()
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            self.assertEqual(len(names), 3)
            meta = json.loads(archive.read("manifest.json"))
            self.assertEqual(meta["frames"][0]["entry"], meta["frames"][1]["entry"])
            self.assertEqual(archive.read(meta["frames"][0]["entry"]), self.red.read_bytes())
        clip = app.decode_animation(path)
        self.assertEqual(clip.decode_count, 0)
        self.assertEqual(clip.pixel_count, 2048)
        self.assertEqual([clip.frame_index(t) for t in (0, 69, 70, 99, 100, 299, 300)],
                         [0, 0, 1, 1, 2, 2, 0])
        first = clip.frame_at(0)
        self.assertEqual(first.toImage().pixelColor(10, 10).alpha(), 128)
        self.assertIs(first, clip.frame_at(1))
        self.assertEqual(clip.decode_count, 1)
        self.assertEqual(clip.frame_at(2).toImage().pixelColor(10, 10).blue(), 240)
        self.assertEqual(clip.decode_count, 2)
        self.assertEqual(len(clip.cache), 2)
        with self.assertRaises(ValueError):
            app.decode_animation(path, pixel_budget=1024)
        with self.assertRaises(FileExistsError):
            app.create_frame_package(path, [self.blue], [100])
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(len(archive.namelist()), 3)

    def test_sheet_order_alpha_and_single_decode(self):
        path = self.sprite()
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(len(archive.namelist()), 2)
        clip = app.decode_animation(path)
        self.assertEqual(clip.decode_count, 0)
        self.assertEqual(clip.pixel_count, 4096)
        self.assertEqual(clip.frame_at(0).toImage().pixelColor(10, 10).blue(), 240)
        self.assertEqual(clip.frame_at(1).toImage().pixelColor(10, 10).alpha(), 128)
        self.assertIs(clip.frame_at(0), clip.frame_at(2))
        self.assertEqual(clip.decode_count, 1)
        self.assertEqual(len(clip.cache), 2)
        bad = self.root / "bad.mpeanim"
        with self.assertRaises(ValueError):
            app.create_frame_package(bad, [self.sheet], [100], grid=(1, 3))
        self.assertFalse(bad.exists())

    def test_lazy_cache_evicts_and_does_not_decode_unused_frames(self):
        paths = []
        for index in range(5):
            path = self.root / f"unique{index}.png"
            Image.new("RGBA", (32,32), (index*45, 20, 30, 255)).save(path)
            paths.append(path)
        source = app.create_frame_package(self.root / "five.mpeanim", paths, [100]*5)
        clip = app.decode_animation(source)
        self.assertEqual(clip.decode_count, 0)
        for index in (0, 1, 1, 2):
            clip.frame_at(index)
        self.assertEqual(clip.decode_count, 3)
        self.assertEqual(len(clip.cache), 2)
        self.assertNotIn(clip.frame_key(0), clip.cache)
        clip.frame_at(0)
        self.assertEqual(clip.decode_count, 4)
        self.assertEqual(clip.cache_hits, 1)

    def test_package_and_gif_share_clock_save_reload_and_render(self):
        sequence, sprite = self.sequence(), self.sprite()
        gif = self.root / "base.gif"
        Image.new("RGB", (32,32), (255,255,255)).save(
            gif, save_all=True, append_images=[Image.new("RGB",(32,32),(0,255,0))],
            duration=[200,100], loop=0)
        item = self.editor.add_image(str(sequence), QPointF(10, 10))
        panel = app.PanelItem(QRectF(0,0,180,180), str(gif),
                              custom_points=[[0,0],[180,0],[180,180],[90,90],[0,180]])
        panel.setPos(100,100)
        self.editor.current_scene().addItem(panel)
        self.assertTrue(panel.add_panel_overlay(str(sprite)))
        self.editor.record_history()
        before = json.loads(json.dumps(self.editor.project_data()))
        history = self.editor.pages[0]["history_index"]
        self.assertEqual(self.editor.set_animation_time(120), 2)
        self.assertEqual(item.pixmap().toImage().pixelColor(10,10).blue(), 240)
        rendered = self.editor.render_scene_to_image(self.editor.current_scene())
        inside = rendered.pixelColor(130,130)
        self.assertGreater(inside.red(), inside.blue()+70)
        self.assertEqual(rendered.pixelColor(190,260).getRgb(), (255,255,255,255))
        self.assertEqual(self.editor.project_data(), before)
        self.assertEqual(self.editor.pages[0]["history_index"], history)
        self.editor.stop_animation()
        self.assertEqual(self.editor._animation_pixels, 0)
        target = self.root / "portable.mpe.json"
        self.assertTrue(self.editor._save_project_to(target))
        data = json.loads(target.read_text(encoding="utf-8"))
        sequence.unlink()
        sprite.unlink()
        self.editor.load_project_data(data, project_path=str(target))
        self.assertEqual(self.editor.set_animation_time(120), 2)
        restored = next(i for i in self.editor.current_scene().items()
                        if isinstance(i, app.ImageItem))
        self.assertEqual(restored.pixmap().toImage().pixelColor(10,10).blue(), 240)
        output = self.root / "sequence.zip"
        self.assertEqual(self.editor.export_animation_file(output, "zip", 300, 10, 100), 3)
        with zipfile.ZipFile(output) as archive:
            with Image.open(io.BytesIO(archive.read("frame_00001.png"))) as frame:
                self.assertGreater(frame.convert("RGB").getpixel((20,20))[2], 200)
        self.assertEqual(self.editor._animation_pixels, 0)

    def test_import_dialog_registers_naturally_ordered_pngs(self):
        with patch.object(app, "APP_DIR", self.root), patch.object(app, "EFFECT_DIR", self.root / "Effect"):
            with patch.object(app.QInputDialog, "getItem", return_value=("連番PNG", True)), \
                 patch.object(app.QFileDialog, "getOpenFileNames",
                              return_value=([str(self.blue),str(self.red)],"PNG")), \
                 patch.object(app.QInputDialog,"getInt",return_value=(12,True)):
                self.editor.frame_source_import_button.click()
            self.assertEqual(self.editor.effect_category_combo.currentText(), "Animation Sources")
            selected = self.editor.effect_asset_list.currentItem()
            self.assertIsNotNone(selected)
            path = Path(selected.data(app.Qt.UserRole))
            self.assertEqual(path.suffix, ".mpeanim")
            clip = app.decode_animation(path)
            self.assertGreater(clip.frame_at(0).toImage().pixelColor(10,10).red(), 230)
            self.assertEqual(clip.frame_at(1).toImage().pixelColor(10,10).blue(), 240)

    def test_detailed_sequence_import_reorders_holds_and_cancel_is_clean(self):
        def edit(dialog):
            self.assertEqual(dialog.frame_list.count(), 2)
            dialog.hold_spin.setValue(70)
            dialog.down_button.click()
            self.assertEqual(dialog.frame_list.currentRow(), 1)
            self.assertEqual(dialog.hold_spin.value(), 70)
            dialog.frame_list.setCurrentRow(0)
            dialog.hold_spin.setValue(210)
            dialog.buttons.button(app.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(app, "APP_DIR", self.root), \
             patch.object(app, "EFFECT_DIR", self.root / "Effect"), \
             patch.object(app.QInputDialog, "getItem", return_value=("連番PNG", True)), \
             patch.object(app.QFileDialog, "getOpenFileNames",
                          return_value=([str(self.blue), str(self.red)], "PNG")), \
             patch.object(app.QInputDialog, "getInt", return_value=(12, True)), \
             patch.object(app.QMessageBox, "warning", side_effect=AssertionError("unexpected warning")):
            with patch.object(app.FrameOrderDialog, "exec", lambda dialog: app.QDialog.Rejected):
                self.editor.frame_source_detail_button.click()
            self.assertFalse((self.root / "Effect" / "Animation Sources").exists())
            with patch.object(app.FrameOrderDialog, "exec", edit):
                self.editor.frame_source_detail_button.click()
            selected = self.editor.effect_asset_list.currentItem()
            self.assertIsNotNone(selected)
            clip = app.decode_animation(selected.data(app.Qt.UserRole))
            self.assertEqual(clip.ends, [210, 280])
            self.assertEqual(clip.frame_at(0).toImage().pixelColor(10, 10).blue(), 240)
            self.assertEqual(clip.frame_at(1).toImage().pixelColor(10, 10).alpha(), 128)
            self.assertEqual(clip.frame_index(209), 0)
            self.assertEqual(clip.frame_index(210), 1)

    def test_detailed_sheet_import_selects_cells_and_keeps_original_png(self):
        def edit(dialog):
            dialog.cell_spin.setValue(2)
            dialog.hold_spin.setValue(100)
            dialog.frame_list.setCurrentRow(1)
            dialog.cell_spin.setValue(1)
            dialog.hold_spin.setValue(150)
            dialog.buttons.button(app.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(app, "APP_DIR", self.root), \
             patch.object(app, "EFFECT_DIR", self.root / "Effect"), \
             patch.object(app.QInputDialog, "getItem", return_value=("スプライトシート", True)), \
             patch.object(app.QFileDialog, "getOpenFileName", return_value=(str(self.sheet), "PNG")), \
             patch.object(app.QInputDialog, "getInt", side_effect=[(1, True), (2, True), (2, True), (12, True)]), \
             patch.object(app.FrameOrderDialog, "exec", edit), \
             patch.object(app.QMessageBox, "warning", side_effect=AssertionError("unexpected warning")):
            self.editor.frame_source_detail_button.click()
        selected = self.editor.effect_asset_list.currentItem()
        self.assertIsNotNone(selected)
        path = selected.data(app.Qt.UserRole)
        clip = app.decode_animation(path)
        self.assertEqual(clip.ends, [100, 250])
        self.assertEqual(clip.frame_at(0).toImage().pixelColor(10, 10).blue(), 240)
        self.assertEqual(clip.frame_at(1).toImage().pixelColor(10, 10).alpha(), 128)
        self.assertEqual(clip.decode_count, 1)
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(len(archive.namelist()), 2)
            self.assertEqual(archive.read(clip.records[0]["entry"]), self.sheet.read_bytes())

    def test_multiple_sources_measure_reserved_pixels_and_update_cost(self):
        sequence, sprite = self.sequence(), self.sprite()
        for i in range(4):
            self.editor.add_image(str(sequence if i%2==0 else sprite), QPointF(i*40, 100))
        self.editor.set_animation_time(0)
        start = time.perf_counter()
        for i in range(120):
            self.assertEqual(self.editor.set_animation_time(i*1000//30), 4)
        elapsed_ms = (time.perf_counter()-start)*1000
        self.assertEqual(self.editor._animation_pixels, 6144)
        clips = list(self.editor._animation_clips.values())
        self.assertEqual(sum(c.decode_count for c in clips), 3)
        print("ALC1_MEASURE", json.dumps({
            "items":4,"sources":2,"samples":120,
            "elapsed_ms":round(elapsed_ms,3),
            "reserved_source_rgba_bytes":self.editor._animation_pixels*4,
            "png_decodes":sum(c.decode_count for c in clips),
            "cache_hits":sum(c.cache_hits for c in clips),
            "scope":"small synthetic 32px sources; sampling only, not end-to-end FPS or RSS"
        }), flush=True)
        self.editor.stop_animation()
        self.assertEqual(self.editor._animation_pixels, 0)


if __name__ == "__main__":
    unittest.main()
