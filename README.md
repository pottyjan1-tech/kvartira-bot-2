# Kvartira Bot 2.0 (Telegram Mini App)

Yaratuvchi: @Abdullayev24

## Ishga tushirish (Render + Neon)
1. Barcha fayllarni GitHub repozitoriyga yuklang.
2. Render.com saytida **New Web Service** yarating va GitHub repozitoriyni ulang:
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `uvicorn main:app --host 0.0.0.0 --port $PORT`
3. **Environment Variables** bo'limiga quyidagilarni kiriting:
   - `BOT_TOKEN` = Telegram bot tokeningiz
   - `DATABASE_URL` = Neon PostgreSQL havolasi
   - `WEBAPP_URL` = Render bergan sayt manzili (masalan: `https://kvartira-bot.onrender.com`)
4. **Muzlab qolmaslik uchun:** `cron-job.org` yoki `uptimerobot.com` orqali har 5 daqiqada `https://sizning-saytingiz.onrender.com/ping` manzilini ping qilib turing.
