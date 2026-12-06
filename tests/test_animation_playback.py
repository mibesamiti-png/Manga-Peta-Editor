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
        # Wait for a real Qt timeout, not a guessed wall-clock delay.
        # Freeze the source time so a slow runner cannot wrap into frame zero.
        ticks = []
        self.editor.animation_timer.timeout.connect(lambda: ticks.append(True))
        self.editor._animation_started = 100.0
        with patch.object(app.time, "monotonic", return_value=100.25):
            for _ in range(50):
                QTest.qWait(20)
                if ticks:
                    break
        self.assertTrue(ticks, "active Qt timer did not emit within 1 second")
        self.assertEqual(self.editor._animation_position_ms, 250)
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


    def make_overlay(self, name="overlay.apng"):
        # Optional poster is NOT part of the animated overlay.
        poster = Image.new("RGBA", (32, 32), (255, 255, 0, 255))
        first = Image.new("RGBA", (32, 32), (240, 20, 20, 128))
        second = Image.new("RGBA", (32, 32), (20, 30, 240, 128))
        path = self.root / name
        poster.save(path, format="PNG", save_all=True, default_image=True,
                    append_images=[first, second], duration=[50, 150],
                    loop=0, disposal=[0, 0], blend=[0, 0])
        return path

    def test_animated_effect_on_static_image_and_concave_panel(self):
        white = self.root / "white.png"
        Image.new("RGBA", (32, 32), "white").save(white)
        overlay = self.make_overlay()
        item = self.editor.add_image(str(white), QPointF(10, 10))
        self.assertTrue(item.add_overlay_effect(str(overlay)))
        panel = app.PanelItem(QRectF(0, 0, 180, 180), str(white),
                              custom_points=[[0, 0], [180, 0], [180, 180],
                                             [90, 90], [0, 180]])
        panel.setPos(60, 80)
        self.editor.current_scene().addItem(panel)
        self.assertTrue(panel.add_panel_overlay(str(overlay)))
        self.editor.record_history()
        before = json.loads(json.dumps(self.editor.project_data()))
        history = self.editor.pages[0]["history_index"]
        # The APNG poster is yellow; the first animation frame is red.
        first = item.pixmap().toImage().pixelColor(12, 12)
        self.assertGreater(first.red(), first.blue() + 70)
        self.assertEqual(self.editor.set_animation_time(80), 2)
        second = item.pixmap().toImage().pixelColor(12, 12)
        self.assertGreater(second.blue(), second.red() + 70)
        self.assertTrue(125 <= second.red() <= 145)
        self.assertEqual(self.editor._animation_pixels, 2048)
        rendered = self.editor.render_scene_to_image(self.editor.current_scene())
        inside = rendered.pixelColor(100, 110)
        outside = rendered.pixelColor(150, 240)
        self.assertGreater(inside.blue(), inside.red() + 70)
        self.assertEqual(outside.getRgb(), (255, 255, 255, 255))
        self.assertEqual(self.editor.project_data(), before)
        self.assertEqual(self.editor.pages[0]["history_index"], history)
        self.editor.stop_animation()
        self.assertEqual(item.pixmap().toImage().pixelColor(12, 12), first)
        self.assertEqual(panel._animation_overlay_frames, {})
        self.assertEqual(self.editor._animation_pixels, 0)

    def test_mixed_base_overlay_clocks_and_static_overlay(self):
        item = self.editor.add_image(str(self.gif))
        overlay = self.make_overlay()
        static = self.root / "transparent.png"
        Image.new("RGBA", (32, 32), (0, 0, 0, 0)).save(static)
        self.assertTrue(item.add_overlay_effect(str(static)))
        self.assertTrue(item.add_overlay_effect(str(overlay)))
        # Different clip durations must be sampled independently at the
        # same timeline time: 240ms => blue base + red overlay.
        self.assertEqual(self.editor.set_animation_time(240), 1)
        self.assertEqual(item._animation_frame_key[1], 1)
        self.assertEqual(item._animation_overlay_keys[0][1], 0)
        mixed = item.pixmap().toImage().pixelColor(12, 12)
        self.assertTrue(120 <= mixed.red() <= 140)
        self.assertTrue(120 <= mixed.blue() <= 140)
        self.assertEqual(self.editor._animation_pixels, 4096)
        item.restore_original()
        self.assertEqual(self.editor.set_animation_time(240), 1)
        self.assert_blue(item.pixmap())
        self.assertFalse(item._animation_overlay_frames)

    def test_animated_effect_browser_save_reload_and_undo(self):
        effect_dir = self.root / "Effect"
        effect_dir.mkdir()
        overlay = self.make_overlay("Effect/animated.apng")
        white = self.root / "white.png"
        Image.new("RGBA", (32, 32), "white").save(white)
        with patch.object(app, "APP_DIR", self.root), patch.object(app, "EFFECT_DIR", effect_dir):
            item = self.editor.add_image(str(white))
            self.editor.refresh_effect_asset_browser()
            self.assertEqual(self.editor.effect_asset_list.count(), 1)
            self.editor.effect_asset_list.setCurrentRow(0)
            self.editor.apply_selected_effect_asset()
            self.assertEqual(len(item.effects), 1)
            self.assertEqual(item.effects[0]["path"], "Effect/animated.apng")
            self.editor.animation_action.trigger()
            self.assertTrue(self.editor.animation_timer.isActive())
            self.editor.set_animation_time(80)
            self.editor.effect_undo()
            self.assertEqual(len(item.effects), 0)
            self.editor._animation_tick()
            self.assertFalse(self.editor.animation_timer.isActive())
            self.editor.effect_redo()
            self.assertEqual(len(item.effects), 1)
            target = self.root / "movie.mpe.json"
            self.editor.set_animation_time(80)
            self.assertTrue(self.editor._save_project_to(target))
            self.assertEqual(self.editor._animation_pixels, 0)
            self.assertFalse(self.editor.animation_timer.isActive())
            data = json.loads(target.read_text(encoding="utf-8"))
            original_bytes = overlay.read_bytes()
            overlay.unlink()
            self.editor.load_project_data(data, project_path=str(target))
            restored = next(i for i in self.editor.current_scene().items()
                            if isinstance(i, app.ImageItem))
            path = Path(restored.effects[0]["path"])
            self.assertEqual(path.read_bytes(), original_bytes)
            self.assertEqual(self.editor.set_animation_time(80), 1)
            color = restored.pixmap().toImage().pixelColor(12, 12)
            self.assertGreater(color.blue(), color.red() + 70)

    def test_overlay_alpha_in_free_and_rotated_fit_modes(self):
        overlay = self.make_overlay()
        clip = app.decode_animation(overlay)
        base = Image.new("RGBA", (32, 32), "white")
        for settings in ({"mode": "free", "opacity": 0.5},
                         {"mode": "fit", "rotation": 90, "opacity": 0.5}):
            with self.subTest(settings=settings):
                result = app.composite_effect_overlay(base, str(overlay), settings,
                                                      clip.frames[1])
                r, g, b, a = result.getpixel((16, 16))
                # 128 alpha * 0.5 opacity must be applied exactly once.
                self.assertTrue(193 <= r <= 201)
                self.assertTrue(195 <= g <= 205)
                self.assertGreater(b, 245)
                self.assertEqual(a, 255)


    def test_timeline_seek_pause_resume_stop_preserves_document(self):
        item = self.editor.add_image(str(self.gif), QPointF(20, 20))
        self.editor._mark_saved_content()
        before = json.loads(json.dumps(self.editor.project_data()))
        history = self.editor.pages[0]["history_index"]
        self.editor.show()
        QTest.qWait(20)
        self.editor.animation_duration_spin.setValue(1.0)
        slider = self.editor.animation_slider
        slider.setValue(150)
        self.assertFalse(self.editor.animation_timer.isActive())
        self.assertEqual(self.editor._animation_position_ms, 150)
        self.assert_blue(item.pixmap())
        self.assertEqual(self.editor.animation_time_label.text(), "0.150 / 1.000 秒")
        QTest.mouseClick(self.editor.animation_play_button, app.Qt.LeftButton)
        self.assertTrue(self.editor.animation_timer.isActive())
        self.assertEqual(self.editor.animation_play_button.text(), "一時停止")
        # Advance the clock deterministically, rather than relying on scheduler speed.
        self.editor._animation_started = 100.0
        with patch.object(app.time, "monotonic", return_value=100.25):
            self.editor._animation_tick()
            QTest.mouseClick(self.editor.animation_play_button, app.Qt.LeftButton)
        self.assertFalse(self.editor.animation_timer.isActive())
        paused = slider.value()
        self.assertEqual(paused, 250)
        QTest.qWait(40)
        self.assertEqual(slider.value(), paused)
        self.assert_blue(item.pixmap())
        QTest.mouseClick(self.editor.animation_play_button, app.Qt.LeftButton)
        self.assertTrue(self.editor.animation_timer.isActive())
        self.assertAlmostEqual((app.time.monotonic() - self.editor._animation_started) * 1000,
                               paused, delta=100)
        slider.setValue(30)
        self.assertFalse(self.editor.animation_timer.isActive())
        self.assert_red(item.pixmap())
        QTest.mouseClick(self.editor.animation_stop_button, app.Qt.LeftButton)
        self.assertEqual(slider.value(), 0)
        self.assertEqual(self.editor._animation_pixels, 0)
        self.assertFalse(self.editor._animation_preview_active)
        self.assertEqual(self.editor.project_data(), before)
        self.assertEqual(self.editor.pages[0]["history_index"], history)
        self.assertFalse(self.editor._has_unsaved_changes())

    def test_timeline_range_wrap_and_end_seek(self):
        item = self.editor.add_image(str(self.gif))
        self.editor.animation_duration_spin.setValue(0.5)
        self.editor.seek_animation(500)
        self.assertEqual(self.editor.animation_slider.maximum(), 500)
        self.assertEqual(self.editor.animation_slider.value(), 500)
        self.assert_blue(item.pixmap())
        self.editor.toggle_animation()
        self.assertEqual(self.editor.animation_slider.value(), 0)
        self.assert_red(item.pixmap())
        # Use binary-exact clock values to avoid float truncation at a
        # millisecond boundary. 750 ms wraps to 250 ms in a 500 ms range.
        self.editor._animation_started = 100.0
        with patch.object(app.time, "monotonic", return_value=100.75):
            self.editor._animation_tick()
        self.assertEqual(self.editor.animation_slider.value(), 250)
        self.editor._animation_started = app.time.monotonic() - 0.25
        self.assert_blue(item.pixmap())
        self.editor.animation_duration_spin.setValue(0.1)
        self.assertFalse(self.editor.animation_timer.isActive())
        self.assertEqual(self.editor.animation_slider.maximum(), 100)
        self.assertEqual(self.editor.animation_slider.value(), 100)
        self.assert_blue(item.pixmap())
        self.editor.stop_animation()
        self.assert_red(item.pixmap())

    def test_timeline_page_switch_and_history_reset_preview(self):
        item = self.editor.add_image(str(self.gif))
        self.editor.seek_animation(150)
        self.assert_blue(item.pixmap())
        self.editor.add_page()
        self.assertEqual(self.editor.animation_slider.value(), 0)
        self.assertFalse(self.editor._animation_preview_active)
        self.assertEqual(self.editor._animation_pixels, 0)
        self.editor.seek_animation(150)
        self.assertEqual(self.editor.animation_slider.value(), 0)
        self.assertFalse(self.editor.animation_timer.isActive())
        self.editor.page_list.setCurrentRow(0)
        restored = next(i for i in self.editor.current_scene().items()
                        if isinstance(i, app.ImageItem))
        self.assert_red(restored.pixmap())
        self.editor.seek_animation(150)
        self.assert_blue(restored.pixmap())
        self.editor.undo()
        self.assertEqual(self.editor.animation_slider.value(), 0)
        self.assertEqual(self.editor._animation_pixels, 0)
        self.assertFalse(self.editor._animation_preview_active)
        self.editor.redo()
        restored = next(i for i in self.editor.current_scene().items()
                        if isinstance(i, app.ImageItem))
        self.assert_red(restored.pixmap())
        self.editor.seek_animation(150)
        self.editor.delete_page()
        self.assertFalse(self.editor.animation_timer.isActive())
        self.assertEqual(self.editor.animation_slider.value(), 0)
        self.assertEqual(self.editor._animation_pixels, 0)

    def test_timeline_small_window_controls_reachable(self):
        self.editor.show()
        # Finish the queued startup fit before testing a requested size.
        QTest.qWait(30)
        self.editor.resize(900, 560)
        QApplication.processEvents()
        self.assertEqual((self.editor.width(), self.editor.height()), (900, 560))
        self.assertGreater(self.editor.view.viewport().height(), 100)
        for control in (self.editor.animation_play_button,
                        self.editor.animation_stop_button,
                        self.editor.animation_slider,
                        self.editor.animation_duration_spin,
                        self.editor.animation_time_label,
                        self.editor.title_edit):
            self.assertTrue(control.visibleRegion().contains(control.rect().center()),
                            "clipped: " + str(control))
        self.editor.add_image(str(self.gif))
        self.editor.animation_slider.setFocus()
        self.editor.animation_slider.setValue(100)
        QTest.keyClick(self.editor.animation_slider, app.Qt.Key_Right)
        self.assertEqual(self.editor.animation_slider.value(), 110)
        self.assertFalse(self.editor.animation_timer.isActive())


    def test_export_schedule_exact_duration_and_gif_time_units(self):
        schedule = app.animation_export_schedule(250, 10)
        self.assertEqual(schedule, [(0, 100), (100, 100), (200, 50)])
        gif = app.animation_export_schedule(1000, 24, gif=True)
        self.assertEqual(len(gif), 24)
        self.assertEqual(sum(delay for _, delay in gif), 1000)
        self.assertTrue(all(t % 10 == delay % 10 == 0 for t, delay in gif))
        with self.assertRaises(ValueError):
            app.animation_export_schedule(600000, 60)

    def test_export_animated_formats_and_static_output_compatibility(self):
        item = self.editor.add_image(str(self.gif), QPointF(100, 100))
        self.editor.record_history()
        self.editor._mark_saved_content()
        before = json.loads(json.dumps(self.editor.project_data()))
        history = self.editor.pages[0]["history_index"]
        for kind, expected_format in (("gif", "GIF"), ("apng", "PNG"), ("webp", "WEBP")):
            with self.subTest(kind=kind):
                self.editor.seek_animation(150)
                self.assert_blue(item.pixmap())
                target = self.root / ("result." + kind)
                self.assertEqual(self.editor.export_animation_file(target, kind, 200, 10, 50), 2)
                with Image.open(target) as movie:
                    self.assertEqual(movie.format, expected_format)
                    self.assertEqual(movie.size, (210, 250))
                    self.assertEqual(movie.n_frames, 2)
                    movie.seek(0)
                    first = movie.convert("RGB").getpixel((56, 56))
                    movie.seek(1)
                    second = movie.convert("RGB").getpixel((56, 56))
                    self.assertGreater(first[0], 200)
                    self.assertLess(first[2], 60)
                    self.assertGreater(second[2], 200)
                    self.assertLess(second[0], 60)
                self.assert_red(item.pixmap())
                self.assertEqual(self.editor._animation_pixels, 0)
                self.assertEqual(self.editor.animation_slider.value(), 0)
                self.assertFalse(self.editor.animation_timer.isActive())
                self.assertEqual(self.editor.project_data(), before)
                self.assertEqual(self.editor.pages[0]["history_index"], history)
                self.assertFalse(self.editor._has_unsaved_changes())
                self.assertTrue(item.isSelected())

    def test_export_png_sequence_manifest_and_effect_composition(self):
        import zipfile
        import io
        white = self.root / "white.png"
        Image.new("RGBA", (32, 32), "white").save(white)
        panel = app.PanelItem(QRectF(0, 0, 180, 180), str(white),
                              custom_points=[[0, 0], [180, 0], [180, 180],
                                             [90, 90], [0, 180]])
        panel.setPos(60, 80)
        self.editor.current_scene().addItem(panel)
        self.assertTrue(panel.add_panel_overlay(str(self.make_overlay())))
        self.editor.record_history()
        target = self.root / "sequence.zip"
        self.assertEqual(self.editor.export_animation_file(target, "zip", 250, 10, 100), 3)
        with zipfile.ZipFile(target) as archive:
            meta = json.loads(archive.read("manifest.json"))
            self.assertEqual(meta["duration_ms"], 250)
            self.assertEqual((meta["width"], meta["height"]), (420, 500))
            self.assertEqual([f["time_ms"] for f in meta["frames"]], [0, 100, 200])
            self.assertEqual([f["duration_ms"] for f in meta["frames"]], [100, 100, 50])
            colors = []
            for f in meta["frames"]:
                with Image.open(io.BytesIO(archive.read(f["file"]))) as frame:
                    self.assertEqual(frame.size, (420, 500))
                    pixels = frame.convert("RGB")
                    self.assertEqual(pixels.getpixel((150, 240)), (255, 255, 255))
                    colors.append(pixels.getpixel((100, 110)))
            self.assertGreater(colors[0][0], colors[0][2] + 70)
            self.assertGreater(colors[1][2], colors[1][0] + 70)
            self.assertEqual(colors[0], colors[2])

    def test_export_failure_cancel_budget_and_missing_encoder_preserve_destination(self):
        item = self.editor.add_image(str(self.gif))
        original = self.gif.read_bytes()
        with self.assertRaisesRegex(ValueError, "画像素材"):
            self.editor.export_animation_file(self.gif, "gif", 200, 10, 50)
        self.assertEqual(self.gif.read_bytes(), original)
        target = self.root / "protected.gif"
        target.write_bytes(b"original destination")
        with self.assertRaises(InterruptedError):
            self.editor.export_animation_file(target, "gif", 300, 10, 50,
                                              lambda index, total: index < 1)
        self.assertEqual(target.read_bytes(), b"original destination")
        self.assert_red(item.pixmap())
        self.assertEqual(self.editor._animation_pixels, 0)
        with patch.object(app, "EXPORT_ANIMATION_PIXELS", 1):
            with self.assertRaises(ValueError):
                self.editor.export_animation_file(target, "gif", 200, 10, 50)
        self.assertEqual(target.read_bytes(), b"original destination")
        with patch.object(app.shutil, "which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "FFmpeg"):
                self.editor.export_animation_file(target, "mp4", 200, 10, 50)
        self.assertEqual(target.read_bytes(), b"original destination")
        with patch.object(app, "ANIMATION_PIXEL_BUDGET", 1):
            with self.assertRaisesRegex(ValueError, "素材"):
                self.editor.export_animation_file(target, "gif", 200, 10, 50)
        self.assertEqual(target.read_bytes(), b"original destination")
        self.assertEqual(list(self.root.glob(".mpe_export_*")), [])

    def test_export_real_mp4_when_ffmpeg_is_available(self):
        import shutil
        import subprocess
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            if os.environ.get("MPE_REQUIRE_FFMPEG") == "1":
                self.fail("CI must provision FFmpeg for real MP4 acceptance")
            self.skipTest("FFmpeg not installed on this runner")
        self.editor.add_image(str(self.gif), QPointF(100, 100))
        target = self.root / "result.mp4"
        self.assertEqual(self.editor.export_animation_file(target, "mp4", 200, 10, 50), 2)
        decoded = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error",
                                  "-i", str(target), "-f", "rawvideo",
                                  "-pix_fmt", "rgb24", "-"],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 timeout=30, check=True)
        size = 210 * 250 * 3
        self.assertEqual(len(decoded.stdout), size * 2)
        offset = (56 * 210 + 56) * 3
        first = decoded.stdout[offset:offset+3]
        second = decoded.stdout[size+offset:size+offset+3]
        self.assertGreater(first[0], 180)
        self.assertLess(first[2], 80)
        self.assertGreater(second[2], 180)
        self.assertLess(second[0], 80)


    def test_builtin_presets_are_animated_transparent_and_reusable(self):
        folder = self.root / "Effect"
        for kind in app.ANIMATED_EFFECT_PRESETS:
            with self.subTest(kind=kind):
                path = app.generate_animated_effect_preset(kind, folder)
                before = path.read_bytes()
                self.assertEqual(app.generate_animated_effect_preset(kind, folder), path)
                self.assertEqual(path.read_bytes(), before)
                clip = app.decode_animation(path)
                self.assertGreaterEqual(len(clip.frames), 2)
                self.assertEqual(clip.duration_ms, 1800 if kind == "blink" else 1200)
                self.assertTrue(all(p.toImage().pixelColor(127, 127).alpha() == 0
                                    for p in clip.frames) if kind != "noise" else True)
                with Image.open(path) as image:
                    self.assertEqual(image.size, (128, 128))
                    hashes = set()
                    transparent = False
                    for index in range(image.n_frames):
                        image.seek(index)
                        frame = image.convert("RGBA")
                        hashes.add(frame.tobytes())
                        transparent |= frame.getchannel("A").getextrema()[0] == 0
                    self.assertGreaterEqual(len(hashes), 2)
                    self.assertTrue(transparent)
        with self.assertRaises(ValueError):
            app.generate_animated_effect_preset("../bad", folder)
        path = app.generate_animated_effect_preset("rec", folder)
        path.write_bytes(b"user material")
        other = app.generate_animated_effect_preset("rec", folder)
        self.assertNotEqual(other, path)
        self.assertEqual(path.read_bytes(), b"user material")
        self.assertIsNotNone(app.decode_animation(other))

    def test_preset_rec_and_blink_timing(self):
        folder = self.root / "Effect"
        rec = app.decode_animation(app.generate_animated_effect_preset("rec", folder))
        on = rec.frames[rec.frame_index(0)].toImage()
        off = rec.frames[rec.frame_index(650)].toImage()
        self.assertGreater(on.pixelColor(15, 15).alpha(), 200)
        self.assertEqual(off.pixelColor(15, 15).alpha(), 0)
        self.assertEqual(on.pixelColor(31, 15), off.pixelColor(31, 15))
        blink = app.decode_animation(app.generate_animated_effect_preset("blink", folder))
        self.assertEqual(blink.frames[blink.frame_index(0)].toImage().pixelColor(64, 64).alpha(), 0)
        self.assertGreater(blink.frames[blink.frame_index(1350)].toImage().pixelColor(64, 64).alpha(), 240)
        self.assertEqual(blink.frames[blink.frame_index(1799)].toImage().pixelColor(64, 64).alpha(), 0)

    def test_preset_browser_to_portable_project_and_export(self):
        folder = self.root / "Effect"
        white = self.root / "white.png"
        Image.new("RGBA", (128, 128), "white").save(white)
        with patch.object(app, "APP_DIR", self.root), patch.object(app, "EFFECT_DIR", folder):
            item = self.editor.add_image(str(white), QPointF(100, 100))
            with patch.object(app.QInputDialog, "getItem",
                              return_value=(app.ANIMATED_EFFECT_PRESETS["rec"], True)):
                self.editor.animated_preset_button.click()
            self.assertEqual(self.editor.effect_category_combo.currentText(), "Animated Presets")
            selected = self.editor.effect_asset_list.currentItem()
            self.assertIsNotNone(selected)
            source = Path(selected.data(app.Qt.UserRole))
            self.assertTrue(source.is_file())
            self.editor.apply_selected_effect_asset()
            self.assertEqual(len(item.effects), 1)
            self.editor.seek_animation(650)
            self.assertEqual(item.pixmap().toImage().pixelColor(15, 15).getRgb(),
                             (255, 255, 255, 255))
            self.editor.seek_animation(0)
            c = item.pixmap().toImage().pixelColor(15, 15)
            self.assertGreater(c.red(), c.green() + 100)
            self.editor.effect_undo()
            self.assertFalse(item.effects)
            self.editor.effect_redo()
            self.assertEqual(len(item.effects), 1)
            target = self.root / "presets.mpe.json"
            self.assertTrue(self.editor._save_project_to(target))
            data = json.loads(target.read_text(encoding="utf-8"))
            source.unlink()
            self.editor.load_project_data(data, project_path=str(target))
            restored = next(i for i in self.editor.current_scene().items()
                            if isinstance(i, app.ImageItem))
            self.assertTrue(Path(restored.effects[0]["path"]).is_file())
            self.editor._mark_saved_content()
            before = json.loads(json.dumps(self.editor.project_data()))
            history = self.editor.pages[0]["history_index"]
            output = self.root / "rec.apng"
            self.assertEqual(self.editor.export_animation_file(output, "apng", 1200, 10, 100), 12)
            with Image.open(output) as movie:
                self.assertGreaterEqual(movie.n_frames, 2)
                movie.seek(0)
                red = movie.convert("RGB").getpixel((115, 115))
                movie.seek(movie.n_frames - 1)
                white_pixel = movie.convert("RGB").getpixel((115, 115))
                self.assertGreater(red[0], red[1] + 100)
                self.assertEqual(white_pixel, (255, 255, 255))
            self.assertEqual(self.editor.project_data(), before)
            self.assertEqual(self.editor.pages[0]["history_index"], history)
            self.assertFalse(self.editor._has_unsaved_changes())
            self.assertEqual(self.editor._animation_pixels, 0)


if __name__ == "__main__":
    unittest.main()
