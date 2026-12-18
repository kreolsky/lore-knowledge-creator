"""D2 — retirement keeps the document and points it at its successor; never deletes.

Plan `.kilo/plans/1786230000000-memory-flatten-to-facts.md` D2. The split existed so a
fact would be a stable link target — `[text](doc:id)` must not orphan when knowledge
moves. Under the fact model:
  - a MERGE-ABSORB retires the absorbed fact (SOFT-DELETE: `deleted_at` + `mem_active
    = false` + `superseded_by` → survivor, vector dropped — R0a / DEC2 variant C) but
    KEEPS the row, so a link still resolves;
  - a SUPERSEDE rewrites a fact IN PLACE (the doc id stays — its own stable target).

These tests pin both, plus that a retired fact leaves the index and its vector.
"""

import pytest_asyncio
from memory_ref import ensure_memory_reference

PID = "test-project-001"


@pytest_asyncio.fixture(autouse=True)
async def _clean_memory_space(test_db):
    await test_db.query(
        "DELETE documents WHERE project_id = $pid AND is_memory = true",
        {"pid": PID},
    )


async def _run(pid: str, uid: str):
    from memory.run_key import mint_memory_run_key

    return await mint_memory_run_key(user_id=uid, project_id=pid)


async def _apply(pid, uid, verdicts, portion=""):
    from memory.apply import apply_memory_verdicts

    run = await _run(pid, uid)
    return await apply_memory_verdicts(
        project_id=pid, run_id=run.run_id, verdicts=verdicts,
        reference_id=await ensure_memory_reference(pid, portion),
    )


async def _create(pid, uid, title="Тема: суть", text="тело факта"):
    res = await _apply(pid, uid, [{"action": "new", "title": title, "text": text}])
    return res["created"][0]


async def test_history_channel_serves_the_retired_wording(project_with_doc):
    """The on-request `get_fact_history` returns the retired wording + reason — the
    ONLY channel through which a superseded fact's old text reaches the agent."""
    pid, _idx, uid = project_with_doc
    from memory.task_builder import get_fact_history

    fact_id = await _create(pid, uid, text="первая редакция")
    await _apply(pid, uid, [{"action": "supersede", "fact_id": fact_id, "reason": "уточнено", "text": "вторая редакция"}])
    history = await get_fact_history(project_id=pid, fact_id=fact_id)
    assert history["text"] == "вторая редакция"
    assert history["revisions"] == 1
    assert history["history"][0]["text"] == "первая редакция"
    assert history["history"][0]["supersede_reason"] == "уточнено"
