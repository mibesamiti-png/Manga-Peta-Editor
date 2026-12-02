"""Verify actual updater process replacement/relaunch in a disposable Windows install.

The copied app has only its __main__ entry point instrumented by the QA driver.
Production updater, Popen, QTimer, QApplication.quit, recovery dialog and loader
are not mocked. All inputs, temp files and outputs are synthetic and isolated.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "app.py"
ENTRY = 'if __name__ == "__main__":\n    main()'

# Executed in BOTH the old process and the actual relaunched app.py process.
# The new copy has a distinct QA_BUILD marker; the launcher never starts it.
DRIVER = r'''
import json
import os
from pathlib import Path
import sys
import tempfile
import traceback
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QImage
from PySide6.QtWidgets import QApplication, QMessageBox


def run(ns):
    root = Path(__file__).resolve().parent
    build = ns["QA_BUILD"]
    status = root / (build + "_result.json")
    evidence = {"build": build, "pid": os.getpid(), "pass": False}
    pid_file = root / (build + "_pid.txt")
    pid_tmp = pid_file.with_suffix(".tmp")
    pid_tmp.write_text(str(os.getpid()), encoding="ascii")
    pid_tmp.replace(pid_file)
    qapp = QApplication(sys.argv)
    editor = None
    failure = []
    prompts = []

    def fail(message):
        failure.append(str(message))
        qapp.exit(1)

    def guarded(fn):
        def callback():
            try:
                fn()
            except Exception:
                fail(traceback.format_exc())
        return callback

    def require(condition, message):
        if not condition:
            raise AssertionError(message)

    try:
        require(Path(tempfile.gettempdir()).resolve() == (root / "temp").resolve(),
                "recovery temp directory was not isolated")
        editor = ns["MangaEditor"]()
        editor.autosave_timer.stop()
        require(editor.recovery_path.parent.resolve() == (root / "temp").resolve(),
                "recovery path escaped sandbox")
        editor.show()

        # Respond to the real recovery QMessageBox, not a patched question().
        # Any unexpected dialog fails the test rather than hanging or passing.
        def dialog_tick():
            modal = qapp.activeModalWidget()
            if modal is None:
                return
            if (build == "new" and isinstance(modal, QMessageBox)
                    and modal.windowTitle() == "自動復旧" and not prompts):
                prompts.append("recovery-accepted")
                modal.button(QMessageBox.Yes).click()
            else:
                title = modal.windowTitle()
                modal.reject()
                fail("unexpected modal: " + title)

        dialog_timer = QTimer()
        dialog_timer.timeout.connect(guarded(dialog_tick))
        dialog_timer.start(30)

        def begin_update():
            require(not editor.recovery_path.exists(), "unexpected prior recovery")
            editor.set_page_size(420, 500)
            editor.title_edit.setText("synthetic-restart-qa")
            editor.episode_edit.setText("42")
            image_path = root / "red.png"
            image = QImage(64, 64, QImage.Format_ARGB32)
            image.fill(QColor(240, 30, 30))
            require(image.save(str(image_path)), "synthetic image save failed")
            panel = ns["PanelItem"](
                ns["QRectF"](0, 0, 220, 220), image_path=str(image_path),
                custom_points=[[0, 0], [220, 0], [220, 220], [110, 110], [0, 220]],
            )
            panel.setPos(40, 50)
            editor.current_scene().addItem(panel)
            require(panel.add_image_simple_effect("grayscale"), "effect failed")
            editor.record_history()
            editor.add_page()
            other = ns["PanelItem"](ns["QRectF"](0, 0, 100, 100))
            other.setPos(80, 90)
            editor.current_scene().addItem(other)
            editor.record_history()
            require(editor._has_unsaved_changes(), "expected dirty project")
            snapshot = editor.project_data()
            (root / "expected.json").write_text(
                json.dumps(snapshot, ensure_ascii=False), encoding="utf-8"
            )
            # Send Qt drag/drop events to the real editor; no native OS drag
            # gesture is claimed. Real update/restart code handles the event.
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(root / "candidate.py"))])
            enter = QDragEnterEvent(
                QPoint(16, 16), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier
            )
            QApplication.sendEvent(editor, enter)
            require(enter.isAccepted(), "update drag rejected")
            drop = QDropEvent(
                QPointF(16, 16), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier
            )
            QApplication.sendEvent(editor, drop)
            require(drop.isAccepted(), "update drop rejected")
            require(editor.recovery_path.is_file(), "recovery not saved before restart")
            evidence["drop_accepted"] = True

        def verify_restoration():
            require(prompts == ["recovery-accepted"], "real recovery prompt was not accepted")
            require(editor._has_unsaved_changes(), "recovered edit must remain unsaved")
            expected = json.loads((root / "expected.json").read_text(encoding="utf-8"))
            actual = editor.project_data()
            require(actual["title"] == expected["title"], "title not restored")
            require(actual["episode"] == expected["episode"], "episode not restored")
            require(actual["canvas_size"] == [420, 500], "canvas size changed")
            require(len(actual["pages"]) == 2, "page count changed")
            for before_page, after_page in zip(expected["pages"], actual["pages"]):
                require(len(before_page["items"]) == len(after_page["items"]) == 1,
                        "panel count changed")
                before, after = before_page["items"][0], after_page["items"][0]
                for field in ("type", "x", "y", "w", "h", "custom_points",
                              "effect_uid", "image_effects"):
                    require(after[field] == before[field], "field changed: " + field)
            editor.page_list.setCurrentRow(0)
            panels = [item for item in editor.current_scene().items()
                      if isinstance(item, ns["PanelItem"])]
            require(len(panels) == 1, "missing restored panel")
            require(Path(panels[0].image_path).resolve() == (root / "red.png").resolve(),
                    "image asset not restored")
            image = editor.render_scene_to_image(editor.current_scene())
            pixel = image.pixelColor(90, 100)
            require(40 < pixel.red() < 150
                    and abs(pixel.red() - pixel.green()) < 4
                    and abs(pixel.green() - pixel.blue()) < 4,
                    "restored grayscale image not rendered")
            require(editor.recovery_path.is_file(), "checkpoint disappeared before acceptance")
            evidence.update({"pages": 2, "vertices": 5, "effect_restored": True,
                             "recovery_prompt": prompts[0]})
            qapp.exit(0)

        if build == "old":
            # Startup recovery probe fires at 250 ms; no old recovery exists.
            QTimer.singleShot(650, guarded(begin_update))
        else:
            QTimer.singleShot(1500, guarded(verify_restoration))
        QTimer.singleShot(12000, lambda: fail("process watchdog expired"))
        code = qapp.exec()
        if build == "old":
            require(editor._restarting_for_update, "old process did not use real restart")
            require(evidence.get("drop_accepted"), "old process never applied update")
        require(code == 0 and not failure, "GUI error: " + "; ".join(failure))
        evidence["pass"] = True
    except Exception:
        evidence["error"] = traceback.format_exc()
    finally:
        # No user's files are used. Do not close a dirty child via a discard
        # prompt; the test exits the event loop after checking its checkpoint.
        pending = status.with_suffix(".tmp")
        pending.write_text(json.dumps(evidence, ensure_ascii=False), encoding="utf-8")
        pending.replace(status)
    return 0 if evidence["pass"] else 1
'''


@unittest.skipUnless(sys.platform == "win32", "Windows restart acceptance")
class UpdateProcessRestartTests(unittest.TestCase):
    def test_real_restart_restores_dirty_project_in_new_process(self):
        source = SOURCE.read_text(encoding="utf-8")
        self.assertEqual(source.count(ENTRY), 1)

        with tempfile.TemporaryDirectory(prefix="mpe_restart_qa_") as directory:
            root = Path(directory)
            temp = root / "temp"
            temp.mkdir()

            def instrument(build):
                entry = (
                    'QA_BUILD = ' + repr(build) + '\n'
                    'if __name__ == "__main__":\n'
                    '    from restart_probe import run\n'
                    '    sys.exit(run(globals()))'
                )
                return source.replace(ENTRY, entry)

            old = instrument("old")
            new = instrument("new")
            target = root / "app.py"
            candidate = root / "candidate.py"
            target.write_text(old, encoding="utf-8")
            candidate.write_text(new, encoding="utf-8")
            (root / "restart_probe.py").write_text(DRIVER, encoding="utf-8")
            env = os.environ.copy()
            env.update({"TEMP": str(temp), "TMP": str(temp), "TMPDIR": str(temp),
                        "QT_QPA_PLATFORM": "offscreen", "PYTHONUNBUFFERED": "1"})
            # A file rather than a pipe avoids inherited stdout handles keeping
            # communicate() open. The child has its own finite Qt watchdog.
            with (root / "process.log").open("wb") as log:
                result = subprocess.run(
                    [sys.executable, str(target)], cwd=str(root), env=env,
                    stdout=log, stderr=subprocess.STDOUT, timeout=25,
                )
                child_status = root / "new_result.json"
                pid_path = root / "new_pid.txt"
                deadline = time.monotonic() + 15
                while not pid_path.is_file() and time.monotonic() < deadline:
                    time.sleep(0.05)

                # The relaunched process inherits the log handle. Its result
                # marker alone is not proof of OS process termination. Wait
                # for the Windows process object before reading/removing logs.
                if pid_path.is_file():
                    import _winapi
                    pid = int(pid_path.read_text(encoding="ascii"))
                    self.assertNotEqual(pid, os.getpid())
                    handle = None
                    try:
                        handle = _winapi.OpenProcess(0x00100000 | 0x1000, False, pid)
                    except OSError as exc:
                        # ERROR_INVALID_PARAMETER: process already exited.
                        if exc.winerror != 87:
                            raise
                    if handle is not None:
                        try:
                            self.assertEqual(
                                _winapi.WaitForSingleObject(handle, 15000),
                                0, "restarted process did not exit",
                            )
                            self.assertEqual(_winapi.GetExitCodeProcess(handle), 0)
                        finally:
                            _winapi.CloseHandle(handle)

                while not child_status.is_file() and time.monotonic() < deadline:
                    time.sleep(0.05)
                log.flush()

            detail = (root / "process.log").read_text(encoding="utf-8", errors="replace")
            old_status = root / "old_result.json"
            self.assertTrue(old_status.exists(), detail)
            before = json.loads(old_status.read_text(encoding="utf-8"))
            self.assertEqual(result.returncode, 0, repr(before) + "\n" + detail)
            self.assertTrue(before["pass"], repr(before))
            self.assertTrue(child_status.exists(), detail)
            # The child writes a small result at the end of its GUI event loop.
            after = json.loads(child_status.read_text(encoding="utf-8"))
            self.assertTrue(after["pass"], repr(after) + "\n" + detail)
            self.assertNotEqual(before["pid"], after["pid"])
            self.assertEqual(after["build"], "new")
            self.assertEqual(after["pages"], 2)
            self.assertEqual(after["vertices"], 5)
            self.assertTrue(after["effect_restored"])
            self.assertEqual(after["recovery_prompt"], "recovery-accepted")
            self.assertEqual(target.read_text(encoding="utf-8"), new)
            backups = list((root / "update_backups").glob("app_*.py"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), old)
            self.assertFalse((root / ".app_update_pending.py").exists())
            self.assertNotIn("Traceback (most recent call last)", detail)


if __name__ == "__main__":
    unittest.main()
