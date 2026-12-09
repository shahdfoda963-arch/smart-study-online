# Smart Study — مساعد الدراسة الذكي
## التشغيل
```
cd backend && pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-... SECRET=long-random ADMIN_EMAIL=you@example.com
uvicorn main:app --host 0.0.0.0 --port 8000
```
افتح http://localhost:8000 . حساب الأدمن = البريد الموجود في ADMIN_EMAIL عند التسجيل.
## النشر أونلاين
ارفع المجلد على Render / Railway / Fly.io بنفس أوامر التشغيل ومتغيرات البيئة. للانتقال إلى PostgreSQL/Supabase استبدل دالة db() في main.py وانقل schema.sql.

## إعداد الميزات الإضافية (انسخ `.env.example` وعبّئه كمتغيرات بيئة)
**Google OAuth:** من Google Cloud Console أنشئ OAuth Client (Web) وأضف Authorized redirect URI: `BASE_URL/api/auth/google/callback` ثم ضع `GOOGLE_CLIENT_ID` و`GOOGLE_CLIENT_SECRET`. حسابات Google الجديدة تُنشأ تلقائيًا.
**استعادة كلمة المرور + تذكيرات الإيميل:** ضع بيانات SMTP (مثلاً Gmail مع App Password). رابط الاستعادة صالح ساعة ويُستخدم مرة واحدة.
**التذكيرات المجدولة:** تُضاف من «ملفي الشخصي». السيرفر يرسلها بالبريد في الموعد (حسب توقيت جهازك) حتى لو أغلقت الموقع، والمتصفح يعرض إشعارًا أيضًا أثناء فتحه. تعمل مع تشغيل السيرفر بشكل دائم.
**الملفات:** PDF وWord بصيغة `.docx` (صيغة `.doc` القديمة غير مدعومة).
**PDF:** زر PDF يفتح نسخة منسقة بالشعار والتاريخ والأسئلة والإجابات، اختر منها «حفظ كـ PDF».

## النشر: Supabase + GitHub + Vercel
1. Supabase: نفّذي `supabase_schema.sql` في SQL Editor، وانسخي رابط Transaction pooler إلى متغير `DATABASE_URL`.
2. بدون `DATABASE_URL` يعمل المشروع محليًا بقاعدة SQLite كالسابق.
3. على Vercel أضيفي كل متغيرات `.env.example` (القيم من حساباتك) و`BASE_URL` = رابط موقعك على Vercel.
4. التذكيرات بالبريد على Vercel تحتاج استدعاء `GET /api/cron/tick` كل دقيقة بالهيدر `Authorization: Bearer <CRON_SECRET>` (مثلاً من cron-job.org).
