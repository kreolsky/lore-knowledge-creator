"""Persona frontmatter — the settings a persona document declares above its text.

A persona document MAY open with a YAML frontmatter block: first line exactly
`---`, closed by a lone `---` line (the skill-document format, skills.ts
parseSkillDoc). Anchored at the very start — a `---` later in the body is prose.
The regex is doc_properties.FRONTMATTER_RE (the ONE tree splitter): a persona
that works as a persona can never disagree with the props grammar.

# WHY a Python parser beside the plugin's skill parser: the persona is a
# document the backend already reads and injects, and its settings are needed
# by the backend (preload list, memory budget) — no plugin code runs there.
# Skill documents stay parsed only by the plugin.

# ARCH: three states of a skill for a persona, ONE visible set deciding all
# three (harness-driver/plugin/src/skills.ts splitVisibleSkills expands the
# masks; this module only parses the lists):
#   - preloaded   — named by `skills`, or by the default `main-*` mask unless
#                   `preload_defaults: false`; activated before the first step.
#   - visible     — in the catalog; the agent loads it when a request needs it.
#   - hidden      — outside `allow`, or matched by `deny`: not in the catalog,
#                   not loadable, its pack tools not callable.
# Precedence, one order for every skill name: deny > allow > skills ("a ban
# always beats a permission"). The backend expands NO mask against a catalog —
# the plugin does; the one exception is `skill_hidden_by_persona`, the backend's
# matcher for the ONE name it must decide itself (chat-recall, see
# routes/chat/completions_harness._attach_chat_memory).

# WHY a module of its own under the agent-config split (ARCH in agent_config.py):
# PURE over strings, beside agent_skills — no DB, no loader import — so the
# turn path reads the persona's settings without the config subtree.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

import yaml

from doc_properties import FRONTMATTER_RE

#: How many left-open topics lead the memory block when a persona says nothing (`chat_threads`):
#: none — «Left open» costs budget, so a persona turns it on explicitly.
CHAT_THREADS_DEFAULT = 0


@dataclass(frozen=True)
class PersonaSettings:
    """A persona document split into the text injected under `# Persona` and the
    settings its frontmatter declares. `warnings` are the parse complaints, for
    the caller to log once with the persona id (the parse itself is pure)."""
    body: str
    skills: tuple[str, ...] = ()
    # 0 = chat memory OFF; a positive int = memory ON with this token budget.
    chat_memory_budget: int = 0
    # The memory block's chat order: "recent" (newest first) or "document"
    # (chats under the current document's subtree first, then newest).
    chat_memory_order: str = "recent"
    # How many of the newest left-open / put-off topics lead the memory block
    # («Left open», chat_memory); 0 = none, the default. Meaningful only while memory is ON.
    chat_threads: int = CHAT_THREADS_DEFAULT
    # The regimes folder (`regimes_under`): a Lore link or bare id, kept raw —
    # resolved to an id where the regimes are read (chat_memory.regimes_text).
    regimes_under: str | None = None
    # 0 = auto-recall OFF; a positive int = ON with this token budget. It works
    # only while memory is ON: the recalled exchanges are found through the
    # memory block's own candidates (chat_auto_recall.py).
    chat_recall_budget: int = 0
    # False = the default `main-*` skills are NOT preloaded; they stay visible
    # and the agent loads them when a request needs them. Only `skills` names
    # what starts preloaded.
    preload_defaults: bool = True
    # False = AGENT_BASE_PERSONA_PROMPT is dropped; the persona's own text is
    # the agent's whole role.
    base_prompt: bool = True
    # False = once a turn is over, its tool calls and results leave the model
    # view (one receipt line per call stays); the chat still shows them all.
    keep_tool_trace: bool = True
    # The catalog whitelist: skill names or prefix masks. Empty = everything.
    skill_allow: tuple[str, ...] = ()
    # Hidden skills: names or masks. A hidden skill is not in the catalog.
    skill_deny: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    # Why memory is OFF although the frontmatter asks for it: an invalid
    # `chat_memory_budget`, or unreadable frontmatter that mentions it. None =
    # no such complaint. A bad `chat_memory_order` is NOT one — memory stays
    # on with `recent`.
    memory_error: str | None = None
    # Why auto-recall is OFF although the frontmatter asks for it: an invalid
    # `chat_recall_budget`, no working `chat_memory_budget` beside it, or
    # unreadable frontmatter that mentions only it. None = no such complaint.
    recall_error: str | None = None

    def complaint(self, key: str) -> str | None:
        """The parse complaint about `key`'s setting, for the chat to say (None = none)."""
        return next((w for w in self.warnings if w.startswith(key)), None)


def parse_persona(content: str) -> PersonaSettings:
    """Split a persona document's optional frontmatter off its text.

    Keys read: `skills` (preloaded skill names or masks), `allow` (the catalog whitelist), `deny` (hidden
    skills), `preload_defaults` (`false` = the default `main-*` skills are not preloaded), `base_prompt`
    (`false` = the base persona prompt is dropped), `keep_tool_trace` (`false` = finished turns' tool trace
    collapses to a receipt), `chat_memory_budget` (positive int = memory ON), `chat_memory_order` (`recent`
    | `document`, absent = `recent`), `chat_threads` (non-negative int = left-open topics leading the memory
    block, absent = 0), `regimes_under` (link or id of the regimes folder) and `chat_recall_budget`
    (positive int = auto-recall ON, only while memory is ON). Other keys are ignored silently. Malformed
    YAML or a non-mapping block ⇒ the WHOLE content is the body (the pre-frontmatter behaviour) + a
    warning; a bad read key ⇒ its fallback + a warning.
    """
    raw = content or ""
    match = FRONTMATTER_RE.match(raw)
    if not match:
        return PersonaSettings(body=raw.strip())
    # A broken block that mentions a budget is the owner's memory, not just
    # unread settings — the chat says why it is off.
    block = match.group(1)
    asks_memory, asks_recall = "chat_memory_budget" in block, "chat_recall_budget" in block
    try:
        data = yaml.safe_load(block)
    except yaml.YAMLError as exc:
        return _unreadable(raw, f"malformed frontmatter YAML: {' '.join(str(exc).split())}",
                           asks_memory, asks_recall)
    data = {} if data is None else data
    if not isinstance(data, dict):
        return _unreadable(raw, "frontmatter is not a YAML mapping", asks_memory, asks_recall)
    warnings: list[str] = []
    # Every key is read BEFORE the settings are built: the constructor freezes
    # `warnings` as it is called — a key parsed inside it would lose its complaint.
    skills = _persona_skills(data.get("skills"), warnings, "skills")
    skill_allow = _persona_skills(data.get("allow"), warnings, "allow")
    skill_deny = _persona_skills(data.get("deny"), warnings, "deny")
    budget = _read(data, warnings, "chat_memory_budget")
    order, threads = _read(data, warnings, "chat_memory_order"), _read(data, warnings, "chat_threads")
    regimes_under = _persona_regimes_under(data, warnings, memory_on=budget > 0)
    recall = _persona_recall_budget(data, warnings, memory_on=budget > 0)
    flags = {key: _read(data, warnings, key) for key in ("preload_defaults", "base_prompt", "keep_tool_trace")}
    settings = PersonaSettings(
        body=raw[match.end():].strip(), skills=skills, regimes_under=regimes_under,
        chat_memory_budget=budget, chat_memory_order=order, chat_threads=threads,
        warnings=tuple(warnings), chat_recall_budget=recall,
        skill_allow=skill_allow, skill_deny=skill_deny, **flags,
    )
    return replace(settings, memory_error=settings.complaint("chat_memory_budget"),
                   recall_error=settings.complaint("chat_recall_budget"))


def skill_entry_matches(name: str, entry: str) -> bool:
    """Does one `allow` / `deny` / `skills` entry name the skill `name`?

    An entry is an exact skill name, or a PREFIX mask written with a trailing
    `*` (`main-*` names every skill whose name starts with `main-`). Only a
    trailing `*` is a mask: `a*b` is a (non-matching) name.

    WHY a twin of the plugin's expansion (harness-driver/plugin/src/skills.ts
    skillEntryMatches): the backend expands no mask against a catalog — the
    plugin owns the catalog — but it must decide ONE name itself before the
    turn leaves (is chat-recall hidden by this persona), so it carries the
    same entry rule for that single name. The two must agree; change both.
    """
    if entry.endswith("*"):
        return name.startswith(entry[:-1])
    return name == entry


def skill_hidden_by_persona(name: str, allow: Sequence[str], deny: Sequence[str]) -> bool:
    """Is the skill `name` outside this persona's visible set?

    The same precedence the plugin applies to the whole catalog, for ONE name:
    deny > allow. Hidden when a `deny` entry names it, or when `allow` is given
    and none of its entries names it.
    """
    if any(skill_entry_matches(name, entry) for entry in deny):
        return True
    return bool(allow) and not any(skill_entry_matches(name, entry) for entry in allow)


def _unreadable(raw: str, warning: str, asks_memory: bool, asks_recall: bool) -> PersonaSettings:
    """An unreadable block: the whole content is the body plus the one complaint
    — on the memory record when the block mentions the memory budget, as the
    recall warning when it mentions only the recall budget (relayed once)."""
    return PersonaSettings(
        body=raw.strip(), warnings=(warning,),
        memory_error=warning if asks_memory else None,
        recall_error=warning if asks_recall and not asks_memory else None,
    )


def _persona_skills(value: object, warnings: list[str], key: str) -> tuple[str, ...]:
    """A skill-name-or-mask list (`skills`, `allow`, `deny`): non-empty strings,
    deduplicated in order; anything else warns."""
    if value is None:
        return ()
    if not isinstance(value, list):
        warnings.append(f"{key} must be a list of skill names, got {type(value).__name__}")
        return ()
    names = [v.strip() for v in value if isinstance(v, str) and v.strip()]
    if len(names) != len(value):
        warnings.append(f"{key}: non-string or empty entries ignored")
    return tuple(dict.fromkeys(names))


def _int_from(low: int) -> Callable[[object], bool]:
    """An int of at least `low` — bool is an int subclass, and `true` is not a number."""
    return lambda value: isinstance(value, int) and not isinstance(value, bool) and value >= low


def _is_bool(value: object) -> bool:
    return isinstance(value, bool)


_MEMORY_ORDERS = ("recent", "document")

#: Every scalar key: `key → (default, valid, complaint)`. The complaint is formatted
#: with the bad value; it starts with the key (PersonaSettings.complaint finds it so).
_KEYS: dict[str, tuple[object, Callable[[object], bool], str]] = {
    "chat_memory_budget": (0, _int_from(1),
                           "chat_memory_budget must be a positive integer, got {value!r} — chat memory off"),
    "chat_recall_budget": (0, _int_from(1),
                           "chat_recall_budget must be a positive integer, got {value!r} — auto-recall off"),
    "chat_memory_order": ("recent", lambda value: value in _MEMORY_ORDERS,
                          f"chat_memory_order must be one of {', '.join(_MEMORY_ORDERS)}, got {{value!r}} — recent"),
    "chat_threads": (CHAT_THREADS_DEFAULT, _int_from(0),
                     "chat_threads must be a non-negative integer, got {value!r} — no threads shown"),
    "regimes_under": (None, lambda value: isinstance(value, str) and bool(value.strip()),
                      "regimes_under must be a document link or id, got {value!r} — no regimes shown"),
    # Keys that only `false` turns off: absent or invalid ⇒ on.
    "preload_defaults": (True, _is_bool,
                         "preload_defaults must be true or false, got {value!r} — the default skills are preloaded"),
    "base_prompt": (True, _is_bool, "base_prompt must be true or false, got {value!r} — the base persona prompt is kept"),
    "keep_tool_trace": (True, _is_bool, "keep_tool_trace must be true or false, got {value!r} — the tool trace is kept"),
}


def _read(data: dict, warnings: list[str], key: str):
    """`key` by its `_KEYS` row: absent ⇒ the default silently; valid ⇒ itself;
    else the default plus the key's complaint."""
    default, valid, complaint = _KEYS[key]
    if key not in data:
        return default
    value = data[key]
    if valid(value):
        return value
    warnings.append(complaint.format(value=value))
    return default


def _persona_recall_budget(data: dict, warnings: list[str], *, memory_on: bool) -> int:
    """`chat_recall_budget` by `_read`, and 0 + warning without memory."""
    value = _read(data, warnings, "chat_recall_budget")
    if value and not memory_on:
        warnings.append("chat_recall_budget needs chat_memory_budget — auto-recall off")
        return 0
    return value


def _persona_regimes_under(data: dict, warnings: list[str], *, memory_on: bool) -> str | None:
    """`regimes_under` by `_read`, kept raw but stripped, and None + warning without memory."""
    value = _read(data, warnings, "regimes_under")
    if value is None:
        return None
    if not memory_on:
        warnings.append("regimes_under needs chat_memory_budget — no regimes shown")
        return None
    return value.strip()
