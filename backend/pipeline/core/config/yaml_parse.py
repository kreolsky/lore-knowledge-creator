"""Fenced-YAML parsing for config documents: code-block extraction, the dup-collecting safe load, indentation normalization and YAML error enrichment — no DB, no extractor domain."""
import logging
import re

import yaml

logger = logging.getLogger(__name__)


class _DupCollectingLoader(yaml.SafeLoader):
    """SafeLoader that COLLECTS duplicate mapping keys instead of silently last-wins.

    yaml.safe_load drops earlier definitions of a repeated key with no trace; this
    loader keeps identical last-wins output but records every duplicated key on the
    instance (``_duplicate_keys``) so the caller can surface a warning. See SYSTEM:
    extractor — duplicate variable definitions must become visible, not block.
    """


def _construct_mapping_collect_dups(loader, node, deep=False):
    # WHY: SafeLoader resolves merge keys (`<<: *anchor`) in flatten_mapping, which an
    # overriding constructor must call itself — without it every `<<:` raises
    # "could not determine a constructor for the tag 'tag:yaml.org,2002:merge'", and
    # a shared defaults block for a group of variables cannot be declared once.
    loader.flatten_mapping(node)
    mapping = {}
    dups = loader.__dict__.setdefault("_duplicate_keys", [])
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping and key not in dups:
            dups.append(key)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_DupCollectingLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping_collect_dups
)


def _safe_load_collect_dups(yaml_str: str) -> tuple[object, list[str]]:
    """yaml.safe_load equivalent that also returns the list of duplicated keys."""
    loader = _DupCollectingLoader(yaml_str)
    try:
        data = loader.get_single_data()
    finally:
        loader.dispose()
    return data, getattr(loader, "_duplicate_keys", [])


def _normalize_yaml_indentation(yaml_str: str) -> str:
    """Replace leading tabs with spaces (1 tab = 4 spaces).

    Only transforms indentation — tabs inside quoted strings are preserved.
    """
    out = []
    for line in yaml_str.split("\n"):
        stripped = line.lstrip()
        if stripped == line:
            out.append(line)
        else:
            leading = line[: len(line) - len(stripped)]
            out.append(leading.replace("\t", "    ") + stripped)
    return "\n".join(out)


def _build_yaml_error_snippet(yaml_str: str, mark: object, context_lines: int = 3) -> str:
    """Extract lines around a YAML error mark with line numbers prefixed."""
    lines = yaml_str.split("\n")
    line_no = mark.line if hasattr(mark, "line") else 0
    start = max(0, line_no - context_lines)
    end = min(len(lines), line_no + context_lines + 1)
    snippet_lines = []
    for i in range(start, end):
        prefix = ">>>" if i == line_no else "   "
        snippet_lines.append(f"{prefix} {i + 1:3d} | {lines[i]}")
    return "\n".join(snippet_lines)


def _parse_yaml_from_code_block(
    content: str,
    *,
    doc_label: str = "YAML",
    dup_sink: list[str] | None = None,
    unwrap_single_key: bool = True,
) -> dict:
    """Extract YAML from the first fenced code block and parse it.

    Returns a dict. If no code block found, tries to parse the whole content as YAML.
    Handles YAML content that itself contains backtick sequences by matching the
    exact opening-fence length for the closing fence (per Markdown spec).
    On YAML syntax errors, raises ValueError with line number and context snippet.

    When ``dup_sink`` is a list, any duplicated mapping keys found while parsing are
    appended to it (last-wins output is unchanged) — see _DupCollectingLoader.
    ``unwrap_single_key=False`` keeps a lone top-level mapping key as is (a
    `ranges` doc holding one conditional table).
    """
    open_match = re.search(r"^[ \t]*(`{3,})(?:ya?ml)?[ \t]*\n", content, re.MULTILINE)
    if not open_match:
        logger.debug("[_parse_yaml] no fenced code block found, parsing whole content (len=%d)", len(content))
        normed = _normalize_yaml_indentation(content)
        try:
            parsed, dups = _safe_load_collect_dups(normed)
        except yaml.YAMLError as e:
            raise _enrich_yaml_error(e, normed, doc_label) from e
        if dup_sink is not None:
            dup_sink.extend(dups)
        if not isinstance(parsed, dict):
            raise ValueError(f"YAML config must be a dict, got {type(parsed).__name__}")
        return parsed

    fence = open_match.group(1)
    fence_len = len(fence)
    yaml_start = open_match.end()

    close_pattern = re.compile(rf"^[ \t]*`{{{fence_len}}}[ \t]*$", re.MULTILINE)
    close_match = close_pattern.search(content, yaml_start)
    yaml_end = close_match.start() if close_match else len(content)
    yaml_str = content[yaml_start:yaml_end].strip()

    logger.debug(
        "[_parse_yaml] fence_len=%d yaml_start=%d yaml_end=%d extracted_len=%d first100=%s",
        fence_len, yaml_start, yaml_end, len(yaml_str), yaml_str[:100],
    )

    yaml_str = _normalize_yaml_indentation(yaml_str)
    try:
        parsed, dups = _safe_load_collect_dups(yaml_str)
    except yaml.YAMLError as e:
        logger.error(
            "[_parse_yaml] YAML parse error in %s. yaml_str first300=%s",
            doc_label, yaml_str[:300],
        )
        raise _enrich_yaml_error(e, yaml_str, doc_label) from e
    if dup_sink is not None:
        dup_sink.extend(dups)
    if not isinstance(parsed, dict):
        raise ValueError(f"YAML config must be a dict, got {type(parsed).__name__}")

    if unwrap_single_key and len(parsed) == 1:
        inner = next(iter(parsed.values()))
        if isinstance(inner, dict):
            logger.debug("[_parse_yaml] flattening single-key wrapper, inner keys=%s", list(inner.keys()))
            parsed = inner

    return parsed


def _enrich_yaml_error(error: yaml.YAMLError, yaml_str: str, doc_label: str) -> ValueError:
    """Convert a yaml.YAMLError into a ValueError with line/column and snippet."""
    parts = [f"YAML parse error in {doc_label}"]

    mark = getattr(error, "problem_mark", None)
    if mark:
        col = mark.column + 1 if hasattr(mark, "column") else "?"
        parts.append(f"at line {mark.line + 1}, column {col}")
        snippet = _build_yaml_error_snippet(yaml_str, mark)
        parts.append(f"```\n{snippet}\n```")

    problem = getattr(error, "problem", None)
    if problem:
        parts.append(problem)

    return ValueError("\n\n".join(parts))


def _extract_template_from_code_block(content: str) -> str:
    """Extract Markdown template from the first fenced code block.

    If no code block found, returns the content as-is.
    """
    match = re.search(r"```(?:markdown|md)?\s*\n(.*?)```", content, re.DOTALL)
    return match.group(1).strip() if match else content.strip()
