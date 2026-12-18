"""Tests for the content-loss gate-2 fix — whitespace-only reformatting must not trigger.

The span-based heuristic (first…last diff char) over-counts scattered indent changes and
fired spurious 41 KB backups on whitespace-only reformats (doc 9b73b302). The fix replaces
it with actual changed-character counting via difflib + a whitespace-only fast-path guard.
"""

from unittest.mock import AsyncMock, patch

from auto_backup import maybe_backup_on_content_loss


class TestWhitespaceOnlyReformatNoTrigger:
    """Scattered whitespace reformatting must NOT trigger content-loss backup."""


    @patch("auto_backup.get_db", new_callable=AsyncMock)
    async def test_trailing_whitespace_change_no_trigger(self, mock_get_db):
        """Adding/removing trailing spaces on lines must NOT trigger a backup."""
        baseline = "Hello world\n" * 100
        new_content = "Hello world   \n" * 100

        mock_db = AsyncMock()
        mock_get_db.return_value = mock_db

        result = await maybe_backup_on_content_loss(
            "doc-trailing-test", new_content, baseline_content=baseline,
        )
        assert result is None


class TestDiffCapFallback:
    """When input exceeds the diff cap, fallback to span heuristic still works."""

    @patch("auto_backup.json_safe", return_value={})
    @patch("auto_backup.create_checkpoint", new_callable=AsyncMock)
    @patch("auto_backup.get_db", new_callable=AsyncMock)
    async def test_large_input_fallback_still_triggers(
        self, mock_get_db, mock_create, mock_json, emit_recorder,
    ):
        """Even if input is too large for difflib (above cap), genuine loss still triggers
        via the span fallback."""
        baseline = "A" * 500_000
        new_content = "B" * 500_000

        mock_db = AsyncMock()
        mock_db.query = AsyncMock(side_effect=[[0], []])
        mock_get_db.return_value = mock_db
        mock_create.return_value = {"checkpoint_id": "cp1", "content": baseline}

        result = await maybe_backup_on_content_loss(
            "doc-large-test", new_content, baseline_content=baseline,
        )
        assert result is not None
