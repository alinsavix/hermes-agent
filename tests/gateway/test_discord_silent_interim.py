"""Discord interim and progress sends must suppress notifications."""

from unittest.mock import MagicMock

from gateway.config import GatewayConfig, Platform
from gateway.run import GatewayRunner
from gateway.session import SessionSource


def test_discord_status_thread_metadata_is_silent():
    runner = GatewayRunner(GatewayConfig())
    runner._thread_metadata_for_progress = MagicMock(return_value={"thread_id": "thread-1"})
    source = SessionSource(
        platform=Platform.DISCORD,
        chat_id="channel-1",
        chat_type="dm",
        user_id="user-1",
    )
    progress_metadata, _, status_metadata = runner._run_agent_progress_threading(
        source, "message-1", False)
    assert progress_metadata is not None
    assert status_metadata is not None
    assert progress_metadata["silent"] is True
    assert status_metadata["silent"] is True