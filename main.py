
from aiogram import Dispatcher, Bot
import asyncio
import logging
import traceback
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from config import admin_ids, bot_token, group_id
from user import (
    archive_expired_homeworks,
    complete_homework,
    create_homework,
    get_active_homeworks,
    get_archived_pending_homeworks,
    get_group_chat_id,
    get_homework_report,
    get_pending_users,
    get_private_homework_message_ids,
    get_monthly_homework_report,
    get_unreported_homework_months,
    get_student_nickname,
    initialize_db,
    mark_homework_done,
    register_user,
    clear_private_homework_message_ids,
    mark_monthly_report_sent,
    save_private_homework_message_ids,
    set_group_chat_id,
    set_user_status,
)

dp = Dispatcher()

bot = Bot(token=bot_token)

logging.basicConfig(level=logging.INFO)


async def delete_message_after(chat_id: int, message_id: int) -> None:
    await asyncio.sleep(10)
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        logging.debug("10 soniyalik guruh xabarini o'chirib bo'lmadi: %s/%s", chat_id, message_id)


async def send_group_message(
    chat_id: int,
    text: str,
    **kwargs: Any,
) -> Message:
    sent_message = await bot.send_message(chat_id=chat_id, text=text, **kwargs)
    asyncio.create_task(delete_message_after(chat_id, sent_message.message_id))
    return sent_message


async def reply_with_group_cleanup(message: Message, text: str) -> Message:
    if message.chat.type in {"group", "supergroup"}:
        return await send_group_message(message.chat.id, text)
    return await message.answer(text)


async def notify_admin(text: str) -> None:
    for telegram_id in set(admin_ids):
        try:
            await bot.send_message(chat_id=telegram_id, text=text[:4000])
        except Exception:
            logging.exception("Admin %s ga xabarnoma yuborilmadi", telegram_id)


def is_admin(telegram_id: int | None) -> bool:
    return telegram_id is not None and telegram_id in admin_ids


class GroupMessageCleanupMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[Message, dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: dict[str, Any],
    ) -> Any:
        if event.chat.type in {"group", "supergroup"}:
            text = event.text or event.caption or ""
            command = text.split(maxsplit=1)[0].split("@", maxsplit=1)[0] if text.startswith("/") else ""
            if command != "/hisobotguruh":
                asyncio.create_task(
                    delete_message_after(event.chat.id, event.message_id)
                )
        return await handler(event, data)


dp.message.outer_middleware(GroupMessageCleanupMiddleware())


def homework_group_id() -> int | None:
    stored_group_id = get_group_chat_id()
    if stored_group_id is not None:
        return stored_group_id
    try:
        return int(group_id)
    except (TypeError, ValueError):
        return None


def homework_keyboard(
    homework_id: int, include_admin_button: bool = False
) -> InlineKeyboardMarkup:
    rows = [[
        InlineKeyboardButton(
            text="✅ Uy ishini tugatish",
            callback_data=f"homework_done:{homework_id}",
        )
    ]]
    if include_admin_button:
        rows.append([
            InlineKeyboardButton(
                text="🔒 Vazifani yakunlash (admin)",
                callback_data=f"admin_done:{homework_id}",
            )
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def homework_report_keyboard(
    active_only: bool,
    homework_id: int | None = None,
    status: str | None = None,
    include_toggle: bool = False,
) -> InlineKeyboardMarkup | None:
    rows = []
    if homework_id is not None and status == "active":
        rows.append([
            InlineKeyboardButton(
                text="🔒 Vazifani yakunlash (admin)",
                callback_data=f"admin_done:{homework_id}",
            )
        ])
    if homework_id is None or include_toggle:
        rows.append([
            InlineKeyboardButton(
                text="📚 Barcha uy ishlari" if active_only else "🟢 Faqat aktiv vazifalar",
                callback_data=f"report_view:{'all' if active_only else 'active'}",
            )
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


async def send_active_homeworks(telegram_id: int) -> None:
    old_message_ids = get_private_homework_message_ids(telegram_id)
    clear_private_homework_message_ids(telegram_id)
    for message_id in old_message_ids:
        try:
            await bot.delete_message(chat_id=telegram_id, message_id=message_id)
        except Exception:
            logging.debug(
                "Old homework prompt delete failed for %s/%s",
                telegram_id,
                message_id,
            )

    active_homeworks = get_active_homeworks(telegram_id)
    is_archived = not active_homeworks
    tasks = active_homeworks or get_archived_pending_homeworks(telegram_id)
    if not tasks:
        return

    heading = (
        "📚 Faol uy vazifalaringiz:"
        if not is_archived
        else "📦 Faol vazifalar tugadi. Arxivdagi bajarilmagan vazifalar:"
    )
    footer = (
        "Tugatgan har bir vazifangiz yonidagi tugmani bosing."
        if not is_archived
        else "Arxivdagi vazifalarni ham kechikib bo'lsa belgilashingiz mumkin."
    )
    message_chunks: list[tuple[list[str], list[list[InlineKeyboardButton]]]] = []
    text_lines = [heading, ""]
    buttons: list[list[InlineKeyboardButton]] = []
    for homework_id, task in tasks:
        task_line = f"• #{homework_id}: {task}"
        prospective_length = len("\n".join(text_lines + [task_line, "\n" + footer]))
        if buttons and (len(buttons) >= 50 or prospective_length > 3500):
            message_chunks.append((text_lines, buttons))
            text_lines = [heading + " (davomi)", ""]
            buttons = []
        text_lines.append(task_line)
        buttons.append([
            InlineKeyboardButton(
                text=f"✅ Tugatdim #{homework_id}",
                callback_data=f"homework_done:{homework_id}",
            )
        ])
    message_chunks.append((text_lines, buttons))

    sent_message_ids = []
    for index, (chunk_lines, chunk_buttons) in enumerate(message_chunks):
        chunk_lines.append("\n" + footer)
        sent = await bot.send_message(
            chat_id=telegram_id,
            text="\n".join(chunk_lines),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=chunk_buttons),
        )
        sent_message_ids.append(sent.message_id)
    save_private_homework_message_ids(telegram_id, sent_message_ids)


async def homework_archive_worker() -> None:
    error_notified = False
    while True:
        try:
            archive_expired_homeworks()
            error_notified = False
        except Exception:
            logging.exception("24 soatlik vazifalarni arxivlashda xatolik")
            if not error_notified:
                await notify_admin(
                    "⚠️ Uy vazifalarini arxivlashda xatolik yuz berdi. "
                    "Bot ishlashda davom etadi; batafsil ma'lumot bot logida."
                )
                error_notified = True
        await asyncio.sleep(60)


def get_month_period(month_key: str) -> tuple[str, str]:
    year_text, month_text = month_key.split("-", maxsplit=1)
    year, month = int(year_text), int(month_text)
    if month == 12:
        next_year, next_month = year + 1, 1
    else:
        next_year, next_month = year, month + 1
    return (
        f"{year:04d}-{month:02d}-01 00:00:00",
        f"{next_year:04d}-{next_month:02d}-01 00:00:00",
    )


async def send_monthly_homework_report(
    month_key: str,
    mark_as_final: bool = True,
    destination: int | None = None,
) -> None:
    month_start, next_month_start = get_month_period(month_key)
    total_homeworks, students = get_monthly_homework_report(
        month_start,
        next_month_start,
    )
    month_date = datetime.strptime(month_key, "%Y-%m")
    month_names = (
        "yanvar", "fevral", "mart", "aprel", "may", "iyun",
        "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr",
    )
    month_name = f"{month_date.year}-yil {month_names[month_date.month - 1]}"
    on_time_total = sum(student[1] for student in students)
    late_total = sum(student[2] for student in students)
    unfinished_total = sum(student[3] for student in students)
    lines = [
        f"📊 {month_name} oyi uchun uy vazifalari hisoboti"
        + ("" if mark_as_final else " (hozirgacha)"),
        f"Oy davomida berilgan vazifalar: {total_homeworks}",
        f"Jami bajarishlar: vaqtida {on_time_total} | kechikib {late_total} | bajarilmagan {unfinished_total}",
        "",
        "O'quvchilar bo'yicha:",
    ]
    if not students:
        lines.append("Bu oyda vazifa biriktirilgan o'quvchilar yo'q.")
    else:
        for nickname, on_time, late, unfinished in students:
            lines.append(
                f"• {nickname}: vaqtida {on_time}, kechikib {late}, "
                f"bajarilmagan {unfinished}"
            )

    chunks: list[str] = []
    chunk = ""
    for line in lines:
        if chunk and len(chunk) + len(line) + 1 > 3800:
            chunks.append(chunk)
            chunk = ""
        chunk += ("\n" if chunk else "") + line
    if chunk:
        chunks.append(chunk)
    report_chat_ids = [destination] if destination is not None else list(dict.fromkeys(admin_ids))
    for chunk in chunks:
        sent_to_any_admin = False
        for report_chat_id in report_chat_ids:
            try:
                await bot.send_message(chat_id=report_chat_id, text=chunk)
                sent_to_any_admin = True
            except Exception:
                logging.exception(
                    "Oylik hisobot admin %s ga yuborilmadi",
                    report_chat_id,
                )
        if not sent_to_any_admin:
            raise RuntimeError("Oylik hisobot hech bir admin chatiga yuborilmadi")
    if mark_as_final:
        mark_monthly_report_sent(month_key)


async def monthly_homework_report_worker() -> None:
    error_notified = False
    while True:
        now = datetime.now(timezone.utc)
        current_month = now.strftime("%Y-%m")
        previous_month = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        try:
            for month_key in get_unreported_homework_months(
				current_month,
				previous_month,
			):
                await send_monthly_homework_report(month_key)
                logging.info("Oy yakuni hisoboti yuborildi: %s", month_key)
            error_notified = False
        except Exception:
            logging.exception("Oy yakuni hisobotini yuborishda xatolik")
            if not error_notified:
                await notify_admin(
                    "⚠️ Oylik uy vazifalari hisobotini yuborishda xatolik yuz berdi. "
                    "Bot keyinroq qayta urinadi."
                )
                error_notified = True
        await asyncio.sleep(300)


@dp.message(CommandStart())
async def startbot(message: Message):
    telegram_user = message.from_user
    if telegram_user is None:
        return

    full_name = " ".join(
        part for part in (telegram_user.first_name, telegram_user.last_name) if part
    )
    status, is_new = register_user(
        telegram_user.id, full_name, telegram_user.username
    )

    if is_new:
        username = f"@{telegram_user.username}" if telegram_user.username else "yo'q"
        notification = (
            "Yangi foydalanuvchi botga kirdi.\n"
            f"Ismi: {full_name}\n"
            f"Username: {username}\n"
            f"Telegram ID: {telegram_user.id}\n\n"
            f"Tasdiqlash va laqab berish: /approve {telegram_user.id} <laqab>\n"
            f"Rad etish: /reject {telegram_user.id}"
        )
        for telegram_id in set(admin_ids):
            try:
                await bot.send_message(chat_id=telegram_id, text=notification)
            except Exception:
                logging.exception(
                    "Yangi foydalanuvchi xabari admin %s ga yuborilmadi",
                    telegram_id,
                )

    if status == "approved":
        await reply_with_group_cleanup(message, "Salom! Siz ro'yxatdan o'tgansiz.")
        try:
            await send_active_homeworks(telegram_user.id)
        except Exception:
            logging.exception("Faol uy vazifalarini foydalanuvchiga yuborib bo'lmadi")
    elif status == "rejected":
        await reply_with_group_cleanup(message, "Kirish so'rovingiz rad etilgan.")
    else:
        await reply_with_group_cleanup(message, "So'rovingiz adminga yuborildi. Tasdiqlanishini kuting.")


def get_command_target_id(message: Message) -> int | None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2:
        return None
    try:
        return int(parts[1])
    except ValueError:
        return None


@dp.message(Command("approve"))
async def approve_user(message: Message):
    if not is_admin(message.from_user.id if message.from_user else None):
        await reply_with_group_cleanup(message, "Bu buyruq faqat admin uchun.")
        return

    parts = (message.text or "").split(maxsplit=2)
    if len(parts) != 3 or not parts[2].strip():
        await reply_with_group_cleanup(message,
            "Foydalanish: /approve <telegram_id> <laqab>\n"
            "Masalan: /approve 123456789 Ali"
        )
        return
    try:
        telegram_id = int(parts[1])
    except ValueError:
        await reply_with_group_cleanup(message, "Telegram ID raqam bo'lishi kerak.")
        return
    nickname = parts[2].strip()

    if not set_user_status(telegram_id, "approved", nickname):
        await reply_with_group_cleanup(message, "Bunday kutilayotgan so'rov topilmadi.")
        return

    try:
        await bot.send_message(
			telegram_id,
			f"So'rovingiz tasdiqlandi. Sizning laqabingiz: {nickname}.",
		)
        await send_active_homeworks(telegram_id)
    except Exception:
        logging.exception("Tasdiq yoki uy vazifasi xabarini yuborib bo'lmadi")
    await reply_with_group_cleanup(message, f"Foydalanuvchi {telegram_id} '{nickname}' laqabi bilan tasdiqlandi.")


@dp.message(Command("reject"))
async def reject_user(message: Message):
    if not is_admin(message.from_user.id if message.from_user else None):
        await reply_with_group_cleanup(message, "Bu buyruq faqat admin uchun.")
        return

    telegram_id = get_command_target_id(message)
    if telegram_id is None:
        await reply_with_group_cleanup(message, "Foydalanish: /reject <telegram_id>")
        return

    if not set_user_status(telegram_id, "rejected"):
        await reply_with_group_cleanup(message, "Bunday kutilayotgan so'rov topilmadi.")
        return

    try:
        await bot.send_message(telegram_id, "Kirish so'rovingiz rad etildi.")
    except Exception:
        logging.exception("Rad javobini foydalanuvchiga yuborib bo'lmadi")
    await reply_with_group_cleanup(message, f"Foydalanuvchi {telegram_id} rad etildi.")


@dp.message(Command("pending"))
async def list_pending_users(message: Message):
    if not is_admin(message.from_user.id if message.from_user else None):
        await reply_with_group_cleanup(message, "Bu buyruq faqat admin uchun.")
        return

    users = get_pending_users()
    if not users:
        await reply_with_group_cleanup(message, "Kutilayotgan so'rovlar yo'q.")
        return

    lines = ["Kutilayotgan foydalanuvchilar:"]
    for telegram_id, full_name, username in users:
        username_text = f"@{username}" if username else "username yo'q"
        lines.append(f"{full_name} — {username_text} — ID: {telegram_id}")
    await reply_with_group_cleanup(message, "\n".join(lines))


@dp.message(Command("setgroup"))
async def set_homework_group(message: Message):
    if not is_admin(message.from_user.id if message.from_user else None):
        await reply_with_group_cleanup(message, "Bu buyruq faqat admin uchun.")
        return
    if message.chat.type not in {"group", "supergroup"}:
        await reply_with_group_cleanup(message, "/setgroup buyrug'ini bot ishlaydigan guruh ichida yuboring.")
        return

    set_group_chat_id(message.chat.id)
    await send_group_message(
		message.chat.id,
		"Guruh ulandi. Uy vazifalari va hisobotlar shu guruhga yuboriladi.",
	)



@dp.message(Command("homework"))
async def create_homework_command(message: Message):
    if not is_admin(message.from_user.id if message.from_user else None):
        await reply_with_group_cleanup(message, "Bu buyruq faqat admin uchun.")
        return

    parts = (message.text or "").split()
    if len(parts) != 3:
        await reply_with_group_cleanup(message,
            "Foydalanish: /homework <boshlang'ich_bet> <oxirgi_bet>\n"
            "Masalan: /homework 1 10"
        )
        return
    try:
        start_page, end_page = int(parts[1]), int(parts[2])
    except ValueError:
        await reply_with_group_cleanup(message,
            "Bet raqamlarini butun son bilan kiriting. Masalan: /homework 1 10"
        )
        return
    if start_page < 1 or end_page < start_page:
        await reply_with_group_cleanup(message,
            "Betlar 1 dan boshlansin, oxirgi bet boshlang'ich betdan kam bo'lmasin."
        )
        return
    task = f"{start_page}-betdan {end_page}-betgacha"

    group_chat_id = homework_group_id()

    if group_chat_id is None:
        await reply_with_group_cleanup(message,
            "Avval bot ishlaydigan guruh ichida /setgroup buyrug'ini yuboring."
        )
        return

    homework_id, students = create_homework(task, start_page, end_page)

    text = (
        f"📚 Yangi uy vazifasi #{homework_id}\n\n"
        f"📖 O'qish: {task}.\n"
        "⏳ Faol muddati: 24 soat.\n\n"
        "Bajarib bo'lgach, «Uy ishini tugatish» tugmasini bosing."
    )

    try:
        await bot.send_message(
            chat_id=group_chat_id,
            text=text,
            reply_markup=homework_keyboard(homework_id, include_admin_button=True),
        )
    except Exception:
        logging.exception("Uy vazifasini guruhga yuborib bo'lmadi")
        await reply_with_group_cleanup(message,
            "Uy vazifasi yaratildi, ammo guruhga yuborilmadi. "
            "Bot guruhda adminligini tekshiring."
        )
        return
    for telegram_id in students:
        try:
            await send_active_homeworks(telegram_id)
        except Exception:
            logging.exception(
                "O'quvchi %s ga vazifalar ro'yxatini yuborib bo'lmadi",
                telegram_id,
            )

    await reply_with_group_cleanup(message,
        f"Mashq #{homework_id} yaratildi va guruhga yuborildi. "
        f"{len(students)} ta tasdiqlangan o'quvchiga guruh va shaxsiy chat orqali yuborildi."
    )



@dp.callback_query()
async def homework_completed(callback: CallbackQuery):
    data = callback.data or ""
    if data.startswith("admin_done:"):
        if not is_admin(callback.from_user.id):
            await callback.answer("Bu tugma faqat bot admini uchun.", show_alert=True)
            return
        try:
            homework_id = int(data.partition(":")[2])
        except ValueError:
            await callback.answer("Vazifa raqamida xatolik.", show_alert=True)
            return
        if not mark_homework_done(homework_id):
            await callback.answer("Vazifa aktiv emas yoki topilmadi.", show_alert=True)
            return
        await callback.answer("Vazifa yakunlandi va aktiv ro'yxatdan olindi.", show_alert=True)
        if callback.message is not None:
            try:
                await callback.message.edit_reply_markup(
                    reply_markup=None
                )
            except Exception:
                logging.exception("Admin tugmasi olib tashlanmadi")
        return
    if data.startswith("report_view:"):
        if callback.message is None:
            await callback.answer("Hisobot xabari topilmadi.", show_alert=True)
            return
        mode = data.partition(":")[2]
        if mode not in {"active", "all"}:
            await callback.answer("Hisobot turi noto'g'ri.", show_alert=True)
            return
        chat_id = callback.message.chat.id
        if callback.message.chat.type == "private" and not is_admin(callback.from_user.id):
            await callback.answer("Bu hisobot faqat admin uchun.", show_alert=True)
            return
        if callback.message.chat.type in {"group", "supergroup"} and chat_id != homework_group_id():
            await callback.answer("Bu guruh ulangan emas.", show_alert=True)
            return
        await callback.answer()
        await send_homework_report(
            chat_id,
            None,
            active_only=(mode == "active"),
        )
        return
    if not data.startswith("homework_done:"):
        return

    try:
        homework_id = int(data.partition(":")[2])
    except ValueError:
        await callback.answer("Uy vazifasi ma'lumotida xatolik.", show_alert=True)
        return

    result = complete_homework(homework_id, callback.from_user.id)
    responses = {
        "completed": "Uy vazifangiz bajarildi deb belgilandi.",
        "late": "Arxivlangan vazifa kechikib bajarildi deb belgilandi.",
        "already_completed": "Bu uy vazifasini avval bajarilgan deb belgilagansiz.",
        "not_approved": "Bu amal faqat tasdiqlangan o'quvchilar uchun.",
        "not_assigned": "Bu uy vazifasi sizga biriktirilmagan.",
    }
    await callback.answer(responses[result], show_alert=result != "completed")
    if result == "completed":
        nickname = get_student_nickname(callback.from_user.id) or "O'quvchi"
        group_chat_id = homework_group_id()
        if group_chat_id is not None:
            try:
                await bot.send_message(
                    chat_id=group_chat_id,
                    text=f"✅ {nickname} uy vazifasi #{homework_id}ni tugatdi.",
                )
            except Exception:
                logging.exception("Guruhga vazifa tugatilgani haqida xabar yuborilmadi")
    if result in {"completed", "late"}:
        if callback.message is not None and callback.message.chat.type == "private":
            try:
                await callback.message.delete()
            except Exception:
                logging.exception("Bajarilgan uy vazifasi xabarini shaxsiy chatdan o'chirib bo'lmadi")
        try:
            await send_active_homeworks(callback.from_user.id)
        except Exception:
            logging.exception("Uy vazifalari ro'yxatini yangilab bo'lmadi")


async def send_homework_report(
    destination: int,
    homework_id: int | None,
    active_only: bool = True,
) -> None:
    reports = get_homework_report(homework_id, active_only=active_only)
    if not reports:
        await bot.send_message(
            chat_id=destination,
            text=(
                "Hozir aktiv mashqlar yo'q." if homework_id is None and active_only
                else "Hali mashq berilmagan." if homework_id is None
                else f"#{homework_id} raqamli mashq topilmadi."
            ),
            reply_markup=homework_report_keyboard(active_only) if homework_id is None else None,
        )
        return

    for report_index, (current_id, task, status, students) in enumerate(reports):
        completed = [student for student in students if student[2] == "completed"]
        late = [student for student in students if student[2] == "late"]
        unfinished = [student for student in students if student[2] == "pending"]
        lines = [
            f"📚 Mashq #{current_id}: {task}",
            f"Holati: {'aktiv' if status == 'active' else 'admin yakunlagan' if status == 'done' else 'oldingi (24 soat tugagan)' }",
            f"Jami: {len(students)} | O'z vaqtida: {len(completed)} | Kechikib: {len(late)} | Tugatmagan: {len(unfinished)}",
            "",
            "✅ Tugatganlar:",
        ]
        lines.extend(f"• {nickname}" for nickname, _, _ in completed)
        if not completed:
            lines.append("• Hozircha hech kim tugatmagan.")
        lines.extend(["", "⌛ Kechikib tugatganlar:"])
        lines.extend(f"• {nickname}" for nickname, _, _ in late)
        if not late:
            lines.append("• Hozircha yo'q.")
        lines.extend(["", "⏳ Tugatmaganlar:"])
        lines.extend(f"• {nickname}" for nickname, _, _ in unfinished)
        if not unfinished:
            lines.append("• Barcha o'quvchilar tugatgan.")

        text = "\n".join(lines)
        chunks = []
        chunk = ""
        for line in text.splitlines():
            if len(chunk) + len(line) + 1 > 3800:
                chunks.append(chunk)
                chunk = ""
            chunk += ("\n" if chunk else "") + line
        if chunk:
            chunks.append(chunk)
        for index, chunk in enumerate(chunks):
            await bot.send_message(
                chat_id=destination,
                text=chunk,
                reply_markup=(
                    homework_report_keyboard(
                        active_only,
                        current_id,
                        status,
                        include_toggle=(
                            homework_id is None
                            and report_index == len(reports) - 1
                            and index == len(chunks) - 1
                        ),
                    )
                    if index == len(chunks) - 1
                    else None
                ),
            )


def get_report_homework_id(message: Message) -> int | None | bool:
    parts = (message.text or "").split()
    if len(parts) > 2:
        return False

    homework_id = None
    if len(parts) == 2:
        try:
            homework_id = int(parts[1])
        except ValueError:
            return False
    return homework_id


@dp.message(Command("hisobot"))
async def private_homework_report(message: Message):
    if not is_admin(message.from_user.id if message.from_user else None):
        await reply_with_group_cleanup(message, "Bu buyruq faqat adminning shaxsiy chatida ishlaydi.")
        return
    if message.chat.type != "private":
        await reply_with_group_cleanup(message, "Shaxsiy hisobot uchun bot bilan alohida chatda /hisobot yuboring.")
        return
    homework_id = get_report_homework_id(message)
    if homework_id is False:
        await reply_with_group_cleanup(message, "Foydalanish: /hisobot yoki /hisobot <mashq_id>")
        return
    await send_homework_report(message.chat.id, homework_id)


@dp.message(Command("hisobotguruh"))
async def group_homework_report(message: Message):
    group_chat_id = homework_group_id()
    if group_chat_id is None or message.chat.id != group_chat_id:
        await reply_with_group_cleanup(message, "Bu buyruq faqat ulangan guruhda ishlaydi.")
        return
    homework_id = get_report_homework_id(message)
    if homework_id is False:
        await reply_with_group_cleanup(message, "Foydalanish: /hisobotguruh yoki /hisobotguruh <mashq_id>")
        return
    await send_homework_report(group_chat_id, homework_id)


@dp.message(Command("oylikhisobot"))
async def manual_monthly_homework_report(message: Message):
    if not is_admin(message.from_user.id if message.from_user else None):
        await reply_with_group_cleanup(message, "Bu buyruq faqat admin uchun.")
        return
    if message.chat.type != "private":
        await reply_with_group_cleanup(
            message,
            "Oylik hisobotni adminning bot bilan shaxsiy chatida so'rang.",
        )
        return

    parts = (message.text or "").split()
    if len(parts) > 2:
        await message.answer(
            "Foydalanish: /oylikhisobot [YYYY-MM]\n"
            "Masalan: /oylikhisobot 2026-11"
        )
        return

    if len(parts) == 2:
        month_key = parts[1]
        try:
            parsed_month = datetime.strptime(month_key, "%Y-%m")
        except ValueError:
            await message.answer("Oy formati YYYY-MM bo'lsin. Masalan: /oylikhisobot 2026-11")
            return
        if parsed_month.strftime("%Y-%m") != month_key:
            await message.answer("Oy formati YYYY-MM bo'lsin. Masalan: /oylikhisobot 2026-11")
            return
    else:
        month_key = datetime.now(timezone.utc).strftime("%Y-%m")

    current_month = datetime.now(timezone.utc).strftime("%Y-%m")
    if month_key > current_month:
        await message.answer("Kelajakdagi oy uchun hisobot olib bo'lmaydi.")
        return

    try:
        await send_monthly_homework_report(
            month_key,
            mark_as_final=(month_key < current_month),
            destination=message.chat.id,
        )
        await message.answer(f"{month_key} oyi hisoboti yuqorida yuborildi.")
    except Exception:
        logging.exception("Admin so'ragan oylik hisobotni yuborishda xatolik")
        await message.answer(
            "Hisobotni hisoblash yoki yuborishda xatolik yuz berdi. "
            "Xatolik bot logiga yozildi; botni qayta ishga tushirib yana urinib ko'ring."
        )



async def main():
    loop = asyncio.get_running_loop()
    previous_exception_handler = loop.get_exception_handler()

    def handle_unhandled_exception(event_loop, context):
        exception = context.get("exception")

        logging.error(
            "Ushlanmagan asyncio xatosi: %s",
            context.get("message"),
            exc_info=(
                (type(exception), exception, exception.__traceback__)
                if exception else None
            )
        )

        details = (
            "".join(traceback.format_exception(exception))
            if exception else str(context)
        )

        async def send_error():
            try:
                await notify_admin(
                    "⚠️ Botda ushlanmagan xatolik yuz berdi:\n"
                    + details[-3500:]
                )
            except Exception:
                logging.exception("Adminga xabar yuborilmadi")

        if not event_loop.is_closed():
            event_loop.create_task(send_error())

    loop.set_exception_handler(handle_unhandled_exception)

    archive_task = None
    monthly_report_task = None

    try:
        initialize_db()

        await notify_admin(
            "✅ Bot ishga tushdi va pollingni boshladi."
        )

        archive_task = asyncio.create_task(
            homework_archive_worker()
        )
        monthly_report_task = asyncio.create_task(
            monthly_homework_report_worker()
        )

        await dp.start_polling(bot)

        await notify_admin(
            "ℹ️ Bot to'xtadi (polling normal yakunlandi)."
        )

    except asyncio.CancelledError:
        logging.info("Bot to'xtatish signali oldi.")

        try:
            await notify_admin(
                "ℹ️ Bot to'xtatildi."
            )
        except Exception:
            logging.exception("Admin xabari yuborilmadi")

        raise

    except Exception as error:
        logging.exception("Bot fatal xatolik sabab to'xtadi")

        details = "".join(
            traceback.format_exception(
                type(error),
                error,
                error.__traceback__
            )
        )

        try:
            await notify_admin(
                "🚨 Bot xatolik sabab to'xtadi:\n"
                + details[-3500:]
            )
        except Exception:
            logging.exception("Fatal xatolik haqida xabar yuborilmadi")

        raise

    finally:
        for background_task in (archive_task, monthly_report_task):
            if background_task is not None:
                background_task.cancel()

                try:
                    await background_task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    logging.exception("Background task yopilishida xatolik")

        loop.set_exception_handler(previous_exception_handler)

        # AiohttpSession da `.closed` atributi yo'q; close() ni bevosita chaqiramiz.
        try:
            await bot.session.close()
        except Exception:
            logging.exception("Bot HTTP session yopilishida xatolik")


if __name__ == "__main__":
    try:
        asyncio.run(main())

    except KeyboardInterrupt:
        print("Bot muvaffaqiyatli to'xtatildi.")

    except Exception:
        logging.exception("Botda fatal xatolik yuz berdi.")


