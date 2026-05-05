#tgtd3.4 (habits streak and tasks)
import asyncio
import json
import os
from dataclasses import dataclass, asdict, field
from typing import Dict, List, Optional
import time
from datetime import date, timedelta

#####git
from dotenv import load_dotenv


from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import (
    Message,
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    CallbackQuery
)

from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage


# ============================================================
# CONFIG
# ============================================================

load_dotenv()  # Загружает переменные из .env в окружение

API_TOKEN = os.getenv("API_TOKEN")   # Читает значение, если переменная есть
# или со значением по умолчанию, если переменная не задана:
# API_TOKEN = os.getenv("API_TOKEN", "запасной_токен_если_нет")
DATA_FILE = "streak_data.json"
AUTOSAVE_INTERVAL = 5  # seconds

IDLE_CHECK_INTERVAL = 3600      # проверка раз в час - 3600
IDLE_THRESHOLD = 86400          # 24 часа - 86400


bot = Bot(API_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

HABITS = ["📚 Read", "🏋 Workout", "🌍 Language", "Cleaning"]


# ============================================================
# FSM STATES
# ============================================================

class SettingsState(StatesGroup):
    waiting_for_time = State()


class TaskState(StatesGroup):
    waiting_for_task = State()


# ============================================================
# DATA MODELS
# ============================================================

@dataclass
class TodoTask:
    text: str
    done: bool = False


@dataclass
class UserSession:

    work_seconds: int = 1500
    break_seconds: int = 300

    pomodoro_count: int = 0
    todo_list: List[TodoTask] = field(default_factory=list)

    pomodoro_task_running: bool = False
    last_pomodoro_ts: Optional[float] = None

    # NEW SYSTEM
    habits_history: Dict[str, List[str]] = field(default_factory=dict)
    habit_streaks: Dict[str, int] = field(default_factory=dict)



# runtime-only tasks
pomodoro_tasks: Dict[int, asyncio.Task] = {}

# persistent data
user_sessions: Dict[int, UserSession] = {}

# autosave lock
save_lock = asyncio.Lock()


# ============================================================
# SESSION MANAGEMENT
# ============================================================

def get_session(user_id: int) -> UserSession:

    if user_id not in user_sessions:
        user_sessions[user_id] = UserSession()

    return user_sessions[user_id]


def build_tasks_keyboard(user_id):

    session = get_session(user_id)

    buttons = []

    has_completed = False

    for i, task in enumerate(session.todo_list):

        icon = "✅" if task.done else "⬜"

        if task.done:
            has_completed = True

        buttons.append([
            InlineKeyboardButton(
                text=f"{icon} {task.text}",
                callback_data=f"toggle:{i}"
            )
        ])

    # Кнопка удаления выполненных задач
    if has_completed:

        buttons.append([
            InlineKeyboardButton(
                text="🗑 Remove completed",
                callback_data="remove_completed"
            )
        ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def build_habits_keyboard(user_id):

    session = get_session(user_id)
    update_streaks(session)

    today = date.today().isoformat()
    buttons = []

    for habit in HABITS:

        done = today in session.habits_history.get(habit, [])
        icon = "✅" if done else "⬜"
        streak = session.habit_streaks.get(habit, 0)

        buttons.append([
            InlineKeyboardButton(
                text=f"{icon} {habit} ({streak}🔥)",
                callback_data=f"habit:{habit}"
            )
        ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def build_dashboard_keyboard(user_id):

    session = get_session(user_id)
    update_streaks(session)

    today = date.today().isoformat()
    buttons = []

    # ===== TASKS =====
    for i, task in enumerate(session.todo_list):

        icon = "✅" if task.done else "⬜"

        buttons.append([
            InlineKeyboardButton(
                text=f"{icon} {task.text}",
                callback_data=f"task:{i}"
            )
        ])

    # разделитель
    if session.todo_list:
        buttons.append([
            InlineKeyboardButton(
                text="──────────",
                callback_data="noop"
            )
        ])

    # ===== HABITS =====
    for habit in HABITS:

        done = today in session.habits_history.get(habit, [])
        icon = "✅" if done else "⬜"
        streak = session.habit_streaks.get(habit, 0)

        buttons.append([
            InlineKeyboardButton(
                text=f"{icon} {habit} ({streak}🔥)",
                callback_data=f"habit:{habit}"
            )
        ])

    # кнопка удаления
    has_completed = any(task.done for task in session.todo_list)

    if has_completed:
        buttons.append([
            InlineKeyboardButton(
                text="🗑 Remove completed",
                callback_data="remove_completed"
            )
        ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


# ============================================================
# STREAK LOGIC
# ============================================================

def update_streaks(session: UserSession):

    today = date.today()

    for habit, dates in session.habits_history.items():

        dates_set = set(dates)
        streak = 0
        current_day = today

        while True:
            day_str = current_day.isoformat()

            if day_str in dates_set:
                streak += 1
                current_day -= timedelta(days=1)
            else:
                break

        session.habit_streaks[habit] = streak


# ============================================================
# SAVE / LOAD
# ============================================================

async def save_data():
    async with save_lock:

        data = {}

        for user_id, session in user_sessions.items():

            data[user_id] = {
                "work_seconds": session.work_seconds,
                "break_seconds": session.break_seconds,
                "pomodoro_count": session.pomodoro_count,
                "todo_list": [asdict(t) for t in session.todo_list],
                "habits_history": session.habits_history,
                "habit_streaks": session.habit_streaks
            }

        tmp = DATA_FILE + ".tmp"

        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

        os.replace(tmp, DATA_FILE)


async def load_data():

    if not os.path.exists(DATA_FILE):
        return

    with open(DATA_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    for user_id_str, s in data.items():

        session = UserSession()

        session.work_seconds = s["work_seconds"]
        session.break_seconds = s["break_seconds"]
        session.pomodoro_count = s["pomodoro_count"]

        session.todo_list = [TodoTask(**t) for t in s["todo_list"]]

        session.habits_history = s.get("habits_history", {})
        session.habit_streaks = s.get("habit_streaks", {})

        user_sessions[int(user_id_str)] = session


# ============================================================
# AUTOSAVE LOOP
# ============================================================

async def autosave_loop():

    while True:

        await asyncio.sleep(AUTOSAVE_INTERVAL)

        await save_data()

async def idle_reminder_loop():

    while True:

        await asyncio.sleep(IDLE_CHECK_INTERVAL)

        now = time.time()

        for user_id, session in user_sessions.items():

            # если нет задач — пропускаем
            active_tasks = [
                t for t in session.todo_list
                if not t.done
            ]

            if not active_tasks:
                continue

            # если не было ни одного Pomodoro — считаем, что пользователь idle с момента старта
            last_activity = session.last_pomodoro_ts or 0

            idle_time = now - last_activity

            if idle_time < IDLE_THRESHOLD:
                continue

            # анти-спам: напоминать не чаще 1 раза в 24ч
            if session.last_idle_reminder_ts:
                if now - session.last_idle_reminder_ts < IDLE_THRESHOLD:
                    continue

            try:
                await bot.send_message(
                    user_id,
                    f"🍅 Ты давно не делал Pomodoro.\n"
                    f"Незавершённых задач: {len(active_tasks)}"
                )

                # если задачи есть — отправляем их с inline-клавиатурой
                if session.todo_list:
                    await bot.send_message(
                        user_id,
                        "Текущие задачи:",
                        reply_markup=build_tasks_keyboard(user_id)
                    )

                session.last_idle_reminder_ts = now

            except Exception as e:
                print(f"Idle reminder error: {e}")


# ============================================================
# KEYBOARDS
# ============================================================

main_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="📋 Tasks")],
        [KeyboardButton(text="➕ Add Task")],
        [KeyboardButton(text="✅ Habits")],
        [KeyboardButton(text="▶️ Pomodoro")],
        [KeyboardButton(text="📊 Stats")],
        [KeyboardButton(text="⚙️ Settings")],
        [KeyboardButton(text="⛔ Stop")]
    ],
    resize_keyboard=True
)





# ============================================================
# POMODORO
# ============================================================

async def pomodoro_cycle(user_id):

    session = get_session(user_id)

    try:

        await bot.send_message(
            user_id,
            f"🍅 Work {session.work_seconds//60} min"
        )

        await asyncio.sleep(session.work_seconds)

        await bot.send_message(
            user_id,
            f"☕ Break {session.break_seconds//60} min"
        )

        await asyncio.sleep(session.break_seconds)

        session.pomodoro_count += 1
        session.last_pomodoro_ts = time.time()

        await bot.send_message(
            user_id,
            f"✅ Done\nTotal: {session.pomodoro_count}"
        )

    except asyncio.CancelledError:

        await bot.send_message(user_id, "Stopped")

        raise

    finally:

        session.pomodoro_task_running = False
        pomodoro_tasks.pop(user_id, None)


# ============================================================
# COMMANDS
# ============================================================

@dp.message(Command("start"))
async def start(message: Message):

    session = get_session(message.from_user.id)

    await message.answer(
        f"Ready\n"
        f"Work {session.work_seconds//60} min\n"
        f"Break {session.break_seconds//60} min",
        reply_markup=main_keyboard
    )


# ============================================================
# START POMODORO
# ============================================================

@dp.message(F.text == "▶️ Pomodoro")
async def start_pomodoro(message: Message):

    user_id = message.from_user.id
    session = get_session(user_id)

    if session.pomodoro_task_running:

        await message.answer("Already running")
        return

    session.pomodoro_task_running = True

    task = asyncio.create_task(
        pomodoro_cycle(user_id)
    )

    pomodoro_tasks[user_id] = task

    await message.answer("Started")


# ============================================================
# STOP
# ============================================================

@dp.message(F.text == "⛔ Stop")
async def stop(message: Message):

    user_id = message.from_user.id

    task = pomodoro_tasks.get(user_id)

    if not task:

        await message.answer("No active Pomodoro")
        return

    task.cancel()


# ============================================================
# STATS
# ============================================================

@dp.message(F.text == "📊 Stats")
async def stats(message: Message):

    session = get_session(message.from_user.id)

    streaks_text = "\n".join(
        f"{h}: {session.habit_streaks.get(h, 0)}🔥"
        for h in HABITS
    )

    await message.answer(
        f"Pomodoro: {session.pomodoro_count}\n\n"
        f"Streaks:\n{streaks_text}"
    )


# ============================================================
# TASKS
# ============================================================

@dp.message(F.text == "📋 Tasks")
async def dashboard(message: Message):

    session = get_session(message.from_user.id)

    if not session.todo_list and not session.habits_history:
        await message.answer("Nothing yet")
        return

    await message.answer(
        "Your dashboard:",
        reply_markup=build_dashboard_keyboard(message.from_user.id)
    )


# ============================================================
# Habits
# ============================================================

@dp.message(F.text == "✅ Habits")
async def habits(message: Message):

    await message.answer(
        "What did you do today?",
        reply_markup=build_habits_keyboard(message.from_user.id)
    )


@dp.callback_query(F.data.startswith("task:"))
async def toggle_task(callback: CallbackQuery):

    user_id = callback.from_user.id
    session = get_session(user_id)

    index = int(callback.data.split(":")[1])

    task = session.todo_list[index]
    task.done = not task.done

    await callback.answer()

    await callback.message.edit_reply_markup(
        reply_markup=build_dashboard_keyboard(user_id)
    )


@dp.callback_query(F.data == "remove_completed")
async def remove_completed(callback: CallbackQuery):

    user_id = callback.from_user.id
    session = get_session(user_id)

    # оставить только незавершённые задачи
    session.todo_list = [
        task for task in session.todo_list
        if not task.done
    ]

    await callback.answer("Completed tasks removed")

    if session.todo_list:

        await callback.message.edit_reply_markup(
            reply_markup=build_dashboard_keyboard(user_id)
        )

    else:

        await callback.message.edit_text("No tasks")


@dp.callback_query(F.data == "noop")
async def noop(callback: CallbackQuery):
    await callback.answer()


# ============================================================
# ADD TASK FSM
# ============================================================

@dp.message(F.text == "➕ Add Task")
async def add_task(message: Message, state: FSMContext):

    await message.answer("Send task text")

    await state.set_state(TaskState.waiting_for_task)


@dp.message(TaskState.waiting_for_task)
async def save_task(message: Message, state: FSMContext):

    session = get_session(message.from_user.id)

    session.todo_list.append(
        TodoTask(text=message.text)
    )

    await message.answer("Task added")

    await state.clear()


# ============================================================
# SETTINGS FSM
# ============================================================

@dp.message(F.text == "⚙️ Settings")
async def settings(message: Message, state: FSMContext):

    await message.answer("Send work break minutes\nExample: 25 5")

    await state.set_state(SettingsState.waiting_for_time)


@dp.message(SettingsState.waiting_for_time)
async def save_settings(message: Message, state: FSMContext):

    session = get_session(message.from_user.id)

    try:

        work, br = map(int, message.text.split())

        session.work_seconds = work * 60
        session.break_seconds = br * 60

        await message.answer("Saved")

        await state.clear()

    except:

        await message.answer("Invalid format")


@dp.callback_query(F.data.startswith("habit:"))
async def habit_click(callback: CallbackQuery):

    user_id = callback.from_user.id
    session = get_session(user_id)

    habit = callback.data.split(":")[1]
    today = date.today().isoformat()

    history = session.habits_history.setdefault(habit, [])

    if today in history:
        history.remove(today)
    else:
        history.append(today)

    update_streaks(session)

    await callback.answer()

    await callback.message.edit_reply_markup(
        reply_markup=build_habits_keyboard(user_id)
    )


# ============================================================
# MAIN
# ============================================================

async def main():

    await load_data()

    asyncio.create_task(autosave_loop())
    asyncio.create_task(idle_reminder_loop())  # <-- добавляем
    await dp.start_polling(bot)


if __name__ == "__main__":

    asyncio.run(main())