"""Embeddings and Embedding calibration: the model and the cuts calibrated against it."""
from settings_registry import _section, setting

# ─── Embeddings (OpenAI-compatible, optional — lazy validation at first use) ──

_section("models", "Embeddings")
EMBEDDING_API_URL = setting(
    "EMBEDDING_API_URL", str, fallback=("AI_API_URL",),
    label="Embedding API URL",
    help="Embedding provider endpoint; empty = fall back to the AI API base "
         "URL. Empty and unconfigured = embeddings off (lazy validation).",
)  # Embedding provider URL; falls back to AI_API_URL
EMBEDDING_API_KEY = setting(
    "EMBEDDING_API_KEY", "secret", fallback=("AI_API_KEY",),
    label="Embedding API key",
    help="Embedding provider key; empty = fall back to the AI API base key.",
)  # Embedding API key; falls back to AI_API_KEY
# WHY: a model change moves the four absolute cosine cuts WITH it, in the
# same commit — RETRIEVAL_MIN_SCORE, CHAT_RECALL_AUTO_MIN_SCORE,
# MEMORY_MERGE_CANDIDATE_MIN_SCORE, MEMORY_DUPLICATE_FACT_THRESHOLD. Why: each is a point on THIS model's score
# distribution, not a property of the corpus, and the distributions are SHAPED
# differently: giga/480m's background scores sit lower than qwen3/600m's (fact-vs-fact
# null median 0.601 -> 0.464, retrieval hits likewise) while near-duplicate pairs score
# about the same (a template pair differing by one word: 0.844 qwen3, 0.858 giga). So a
# cut copied across models is a different operating point — qwen3's 0.35 under giga
# dropped 10 of 20 correct retrieval hits and read as "the new model is worse". Pinned
# by test_embedding_calibration_set_moves_together.
# WHY: a model whose vectors are not 1024-dim also needs both HNSW indexes
# redefined (REMOVE INDEX + DEFINE ... DIMENSION n, surreal/schema.surql
# doc_chunks_embedding_hnsw / chat_chunks_embedding_hnsw) — until then every
# chunk write of the new length fails as an embedding failure.
EMBEDDING_MODEL = setting(
    "EMBEDDING_MODEL", str, default="embeddings/giga/480m",
    label="Embedding model",
    help="Embedding model name. Changing it marks every stored vector stale "
         "(the chunk hash mixes the model name) and OBLIGES re-calibrating "
         "every row in Embedding calibration; the hourly sweep re-embeds a "
         "capped batch per run — Admin → Embeddings → Embed now does all at "
         "once.",
)  # Embedding model name
EMBEDDING_BATCH_SIZE = setting(
    "EMBEDDING_BATCH_SIZE", int, default=32, min=1,
    label="Embedding batch size",
    help="Texts per embedding API call.",
)  # Texts per embedding API call
EMBEDDING_CONCURRENCY = setting(
    "EMBEDDING_CONCURRENCY", int, default=4, min=1, effect="restart",
    label="Embedding concurrency",
    help="Parallel embedding requests. Set in .env — the semaphore is built "
         "once at import.",
)  # Parallel embedding requests
EMBEDDING_COOLDOWN_SEC = setting(
    "EMBEDDING_COOLDOWN_SEC", int, default=3600, min=1,
    label="Re-embed debounce, s",
    help="Idle window after the last edit before a document re-embeds.",
)  # Seconds between idle embedding re-checks
EMBEDDING_TIMEOUT_S = setting(
    "EMBEDDING_TIMEOUT_S", int, default=60, min=1,
    label="Embedding request timeout, s",
    help="How long one embedding request (one batch of texts) may take before "
         "it is abandoned. A timed-out batch fails that document's embed and "
         "the hourly sweep retries it. Raise it for a slow or busy provider; "
         "lower it and more batches fail under load, leaving documents out of "
         "search until the retry. Applies from the next request.",
)
RETRIEVAL_CHUNK_MAX_CHARS = setting(
    "RETRIEVAL_CHUNK_MAX_CHARS", int, default=3000, min=500, max=8000,
    label="Chunk size, chars",
    help="Soft target size of one search chunk when a document is split for "
         "indexing. Bigger = fewer, broader chunks: each hit carries more "
         "context but matches less precisely and spends more of the search "
         "budget; smaller = sharper but more fragmented hits. Applies only to "
         "documents re-chunked after the change — on their next edit, or all "
         "at once via Admin → Embeddings → Rebuild index, then Embed now. "
         "Reset does not undo chunks already rebuilt. The score floor in "
         "Embedding calibration was measured at 3000. A value above the "
         "embedding input ceiling is capped at the ceiling.",
)
# Hard ceiling the chunker can NEVER exceed — provider rejects oversized input strings
# (measured on dev: 12k OK, 20k → HTTP 400). Well under the safe boundary so token
# variance across content cannot trip it. Only the final character-split fallback for
# pathological no-separator input (e.g. a base64 blob) reaches this high.
EMBEDDING_INPUT_MAX_CHARS = setting(
    "EMBEDDING_INPUT_MAX_CHARS", int, default=8000, min=1000, max=12000,
    label="Embedding input ceiling, chars",
    help="Hard cap: no chunk sent to the embedding model is ever longer than "
         "this. The provider rejected a 20,000-char input and accepted "
         "12,000; 8000 leaves a margin for token-count variance. Normal text "
         "is split by Chunk size long before this — only pathological text "
         "with no paragraph, line, sentence or word breaks (e.g. a base64 "
         "blob) is cut here. Raise it only if the provider is known to accept "
         "more: too high and such documents fail to embed (HTTP 400). Applies "
         "to documents re-chunked after the change.",
)

# ─── Embedding calibration ───────────────────────────────────────────────────
# Every value here is a point on EMBEDDING_MODEL's score distribution (see the
# WHY on EMBEDDING_MODEL) — one calibration set, one admin section.
_section("models", "Embedding calibration")
# The embedding model is asymmetric (giga/480m and qwen3/600m share the convention):
# documents are embedded plain, queries are prefixed with an instruction
# (`Instruct: …\nQuery: …`). Omitting it costs 1–5% retrieval per the Qwen3 model card;
# the giga/480m calibration was measured with it on. Applied OPT-IN at the one query
# call site (retrieval.py), never as a default inside embed_texts (would poison every
# stored document vector).
RETRIEVAL_QUERY_INSTRUCTION = setting(
    "RETRIEVAL_QUERY_INSTRUCTION", str,
    default="Given a user query, retrieve relevant document passages that answer it",
    label="Query-side embedding instruction",
    help="Task line the embedding model reads before every search query: the "
         "query is sent as \"Instruct: <this text>\\nQuery: <query>\". Documents "
         "are embedded without it, so a change needs no re-embedding, but it "
         "shifts every query's scores — the score floor below was calibrated "
         "for embeddings/giga/480m with exactly this default text. Change both "
         "together. Applies from the next search.",
)
# WHY: 0.18 is calibrated against embeddings/giga/480m and must be re-derived
# on any EMBEDDING_MODEL change. Why: it is the all-hits median of that model's
# correct-answer scores on the 20-query hard set — the same place 0.35 sat for
# qwen3/600m. At 0.35 giga loses 10 of 20 correct hits (the `section` answers it
# wins included) while qwen3 loses none; at 0.18 it keeps 20 of 20.
RETRIEVAL_MIN_SCORE = setting(
    "RETRIEVAL_MIN_SCORE", float, default=0.18, min=0.0, max=1.0,
    label="Retrieval score floor",
    help="Absolute cut: a hit whose cosine similarity to the query is below "
         "this value is never returned by search (applied to documents, "
         "references and memory facts alike, before the drop-off). The value "
         "belongs to the embedding model, not to the corpus: 0.18 is "
         "calibrated for embeddings/giga/480m — the median score of correct "
         "answers on a 20-question test set; it keeps 20 of 20, while the old "
         "qwen3 value 0.35 lost 10 of 20 under giga. Raise it for fewer, "
         "stricter hits; too high and \"why/how\" questions return no sources "
         "at all. Re-calibrate whenever Embedding model changes.",
)  # Minimum cosine similarity to include a hit
# The cosine at or above which the persona auto-recall (chat_auto_recall.py)
# quotes an earlier exchange nobody asked for. It acts ON TOP of
# RETRIEVAL_MIN_SCORE, which _score_chunks already applies, so the effective floor
# is never below it — the value belongs to the embedding model like every row here.
# WHY 0.32, not a cut between the sets: against embeddings/giga/480m, 25 hand-written
# first messages over a 17-chat labelled corpus (now evals/persona_memory, retrieval
# layer under `python -m evals.persona_memory`), the sets OVERLAP. True matches scored
# 0.332–0.626 (median 0.41); non-matches
# 0.182–0.444, nine of ten at or under 0.271; small talk that passed the word gate
# 0.296 and 0.216. The one non-match above the true ones is a speech-act twin ("did we
# order X and when is it delivered", X another object, 0.444): no floor that keeps
# half the true matches stops it, so the floor is set for recall — all 10 true
# matches kept, small talk out, ~0.02 of margin on both sides — and the block's
# header tells the agent to ignore what does not fit. Operator ruling.
# Known limit (gray drive, 2026-11-26): a greeting REPEATED verbatim from an
# earlier chat scores 0.76 — no floor separates a repeated pleasantry from a
# repeated subject. The word gate drops only exchanges under 4 words
# (chat_auto_recall._subjects); the speech-act twin is the concept's next step.
CHAT_RECALL_AUTO_MIN_SCORE = setting(
    "CHAT_RECALL_AUTO_MIN_SCORE", float, default=0.32, min=0.0, max=1.0,
    label="Auto-recall score floor",
    help="A persona's auto-recall (chat_recall_budget) quotes an earlier exchange "
         "only when its similarity to the user's message is at least this. It sits "
         "on top of Retrieval score floor, never below it. Calibrated for "
         "embeddings/giga/480m on a 25-message set: true matches scored 0.33–0.63, "
         "unrelated subjects 0.18–0.44 (nine of ten at or under 0.27), small talk up "
         "to 0.30. At 0.32 all 10 true matches are recalled, short small talk is not, and "
         "one unrelated message that asks the same kind of thing about another "
         "object is; a greeting repeated word for word from an earlier chat scores "
         "as high as a true match and is recalled too. At 0.45 only 4 of 10 true "
         "matches are recalled. Lower it for more recall, raise it for more silence. "
         "Re-calibrate whenever Embedding model changes.",
)
# The cosine at or above which a `new` fact is refused as restating a stored one
# (SYSTEM: memory, memory/dedup.py).
# WHY: 0.82 is calibrated against embeddings/giga/480m and must be re-derived
# on any EMBEDDING_MODEL change. Why: it is the equal-recall point of qwen3's 0.89 —
# 0.89 recalled 21.8% of known duplicates under qwen3 and only 7.9% under giga; 0.82
# restores 21.8% at the same 0% false-positive rate (separation AUC 0.857 -> 0.876).
# Every number in the census below was read under qwen3/600m at 0.89; the SHAPE of
# the argument (the classes interleave just below the cut) carries over, the cosines do not.
# WHY: this is a KNOB, never a hard-coded constant, and it is corpus-dependent.
# Why: 0.89 was read off 51 labelled pairs from ONE project, ONE domain and one house
# style — every fact there opens "В лекции…", which inflates every score. On that set
# it caught 7 of the 8 duplicates a live run deposited with zero false positives, and
# the classes interleave just below it (a true duplicate at 0.870, genuinely distinct
# facts at 0.885 and 0.865), so lowering it does not catch "more thoroughly" — below
# ~0.86 cosine measures shared topic and vocabulary, not shared assertion.
#
# A full pair census of a live project (94 facts: 154 same-subject + 4217 cross-subject
# pairs) puts numbers on that interleaving and on what this knob can be worth:
#   - NO pair in the whole project reaches 0.89. The gate fires on the incoming fact
#     at apply time, not on what has settled, so a zero here is expected — but it also
#     means every near-duplicate that survives sits in 0.80–0.89.
#   - inside that band the classes do not separate: true duplicates at 0.808 / 0.840 /
#     0.856 / 0.872 / 0.881 interleave with genuinely distinct pairs at 0.828 / 0.834 /
#     0.836. The widest safe gap is thousandths, i.e. no threshold exists that catches
#     the band's duplicates without refusing its distinct facts.
# So this number is NOT the lever for the surviving duplicates, and tuning it down is
# how you buy false refusals. What does work is the agent's own comparison against the
# merge candidates served with the portion: on a re-run over consumed material it
# converted 11 of 13 comparable verdicts into `merge` while this gate fired zero times.
MEMORY_DUPLICATE_FACT_THRESHOLD = setting(
    "MEMORY_DUPLICATE_FACT_THRESHOLD", float, default=0.82, min=0.0, max=1.0,
    label="Duplicate-fact cosine",
    help="Cosine similarity at or above which a new memory fact is refused as "
         "restating a stored one. 0.82 is calibrated for "
         "embeddings/giga/480m: it restores the 21.8% duplicate recall that "
         "qwen3/600m had at 0.89, with 0% false refusals on the labelled set. "
         "Below about 0.86 the score measures shared topic and vocabulary, "
         "not a repeated claim — lowering it buys false refusals of genuinely "
         "new facts rather than catching more duplicates; raise it to refuse "
         "less. Re-calibrate whenever Embedding model changes. Applies from "
         "the next fact applied.",
)
# WHY: 0.25 is calibrated against embeddings/giga/480m and must be re-derived
# on any EMBEDDING_MODEL change. Why: it is qwen3's 0.35 scaled by the shift in the
# fact-vs-fact null median (0.601 -> 0.464 across the two models); a loose floor,
# so the lowest-risk of the three cuts, but still a point on the model's distribution.
MEMORY_MERGE_CANDIDATE_MIN_SCORE = setting(
    "MEMORY_MERGE_CANDIDATE_MIN_SCORE", float, default=0.25, min=0.0, max=1.0,
    label="Merge-candidate score floor",
    help="Minimum cosine similarity for a stored fact to be offered to the "
         "agent as a merge candidate while it consolidates a reference into "
         "memory. 0.25 is calibrated for embeddings/giga/480m (qwen3's 0.35 "
         "scaled by how much lower giga scores unrelated facts). A loose "
         "floor: it only keeps unrelated facts out of the list. Raise it for "
         "shorter, more relevant lists; too high and real duplicates are not "
         "shown to the agent — and above Duplicate-fact cosine it also "
         "weakens the duplicate check. Re-calibrate whenever Embedding model "
         "changes. Applies from the next portion.",
)
