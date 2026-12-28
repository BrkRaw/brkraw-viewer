"""Size ttk.Treeview columns to their content."""
from __future__ import annotations

import os
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Callable, Dict, Hashable, List, Optional, Sequence

PAD = 20
TREE_PAD = 28  # the #0 column also holds the item indicator
CELL_PAD = 8  # inner cell margin; text wider than this allows is shown cut
MIN_WIDTH = 48
MAX_WIDTH = 480
FLEX_MIN = 120
FLEX_PREFERRED = 420
DOTS = "..."
NAME_ENDINGS = (".nii.gz", ".nii")  # file endings, which are not the end of a name
_CHAR_WIDTHS: Dict[Hashable, Dict[str, int]] = {}  # per font_key(): the width of each character met


def ellipsize(text: str, font: tkfont.Font, width: int) -> str:
    """``text``, or its longest start that fits ``width`` px with "..." after it (whole characters only)."""
    if font.measure(text) <= width:
        return text
    low, high = 0, len(text) - 1
    while low < high:
        mid = (low + high + 1) // 2
        if font.measure(text[:mid].rstrip() + "...") <= width:
            low = mid
        else:
            high = mid - 1
    return text[:low].rstrip() + "..."


def _longest(count: int, fits: Callable[[int], bool]) -> int:
    """The largest n in 0..count for which ``fits(n)`` holds (0 is taken to fit)."""
    low, high = 0, count
    while low < high:
        mid = (low + high + 1) // 2
        if fits(mid):
            low = mid
        else:
            high = mid - 1
    return low


def _stem(name: str) -> str:
    """``name`` without its file ending, when something is left of it."""
    for ending in NAME_ENDINGS:
        if len(name) > len(ending) and name.lower().endswith(ending):
            return name[: -len(ending)]
    return name


def font_key(font: tkfont.Font) -> Optional[Hashable]:
    """What ``font`` draws with, to keep measures by; None for an object that cannot say."""
    actual = getattr(font, "actual", None)
    if actual is None:
        return None
    return (tuple(sorted(actual().items())), font.metrics("linespace"))


class SummedFont:
    """Widths of texts added up from the widths of their characters, each measured once per font and kept.

    A measure is a call into Tk; this one asks Tk only for a character not met before.
    """

    def __init__(self, font: tkfont.Font) -> None:
        self._font = font
        key = font_key(font)
        self._chars: Dict[str, int] = {} if key is None else _CHAR_WIDTHS.setdefault(key, {})

    def measure(self, text: str) -> int:
        try:
            return sum(map(self._chars.__getitem__, text))
        except KeyError:
            for char in set(text).difference(self._chars):
                self._chars[char] = self._font.measure(char)
            return sum(map(self._chars.__getitem__, text))


def _one_less(text: str) -> Optional[str]:
    """A cut text with one character less (before the dots first); None when it has no dots or no character."""
    head, dots, tail = text.partition(DOTS)
    if not dots:
        return None
    if len(head) > 1:
        return head[:-1].rstrip() + dots + tail
    if tail:
        return head + dots + tail[1:]
    return dots if head else None


def middle_ellipsize(text: str, font: tkfont.Font, width: int) -> str:
    """``text``, or its start and its end with "..." between them in ``width`` px.

    The end takes at least half of the room beside the dots. A file ending (.nii, .nii.gz) is left out of a
    cut name: the end shown is the end of the name before it. Without room for a start and an end the text
    is cut at its end, as :func:`ellipsize` does.
    """
    return middle_ellipsize_all([text], font, [width])[0]


def fit_name(prefix: str, name: str, suffix: str, font: tkfont.Font, width: int) -> str:
    """``prefix + name + suffix`` in ``width`` px: the name is cut in its middle and ``prefix`` and ``suffix``
    stay whole; without room for that the end of the whole text is cut."""
    whole = prefix + name + suffix
    if font.measure(whole) <= width:
        return whole
    room = width - font.measure(prefix) - font.measure(suffix)
    while room >= font.measure(DOTS):
        text = prefix + middle_ellipsize(name, font, room) + suffix
        if font.measure(text) <= width:
            return text
        room -= 1
    return ellipsize(whole, font, width)


def _middle(text: str, font: tkfont.Font, width: int) -> str:
    """:func:`middle_ellipsize` with the measures of ``font`` alone (no check of the result)."""
    if font.measure(text) <= width:
        return text
    stem = _stem(text)
    if stem != text and font.measure(stem + DOTS) <= width:
        return stem + DOTS
    half = (width - font.measure(DOTS)) / 2.0
    size = len(stem)
    tail = 0
    if half > 0 and size > 2:
        tail = min(_longest(size, lambda n: font.measure(stem[size - n:]) < half) + 1, size - 2)
        while tail > 0 and font.measure(stem[0] + DOTS + stem[size - tail:]) > width:
            tail -= 1
    if tail < 1:
        return ellipsize(text, font, width)
    end = stem[size - tail:]
    head = _longest(size - tail - 1, lambda n: font.measure(stem[:n].rstrip() + DOTS + end) <= width)
    return stem[:head].rstrip() + DOTS + end


def _cut_before(text: str, at: int, font: tkfont.Font, width: int) -> Optional[str]:
    """A start, "...", and an end that begins at ``at`` or before it; None when that has no room."""
    if at >= len(text):
        return None
    half = (width - font.measure(DOTS)) / 2.0
    size = len(text)
    usual = size - _longest(size, lambda n: font.measure(text[size - n:]) < half) - 1
    for start in (min(at, max(usual, 0)), at):
        if start >= 2 and font.measure(text[0] + DOTS + text[start:]) <= width:
            end = text[start:]
            head = _longest(start - 1, lambda n: font.measure(text[:n].rstrip() + DOTS + end) <= width)
            return text[:head].rstrip() + DOTS + end
    return None


def _cut_around(text: str, at: int, font: tkfont.Font, width: int) -> Optional[str]:
    """A start, "...", the part from ``at`` on and "..." when it goes further; None when that has no room."""
    if at >= len(text):
        return None
    room = (width - 2 * font.measure(DOTS)) / 2.0
    usual = _longest(at, lambda n: font.measure(text[:n]) <= room)
    for head in (usual, 0):
        start = text[:at] if head == at else text[:head].rstrip() + DOTS

        def shown(end: int) -> str:
            return start + text[at:end] + (DOTS if end < len(text) else "")

        if font.measure(shown(len(text))) <= width:
            return shown(len(text))
        more = _longest(len(text) - 1 - at, lambda n: font.measure(shown(at + n)) <= width)
        if more:
            return shown(at + more)
    return None


class _Measured:
    """A font that measures every text once."""

    def __init__(self, font: tkfont.Font) -> None:
        self._font = font
        self._known: Dict[str, int] = {}

    def measure(self, text: str) -> int:
        width = self._known.get(text)
        if width is None:
            width = self._known[text] = self._font.measure(text)
        return width


def middle_ellipsize_all(
    names: Sequence[str], font: tkfont.Font, widths: Sequence[int], suffixes: Optional[Sequence[str]] = None
) -> List[str]:
    """:func:`middle_ellipsize` for the names of one list, each in its width and with its suffix after it.

    Different names that would be shown alike get their cut moved to the part in which they differ, where
    the room allows it. The same names, widths and suffixes give the same texts.
    """
    measured = _Measured(SummedFont(font))  # type: ignore[arg-type]
    marks = list(suffixes) if suffixes is not None else [""] * len(names)
    shown = [_middle(n, measured, w) for n, w in zip(names, widths)]  # type: ignore[arg-type]
    full = [n + m for n, m in zip(names, marks)]
    for _ in range(len(names)):  # every round that changes something tells more rows apart
        alike: Dict[str, List[int]] = {}
        for i, text in enumerate(shown):
            alike.setdefault(text + marks[i], []).append(i)
        changed = False
        for members in alike.values():
            different = len({full[i] for i in members})
            if different < 2:
                continue
            group = [names[i] for i in members]
            at = len(os.path.commonprefix(group))
            stems = [_stem(n) for n in group]
            sources = stems if len(set(stems)) == len(set(group)) else group
            taken = {shown[j] + marks[j] for j in range(len(names)) if j not in members}
            best, pick = 1, None
            for cut in (_cut_before, _cut_around):
                trial = [cut(s, at, measured, widths[i]) or shown[i]  # type: ignore[arg-type]
                         for s, i in zip(sources, members)]
                texts = {t + marks[i] for t, i in zip(trial, members)}
                if len(texts) > best and not texts & taken:
                    best, pick = len(texts), trial
                if best == different:
                    break
            if pick is not None:
                for i, text in zip(members, pick):
                    shown[i] = text
                changed = True
        if not changed:
            break
    # only the final texts are measured by Tk itself: one character less while such a text does not fit
    final = _Measured(font)
    out: List[str] = []
    for name, text, mark, width in zip(names, shown, marks, widths):
        room = width + measured.measure(mark)
        while text != DOTS and final.measure(text + mark) > room:
            shorter = _one_less(text) or _middle(name, measured, measured.measure(text) - 1)  # type: ignore[arg-type]
            if shorter == text:
                break
            text = shorter
        out.append(text + mark)
    return out


def style_font(tree: tk.Misc, style: str, default: str) -> tkfont.Font:
    """The font a ttk ``style`` draws with (``default`` when the style names none)."""
    name = str(ttk.Style(tree).lookup(style, "font") or default)
    try:
        # not nametofont(): it takes no root before Python 3.10
        return tkfont.Font(root=tree, name=name, exists=True)
    except tk.TclError:
        return tkfont.Font(root=tree, font=name)


def content_widths(tree: ttk.Treeview, pad: int = PAD) -> Dict[str, int]:
    """Width each column needs: the longest cell or the heading, plus padding (no maximum)."""
    body = style_font(tree, "Treeview", "TkDefaultFont")
    head = style_font(tree, "Treeview.Heading", "TkHeadingFont")
    out: Dict[str, int] = {}
    for col in ("#0", *tree.cget("columns")):
        widest = head.measure(str(tree.heading(col, "text"))) + pad
        for item in tree.get_children():
            value = tree.item(item, "text") if col == "#0" else tree.set(item, col)
            widest = max(widest, body.measure(str(value)) + (TREE_PAD if col == "#0" else pad))
        out[str(col)] = max(widest, MIN_WIDTH)
    return out


def cut_text_at(tree: ttk.Treeview, x: int, y: int) -> str:
    """Full text of the cell at (x, y) when its column is too narrow for it, else an empty string."""
    item, column = tree.identify_row(y), tree.identify_column(x)
    if not item or not column:
        return ""
    index = int(column.lstrip("#"))
    col = "#0" if index == 0 else str(tree.cget("columns")[index - 1])
    text = str(tree.item(item, "text") if col == "#0" else tree.set(item, col))
    body = style_font(tree, "Treeview", "TkDefaultFont")
    need = body.measure(text) + (TREE_PAD if col == "#0" else CELL_PAD)
    return text if need > int(tree.column(col, "width")) else ""


def fitted_width(tree: ttk.Treeview, flex: str) -> int:
    """Tree width that shows the columns; the flexible column counts up to FLEX_PREFERRED."""
    total = 0
    for col, need in content_widths(tree).items():
        total += min(max(need, FLEX_MIN), FLEX_PREFERRED) if col == flex else min(need, MAX_WIDTH)
    return total + 4


def fit_columns(tree: ttk.Treeview, flex: str, keep_content: bool = False) -> None:
    """Fixed columns get their content width; ``flex`` takes what is left of the tree.

    With ``keep_content`` the flexible column is never narrower than its content.
    """
    widths = content_widths(tree)
    need = widths.pop(flex)
    fixed = 0
    for col, width in widths.items():
        width = min(width, MAX_WIDTH)
        fixed += width
        tree.column(col, width=width, minwidth=width, stretch=False)
    floor = min(need, MAX_WIDTH) if keep_content else FLEX_MIN
    rest = max(tree.winfo_width() - fixed - 2, floor)
    tree.column(flex, width=rest, minwidth=floor, stretch=True)


def attach_xscroll(tree: ttk.Treeview) -> ttk.Scrollbar:
    """Horizontal scroll bar along the bottom of ``tree``, shown only when columns do not fit."""
    bar = ttk.Scrollbar(tree, orient="horizontal", command=tree.xview)

    def _set(first: str, last: str) -> None:
        if float(first) <= 0.0 and float(last) >= 1.0:
            bar.place_forget()
        else:
            bar.place(relx=0, rely=1.0, relwidth=1.0, anchor="sw")
        bar.set(first, last)

    tree.configure(xscrollcommand=_set)
    return bar
