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
        patch(
            "bots.vk.handlers.student.get_active_user_tickets_with_numbers",
            new=AsyncMock(return_value=[]),
        ),
    ):
        await fallback_handler(message)

        mock_heartbeat.assert_called_once()
        mock_get_user.assert_awaited_once_with(vk_id=12345)
        message.answer.assert_not_called()


def _active_ticket(ticket_id: int, topic: str = "Вопрос"):
    from core.models import TicketStatus

    return SimpleNamespace(
        id=ticket_id,
        topic=topic,
        status=TicketStatus.IN_PROGRESS,
        department=SimpleNamespace(name="Жил-быт"),
    )


@pytest.mark.asyncio
async def test_fallback_asks_confirmation_for_single_active_ticket():
    message = AsyncMock()
    message.from_id = 12345
    message.text = "а можно уточнить по заявке?"
    existing_user = SimpleNamespace(id=1, vk_id=12345)
    dispenser = AsyncMock()

    with (
        patch("bots.vk.bot.touch_heartbeat"),
        patch(
            "core.bot_core.BotCore.get_or_create_user_with_status",
            new=AsyncMock(return_value=(existing_user, False)),
        ),
        patch(
            "bots.vk.handlers.student.get_active_user_tickets_with_numbers",
            new=AsyncMock(return_value=[(_active_ticket(77), 2)]),
        ),
        patch("bots.vk.bot.vk_bot.state_dispenser", dispenser),
    ):
        await fallback_handler(message)

    dispenser.set.assert_awaited_once()
    args, kwargs = dispenser.set.await_args
    assert args[0] == 12345
    assert kwargs["pending_text"] == "а можно уточнить по заявке?"
    assert kwargs["ticket_id"] == 77
    assert kwargs["local_num"] == 2
    message.answer.assert_awaited_once()


@pytest.mark.asyncio
async def test_fallback_asks_selection_for_multiple_active_tickets():
    message = AsyncMock()
    message.from_id = 12345
    message.text = "есть вопрос"
    existing_user = SimpleNamespace(id=1, vk_id=12345)
    dispenser = AsyncMock()

    with (
        patch("bots.vk.bot.touch_heartbeat"),
        patch(
            "core.bot_core.BotCore.get_or_create_user_with_status",
            new=AsyncMock(return_value=(existing_user, False)),
        ),
        patch(
            "bots.vk.handlers.student.get_active_user_tickets_with_numbers",
            new=AsyncMock(return_value=[(_active_ticket(77), 2), (_active_ticket(80), 3)]),
        ),
        patch("bots.vk.bot.vk_bot.state_dispenser", dispenser),
    ):
        await fallback_handler(message)

    _, kwargs = dispenser.set.await_args
    assert kwargs["pending_text"] == "есть вопрос"
    assert [c["local_num"] for c in kwargs["choices"]] == [2, 3]
    message.answer.assert_awaited_once()


@pytest.mark.asyncio
async def test_continue_confirm_yes_submits_pending_text():
    from bots.vk.handlers.student import ticket_continue_confirm_handler

    message = AsyncMock()
    message.from_id = 12345
    message.text = "Да, отправить"
    peer = SimpleNamespace(payload={"pending_text": "привет", "ticket_id": 77, "local_num": 2})
    dispenser = AsyncMock()
    dispenser.get = AsyncMock(return_value=peer)
    reply = AsyncMock(return_value=SimpleNamespace(id=77))

    with (
        patch("bots.vk.handlers.student.touch_heartbeat"),
        patch("bots.vk.bot.vk_bot.state_dispenser", dispenser),
        patch("bots.vk.handlers.student.add_student_reply", new=reply),
    ):
        await ticket_continue_confirm_handler(message)

    reply.assert_awaited_once_with(77, 12345, "привет")
    dispenser.delete.assert_awaited_once_with(12345)


@pytest.mark.asyncio
async def test_continue_confirm_no_drops_message():
    from bots.vk.handlers.student import ticket_continue_confirm_handler

    message = AsyncMock()
    message.from_id = 12345
    message.text = "Нет"
    dispenser = AsyncMock()
    reply = AsyncMock()

    with (
        patch("bots.vk.handlers.student.touch_heartbeat"),
        patch("bots.vk.bot.vk_bot.state_dispenser", dispenser),
        patch("bots.vk.handlers.student.add_student_reply", new=reply),
        patch("bots.vk.handlers.student._main_keyboard_for", new=AsyncMock(return_value="{}")),
    ):
        await ticket_continue_confirm_handler(message)

    reply.assert_not_called()
    dispenser.delete.assert_awaited_once_with(12345)


@pytest.mark.asyncio
async def test_continue_select_submits_to_chosen_ticket():
    from bots.vk.handlers.student import ticket_continue_select_handler

    message = AsyncMock()
    message.from_id = 12345
    message.text = "Заявка #3"
    peer = SimpleNamespace(
        payload={
            "pending_text": "вопрос",
            "choices": [
                {"local_num": 2, "ticket_id": 77},
                {"local_num": 3, "ticket_id": 80},
            ],
        }
    )
    dispenser = AsyncMock()
    dispenser.get = AsyncMock(return_value=peer)
    reply = AsyncMock(return_value=SimpleNamespace(id=80))

    with (
        patch("bots.vk.handlers.student.touch_heartbeat"),
        patch("bots.vk.bot.vk_bot.state_dispenser", dispenser),
        patch("bots.vk.handlers.student.add_student_reply", new=reply),
    ):
        await ticket_continue_select_handler(message)

    reply.assert_awaited_once_with(80, 12345, "вопрос")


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
