"""сам бот с ключами. запускать python bot.py, перед этим не забыть .env"""
from __future__ import annotations

import html
import logging
import time

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Update,
)
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    PreCheckoutQueryHandler,
    MessageHandler,
    filters,
)

import config
from db import Database, KeyRecord
from xui_client import XUIClient, XUIError

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO
)
logger = logging.getLogger("bot")

db = Database(config.DB_PATH)
xui = XUIClient(
    base_url=config.XUI_BASE_URL,
    web_base_path=config.XUI_WEB_BASE_PATH,
    username=config.XUI_USERNAME,
    password=config.XUI_PASSWORD,
)

HAPP_INSTRUCTIONS = (
    "*Как активировать ключ в Happ*\n\n"
    "1. Установи приложение Happ, если ещё не установлено:\n"
    "   • Android / iOS — через официальный сайт happ.su или магазин приложений "
    "(в App Store нужно сменить регион с России на тот, где Happ не удалён. Если не знаешь, какой выбрать — поставь Казахстан)\n"
    "   • Windows / macOS / Linux — с сайта happ.su\n\n"
    "2. Скопируй свою ссылку-ключ (она начинается с `vless://`).\n\n"
    "3. Открой Happ и нажми «+» в правом верхнем углу главного экрана.\n\n"
    "4. Выбери «Добавить из буфера обмена» (или «Импорт из буфера») — ключ подставится автоматически.\n"
    "Если такого пункта нет — выбери «Добавить по URL» и вставь ссылку вручную.\n\n"
    "5. Нажми на большую кнопку подключения в центре экрана — готово, VPN включён.\n\n"
    "Если при первом запуске система спросит разрешение на VPN-соединение — подтверди его.\n\n"
    "Ссылка-ключ универсальна (стандартный формат vless://) и подходит для любого совместимого клиента "
    "— например, NekoBox, v2rayNG, Streisand. Принцип обычно тот же: добавить ключ через импорт из буфера обмена или по URL.\n\n" \
    "Я не разрабатываю и не проверяю сторонние клиенты — какое приложение использовать и насколько ему доверять, решаешь ты сам."
)


MAIN_MENU_TEXT = (
    "Привет! Это бот для получения VPN- доступа.\n\n"
    "🎁 Пробный ключ — бесплатно, один раз.\n"
    "💳 Доступ на выбор из нескольких тарифов — все деньги идут на поддержку проекта. "
    "Повторная оплата продлевает твой текущий ключ, новый создавать не нужно.\n\n"
    "Важно: работа с белыми списками еще не реализована.\n\n"
    "Выбери, что нужно:"
)

ADMIN_PANEL_TEXT = "Админ-панель. Выбери действие:"


def plan_by_id(plan_id: str) -> dict | None:
    for p in config.PLANS:
        if p["id"] == plan_id:
            return p
    return None


def fmt_time_left(expires_at: int) -> str:
    if expires_at == 0:
        return "бессрочно"
    left = expires_at - int(time.time())
    if left <= 0:
        return "истёк"
    days = left // 86400
    hours = (left % 86400) // 3600
    return f"{days} дн. {hours} ч."


# кнопки всякие

def main_menu_kb(
    trial_available: bool = True,
    delete_expired_available: bool = False,
) -> InlineKeyboardMarkup:
    rows = []
    if trial_available:
        rows.append([InlineKeyboardButton("🎁 Пробный ключ", callback_data="trial")])
    rows.append([InlineKeyboardButton("💳 Купить/продлить подписку", callback_data="buy")])
    rows.append([InlineKeyboardButton("🔑 Мои ключи", callback_data="mykeys")])
    if delete_expired_available:
        rows.append([InlineKeyboardButton("🗑️ Удалить истёкший ключ", callback_data="delete_expired")])
    rows.append([InlineKeyboardButton("📖 Как активировать ключ", callback_data="instructions")])
    contact_row = _contact_button()
    if contact_row:
        rows.append([contact_row])
    return InlineKeyboardMarkup(rows)


def admin_panel_kb() -> InlineKeyboardMarkup:
    """Домашний экран админа: только админ-функции, без пользовательского меню
    (триал/покупка/мои ключи админу не нужны)."""
    rows = [
        [InlineKeyboardButton("📊 Статистика", callback_data="admin_stats")],
        [InlineKeyboardButton("📋 Заявки", callback_data="admin_orders")],
        [InlineKeyboardButton("🪪 Пользователь /userkeys", callback_data="admin_userkeys")],
        [InlineKeyboardButton("⛔ Отозвать ключ /revoke", callback_data="admin_revoke")],
        [InlineKeyboardButton("➕ Продлить /addtime", callback_data="admin_addtime")],
    ]
    return InlineKeyboardMarkup(rows)


def back_only_kb(back_target: str = "back") -> InlineKeyboardMarkup:
    """Клавиатура для 'конечных' экранов (результат действия): только кнопка
    'Назад', без остальных пунктов меню — чтобы не было ощущения, что после
    нажатия ничего не изменилось."""
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Назад", callback_data=back_target)]])


def _contact_button() -> InlineKeyboardButton | None:
    if config.ADMIN_CONTACT_USERNAME:
        return InlineKeyboardButton(
            "🆘 Связаться с администратором", url=f"https://t.me/{config.ADMIN_CONTACT_USERNAME}"
        )
    return None


def home_text_for(tg_id: int) -> str:
    """Текст 'домашнего' экрана: у админа это сразу админ-панель, у обычного
    пользователя — приветственное меню."""
    return ADMIN_PANEL_TEXT if tg_id in config.ADMIN_IDS else MAIN_MENU_TEXT


async def menu_kb_for(tg_id: int) -> InlineKeyboardMarkup:
    """Клавиатура 'домашнего'/возвратного экрана. У админа — только
    админ-панель, пользовательские кнопки (триал, покупка и т.д.) ему не
    показываются вообще."""
    if tg_id in config.ADMIN_IDS:
        return admin_panel_kb()
    trial_available = not await db.has_used_trial(tg_id)
    delete_expired_available = bool(await db.get_expired_keys_for_user(tg_id))
    return main_menu_kb(trial_available, delete_expired_available)


async def show_admin_panel(query, context, tg_id: int):
    if tg_id not in config.ADMIN_IDS:
        await query.answer("Недостаточно прав", show_alert=True)
        return
    await query.edit_message_text(ADMIN_PANEL_TEXT, reply_markup=admin_panel_kb())


async def send_admin_panel_message(chat_id: int, tg_id: int, context: ContextTypes.DEFAULT_TYPE):
    if tg_id not in config.ADMIN_IDS:
        return
    await context.bot.send_message(chat_id, ADMIN_PANEL_TEXT, reply_markup=admin_panel_kb())


async def _cleanup_admin_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE) -> tuple[int | None, int | None]:
    if update.message:
        try:
            await context.bot.delete_message(
                chat_id=update.message.chat.id,
                message_id=update.message.message_id,
            )
        except Exception:
            pass

    prompt_chat_id = context.user_data.pop("admin_prompt_chat_id", None)
    prompt_message_id = context.user_data.pop("admin_prompt_message_id", None)
    return prompt_chat_id, prompt_message_id


async def _restore_main_menu_from_prompt(
    context: ContextTypes.DEFAULT_TYPE,
    tg_id: int,
    prompt_chat_id: int | None,
    prompt_message_id: int | None,
):
    if prompt_chat_id and prompt_message_id:
        try:
            await context.bot.edit_message_text(
                home_text_for(tg_id),
                chat_id=prompt_chat_id,
                message_id=prompt_message_id,
                reply_markup=await menu_kb_for(tg_id),
            )
            return
        except Exception:
            pass
    if prompt_chat_id is not None:
        await send_main_menu(prompt_chat_id, tg_id, context)


async def show_delete_expired_menu(query, context, tg_id: int):
    keys = await db.get_expired_keys_for_user(tg_id)
    if not keys:
        await query.edit_message_text(
            "У тебя нет истёкших ключей.", reply_markup=await menu_kb_for(tg_id)
        )
        return

    rows = []
    lines = []
    for k in keys:
        lines.append(
            f"#{k.id} {k.plan_id} | email={k.email} | истёк {fmt_time_left(k.expires_at)}"
        )
        rows.append(
            [
                InlineKeyboardButton(
                    f"Удалить #{k.id}", callback_data=f"delete_expired:{k.id}"
                )
            ]
        )
    rows.append([InlineKeyboardButton("⬅️ Назад", callback_data="back")])

    await query.edit_message_text(
        "Истёкшие ключи:\n" + "\n".join(lines), reply_markup=InlineKeyboardMarkup(rows)
    )


async def handle_delete_expired_key(query, context, tg_id: int, key_id: int):
    key = await db.get_key_by_id(key_id)
    if not key or key.tg_id != tg_id:
        await query.edit_message_text(
            "Ключ не найден или он не принадлежит тебе.", reply_markup=await menu_kb_for(tg_id)
        )
        return

    expired = key.expires_at != 0 and key.expires_at <= int(time.time())
    if not expired:
        await query.edit_message_text(
            "Этот ключ ещё не истёк.", reply_markup=await menu_kb_for(tg_id)
        )
        return

    if key.active:
        try:
            await xui.delete_client(key.inbound_id, key.client_uuid)
        except XUIError:
            logger.warning(
                f"Не удалось удалить клиента {key.email} из панели при ручном удалении истёкшего ключа"
            )
    await db.deactivate_key(key.id)
    await query.edit_message_text(
        home_text_for(tg_id),
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=await menu_kb_for(tg_id),
    )


async def _ask_admin_input(query, context, prompt: str, action: str):
    if query.from_user.id not in config.ADMIN_IDS:
        await query.answer("Недостаточно прав", show_alert=True)
        return
    context.user_data["admin_pending"] = action
    context.user_data["admin_prompt_chat_id"] = query.message.chat.id
    context.user_data["admin_prompt_message_id"] = query.message.message_id
    await query.edit_message_text(prompt, reply_markup=back_only_kb("admin_panel"))


async def _cleanup_admin_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message:
        try:
            await context.bot.delete_message(
                chat_id=update.message.chat.id,
                message_id=update.message.message_id,
            )
        except Exception:
            pass

    prompt_chat_id = context.user_data.pop("admin_prompt_chat_id", None)
    prompt_message_id = context.user_data.pop("admin_prompt_message_id", None)
    if prompt_chat_id and prompt_message_id:
        try:
            await context.bot.delete_message(
                chat_id=prompt_chat_id,
                message_id=prompt_message_id,
            )
        except Exception:
            pass


async def admin_pending_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in config.ADMIN_IDS:
        return

    pending = context.user_data.get("admin_pending")
    if not pending:
        return

    text = update.message.text.strip()
    context.user_data.pop("admin_pending", None)

    if pending == "userkeys":
        try:
            target_tg_id = int(text)
        except ValueError:
            await update.message.reply_text(
                "Неверный ID. Отправь числовой Telegram ID пользователя.",
                reply_markup=back_only_kb("admin_panel"),
            )
            return

        keys = await db.get_user_keys(target_tg_id)
        if not keys:
            await update.message.reply_text(
                "У пользователя нет ключей.", reply_markup=back_only_kb("admin_panel")
            )
            return

        lines = []
        for k in keys:
            status = "🟢 активен" if k.active and (k.expires_at == 0 or k.expires_at > time.time()) else "🔴 неактивен"
            lines.append(
                f"#{k.id} {status} | {k.plan_id} | до: {fmt_time_left(k.expires_at)} | {k.email}"
            )
        await update.message.reply_text(
            "\n".join(lines), reply_markup=back_only_kb("admin_panel")
        )
        return

    if pending == "revoke":
        try:
            key_id = int(text)
        except ValueError:
            await update.message.reply_text(
                "Неверный ID. Отправь числовой ID ключа.",
                reply_markup=back_only_kb("admin_panel"),
            )
            return

        key = await db.get_key_by_id(key_id)
        if not key:
            await update.message.reply_text(
                "Ключ с таким ID не найден.", reply_markup=back_only_kb("admin_panel")
            )
            return

        try:
            await xui.delete_client(key.inbound_id, key.client_uuid)
        except XUIError:
            logger.warning(
                f"Не удалось удалить клиента {key.email} из панели (возможно, уже удалён)"
            )
        await db.deactivate_key(key_id)
        prompt_chat_id, prompt_message_id = await _cleanup_admin_prompt(update, context)
        await _restore_main_menu_from_prompt(context, user_id, prompt_chat_id, prompt_message_id)
        await push_to_user(
            context,
            key.tg_id,
            "Твой ключ был отозван администратором.",
            reply_markup=await menu_kb_for(key.tg_id),
        )
        return

    if pending == "addtime":
        parts = text.split()
        if len(parts) != 2:
            await update.message.reply_text(
                "Отправь ID ключа или email ключа и количество дней через пробел, например: 123 7",
                reply_markup=back_only_kb("admin_panel"),
            )
            return

        identifier = parts[0]
        try:
            days = int(parts[1])
        except ValueError:
            await update.message.reply_text(
                "Неверный формат. Вторым параметром должно быть число дней, например: 123 7",
                reply_markup=back_only_kb("admin_panel"),
            )
            return

        key = None
        try:
            key_id = int(identifier)
            key = await db.get_key_by_id(key_id)
        except ValueError:
            key = await db.get_active_key_by_email(identifier)

        if not key or not key.active:
            await update.message.reply_text(
                "Активный ключ с таким ID или email не найден.",
                reply_markup=back_only_kb("admin_panel"),
            )
            return

        now = int(time.time())
        if key.expires_at == 0:
            new_expiry = 0
        else:
            base = key.expires_at if key.expires_at > now else now
            new_expiry = base + days * 86400

        if new_expiry != 0:
            await xui.update_client(
                inbound_id=key.inbound_id,
                client_uuid=key.client_uuid,
                email=key.email,
                expires_at_ts=new_expiry,
            )
        await db.extend_key(key.id, expires_at=new_expiry)
        prompt_chat_id, prompt_message_id = await _cleanup_admin_prompt(update, context)
        await _restore_main_menu_from_prompt(context, user_id, prompt_chat_id, prompt_message_id)

        await push_to_user(
            context,
            key.tg_id,
            f"🎁 Администратор продлил твой ключ на {days} дн.",
            reply_markup=await menu_kb_for(key.tg_id),
        )
        return


# тут создаём или продлеваем ключ

async def _get_inbound(context: ContextTypes.DEFAULT_TYPE) -> dict:
    inbound = context.bot_data.get("inbound")
    if inbound is None:
        inbound = await xui.get_inbound(config.XUI_INBOUND_ID)
        context.bot_data["inbound"] = inbound
    return inbound


async def issue_new_key(
    context: ContextTypes.DEFAULT_TYPE,
    tg_id: int,
    plan_id: str,
    days: int,
    total_gb: int = 0,
) -> str:
    """Создаёт совершенно новый, независимый ключ."""
    existing_count = len(await db.get_user_keys(tg_id))
    email = str(tg_id) if existing_count == 0 else f"{tg_id}-{existing_count + 1}"
    client_uuid = await xui.add_client(
        inbound_id=config.XUI_INBOUND_ID,
        email=email,
        days=days,
        total_gb=total_gb,
    )
    inbound = await _get_inbound(context)
    link = xui.build_client_link(
        inbound=inbound,
        client_uuid=client_uuid,
        email=email,
        public_host=config.XUI_PUBLIC_HOST,
        public_port=config.XUI_PUBLIC_PORT,
    )
    expires_at = int(time.time() + days * 86400) if days > 0 else 0
    await db.add_key(
        tg_id=tg_id,
        email=email,
        client_uuid=client_uuid,
        inbound_id=config.XUI_INBOUND_ID,
        plan_id=plan_id,
        link=link,
        total_gb=total_gb,
        expires_at=expires_at,
    )
    return link


async def renew_key_by_id(context: ContextTypes.DEFAULT_TYPE, tg_id: int, key_id: int, plan_id: str, days: int) -> str:
    """Продлевает конкретный существующий ключ (тот же uuid/ссылка)."""
    key = await db.get_key_by_id(key_id)
    if not key or key.tg_id != tg_id or not key.active:
        raise XUIError("Ключ для продления не найден или больше не активен")

    now = int(time.time())
    base = now if (key.expires_at == 0 or key.expires_at <= now) else key.expires_at
    new_expiry = base + days * 86400 if days > 0 else 0

    await xui.update_client(
        inbound_id=key.inbound_id,
        client_uuid=key.client_uuid,
        email=key.email,
        expires_at_ts=new_expiry,
    )
    await db.renew_key(key.id, plan_id=plan_id, total_gb=0, expires_at=new_expiry)
    return key.link


# хендлеры пошли

async def push_to_user(
    context: ContextTypes.DEFAULT_TYPE,
    tg_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = None,
    force_new: bool = False,
) -> None:
    """шлём сообщение, но сначала пробуем переделать старое чтоб не спамить.
    если не вышло то кидаем новое и запоминаем его.
    force_new нужен для /start и похожих мест: старое удаляем, новое точно шлём"""
    old_panel = await db.get_panel_message(tg_id)
    panel = None if force_new else old_panel
    if panel:
        chat_id, message_id = panel
        try:
            await context.bot.edit_message_text(
                text,
                chat_id=chat_id,
                message_id=message_id,
                reply_markup=reply_markup,
                parse_mode=parse_mode,
            )
            return
        except BadRequest as e:
            if "not modified" in str(e).lower():
                return  # там уже тот же текст, забиваем
            # значит не редактируется, ниже просто отправим новое
        except Exception:
            pass

    if force_new and old_panel:
        old_chat_id, old_message_id = old_panel
        try:
            await context.bot.delete_message(chat_id=old_chat_id, message_id=old_message_id)
        except Exception:
            pass  # уже удалили или слишком старое, не страшно

    try:
        msg = await context.bot.send_message(
            tg_id, text, reply_markup=reply_markup, parse_mode=parse_mode
        )
        await db.set_panel_message(tg_id, tg_id, msg.message_id)
    except Exception:
        logger.exception(f"Не удалось отправить сообщение пользователю {tg_id}")


async def send_main_menu(
    chat_id: int, tg_id: int, context: ContextTypes.DEFAULT_TYPE, force_new: bool = False
):
    await push_to_user(
        context, tg_id, home_text_for(tg_id), reply_markup=await menu_kb_for(tg_id), force_new=force_new
    )


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    await db.ensure_user(user.id, user.username)
    await send_main_menu(update.message.chat.id, user.id, context, force_new=True)
    try:
        await update.message.delete()
    except Exception:
        pass  # прав на удаление может не быть, оставляем как есть


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    tg_id = query.from_user.id
    # это теперь главное сообщение юзера, дальше будем его редактировать
    # вместо того чтоб спамить новыми
    await db.set_panel_message(tg_id, query.message.chat.id, query.message.message_id)

    if data == "trial":
        await show_trial_confirm(query, context, tg_id)
    elif data == "trial_confirm":
        await handle_trial(query, context, tg_id)
    elif data == "buy":
        await show_buy_menu(query, context, tg_id)
    elif data == "buy_new":
        await show_plans(query, context, mode="new")
    elif data == "buy_renew":
        await show_renew_key_picker(query, context, tg_id)
    elif data.startswith("renew_pick:"):
        key_id = int(data.split(":", 1)[1])
        await show_plans(query, context, mode="renew", key_id=key_id)
    elif data.startswith("buy_plan:"):
        # buy_plan:new:план или buy_plan:id_ключа:план
        _, marker, plan_id = data.split(":")
        target_key_id = None if marker == "new" else int(marker)
        await handle_buy_plan(query, context, tg_id, plan_id=plan_id, target_key_id=target_key_id)
    elif data.startswith("back_to_plans:"):
        # назад к планам, marker это new или id ключа
        marker = data.split(":", 1)[1]
        if marker == "new":
            await show_plans(query, context, mode="new")
        else:
            await show_plans(query, context, mode="renew", key_id=int(marker))
    elif data.startswith("cancel_order_back:"):
        # при возврате ещё отменяем висящую ручную оплату
        _, order_id_str, marker = data.split(":")
        order = await db.get_order(int(order_id_str))
        if order and order[3] == "pending":
            await db.set_order_status(int(order_id_str), "cancelled")
        if marker == "new":
            await show_plans(query, context, mode="new")
        else:
            await show_plans(query, context, mode="renew", key_id=int(marker))
    elif data == "mykeys":
        await show_my_keys(query, context, tg_id)
    elif data == "delete_expired":
        await show_delete_expired_menu(query, context, tg_id)
    elif data.startswith("delete_expired:"):
        await handle_delete_expired_key(query, context, tg_id, int(data.split(":", 1)[1]))
    elif data == "instructions":
        await query.edit_message_text(
            HAPP_INSTRUCTIONS, parse_mode=ParseMode.MARKDOWN, reply_markup=back_only_kb()
        )
    elif data == "admin_panel":
        await show_admin_panel(query, context, tg_id)
    elif data == "admin_stats":
        if tg_id not in config.ADMIN_IDS:
            await query.answer("Недостаточно прав", show_alert=True)
            return
        await query.edit_message_text(
            await build_admin_stats_text(),
            parse_mode=ParseMode.HTML,
            reply_markup=back_only_kb("admin_panel"),
        )
    elif data == "admin_orders":
        if tg_id not in config.ADMIN_IDS:
            await query.answer("Недостаточно прав", show_alert=True)
            return
        pending = await db.get_pending_orders()
        if not pending:
            await query.edit_message_text(
                "Пока нет ожидающих подтверждения заявок.",
                reply_markup=back_only_kb("admin_panel"),
            )
            return

        rows = []
        for order_id, user_id, plan_id, target_key_id in pending:
            plan = plan_by_id(plan_id)
            plan_title = plan["title"] if plan else plan_id
            target = "новый ключ" if target_key_id is None else f"продлить #{target_key_id}"
            rows.append(
                [
                    InlineKeyboardButton(
                        f"✅ #{order_id} {user_id} {plan_title} ({target})",
                        callback_data=f"confirm_order:{order_id}",
                    ),
                    InlineKeyboardButton(
                        f"❌",
                        callback_data=f"reject_order:{order_id}",
                    ),
                ]
            )
        rows.append([InlineKeyboardButton("⬅️ Назад", callback_data="admin_panel")])
        await query.edit_message_text(
            "Ожидающие заявки: нажми ✅ чтобы подтвердить или ❌ чтобы отклонить.",
            reply_markup=InlineKeyboardMarkup(rows),
        )
    elif data == "admin_userkeys":
        await _ask_admin_input(
            query,
            context,
            "Отправь tg_id пользователя, чтобы показать все его ключи.",
            "userkeys",
        )
    elif data == "admin_revoke":
        await _ask_admin_input(
            query,
            context,
            "Отправь ID ключа, который нужно отозвать.",
            "revoke",
        )
    elif data == "admin_addtime":
        await _ask_admin_input(
            query,
            context,
            "Отправь ID ключа или email ключа и количество дней через пробел, например: 123 7 или user@example.com 7",
            "addtime",
        )
    elif data == "back":
        await query.edit_message_text(home_text_for(tg_id), reply_markup=await menu_kb_for(tg_id))
    elif data.startswith("paid_ask:"):
        # paid_ask:заказ:куда_назад
        _, order_id_str, back_marker = data.split(":")
        await handle_paid_ask(query, context, int(order_id_str), back_marker)
    elif data.startswith("paid_back:"):
        # юзер сказал что не оплатил, заказ не убиваем, просто назад
        _, order_id_str, back_marker = data.split(":")
        order_id = int(order_id_str)
        order = await db.get_order(order_id)
        if not order or order[3] != "pending":
            await query.edit_message_text("Заявка не найдена или уже обработана.", reply_markup=back_only_kb())
            return
        plan = plan_by_id(order[2])
        if not plan:
            await query.edit_message_text("Тариф не найден.", reply_markup=back_only_kb())
            return
        await show_order_payment_screen(query, context, order_id, plan, back_marker)
    elif data.startswith("paid:"):
        await handle_user_says_paid(query, context, int(data.split(":", 1)[1]))
    elif data.startswith("confirm_order:"):
        await handle_admin_confirm(query, context, int(data.split(":", 1)[1]))
    elif data.startswith("reject_order:"):
        await handle_admin_reject(query, context, int(data.split(":", 1)[1]))


async def show_trial_confirm(query, context, tg_id: int):
    if await db.has_used_trial(tg_id):
        await query.edit_message_text(
            "Пробный период уже был использован. Можешь оформить платную подписку.",
            reply_markup=back_only_kb(),
        )
        return

    gb_text = f"{config.TRIAL_GB} ГБ" if config.TRIAL_GB > 0 else "безлимит"
    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("✅ Да, активировать", callback_data="trial_confirm")],
            [InlineKeyboardButton("⬅️ Назад", callback_data="back")],
        ]
    )
    await query.edit_message_text(
        f"Пробный ключ на {config.TRIAL_DAYS} дн. ({gb_text}) даётся только один раз.\n\n"
        "Точно активировать сейчас?",
        reply_markup=kb,
    )


async def handle_trial(query, context, tg_id: int):
    if await db.has_used_trial(tg_id):
        await query.edit_message_text(
            "Пробный период уже был использован. Можешь оформить платную подписку.",
            reply_markup=back_only_kb(),
        )
        return

    await query.edit_message_text("Создаю пробный ключ, подожди пару секунд…", reply_markup=None)
    try:
        link = await issue_new_key(
            context,
            tg_id,
            plan_id="trial",
            days=config.TRIAL_DAYS,
            total_gb=config.TRIAL_GB,
        )
        await db.mark_trial_used(tg_id)
        gb_text = f"{config.TRIAL_GB} ГБ" if config.TRIAL_GB > 0 else "безлимит"
        await query.edit_message_text(
            f"✅ Пробный ключ на {config.TRIAL_DAYS} дн. ({gb_text}):\n\n"
            f"`{link}`\n\n"
            "Скопируй ссылку в клиент (Happ, v2rayNG, NekoBox и т.д.) — жми «Как активировать ключ», "
            "если нужна пошаговая инструкция.",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=back_only_kb(),
        )
    except XUIError as e:
        logger.exception("Ошибка при выдаче триала")
        await query.edit_message_text(f"Не получилось создать ключ: {e}", reply_markup=back_only_kb())


async def show_buy_menu(query, context, tg_id: int):
    active_keys = await db.get_active_keys_for_user(tg_id)
    rows = [[InlineKeyboardButton("🆕 Новый ключ", callback_data="buy_new")]]
    if active_keys:
        rows.append([InlineKeyboardButton("🔄 Продлить существующий ключ", callback_data="buy_renew")])
    rows.append([InlineKeyboardButton("⬅️ Назад", callback_data="back")])
    await query.edit_message_text(
        "Новый ключ — отдельный, независимый от остальных.\n"
        "Продлить — добавит срок к уже существующему ключу (та же ссылка).\n\n"
        "Что нужно?",
        reply_markup=InlineKeyboardMarkup(rows),
    )


async def show_renew_key_picker(query, context, tg_id: int):
    keys = await db.get_active_keys_for_user(tg_id)
    if not keys:
        await query.edit_message_text(
            "У тебя нет активных ключей для продления.", reply_markup=await menu_kb_for(tg_id)
        )
        return
    if len(keys) == 1:
        await show_plans(query, context, mode="renew", key_id=keys[0].id)
        return
    rows = []
    for k in keys:
        rows.append(
            [InlineKeyboardButton(
                f"#{k.id} · осталось {fmt_time_left(k.expires_at)}",
                callback_data=f"renew_pick:{k.id}",
            )]
        )
    rows.append([InlineKeyboardButton("⬅️ Назад", callback_data="buy")])
    await query.edit_message_text(
        "У тебя несколько активных ключей — какой продлить?", reply_markup=InlineKeyboardMarkup(rows)
    )


async def show_plans(query, context, mode: str, key_id: int | None = None):
    rows = []
    for p in config.PLANS:
        price_str = f"{p['price'] / 100:.0f} {config.CURRENCY}"
        cb = f"buy_plan:new:{p['id']}" if mode == "new" else f"buy_plan:{key_id}:{p['id']}"
        rows.append([InlineKeyboardButton(f"{p['title']} — {price_str}", callback_data=cb)])
    rows.append([InlineKeyboardButton("⬅️ Назад", callback_data="buy")])
    text = (
        "Выбери тариф для нового ключа:"
        if mode == "new"
        else "Выбери тариф продления:")
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(rows))


async def handle_buy_plan(query, context, tg_id: int, plan_id: str, target_key_id: int | None):
    plan = plan_by_id(plan_id)
    if not plan:
        await query.edit_message_text("Тариф не найден.", reply_markup=back_only_kb())
        return

    if target_key_id is not None:
        key = await db.get_key_by_id(target_key_id)
        if not key or key.tg_id != tg_id or not key.active:
            await query.edit_message_text(
                "Этот ключ больше не доступен для продления.", reply_markup=back_only_kb()
            )
            return

    key_marker = target_key_id if target_key_id is not None else 0

    if config.PROVIDER_TOKEN:
        await context.bot.send_invoice(
            chat_id=tg_id,
            title=plan["title"],
            description=f"VPN-подписка на {plan['days']} дн.",
            payload=f"plan:{plan_id}:{key_marker}",
            provider_token=config.PROVIDER_TOKEN,
            currency=config.CURRENCY,
            prices=[LabeledPrice(plan["title"], plan["price"])],
        )
    else:
        order_id = await db.create_order(tg_id, plan_id, target_key_id=target_key_id)
        back_marker = "new" if target_key_id is None else str(target_key_id)
        await show_order_payment_screen(query, context, order_id, plan, back_marker)


async def show_order_payment_screen(query, context, order_id: int, plan: dict, back_marker: str):
    """Экран с реквизитами оплаты и кнопкой 'Я оплатил(а)' — используется как
    при создании заявки, так и при возврате с экрана уточняющего вопроса."""
    price_str = f"{plan['price'] / 100:.0f} {config.CURRENCY}"
    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("✅ Я оплатил(а)", callback_data=f"paid_ask:{order_id}:{back_marker}")],
            [InlineKeyboardButton("⬅️ Назад", callback_data=f"cancel_order_back:{order_id}:{back_marker}")],
        ]
    )
    await query.edit_message_text(
        f"Тариф: {plan['title']} — {price_str}\n\n"
        "Переведи оплату по реквизитам: [СЮДА НУЖНО ВПИСАТЬ РЕКВИЗИТЫ ДЛЯ ОПЛАТЫ]. "
        "и нажми кнопку ниже — заявка уйдёт на подтверждение.",
        reply_markup=kb,
    )


async def handle_paid_ask(query, context, order_id: int, back_marker: str):
    """Уточняющий вопрос перед отправкой заявки админу — страхует от случайного
    нажатия или невнимательного тыканья по кнопкам."""
    order = await db.get_order(order_id)
    if not order or order[3] != "pending":
        await query.edit_message_text("Заявка не найдена или уже обработана.", reply_markup=back_only_kb())
        return

    plan = plan_by_id(order[2])
    plan_title = plan["title"] if plan else order[2]
    price_str = f" ({plan['price'] / 100:.0f} {config.CURRENCY})" if plan else ""
    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("✅ Да, оплата отправлена", callback_data=f"paid:{order_id}")],
            [InlineKeyboardButton("↩️ Нет, я ещё не оплатил(а)", callback_data=f"paid_back:{order_id}:{back_marker}")],
        ]
    )
    await query.edit_message_text(
        f"Подтверди: ты точно перевёл(а) оплату за «{plan_title}»{price_str} "
        "и хочешь отправить заявку администратору на проверку?",
        reply_markup=kb,
    )


async def handle_user_says_paid(query, context, order_id: int):
    order = await db.get_order(order_id)
    if not order or order[3] != "pending":
        await query.edit_message_text("Заявка не найдена или уже обработана.", reply_markup=back_only_kb())
        return

    await query.edit_message_text(
        "Заявка отправлена администратору на проверку. Ожидай подтверждения.",
        reply_markup=back_only_kb(),
    )

    _, tg_id, plan_id, _, _ = order
    plan = plan_by_id(plan_id)
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Подтвердить", callback_data=f"confirm_order:{order_id}"),
                InlineKeyboardButton("❌ Отклонить", callback_data=f"reject_order:{order_id}"),
            ]
        ]
    )
    text = (
        f"Новая заявка #{order_id}\n"
        f"Пользователь: {tg_id}\n"
        f"Тариф: {plan['title'] if plan else plan_id}"
    )
    for admin_id in config.ADMIN_IDS:
        try:
            await context.bot.send_message(admin_id, text, reply_markup=kb)
        except Exception:
            logger.exception(f"Не удалось отправить заявку админу {admin_id}")


async def handle_admin_confirm(query, context, order_id: int):
    if query.from_user.id not in config.ADMIN_IDS:
        await query.answer("Недостаточно прав", show_alert=True)
        return

    order = await db.get_order(order_id)
    if not order or order[3] != "pending":
        await query.edit_message_text("Заявка уже обработана.")
        return

    _, tg_id, plan_id, _, target_key_id = order
    plan = plan_by_id(plan_id)
    await db.set_order_status(order_id, "paid")

    try:
        if target_key_id is not None:
            link = await renew_key_by_id(context, tg_id, target_key_id, plan_id, plan["days"])
            verb = "продлена"
        else:
            link = await issue_new_key(context, tg_id, plan_id, plan["days"])
            verb = "оформлена"
        await push_to_user(
            context,
            tg_id,
            f"✅ Оплата подтверждена! Подписка {verb} ({plan['title']}). Твой ключ:\n\n`{link}`",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=await menu_kb_for(tg_id),
        )
        await query.edit_message_text(
            f"Заявка #{order_id} подтверждена, ключ {'продлён' if target_key_id is not None else 'выдан'}."
        )
    except XUIError as e:
        await query.edit_message_text(f"Заявка подтверждена, но при создании ключа ошибка: {e}")


async def handle_admin_reject(query, context, order_id: int):
    if query.from_user.id not in config.ADMIN_IDS:
        await query.answer("Недостаточно прав", show_alert=True)
        return
    order = await db.get_order(order_id)
    if not order or order[3] != "pending":
        await query.edit_message_text("Заявка уже обработана.")
        return
    _, tg_id, _, _, _ = order
    await db.set_order_status(order_id, "cancelled")
    await query.edit_message_text(f"Заявка #{order_id} отклонена.")
    await push_to_user(
        context,
        tg_id,
        "Оплата не подтверждена администратором. Свяжись с поддержкой.",
        reply_markup=await menu_kb_for(tg_id),
    )


async def show_my_keys(query, context, tg_id: int):
    keys = await db.get_active_keys_for_user(tg_id)
    if not keys:
        await query.edit_message_text("У тебя пока нет ключей.", reply_markup=back_only_kb())
        return

    lines = []
    expired_exists = False
    for k in keys:
        is_active = k.active and (k.expires_at == 0 or k.expires_at > time.time())
        status = "🟢 активен" if is_active else "🔴 истёк"
        if not is_active:
            expired_exists = True
        lines.append(
            f"{status} | {k.plan_id} | осталось: {fmt_time_left(k.expires_at)}\n`{k.link}`"
        )
    text = "\n\n".join(lines)
    kb_rows = [[InlineKeyboardButton("⬅️ Назад", callback_data="back")]]
    if expired_exists:
        kb_rows.insert(0, [InlineKeyboardButton("🗑️ Удалить истёкший ключ", callback_data="delete_expired")])
    await query.edit_message_text(
        f"Твои ключи:\n\n{text}",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(kb_rows),
    )


# telegram payments

async def precheckout_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.pre_checkout_query
    await query.answer(ok=True)


async def successful_payment_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    payment = update.message.successful_payment
    payload = payment.invoice_payload  # plan:id:ключ, ноль тут значит новый
    _, plan_id, key_marker = payload.split(":", 2)
    target_key_id = int(key_marker) if key_marker != "0" else None
    plan = plan_by_id(plan_id)
    tg_id = update.effective_user.id

    if not plan:
        await update.message.reply_text("Тариф не найден, свяжись с поддержкой.")
        return

    try:
        if target_key_id is not None:
            link = await renew_key_by_id(context, tg_id, target_key_id, plan_id, plan["days"])
            verb = "продлена"
        else:
            link = await issue_new_key(context, tg_id, plan_id, plan["days"])
            verb = "оформлена"
        await push_to_user(
            context,
            tg_id,
            f"✅ Оплата получена! Подписка {verb} ({plan['title']}). Твой ключ:\n\n`{link}`",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=await menu_kb_for(tg_id),
        )
        for admin_id in config.ADMIN_IDS:
            if admin_id == tg_id:
                continue
            try:
                await context.bot.send_message(
                    admin_id,
                    f"📣 Пользователь {tg_id} оплатил тариф {plan['title']}."
                    f"\nКлюч: `{link}`",
                    parse_mode=ParseMode.MARKDOWN,
                )
            except Exception:
                logger.exception(f"Не удалось уведомить админа {admin_id} о платеже")
    except XUIError as e:
        await push_to_user(
            context,
            tg_id,
            f"Оплата прошла, но при создании ключа возникла ошибка: {e}",
            reply_markup=await menu_kb_for(tg_id),
        )


# команды админа

async def build_admin_stats_text() -> str:
    keys = await db.get_active_keys()
    if not keys:
        return "Активных ключей: 0"

    lines = [f"Активных ключей: {len(keys)}", ""]
    for k in keys:
        plan = plan_by_id(k.plan_id)
        plan_title = plan["title"] if plan else k.plan_id
        user_link = f"<a href=\"tg://user?id={k.tg_id}\">{k.tg_id}</a>"
        lines.append(
            f"#{k.id} {html.escape(plan_title)} | пользователь {user_link} | email={html.escape(k.email)}"
        )

    return "\n".join(lines)


async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in config.ADMIN_IDS:
        return
    await update.message.reply_text(
        await build_admin_stats_text(), parse_mode=ParseMode.HTML
    )


async def userkeys_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Показывает админу все ключи конкретного пользователя (для поиска key_id)."""
    if update.effective_user.id not in config.ADMIN_IDS:
        return
    if not context.args:
        await update.message.reply_text("Использование: /userkeys <tg_id>")
        return
    target_tg_id = int(context.args[0])
    keys = await db.get_user_keys(target_tg_id)
    if not keys:
        await update.message.reply_text("У пользователя нет ключей.")
        return
    lines = []
    for k in keys:
        status = "🟢 активен" if k.active and (k.expires_at == 0 or k.expires_at > time.time()) else "🔴 неактивен"
        lines.append(f"#{k.id} {status} | {k.plan_id} | до: {fmt_time_left(k.expires_at)} | {k.email}")
    await update.message.reply_text("\n".join(lines))


async def revoke_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Удаляет конкретный ключ по его id (см. /userkeys)."""
    if update.effective_user.id not in config.ADMIN_IDS:
        return
    if not context.args:
        await update.message.reply_text("Использование: /revoke <key_id>")
        return
    key_id = int(context.args[0])
    key = await db.get_key_by_id(key_id)
    if not key:
        await update.message.reply_text("Ключ с таким id не найден.")
        return
    try:
        await xui.delete_client(key.inbound_id, key.client_uuid)
    except XUIError:
        logger.warning(f"Не удалось удалить клиента {key.email} из панели (возможно, уже удалён)")
    await db.deactivate_key(key_id)
    await update.message.reply_text(f"Ключ #{key_id} ({key.email}) отозван.")
    await push_to_user(
        context,
        key.tg_id,
        "Твой ключ был отозван администратором.",
        reply_markup=await menu_kb_for(key.tg_id),
    )


async def addtime_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Добавляет пользователю дни вручную — например, в качестве компенсации
    за простой сервера. Продлевает существующий активный ключ, либо создаёт новый.

    Использование: /addtime <tg_id> <days>
    """
    if update.effective_user.id not in config.ADMIN_IDS:
        return
    if len(context.args) < 2:
        await update.message.reply_text("Использование: /addtime <tg_id> <дни>")
        return

    target_tg_id = int(context.args[0])
    days = int(context.args[1])

    existing = await db.get_active_key(target_tg_id)
    now = int(time.time())

    if existing:
        if existing.expires_at == 0:
            new_expiry = 0
        else:
            base = existing.expires_at if existing.expires_at > now else now
            new_expiry = base + days * 86400

        if new_expiry != 0:
            await xui.update_client(
                inbound_id=existing.inbound_id,
                client_uuid=existing.client_uuid,
                email=existing.email,
                expires_at_ts=new_expiry,
            )
        await db.extend_key(existing.id, expires_at=new_expiry)
        await update.message.reply_text(
            f"Пользователю {target_tg_id} продлён текущий ключ на {days} дн."
        )
    else:
        link = await issue_new_key(context, target_tg_id, plan_id="admin_bonus", days=days)
        await update.message.reply_text(
            f"У пользователя не было активного ключа — создан новый на {days} дн. Ссылка отправлена ему в чат."
        )
        await push_to_user(
            context,
            target_tg_id,
            f"🎁 Администратор начислил тебе VPN-доступ на {days} дн.:\n\n`{link}`",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=await menu_kb_for(target_tg_id),
        )
        return

    await push_to_user(
        context,
        target_tg_id,
        f"🎁 Администратор продлил твою подписку на {days} дн.",
        reply_markup=await menu_kb_for(target_tg_id),
    )


# фоновая проверка сроков и напоминалки

async def check_keys_job(context: ContextTypes.DEFAULT_TYPE):
    now = int(time.time())
    keys = await db.get_active_keys()
    reminder_window = config.REMINDER_HOURS_BEFORE * 3600

    for k in keys:
        if k.expires_at == 0:
            continue  # нулевой срок = вечный, пропускаем

        if k.expires_at < now:
            # всё, протух: удаляем и пишем юзеру
            try:
                await xui.delete_client(k.inbound_id, k.client_uuid)
            except XUIError:
                logger.warning(f"Не удалось удалить клиента {k.email} из панели (возможно, уже удалён)")
            await db.deactivate_key(k.id)
            await push_to_user(
                context,
                k.tg_id,
                f"⏰ Срок действия твоего ключа ({k.plan_id}) истёк, доступ отключён.\n"
                "Оформи новую подписку, если хочешь продолжить пользоваться VPN:",
                reply_markup=await menu_kb_for(k.tg_id),
            )
            continue

        if not k.reminder_sent and (k.expires_at - now) <= reminder_window:
            plan = plan_by_id(k.plan_id)
            rows = []
            if plan:
                rows.append(
                    [InlineKeyboardButton(
                        f"Продлить — {plan['title']}", callback_data=f"buy_plan:{k.id}:{k.plan_id}"
                    )]
                )
            rows.append([InlineKeyboardButton("💳 Все тарифы", callback_data="buy")])
            hours_left = max(1, (k.expires_at - now) // 3600)
            await push_to_user(
                context,
                k.tg_id,
                f"⏳ Твой ключ истекает примерно через {hours_left} ч. "
                "Оплати продление заранее, чтобы доступ не прервался — оплата продлит этот же ключ:",
                reply_markup=InlineKeyboardMarkup(rows),
            )
            await db.mark_reminder_sent(k.id)


async def post_init(application: Application):
    await db.connect()
    try:
        inbound = await xui.get_inbound(config.XUI_INBOUND_ID)
        application.bot_data["inbound"] = inbound
        logger.info("Инбаунд 3x-ui загружен")
    except Exception:
        logger.exception("Не удалось загрузить инбаунд при старте — попробуем позже, при первой выдаче ключа")


async def post_shutdown(application: Application):
    await db.close()
    await xui.close()


def main():
    if not config.BOT_TOKEN:
        raise SystemExit("BOT_TOKEN не задан. Заполни .env")

    app = (
        Application.builder()
        .token(config.BOT_TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.add_handler(CommandHandler("userkeys", userkeys_cmd))
    app.add_handler(CommandHandler("revoke", revoke_cmd))
    app.add_handler(CommandHandler("addtime", addtime_cmd))
    app.add_handler(CallbackQueryHandler(menu_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, admin_pending_text))
    app.add_handler(PreCheckoutQueryHandler(precheckout_callback))
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, successful_payment_callback))

    app.job_queue.run_repeating(check_keys_job, interval=config.EXPIRY_CHECK_INTERVAL, first=60)

    logger.info("Бот запущен")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
