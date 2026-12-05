"""Config resolution — parse YAML from config-documents, resolve child docs and templates.

Config resolution order:
1. YAML from config-document first code block
2. Defaults from core/constants.py (retries, prompt)
3. title_template from agent_config DB record overrides defaults
"""
# SYSTEM: pipeline-config — config resolution from YAML documents + child docs
from pipeline.core.config.docs import (
    config_version,
    fetch_child_rows,
    parse_pipeline_config_from_doc,
    resolve_child_docs,
    resolve_instructions_doc,
    resolve_template_doc,
    resolve_typography_doc,
)
from pipeline.core.config.ranges import (
    MARK_RESERVED_KEYS,
    mark_table_attr_keys,
    mark_table_units,
    resolve_ranges_doc,
    validate_mark_tables,
)
from pipeline.core.config.variables import resolve_variables_sections
from pipeline.core.config.yaml_parse import _parse_yaml_from_code_block

__all__ = [
    "MARK_RESERVED_KEYS",
    "_parse_yaml_from_code_block",
    "config_version",
    "fetch_child_rows",
    "mark_table_attr_keys",
    "mark_table_units",
    "parse_pipeline_config_from_doc",
    "resolve_child_docs",
    "resolve_instructions_doc",
    "resolve_ranges_doc",
    "resolve_template_doc",
    "resolve_typography_doc",
    "resolve_variables_sections",
    "validate_mark_tables",
]
