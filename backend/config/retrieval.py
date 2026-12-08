"""Retrieval: drop-off ratio, per-kind budgets and the token approximation."""
from settings_registry import _section, setting

# ─── Retrieval ────────────────────────────────────────────────────────────────
# RAG pipeline: vector search → anti-monopoly → score drop-off → token budgeting.
# All retrieval_* constants control the search quality/quantity tradeoff.
# The score floor and the query instruction live in Embedding calibration.
_section("search", "Retrieval")
# WHY: RETRIEVAL_SCORE_DROP_OFF uses relative ratio, not absolute — a hit scoring half of the
# previous one indicates a relevance cliff, catching topic transitions absolute thresholds miss.
# WHY 0.5, not 0.65: an updated fact scores just under 65% of its superseded twin often enough
# that 0.65 dropped it on one seed of retrieval-bench and kept it on the next; at 0.5 every
# updated_fact question is found on both seeds, no_answer questions get no extra hits, and
# the fused list grows by 0.1 documents (retrieval-bench variants drop_065 / drop_035).
RETRIEVAL_SCORE_DROP_OFF = setting(
    "RETRIEVAL_SCORE_DROP_OFF", float, default=0.5, min=0.0, max=1.0,
    label="Retrieval drop-off ratio",
    help="Relative cut: hits are sorted by score and the list ends at the "
         "first hit that scores below this share of the one before it (0.5 "
         "= a drop of more than half is a relevance cliff). Applied separately "
         "to documents, references and memory facts. A ratio does not depend "
         "on the model's score scale. Lower = more lenient (0 turns the cut "
         "off); higher = shorter lists (1.0 keeps only the top hit and its "
         "ties).",
)  # Ratio threshold: hits[i].score < hits[i-1].score * this → cutoff
RETRIEVAL_TOP_K_MEMORY = setting(
    "RETRIEVAL_TOP_K_MEMORY", int, default=8, min=0,
    label="Memory facts per search",
    help="How many memory facts one search may return when the caller sets "
         "no limit — the agent's search_materials tool (the REST semantic "
         "search uses its own k for every kind). More = the agent sees more "
         "of what the project already knows, at the cost of context tokens; "
         "0 = no memory facts in agent searches. The memory token budget "
         "below still caps the total. Applies from the next search.",
)
RETRIEVAL_MAX_PER_DOC = setting(
    "RETRIEVAL_MAX_PER_DOC", int, default=2, min=1,
    label="Chunks per document",
    help="At most this many chunks of one document in a single search's "
         "results, so one long document cannot fill the answer and crowd out "
         "the others (references are not capped). Raise it when answers need "
         "several passages of the same document; lower it for more variety "
         "across documents. Applies from the next search.",
)
RETRIEVAL_BUDGET_TOKENS_DOCS = setting(
    "RETRIEVAL_BUDGET_TOKENS_DOCS", int, default=8000, min=0,
    label="Token budget: documents",
    help="Ceiling on the document text one search returns, in approximate "
         "tokens. Hits are taken best-first; one that would overflow the "
         "budget is skipped. Higher = more material per search and more "
         "context tokens per agent turn; lower = cheaper, terser results. "
         "Applies from the next search.",
)
RETRIEVAL_BUDGET_TOKENS_REFS = setting(
    "RETRIEVAL_BUDGET_TOKENS_REFS", int, default=4000, min=0,
    label="Token budget: references",
    help="The same ceiling for reference text (uploaded sources, "
         "transcripts). Higher = more source material per search and more "
         "context tokens per agent turn. Applies from the next search.",
)
# Smaller than the docs budget on purpose: a fact body IS the distilled fact, so a
# memory hit buys far more per token than a raw chunk — and the
# budget is what stops a large Memory folder from evicting the raw material the answer
# still has to be grounded in.
RETRIEVAL_BUDGET_TOKENS_MEMORY = setting(
    "RETRIEVAL_BUDGET_TOKENS_MEMORY", int, default=3000, min=0,
    label="Token budget: memory",
    help="The same ceiling for memory facts. Smaller than the documents "
         "budget on purpose: a fact is already distilled, so a few buy a lot, "
         "and a large Memory folder must not crowd out the raw material an "
         "answer still has to be grounded in. Applies from the next search.",
)
RETRIEVAL_TOKEN_SAFETY_MARGIN = 0.85  # Approx token ratio: chars/4 * margin


def count_tokens_approx(text: str) -> int:
    return int(len(text) / 4 * RETRIEVAL_TOKEN_SAFETY_MARGIN)
