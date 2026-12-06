"""ALC-2: independent panel layer composition and timeline sampling."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PIL import Image
from PySide6.QtCore import QRectF
from PySide6.QtWidgets import QApplication

import app


class PanelLayerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="mpe_alc2_")
        self.root = Path(self.tmp.name)
        self.white = self.root / "white.png"
        self.green = self.root / "green.png"
        self.red = self.root / "red.png"
        self.blue = self.root / "blue.png"
        for path, color in ((self.white, (255,255,255,255)),
                            (self.green, (0,240,0,255)),
                            (self.red, (240,0,0,255)),
                            (self.blue, (0,0,240,255))):
            Image.new("RGBA", (16,16), color).save(path)
        self.source = app.create_frame_package(self.root / "two.mpeanim",
                                               [self.red,self.blue], [100,100])
        self.editor = app.MangaEditor()
        self.editor.autosave_timer.stop()
        self.editor.recovery_path = self.root / "recovery.json"
        self.editor.set_page_size(420,500)

    def tearDown(self):
        self.editor.stop_animation()
        with patch.object(self.editor, "_has_unsaved_changes", return_value=False):
            self.editor.close()
        QApplication.processEvents()
        self.tmp.cleanup()

    def panel(self, base=True):
        panel = app.PanelItem(QRectF(0,0,200,200), str(self.white) if base else "",
                              custom_points=[[0,0],[200,0],[200,200],[100,100],[0,200]])
        panel.setPos(100,100)
        self.editor.current_scene().addItem(panel)
        return panel

    def pixel(self,x,y):
        return self.editor.render_scene_to_image(self.editor.current_scene()).pixelColor(x,y)

    def test_same_source_two_independent_layers_and_clipping(self):
        panel = self.panel()
        for offset in (-45,45):
            self.assertTrue(panel.add_panel_overlay(str(self.source)))
            panel.set_layer_properties(len(panel.panel_overlays)-1, mode="free", scale=.4,
                                       offset_x=offset, offset_y=-50, sampling="nearest")
        panel.set_layer_properties(1, speed=2.0, source_offset_ms=100, role="character")
        self.editor.record_history()
        before = json.loads(json.dumps(self.editor.project_data()))
        history = self.editor.pages[0]["history_index"]
        self.assertEqual(self.editor.set_animation_time(0),1)
        self.assertGreater(self.pixel(155,150).red(),200)
        self.assertGreater(self.pixel(245,150).blue(),200)
        self.assertEqual(len(self.editor._animation_clips),2)  # static base + shared source
        self.assertEqual(self.editor._animation_pixels,512)
        self.assertEqual(self.editor.set_animation_time(100),1)
        self.assertGreater(self.pixel(155,150).blue(),200)
        self.assertGreater(self.pixel(245,150).blue(),200)
        panel.set_layer_properties(1, source_offset_ms=0, speed=2.0)
        self.editor.set_animation_time(100)
        self.assertGreater(self.pixel(245,150).red(),200)
        panel.set_layer_properties(1, offset_x=0, offset_y=65, scale=.8)
        self.editor.set_animation_time(100)
        self.assertEqual(self.pixel(200,270).getRgb(),(255,255,255,255))
        # Preview changes no serialized history. Only explicit settings differ.
        self.assertEqual(self.editor.pages[0]["history_index"],history)
        self.assertEqual(before["pages"][0]["items"][0]["panel_overlays"][1]["speed"],2.0)
        self.editor.stop_animation()
        self.assertFalse(panel._layer_preview)
        self.assertEqual(self.editor._animation_pixels,0)

    def test_timed_static_layer_and_nonloop_animation(self):
        panel = self.panel()
        panel.add_panel_overlay(str(self.source))
        panel.set_layer_properties(0,start_ms=100,end_ms=500,loop=False)
        panel.add_panel_overlay(str(self.green))
        panel.set_layer_properties(1,start_ms=200,end_ms=300,opacity=.5)
        for t, color in ((0,"white"),(99,"white"),(100,"red"),(199,"red"),
                         (200,"mix"),(299,"mix"),(300,"blue"),(499,"blue"),(500,"white")):
            with self.subTest(t=t):
                self.assertEqual(self.editor.set_animation_time(t),1)
                c=self.pixel(140,140)
                if color=="white": self.assertEqual(c.getRgb(),(255,255,255,255))
                elif color=="red": self.assertGreater(c.red(),200)
                elif color=="blue": self.assertGreater(c.blue(),200)
                else:
                    self.assertTrue(110<=c.green()<=130)
                    self.assertTrue(110<=c.blue()<=130)
        self.editor.stop_animation()
        self.assertEqual(self.pixel(140,140).getRgb(),(255,255,255,255))
        # Static-only timed layers must keep the page clock alive.
        panel.panel_overlays.pop(0)
        self.assertEqual(self.editor.set_animation_time(0),1)
        self.assertEqual(self.editor.set_animation_time(250),1)
        self.assertGreater(self.pixel(140,140).green(),240)

    def test_order_visibility_opacity_legacy_and_nearest(self):
        panel=self.panel()
        panel.add_panel_overlay(str(self.red))
        panel.add_panel_overlay(str(self.blue))
        self.assertGreater(self.pixel(140,140).blue(),200)
        panel.move_layer(1,0)
        self.assertGreater(self.pixel(140,140).red(),200)
        panel.set_layer_properties(1,visible=False)
        self.assertGreater(self.pixel(140,140).blue(),200)
        panel.set_layer_properties(1,visible=True,opacity=.5)
        c=self.pixel(140,140)
        self.assertTrue(110<=c.red()<=130 and 110<=c.blue()<=130)
        panel.clear_panel_overlays()
        # A two-pixel hard boundary, magnified over the panel.
        path=self.root/"pixel.png"
        image=Image.new("RGBA",(2,1),(240,0,0,255))
        image.putpixel((1,0),(0,0,240,255)); image.save(path)
        panel.add_panel_overlay(str(path))
        panel.set_layer_properties(0,sampling="nearest")
        pixels=[self.pixel(x,130) for x in range(190,210)]
        self.assertTrue(all((p.red()>220 and p.blue()<20) or
                            (p.blue()>220 and p.red()<20) for p in pixels))
        panel.set_layer_properties(0,sampling="smooth")
        self.assertTrue(any(20<self.pixel(x,130).red()<220 for x in range(190,210)))

    def test_layer_settings_portable_and_effect_history(self):
        panel=self.panel()
        panel.add_panel_overlay(str(self.source))
        self.editor.record_history()
        before=self.editor._capture_effect_state([panel])
        panel.set_layer_properties(0,name="character",role="character",mode="free",
                                   scale=.75,offset_x=12,offset_y=-25,rotation=15,
                                   opacity=.8,speed=1.5,start_ms=50,end_ms=800,
                                   source_offset_ms=80,loop=False,sampling="nearest")
        self.editor._finish_effect_change(before,"layer settings",[panel])
        expected=app.panel_layer_settings(panel.panel_overlays[0])
        self.editor.effect_undo()
        self.assertEqual(app.panel_layer_settings(panel.panel_overlays[0])["speed"],1)
        self.editor.effect_redo()
        self.assertEqual(app.panel_layer_settings(panel.panel_overlays[0]),expected)
        self.editor.set_animation_time(150)
        before=json.loads(json.dumps(self.editor.project_data()))
        self.editor.set_animation_time(300)
        self.assertEqual(self.editor.project_data(),before)
        target=self.root/"layers.mpe.json"
        self.assertTrue(self.editor._save_project_to(target))
        data=json.loads(target.read_text(encoding="utf-8"))
        self.source.unlink()
        self.editor.load_project_data(data,project_path=str(target))
        restored=next(i for i in self.editor.current_scene().items() if isinstance(i,app.PanelItem))
        self.assertEqual(app.panel_layer_settings(restored.panel_overlays[0]),expected)
        self.assertTrue(Path(restored.panel_overlays[0]["path"]).is_file())
        self.assertEqual(self.editor.set_animation_time(150),1)

    def test_static_bob_uses_page_clock_and_matches_output(self):
        panel=app.PanelItem(QRectF(0,0,200,200), str(self.white))
        panel.setPos(100,100)
        self.editor.current_scene().addItem(panel)
        panel.add_panel_overlay(str(self.red))
        panel.set_layer_properties(0, mode="free", scale=.2)
        original=json.loads(json.dumps(panel.panel_overlays[0]))
        self.assertEqual(app.panel_layer_settings(original)["motion"],"none")
        dialog=app.PanelLayerSettingsDialog(self.editor, original)
        self.assertTrue(dialog.motion_box.isHidden())
        self.assertTrue(dialog.animation_box.isHidden())
        dialog.motion_combo.setCurrentIndex(dialog.motion_combo.findData("bob"))
        self.assertFalse(dialog.motion_box.isHidden())
        dialog.motion_strength_spin.setValue(10)
        dialog.motion_period_spin.setValue(1)
        dialog.accept()
        panel.set_layer_properties(0, **dialog.values())
        self.assertNotIn("motion",original)
        self.editor.record_history()
        before=json.loads(json.dumps(self.editor.project_data()))
        for t, upper, lower in ((0,False,False),(250,True,False),
                                (500,False,False),(750,False,True),(1000,False,False)):
            self.assertEqual(self.editor.set_animation_time(t),1)
            self.assertEqual(self.pixel(200,165).green()<50,upper)
            self.assertEqual(self.pixel(200,235).green()<50,lower)
        self.assertEqual(self.editor.project_data(),before)
        output=self.root/"bob.zip"
        self.assertEqual(self.editor.export_animation_file(output,"zip",1000,4,100),4)
        with zipfile.ZipFile(output) as archive:
            with Image.open(io.BytesIO(archive.read("frame_00001.png"))) as im:
                self.assertLess(im.convert("RGB").getpixel((200,165))[1],50)
            with Image.open(io.BytesIO(archive.read("frame_00003.png"))) as im:
                self.assertLess(im.convert("RGB").getpixel((200,235))[1],50)
        self.assertFalse(panel._layer_preview)
        self.assertEqual(self.pixel(200,165).getRgb(),(255,255,255,255))
        self.assertEqual(self.editor.project_data(),before)
        target=self.root/"bob.mpe.json"
        self.assertTrue(self.editor._save_project_to(target))
        data=json.loads(target.read_text(encoding="utf-8"))
        self.editor.load_project_data(data,project_path=str(target))
        restored=next(i for i in self.editor.current_scene().items() if isinstance(i,app.PanelItem))
        self.assertEqual(app.panel_layer_settings(restored.panel_overlays[0])["motion"],"bob")
        self.assertEqual(self.editor.set_animation_time(250),1)
        self.assertLess(self.pixel(200,165).green(),50)

    def test_detail_preview_reuses_sampler_without_committing_work(self):
        panel=app.PanelItem(QRectF(0,0,200,200), str(self.white))
        panel.setPos(100,100)
        self.editor.current_scene().addItem(panel)
        panel.add_panel_overlay(str(self.source))
        panel.set_layer_properties(0,mode="free",scale=.2,motion="bob",
                                   motion_strength=10,motion_period_ms=1000)
        self.editor.record_history()
        before=json.loads(json.dumps(self.editor.project_data()))
        history=self.editor.pages[0]["history_index"]
        detail=app.PanelDetailDialog(self.editor,panel)
        try:
            detail.working_panel.set_layer_properties(0,motion_strength=20)
            with patch.object(app.time,"monotonic",return_value=10):
                detail.detail_play_button.click()
            self.assertTrue(detail.detail_preview_timer.isActive())
            self.assertFalse(detail.detail_edit_side.isEnabled())
            self.assertIsNone(panel._layer_preview_time)
            self.assertEqual(detail.working_panel._layer_preview_time,0)
            with patch.object(app.time,"monotonic",return_value=10.251):
                detail._detail_preview_tick()
            work=detail.working_panel
            self.assertGreaterEqual(work._layer_preview_time,250)
            self.assertLess(work._layer_preview_time,253)
            frame=work._layer_preview[id(work.panel_overlays[0])][1]
            self.assertGreater(frame.toImage().pixelColor(8,8).red(),200)
            self.assertAlmostEqual(app.panel_layer_motion_y(
                app.panel_layer_settings(work.panel_overlays[0]),
                work._layer_preview_time,200),-40,delta=.1)
            self.assertEqual(self.editor.project_data(),before)
            self.assertEqual(self.editor.pages[0]["history_index"],history)
            detail.detail_play_button.click()
            self.assertFalse(detail.detail_preview_timer.isActive())
            self.assertTrue(detail.detail_edit_side.isEnabled())
            self.assertIsNone(work._layer_preview_time)
            self.assertFalse(work._layer_preview)
            self.assertEqual(self.editor._animation_pixels,0)
            detail.detail_play_button.click()
            self.assertTrue(detail.detail_preview_timer.isActive())
            detail.reject()
            self.assertFalse(detail.detail_preview_timer.isActive())
            self.assertEqual(self.editor._animation_pixels,0)
            self.assertEqual(self.editor.project_data(),before)
            self.assertEqual(self.editor.pages[0]["history_index"],history)
        finally:
            detail.reject()
            detail.deleteLater()

    def test_output_uses_same_timed_layer_compositor(self):
        panel=self.panel()
        panel.add_panel_overlay(str(self.source))
        panel.set_layer_properties(0,start_ms=100,end_ms=300,source_offset_ms=100,loop=False)
        self.editor.record_history()
        before=json.loads(json.dumps(self.editor.project_data()))
        output=self.root/"layers.zip"
        self.assertEqual(self.editor.export_animation_file(output,"zip",400,10,100),4)
        colors=[]
        with zipfile.ZipFile(output) as archive:
            for index in range(4):
                with Image.open(io.BytesIO(archive.read(f"frame_{index:05d}.png"))) as image:
                    colors.append(image.convert("RGB").getpixel((140,140)))
        self.assertEqual(colors,[(255,255,255),(0,0,240),(0,0,240),(255,255,255)])
        self.assertEqual(self.editor.project_data(),before)
        self.assertEqual(self.editor._animation_pixels,0)


    def test_detail_layer_file_add_reorder_settings_cancel_and_local_history(self):
        panel = self.panel(base=False)
        self.editor.record_history()
        dialog = app.PanelDetailDialog(self.editor, panel)
        with patch.object(app.QFileDialog,"getOpenFileNames",
                          return_value=([str(self.red),str(self.source)],"Images")):
            dialog.layer_add_btn.click()
        self.assertEqual(len(dialog.working_panel.panel_overlays),2)
        self.assertEqual(len(panel.panel_overlays),0)
        self.assertEqual(dialog.applied_overlay_list.currentRow(),1)
        dialog.layer_up_btn.click()
        self.assertEqual(dialog.applied_overlay_list.currentRow(),0)
        self.assertTrue(dialog.working_panel.panel_overlays[0]["path"].endswith(".mpeanim"))
        with patch.object(app.PanelLayerSettingsDialog,"exec",return_value=app.QDialog.Rejected):
            dialog.layer_settings_btn.click()
        self.assertNotIn("speed",dialog.working_panel.panel_overlays[0])
        def configure(d):
            self.assertTrue(d.animated)
            d.name_edit.setText("character A")
            d.role_combo.setCurrentIndex(d.role_combo.findData("character"))
            d.speed_spin.setValue(1.5)
            d.offset_spin.setValue(.1)
            d.start_spin.setValue(.05)
            d.end_check.setChecked(True)
            d.end_spin.setValue(.8)
            d.loop_check.setChecked(False)
            d.sampling_combo.setCurrentIndex(d.sampling_combo.findData("nearest"))
            d.accept()
            return d.result()
        with patch.object(app.PanelLayerSettingsDialog,"exec",configure):
            dialog.layer_settings_btn.click()
        settings=app.panel_layer_settings(dialog.working_panel.panel_overlays[0])
        self.assertEqual(settings["name"],"character A")
        self.assertEqual(settings["speed"],1.5)
        self.assertEqual(settings["source_offset_ms"],100)
        self.assertEqual(settings["start_ms"],50)
        self.assertEqual(settings["end_ms"],800)
        self.assertFalse(settings["loop"])
        self.assertEqual(settings["sampling"],"nearest")
        dialog.local_effect_undo()
        self.assertEqual(app.panel_layer_settings(dialog.working_panel.panel_overlays[0])["speed"],1)
        dialog.local_effect_redo()
        self.assertEqual(app.panel_layer_settings(dialog.working_panel.panel_overlays[0]),settings)
        dialog.accept()
        self.assertEqual(app.panel_layer_settings(panel.panel_overlays[0]),settings)
        self.editor.undo()
        restored=next(i for i in self.editor.current_scene().items() if isinstance(i,app.PanelItem))
        self.assertEqual(restored.panel_overlays,[])
        self.editor.redo()
        restored=next(i for i in self.editor.current_scene().items() if isinstance(i,app.PanelItem))
        self.assertEqual(app.panel_layer_settings(restored.panel_overlays[0]),settings)

    def test_intuitive_layer_controls_compact_dialog(self):
        panel=self.panel()
        detail=app.PanelDetailDialog(self.editor,panel)
        try:
            detail.detail_tabs.setCurrentIndex(2)
            detail.resize(1024,680)
            detail.show()
            QApplication.processEvents()
            self.assertLessEqual(detail.width(),1024)
            self.assertLessEqual(detail.height(),680)
            self.assertEqual(detail.detail_tabs.tabText(2),"レイヤー・動き")
            self.assertEqual(detail.detail_tabs.tabText(3),"画像補正")
            self.assertTrue(detail.layer_add_btn.isEnabled())
            self.assertFalse(detail.layer_settings_btn.isEnabled())
            self.assertFalse(detail.layer_remove_btn.isEnabled())
            self.assertFalse(detail.layer_transform_btn.isEnabled())
            self.assertFalse(detail.layer_clear_btn.isEnabled())
            self.assertNotIn(r"\n",detail.status.text())
            self.assertIn("\n",detail.status.text())
            detail._effect_assets=[{"category":"synthetic","name":"green.png",
                                   "path":str(self.green),"relative":"green.png"}]
            detail.effect_category.clear()
            detail.effect_category.addItem("synthetic")
            detail.populate_effect_assets()
            self.assertFalse(detail.effect_asset_apply_btn.isEnabled())
            detail.effect_asset_list.setCurrentRow(0)
            self.assertTrue(detail.effect_asset_apply_btn.isEnabled())
            detail.effect_asset_list.clearSelection()
            self.assertFalse(detail.effect_asset_apply_btn.isEnabled())
            with patch.object(app.QFileDialog,"getOpenFileNames",
                              return_value=([str(self.red),str(self.source)],"Images")):
                detail.layer_add_btn.click()
            detail.working_panel.set_layer_properties(0,motion="bob")
            detail.refresh_applied_overlays()
            QApplication.processEvents()
            self.assertEqual(detail.applied_overlay_list.count(),2)
            first=detail.applied_overlay_list.item(0)
            second=detail.applied_overlay_list.item(1)
            self.assertFalse(first.icon().isNull())
            self.assertFalse(second.icon().isNull())
            self.assertIn("上下揺れ",first.text())
            self.assertIn("アニメ素材",second.text())
            self.assertTrue(detail.layer_settings_btn.isEnabled())
            self.assertTrue(detail.layer_remove_btn.isEnabled())
            self.assertIn("動き",detail.layer_settings_btn.text())
            self.assertIn("背面",detail.layer_up_btn.text())
            self.assertIn("前面",detail.layer_down_btn.text())
            self.assertFalse(detail.detail_play_button.icon().isNull())
            for widget in (detail.applied_overlay_list, detail.layer_add_btn,
                           detail.layer_settings_btn, detail.layer_transform_btn,
                           detail.layer_up_btn, detail.layer_down_btn,
                           detail.layer_remove_btn, detail.detail_play_button):
                self.assertTrue(widget.isVisible(),widget.objectName())
                self.assertTrue(detail.rect().contains(
                    app.QRectF(widget.mapTo(detail,widget.rect().topLeft()).x(),
                               widget.mapTo(detail,widget.rect().topLeft()).y(),
                               widget.width(),widget.height()).toRect()),str(widget))
            self.assertLess(detail.applied_overlay_list.mapTo(detail,detail.applied_overlay_list.rect().topLeft()).y(),
                            detail.effect_asset_list.mapTo(detail,detail.effect_asset_list.rect().topLeft()).y())
            output=os.environ.get("MPE_GUI_QA_OUTPUT")
            if output:
                path=Path(output)
                path.mkdir(parents=True,exist_ok=True)
                self.assertTrue(detail.grab().save(str(path/"alc_layer_controls_synthetic.png")))
            settings=app.PanelLayerSettingsDialog(detail,detail.working_panel.panel_overlays[0])
            try:
                settings.show()
                QApplication.processEvents()
                self.assertTrue(settings.motion_box.isVisible())
                self.assertFalse(settings.animation_box.isVisible())
                settings.motion_combo.setCurrentIndex(settings.motion_combo.findData("none"))
                self.assertFalse(settings.motion_box.isVisible())
                settings.motion_combo.setCurrentIndex(settings.motion_combo.findData("bob"))
                if output:
                    QApplication.processEvents()
                    self.assertTrue(settings.grab().save(str(path/"alc_motion_settings_synthetic.png")))
            finally:
                settings.reject()
            self.assertEqual(panel.panel_overlays,[])
        finally:
            detail.reject()
            detail.deleteLater()

    def test_static_settings_hide_source_playback_controls(self):
        panel=self.panel()
        panel.add_panel_overlay(str(self.red))
        layer=panel.panel_overlays[0]
        before=json.loads(json.dumps(layer))
        dialog=app.PanelLayerSettingsDialog(self.editor,layer)
        self.assertFalse(dialog.animated)
        self.assertTrue(dialog.animation_box.isHidden())
        self.assertNotIn("speed",dialog.values())
        dialog.visible_check.setChecked(False)
        dialog.reject()
        self.assertEqual(layer,before)

    def test_layer_duplicate_split_preserve_attributes_and_independent_records(self):
        panel=app.PanelItem(QRectF(0,0,200,200), str(self.white))
        panel.setPos(100,100)
        self.editor.current_scene().addItem(panel)
        panel.add_panel_overlay(str(self.source))
        panel.set_layer_properties(0,name="actor",speed=2,source_offset_ms=100,
                                   start_ms=30,loop=False,sampling="nearest")
        expected=app.panel_layer_settings(panel.panel_overlays[0])
        self.editor.current_scene().clearSelection()
        panel.setSelected(True)
        self.editor.record_history()
        self.assertTrue(self.editor.duplicate_selected_panels())
        panels=[i for i in self.editor.current_scene().items() if isinstance(i,app.PanelItem)]
        self.assertEqual(len(panels),2)
        self.assertEqual(len({p.effect_uid for p in panels}),2)
        self.assertTrue(all(app.panel_layer_settings(p.panel_overlays[0])==expected for p in panels))
        duplicate=next(p for p in panels if p is not panel)
        duplicate.set_layer_properties(0,speed=3)
        self.assertEqual(panel.panel_overlays[0]["speed"],2)
        self.editor.current_scene().clearSelection()
        panel.setSelected(True)
        self.editor.panel_split_gap_spin.setValue(0)
        with patch.object(app.QMessageBox,"information",side_effect=AssertionError("unexpected split dialog")):
            self.editor.split_selected_panel_n("vertical",count=2)
        children=[p for p in self.editor.current_scene().items()
                  if isinstance(p,app.PanelItem) and p is not duplicate]
        self.assertEqual(len(children),2)
        self.assertTrue(all(app.panel_layer_settings(p.panel_overlays[0])==expected for p in children))
        children[0].set_layer_properties(0,speed=4)
        self.assertEqual(children[1].panel_overlays[0]["speed"],2)


if __name__=="__main__":
    unittest.main()
