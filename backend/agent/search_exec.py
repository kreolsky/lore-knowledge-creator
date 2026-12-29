"""Agent read-only search executor (auto-run inside the loop / Tool-API).

Part of the chat-agent-mode read-only tool surface. The public wrapper
`search_materials_tool` is re-exported from readonly_executors. The live surfaces (Tool-API reads.py, MCP dispatch.py) call this wrapper
directly and forward `mode` themselves.
"""
import asyncio
import logging

import settings
from artifacts import ARTIFACT_CONTENT_GATE
from surrealdb import RecordID
from textmatch import (
    FTS_SCORE_SQL,
    fts_any_token_pred,
)

# The stop-word set, stop-word stripper and snippet-anchor ladder live in
# textmatch.py (shared with the UI search route — agent layering must not be
# imported from routes, so the shared code sits at the backend root). Re-imported
# under private aliases: these names are part of this module's tested
# surface (tests/backend/test_search_exec_units.py imports them from here).
from textmatch import (
    RU_STOP_WORDS as _RU_STOP_WORDS,  # noqa: F401 — re-export pinning the moved name
)
from textmatch import (
    snippet_anchor as _snippet_pos,
)
from textmatch import (
    strip_stop_words as _strip_stop_words,
)

from access import get_project_access
from db import extract_id, get_db
from models import is_ref_row
from scope import resolve_search_subtree

logger = logging.getLogger(__name__)


def _rrf_merge(direct: list[dict], semantic: list[dict], k_const: int = 60) -> list[dict]:
    """Fuse two ranked lists by reciprocal rank: score = Σ 1/(k_const + rank).

    # WHY: the two layers rank on incomparable evidence — the direct layer on a name-match
    # tier, the semantic layer on cosine similarity — so any score-space merge silently
    # ranks by whichever layer happens to be more generous. RRF needs only the ORDER each
    # layer already produced. k_const=60 is the standard damping constant; it flattens the
    # head so neither layer can monopolize it.

    Direct wins label conflicts (a memory fact's `kind` comes from the direct layer
    — see the INVARIANT in the direct loop), so it is folded first and a doc found
    by both is labelled `source: "both"` without re-deriving its kind.
    """
    scores: dict[str, float] = {}
    meta: dict[str, dict] = {}
    for rank, h in enumerate(direct, start=1):
        did = h["document_id"]
        scores[did] = scores.get(did, 0.0) + 1.0 / (k_const + rank)
        if did not in meta:
            meta[did] = dict(h)
    for rank, h in enumerate(semantic, start=1):
        did = h["document_id"]
        scores[did] = scores.get(did, 0.0) + 1.0 / (k_const + rank)
        if did not in meta:
            meta[did] = dict(h)
        else:
            meta[did]["source"] = "both"
    # Order by RRF score desc; document_id is a deterministic tiebreak.
    ordered = sorted(meta, key=lambda d: (-scores[d], d))
    # INVARIANT: this order is the ONLY ranking signal a hit carries — the builders emit
    # no `score`, and nothing may add one here.
    # Why: any per-hit number comes from one layer while this order is computed from both,
    # so a consumer sorting by it undoes the fusion — and the direct layer's band was a
    # constant 0.5 on every multi-word query (name_match_tier matches the WHOLE query as a
    # substring), which read to a weak model as "no hit is more relevant than any other".
    return [meta[d] for d in ordered]


def _build_direct_hit(r: dict, *, snippet: str) -> dict:
    """One direct-layer hit, shaped for the fusion input. The kind label is
    authoritative here — see the memory-labelling note in the direct loop."""
    # A memory fact is `is_reference=false`, so the two-way label would call it
    # a document here — and the direct layer runs FIRST, so that hit enters
    # `seen` and suppresses the correctly-labelled semantic one. The fact would
    # then reach the model as an ordinary document on exactly the docs whose
    # title matches the query.
    is_mem = bool(r.get("is_memory"))
    kind = "memory" if is_mem else ("reference" if is_ref_row(r) else "document")
    parent_raw = r.get("parent_id")
    return {
        "kind": kind,
        "document_id": r["id"],
        "parent_id": extract_id(parent_raw) if parent_raw else None,
        "title": r.get("title") or "",
        "heading": None,
        "snippet": snippet,
        "source": "direct",
    }


async def _union_candidate_rows(
    db, *, select_cands: str, select_scored: str, contains_pred: str,
    project_id: str, query: str, scope_params: dict, warnings: list[str],
) -> list:
    """Semantic mode's FTS∪CONTAINS union scan, with the CONTAINS fallback.

    # INVARIANT: search never returns empty because the FTS index is absent —
    # fall back to the CONTAINS scan (mirrors search_documents in
    # routes/projects.py). Why: apply_schema swallows a DDL failure, so a missing
    # index is a realistic node state, not an edge case. The fallback DEGRADES
    # recall (the stemmer's inflected matches are gone) and says so in
    # `warnings` — the module's own contract and both layer catches report
    # themselves the same way; a CONTAINS-only recall that reads as full recall
    # is exactly the silent degradation this surface bans.
    """
    # `$qfts` is the stop-word-stripped query — the FULLTEXT disjunct matches ANY
    # token (fts_any_token_pred), so a natural-language query fan-outs to every doc sharing a
    # function word. Stripping cuts `'что…владельца'` 111→6 on the dev project.
    # Falls back to the raw query when stripping empties it, so a query
    # of only stop words still searches.
    qfts = _strip_stop_words(query) or query
    try:
        cand_rows = await db.query(
            select_scored
            + "AND (" + fts_any_token_pred("qfts", ARTIFACT_CONTENT_GATE) + " "
            "OR string::lowercase(title ?? '') CONTAINS string::lowercase($q) "
            "OR (" + ARTIFACT_CONTENT_GATE + " AND string::lowercase(content ?? '') CONTAINS string::lowercase($q))) "
            "ORDER BY fts_score DESC LIMIT 200",
            {"pid": project_id, "q": query, "qfts": qfts, **scope_params},
        )
        if isinstance(cand_rows, str):
            raise RuntimeError(cand_rows)
        return cand_rows
    except Exception as fts_err:
        logger.warning(
            "search_materials FTS disjunct failed, falling back to CONTAINS: %s",
            fts_err,
        )
        warnings.append("search_degraded:fts")
        return await db.query(
            select_cands + contains_pred + "LIMIT 200",
            {"pid": project_id, "q": query, **scope_params},
        )


_CANDIDATE_COLS = (
    "meta::id(id) AS id, title, content, is_reference, parent_id, "
    "is_memory, updated_at, sort_key"
)


def _candidate_sql(
    allowed: set[str] | None, cols: str = _CANDIDATE_COLS,
) -> tuple[str, dict]:
    """The candidate-pool SELECT + its subtree-scope params (the pool is
    scoped to the subtree when scoped). Content rides along — the snippet and the
    content-tier scoring need it."""
    # WHY bound RecordIDs: FROM must stay the table for the full-text `@@` index,
    # so the key match rides WHERE. Gray, best of 5, identical rows: a 20-doc scope
    # 15 → 2-6 ms; a scope covering most of a 1133-doc project 30 → 42-67 ms (the
    # project_id scan beats key lookups there) — record_refs was slower in every case.
    scope_clause = "AND id IN $allowed " if allowed is not None else ""
    scope_params: dict = (
        {"allowed": [RecordID("documents", i) for i in sorted(allowed)]}
        if allowed is not None else {}
    )
    select_cands = (
        "SELECT " + cols + " FROM documents "
        "WHERE project_id = $pid AND deleted_at IS NONE "
        + scope_clause
    )
    return select_cands, scope_params


def _contains_pred() -> str:
    """The CONTAINS disjunct — the exact path AND the union's fallback. `?? ''`
    guards the NONE-content row: content is option<string>, and
    string::lowercase(NONE) raises InternalError; the layer-wide except would
    then disable the whole lexical layer for one empty doc (a live
    failure, not a hypothesis). The html gate rides the content arm: a page's
    source is not searchable text (title still matches)."""
    return (
        "AND (string::lowercase(title ?? '') CONTAINS string::lowercase($q) "
        "OR (" + ARTIFACT_CONTENT_GATE + " AND string::lowercase(content ?? '') CONTAINS string::lowercase($q))) "
    )


async def _exact_candidate_rows(
    db, *, select_cands: str, contains_pred: str,
    project_id: str, query: str, scope_params: dict,
) -> list:
    """exact = the literal-substring scan alone. Cheaper than the union (no FTS)
    and gives full literal recall: every doc containing the string is a
    candidate, ranked by rank_rows. It is a strict subset of semantic at the
    MATCHER level (CONTAINS ⊆ CONTAINS∪FTS) — the property the INVARIANT
    below rests on. (Top-k slices can differ when literal matches outnumber k; that
    is a slicing artifact, not a recall-surface the agent can grind on — empty
    exact still means the string is absent from the project.)

    # INVARIANT: `exact` may never gain a matcher the union lacks. Why:
    # it is the whole reason re-running a failed `exact` search in other words
    # is a provable waste rather than a plausible one, which is what the tool
    # description and the zero-hit warning tell the agent.
    """
    return await db.query(
        select_cands + contains_pred + "LIMIT 200",
        {"pid": project_id, "q": query, **scope_params},
    )


# ARCH(corpus): the model-facing WHAT-switch, one value matching the entity
# model (references = raw stock, documents = compiled artifact, memory =
# distilled knowledge). Threaded as the single `corpus` value through the
# executor and both layers; marshalled to the retrieval-layer flags
# (include_documents / include_references / include_memory) at the ONE
# retrieve_context boundary. corpus:"documents"/"references" IS a request for
# one raw kind alone — memory drops with the other kinds; `all` keeps memory.
CORPUS_VALUES: tuple[str, ...] = ("all", "memory", "documents", "references")
_CORPUS_FLAGS: dict[str, tuple[bool, bool, bool]] = {
    # corpus: (include_documents, include_references, include_memory)
    "all": (True, True, True),
    "memory": (False, False, True),
    "documents": (True, False, False),
    "references": (False, True, False),
}


def _filter_by_kind(rows, *, corpus: str) -> list[dict]:
    """Keep rows the corpus allows (direct-layer rows carry is_memory /
    is_reference). Kind labelling stays on every hit — labelling what was found
    is useful, choosing it blind is not; `corpus` is the chooser."""
    include_docs, include_refs, keep_memory = _CORPUS_FLAGS[corpus]
    kind_filter = []
    if include_docs:
        kind_filter.append(False)
    if include_refs:
        kind_filter.append(True)
    return [
        r
        for r in (rows if isinstance(rows, list) else [])
        if isinstance(r, dict) and (
            # A memory row is gated by keep_memory ALONE — falling through to
            # the is_ref_row check would pass it as a document under
            # corpus="documents" (is_ref_row False ∈ [False]).
            (keep_memory if r.get("is_memory") else is_ref_row(r) in kind_filter)
        )
    ]


async def _lexical_candidate_rows(
    db, *, project_id: str, query: str, qlower: str, exact: bool,
    allowed: set[str] | None, corpus: str,
    warnings: list[str],
) -> list[dict]:
    """The direct layer's candidate pool: a DB-side title/content scan.

    `exact` runs the CONTAINS predicate alone; semantic mode runs the FTS∪CONTAINS
    union (the two matchers are ORed, never swapped — neither contains the other,
    and a missing FTS index degrades RANKING, never RESULTS) and falls back to
    CONTAINS on an FTS failure, appending `search_degraded:fts` (the stemmer's
    inflected matches are then gone from recall — the model is told, never left
    to infer).
    """
    if not qlower:
        return []
    select_cands, scope_params = _candidate_sql(allowed)
    contains_pred = _contains_pred()
    if exact:
        cand_rows = await _exact_candidate_rows(
            db, select_cands=select_cands, contains_pred=contains_pred,
            project_id=project_id, query=query, scope_params=scope_params,
        )
    else:
        select_scored, _ = _candidate_sql(
            allowed, _CANDIDATE_COLS + f", {FTS_SCORE_SQL} AS fts_score")
        cand_rows = await _union_candidate_rows(
            db, select_cands=select_cands, select_scored=select_scored,
            contains_pred=contains_pred,
            project_id=project_id, query=query, scope_params=scope_params,
            warnings=warnings,
        )
    return _filter_by_kind(cand_rows, corpus=corpus)


def _build_direct_hits(ranked: list[dict], *, qlower: str) -> list[dict]:
    """Turn ranked candidate rows into direct-layer hits, budgeted.

    A fact is served WHOLE at both layers: its body IS the fact (see
    SYSTEM: memory), so a 180-char window around the query hands back a
    fragment of a statement that was written to be read entire.
    """
    direct: list[dict] = []
    for r in ranked:
        body = r.get("content") or ""
        # The match may be a stem/prefix form whose query string is not
        # verbatim in the body — window around the best available anchor instead
        # of always falling back to the document head (which reads as a wrong hit).
        pos = _snippet_pos(body.lower(), qlower)
        snippet = body[max(0, pos - 60) : pos + 120] if pos >= 0 else body[:160]
        if r.get("is_memory") and body:
            snippet = body
        direct.append(_build_direct_hit(r, snippet=snippet))
    return direct


def _rank_and_build(candidates: list[dict], qlower: str, budget: int) -> list[dict]:
    """The candidate rows ranked, the first `budget` of them as direct-layer hits."""
    from doc_proximity import rank_rows

    ranked = rank_rows(
        candidates,
        anchor_id=None,  # ARCH: no-anchor by design — see the orchestrator's note
        query=qlower,
        parent_map=None,
    )
    return _build_direct_hits(ranked[:budget], qlower=qlower)


async def _direct_lexical_layer(
    db, *, project_id: str, query: str, qlower: str, exact: bool,
    allowed: set[str] | None, corpus: str,
    k: int, warnings: list[str],
) -> list[dict]:
    """Layer A — direct DB title/substring match over the real project tree.

    Two queries: a DB-side title/content candidate pool with a wide LIMIT
    (WITH content — snippet + content-tier scoring), then Python ranking via
    doc_proximity.rank_rows. A layer failure appends `search_degraded:direct`
    and yields [] — never a raise out of the layer.

    # ARCH: NO whole-project parent-map scan runs on
    # search — rank_rows is no-anchor by design (see the orchestrator's
    # ARCH note), and tree_distance only consults a parent map when an anchor
    # exists. If an anchor is ever wired (the recoverable primitive on
    # rank_rows), the wiring brings the map scan back WITH it.
    """
    try:
        candidates = await _lexical_candidate_rows(
            db, project_id=project_id, query=query, qlower=qlower, exact=exact,
            allowed=allowed, corpus=corpus,
            warnings=warnings,
        )
        # WHY: rank_rows tiers by substring (name_match_tier), which is
        # intentionally STRICTER than the candidate query — a stem-only hit
        # (matched by FTS but not by any literal substring) lands in the default
        # tier (0.5) while a literal title match keeps 1.0. Do not "fix" the
        # tiering to match the FTS result set — that would flatten the only
        # signal that orders the head. The budget cap keeps the access-check
        # fan-out bounded on a broad/empty-ish query.
        direct_budget = max(k, await settings.get("AGENT_SEARCH_DIRECT_K")) * 2
        # WHY a thread: both calls lowercase whole document texts, which in a big
        # project held the event loop, and so everyone, for 0.3 s. They touch only
        # rows local to this call.
        return await asyncio.to_thread(_rank_and_build, candidates, qlower, direct_budget)
    except Exception as e:
        logger.warning("search_materials direct layer failed: %s", e)
        warnings.append("search_degraded:direct")
        return []


def _build_semantic_hit(h) -> dict:
    """One semantic-layer hit, shaped for the fusion input."""
    return {
        "kind": h.kind,
        "document_id": h.parent_id,
        "parent_id": h.parent_id,
        "title": h.parent_title,
        "heading": h.heading,
        "snippet": h.snippet,
        "source": "semantic",
        # WHY(journal): a memory hit rides with the references it
        # was distilled from.
        # Why: the model is the consumer that has to judge the fact,
        # and it cannot check an origin it was never shown. A fact carries
        # no verification state (see `_create_fact`).
        "sources": h.sources,
    }


def _dedupe_semantic_hits(hits, allowed: set[str] | None) -> list[dict]:
    """Dedupe + subtree-post-filter the semantic layer's chunk hits.

    Dedupe within the layer: retrieve_context returns up to
    RETRIEVAL_MAX_PER_DOC chunk hits per document, so without this a doc would
    be folded into RRF N times and inflate its own score. First occurrence wins
    (rows arrive score-desc, so it is the best chunk). Cross-layer overlap is
    INTENTIONALLY kept — a doc in both direct and semantic is the strongest
    signal and earns source="both" in RRF.

    Drop doc/reference hits outside the subtree (no body leak). KIND-AWARE:
    a `memory` hit is exempt — its fact-doc is never inside `allowed` by tree
    position, and the provenance filter already ran inside retrieve_context,
    so a blanket `parent_id not in allowed` here would re-drop every memory hit
    the narrow just rescued.
    """
    semantic: list[dict] = []
    sem_seen: set[str] = set()
    for h in hits:
        if allowed is not None and h.kind != "memory" and h.parent_id not in allowed:
            continue
        if h.parent_id in sem_seen:
            continue
        sem_seen.add(h.parent_id)
        # NOTE: do NOT skip docs the direct layer already found — RRF merges
        # the two by rank, and a doc found by BOTH is the strongest signal (it
        # gets source="both" in _rrf_merge).
        semantic.append(_build_semantic_hit(h))
    return semantic


async def _retrieve_semantic_result(
    *, project_id: str, query: str,
    corpus: str, k: int,
    allowed: set[str] | None,
):
    """One retrieve_context call with the layer's budgets and the narrow.

    # INVARIANT(security): under a narrow, memory is filtered by PLACEMENT (provenance
    # or anchors), never by tree position. Why: fact-docs live flat under the project's
    # memory space, outside every user subtree, so a tree-position filter kills EVERY memory hit under any narrow while a
    # provenance filter keeps exactly the facts the subtree's own material
    # produced — retrieve_context applies it in SQL (allowed_doc_ids +
    # _allowed_fact_ids), so a memory hit reaching the merge is in-scope by
    # construction.

    # ARCH(corpus): the ONE marshalling point to the retrieval-layer flags
    # (_CORPUS_FLAGS) — docs/refs off for `memory`, include_memory off for the
    # single-raw-kind values, so the kind gate runs in SQL here and no second
    # post-filter layer can drift against it.
    """
    from retrieval import retrieve_context

    include_docs, include_refs, include_memory = _CORPUS_FLAGS[corpus]
    return await retrieve_context(
        project_id=project_id,
        user_query=query,
        include_documents=include_docs,
        include_references=include_refs,
        include_memory=include_memory,
        top_k_docs=k,
        top_k_refs=k,
        allowed_doc_ids=allowed,
    )


async def _semantic_layer(
    *, project_id: str, query: str,
    corpus: str, k: int,
    allowed: set[str] | None, warnings: list[str],
) -> list[dict]:
    """Layer B — semantic retrieval (embedding cosine) via retrieve_context.

    Post-filters the narrow (no body leak; memory exempt — provenance already
    ran inside retrieve_context). A layer failure appends
    `search_degraded:semantic` and yields [].
    """
    try:
        result = await _retrieve_semantic_result(
            project_id=project_id, query=query,
            corpus=corpus, k=k,
            allowed=allowed,
        )
        # WHY: retrieve_context returns graceful errors (not_configured /
        # embedding_failed) WITHOUT raising, so the except below never fires for them.
        # No-silent-degradation: an else here surfaces the broken semantic layer, else
        # the model reads 0 semantic hits as "no matches exist".
        if result.error:
            warnings.append(f"search_degraded:semantic:{result.error}")
            return []
        return _dedupe_semantic_hits(result.hits or [], allowed)
    except Exception as e:
        logger.warning("search_materials semantic layer failed: %s", e)
        warnings.append("search_degraded:semantic")
        return []


async def _assemble_search_result(
    *, db, project_id: str, user: dict, query: str, qlower: str, exact: bool,
    direct: list[dict], semantic: list[dict], k: int, warnings: list[str],
) -> dict:
    """Fuse the layers, access-filter, and assemble the model-facing result.

    # Fuse: semantic mode → reciprocal rank fusion (the two layers' scores are
    # incomparable — tier band vs cosine — so RRF uses only their order). Exact
    # mode → the direct list as ranked by rank_rows (no semantic layer ran).
    """
    fused = direct if exact else _rrf_merge(direct, semantic)
    accessible = await _filter_accessible(db, project_id, fused, user)
    merged = accessible[: max(k, await settings.get("AGENT_SEARCH_DIRECT_K"))]
    if exact and not merged and qlower:
        # No-silent-degradation: an empty `exact` result must not read as
        # "nothing like this exists in the project". exact is a strict subset of
        # semantic, so an empty result means the literal string is absent — and
        # re-running it in other words cannot change that. Switching mode or
        # searching for a different thing can.
        warnings.append("exact_no_hits")
    result: dict = {
        "query": query, "hits": merged,
        # WHY before the cut: a fact pushed out of the answer is visible only here.
        # Telemetry only — hit_ids_of (routes/tool_api_telemetry.py) takes the key
        # out before the answer leaves for the model.
        "_memory_ranks": [
            i for i, h in enumerate(accessible, start=1) if h.get("kind") == "memory"
        ],
    }
    if warnings:
        # Surface the degradation explicitly (no-silent-degradation), in the
        # RESULT the tool returns — the model reads it here and the chip renders
        # this same body verbatim, so the user reads it too.
        result["warnings"] = warnings
        # WHY `notice` and not `error`: `error` in a tool envelope means the CALL
        # FAILED (the contract is pinned on the chip's `outcome` field — see the
        # tool-result envelope handling in `driver/frames.py`), and a partial
        # search that returned hits is not a failed call.
        result["notice"] = (
            "search_materials partially failed (" + ", ".join(warnings) + "); "
            "hits may be incomplete — consider read_document directly."
        )
    return result


# ─── Two-layer search — the orchestrator's ARCH notes ─────────────────────────
#
# ARCH: search ranks WITHOUT an anchor — rank_rows is called with anchor_id=None,
# so ranking is tier → recency (the no-anchor branch). An anchor tier was
# evaluated and deliberately NOT wired: memory facts live under
# `.lore/system/memory` (maximally far from any user document) and usually match
# on content (tier 3), so anchoring on the open document would reorder tier 3
# away from memory and out of the top-k — silently demoting the project's
# distilled knowledge on every search. The `anchor_id` parameter on rank_rows
# stays as the recoverable primitive; do not delete it and do not wire it
# without a memory decision and a measurement.
#
# ARCH: when `scope_root` is set, BOTH layers are constrained to the subtree —
# the direct query gains an `id IN $allowed` filter and semantic hits outside
# the subtree are dropped before merge (post-filter; no body leak). An
# empty/None scope_root leaves whole-project behavior intact.
#
# ARCH(under_document_id): the model-facing subtree narrow. The narrow itself
# resolves in scope.resolve_search_subtree — the single home, shared with the
# public search routes. `allowed` is ALWAYS
# the intersection key_subtree ∩ requested_subtree — the key's scope is the
# ceiling, so a narrow can only narrow further, never widen. An out-of-scope or
# unknown root is an ERROR naming the remedy (never empty hits, which a model
# reads as "the project holds nothing"). Under a narrow, memory is filtered by
# PLACEMENT, not dropped: a fact belongs to the subtree iff any of its
# `mem.provenance.sources` resolves to a reference hosted there or to a chat
# parented there, OR its `mem.anchors` name a document in it (anchors REPLACE
# the provenance join for that fact) — the pushdown inside retrieve_context,
# see _allowed_fact_ids. Facts with empty/unresolvable sources and no anchors
# drop (a measured shortfall stated in the tool description), and the
# direct layer's `IN $allowed` keeps excluding fact-docs by tree position —
# under a narrow memory reaches the model via the semantic layer.
#
# ARCH(mode): `mode` routes the layers: `semantic` (default)
# runs the union predicate + the semantic layer + RRF; `exact` runs the direct
# layer with the CONTAINS disjunct alone and skips the semantic layer. (`intent`
# is display-only and never enters search — the activity layer reads it off the
# raw tool args; see reads.py.)
async def _search_materials_exec(
    *,
    project_id: str,
    user: dict,
    query: str,
    corpus: str = "all",
    k: int = 5,
    scope_root: str | None = None,
    under_document_id: str | None = None,
    mode: str = "semantic",
) -> dict:
    """Two-layer search(embedding lag): direct lexical (covers fresh docs whose
    embeddings lag) + semantic retrieval, fused via RRF, deduped by parent_id,
    per-doc access-filtered. The ARCH notes live above the def.
    """
    allowed = await resolve_search_subtree(
        under_document_id, project_id, scope_root,
    )
    # Per-layer degradation signals — each layer owns its catch and appends a
    # `search_degraded:<layer>` warning; the assembled result turns them into a
    # model-facing `error` note (never a silently empty hits array).
    warnings: list[str] = []
    qlower = (query or "").lower()
    exact = mode == "exact"

    db = await get_db()
    direct = await _direct_lexical_layer(
        db, project_id=project_id, query=query, qlower=qlower, exact=exact,
        allowed=allowed, corpus=corpus,
        k=k, warnings=warnings,
    )

    # `exact` skips the semantic layer — the CONTAINS scan alone, a matcher-level
    # subset of semantic. Top-k slices may differ; that is a slicing
    # artifact, not a recall surface.
    semantic: list[dict] = []
    if not exact:
        semantic = await _semantic_layer(
            project_id=project_id, query=query,
            corpus=corpus, k=k,
            allowed=allowed, warnings=warnings,
        )

    result = await _assemble_search_result(
        db=db, project_id=project_id, user=user, query=query, qlower=qlower,
        exact=exact, direct=direct, semantic=semantic, k=k,
        warnings=warnings,
    )
    await _attach_outlines(db, project_id, result["hits"])
    return result


async def _attach_outlines(db, project_id: str, hits: list[dict]) -> None:
    """Give each document/reference hit its stored heading outline — the
    document's preview, so the model can judge a hit without opening it.

    # WHY: the outline rides only the FIRST hit of a document (several chunks of
    # one document may hit) and never a memory hit (a fact's body is already its
    # compressed form). One select over the already access-filtered ids — the
    # stored columns, never a content pull (ARCH on doc_outline).
    """
    ids = sorted({h["document_id"] for h in hits if h.get("kind") != "memory"})
    if not ids:
        return
    rows = await db.query(
        "SELECT meta::id(id) AS id, outline, outline_hidden FROM $ids.map(|$x| type::record('documents', $x)) "
        "WHERE project_id = $pid AND deleted_at IS NONE",
        {"pid": project_id, "ids": ids},
    )
    outlines = {r["id"]: r for r in rows or [] if isinstance(r, dict) and r.get("outline")}
    seen: set[str] = set()
    for h in hits:
        row = outlines.get(h["document_id"])
        if row is None or h["document_id"] in seen or h.get("kind") == "memory":
            continue
        seen.add(h["document_id"])
        h["outline"] = row["outline"]
        if row.get("outline_hidden"):
            h["outline_hidden"] = row["outline_hidden"]


async def _filter_accessible(db, project_id: str, hits: list[dict], user: dict) -> list[dict]:
    """Drop hits the user cannot read — ONE project check + ONE row pass.

    # WHY: a search snippet IS a read, but the gate is the PROJECT, not a
    # per-hit get_document_access: document access IS project access
    # (INVARIANT(security), access.py — no per-document override) and every
    # hit of one search belongs to the searched project. One get_project_access
    # answers the RBAC question for all hits at once.
    #
    # The row pass keeps what project access cannot see, in one record-targeted
    # SELECT over the hit ids (project_id = $pid AND deleted_at IS NONE):
    # - a STALE chunk — doc_chunks.project_id can lag a move after a crash
    #   (backend/documents/move.py), so a semantic candidate's doc row may live
    #   in another project: no row → drop;
    # - a soft-deleted document.
    # A doc moved to another project the user can also read is dropped —
    # accepted.
    #
    # WHY the `$ids.map(|$x| type::record(...))` targeting (tombstone_many's
    # form, db/crud.py) and NOT a `meta::id(id) IN $ids` key match, which
    # scans the table: on gray 30 ids took 1.4 ms vs 10.1 ms with identical
    # rows — a missing id and a foreign project both yield no row.

    # Page PIN lock (see SYSTEM: page-lock) — the user's PIN-locked pages are
    # invisible to agent search: the locked set is fetched ONCE per call (never
    # per hit) and every hit whose document_id is in it drops before the RBAC pass.
    # Memory hits never match (their document_id is a .lore/system/memory doc, not a
    # user page).
    """
    from page_lock import locked_doc_ids

    if not hits:
        return []
    locked = await locked_doc_ids(user["user_id"])
    if not await get_project_access(project_id, user):
        return []
    ids = sorted({h["document_id"] for h in hits if h["document_id"] not in locked})
    if not ids:
        return []
    rows = await db.query(
        "SELECT meta::id(id) AS id FROM $ids.map(|$x| type::record('documents', $x)) "
        "WHERE project_id = $pid AND deleted_at IS NONE",
        {"ids": ids, "pid": project_id},
    )
    readable = {r["id"] for r in rows or [] if isinstance(r, dict) and r.get("id")}
    return [h for h in hits if h["document_id"] not in locked and h["document_id"] in readable]


async def search_materials_tool(
    *,
    project_id: str,
    user: dict,
    query: str,
    corpus: str = "all",
    k: int = 5,
    scope_root: str | None = None,
    under_document_id: str | None = None,
    mode: str = "semantic",
) -> dict:
    """Public search_materials: two-layer search, per-doc access-filtered."""
    return await _search_materials_exec(
        project_id=project_id,
        user=user,
        query=query,
        corpus=corpus,
        k=k,
        scope_root=scope_root,
        under_document_id=under_document_id,
        mode=mode,
    )
