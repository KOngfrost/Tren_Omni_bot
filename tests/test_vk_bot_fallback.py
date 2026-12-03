"""Тесты fallback-обработчика бота ВК."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from bots.vk.bot import fallback_handler
from bots.vk.common import _main_reply_text


@pytest.mark.asyncio
async def test_fallback_handler_does_not_reply_for_existing_user():
    message = AsyncMock()
    message.from_id = 12345
    message.text = "просто произвольное сообщение"
    existing_user = SimpleNamespace(id=1, vk_id=12345)

    with (
        patch("bots.vk.bot.touch_heartbeat") as mock_heartbeat,
        patch(
            "core.bot_core.BotCore.get_or_create_user_with_status",
            new=AsyncMock(return_value=(existing_user, False)),
        ) as mock_get_user,
    ):
        await fallback_handler(message)

        mock_heartbeat.assert_called_once()
        mock_get_user.assert_awaited_once_with(vk_id=12345)
        message.answer.assert_not_called()


@pytest.mark.asyncio
async def test_fallback_handler_sends_welcome_for_new_user():
    message = AsyncMock()
    message.from_id = 54321
    message.text = "Привет!"
    new_user = SimpleNamespace(id=2, vk_id=54321)
    departments = ["Жил-быт", "Информ"]
    keyboard_json = '{"buttons": []}'

    with (
        patch("bots.vk.bot.touch_heartbeat") as mock_heartbeat,
        patch(
            "core.bot_core.BotCore.get_or_create_user_with_status",
            new=AsyncMock(return_value=(new_user, True)),
        ) as mock_get_user,
        patch("core.bot_core.BotCore.log_action", new=AsyncMock()) as mock_log,
        patch(
            "bots.vk.bot._get_department_names",
            new=AsyncMock(return_value=departments),
        ),
        patch(
            "bots.vk.bot._main_keyboard_for",
            new=AsyncMock(return_value=keyboard_json),
        ),
    ):
        await fallback_handler(message)

        mock_heartbeat.assert_called_once()
        mock_get_user.assert_awaited_once_with(vk_id=54321)
        mock_log.assert_awaited_once()
        message.answer.assert_awaited_once_with(
            _main_reply_text(departments),
            keyboard=keyboard_json,
        )


@pytest.mark.asyncio
async def test_fallback_handler_ignores_non_positive_from_id():
    message = AsyncMock()
    message.from_id = -100
    message.text = "сообщение от сообщества"

    with (
        patch("bots.vk.bot.touch_heartbeat") as mock_heartbeat,
        patch(
            "core.bot_core.BotCore.get_or_create_user_with_status",
            new=AsyncMock(),
        ) as mock_get_user,
    ):
        await fallback_handler(message)

        mock_heartbeat.assert_called_once()
        mock_get_user.assert_not_called()
        message.answer.assert_not_called()
