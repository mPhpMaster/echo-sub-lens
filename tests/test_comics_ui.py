# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Mohammad Al-Safadi
"""EchoSub Lens: the manga and comics mode in the tray menu, the window and the keys."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ECHOSUB_LENS_DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "_data"))

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from echosub_lens import hotkeys, lens_app, lens_shortcuts, lens_ui  # noqa: E402
from echosub_lens.lens_ocr import AUTO, COMICS, COMICS_SOUNDS  # noqa: E402

app = QApplication.instance() or QApplication([])


class ComicsKeyTest(unittest.TestCase):
    def test_the_mode_has_a_key_no_other_action_uses(self):
        self.assertEqual(lens_shortcuts.ACTIONS["comics"], ("Manga and comics mode on / off", "Ctrl+Alt+J"))
        self.assertEqual(lens_shortcuts.problems(lens_shortcuts.defaults()), {})  # EchoSub's own keys too
        self.assertIsNotNone(hotkeys.parse("Ctrl+Alt+J"))

    def test_people_with_saved_keys_get_the_new_key(self):
        saved = {name: key for name, key in lens_shortcuts.defaults().items() if name != "comics"}
        saved["quit"] = "F9"
        keys = lens_shortcuts.merged(saved)
        self.assertEqual((keys["comics"], keys["quit"]), ("Ctrl+Alt+J", "F9"))
        self.assertEqual(lens_shortcuts.merged(None), lens_shortcuts.defaults())

    def test_the_new_key_gives_way_to_a_key_the_user_chose(self):
        for theirs in ("Ctrl+Alt+J", "Alt+Ctrl+J"):  # the same key, however it is written
            saved = {name: key for name, key in lens_shortcuts.defaults().items() if name != "comics"}
            saved["copy_all"] = theirs
            keys = lens_shortcuts.merged(saved)
            self.assertEqual((keys["copy_all"], keys["comics"]), (theirs, ""))
            self.assertEqual(keys["toggle"], "Ctrl+Alt+T")  # the others keep theirs
            self.assertEqual(lens_shortcuts.problems(keys), {})

    def test_a_key_chosen_or_cleared_for_the_mode_stays(self):
        self.assertEqual(lens_shortcuts.merged({"comics": "F6"})["comics"], "F6")
        self.assertEqual(lens_shortcuts.merged({"comics": ""})["comics"], "")


class ComicsModeTest(unittest.TestCase):
    def setUp(self):
        self.saved, self.notes, self.installed = [], [], ["en-US", "ja"]
        patches = [mock.patch.object(lens_ui.hotkeys.GlobalHotkeys, "enable_keys", return_value=[]),
                   mock.patch("echosub_lens.lens_menu.lens_ocr.available_languages",
                              side_effect=lambda: list(self.installed)),
                   mock.patch.object(lens_ui.LensScanner, "start", lambda scanner: scanner._timer.start())]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.lens = lens_ui.LensApp(app, dict(lens_app.DEFAULTS), lambda cfg: self.saved.append(dict(cfg)),
                                    base_cfg={"target_lang": "ar", "translator": "google"})
        self.lens.activity.tell = self.notes.append  # no notes on the screen while testing
        self.addCleanup(self._close)

    def _close(self):
        if self.lens.main_window is not None:
            self.lens.main_window.hide()
        self.lens.stop()
        self.lens.tray.hide()
        self.lens.overlay.close()

    def _radios(self):
        """{what it chooses: the item} of "Text on the screen is in" in the menu."""
        menu = next(a.menu() for a in self.lens.menu.actions() if a.text() == "Text on the screen is in")
        return {a.data(): a for a in menu.actions() if a.isCheckable()}

    def _pick(self, window, value):
        index = window.ocr_box.findData(value)
        self.assertGreaterEqual(index, 0)
        window.ocr_box.setCurrentIndex(index)
        window.ocr_box.activated.emit(index)

    def _check(self, value, on):
        """The setting, the scanner, the menu (both places) and the window, when it is open, agree."""
        self.assertEqual(self.lens.cfg["ocr_language"], value)
        self.assertEqual(self.saved[-1]["ocr_language"], value)
        self.assertEqual(self.lens.scanner.ocr_language, value)
        self.assertEqual(self.lens.act_comics.isChecked(), on)
        self.assertEqual([v for v, a in self._radios().items() if a.isChecked()], [value])
        if self.lens.main_window is not None:
            self.assertEqual(self.lens.main_window.ocr_box.currentData(), value)

    def test_the_choices_come_right_after_automatic_in_the_menu_and_the_window(self):
        values = [AUTO, COMICS, COMICS_SOUNDS, "en-US", "ja"]
        radios = self._radios()
        self.assertEqual(list(radios), values)
        self.assertEqual([radios[v].text() for v in (COMICS, COMICS_SOUNDS)],
                         ["Manga and comics (AI reading)", "Manga and comics, with sound effects"])
        window = self.lens.open_window("languages")
        self.assertEqual([window.ocr_box.itemData(i) for i in range(window.ocr_box.count())], values)
        self.assertEqual(window.ocr_box.itemText(1), "Manga and comics (AI reading)")
        self.assertTrue(any("speech bubbles" in label.text() and "offline" in label.text()
                            for label in window.findChildren(QLabel)))

    def test_the_quick_item_is_with_the_languages_and_shows_its_key(self):
        texts = [a.text() for a in self.lens.menu.actions()]
        index = texts.index("Text on the screen is in")
        self.assertEqual(texts[index + 1], "Manga and comics mode\t" + lens_shortcuts.native("Ctrl+Alt+J"))
        self.assertTrue(self.lens.act_comics.isCheckable())
        self.assertFalse(self.lens.act_comics.isChecked())

    def test_on_and_off_go_back_to_the_language_before(self):
        self.lens.open_window("languages")
        self.lens.set_ocr_language("ja")
        self._check("ja", False)
        self.notes.clear()
        self.lens.actions()["comics"]()  # the key
        self._check(COMICS, True)
        self.assertEqual(self.saved[-1]["ocr_before_comics"], "ja")
        self.lens.actions()["comics"]()
        self._check("ja", False)
        self.assertEqual(self.notes, ["Manga and comics mode: on", "Manga and comics mode: off"])

    def test_the_quick_item_turns_it_on_and_off_once_for_each_click(self):
        self.lens.act_comics.trigger()
        self._check(COMICS, True)
        self.lens.act_comics.trigger()
        self._check(AUTO, False)
        self.assertEqual(self.notes, ["Manga and comics mode: on", "Manga and comics mode: off"])

    def test_a_choice_from_the_menu_list_remembers_the_language_too(self):
        self._radios()["en-US"].trigger()
        self._radios()[COMICS_SOUNDS].trigger()
        self._check(COMICS_SOUNDS, True)
        self.assertEqual(self.notes[-1], "Manga and comics mode: on, with sound effects")
        self._radios()[COMICS].trigger()  # from one comics choice to the other: the language before stays
        self._check(COMICS, True)
        self.lens.act_comics.trigger()
        self._check("en-US", False)

    def test_a_choice_in_the_window_remembers_the_language_too(self):
        window = self.lens.open_window("languages")
        self._pick(window, "ja")
        self._pick(window, COMICS)
        self._check(COMICS, True)
        self._pick(window, COMICS_SOUNDS)
        self._check(COMICS_SOUNDS, True)
        self.lens.toggle_comics()
        self._check("ja", False)
        self._pick(window, COMICS)
        self._pick(window, "en-US")  # another language chosen: the mode is off
        self._check("en-US", False)
        self.assertEqual(self.notes[-1], "Reading the screen in en-US")

    def test_the_window_keeps_the_choice_when_the_windows_languages_change(self):
        for value in (COMICS, COMICS_SOUNDS):
            self.installed[:] = ["en-US", "ja"]
            window = self.lens.open_window("languages")
            self._pick(window, value)
            window.hide()
            self.installed[:] = ["ko"]
            before = len(self.notes)
            self.lens.open_window("languages")
            self.assertGreaterEqual(window.ocr_box.findData("ko"), 0)
            self._check_kept(window, value)
            self.assertEqual(len(self.notes), before)  # nothing was chosen again
            self.lens.refresh_menu()
            self._check(value, True)

    def _check_kept(self, window, value):
        self.assertEqual(window.ocr_box.currentData(), value)
        self.assertEqual(self.lens.cfg["ocr_language"], value)

    def test_a_stopped_lens_stays_stopped(self):
        self.lens.stop()
        self.lens.toggle_comics()
        self.assertFalse(self.lens.scanner.running)
        self.assertEqual(self.lens.cfg["ocr_language"], COMICS)
        self.lens.start()
        self.assertEqual(self.lens.scanner.ocr_language, COMICS)

    def test_a_language_removed_from_windows_or_a_bad_saved_one(self):
        self.lens.cfg.update(ocr_language=COMICS, ocr_before_comics=COMICS_SOUNDS)
        self.lens.refresh_menu()
        self.lens.toggle_comics()  # never back into the mode it leaves
        self._check(AUTO, False)
        self.lens.cfg.update(ocr_language=COMICS, ocr_before_comics="fr-FR")  # no longer in the list
        self.lens.refresh_menu()
        self.lens.toggle_comics()
        self.assertEqual(self.lens.cfg["ocr_language"], "fr-FR")
        self.assertFalse(any(a.isChecked() for a in self._radios().values()))
        self.assertFalse(self.lens.act_comics.isChecked())

    def test_resetting_the_languages_page_turns_it_off(self):
        window = self.lens.open_window("languages")
        self.lens.toggle_comics()
        window.reset_page("languages", ask=False)
        self._check(AUTO, False)


class ComicsConfigTest(unittest.TestCase):
    def test_the_language_before_is_automatic_at_first_and_kept_across_restarts(self):
        self.assertEqual(lens_app.DEFAULTS["ocr_before_comics"], AUTO)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "lens.json")
            with mock.patch.object(lens_app, "config_path", return_value=path):
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"ocr_language": "ja"}, f)  # saved by a version without the mode
                cfg = lens_app.load_config()
                self.assertEqual((cfg["ocr_language"], cfg["ocr_before_comics"]), ("ja", AUTO))
                lens_app.save_config(dict(cfg, ocr_language=COMICS, ocr_before_comics="ja"))
                cfg = lens_app.load_config()
                self.assertEqual((cfg["ocr_language"], cfg["ocr_before_comics"]), (COMICS, "ja"))


if __name__ == "__main__":
    unittest.main()
