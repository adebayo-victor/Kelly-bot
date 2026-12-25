"""Assignment and file bot."""
import csv, re, shutil, hmac, io, os, random, subprocess, tempfile, threading, time, zipfile
from psycopg2.pool import ThreadedConnectionPool
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import requests, psycopg2
from psycopg2.extras import RealDictCursor, Json
from dotenv import load_dotenv
from flask import Flask, request, session, redirect, render_template_string, abort
from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter
import pypdfium2 as pdfium
from pdf2docx import Converter
import markdown
import mammoth
from fpdf import FPDF
from fpdf.fonts import FontFace
from openpyxl import Workbook, load_workbook

# ===== CONFIG, DATABASE, TELEGRAM =====
load_dotenv()
TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
OWNER = os.getenv("TELEGRAM_ADMIN_ID", "")
DB = os.environ["DATABASE_URL"]
TZ = ZoneInfo("Africa/Lagos")
API = f"https://api.telegram.org/bot{TOKEN}"
LIMIT = 20 * 1024 * 1024

POOL = ThreadedConnectionPool(1, 8, DB, keepalives=1, keepalives_idle=30)
HTTP = requests.Session()
CTX = threading.local()     # which message was tapped, per request

def q(sql, args=(), one=False):
    for attempt in (1, 2):
        conn, broken = POOL.getconn(), False
        try:
            with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(sql, args)
                if cur.description is None:
                    return None
                return cur.fetchone() if one else cur.fetchall()
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            broken = True
            if attempt == 2:
                raise
        finally:
            POOL.putconn(conn, close=broken)

def init_db():
    q("""
    CREATE TABLE IF NOT EXISTS users(id BIGINT PRIMARY KEY, name TEXT, username TEXT);
    CREATE TABLE IF NOT EXISTS admins(user_id BIGINT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS sessions(user_id BIGINT PRIMARY KEY, step TEXT, data JSONB);
    CREATE TABLE IF NOT EXISTS updates(id BIGINT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS failures(at TIMESTAMPTZ DEFAULT now(), what TEXT, error TEXT);
    CREATE TABLE IF NOT EXISTS assignments(id SERIAL PRIMARY KEY, code TEXT UNIQUE, title TEXT,
      content TEXT, format TEXT, tag TEXT, deadline TIMESTAMPTZ, created_by BIGINT,
      closed BOOLEAN DEFAULT FALSE);
    CREATE TABLE IF NOT EXISTS submissions(id SERIAL PRIMARY KEY,
      assignment_id INT REFERENCES assignments(id), student_id BIGINT, name TEXT, file_id TEXT,
      file_name TEXT, submitted_at TIMESTAMPTZ DEFAULT now(), score TEXT, comment TEXT,
      UNIQUE(assignment_id, student_id));
    CREATE TABLE IF NOT EXISTS members(chat_id BIGINT, user_id BIGINT, name TEXT,
      seen TIMESTAMPTZ DEFAULT now(), PRIMARY KEY(chat_id, user_id));
    CREATE TABLE IF NOT EXISTS trivia_wins(chat_id BIGINT, message_id BIGINT, user_id BIGINT,
      name TEXT, PRIMARY KEY(chat_id, message_id));
    CREATE TABLE IF NOT EXISTS daily(chat_id BIGINT, day DATE, user_id BIGINT, name TEXT, title TEXT,
      PRIMARY KEY(chat_id, day));
    """)

def is_admin(uid):
    return str(uid) == OWNER or bool(q("SELECT 1 FROM admins WHERE user_id=%s", (uid,), True))

def get_session(uid):
    s = q("SELECT step, data FROM sessions WHERE user_id=%s", (uid,), True)
    return (s["step"], s["data"]) if s else (None, {})

def set_session(uid, step, data):
    q("""INSERT INTO sessions VALUES(%s,%s,%s) ON CONFLICT(user_id)
         DO UPDATE SET step=EXCLUDED.step, data=EXCLUDED.data""", (uid, step, Json(data)))

def clear(uid):
    q("DELETE FROM sessions WHERE user_id=%s", (uid,))

def api(method, files=None, **data):
    if files:
        r = HTTP.post(f"{API}/{method}", data=data, files=files, timeout=60)
    else:
        r = HTTP.post(f"{API}/{method}", json=data, timeout=20)
    return r.json()

def say(chat, text, buttons=None):
    """buttons: rows of (label, callback_data)"""
    extra = {}
    if buttons:
        extra["reply_markup"] = {"inline_keyboard": [
            [{"text": t, "callback_data": d} for t, d in row] for row in buttons]}
    tapped, CTX.tapped = getattr(CTX, "tapped", None), None
    if tapped and api("editMessageText", chat_id=chat, message_id=tapped,
                      text=text[:4000], **extra).get("ok"):
        return      # update the tapped message instead of piling up new ones
    api("sendMessage", chat_id=chat, text=text[:4000], **extra)

def send_file(chat, name, content, caption=""):
    CTX.tapped = None   # later messages belong below the file
    r = api("sendDocument", files={"document": (name, content)}, chat_id=chat, caption=caption)
    if not r.get("ok"):
        raise RuntimeError(r.get("description"))
    return r["result"]

def download(file_id):
    r = api("getFile", file_id=file_id)
    if not r.get("ok"):
        raise ValueError("I can only fetch files up to 20 MB.")
    url = f"https://api.telegram.org/file/bot{TOKEN}/{r['result']['file_path']}"
    return requests.get(url, timeout=60).content

# ===== FILE CONVERSION AND EXCEL =====
def images_to_pdf(blobs):
    pages = [ImageOps.exif_transpose(Image.open(io.BytesIO(b))).convert("RGB") for b in blobs]
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:])
    return out.getvalue()

def _write(writer):
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()

def merge(blobs):
    w = PdfWriter()
    for b in blobs:
        w.append(io.BytesIO(b))
    return _write(w)

def split(blob, pages):
    reader = PdfReader(io.BytesIO(blob))
    w = PdfWriter()
    for part in pages.replace(" ", "").split(","):
        x, _, y = part.partition("-")
        x, y = int(x), int(y or x)
        if not 1 <= x <= y <= len(reader.pages):
            raise ValueError(f"Pick pages between 1 and {len(reader.pages)}.")
        for i in range(x - 1, y):
            w.add_page(reader.pages[i])
    return _write(w)

def pdf_to_images(blob, fmt="PNG"):
    doc = pdfium.PdfDocument(blob)
    if len(doc) > 30:
        raise ValueError("Limit is 30 pages. Split the PDF first.")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for i in range(len(doc)):
            img = io.BytesIO()
            doc[i].render(scale=2).to_pil().save(img, fmt)
            z.writestr(f"page_{i + 1}.{fmt.lower()}", img.getvalue())
    return out.getvalue()

def office(blob, kind):
    """kind: 'to_docx' (from PDF) or 'to_pdf' (from DOCX)."""
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "in.pdf" if kind == "to_docx" else "in.docx")
        dst = os.path.join(d, "in.docx" if kind == "to_docx" else "in.pdf")
        with open(src, "wb") as f:
            f.write(blob)
        if kind == "to_docx":
            cv = Converter(src)
            cv.convert(dst)
            cv.close()
        else:
            subprocess.run(["soffice", f"-env:UserInstallation=file://{d}/profile", "--headless",
                            "--convert-to", "pdf", "--outdir", d, src], check=True, timeout=120)
        with open(dst, "rb") as f:
            return f.read()

SOFFICE = bool(shutil.which("soffice"))
HERE = os.path.dirname(os.path.abspath(__file__))

class Doc(FPDF):
    def footer(self):
        if self.page_no() > 1 or self.pages_count > 1:
            self.set_y(-15)
            self.set_font("body", size=9)
            self.cell(0, 8, str(self.page_no()), align="C")

def text_pdf(body, title="", details="", md=False):
    pdf = Doc()
    pdf.set_margins(20, 20)
    pdf.set_auto_page_break(True, 20)
    for family, style, f in [("body", "", ""), ("body", "B", "-Bold"), ("body", "I", "-Oblique"),
                             ("body", "BI", "-BoldOblique"), ("mono", "", "Mono"), ("mono", "B", "Mono-Bold")]:
        path = os.path.join(HERE, f"DejaVuSans{f}.ttf")
        if not os.path.exists(path):
            raise RuntimeError(f"Missing font file {os.path.basename(path)}")
        pdf.add_font(family, style, path)
    pdf.add_page()
    def block(t, size, style="", align="L"):
        pdf.set_font("body", style, size)
        pdf.multi_cell(0, size * 0.55, t, align=align, new_x="LMARGIN", new_y="NEXT")
    if title:
        block(title, 18, "B", "C")
        pdf.ln(3)
    if details:
        block(details, 11)
        pdf.ln(5)
    body = body.replace("\r", "").replace("\t", "    ")
    pdf.set_font("body", size=12)
    if md == "html":
        # HTML produced from a Word file: pictures are dropped, tables and text are kept
        out = re.sub(r"<img[^>]*>", "", body)
        mono = FontFace(family="mono")
        pdf.write_html(out, font_family="body", tag_styles={"code": mono, "pre": mono})
    elif md:
        # raw HTML is escaped and images are dropped, so nothing is fetched from disk or the web
        safe = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", body).replace("<", "&lt;")
        out = markdown.markdown(safe, extensions=["tables", "fenced_code"])
        out = re.sub(r"<img[^>]*>", "", out)
        mono = FontFace(family="mono")
        pdf.write_html(out, font_family="body", tag_styles={"code": mono, "pre": mono})
    else:
        block(body, 12)
    return bytes(pdf.output())

NOTE = ("ℹ️ Without a full Word engine this is a simple version: text, headings, lists "
        "and tables are kept, but pictures and exact layout are not. Please check it.")

def docx_pdf(blob):
    """Word to PDF using only Python libraries (no LibreOffice)."""
    try:
        page = mammoth.convert_to_html(io.BytesIO(blob), convert_image=lambda image: []).value
    except Exception:
        raise ValueError("I couldn't open that Word file. Is it a .docx and not damaged?")
    if not re.sub(r"<[^>]+>", "", page).strip():
        raise ValueError("That Word file has no readable text.")
    return text_pdf(page, md="html")

def decode(blob):
    try:
        return blob.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("I can't read that text. Save it as UTF-8 and send it again.")

def to_csv(blob):
    head, rows = read_xlsx(blob)
    out = io.StringIO()
    csv.writer(out).writerows([head] + rows)
    return out.getvalue().encode("utf-8-sig")

def make_xlsx(rows):
    wb = Workbook()
    ws = wb.active
    for row in rows:
        ws.append(list(row))
    for row in ws.iter_rows():
        for c in row:
            if c.data_type == "f":      # never run typed text as a formula
                c.data_type = "s"
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = 20
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()

def read_xlsx(blob):
    ws = load_workbook(io.BytesIO(blob), data_only=True).active
    rows = [list(r) for r in ws.iter_rows(values_only=True) if any(v is not None for v in r)]
    return (rows[0], rows[1:]) if rows else ([], [])

# ===== BOT FLOWS =====
CANCEL = [("✖ Cancel", "cancel")]
FORMATS = {"PDF": (".pdf",), "DOCX": (".docx",), "IMAGE": (".jpg", ".jpeg", ".png"), "ANY": ("",)}
SHEET = ["Title", "Instructions", "Format", "Filter", "Deadline"]
MARKS = ["SubmissionID", "Name", "Time", "File", "Score", "Comment"]

NAV = {"📚 Assignments": "find", "🧾 My work": "work", "🔄 Convert a file": "convert",
       "📊 Make Excel": "sheet", "➕ New assignment": "create", "🗂 My class": "mine",
       "⬆ Upload many": "bulk", "❓ Help": "help"}
HOME = [("🏠 Menu", "cancel")]
HELP = ("Here is what I can do:\n\n"
        "📚 Assignments: find your task and send your work\n"
        "🧾 My work: see what you've submitted\n"
        "🔄 Convert a file: or just send me a photo, PDF or Word file\n"
        "📊 Make Excel: type a list, get a spreadsheet\n\n"
        "Have a code like BIO-1234? Just type it.")

def menu(chat, uid):
    keys = list(NAV) if is_admin(uid) else [k for k, v in NAV.items() if v not in ("create", "mine", "bulk")]
    CTX.tapped = None
    api("sendMessage", chat_id=chat, text="What would you like to do? Tap a button below 👇",
        reply_markup={"keyboard": [keys[i:i + 2] for i in range(0, len(keys), 2)],
                      "resize_keyboard": True, "is_persistent": True})

def stamp(dt):
    return dt.astimezone(TZ).strftime("%d %b %Y, %H:%M")

def parse_date(v):
    if not isinstance(v, datetime):
        for fmt in ("%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M", "%d/%m/%Y %I%p", "%d/%m/%Y"):
            try:
                text, v = v, datetime.strptime(str(v).strip(), fmt)
                if fmt == "%d/%m/%Y":
                    v = v.replace(hour=23, minute=59)
                break
            except ValueError:
                pass
        else:
            raise ValueError("I couldn't read that date. Try 20/12/2026 5pm.")
    if v.tzinfo is None:
        v = v.replace(tzinfo=TZ)
    else:
        v = v.astimezone(TZ)
    if v <= datetime.now(TZ):
        raise ValueError("The deadline must be in the future.")
    return v

def check(a):
    """Validate and normalise one assignment dict."""
    a = {k: v if k == "deadline" else str(v or "").strip() for k, v in a.items()}
    a["format"] = a["format"].upper()
    if not a["title"] or not a["content"]:
        raise ValueError("Title and instructions are required.")
    if a["format"] not in FORMATS:
        raise ValueError("Format must be PDF, DOCX, IMAGE or ANY.")
    if not a["tag"] or len(a["tag"].encode()) > 40:
        raise ValueError("Filter must be 1 to 40 characters.")
    a["deadline"] = parse_date(a["deadline"]).isoformat()
    return a

def publish(uid, a):
    while True:
        code = f"{a['tag'][:3].upper()}-{random.randint(1000, 9999)}"
        try:
            q("""INSERT INTO assignments(code,title,content,format,tag,deadline,created_by)
                 VALUES(%s,%s,%s,%s,%s,%s,%s)""",
              (code, a["title"], a["content"], a["format"], a["tag"], a["deadline"], uid))
            return code
        except psycopg2.errors.UniqueViolation:
            continue

ASK = {"title": "What is the assignment called?\nExample: Cell structure essay",
       "content": "What should students do?",
       "format": "What kind of file should they send?",
       "tag": "Which course or class is it for? Tap one or type it.\nExample: BIO101",
       "deadline": "When is it due? Tap one or type a date, like 20/12/2026 5pm"}
ORDER = list(ASK)

def ask(chat, uid, step, data):
    set_session(uid, "new:" + step, data)
    rows = []
    if step == "format":
        rows = [[("PDF", "val:PDF"), ("Word", "val:DOCX")], [("Picture", "val:IMAGE"), ("Any file", "val:ANY")]]
    if step == "tag":
        rows = [[(r["tag"], "val:" + r["tag"])] for r in
                q("SELECT DISTINCT tag FROM assignments WHERE created_by=%s LIMIT 6", (uid,))]
    if step == "deadline":
        rows = [[("Tomorrow", "days:1"), ("In 3 days", "days:3"), ("In 1 week", "days:7")]]
    n = ORDER.index(step)
    nav = ([("⬅ Back", "back")] if n else []) + CANCEL
    say(chat, f"Step {n + 1} of 5\n{ASK[step]}", rows + [nav])

def wizard(chat, uid, step, data, value):
    if step == "format" and value.upper() not in FORMATS:
        return ask(chat, uid, step, data)
    if step == "tag" and not 0 < len(value.encode()) <= 40:
        return say(chat, "Use 1 to 40 characters.", [CANCEL])
    data[step] = parse_date(value).isoformat() if step == "deadline" and "T" not in value else value
    if step != ORDER[-1]:
        return ask(chat, uid, ORDER[ORDER.index(step) + 1], data)
    preview(chat, uid, data)

def preview(chat, uid, a):
    set_session(uid, "preview", a)
    say(chat, f"{a['title']}\n{a['content']}\nFormat: {a['format']}\nFilter: {a['tag']}\n"
              f"Deadline: {stamp(datetime.fromisoformat(a['deadline']))}",
        [[("✅ Publish", "publish"), ("✏ Start over", "create")], CANCEL])

def find(chat, term):
    rows = q("""SELECT id, code, title FROM assignments WHERE tag ILIKE %s AND NOT closed
                AND deadline > now() ORDER BY deadline LIMIT 10""", (f"%{term}%",))
    say(chat, "Open assignments:" if rows else "No open assignments match. Try another filter.",
        [[(f"{r['code']}  {r['title'][:30]}", f"view:{r['id']}")] for r in rows] + [CANCEL])

def open_assignment(aid):
    a = q("SELECT * FROM assignments WHERE id=%s", (aid,), True)
    if not a or a["closed"] or a["deadline"] <= datetime.now(TZ):
        raise ValueError("Submissions for this assignment are closed.")
    return a

def show(chat, aid):
    a = open_assignment(aid)
    say(chat, f"📌 {a['title']}  ({a['code']})\n\n{a['content']}\n\n"
              f"Send: {a['format'] if a['format'] != 'ANY' else 'any file'}\nDue: {stamp(a['deadline'])}",
        [[("📤 Submit my work", f"submit:{aid}")], HOME])

def by_code(chat, code):
    a = q("SELECT id FROM assignments WHERE code=%s", (code.upper(),), True)
    if not a:
        raise ValueError("I can't find that code. Check it and try again.")
    show(chat, a["id"])

def share(code):
    return f"\n\nSend students this link:\nhttps://t.me/{BOTNAME}?start={code}"

def record(chat, uid, name, a, file_id, file_name):
    previous = q("SELECT id FROM submissions WHERE assignment_id=%s AND student_id=%s",
                 (a["id"], uid), True)
    q("""INSERT INTO submissions(assignment_id,student_id,name,file_id,file_name)
         VALUES(%s,%s,%s,%s,%s) ON CONFLICT(assignment_id,student_id) DO UPDATE SET
         name=EXCLUDED.name, file_id=EXCLUDED.file_id, file_name=EXCLUDED.file_name,
         submitted_at=now(), score=NULL, comment=NULL""", (a["id"], uid, name, file_id, file_name))
    clear(uid)
    verb = "Updated" if previous else "Received"
    say(chat, f"✅ {verb}: {file_name} for {a['code']}.\nSubmitted at {stamp(datetime.now(TZ))}.")

def kind_of(name):
    n = name.lower()
    for kind, exts in (("image", FORMATS["IMAGE"]), ("pdf", (".pdf",)), ("docx", (".docx",)),
                       ("text", (".txt", ".md")), ("csv", (".csv",)), ("xlsx", (".xlsx",))):
        if n.endswith(exts):
            return kind

def offer(chat, uid, f):
    kind = kind_of(f["name"])
    if not kind:
        return say(chat, "That file type isn't supported yet.")
    set_session(uid, "convert", {"kind": kind, "files": [f]})
    rows = {"image": [[("Make PDF", "do:img"), ("Add more images", "more")]],
            "pdf": [[("To Word", "do:to_docx")], [("To PNG", "do:pages"), ("To JPG", "do:jpg")],
                    [("Merge", "more"), ("Split", "split")]],
            "docx": [[("To PDF", "do:to_pdf")]], "text": [[("Make PDF", "do:text")]],
            "csv": [[("To Excel", "do:xlsx")]], "xlsx": [[("To CSV", "do:csv")]]}[kind]
    say(chat, f"What should I do with {f['name']}?", rows + [CANCEL])

def convert(chat, uid, name, data, action, pages=None):
    say(chat, "⏳ Working on it. Big files can take a minute…")
    api("sendChatAction", chat_id=chat, action="upload_document")
    blobs = [download(f["id"]) for f in data["files"]]
    note = ""
    if action == "img":
        out, new = images_to_pdf(blobs), "images.pdf"
    elif action == "merge":
        out, new = merge(blobs), "merged.pdf"
    elif action == "split":
        out, new = split(blobs[0], pages), "split.pdf"
    elif action == "pages":
        out, new = pdf_to_images(blobs[0]), "pages.zip"
    elif action == "jpg":
        out, new = pdf_to_images(blobs[0], "JPEG"), "pages.zip"
    elif action == "text":
        md = data["files"][0]["name"].lower().endswith(".md")
        out, new = text_pdf(decode(blobs[0]), md=md), "document.pdf"
    elif action == "xlsx":
        out, new = make_xlsx(csv.reader(io.StringIO(decode(blobs[0])))), "sheet.xlsx"
    elif action == "csv":
        out, new = to_csv(blobs[0]), "sheet.csv"
    elif action == "to_pdf" and not SOFFICE:
        out, new, note = docx_pdf(blobs[0]), "converted.pdf", NOTE
    else:
        out = office(blobs[0], action)
        new = "converted." + ("docx" if action == "to_docx" else "pdf")
    sent = send_file(chat, new, out)
    if data.get("submit"):
        return confirm(chat, uid, data["submit"], sent["document"]["file_id"], new, note)
    clear(uid)
    say(chat, ("✅ Done! Your file is above." + ("\n\n" + note if note else "")), [[("🔄 Convert another", "convert")], HOME])

def confirm(chat, uid, aid, file_id, file_name, note=""):
    set_session(uid, "confirm", {"aid": aid, "id": file_id, "name": file_name})
    say(chat, "Open the PDF above and check it. Submit this version?" + ("\n\n" + note if note else ""), [[("✅ Submit", "send")], CANCEL])

def finish(chat, uid, data):
    parts = [t for _, t in sorted(data["parts"])]
    if not parts:
        raise ValueError("Send your text first, then tap Finish.")
    body = "".join(t + ("\n" if len(t) > 4000 else "\n\n") for t in parts)
    out = text_pdf(body, data["title"], data.get("details", ""), md=data.get("md", False))
    sent = send_file(chat, "document.pdf", out)
    if data.get("aid"):
        return confirm(chat, uid, data["aid"], sent["document"]["file_id"], "document.pdf")
    clear(uid)
    say(chat, "✅ Your PDF is ready.", [[("✍️ Write another", "write")], HOME])

def start_writing(chat, uid, data):
    set_session(uid, "writing", {**data, "parts": []})
    say(chat, "Type or paste your text. Send as many messages as you like, then tap Finish.",
        [[("✅ Finish", "finish")], CANCEL])

def got_file(chat, uid, name, f, caption):
    step, data = get_session(uid)
    if caption.lower().startswith("/submit"):
        code = caption.split()[-1].upper()
        a = q("SELECT id FROM assignments WHERE code=%s", (code,), True)
        if not a:
            return say(chat, "I can't find that code.")
        step, data = "submit", {"aid": a["id"]}
    if step == "submit":
        a = open_assignment(data["aid"])
        if f["name"].lower().endswith(FORMATS[a["format"]]):
            return record(chat, uid, name, a, f["id"], f["name"])
        rows = [CANCEL]
        if a["format"] == "PDF" and kind_of(f["name"]) in ("image", "text", "docx"):
            set_session(uid, "fix", {"aid": a["id"], "file": f})
            rows.insert(0, [("Convert and submit", "fix")])
        return say(chat, f"This needs {a['format']}. Send another file.", rows)
    if step == "more":
        if kind_of(f["name"]) != data["kind"] or len(data["files"]) >= 10:
            return say(chat, "Send the same file type, 10 files at most.")
        data["files"].append(f)
        set_session(uid, "more", data)
        return say(chat, f"{len(data['files'])} files so far.", [[("Done", "done")], CANCEL])
    if step in ("bulk", "marks"):
        header, rows = read_xlsx(download(f["id"]))
        if step == "bulk":
            return bulk(chat, uid, header, rows)
        return marks(chat, uid, data["aid"], header, rows)
    offer(chat, uid, f)

def bulk(chat, uid, header, rows):
    if header[:5] != SHEET:
        raise ValueError("Use the template's column names.")
    good, bad = [], []
    for n, r in enumerate(rows[:100], 2):
        try:
            r = (r + [None] * 5)[:5]
            good.append(check(dict(zip(["title", "content", "format", "tag", "deadline"], r))))
        except ValueError as e:
            bad.append(f"Row {n}: {e}")
    set_session(uid, "bulk_ok", {"rows": good})
    say(chat, f"{len(good)} ready, {len(bad)} with errors.\n" + "\n".join(bad[:15]),
        ([[("Publish valid", "bulkgo")]] if good else []) + [CANCEL])

def marks(chat, uid, aid, header, rows):
    if header[:6] != MARKS:
        raise ValueError("Upload the marksheet you exported.")
    ids = {r["id"] for r in q("SELECT id FROM submissions WHERE assignment_id=%s", (aid,))}
    found = []
    for r in rows:
        r = (r + [None] * 6)[:6]
        if r[0] in ids and r[4] is not None:
            found.append([r[0], str(r[4]), str(r[5] or "")])
    set_session(uid, "marks_ok", {"aid": aid, "rows": found})
    say(chat, f"{len(found)} results ready.", [[("Send", "marksgo")], CANCEL])

def owned(uid, aid):
    a = q("SELECT * FROM assignments WHERE id=%s AND created_by=%s", (aid, uid), True)
    if not a or not is_admin(uid):
        raise ValueError("That isn't your assignment.")
    return a

def send_zip(chat, code, subs):
    """Zip every submission. Telegram caps bot uploads at 50 MB, so split into parts."""
    if not subs:
        return say(chat, "Nobody has submitted yet.", [HOME])
    say(chat, "⏳ Packing the files…")
    clean = lambda t: "".join(c if c.isalnum() or c in " ._-" else "_" for c in t)[-60:]
    buf, part, failed = io.BytesIO(), 1, []
    z = zipfile.ZipFile(buf, "w")
    for n, sub in enumerate(subs, 1):
        try:
            blob = download(sub["file_id"])
        except Exception:
            failed.append(sub["name"])
            continue
        if z.namelist() and buf.tell() + len(blob) > 45 * 1024 * 1024:
            z.close()
            send_file(chat, f"{code}_part{part}.zip", buf.getvalue())
            buf, part = io.BytesIO(), part + 1
            z = zipfile.ZipFile(buf, "w")
        z.writestr(f"{n:02d}_{clean(sub['name'])}_{clean(sub['file_name'])}", blob)
    z.close()
    if z.namelist():
        send_file(chat, f"{code}.zip" if part == 1 else f"{code}_part{part}.zip", buf.getvalue())
    if failed:
        say(chat, "Couldn't fetch work from: " + ", ".join(failed) + ". Try again.")

def on_button(chat, uid, name, key):
    step, data = get_session(uid)
    action, _, arg = key.partition(":")
    if action in ("create", "mine", "bulk", "publish", "bulkgo", "marksgo") and not is_admin(uid):
        return say(chat, "Only HOCs/admins can do that.")
    if action == "help":
        say(chat, HELP)
    elif action == "work":
        rows = q("""SELECT a.code, a.title, a.closed, a.deadline, s.score, s.comment
                    FROM submissions s JOIN assignments a ON a.id=s.assignment_id
                    WHERE s.student_id=%s ORDER BY s.id DESC LIMIT 10""", (uid,))
        lines = []
        for r in rows:
            status = "Closed" if r["closed"] or r["deadline"] <= datetime.now(TZ) else "Open"
            line = f"✅ {r['code']} — {r['title']}: submitted ({status})"
            if r["score"] is not None:
                line += f"\n   Result: {r['score']}"
                if r["comment"]:
                    line += f" — {r['comment']}"
            lines.append(line)
        say(chat, "\n".join(lines) or "You haven't submitted anything yet.",
            [[("📚 Find an assignment", "find")], HOME])
    elif action == "back" and step and step.startswith("new:"):
        ask(chat, uid, ORDER[max(ORDER.index(step[4:]) - 1, 0)], data)
    elif action == "cancel":
        clear(uid)
        menu(chat, uid)
    elif action == "create":
        ask(chat, uid, "title", {})
    elif action in ("val", "days") and step and step.startswith("new:"):
        value = arg
        if action == "days":
            value = (datetime.now(TZ) + timedelta(days=int(arg))).isoformat()
        wizard(chat, uid, step[4:], data, value)
    elif action == "publish" and step == "preview":
        code = publish(uid, check({**data, "deadline": datetime.fromisoformat(data["deadline"])
                                   .astimezone(TZ).strftime("%Y-%m-%d %H:%M")}))
        clear(uid)
        say(chat, f"✅ Published!\nCode: {code}" + share(code), [HOME])
    elif action == "find":
        set_session(uid, "find", {})
        tags = q("SELECT DISTINCT tag FROM assignments WHERE NOT closed AND deadline>now() LIMIT 8")
        say(chat, "Tap a filter or type one.",
            [[(t["tag"], "tag:" + t["tag"])] for t in tags] + [CANCEL])
    elif action == "tag":
        find(chat, arg)
    elif action == "view":
        show(chat, int(arg))
    elif action == "submit":
        set_session(uid, "submit", {"aid": int(arg)})
        typed = [[("✍️ Type it here instead", f"type:{arg}")]] if open_assignment(int(arg))["format"] in ("PDF", "ANY") else []
        say(chat, "Send your file now.", typed + [CANCEL])
    elif action == "fix" and step == "fix":
        f = data["file"]
        convert(chat, uid, name, {"files": [f], "submit": data["aid"]},
                {"image": "img", "text": "text", "docx": "to_pdf"}[kind_of(f["name"])])
    elif action == "convert":
        clear(uid)
        say(chat, "Send me a file and I'll show the choices:\n\nPhotos → PDF\nPDF → Word, PNG, JPG, merge, split\n"
                  "TXT or Markdown → PDF\nCSV ↔ Excel" + ("\nWord (.docx) → PDF" + ("" if SOFFICE else " (simple version)")) +
                  "\n\nOr type your text and get a PDF.", [[("✍️ Type text → PDF", "write")], CANCEL])
    elif action == "more" and step == "convert":
        set_session(uid, "more", data)
        say(chat, "Send the other files, then tap Done.", [[("Done", "done")], CANCEL])
    elif action == "done" and step == "more":
        convert(chat, uid, name, data, "img" if data["kind"] == "image" else "merge")
    elif action == "do" and step == "convert":
        convert(chat, uid, name, data, arg)
    elif action == "split" and step == "convert":
        set_session(uid, "split", data)
        say(chat, "Which pages? For example 2-5 or 1,3,6", [CANCEL])
    elif action == "write":
        set_session(uid, "title", {})
        say(chat, "What title should it have?", [[("Skip", "notitle")], CANCEL])
    elif action == "notitle" and step == "title":
        start_writing(chat, uid, {"title": ""})
    elif action == "type":
        a = open_assignment(int(arg))
        set_session(uid, "details", {"aid": a["id"], "title": a["title"]})
        say(chat, "Send your name, matric number and course, one per line.", [[("Skip", "nodetails")], CANCEL])
    elif action == "nodetails" and step == "details":
        start_writing(chat, uid, data)
    elif action == "finish" and step == "writing":
        finish(chat, uid, data)
    elif action == "send" and step == "confirm":
        record(chat, uid, name, open_assignment(data["aid"]), data["id"], data["name"])
    elif action == "sheet":
        set_session(uid, "sheet", {})
        say(chat, "Type rows, separating cells with |\nName | Score\nAda | 78", [CANCEL])
    elif action == "makesheet" and step == "sheet_ok":
        send_file(chat, "sheet.xlsx", make_xlsx(data["rows"]))
        clear(uid)
    elif action == "bulk":
        set_session(uid, "bulk", {})
        send_file(chat, "template.xlsx", make_xlsx([SHEET]),
                  "Fill this in and send it back. Deadline: YYYY-MM-DD HH:MM")
    elif action == "bulkgo" and step == "bulk_ok":
        clear(uid)
        codes = [f"{publish(uid, a)}  {a['title']}" for a in data["rows"]]
        say(chat, "Published:\n" + "\n".join(codes))
    elif action == "mine":
        rows = q("SELECT id,code,title FROM assignments WHERE created_by=%s ORDER BY id DESC LIMIT 15", (uid,))
        say(chat, "Your assignments:" if rows else "You have none yet.",
            [[(f"{r['code']}  {r['title'][:30]}", f"own:{r['id']}")] for r in rows] + [CANCEL])
    elif action == "own":
        a = owned(uid, int(arg))
        n = q("SELECT count(*) n FROM submissions WHERE assignment_id=%s", (a["id"],), True)["n"]
        i = a["id"]
        rows = [[("📦 Download ZIP", f"get:{i}"), ("📊 Export marksheet", f"export:{i}")],
                [("📝 Upload results", f"marks:{i}")]]
        if not a["closed"]:
            rows.append([("🔒 Close submissions", f"close:{i}")])
        say(chat, f"{a['code']}: {n} submissions{' (closed)' if a['closed'] else ''}", rows + [CANCEL])
    elif action in ("export", "get", "marks", "close"):
        a = owned(uid, int(arg))
        subs = q("SELECT * FROM submissions WHERE assignment_id=%s ORDER BY name", (a["id"],))
        if action == "export":
            rows = [[s["id"], s["name"], stamp(s["submitted_at"]), s["file_name"],
                     s["score"], s["comment"]] for s in subs]
            send_file(chat, f"{a['code']}.xlsx", make_xlsx([MARKS] + rows))
        elif action == "get":
            send_zip(chat, a["code"], subs)
        elif action == "marks":
            set_session(uid, "marks", {"aid": a["id"]})
            say(chat, "Upload the marked sheet.", [CANCEL])
        else:
            q("UPDATE assignments SET closed=TRUE WHERE id=%s", (a["id"],))
            say(chat, f"🔒 {a['code']} is now closed. {len(subs)} submission(s) are available to download.",
                [[("📦 Download ZIP", f"get:{a['id']}"), ("📊 Export marksheet", f"export:{a['id']}")], HOME])
    elif action == "marksgo" and step == "marks_ok":
        a = owned(uid, data["aid"])
        clear(uid)
        sent = 0
        for sid, score, comment in data["rows"]:
            s = q("""UPDATE submissions SET score=%s, comment=%s WHERE id=%s AND assignment_id=%s
                     RETURNING student_id""", (score, comment, sid, a["id"]), True)
            if s:
                r = api("sendMessage", chat_id=s["student_id"],
                        text=f"{a['code']} result: {score}\n{comment}")
                sent += bool(r.get("ok"))
        say(chat, f"Sent {sent} of {len(data['rows'])}.")
    else:
        menu(chat, uid)

def on_message(chat, uid, name, m):
    text = m.get("text", "").strip()
    doc, photo = m.get("document"), m.get("photo")
    if doc or photo:
        item = doc or photo[-1]
        if item.get("file_size", 0) > LIMIT:
            return say(chat, "That file is over 20 MB.")
        fname = doc.get("file_name", "file") if doc else f"photo_{item['file_unique_id']}.jpg"
        return got_file(chat, uid, name, {"id": item["file_id"], "name": fname},
                        m.get("caption", "").strip())
    step, data = get_session(uid)
    low = text.lower()
    if step in ("title", "details", "writing") and text not in NAV and not low.startswith("/"):
        if step == "title":
            return start_writing(chat, uid, {"title": text[:150]})
        if step == "details":
            return start_writing(chat, uid, {**data, "details": text[:300]})
        if sum(len(t) for _, t in data["parts"]) + len(text) > 60000:
            return say(chat, "That's the limit. Tap Finish.", [[("✅ Finish", "finish")], CANCEL])
        q("""UPDATE sessions SET data=jsonb_set(data, '{parts}', (data->'parts') || %s::jsonb)
             WHERE user_id=%s AND step='writing'""", (Json([[m["message_id"], m["text"]]]), uid))
        return say(chat, "Added. Send more or tap Finish.", [[("✅ Finish", "finish")], CANCEL])
    cmd = low.lstrip("/")
    if text in NAV or cmd in ("find", "convert", "sheet", "create", "help"):
        clear(uid)
        return on_button(chat, uid, name, NAV.get(text, cmd))
    if low.startswith("/start "):
        return by_code(chat, text.split()[1])
    if len(low) <= 12 and low[-5:-4] == "-" and low[-4:].isdigit() and not step:
        return by_code(chat, text)
    if low in ("/start", "/cancel"):
        clear(uid)
        menu(chat, uid)
    elif low in ("create assignment", "/create"):
        on_button(chat, uid, name, "create")
    elif low.startswith("assignment create|"):
        parts = text.split("|")[1:]
        if not is_admin(uid) or len(parts) != 5:
            return say(chat, "Teachers only: assignment create|title|instructions|format|filter|YYYY-MM-DD HH:MM")
        preview(chat, uid, check(dict(zip(["title", "content", "format", "tag", "deadline"], parts))))
    elif low.startswith("assignment/"):
        find(chat, text.split("/", 1)[1].strip())
    elif low.startswith("/excel") or step == "sheet":
        body = text[6:] if low.startswith("/excel") else text
        rows = [[c.strip() for c in line.split("|")] for line in body.strip().splitlines()]
        if not rows:
            return on_button(chat, uid, name, "sheet")
        set_session(uid, "sheet_ok", {"rows": rows})
        say(chat, "\n".join(" | ".join(r) for r in rows[:5]) + f"\n\n{len(rows)} rows.",
            [[("Create", "makesheet"), ("Edit", "sheet")], CANCEL])
    elif step and step.startswith("new:"):
        wizard(chat, uid, step[4:], data, text)
    elif step == "find":
        find(chat, text)
    elif step == "split":
        convert(chat, uid, name, data, "split", text)
    else:
        menu(chat, uid)

# ===== GROUP FUN =====
# Quiz: (question, [options], index of the correct option)
QUIZ = [
    ("What is the capital of Australia?", ["Sydney", "Canberra", "Melbourne", "Perth"], 1),
    ("Which planet is the largest?", ["Saturn", "Neptune", "Jupiter", "Earth"], 2),
    ("What is the chemical symbol for gold?", ["Au", "Ag", "Gd", "Go"], 0),
    ("Which is the longest river in Africa?", ["Congo", "Niger", "Zambezi", "Nile"], 3),
    ("In which year did Nigeria become independent?", ["1957", "1960", "1963", "1966"], 1),
    ("Which city was Nigeria's capital before Abuja?", ["Lagos", "Kano", "Ibadan", "Enugu"], 0),
    ("Which planet is the hottest?", ["Mercury", "Mars", "Venus", "Jupiter"], 2),
    ("Who painted the Mona Lisa?", ["Picasso", "Leonardo da Vinci", "Van Gogh", "Michelangelo"], 1),
    ("Which is the largest ocean?", ["Atlantic", "Indian", "Arctic", "Pacific"], 3),
    ("What is the smallest prime number?", ["0", "1", "2", "3"], 2),
    ("Who won the 2018 FIFA World Cup?", ["Croatia", "France", "Brazil", "Germany"], 1),
    ("Who won the 2022 FIFA World Cup?", ["Argentina", "France", "Morocco", "Brazil"], 0),
    ("What is the currency of Japan?", ["Won", "Yuan", "Yen", "Baht"], 2),
    ("How many bones are in an adult human body?", ["186", "206", "226", "246"], 1),
    ("What is the fastest land animal?", ["Lion", "Cheetah", "Horse", "Leopard"], 1),
    ("Which gas do plants take in from the air?", ["Oxygen", "Nitrogen", "Carbon dioxide", "Helium"], 2),
    ("What is the tallest mountain above sea level?", ["K2", "Kilimanjaro", "Everest", "Denali"], 2),
    ("What is the capital of Ghana?", ["Kumasi", "Accra", "Tema", "Lomé"], 1),
    ("Who wrote Romeo and Juliet?", ["Dickens", "Shakespeare", "Chaucer", "Wilde"], 1),
    ("How many legs does a spider have?", ["6", "8", "10", "12"], 1),
    ("Which is the largest country by area?", ["Canada", "China", "USA", "Russia"], 3),
    ("How many continents are there?", ["5", "6", "7", "8"], 2),
]
TRUTHS = ["What's the last lie you told?", "What's your most embarrassing moment?",
          "Who in this group would you swap lives with for a day?", "What's a song you secretly love?",
          "What's the silliest thing you're afraid of?", "What's the worst gift you've ever received?",
          "What's your most useless talent?", "Who was your first crush?",
          "What's the longest you've gone without a bath?", "What's your biggest red flag?"]
DARES = ["Send the 5th photo in your gallery.", "Talk in rhymes for the next 3 messages.",
         "Change your profile photo to a potato for an hour.", "Voice-note yourself singing the chorus of any song.",
         "Write a two-line poem about the last person who messaged you.", "Send your most-used emoji 10 times.",
         "Say something nice about everyone who's online.", "Describe your day as a movie trailer."]
WYR = [("Never use your phone again", "Never watch TV or movies again"),
       ("Always be 10 minutes late", "Always be 20 minutes early"),
       ("Fly", "Be invisible"), ("Have unlimited data", "Have unlimited airtime"),
       ("Live without music", "Live without snacks"), ("Be famous", "Be rich and unknown"),
       ("Speak every language", "Talk to animals"), ("Never sleep", "Never eat"),
       ("Lose your phone for a week", "Lose your wallet for a week")]
BALL = ["Yes, definitely.", "It is certain.", "Without a doubt.", "Most likely.", "Signs point to yes.",
        "Ask again later.", "I can't say right now.", "Don't count on it.", "My sources say no.",
        "Very doubtful.", "Absolutely not.", "The stars say maybe."]
TITLES = ["Chief Gist Officer", "Professional Overthinker", "Snack Inspector", "Meme Lord",
          "Voice-Note Menace", "Senior Vibe Curator", "Keeper of Unread Messages", "Captain Late Reply",
          "Sticker Specialist", "Lord of the Group Chat", "Minister of Banter", "Night Owl Supreme"]
WELCOME = ["Welcome, {n}! Pull up a chair, the gist is hot.", "{n} has entered the chat. Act normal.",
           "A wild {n} appeared! Say hi, everyone.", "Welcome {n}! Please deposit one meme at the door."]
DICE = {"dice": "🎲", "dart": "🎯", "slots": "🎰", "basket": "🏀", "football": "⚽", "bowling": "🎳"}
GROUP_HELP = ("Kelly's group fun:\n/trivia  a question, fastest finger wins\n/leaderboard  trivia winners\n"
              "/truth  /dare  /wyr  party games\n/8ball <question>  ask the ball\n/ship  pair two members\n"
              "/legend  today's legend\n/dice /dart /slots /basket /football /bowling\n\n"
              "Make me an admin so I can see everyone who joins in.")

def remember(chat, user):
    if user and not user.get("is_bot"):
        name = f"{user.get('first_name', '')} {user.get('last_name', '')}".strip() or "Someone"
        q("""INSERT INTO members(chat_id,user_id,name) VALUES(%s,%s,%s) ON CONFLICT(chat_id,user_id)
             DO UPDATE SET name=EXCLUDED.name, seen=now()""", (chat, user["id"], name))

def pick_members(chat, n):
    rows = q("SELECT user_id, name FROM members WHERE chat_id=%s ORDER BY random() LIMIT %s", (chat, n))
    if len(rows) < n:
        raise ValueError(f"I need to have seen at least {n} people chatting here first. Say hi, everyone!")
    return rows

def g_trivia(chat, user, arg):
    i = random.randrange(len(QUIZ))
    text, opts, _ = QUIZ[i]
    order = list(range(4))
    random.shuffle(order)
    api("sendMessage", chat_id=chat, text=f"🧠 TRIVIA\n\n{text}", reply_markup={"inline_keyboard": [
        [{"text": opts[k], "callback_data": f"g:t:{i}:{k}"}] for k in order]})

def g_board(chat, user, arg):
    rows = q("""SELECT name, count(*) n FROM trivia_wins WHERE chat_id=%s GROUP BY user_id, name
                ORDER BY n DESC LIMIT 10""", (chat,))
    medals = ["🥇", "🥈", "🥉"] + ["▫️"] * 7
    api("sendMessage", chat_id=chat, text="🏆 Trivia leaderboard\n\n" + "\n".join(
        f"{medals[k]} {r['name']}: {r['n']}" for k, r in enumerate(rows)) if rows
        else "No trivia winners yet. Try /trivia!")

def g_say(text):
    return lambda chat, user, arg: api("sendMessage", chat_id=chat, text=text() if callable(text) else text)

def g_wyr(chat, user, arg):
    a, b = random.choice(WYR)
    api("sendPoll", chat_id=chat, question="Would you rather…", options=[a, b], is_anonymous=False)

def g_ball(chat, user, arg):
    if not arg.strip():
        return api("sendMessage", chat_id=chat, text="Ask a question first: /8ball will I pass?")
    api("sendMessage", chat_id=chat, text=f"🎱 {random.choice(BALL)}")

def g_ship(chat, user, arg):
    (a, b) = pick_members(chat, 2)
    pct = random.Random(f"{min(a['user_id'], b['user_id'])}{max(a['user_id'], b['user_id'])}").randint(1, 100)
    api("sendMessage", chat_id=chat, text=f"💘 {a['name']} + {b['name']}\nCompatibility: {pct}%")

def g_legend(chat, user, arg):
    today = datetime.now(TZ).date()
    row = q("SELECT name, title FROM daily WHERE chat_id=%s AND day=%s", (chat, today), True)
    if not row:
        p = pick_members(chat, 1)[0]
        q("INSERT INTO daily VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
          (chat, today, p["user_id"], p["name"], random.choice(TITLES)))
        row = q("SELECT name, title FROM daily WHERE chat_id=%s AND day=%s", (chat, today), True)
    api("sendMessage", chat_id=chat, text=f"👑 Legend of the day: {row['name']}\nTitle: {row['title']}")

GROUP_CMDS = {"trivia": g_trivia, "leaderboard": g_board, "8ball": g_ball, "wyr": g_wyr, "ship": g_ship,
              "legend": g_legend, "help": g_say(GROUP_HELP), "start": g_say(GROUP_HELP),
              "truth": g_say(lambda: "🕵️ TRUTH: " + random.choice(TRUTHS)),
              "dare": g_say(lambda: "🔥 DARE: " + random.choice(DARES))}
for _name, _emoji in DICE.items():
    GROUP_CMDS[_name] = lambda chat, user, arg, e=_emoji: api("sendDice", chat_id=chat, emoji=e)

def on_group(m):
    chat, user = m["chat"]["id"], m.get("from") or {}
    for new in m.get("new_chat_members", []):
        if new.get("is_bot"):
            if new.get("username", "").lower() == BOTNAME.lower():
                api("sendMessage", chat_id=chat, text="Hi everyone! 🎉 Make me an admin so I can see who joins.\n\n" + GROUP_HELP)
            continue
        remember(chat, new)
        api("sendMessage", chat_id=chat, text=random.choice(WELCOME).format(n=new.get("first_name", "friend")))
    remember(chat, user)
    text = m.get("text", "")
    if not text.startswith("/"):
        return
    word, _, arg = text.partition(" ")
    cmd, _, target = word[1:].partition("@")
    if target and target.lower() != BOTNAME.lower():
        return
    fn = GROUP_CMDS.get(cmd.lower())
    if fn:
        try:
            fn(chat, user, arg)
        except ValueError as e:
            api("sendMessage", chat_id=chat, text=str(e))

def on_group_button(cb):
    m, user = cb["message"], cb["from"]
    chat, parts = m["chat"]["id"], cb["data"].split(":")
    remember(chat, user)
    if parts[:2] != ["g", "t"]:
        return api("answerCallbackQuery", callback_query_id=cb["id"])
    text, opts, right = QUIZ[int(parts[2])]
    if int(parts[3]) != right:
        return api("answerCallbackQuery", callback_query_id=cb["id"], text="❌ Not that one. Try again!")
    name = user.get("first_name", "Someone")
    won = q("""INSERT INTO trivia_wins VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING user_id""",
            (chat, m["message_id"], user["id"], name), True)
    if not won:
        return api("answerCallbackQuery", callback_query_id=cb["id"], text="Too slow, someone got it!")
    api("answerCallbackQuery", callback_query_id=cb["id"], text="🎉 Correct!")
    api("editMessageText", chat_id=chat, message_id=m["message_id"],
        text=f"🧠 TRIVIA\n\n{text}\n\n🏆 {name} got it first! Answer: {opts[right]}")

# ===== WEBHOOK AND DASHBOARD =====
app = Flask(__name__)
app.secret_key = os.environ["SECRET_KEY"]
app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_SAMESITE="Strict")
HOOK_SECRET = os.environ["WEBHOOK_SECRET"]
PASSWORD = os.environ["DASHBOARD_PASSWORD"]
init_db()
api("setWebhook", url=os.environ["BASE_URL"].rstrip("/") + "/webhook",
    secret_token=HOOK_SECRET, allowed_updates=["message", "callback_query"])

BOTNAME = api("getMe")["result"]["username"]
api("setMyCommands", commands=[{"command": c, "description": d} for c, d in [
    ("start", "Open the menu"), ("find", "Find an assignment"), ("convert", "Convert a file"),
    ("sheet", "Make an Excel sheet"), ("help", "How to use this bot")]])
api("setMyCommands", scope={"type": "all_group_chats"}, commands=[{"command": c, "description": d} for c, d in [
    ("trivia", "Quiz question, fastest wins"), ("leaderboard", "Trivia winners"), ("truth", "Truth question"),
    ("dare", "Dare"), ("wyr", "Would you rather poll"), ("8ball", "Ask the magic ball"),
    ("ship", "Pair two members"), ("legend", "Legend of the day"), ("dice", "Roll a dice"),
    ("slots", "Spin the slots"), ("help", "All group commands")]])

def same(a, b):
    return hmac.compare_digest(a.encode(), b.encode())

@app.post("/webhook")
def webhook():
    if not same(request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), HOOK_SECRET):
        abort(403)
    u = request.get_json()
    if not q("INSERT INTO updates VALUES(%s) ON CONFLICT DO NOTHING RETURNING id", (u["update_id"],), True):
        return "ok"     # Telegram retried an update we already have
    cb = u.get("callback_query")
    m = cb["message"] if cb else u.get("message")
    if not m:
        return "ok"
    if m["chat"]["type"] in ("group", "supergroup"):
        CTX.tapped = None
        try:
            on_group_button(cb) if cb else on_group(m)
        except Exception as e:      # group games must never break the bot
            q("INSERT INTO failures(what,error) VALUES(%s,%s)",
              (f"group {m['chat']['id']}", repr(e).replace(TOKEN, "***")[:500]))
        return "ok"
    if m["chat"]["type"] != "private":
        return "ok"
    user = (cb or m)["from"]
    chat, uid, name = m["chat"]["id"], user["id"], user.get("first_name", "")
    name = f"{name} {user.get('last_name', '')}".strip()
    try:
        q("""INSERT INTO users VALUES(%s,%s,%s) ON CONFLICT(id) DO UPDATE
             SET name=EXCLUDED.name, username=EXCLUDED.username""", (uid, name, user.get("username")))
        CTX.tapped = m["message_id"] if cb else None
        if cb:
            api("answerCallbackQuery", callback_query_id=cb["id"])
            on_button(chat, uid, name, cb["data"])
        else:
            on_message(chat, uid, name, m)
    except ValueError as e:
        say(chat, str(e))
    except Exception as e:
        q("INSERT INTO failures(what,error) VALUES(%s,%s)",
          (f"user {uid}", repr(e).replace(TOKEN, "***")[:500]))
        # Let Telegram retry this update instead of permanently swallowing it.
        q("DELETE FROM updates WHERE id=%s", (u["update_id"],))
        try:
            say(chat, "That didn't work. I'm retrying the request; please wait a moment.")
        except Exception:
            pass
        return "retry", 500
    return "ok"

PAGE = """<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Bot monitor</title><style>
:root{color-scheme:light dark}body{font:15px system-ui;max-width:760px;margin:auto;padding:16px}
td,th{text-align:left;padding:6px 12px 6px 0;overflow-wrap:anywhere}form{margin:0}</style>
{% if not logged %}<h1>Bot monitor</h1><form method=post action=/login>
<input type=password name=password aria-label=Password required> <button>Log in</button></form>
{% else %}<h1>Bot monitor</h1><p>Webhook errors waiting: {{hook.pending_update_count}}.
Last error: {{hook.last_error_message or 'none'}}</p>
<table>{% for k,v in stats.items() %}<tr><th>{{k}}<td>{{v}}{% endfor %}</table>
<h2>Users</h2><table>{% for u in users %}<tr><td>{{u.name}}<td>{{u.id}}<td>
<form method=post action=/role><input type=hidden name=csrf value="{{csrf}}">
<input type=hidden name=id value="{{u.id}}">
<button name=do value="{{'remove' if u.admin else 'add'}}">{{'Remove admin' if u.admin else 'Make admin'}}</button>
</form>{% endfor %}</table>
<h2>Recent failures</h2><table>{% for f in fails %}<tr><td>{{f.at}}<td>{{f.what}}<td>{{f.error}}
{% else %}<tr><td>No failures recorded.{% endfor %}</table>{% endif %}"""

@app.get("/")
def dashboard():
    if not session.get("owner"):
        return render_template_string(PAGE, logged=False)
    stats = q("""SELECT (SELECT count(*) FROM users) "Users",
        (SELECT count(*) FROM assignments) "Assignments",
        (SELECT count(*) FROM submissions) "Submissions" """, one=True)
    users = q("""SELECT u.*, a.user_id IS NOT NULL admin FROM users u
                 LEFT JOIN admins a ON a.user_id=u.id ORDER BY u.name LIMIT 200""")
    return render_template_string(PAGE, logged=True, stats=stats, users=users,
        hook=api("getWebhookInfo").get("result", {}), csrf=session["csrf"],
        fails=q("SELECT * FROM failures ORDER BY at DESC LIMIT 20"))

@app.post("/login")
def login():
    time.sleep(1)   # slows password guessing
    if same(request.form.get("password", ""), PASSWORD):
        session.update(owner=True, csrf=os.urandom(16).hex())
    return redirect("/")

@app.post("/role")
def role():
    if not session.get("owner") or not same(request.form.get("csrf", ""), session["csrf"]):
        abort(403)
    sql = ("INSERT INTO admins VALUES(%s) ON CONFLICT DO NOTHING" if request.form["do"] == "add"
           else "DELETE FROM admins WHERE user_id=%s")
    q(sql, (int(request.form["id"]),))
    return redirect("/")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
