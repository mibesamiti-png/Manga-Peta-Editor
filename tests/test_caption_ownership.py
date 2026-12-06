"""ALC-3b: panel-owned captions retain the existing editable text classes."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PySide6.QtCore import QPointF,QRectF,Qt
from PySide6.QtGui import QBrush,QColor
from PySide6.QtWidgets import QApplication
import app


class CaptionOwnershipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix="mpe_captions_")
        self.root=Path(self.tmp.name)
        self.editor=app.MangaEditor()
        self.editor.autosave_timer.stop()
        self.editor.recovery_path=self.root/"recovery.json"
        self.editor.set_page_size(420,500)
        self.scene=self.editor.current_scene()

    def tearDown(self):
        self.editor.stop_animation()
        with patch.object(self.editor,"_has_unsaved_changes",return_value=False):
            self.editor.close()
        QApplication.processEvents()
        self.tmp.cleanup()

    def panel(self, polygon=None):
        p=app.PanelItem(QRectF(0,0,200,200),custom_points=polygon)
        p.setPos(100,100)
        self.scene.addItem(p)
        return p

    def caption(self, cls, text, x, y):
        c=cls(text)
        c.setPos(x,y)
        c.setZValue(100)
        self.scene.addItem(c)
        return c

    def assertPoint(self,a,b):
        self.assertAlmostEqual(a.x(),b.x(),places=5)
        self.assertAlmostEqual(a.y(),b.y(),places=5)

    def test_existing_text_classes_attach_detach_and_follow_transformed_panel(self):
        panel=self.panel()
        panel.setRotation(20)
        panel.setScale(1.25)
        for cls in (app.EditableTextItem,app.VerticalTextItem,app.BubbleItem):
            c=self.caption(cls,"sample",140,135)
            c.setRotation(-10)
            c.setScale(.7)
            origin=c.mapToScene(QPointF(0,0))
            axis=c.mapToScene(QPointF(1,0))
            self.assertTrue(self.editor.change_caption_owner(c,panel))
            self.assertIs(app.caption_owner(c),panel)
            self.assertPoint(c.mapToScene(QPointF(0,0)),origin)
            self.assertPoint(c.mapToScene(QPointF(1,0)),axis)
            panel.moveBy(11,-7)
            self.assertPoint(c.mapToScene(QPointF(0,0)),origin+QPointF(11,-7))
            origin=c.mapToScene(QPointF(0,0))
            axis=c.mapToScene(QPointF(1,0))
            self.assertTrue(self.editor.change_caption_owner(c,None))
            self.assertIsNone(c.parentItem())
            self.assertPoint(c.mapToScene(QPointF(0,0)),origin)
            self.assertPoint(c.mapToScene(QPointF(1,0)),axis)

    def test_exact_clip_with_selected_handles_and_changed_polygon(self):
        panel=self.panel([[0,0],[200,0],[200,200],[100,100],[0,200]])
        c=app.BubbleItem("",80,60,"rect")
        c.setBrush(QBrush(QColor(240,0,0)))
        c.setPos(70,125)
        self.scene.addItem(c)
        self.editor.change_caption_owner(c,panel)
        panel.enable_freeform()
        panel.setSelected(True)
        image=self.editor.render_scene_to_image(self.scene)
        self.assertGreater(image.pixelColor(125,150).red(),200)
        self.assertLess(image.pixelColor(125,150).green(),60)
        self.assertEqual(image.pixelColor(85,150).getRgb(),(255,255,255,255))
        self.assertEqual(panel.caption_clip().shape(),panel.panel_path())
        panel.prepareGeometryChange()
        panel.custom_points=[QPointF(x,y) for x,y in [(50,0),(200,0),(200,200),(100,100),(50,200)]]
        panel.update()
        self.assertEqual(panel.caption_clip().shape(),panel.panel_path())
        image=self.editor.render_scene_to_image(self.scene)
        self.assertEqual(image.pixelColor(125,150).getRgb(),(255,255,255,255))

    def test_save_reload_undo_redo_and_legacy_free_text(self):
        panel=self.panel()
        free=self.caption(app.EditableTextItem,"free",20,20)
        text=self.caption(app.VerticalTextItem,"owned",150,150)
        bubble=self.caption(app.BubbleItem,"speech",180,180)
        self.editor.record_history()
        self.editor.change_caption_owner(text,panel)
        self.editor.change_caption_owner(bubble,panel)
        bubble.setVisible(False)
        self.editor.record_history()
        target=self.root/"captions.mpe.json"
        self.assertTrue(self.editor._save_project_to(target))
        data=json.loads(target.read_text(encoding="utf-8"))
        entries=data["pages"][0]["items"]
        self.assertEqual(len(entries),2)
        p=next(e for e in entries if e["type"]=="panel")
        self.assertEqual(len(p["owned_captions"]),2)
        self.assertFalse(next(e for e in p["owned_captions"] if e["type"]=="bubble")["visible"])
        self.editor.load_project_data(data,project_path=str(target))
        scene=self.editor.current_scene()
        p=next(i for i in scene.items() if isinstance(i,app.PanelItem))
        self.assertEqual(len(p.owned_captions()),2)
        self.assertEqual(sum(isinstance(i,app.EditableTextItem) and i.parentItem() is None for i in scene.items()),1)
        c=next(i for i in p.owned_captions() if isinstance(i,app.VerticalTextItem))
        self.assertEqual(c.text_value,"owned")
        self.editor.change_caption_owner(c,None)
        self.editor.undo()
        p=next(i for i in scene.items() if isinstance(i,app.PanelItem))
        self.assertEqual(len(p.owned_captions()),2)
        self.editor.redo()
        p=next(i for i in scene.items() if isinstance(i,app.PanelItem))
        self.assertEqual(len(p.owned_captions()),1)

    def test_duplicate_split_and_delete_preserve_caption_without_extra_copy(self):
        panel=self.panel()
        caption=self.caption(app.EditableTextItem,"L",115,120)
        caption.setScale(.5)
        self.editor.change_caption_owner(caption,panel)
        self.scene.clearSelection()
        panel.setSelected(True)
        self.assertTrue(self.editor.duplicate_selected_panels())
        duplicate=next(p for p in self.scene.items() if isinstance(p,app.PanelItem) and p is not panel)
        self.assertEqual(len(duplicate.owned_captions()),1)
        self.assertIsNot(duplicate.owned_captions()[0],caption)
        self.scene.clearSelection()
        panel.setSelected(True)
        self.editor.panel_split_gap_spin.setValue(0)
        with patch.object(app.QMessageBox,"information",side_effect=AssertionError("unexpected split dialog")):
            self.editor.split_selected_panel_n("vertical",count=2)
        panels=[p for p in self.scene.items() if isinstance(p,app.PanelItem) and p is not duplicate]
        self.assertEqual(len(panels),2)
        self.assertEqual(sum(len(p.owned_captions()) for p in panels),1)
        owner=app.caption_owner(caption)
        self.assertIn(owner,panels)
        self.scene.clearSelection()
        owner.setSelected(True)
        self.assertTrue(self.editor.delete_selected_panels())
        self.assertIsNone(app.caption_owner(caption))
        self.assertIs(caption.scene(),self.scene)


if __name__=="__main__":
    unittest.main()
