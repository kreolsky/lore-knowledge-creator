"""The driver-owned turn path.

Part of the chat-completions system — the SYSTEM marker stays in
completions.py (the mechanical-split precedent: completions_turn). This
module owns ONE transport arm.

The driver owns every turn. This runs AFTER the shared setup (validation,
vision read — `_prepare_agent_turn_setup` in completions.py) and hands the send
over: ensure_fanout (the channel + the project-WS pump), the per-session
STANDING agent key (agent.keys.get_or_create_session_agent_key), and POST
/followup, which queues the send in the session's dsh inbox. The HTTP answer
is JSON — the frames live on the project WS (routes.chat.fanout) and the
reload path.

# ARCH: the preamble facts (the row ids, the user's text and attachments,
# context warnings) ride the send's prep to the driver and come back
# in `lore/claim` when dsh starts the turn; the channel mints the row pair and
# emits the preamble there (driver.subscription `_on_claim`). A refused send emits
# NO frames — another queued turn may be running, and a terminal frame would
# close ITS browser registration; the HTTP error status is the whole signal.

# ARCH: the turn's session_id on the wire is the DRIVER session id
# (compacted_from or the chat id) — the compaction continuation contract
# shared by the turn path's both arms.

# ARCH: the default `main-*` preload has ONE owner — `_preload_default_skills`
# here. It appends the MASK to the persona's preload list unless the persona's
# frontmatter says `preload_defaults: false`; the plugin expands it against
# the catalog it resolved. The backend reads no list's contents and no skill
# document, so every persona that predates the `main-*` skills keeps its
# document tools with no migration: it simply carries the mask like a chat
# with no persona at all.
"""
import asyncio
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, NamedTuple

import driver.timeline as timeline
import mcp_servers
import settings
from agent_config_load import instance_skill_disabled
from agent_skills import DEFAULT_SKILLS_MASK
from chat_auto_recall import (
    RecallResult,
    build_recall_block,
    gate_reason,
    no_recall,
    query_pieces,
    recall_landings,
    settle_query_embedding,
    start_query_embedding,
)
from chat_memory import build_memory_block, states_text
from chat_sessions.recall import CHAT_RECALL_SKILL
from driver.client import (
    PERPLEXITY_SEARCH_PINS,
    WEB_SEARCH_PROVIDERS,
    DriverLineUnreachable,
    DriverSecretMismatch,
    _build_turn_payload,
)
from driver.timeline import DriverTurnRefused
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from persona_settings import skill_hidden_by_persona

from db import get_db
from routes.chat.completions_turn import prepare_agent_turn
from routes.chat.fanout import ensure_fanout
from task_convention import doc_ref_id

if TYPE_CHECKING:  # no runtime import — completions imports THIS module lazily
    from routes.chat.completions import _AgentTurn

logger = logging.getLogger(__name__)

#: Why memory is off for a persona whose `allow` / `deny` hides chat-recall.
CHAT_RECALL_HIDDEN = "chat-recall hidden by this persona"


async def _record_error_quietly(turn, reason: str, source: str) -> None:
    try:
        from driver.persistence import _record_turn_error

        await _record_turn_error(
            assistant_msg_id=turn.assistant_msg_id,
            session_id=turn.session_id,
            reason=reason, source=source,
            user_id=turn.user.get("user_id", ""), project_id=turn.project_id,
        )
    except Exception:
        logger.warning("harness turn-error telemetry failed", exc_info=True)


async def _fail_harness_turn(
    turn, *, message: str, status: int, reason: str, source: str,
) -> None:
    """The terminal failure ladder: telemetry and the named HTTP refusal
    (nothing was queued, no row exists, no frame is emitted — module ARCH)."""
    await _record_error_quietly(turn, reason, source)
    raise HTTPException(status_code=status, detail=message)


async def _ensure_fanout_or_refuse(
    turn, session_id: str, driver_session_id: str,
) -> None:
    """Open the channel + project-WS pump for this session, refusing in the
    line-unavailable family when the channel cannot open."""
    try:
        fanout_ok = await ensure_fanout(
            session_id, driver_session_id=driver_session_id)
    except Exception as exc:
        # The channel not opening IS the line being unreachable — same
        # refusal family as the line-unavailable arm's DriverLineUnreachable.
        raise DriverLineUnreachable(
            turn.line.name, f"event channel: {exc}") from exc
    if not fanout_ok:
        raise RuntimeError(
            f"fan-out refused for session {session_id} (row flipped "
            f"mid-request?)"
        )


async def _turn_payload(turn: "_AgentTurn", plan, agent_key: str, driver_session_id: str) -> dict:
    """The /followup payload — _build_turn_payload is the one contract. The AI
    endpoint and key, the session title model and the web-search provider +
    credential are read per turn (admin override, else env), so an admin
    change reaches the harness on the next turn without a restart.

    WHY frozen at send: a queued message runs with the system prompt, model
    and context the user had when sending, even if an earlier queued turn
    edited a document — the prep is built here and never rebuilt at claim.
    Cost: a queued turn reasons over a pre-edit context snapshot until it
    re-reads via tools."""
    ai = await settings.get_all(["AI_API_URL", "AI_API_KEY"])
    # KeyError on the provider row is unreachable: `choices` refuses an
    # off-list value at import (env) and at PUT (override); the migration
    # deletes a persisted pre-change `off`.
    provider = await settings.get("WEB_SEARCH_PROVIDER")
    pin, credential_key = WEB_SEARCH_PROVIDERS[provider]
    if provider == "perplexity":
        pin = PERPLEXITY_SEARCH_PINS[await settings.get("PERPLEXITY_SEARCH_TYPE")]
    config = await settings.get_all(
        ["CHAT_TITLE_MODEL", credential_key])
    # The turn's MCP servers are the SENDER's (SYSTEM: mcp-servers): rendered
    # per user from their own stored keys, re-resolved every turn so a key
    # change, a toggle or a revoked server lands on the next message. Their
    # names ride the system prompt (prompt_section: "" for a user with no
    # servers, so everyone else's prompt stays byte-identical).
    mcp_entries = await mcp_servers.render_for_user(await get_db(), turn.user)
    return _build_turn_payload(
        model=turn.model,
        system_prompt=plan.system_prompt + mcp_servers.prompt_section(mcp_entries),
        tools=plan.tools, agent_key=agent_key, apply_mode=plan.apply_mode,
        session_id=driver_session_id,
        user_id=turn.user.get("user_id", ""),
        project_id=turn.project_id or "",
        document_id=turn.session.get("document_id"),
        prompt=plan.prompt, assistant_msg_id=turn.assistant_msg_id,
        time_stamps=plan.time_stamps,
        skills=plan.skill_docs,
        preload_skills=plan.preload_skills, memory_block=plan.memory_block,
        skill_allow=list(plan.persona.skill_allow), skill_deny=list(plan.persona.skill_deny),
        recall_block=plan.recall_block, recall_append=plan.recall_append,
        keep_tool_trace=plan.persona.keep_tool_trace,
        memory_persona=turn.session.get("system_prompt_id") or "",
        reasoning_effort=turn.reasoning_effort,
        ai_api_url=ai["AI_API_URL"], ai_api_key=ai["AI_API_KEY"],
        title_model=config["CHAT_TITLE_MODEL"],
        web_search_provider=pin,
        web_search_credential=config[credential_key],
        mcp_servers=mcp_entries,
    ) | _claim_facts(turn)


def _claim_facts(turn: "_AgentTurn") -> dict:
    """The facts `lore/claim` returns verbatim: the plugin keeps them with
    the queued message, and the channel mints the row pair and the preamble
    from them at claim time (the dsh message holds the assembled prompt, not
    the user's own text, so a row cannot be rebuilt from it)."""
    last = turn.body.messages[-1]
    return {
        "user_msg_id": turn.user_msg_id,
        "user_text": last.content,
        "images": last.images or [],
        # getattr: see _prompt_text — stubs of a message predate `files`.
        "files": [f.model_dump() for f in getattr(last, "files", None) or []],
        "warnings": list(turn.warnings),
    }


async def _stamp_origin_persona(session_id: str, persona_id: str | None) -> None:
    """Stamp the persona this chat STARTED with ("" = Default) on an unbound row.

    INVARIANT(persisted): origin_persona_id is stamped at the first turn, then
    follows every persona change of the conversation.
    Why: operator ruling — persona and memory are one choice.
    A system_prompt_id PATCH writes it (chat_sessions/update.py) and is never
    NONE, so the WHERE never overwrites it. Derived rows (branch, compaction
    continuation) copy it at their mint, so their first turn never re-stamps.
    """
    db = await get_db()
    await db.query(
        "UPDATE type::record('chat_sessions', $sid) SET origin_persona_id = $p "
        "WHERE origin_persona_id IS NONE",
        {"sid": session_id, "p": persona_id or ""},
    )


def _memory_needs_build(stored: dict | None) -> bool:
    """True until the chat row records memory that carried chats.

    WHY a record with `regimes > 0` (the states carried) counts as built: the plugin never replaces a
    same-persona block, so a states-only block recorded as unbuilt would be
    rebuilt (and its header docs rescanned) every turn while the model kept the
    first one.
    The twin of `_RECORD_REBUILDS["memory"]` (WHY there) — change both.
    WHY `chats == []` rebuilds too (when no state was carried): an empty block injected nothing (the
    plugin skips ''), so a persona switched to mid-chat, or labelling that
    finished since, still brings memory at a later turn. A persona switch
    rebuilds via `_persona_switched`. The plugin keeps at most one
    `lore-memory` node per surface and replaces it only on a persona change
    (INVARIANT in harness-driver/plugin/src/preload.ts), so a rebuild never
    doubles it.
    """
    return (not stored or stored.get("error") is not None
            or not (stored.get("chats") or stored.get("regimes")))


def _persona_switched(stored: dict | None, persona_id: str) -> bool:
    """True when the record was built for a persona other than the current one.
    A record without `persona_id` (written before the tag) counts as the same
    persona — the plugin never swaps an untagged block either."""
    recorded = (stored or {}).get("persona_id")
    return recorded is not None and recorded != persona_id


def _recall_exclude(stored: dict | None, memory: dict | None, keep_tool_trace: bool) -> set[str]:
    """User message ids already in the model's context: every landing's quotes ∪
    the exchanges the memory block quotes (`memory.quoted`; the caller passes None on
    the turn that replaces that block) ∪ the agent's own chat-recall reads (`seen`) — those only while the persona
    keeps its tool trace: with `keep_tool_trace: false` a finished turn's tool
    results leave the model view (harness-driver/plugin/src/tool-trace.ts), so
    those exchanges are NOT in context and may be recalled.
    WHY the rule lives here, not in the tool route: the route does not resolve
    the persona; it records every read, the turn decides what still counts."""
    out = set((stored or {}).get("seen") or []) if keep_tool_trace else set()
    for landing in recall_landings(stored):
        out.update(landing.get("quoted") or [])
    out.update((memory or {}).get("quoted") or [])
    return out


def _turn_warning(turn: "_AgentTurn", code: str, detail: str | None) -> None:
    """A persona-setting complaint as a turn warning (nothing when there is none)."""
    if detail:
        turn.warnings.append({"code": code, "id": None, "detail": detail})


#: The persona keys whose complaint is relayed as a turn warning, and its code.
#: `chat_memory_budget` (invalid or above the ceiling — the turn runs on the layer
#: below or the ceiling), `base_prompt`, `states_under` (and `regimes_under`, its former name), `compass`, `memory_candidates_personal` and the skill lists every turn, the order only once
#: memory is on (_attach_chat_memory).
_SETTING_WARNINGS = {
    "chat_memory_budget": "persona_memory_budget",
    "chat_memory_order": "persona_memory_order",
    "states_under": "persona_states_under",
    "regimes_under": "persona_states_under",
    "compass": "persona_compass",
    "base_prompt": "persona_base_prompt",
    "memory_candidates_personal": "persona_memory_candidates_personal",
    "skills": "persona_skills",
    "allow": "persona_skill_allow",
    "deny": "persona_skill_deny",
}


def _relay_complaint(turn: "_AgentTurn", plan, *keys: str) -> None:
    """Each key's complaint (PersonaSettings.complaint) as its turn warning."""
    for key in keys:
        _turn_warning(turn, _SETTING_WARNINGS[key], plan.persona.complaint(key))


def _preload_default_skills(plan) -> None:
    """The default `main-*` skills join the persona's preload list (the ONE
    owner — module ARCH), as the mask the plugin expands. A persona that
    lists the mask itself does not get it twice."""
    if plan.persona.preload_defaults and DEFAULT_SKILLS_MASK not in plan.preload_skills:
        plan.preload_skills.append(DEFAULT_SKILLS_MASK)


def _memory_blocker(plan) -> str | None:
    """Why the persona's own settings turn memory off although it asks for it —
    chat-recall hidden by its `allow` / `deny` — or None. Memory is read through
    chat-recall's tools, so a persona hiding the skill gets no half-memory.

    WHY a one-name matcher here (persona_settings.skill_hidden_by_persona): the
    plugin drops the skill from the catalog, but the memory build has to stop
    before the turn leaves — and this expands no mask against a catalog."""
    if skill_hidden_by_persona(CHAT_RECALL_SKILL, plan.persona.skill_allow, plan.persona.skill_deny):
        return CHAT_RECALL_HIDDEN
    return None


def _memory_off(plan, sid: str, stored: dict | None, off: dict, persona_id: str, reason: str) -> None:
    """Memory is off although the persona asks for it: log why, and record the
    off state with `reason` on the chat row unless it already holds exactly it
    for this persona (the chat's memory icon turns red with the reason)."""
    logger.warning("chat memory off session=%s persona=%r: %s", sid, persona_id, reason)
    if not stored or stored.get("error") != reason or _persona_switched(stored, persona_id):
        plan.memory_record = off | {"error": reason}


async def _attach_chat_memory(turn: "_AgentTurn", plan) -> None:
    """Memory ON (the persona's budget) and chat-recall served (enabled by the
    admin, not hidden by the persona) ⇒ until the chat has memory, build the block and a pending record (run_harness_turn
    writes it once the send is accepted). A broken budget or a hidden chat-recall
    records why memory is off; auto-recall gets its own attempt.

    WHY a build failure does not fail the turn: the block is agent-only context
    — the chat works without it, and the exception is logged.
    """
    stored = turn.session.get("memory")
    persona_id = turn.session.get("system_prompt_id") or ""
    off = {"message_id": turn.user_msg_id, "chats": [], "error": None, "persona_id": persona_id}
    sid = turn.session_id
    # Every turn, memory on or off: a persona asking for auto-recall or states it cannot get says so.
    _turn_warning(turn, "persona_recall_budget", plan.persona.recall_error)
    _relay_complaint(turn, plan, "base_prompt", "states_under", "regimes_under", "compass",
                     "chat_memory_budget", "memory_candidates_personal", "skills", "allow", "deny")
    # Every turn, memory on or off: the plugin swaps the newest recall node on any switch.
    plan.recall_record = _recall_after_switch(turn.session.get("recall"), persona_id, turn.user_msg_id)
    if plan.persona.memory_error is not None:
        _memory_off(plan, sid, stored, off, persona_id, plan.persona.memory_error)
        return
    # WHY memory-off records a switch: the record then names the off persona,
    # so a switch BACK rebuilds (chats = [] rebuilds by itself).
    if plan.persona.chat_memory_budget <= 0:
        logger.info("chat memory skipped session=%s persona=%r: chat_memory_budget is 0 "
                    "(admin default, profile or persona)", sid, persona_id)
        if _persona_switched(stored, persona_id):
            plan.memory_record = off
        return
    if (reason := _memory_blocker(plan)) is not None:
        _memory_off(plan, sid, stored, off, persona_id, reason)
        return
    db = await get_db()
    # Admin off-switch, shared with labelling: topics without the tools to
    # open them would mislead.
    if await instance_skill_disabled(db, CHAT_RECALL_SKILL):
        logger.warning("chat memory skipped session=%s persona=%r: chat-recall disabled by admin",
                       sid, persona_id)
        if _persona_switched(stored, persona_id):
            plan.memory_record = off
        return
    _relay_complaint(turn, plan, "chat_memory_order")
    await _memory_then_recall(turn, plan, db, persona_id, stored, off)


async def _memory_then_recall(turn: "_AgentTurn", plan, db, persona_id: str,
                              stored: dict | None, off: dict) -> None:
    """The start turn — the memory block is built, the similar exchanges INSIDE it, no
    landing — or a later one: the block is kept and auto-recall may land.

    WHY the recall prepared first: its query embedding is an HTTP call and runs as a
    task while the Surreal reads before the search do — they share no transport; the
    `finally` leaves no embedding task pending on any exit."""
    start = _memory_needs_build(stored) or _persona_switched(stored, persona_id)
    prep = await _prepare_auto_recall(turn, plan, db, persona_id, start)
    try:
        if start:
            await _build_chat_memory(turn, plan, db, persona_id, off, prep)
        else:
            logger.info("chat memory kept session=%s persona=%r: already received %d chats, %d states",
                        turn.session_id, persona_id, len(stored.get("chats") or []), stored.get("regimes") or 0)
            if isinstance(prep, _RecallPrep):
                await _attach_auto_recall(turn, plan, db, persona_id, prep)
    finally:
        if isinstance(prep, _RecallPrep) and prep.vectors is not None:
            settle_query_embedding(prep.vectors)


async def _earlier_user_messages(db, sid: str) -> int:
    """User messages of the chat row before this send."""
    # The send's own row is minted at the claim, so the row's user messages are
    # exactly the earlier ones — this send is the next.
    rows = await db.query(
        "SELECT count() AS n FROM messages WHERE chat_id = $sid AND role = 'user' "
        "AND deleted_at IS NONE GROUP ALL",
        {"sid": sid},
    ) or []
    return int((rows[0] or {}).get("n") or 0)


async def _previous_exchange(db, sid: str, own_id: str) -> tuple[str | None, str | None]:
    """The chat row's latest live user message before this send and its latest
    answer with text — `(None, None)` on the first message.
    WHY from the DB, never `body.parent_id`: that is an unvalidated client hint."""
    rows = await db.query(
        "SELECT id, content, created_at FROM messages WHERE chat_id = $sid AND role = 'user' "
        "AND deleted_at IS NONE AND id != $own ORDER BY created_at DESC LIMIT 1",
        {"sid": sid, "own": own_id},
    ) or []
    if not rows:
        return None, None
    user = rows[0]
    answers = await db.query(
        "SELECT content, created_at FROM messages WHERE parent_id = $id AND role = 'assistant' "
        "AND deleted_at IS NONE ORDER BY created_at DESC",
        {"id": str(user["id"]).split(":", 1)[-1]},
    ) or []
    answer = next((r["content"] for r in answers if (r.get("content") or "").strip()), None)
    return user.get("content") or "", answer


async def _in_recall_window(db, sid: str, persona) -> bool:
    """Whether this send is among the chat row's first `chat_recall_turns` user messages.
    WHY the start turn is not exempt: a chat with nothing to remember stays a start turn
    on every message (_memory_needs_build) and would search forever."""
    if await _earlier_user_messages(db, sid) < persona.chat_recall_turns:
        return True
    logger.info("chat auto-recall skipped session=%s: past its first %d user messages",
                sid, persona.chat_recall_turns)
    return False


def _recall_tokens_left(sid: str, persona, persona_id: str, stored: dict | None) -> int:
    """What the current landings left of `chat_recall_budget`, the chat's total (a landing
    recorded without `tokens` counts as 0); 0 = no landing may be added, with the reason logged."""
    # WHY an untagged landing stops recall: a record written before the persona
    # tag can never take a further landing — the CAS in _RECORD_REBUILDS needs
    # `persona_id = $p` and the plugin never adds beside an untagged node
    # (memoryAction) — so a search would only burn an embedding + KNN per turn.
    if (stored or {}).get("message_id") and (stored or {}).get("persona_id") is None:
        logger.info("chat auto-recall skipped session=%s persona=%r: untagged landing "
                    "(record predates the persona tag)", sid, persona_id)
        return 0
    spent = sum(landing.get("tokens") or 0 for landing in recall_landings(stored))
    if spent >= persona.chat_recall_budget:
        logger.info("chat auto-recall skipped session=%s persona=%r: %d of %d tokens already recalled",
                    sid, persona_id, spent, persona.chat_recall_budget)
        return 0
    return persona.chat_recall_budget - spent


class _RecallPrep(NamedTuple):
    stored: dict | None
    budget: int  # a later turn's tokens left; the start turn spends the memory budget instead
    previous_user: str | None
    previous_answer: str | None
    vectors: asyncio.Task | None


def _recall_failed(turn: "_AgentTurn") -> None:
    """Log the current exception and warn the turn that recall did not happen."""
    logger.exception("chat auto-recall failed session=%s", turn.session_id)
    turn.warnings.append({"code": "persona_recall_failed", "id": None,
                          "detail": "Earlier conversations close to this message could not be recalled"})


async def _prepare_auto_recall(
    turn: "_AgentTurn", plan, db, persona_id: str, start: bool,
) -> "_RecallPrep | str":
    """This turn's recall attempt with its query inputs — the previous exchange outside
    `message` mode, and the query embedding started as a task when its pieces need no model
    call (query_pieces) and the message passes gate_reason — or why there is none: `off` (no
    budget, past the window, on a later turn nothing left to spend) or `failed` (warned)."""
    persona = plan.persona
    if persona.chat_recall_budget <= 0:
        return "off"
    stored = plan.recall_record or turn.session.get("recall")
    sid = turn.session_id
    left = persona.chat_recall_budget if start else _recall_tokens_left(sid, persona, persona_id, stored)
    if left <= 0 or not await _in_recall_window(db, sid, persona):
        return "off"
    text = turn.body.messages[-1].content
    mode = persona.chat_recall_query
    try:
        previous_user, previous_answer = (None, None) if mode == "message" \
            else await _previous_exchange(db, sid, turn.user_msg_id)
        pieces = None if gate_reason(text) else await query_pieces(text, mode, previous_user)
        vectors = await start_query_embedding(pieces) if pieces else None
    except Exception:  # noqa: BLE001 — a query, a settings load
        _recall_failed(turn)
        return "failed"
    return _RecallPrep(stored, left, previous_user, previous_answer, vectors)


async def _search_recall(turn: "_AgentTurn", plan, db, persona_id: str, prep: _RecallPrep,
                         *, budget: int, exclude: set[str]) -> RecallResult:
    """One recall attempt over the turn's message (chat_auto_recall.py decides WHAT).

    WHY a failed recall does not fail the turn: the block is agent-only context,
    and a turn warning says it did not happen — the person must not read
    silence as "never discussed". Nothing is recorded for it, so a later turn
    tries again.
    """
    persona = plan.persona
    try:
        result = await build_recall_block(
            db, session_id=turn.session_id, session=turn.session,
            user_id=turn.user.get("user_id", ""), project_id=turn.project_id or "",
            persona_id=persona_id, text=turn.body.messages[-1].content,
            budget=budget, mode=persona.chat_recall_query,
            previous_user=prep.previous_user, previous_answer=prep.previous_answer,
            exclude=exclude, vectors=prep.vectors,
        )
    except Exception:  # noqa: BLE001 — the embedding call, the 3 s bound, a query
        _recall_failed(turn)
        return no_recall("failed")
    _turn_warning(turn, "persona_recall_query", result.warning)
    return result


async def _attach_auto_recall(turn: "_AgentTurn", plan, db, persona_id: str,
                              prep: _RecallPrep) -> None:
    """Auto-recall on a later turn: a landing of its own, within what is left of the
    chat's `chat_recall_budget` — the block into `plan`, the pending record written by
    run_harness_turn once the send is accepted (_prepare_auto_recall decides WHEN)."""
    stored = prep.stored
    result = await _search_recall(
        turn, plan, db, persona_id, prep, budget=prep.budget,
        exclude=_recall_exclude(stored, turn.session.get("memory"), plan.persona.keep_tool_trace))
    plan.recall_block = result.block
    if result.block:
        # WHY the stored message_id too: a compaction empties `landings` but the
        # newest node may survive — a same-persona block must append, never be dropped.
        plan.recall_append = bool(recall_landings(stored)) or bool((stored or {}).get("message_id"))
        plan.recall_record = _recall_record(stored, turn.user_msg_id, persona_id, result)


def _recall_record(stored: dict | None, message_id: str, persona_id: str, result) -> dict:
    """The pending record: stored ∪ the new landing — `stored` already as the
    plugin left the surface on a persona switch (_recall_after_switch). The new
    node is the newest, so `off_at` goes. `seen` is the tool route's own field:
    the write keeps the row's (_RECORD_VALUES)."""
    landing = {"message_id": message_id, "quoted": list(result.quoted), "tokens": result.tokens}
    return {"message_id": message_id, "persona_id": persona_id, "chats": result.chats,
            "landings": recall_landings(stored) + [landing]}


def _recall_after_switch(stored: dict | None, persona_id: str, message_id: str) -> dict | None:
    """The recall record as the plugin leaves the surface on a persona switch,
    or None (no record, or no switch). The plugin replaces only the NEWEST
    `lore-recall` node — with the new persona's block or the off note — so the
    newest landing leaves the model's view, unless the newest node is already
    an off note (`off_at`: the user message of the turn that put it there).
    The result names the new persona and the off note this turn leaves; a
    landing on this same turn replaces that note (_recall_record drops `off_at`).
    WHY recorded on every switched turn, recall on or off: a switch away to a
    persona without recall and back would otherwise keep counting — and
    excluding — a landing the model no longer sees."""
    if not stored or not _persona_switched(stored, persona_id):
        return None
    landings = recall_landings(stored)
    kept = landings if stored.get("off_at") else landings[:-1]
    out = stored | {
        "persona_id": persona_id, "landings": kept, "off_at": message_id}
    if kept != landings:
        out |= {"message_id": kept[-1]["message_id"] if kept else None, "chats": []}
    return out


async def _build_chat_memory(turn: "_AgentTurn", plan, db, persona_id: str, off: dict,
                             prep: "_RecallPrep | str") -> None:
    """The start turn: the persona's block — the states on their own budget, then the exchanges
    close to the message and recent chats inside `chat_memory_budget` — into `plan` with its pending record
    (`off` + the chats it carries and the exchanges it quotes). `prep` a string = no
    search, and why; the block is then states and recent chats."""
    persona = plan.persona
    states, states_count = await _states_section(turn, plan)
    if isinstance(prep, _RecallPrep):
        # WHY memory=None: this block replaces the one those quotes sat in.
        recall = await _search_recall(
            turn, plan, db, persona_id, prep,
            budget=persona.chat_memory_budget,
            exclude=_recall_exclude(prep.stored, None, persona.keep_tool_trace))
    else:
        recall = no_recall(prep)
    try:
        plan.memory_block, record = await build_memory_block(
            db, session_id=turn.session_id, session=turn.session,
            user_id=turn.user.get("user_id", ""), project_id=turn.project_id or "",
            persona_id=persona_id, budget=persona.chat_memory_budget,
            order=persona.chat_memory_order, recall=recall,
            states=states, states_count=states_count,
        )
    except Exception:
        logger.exception("chat memory block failed session=%s", turn.session_id)
        return
    # WHY the stored field keeps the name `regimes`: an internal counter nobody sees,
    # and a rename costs a migration of every chat row.
    plan.memory_record = off | record | {"regimes": states_count}
    logger.info("chat memory built session=%s persona=%r chats=%d states=%d block_chars=%d",
                turn.session_id, persona_id, len(record["chats"]),
                states_count, len(plan.memory_block or ""))


async def _states_section(turn: "_AgentTurn", plan) -> tuple[str, int]:
    """The «In effect now» section for the persona's `states_under` ("", 0 = none).
    A state too big to load whole is named to the person as a turn warning.
    WHY a missing / unreadable / unresolvable folder is a turn warning, not a
    failure: the chat works without it, and silence would read as "no states"."""
    under = plan.persona.states_under
    if not under:
        return "", 0
    folder = doc_ref_id(under)
    try:
        if folder is None:
            raise HTTPException(404, "states_under is not a document link or id")
        text, count, over = await states_text(
            turn.user, turn.project_id or "", folder, datetime.now(timezone.utc))
    except HTTPException as exc:
        logger.warning("chat memory states skipped session=%s under=%r: %s",
                       turn.session_id, under, exc)
        _turn_warning(turn, "persona_states_under",
                      "the states folder is not found or not readable — no states shown")
        return "", 0
    if over:
        logger.warning("chat memory states over budget session=%s titles=%r", turn.session_id, over)
        _turn_warning(turn, "persona_states_over",
                      f"states over the size limit, only their titles are loaded: {', '.join(over)}")
    return text, count


# The chat row's block records and the states in which each is rewritten
# beside a persona change. `memory`: an errored record, or one without chats and states — exactly
# the states that rebuild the block. `recall`: a compare-and-set on the landings
# count read with the session (`$prev`) — a further same-persona landing records
# only over the record it was built from.
_RECORD_REBUILDS = {
    # WHY these states: exactly the ones `_memory_needs_build` rebuilds in, its
    # twin — Python decides whether to build, this race-safe conditional write decides whether to record; a state in one only builds a
    # block that is never recorded, or records over one that was never rebuilt.
    "memory": "OR {f}.error IS NOT NONE OR (array::len({f}.chats ?? []) = 0 AND ({f}.regimes ?? 0) = 0) ",
    # WHY CAS: of two quick sends that both built a further landing, only the
    # first records (the WHY in _record_chat_block); a legacy record without
    # `landings` counts as one, as recall_landings reads it.
    # A record without `message_id` holds only `seen` (the Tool-API route wrote
    # it before any landing) — no landing to guard.
    "recall": "OR {f}.message_id IS NONE "
              "OR ({f}.persona_id = $p AND array::len({f}.landings ?? [{{}}]) = $prev) ",
}

# The value each record is written as. WHY `recall` keeps the row's `seen`: the
# Tool-API chat-recall route appends to it at any moment (its own union), so
# the value read with the session may already be stale.
_RECORD_VALUES = {
    "memory": "$r",
    "recall": "object::extend($r, {{ seen: {f}.seen ?? [] }})",
}


async def _record_chat_block(
    session_id: str, field: str, record: dict | None, stored: dict | None,
) -> dict | None:
    """Store `record` on the chat row's `field` — `memory` or `recall` — unless
    the row already holds a record built for the record's persona; returns the
    row's record after the write (`stored`, the record read with the session,
    when there is nothing to write). `field` is a key of _RECORD_REBUILDS: the
    lookup runs before any SQL is built, so the field name is never free text.

    WHY conditional: of two quick sends that both built a block, only the
    first records — its message_id is the turn the plugin injected into.
    WHY a failed write does not fail the send: the turn is already queued — an
    error answer would make the browser resend it; the next turn rebuilds and
    records again.
    """
    if record is None:
        return stored
    db = await get_db()
    rebuild = _RECORD_REBUILDS[field].format(f=field)
    value = _RECORD_VALUES[field].format(f=field)
    try:
        rows = await db.query(
            f"UPDATE type::record('chat_sessions', $sid) SET {field} = {value} "
            f"WHERE {field} IS NONE {rebuild}"
            f"OR ({field}.persona_id IS NOT NONE AND {field}.persona_id != $p) RETURN AFTER",
            {"sid": session_id, "r": record, "p": record.get("persona_id"),
             "prev": len(recall_landings(stored)) if field == "recall" else 0},
        ) or []
        if not rows:
            logger.info("chat %s record kept session=%s: the row already holds one", field, session_id)
            rows = await db.query(
                f"SELECT {field} FROM type::record('chat_sessions', $sid)", {"sid": session_id},
            ) or []
        else:
            logger.info("chat %s recorded session=%s chats=%d error=%r", field, session_id,
                        len(record.get("chats") or []), record.get("error"))
    except Exception:
        logger.exception("chat %s record write failed session=%s", field, session_id)
        return stored
    return rows[0].get(field) if rows else None


async def _record_turn_blocks(
    turn: "_AgentTurn", memory_record: dict | None, recall_record: dict | None,
) -> dict:
    """Store the turn's pending records on the chat row, as `{memory, recall}` —
    each the row's record after the write.

    WHY after the accept, never inside it: a send refused by the driver after
    a write would leave a record that stops every later rebuild — the agent
    would never get the block while the row claims it did.
    """
    out: dict = {}
    for field, record in (("memory", memory_record), ("recall", recall_record)):
        out[field] = await _record_chat_block(
            turn.session_id, field, record, turn.session.get(field))
    return out


async def _accept_harness_turn(
    turn: "_AgentTurn", driver_session_id: str,
) -> tuple[dict, dict | None, dict | None]:
    """The accepted-send core: fan-out, prep, standing key, followup.
    Returns the followup reply and the pending memory and recall records."""
    session_id = turn.session_id
    await _ensure_fanout_or_refuse(turn, session_id, driver_session_id)
    await _stamp_origin_persona(session_id, turn.session.get("system_prompt_id"))

    plan = await prepare_agent_turn(
        session=turn.session, body=turn.body, vision_ok=turn.vision_ok,
        project_id=turn.project_id, user=turn.user, toolset=turn.toolset,
        capability_is_mutating=turn.capability_is_mutating,
    )
    _preload_default_skills(plan)
    await _attach_chat_memory(turn, plan)

    from agent.keys import get_or_create_session_agent_key

    agent_key = await get_or_create_session_agent_key(
        turn.user.get("user_id", ""), turn.project_id or "", session_id,
    )

    payload = await _turn_payload(turn, plan, agent_key, driver_session_id)
    return (await timeline.post_followup(payload, line=turn.line),
            plan.memory_record, plan.recall_record)


def _refuse_unconfigured_line() -> None:
    """The line-unavailable refusal: no channel exists to carry frames, so
    the HTTP status is the whole signal. Checked BEFORE ensure_fanout — an
    unconfigured line would otherwise hang the subscribe ack wait."""
    raise HTTPException(
        status_code=503,
        detail=(
            "Agent line unavailable — the agent service is disabled. "
            "Enable the agent service to chat."
        ),
    )


async def run_harness_turn(turn: "_AgentTurn") -> JSONResponse:
    """Hand one send to the driver. Called from create_completion after the
    shared setup; the turn runs when dsh claims the queued message."""
    session_id = turn.session_id
    driver_session_id = turn.session.get("compacted_from") or session_id

    if turn.line is None:
        _refuse_unconfigured_line()

    async def _fail(**kw) -> None:
        await _fail_harness_turn(turn, **kw)

    try:
        reply, memory_record, recall_record = await _accept_harness_turn(turn, driver_session_id)
    except DriverTurnRefused as exc:
        await _fail(
            message=str(exc), status=422,
            reason="driver_turn_refused", source="followup")
    except DriverSecretMismatch:
        await _fail(
            message=DriverSecretMismatch.CAUSE,
            status=502, reason="driver_secret_mismatch", source="followup")
    except DriverLineUnreachable as exc:
        await _fail(
            message=(
                f"Agent line unavailable — the {exc.line_name} service is "
                "not reachable. Enable the agent service to chat."
            ),
            status=502, reason="agent_line_unreachable", source="setup")
    except Exception:
        logger.exception("harness turn setup failed session=%s", session_id)
        await _fail(
            message="Agent setup failed — please try again",
            status=500, reason="agent_setup_failed", source="setup")

    records = await _record_turn_blocks(turn, memory_record, recall_record)
    return JSONResponse({
        "accepted": True,
        "user_msg_id": turn.user_msg_id,
        "assistant_msg_id": turn.assistant_msg_id,
        "dsh_session_id": reply.get("dsh_session_id"),
        "message_id": reply.get("message_id"),
        "memory": records["memory"],
        "recall": records["recall"],
    })
