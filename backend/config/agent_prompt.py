"""Agent prompt: the bootstrap floor and the base persona admin texts."""
from pathlib import Path

from settings_registry import _section, setting

# ─── Agent prompt ────────────────────────────────────────────────────────────
_section("agent", "Agent prompt")
# The two admin texts every agent turn's system prompt opens with, in this order
# (assembled in agent_config.build_agent_system_prompt):
#   - AGENT_BOOTSTRAP_PROMPT — the FLOOR: the rights the agent acts with and the
#     write contract. Always first, in every project, under every persona.
#   - AGENT_BASE_PERSONA_PROMPT — the home agent's identity and turn policy. It
#     follows the floor unless the selected persona's frontmatter says
#     `base_prompt: false` (persona_settings.parse_persona).
# INVARIANT(security): both are instance admin settings, never project documents —
# the agent has no write path to either, and the safety lines live in the floor.
# Why: the agent must not be able to rewrite the contract that binds it — the
# user's rights and "a write landed only when it says applied".
# A project can shadow a skill (the catalog overlay), never these texts; the HOW of
# reading and changing a document is not here at all — it travels with the tools,
# in the shipped `main-*` skills (backend/configs/skill_main_*.md).

AGENT_BOOTSTRAP_PROMPT = setting(
    "AGENT_BOOTSTRAP_PROMPT", "text",
    default=(Path(__file__).parent.parent / "configs" / "agent_bootstrap_prompt.md").read_text(encoding="utf-8"),
    label="Agent system prompt",
    help="The floor of every agent turn's system prompt, in every project: the rights "
         "the agent acts with and what a landed change is. The base persona, the "
         "project's Persona and its Rules follow it. A change applies on the next turn "
         "and resets the model's prompt cache for every chat.",
)

AGENT_BASE_PERSONA_PROMPT = setting(
    "AGENT_BASE_PERSONA_PROMPT", "text",
    default=(Path(__file__).parent.parent / "configs" / "agent_base_persona_prompt.md").read_text(encoding="utf-8"),
    label="Agent base persona",
    help="Who the agent is by default and what a turn is asking for; it follows the "
         "floor and precedes the project's Persona and Rules. A persona whose settings "
         "say `base_prompt: false` drops it and defines its role itself. A change "
         "applies on the next turn and resets the model's prompt cache for every chat.",
)
