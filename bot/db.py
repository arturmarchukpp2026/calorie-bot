import sqlite3
from datetime import date, timedelta

DB_PATH = "calories.db"


def _connect():
    return sqlite3.connect(DB_PATH)


def init_db():
    """Створює таблиці meals, goals і water, якщо їх ще немає."""
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS meals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                dish TEXT NOT NULL,
                weight_g REAL,
                calories REAL,
                protein REAL,
                fat REAL,
                carbs REAL,
                eaten_on TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS goals (
                user_id INTEGER PRIMARY KEY,
                calories INTEGER NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS water (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                ml INTEGER NOT NULL,
                drunk_on TEXT NOT NULL
            )
        """)


def delete_last_meal(user_id: int):
    """Видаляє останній запис користувача. Повертає видалений запис або None."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT id, dish, calories FROM meals WHERE user_id = ? ORDER BY id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        conn.execute("DELETE FROM meals WHERE id = ?", (row[0],))
    return {"dish": row[1], "calories": row[2] or 0}


def add_meal(user_id: int, meal: dict):
    """Зберігає прийом їжі. meal має поля dish, weight_g, calories, protein, fat, carbs."""
    with _connect() as conn:
        conn.execute(
            "INSERT INTO meals (user_id, dish, weight_g, calories, protein, fat, carbs, eaten_on) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                user_id,
                meal["dish"],
                meal.get("weight_g"),
                meal["calories"],
                meal["protein"],
                meal["fat"],
                meal["carbs"],
                date.today().isoformat(),
            ),
        )


def get_today_totals(user_id: int) -> dict:
    """Сума КБЖВ і кількість прийомів їжі за сьогодні."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(calories), 0), COALESCE(SUM(protein), 0), "
            "COALESCE(SUM(fat), 0), COALESCE(SUM(carbs), 0) "
            "FROM meals WHERE user_id = ? AND eaten_on = ?",
            (user_id, date.today().isoformat()),
        ).fetchone()
    return {"count": row[0], "calories": row[1], "protein": row[2], "fat": row[3], "carbs": row[4]}


def get_week_stats(user_id: int) -> list:
    """Підсумки КБЖВ по днях за останні 7 днів (включно з сьогодні)."""
    start = (date.today() - timedelta(days=6)).isoformat()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT eaten_on, COALESCE(SUM(calories), 0), COALESCE(SUM(protein), 0), "
            "COALESCE(SUM(fat), 0), COALESCE(SUM(carbs), 0) "
            "FROM meals WHERE user_id = ? AND eaten_on >= ? "
            "GROUP BY eaten_on ORDER BY eaten_on",
            (user_id, start),
        ).fetchall()
    return [
        {"date": r[0], "calories": r[1], "protein": r[2], "fat": r[3], "carbs": r[4]}
        for r in rows
    ]


def set_goal(user_id: int, calories: int):
    """Зберігає або оновлює денну норму калорій користувача."""
    with _connect() as conn:
        conn.execute(
            "INSERT INTO goals (user_id, calories) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET calories = excluded.calories",
            (user_id, calories),
        )


def get_goal(user_id: int):
    """Повертає денну норму калорій або None, якщо її не встановлено."""
    with _connect() as conn:
        row = conn.execute("SELECT calories FROM goals WHERE user_id = ?", (user_id,)).fetchone()
    return row[0] if row else None


def add_water(user_id: int, ml: int):
    """Додає випиту воду (у мілілітрах) за сьогодні."""
    with _connect() as conn:
        conn.execute(
            "INSERT INTO water (user_id, ml, drunk_on) VALUES (?, ?, ?)",
            (user_id, ml, date.today().isoformat()),
        )


def get_today_water(user_id: int) -> int:
    """Скільки мілілітрів води випито сьогодні."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(ml), 0) FROM water WHERE user_id = ? AND drunk_on = ?",
            (user_id, date.today().isoformat()),
        ).fetchone()
    return row[0]