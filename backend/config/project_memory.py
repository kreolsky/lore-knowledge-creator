"""Project memory: merge-candidate and fact-fetch budgets."""
from settings_registry import _section, setting

# ─── Project memory (SYSTEM: memory) ─────────────────────────────────────────
# The duplicate cosine and the merge-candidate floor live in Embedding calibration.
# The verdict-batch ceiling — a TRUNCATION GUARD, not a batch-size target.
# The unit of consolidation is the REFERENCE: a run extracts
# everything a reference carries and applies it in batches that FIT the driver's output
# cap. This number is the guard that
# catches a batch too large to emit in one call — without it, an oversized batch is not
# refused (a clean rejection with the list to recover from) but truncates mid-JSON and
# the call never arrives, a silent dead loop. So it is set WELL ABOVE any plausible
# single-reference batch (a full reference yields low tens of facts) yet below the
# ~290-verdict line where 32k tokens of Cyrillic BPE would truncate — i.e. a safety net,
# never read as "aim for this many". Enforced as `maxItems` in
# ToolApplyMemoryVerdicts and NEVER advertised as a target in the skill or the tool
# description (testing.md: derive, don't copy).
MEMORY_VERDICTS_MAX_PER_BATCH = 100

_section("memory", "Project memory")
# The portion payload's `merge_candidates` — how many nearest-neighbour memory facts
# to surface. The cap keeps the payload bounded; the floor
# (MEMORY_MERGE_CANDIDATE_MIN_SCORE, in Embedding calibration) keeps the list signal,
# not padding — an orthogonal fact is noise, not a hint.
MEMORY_MERGE_CANDIDATES = setting(
    "MEMORY_MERGE_CANDIDATES", int, default=8, min=0,
    label="Merge candidates per portion",
    help="When the agent consolidates a reference into memory, each portion "
         "shows it this many stored facts nearest to that reference, so it "
         "can merge into an existing fact instead of creating a duplicate. "
         "More = better duplicate avoidance on a large memory, at the cost of "
         "a longer portion; 0 = no candidates (the agent sees only the flat "
         "fact index). Applies from the next portion.",
)
MEMORY_MERGE_CANDIDATE_QUERY_CHARS = setting(
    "MEMORY_MERGE_CANDIDATE_QUERY_CHARS", int, default=2000, min=100,
    label="Candidate search prefix, chars",
    help="How much of the start of the reference is embedded to find those "
         "candidates — a reference's head usually names its subject. Longer "
         "= the search sees more of the reference, at a slightly higher "
         "embedding cost per portion; shorter = cheaper but may miss subjects "
         "that appear later. Applies from the next portion.",
)
# The char ceiling for the FACT BODIES that ride along with those candidates. Its own
# knob, and deliberately small: a candidate's body is served as `{id, text}` only,
# because that is all sameness is judged on. At the measured ~600 chars of fact text
# per fact, 8 candidates cost a bounded slice of a portion, whose bulk is the
# transcript itself. Raising this trades the one thing the incremental run exists to
# protect.
MEMORY_MERGE_CANDIDATE_CHARS = setting(
    "MEMORY_MERGE_CANDIDATE_CHARS", int, default=8000, min=0,
    label="Candidate bodies budget, chars",
    help="Total text of candidate fact bodies shown with a portion. The first "
         "candidate is always shown in full; candidates past the budget are "
         "still listed by id and title, marked deferred, never dropped. Kept "
         "small on purpose: a portion's bulk should be the reference being "
         "consolidated. Raise it if the agent keeps creating facts a deferred "
         "candidate already held; it costs portion size. Applies from the "
         "next portion.",
)
# The payload budget for get_memory_facts. This is its
# OWN budget — RETRIEVAL_BUDGET_TOKENS_MEMORY must NOT be reused here: that constant
# governs the semantic search path (search_materials) where the server chooses
# what to surface, while get_memory_facts is an explicit id-list fetch (the agent named
# exactly these facts); silently budgeting a direct request would drop what was
# explicitly asked for — a different contract, a different knob.
MEMORY_FACTS_PAGE_CHARS = setting(
    "MEMORY_FACTS_PAGE_CHARS", int, default=48_000, min=1000,
    label="Fact fetch budget, chars",
    help="Total text one get_memory_facts call returns when the agent fetches "
         "facts by id. The first fact is always served; facts past the budget "
         "are named as deferred for a follow-up call, never dropped. Separate "
         "from the memory search budget because here the agent asked for "
         "exactly these facts. Higher = fewer round trips, larger tool "
         "results. Applies from the next call.",
)
