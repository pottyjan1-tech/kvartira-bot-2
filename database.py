import os
import asyncpg

pool = None

async def init_db():
    global pool
    db_url = os.getenv("DATABASE_URL")
    pool = await asyncpg.create_pool(dsn=db_url, min_size=1, max_size=5)
    async with pool.acquire() as conn:
        # Kvartiralar (kodli tizim)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS rooms (
                code TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                admin_tg_id BIGINT NOT NULL,
                cooking_offset INT DEFAULT 0,
                grocery_offset INT DEFAULT 0,
                cleaning_offset INT DEFAULT 0,
                created_at TIMESTAMP DEFAULT NOW()
            );
        """)
        # Telegram foydalanuvchilari (anonim shikoyat va admin panel uchun)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                tg_id BIGINT PRIMARY KEY,
                full_name TEXT,
                username TEXT,
                room_code TEXT REFERENCES rooms(code) ON DELETE SET NULL,
                joined_at TIMESTAMP DEFAULT NOW()
            );
        """)
        # Kvartira a'zolari (rasm va ism bilan, cheksiz qo'shish mumkin)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS members (
                id SERIAL PRIMARY KEY,
                room_code TEXT REFERENCES rooms(code) ON DELETE CASCADE,
                name TEXT NOT NULL,
                photo_url TEXT DEFAULT '',
                position INT DEFAULT 0
            );
        """)
        # Uborka ishlari ro'yxati
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS cleaning_tasks (
                id SERIAL PRIMARY KEY,
                room_code TEXT REFERENCES rooms(code) ON DELETE CASCADE,
                title TEXT NOT NULL,
                position INT DEFAULT 0
            );
        """)
        # Produkta ro'yxati
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS grocery_items (
                id SERIAL PRIMARY KEY,
                room_code TEXT REFERENCES rooms(code) ON DELETE CASCADE,
                title TEXT NOT NULL,
                is_done BOOLEAN DEFAULT FALSE
            );
        """)

async def get_pool():
    return pool
