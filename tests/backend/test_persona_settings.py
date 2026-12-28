"""persona frontmatter — the auto-recall budget's gate (persona_settings.py), and
the skill lists that decide what a persona preloads, sees and hides."""

from types import SimpleNamespace

from persona_settings import (
    PersonaSettings,
    parse_persona,
    resolve_agent_settings,
    skill_entry_matches,
    skill_hidden_by_persona,
)

INHERITED = "— the inherited value is used"


def resolved(content: str, admin: dict | None = None, profile: dict | None = None) -> PersonaSettings:
    """A persona document's turn settings over the given layers (none = built-in defaults)."""
    return resolve_agent_settings(admin or {}, profile or {}, parse_persona(content))


# TEST-WHY: pure-logic-edge — chat_recall_budget is off when absent, on as an int beside a working chat_memory_budget, an invalid one falls to the layer below with one named complaint, and a persona asking for it without memory is off with its own complaint.
def test_recall_budget_needs_a_valid_int_and_memory():
    assert resolved("Just text").chat_recall_budget == 0
    assert resolved("---\nchat_memory_budget: 1500\n---\nbody").recall_error is None

    on = resolved("---\nchat_memory_budget: 1500\nchat_recall_budget: 2000\n---\nbody")
    assert (on.chat_recall_budget, on.chat_memory_budget, on.recall_error) == (2000, 1500, None)
    assert (on.body, on.warnings) == ("body", ())

    for bad, shown in (('"2000"', "'2000'"), ("-5", "-5"), ("true", "True"), ("2.5", "2.5")):
        broken = resolved(f"---\nchat_memory_budget: 1500\nchat_recall_budget: {bad}\n---\nbody")
        assert broken.chat_recall_budget == 0
        assert broken.chat_memory_budget == 1500, "a broken recall budget leaves memory on"
        assert broken.recall_error == f"chat_recall_budget must be a non-negative integer, got {shown} {INHERITED}"

    without_memory = resolved("---\nchat_recall_budget: 2000\n---\nbody")
    assert (without_memory.chat_recall_budget, without_memory.memory_error) == (0, None)
    assert without_memory.recall_error == "chat_recall_budget needs chat_memory_budget — auto-recall off"
    broken_memory = resolved("---\nchat_memory_budget: none\nchat_recall_budget: 2000\n---\nbody")
    assert (broken_memory.chat_recall_budget, broken_memory.memory_error) == (0, None)
    assert broken_memory.complaint("chat_memory_budget").startswith("chat_memory_budget must be")
    assert broken_memory.recall_error.startswith("chat_recall_budget needs chat_memory_budget")

    # Unreadable frontmatter: the whole content is the body, and the one
    # complaint is relayed once — on the memory record when it concerns memory.
    unreadable = resolved("---\nchat_recall_budget: [2000\n---\nbody")
    assert unreadable.body.startswith("---") and unreadable.chat_recall_budget == 0
    assert unreadable.recall_error is not None and unreadable.memory_error is None
    both = resolved("---\nchat_memory_budget: [1500\nchat_recall_budget: [2000\n---\nbody")
    assert both.memory_error is not None and both.recall_error is None


# TEST-WHY: pure-logic-edge — the cascade's own contract: persona > profile > admin per key, an explicit 0 is a value that turns memory off, an invalid layer falls to the one below, and every layer is clamped to the admin ceiling (a persona's clamp is a complaint, the others only a log).
def test_resolve_precedence_ceiling_and_explicit_zero():
    admin = {"AGENT_DEFAULT_CHAT_MEMORY_BUDGET": 8000, "AGENT_DEFAULT_CHAT_RECALL_BUDGET": 4000,
             "CHAT_MEMORY_MAX_TOKENS": 10000, "AGENT_DEFAULT_KEEP_TOOL_TRACE": True}
    default = resolve_agent_settings(admin, {}, PersonaSettings(body=""))
    assert (default.chat_memory_budget, default.chat_recall_budget) == (8000, 4000), "Default inherits the admin"
    profile = resolve_agent_settings(admin, {"chat_memory_budget": 6000, "keep_tool_trace": False},
                                     PersonaSettings(body=""))
    assert (profile.chat_memory_budget, profile.keep_tool_trace) == (6000, False)
    assert resolved("---\nchat_memory_budget: 2000\n---\nb", admin, {"chat_memory_budget": 0}
                    ).chat_memory_budget == 2000, "the persona beats the profile"

    off = resolved("---\nchat_memory_budget: 0\n---\nb", admin, {"chat_memory_budget": 6000})
    assert (off.chat_memory_budget, off.chat_recall_budget, off.recall_error) == (0, 0, None), \
        "an explicit 0 turns memory off, and an inherited recall goes quietly with it"
    assert resolve_agent_settings(admin, {"chat_memory_budget": 0}, PersonaSettings(body="")).chat_memory_budget == 0

    bad_profile = resolve_agent_settings(admin, {"chat_memory_budget": "6000"}, PersonaSettings(body=""))
    assert bad_profile.chat_memory_budget == 8000, "an invalid profile value falls to the admin"
    bad_persona = resolved('---\nchat_memory_budget: "2000"\n---\nb', admin, {"chat_memory_budget": 6000})
    assert bad_persona.chat_memory_budget == 6000 and bad_persona.memory_error is None
    assert bad_persona.complaint("chat_memory_budget").startswith("chat_memory_budget must be")

    clamped = resolved("---\nchat_memory_budget: 90000\n---\nb", admin)
    assert clamped.chat_memory_budget == 10000
    assert clamped.complaint("chat_memory_budget") == "chat_memory_budget 90000 is above the admin ceiling — 10000 is used"
    over_admin = resolve_agent_settings({**admin, "AGENT_DEFAULT_CHAT_MEMORY_BUDGET": 20000}, {},
                                        PersonaSettings(body=""))
    assert (over_admin.chat_memory_budget, over_admin.warnings) == (10000, ()), \
        "a clamp of the admin layer is logged, not shown as a persona complaint"


# TEST-WHY: pure-logic-edge — a persona's skill lists decide three things from one visible set (what preloads, what is hidden, whether memory may build); the False-only flags and the mask matcher are edge-laden and need no DB.
async def test_skill_visibility_decides_the_preload_and_turns_memory_off():
    from agent_skills import DEFAULT_SKILLS_MASK
    from routes.chat.completions_harness import (
        CHAT_RECALL_HIDDEN,
        _attach_chat_memory,
        _preload_default_skills,
    )

    plain = resolved("---\nchat_memory_budget: 1500\n---\nbody")
    assert (plain.skills, plain.skill_allow, plain.skill_deny) == ((), (), ())
    assert (plain.preload_defaults, plain.base_prompt, plain.warnings) == (True, True, ())

    listed = resolved(
        "---\nskills: [main-read, main-*]\nallow: [main-*, web-search]\n"
        "deny: [main-files, chat-recall]\npreload_defaults: false\nbase_prompt: false\n---\nbody")
    assert listed.skills == ("main-read", "main-*"), "a list entry is a name or a prefix mask"
    assert listed.skill_allow == ("main-*", "web-search")
    assert listed.skill_deny == ("main-files", "chat-recall")
    assert (listed.preload_defaults, listed.base_prompt, listed.warnings) == (False, False, ())
    assert parse_persona("---\nskills: [main-read, main-read, '']\n---\nbody").skills == ("main-read",)

    # The two flags are turned off by `false` ONLY: anything else keeps the
    # inherited value (on) and says so.
    for bad, shown in (('"no"', "'no'"), ("0", "0"), ("none", "'none'")):
        off = resolved(f"---\npreload_defaults: {bad}\nbase_prompt: {bad}\n---\nbody")
        assert (off.preload_defaults, off.base_prompt) == (True, True), bad
        assert off.warnings == (
            f"base_prompt must be true or false, got {shown} — the base persona prompt is kept",
            f"preload_defaults must be true or false, got {shown} {INHERITED}",
        )
    assert parse_persona("---\npreload_defaults: true\nbase_prompt: true\n---\nbody").warnings == ()
    sloppy = parse_persona("---\nskills: main-read\nallow: [main-*, 4]\ndeny: nope\n---\nbody")
    assert (sloppy.skills, sloppy.skill_allow, sloppy.skill_deny) == ((), ("main-*",), ())
    assert sloppy.warnings == (
        "skills must be a list of skill names, got str — nothing extra is preloaded",
        "allow: non-string or empty entries ignored",
        "deny must be a list of skill names, got str — no skill is hidden",
    )

    # The entry rule, the twin of the plugin's expansion: an exact name, or a
    # prefix before a TRAILING star — nothing else is a mask.
    assert skill_entry_matches("main-read", "main-read")
    assert skill_entry_matches("main-read", "main-*")
    assert skill_entry_matches("web-search", "*"), "a bare star names every skill"
    assert not skill_entry_matches("main-read", "main"), "a prefix without the star is a name"
    assert not skill_entry_matches("main-read", "ma*in"), "only a trailing star is a mask"
    assert not skill_entry_matches("web-search", "main-*")

    # One name against the lists — deny > allow.
    assert not skill_hidden_by_persona("tables", (), ())
    assert skill_hidden_by_persona("tables", ("main-*",), ()), "outside allow"
    assert not skill_hidden_by_persona("main-files", ("main-*",), ("main-edit",))
    assert skill_hidden_by_persona("main-files", ("main-*",), ("main-files",)), "allow + deny ⇒ hidden"
    assert skill_hidden_by_persona("chat-recall", ("main-*", "chat-recall"), ("chat-*",)), "a deny mask"

    # The default preload has ONE owner: the mask is appended unless the
    # persona turned the defaults off, and never twice.
    plan = SimpleNamespace(persona=PersonaSettings(body=""), preload_skills=["web-search"])
    _preload_default_skills(plan)
    assert plan.preload_skills == ["web-search", DEFAULT_SKILLS_MASK]
    _preload_default_skills(plan)
    assert plan.preload_skills == ["web-search", DEFAULT_SKILLS_MASK]
    off = SimpleNamespace(persona=PersonaSettings(body="", preload_defaults=False), preload_skills=["main-read"])
    _preload_default_skills(off)
    assert off.preload_skills == ["main-read"]

    # A persona that hides chat-recall gets no half-memory: memory is off with
    # the reason recorded for the chat, and nothing is preloaded. (The visible
    # half — memory building for a persona that keeps chat-recall — is the
    # memory suites' and the drive's to prove: it needs the DB and the index.)
    def turn(stored=None):
        return SimpleNamespace(session={"memory": stored, "system_prompt_id": "p1"},
                               user_msg_id="u1", session_id="s1", warnings=[])

    def persona_plan():
        persona = PersonaSettings(body="", chat_memory_budget=16000, skill_deny=("chat-recall",))
        return SimpleNamespace(persona=persona, preload_skills=[], memory_record=None)

    first = persona_plan()
    await _attach_chat_memory(turn(), first)
    assert first.memory_record == {
        "message_id": "u1", "chats": [], "error": CHAT_RECALL_HIDDEN, "persona_id": "p1"}
    assert first.preload_skills == [], "chat-recall is not preloaded for a persona that hides it"
    kept = persona_plan()
    await _attach_chat_memory(turn(first.memory_record), kept)
    assert kept.memory_record is None, "the chat already holds this persona's reason — nothing rewritten"
    assert not skill_hidden_by_persona("chat-recall", ("main-*", "chat-recall"), ())


# TEST-WHY: pure-logic-edge — states_under: a string is kept raw while memory is on, absent is None silently, a number / empty / a list ⇒ None plus ONE warning naming the key, and a valid one without chat_memory_budget ⇒ None plus the needs-memory warning; the former name `regimes_under` sets nothing and says so, unless the new key is there too.
def test_states_under_parse():
    on = "chat_memory_budget: 1500\n"
    assert resolved(f"---\n{on}states_under: abc123\n---\nb").states_under == "abc123"
    link = resolved(f'---\n{on}states_under: "[Op](doc:abc)"\n---\nb')
    assert link.states_under == "[Op](doc:abc)" and link.warnings == ()
    assert resolved("---\nchat_memory_order: recent\n---\nb").states_under is None
    off = resolved("---\nstates_under: abc123\n---\nb")
    assert off.states_under is None
    assert off.warnings == ("states_under needs chat_memory_budget — no states shown",)
    for bad in ("42", '""', "[a, b]"):
        p = resolved(f"---\n{on}states_under: {bad}\n---\nb")
        assert p.states_under is None
        assert len(p.warnings) == 1 and p.warnings[0].startswith("states_under")
    old = resolved(f"---\n{on}regimes_under: abc123\n---\nb")
    assert old.states_under is None
    assert old.complaint("regimes_under") == "regimes_under is now states_under — no states shown"
    both = resolved(f"---\n{on}regimes_under: abc\nstates_under: abc123\n---\nb")
    assert both.states_under == "abc123" and both.warnings == ()


# TEST-WHY: pure-logic-edge — the auto-recall window and query keys: defaults (10 messages, the message as the query), 0 / a bad mode fall to the layer below with a named complaint, and the dropped chat_recall_max is inert, not an error.
def test_recall_window_and_query_mode():
    default = resolved("Just text")
    assert (default.chat_recall_turns, default.chat_recall_query) == (10, "message")
    admin = {"AGENT_DEFAULT_CHAT_RECALL_TURNS": 20, "AGENT_DEFAULT_CHAT_RECALL_QUERY": "context"}
    on = resolved("---\nchat_recall_turns: 50\nchat_recall_max: 3\nchat_recall_query: model\n---\nb", admin)
    assert (on.chat_recall_turns, on.chat_recall_query, on.warnings) == (50, "model", ())
    inherited = resolved("Just text", admin)
    assert (inherited.chat_recall_turns, inherited.chat_recall_query) == (20, "context")
    bad = resolved("---\nchat_recall_turns: 0\nchat_recall_query: smart\n---\nb", admin)
    assert (bad.chat_recall_turns, bad.chat_recall_query) == (20, "context")
    assert bad.complaint("chat_recall_turns") == f"chat_recall_turns must be a positive integer, got 0 {INHERITED}"
    assert bad.complaint("chat_recall_query").startswith("chat_recall_query must be one of message, context, model")
