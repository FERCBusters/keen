"""The names OAuth clients register, as Keen keeps and shows them.

Keen chat is built in and never asks for consent: an app whose name reads like
it is marked as the outside app it is, wherever the name is shown.
"""

from __future__ import annotations

import unicodedata

from app.security.invisible import BLANKS, drawn

# McpClient.client_name holds at most this many characters, mark included.
NAME_LIMIT = 128
MARK = " (not built into Keen)"

# Letters of other scripts drawn like those of "keen chat", capital and small
# (Unicode confusables: Greek, Cyrillic, Coptic, Cherokee, Lisu, Armenian,
# Tifinagh, Latin lookalikes and small capitals). Applied before and after
# case folding, so a capital keeps the letter it is drawn as (Greek capital
# Eta is drawn as H, its small letter as n). No such list is complete, so
# reads_as_keen_chat also reads any other letter or symbol outside ASCII as
# possibly the one it stands in for.
_LOOKALIKES = str.maketrans(
    {
        **dict.fromkeys("ΚКᏦⲔꓗкκϰᴋĸⲕꮶ", "k"),
        **dict.fromkeys("ΕЕᎬⲈꓰⴹеєёεҽᴇ℮ⲉꭼ", "e"),
        **dict.fromkeys("ΝⲚꓠηոռɴⲛ∩⋂", "n"),
        **dict.fromkeys("СϹᏟⲤꓚсϲᴄⲥꮯ", "c"),
        **dict.fromkeys("ΗНᎻⲎꓧһհнʜⲏꮋ", "h"),
        **dict.fromkeys("АΑᎪⲀꓮаαɑᴀⲁꭺ⍺", "a"),
        **dict.fromkeys("ΤТᎢⲦꓔтτᴛⲧꭲ⊤⟙", "t"),
    }
)
_KEEN_CHAT = "keenchat"
# Of its eight letters, how many a name must spell as they are, after folding.
_SAME_LETTERS = 5
# Characters outside ASCII passed over between two of its letters, at most.
_GAP = 2


def _skeleton(name: str) -> str:
    """The name's letters, and its symbols outside ASCII (some are drawn like
    letters: an APL alpha, a down tack), folded to the Latin letters they look
    like."""
    normal = unicodedata.normalize("NFKC", drawn(name))
    folded = normal.translate(_LOOKALIKES).casefold().translate(_LOOKALIKES)
    return "".join(c for c in folded if c not in BLANKS and _kept(c))


def _kept(c: str) -> bool:
    return c.isalnum() or (not c.isascii() and unicodedata.category(c)[0] == "S")


def reads_as_keen_chat(name: str) -> bool:
    """Whether the name's letters, run together, could read as "keen chat":
    each is the letter of "keenchat" in its place, or a letter outside ASCII
    that may be drawn like it, with most of them the letter itself so that a
    name in another script is not taken for it by chance. A few characters
    outside ASCII between two of its letters may be drawn as punctuation or
    space (a modifier apostrophe, a prolonged sound mark, a tatweel), so they
    may also be passed over."""
    size = len(_KEEN_CHAT)
    # One pass: (letters placed, characters passed over since) -> the most of
    # them matching exactly, over every place the name could start. It runs on
    # the event loop, and NFKC can make a short name thousands of letters long.
    states: dict[tuple[int, int], int] = {}
    for c in _skeleton(name):
        states[(0, 0)] = max(states.get((0, 0), -1), 0)
        following: dict[tuple[int, int], int] = {}
        for (placed, gap), same in states.items():
            if c == _KEEN_CHAT[placed] or not c.isascii():
                key = (placed + 1, 0)
                following[key] = max(
                    following.get(key, -1), same + (c == _KEEN_CHAT[placed])
                )
            if placed and gap < _GAP and not c.isascii():
                key = (placed, gap + 1)
                following[key] = max(following.get(key, -1), same)
        if following.get((size, 0), -1) >= _SAME_LETTERS:
            return True
        states = {key: same for key, same in following.items() if key[0] < size}
    return False


def display_name(raw: str | None) -> str:
    """A registered name as Keen keeps it: one line, without characters that
    draw as nothing, blank letters as spaces, and marked when it reads like
    Keen chat."""
    name = "".join(
        " " if c in BLANKS or not c.isprintable() else c for c in drawn(raw or "")
    )
    name = (" ".join(name.split()) or "Unnamed client")[:NAME_LIMIT]
    if reads_as_keen_chat(name):
        return name[: NAME_LIMIT - len(MARK)] + MARK
    return name[:NAME_LIMIT]


def shown(stored: str) -> str:
    """A stored name as it is shown: one kept before a wider check marks it
    is marked now."""
    if stored.endswith(MARK) or not reads_as_keen_chat(stored):
        return stored
    return stored[: NAME_LIMIT - len(MARK)] + MARK
