# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Mohammad Al-Safadi
"""EchoSub Lens: reading manga, manhwa, webtoons and comics.

Windows' OCR knows printed text, not the hand-lettered capitals of a speech bubble: it skips whole bubbles
and reads "THE STORAGE" as "THE $TCRA&E". Here a small neural reader (PP-OCR, through RapidOCR) reads them
on this PC, offline: English and other Latin letters, Japanese (vertical too), Chinese, and Korean with a
model of its own. It is slower than Windows' OCR, so it is a choice ("Manga and comics"), not the default.

The lines of a bubble become one text, read in the right order, with its capitals turned into ordinary
writing (translators do badly with capitals). Slanted words on their own are sound effects.
"""
import logging
import math
import os
from dataclasses import dataclass

from . import config
from .lens_ocr import Block, Box, Line, _ideographic

log = logging.getLogger(__name__)

DETECT_SIDE = 960        # px: the longest side text is looked for at; the letters are read at full size
SLICE_SHAPE = 1.5        # a page taller than this many times its width is read slice by slice
SLICE_OVERLAP = 0.25     # of a slice's height, so no bubble is cut in both slices
MAX_ENLARGE = 2.0        # small pictures are enlarged up to this much first
MIN_SCORE = 0.6          # a reading less sure than this is a drawing, not text
KOREAN_BELOW = 0.85      # less sure than this: perhaps Korean, which the main model does not know
SOUND_ANGLE = 7.0        # degrees: words on their own more slanted than this are a sound effect
SOUND_SIZE = 2.2         # ... and so are words lettered this many times larger than the dialogue
LONG_WORD = 8            # letters: perhaps two words run together, when the line is lettered large
SMALL_LINE = 26          # px: such a line is read again this small, where the spaces show better
KOREAN_MODEL = os.path.join(config.ASSETS_DIR, "ocr", "korean_PP-OCRv5_rec_mobile.onnx")


@dataclass
class ComicLine(Line):
    """One line (or column) of text on a comic page."""
    angle: float = 0.0       # degrees it is slanted
    vertical: bool = False   # a column, read downwards
    size: float = 0.0        # how large it is lettered (px): the box of a slanted line is taller than its letters

    def __post_init__(self):
        if not self.size:
            self.size = self.box.w if self.vertical else self.box.h


@dataclass
class ComicBlock(Block):
    """The text of one bubble: one text to translate, drawn in the middle of the bubble."""
    vertical: bool = False
    room: Box = None         # the rectangle around the text the translation may use, and in it
    spans: list = None       # for each row of `room`, the (left, right) that is inside the bubble, or None

    comic = True

    @property
    def text(self):
        return sentence_case(join_lines([line.text for line in self.lines]))

    @property
    def line_height(self):
        return sum(line.size for line in self.lines) / len(self.lines)


# ---- the text of a bubble --------------------------------------------------------
def _hangul(text):
    return any(0xAC00 <= ord(ch) <= 0xD7AF for ch in text)


def _no_space(ch):
    """Japanese and Chinese are written without spaces (Korean is not)."""
    return (_ideographic(ch) and not _hangul(ch)) or ch in "。、！？…「」『』・ー〜"


def join_lines(texts):
    """The lines of a bubble as one text: no space between Japanese or Chinese lines, a word cut with a
    hyphen at the end of a line put back together."""
    joined = ""
    for text in (t.strip() for t in texts):
        if not text:
            continue
        if not joined:
            joined = text
        elif _no_space(joined[-1]) and _no_space(text[0]):
            joined += text
        elif len(joined) > 2 and joined[-1] == "-" and joined[-2].isalpha() and text[0].isalpha():
            joined = joined[:-1] + text
        else:
            joined += " " + text
    return joined


def sentence_case(text):
    """"I HAD NO CLUE..." -> "I had no clue...": comics are lettered in capitals, which translators take for
    names and shouting. Text that is not (nearly) all capitals is left as it is."""
    letters = [ch for ch in text if ch.isalpha()]
    capitals = sum(ch.isupper() for ch in letters)
    if len(letters) < 2 or capitals < 0.8 * len(letters):
        return text
    out, start = [], True
    lowered = text.lower()
    if len(lowered) != len(text):
        return text  # a letter that changes length in lower case: too rare to handle
    for i, ch in enumerate(lowered):
        if ch.isalpha():
            alone = ch == "i" and not _letter(lowered, i - 1) and not _letter(lowered, i + 1)
            out.append(ch.upper() if start or alone else ch)
            start = False
        else:
            out.append(ch)
            if ch in "!?" or (ch == "." and not lowered.startswith("..", i) and lowered[max(i - 1, 0)] != "."):
                start = True  # a sentence ends here; "..." only pauses
    return "".join(out)


def _letter(text, index):
    return 0 <= index < len(text) and text[index].isalpha()


# ---- the lines of a page into bubbles --------------------------------------------
def make_line(text, points):
    """A ComicLine from what the reader found: its text and the four corners around it."""
    xs, ys = [float(p[0]) for p in points], [float(p[1]) for p in points]
    box = Box(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
    across = math.hypot(xs[1] - xs[0], ys[1] - ys[0])
    down = math.hypot(xs[3] - xs[0], ys[3] - ys[0])
    vertical = down > 1.5 * across and len(text) > 1 and any(_ideographic(ch) for ch in text)
    if down > across:  # the angle of the long side, against straight down
        angle = math.degrees(math.atan2(xs[3] - xs[0], ys[3] - ys[0]))
    else:
        angle = math.degrees(math.atan2(ys[1] - ys[0], xs[1] - xs[0]))
    return ComicLine([(text, box)], False, angle, vertical, min(across, down))


def _same_row(lines):
    """Pieces of one line of text, found apart, become one line again."""
    rows = []
    for line in sorted(lines, key=lambda item: item.box.x):
        box = line.box
        for i, row in enumerate(rows):
            other = row.box
            tall, short = max(box.h, other.h), min(box.h, other.h)
            level = min(box.bottom, other.bottom) - max(box.y, other.y) > 0.6 * short
            gap = box.x - other.right
            if level and short > 0.6 * tall and -0.3 * short < gap < 0.6 * short \
                    and abs(row.angle) < SOUND_ANGLE and abs(line.angle) < SOUND_ANGLE:
                rows[i] = ComicLine(row.words + line.words, False, row.angle, False, max(row.size, line.size))
                break
        else:
            rows.append(line)
    return rows


def _rows_into_bubbles(lines):
    bubbles = []
    for line in sorted(_same_row(lines), key=lambda item: (item.box.y, item.box.x)):
        box, best, best_gap = line.box, None, None
        for bubble in bubbles:
            last = bubble[-1].box
            height = min(line.size, bubble[-1].size)
            gap = box.y - last.bottom
            overlap = min(box.right, last.right) - max(box.x, last.x)
            alike = max(line.size, bubble[-1].size) < 1.7 * height \
                and abs(line.angle - bubble[-1].angle) < SOUND_ANGLE
            if alike and -0.6 * height <= gap <= 0.8 * height and overlap > 0.4 * min(box.w, last.w) \
                    and (best is None or abs(gap) < best_gap):
                best, best_gap = bubble, abs(gap)
        if best is None:
            bubbles.append([line])
        else:
            best.append(line)
    return [ComicBlock(bubble) for bubble in bubbles]


def _without_furigana(columns):
    """Leaves out the small reading aids beside Japanese characters: narrow columns of kana touching a wide one."""
    def kana(text):
        return all(0x3040 <= ord(ch) <= 0x30FF for ch in text if not ch.isspace())

    def aid(small):
        a = small.box
        for wide in columns:
            b = wide.box
            beside = -0.5 * a.w <= a.x - b.right <= 0.6 * b.w
            level = min(a.bottom, b.bottom) - max(a.y, b.y) > 0.5 * a.h
            if wide is not small and a.w < 0.65 * b.w and beside and level:
                return True
        return False

    return [c for c in columns if not (kana(c.text) and aid(c))]


def _columns_into_bubbles(columns):
    bubbles = []
    for column in sorted(_without_furigana(columns), key=lambda item: -item.box.right):
        box = column.box
        for bubble in bubbles:
            last = bubble[-1].box
            width = min(box.w, last.w)
            gap = last.x - box.right
            level = min(box.bottom, last.bottom) - max(box.y, last.y)
            if max(box.w, last.w) < 1.7 * width and -0.5 * width <= gap <= 1.1 * width \
                    and level > 0.4 * min(box.h, last.h):
                bubble.append(column)
                break
        else:
            bubbles.append([column])
    return [ComicBlock(bubble, vertical=True) for bubble in bubbles]


def sound_effects(blocks):
    """Those of `blocks` that are sound effects, drawn as a part of the picture (STEP, CLACK): a word on a line,
    with no comma or question, slanted or lettered much larger than the dialogue of the page."""
    from statistics import median

    dialogue = [block.line_height for block in blocks if len(block.text.split()) >= 3]
    usual = median(dialogue) if dialogue else None
    found = []
    for block in blocks:
        if block.vertical or any(len(line.text.split()) > 1 for line in block.lines) \
                or any(ch in block.text for ch in ",?？、。"):
            continue
        slanted = all(abs(line.angle) >= SOUND_ANGLE for line in block.lines)
        if slanted or (usual and block.line_height >= SOUND_SIZE * usual):
            found.append(block)
    return found


def group_comic(lines):
    """The bubbles of a page, from the top down."""
    blocks = _columns_into_bubbles([line for line in lines if line.vertical])
    blocks += _rows_into_bubbles([line for line in lines if not line.vertical])
    return sorted(blocks, key=lambda b: (b.box.y, b.box.x))


# ---- room for the translation ----------------------------------------------------
SAME_COLOUR = 36         # how far a colour may be from the bubble's and still be the bubble
PLAIN_AROUND = 0.8       # the share of the pixels around the lines that has the bubble's colour, in a bubble


def colour_around(pixels, block):
    """The bubble's colour: the commonest just outside the lines. Inside them heavy black letters may cover
    more than the bubble does."""
    import numpy as np

    height, width = pixels.shape[:2]
    strips = []
    for line in block.lines:
        b = line.box
        x0, y0 = min(max(int(b.x) - 1, 0), width - 1), min(max(int(b.y) - 1, 0), height - 1)
        x1, y1 = min(int(math.ceil(b.right)), width - 1), min(int(math.ceil(b.bottom)), height - 1)
        strips += [pixels[y0, x0:x1 + 1], pixels[y1, x0:x1 + 1], pixels[y0:y1 + 1, x0], pixels[y0:y1 + 1, x1]]
    return tuple(int(v) for v in np.median(np.concatenate(strips), axis=0))


def find_room(pixels, block):
    """Sets block.room and block.spans: where in the bubble the translation may be written. From the middle of
    the text each row reaches left and right as far as the bubble's colour does (its outline, or anything
    drawn, stops it); the rows end where the bubble does. Nothing is set for text on a picture."""
    import numpy as np

    block.room = block.spans = None
    height, width = pixels.shape[:2]
    box = block.box
    grow_x, grow_y = 0.4 * box.w + block.line_height, 0.4 * box.h + block.line_height
    x0, y0 = max(int(box.x - grow_x), 0), max(int(box.y - grow_y), 0)
    x1, y1 = min(int(box.right + grow_x) + 1, width), min(int(box.bottom + grow_y) + 1, height)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return
    near = np.abs(pixels[y0:y1, x0:x1].astype(np.int16) - np.array(block.background, np.int16)).max(axis=2)
    plain = near <= SAME_COLOUR
    around = []
    for line in block.lines:  # the letters are not in the way: they are painted over
        b = line.box
        top, bottom = max(int(b.y) - y0, 0), min(int(math.ceil(b.bottom)) - y0, y1 - y0)
        left, right = max(int(b.x) - x0, 0), min(int(math.ceil(b.right)) - x0, x1 - x0)
        edge = [plain[max(top - 1, 0), left:right], plain[min(bottom, y1 - y0 - 1), left:right],
                plain[top:bottom, max(left - 1, 0)], plain[top:bottom, min(right, x1 - x0 - 1)]]
        around.append(np.concatenate(edge))
        plain[top:bottom, left:right] = True
    if float(np.mean(np.concatenate(around))) < PLAIN_AROUND:
        return  # drawn on a picture
    centre = min(max(int(box.x + box.w / 2) - x0, 0), x1 - x0 - 1)
    middle = min(max(int(box.y + box.h / 2) - y0, 0), y1 - y0 - 1)
    spans = [None] * (y1 - y0)

    def span(row):
        if not plain[row, centre]:
            return None
        stops = np.flatnonzero(~plain[row])
        before, after = stops[stops < centre], stops[stops > centre]
        return (int(before[-1]) + 1 if before.size else 0), (int(after[0]) if after.size else x1 - x0)

    for rows in (range(middle, -1, -1), range(middle + 1, y1 - y0)):
        for row in rows:
            spans[row] = span(row)
            if spans[row] is None:
                break
    block.room = Box(x0, y0, x1 - x0, y1 - y0)
    block.spans = spans


def fit_in_bubble(words, advance, line_height, spans, centre_x, centre_y, inset):
    """The lines `words` make inside a bubble, each no wider than the bubble at its height, or None when they
    do not fit. `advance(text)` is the width of a text; the rest is in the same pixels as `spans`."""
    for count in range(1, len(words) + 1):
        top = centre_y - count * line_height / 2
        widths = []
        for i in range(count):
            first, last = int(top + i * line_height), int(math.ceil(top + (i + 1) * line_height))
            if first < 0 or last > len(spans):
                return None  # more lines would only be taller
            rows = spans[first:last]
            if any(row is None for row in rows):
                return None
            widths.append(2 * min(min(centre_x - left, right - centre_x) for left, right in rows) - 2 * inset)
        lines, rest = [], list(words)
        for width in widths:
            line = []
            while rest and advance(" ".join(line + rest[:1])) <= width:
                line.append(rest.pop(0))
            if not line:
                break
            lines.append(" ".join(line))
        if not rest:
            return lines
    return None


# ---- the neural reader -----------------------------------------------------------
def slices(width, height):
    """(top, bottom, first, last) of each slice a tall page is read in: the slice, and the rows whose text is
    taken from it (the middle of each overlap divides two slices)."""
    tall = int(width * SLICE_SHAPE)
    if height <= tall * 1.3:
        return [(0, height, 0, height)]
    step = max(int(tall * (1 - SLICE_OVERLAP)), 1)
    tops = list(range(0, height - tall, step)) + [height - tall]
    out = []
    for i, top in enumerate(tops):
        first = 0 if i == 0 else (top + tops[i - 1] + tall) // 2
        last = height if i == len(tops) - 1 else (tops[i + 1] + top + tall) // 2
        out.append((top, top + tall, first, last))
    return out


def _array(image):
    """BGR pixels of a QImage, the order the reader expects."""
    from .lens_scanner import image_array

    return image_array(image)[:, :, ::-1].copy()


class ComicReader:
    """Reads a QImage like lens_ocr.Reader, with the neural reader. One per worker thread."""

    second_look = False      # a black-and-white second read would find nothing more

    def __init__(self, sounds=False, engine=None, korean=None):
        """`sounds`: keep the sound effects. `engine` and `korean` replace the models in the tests."""
        from .translate import cpu_threads

        self.sounds = sounds
        self._params = {"Global.log_level": "error", "Det.limit_type": "max", "Det.limit_side_len": DETECT_SIDE,
                        "EngineConfig.onnxruntime.intra_op_num_threads": cpu_threads()}
        self._engine = engine or self._load()
        self._korean = korean
        self._korean_tried = korean is not None

    def _load(self, **extra):
        from rapidocr import RapidOCR

        return RapidOCR(params={**self._params, **extra})

    def close(self):
        self._engine = self._korean = None

    def _korean_engine(self):
        if not self._korean_tried:
            self._korean_tried = True
            if os.path.isfile(KOREAN_MODEL):
                from rapidocr import LangRec, ModelType, OCRVersion

                self._korean = self._load(**{"Rec.model_path": KOREAN_MODEL, "Rec.lang_type": LangRec.KOREAN,
                                             "Rec.ocr_version": OCRVersion.PPOCRV5,
                                             "Rec.model_type": ModelType.MOBILE})
            else:
                log.warning("The Korean model is missing (%s): run scripts\\fetch_ocr_models.py", KOREAN_MODEL)
        return self._korean

    def read(self, image):
        """Lines found in `image` (a QImage): ComicLine items; boxes are in the image's own pixels."""
        page = _array(image)
        height, width = page.shape[:2]
        if width < 16 or height < 16:
            return []
        lines = []
        for top, bottom, first, last in slices(width, height):
            for points, text in self._read_slice(page[top:bottom]):
                points = [(x, y + top) for x, y in points]
                middle = sum(y for _, y in points) / 4
                if first <= middle < last or (last == height and middle >= last):
                    lines.append(make_line(text, points))
        if self.sounds:
            return lines
        # Known by their boxes: pieces of one row were joined into a new line
        left_out = {id(box) for block in sound_effects(group_comic(lines))
                    for line in block.lines for _, box in line.words}
        return [line for line in lines if id(line.words[0][1]) not in left_out]

    def _read_slice(self, part):
        """[(four corners, text)] of one slice, in its own pixels."""
        import cv2
        from rapidocr.utils.process_img import get_rotate_crop_image

        scale = min(MAX_ENLARGE, DETECT_SIDE / max(part.shape[:2]))
        if scale > 1.05:
            part = cv2.resize(part, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        else:
            scale = 1.0
        found = self._engine(part, use_cls=False, use_rec=False)
        if getattr(found, "boxes", None) is None or len(found.boxes) == 0:
            return []
        # Found first and read after: in one go the reader drops the lines it cannot read, Korean among them
        crops = [get_rotate_crop_image(part, corners.copy().astype("float32")) for corners in found.boxes]
        readings = self._recognize(self._engine, crops)
        self._read_korean(crops, readings)
        self._find_spaces(crops, readings)
        return [([(float(x) / scale, float(y) / scale) for x, y in corners], text.strip())
                for corners, (text, score) in zip(found.boxes, readings) if score >= MIN_SCORE and text.strip()]

    @staticmethod
    def _recognize(engine, crops):
        """[(text, how sure)] of each crop."""
        if not crops:
            return []
        found = engine.recognize_txt(crops)
        return [(text or "", float(score)) for text, score in zip(found.txts, found.scores)]

    def _read_korean(self, crops, readings):
        unsure = [i for i, (text, score) in enumerate(readings) if score < KOREAN_BELOW or not text.strip()]
        engine = self._korean_engine() if unsure else None
        if engine is None:
            return
        for i, (text, score) in zip(unsure, self._recognize(engine, [crops[i] for i in unsure])):
            if _hangul(text) and score > max(readings[i][1], MIN_SCORE) - 0.05:
                readings[i] = text, score

    def _find_spaces(self, crops, readings):
        """Large lettering sometimes loses a space ("THISUNDER"): such a line is read again smaller, and only
        its spaces are taken, when the letters are the same."""
        import cv2

        doubtful = [i for i, (text, _) in enumerate(readings)
                    if crops[i].shape[0] > SMALL_LINE * 1.15 and crops[i].shape[1] > crops[i].shape[0]
                    and any(len(word) >= LONG_WORD and word.isascii() for word in text.split())]
        if not doubtful:
            return
        small = [cv2.resize(crops[i], None, fx=SMALL_LINE / crops[i].shape[0], fy=SMALL_LINE / crops[i].shape[0],
                            interpolation=cv2.INTER_AREA) for i in doubtful]
        for i, (text, _) in zip(doubtful, self._recognize(self._engine, small)):
            before, score = readings[i]
            if text.count(" ") > before.count(" ") and text.replace(" ", "") == before.replace(" ", ""):
                readings[i] = text, score


def cli(args):
    """`--comic-to-text PICTURE [OUT.txt]`: writes the text of a comic page, a bubble on each line."""
    from PySide6.QtGui import QImage

    if not args:
        print("Usage: --comic-to-text PICTURE [OUT.txt]")
        return 2
    image = QImage(args[0])
    if image.isNull():
        print(f"This picture could not be opened: {args[0]}")
        return 1
    out = args[1] if len(args) > 1 else os.path.splitext(args[0])[0] + ".txt"
    try:
        blocks = group_comic(ComicReader().read(image))
        with open(out, "w", encoding="utf-8") as text:
            text.write("".join(block.text + "\n" for block in blocks))
    except Exception as e:
        log.exception("Could not read %s", args[0])
        print(f"Could not read the picture: {e}")
        return 1
    print(f"Saved {out}")
    return 0
