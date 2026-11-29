# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Mohammad Al-Safadi
"""Takes the README's pictures of the Lens window, the translation window, the capture window and a note on the
screen.

    .venv\\Scripts\\python.exe scripts\\screenshots.py

They are saved in docs/images. Nothing is translated and the settings on this PC are not touched.
"""
import os
import sys
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea  # noqa: E402

from echosub_lens import app_windows, lens_app, lens_scanner, lens_ui  # noqa: E402
from echosub_lens.lens_ocr import Block, Box, Line  # noqa: E402

OUT = os.path.join(ROOT, "docs", "images")
SAMPLE_WINDOWS = [app_windows.AppWindow(1, "Movie.mkv - VLC media player", "vlc"),
                  app_windows.AppWindow(2, "Game", "game")]  # not the windows open on this PC


def settle(app, ms=400):
    from PySide6.QtCore import QElapsedTimer

    timer = QElapsedTimer()
    timer.start()
    while timer.elapsed() < ms:
        app.processEvents()


def block(text, translation, y):
    return Block([Line([(word, Box(10 + 60 * i, y, 55, 20)) for i, word in enumerate(text.split())])],
                 translation=lens_scanner.keep_dash(text, translation))


SAMPLE_CAPTURE = [("Settings saved.", "تم حفظ الإعدادات."),
                  ("Your changes will apply after a restart.", "ستُطبَّق تغييراتك بعد إعادة التشغيل."),
                  ("Restart now?", "إعادة التشغيل الآن؟")]


class SampleTranslator:
    """Translates the sample picture's lines from a list: no network, no model."""
    key = "sample"

    def translate_many(self, texts, target, progress=None):
        known = {" ".join(en.lower().split()): ar for en, ar in SAMPLE_CAPTURE}
        out = []
        for text in texts:
            joined = " ".join(text.lower().split())
            out.append(known.get(joined) or "\n".join(known.get(" ".join(line.lower().split()), line)
                                                      for line in text.splitlines()))
        return out

    def cached(self, text, target):
        return None

    def release(self):
        return False


def sample_capture():
    """A part of a screen with English text on it, as Lens would capture it."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QFont, QImage

    image = QImage(640, 220, QImage.Format_ARGB32)
    image.fill(QColor("#F8FAFC"))
    p = QPainter(image)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.fillRect(QRect(0, 0, 640, 44), QColor("#1E3A5F"))
    font = QFont("Segoe UI")
    font.setPixelSize(20)
    p.setFont(font)
    p.setPen(QColor("white"))
    p.drawText(QRect(20, 0, 600, 44), Qt.AlignVCenter, SAMPLE_CAPTURE[0][0])
    font.setPixelSize(24)
    p.setFont(font)
    p.setPen(QColor("#0F172A"))
    p.drawText(QRect(20, 70, 600, 40), Qt.AlignVCenter, SAMPLE_CAPTURE[1][0])
    p.drawText(QRect(20, 130, 600, 40), Qt.AlignVCenter, SAMPLE_CAPTURE[2][0])
    p.end()
    return image


def capture_window(app, lens):
    """"Capture part of the screen": its window, on a sample picture, read and translated."""
    try:
        from echosub_lens.lens_capture_window import CaptureWindow
    except ImportError:
        print("No capture window yet: capture-window.png not made")
        return
    from PySide6.QtCore import QElapsedTimer

    with mock.patch.object(lens, "translator_for", return_value=SampleTranslator()), \
            mock.patch.object(lens, "release_translator", lambda translator: None):
        window = CaptureWindow(sample_capture(), lens)
        window.show()
        timer = QElapsedTimer()
        timer.start()
        while not getattr(window, "finished", True) and timer.elapsed() < 20000:
            app.processEvents()
        settle(app)
        window.grab().save(os.path.join(OUT, "capture-window.png"))
        window.close()
        settle(app, 100)


def comics():
    """A page drawn here (nobody's comic) read and drawn by the manga and comics mode, before and after."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QFont, QImage, QPolygonF

    from echosub_lens import lens_files, lens_ocr, lens_style

    page = QImage(560, 520, QImage.Format_RGB32)
    p = QPainter(page)
    p.setRenderHint(QPainter.Antialiasing)
    sky = QLinearGradient(0, 0, 0, 520)
    sky.setColorAt(0, QColor("#1E3A5F"))
    sky.setColorAt(1, QColor("#F59E0B"))
    p.fillRect(page.rect(), sky)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#0F172A"))
    for x, y, w in ((0, 330, 110), (100, 270, 90), (185, 360, 120), (300, 300, 80), (375, 250, 100), (470, 340, 90)):
        p.drawRect(x, y, w, 300)
    font = QFont("Comic Sans MS")
    font.setBold(True)
    for area, tail, text in ((QRectF(30, 30, 260, 150), (150, 235), "I HAD NO IDEA THE CITY LOOKED LIKE THIS!"),
                             (QRectF(270, 190, 260, 140), (420, 385), "WAIT UNTIL YOU SEE IT AT NIGHT...")):
        middle = area.center()
        p.setPen(QColor("black"))
        p.setBrush(QColor("white"))
        p.drawPolygon(QPolygonF([QPointF(middle.x() - 15, area.bottom() - 12), QPointF(*tail),
                                 QPointF(middle.x() + 18, area.bottom() - 12)]))
        p.drawEllipse(area)
        p.setPen(Qt.NoPen)
        p.drawEllipse(area.adjusted(2, 2, -2, -2))
        font.setPixelSize(19)
        p.setFont(font)
        p.setPen(QColor("black"))
        p.drawText(area.adjusted(38, 24, -38, -24), Qt.AlignCenter | Qt.TextWordWrap, text)
    p.save()
    p.translate(60, 470)
    p.rotate(-14)
    font.setPixelSize(64)
    p.setFont(font)
    p.setPen(QColor("white"))
    p.drawText(0, 0, "WHOOSH")
    p.restore()
    p.end()

    arabic = {"city": "لم تكن لدي أي فكرة أن المدينة تبدو هكذا!", "night": "انتظر حتى تراها في الليل..."}

    class Sample:
        def translate_many(self, texts, target, progress=None):
            return [next((ar for word, ar in arabic.items() if word in text.lower()), text) for text in texts]

    blocks = lens_files.translate_page(lens_ocr.make_reader(lens_ocr.COMICS), Sample(), page, "ar")
    after = lens_files.render(page, blocks, "ar", lens_style.merged(None))
    both = QImage(2 * page.width() + 20, page.height(), QImage.Format_RGB32)
    both.fill(QColor("white"))
    p = QPainter(both)
    p.drawImage(0, 0, page)
    p.drawImage(page.width() + 20, 0, after)
    p.end()
    both.save(os.path.join(OUT, "comics.png"))


def main():
    os.makedirs(OUT, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    with mock.patch.object(lens_ui.hotkeys.GlobalHotkeys, "enable_keys", return_value=[]), \
            mock.patch.object(lens_ui.LensScanner, "start", lambda scanner: scanner._timer.start()), \
            mock.patch.object(lens_ui.LensScanner, "tick", lambda scanner: None), \
            mock.patch.object(app_windows, "list_windows", return_value=SAMPLE_WINDOWS):
        cfg = dict(lens_app.DEFAULTS, mode="area", area=[200, 600, 1200, 160], target_lang="ar")
        lens = lens_ui.LensApp(app, cfg, lambda c: None, base_cfg={"target_lang": "ar", "translator": "google"})
        lens.activity.tell = lambda text: None
        lens.scanner._timer.start()
        lens._update_state()
        for page in ("translate", "languages", "translator", "appearance", "shortcuts", "about"):
            lens.open_window(page)
            window = lens.main_window
            window.resize(900, 680)
            settle(app)
            for area in window.findChildren(QScrollArea):
                area.verticalScrollBar().setValue(0)
            settle(app, 150)
            window.grab().save(os.path.join(OUT, f"window-{page}.png"))
        window.hide()

        lens.open_movie()
        movie = lens.movie_window
        movie.resize(760, 640)
        settle(app)
        movie.grab().save(os.path.join(OUT, "movie-window.png"))
        movie.hide()

        lens.menu.adjustSize()
        lens.menu.grab().save(os.path.join(OUT, "tray-menu.png"))

        lens.show_text_window(True)
        blocks = [block("- Where are you going?", "- إلى أين أنت ذاهب؟", 10),
                  block("- Home.", "- إلى البيت.", 40),
                  block("Updates, man. Bet it's not compatible.", "التحديثات يا رجل. أراهن أنه غير متوافق.", 70)]
        lens.text_window.show_blocks(blocks, "ar")
        lens.text_window.resize(560, 300)
        settle(app)
        lens.text_window.grab().save(os.path.join(OUT, "translation-window.png"))
        lens.text_window.opacity.setValue(30)
        lens.text_window.transparent.setChecked(True)
        settle(app)
        glass = lens.text_window.grab()
        picture = QPixmap(glass.size())  # over a colourful picture, to show what it looks like
        p = QPainter(picture)
        gradient = QLinearGradient(0, 0, picture.width(), picture.height())
        gradient.setColorAt(0, QColor("#0E7490"))
        gradient.setColorAt(0.5, QColor("#7C3AED"))
        gradient.setColorAt(1, QColor("#F59E0B"))
        p.fillRect(picture.rect(), gradient)
        p.drawPixmap(0, 0, glass)
        p.end()
        picture.save(os.path.join(OUT, "translation-window-transparent.png"))
        lens.text_window.transparent.setChecked(False)
        lens.show_text_window(False)

        capture_window(app, lens)

        lens.busy.set("screen", "Translating… 2 of 3", 66)
        settle(app)
        lens.busy.grab().save(os.path.join(OUT, "progress-note.png"))
        lens.busy.clear()
        lens.stop()
        lens.tray.hide()
        lens.overlay.close()
    comics()
    print("Saved in", OUT)


if __name__ == "__main__":
    main()
