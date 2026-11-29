# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Mohammad Al-Safadi
"""EchoSub Lens: the see-through window that lays each translation over the text it translates.

Clicks go straight through it to the page or program underneath. While Ctrl is held (or "select
mode" is on) the translations themselves take the mouse: select a word or a sentence and copy it.
It shows in screenshots and screen sharing (Discord, Teams, OBS) unless the user hides it there.
"""
import ctypes
import math
import sys

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QKeySequence, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QLabel, QMenu, QWidget

from . import languages, lens_style
from .lens_comics import fit_in_bubble

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
WDA_NONE = 0x00
WDA_EXCLUDEFROMCAPTURE = 0x11
MIN_FONT_PX = 9
READABLE_PX = 12      # small print is translated a little larger when there is room
FONT_FAMILY = "Segoe UI"
FRAME_MARGIN = 4      # the lens frame is drawn just outside the area Lens reads, never inside it
FRAME_COLOR = QColor(79, 195, 247, 200)


def _font(family, px, bold=False):
    font = QFont(family)
    font.setPixelSize(max(int(px), MIN_FONT_PX))
    font.setBold(bool(bold))
    return font


def fit_font_px(text, width, height, start_px, family=FONT_FAMILY, minimum=MIN_FONT_PX, bold=False):
    """The largest pixel size, up to `start_px`, at which `text` wrapped to `width` fits in `height`."""
    px = max(int(start_px), minimum)
    while True:
        needed = QFontMetrics(_font(family, px, bold)).boundingRect(
            QRect(0, 0, max(int(width), 1), 100_000), Qt.TextWordWrap, text).height()
        if needed <= height or px <= minimum:
            return px
        px -= 1


def fit_line_px(text, width, height, start_px, family=FONT_FAMILY, minimum=MIN_FONT_PX, bold=False):
    """The largest pixel size, up to `start_px`, at which `text` fits on one line `width` × `height`."""
    px = max(int(start_px), minimum)
    while px > minimum:
        metrics = QFontMetrics(_font(family, px, bold))
        if metrics.horizontalAdvance(text) <= width and metrics.height() <= height:
            break
        px -= 1
    return px


def fit_words_px(text, width, height, start_px, family=FONT_FAMILY, bold=False, minimum=MIN_FONT_PX):
    """Like fit_font_px, and no word is wider than `width` (Qt would cut it)."""
    px = fit_font_px(text, width, height, start_px, family, bold=bold)
    words = text.split()
    while px > minimum:
        metrics = QFontMetrics(_font(family, px, bold))
        if all(metrics.horizontalAdvance(word) <= width for word in words):
            break
        px -= 1
    return px


COMIC_MIN_WIDTH = 64  # px: the least a translated bubble is wide


def split_like(text, count):
    """`text` in `count` lines of about the same length, the way the original was (a subtitle of two lines
    stays two lines); text that already has its own line breaks, or too few words, is left as it is."""
    words = text.split()
    if count < 2 or "\n" in text or len(words) < count:
        return text
    target = len(" ".join(words)) / count
    lines, current = [], []
    for index, word in enumerate(words):
        left = len(words) - index  # words still to place, one at least for each line still to come
        if current and len(lines) < count - 1 and (len(" ".join(current + [word])) > target * 1.1
                                                   or left <= count - 1 - len(lines)):
            lines.append(" ".join(current))
            current = []
        current.append(word)
    lines.append(" ".join(current))
    return "\n".join(lines)


RLM, LRM = "\u200f", "\u200e"  # right-to-left and left-to-right marks: invisible, they set a line's direction


def directed(text, rtl):
    """Every line starts with a direction mark. Without one, Qt takes a line's direction from its first letter:
    an Arabic line that starts with an English word ("Windows هو ...") would be laid out left to right."""
    mark = RLM if rtl else LRM
    return "\n".join(mark + line.lstrip(RLM + LRM) for line in text.split("\n"))


def _css(rgb, alpha=255):
    return f"rgba({rgb[0]}, {rgb[1]}, {rgb[2]}, {alpha})"


class BlockLabel(QLabel):
    """One translated block. Selectable; right-click offers to copy it, its original or everything."""

    def __init__(self, parent, block, rtl, style, copy_all):
        super().__init__(block.translation, parent)
        self.block = block
        self._copy_all = copy_all
        self.menu_open = False
        self.setTextFormat(Qt.PlainText)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.setLayoutDirection(Qt.RightToLeft if rtl else Qt.LeftToRight)
        # Absolute: in a right-to-left label Qt would otherwise turn "right" into left (and left into right)
        self.setAlignment(Qt.AlignAbsolute | (Qt.AlignRight if rtl else Qt.AlignLeft) | Qt.AlignVCenter)
        self.setToolTip(block.text)
        background, foreground = lens_style.colors(style, block.background, block.foreground)
        self.setStyleSheet(f"QLabel {{ background: {_css(background, round(255 * style['opacity']))}; "
                           f"color: {_css(foreground)}; padding: 0px 2px; "
                           f"border-radius: {int(style['radius'])}px; }}")

    def mousePressEvent(self, event):
        self.window().activateWindow()  # take the keyboard, so Ctrl+C copies the selection
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Copy) and self.hasSelectedText():
            _copy(self.selectedText())
            return
        super().keyPressEvent(event)

    def _menu(self, pos):
        menu = QMenu(self)
        selected = self.selectedText()
        if selected:
            menu.addAction("Copy selection", lambda: _copy(selected))
        menu.addAction("Copy this translation", lambda: _copy(self.block.translation))
        menu.addAction("Copy the original text", lambda: _copy(self.block.text))
        menu.addSeparator()
        menu.addAction("Copy all translations", self._copy_all)
        self.menu_open = True
        try:
            menu.exec(self.mapToGlobal(pos))
        finally:
            self.menu_open = False


class BubbleLabel(BlockLabel):
    """The translation of a speech bubble: only the original's letters are painted over, so the bubble keeps
    its shape."""

    def __init__(self, parent, block, rtl, style, copy_all, covers):
        super().__init__(parent, block, rtl, style, copy_all)
        self._covers = covers
        background, foreground = lens_style.colors(style, block.background, block.foreground)
        self._colour = QColor(*background, round(255 * style["opacity"]))
        self.setWordWrap(False)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet(f"QLabel {{ background: transparent; color: {_css(foreground)}; padding: 0px; }}")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.setFillRule(Qt.WindingFill)
        for rect in self._covers:
            path.addRoundedRect(rect, 3, 3)
        painter.fillPath(path, self._colour)
        painter.end()
        super().paintEvent(event)


def _copy(text):
    """Without the invisible direction marks: they would follow the text into a search box or a file name."""
    QGuiApplication.clipboard().setText(text.replace(RLM, "").replace(LRM, ""))


class LensOverlay(QWidget):
    """Covers the translated area exactly. `show_blocks()` draws translations; `clear()` removes them."""

    def __init__(self, style=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle("EchoSub Lens")
        self.style = lens_style.merged(style)
        self.interactive = False
        self.capture_hidden = False   # True: left out of screenshots and screen sharing
        self.peeking = False          # True for a moment while Lens looks at the page underneath
        self.labels = []
        self._blocks, self._target = [], None
        self._scale = 1.0
        self.frame = False            # a thin frame around the area (the lens that follows the mouse)
        self._margin = 0

    # ---- placement ---------------------------------------------------------
    def cover(self, rect, scale, frame=False):
        """Lie over `rect` (global logical pixels); OCR boxes arrive in pixels `scale` times larger.

        With `frame`, the window is a little larger than `rect` and the frame is drawn in that margin,
        so the photos Lens takes of `rect` never contain it.
        """
        self._scale = scale or 1.0
        self.frame = frame
        self._margin = FRAME_MARGIN if frame else 0
        m = self._margin
        outer = rect.adjusted(-m, -m, m, m)
        if self.geometry() != outer:
            self.setGeometry(outer)
        self.update()
        if not self.isVisible():
            self.show()
            self._apply_styles()

    def paintEvent(self, event):
        if not self.frame:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(FRAME_COLOR, 2))
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 5, 5)
        p.end()

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_styles()

    # ---- content -----------------------------------------------------------
    def clear(self):
        self._blocks = []
        self._remove_labels()

    def _remove_labels(self):
        for label in self.labels:
            label.hide()
            label.deleteLater()
        self.labels = []

    def set_style(self, style):
        """New font, size or colours: what is on the screen is drawn again at once."""
        self.style = lens_style.merged(style)
        if self._blocks:
            self.show_blocks(self._blocks, self._target, redraw=True)

    def show_blocks(self, blocks, target, redraw=False):
        """Replace what is shown with `blocks` (lens_ocr.Block with .translation set)."""
        if self.labels and not redraw and target == self._target and self._same(blocks):
            self._blocks = list(blocks)
            return  # the same translations in the same places: drawing them again would only flicker
        self._remove_labels()
        self._blocks, self._target = list(blocks), target
        direction = self.style.get("direction", "auto")
        rtl = target in languages.RTL if direction not in ("rtl", "ltr") else direction == "rtl"
        self.labels = [self._place(block, rtl) for block in self._blocks if block.translation]

    def _same(self, blocks):
        def key(items):
            return [(b.translation, round(b.box.x / 4), round(b.box.y / 4), round(b.box.w / 4), round(b.box.h / 4))
                    for b in items if b.translation]
        return key(blocks) == key(self._blocks)

    def _place(self, block, rtl):
        if getattr(block, "comic", False):
            return self._place_comic(block, self._target in languages.RTL)  # centred: no side to choose
        style, s = self.style, self._scale
        family, bold = style["font_family"], style["bold"]
        scale = style["size_scale"] / 100
        fixed = style["size_mode"] == "fixed"
        box = block.box
        x, y, w, h = box.x / s, box.y / s, box.w / s, box.h / s
        pad = max(2.0, 0.15 * block.line_height / s)
        x, w, h = x - pad, max(w + 2 * pad, 24), h + pad
        if fixed:
            start_px = int(style["font_px"])
        else:
            start_px = max(block.line_height / s * 1.05, READABLE_PX) * scale
        one_line = len(block.lines) == 1  # a label or a button: kept on one line, a little wider if need be
        text = block.translation if one_line else split_like(block.translation, len(block.lines))
        text = directed(text, rtl)
        if one_line:
            natural = QFontMetrics(_font(family, start_px, bold)).horizontalAdvance(block.translation) + 8
            w = max(w, min(natural, w * (3 if fixed else 1.6), self.width() - 2 * self._margin - x))
        if fixed:
            px = start_px
        elif one_line:
            px = fit_line_px(block.translation, w - 6, h * 1.3 * scale, start_px, family, bold=bold)
        else:
            px = fit_font_px(text, w - 4, h * scale, start_px, family, bold=bold)
        label = BlockLabel(self, block, rtl, style, self.copy_all)
        label.setText(text)
        label.setWordWrap(not one_line or fixed)
        label.setFont(_font(family, px, bold))
        needed = label.heightForWidth(int(w)) if label.wordWrap() else label.sizeHint().height()
        height = max(box.h / s + pad, needed)  # rather grow than cut words off
        label.setGeometry(int(x + self._margin), int(y - pad / 2 + self._margin), int(w), int(height))
        label.show()
        return label

    def _place_comic(self, block, rtl):
        """A bubble: the translation in the middle of it, its lines following the bubble's shape, as large as
        they fit and never much larger than the original's letters. Only the letters are painted over. Text on
        a picture, or a look of the user's own, gets a plain box."""
        style, s = self.style, self._scale
        family, bold, box, m = style["font_family"], style["bold"], block.box, self._margin
        start_px = max(block.line_height / s * 1.2, READABLE_PX) * style["size_scale"] / 100
        fixed = style["size_mode"] == "fixed"
        sizes = [int(style["font_px"])] if fixed else range(int(start_px), MIN_FONT_PX - 1, -1)
        if block.spans and style["background"] == lens_style.AUTO:
            room = block.room
            centre_x, centre_y = box.x + box.w / 2 - room.x, box.y + box.h / 2 - room.y
            for px in sizes:
                metrics = QFontMetrics(_font(family, px, bold))
                lines = fit_in_bubble(block.translation.split(), lambda text: metrics.horizontalAdvance(text) * s,
                                      metrics.lineSpacing() * s, block.spans, centre_x, centre_y, 0.2 * px * s)
                if lines is None:
                    continue
                wide = max(metrics.horizontalAdvance(line) for line in lines) + 8
                tall = metrics.lineSpacing() * len(lines) + 2
                middle = QPointF((box.x + box.w / 2) / s, (box.y + box.h / 2) / s)
                around = QRectF(box.x / s - 2, box.y / s - 2, box.w / s + 4, box.h / s + 4).united(
                    QRectF(middle.x() - wide / 2, middle.y() - tall / 2, wide, tall)).toAlignedRect()
                # The middle of the label is the middle of the text
                half_w = max(middle.x() - around.left(), around.right() + 1 - middle.x())
                half_h = max(middle.y() - around.top(), around.bottom() + 1 - middle.y())
                place = QRectF(middle.x() - half_w, middle.y() - half_h, 2 * half_w, 2 * half_h).toAlignedRect()
                covers = [QRectF(line.box.x / s - place.x() - 1, line.box.y / s - place.y() - 1,
                                 line.box.w / s + 2, line.box.h / s + 2) for line in block.lines]
                label = BubbleLabel(self, block, rtl, style, self.copy_all, covers)
                label.setText(directed("\n".join(lines), rtl))
                label.setFont(_font(family, px, bold))
                label.setGeometry(place.translated(m, m))
                label.show()
                return label
        pad = max(2.0, 0.15 * block.line_height / s)
        x, y, w, h = box.x / s - pad, box.y / s - pad, box.w / s + 2 * pad, box.h / s + 2 * pad
        if w < COMIC_MIN_WIDTH:  # a narrow column of Japanese: wide enough for a word
            x, w = x - (COMIC_MIN_WIDTH - w) / 2, COMIC_MIN_WIDTH
        x = min(max(x, 0.0), max(self.width() - 2 * m - w, 0.0))
        text = directed(block.translation, rtl)
        px = sizes[0] if fixed else fit_words_px(text, w - 6, h - 2, start_px, family, bold)
        label = BlockLabel(self, block, rtl, style, self.copy_all)
        label.setText(text)
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignCenter)
        label.setFont(_font(family, px, bold))
        height = max(h, label.heightForWidth(int(w)))
        y = max(y - (height - h) / 2, 0.0)  # text too long for the box grows both ways
        label.setGeometry(int(x + m), int(y + m), math.ceil(w), math.ceil(height))
        label.show()
        return label

    def all_text(self):
        return "\n".join(label.block.translation for label in self.labels)

    def copy_all(self):
        _copy(self.all_text())

    def covered(self):
        """Rectangles (in this window) where a screenshot shows a translation instead of the page."""
        if self.capture_hidden or self.peeking or not self.isVisible() or self.windowOpacity() == 0.0:
            return []
        return [label.geometry().translated(-self._margin, -self._margin) for label in self.labels]

    def engaged(self):
        """True while somebody is selecting or copying: the translations must stay as they are."""
        return any(label.hasSelectedText() or label.menu_open for label in self.labels)

    # ---- screenshots and screen sharing ---------------------------------------
    def set_capture_hidden(self, hidden):
        self.capture_hidden = bool(hidden)
        self._apply_styles()

    def set_peeking(self, peeking):
        """Left out of screenshots for a moment, so Lens can see the page under its own translations.

        On the screen nothing changes: the translations stay where they are. (Without Windows' screenshot
        exclusion they are made invisible for that moment instead.)
        """
        self.peeking = bool(peeking)
        if sys.platform == "win32":
            self._apply_styles()
        else:
            self.setWindowOpacity(0.0 if peeking else 1.0)

    # ---- mouse: through to the app, or ours while Ctrl is held ----------------
    def set_interactive(self, interactive):
        if interactive == self.interactive:
            return
        self.interactive = interactive
        self._apply_styles()
        if not interactive:
            for label in self.labels:
                label.setSelection(0, 0)

    def _apply_styles(self):
        if sys.platform != "win32" or not self.isVisible():
            return
        user32 = ctypes.windll.user32
        hwnd = int(self.winId())
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE) | WS_EX_LAYERED
        if self.interactive:
            style &= ~(WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
        else:
            style |= WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        # Windows 10 2004 and later can leave a window out of screenshots and screen sharing
        hidden = self.capture_hidden or self.peeking
        user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE if hidden else WDA_NONE)
