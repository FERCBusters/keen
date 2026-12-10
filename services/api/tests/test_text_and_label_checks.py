"""What Keen keeps of text from outside, the links people store, and how a
proposed change's labels tell records apart.

Characters that draw as nothing are removed on a best-effort basis (see
SECURITY.md, Keen chat); these tests pin the rules that are in place, so a
change to them is a deliberate one.
"""

import tracemalloc
from datetime import timedelta

import pytest
from app.api.mcp import changes
from app.db.models import (
    ChatMessage,
    ChatUpload,
    IsmsOrgNode,
    IsmsOrgNodeUser,
    Risk,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
)
from app.security import links
from app.security.invisible import drawn
from app.services import frameworks
from app.services.audits.validation import clean_url
from app.services.chat import names, store
from mosp.core.datetime_utils import utc_now_naive
from mosp.services.errors import DomainError

from tests.test_chat import chat as chat  # noqa: F401 - fixture
from tests.test_chat import llm as llm  # noqa: F401 - fixture
from tests.test_chat import reply
from tests.test_mcp_access import keen as keen  # noqa: F401 - fixture
from tests.test_mcp_access import mcp as mcp  # noqa: F401 - fixture

FAMILY = "\U0001f468\u200d\U0001f469"
FIRE = "\u2764\ufe0f\u200d\U0001f525"
TONED = "\U0001f44b\U0001f3fd\u200d\u2642"
PERSIAN = "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645"
DEVANAGARI = "\u0915\u094d\u200d\u0937"


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        # What emoji and joining scripts need is kept.
        (
            f"\u2764\ufe0f {FAMILY} {FIRE} {TONED}",
            f"\u2764\ufe0f {FAMILY} {FIRE} {TONED}",
        ),
        (
            f"\u203c\ufe0f {PERSIAN} {DEVANAGARI}",
            f"\u203c\ufe0f {PERSIAN} {DEVANAGARI}",
        ),
        # A selector or joiner after an ordinary letter, or interleaved with
        # others, is removed, so it cannot carry text.
        ("Q\ufe05u\ufe03it", "Quit"),
        ("a\u034f\ufe01b\u200dc\u200cd", "abcd"),
        ("\u2764\ufe0f\ufe00\ufe01", "\u2764\ufe0f"),
        # Nothing is kept at the start or a joiner at the end.
        ("\u200d\ufe0fstart end\u200d", "start end"),
        # Format characters that are not default-ignorable go too.
        ("a\ufff9\ufffa\ufffbb\U00013430c\u0600d", "abcd"),
        ("tag\U000e0048\U000e0069", "tag"),
    ],
)
def test_text_keeps_only_what_changes_how_it_is_drawn(text, kept):
    assert drawn(text) == kept


def test_plain_text_is_cleaned_after_surrogates_are_joined_and_cleaned_again():
    # Lone surrogates split by a removed character cannot join into a tag
    # character afterwards.
    assert store.plain("x\udb40\u200b\udc41", 100) == "x\ufffd\ufffd"
    # A pair split by a control joins, and what it joins into is removed too.
    assert store.plain("x\udb40\x07\udc41", 100) == "x"
    assert store.plain("a\u2800b\x00", 100) == "a b"
    # Blank characters become spaces before anything is kept for them, so a
    # selector after one is not kept, and cleaning again changes nothing.
    assert store.plain("\u2800\ufe0fa\ufffc\u200db", 100) == " a b"
    assert store.plain("Ops\ufffcTeam\U0001d159", 100) == "Ops Team "
    once = store.plain("Q\ufe05u\U000e0041\u200b", 100)
    assert store.plain(once, 100) == once == "Qu"
    assert store.again("legacy\u200b\u200c\U000e0041") == "legacy"


def test_kept_tool_call_arguments_are_cleaned_as_they_are_replayed():
    row = ChatMessage(
        role="assistant",
        content="",
        tool_calls=[
            {"id": "c", "name": "t", "arguments": '{"a": "x\u200b\U000e0041y"}'}
        ],
        read_with=[],
    )
    sent = store._model_message(row, set())
    assert sent["tool_calls"][0]["function"]["arguments"] == '{"a": "xy"}'


def test_a_chat_upload_name_is_its_last_part_on_one_line():
    assert store._filename("C:\\Users\\x\\a\u2800\u2800b.txt") == "a b.txt"
    assert store._filename("dir/\u200bnote\ufe05.txt") == "note.txt"
    assert store._filename("") == "upload"


def test_text_stored_before_the_current_rule_is_shown_and_sent_as_it_requires(
    chat, llm
):
    person = chat.user("chat.use", "risk.read")
    cid = chat.start()
    llm.replies = [reply("Noted."), reply("Done.")]
    assert chat.say(cid, "First").status_code == 200
    hidden = "".join("\u200b" if bit == "0" else "\u200c" for bit in "0101100101")
    for row in chat.db.query(ChatMessage).filter_by(conversation_id=cid):
        row.content = f"{row.content}{hidden}\U000e0041"
    chat.db.add(
        ChatUpload(
            conversation_id=cid,
            user_id=person.id,
            filename=f"notes{hidden}.txt",
            size=1,
            data=b"x",
            text="x",
            expires_at=utc_now_naive() + timedelta(hours=1),
        )
    )
    chat.db.commit()
    view = chat.view(cid)
    assert [m["content"] for m in view["messages"]] == ["First", "Noted."]
    assert [u["filename"] for u in view["uploads"]] == ["notes.txt"]
    assert chat.say(cid, "Second").status_code == 200
    sent = llm.last_messages()
    assert "First" in [m["content"] for m in sent]
    assert not any(
        "\u200b" in (m["content"] or "") or "\u200c" in (m["content"] or "")
        for m in sent
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://example.test/a\u2800b",
        "https://example.test/a\ufffcb",
        "https://example.test/a\ufe01b",
        "https://example.test/a\u0338b",
        "https://example.test/\u202ecod.exe",
        "https://example.test/a\u00a0b",
        "https://trusted.example\u2215evil.test/",
        "https://ex\u2024ample.test/",
    ],
)
def test_a_link_with_a_character_shown_as_something_it_is_not_is_refused(url):
    assert links.misleading(url)
    with pytest.raises(ValueError):
        links.external_url(url)
    with pytest.raises(DomainError):
        clean_url(url)
    with pytest.raises(DomainError):
        frameworks.upstream_url(url)


def test_an_ordinary_link_is_kept():
    for url in ("https://b\u00fccher.example/caf\u00e9", "https://example.test/a b"):
        assert not links.misleading(url)
    assert links.external_url("https://example.test/x") == "https://example.test/x"
    # A link urlsplit cannot read has no host to check here; mosp refuses it.
    assert not links.misleading("http://[::1")


def _risk_on(db, asset_name, category_name, **fields):
    category = RiskCategory(name=category_name)
    db.add(category)
    db.flush()
    sub = RiskAssetSubcategory(name="Systems", category_id=category.id)
    db.add(sub)
    db.flush()
    asset = RiskAsset(name=asset_name, category_id=category.id, subcategory_id=sub.id)
    db.add(asset)
    db.flush()
    risk = Risk(asset_id=asset.id, **fields)
    db.add(risk)
    db.flush()
    return risk


def test_records_whose_labels_read_the_same_are_noted_whatever_their_fields(
    chat, monkeypatch
):
    reader = chat.user("chat.use", "risk.read")
    db = chat.db
    # The same title on two assets of one name in different categories, and a
    # title that differs only in spacing or by a letter drawn alike.
    crm = _risk_on(
        db,
        "Customer database",
        "Marketing",
        title="Ransomware",
        threat_summary="Encrypts the CRM",
    )
    payroll = _risk_on(
        db,
        "Customer database",
        "Finance",
        title="Ransomware",
        threat_summary="Encrypts payroll",
    )
    spaced = _risk_on(
        db, "Mail", "Office", title="Account  takeover", threat_summary="A"
    )
    alike = _risk_on(
        db, "Mail", "Office 2", title="Account t\u0430keover", threat_summary="B"
    )
    alone = _risk_on(db, "Laptops", "Hardware", title="Theft", threat_summary="C")
    db.commit()
    # Rows are compared a page at a time.
    monkeypatch.setattr(names, "_PAGE", 2)
    ids = [crm, payroll, spaced, alike, alone]
    shown = names.named(
        db,
        user_id=str(reader.id),
        arguments={"ids": [str(row.id) for row in ids]},
        skip=frozenset(),
    )
    note = " (another risk reads the same)"
    assert [shown[str(row.id)].endswith(note) for row in ids] == [
        True,
        True,
        True,
        True,
        False,
    ]
    assert shown[str(crm.id)] == (
        'Risk: "Ransomware" on asset "Customer database"; owned by no one' + note
    )


def test_a_role_owned_risk_is_bound_to_the_role_and_every_holder(chat):
    # Naming a risk binds the role that owns it as naming the role would: by
    # id and every holder, so another role of the same name, or a new holder,
    # makes the approval refuse.
    reader = chat.user("chat.use", "risk.read")
    alice, bob = chat.user(), chat.user()
    db = chat.db
    first, second = IsmsOrgNode(name="Ops"), IsmsOrgNode(name="Ops")
    db.add_all([first, second])
    db.flush()
    db.add_all(
        [
            IsmsOrgNodeUser(org_node_id=first.id, user_id=alice.id),
            IsmsOrgNodeUser(org_node_id=second.id, user_id=alice.id),
        ]
    )
    risk = _risk_on(
        db,
        "Payroll",
        "Finance",
        title="Fraud",
        threat_summary="A",
        risk_owner_role_id=first.id,
    )
    db.commit()

    def bound():
        db.expire_all()
        return names.checked(
            db,
            user_id=str(reader.id),
            arguments={"id": str(risk.id)},
            skip=frozenset(),
        )

    named, digest = bound()
    assert named[str(risk.id)].endswith('owned by role "Ops"')
    risk.risk_owner_role_id = second.id
    db.commit()
    moved = bound()
    assert moved[0] == (named, digest)[0] and moved[1] != digest
    db.add(IsmsOrgNodeUser(org_node_id=second.id, user_id=bob.id))
    db.commit()
    assert bound()[1] not in (digest, moved[1])


def test_a_role_owning_many_named_risks_is_bound_once(chat, monkeypatch):
    # The holders of a role that owns many of the risks a change names are
    # bound once, so the digest grows with the ids and holders, not both.
    reader = chat.user("chat.use", "risk.read")
    db = chat.db
    role = IsmsOrgNode(name="Everyone")
    db.add(role)
    db.flush()
    holders = [chat.user() for _ in range(5)]
    db.add_all(IsmsOrgNodeUser(org_node_id=role.id, user_id=u.id) for u in holders)
    risks = [
        _risk_on(
            db,
            f"Asset {n}",
            f"Category {n}",
            title=f"Risk {n}",
            threat_summary="T",
            risk_owner_role_id=role.id,
        )
        for n in range(20)
    ]
    db.commit()
    sizes = []
    real = names.hashlib.sha256
    monkeypatch.setattr(
        names.hashlib, "sha256", lambda data: sizes.append(len(data)) or real(data)
    )

    def bound(rows):
        ids = {"ids": [str(r.id) for r in rows]}
        return names.checked(
            db, user_id=str(reader.id), arguments=ids, skip=frozenset()
        )

    held = len(names._node(role, names._whole))
    built = []
    node = names._node
    monkeypatch.setattr(
        names, "_node", lambda row, clip: built.append(clip) or node(row, clip)
    )
    bound(risks[:1])
    bound(risks)
    # Each further risk adds its own label, not another copy of the holders,
    # and the holders are written out once.
    assert (sizes[1] - sizes[0]) / 19 < held
    assert built.count(names._whole) == 2
    digest = bound(risks)[1]
    db.delete(db.query(IsmsOrgNodeUser).filter_by(user_id=holders[0].id).one())
    db.commit()
    db.expire_all()
    assert bound(risks)[1] != digest


def test_checking_a_change_for_stray_keys_costs_no_more_than_the_change():
    fields = {"requirement": "A", "goal": {"k" * 200_000: [0] * 2_000}}
    tracemalloc.start()
    try:
        found = changes.stray_argument(
            "create_record", {"kind": "objective", "fields": fields}
        )
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert found == "fields.goal." + "k" * 79
    assert peak < 2_000_000
    # Keys inside a value whose field takes no object or list are refused too.
    for goal in ({"k": 1}, [{"k": 1}], [[{"k": 1}]]):
        assert changes.stray_argument(
            "create_record",
            {"kind": "objective", "fields": {"requirement": "A", "goal": goal}},
        )
    for goal in ({}, [], [1, "x"], "text"):
        assert not changes.stray_argument(
            "create_record",
            {"kind": "objective", "fields": {"requirement": "A", "goal": goal}},
        )
    # A reported key is clipped.
    found = changes.stray_argument(
        "create_record", {"kind": "risk", "fields": {"affected": [{"x" * 500: 1}]}}
    )
    assert found == "fields.affected[0]." + "x" * 79


def test_names_are_compared_in_the_database_alone(keen):
    # Python and PostgreSQL lower-case some letters differently ("İ"), so a
    # name is compared with the database's lower() on both sides, and names an
    # earlier release let in twice are found rather than failing the request.
    from app.db.models import IsmsLicense
    from app.services.isms import mutations

    db = keen.db
    db.add_all([IsmsLicense(name="Seat"), IsmsLicense(name="SEAT")])
    db.commit()
    assert mutations.license_by_name(db, "seat").name in {"Seat", "SEAT"}
    db.add(IsmsLicense(name="İ licence"))
    db.commit()
    found = mutations.license_by_name(db, "İ LICENCE")
    assert found is not None and found.name == "İ licence"
