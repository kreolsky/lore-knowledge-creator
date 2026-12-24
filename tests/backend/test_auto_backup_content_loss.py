"""Tests for the content-loss gate-2 fix — whitespace-only reformatting must not trigger.

A first…last-diff span over-counts scattered indent changes and fired spurious 41 KB backups
on whitespace-only reformats (doc 9b73b302). Loss is counted by the words that disappeared,
behind a whitespace-only fast-path guard.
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


class TestVeryLargeText:
    """The count covers every document size."""

    @patch("auto_backup.json_safe", return_value={})
    @patch("auto_backup.create_checkpoint", new_callable=AsyncMock)
    @patch("auto_backup.get_db", new_callable=AsyncMock)
    async def test_full_replacement_of_very_large_text_makes_a_copy(
        self, mock_get_db, mock_create, mock_json, emit_recorder,
    ):
        """Same-length replacement of the whole text: no shrink, only the word count sees it."""
        baseline = "alpha " * 80_000
        new_content = "gamma " * 80_000

        mock_db = AsyncMock()
        mock_db.query = AsyncMock(side_effect=[[0], []])
        mock_get_db.return_value = mock_db
        mock_create.return_value = {"checkpoint_id": "cp1", "content": baseline}

        result = await maybe_backup_on_content_loss(
            "doc-large-test", new_content, baseline_content=baseline,
        )
        assert result is not None
