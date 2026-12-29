"""Persona frontmatter — the settings a persona document declares above its text.

A persona document MAY open with a YAML frontmatter block: first line exactly
`---`, closed by a lone `---` line (the skill-document format, skills.ts
parseSkillDoc). Anchored at the very start — a `---` later in the body is prose.
The regex is doc_properties.FRONTMATTER_RE (the ONE tree splitter): a persona
that works as a persona can never disagree with the props grammar.

# WHY a Python parser beside the plugin's skill parser: the persona is a
# document the backend already reads and injects, and its settings are needed
# by the backend (preload list, memory budget) — no plugin code runs there.
# For the chat, skill documents stay parsed only by the plugin.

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

# ARCH: the agent settings cascade — admin panel, then the user's profile
# (users.agent_defaults), then the persona's frontmatter; each layer overrides
# only the keys it names, strongest last (resolve_agent_settings). AGENT_KEYS is
# the ONE description of a cascaded key: the frontmatter parse, the admin
# setting names it declares (config/agent_defaults.py) and the profile endpoint
# (routes/cabinet_agent.py) all read it. Every number is clamped to its admin
# ceiling whatever layer set it. The body, `base_prompt`, the skill lists and
# `states_under` are persona-only.

# WHY a module of its own under the agent-config split (ARCH in agent_config.py):
# PURE over strings, beside agent_skills — no DB, no loader import — so the
# turn path reads the persona's settings without the config subtree.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace

import yaml

from doc_properties import FRONTMATTER_RE

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PersonaSettings:
    """A persona document split into the text injected under `# Persona` and the
    settings its frontmatter declares. `warnings` are the parse complaints, for
    the caller to log once with the persona id (the parse itself is pure).

    parse_persona fills the persona-only fields and `overrides`; the cascaded
    fields (AGENT_KEYS) hold the turn's values only once resolve_agent_settings
    has merged the layers."""
    body: str
    skills: tuple[str, ...] = ()
    # 0 = chat memory OFF; a positive int = memory ON with this token budget.
    chat_memory_budget: int = 0
    # The memory block's chat order: "recent" (newest first) or "document"
    # (chats under the current document's subtree first, then newest).
    chat_memory_order: str = "recent"
    # The states folder (`states_under`): a Lore link or bare id, kept raw —
    # resolved to an id where the states are read (chat_memory.states_text).
    states_under: str | None = None
    # The compass (`compass`): one short line repeated in every turn's ground
    # (completions_turn.prepare_agent_turn), stripped. None = no line.
    compass: str | None = None
    # 0 = auto-recall OFF, the start block's search included; a positive int = ON, the
    # total its later landings may add to one chat. It works
    # only while memory is ON: the recalled exchanges are found through the
    # memory block's own candidates (chat_auto_recall.py).
    chat_recall_budget: int = 0
    # Auto-recall is attempted on the chat row's first N user messages.
    chat_recall_turns: int = 10
    # How the recall query is formed (RECALL_QUERY_MODES, chat_auto_recall.py).
    chat_recall_query: str = "message"
    # False = the default `main-*` skills are NOT preloaded; they stay visible
    # and the agent loads them when a request needs them. Only `skills` names
    # what starts preloaded.
    preload_defaults: bool = True
    # False = AGENT_BASE_PERSONA_PROMPT is dropped; the persona's own text is
    # the agent's whole role.
    base_prompt: bool = True
    # False = once a turn is over, its tool results leave the model view (the
    # calls and the loaded skills stay); the chat still shows them all.
    keep_tool_trace: bool = True
    # True = facts of `personal` topics may be offered for the project's shared memory
    # (memory/chat_candidates.py).
    memory_candidates_personal: bool = False
    # The catalog whitelist: skill names or prefix masks. Empty = everything.
    skill_allow: tuple[str, ...] = ()
    # Hidden skills: names or masks. A hidden skill is not in the catalog.
    skill_deny: tuple[str, ...] = ()
    # The cascaded keys the frontmatter names with a valid value — the persona
    # layer of resolve_agent_settings. An invalid one is not here (its complaint is).
    overrides: Mapping[str, object] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    # Why memory is OFF although the frontmatter asks for it: unreadable
    # frontmatter that mentions `chat_memory_budget`. None = no such complaint.
    # An invalid budget is NOT one — the layer below decides, the complaint says so.
    memory_error: str | None = None
    # The complaint about auto-recall: an invalid `chat_recall_budget`, one the
    # persona names without memory on, or unreadable frontmatter that mentions
    # only it. None = no such complaint.
    recall_error: str | None = None

    def complaint(self, key: str) -> str | None:
        """The parse complaint about `key`'s setting, for the chat to say (None = none)."""
        return next((w for w in self.warnings if w.startswith(key)), None)


def parse_persona(content: str) -> PersonaSettings:
    """Split a persona document's optional frontmatter off its text.

    Persona-only keys: `skills` (preloaded skill names or masks), `allow` (the catalog whitelist), `deny`
    (hidden skills), `base_prompt` (`false` = the base persona prompt is dropped), `states_under` (link
    or id of the states folder), `compass` (one line repeated on every turn) and `memory_candidates_personal`
    (`true` = personal facts may be offered for shared memory). The cascaded keys
    (AGENT_KEYS) land in `overrides` when present and valid; resolve_agent_settings merges them over the
    admin and profile layers. Other keys are ignored silently. Malformed YAML or a non-mapping block ⇒ the WHOLE content is the body (the pre-frontmatter
    behaviour) + a warning; a bad key ⇒ dropped (persona-only: its fallback) + a warning.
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
    states_under = _read(data, warnings, "states_under")
    # The key's former name does nothing — it must say so, or the persona loses its
    # states silently.
    if "regimes_under" in data and "states_under" not in data:
        warnings.append("regimes_under is now states_under — no states shown")
    base_prompt = _read(data, warnings, "base_prompt")
    compass = _read(data, warnings, "compass")
    personal = _read(data, warnings, "memory_candidates_personal")
    overrides = _read_overrides(data, warnings)
    settings = PersonaSettings(
        body=raw[match.end():].strip(), skills=skills, base_prompt=base_prompt,
        states_under=states_under.strip() if states_under else None,
        compass=compass.strip() if compass else None, memory_candidates_personal=personal,
        skill_allow=skill_allow, skill_deny=skill_deny, overrides=overrides,
        warnings=tuple(warnings),
    )
    return replace(settings, recall_error=settings.complaint("chat_recall_budget"))


def resolve_agent_settings(
    admin: Mapping[str, object], profile: Mapping[str, object], persona: PersonaSettings,
) -> PersonaSettings:
    """The turn's settings: every cascaded key from the strongest layer that
    names it (persona > profile > admin > AGENT_KEYS default), numbers clamped
    to their admin ceiling, then the cross-key rules on the merged values.

    `admin` is keyed by setting name (each AgentKey's `admin` and `ceiling`,
    as settings.get_all returns them); `profile` by cascaded key, None = unset.
    An invalid value in a layer is skipped — the layer below wins; the persona's
    own were dropped with their complaint at parse. A clamp of the persona's
    value is a complaint the chat relays; any clamp is logged with its layer.
    """
    warnings = list(persona.warnings)
    values: dict[str, object] = {}
    for key, spec in AGENT_KEYS.items():
        layers = (("admin", admin.get(spec.admin)), ("profile", profile.get(key)),
                  ("persona", persona.overrides.get(key)))
        layer, value = "built-in", spec.default
        for name, candidate in layers:
            if candidate is None:
                continue
            if not spec.valid(candidate):
                logger.warning("agent setting %s: %s value %r is invalid — the layer below is used",
                               key, name, candidate)
                continue
            layer, value = name, candidate
        ceiling = admin.get(spec.ceiling) if spec.ceiling else None
        if ceiling is not None and value > ceiling:
            logger.warning("agent setting %s: %s value %d above the admin ceiling — clamped to %d",
                           key, layer, value, ceiling)
            if layer == "persona":
                warnings.append(f"{key} {value} is above the admin ceiling — {ceiling} is used")
            value = ceiling
        values[key] = value
    memory_on = values["chat_memory_budget"] > 0
    recall_error = persona.recall_error
    if values["chat_recall_budget"] and not memory_on:
        values["chat_recall_budget"] = 0
        # Only the persona's own ask is a complaint: an inherited recall under a
        # persona that turns memory off is the persona's choice, not a mistake.
        if "chat_recall_budget" in persona.overrides:
            recall_error = "chat_recall_budget needs chat_memory_budget — auto-recall off"
            warnings.append(recall_error)
    states_under = persona.states_under
    if states_under is not None and not memory_on:
        warnings.append("states_under needs chat_memory_budget — no states shown")
        states_under = None
    return replace(persona, **values, states_under=states_under,
                   warnings=tuple(warnings), recall_error=recall_error)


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


#: What a persona gets when its skill list is unreadable — said in the complaint,
#: so the person learns how the agent behaves, not only that the key is wrong.
_SKILL_LIST_FALLBACK = {
    "skills": "nothing extra is preloaded",
    "allow": "every skill stays visible",
    "deny": "no skill is hidden",
}


def _persona_skills(value: object, warnings: list[str], key: str) -> tuple[str, ...]:
    """A skill-name-or-mask list (`skills`, `allow`, `deny`): non-empty strings,
    deduplicated in order; anything else warns."""
    if value is None:
        return ()
    if not isinstance(value, list):
        warnings.append(f"{key} must be a list of skill names, got {type(value).__name__}"
                        f" — {_SKILL_LIST_FALLBACK[key]}")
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


MEMORY_ORDERS = ("recent", "document")
RECALL_QUERY_MODES = ("message", "context", "model")

_INHERITED = "— the inherited value is used"


@dataclass(frozen=True)
class AgentKey:
    """One cascaded agent setting (module ARCH). `complaint` is formatted with
    the bad value and starts with the key (PersonaSettings.complaint finds it so)."""
    type: str  # "int" | "bool" | "choice" — the profile form's input
    default: object  # the value when no layer names the key
    valid: Callable[[object], bool]
    complaint: str
    admin: str  # the admin setting holding this key's default
    ceiling: str | None = None  # the admin setting no layer may go above (numbers only)
    choices: tuple[str, ...] = ()


AGENT_KEYS: dict[str, AgentKey] = {
    # 0 = off, a positive int = on with this token budget.
    "chat_memory_budget": AgentKey(
        "int", 0, _int_from(0), f"chat_memory_budget must be a non-negative integer, got {{value!r}} {_INHERITED}",
        admin="AGENT_DEFAULT_CHAT_MEMORY_BUDGET", ceiling="CHAT_MEMORY_MAX_TOKENS"),
    # Works only while memory is on: recalled exchanges are found through the memory block's candidates.
    "chat_recall_budget": AgentKey(
        "int", 0, _int_from(0), f"chat_recall_budget must be a non-negative integer, got {{value!r}} {_INHERITED}",
        admin="AGENT_DEFAULT_CHAT_RECALL_BUDGET", ceiling="CHAT_RECALL_MAX_TOKENS"),
    # The chat row's first N user messages a recall is attempted on.
    "chat_recall_turns": AgentKey(
        "int", 10, _int_from(1), f"chat_recall_turns must be a positive integer, got {{value!r}} {_INHERITED}",
        admin="AGENT_DEFAULT_CHAT_RECALL_TURNS"),
    "chat_recall_query": AgentKey(
        "choice", "message", lambda value: value in RECALL_QUERY_MODES,
        f"chat_recall_query must be one of {', '.join(RECALL_QUERY_MODES)}, got {{value!r}} {_INHERITED}",
        admin="AGENT_DEFAULT_CHAT_RECALL_QUERY", choices=RECALL_QUERY_MODES),
    "chat_memory_order": AgentKey(
        "choice", "recent", lambda value: value in MEMORY_ORDERS,
        f"chat_memory_order must be one of {', '.join(MEMORY_ORDERS)}, got {{value!r}} {_INHERITED}",
        admin="AGENT_DEFAULT_CHAT_MEMORY_ORDER", choices=MEMORY_ORDERS),
    "keep_tool_trace": AgentKey(
        "bool", True, _is_bool, f"keep_tool_trace must be true or false, got {{value!r}} {_INHERITED}",
        admin="AGENT_DEFAULT_KEEP_TOOL_TRACE"),
    "preload_defaults": AgentKey(
        "bool", True, _is_bool, f"preload_defaults must be true or false, got {{value!r}} {_INHERITED}",
        admin="AGENT_DEFAULT_PRELOAD_DEFAULTS"),
}

COMPASS_MAX_CHARS = 400

#: The persona-only scalar keys: `key → (default, valid, complaint)`, same complaint rule.
_KEYS: dict[str, tuple[object, Callable[[object], bool], str]] = {
    "states_under": (None, lambda value: isinstance(value, str) and bool(value.strip()),
                      "states_under must be a document link or id, got {value!r} — no states shown"),
    # WHY a cap: the line repeats on every turn — its length × turns is its cost, and a long
    # line becomes the loudest instruction in the context.
    "compass": (None, lambda value: isinstance(value, str) and 0 < len(value.strip()) <= COMPASS_MAX_CHARS,
                f"compass must be non-empty text of at most {COMPASS_MAX_CHARS} characters, got {{value!r}}"
                " — no compass line"),
    # Only `true` turns it on: absent or invalid ⇒ off.
    "memory_candidates_personal": (False, _is_bool, "memory_candidates_personal must be true or false, got {value!r}"
                                   " — personal facts are not offered for shared memory"),
    # Only `false` turns it off: absent or invalid ⇒ on.
    "base_prompt": (True, _is_bool, "base_prompt must be true or false, got {value!r} — the base persona prompt is kept"),
}


def _read_overrides(data: dict, warnings: list[str]) -> dict[str, object]:
    """The cascaded keys `data` names with a valid value; an invalid one is
    dropped with its complaint (the layer below decides it)."""
    overrides = {}
    for key, spec in AGENT_KEYS.items():
        if key not in data:
            continue
        if spec.valid(data[key]):
            overrides[key] = data[key]
        else:
            warnings.append(spec.complaint.format(value=data[key]))
    return overrides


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
