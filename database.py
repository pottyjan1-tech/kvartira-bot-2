import os
import asyncpg

pool = None

async def init_db():
    global pool
    db_url = os.getenv("DATABASE_URL")
    # min_size=0 Neon bazasi bo'sh paytda dam olishi va oylik limitni tejashi uchun
    pool = await asyncpg.create_pool(dsn=db_url, min_size=0, max_size=5)
    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS rooms (
                code TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                admin_tg_id BIGINT NOT NULL,
                cooking_offset INT DEFAULT 0,
                grocery_offset INT DEFAULT 0,
                cleaning_offset INT DEFAULT 0,
                last_cooking_date DATE,
                last_grocery_monday DATE,
                last_cleaning_monday DATE,
                created_at TIMESTAMP DEFAULT NOW()
            );
        """)
        # Eski bazalar uchun yangi sana ustunlarini xavfsiz qo'shish
        await conn.execute("ALTER TABLE rooms ADD COLUMN IF NOT EXISTS last_cooking_date DATE;")
        await conn.execute("ALTER TABLE rooms ADD COLUMN IF NOT EXISTS last_grocery_monday DATE;")
        await conn.execute("ALTER TABLE rooms ADD COLUMN IF NOT EXISTS last_cleaning_monday DATE;")

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                tg_id BIGINT PRIMARY KEY,
                full_name TEXT,
                username TEXT,
                room_code TEXT REFERENCES rooms(code) ON DELETE SET NULL,
                joined_at TIMESTAMP DEFAULT NOW()
            );
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS members (
                id SERIAL PRIMARY KEY,
                room_code TEXT REFERENCES rooms(code) ON DELETE CASCADE,
                name TEXT NOT NULL,
                photo_url TEXT DEFAULT '',
                position INT DEFAULT 0,
                cooking_pos INT DEFAULT 0,
                grocery_pos INT DEFAULT 0,
                cleaning_pos INT DEFAULT 0,
                points INT DEFAULT 0
            );
        """)
        await conn.execute("ALTER TABLE members ADD COLUMN IF NOT EXISTS points INT DEFAULT 0;")
        await conn.execute("ALTER TABLE members ADD COLUMN IF NOT EXISTS cooking_pos INT DEFAULT 0;")
        await conn.execute("ALTER TABLE members ADD COLUMN IF NOT EXISTS grocery_pos INT DEFAULT 0;")
        await conn.execute("ALTER TABLE members ADD COLUMN IF NOT EXISTS cleaning_pos INT DEFAULT 0;")

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS cleaning_tasks (
                id SERIAL PRIMARY KEY,
                room_code TEXT REFERENCES rooms(code) ON DELETE CASCADE,
                title TEXT NOT NULL,
                position INT DEFAULT 0
            );
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS grocery_items (
                id SERIAL PRIMARY KEY,
                room_code TEXT REFERENCES rooms(code) ON DELETE CASCADE,
                title TEXT NOT NULL,
                is_done BOOLEAN DEFAULT FALSE
            );
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS task_logs (
                id SERIAL PRIMARY KEY,
                room_code TEXT REFERENCES rooms(code) ON DELETE CASCADE,
                member_id INT REFERENCES members(id) ON DELETE CASCADE,
                member_name TEXT NOT NULL,
                category TEXT NOT NULL,
                task_title TEXT NOT NULL,
                points INT DEFAULT 10,
                created_at TIMESTAMP DEFAULT NOW()
            );
        """)

async def get_pool():
    return pool
