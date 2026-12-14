import logging

from core.vk_compat import patch_vkbottle_logging

patch_vkbottle_logging()

from vkbottle import BaseMiddleware, Bot, ErrorHandler
from vkbottle.bot import Message

from core.config import settings
from core.heartbeat import touch_heartbeat
from core.maintenance import (
    get_maintenance_info,
    is_maintenance_mode,
    is_maintenance_trigger,
)
from core.state_dispenser import RedisStateDispenser

from bots.vk.polling import RobustBotPolling
from bots.vk.common import (
    AdminTicketStates,
    ReportStates,
    TicketStates,
    _get_department_names,
    _main_keyboard_for,
    _main_reply_text,
    _operator_can_access,
)
from bots.vk.handlers.tech_admin import tech_admin_labeler
from bots.vk.handlers.admin import (
    admin_labeler,
    admin_panel,
    admin_status_handler,
    admin_tickets_handler,
    regular_menu_handler,
)
from bots.vk.handlers.events import (
    events_handler,
    events_labeler,
    register_event_handler,
)
from bots.vk.handlers.faq import (
    faq_handler,
    faq_labeler,
    faq_node_handler,
)
from bots.vk.handlers.pagination import pagination_labeler
from bots.vk.handlers.knowledge import (
    knowledge_base_handler,
    knowledge_handler,
    knowledge_labeler,
)
from bots.vk.handlers.reports import (
    report_by_date,
    report_by_date_input,
    report_by_date_start,
    report_by_period_handler,
    report_by_period_input,
    report_by_period_start,
    report_date_from_received,
    report_date_received,
    report_date_to_received,
    report_handler,
    reports_labeler,
)
from bots.vk.handlers.student import (
    anonymous_section_start,
    ask_anonymous_handler,
    cancel_handler,
    corporate_section,
    culture_section,
    housing_section,
    identity_choice_handler,
    information_section,
    my_tickets_handler,
    question_handler,
    question_section_start,
    start_handler,
    student_labeler,
    student_reply_handler,
    ticket_description_handler,
    ticket_details_handler,
    ticket_identity_choice_handler,
    ticket_reply_handler,
)

vk_bot = Bot(
    token=settings.VK_BOT_TOKEN,
    polling=RobustBotPolling(),
    # Ошибка #15: распределённый state dispenser. При WEB_WORKERS>1 и
    # VK_MODE=callback FSM-состояние студента хранится в Redis (TTL
    # BOT_STATE_TTL_SECONDS) и доступно любому воркеру Uvicorn, поэтому
    # диалог создания заявки не теряет шаги между последовательными
    # запросами, направленными на разные воркеры.
    state_dispenser=RedisStateDispenser(),
)

logger = logging.getLogger(__name__)

# Глобальный перехватчик ошибок: ни одна ошибка не должна уйти
# пользователю в виде traceback. ErrorHandler подключается ко всем
# view роутера (API vkbottle 4.11: см. exception_factory.error_handler).
_error_handler = ErrorHandler(redirect_arguments=True)


@_error_handler.register_undefined_error_handler
async def _handle_bot_error(error: Exception, *args, **kwargs):
    logger.exception("Необработанная ошибка в боте", exc_info=error)
    # Пользователю — безопасное сообщение с просьбой сфотографировать и отправить техадмину
    msg = kwargs.get("message") or kwargs.get("event")
    if msg is None and args:
        for arg in args:
            if hasattr(arg, "answer"):
                msg = arg
                break
    if msg is not None and hasattr(msg, "answer"):
        try:
            await msg.answer(
                "⚠️️ Произошла ошибка. Пожалуйста, сфотографируйте экран и отправьте техническому администратору."
            )
        except Exception:
            logger.exception("Не удалось отправить сообщение об ошибке пользователю")
    return None


for _view in vk_bot.on.views().values():
    _view.error_handler = _error_handler


class VKMaintenanceMiddleware(BaseMiddleware[Message]):
    """Перехват входящих сообщений VK при активном режиме технических работ."""

    async def pre(self) -> None:
        from core.bot_core import BotCore

        user_id = getattr(self.event, "from_id", None)
        if BotCore.is_tech_admin_vk_id(user_id):
            return  # Тех-админ имеет доступ даже во время техработ для управления сервером

        if await is_maintenance_mode():
            touch_heartbeat()
            # Отвечаем сообщением о техработах ТОЛЬКО на триггерные слова или нажатия кнопок
            payload = getattr(self.event, "payload", None)
            if is_maintenance_trigger(self.event.text, payload):
                info = await get_maintenance_info()
                bot_msg = info.get("bot_message") or (
                    "🛠 Ведутся технические работы\n\n"
                    "В данный момент проводятся плановые технические работы. "
                    "Приём и обработка обращений временно приостановлены.\n\n"
                    "Приносим извинения за временные неудобства. Пожалуйста, повторите попытку позже."
                )
                try:
                    await self.event.answer(bot_msg)
                except Exception:
                    logger.exception("Не удалось отправить сообщение о техработах в VK")
            self.stop("maintenance_mode_active")


vk_bot.labeler.message_view.register_middleware(VKMaintenanceMiddleware)

# Регистрация модульных обработчиков через BotLabeler
vk_bot.labeler.load(faq_labeler)
vk_bot.labeler.load(knowledge_labeler)
vk_bot.labeler.load(events_labeler)
vk_bot.labeler.load(student_labeler)
vk_bot.labeler.load(tech_admin_labeler)
vk_bot.labeler.load(admin_labeler)
vk_bot.labeler.load(reports_labeler)
# Пагинация списков подключается последней: кнопки «Ещё ➡️» / «⬅️ Назад»
# общего вида, они должны обрабатываться только если не сработал
# ни один из предметных хендлеров списков.
vk_bot.labeler.load(pagination_labeler)


@vk_bot.on.private_message()
async def fallback_handler(message: Message):
    """Отправляет приветствие на первое сообщение нового пользователя; остальные игнорирует."""
    touch_heartbeat()
    vk_id = getattr(message, "from_id", None)
    if not isinstance(vk_id, int) or vk_id <= 0:
        return

    from core.bot_core import BotCore

    user, is_new = await BotCore.get_or_create_user_with_status(vk_id=vk_id)
    if not is_new:
        # Обычный текст от зарегистрированного студента: предлагаем продолжить диалог
        # по его активной заявке, чтобы сообщение не потерялось.
        text = (getattr(message, "text", None) or "").strip()
        if text:
            from bots.vk.handlers.student import _prompt_continue_active_ticket

            await _prompt_continue_active_ticket(message, vk_id, text)
        return

    await BotCore.log_action(
        user,
        "first_message",
        "Первое сообщение пользователя — отправлено приветствие",
    )
    departments = await _get_department_names()
    keyboard = await _main_keyboard_for(vk_id)
    await message.answer(_main_reply_text(departments), keyboard=keyboard)


@vk_bot.on.raw_event("message_reply", dataclass=dict)
async def message_reply_raw_handler(event: dict):
    """Перехват ответов операторов из диалогов сообщества (LongPoll/Callback)."""
    touch_heartbeat()
    logger.info("Получено событие message_reply от VK: %r", event)
    from core.services.community_reply_service import handle_community_message_reply

    obj = event.get("object") or {}
    msg = obj.get("message") if isinstance(obj.get("message"), dict) else obj
    peer_id = msg.get("peer_id") or obj.get("peer_id")
    text = msg.get("text") or obj.get("text") or ""
    admin_author_id = msg.get("admin_author_id") or obj.get("admin_author_id")
    reply_message = msg.get("reply_message") or obj.get("reply_message")
    fwd_messages = msg.get("fwd_messages") or obj.get("fwd_messages")
    if peer_id and text:
        await handle_community_message_reply(
            peer_id=int(peer_id),
            text=str(text),
            admin_author_id=int(admin_author_id) if admin_author_id else None,
            reply_message=reply_message if isinstance(reply_message, dict) else None,
            fwd_messages=fwd_messages if isinstance(fwd_messages, list) else None,
        )


__all__ = [
    "AdminTicketStates",
    "ReportStates",
    "TicketStates",
    "VKMaintenanceMiddleware",
    "_get_department_names",
    "_handle_bot_error",
    "_main_keyboard_for",
    "_main_reply_text",
    "_operator_can_access",
    "admin_labeler",
    "admin_panel",
    "admin_status_handler",
    "admin_tickets_handler",
    "anonymous_section_start",
    "ask_anonymous_handler",
    "cancel_handler",
    "corporate_section",
    "culture_section",
    "events_handler",
    "events_labeler",
    "fallback_handler",
    "faq_handler",
    "faq_labeler",
    "faq_node_handler",
    "housing_section",
    "identity_choice_handler",
    "information_section",
    "knowledge_base_handler",
    "knowledge_handler",
    "knowledge_labeler",
    "my_tickets_handler",
    "question_handler",
    "question_section_start",
    "register_event_handler",
    "regular_menu_handler",
    "report_by_date",
    "report_by_date_input",
    "report_by_date_start",
    "report_by_period_handler",
    "report_by_period_input",
    "report_by_period_start",
    "report_date_from_received",
    "report_date_received",
    "report_date_to_received",
    "report_handler",
    "reports_labeler",
    "start_handler",
    "student_labeler",
    "student_reply_handler",
    "ticket_description_handler",
    "ticket_details_handler",
    "ticket_identity_choice_handler",
    "ticket_reply_handler",
    "vk_bot",
]
