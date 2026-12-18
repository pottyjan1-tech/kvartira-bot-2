import os
import asyncio
import random
import string
import logging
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

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("kvartira")

BOT_TOKEN = os.getenv("BOT_TOKEN")
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://your-app.onrender.com")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "2424")
UZ_TZ = timezone(timedelta(hours=5))

WEEKDAYS_UZ = ["Dushanba", "Seshanba", "Chorshanba", "Payshanba", "Juma", "Shanba", "Yakshanba"]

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
            text="🎄 Kvartira 4.1 — Yangi Yil",
            web_app=WebAppInfo(url=WEBAPP_URL)
        )
    ]])
    await message.answer(
        f"Salom, <b>{message.from_user.first_name}</b>! 🎄❄️\n\n"
        "<b>Kvartira Bot 4.1 (Yangi Yil 2027)</b> — zamonaviy va bayramona kvartira boshqaruv tizimi.\n\n"
        "✨ Ovqat va uborka uchun 4, 5, 6 yoki 7 kunlik aniq avtomatik jadval\n"
        "👑 Boss boshqaruvi (faqat Boss navbatlarni o'zgartira oladi)\n"
        "📊 To'liq statistika va reyting podiumi\n"
        "🏠 A'zolar profili hamda Kvda / Uyiga qaytgan holati\n"
        "🎵 Qor, archalar va Yangi Yil musiqasi\n\n"
        "👨‍💻 Yaratuvchi: @Abdullayev24",
        parse_mode="HTML",
        reply_markup=kb
    )


# --- YORDAMCHI FUNKSIYALAR ---
def parse_days(days_str: str, default: list[int]) -> list[int]:
    if not days_str:
        return default
    try:
        res = sorted({int(x.strip()) for x in str(days_str).split(",") if x.strip().isdigit() and 0 <= int(x.strip()) <= 6})
        return res if res else default
    except Exception:
        return default


def get_next_active_day_info(today, active_days: list[int]):
    """Bugundan boshlab eng yaqin faol kunni qaytaradi (0 = bugun)."""
    for d in range(7):
        cand = today + timedelta(days=d)
        if cand.weekday() in active_days:
            return d, cand
    return 0, today


def get_next_shift_date(today, active_days: list[int]):
    """Keyingi avtomatik siljish (yarim tun 00:00) qachon sodir bo'lishini hisoblaydi."""
    for d in range(7):
        cand = today + timedelta(days=d)
        if cand.weekday() in active_days:
            # Shu faol kun tugab, ertasi kuni 00:00 da siljiydi
            return cand + timedelta(days=1)
    return today + timedelta(days=1)


async def verify_boss(conn, room_code: str, tg_id: int):
    room = await conn.fetchrow("SELECT admin_tg_id, boss_tg_id FROM rooms WHERE code = $1", room_code)
    if not room:
        raise HTTPException(status_code=404, detail="Kvartira topilmadi!")
    boss_id = room["boss_tg_id"] or room["admin_tg_id"]
    if tg_id != boss_id:
        raise HTTPException(status_code=403, detail="👑 Bu amalni faqat saylangan Boss bajara oladi!")
    return room


# --- AVTOMATIK KUNLIK / HAFTALIK NAVBATNI TEKSHIRISH ---
async def sync_auto_rotations(conn, room):
    room = dict(room)
    today = datetime.now(UZ_TZ).date()
    current_monday = today - timedelta(days=today.weekday())

    c_off = room.get("cooking_offset") or 0
    g_off = room.get("grocery_offset") or 0
    cl_off = room.get("cleaning_offset") or 0

    c_round = room.get("cooking_round") or 1
    g_round = room.get("grocery_round") or 1
    cl_round = room.get("cleaning_round") or 1

    last_c = room.get("last_cooking_date")
    last_g = room.get("last_grocery_monday")
    last_cl_mon = room.get("last_cleaning_monday")
    last_cl_date = room.get("last_cleaning_date")

    cooking_days = parse_days(room.get("cooking_days"), [0, 1, 2, 3, 4, 5])
    cleaning_days = parse_days(room.get("cleaning_days"), [1])

    changed = False

    # 1. OVQAT — faqat belgilangan cooking_days kunlari o'tganda avtomatik siljiydi
    if last_c is None:
        last_c = today
        changed = True
    elif today > last_c:
        curr = last_c
        active_days_passed = 0
        while curr < today:
            if curr.weekday() in cooking_days:
                active_days_passed += 1
            curr += timedelta(days=1)
        if active_days_passed > 0:
            c_off += active_days_passed
            c_round += active_days_passed
        last_c = today
        changed = True

    # 2. PRODUKTA — haftalik, har Dushanba kuni avtomatik siljiydi
    if last_g is None:
        last_g = current_monday
        changed = True
    elif current_monday > last_g:
        weeks_passed = (current_monday - last_g).days // 7
        if weeks_passed > 0:
            g_off += weeks_passed
            g_round += weeks_passed
            last_g = current_monday
            changed = True

    # 3. UBORKA — ENDI belgilangan cleaning_days kunlari o'tganda avtomatik siljiydi!
    if last_cl_date is None:
        last_cl_date = today
        last_cl_mon = current_monday
        changed = True
    elif today > last_cl_date:
        curr = last_cl_date
        cl_days_passed = 0
        while curr < today:
            if curr.weekday() in cleaning_days:
                cl_days_passed += 1
            curr += timedelta(days=1)
        if cl_days_passed > 0:
            cl_off += cl_days_passed
            cl_round += cl_days_passed
        last_cl_date = today
        last_cl_mon = current_monday
        changed = True

    if changed:
        await conn.execute(
            """
            UPDATE rooms
            SET cooking_offset = $1,
                grocery_offset = $2,
                cleaning_offset = $3,
                cooking_round = $4,
                grocery_round = $5,
                cleaning_round = $6,
                last_cooking_date = $7,
                last_grocery_monday = $8,
                last_cleaning_monday = $9,
                last_cleaning_date = $10
            WHERE code = $11
            """,
            c_off, g_off, cl_off,
            c_round, g_round, cl_round,
            last_c, last_g, last_cl_mon, last_cl_date,
            room["code"]
        )
        updated = await conn.fetchrow("SELECT * FROM rooms WHERE code = $1", room["code"])
        return dict(updated)

    return room


async def midnight_rotation_loop():
    """Har kuni Toshkent vaqti bilan 00:00:10 da barcha xonalar navbatini avtomatik yangilaydi."""
    while True:
        try:
            now_uz = datetime.now(UZ_TZ)
            next_midnight = (now_uz + timedelta(days=1)).replace(hour=0, minute=0, second=10, microsecond=0)
            wait_sec = max(60.0, (next_midnight - now_uz).total_seconds())
            await asyncio.sleep(wait_sec)
            pool = await get_pool()
            if pool:
                async with pool.acquire() as conn:
                    rooms = await conn.fetch("SELECT * FROM rooms")
                    for r in rooms:
                        await sync_auto_rotations(conn, r)
                logger.info("Yarim tun avtomatik navbat yangilanishi yakunlandi (%s ta xona)", len(rooms))
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("midnight_rotation_loop xatoligi: %s", exc)
            await asyncio.sleep(300)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    polling_task = asyncio.create_task(dp.start_polling(bot, handle_signals=False))
    rotation_task = asyncio.create_task(midnight_rotation_loop())
    yield
    rotation_task.cancel()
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
    return {"status": "alive", "bot": "Kvartira 4.1", "uz_time": now_uz}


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
    tg_id: int = 0

class MemberPhotoUpdate(BaseModel):
    member_id: int
    photo_url: str

class MemberStatusUpdate(BaseModel):
    member_id: int
    status: str  # 'in_apt' or 'at_home'

class MemberDeleteReq(BaseModel):
    room_code: str
    tg_id: int = 0

class TaskAdd(BaseModel):
    room_code: str
    title: str
    tg_id: int = 0

class ShiftReq(BaseModel):
    room_code: str
    category: str
    tg_id: int = 0

class MoveQueueReq(BaseModel):
    room_code: str
    category: str
    member_id: int
    direction: int
    tg_id: int = 0

class MoveCleaningTaskReq(BaseModel):
    room_code: str
    task_id: int
    direction: int
    tg_id: int = 0

class DeleteCleaningReq(BaseModel):
    room_code: str
    tg_id: int = 0

class CompleteTaskReq(BaseModel):
    room_code: str
    member_id: int
    category: str
    task_title: str
    points: int = 10

class ScheduleSettingsReq(BaseModel):
    room_code: str
    tg_id: int = 0
    cooking_days: list[int]
    cleaning_days: list[int]

class SetBossReq(BaseModel):
    room_code: str
    new_boss_tg_id: int
    tg_id: int = 0
    password: str = ""

class AdminAuthReq(BaseModel):
    room_code: str
    password: str

class ResetPointsReq(BaseModel):
    room_code: str
    password: str

class ComplaintReq(BaseModel):
    room_code: str
    text: str


async def build_room_data(conn, code: str, tg_id: int):
    room_row = await conn.fetchrow("SELECT * FROM rooms WHERE code = $1", code)
    if not room_row:
        return {"has_room": False}

    room = await sync_auto_rotations(conn, room_row)

    today = datetime.now(UZ_TZ).date()
    current_monday = today - timedelta(days=today.weekday())
    days_until_monday = (7 - today.weekday()) % 7

    cooking_days = parse_days(room.get("cooking_days"), [0, 1, 2, 3, 4, 5])
    cleaning_days = parse_days(room.get("cleaning_days"), [1])

    c_round = room.get("cooking_round") or 1
    g_round = room.get("grocery_round") or 1
    cl_round = room.get("cleaning_round") or 1

    cook_cycle_key = f"cook:{c_round}"
    groc_cycle_key = f"groc:{g_round}"
    clean_cycle_key = f"clean:{cl_round}"

    boss_tg_id = room["boss_tg_id"] or room["admin_tg_id"]
    is_boss = (tg_id == boss_tg_id)

    members = await conn.fetch("SELECT * FROM members WHERE room_code = $1 ORDER BY position, id", code)
    cleaning_tasks = await conn.fetch("SELECT * FROM cleaning_tasks WHERE room_code = $1 ORDER BY position, id", code)
    groceries = await conn.fetch("SELECT * FROM grocery_items WHERE room_code = $1 ORDER BY is_done ASC, id DESC", code)
    room_users = await conn.fetch("SELECT tg_id, full_name, username FROM users WHERE room_code = $1 ORDER BY joined_at", code)

    recent_logs = await conn.fetch(
        """
        SELECT id, member_id, member_name, category, task_title, points,
               TO_CHAR(created_at AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Tashkent', 'DD.MM HH24:MI') AS time
        FROM task_logs
        WHERE room_code = $1
        ORDER BY id DESC
        LIMIT 25
        """,
        code
    )
    today_done_count = await conn.fetchval(
        """
        SELECT COUNT(*) FROM task_logs
        WHERE room_code = $1
          AND (created_at AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Tashkent')::date = $2
        """,
        code, today
    )

    # Har bir a'zo bo'yicha statistika
    member_stat_rows = await conn.fetch(
        """
        SELECT member_id, category, COUNT(*) AS cnt, COALESCE(SUM(points), 0) AS pts
        FROM task_logs
        WHERE room_code = $1
        GROUP BY member_id, category
        """,
        code
    )
    member_stats = {}
    room_totals = {"cooking": 0, "grocery": 0, "cleaning": 0, "total": 0}
    for r in member_stat_rows:
        mid = r["member_id"]
        cat = r["category"]
        cnt = r["cnt"]
        if mid not in member_stats:
            member_stats[mid] = {"cooking": 0, "grocery": 0, "cleaning": 0, "total": 0}
        if cat in member_stats[mid]:
            member_stats[mid][cat] = cnt
            member_stats[mid]["total"] += cnt
            room_totals[cat] += cnt
            room_totals["total"] += cnt

    # AYNAN JORIY ROUND (cycle_key) bo'yicha bajarilganlar!
    # Yangi vazifa kelganda yoki navbat surilganda round oshadi — hech qachon eski "Bajarildi" qolib ketmaydi!
    done_cooking_rows = await conn.fetch(
        "SELECT DISTINCT member_id FROM task_logs WHERE room_code = $1 AND category = 'cooking' AND cycle_key = $2",
        code, cook_cycle_key
    )
    done_grocery_rows = await conn.fetch(
        "SELECT DISTINCT member_id FROM task_logs WHERE room_code = $1 AND category = 'grocery' AND cycle_key = $2",
        code, groc_cycle_key
    )
    done_cleaning_rows = await conn.fetch(
        "SELECT DISTINCT member_id FROM task_logs WHERE room_code = $1 AND category = 'cleaning' AND cycle_key = $2",
        code, clean_cycle_key
    )

    done_cooking_ids = [r["member_id"] for r in done_cooking_rows]
    done_grocery_ids = [r["member_id"] for r in done_grocery_rows]
    done_cleaning_ids = [r["member_id"] for r in done_cleaning_rows]

    m_list = [dict(m) for m in members]
    for m in m_list:
        m["status"] = m.get("status") or "in_apt"
        m["stats"] = member_stats.get(m["id"], {"cooking": 0, "grocery": 0, "cleaning": 0, "total": 0})

    c_list = [dict(c) for c in cleaning_tasks]
    g_list = [dict(g) for g in groceries]

    leaderboard = sorted(m_list, key=lambda x: (x.get("points") or 0, -x["id"]), reverse=True)

    cooking_base = sorted(m_list, key=lambda x: (x.get("cooking_pos") or 0, x["id"]))
    grocery_base = sorted(m_list, key=lambda x: (x.get("grocery_pos") or 0, x["id"]))
    cleaning_base = sorted(m_list, key=lambda x: (x.get("cleaning_pos") or 0, x["id"]))

    cooking_queue = []
    grocery_queue = []
    if m_list:
        n = len(m_list)
        c_off = (room.get("cooking_offset") or 0) % n
        g_off = (room.get("grocery_offset") or 0) % n
        cooking_queue = [cooking_base[(c_off + i) % n] for i in range(n)]
        grocery_queue = [grocery_base[(g_off + i) % n] for i in range(n)]

    is_cooking_today = today.weekday() in cooking_days
    is_cleaning_today = today.weekday() in cleaning_days

    days_until_cooking, next_cooking_date = get_next_active_day_info(today, cooking_days)
    days_until_cleaning, next_cleaning_date = get_next_active_day_info(today, cleaning_days)

    next_cook_shift = get_next_shift_date(today, cooking_days)
    next_clean_shift = get_next_shift_date(today, cleaning_days)

    today_cooking = cooking_queue[0] if cooking_queue else None
    next_cooking = cooking_queue[1] if len(cooking_queue) > 1 else None
    today_grocery = grocery_queue[0] if grocery_queue else None
    next_grocery = grocery_queue[1] if len(grocery_queue) > 1 else None

    # UBORKA TAQSIMOTI — TEPADAN PASTGA (i - cleaning_offset)!
    cleaning_schedule = []
    if cleaning_base and c_list:
        cl_off = room.get("cleaning_offset") or 0
        for i, m in enumerate(cleaning_base):
            task_idx = (i - cl_off) % len(c_list)
            cleaning_schedule.append({
                "member": m,
                "task": c_list[task_idx]["title"],
                "task_num": task_idx + 1
            })

    # Har bir a'zo uchun shaxsiy navbat kunlarini hisoblash
    member_schedules = {}
    if m_list:
        cook_dates = {}
        sim_idx = 0
        for d in range(60):
            cand = today + timedelta(days=d)
            if cand.weekday() in cooking_days:
                person = cooking_queue[sim_idx % len(cooking_queue)]
                pid = person["id"]
                if pid not in cook_dates:
                    cook_dates[pid] = {
                        "days_left": d,
                        "date": cand.strftime("%d.%m"),
                        "weekday": WEEKDAYS_UZ[cand.weekday()]
                    }
                sim_idx += 1
                if len(cook_dates) == len(cooking_queue):
                    break

        # Produkta: haftalik Dushanba hisobi (to'g'rilangan formula!)
        groc_dates = {}
        for idx, person in enumerate(grocery_queue):
            if today.weekday() == 0:
                d_left = idx * 7
                cand = today + timedelta(days=d_left)
            else:
                if idx == 0:
                    d_left = 0
                    cand = current_monday
                else:
                    d_left = days_until_monday + (idx - 1) * 7
                    cand = today + timedelta(days=d_left)
            groc_dates[person["id"]] = {
                "days_left": d_left,
                "date": cand.strftime("%d.%m"),
                "weekday": WEEKDAYS_UZ[cand.weekday()],
                "is_this_week": (idx == 0)
            }

        cl_map = {item["member"]["id"]: item for item in cleaning_schedule}

        for m in m_list:
            mid = m["id"]
            cl_item = cl_map.get(mid)
            member_schedules[str(mid)] = {
                "cooking": cook_dates.get(mid, {"days_left": 0, "date": "-", "weekday": "-"}),
                "grocery": groc_dates.get(mid, {"days_left": 0, "date": "-", "weekday": "-", "is_this_week": False}),
                "cleaning": {
                    "task": cl_item["task"] if cl_item else "Biriktirilmagan",
                    "task_num": cl_item["task_num"] if cl_item else 0,
                    "days_left": days_until_cleaning,
                    "date": next_cleaning_date.strftime("%d.%m"),
                    "weekday": WEEKDAYS_UZ[next_cleaning_date.weekday()]
                }
            }

    boss_user = next((dict(u) for u in room_users if u["tg_id"] == boss_tg_id), None)

    return {
        "has_room": True,
        "room": {
            "code": room["code"],
            "name": room["name"],
            "admin_tg_id": room["admin_tg_id"],
            "boss_tg_id": boss_tg_id,
            "boss_name": boss_user["full_name"] if boss_user else "Admin",
            "cooking_days": cooking_days,
            "cleaning_days": cleaning_days
        },
        "rounds": {
            "cooking": c_round,
            "grocery": g_round,
            "cleaning": cl_round
        },
        "next_cooking_shift_label": f"{WEEKDAYS_UZ[next_cook_shift.weekday()]}, {next_cook_shift.strftime('%d.%m')} 00:00",
        "next_cleaning_shift_label": f"{WEEKDAYS_UZ[next_clean_shift.weekday()]}, {next_clean_shift.strftime('%d.%m')} 00:00",
        "is_boss": is_boss,
        "room_users": [dict(u) for u in room_users],
        "is_cooking_today": is_cooking_today,
        "is_cleaning_today": is_cleaning_today,
        "days_until_monday": days_until_monday,
        "days_until_cooking": days_until_cooking,
        "next_cooking_label": f"{WEEKDAYS_UZ[next_cooking_date.weekday()]}, {next_cooking_date.strftime('%d.%m')}",
        "days_until_cleaning": days_until_cleaning,
        "next_cleaning_label": f"{WEEKDAYS_UZ[next_cleaning_date.weekday()]}, {next_cleaning_date.strftime('%d.%m')}",
        "completed_status": {
            "cooking_ids": done_cooking_ids,
            "grocery_ids": done_grocery_ids,
            "cleaning_ids": done_cleaning_ids
        },
        "members": m_list,
        "member_schedules": member_schedules,
        "room_totals": room_totals,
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
    today = datetime.now(UZ_TZ).date()
    current_monday = today - timedelta(days=today.weekday())
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO rooms (
                code, name, admin_tg_id, boss_tg_id,
                cooking_round, grocery_round, cleaning_round,
                last_cooking_date, last_grocery_monday, last_cleaning_monday, last_cleaning_date
            )
            VALUES ($1, $2, $3, $3, 1, 1, 1, $4, $5, $5, $4)
            """,
            code, name, req.tg_id, today, current_monday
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

@app.post("/api/room/set_boss")
async def set_boss(req: SetBossReq):
    pool = await get_pool()
    async with pool.acquire() as conn:
        room = await conn.fetchrow("SELECT admin_tg_id, boss_tg_id FROM rooms WHERE code = $1", req.room_code)
        if not room:
            raise HTTPException(status_code=404, detail="Kvartira topilmadi!")
        curr_boss = room["boss_tg_id"] or room["admin_tg_id"]
        is_admin_pass = (req.password.strip() == ADMIN_PASSWORD)
        if req.tg_id != curr_boss and not is_admin_pass:
            raise HTTPException(status_code=403, detail="Faqat joriy Boss yoki Admin yangi Boss saylay oladi!")
        await conn.execute("UPDATE rooms SET boss_tg_id = $1 WHERE code = $2", req.new_boss_tg_id, req.room_code)
    return {"ok": True}

@app.post("/api/room/schedule_settings")
async def update_schedule_settings(req: ScheduleSettingsReq):
    if not req.cooking_days or not req.cleaning_days:
        raise HTTPException(status_code=400, detail="Kamida 1 ta kun tanlang!")
    c_str = ",".join(str(d) for d in sorted(set(req.cooking_days)) if 0 <= d <= 6)
    cl_str = ",".join(str(d) for d in sorted(set(req.cleaning_days)) if 0 <= d <= 6)
    today = datetime.now(UZ_TZ).date()
    current_monday = today - timedelta(days=today.weekday())
    pool = await get_pool()
    async with pool.acquire() as conn:
        await verify_boss(conn, req.room_code, req.tg_id)
        await conn.execute(
            """
            UPDATE rooms
            SET cooking_days = $1,
                cleaning_days = $2,
                last_cooking_date = $3,
                last_cleaning_date = $3,
                last_cleaning_monday = $4
            WHERE code = $5
            """,
            c_str, cl_str, today, current_monday, req.room_code
        )
    return {"ok": True}

@app.post("/api/member/add")
async def add_member(req: MemberAdd):
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Ism kiriting!")
    pool = await get_pool()
    async with pool.acquire() as conn:
        await verify_boss(conn, req.room_code, req.tg_id)
        mx = await conn.fetchrow("""
            SELECT COALESCE(MAX(cooking_pos), 0) + 1 AS cp,
                   COALESCE(MAX(grocery_pos), 0) + 1 AS gp,
                   COALESCE(MAX(cleaning_pos), 0) + 1 AS clp
            FROM members WHERE room_code = $1
        """, req.room_code)
        await conn.execute(
            """
            INSERT INTO members (room_code, name, photo_url, points, cooking_pos, grocery_pos, cleaning_pos, status)
            VALUES ($1, $2, $3, 0, $4, $5, $6, 'in_apt')
            """,
            req.room_code, name, req.photo_url.strip(), mx["cp"], mx["gp"], mx["clp"]
        )
    return {"ok": True}

@app.post("/api/member/photo")
async def update_member_photo(req: MemberPhotoUpdate):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE members SET photo_url = $1 WHERE id = $2",
            req.photo_url.strip(), req.member_id
        )
    return {"ok": True}

@app.post("/api/member/status")
async def update_member_status(req: MemberStatusUpdate):
    if req.status not in ("in_apt", "at_home"):
        raise HTTPException(status_code=400, detail="Noto'g'ri holat!")
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE members SET status = $1 WHERE id = $2",
            req.status, req.member_id
        )
    return {"ok": True}

@app.post("/api/member/delete/{member_id}")
async def delete_member_post(member_id: int, req: MemberDeleteReq):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await verify_boss(conn, req.room_code, req.tg_id)
        await conn.execute("DELETE FROM members WHERE id = $1 AND room_code = $2", member_id, req.room_code)
    return {"ok": True}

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
        await verify_boss(conn, req.room_code, req.tg_id)
        room = await conn.fetchrow("SELECT * FROM rooms WHERE code = $1", req.room_code)
        rows = await conn.fetch(
            f"SELECT id FROM members WHERE room_code = $1 ORDER BY {pos_col}, id",
            req.room_code
        )
        ids = [r["id"] for r in rows]
        if len(ids) < 2:
            return {"ok": True}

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
        await verify_boss(conn, req.room_code, req.tg_id)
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
        await verify_boss(conn, req.room_code, req.tg_id)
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

@app.post("/api/cleaning/delete/{task_id}")
async def delete_cleaning_post(task_id: int, req: DeleteCleaningReq):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await verify_boss(conn, req.room_code, req.tg_id)
        await conn.execute("DELETE FROM cleaning_tasks WHERE id = $1 AND room_code = $2", task_id, req.room_code)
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

# NAVBATNI SURISH — FAQAT BOSS! offset ham, round ham +1 oshadi, yangi vazifa darhol toza ochiladi!
@app.post("/api/shift")
async def shift_rotation(req: ShiftReq):
    col_map = {
        "cooking": ("cooking_offset", "cooking_round"),
        "grocery": ("grocery_offset", "grocery_round"),
        "cleaning": ("cleaning_offset", "cleaning_round")
    }
    pair = col_map.get(req.category)
    if not pair:
        raise HTTPException(status_code=400, detail="Noto'g'ri kategoriya")
    off_col, round_col = pair
    pool = await get_pool()
    async with pool.acquire() as conn:
        await verify_boss(conn, req.room_code, req.tg_id)
        await conn.execute(
            f"UPDATE rooms SET {off_col} = COALESCE({off_col}, 0) + 1, {round_col} = COALESCE({round_col}, 1) + 1 WHERE code = $1",
            req.room_code
        )
    return {"ok": True}

# BAJARDIM — HAMMA UCHUN OCHIQ! Tekshiruv faqat joriy round (cycle_key) bo'yicha!
@app.post("/api/task/complete")
async def complete_task(req: CompleteTaskReq):
    prefix_map = {
        "cooking": ("cook", "cooking_round"),
        "grocery": ("groc", "grocery_round"),
        "cleaning": ("clean", "cleaning_round")
    }
    if req.category not in prefix_map:
        raise HTTPException(status_code=400, detail="Noto'g'ri kategoriya")
    prefix, round_col = prefix_map[req.category]

    pool = await get_pool()
    async with pool.acquire() as conn:
        room = await conn.fetchrow("SELECT * FROM rooms WHERE code = $1", req.room_code)
        if not room:
            raise HTTPException(status_code=404, detail="Kvartira topilmadi!")
        room = await sync_auto_rotations(conn, room)

        member = await conn.fetchrow("SELECT name FROM members WHERE id = $1 AND room_code = $2", req.member_id, req.room_code)
        if not member:
            raise HTTPException(status_code=404, detail="A'zo topilmadi")

        curr_round = room.get(round_col) or 1
        cycle_key = f"{prefix}:{curr_round}"

        exists = await conn.fetchval(
            """
            SELECT 1 FROM task_logs
            WHERE room_code = $1 AND member_id = $2 AND category = $3 AND cycle_key = $4
            LIMIT 1
            """,
            req.room_code, req.member_id, req.category, cycle_key
        )
        if exists:
            raise HTTPException(status_code=400, detail="Bu navbatdagi vazifa uchun ball allaqachon berilgan!")

        await conn.execute(
            "UPDATE members SET points = COALESCE(points, 0) + $1 WHERE id = $2",
            req.points, req.member_id
        )
        await conn.execute(
            "INSERT INTO task_logs (room_code, member_id, member_name, category, task_title, points, cycle_key) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7)",
            req.room_code, req.member_id, member["name"], req.category, req.task_title, req.points, cycle_key
        )
    return {"ok": True}

@app.post("/api/admin/data")
async def admin_data(req: AdminAuthReq):
    if req.password.strip() != ADMIN_PASSWORD:
        raise HTTPException(status_code=403, detail="Parol noto'g'ri!")
    pool = await get_pool()
    async with pool.acquire() as conn:
        room = await conn.fetchrow("SELECT boss_tg_id, admin_tg_id FROM rooms WHERE code = $1", req.room_code)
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
        "boss_tg_id": (room["boss_tg_id"] or room["admin_tg_id"]) if room else None,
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
