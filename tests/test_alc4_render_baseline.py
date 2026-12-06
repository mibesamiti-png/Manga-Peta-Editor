"""ALC-4: reproducible end-to-end render baseline, not a CI speed gate."""
import ctypes
import json
import math
import os
from pathlib import Path
import statistics
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PIL import Image
from PySide6.QtCore import QRectF
from PySide6.QtWidgets import QApplication
import app


def resident_bytes():
    """Current working set/RSS, not a Python-only allocation estimate."""
    if os.name == "nt":
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                *[(name, ctypes.c_size_t) for name in (
                    "PeakWorkingSetSize", "WorkingSetSize",
                    "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                    "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                    "PagefileUsage", "PeakPagefileUsage")]
            ]
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.WinDLL("psapi")
        query = psapi.GetProcessMemoryInfo
        query.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        query.restype = wintypes.BOOL
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        if not query(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            return None
        return int(counters.WorkingSetSize)
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    return None


class RenderBaselineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def test_two_panels_shared_large_sources_and_composited_frame_cost(self):
        with tempfile.TemporaryDirectory(prefix="mpe_alc4_") as directory:
            root = Path(directory)
            editor = app.MangaEditor()
            editor.autosave_timer.stop()
            editor.recovery_path = root / "recovery.json"
            try:
                self.measure(editor, root)
            finally:
                editor.stop_animation()
                with patch.object(editor, "_has_unsaved_changes", return_value=False):
                    editor.close()
                QApplication.processEvents()

    def measure(self, editor, root):
        editor.set_page_size(1920, 1080)
        scene = editor.current_scene()
        rss_before = resident_bytes()
        size = (1024, 768)
        def png(name, color):
            path = root / (name + ".png")
            Image.new("RGBA", size, color).save(path)
            return path
        base = png("base", (255, 255, 255, 255))
        static_a = png("static_a", (40, 40, 40, 90))
        static_b = png("static_b", (220, 220, 220, 60))
        red = png("red", (240, 20, 20, 200))
        blue = png("blue", (20, 20, 240, 200))
        seq = app.create_frame_package(root / "sequence.mpeanim",
                                       [red, blue], [100, 100])
        sheet = Image.new("RGBA", (2048, 768), (20, 240, 20, 180))
        sheet.paste((240, 240, 20, 180), (1024, 0, 2048, 768))
        sheet_path = root / "sheet.png"
        sheet.save(sheet_path)
        del sheet
        sprite = app.create_frame_package(root / "sheet.mpeanim",
                                          [sheet_path], [150, 150], grid=(1, 2))
        panels = []
        for index in range(2):
            panel = app.PanelItem(QRectF(0, 0, 880, 920), str(base))
            panel.setPos(40 + 960 * index, 60)
            scene.addItem(panel)
            for path in (static_a, static_b, seq, sprite):
                self.assertTrue(panel.add_panel_overlay(str(path)))
            panel.set_layer_properties(2, source_offset_ms=index * 100)
            panel.set_layer_properties(3, mode="free", scale=.5,
                                       speed=1.5, source_offset_ms=index * 150)
            panels.append(panel)
        editor.record_history()
        before = json.loads(json.dumps(editor.project_data()))
        history = editor.pages[0]["history_index"]

        self.assertEqual(editor.set_animation_time(0), 2)
        initial = editor.render_scene_to_image(scene)
        left = initial.pixelColor(100, 120)
        right = initial.pixelColor(1060, 120)
        self.assertGreater(left.red(), left.blue() + 100)
        self.assertGreater(right.blue(), right.red() + 100)
        self.assertEqual(initial.pixelColor(5, 5).getRgb(), (255,255,255,255))
        del initial
        editor.set_animation_time(100)
        changed = editor.render_scene_to_image(scene)
        self.assertGreater(changed.pixelColor(100,120).blue(),
                           changed.pixelColor(100,120).red() + 100)
        del changed
        clips = [c for c in editor._animation_clips.values()
                 if isinstance(c, app.PackageFrameSource)]
        self.assertEqual(len(clips), 2)
        self.assertEqual(editor._animation_pixels, 6 * 1024 * 768)
        self.assertFalse(editor._animation_errors)
        for output in ((1280, 720), (1920, 1080)):
            # Warm up at this output size, then sample two seconds on a 30fps clock.
            for i in range(3):
                editor.set_animation_time(i * 1000 // 30)
                editor.render_scene_to_image(scene, output)
            rss_start = resident_bytes()
            rss_samples = [rss_start]
            decodes = sum(c.decode_count for c in clips)
            hits = sum(c.cache_hits for c in clips)
            sampling, rendering, total = [], [], []
            with patch.object(app, "load_image_pixmap", wraps=app.load_image_pixmap) as loads:
                for i in range(60):
                    start = time.perf_counter()
                    self.assertEqual(editor.set_animation_time(i * 1000 // 30), 2)
                    middle = time.perf_counter()
                    image = editor.render_scene_to_image(scene, output)
                    end = time.perf_counter()
                    self.assertFalse(image.isNull())
                    sampling.append((middle - start) * 1000)
                    rendering.append((end - middle) * 1000)
                    total.append((end - start) * 1000)
                    del image
                    if i % 10 == 9:
                        rss_samples.append(resident_bytes())
                static_calls = sum(Path(call.args[0]).name in {"static_a.png", "static_b.png"}
                                   for call in loads.call_args_list if call.args)
            rss_values = [v for v in rss_samples if v is not None]
            report = {
                "output": list(output), "source_frame": list(size),
                "panels": 2, "overlay_instances": 8, "animated_instances": 4,
                "samples": len(total),
                "sampling_mean_ms": round(statistics.mean(sampling), 3),
                "render_mean_ms": round(statistics.mean(rendering), 3),
                "total_mean_ms": round(statistics.mean(total), 3),
                "total_p95_ms": round(sorted(total)[math.ceil(.95 * len(total))-1], 3),
                "over_33_33ms": sum(v > 1000/30 for v in total),
                "static_pixmap_load_calls": static_calls,
                "png_decodes": sum(c.decode_count for c in clips) - decodes,
                "cache_hits": sum(c.cache_hits for c in clips) - hits,
                "reserved_source_rgba_bytes": editor._animation_pixels * 4,
                "process_rss_before_assets_bytes": rss_before,
                "process_rss_start_bytes": rss_start,
                "process_rss_sampled_max_bytes": max(rss_values) if rss_values else None,
                "process_rss_end_bytes": rss_samples[-1],
                "scope": "offscreen scene sampling and QImage render; excludes display, encoder and disk output"
            }
            print("ALC4_MEASURE", json.dumps(report), flush=True)
            self.assertFalse(editor._animation_errors)
        self.assertEqual(editor.project_data(), before)
        self.assertEqual(editor.pages[0]["history_index"], history)
        editor.stop_animation()
        self.assertEqual(editor._animation_pixels, 0)
        self.assertTrue(all(not p._layer_preview for p in panels))


if __name__ == "__main__":
    unittest.main()
