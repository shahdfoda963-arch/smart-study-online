import os,sqlite3,hmac,hashlib,base64,json,time,re,smtplib,asyncio,zipfile,io,html,secrets,datetime
from email.message import EmailMessage
from urllib.parse import urlencode
from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi import FastAPI,Depends,HTTPException,Header
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import httpx
D=os.path.dirname(os.path.abspath(__file__))
SECRET=os.getenv("SECRET","change-me");KEY=os.getenv("ANTHROPIC_API_KEY","");ADMIN=os.getenv("ADMIN_EMAIL","").lower()
MODEL=os.getenv("MODEL","claude-sonnet-4-6")
app=FastAPI()
DBURL=os.getenv("DATABASE_URL","")
if DBURL:
    import psycopg
    IntegrityError=psycopg.errors.IntegrityError
    class R(dict):
        def __getitem__(s,k): return list(s.values())[k] if isinstance(k,int) else dict.__getitem__(s,k)
    def _rf(cur):
        cols=[d.name for d in cur.description] if cur.description else []
        return lambda vals: R(zip(cols,vals))
    class Cur:
        def __init__(s,cur,lid=None): s.cur=cur;s.lastrowid=lid
        def fetchone(s): return s.cur.fetchone()
        def fetchall(s): return s.cur.fetchall()
        def __iter__(s): return iter(s.cur.fetchall())
    class Conn:
        def __init__(s): s.c=psycopg.connect(DBURL,row_factory=_rf,prepare_threshold=None,connect_timeout=10)
        def execute(s,sql,p=()):
            q=sql.replace("?","%s");ins=q.lstrip().lower().startswith("insert") and "into resets" not in q.lower()
            if ins: q+=" RETURNING id"
            cur=s.c.execute(q,p)
            return Cur(cur,cur.fetchone()["id"] if ins else None)
        def commit(s): s.c.commit()
        def close(s): s.c.close()
        def __del__(s):
            try: s.c.close()
            except Exception: pass
    def db(): return Conn()
    DAILY="select date(created) d,count(*) n from messages where created>=now()-interval '13 days' group by d order by d"
else:
    if os.getenv("VERCEL"): raise RuntimeError("DATABASE_URL is missing: add your Supabase connection string in Vercel Environment Variables")
    IntegrityError=sqlite3.IntegrityError
    def db():
        c=sqlite3.connect(os.getenv("DB_PATH",os.path.join(D,"smartstudy.db")));c.row_factory=sqlite3.Row;return c
    c=db();c.executescript(open(os.path.join(D,"schema.sql")).read());c.commit();c.close()
    DAILY="select date(created) d,count(*) n from messages where created>=date('now','-13 day') group by d order by d"
def hp(p,s=None):
    s=s or os.urandom(8).hex();return s+"$"+hashlib.pbkdf2_hmac("sha256",p.encode(),s.encode(),100000).hex()
def mk(uid):
    b=base64.urlsafe_b64encode(json.dumps({"u":uid,"e":time.time()+86400*7}).encode()).decode()
    return b+"."+hmac.new(SECRET.encode(),b.encode(),"sha256").hexdigest()
def me(authorization:str=Header("")):
    try:
        b,s=authorization.replace("Bearer ","").split(".")
        assert hmac.compare_digest(s,hmac.new(SECRET.encode(),b.encode(),"sha256").hexdigest())
        d=json.loads(base64.urlsafe_b64decode(b));assert d["e"]>time.time()
    except Exception: raise HTTPException(401,"auth")
    u=db().execute("select * from users where id=?",(d["u"],)).fetchone()
    if not u: raise HTTPException(401,"auth")
    return dict(u)
class Cred(BaseModel):
    email:str;password:str;name:str=""
@app.post("/api/register")
def reg(x:Cred):
    c=db()
    if len(x.password)<6: raise HTTPException(400,"short password")
    try:
        cur=c.execute("insert into users(email,pw,name,is_admin) values(?,?,?,?)",(x.email.lower(),hp(x.password),x.name,int(x.email.lower()==ADMIN)));c.commit()
    except IntegrityError: raise HTTPException(400,"exists")
    return {"token":mk(cur.lastrowid)}
@app.post("/api/login")
def login(x:Cred):
    u=db().execute("select * from users where email=?",(x.email.lower(),)).fetchone()
    if not u or hp(x.password,u["pw"].split("$")[0])!=u["pw"]: raise HTTPException(400,"bad credentials")
    return {"token":mk(u["id"])}
@app.get("/api/me")
def whoami(u=Depends(me)): return {"email":u["email"],"name":u["name"],"is_admin":bool(u["is_admin"])}
class Prof(BaseModel):
    name:str="";password:str=""
@app.put("/api/me")
def upd(x:Prof,u=Depends(me)):
    c=db()
    if x.name: c.execute("update users set name=? where id=?",(x.name,u["id"]))
    if len(x.password)>=6: c.execute("update users set pw=? where id=?",(hp(x.password),u["id"]))
    c.commit();return {"ok":1}
@app.delete("/api/me")
def delme(u=Depends(me)):
    c=db();i=u["id"]
    c.execute("delete from messages where chat_id in (select id from chats where user_id=?)",(i,))
    for t in("chats","weak"): c.execute(f"delete from {t} where user_id=?",(i,))
    c.execute("delete from users where id=?",(i,));c.commit();return {"ok":1}
@app.get("/api/chats")
def chats(u=Depends(me)): return [dict(r) for r in db().execute("select id,title,pinned from chats where user_id=? order by pinned desc,id desc",(u["id"],))]
@app.post("/api/chats")
def newchat(u=Depends(me)):
    c=db();cur=c.execute("insert into chats(user_id,title) values(?,?)",(u["id"],"New"));c.commit();return {"id":cur.lastrowid}
@app.delete("/api/chats")
def clear(u=Depends(me)):
    c=db();c.execute("delete from messages where chat_id in (select id from chats where user_id=?)",(u["id"],));c.execute("delete from chats where user_id=?",(u["id"],));c.commit();return {"ok":1}
class Ch(BaseModel):
    title:str=None;pinned:int=None
def own(c,cid,u):
    if not c.execute("select 1 from chats where id=? and user_id=?",(cid,u["id"])).fetchone(): raise HTTPException(404)
@app.patch("/api/chats/{cid}")
def patch(cid:int,x:Ch,u=Depends(me)):
    c=db();own(c,cid,u)
    if x.title is not None: c.execute("update chats set title=? where id=?",(x.title,cid))
    if x.pinned is not None: c.execute("update chats set pinned=? where id=?",(x.pinned,cid))
    c.commit();return {"ok":1}
@app.delete("/api/chats/{cid}")
def delchat(cid:int,u=Depends(me)):
    c=db();own(c,cid,u);c.execute("delete from messages where chat_id=?",(cid,));c.execute("delete from chats where id=?",(cid,));c.commit();return {"ok":1}
@app.get("/api/chats/{cid}/messages")
def msgs(cid:int,u=Depends(me)):
    c=db();own(c,cid,u);return [dict(r) for r in c.execute("select id,role,content,section,rating from messages where chat_id=? order by id",(cid,))]
SYS={"explain":"ابدأ الشرح مباشرة من أول جملة بدون أي مقدمة أو ترحيب أو جمل مثل بالتأكيد أو سأشرح لك. اكتب كلامًا عاديًا متصلًا في فقرات قصيرة، بدون ترقيم أرقام وبدون نقاط أو شرطات وبدون هاشتاجات أو نجوم أو عناوين أو أي رموز تنسيق. اشرح بشكل مبسط ومباشر وضمّن مثالًا داخل الكلام نفسه.","summary":"لخّص في نقاط مرتبة.","quiz":"اصنع اختبارًا من 5 أسئلة.","mini":"اصنع امتحانًا مصغرًا من 8 أسئلة.","files":"حلّل الملفات/الصور المرفقة واشرح محتواها.","links":"حلّل محتوى الرابط وأعطِ ملخصًا دراسيًا."}
QZ=' أرجع JSON فقط بلا أي نص آخر: {"quiz":[{"q":"..","options":["..",".."],"answer":0,"explain":"لماذا الصحيحة صحيحة والبقية خاطئة"}]}'
class Send(BaseModel):
    text:str;section:str="explain";lang:str="ar";images:list[str]=[];pdf:str="";docx:str="";url:str="";regen:bool=False
@app.post("/api/chats/{cid}/send")
async def send(cid:int,x:Send,u=Depends(me)):
    c=db();own(c,cid,u)
    gk=os.getenv("GEMINI_API_KEY")
    if not gk: raise HTTPException(500,"GEMINI_API_KEY missing")
    if x.regen:
        r=c.execute("select id from messages where chat_id=? and role='assistant' order by id desc limit 1",(cid,)).fetchone()
        if r: c.execute("delete from messages where id=?",(r["id"],))
    else:
        c.execute("insert into messages(chat_id,role,content,section) values(?,?,?,?)",(cid,"user",x.text[:4000],x.section))
        if c.execute("select count(*) n from messages where chat_id=?",(cid,)).fetchone()["n"]==1: c.execute("update chats set title=? where id=?",(x.text[:40],cid))
    c.commit()
    hist=[{"role":r["role"],"content":r["content"]} for r in c.execute("select role,content from messages where chat_id=? order by id desc limit 12",(cid,))][::-1]
    extra=""
    if x.url:
        try:
            async with httpx.AsyncClient(timeout=15,follow_redirects=True) as h: t=(await h.get(x.url)).text
            extra="\n\n[محتوى الرابط]\n"+re.sub(r"\s+"," ",re.sub(r"<[^>]+>"," ",re.sub(r"(?s)<(script|style).*?</\1>","",t)))[:8000]
        except Exception: extra="\n\n[تعذر جلب الرابط]"
    if x.docx:
        try:
            z=zipfile.ZipFile(io.BytesIO(base64.b64decode(x.docx)));t=z.read("word/document.xml").decode("utf8","ignore")
            extra+="\n\n[محتوى ملف Word]\n"+html.unescape(re.sub(r"<[^>]+>","",t.replace("</w:p>","\n")))[:12000]
        except Exception: extra+="\n\n[تعذر قراءة ملف Word]"
    if x.images or x.pdf or extra:
        blocks=[{"type":"image","source":{"type":"base64","media_type":i.split(";")[0][5:],"data":i.split(",")[1]}} for i in x.images]
        if x.pdf: blocks.append({"type":"document","source":{"type":"base64","media_type":"application/pdf","data":x.pdf}})
        hist[-1]["content"]=blocks+[{"type":"text","text":hist[-1]["content"]+extra}]
    q=x.section in("quiz","mini")
    sysm="أنت Smart Study مساعد دراسة ذكي. أجب بلغة المستخدم ("+("العربية" if x.lang=="ar" else "English")+"). "+SYS.get(x.section,"")+(QZ if q else "")
    try:
        def pt(c):
            if isinstance(c,str): return [{"text":c}]
            return [{"text":b["text"]} if b.get("type")=="text" else {"inline_data":{"mime_type":b["source"]["media_type"],"data":b["source"]["data"]}} for b in c]
        cts=[{"role":"model" if m["role"]=="assistant" else "user","parts":pt(m["content"])} for m in hist]
        async with httpx.AsyncClient(timeout=120) as h:
            r=await h.post("https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent",headers={"x-goog-api-key":gk,"Content-Type":"application/json"},json={"system_instruction":{"parts":[{"text":sysm}]},"contents":cts})
        r.raise_for_status();out=r.json()["candidates"][0]["content"]["parts"][0]["text"]
    except Exception as e:
        rs=getattr(e,"response",None);msg=str(e)[:200]+((" | "+rs.text[:400]) if rs is not None else "")
        c.execute("insert into errors(msg) values(?)",(msg[:600],));c.commit();raise HTTPException(502,"AI error: "+msg[:500])
    cur=c.execute("insert into messages(chat_id,role,content,section) values(?,?,?,?)",(cid,"assistant",out,x.section));c.commit()
    return {"id":cur.lastrowid,"content":out,"section":x.section}
class Rate(BaseModel):
    rating:int
@app.post("/api/messages/{mid}/rate")
def rate(mid:int,x:Rate,u=Depends(me)):
    c=db();c.execute("update messages set rating=? where id=? and chat_id in (select id from chats where user_id=?)",(x.rating,mid,u["id"]));c.commit();return {"ok":1}
class Wk(BaseModel):
    question:str;explain:str=""
@app.post("/api/weak")
def addweak(x:Wk,u=Depends(me)):
    c=db();c.execute("insert into weak(user_id,question,explain) values(?,?,?)",(u["id"],x.question,x.explain));c.commit();return {"ok":1}
@app.get("/api/weak")
def weak(u=Depends(me)): return [dict(r) for r in db().execute("select question,explain,created from weak where user_id=? order by id desc limit 30",(u["id"],))]
@app.get("/api/admin/stats")
def stats(u=Depends(me)):
    if not u["is_admin"]: raise HTTPException(403)
    c=db();n=lambda q:c.execute(q).fetchone()[0]
    up,dn=n("select count(*) from messages where rating=1"),n("select count(*) from messages where rating=-1")
    return {"users":n("select count(*) from users"),"chats":n("select count(*) from chats"),"messages":n("select count(*) from messages"),"up":up,"down":dn,"satisfaction":round(100*up/(up+dn)) if up+dn else 0,
     "daily":[dict(r) for r in c.execute(DAILY)],
     "sections":[dict(r) for r in c.execute("select section,count(*) n from messages where role='user' group by section order by n desc")],
     "errors":[dict(r) for r in c.execute("select msg,created from errors order by id desc limit 10")]}
BASE=os.getenv("BASE_URL","http://localhost:8000").rstrip("/")
def mail(to,sub,body):
    h=os.getenv("SMTP_HOST")
    if not h: return False
    m=EmailMessage();m["From"]=os.getenv("SMTP_FROM") or os.getenv("SMTP_USER");m["To"]=to;m["Subject"]=sub;m.set_content(body)
    p=int(os.getenv("SMTP_PORT","587"))
    try:
        if p==465: s=smtplib.SMTP_SSL(h,p,timeout=20)
        else:
            s=smtplib.SMTP(h,p,timeout=20);s.starttls()
        if os.getenv("SMTP_USER"): s.login(os.getenv("SMTP_USER"),os.getenv("SMTP_PASS",""))
        s.send_message(m);s.quit();return True
    except Exception as e:
        c=db();c.execute("insert into errors(msg) values(?)",("SMTP: "+str(e)[:250],));c.commit();return False
class Fg(BaseModel):
    email:str
@app.post("/api/forgot")
async def forgot(x:Fg):
    if not os.getenv("SMTP_HOST"): raise HTTPException(503,"SMTP not configured")
    c=db();u=c.execute("select id from users where email=?",(x.email.lower().strip(),)).fetchone()
    if u:
        t=secrets.token_urlsafe(32)
        c.execute("insert into resets(token,user_id,exp) values(?,?,?)",(hashlib.sha256(t.encode()).hexdigest(),u["id"],time.time()+3600));c.commit()
        await asyncio.to_thread(mail,x.email,"Smart Study — Reset password / استعادة كلمة المرور",f"استخدم الرابط التالي لتعيين كلمة مرور جديدة (صالح ساعة):\nUse this link to set a new password (valid 1 hour):\n{BASE}/#reset={t}")
    return {"ok":1}
class Rs(BaseModel):
    token:str;password:str
@app.post("/api/reset")
def reset(x:Rs):
    if len(x.password)<6: raise HTTPException(400,"short password")
    c=db();h=hashlib.sha256(x.token.encode()).hexdigest()
    r=c.execute("select user_id,exp from resets where token=?",(h,)).fetchone()
    if not r or r["exp"]<time.time(): raise HTTPException(400,"invalid or expired link")
    c.execute("update users set pw=? where id=?",(hp(x.password),r["user_id"]));c.execute("delete from resets where token=?",(h,));c.commit();return {"ok":1}
GID=os.getenv("GOOGLE_CLIENT_ID","");GSEC=os.getenv("GOOGLE_CLIENT_SECRET","")
@app.get("/api/auth/google")
def g_start():
    if not GID: raise HTTPException(503,"GOOGLE_CLIENT_ID not configured")
    st=secrets.token_urlsafe(16)
    r=RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?"+urlencode({"client_id":GID,"redirect_uri":BASE+"/api/auth/google/callback","response_type":"code","scope":"openid email profile","state":st,"prompt":"select_account"}))
    r.set_cookie("gs",st,max_age=600,httponly=True,samesite="lax");return r
@app.get("/api/auth/google/callback")
async def g_cb(request:Request,code:str="",state:str=""):
    if not code or not state or request.cookies.get("gs")!=state: raise HTTPException(400,"bad state")
    async with httpx.AsyncClient(timeout=20) as h:
        t=await h.post("https://oauth2.googleapis.com/token",data={"code":code,"client_id":GID,"client_secret":GSEC,"redirect_uri":BASE+"/api/auth/google/callback","grant_type":"authorization_code"})
        if t.status_code!=200: raise HTTPException(400,"google token error")
        i=(await h.get("https://openidconnect.googleapis.com/v1/userinfo",headers={"Authorization":"Bearer "+t.json()["access_token"]})).json()
    if not i.get("email") or not i.get("email_verified"): raise HTTPException(400,"email not verified")
    em=i["email"].lower();c=db();u=c.execute("select id from users where email=?",(em,)).fetchone()
    if u: uid=u["id"]
    else:
        cur=c.execute("insert into users(email,pw,name,is_admin) values(?,?,?,?)",(em,hp(secrets.token_urlsafe(24)),i.get("name",""),int(em==ADMIN)));c.commit();uid=cur.lastrowid
    r=RedirectResponse(BASE+"/#token="+mk(uid));r.delete_cookie("gs");return r
class Rm(BaseModel):
    hhmm:str;label:str="";tz:int=0
@app.get("/api/reminders")
def rems(u=Depends(me)): return [dict(r) for r in db().execute("select id,hhmm,label from reminders where user_id=? order by hhmm",(u["id"],))]
@app.post("/api/reminders")
def addrem(x:Rm,u=Depends(me)):
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d",x.hhmm): raise HTTPException(400,"bad time")
    c=db();c.execute("insert into reminders(user_id,hhmm,label,tz) values(?,?,?,?)",(u["id"],x.hhmm,x.label[:200],x.tz));c.commit();return {"ok":1}
@app.delete("/api/reminders/{rid}")
def delrem(rid:int,u=Depends(me)):
    c=db();c.execute("delete from reminders where id=? and user_id=?",(rid,u["id"]));c.commit();return {"ok":1}
def tick():
    now=datetime.datetime.utcnow();c=db()
    for r in c.execute("select r.id,r.hhmm,r.label,r.tz,r.last_sent,u.email from reminders r join users u on u.id=r.user_id").fetchall():
        loc=now-datetime.timedelta(minutes=r["tz"])
        if loc.strftime("%H:%M")==r["hhmm"] and r["last_sent"]!=loc.strftime("%Y-%m-%d"):
            c.execute("update reminders set last_sent=? where id=?",(loc.strftime("%Y-%m-%d"),r["id"]));c.commit()
            mail(r["email"],"Smart Study ⏰",r["label"] or "حان وقت المذاكرة! / Time to study!")
async def sched():
    while True:
        await asyncio.sleep(30)
        try: await asyncio.to_thread(tick)
        except Exception: pass
@app.on_event("startup")
async def st():
    if not os.getenv("VERCEL"): asyncio.create_task(sched())
@app.get("/api/cron/tick")
def cron(authorization:str=Header("")):
    k=os.getenv("CRON_SECRET","")
    if not k or not hmac.compare_digest(authorization,"Bearer "+k): raise HTTPException(401,"auth")
    tick();return {"ok":1}
if os.path.isdir(os.path.join(D,"..","frontend")): app.mount("/",StaticFiles(directory=os.path.join(D,"..","frontend"),html=True))
