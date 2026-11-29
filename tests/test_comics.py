# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Mohammad Al-Safadi
"""Manga and comics: lines into bubbles, sound effects, capitals, the shape of a bubble, and the neural reader."""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ECHOSUB_LENS_DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "_data"))

import numpy as np  # noqa: E402
from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from echosub_lens import lens_comics, lens_files, lens_ocr, lens_scanner, lens_style, lens_translate  # noqa: E402
from echosub_lens.lens_overlay import BubbleLabel, LensOverlay  # noqa: E402

app = QApplication.instance() or QApplication([])


def line(text, x, y, w, h, slant=0):
    """What the reader finds: four corners, clockwise from the top left; `slant` px lower on the right."""
    return lens_comics.make_line(text, [(x, y), (x + w, y + slant), (x + w, y + h + slant), (x, y + h)])


class TextTest(unittest.TestCase):
    def test_capitals_become_ordinary_writing(self):
        case = lens_comics.sentence_case
        self.assertEqual(case("I HAD NO CLUE..."), "I had no clue...")
        self.assertEqual(case("WHO ARE YOU? I'M LEO! STAY."), "Who are you? I'm leo! Stay.")
        self.assertEqual(case("WAIT... WHAT IF I GO"), "Wait... what if I go")
        self.assertEqual(case("Leo went home"), "Leo went home")  # not in capitals: left as it is
        self.assertEqual(case("倉庫の下に"), "倉庫の下に")
        self.assertEqual(case("42"), "42")

    def test_lines_are_joined_the_way_the_language_is_written(self):
        self.assertEqual(lens_comics.join_lines(["I HAD NO", "CLUE..."]), "I HAD NO CLUE...")
        self.assertEqual(lens_comics.join_lines(["UNDER-", "STAND"]), "UNDERSTAND")
        self.assertEqual(lens_comics.join_lines(["倉庫の下に", "こんな場所が"]), "倉庫の下にこんな場所が")
        self.assertEqual(lens_comics.join_lines(["빨리 여기서", "도망치자"]), "빨리 여기서 도망치자")


class BubbleTest(unittest.TestCase):
    def test_a_bubble_is_one_text_and_two_bubbles_are_two(self):
        lines = [line("I HAD NO", 44, 28, 50, 14), line("CLUE...", 49, 41, 40, 14),
                 line("...THAT", 191, 415, 40, 15), line("THERE WAS A", 176, 429, 71, 12)]
        blocks = lens_ocr.group_blocks(lines)  # the scanner, files and captures all come through here
        self.assertEqual([b.text for b in blocks], ["I had no clue...", "...That there was a"])
        self.assertTrue(all(b.comic for b in blocks))

    def test_pieces_of_one_row_are_put_back_together(self):
        blocks = lens_comics.group_comic([line("WORLD!", 70, 10, 60, 14), line("HELLO", 10, 11, 56, 14),
                                          line("FAR AWAY", 300, 10, 80, 14)])
        self.assertEqual([b.text for b in blocks], ["Hello world!", "Far away"])

    def test_columns_are_read_from_the_right_without_the_reading_aids(self):
        columns = [line("知らなかった", 318, 30, 30, 200), line("倉庫の下に", 402, 30, 32, 160),
                   line("そうこ", 436, 32, 12, 60),  # furigana beside the first column
                   line("こんな場所が", 360, 30, 32, 190)]
        blocks = lens_comics.group_comic(columns)
        self.assertEqual([b.text for b in blocks], ["倉庫の下にこんな場所が知らなかった"])
        self.assertTrue(blocks[0].vertical)
        self.assertAlmostEqual(blocks[0].line_height, 31, delta=2)  # the width of a column, not its height

    def test_sound_effects_are_told_from_dialogue(self):
        dialogue = line("SPACE LIKE THIS UNDER", 150, 440, 122, 14)
        shout = line("NO, WAIT!", 10, 200, 90, 40)
        slanted = line("FUMBLE", 200, 216, 70, 20, slant=14)
        large = line("STEP", 135, 7, 110, 50)
        question = line("WHAT?", 10, 300, 110, 50)
        blocks = lens_comics.group_comic([dialogue, shout, slanted, large, question])
        self.assertEqual({b.text for b in lens_comics.sound_effects(blocks)}, {"Fumble", "Step"})
        # With no dialogue to compare with, a large word stays
        self.assertEqual(lens_comics.sound_effects(lens_comics.group_comic([large])), [])


def page_with_bubble():
    image = QImage(400, 300, QImage.Format_RGB32)
    image.fill(QColor(40, 60, 80))
    p = QPainter(image)
    p.setBrush(QColor("white"))
    p.setPen(QColor("black"))
    p.drawEllipse(QRect(50, 40, 300, 200))
    p.fillRect(QRect(150, 125, 100, 12), QColor("black"))  # the letters
    p.fillRect(QRect(150, 143, 100, 12), QColor("black"))
    p.end()
    return image


def bubble_block(translation=""):
    block = lens_comics.group_comic([line("SOME WORDS", 145, 120, 110, 20), line("MORE WORDS", 145, 140, 110, 20)])[0]
    block.translation = translation
    return block


class RoomTest(unittest.TestCase):
    def test_the_rows_follow_the_shape_of_the_bubble(self):
        block = bubble_block()
        lens_scanner.look_under(block, lens_scanner.image_array(page_with_bubble()))
        self.assertIsNotNone(block.spans)

        def width(y):
            span = block.spans[int(y - block.room.y)]
            return span[1] - span[0] if span else 0
        self.assertGreaterEqual(width(140), 110)
        self.assertLess(block.room.x + block.spans[int(140 - block.room.y)][1], 351)  # never past the outline

    def test_text_on_a_picture_has_no_bubble(self):
        noise = np.random.default_rng(1).integers(0, 255, (300, 400, 3), dtype=np.uint8)
        block = bubble_block()
        lens_scanner.look_under(block, noise)
        self.assertIsNone(block.spans)

    def test_words_are_laid_out_inside_the_shape(self):
        spans = [(50 - min(i, 40), 50 + min(i, 40)) for i in range(100)]  # narrow at the top
        lines = lens_comics.fit_in_bubble("one two three four".split(), lambda t: 6 * len(t), 12, spans, 50, 60, 1)
        self.assertEqual(" ".join(lines), "one two three four")
        too_long = ["enormously-long-word"]
        self.assertIsNone(lens_comics.fit_in_bubble(too_long, lambda t: 6 * len(t), 12, spans, 50, 60, 1))
        self.assertIsNone(lens_comics.fit_in_bubble(["a"], len, 12, [None] * 100, 50, 60, 1))

    def test_the_translation_keeps_the_bubble(self):
        image = page_with_bubble()
        block = bubble_block("لم يكن لدي أدنى فكرة")
        lens_scanner.look_under(block, lens_scanner.image_array(image))
        overlay = LensOverlay()
        overlay.resize(400, 300)
        overlay.show_blocks([block], "ar")
        self.assertIsInstance(overlay.labels[0], BubbleLabel)
        overlay.close()
        drawn = lens_files.render(image, [block], "ar", lens_style.merged(None))
        self.assertEqual(drawn.pixelColor(5, 5), image.pixelColor(5, 5))
        self.assertEqual(drawn.pixelColor(147, 122).name(), "#ffffff")
        # A background of the user's own is drawn as a box
        overlay = LensOverlay(dict(lens_style.DEFAULT_STYLE, background="#112233"))
        overlay.resize(400, 300)
        overlay.show_blocks([block], "ar")
        self.assertNotIsInstance(overlay.labels[0], BubbleLabel)
        overlay.close()


class FakeEngine:
    """Finds the same boxes every time; reads each crop with `texts`, one after the other."""

    def __init__(self, boxes, readings):
        self.boxes, self.readings, self.sizes = boxes, list(readings), []

    def __call__(self, part, **kwargs):
        return SimpleNamespace(boxes=np.array(self.boxes, np.float32) if self.boxes else None)

    def recognize_txt(self, crops):
        self.sizes += [crop.shape[0] for crop in crops]
        found = [self.readings.pop(0) for _ in crops]
        return SimpleNamespace(txts=[t for t, _ in found], scores=[s for _, s in found])


def box(x, y, w, h):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def blank(width, height):
    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(QColor("white"))
    return image


class ReaderTest(unittest.TestCase):
    def test_small_pictures_are_enlarged_and_the_boxes_come_back(self):
        engine = FakeEngine([box(80, 40, 120, 24)], [("HELLO", 0.99)])
        reader = lens_comics.ComicReader(engine=engine, korean=FakeEngine([], []))
        found = reader.read(blank(300, 200))[0]
        self.assertEqual((found.box.x, found.box.y, found.box.w), (40, 20, 60))  # read at twice the size

    def test_korean_is_read_by_its_own_model_and_drawings_are_dropped(self):
        engine = FakeEngine([box(10, 10, 200, 20), box(10, 60, 200, 20), box(10, 100, 200, 20)],
                            [("", 0.0), ("景", 0.4), ("SURE", 0.99)])
        korean = FakeEngine([], [("몰랐어", 0.98), ("x", 0.3)])
        reader = lens_comics.ComicReader(engine=engine, korean=korean)
        self.assertEqual([item.text for item in reader.read(blank(1000, 600))], ["몰랐어", "SURE"])

    def test_a_lost_space_is_found_in_a_smaller_reading(self):
        engine = FakeEngine([box(10, 10, 400, 40), box(10, 80, 400, 40)],
                            [("LIKE THISUNDER", 0.97), ("UNDERSTANDING", 0.99),
                             ("LIKE THIS UNDER", 0.9), ("UNDER STANDINC", 0.9)])
        reader = lens_comics.ComicReader(engine=engine, korean=FakeEngine([], []))
        self.assertEqual([item.text for item in reader.read(blank(1000, 600))], ["LIKE THIS UNDER", "UNDERSTANDING"])
        self.assertEqual(engine.sizes[-2:], [lens_comics.SMALL_LINE] * 2)

    def test_nothing_found(self):
        reader = lens_comics.ComicReader(engine=FakeEngine([], []), korean=FakeEngine([], []))
        self.assertEqual(reader.read(blank(500, 400)), [])
        self.assertEqual(reader.read(blank(5, 5)), [])

    def test_a_long_page_is_read_in_slices_that_share_no_text(self):
        for width, height in ((288, 2000), (800, 15000), (1920, 1080), (1000, 1500)):
            parts = lens_comics.slices(width, height)
            self.assertEqual(parts[0][0], 0)
            self.assertEqual(parts[-1][1], height)
            self.assertEqual(parts[0][2], 0)
            self.assertEqual(parts[-1][3], height)
            for before, after in zip(parts, parts[1:]):
                self.assertEqual(before[3], after[2])  # every row belongs to one slice
                self.assertLess(after[0], before[1])   # and the slices overlap
        self.assertEqual(len(lens_comics.slices(1920, 1080)), 1)
        self.assertGreater(len(lens_comics.slices(288, 2000)), 3)

    def test_the_choice_of_reader(self):
        with mock.patch.object(lens_comics, "ComicReader") as comic, mock.patch.object(lens_ocr, "Reader") as windows:
            lens_ocr.make_reader(lens_ocr.COMICS)
            comic.assert_called_with(sounds=False)
            lens_ocr.make_reader(lens_ocr.COMICS_SOUNDS)
            comic.assert_called_with(sounds=True)
            windows.assert_not_called()
            lens_ocr.make_reader("en-US", skip=("ar",))
            windows.assert_called_with("en-US", skip=("ar",))


class SourceLanguageTest(unittest.TestCase):
    def test_the_offline_translator_is_told_the_language(self):
        source = lens_translate.source_of
        self.assertEqual(source("倉庫の下に"), "ja")
        self.assertEqual(source("我不知道"), "zh")
        self.assertEqual(source("몰랐어"), "ko")
        self.assertEqual(source("Привет"), "ru")
        self.assertEqual(source("Hello 東京"), "en")
        self.assertEqual(source("123"), "en")

    def test_each_language_is_a_pass_of_its_own_and_the_order_is_kept(self):
        calls = []

        class Offline:
            def translate_many(self, texts, source, target):
                calls.append((source, list(texts)))
                return [f"{source}:{t}" for t in texts]

        translator = lens_translate.LensTranslator("nllb-600m", factory=lambda key, device: Offline())
        self.assertEqual(translator.translate_many(["Hello", "몰랐어", "World"], "ar"),
                         ["en:Hello", "ko:몰랐어", "en:World"])
        self.assertEqual(sorted(calls), [("en", ["Hello", "World"]), ("ko", ["몰랐어"])])


if __name__ == "__main__":
    unittest.main()
