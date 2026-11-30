import os
import asyncio
import random
import string
from datetime import datetime, timezone, timedelta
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
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "2424")
UZ_TZ = timezone(timedelta(hours=5))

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
            text="🏠 Kvartira 3.1 ni ochish",
            web_app=WebAppInfo(url=WEBAPP_URL)
        )
    ]])
    await message.answer(
        f"Salom, <b>{message.from_user.first_name}</b>! 👋\n\n"
        "<b>Kvartira Bot 3.1</b> — talabalar va do‘stlar uchun aqlli boshqaruv tizimi.\n\n"
        "✨ Ovqat, haftalik produkta va uborka navbatlari\n"
        "🔀 Har bir vazifa uchun alohida ketma-ketlik\n"
        "🏆 Ball va reyting podiumi\n"
        "🕵️‍♂️ Anonim fikr va takliflar\n\n"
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
    return FileResponse(
        "static/index.html",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"}
    )

@app.get("/ping")
async def ping():
    now_uz = datetime.now(UZ_TZ).strftime("%Y-%m-%d %H:%M:%S")
    return {"status": "alive", "bot": "Kvartira 3.1", "uz_time": now_uz}

# --- MODELLAR ---
class RoomCreate(BaseModel):
    name: str
    tg_id: int
    full_name: str = ""

class RoomJoin(BaseModel):
    code: str
    tg_id: int
    full_name: str = ""

class RoomLeave(BaseModel):
    tg_id: int

class MemberAdd(BaseModel):
    room_code: str
    name: str
    photo_url: str = ""

class TaskAdd(BaseModel):
    room_code: str
    title: str

class ShiftReq(BaseModel):
    room_code: str
    category: str

class MoveQueueReq(BaseModel):
    room_code: str
    category: str   # cooking, grocery, cleaning
    member_id: int
    direction: int  # -1 (tepaga) yoki +1 (pastga)

class MoveCleaningTaskReq(BaseModel):
    room_code: str
    task_id: int
    direction: int  # -1 (tepaga) yoki +1 (pastga)

class CompleteTaskReq(BaseModel):
    room_code: str
    member_id: int
    category: str
    task_title: str
    points: int = 10

class AdminAuthReq(BaseModel):
    room_code: str
    password: str

class ResetPointsReq(BaseModel):
    room_code: str
    password: str

class ComplaintReq(BaseModel):
    room_code: str
    text: str

# --- YORDAMCHI FUNKSIYA ---
async def build_room_data(conn, code: str, tg_id: int):
    room = await conn.fetchrow("SELECT * FROM rooms WHERE code = $1", code)
    if not room:
        return {"has_room": False}

    members = await conn.fetch("SELECT * FROM members WHERE room_code = $1 ORDER BY position, id", code)
    cleaning_tasks = await conn.fetch("SELECT * FROM cleaning_tasks WHERE room_code = $1 ORDER BY position, id", code)
    groceries = await conn.fetch("SELECT * FROM grocery_items WHERE room_code = $1 ORDER BY is_done ASC, id DESC", code)
    recent_logs = await conn.fetch(
        """
        SELECT id, member_name, category, task_title, points,
               TO_CHAR(created_at AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Tashkent', 'DD.MM HH24:MI') AS time
        FROM task_logs
        WHERE room_code = $1
        ORDER BY id DESC
        LIMIT 20
        """,
        code
    )
    today_done_count = await conn.fetchval(
        """
        SELECT COUNT(*) FROM task_logs
        WHERE room_code = $1
          AND (created_at AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Tashkent')::date
              = (NOW() AT TIME ZONE 'Asia/Tashkent')::date
        """,
        code
    )

    m_list = [dict(m) for m in members]
    c_list = [dict(c) for c in cleaning_tasks]
    g_list = [dict(g) for g in groceries]

    leaderboard = sorted(m_list, key=lambda x: (x.get("points") or 0, -x["id"]), reverse=True)

    # Har bir vazifa uchun ALOHIDA tartiblangan ro'yxatlar
    cooking_base = sorted(m_list, key=lambda x: (x.get("cooking_pos") or 0, x["id"]))
    grocery_base = sorted(m_list, key=lambda x: (x.get("grocery_pos") or 0, x["id"]))
    cleaning_base = sorted(m_list, key=lambda x: (x.get("cleaning_pos") or 0, x["id"]))

    cooking_queue = []
    grocery_queue = []
    if m_list:
        n = len(m_list)
        c_off = room["cooking_offset"] % n
        g_off = room["grocery_offset"] % n
        cooking_queue = [cooking_base[(c_off + i) % n] for i in range(n)]
        grocery_queue = [grocery_base[(g_off + i) % n] for i in range(n)]

    today_cooking = cooking_queue[0] if cooking_queue else None
    next_cooking = cooking_queue[1] if len(cooking_queue) > 1 else None
    today_grocery = grocery_queue[0] if grocery_queue else None
    next_grocery = grocery_queue[1] if len(grocery_queue) > 1 else None

    # Uborka taqsimoti (cleaning_base tartibida pastga suriladi)
    cleaning_schedule = []
    if cleaning_base and c_list:
        for i, m in enumerate(cleaning_base):
            task_idx = (i + room["cleaning_offset"]) % len(c_list)
            cleaning_schedule.append({
                "member": m,
                "task": c_list[task_idx]["title"],
                "task_num": task_idx + 1
            })

    return {
        "has_room": True,
        "room": dict(room),
        "members": m_list,
        "leaderboard": leaderboard,
        "cleaning_tasks": c_list,
        "groceries": g_list,
        "today_cooking": today_cooking,
        "next_cooking": next_cooking,
        "today_grocery": today_grocery,
        "next_grocery": next_grocery,
        "cooking_queue": cooking_queue,
        "grocery_queue": grocery_queue,
        "cleaning_queue": cleaning_base,
        "cleaning_schedule": cleaning_schedule,
        "recent_logs": [dict(l) for l in recent_logs],
        "today_done_count": today_done_count or 0
    }

# --- API YO'LLARI ---
@app.get("/api/user/{tg_id}")
async def get_user_state(tg_id: int):
    pool = await get_pool()
    async with pool.acquire() as conn:
        user = await conn.fetchrow("SELECT * FROM users WHERE tg_id = $1", tg_id)
        if not user or not user["room_code"]:
            return {"has_room": False}
        return await build_room_data(conn, user["room_code"], tg_id)

@app.post("/api/room/create")
async def create_room(req: RoomCreate):
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Kvartira nomini kiriting!")
    code = "KV-" + "".join(random.choices(string.digits, k=4))
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO rooms (code, name, admin_tg_id) VALUES ($1, $2, $3)",
            code, name, req.tg_id
        )
        await conn.execute("""
            INSERT INTO users (tg_id, full_name, room_code) VALUES ($1, $2, $3)
            ON CONFLICT (tg_id) DO UPDATE SET full_name = $2, room_code = $3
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
            ON CONFLICT (tg_id) DO UPDATE SET full_name = $2, room_code = $3
        """, req.tg_id, req.full_name, code)
        return await build_room_data(conn, code, req.tg_id)

@app.post("/api/room/leave")
async def leave_room(req: RoomLeave):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("UPDATE users SET room_code = NULL WHERE tg_id = $1", req.tg_id)
    return {"ok": True}

@app.post("/api/member/add")
async def add_member(req: MemberAdd):
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Ism kiriting!")
    pool = await get_pool()
    async with pool.acquire() as conn:
        mx = await conn.fetchrow("""
            SELECT COALESCE(MAX(cooking_pos), 0) + 1 AS cp,
                   COALESCE(MAX(grocery_pos), 0) + 1 AS gp,
                   COALESCE(MAX(cleaning_pos), 0) + 1 AS clp
            FROM members WHERE room_code = $1
        """, req.room_code)
        await conn.execute(
            """
            INSERT INTO members (room_code, name, photo_url, points, cooking_pos, grocery_pos, cleaning_pos)
            VALUES ($1, $2, $3, 0, $4, $5, $6)
            """,
            req.room_code, name, req.photo_url.strip(), mx["cp"], mx["gp"], mx["clp"]
        )
    return {"ok": True}

@app.delete("/api/member/{member_id}")
async def delete_member(member_id: int):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM members WHERE id = $1", member_id)
    return {"ok": True}

# HAR BIR VAZIFA UCHUN ALOHIDA NAVBAT KETMA-KETLIGINI O'ZGARTIRISH
@app.post("/api/queue/move")
async def move_queue(req: MoveQueueReq):
    col_map = {
        "cooking": ("cooking_pos", "cooking_offset"),
        "grocery": ("grocery_pos", "grocery_offset"),
        "cleaning": ("cleaning_pos", None)
    }
    if req.category not in col_map:
        raise HTTPException(status_code=400, detail="Noto'g'ri kategoriya")

    pos_col, offset_col = col_map[req.category]
    pool = await get_pool()
    async with pool.acquire() as conn:
        room = await conn.fetchrow("SELECT * FROM rooms WHERE code = $1", req.room_code)
        if not room:
            raise HTTPException(status_code=404, detail="Kvartira topilmadi")

        rows = await conn.fetch(
            f"SELECT id FROM members WHERE room_code = $1 ORDER BY {pos_col}, id",
            req.room_code
        )
        ids = [r["id"] for r in rows]
        if len(ids) < 2:
            return {"ok": True}

        # Ovqat va Produkta uchun ko'rinib turgan tartibni olib, shu tartibda almashtiramiz
        if offset_col:
            off = room[offset_col] % len(ids)
            ids = ids[off:] + ids[:off]

        if req.member_id not in ids:
            raise HTTPException(status_code=404, detail="A'zo topilmadi")

        idx = ids.index(req.member_id)
        new_idx = idx + (-1 if req.direction < 0 else 1)
        if 0 <= new_idx < len(ids):
            ids[idx], ids[new_idx] = ids[new_idx], ids[idx]

        async with conn.transaction():
            for order_num, mid in enumerate(ids, start=1):
                await conn.execute(f"UPDATE members SET {pos_col} = $1 WHERE id = $2", order_num, mid)
            if offset_col:
                await conn.execute(f"UPDATE rooms SET {offset_col} = 0 WHERE code = $1", req.room_code)

    return {"ok": True}

@app.post("/api/cleaning/add")
async def add_cleaning(req: TaskAdd):
    title = req.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Ish nomini kiriting!")
    pool = await get_pool()
    async with pool.acquire() as conn:
        next_pos = await conn.fetchval(
            "SELECT COALESCE(MAX(position), 0) + 1 FROM cleaning_tasks WHERE room_code = $1",
            req.room_code
        )
        await conn.execute(
            "INSERT INTO cleaning_tasks (room_code, title, position) VALUES ($1, $2, $3)",
            req.room_code, title, next_pos
        )
    return {"ok": True}

@app.post("/api/cleaning/move")
async def move_cleaning_task(req: MoveCleaningTaskReq):
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id FROM cleaning_tasks WHERE room_code = $1 ORDER BY position, id",
            req.room_code
        )
        ids = [r["id"] for r in rows]
        if len(ids) < 2 or req.task_id not in ids:
            return {"ok": True}
        idx = ids.index(req.task_id)
        new_idx = idx + (-1 if req.direction < 0 else 1)
        if 0 <= new_idx < len(ids):
            ids[idx], ids[new_idx] = ids[new_idx], ids[idx]
        async with conn.transaction():
            for order_num, tid in enumerate(ids, start=1):
                await conn.execute("UPDATE cleaning_tasks SET position = $1 WHERE id = $2", order_num, tid)
    return {"ok": True}

@app.delete("/api/cleaning/{task_id}")
async def delete_cleaning(task_id: int):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM cleaning_tasks WHERE id = $1", task_id)
    return {"ok": True}

@app.post("/api/grocery/add")
async def add_grocery(req: TaskAdd):
    title = req.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Mahsulot nomini kiriting!")
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO grocery_items (room_code, title) VALUES ($1, $2)",
            req.room_code, title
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

@app.post("/api/grocery/clear_done/{room_code}")
async def clear_done_groceries(room_code: str):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM grocery_items WHERE room_code = $1 AND is_done = TRUE", room_code)
    return {"ok": True}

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

@app.post("/api/task/complete")
async def complete_task(req: CompleteTaskReq):
    pool = await get_pool()
    async with pool.acquire() as conn:
        member = await conn.fetchrow("SELECT name FROM members WHERE id = $1", req.member_id)
        if not member:
            raise HTTPException(status_code=404, detail="A'zo topilmadi")
        await conn.execute(
            "UPDATE members SET points = COALESCE(points, 0) + $1 WHERE id = $2",
            req.points, req.member_id
        )
        await conn.execute(
            "INSERT INTO task_logs (room_code, member_id, member_name, category, task_title, points) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            req.room_code, req.member_id, member["name"], req.category, req.task_title, req.points
        )
        if req.category == "cooking":
            await conn.execute("UPDATE rooms SET cooking_offset = cooking_offset + 1 WHERE code = $1", req.room_code)
        elif req.category == "grocery":
            await conn.execute("UPDATE rooms SET grocery_offset = grocery_offset + 1 WHERE code = $1", req.room_code)
    return {"ok": True}

@app.post("/api/admin/data")
async def admin_data(req: AdminAuthReq):
    if req.password.strip() != ADMIN_PASSWORD:
        raise HTTPException(status_code=403, detail="Parol noto'g'ri!")
    pool = await get_pool()
    async with pool.acquire() as conn:
        users = await conn.fetch("SELECT tg_id, full_name, username FROM users WHERE room_code = $1", req.room_code)
        stats = await conn.fetch(
            """
            SELECT category, COUNT(*) AS cnt, COALESCE(SUM(points), 0) AS pts
            FROM task_logs
            WHERE room_code = $1
            GROUP BY category
            """,
            req.room_code
        )
        total_tasks = await conn.fetchval("SELECT COUNT(*) FROM task_logs WHERE room_code = $1", req.room_code)
    return {
        "ok": True,
        "users": [dict(u) for u in users],
        "stats": [dict(s) for s in stats],
        "total_tasks": total_tasks or 0
    }

@app.post("/api/admin/reset_points")
async def reset_points(req: ResetPointsReq):
    if req.password.strip() != ADMIN_PASSWORD:
        raise HTTPException(status_code=403, detail="Parol noto'g'ri!")
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("UPDATE members SET points = 0 WHERE room_code = $1", req.room_code)
        await conn.execute("DELETE FROM task_logs WHERE room_code = $1", req.room_code)
    return {"ok": True}

@app.post("/api/complaint")
async def send_complaint(req: ComplaintReq):
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Xabar matnini yozing!")
    pool = await get_pool()
    async with pool.acquire() as conn:
        users = await conn.fetch("SELECT tg_id FROM users WHERE room_code = $1", req.room_code)
    
    msg_text = (
        "🕵️‍♂️ <b>ANONIM SHIKOYAT / TAKLIF</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"{text}\n"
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
