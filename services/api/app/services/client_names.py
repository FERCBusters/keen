"""The names OAuth clients register, as Keen keeps and shows them.

Keen chat is built in and never asks for consent, and a registered app names
itself. So every registered app is shown with "(not built into Keen)" after
its name, wherever the name is shown: no name, however it is spelled, can pass
for Keen's own assistant, and Keen need not guess which names look like it.
"""

from __future__ import annotations

import unicodedata

from app.security.invisible import BLANKS, drawn

# McpClient.client_name holds at most this many characters, mark included.
NAME_LIMIT = 128
MARK = " (not built into Keen)"

# Letters of other scripts drawn like Latin ones (Unicode confusables: Greek,
# Cyrillic, Coptic, Cherokee, Lisu, Armenian, Tifinagh, Latin lookalikes and
# small capitals, and symbols drawn like letters), for comparing text as it
# may be read. Applied before and after case folding, so a capital keeps the
# letter it is drawn as (Greek capital Eta is drawn as H, its small letter as
# n). No such list is complete.
_LOOKALIKES = str.maketrans(
    {
        **dict.fromkeys("ΚКᏦⲔꓗкκϰᴋĸⲕꮶ", "k"),
        **dict.fromkeys("ΕЕᎬⲈꓰⴹеєёεҽᴇ℮ⲉꭼ", "e"),
        **dict.fromkeys("ΝⲚꓠηոռɴⲛ∩⋂", "n"),
        **dict.fromkeys("СϹᏟⲤꓚсϲᴄⲥꮯ", "c"),
        **dict.fromkeys("ΗНᎻⲎꓧһհнʜⲏꮋ", "h"),
        **dict.fromkeys("АΑᎪⲀꓮаαɑᴀⲁꭺ⍺", "a"),
        **dict.fromkeys("ΤТᎢⲦꓔтτᴛⲧꭲ⊤⟙", "t"),
        **dict.fromkeys("ОΟՕⲞꓳоοօⲟ", "o"),
        **dict.fromkeys("РΡᏢⲢꓑрρⲣ", "p"),
        **dict.fromkeys("ХΧⲬꓫхχⲭ", "x"),
        **dict.fromkeys("ІΙӀⲒꓲіι", "i"),
        **dict.fromkeys("ЅꓢѕꮪꜱƽꞨ", "s"),
        **dict.fromkeys("ВΒᏴⲂꓐвʙ", "b"),
        **dict.fromkeys("МΜᎷⲘꓟм", "m"),
        **dict.fromkeys("УΥⲨꓬуγү", "y"),
    }
)


def fold(text: str) -> str:
    """``text`` as it may be read: without characters that draw as nothing or
    accents, in compatibility form, with letters of other scripts drawn like
    Latin ones folded to them, and case folded."""
    split = unicodedata.normalize("NFKD", drawn(text))
    bare = unicodedata.normalize(
        "NFKC", "".join(c for c in split if not unicodedata.category(c).startswith("M"))
    )
    return bare.translate(_LOOKALIKES).casefold().translate(_LOOKALIKES)


def display_name(raw: str | None) -> str:
    """A registered name as Keen keeps it: one line, without characters that
    draw as nothing, blank letters as spaces, and marked as an outside app."""
    name = "".join(
        " " if c in BLANKS or not c.isprintable() else c for c in drawn(raw or "")
    )
    name = " ".join(name.split()) or "Unnamed client"
    return name[: NAME_LIMIT - len(MARK)] + MARK


def shown(stored: str) -> str:
    """A stored name as it is shown: one kept by an earlier release is cleaned
    and marked as one registered now is."""
    return display_name(stored.removesuffix(MARK))
