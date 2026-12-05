"""The variables / calculate / refine sections of a config: entry normalization, section extraction and the one-parse resolver."""
import logging

from pipeline.core.config.docs import _child_row, fetch_child_rows
from pipeline.core.config.yaml_parse import _parse_yaml_from_code_block
from pipeline.core.constants import (
    ALLOWED_VARIABLE_TYPES,
    CATEGORICAL_VARIABLE_TYPES,
)

logger = logging.getLogger(__name__)


def _validate_options(name: str, options: object, *, key: str = "options") -> list[str]:
    """Validate a categorical field's option list (non-empty, all strings).

    ``key`` names the source knob in error messages ("options" for typed fields,
    "enum" for the legacy alias key).
    """
    if not isinstance(options, list) or len(options) == 0:
        raise ValueError(
            f"Variable '{name}': '{key}' must be a non-empty list of strings"
        )
    if not all(isinstance(v, str) for v in options):
        raise ValueError(f"Variable '{name}': all '{key}' values must be strings")
    return options


def _normalize_variable_entry(
    name: str, value: str | dict
) -> tuple[str, str, list[str] | None, str | None, str | None, str | None]:
    """Normalize a variable entry to (description, json_type, options, kind, default, separator).

    - String values → plain string field (no options/kind/default).
    - Categorical fields declare ``type: enum|multiselect|prefix`` + ``options: [...]``;
      ``kind`` is that type and ``json_type`` is "string" (schema shape comes from kind).
    - The legacy ``enum:`` key is an alias for ``type: enum`` + ``options`` = that list,
      and is mutually exclusive with an explicit ``type:``.
    - Optional ``default:`` (any field) must be a string; applied when extraction is empty.
    - Optional ``separator:`` (multiselect ONLY) must be a string; it is joined between
      the selected options (default ", "). On any other type it is a config error —
      a misplaced key must fail loud, not hide among the ignored keys.
    Unknown dict keys are ignored.
    """
    if isinstance(value, str):
        return value, "string", None, None, None, None
    if not isinstance(value, dict):
        raise ValueError(
            f"Variable '{name}': expected string or dict, got {type(value).__name__}"
        )

    description = value.get("description", "")

    default = value.get("default")
    if default is not None and not isinstance(default, str):
        raise ValueError(f"Variable '{name}': 'default' must be a string")

    separator = value.get("separator")
    if separator is not None and not isinstance(separator, str):
        raise ValueError(f"Variable '{name}': 'separator' must be a string")

    explicit_type = value.get("type")
    legacy_enum = value.get("enum")

    if legacy_enum is not None and explicit_type is not None:
        raise ValueError(
            f"Variable '{name}': legacy 'enum:' key and explicit 'type:' are mutually "
            f"exclusive — use one. Prefer 'type: enum' + 'options'."
        )

    # INVARIANT: legacy `enum:` normalizes to kind=enum + options. Why: the live config
    # relies on the bare `enum:` key; it must keep working after the type: migration.
    if legacy_enum is not None:
        if separator is not None:
            raise ValueError(
                f"Variable '{name}': 'separator:' is legal only with type: multiselect"
            )
        options = _validate_options(name, legacy_enum, key="enum")
        return description, "string", options, "enum", default, None

    json_type = explicit_type or "string"

    if json_type in CATEGORICAL_VARIABLE_TYPES:
        if separator is not None and json_type != "multiselect":
            raise ValueError(
                f"Variable '{name}': 'separator:' is legal only with type: multiselect"
            )
        options = _validate_options(name, value.get("options"))
        return description, "string", options, json_type, default, separator

    if json_type not in ALLOWED_VARIABLE_TYPES:
        raise ValueError(
            f"Variable '{name}': unknown type '{json_type}'. "
            f"Allowed: {ALLOWED_VARIABLE_TYPES | CATEGORICAL_VARIABLE_TYPES}"
        )
    if separator is not None:
        raise ValueError(
            f"Variable '{name}': 'separator:' is legal only with type: multiselect"
        )
    return description, json_type, None, None, default, None


def _extract_sections(parsed: dict) -> tuple[dict, dict, list]:
    """Extract variables, calculate, and refine sections from parsed YAML.

    Returns (variables_section, calculate_section, refine_entries). Handles both
    multi-section ({variables: {...}, calculate: {...}}) and single-section
    ({name: value}) backward-compatible YAML. The ``refine:`` section is a LIST
    of passes — a bare variable name (string) or a dict with ``fields:`` and an
    optional ``prompt:`` (entry shapes are validated in _resolve_refine_passes);
    a non-list shape is a config error and fails loud.
    """
    if "variables" in parsed:
        refine = parsed.get("refine", [])
        if not isinstance(refine, list):
            raise ValueError(
                f"The 'refine:' section must be a list of passes, "
                f"got {type(refine).__name__}"
            )
        return parsed["variables"], parsed.get("calculate", {}), refine
    return parsed, {}, []


async def _get_variables_raw(
    config_doc_id: str, *, rows: list[dict] | None = None, dup_sink: list[str] | None = None
) -> dict:
    """Find the variables child document and return parsed YAML dict.

    Returns the raw parsed dict (may contain variables/calculate sections).
    When ``dup_sink`` is a list, duplicated keys in the variables doc are appended to it.
    Raises ValueError if variables doc not found.
    """
    if rows is None:
        rows = await fetch_child_rows(config_doc_id)

    row = _child_row(rows, "variables", "values")
    if row is None:
        raise ValueError(f"No 'variables' child found under config doc {config_doc_id}")
    return _parse_yaml_from_code_block(
        row.get("content") or "",
        doc_label=f"variables document {row.get('id', '?')}", dup_sink=dup_sink,
    )


async def resolve_variables_sections(
    config_doc_id: str,
    *,
    rows: list[dict] | None = None,
) -> tuple[
    dict[str, str], dict[str, str], dict[str, str],
    dict[str, list[str]], dict[str, str], dict[str, str], dict[str, str],
    list[str], list[str],
]:
    """Parse variables YAML once.

    Returns (variables, types, calculations, enums, kinds, defaults, separators,
    duplicates, refine_passes).
    - enums: {name: options list} for every categorical field (enum/multiselect/prefix).
    - kinds: {name: categorical type} — drives per-kind JSON schema and post-extract collapse.
    - defaults: {name: default string} applied when the extracted value is empty.
    - separators: {name: separator string} declared by multiselect fields (default ", ").
    - duplicates: variable names defined more than once (last-wins parse; warning only).
    - refine_passes: declared `refine:` list, one dict {fields, prompt} per pass,
      validated against `variables` and `calculations` (unknown names fail loud,
      calculate: outputs are dropped; a pass prompt without {transcription} raises).
    Single YAML parse. Raises ValueError if variables doc not found.
    """
    return await _resolve_variables_sections(config_doc_id, rows=rows)


def _normalize_refine_pass_entry(entry: object) -> tuple[list[str], str | None]:
    """Validate one `refine:` entry and return (names, prompt).

    A bare string is a single-field pass without its own prompt; a dict carries
    ``fields:`` (non-empty list of names) and an optional ``prompt:`` that
    replaces the first pass's template entirely. Everything else — unknown dict
    keys, an empty ``fields:``, a blank ``prompt:`` — fails loud.
    """
    if isinstance(entry, str):
        return [entry], None
    if not isinstance(entry, dict):
        raise ValueError(
            f"The 'refine:' entries must be variable names or pass dicts, "
            f"got {type(entry).__name__}. Fix the 'refine:' list in the "
            "variables document."
        )
    unknown_keys = set(entry) - {"fields", "prompt"}
    if unknown_keys:
        raise ValueError(
            f"A refine pass has unknown keys {sorted(unknown_keys)}; "
            "allowed: 'fields', 'prompt'. Fix the 'refine:' list in "
            "the variables document."
        )
    names = entry.get("fields")
    prompt = entry.get("prompt")
    if (
        not isinstance(names, list) or not names
        or not all(isinstance(n, str) for n in names)
    ):
        raise ValueError(
            "A refine pass 'fields:' must be a non-empty list of "
            "variable names. Fix the 'refine:' list in the variables "
            "document."
        )
    if prompt is not None and (not isinstance(prompt, str) or not prompt.strip()):
        raise ValueError(
            "A refine pass 'prompt:' must be a non-empty string. Fix "
            "the 'refine:' list in the variables document."
        )
    if prompt is not None and "{transcription}" not in prompt:
        # WHY: the prompt is the only channel that carries the transcript to the
        # model, so a prompt without the placeholder extracts from nothing — and
        # that must fail loud at resolve time (same posture as a typo'd name),
        # never fall back to the default template.
        raise ValueError(
            "A refine pass 'prompt:' must contain the {transcription} "
            "placeholder — without it the pass extracts from nothing. "
            "Fix the 'refine:' list in the variables document."
        )
    return names, prompt


def _resolve_refine_passes(
    refine_section: list,
    variables: dict[str, str],
    calculations: dict[str, str],
) -> list[dict]:
    """Normalize the `refine:` list into passes: ``{fields, prompt}``.

    Entry shapes are validated in _normalize_refine_pass_entry; this loop
    validates the field names the way the bare list always was — unknown names
    fail loud, ``calculate:`` outputs are dropped with a warning (a pass reduced
    to nothing by those drops is skipped; the warning already fired).
    """
    passes: list[dict] = []
    for entry in refine_section:
        names, prompt = _normalize_refine_pass_entry(entry)
        pass_fields: list[str] = []
        for name in names:
            if name in calculations:
                logger.warning(
                    "[_resolve_variables_sections] refine field '%s' is a calculate: "
                    "output and is never extracted — dropping it",
                    name,
                )
                continue
            if name not in variables:
                raise ValueError(
                    f"Refine field '{name}' is not a declared variable. "
                    "Fix the 'refine:' list in the variables document."
                )
            pass_fields.append(name)
        if pass_fields:
            passes.append({"fields": pass_fields, "prompt": prompt})
    return passes


def _resolve_variable_dicts(
    vars_section: dict,
) -> tuple[dict[str, str], dict[str, str], dict[str, list[str]], dict[str, str], dict[str, str], dict[str, str]]:
    """Normalize the variables section into (variables, types, enums, kinds,
    defaults, separators)."""
    variables: dict[str, str] = {}
    types: dict[str, str] = {}
    enums: dict[str, list[str]] = {}
    kinds: dict[str, str] = {}
    defaults: dict[str, str] = {}
    separators: dict[str, str] = {}
    for name, value in vars_section.items():
        description, json_type, options, kind, default, separator = _normalize_variable_entry(name, value)
        variables[name] = description
        types[name] = json_type
        if options is not None:
            enums[name] = options
        if kind is not None:
            kinds[name] = kind
        if default is not None:
            defaults[name] = default
        if separator is not None:
            separators[name] = separator
    return variables, types, enums, kinds, defaults, separators


async def _resolve_variables_sections(
    config_doc_id: str,
    *,
    rows: list[dict] | None = None,
) -> tuple:
    """Internal: parse variables YAML once.

    Returns (variables, types, calculations, enums, kinds, defaults, separators,
    duplicates, refine_passes).
    """
    duplicates: list[str] = []
    raw = await _get_variables_raw(config_doc_id, rows=rows, dup_sink=duplicates)
    vars_section, calc_section, refine_section = _extract_sections(raw)

    logger.debug(
        "[_resolve_variables_sections] vars_section keys=%s calc_section keys=%s",
        list(vars_section.keys()) if isinstance(vars_section, dict) else type(vars_section).__name__,
        list(calc_section.keys()) if isinstance(calc_section, dict) else type(calc_section).__name__,
    )

    variables, types, enums, kinds, defaults, separators = _resolve_variable_dicts(vars_section)

    calculations: dict[str, str] = {}
    if isinstance(calc_section, dict):
        for name, value in calc_section.items():
            if isinstance(value, str) and value.startswith("="):
                calculations[name] = value
            else:
                logger.warning(
                    "[_resolve_variables_sections] calculated variable '%s' must start with '=': %s",
                    name, value,
                )

    refine_passes = _resolve_refine_passes(refine_section, variables, calculations)

    return variables, types, calculations, enums, kinds, defaults, separators, duplicates, refine_passes
