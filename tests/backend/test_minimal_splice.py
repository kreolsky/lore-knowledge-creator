"""minimal_splice_text / surgical_splice_text — writers keep Yjs anchors on the unchanged text.

A note anchor is a pair of sticky indices; a wholesale replace (delete all + insert)
used to orphan every one of them. Every fixture carries Cyrillic AND an astral char
(😀) on both sides of the anchor: pycrdt counts UTF-8 bytes, sticky indices count
UTF-16, Python counts code points — an ASCII fixture cannot catch a unit mix-up.
"""

import asyncio
import time

import pytest
from helpers import join_collab_ws, project_collab_url
from pycrdt import Assoc, Doc, Snapshot, StickyIndex, Text
from textmatch import AppliedUnverifiedError, minimal_splice_text, surgical_splice_text

ANCHOR = "якорь 😀 фраза"
BEFORE = "# Глава 😀 первая\nВступление про замок.\nСтрока до: "
AFTER = " — и дальше 😀 текст.\nЕщё строка.\n## Конец\n"
ORIGINAL = BEFORE + ANCHOR + AFTER
# Restore-style rewrite: lines changed, added and removed on both sides of the anchor,
# the anchor's own line edited right up to its boundary.
REWRITTEN = (
    "# Глава 😀 вторая\nНовая строка 😀 сверху.\nСтрока ДО: "
    + ANCHOR
    + " — и потом 😀 иное.\n## Конец\nХвост.\n"
)


def _cp_to_u16(s: str, i: int) -> int:
    return len(s[:i].encode("utf-16-le")) // 2


def _anchor_pair(text: Text) -> tuple[StickyIndex, StickyIndex]:
    s = str(text)
    start = s.index(ANCHOR)
    end = start + len(ANCHOR)
    return (
        text.sticky_index(_cp_to_u16(s, start), Assoc.AFTER),
        text.sticky_index(_cp_to_u16(s, end), Assoc.BEFORE),
    )


def _varuints(buf: bytes):
    i = 0
    while i < len(buf):
        n = shift = 0
        while True:
            byte = buf[i]
            i += 1
            n |= (byte & 0x7F) << shift
            shift += 7
            if byte < 0x80:
                break
        yield n


def _deleted_ranges(doc: Doc) -> dict[int, list[tuple[int, int]]]:
    """The doc's delete set, read from the v1 snapshot encoding (delete set first)."""
    nums = _varuints(Snapshot.from_doc(doc).encode())
    ranges: dict[int, list[tuple[int, int]]] = {}
    for _ in range(next(nums)):
        client = next(nums)
        ranges[client] = [(next(nums), next(nums)) for _ in range(next(nums))]
    return ranges


def _anchor_alive(doc: Doc, pair: tuple[StickyIndex, StickyIndex]) -> bool:
    """True iff every item from the start anchor's to the end anchor's is undeleted.

    WHY item ids, not `get_index()`: pycrdt 0.14.6 mixes units on multi-item
    non-ASCII text (preceding items summed in UTF-8 bytes, the in-item offset in
    UTF-16 — "before в" in 'аЖбв' resolves to 5), so a resolved index cannot be
    trusted here. The fixtures insert the anchor in ONE op, so its clocks are one
    contiguous run of a single client.
    """
    start, end = (si.to_json()["item"] for si in pair)
    assert start["client"] == end["client"]
    lo, hi = start["clock"], end["clock"]  # end is BEFORE-assoc: the last anchored char
    return not any(
        clock < hi + 1 and lo < clock + length
        for clock, length in _deleted_ranges(doc).get(start["client"], [])
    )


def _anchor_kept(doc: Doc, text: Text, pair: tuple[StickyIndex, StickyIndex]) -> bool:
    """The anchor's own items survive and still spell ANCHOR, uninterrupted."""
    return _anchor_alive(doc, pair) and str(text).count(ANCHOR) == 1


def _doc_with(content: str) -> tuple[Doc, Text]:
    doc = Doc()
    text = doc.get("content", type=Text)
    text += content
    return doc, text


@pytest.fixture
def _clear_sessions():
    from collab.registry import _sessions
    _sessions.clear()
    yield
    for session in _sessions.values():
        session.stop_periodic_flush()
        if session._batch_task and not session._batch_task.done():
            session._batch_task.cancel()
    _sessions.clear()


def test_live_wholesale_keeps_anchor(sync_app, collab_project, _clear_sessions) -> None:
    from collab.events import apply_external_content_change
    from collab.registry import _session_key, _sessions

    pid, doc_id, admin_token, *_ = collab_project
    with sync_app.websocket_connect(
        project_collab_url(pid, admin_token), cookies={"lore_session": admin_token}
    ) as ws:
        join_collab_ws(ws, doc_id)
        ws.receive_text()
        session = _sessions[_session_key("doc", doc_id)]
        text = session._get_text()
        del text[0:len(text)]
        text += ORIGINAL  # one op: the anchor is one contiguous clock run
        pair = _anchor_pair(text)

        loop = asyncio.get_event_loop()
        assert loop.run_until_complete(
            apply_external_content_change("doc", doc_id, REWRITTEN, already_persisted=True)
        ) is True
        assert session.content == REWRITTEN
        assert _anchor_kept(session.ydoc, text, pair)


def _big(lines: int, tag: str) -> str:
    return "".join(
        (ANCHOR + "\n") if i == 2500 else f"Строка {i} 😀 {tag} про замок и его владельца, ещё слова.\n"
        for i in range(lines)
    )


def _every_kth_line(k: int):
    return lambda old: "".join(
        line.replace("замок", "дом") if i % k == 0 else line
        for i, line in enumerate(old.splitlines(keepends=True))
    )


@pytest.mark.parametrize("make_new,keeps_anchor", [
    pytest.param(lambda old: _big(5300, "новая"), True, id="every-line-changed"),
    pytest.param(_every_kth_line(2), False, id="dense-edits-replaced-whole"),
    pytest.param(_every_kth_line(128), True, id="scattered-edits-diffed"),
])
def test_300k_rewrite_is_fast(make_new, keeps_anchor: bool) -> None:
    old = _big(5300, "старая")
    assert len(old) >= 300_000
    new = make_new(old)
    doc, text = _doc_with(old)
    pair = _anchor_pair(text)
    t0 = time.perf_counter()
    minimal_splice_text(text, new)
    elapsed = time.perf_counter() - t0
    assert str(text) == new
    assert _anchor_alive(doc, pair) is keeps_anchor
    # WHY: the budget guards against an order-of-magnitude regression, not runner load:
    # scattered-edits takes 0.08s on an idle gray and up to 0.35s inside a full `-n 4`
    # run, while an uncapped char-wise diff (_CHAR_DIFF_CAP / _MAX_CHANGED_RUNS lifted)
    # does not finish in 120s.
    assert elapsed < 1.0, f"{elapsed:.3f}s"


# TEST-WHY: data-loss — a byte-offset slip in the span-relative diff deletes the wrong text
def test_surgical_splice_diffs_inside_span_keeps_inner_anchor() -> None:
    from note_anchors import anchor_space, build_anchor, resolve_anchor, utf16_to_cp
    from textmatch import _diff_spans

    head = "# Глава 😀 первая\nСтрока до: "
    span = "красный 😀 замок стоит на холме,\nрядом старый мост 🌉 и река."
    new_span = "алый 😀 замок стоит на горе,\nрядом новый мост 🌉 и широкое озеро."
    tail = " — и дальше 😀 текст.\n"
    current = head + span + tail
    assert len(_diff_spans(span, new_span)) >= 3  # several runs, not one whole-span swap
    from_cp, to_cp = len(head), len(head) + len(span)
    doc, text = _doc_with(current)
    word_cp = current.index("замок")
    anchor = build_anchor(
        anchor_space(doc), _cp_to_u16(current, word_cp), _cp_to_u16(current, word_cp + len("замок")),
    )

    with pytest.raises(AppliedUnverifiedError):
        surgical_splice_text(text, from_cp, to_cp, new_span, original_text=span[1:] + "x")
    assert str(text) == current

    with doc.transaction():  # the callers' outer transaction
        surgical_splice_text(text, from_cp, to_cp, new_span, original_text=span)
    after = str(text)
    assert after == current[:from_cp] + new_span + current[to_cp:]
    rng = resolve_anchor(anchor_space(doc), *anchor)
    assert rng.state == "ok"
    assert after[utf16_to_cp(after, rng.start):utf16_to_cp(after, rng.end)] == "замок"
