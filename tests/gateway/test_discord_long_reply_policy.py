import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gateway.config import PlatformConfig
from gateway.platforms.base import SendResult
from gateway.platforms.helpers import _file_result, _truncated_reply_text, reply_message_cap, try_reply_file
from gateway.stream_consumer import GatewayStreamConsumer, StreamConsumerConfig
from plugins.platforms.discord.adapter import DiscordAdapter


def test_delay_policy_uses_configured_threshold_as_hard_cap():
    adapter = DiscordAdapter(PlatformConfig(extra={
        "max_split_messages": 12,
        "long_reply_overflow": "delay",
    }))

    assert adapter.reply_message_limit() == 12
    assert adapter.reply_overflow_policy() == "delay"
    assert reply_message_cap(adapter) == 12


@pytest.mark.asyncio
async def test_delay_policy_attaches_complete_reply_above_hard_cap(monkeypatch):
    adapter = DiscordAdapter(PlatformConfig(extra={
        "max_split_messages": 3,
        "long_reply_overflow": "delay",
    }))
    adapter.MAX_MESSAGE_LENGTH = 80
    upload = AsyncMock(return_value=["123"])
    monkeypatch.setattr("gateway.platforms.helpers.send_reply_as_file", upload)

    tried, result = await try_reply_file(adapter, "99", "searchable sentence. " * 80)

    assert tried is True
    assert result.success is True
    assert result.raw_response == {"message_ids": ["123"], "sent_as_file": True}


@pytest.mark.asyncio
async def test_failed_delay_attachment_never_resumes_uncapped_messages(monkeypatch):
    adapter = DiscordAdapter(PlatformConfig(extra={
        "max_split_messages": 3,
        "long_reply_overflow": "delay",
    }))
    adapter.MAX_MESSAGE_LENGTH = 80
    monkeypatch.setattr("gateway.platforms.helpers.send_reply_as_file", AsyncMock(return_value=None))
    uncapped_send = AsyncMock(return_value=SendResult(success=True, message_id="unexpected"))
    adapter.send = uncapped_send  # type: ignore[method-assign]

    result = await adapter._send_with_retry("99", "searchable sentence. " * 80)

    assert result.success is False
    uncapped_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_streamed_delay_attachment_marks_uncertain_without_uncapped_resume(monkeypatch):
    adapter = DiscordAdapter(PlatformConfig(extra={
        "max_split_messages": 3,
        "long_reply_overflow": "delay",
    }))
    adapter.MAX_MESSAGE_LENGTH = 80
    monkeypatch.setattr("gateway.platforms.helpers.send_reply_as_file", AsyncMock(return_value=None))
    uncapped_send = AsyncMock(return_value=SendResult(success=True, message_id="unexpected"))
    adapter.send = uncapped_send  # type: ignore[method-assign]
    original = "streamed searchable sentence. " * 80 + "UNCAPPED_STREAM_TAIL"
    consumer = GatewayStreamConsumer(adapter, "99", config=StreamConsumerConfig(buffer_threshold=10**9))
    consumer.on_delta(original)
    consumer.finish(original)

    await consumer.run()

    uncapped_send.assert_not_awaited()
    assert consumer.delivery_uncertain is True


@pytest.mark.parametrize("value", [True, 1, 0, -4, "twelve", 101])
def test_invalid_message_limit_falls_back_to_default(value):
    adapter = DiscordAdapter(PlatformConfig(extra={"max_split_messages": value}))

    assert adapter.reply_message_limit() == adapter.MAX_SPLIT_MESSAGES


def test_invalid_overflow_policy_falls_back_to_attach():
    adapter = DiscordAdapter(PlatformConfig(extra={"long_reply_overflow": "discard"}))

    assert adapter.reply_overflow_policy() == "attach"


def test_default_config_preserves_current_attach_behavior():
    from hermes_cli.config_defaults import DEFAULT_CONFIG

    assert DEFAULT_CONFIG["discord"]["max_split_messages"] == 8
    assert DEFAULT_CONFIG["discord"]["long_reply_overflow"] == "attach"


@pytest.mark.asyncio
async def test_truncate_policy_sends_bounded_searchable_messages_with_notice():
    adapter = DiscordAdapter(PlatformConfig(extra={
        "max_split_messages": 3,
        "long_reply_overflow": "truncate",
    }))
    adapter.MAX_MESSAGE_LENGTH = 80
    frames = []

    async def send(**payload):
        frames.append(payload["content"])
        return SimpleNamespace(id=len(frames))

    async def record(reply_to, result, content, final, metadata=None):
        return result

    adapter._client = SimpleNamespace()
    adapter._resolve_channel = AsyncMock(return_value=SimpleNamespace(send=send))
    adapter._is_forum_parent = lambda channel: False  # type: ignore[method-assign]
    adapter._record_response_async = record  # type: ignore[method-assign]
    text = "searchable report sentence. " * 80 + "UNDELIVERED_TAIL"

    result = await adapter._send_with_retry("99", text)

    assert result.success
    assert len(frames) == 3
    assert "truncated" in frames[-1].lower()
    assert "UNDELIVERED_TAIL" not in "".join(frames)


def test_truncate_policy_closes_code_fence_before_notice():
    adapter = DiscordAdapter(PlatformConfig(extra={
        "max_split_messages": 3,
        "long_reply_overflow": "truncate",
    }))
    adapter.MAX_MESSAGE_LENGTH = 80
    text = "report\n```python\n" + ("print('searchable')\n" * 80)

    bounded = _truncated_reply_text(adapter, text, 3, None)

    assert bounded.count("```") % 2 == 0
    assert bounded.endswith("...(truncated)")
    assert adapter.reply_message_count(bounded) <= 3


@pytest.mark.asyncio
async def test_streamed_truncate_policy_uses_the_same_bound_and_notice():
    adapter = DiscordAdapter(PlatformConfig(extra={
        "max_split_messages": 3,
        "long_reply_overflow": "truncate",
    }))
    adapter.MAX_MESSAGE_LENGTH = 80
    frames = []

    async def send(**payload):
        frames.append(payload["content"])
        return SimpleNamespace(id=len(frames))

    async def record(reply_to, result, content, final, metadata=None):
        return result

    adapter._client = SimpleNamespace()
    adapter._resolve_channel = AsyncMock(return_value=SimpleNamespace(send=send))
    adapter._is_forum_parent = lambda channel: False  # type: ignore[method-assign]
    adapter._record_response_async = record  # type: ignore[method-assign]
    text = "streamed searchable sentence. " * 80 + "UNDELIVERED_STREAM_TAIL"
    consumer = GatewayStreamConsumer(adapter, "99", config=StreamConsumerConfig(buffer_threshold=10**9))
    consumer.on_delta(text)
    consumer.finish(text)

    await consumer.run()

    assert len(frames) == 3
    assert "truncated" in frames[-1].lower()
    assert "UNDELIVERED_STREAM_TAIL" not in "".join(frames)
    assert consumer.final_content_delivered is True


@pytest.mark.asyncio
async def test_failed_truncate_delivery_never_retries_the_uncapped_original():
    adapter = DiscordAdapter(PlatformConfig(extra={
        "max_split_messages": 3,
        "long_reply_overflow": "truncate",
    }))
    adapter.MAX_MESSAGE_LENGTH = 80
    attempts = []

    async def fail_every_send(chat_id, content, reply_to=None, metadata=None):
        attempts.append(content)
        return SendResult(success=False, error="simulated send failure")

    adapter.send = fail_every_send  # type: ignore[method-assign]
    original = "searchable sentence. " * 80 + "UNCAPPED_TAIL"

    result = await adapter._send_with_retry("99", original)

    assert result.success is False
    assert attempts
    assert all("truncated" in attempt.lower() for attempt in attempts)
    assert all("UNCAPPED_TAIL" not in attempt for attempt in attempts)


@pytest.mark.asyncio
async def test_failed_streamed_truncate_never_resumes_with_uncapped_messages():
    adapter = DiscordAdapter(PlatformConfig(extra={
        "max_split_messages": 3,
        "long_reply_overflow": "truncate",
    }))
    adapter.MAX_MESSAGE_LENGTH = 80
    attempts = []

    async def fail_bounded(chat_id, content, reply_to=None, metadata=None, **_kwargs):
        attempts.append(content)
        return SendResult(success=False, error="simulated stream send failure")

    adapter._send_with_retry = fail_bounded  # type: ignore[method-assign]
    original = "streamed searchable sentence. " * 80 + "UNCAPPED_STREAM_TAIL"
    consumer = GatewayStreamConsumer(adapter, "99", config=StreamConsumerConfig(buffer_threshold=10**9))
    consumer.on_delta(original)
    consumer.finish(original)

    await consumer.run()

    assert attempts
    assert all("truncated" in attempt.lower() for attempt in attempts)
    assert all("UNCAPPED_STREAM_TAIL" not in attempt for attempt in attempts)
    assert consumer.delivery_uncertain is True


@pytest.mark.asyncio
async def test_failed_truncate_handoff_stops_fallback_continuation_chunks():
    adapter = DiscordAdapter(PlatformConfig(extra={
        "max_split_messages": 3,
        "long_reply_overflow": "truncate",
    }))
    consumer = GatewayStreamConsumer(adapter, "99")
    consumer._stream_ledger = "bounded source"

    async def fail_bounded(text):
        consumer._bounded_delivery_failed = True
        return False

    consumer._deliver_reply_file = fail_bounded  # type: ignore[method-assign]

    handled = await consumer._ceiling_fallback_file("uncapped original", ["1", "2", "3", "4"])

    assert handled is True


@pytest.mark.asyncio
async def test_concurrent_multichunk_replies_do_not_interleave_in_one_channel():
    adapter = DiscordAdapter(PlatformConfig(extra={"long_reply_overflow": "delay"}))
    adapter.MAX_MESSAGE_LENGTH = 24
    frames = []

    async def send(**payload):
        await asyncio.sleep(0)
        frames.append(payload["content"])
        return SimpleNamespace(id=len(frames))

    async def record(reply_to, result, content, final, metadata=None):
        return result

    adapter._client = SimpleNamespace()
    adapter._resolve_channel = AsyncMock(return_value=SimpleNamespace(send=send))
    adapter._is_forum_parent = lambda channel: False  # type: ignore[method-assign]
    adapter._record_response_async = record  # type: ignore[method-assign]

    await asyncio.gather(
        adapter.send("99", "A" * 120),
        adapter.send("99", "B" * 120),
    )

    origins = [frame[0] for frame in frames]
    assert origins == sorted(origins) or origins == sorted(origins, reverse=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("policy", ["attach", "truncate"])
async def test_non_delay_policies_do_not_serialize_concurrent_sends(policy):
    adapter = DiscordAdapter(PlatformConfig(extra={"long_reply_overflow": policy}))
    adapter.MAX_MESSAGE_LENGTH = 24
    frames = []

    async def send(**payload):
        await asyncio.sleep(0)
        frames.append(payload["content"])
        return SimpleNamespace(id=len(frames))

    async def record(reply_to, result, content, final, metadata=None):
        return result

    adapter._client = SimpleNamespace()
    adapter._resolve_channel = AsyncMock(return_value=SimpleNamespace(send=send))
    adapter._is_forum_parent = lambda channel: False  # type: ignore[method-assign]
    adapter._record_response_async = record  # type: ignore[method-assign]

    await asyncio.gather(
        adapter.send("99", "A" * 120),
        adapter.send("99", "B" * 120),
    )

    origins = [frame[0] for frame in frames]
    assert origins == [value for _ in range(len(origins) // 2) for value in ("A", "B")]


@pytest.mark.asyncio
async def test_final_edit_continuations_do_not_interleave_with_a_send():
    adapter = DiscordAdapter(PlatformConfig(extra={"long_reply_overflow": "delay"}))
    adapter.MAX_MESSAGE_LENGTH = 24
    frames = []

    async def record_frame(content):
        await asyncio.sleep(0)
        frames.append(content)

    class Message:
        id = 1

        async def edit(self, **payload):
            await record_frame(payload["content"])

        def to_reference(self, **_kwargs):
            return None

    message = Message()

    async def send(**payload):
        await record_frame(payload["content"])
        return SimpleNamespace(id=len(frames) + 1, to_reference=lambda **_kwargs: None)

    channel = SimpleNamespace(id=99, send=send, get_partial_message=lambda _message_id: message)
    adapter._client = SimpleNamespace()
    adapter._resolve_channel = AsyncMock(return_value=channel)
    adapter._is_forum_parent = lambda channel: False  # type: ignore[method-assign]

    await asyncio.gather(
        adapter.edit_message("99", "1", "A" * 120, finalize=True),
        adapter.send("99", "B" * 120),
    )

    origins = [frame[0] for frame in frames]
    assert origins == sorted(origins) or origins == sorted(origins, reverse=True)


@pytest.mark.asyncio
async def test_delay_stream_consumers_release_scope_between_send_calls():
    adapter = DiscordAdapter(PlatformConfig(extra={"long_reply_overflow": "delay"}))
    frames = []

    async def send(**payload):
        await asyncio.sleep(0)
        frames.append(payload["content"])
        return SimpleNamespace(id=len(frames))

    async def record(reply_to, result, content, final, metadata=None):
        return result

    adapter._client = SimpleNamespace()
    adapter._resolve_channel = AsyncMock(return_value=SimpleNamespace(send=send))
    adapter._is_forum_parent = lambda channel: False  # type: ignore[method-assign]
    adapter._record_response_async = record  # type: ignore[method-assign]

    def consumer(prefix):
        instance = GatewayStreamConsumer(adapter, "99")

        async def run_two_sends():
            await adapter.send("99", prefix + "1")
            await asyncio.sleep(0)
            await adapter.send("99", prefix + "2")

        instance._run_loop = run_two_sends  # type: ignore[method-assign]
        return instance

    await asyncio.gather(consumer("A").run(), consumer("B").run())

    origins = [frame[0] for frame in frames]
    assert origins == ["A", "B", "A", "B"]


@pytest.mark.asyncio
@pytest.mark.parametrize("metadata", [
    {"is_approval_prompt": True, "_interim_send": True},
    {"_interim_send": True, "non_conversational": True},
    {"non_conversational": True, "silent": True},
], ids=["approval", "clarify-interim", "progress"])
async def test_active_delay_stream_does_not_block_control_send(metadata):
    adapter = DiscordAdapter(PlatformConfig(extra={"long_reply_overflow": "delay"}))
    started, release = asyncio.Event(), asyncio.Event()
    frames = []

    async def send(**payload):
        frames.append(payload["content"])
        return SimpleNamespace(id=len(frames))

    async def record(reply_to, result, content, final, metadata=None):
        return result

    adapter._client = SimpleNamespace()
    adapter._resolve_channel = AsyncMock(return_value=SimpleNamespace(send=send))
    adapter._is_forum_parent = lambda channel: False  # type: ignore[method-assign]
    adapter._record_response_async = record  # type: ignore[method-assign]
    consumer = GatewayStreamConsumer(adapter, "99")

    async def waiting_turn():
        started.set()
        await release.wait()

    consumer._run_loop = waiting_turn  # type: ignore[method-assign]
    stream_task = asyncio.create_task(consumer.run())
    await started.wait()
    try:
        result = await asyncio.wait_for(adapter.send("99", "control message", metadata=metadata), 0.1)
        assert result.success
        assert frames == ["control message"]
    finally:
        release.set()
        await stream_task


@pytest.mark.asyncio
async def test_default_attach_policy_preserves_sent_as_file_marker(monkeypatch):
    adapter = SimpleNamespace()
    upload = AsyncMock(return_value=["123"])
    monkeypatch.setattr("gateway.platforms.helpers.send_reply_as_file", upload)

    result = await _file_result(adapter, "99", "long text", None, None)

    assert result.raw_response == {"message_ids": ["123"], "sent_as_file": True}
