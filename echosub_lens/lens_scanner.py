# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Mohammad Al-Safadi
"""EchoSub Lens: watching an area of the screen, and reading + translating it when it changes.

The area is photographed a few times a second on the Qt thread (cheap). A tiny grey thumbnail tells
whether anything changed. While the picture is still moving (scrolling, a page loading) the old
translations are taken away; once it settles, a worker thread reads the text and translates it.

The translations show in screenshots (so screen sharing shows them too), which means Lens's own
photos contain them. Where a translation lies is left out of the comparison, the text is only ever
read from a photo without translations, and every few seconds Lens leaves them out of one photo (they
stay on the screen) to see whether the page underneath changed. If it did, that photo is read again
in the background while the old translations stay; identical results are not drawn again.
"""
import logging
import queue
import threading
import time

import numpy as np
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QImage

from . import lens_capture, lens_ocr, lens_translate
from .lens_comics import colour_around, find_room

log = logging.getLogger(__name__)

THUMB = (192, 108)
PIXEL_CHANGE = 24        # grey levels a thumbnail pixel must move to count as changed
CHANGED_SHARE = 0.002    # share of changed thumbnail pixels that means "the screen changed"
MAX_WAIT = 0.6           # s: read a picture that never settles (a video) at least this often
MIN_VISIBLE = 0.05       # below this share of the area left uncovered, only looking underneath tells
EDGE = 3                 # px: a block this close to the left or right side may be a word cut in two
FRAGMENT = 0.2           # ... and if it is narrower than this share of the area, it is left out


FAST_MS = 120            # ms between photos while the screen settles: a change is read as soon as it is still
TYPING_WINDOW = 2.0      # s: text that grew from what was read this recently is still being written out
TYPING_ROUNDS = 8        # ... but after this many reads in a row it is translated anyway (a growing log)


class Unsettled(list):
    """Translated blocks of a photo in which some text was still being written out (left out for now)."""


class TypingWatch:
    """Remembers what the last read found, to tell text still being written out (a game's dialogue)."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._last, self._when, self._rounds = [], 0.0, 0

    def growing(self, blocks):
        """Texts of `blocks` that are a longer copy of text read a moment ago."""
        now = self._clock()
        recent = self._last if now - self._when < TYPING_WINDOW else []
        found = {b.text for b in blocks
                 if any(len(p) >= 3 and len(b.text) > len(p) and b.text.startswith(p) for p in recent)}
        self._rounds = self._rounds + 1 if found else 0
        if self._rounds > TYPING_ROUNDS:
            found, self._rounds = set(), 0
        self._last, self._when = [b.text for b in blocks], now
        return found


def inside(box, rects):
    """Whether the middle of `box` lies in one of `rects` ((x, y, w, h), photo pixels)."""
    cx, cy = box.x + box.w / 2, box.y + box.h / 2
    return any(x <= cx <= x + w and y <= cy <= y + h for x, y, w, h in rects)


def _grey(image):
    small = image.convertToFormat(QImage.Format_Grayscale8)
    stride = small.bytesPerLine()
    data = np.frombuffer(bytes(small.constBits()), np.uint8)[: stride * small.height()]
    return data.reshape(small.height(), stride)[:, : small.width()]


def has_contrast(image):
    """Not a blank or nearly one-colour picture (where a second read would find nothing either)."""
    return image.width() > 8 and image.height() > 8 and float(np.std(_grey(thumbnail_image(image)))) > 12


def thumbnail_image(image):
    return image.scaled(THUMB[0], THUMB[1], Qt.IgnoreAspectRatio, Qt.FastTransformation)


def binarized(image):
    """Black text on white (Otsu's threshold; light text on a dark background is turned around)."""
    grey = _grey(image)
    histogram = np.bincount(grey.ravel(), minlength=256).astype(np.float64)
    total = grey.size
    levels = np.arange(256)
    weight = np.cumsum(histogram)
    mean = np.cumsum(histogram * levels)
    with np.errstate(divide="ignore", invalid="ignore"):
        between = (mean[-1] * weight / total - mean) ** 2 / (weight * (total - weight))
    threshold = int(np.nanargmax(between))
    black_white = np.where(grey > threshold, 255, 0).astype(np.uint8)
    if np.mean(black_white) < 128:  # mostly dark: the text is the light part
        black_white = 255 - black_white
    out = QImage(black_white.tobytes(), black_white.shape[1], black_white.shape[0], black_white.shape[1],
                 QImage.Format_Grayscale8)
    return out.copy()


def thumbnail(image):
    small = image.scaled(THUMB[0], THUMB[1], Qt.IgnoreAspectRatio, Qt.FastTransformation)
    small = small.convertToFormat(QImage.Format_Grayscale8)
    stride = small.bytesPerLine()
    data = np.frombuffer(bytes(small.constBits()), np.uint8)[: stride * small.height()]
    return data.reshape(small.height(), stride)[:, : small.width()].astype(np.int16)


def changed(a, b, hidden=None):
    """Whether two thumbnails differ, leaving out the `hidden` cells (where translations are drawn)."""
    if a is None or b is None or a.shape != b.shape:
        return True
    diff = np.abs(a - b) > PIXEL_CHANGE
    if hidden is None or not hidden.any():
        return float(np.mean(diff)) > CHANGED_SHARE
    visible = ~hidden
    count = int(visible.sum())
    if count < MIN_VISIBLE * hidden.size:
        return False
    return int((diff & visible).sum()) / count > CHANGED_SHARE


def thumb_mask(rects, width, height):
    """Thumbnail cells under `rects` (QRects in an area `width` × `height` logical pixels), one cell wider."""
    if not rects:
        return None
    mask = np.zeros((THUMB[1], THUMB[0]), bool)
    sx, sy = THUMB[0] / max(width, 1), THUMB[1] / max(height, 1)
    for r in rects:
        x0, y0 = max(int(r.x() * sx) - 1, 0), max(int(r.y() * sy) - 1, 0)
        x1, y1 = int(np.ceil((r.x() + r.width()) * sx)) + 1, int(np.ceil((r.y() + r.height()) * sy)) + 1
        mask[y0:y1, x0:x1] = True
    return mask


def image_array(image):
    """RGB pixels of a QImage as a numpy array (height, width, 3)."""
    image = image.convertToFormat(QImage.Format_RGB888)
    stride = image.bytesPerLine()
    data = np.frombuffer(bytes(image.constBits()), np.uint8)[: stride * image.height()]
    return data.reshape(image.height(), stride)[:, : image.width() * 3].reshape(image.height(), image.width(), 3)


def keep_dash(text, translation):
    """A dialogue line keeps its dash ("- Where to?" -> "- إلى أين؟"); translators often drop it."""
    if not translation or not lens_ocr.spoken_line(text):
        return translation
    translation = translation.strip().lstrip(RLM)
    if not lens_ocr.spoken_line(translation):
        translation = "- " + translation
    # Right-to-left text: a mark before the dash puts it on the right, where an Arabic line starts
    return RLM + translation if _right_to_left(translation) else translation


RLM = "‏"  # right-to-left mark


def _right_to_left(text):
    import unicodedata

    for ch in text:
        kind = unicodedata.bidirectional(ch)
        if kind in ("R", "AL"):
            return True
        if kind == "L":
            return False
    return False


def cut_at_edge(block, width):
    """A short piece of text touching the side of the area: most likely part of a word or line cut off."""
    box = block.box
    touches = box.x <= EDGE or box.right >= width - EDGE
    return touches and box.w < FRAGMENT * width


def colors_of(pixels, box):
    """(background, text colour) for a block: the commonest colour under it, and black or white on it."""
    h, w = pixels.shape[:2]
    x0, y0 = max(int(box.x), 0), max(int(box.y), 0)
    x1, y1 = min(int(box.right) + 1, w), min(int(box.bottom) + 1, h)
    if x1 <= x0 or y1 <= y0:
        return (255, 255, 255), (0, 0, 0)
    region = pixels[y0:y1, x0:x1].reshape(-1, 3)
    background = tuple(int(v) for v in np.median(region, axis=0))
    return background, readable_on(background)


def readable_on(background):
    """Black or white, whichever is read better on `background`."""
    luminance = 0.299 * background[0] + 0.587 * background[1] + 0.114 * background[2]
    return (0, 0, 0) if luminance > 140 else (255, 255, 255)


def look_under(block, pixels):
    """What is under a block: its colours and, in a comic, how much of the bubble is empty around the text."""
    if not getattr(block, "comic", False):
        block.background, block.foreground = colors_of(pixels, block.box)
        return
    block.background = colour_around(pixels, block)
    block.foreground = readable_on(block.background)
    find_room(pixels, block)


class LensScanner(QObject):
    """Emits `result(blocks)` with translated blocks, `stale()` when they no longer match the screen."""
    result = Signal(object)
    stale = Signal()
    status = Signal(str)
    working = Signal(bool)  # True while a photo is being read and translated
    progress = Signal(str, int)  # what the worker is doing, and how far it got (0-100)
    _done = Signal(int, object, object)

    def __init__(self, interval_ms=400):
        super().__init__()
        self.area = None             # (QScreen, QRect relative to that screen)
        self.target = "ar"
        self.ocr_language = lens_ocr.AUTO
        self.translator = None       # lens_translate.LensTranslator
        self.covered = lambda: []    # QRects of the area where a photo shows a translation
        self.peeking = lambda on: None  # leaves the translations out of photos (True) and back (False)
        self.paused = lambda: False  # True while somebody selects or copies a translation
        self.blocked = lambda: []    # QRects of the area under Lens's own windows (left alone, not read)
        self.capturer = lens_capture.Capturer()
        self.idle_ms = interval_ms   # ms between photos while nothing changes
        self._reread_due = False
        self.peek_every = 1.0        # s between looks under the translations; 0: never
        self.trim_edges = False      # leave out words cut by the sides (the lens around the mouse)
        self.generation = 0
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.tick)
        self._previous = None        # thumbnail of the last photo
        self._submitted = None       # thumbnail of the photo whose translations are (being) shown
        self._showing = False
        self._last_blocks = None     # the translations of that photo
        self._changing_since = None
        self._busy = False
        self._settled = None         # a photo with the translations in it that shows the page as read
        self._last_clean = 0.0       # when a photo without translations was last taken
        self._jobs = queue.Queue(maxsize=1)
        self._done.connect(self._finished)
        threading.Thread(target=self._work, name="lens-worker", daemon=True).start()

    # ---- control -------------------------------------------------------------
    @property
    def running(self):
        return self._timer.isActive()

    def set_interval(self, ms):
        self.idle_ms = ms
        self._timer.setInterval(ms)

    def start(self):
        self.restart()
        self._timer.start()
        QTimer.singleShot(0, self.tick)

    def stop(self):
        self._timer.stop()
        self.restart()

    def restart(self):
        """Forget what was read (new area, language or translator): everything is read again."""
        self.generation += 1
        self._previous = self._submitted = self._settled = self._last_blocks = None
        self._changing_since = None
        self._reread_due = False
        if self._showing:
            self._showing = False
            self.stale.emit()

    def scale(self):
        """Photo pixels per logical pixel of the area (1.25 on a screen scaled to 125 %)."""
        return self.area[0].devicePixelRatio() if self.area else 1.0

    # ---- the Qt thread: photograph, compare, hand over ----------------------
    def grab(self):
        screen, rect = self.area
        return self.capturer.grab(screen, rect)

    def tick(self):
        self._tick()
        # Look again soon while the screen is settling, or while the worker waits for a fresh photo
        fast = self._changing_since is not None or self._reread_due
        interval = min(FAST_MS, self.idle_ms) if fast else self.idle_ms
        if self._timer.interval() != interval:
            self._timer.setInterval(interval)

    def _tick(self):
        if self.area is None or self.translator is None or self.paused():
            return
        rect = self.area[1]
        covered = self.covered()
        hidden = thumb_mask(covered + self.blocked(), rect.width(), rect.height())
        image = self.grab()
        if image.isNull():
            return
        now = time.monotonic()
        if not covered:
            self._last_clean = now
        thumb = thumbnail(image)
        moving = changed(thumb, self._previous, hidden)
        self._previous = thumb
        if not changed(thumb, self._submitted, hidden) or not changed(thumb, self._settled, hidden):
            self._changing_since = None
            if not self._showing and self._last_blocks is not None and not self._busy:
                self._showing = True  # back to what was translated (a hover or a menu went away)
                self.result.emit(self._last_blocks)
            elif self._busy:
                pass
            elif self._reread_due:
                self._reread_due = False  # text was still being written out: read the same place again
                self._read(covered, thumb, image, force=True)
            elif covered and self.peek_due(now):
                self._read(covered, thumb, image)  # did the page under the translations change?
            return
        # The translations stay on the screen until the new ones are ready: a video moving behind a
        # subtitle must not make them blink
        if self._changing_since is None:
            self._changing_since = now
        if (moving and now - self._changing_since < MAX_WAIT) or self._busy:
            return
        self._changing_since = None
        self._read(covered, thumb, image)

    def _read(self, covered, thumb, image, force=False):
        """Hand the page over to be read, never a photo with Lens's own translations in it."""
        if covered:
            settled = thumb
            image = self.grab_clean()
            self._last_clean = time.monotonic()
            if image is None or image.isNull():
                return
            thumb = thumbnail(image)
            if not force and not changed(thumb, self._submitted):
                self._settled = settled  # only the translations changed the photo: it shows the same page
                return
        self._submit(thumb, image)

    def _submit(self, thumb, image):
        self._busy = True
        self.working.emit(True)
        self._submitted = thumb
        self._settled = None
        scale = self.scale()
        blocked = [(r.x() * scale, r.y() * scale, r.width() * scale, r.height() * scale) for r in self.blocked()]
        self._jobs.put((self.generation, image, self.target, self.ocr_language, self.translator,
                        self.trim_edges, blocked))

    def peek_due(self, now):
        return bool(self.peek_every) and now - self._last_clean >= self.peek_every

    def grab_clean(self):
        """A photo of the page under the translations, which stay on the screen: Windows leaves them out
        of the photo for the few milliseconds it takes."""
        self.peeking(True)
        try:
            screen, rect = self.area
            return self.capturer.grab(screen, rect, clean=True)
        finally:
            self.peeking(False)

    def _finished(self, generation, blocks, error):
        self._busy = False
        self.working.emit(False)
        if generation != self.generation or not self.running:
            return
        if error:
            self._submitted = None  # try again on the next tick
            self.status.emit(error)
            return
        if isinstance(blocks, Unsettled):
            self._reread_due = True  # some text was still being written out: look again in a moment
        self._last_blocks = blocks
        self._showing = True
        self.result.emit(blocks)

    # ---- the worker thread: read and translate -----------------------------
    def _work(self):
        reader, reader_key = None, None
        typing = TypingWatch()
        while True:
            generation, image, target, language, translator, trim_edges, blocked = self._jobs.get()
            try:
                if reader is None or (language, target) != reader_key:
                    # The language translated into is not read: what is in it stays as it is anyway
                    reader, reader_key = lens_ocr.make_reader(language, skip=(target,)), (language, target)
                started = time.monotonic()
                blocks = self.process(reader, translator, image, target, trim_edges, self.progress.emit, blocked,
                                      typing)
                log.debug("Read and translated %d blocks in %.2f s", len(blocks), time.monotonic() - started)
                self._done.emit(generation, blocks, None)
            except Exception as e:
                log.exception("Lens could not read or translate the screen")
                self._done.emit(generation, [], str(e) or e.__class__.__name__)

    @staticmethod
    def process(reader, translator, image, target, trim_edges=False, report=lambda text, percent: None,
                blocked=(), typing=None):
        """The translated blocks of `image`; an Unsettled list when some text was still being written out."""
        report("Reading the screen…", 5)
        lines = reader.read(image)
        if len(lines) < 2 and getattr(reader, "second_look", True) and has_contrast(image):
            # Little or nothing read: try once more in black and white
            lines = max(lines, reader.read(binarized(image)), key=len)
        blocks = [b for b in lens_ocr.group_blocks(lines)
                  if lens_ocr.worth_translating(b.text) and not lens_translate.already_in(b.text, target)
                  and not (trim_edges and cut_at_edge(b, image.width())) and not inside(b.box, blocked)]
        growing = typing.growing(blocks) if typing is not None else set()
        if growing:
            blocks = [b for b in blocks if b.text not in growing]
        report(f"Translating {len(blocks)} pieces of text…", 30)

        def translated(done, total):
            report(f"Translating… {done} of {total}", 30 + 70 * done // max(total, 1))
        translations = translator.translate_many([b.text for b in blocks], target, progress=translated)
        pixels = image_array(image) if blocks else None
        for block, translation in zip(blocks, translations):
            block.translation = keep_dash(block.text, translation)
            look_under(block, pixels)
        result = [b for b in blocks if b.translation and b.translation.strip() != b.text.strip()]
        report(f"Done: {len(result)} translated on the screen" if result else "Done: no text to translate here",
               100)
        return Unsettled(result) if growing else result
