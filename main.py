import os
import asyncio
import random
import string
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel
from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart
from aiogram.types import WebAppInfo, InlineKeyboardMarkup, InlineKeyboardButton
from database import init_db, get_pool

BOT_TOKEN = os.getenv("BOT_TOKEN")
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://your-app.onrender.com")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO users (tg_id, full_name, username)
            VALUES ($1, $2, $3)
            ON CONFLICT (tg_id) DO UPDATE SET full_name = $2, username = $3
        """, message.from_user.id, message.from_user.full_name, message.from_user.username or "")

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="🏠 Kvartira 2.0 ni ochish",
            web_app=WebAppInfo(url=WEBAPP_URL)
        )
    ]])
    await message.answer(
        f"Salom, <b>{message.from_user.first_name}</b>! 👋\n\n"
        "Kvartira Bot 2.0 ga xush kelibsiz. Barcha navbatlar, bozorlik ro‘yxati va anonim shikoyatlar quyidagi ilova ichida.\n\n"
        "👨‍💻 Yaratuvchi: @Abdullayev24",
        parse_mode="HTML",
        reply_markup=kb
    )

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    polling_task = asyncio.create_task(dp.start_polling(bot, handle_signals=False))
    yield
    polling_task.cancel()
    await bot.session.close()

app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")

@app.get("/")
async def serve_app():
    return FileResponse("static/index.html")

# Render muzlab qolmasligi uchun (UptimeRobot / Cron-job shu manzilni ping qiladi)
@app.get("/ping")
async def ping():
    return {"status": "alive", "bot": "Kvartira 2.0"}

# --- API MODELLARI ---
class RoomCreate(BaseModel):
    name: str
    tg_id: int
    full_name: str = ""

class RoomJoin(BaseModel):
    code: str
    tg_id: int
    full_name: str = ""

class MemberAdd(BaseModel):
    room_code: str
    name: str
    photo_url: str = ""

class TaskAdd(BaseModel):
    room_code: str
    title: str

class ShiftReq(BaseModel):
    room_code: str
    category: str  # cooking, grocery, cleaning

class ComplaintReq(BaseModel):
    room_code: str
    text: str

# --- API YO'LLARI ---
@app.get("/api/user/{tg_id}")
async def get_user_state(tg_id: int):
    pool = await get_pool()
    async with pool.acquire() as conn:
        user = await conn.fetchrow("SELECT * FROM users WHERE tg_id = $1", tg_id)
        if not user or not user["room_code"]:
            return {"has_room": False}
        return await build_room_data(conn, user["room_code"], tg_id)

async def build_room_data(conn, code: str, tg_id: int):
    room = await conn.fetchrow("SELECT * FROM rooms WHERE code = $1", code)
    if not room:
        return {"has_room": False}

    members = await conn.fetch("SELECT * FROM members WHERE room_code = $1 ORDER BY position, id", code)
    cleaning_tasks = await conn.fetch("SELECT * FROM cleaning_tasks WHERE room_code = $1 ORDER BY position, id", code)
    groceries = await conn.fetch("SELECT * FROM grocery_items WHERE room_code = $1 ORDER BY id DESC", code)
    room_users = await conn.fetch("SELECT tg_id, full_name, username FROM users WHERE room_code = $1", code)

    m_list = [dict(m) for m in members]
    c_list = [dict(c) for c in cleaning_tasks]

    # TEPADAN PASTGA NAVBAT FORMULASI (1 -> 2 -> 3)
    today_cooking = m_list[room["cooking_offset"] % len(m_list)] if m_list else None
    today_grocery = m_list[room["grocery_offset"] % len(m_list)] if m_list else None

    # Uborka taqsimoti: 1-ishni qilgan odam keyingi safar 2-ishni qiladi (i + offset)
    cleaning_schedule = []
    if m_list and c_list:
        for i, m in enumerate(m_list):
            task_idx = (i + room["cleaning_offset"]) % len(c_list)
            cleaning_schedule.append({
                "member": m,
                "task": c_list[task_idx]["title"],
                "task_num": task_idx + 1
            })

    return {
        "has_room": True,
        "is_admin": (room["admin_tg_id"] == tg_id),
        "room": dict(room),
        "members": m_list,
        "cleaning_tasks": c_list,
        "groceries": [dict(g) for g in groceries],
        "today_cooking": today_cooking,
        "today_grocery": today_grocery,
        "cleaning_schedule": cleaning_schedule,
        "users": [dict(u) for u in room_users]
    }

@app.post("/api/room/create")
async def create_room(req: RoomCreate):
    code = "KV-" + "".join(random.choices(string.digits, k=4))
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO rooms (code, name, admin_tg_id) VALUES ($1, $2, $3)",
            code, req.name, req.tg_id
        )
        await conn.execute("""
            INSERT INTO users (tg_id, full_name, room_code) VALUES ($1, $2, $3)
            ON CONFLICT (tg_id) DO UPDATE SET room_code = $3
        """, req.tg_id, req.full_name, code)
        return await build_room_data(conn, code, req.tg_id)

@app.post("/api/room/join")
async def join_room(req: RoomJoin):
    code = req.code.strip().upper()
    pool = await get_pool()
    async with pool.acquire() as conn:
        room = await conn.fetchrow("SELECT * FROM rooms WHERE code = $1", code)
        if not room:
            raise HTTPException(status_code=404, detail="Bunday kvartira kodi topilmadi!")
        await conn.execute("""
            INSERT INTO users (tg_id, full_name, room_code) VALUES ($1, $2, $3)
            ON CONFLICT (tg_id) DO UPDATE SET room_code = $3
        """, req.tg_id, req.full_name, code)
        return await build_room_data(conn, code, req.tg_id)

@app.post("/api/member/add")
async def add_member(req: MemberAdd):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO members (room_code, name, photo_url) VALUES ($1, $2, $3)",
            req.room_code, req.name, req.photo_url
        )
    return {"ok": True}

@app.delete("/api/member/{member_id}")
async def delete_member(member_id: int):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM members WHERE id = $1", member_id)
    return {"ok": True}

@app.post("/api/cleaning/add")
async def add_cleaning(req: TaskAdd):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO cleaning_tasks (room_code, title) VALUES ($1, $2)",
            req.room_code, req.title
        )
    return {"ok": True}

@app.delete("/api/cleaning/{task_id}")
async def delete_cleaning(task_id: int):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM cleaning_tasks WHERE id = $1", task_id)
    return {"ok": True}

@app.post("/api/grocery/add")
async def add_grocery(req: TaskAdd):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO grocery_items (room_code, title) VALUES ($1, $2)",
            req.room_code, req.title
        )
    return {"ok": True}

@app.post("/api/grocery/toggle/{item_id}")
async def toggle_grocery(item_id: int):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("UPDATE grocery_items SET is_done = NOT is_done WHERE id = $1", item_id)
    return {"ok": True}

@app.delete("/api/grocery/{item_id}")
async def delete_grocery(item_id: int):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM grocery_items WHERE id = $1", item_id)
    return {"ok": True}

# Navbatni pastga surish (+1)
@app.post("/api/shift")
async def shift_rotation(req: ShiftReq):
    col_map = {
        "cooking": "cooking_offset",
        "grocery": "grocery_offset",
        "cleaning": "cleaning_offset"
    }
    col = col_map.get(req.category)
    if not col:
        raise HTTPException(status_code=400, detail="Noto'g'ri kategoriya")
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(f"UPDATE rooms SET {col} = {col} + 1 WHERE code = $1", req.room_code)
    return {"ok": True}

# Anonim shikoyat yuborish
@app.post("/api/complaint")
async def send_complaint(req: ComplaintReq):
    pool = await get_pool()
    async with pool.acquire() as conn:
        users = await conn.fetch("SELECT tg_id FROM users WHERE room_code = $1", req.room_code)
    
    msg_text = (
        "🕵️‍♂️ <b>ANONIM SHIKOYAT / TAKLIF</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"{req.text}\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "<i>Kim yuborgani sir saqlanadi.</i>"
    )
    sent = 0
    for u in users:
        try:
            await bot.send_message(u["tg_id"], msg_text, parse_mode="HTML")
            sent += 1
        except Exception:
            pass
    return {"ok": True, "sent": sent}
