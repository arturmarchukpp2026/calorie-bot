import logging

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

from bot import db
from bot.vision import analyze_food, analyze_text

router = Router()

# Коефіцієнти активності для формули Міффліна–Сан Жеора
ACTIVITY = {
    1: (1.2, "сидячий спосіб життя"),
    2: (1.375, "легка активність (1–3 тренування на тиждень)"),
    3: (1.55, "помірна активність (3–5 тренувань)"),
    4: (1.725, "висока активність (6–7 тренувань)"),
    5: (1.9, "дуже висока (фізична робота або 2 тренування на день)"),
}

GOAL_HELP = (
    "Денна норма рахується за формулою Міффліна–Сан Жеора.\n\n"
    "Напиши: /goal стать вік зріст вага активність\n"
    "Приклад: /goal ч 20 180 75 3\n\n"
    "Стать: ч або ж\n"
    "Зріст у см, вага в кг\n"
    "Активність:\n"
    + "\n".join(f"{k} — {v[1]}" for k, v in ACTIVITY.items())
)

WATER_GOAL_ML = 2000  # денна норма води

# Головне меню (кнопки під полем вводу)
BTN_TODAY = "📊 Сьогодні"
BTN_WEEK = "📅 Тиждень"
BTN_UNDO = "↩️ Скасувати останнє"
BTN_HELP = "❓ Допомога"

MENU = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text=BTN_TODAY), KeyboardButton(text=BTN_WEEK)],
        [KeyboardButton(text=BTN_UNDO), KeyboardButton(text=BTN_HELP)],
    ],
    resize_keyboard=True,
)

# Страва, яка чекає підтвердження: {user_id: meal}
pending_meals = {}


class EditWeight(StatesGroup):
    """Стан: бот чекає, поки користувач напише нову вагу."""
    waiting = State()


def _plural(n: int, one: str, few: str, many: str) -> str:
    """Відмінок за числом: 1 прийом, 2 прийоми, 5 прийомів."""
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def mifflin_st_jeor(sex: str, age: int, height: float, weight: float, activity: int) -> tuple:
    """Повертає (базовий обмін, денна норма) за формулою Міффліна–Сан Жеора."""
    bmr = 10 * weight + 6.25 * height - 5 * age
    bmr += 5 if sex == "ч" else -161
    return round(bmr), round(bmr * ACTIVITY[activity][0])


def _goal_line(user_id: int, eaten: float) -> str:
    """Рядок про денну норму: скільки лишилося або на скільки перевищено."""
    goal = db.get_goal(user_id)
    if goal is None:
        return "Порада: розрахуй денну норму командою /goal"
    left = goal - eaten
    if left >= 0:
        return f"Норма {goal} ккал, залишилось {left:.0f} ккал"
    return f"Норма {goal} ккал, перевищено на {-left:.0f} ккал"


def _water_line(user_id: int) -> str:
    """Рядок про воду: скільки випито з норми."""
    drunk = db.get_today_water(user_id)
    return f"Вода: {drunk} / {WATER_GOAL_ML} мл"


def _meal_text(meal: dict) -> str:
    """Текст про страву: назва, вага, КБЖВ."""
    return (
        f"{meal['dish']} (~{meal['weight_g']} г)\n"
        f"Калорії: {meal['calories']} ккал\n"
        f"Білки: {meal['protein']} г · Жири: {meal['fat']} г · Вуглеводи: {meal['carbs']} г"
    )


def _meal_keyboard() -> InlineKeyboardMarkup:
    """Кнопки під стравою: підтвердити або змінити вагу."""
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Підтвердити", callback_data="meal_ok"),
        InlineKeyboardButton(text="✏️ Змінити вагу", callback_data="meal_weight"),
    ]])


async def _offer_meal(status: Message, user_id: int, meal: dict):
    """Показує страву з кнопками, але ще не зберігає її в базу."""
    pending_meals[user_id] = meal
    await status.edit_text(
        _meal_text(meal) + "\n\nЗберегти?",
        reply_markup=_meal_keyboard(),
    )


@router.message(Command("start"))
async def cmd_start(message: Message):
    await message.answer(
        "Привіт! Надішли фото їжі: я порахую КБЖВ.\n"
        "/help: допомога",
        reply_markup=MENU,
    )


@router.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "Сфотографуй тарілку зверху при доброму світлі й надішли сюди.\n\n"
        "Або напиши текстом: 200 г гречки з куркою\n\n"
        "Після розпізнавання натисни «Підтвердити» або «Змінити вагу».\n\n"
        "/today: підсумок за сьогодні\n"
        "/week: статистика за 7 днів\n"
        "/goal: розрахувати денну норму калорій\n"
        "/water 250: додати випиту воду\n"
        "/undo: видалити останній запис"
    )


@router.message(Command("goal"))
async def cmd_goal(message: Message, command: CommandObject):
    user_id = message.from_user.id
    args = command.args.split() if command.args else []

    # /goal без параметрів: показати поточну норму й інструкцію
    if not args:
        goal = db.get_goal(user_id)
        current = f"Твоя денна норма: {goal} ккал.\n\n" if goal else "Норму ще не розраховано.\n\n"
        await message.answer(current + GOAL_HELP)
        return

    if len(args) != 5:
        await message.answer(GOAL_HELP)
        return

    sex = args[0].lower()
    try:
        age = int(args[1])
        height = float(args[2].replace(",", "."))
        weight = float(args[3].replace(",", "."))
        activity = int(args[4])
    except ValueError:
        await message.answer("Вік, зріст, вага й активність мають бути числами.\n\n" + GOAL_HELP)
        return
    if sex not in ("ч", "ж"):
        await message.answer("Стать: ч або ж.\n\n" + GOAL_HELP)
        return
    if not (10 <= age <= 100 and 100 <= height <= 250 and 30 <= weight <= 300):
        await message.answer("Перевір дані: вік 10–100, зріст 100–250 см, вага 30–300 кг.")
        return
    if activity not in ACTIVITY:
        await message.answer("Активність: число від 1 до 5.\n\n" + GOAL_HELP)
        return

    bmr, calories = mifflin_st_jeor(sex, age, height, weight, activity)
    db.set_goal(user_id, calories)
    await message.answer(
        "Розрахунок за формулою Міффліна–Сан Жеора:\n"
        f"Базовий обмін: {bmr} ккал\n"
        f"Активність: {ACTIVITY[activity][1]} (×{ACTIVITY[activity][0]})\n\n"
        f"Твоя денна норма: {calories} ккал. Збережено!"
    )


@router.message(Command("water"))
async def cmd_water(message: Message, command: CommandObject):
    user_id = message.from_user.id
    prefix = ""
    if command.args:
        try:
            ml = int(command.args.strip())
        except ValueError:
            await message.answer("Напиши кількість у мл, наприклад: /water 250")
            return
        if not 50 <= ml <= 2000:
            await message.answer("За раз можна додати від 50 до 2000 мл.")
            return
        db.add_water(user_id, ml)
        prefix = f"Додано {ml} мл.\n"
    drunk = db.get_today_water(user_id)
    left = WATER_GOAL_ML - drunk
    status = f"Залишилось {left} мл." if left > 0 else "Норму води виконано!"
    await message.answer(
        f"{prefix}Сьогодні випито: {drunk} / {WATER_GOAL_ML} мл. {status}\n"
        "Додати склянку: /water 250"
    )


@router.message(Command("undo"))
async def cmd_undo(message: Message):
    deleted = db.delete_last_meal(message.from_user.id)
    if deleted is None:
        await message.answer("Немає записів для видалення.")
        return
    await message.answer(f"Видалено: {deleted['dish']} ({deleted['calories']:.0f} ккал)")


@router.message(Command("week"))
async def cmd_week(message: Message):
    days = db.get_week_stats(message.from_user.id)
    if not days:
        await message.answer("За останні 7 днів записів немає.")
        return
    lines = ["Статистика за 7 днів:"]
    for d in days:
        day = f"{d['date'][8:10]}.{d['date'][5:7]}"
        lines.append(
            f"{day}: {d['calories']:.0f} ккал "
            f"(Б {d['protein']:.0f} / Ж {d['fat']:.0f} / В {d['carbs']:.0f})"
        )
    total = sum(d["calories"] for d in days)
    lines.append(f"\nРазом: {total:.0f} ккал, у середньому {total / len(days):.0f} ккал/день")
    await message.answer("\n".join(lines))


@router.message(Command("today"))
async def cmd_today(message: Message):
    user_id = message.from_user.id
    t = db.get_today_totals(user_id)
    if t["count"] == 0:
        await message.answer(
            "Сьогодні ще нічого не записано.\n"
            + _goal_line(user_id, 0) + "\n"
            + _water_line(user_id)
        )
        return
    meals_word = _plural(t["count"], "прийом", "прийоми", "прийомів")
    await message.answer(
        f"Сьогодні ({t['count']} {meals_word} їжі):\n"
        f"{t['calories']:.0f} ккал · Б {t['protein']:.0f} г · "
        f"Ж {t['fat']:.0f} г · В {t['carbs']:.0f} г\n"
        + _goal_line(user_id, t["calories"]) + "\n"
        + _water_line(user_id)
    )


# Кнопки головного меню викликають ті самі обробники, що й команди
@router.message(F.text == BTN_TODAY)
async def btn_today(message: Message):
    await cmd_today(message)


@router.message(F.text == BTN_WEEK)
async def btn_week(message: Message):
    await cmd_week(message)


@router.message(F.text == BTN_UNDO)
async def btn_undo(message: Message):
    await cmd_undo(message)


@router.message(F.text == BTN_HELP)
async def btn_help(message: Message):
    await cmd_help(message)


@router.message(F.photo)
async def on_photo(message: Message, state: FSMContext):
    status = await message.answer("Аналізую фото…")
    file = await message.bot.download(message.photo[-1])  # найбільший розмір
    try:
        meal = await analyze_food(file.read())
    except Exception:
        logging.exception("Помилка розпізнавання фото")
        await status.edit_text("Не вдалося розпізнати. Спробуй ще раз через хвилину.")
        return

    if not meal.get("is_food"):
        await status.edit_text("Не бачу на фото їжі. Спробуй інше фото.")
        return

    await state.clear()  # скидаємо очікування ваги, якщо воно було
    await _offer_meal(status, message.from_user.id, meal)


# Кнопки «Підтвердити» і «Змінити вагу» під розпізнаною стравою
@router.callback_query(F.data == "meal_ok")
async def on_confirm(callback: CallbackQuery, state: FSMContext):
    user_id = callback.from_user.id
    meal = pending_meals.pop(user_id, None)
    if meal is None:
        await callback.answer("Немає страви для збереження.", show_alert=True)
        return

    await state.clear()
    db.add_meal(user_id, meal)
    today = db.get_today_totals(user_id)
    await callback.message.edit_text(
        _meal_text(meal) + "\n\n"
        f"Збережено. Сьогодні разом: {today['calories']:.0f} ккал\n"
        f"{_goal_line(user_id, today['calories'])}\n"
        "Помилився? /undo"
    )
    await callback.answer()


@router.callback_query(F.data == "meal_weight")
async def on_change_weight(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in pending_meals:
        await callback.answer("Немає страви для зміни.", show_alert=True)
        return

    await state.set_state(EditWeight.waiting)
    await callback.message.edit_reply_markup(reply_markup=None)  # прибираємо старі кнопки
    await callback.message.answer("Напиши нову вагу в грамах, наприклад: 250")
    await callback.answer()


# Цей обробник має стояти вище за on_text, інакше on_text перехопить вагу
@router.message(EditWeight.waiting, F.text)
async def on_new_weight(message: Message, state: FSMContext):
    meal = pending_meals.get(message.from_user.id)
    if meal is None:
        await state.clear()
        await message.answer("Немає страви для зміни. Надішли фото ще раз.")
        return

    try:
        new_weight = float(message.text.lower().replace("г", "").replace(",", ".").strip())
    except ValueError:
        await message.answer("Напиши число, наприклад: 250")
        return
    if not 1 <= new_weight <= 5000:
        await message.answer("Вага має бути від 1 до 5000 г.")
        return
    if not meal.get("weight_g"):
        await message.answer("Не можу перерахувати цю страву. Надішли фото ще раз.")
        await state.clear()
        return

    # Пропорційно перераховуємо калорії, білки, жири й вуглеводи
    k = new_weight / meal["weight_g"]
    for field in ("calories", "protein", "fat", "carbs"):
        meal[field] = round(meal[field] * k)
    meal["weight_g"] = round(new_weight)

    await state.clear()
    await message.answer(
        _meal_text(meal) + "\n\nЗберегти?",
        reply_markup=_meal_keyboard(),
    )


@router.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message, state: FSMContext):
    text = message.text.strip()
    if len(text) > 300:
        await message.answer("Занадто довгий опис. Напиши коротше, наприклад: 200 г гречки з куркою")
        return

    status = await message.answer("Рахую…")
    try:
        meal = await analyze_text(text)
    except Exception:
        logging.exception("Помилка розпізнавання тексту")
        await status.edit_text("Не вдалося порахувати. Спробуй ще раз через хвилину.")
        return

    if not meal.get("is_food"):
        await status.edit_text("Не бачу тут їжі. Напиши, наприклад: 200 г гречки з куркою")
        return

    await state.clear()  # скидаємо очікування ваги, якщо воно було
    await _offer_meal(status, message.from_user.id, meal)