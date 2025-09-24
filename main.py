import asyncio
import aiosqlite
import logging
from typing import Optional, Tuple

from aiogram import Dispatcher, types, Bot, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
import config

# -------------- НАСТРОЙКИ: заменить перед запуском --------------
ADMIN_ID = 315938711
DB_PATH = "shop_bot.db"
# ---------------------------------------------------------------

dp = Dispatcher()
db: Optional[aiosqlite.Connection] = None

# Простая таблица "состояний" для администратора: {admin_id: ("action", ...)}
admin_pending: dict[int, Tuple[str, ...]] = {}


# ---------------- Инициализация БД ----------------
async def init_db():
    global db
    db = await aiosqlite.connect(DB_PATH)
    # Прявляем, чтобы строки приходили как кортежи (по умолчанию)
    await db.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY,
        first_name TEXT,
        username TEXT,
        balance INTEGER DEFAULT 500
    )
    """)
    await db.execute("""
    CREATE TABLE IF NOT EXISTS courses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE,
        name TEXT,
        price INTEGER
    )
    """)
    await db.execute("""
    CREATE TABLE IF NOT EXISTS purchases (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        course_id INTEGER,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id),
        FOREIGN KEY (course_id) REFERENCES courses(id)
    )
    """)
    await db.commit()

    # Добавим начальные курсы, если их нет
    initial = [
        ("python", "Курс Python", 250),
        ("aiogram", "Курс Aiogram", 210),
        ("telebot", "Курс Telebot", 190),
        ("django", "Курс Django", 300),
    ]
    for code, name, price in initial:
        await db.execute(
            "INSERT OR IGNORE INTO courses (code, name, price) VALUES (?, ?, ?)",
            (code, name, price)
        )
    await db.commit()


# --------------- HELPERS ----------------
def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


async def get_courses_list():
    async with db.execute("SELECT id, code, name, price FROM courses ORDER BY id") as cur:
        rows = await cur.fetchall()
    return rows  # list of tuples (id, code, name, price)


def main_menu_kb() -> InlineKeyboardMarkup:
    kb = [
        [InlineKeyboardButton(text='Каталог', callback_data='catalogue')],
        [
            InlineKeyboardButton(text='Профиль', callback_data='profile'),
            InlineKeyboardButton(text='Тех.Обслуживание', callback_data='service')
        ],
        [InlineKeyboardButton(text='О нас', callback_data='about')],
    ]
    return InlineKeyboardMarkup(inline_keyboard=kb)


# --------------- USER HANDLERS ---------------
@dp.message(Command('start'))
async def cmd_start(message: types.Message):
    # добавляем пользователя, если новый
    await db.execute(
        "INSERT OR IGNORE INTO users (id, first_name, username, balance) VALUES (?, ?, ?, ?)",
        (message.from_user.id, message.from_user.first_name, message.from_user.username, 500)
    )
    await db.commit()

    await message.answer("👋 Добро пожаловать в бот-магазин!", reply_markup=main_menu_kb())


@dp.callback_query(F.data == 'menu')
async def cmd_menu(callback: types.CallbackQuery):
    await callback.message.edit_text("📌 Главное меню", reply_markup=main_menu_kb())


@dp.callback_query(F.data == 'profile')
async def cmd_profile(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    async with db.execute("SELECT balance FROM users WHERE id = ?", (user_id,)) as cur:
        row = await cur.fetchone()
    balance = row[0] if row else 0

    async with db.execute("""
        SELECT c.name, c.price, p.created_at
        FROM purchases p
        JOIN courses c ON p.course_id = c.id
        WHERE p.user_id = ?
        ORDER BY p.created_at DESC
        LIMIT 5
    """, (user_id,)) as cur:
        purchases = await cur.fetchall()

    purchases_text = "\n".join([f"✅ {name} ({price}₽) - {date}" for name, price, date in purchases]) or "❌ Пока нет покупок."

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='Вернуться', callback_data='menu')]
    ])
    await callback.message.edit_text(
        f'👤 Профиль пользователя:\n'
        f'{callback.from_user.first_name}\n'
        f'💰 Баланс: {balance} руб.\n\n'
        f'🛒 Последние покупки:\n{purchases_text}',
        reply_markup=kb
    )
    await callback.answer()


@dp.callback_query(F.data == 'service')
async def cmd_service(callback: types.CallbackQuery):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='Вернуться', callback_data='menu')]
    ])
    await callback.message.edit_text('☎️ Тех. поддержка: im_matrix\n📞 +7 675 839-987', reply_markup=kb)
    await callback.answer()


@dp.callback_query(F.data == 'about')
async def cmd_about(callback: types.CallbackQuery):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='Вернуться', callback_data='menu')]
    ])
    await callback.message.edit_text(
        'ℹ️ Этот бот-магазин создан для продажи онлайн-курсов по программированию.\n'
        '📚 Доступные направления: Python, Aiogram, Telebot, Django.',
        reply_markup=kb
    )
    await callback.answer()


@dp.callback_query(F.data == 'catalogue')
async def cmd_catalogue(callback: types.CallbackQuery):
    courses = await get_courses_list()
    kb_rows = []
    for cid, code, name, price in courses:
        kb_rows.append([InlineKeyboardButton(text=f"{name} ({price}₽)", callback_data=f"course_{cid}")])
    kb_rows.append([InlineKeyboardButton(text='Вернуться', callback_data='menu')])
    kb = InlineKeyboardMarkup(inline_keyboard=kb_rows)
    await callback.message.edit_text("📚 Каталог курсов", reply_markup=kb)
    await callback.answer()


@dp.callback_query(F.data.startswith("course_"))
async def course_details(callback: types.CallbackQuery):
    try:
        course_id = int(callback.data.replace("course_", ""))
    except ValueError:
        await callback.answer("❌ Неверный идентификатор курса", show_alert=True)
        return

    async with db.execute("SELECT name, price FROM courses WHERE id = ?", (course_id,)) as cur:
        course = await cur.fetchone()

    if not course:
        await callback.answer("❌ Курс не найден", show_alert=True)
        return

    name, price = course
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f'Купить за {price}₽', callback_data=f'buy_{course_id}')],
        [InlineKeyboardButton(text='Вернуться', callback_data='catalogue')]
    ])
    await callback.message.edit_text(f"{name}\n💵 Цена: {price}₽", reply_markup=kb)
    await callback.answer()


@dp.callback_query(F.data.startswith("buy_"))
async def buy_course(callback: types.CallbackQuery):
    try:
        course_id = int(callback.data.replace("buy_", ""))
    except ValueError:
        await callback.answer("❌ Неверный идентификатор курса", show_alert=True)
        return

    user_id = callback.from_user.id

    async with db.execute("SELECT name, price FROM courses WHERE id = ?", (course_id,)) as cur:
        course = await cur.fetchone()
    if not course:
        await callback.answer("❌ Курс не найден", show_alert=True)
        return
    course_name, price = course

    async with db.execute("SELECT balance FROM users WHERE id = ?", (user_id,)) as cur:
        row = await cur.fetchone()
    balance = row[0] if row else 0

    if balance >= price:
        new_balance = balance - price
        await db.execute("UPDATE users SET balance = ? WHERE id = ?", (new_balance, user_id))
        await db.execute("INSERT INTO purchases (user_id, course_id) VALUES (?, ?)", (user_id, course_id))
        await db.commit()
        await callback.message.edit_text(
            f'✅ Вы купили {course_name} за {price}₽!\n'
            f'💰 Новый баланс: {new_balance} руб.'
        )
    else:
        await callback.message.edit_text(f'❌ Недостаточно средств для покупки {course_name}.\nВаш баланс: {balance} руб.')

    await callback.answer()


# --------------- ADMIN: команда и меню ----------------
def admin_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📚 Список курсов", callback_data="admin_list")],
        [InlineKeyboardButton(text="➕ Добавить курс", callback_data="admin_add")],
        [InlineKeyboardButton(text="❌ Удалить курс", callback_data="admin_delete")],
        [InlineKeyboardButton(text="💲 Изменить цену", callback_data="admin_update")],
        [InlineKeyboardButton(text="💵 Пополнить баланс", callback_data="admin_refill")],
        [InlineKeyboardButton(text="🔙 В главное меню", callback_data="menu")]
    ])


@dp.message(Command("admin"))
async def cmd_admin(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ У вас нет прав администратора.")
        return
    await message.answer("⚙️ Админ-панель", reply_markup=admin_menu_kb())


@dp.callback_query(F.data == "admin_list")
async def admin_list(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    courses = await get_courses_list()
    if not courses:
        text = "❌ Курсов пока нет."
    else:
        text = "📚 Список курсов:\n\n" + "\n".join([f"{c[0]}. {c[2]} (код: {c[1]}) — {c[3]}₽" for c in courses])
    await callback.message.edit_text(text, reply_markup=admin_menu_kb())
    await callback.answer()


@dp.callback_query(F.data == "admin_add")
async def admin_add(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    admin_pending[callback.from_user.id] = ("add_course",)
    await callback.message.edit_text(
        "✏️ Введите данные курса в формате:\n\n`код|название|цена`\n\n"
        "Пример: python|Курс Python|250",
        reply_markup=admin_menu_kb()
    )
    await callback.answer()


@dp.callback_query(F.data == "admin_delete")
async def admin_delete(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    admin_pending[callback.from_user.id] = ("delete_course",)
    await callback.message.edit_text(
        "✏️ Введите код курса, который нужно удалить (например: python)",
        reply_markup=admin_menu_kb()
    )
    await callback.answer()


@dp.callback_query(F.data == "admin_update")
async def admin_update(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    admin_pending[callback.from_user.id] = ("update_price",)
    await callback.message.edit_text(
        "✏️ Введите данные для изменения цены в формате:\n\n`код|новая_цена`\n\nПример: python|300",
        reply_markup=admin_menu_kb()
    )
    await callback.answer()


@dp.callback_query(F.data == "admin_refill")
async def admin_refill(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    admin_pending[callback.from_user.id] = ("refill_balance",)
    await callback.message.edit_text(
        "✏️ Введите в формате:\n\n`user_id|сумма`\n\nПример: 123456789|500",
        reply_markup=admin_menu_kb()
    )
    await callback.answer()


# --------------- GLOBAL MESSAGE HANDLER for admin pending actions ---------------
@dp.message()
async def handle_admin_pending(message: types.Message):
    user_id = message.from_user.id
    if user_id not in admin_pending:
        # обычное поведение: ничего/хелп
        # чтобы не мешать — просто игнорируем свободные текстовые сообщения
        return

    action = admin_pending.pop(user_id)  # убираем pending состояние
    act = action[0]

    if act == "add_course":
        # формат: code|name|price
        try:
            code, name, price_str = message.text.split("|", maxsplit=2)
            code = code.strip()
            name = name.strip()
            price = int(price_str.strip())
            await db.execute("INSERT INTO courses (code, name, price) VALUES (?, ?, ?)", (code, name, price))
            await db.commit()
            await message.answer(f"✅ Курс '{name}' (код: {code}) добавлен с ценой {price}₽.")
        except Exception as e:
            await message.answer(f"❌ Не удалось добавить курс. Ошибка: {e}\nПроверьте формат: код|название|цена")

    elif act == "delete_course":
        code = message.text.strip()
        try:
            await db.execute("DELETE FROM courses WHERE code = ?", (code,))
            await db.commit()
            await message.answer(f"✅ Курс с кодом '{code}' удалён (если существовал).")
        except Exception as e:
            await message.answer(f"❌ Ошибка при удалении: {e}")

    elif act == "update_price":
        try:
            code, price_str = message.text.split("|", maxsplit=1)
            code = code.strip()
            price = int(price_str.strip())
            await db.execute("UPDATE courses SET price = ? WHERE code = ?", (price, code))
            await db.commit()
            await message.answer(f"✅ Цена курса '{code}' обновлена на {price}₽.")
        except Exception as e:
            await message.answer(f"❌ Не удалось обновить цену. Ошибка: {e}\nФормат: код|новая_цена")

    elif act == "refill_balance":
        try:
            uid_str, amount_str = message.text.split("|", maxsplit=1)
            uid = int(uid_str.strip())
            amount = int(amount_str.strip())
            # если пользователя нет — создаём с нулевым именем
            await db.execute("INSERT OR IGNORE INTO users (id, first_name, username, balance) VALUES (?, ?, ?, ?)",
                             (uid, "user", None, 0))
            # увеличиваем баланс
            await db.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (amount, uid))
            await db.commit()
            await message.answer(f"✅ Баланс пользователя {uid} пополнен на {amount}₽.")
        except Exception as e:
            await message.answer(f"❌ Не удалось пополнить баланс. Ошибка: {e}\nФормат: user_id|сумма")

    else:
        await message.answer("❌ Неизвестное действие (internal).")


# --------------- MAIN ---------------
async def main():
    logging.basicConfig(level=logging.INFO)
    await init_db()
    bot = Bot(token=config.TOKEN)
    try:
        await dp.start_polling(bot)
    finally:
        if db:
            await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
