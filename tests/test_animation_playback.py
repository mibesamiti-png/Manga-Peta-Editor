"""AN-1 animation playback: synthetic GIF, APNG and WebP, no user assets."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PIL import Image
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import app


class AnimationPlaybackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="mpe_animation_")
        self.root = Path(self.tmp.name)
        self.red = Image.new("RGBA", (32, 32), (240, 20, 20, 255))
        self.blue = Image.new("RGBA", (32, 32), (20, 30, 240, 255))
        self.gif = self.root / "two.gif"
        self.red.save(self.gif, save_all=True, append_images=[self.blue],
                      duration=[100, 300], loop=0, disposal=2)
        self.editor = app.MangaEditor()
        self.editor.autosave_timer.stop()
        self.editor.recovery_path = self.root / "recovery.mpe.json"
        self.editor.set_page_size(420, 500)

    def tearDown(self):
        self.editor.stop_animation()
        with patch.object(self.editor, "_has_unsaved_changes", return_value=False):
            self.editor.close()
        QApplication.processEvents()
        self.tmp.cleanup()

    def assert_red(self, pix):
        c = pix.toImage().pixelColor(12, 12)
        self.assertGreater(c.red(), 200)
        self.assertLess(c.blue(), 60)

    def assert_blue(self, pix):
        c = pix.toImage().pixelColor(12, 12)
        self.assertGreater(c.blue(), 200)
        self.assertLess(c.red(), 60)

    def test_three_formats_timing_loop_and_memory_limit(self):
        apng = self.root / "poster.apng"
        poster = Image.new("RGBA", (32, 32), (0, 255, 0, 255))
        poster.save(apng, format="PNG", save_all=True, default_image=True,
                    append_images=[self.red, self.blue],
                    duration=[100, 300], loop=0)
        webp = self.root / "two.webp"
        self.red.save(webp, format="WEBP", save_all=True,
                      append_images=[self.blue], duration=[100, 300],
                      loop=0, lossless=True)
        for path in (self.gif, apng, webp):
            with self.subTest(path=path.suffix):
                self.assertIn(path.suffix, app.IMAGE_EXTS)
                self.assert_red(app.load_image_pixmap(path))
                clip = app.decode_animation(path)
                self.assertIsNotNone(clip)
                self.assertEqual(clip.duration_ms, 400)
                self.assertEqual(clip.pixel_count, 2048)
                self.assertEqual([clip.frame_index(t) for t in (0, 99, 100, 399, 400)],
                                 [0, 0, 1, 1, 0])
                self.assert_red(clip.frames[0])
                self.assert_blue(clip.frames[1])
                with self.assertRaises(ValueError):
                    app.decode_animation(path, pixel_budget=100)
        png = self.root / "static.png"
        self.red.save(png)
        self.assertIsNone(app.decode_animation(png))

    def test_apng_transparency_preserved(self):
        path = self.root / "alpha.png"
        first = Image.new("RGBA", (32, 32), (200, 0, 0, 64))
        second = Image.new("RGBA", (32, 32), (0, 0, 200, 128))
        first.save(path, save_all=True, append_images=[second],
                   duration=[100, 100], loop=0, disposal=[0, 0], blend=[0, 0])
        clip = app.decode_animation(path)
        self.assertEqual(clip.frames[0].toImage().pixelColor(12, 12).alpha(), 64)
        self.assertEqual(clip.frames[1].toImage().pixelColor(12, 12).alpha(), 128)

    def test_shared_playback_panel_effect_and_no_history_mutation(self):
        item = self.editor.add_image(str(self.gif), QPointF(10, 10))
        panel = app.PanelItem(QRectF(0, 0, 180, 180), str(self.gif),
                              custom_points=[[0, 0], [180, 0], [180, 180], [0, 180]])
        panel.setPos(60, 80)
        self.editor.current_scene().addItem(panel)
        self.assertTrue(panel.add_image_simple_effect("grayscale"))
        self.editor.record_history()
        before = json.loads(json.dumps(self.editor.project_data()))
        history = self.editor.pages[0]["history_index"]
        self.assertEqual(self.editor.set_animation_time(120), 2)
        self.assert_blue(item.pixmap())
        gray = panel.image_pixmap.toImage().pixelColor(12, 12)
        self.assertLess(abs(gray.red() - gray.green()), 3)
        self.assertLess(abs(gray.red() - gray.blue()), 3)
        self.assertLess(gray.red(), 80)
        self.assertEqual(self.editor._animation_pixels, 2048)
        self.assertEqual(self.editor.project_data(), before)
        self.assertEqual(self.editor.pages[0]["history_index"], history)
        self.assertEqual(self.editor.set_animation_time(0), 2)
        self.assert_red(item.pixmap())
        self.assertGreater(panel.image_pixmap.toImage().pixelColor(12, 12).red(), gray.red())
        self.editor.stop_animation()
        self.assert_red(item.pixmap())
        self.assertEqual(self.editor._animation_pixels, 0)
        self.assertFalse(self.editor.animation_timer.isActive())

    def test_timer_and_page_switch_stop(self):
        item = self.editor.add_image(str(self.gif))
        self.assertFalse(self.editor.animation_timer.isActive())
        self.editor.animation_action.trigger()
        self.assertTrue(self.editor.animation_timer.isActive())
        # Control the shared monotonic origin; use a real Qt timer event.
        self.editor._animation_started = app.time.monotonic() - 0.15
        QTest.qWait(65)
        self.assert_blue(item.pixmap())
        self.editor.add_page()
        self.assertFalse(self.editor.animation_timer.isActive())
        self.assertEqual(self.editor._animation_pixels, 0)

    def test_save_reload_and_split_keep_animation_source(self):
        panel = app.PanelItem(QRectF(0, 0, 240, 180), str(self.gif))
        self.editor.current_scene().addItem(panel)
        panel.setSelected(True)
        self.editor.record_history()
        self.editor.panel_split_gap_spin.setValue(0)
        self.editor.split_selected_panel_n("vertical", count=2)
        self.assertEqual(self.editor.set_animation_time(120), 2)
        self.editor.stop_animation()
        target = self.root / "animation.mpe.json"
        self.assertTrue(self.editor._save_project_to(target))
        data = json.loads(target.read_text(encoding="utf-8"))
        self.editor.load_project_data(data, project_path=str(target))
        panels = [p for p in self.editor.current_scene().items()
                  if isinstance(p, app.PanelItem)]
        self.assertEqual(len(panels), 2)
        for p in panels:
            self.assertTrue(Path(p.image_path).is_file())
            self.assertEqual(Path(p.image_path).suffix, ".gif")
        self.assertEqual(self.editor.set_animation_time(120), 2)
        for p in panels:
            self.assert_blue(p.image_pixmap)

    def test_static_png_export_uses_first_frame(self):
        item = self.editor.add_image(str(self.gif), QPointF(100, 100))
        self.editor.set_animation_time(120)
        self.assert_blue(item.pixmap())
        target = self.root / "still.png"
        with patch.object(app.QFileDialog, "getSaveFileName",
                          return_value=(str(target), "PNG")):
            self.editor.export_current_png()
        with Image.open(target) as img:
            r, g, b = img.convert("RGB").getpixel((112, 112))
            self.assertGreater(r, 200)
            self.assertLess(b, 60)
        self.assertFalse(self.editor.animation_timer.isActive())


if __name__ == "__main__":
    unittest.main()
