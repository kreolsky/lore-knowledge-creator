"""ComfyUI image generation: URL, workflow, refiner model/prompt, sizes and timeouts."""
from pathlib import Path

from comfy_markers import validate_size, validate_workflow
from settings_registry import _section, setting

# ─── ComfyUI image generation (SYSTEM: comfy-image-gen, agent-only tool: generate_image) ─
# ARCH: mirrors the SANDBOX_ENABLED posture — ComfyUI is an INTERNAL service an
# external MCP client cannot reach, so the generate_image tool is served ONLY via
# agent_toolset (the agent path) and NEVER added to AGENT_TOOLS. Unset
# COMFYUI_URL = the tool is simply not served (a valid deploy, not an error).
#
# ARCH: the refiner prompt, the workflow graph and the three sizes are ONE
# config per instance, edited here in admin; the shipped defaults are the
# configs/comfy_* files. The workflow is the operator's own ComfyUI "Export
# (API)" with the nodes Lore fills marked by `[lore:NAME]` in their title
# (see comfy_markers); it is validated on every write and at boot, and the
# generate_image launcher reads all of it live per call.
_section("tools", "ComfyUI image generation")
COMFYUI_URL = setting(
    "COMFYUI_URL", str, default="",
    label="ComfyUI URL",
    help="Internal ComfyUI service. Empty = the generate_image tool is not "
         "served.",
)
COMFYUI_ENABLED = bool(COMFYUI_URL)
_COMFY_CONFIGS = Path(__file__).parent.parent / "configs"
COMFYUI_WORKFLOW = setting(
    "COMFYUI_WORKFLOW", "text",
    default=(_COMFY_CONFIGS / "comfy_workflow.json").read_text(encoding="utf-8"),
    validate=validate_workflow,
    label="Workflow (API format)",
    help="Paste ComfyUI \"Export (API)\". Mark the nodes Lore fills by adding "
         "to the node TITLE: [lore:prompt] (text, exactly one), [lore:seed] "
         "(seed / noise_seed, random per call; drop it to keep the workflow's "
         "seed), [lore:size] (width, height; without it the workflow's size "
         "applies), [lore:batch] (batch_size = image count; without it only one "
         "image per call). Every SaveImage node saves under lore/<run id>.",
)
# Prompt refinement: the refinement LLM model (falls back to CHAT_MODEL)
# and that call's HTTP timeout. The refiner reads NO chat history — see the
# no-history INVARIANT in routes/tool_api/image_gen.py.
#
# This is AUTHORITATIVE for refinement — the
# model selected in the chat is not an input (see the INVARIANT on
# _refine_prompt). WHY point it at a fast non-reasoning model: measured on the
# same real payload, `local/orange/reasoner` took 164.1s (4051 completion tokens,
# 17756 reasoning chars) for a 680-char answer that `local/orange/chat` produced
# in 4.4s (82 tokens, no reasoning). Rewriting a description into SD phrasing has
# nothing to reason about, and `reasoning_effort` is ignored by the router, so a
# reasoning model cannot be made cheap here — it just blows the turn budget.
COMFYUI_PROMPT_MODEL = setting(
    "COMFYUI_PROMPT_MODEL", str, fallback=("CHAT_MODEL",),
    label="Prompt refinement model",
    help="Fast non-reasoning model that expands the scene description into "
         "an SD prompt; empty = the default chat model. Called over chat "
         "completions directly, so it must NOT be an anthropic-messages model "
         "(the router answers wrong_api).",
)
# 90, not the 30 copied from the ComfyUI
# per-request read (that endpoint only enqueues + answers at once; the long wait
# there is a separate poll deadline). 30s timed out every refinement and the
# seed-fallback was the only path ever taken. Kept at 90 after the refiner moved
# to a dedicated fast model (4.4s on the real payload): pure headroom now, but it
# still covers a slower model someone points COMFYUI_PROMPT_MODEL at.
# Budget: TURN_PROGRESS_GRACE_S=300 bounds the turn and the ComfyUI poll deadline is
# COMFYUI_TIMEOUT_S=120, so 90+120=210 leaves ~90s for the agent's own work.
# Not 120: that puts the sum at the edge of the budget.
COMFYUI_PROMPT_TIMEOUT_S = setting(
    "COMFYUI_PROMPT_TIMEOUT_S", int, default=90, min=1,
    label="Refinement LLM timeout, s",
    help="HTTP timeout of the refinement call; on failure the raw prompt is "
         "used.",
)
COMFYUI_PROMPT = setting(
    "COMFYUI_PROMPT", "text",
    default=(_COMFY_CONFIGS / "comfy_prompt.txt").read_text(encoding="utf-8"),
    label="Prompt refinement instructions",
    help="Sent verbatim as the system message to the prompt refinement model, "
         "which must answer {\"prompt\": \"...\"}. On any failure the agent's "
         "raw description is used.",
)
COMFYUI_SIZE_SQUARE = setting(
    "COMFYUI_SIZE_SQUARE", str, default="1024x1024", validate=validate_size,
    label="Square size",
    help="WIDTHxHEIGHT filled into the [lore:size] node for orientation=square.",
)
COMFYUI_SIZE_PORTRAIT = setting(
    "COMFYUI_SIZE_PORTRAIT", str, default="832x1216", validate=validate_size,
    label="Portrait size",
    help="WIDTHxHEIGHT filled into the [lore:size] node for orientation=portrait.",
)
COMFYUI_SIZE_LANDSCAPE = setting(
    "COMFYUI_SIZE_LANDSCAPE", str, default="1216x832", validate=validate_size,
    label="Landscape size",
    help="WIDTHxHEIGHT filled into the [lore:size] node for orientation=landscape.",
)
COMFYUI_TIMEOUT_S = setting(
    "COMFYUI_TIMEOUT_S", int, default=120, min=1,
    label="Generation poll deadline, s",
    help="Bound on the /prompt + /history poll loop of one generation.",
)
# Bounds how many generate_image jobs run at
# once on the arq worker. A burst of tool calls queues in arq instead of
# hammering one ComfyUI box. Default 2 — one generation is ~10–20s of GPU, so 2
# keeps a second request responsive without over-scheduling a single box.
# Shown with the rest of ComfyUI in the tools tab, where an operator looks for
# it. max(1, …) keeps the env-value clamp the declaration's min bound does not
# apply to raw env reads.
_section("tools", "ComfyUI image generation")
COMFY_CONCURRENCY = max(1, setting(
    "COMFY_CONCURRENCY", int, default=2, min=1, effect="restart",
    label="ComfyUI concurrency",
    help="Concurrent generate_image jobs on the worker. Set in .env — the "
         "semaphore is built once per worker.",
))
