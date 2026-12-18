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
                boss_tg_id BIGINT,
                cooking_offset INT DEFAULT 0,
                grocery_offset INT DEFAULT 0,
                cleaning_offset INT DEFAULT 0,
                cooking_round INT DEFAULT 1,
                grocery_round INT DEFAULT 1,
                cleaning_round INT DEFAULT 1,
                cooking_days TEXT DEFAULT '0,1,2,3,4,5',
                cleaning_days TEXT DEFAULT '1',
                last_cooking_date DATE,
                last_grocery_monday DATE,
                last_cleaning_monday DATE,
                last_cleaning_date DATE,
                created_at TIMESTAMP DEFAULT NOW()
            );
        """)
        # Eski bazalar uchun yangi ustunlarni xavfsiz qo'shish (ma'lumotlar o'chmaydi!)
        await conn.execute("ALTER TABLE rooms ADD COLUMN IF NOT EXISTS last_cooking_date DATE;")
        await conn.execute("ALTER TABLE rooms ADD COLUMN IF NOT EXISTS last_grocery_monday DATE;")
        await conn.execute("ALTER TABLE rooms ADD COLUMN IF NOT EXISTS last_cleaning_monday DATE;")
        await conn.execute("ALTER TABLE rooms ADD COLUMN IF NOT EXISTS last_cleaning_date DATE;")
        await conn.execute("ALTER TABLE rooms ADD COLUMN IF NOT EXISTS boss_tg_id BIGINT;")
        await conn.execute("ALTER TABLE rooms ADD COLUMN IF NOT EXISTS cooking_days TEXT DEFAULT '0,1,2,3,4,5';")
        await conn.execute("ALTER TABLE rooms ADD COLUMN IF NOT EXISTS cleaning_days TEXT DEFAULT '1';")
        await conn.execute("ALTER TABLE rooms ADD COLUMN IF NOT EXISTS cooking_round INT DEFAULT 1;")
        await conn.execute("ALTER TABLE rooms ADD COLUMN IF NOT EXISTS grocery_round INT DEFAULT 1;")
        await conn.execute("ALTER TABLE rooms ADD COLUMN IF NOT EXISTS cleaning_round INT DEFAULT 1;")
        await conn.execute("UPDATE rooms SET boss_tg_id = admin_tg_id WHERE boss_tg_id IS NULL;")
        await conn.execute("UPDATE rooms SET cooking_round = 1 WHERE cooking_round IS NULL;")
        await conn.execute("UPDATE rooms SET grocery_round = 1 WHERE grocery_round IS NULL;")
        await conn.execute("UPDATE rooms SET cleaning_round = 1 WHERE cleaning_round IS NULL;")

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
                points INT DEFAULT 0,
                status TEXT DEFAULT 'in_apt'
            );
        """)
        await conn.execute("ALTER TABLE members ADD COLUMN IF NOT EXISTS points INT DEFAULT 0;")
        await conn.execute("ALTER TABLE members ADD COLUMN IF NOT EXISTS cooking_pos INT DEFAULT 0;")
        await conn.execute("ALTER TABLE members ADD COLUMN IF NOT EXISTS grocery_pos INT DEFAULT 0;")
        await conn.execute("ALTER TABLE members ADD COLUMN IF NOT EXISTS cleaning_pos INT DEFAULT 0;")
        await conn.execute("ALTER TABLE members ADD COLUMN IF NOT EXISTS status TEXT DEFAULT 'in_apt';")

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
                cycle_key TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT NOW()
            );
        """)
        await conn.execute("ALTER TABLE task_logs ADD COLUMN IF NOT EXISTS cycle_key TEXT DEFAULT '';")

async def get_pool():
    return pool
