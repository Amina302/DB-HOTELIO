"""
Hotel reservation system, версия 5 (оплата по QR-коду, защита от двойной брони в БД).

Что нового:
  * бронь создаётся со статусом 'pending' (ожидает оплаты); у гостя 24 часа на оплату,
    иначе бронь автоматически отменяется
  * новый дизайн для гостей: картинки отелей и номеров, карточки, поиск с фильтрами
  * панель администратора: дашборд, брони со сменой статусов, платежи, отели (с картинками),
    номера, цены, сотрудники, гости

Роли: guest (видит только своё) и admin (видит и меняет всё).
Запуск:  python app.py   и открыть  http://127.0.0.1:5001
"""
import getpass
import os
import random
import secrets
import socket
from datetime import date, datetime, timedelta
from functools import wraps

import psycopg2
import psycopg2.errors
import psycopg2.extras
from flask import Flask, Response, redirect, render_template_string, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from miniqr import qr_svg  # генератор QR-кодов (файл miniqr.py лежит рядом)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-me-for-real-project")

PAYMENT_HOURS = 24  # сколько часов у гостя на оплату брони
TX_MINUTES = 15     # сколько минут действует QR-код (одна транзакция)

# Адрес, по которому открывается сайт. Чтобы QR сканировался ТЕЛЕФОНОМ, запускайте так:
#     HOST=0.0.0.0 python app.py
# (телефон и компьютер должны быть в одной Wi-Fi сети)
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "5001"))


def lan_ip():
    """IP-адрес компьютера в локальной сети (по нему телефон найдёт сайт)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # пакеты не отправляются, нужен только выбор сетевого интерфейса
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def public_base():
    """Адрес сайта, который попадает в QR-код."""
    if os.environ.get("PUBLIC_URL"):
        return os.environ["PUBLIC_URL"].rstrip("/")
    if HOST == "0.0.0.0":
        return f"http://{lan_ip()}:{PORT}"
    return request.host_url.rstrip("/")

# ---------------------------------------------------------------------------
# 1. База данных
# ---------------------------------------------------------------------------
DB = {
    "dbname": os.environ.get("HOTEL_DB", "hotel"),
    "user": os.environ.get("HOTEL_USER", getpass.getuser()),
    "host": os.environ.get("HOTEL_HOST", "127.0.0.1"),
    "port": int(os.environ.get("HOTEL_PORT", "5432")),
}
if os.environ.get("HOTEL_PASSWORD"):      # the password is never stored in the code or in git
    DB["password"] = os.environ["HOTEL_PASSWORD"]


def query(sql, params=()):
    """SELECT: вернуть список строк (каждая строка - словарь)."""
    conn = psycopg2.connect(**DB)
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    finally:
        conn.close()


def execute(sql, params=()):
    """INSERT / UPDATE."""
    conn = psycopg2.connect(**DB)
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
    finally:
        conn.close()


def transaction(statements):
    """Выполнить несколько запросов в одной транзакции: или все, или ни одного."""
    conn = psycopg2.connect(**DB)
    try:
        with conn:
            with conn.cursor() as cur:
                for sql, params in statements:
                    cur.execute(sql, params)
    finally:
        conn.close()


def next_id(table, column):
    return query(f"SELECT COALESCE(MAX({column}), 0) + 1 AS id FROM {table}")[0]["id"]


def hash_password(password):
    return generate_password_hash(password, method="pbkdf2:sha256")


# ---------------------------------------------------------------------------
# 2. Вспомогательные функции для шаблонов
# ---------------------------------------------------------------------------
STATUS_RU = {
    "pending": "Ожидает оплаты",
    "confirmed": "Подтверждена",
    "checked_in": "Проживает",
    "completed": "Завершена",
    "cancelled": "Отменена",
}
ROOM_STATUS_RU = {"available": "Доступен", "occupied": "Занят", "maintenance": "На ремонте"}
TX_STATUS_RU = {"created": "Ожидает оплаты", "paid": "Оплачена", "expired": "Истекла",
                "cancelled": "Отменена"}
METHOD_RU = {"card": "Банковская карта", "kaspi": "Kaspi", "cash": "Наличные",
             "bank_transfer": "Банковский перевод"}


def to_dt(x):
    if x is None:
        return None
    if isinstance(x, datetime):
        return x
    if isinstance(x, str):
        return datetime.fromisoformat(x)
    return datetime.combine(x, datetime.min.time())


def money(v):
    try:
        return f"{int(round(float(v))):,}".replace(",", " ")
    except (TypeError, ValueError):
        return "0"


def fmt_dt(v):
    d = to_dt(v)
    return d.strftime("%d.%m.%Y %H:%M") if d else ""


def fmt_date(v):
    if v is None:
        return ""
    if isinstance(v, str):
        v = date.fromisoformat(v[:10])
    return v.strftime("%d.%m.%Y")


def hotel_img(h):
    """Картинка отеля: ссылка из базы или сгенерированная иллюстрация."""
    return h.get("image_url") or f"/img/hotel/{h['hotel_id']}.svg"


def time_left(created_at):
    """Сколько времени осталось на оплату: (крайний срок, текст, истекло ли)."""
    deadline = to_dt(created_at) + timedelta(hours=PAYMENT_HOURS)
    left = deadline - datetime.now()
    if left.total_seconds() <= 0:
        return deadline, "время истекло", True
    hours, rest = divmod(int(left.total_seconds()), 3600)
    return deadline, f"{hours} ч {rest // 60} мин", False


app.jinja_env.filters.update(money=money, fmt_dt=fmt_dt, fmt_date=fmt_date)
app.jinja_env.globals.update(STATUS_RU=STATUS_RU, ROOM_STATUS_RU=ROOM_STATUS_RU,
                             METHOD_RU=METHOD_RU, TX_STATUS_RU=TX_STATUS_RU, hotel_img=hotel_img)


# ---------------------------------------------------------------------------
# 3. Автоотмена неоплаченных броней
# ---------------------------------------------------------------------------
def expire_unpaid():
    """Бронь 'pending' старше 24 часов отменяется (номер снова становится свободным)."""
    cutoff = datetime.now() - timedelta(hours=PAYMENT_HOURS)
    execute("UPDATE Reservations SET status = 'cancelled' "
            "WHERE status = 'pending' AND created_at < %s", (cutoff,))
    # QR-коды живут TX_MINUTES минут
    tx_cutoff = datetime.now() - timedelta(minutes=TX_MINUTES)
    execute("UPDATE Transactions SET status = 'expired' "
            "WHERE status = 'created' AND created_at < %s", (tx_cutoff,))


@app.errorhandler(psycopg2.OperationalError)
def database_unavailable(error):
    """PostgreSQL is stopped / unreachable: show a clear message instead of a stack trace."""
    app.logger.error("Database connection failed: %s", error)
    html = ("<h2>База данных временно недоступна / Database is unavailable</h2>"
            "<p>Проверьте, что PostgreSQL запущен: <code>brew services start postgresql@18</code>, "
            "и обновите страницу.</p>")
    return Response(html, status=503, mimetype="text/html")


@app.before_request
def before():
    if request.endpoint in ("static", "img_hotel", "img_room", "img_hero"):
        return
    expire_unpaid()  # проверяем при каждом запросе


# ---------------------------------------------------------------------------
# 4. Картинки (иллюстрации генерируются кодом, интернет не нужен)
# ---------------------------------------------------------------------------
PALETTES = [
    dict(sky=("#312e81", "#fb923c"), sun="#fde68a", far="#4c1d95", mid="#1e1b4b", win="#fde68a"),
    dict(sky=("#0c4a6e", "#7dd3fc"), sun="#fff7ed", far="#075985", mid="#0f172a", win="#fef9c3"),
    dict(sky=("#134e4a", "#5eead4"), sun="#fef3c7", far="#115e59", mid="#042f2e", win="#ecfeff"),
    dict(sky=("#7c2d12", "#fdba74"), sun="#fffbeb", far="#9a3412", mid="#431407", win="#fef3c7"),
    dict(sky=("#1e3a8a", "#93c5fd"), sun="#ffffff", far="#1d4ed8", mid="#172554", win="#e0f2fe"),
    dict(sky=("#581c87", "#f0abfc"), sun="#fdf4ff", far="#6b21a8", mid="#3b0764", win="#fae8ff"),
]


def skyline_svg(W, H, seed, pal, main=True, stars=5):
    rnd = random.Random(seed)
    p = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
         f'preserveAspectRatio="xMidYMid slice">',
         f'<defs><linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">'
         f'<stop offset="0" stop-color="{pal["sky"][0]}"/><stop offset="1" stop-color="{pal["sky"][1]}"/>'
         f'</linearGradient>'
         f'<pattern id="w" width="22" height="28" patternUnits="userSpaceOnUse">'
         f'<rect x="6" y="7" width="10" height="14" rx="2" fill="{pal["win"]}" opacity=".8"/></pattern>'
         f'</defs>',
         f'<rect width="{W}" height="{H}" fill="url(#sky)"/>']
    # звёзды на небе
    for _ in range(26):
        p.append(f'<circle cx="{rnd.randint(0, W)}" cy="{rnd.randint(0, int(H * 0.4))}" '
                 f'r="{rnd.choice([1, 1.5, 2])}" fill="#fff" opacity=".6"/>')
    # солнце / луна
    p.append(f'<circle cx="{rnd.randint(int(W * .15), int(W * .85))}" cy="{int(H * .28)}" '
             f'r="{int(H * .09)}" fill="{pal["sun"]}" opacity=".95"/>')
    # горы
    step = max(W // 8, 1)
    pts = " ".join(f"{x},{int(H * (0.38 + rnd.random() * 0.22))}" for x in range(0, W + step, step))
    p.append(f'<polygon points="0,{H} {pts} {W},{H}" fill="{pal["far"]}" opacity=".85"/>')
    # дома на заднем плане
    x = -10
    ground = int(H * 0.82)
    while x < W:
        bw = rnd.randint(int(W * .05), int(W * .1))
        bh = rnd.randint(int(H * .16), int(H * .42))
        p.append(f'<rect x="{x}" y="{ground - bh}" width="{bw}" height="{bh}" fill="{pal["mid"]}" opacity=".9"/>')
        p.append(f'<rect x="{x}" y="{ground - bh}" width="{bw}" height="{bh}" fill="url(#w)" opacity=".7"/>')
        x += bw + rnd.randint(2, 12)
    if main:
        bw, bh = int(W * .34), int(H * .6)
        bx, by = (W - bw) // 2, ground - bh
        p.append(f'<rect x="{bx}" y="{by}" width="{bw}" height="{bh}" fill="{pal["mid"]}"/>')
        p.append(f'<rect x="{bx}" y="{by}" width="{bw}" height="{bh}" fill="url(#w)"/>')
        p.append(f'<rect x="{bx - 12}" y="{by - 14}" width="{bw + 24}" height="16" fill="{pal["win"]}" opacity=".9"/>')
        p.append(f'<rect x="{W // 2 - 28}" y="{ground - 54}" width="56" height="54" rx="4" fill="{pal["win"]}"/>')
        for i in range(max(1, min(int(stars or 3), 5))):
            cx = W // 2 - (min(int(stars or 3), 5) - 1) * 12 + i * 24
            p.append(f'<circle cx="{cx}" cy="{by - 34}" r="7" fill="{pal["sun"]}"/>')
    p.append(f'<rect y="{ground}" width="{W}" height="{H - ground}" fill="#0b1220" opacity=".85"/>')
    p.append("</svg>")
    return "".join(p)


def room_svg(type_id):
    pal = PALETTES[(type_id or 1) % len(PALETTES)]
    wall1, wall2 = pal["far"], pal["mid"]
    bed = ["#e2e8f0", "#fde68a", "#bfdbfe", "#fecaca", "#d9f99d"][((type_id or 1) - 1) % 5]
    p = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 500" preserveAspectRatio="xMidYMid slice">',
         f'<defs><linearGradient id="wall" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{wall1}"/>'
         f'<stop offset="1" stop-color="{wall2}"/></linearGradient>'
         f'<linearGradient id="sk" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{pal["sky"][0]}"/>'
         f'<stop offset="1" stop-color="{pal["sky"][1]}"/></linearGradient></defs>',
         '<rect width="800" height="500" fill="url(#wall)"/>',
         '<rect y="390" width="800" height="110" fill="#1f2937"/>',
         '<rect x="70" y="70" width="190" height="170" rx="6" fill="#0b1220"/>',
         '<rect x="80" y="80" width="170" height="150" fill="url(#sk)"/>',
         f'<circle cx="190" cy="130" r="22" fill="{pal["sun"]}"/>',
         '<rect x="163" y="80" width="4" height="150" fill="#0b1220"/>',
         '<rect x="80" y="152" width="170" height="4" fill="#0b1220"/>',
         '<rect x="300" y="250" width="380" height="40" rx="8" fill="#374151"/>',
         '<rect x="300" y="200" width="380" height="60" rx="10" fill="#4b5563"/>',
         f'<rect x="310" y="285" width="360" height="80" rx="12" fill="{bed}"/>',
         '<rect x="310" y="318" width="360" height="47" rx="10" fill="#94a3b8" opacity=".55"/>',
         '<rect x="330" y="262" width="110" height="34" rx="14" fill="#fff"/>',
         '<rect x="540" y="262" width="110" height="34" rx="14" fill="#fff"/>',
         '<rect x="700" y="300" width="50" height="90" rx="4" fill="#374151"/>',
         f'<rect x="718" y="240" width="14" height="60" fill="{pal["win"]}"/>',
         f'<polygon points="706,242 744,242 734,206 716,206" fill="{pal["win"]}"/>']
    if type_id in (4,):
        p.append(f'<rect x="90" y="330" width="170" height="60" rx="10" fill="{bed}"/>')
        p.append('<rect x="100" y="318" width="60" height="24" rx="10" fill="#fff"/>')
    if type_id in (3, 5):
        p.append('<rect x="60" y="300" width="190" height="64" rx="12" fill="#92400e"/>')
        p.append('<rect x="60" y="270" width="190" height="40" rx="12" fill="#b45309"/>')
    if type_id == 5:
        p.append(f'<rect x="270" y="90" width="260" height="90" rx="4" fill="{pal["sun"]}" opacity=".18"/>')
    p.append("</svg>")
    return "".join(p)


def svg_response(svg):
    return Response(svg, mimetype="image/svg+xml", headers={"Cache-Control": "public, max-age=3600"})


@app.route("/img/hero.svg")
def img_hero():
    return svg_response(skyline_svg(1600, 560, 42, PALETTES[0], main=False))


@app.route("/img/hotel/<int:hid>.svg")
def img_hotel(hid):
    rows = query("SELECT city, stars FROM Hotels WHERE hotel_id = %s", (hid,))
    city, stars = (rows[0]["city"], rows[0]["stars"]) if rows else ("", 4)
    pal = PALETTES[(hid * 3 + len(city)) % len(PALETTES)]
    return svg_response(skyline_svg(800, 500, hid * 131 + 7, pal, main=True, stars=stars))


@app.route("/img/room/<int:tid>.svg")
def img_room(tid):
    return svg_response(room_svg(tid))


# ---------------------------------------------------------------------------
# 5. Защита страниц
# ---------------------------------------------------------------------------
def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect("/login?err=1&msg=Сначала войдите в аккаунт")
        return f(*args, **kwargs)
    return wrapper


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect("/login?err=1&msg=Сначала войдите в аккаунт")
        if session.get("role") != "admin":
            return redirect("/?err=1&msg=У вас нет доступа к этому разделу")
        return f(*args, **kwargs)
    return wrapper


# ---------------------------------------------------------------------------
# 6. Оформление (два макета: для гостей и для администратора)
# ---------------------------------------------------------------------------
BASE_CSS = """
:root{--navy:#0f2b46;--teal:#0e7c7b;--teal2:#14a3a1;--gold:#f4a52c;--bg:#f4f7fa;--card:#fff;
      --text:#1d2733;--muted:#6b7a89;--line:#e4eaf0;--red:#d64545;--green:#2e9e5b}
*{box-sizing:border-box}
body{margin:0;font-family:-apple-system,"Segoe UI",Helvetica,Arial,sans-serif;background:var(--bg);color:var(--text)}
a{color:var(--teal)}
h1{margin:0 0 14px;font-size:28px} h2{margin:26px 0 12px;font-size:20px}
.btn,button{background:var(--teal);color:#fff;border:0;padding:10px 18px;border-radius:10px;cursor:pointer;
  text-decoration:none;font-size:14px;font-weight:600;display:inline-block}
.btn:hover,button:hover{background:var(--teal2)}
.btn.gold{background:var(--gold);color:#3a2600}.btn.red,button.red{background:var(--red)}
.btn.ghost{background:#fff;color:var(--teal);border:1px solid var(--teal)}
.btn.small,button.small{padding:6px 12px;font-size:13px}
input,select{padding:9px 10px;font-size:14px;border:1px solid #cfd8e2;border-radius:8px;background:#fff}
label{display:inline-block;margin:6px 14px 6px 0;font-size:13px;color:var(--muted)}
label input,label select{display:block;margin-top:4px;color:var(--text)}
.msg{background:#e6f4ea;border:1px solid #9ad0a8;padding:11px 15px;border-radius:10px;margin-bottom:18px}
.msg.err{background:#fdecea;border-color:#f1a9a0}
.badge{padding:3px 10px;border-radius:12px;font-size:12px;font-weight:600;background:#e4eaf0;display:inline-block}
.badge.pending{background:#fff1c7;color:#7a5300}.badge.confirmed{background:#d9ecff;color:#0b4a8f}
.badge.checked_in{background:#e0f5e8;color:#16613a}.badge.completed{background:#e3e8ee;color:#455566}
.badge.cancelled{background:#fbdcd8;color:#8a1f16}
.badge.created{background:#fff1c7;color:#7a5300}.badge.paid{background:#e0f5e8;color:#16613a}
.badge.expired{background:#e3e8ee;color:#455566}
.mono{font-family:Menlo,Consolas,monospace;font-size:13px}
.box{background:var(--card);border-radius:14px;padding:20px;box-shadow:0 2px 10px #0f2b4614;margin-bottom:20px}
.narrow{max-width:440px}.narrow label{display:block;margin-right:0}.narrow input{width:100%}
table{border-collapse:collapse;width:100%;background:#fff;border-radius:12px;overflow:hidden;box-shadow:0 2px 10px #0f2b4614}
th,td{padding:10px 13px;border-bottom:1px solid var(--line);text-align:left;font-size:14px;vertical-align:middle}
th{background:#eef3f8;color:#3b4b5c}
.cards{display:flex;gap:16px;flex-wrap:wrap;margin-bottom:8px}
.stat{background:#fff;padding:18px 22px;border-radius:14px;box-shadow:0 2px 10px #0f2b4614;min-width:160px}
.stat b{font-size:28px;display:block;color:var(--navy)}.stat span{color:var(--muted);font-size:13px}
form.inline{display:inline;margin:0}
.muted{color:var(--muted)}
"""

USER_LAYOUT = """
<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ title }} - Hotel Reservation</title>
<style>""" + BASE_CSS + """
header.top{background:var(--navy);padding:0 32px;display:flex;align-items:center;height:62px;position:sticky;top:0;z-index:5}
.brand{color:#fff;font-weight:800;font-size:19px;text-decoration:none;margin-right:36px}
header.top nav a{color:#cfe0ee;text-decoration:none;margin-right:22px;font-weight:600;font-size:15px}
header.top nav a:hover{color:#fff}
header.top .who{margin-left:auto;color:#cfe0ee;font-size:14px}
header.top .who a{color:#fff;margin-left:16px;font-weight:600;text-decoration:none}
main{max-width:1150px;margin:0 auto;padding:26px 22px 60px}
.hero{background:linear-gradient(#0f2b46aa,#0f2b46dd),url(/img/hero.svg) center/cover;color:#fff;
  padding:56px 36px 40px;border-radius:0 0 26px 26px;margin:-26px -22px 28px}
.hero h1{font-size:38px;max-width:620px;line-height:1.15}
.hero p{max-width:560px;color:#d5e3ef;font-size:17px}
.searchbar{background:#fff;color:var(--text);border-radius:16px;padding:14px 18px;margin-top:26px;
  display:flex;flex-wrap:wrap;align-items:flex-end;box-shadow:0 8px 30px #0006}
.searchbar label{margin:4px 14px 4px 0}
.hotels-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:20px}
.hotel-card{background:#fff;border-radius:16px;overflow:hidden;box-shadow:0 2px 12px #0f2b4620;display:block;
  text-decoration:none;color:inherit;transition:transform .15s}
.hotel-card:hover{transform:translateY(-4px)}
.hotel-card img{width:100%;height:170px;object-fit:cover;display:block}
.hotel-card .in{padding:14px 16px}.hotel-card h3{margin:0 0 4px;font-size:17px}
.stars{color:var(--gold);letter-spacing:1px}
.price{color:var(--teal);font-weight:800}
.room-card{display:flex;background:#fff;border-radius:16px;overflow:hidden;box-shadow:0 2px 12px #0f2b4620;margin-bottom:16px}
.room-card .pic{position:relative;width:300px;flex-shrink:0}
.room-card .pic img.main{width:100%;height:100%;min-height:190px;object-fit:cover;display:block}
.room-card .pic img.thumb{position:absolute;right:10px;bottom:10px;width:92px;height:62px;object-fit:cover;
  border:3px solid #fff;border-radius:10px}
.room-card .info{padding:16px 20px;flex:1;display:flex;flex-direction:column}
.room-card h3{margin:0 0 4px}.room-card .grow{flex:1}
.room-card .side{padding:16px 20px;text-align:right;display:flex;flex-direction:column;justify-content:center;
  border-left:1px solid var(--line);min-width:190px}
.big{font-size:24px;font-weight:800;color:var(--navy)}
.booking{display:flex;background:#fff;border-radius:16px;overflow:hidden;box-shadow:0 2px 12px #0f2b4620;margin-bottom:16px}
.booking img{width:220px;object-fit:cover;flex-shrink:0}
.booking .in{padding:16px 20px;flex:1}.booking h3{margin:0 0 6px}
.warn{background:#fff6dd;border:1px solid #f1d27a;border-radius:10px;padding:10px 14px;margin:10px 0;font-size:14px}
.methods{display:flex;gap:14px;margin:14px 0}
.methods label{border:2px solid var(--line);border-radius:12px;padding:14px 20px;cursor:pointer;color:var(--text);
  font-weight:600;margin:0;display:flex;align-items:center;gap:10px}
.methods input{margin:0}
.summary{display:flex;gap:20px;align-items:center;flex-wrap:wrap}
.summary img{width:260px;height:160px;object-fit:cover;border-radius:14px}
.qrbox{display:flex;gap:30px;align-items:center;flex-wrap:wrap}
.qrimg{background:#fff;border:3px solid var(--acc,#0e7c7b);border-radius:18px;padding:10px;line-height:0}
.qrimg svg{width:270px;height:270px}
.pulse{color:var(--muted);font-size:14px}
footer{text-align:center;color:var(--muted);font-size:13px;padding:20px}
@media(max-width:760px){.room-card,.booking{flex-direction:column}.room-card .pic,.booking img{width:100%}
 .room-card .side{border-left:0;text-align:left}}
</style></head><body>
<header class="top">
  <a class="brand" href="/">🏨 Hotel Reservation</a>
  <nav>
    {% if role == 'guest' %}<a href="/">Главная</a><a href="/search">Поиск номеров</a><a href="/my">Мои брони</a>{% endif %}
  </nav>
  <span class="who">
    {% if role %}{{ name }}<a href="/logout">Выйти</a>
    {% else %}<a href="/login">Войти</a><a href="/register">Регистрация</a>{% endif %}
  </span>
</header>
<main>
  {% if msg %}<div class="msg {{ 'err' if err else '' }}">{{ msg }}</div>{% endif %}
  {{ body|safe }}
</main>
<footer>Учебный проект: система бронирования отелей</footer>
</body></html>
"""

ADMIN_LAYOUT = """
<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ title }} - Админ-панель</title>
<style>""" + BASE_CSS + """
.adm{display:flex;min-height:100vh}
aside{width:230px;background:var(--navy);padding:18px 0;flex-shrink:0}
aside .logo{color:#fff;font-weight:800;font-size:18px;padding:0 22px 18px}
aside a{display:block;color:#bcd0e2;text-decoration:none;padding:10px 22px;font-size:14px;font-weight:600}
aside a:hover{background:#ffffff14;color:#fff}
aside a.on{background:var(--teal);color:#fff}
aside .sec{color:#6f8aa3;font-size:11px;letter-spacing:1px;padding:16px 22px 6px;text-transform:uppercase}
.content{flex:1;min-width:0}
.bar{background:#fff;padding:12px 28px;display:flex;justify-content:flex-end;gap:16px;border-bottom:1px solid var(--line);font-size:14px}
main{padding:26px 28px 60px}
.filters{display:flex;flex-wrap:wrap;align-items:flex-end;gap:6px;margin-bottom:16px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:20px}
@media(max-width:900px){.grid2{grid-template-columns:1fr}aside{width:170px}}
.room-card{display:flex;background:#fff;border-radius:14px;overflow:hidden;box-shadow:0 2px 10px #0f2b4614;margin-bottom:14px}
.room-card .pic{width:200px;position:relative;flex-shrink:0}.room-card .pic img.main{width:100%;height:100%;object-fit:cover}
.room-card .pic img.thumb{display:none}
.room-card .info{padding:14px 18px;flex:1}.room-card .side{padding:14px 18px;text-align:right;min-width:170px}
.big{font-size:20px;font-weight:800}.stars{color:var(--gold)}
.summary{display:flex;gap:20px;align-items:center;flex-wrap:wrap}.summary img{width:220px;border-radius:12px}
.thumbimg{width:70px;height:46px;object-fit:cover;border-radius:6px}
</style></head><body>
<div class="adm">
<aside>
  <div class="logo">🏨 Админ-панель</div>
  <a href="/admin" class="{{ 'on' if active == 'dash' }}">Дашборд</a>
  <div class="sec">Бронирование</div>
  <a href="/admin/reservations" class="{{ 'on' if active == 'res' }}">Брони</a>
  <a href="/admin/payments" class="{{ 'on' if active == 'pay' }}">Платежи</a>
  <a href="/admin/transactions" class="{{ 'on' if active == 'tx' }}">Транзакции</a>
  <a href="/search" class="{{ 'on' if active == 'search' }}">Новая бронь</a>
  <div class="sec">Каталог</div>
  <a href="/admin/hotels" class="{{ 'on' if active == 'hotels' }}">Отели</a>
  <a href="/admin/rooms" class="{{ 'on' if active == 'rooms' }}">Номера</a>
  <a href="/admin/prices" class="{{ 'on' if active == 'prices' }}">Цены</a>
  <div class="sec">Люди</div>
  <a href="/admin/guests" class="{{ 'on' if active == 'guests' }}">Гости</a>
  <a href="/admin/employees" class="{{ 'on' if active == 'emp' }}">Сотрудники</a>
</aside>
<div class="content">
  <div class="bar"><span>{{ name }} (администратор)</span><a href="/logout">Выйти</a></div>
  <main>
    {% if msg %}<div class="msg {{ 'err' if err else '' }}">{{ msg }}</div>{% endif %}
    {{ body|safe }}
  </main>
</div></div></body></html>
"""


def page(title, body_template, active="", **ctx):
    body = render_template_string(body_template, **ctx)
    layout = ADMIN_LAYOUT if session.get("role") == "admin" else USER_LAYOUT
    return render_template_string(
        layout, title=title, body=body, active=active,
        role=session.get("role"), name=session.get("name"),
        msg=request.args.get("msg"), err=request.args.get("err"))


def back(url, msg, err=False):
    return redirect(f"{url}?{'err=1&' if err else ''}msg={msg}")


# ---------------------------------------------------------------------------
# 7. Регистрация, вход, выход
# ---------------------------------------------------------------------------
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        f = request.form
        email = f["email"].strip().lower()
        password = f["password"]
        if len(password) < 6:
            return back("/register", "Пароль должен быть не короче 6 символов", True)
        if password != f["password2"]:
            return back("/register", "Пароли не совпадают", True)
        if query("SELECT 1 FROM Users WHERE email = %s", (email,)):
            return back("/register", "Этот email уже зарегистрирован", True)
        guest_id, user_id = next_id("Guests", "guest_id"), next_id("Users", "user_id")
        try:
            transaction([
                ("""INSERT INTO Guests (guest_id, full_name, email, phone, passport_number, date_of_birth)
                    VALUES (%s, %s, %s, %s, %s, %s)""",
                 (guest_id, f["full_name"].strip(), email, f["phone"].strip() or None,
                  f["passport_number"].strip() or None, f["date_of_birth"] or None)),
                ("""INSERT INTO Users (user_id, email, password_hash, role, guest_id)
                    VALUES (%s, %s, %s, 'guest', %s)""",
                 (user_id, email, hash_password(password), guest_id)),
            ])
        except psycopg2.errors.UniqueViolation:
            return back("/register", "Такой email или паспорт уже есть в базе", True)
        return back("/login", "Регистрация прошла успешно. Теперь войдите")
    return page("Регистрация", """
      <h1>Регистрация</h1>
      <form class="box narrow" method="post">
        <label>ФИО <input name="full_name" required></label>
        <label>Email <input type="email" name="email" required></label>
        <label>Телефон <input name="phone"></label>
        <label>Паспорт <input name="passport_number"></label>
        <label>Дата рождения <input type="date" name="date_of_birth"></label>
        <label>Пароль (не короче 6 символов) <input type="password" name="password" required></label>
        <label>Повторите пароль <input type="password" name="password2" required></label>
        <button>Зарегистрироваться</button>
      </form>""")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        rows = query("""SELECT u.user_id, u.password_hash, u.role, u.guest_id, g.full_name
                        FROM Users u LEFT JOIN Guests g ON g.guest_id = u.guest_id
                        WHERE u.email = %s""", (email,))
        if not rows or not check_password_hash(rows[0]["password_hash"], request.form["password"]):
            return back("/login", "Неверный email или пароль", True)
        u = rows[0]
        session.clear()
        session.update(user_id=u["user_id"], role=u["role"], guest_id=u["guest_id"],
                       name=u["full_name"] or "Администратор")
        return redirect("/admin" if u["role"] == "admin" else "/")
    return page("Вход", """
      <h1>Вход</h1>
      <form class="box narrow" method="post">
        <label>Email <input type="email" name="email" required></label>
        <label>Пароль <input type="password" name="password" required></label>
        <button>Войти</button>
      </form>
      <p>Нет аккаунта? <a href="/register">Зарегистрируйтесь</a></p>""")


@app.route("/logout")
def logout():
    session.clear()
    return back("/login", "Вы вышли из аккаунта")


# ---------------------------------------------------------------------------
# 8. Главная для гостей
# ---------------------------------------------------------------------------
def default_dates():
    return (date.today() + timedelta(days=1)).isoformat(), (date.today() + timedelta(days=4)).isoformat()


def search_form(cities, city="", check_in="", check_out="", guests="2"):
    return render_template_string("""
      <form class="searchbar" action="/search" method="get">
        <label>Город <select name="city">{% for c in cities %}<option {{ 'selected' if c == city }}>{{ c }}</option>{% endfor %}</select></label>
        <label>Заезд <input type="date" name="check_in" value="{{ check_in }}" min="{{ today }}" required></label>
        <label>Выезд <input type="date" name="check_out" value="{{ check_out }}" min="{{ today }}" required></label>
        <label>Гостей <select name="guests">{% for n in range(1, 7) %}<option {{ 'selected' if n|string == guests }}>{{ n }}</option>{% endfor %}</select></label>
        <button style="margin-bottom:6px">Найти номера</button>
      </form>""", cities=cities, city=city, check_in=check_in, check_out=check_out, guests=guests,
                                  today=date.today().isoformat())


@app.route("/")
def home():
    role = session.get("role")
    if role == "admin":
        return redirect("/admin")
    if role == "guest":
        cities = [r["city"] for r in query("SELECT DISTINCT city FROM Hotels ORDER BY city")]
        d_in, d_out = default_dates()
        hotels = query("""
            SELECT h.hotel_id, h.name, h.city, h.stars, h.image_url, MIN(t.price_per_night) AS price_from
            FROM Hotels h
            LEFT JOIN Rooms ro ON ro.hotel_id = h.hotel_id
            LEFT JOIN RoomTypes t ON t.room_type_id = ro.room_type_id
            GROUP BY h.hotel_id, h.name, h.city, h.stars, h.image_url
            ORDER BY h.hotel_id""")
        return page("Главная", """
          <div class="hero">
            <h1>Найдите идеальный отель для своей поездки</h1>
            <p>Здравствуйте, {{ name }}! Выберите город и даты, а оплатить бронь можно в течение 24 часов.</p>
            {{ form|safe }}
          </div>
          <h2>Наши отели</h2>
          <div class="hotels-grid">
          {% for h in hotels %}
            <a class="hotel-card" href="/search?city={{ h.city }}&check_in={{ d_in }}&check_out={{ d_out }}&guests=2">
              <img src="{{ hotel_img(h) }}" alt="{{ h.name }}">
              <div class="in"><h3>{{ h.name }}</h3>
                <div class="stars">{{ '★' * (h.stars or 0) }}</div>
                <div class="muted">{{ h.city }}</div>
                <div>от <span class="price">{{ h.price_from|money }} тг</span> / ночь</div>
              </div>
            </a>
          {% endfor %}
          </div>""", name=session.get("name"), form=search_form(cities, cities[0] if cities else "", d_in, d_out),
                    hotels=hotels, d_in=d_in, d_out=d_out)
    return page("Главная", """
      <div class="hero">
        <h1>Бронируйте отели легко и быстро</h1>
        <p>Зарегистрируйтесь, чтобы искать свободные номера, бронировать и оплачивать онлайн.</p>
        <p><a class="btn gold" href="/register">Регистрация</a>
           <a class="btn ghost" href="/login">Войти</a></p>
      </div>""")


# ---------------------------------------------------------------------------
# 9. Поиск, бронирование, оплата, мои брони (гость и администратор)
# ---------------------------------------------------------------------------
@app.route("/search")
@login_required
def search():
    cities = [r["city"] for r in query("SELECT DISTINCT city FROM Hotels ORDER BY city")]
    d_in, d_out = default_dates()
    city = request.args.get("city", "")
    check_in = request.args.get("check_in") or d_in
    check_out = request.args.get("check_out") or d_out
    guests = request.args.get("guests", "2")
    rows, nights = None, 0
    if city:
        try:
            nights = (date.fromisoformat(check_out) - date.fromisoformat(check_in)).days
            n_guests = int(guests)
        except ValueError:
            return back("/search", "Некорректные даты", True)
        if nights <= 0:
            return back("/search", "Дата выезда должна быть позже даты заезда", True)
        rows = query("""
            SELECT ro.room_id, ro.room_number, h.hotel_id, h.name AS hotel, h.city, h.stars, h.image_url,
                   t.room_type_id, t.name AS type, t.capacity, t.price_per_night, t.description
            FROM Rooms ro
            JOIN Hotels h ON h.hotel_id = ro.hotel_id
            JOIN RoomTypes t ON t.room_type_id = ro.room_type_id
            WHERE h.city = %s AND t.capacity >= %s AND ro.status <> 'maintenance'
              AND NOT EXISTS (
                  SELECT 1 FROM Reservation_Rooms rr
                  JOIN Reservations r ON r.reservation_id = rr.reservation_id
                  WHERE rr.room_id = ro.room_id AND r.status <> 'cancelled'
                    AND r.check_in_date < %s AND r.check_out_date > %s)
            ORDER BY h.name, t.price_per_night""", (city, n_guests, check_out, check_in))
    return page("Поиск номеров", """
      <h1>Поиск свободных номеров</h1>
      {{ form|safe }}
      {% if rows is not none %}
        <h2>Найдено номеров: {{ rows|length }} <span class="muted" style="font-size:15px">
          · {{ check_in|fmt_date }} - {{ check_out|fmt_date }}, ночей: {{ nights }}</span></h2>
        {% if not rows %}<div class="box">Свободных номеров на эти даты нет. Попробуйте другие даты или город.</div>{% endif %}
        {% for r in rows %}
        <div class="room-card">
          <div class="pic"><img class="main" src="{{ hotel_img(r) }}" alt=""><img class="thumb" src="/img/room/{{ r.room_type_id }}.svg" alt=""></div>
          <div class="info">
            <h3>{{ r.hotel }}</h3>
            <div class="stars">{{ '★' * (r.stars or 0) }}</div>
            <div class="muted">{{ r.city }} · номер {{ r.room_number }}</div>
            <div class="grow"><p><b>{{ r.type }}</b>, до {{ r.capacity }} гостей.<br>
              <span class="muted">{{ r.description or '' }}</span></p></div>
          </div>
          <div class="side">
            <div class="muted">{{ r.price_per_night|money }} тг / ночь</div>
            <div class="big">{{ (r.price_per_night * nights)|money }} тг</div>
            <div class="muted" style="margin-bottom:10px">за {{ nights }} н.</div>
            <a class="btn gold" href="/book?room_id={{ r.room_id }}&check_in={{ check_in }}&check_out={{ check_out }}">Забронировать</a>
          </div>
        </div>
        {% endfor %}
      {% endif %}""", active="search", form=search_form(cities, city, check_in, check_out, guests),
                rows=rows, nights=nights, check_in=check_in, check_out=check_out)


@app.route("/book", methods=["GET", "POST"])
@login_required
def book():
    data = request.values
    try:
        room_id = int(data.get("room_id", 0))
        d_in = date.fromisoformat(data.get("check_in", ""))
        d_out = date.fromisoformat(data.get("check_out", ""))
    except ValueError:
        return back("/search", "Некорректные данные для бронирования", True)
    check_in, check_out = d_in.isoformat(), d_out.isoformat()
    if d_out <= d_in:
        return back("/search", "Дата выезда должна быть позже даты заезда", True)
    if d_in < date.today():
        return back("/search", "Дата заезда не может быть в прошлом", True)
    room = query("""
        SELECT ro.room_id, ro.room_number, h.hotel_id, h.name AS hotel, h.city, h.stars, h.image_url,
               t.room_type_id, t.name AS type, t.price_per_night
        FROM Rooms ro JOIN Hotels h ON h.hotel_id = ro.hotel_id
        JOIN RoomTypes t ON t.room_type_id = ro.room_type_id
        WHERE ro.room_id = %s""", (room_id,))
    if not room:
        return back("/search", "Номер не найден", True)
    room = room[0]
    nights = (d_out - d_in).days
    total = room["price_per_night"] * nights  # цена считается на сервере
    is_admin = session.get("role") == "admin"

    if request.method == "POST":
        guest_id = int(data["guest_id"]) if is_admin else session["guest_id"]
        if query("""SELECT 1 FROM Reservation_Rooms rr
                    JOIN Reservations r ON r.reservation_id = rr.reservation_id
                    WHERE rr.room_id = %s AND r.status <> 'cancelled'
                      AND r.check_in_date < %s AND r.check_out_date > %s""", (room_id, check_out, check_in)):
            return back("/search", "Номер уже занят на эти даты", True)
        new_id = next_id("Reservations", "reservation_id")
        try:
            transaction([
                ("""INSERT INTO Reservations (reservation_id, check_in_date, check_out_date, status,
                        total_price, created_at, guest_id) VALUES (%s, %s, %s, 'pending', %s, %s, %s)""",
                 (new_id, check_in, check_out, total, datetime.now(), guest_id)),
                ("INSERT INTO Reservation_Rooms (reservation_id, room_id) VALUES (%s, %s)", (new_id, room_id)),
            ])
        except psycopg2.errors.ExclusionViolation:
            # trigger trg_double_booking: someone booked this room a moment ago (race condition)
            return back("/search", "Номер уже занят на эти даты", True)
        except psycopg2.errors.UniqueViolation:
            # two guests got the same new reservation_id at the same moment
            return back("/search", "Не удалось создать бронь, попробуйте ещё раз", True)
        if is_admin:
            return back("/admin/reservations", f"Бронь №{new_id} создана и ожидает оплаты")
        return back(f"/pay/{new_id}", f"Бронь №{new_id} создана. Оплатите её в течение {PAYMENT_HOURS} часов")

    guests = query("SELECT guest_id, full_name FROM Guests ORDER BY full_name") if is_admin else []
    return page("Бронирование", """
      <h1>Подтверждение бронирования</h1>
      <div class="box summary">
        <img src="{{ hotel_img(room) }}" alt="">
        <div>
          <h2 style="margin-top:0">{{ room.hotel }}</h2>
          <div class="stars">{{ '★' * (room.stars or 0) }}</div>
          <div class="muted">{{ room.city }} · {{ room.type }}, номер {{ room.room_number }}</div>
          <p>{{ check_in|fmt_date }} - {{ check_out|fmt_date }}, ночей: {{ nights }}<br>
             Итого: <span class="big">{{ total|money }} тг</span></p>
        </div>
      </div>
      <form class="box" method="post">
        <input type="hidden" name="room_id" value="{{ room.room_id }}">
        <input type="hidden" name="check_in" value="{{ check_in }}">
        <input type="hidden" name="check_out" value="{{ check_out }}">
        {% if is_admin %}
          <label>Гость <select name="guest_id">{% for g in guests %}<option value="{{ g.guest_id }}">{{ g.full_name }}</option>{% endfor %}</select></label>
        {% else %}
          <p>Бронь будет оформлена на: <b>{{ name }}</b></p>
        {% endif %}
        <div class="warn">После бронирования у гостя есть <b>24 часа</b> на оплату. Если оплата не поступит,
          бронь отменится автоматически, а номер снова станет доступным.</div>
        <button>Забронировать</button>
      </form>""", active="search", room=room, check_in=check_in, check_out=check_out,
                nights=nights, total=total, guests=guests, is_admin=is_admin, name=session.get("name"))


def new_tx_code():
    return f"TX-{date.today():%Y%m%d}-{secrets.token_hex(4).upper()}"


def load_tx(code):
    rows = query("""
        SELECT x.transaction_id, x.tx_code, x.reservation_id, x.method, x.amount, x.status, x.created_at,
               r.guest_id, r.status AS res_status
        FROM Transactions x JOIN Reservations r ON r.reservation_id = x.reservation_id
        WHERE x.tx_code = %s""", (code,))
    return rows[0] if rows else None


def tx_expires_at(created_at):
    return to_dt(created_at) + timedelta(minutes=TX_MINUTES)


def complete_transaction(code):
    """Банк подтвердил платёж: создаём платёж, закрываем транзакцию, подтверждаем бронь."""
    x = load_tx(code)
    if not x:
        return False, "Транзакция не найдена"
    if x["status"] == "paid":
        return False, "Эта транзакция уже оплачена"
    if x["status"] != "created" or datetime.now() > tx_expires_at(x["created_at"]):
        return False, "Срок действия QR-кода истёк. Создайте новый платёж"
    if x["res_status"] != "pending":
        return False, "Бронь уже не ожидает оплаты"
    pid = next_id("Payments", "payment_id")
    transaction([
        ("""INSERT INTO Payments (payment_id, amount, payment_method, payment_date, status, reservation_id)
            VALUES (%s, %s, %s, %s, 'paid', %s)""",
         (pid, x["amount"], x["method"], date.today(), x["reservation_id"])),
        ("UPDATE Transactions SET status = 'paid', paid_at = %s, payment_id = %s "
         "WHERE tx_code = %s AND status = 'created'", (datetime.now(), pid, code)),
        ("UPDATE Reservations SET status = 'confirmed' WHERE reservation_id = %s AND status = 'pending'",
         (x["reservation_id"],)),
    ])
    return True, f"Оплата прошла успешно. Бронь №{x['reservation_id']} подтверждена"


@app.route("/pay/<int:rid>", methods=["GET", "POST"])
@login_required
def pay(rid):
    """Шаг 1: выбор способа оплаты. Кнопка «Оплатить» создаёт транзакцию и открывает QR-код."""
    if session.get("role") == "admin":
        return back("/admin/reservations", "Администратор отмечает оплату в списке броней", True)
    rows = query("""
        SELECT r.reservation_id, r.status, r.total_price, r.created_at, r.check_in_date, r.check_out_date,
               h.hotel_id, h.name AS hotel, h.city, h.stars, h.image_url, ro.room_number, t.name AS type
        FROM Reservations r
        JOIN Reservation_Rooms rr ON rr.reservation_id = r.reservation_id
        JOIN Rooms ro ON ro.room_id = rr.room_id
        JOIN Hotels h ON h.hotel_id = ro.hotel_id
        JOIN RoomTypes t ON t.room_type_id = ro.room_type_id
        WHERE r.reservation_id = %s AND r.guest_id = %s""", (rid, session["guest_id"]))
    if not rows:
        return back("/my", "Бронь не найдена", True)
    r = rows[0]
    if r["status"] != "pending":
        msg = "Бронь отменена, так как оплата не поступила вовремя" if r["status"] == "cancelled" \
            else "Эта бронь не требует оплаты"
        return back("/my", msg, r["status"] == "cancelled")
    deadline, left_text, expired = time_left(r["created_at"])

    if request.method == "POST":
        method = request.form.get("method")
        if method not in ("card", "kaspi"):
            return back(f"/pay/{rid}", "Выберите способ оплаты", True)
        # если QR этого способа ещё действует, показываем его же
        cutoff = datetime.now() - timedelta(minutes=TX_MINUTES)
        active = query("""SELECT tx_code FROM Transactions
                          WHERE reservation_id = %s AND status = 'created' AND method = %s AND created_at > %s""",
                       (rid, method, cutoff))
        if active:
            code = active[0]["tx_code"]
        else:
            code = new_tx_code()
            transaction([
                ("UPDATE Transactions SET status = 'cancelled' WHERE reservation_id = %s AND status = 'created'",
                 (rid,)),
                ("""INSERT INTO Transactions (transaction_id, tx_code, reservation_id, method, amount, status, created_at)
                    VALUES (%s, %s, %s, %s, %s, 'created', %s)""",
                 (next_id("Transactions", "transaction_id"), code, rid, method, r["total_price"], datetime.now())),
            ])
        return redirect(f"/pay/tx/{code}")

    return page("Оплата", """
      <h1>Оплата бронирования №{{ r.reservation_id }}</h1>
      <div class="box summary">
        <img src="{{ hotel_img(r) }}" alt="">
        <div>
          <h2 style="margin-top:0">{{ r.hotel }}</h2>
          <div class="muted">{{ r.city }} · {{ r.type }}, номер {{ r.room_number }}</div>
          <p>{{ r.check_in_date|fmt_date }} - {{ r.check_out_date|fmt_date }}<br>
             К оплате: <span class="big">{{ r.total_price|money }} тг</span></p>
        </div>
      </div>
      <div class="warn">Оплатить нужно до <b>{{ deadline|fmt_dt }}</b> (осталось {{ left_text }}).
        Иначе бронь будет автоматически отменена.</div>
      <form class="box" method="post">
        <b>Способ оплаты</b>
        <div class="methods">
          <label><input type="radio" name="method" value="card" checked> 💳 Банковская карта (QR)</label>
          <label><input type="radio" name="method" value="kaspi"> 🟥 Kaspi (QR)</label>
        </div>
        <p class="muted">После нажатия «Оплатить» появится QR-код. Демонстрационная оплата: деньги не списываются.</p>
        <button>Оплатить {{ r.total_price|money }} тг</button>
        <a class="btn ghost" href="/my">Оплатить позже</a>
      </form>""", r=r, deadline=deadline, left_text=left_text)


def owned_tx(code):
    x = load_tx(code)
    if not x or not session.get("guest_id") or x["guest_id"] != session["guest_id"]:
        return None
    return x


@app.route("/pay/tx/<code>")
@login_required
def pay_tx(code):
    """Шаг 2: страница с QR-кодом и данными транзакции."""
    x = owned_tx(code)
    if not x:
        return back("/my", "Транзакция не найдена", True)
    if x["status"] == "paid":
        return back("/my", f"Оплата прошла успешно. Бронь №{x['reservation_id']} подтверждена")
    expires = tx_expires_at(x["created_at"])
    if x["status"] != "created" or datetime.now() > expires:
        return back(f"/pay/{x['reservation_id']}",
                    "Срок действия QR-кода истёк. Нажмите «Оплатить», чтобы создать новый", True)
    if x["res_status"] != "pending":
        return back("/my", "Бронь уже не ожидает оплаты", True)
    qr_url = f"{public_base()}/qr/{code}"
    phone_ready = HOST != "127.0.0.1" or bool(os.environ.get("PUBLIC_URL"))
    left_min = max(1, int((expires - datetime.now()).total_seconds() // 60) + 1)
    return page("Оплата по QR", """
      <h1>Оплата по QR-коду</h1>
      <div class="box qrbox" style="--acc: {{ '#f14635' if x.method == 'kaspi' else '#1f4fd8' }}">
        <div class="qrimg">{{ svg|safe }}</div>
        <div style="flex:1;min-width:260px">
          <h2 style="margin-top:0">{{ 'Kaspi' if x.method == 'kaspi' else 'Банковская карта' }}</h2>
          <div class="big">{{ x.amount|money }} тг</div>
          <p>Транзакция: <span class="mono">{{ x.tx_code }}</span><br>
             Бронь №{{ x.reservation_id }}<br>
             QR-код действует ещё <b>{{ left_min }} мин</b></p>
          <p>{% if x.method == 'kaspi' %}Откройте приложение Kaspi.kz и отсканируйте QR-код.
             {% else %}Отсканируйте QR-код в приложении вашего банка.{% endif %}</p>
          <p class="muted" style="font-size:13px">Ссылка из QR-кода: <span class="mono">{{ qr_url }}</span></p>
          {% if not phone_ready %}<div class="warn">Сейчас QR откроется только на этом компьютере. Чтобы оплатить
            с телефона, запустите сайт командой <span class="mono">HOST=0.0.0.0 python app.py</span>
            (телефон и компьютер должны быть в одной Wi-Fi сети).</div>{% endif %}
          <p class="pulse" id="st">⏳ Ожидаем подтверждение платежа от банка...</p>
          <form class="inline" method="post" action="/pay/tx/{{ x.tx_code }}/confirm">
            <button>Я оплатила (демо)</button></form>
          <form class="inline" method="post" action="/pay/tx/{{ x.tx_code }}/cancel">
            <button class="red">Отменить платёж</button></form>
          <p class="muted" style="font-size:13px;margin-top:14px">Демо-режим: в настоящей системе банк сам
            сообщает об оплате. Экран «банка» можно открыть в соседней вкладке:
            <a href="/qr/{{ x.tx_code }}" target="_blank">открыть</a>. После подтверждения эта страница обновится сама.</p>
        </div>
      </div>
      <script>
        setInterval(function () {
          fetch('/pay/tx/{{ x.tx_code }}/status').then(function (r) { return r.json(); })
            .then(function (d) { if (d.status !== 'created') { location.reload(); } });
        }, 3000);
      </script>""", x=x, svg=qr_svg(qr_url, scale=7), left_min=left_min, qr_url=qr_url, phone_ready=phone_ready)


@app.route("/pay/tx/<code>/status")
@login_required
def pay_tx_status(code):
    x = owned_tx(code)
    if not x:
        return {"status": "unknown"}, 404
    return {"status": x["status"]}


@app.route("/pay/tx/<code>/confirm", methods=["POST"])
@login_required
def pay_tx_confirm(code):
    x = owned_tx(code)
    if not x:
        return back("/my", "Транзакция не найдена", True)
    ok, msg = complete_transaction(code)
    return back("/my", msg) if ok else back(f"/pay/{x['reservation_id']}", msg, True)


@app.route("/pay/tx/<code>/cancel", methods=["POST"])
@login_required
def pay_tx_cancel(code):
    x = owned_tx(code)
    if not x:
        return back("/my", "Транзакция не найдена", True)
    execute("UPDATE Transactions SET status = 'cancelled' WHERE tx_code = %s AND status = 'created'", (code,))
    return back(f"/pay/{x['reservation_id']}", "Платёж отменён. Можно выбрать способ оплаты заново")


BANK_PAGE = """
<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Банк (демо)</title>
<style>body{font-family:-apple-system,Helvetica,Arial,sans-serif;background:#eef2f6;margin:0;
display:flex;justify-content:center;padding:30px 16px}
.card{background:#fff;border-radius:20px;padding:26px;max-width:380px;width:100%;box-shadow:0 6px 30px #0002}
.top{color:#fff;margin:-26px -26px 20px;padding:20px 26px;border-radius:20px 20px 0 0}
.big{font-size:32px;font-weight:800;margin:6px 0}.muted{color:#6b7a89;font-size:14px}
.mono{font-family:Menlo,Consolas,monospace;font-size:13px}
button{width:100%;padding:14px;border:0;border-radius:12px;color:#fff;font-size:16px;font-weight:700;cursor:pointer}
.ok{background:#e6f4ea;border:1px solid #9ad0a8;padding:12px;border-radius:10px}
.bad{background:#fdecea;border:1px solid #f1a9a0;padding:12px;border-radius:10px}</style></head><body>
<div class="card">
  <div class="top" style="background: {{ '#f14635' if x.method == 'kaspi' else '#1f4fd8' }}">
    <b>{{ 'Kaspi.kz' if x.method == 'kaspi' else 'Банк' }} (демо-экран)</b></div>
  <div class="muted">Получатель: Hotel Reservation<br>Бронь №{{ x.reservation_id }}</div>
  <div class="big">{{ x.amount|money }} тг</div>
  <div class="muted">Транзакция: <span class="mono">{{ x.tx_code }}</span></div><br>
  {% if message %}<div class="{{ 'ok' if done else 'bad' }}">{{ message }}</div>
  {% elif can_pay %}
    <form method="post"><button style="background: {{ '#f14635' if x.method == 'kaspi' else '#1f4fd8' }}">Подтвердить платёж</button></form>
  {% else %}<div class="bad">Платёж недоступен: {{ TX_STATUS_RU.get(x.status, x.status) }}</div>{% endif %}
</div></body></html>
"""


@app.route("/qr/<code>", methods=["GET", "POST"])
def qr_bank(code):
    """Экран «банка»: сюда ведёт QR-код. Подтверждение платежа имитирует ответ банка."""
    x = load_tx(code)
    if not x:
        return "Транзакция не найдена", 404
    message, done = None, False
    if request.method == "POST":
        done, message = complete_transaction(code)
        x = load_tx(code)
    can_pay = (x["status"] == "created" and x["res_status"] == "pending"
               and datetime.now() <= tx_expires_at(x["created_at"]))
    return render_template_string(BANK_PAGE, x=x, message=message, done=done, can_pay=can_pay)


@app.route("/my")
@login_required
def my_reservations():
    if not session.get("guest_id"):
        return redirect("/admin/reservations")
    rows = query("""
        SELECT r.reservation_id, r.check_in_date, r.check_out_date, r.status, r.total_price, r.created_at,
               (SELECT MAX(x.tx_code) FROM Transactions x
                WHERE x.reservation_id = r.reservation_id AND x.status = 'paid') AS tx_code,
               h.hotel_id, h.name AS hotel, h.city, h.image_url,
               MIN(ro.room_number) AS room_number, MIN(ro.room_type_id) AS room_type_id
        FROM Reservations r
        JOIN Reservation_Rooms rr ON rr.reservation_id = r.reservation_id
        JOIN Rooms ro ON ro.room_id = rr.room_id
        JOIN Hotels h ON h.hotel_id = ro.hotel_id
        WHERE r.guest_id = %s
        GROUP BY r.reservation_id, r.check_in_date, r.check_out_date, r.status, r.total_price,
                 r.created_at, h.hotel_id, h.name, h.city, h.image_url
        ORDER BY r.created_at DESC""", (session["guest_id"],))
    for r in rows:
        r["left_text"] = time_left(r["created_at"])[1] if r["status"] == "pending" else ""
    return page("Мои брони", """
      <h1>Мои бронирования</h1>
      {% if not rows %}<div class="box">У вас пока нет бронирований. <a href="/search">Найти номер</a></div>{% endif %}
      {% for r in rows %}
      <div class="booking">
        <img src="{{ hotel_img(r) }}" alt="">
        <div class="in">
          <h3>{{ r.hotel }} <span class="badge {{ r.status }}">{{ STATUS_RU[r.status] }}</span></h3>
          <div class="muted">{{ r.city }} · номер {{ r.room_number }} · бронь №{{ r.reservation_id }}</div>
          <p>{{ r.check_in_date|fmt_date }} - {{ r.check_out_date|fmt_date }}<br>
             Сумма: <b>{{ r.total_price|money }} тг</b></p>
          {% if r.tx_code %}<div class="muted" style="margin-bottom:8px">Транзакция: <span class="mono">{{ r.tx_code }}</span></div>{% endif %}
          {% if r.status == 'pending' %}
            <div class="warn">Оплатите в течение: <b>{{ r.left_text }}</b>, иначе бронь отменится автоматически.</div>
            <a class="btn gold" href="/pay/{{ r.reservation_id }}">Оплатить</a>
          {% endif %}
          {% if r.status in ('pending', 'confirmed') %}
            <form class="inline" method="post" action="/cancel/{{ r.reservation_id }}">
              <button class="red small">Отменить бронь</button></form>
          {% endif %}
        </div>
      </div>
      {% endfor %}""", rows=rows)


@app.route("/cancel/<int:rid>", methods=["POST"])
@login_required
def cancel(rid):
    """Гость отменяет только СВОЮ бронь."""
    if session.get("role") == "admin":
        transaction([
            ("UPDATE Reservations SET status = 'cancelled' WHERE reservation_id = %s", (rid,)),
            ("UPDATE Transactions SET status = 'cancelled' WHERE reservation_id = %s AND status = 'created'", (rid,)),
        ])
        return back("/admin/reservations", f"Бронь №{rid} отменена")
    transaction([
        ("""UPDATE Reservations SET status = 'cancelled'
            WHERE reservation_id = %s AND guest_id = %s AND status IN ('pending', 'confirmed')""",
         (rid, session["guest_id"])),
        ("""UPDATE Transactions SET status = 'cancelled'
            WHERE reservation_id = %s AND status = 'created'
              AND reservation_id IN (SELECT reservation_id FROM Reservations WHERE guest_id = %s)""",
         (rid, session["guest_id"])),
    ])
    return back("/my", f"Бронь №{rid} отменена")


# ---------------------------------------------------------------------------
# 10. Панель администратора
# ---------------------------------------------------------------------------
@app.route("/admin")
@admin_required
def admin_dashboard():
    count = lambda t: query(f"SELECT COUNT(*) AS n FROM {t}")[0]["n"]
    revenue = query("SELECT COALESCE(SUM(amount), 0) AS s FROM Payments WHERE status = 'paid'")[0]["s"]
    pending = query("SELECT COUNT(*) AS n FROM Reservations WHERE status = 'pending'")[0]["n"]
    by_status = query("SELECT status, COUNT(*) AS n FROM Reservations GROUP BY status ORDER BY n DESC")
    top = query("""
        SELECT h.name, h.city, SUM(p.amount) AS revenue
        FROM Payments p
        JOIN (SELECT DISTINCT rr.reservation_id, ro.hotel_id
              FROM Reservation_Rooms rr JOIN Rooms ro ON ro.room_id = rr.room_id) x
          ON x.reservation_id = p.reservation_id
        JOIN Hotels h ON h.hotel_id = x.hotel_id
        WHERE p.status = 'paid'
        GROUP BY h.name, h.city ORDER BY revenue DESC LIMIT 5""")
    latest = query("""
        SELECT r.reservation_id, g.full_name, r.status, r.total_price, r.created_at
        FROM Reservations r JOIN Guests g ON g.guest_id = r.guest_id
        ORDER BY r.created_at DESC LIMIT 6""")
    return page("Дашборд", """
      <h1>Дашборд</h1>
      <div class="cards">
        <div class="stat"><b>{{ revenue|money }} тг</b><span>Оплачено всего</span></div>
        <div class="stat"><b>{{ pending }}</b><span>Ждут оплаты</span></div>
        <div class="stat"><b>{{ n.res }}</b><span>Всего броней</span></div>
        <div class="stat"><b>{{ n.hotels }}</b><span>Отелей</span></div>
        <div class="stat"><b>{{ n.rooms }}</b><span>Номеров</span></div>
        <div class="stat"><b>{{ n.guests }}</b><span>Гостей</span></div>
        <div class="stat"><b>{{ n.users }}</b><span>Аккаунтов</span></div>
      </div>
      <div class="grid2">
        <div><h2>Брони по статусам</h2>
          <table><tr><th>Статус</th><th>Количество</th></tr>
          {% for s in by_status %}<tr><td><span class="badge {{ s.status }}">{{ STATUS_RU.get(s.status, s.status) }}</span></td><td>{{ s.n }}</td></tr>{% endfor %}
          </table></div>
        <div><h2>Выручка по отелям</h2>
          <table><tr><th>Отель</th><th>Город</th><th>Оплачено, тг</th></tr>
          {% for t in top %}<tr><td>{{ t.name }}</td><td>{{ t.city }}</td><td>{{ t.revenue|money }}</td></tr>{% endfor %}
          </table></div>
      </div>
      <h2>Последние брони</h2>
      <table><tr><th>№</th><th>Гость</th><th>Статус</th><th>Сумма, тг</th><th>Создана</th></tr>
      {% for r in latest %}<tr><td>{{ r.reservation_id }}</td><td>{{ r.full_name }}</td>
        <td><span class="badge {{ r.status }}">{{ STATUS_RU.get(r.status, r.status) }}</span></td>
        <td>{{ r.total_price|money }}</td><td>{{ r.created_at|fmt_dt }}</td></tr>{% endfor %}
      </table>""", active="dash", revenue=revenue, pending=pending, by_status=by_status, top=top, latest=latest,
                n=dict(res=count("Reservations"), hotels=count("Hotels"), rooms=count("Rooms"),
                       guests=count("Guests"), users=count("Users")))


@app.route("/admin/reservations")
@admin_required
def admin_reservations():
    status = request.args.get("status", "")
    q = request.args.get("q", "").strip().lower()
    sql = """
        SELECT r.reservation_id, g.full_name, h.name AS hotel, h.city, r.check_in_date, r.check_out_date,
               r.status, r.total_price, r.created_at, COUNT(ro.room_id) AS rooms
        FROM Reservations r
        JOIN Guests g ON g.guest_id = r.guest_id
        JOIN Reservation_Rooms rr ON rr.reservation_id = r.reservation_id
        JOIN Rooms ro ON ro.room_id = rr.room_id
        JOIN Hotels h ON h.hotel_id = ro.hotel_id
        WHERE 1 = 1"""
    params = []
    if status:
        sql += " AND r.status = %s"
        params.append(status)
    if q:
        sql += " AND LOWER(g.full_name) LIKE %s"
        params.append(f"%{q}%")
    sql += """ GROUP BY r.reservation_id, g.full_name, h.name, h.city, r.check_in_date, r.check_out_date,
                        r.status, r.total_price, r.created_at
               ORDER BY r.created_at DESC"""
    rows = query(sql, params)
    return page("Брони", """
      <h1>Бронирования</h1>
      <form class="filters" method="get">
        <label>Статус <select name="status"><option value="">Все</option>
          {% for k, v in STATUS_RU.items() %}<option value="{{ k }}" {{ 'selected' if k == status }}>{{ v }}</option>{% endfor %}
        </select></label>
        <label>Гость <input name="q" value="{{ q }}" placeholder="часть имени"></label>
        <button style="margin-bottom:6px">Показать</button>
      </form>
      <p class="muted">Найдено: {{ rows|length }}</p>
      <table><tr><th>№</th><th>Гость</th><th>Отель</th><th>Заезд</th><th>Выезд</th><th>Сумма, тг</th>
        <th>Статус</th><th>Действия</th></tr>
      {% for r in rows %}
        <tr><td>{{ r.reservation_id }}</td><td>{{ r.full_name }}</td><td>{{ r.hotel }}<br><span class="muted">{{ r.city }}</span></td>
        <td>{{ r.check_in_date|fmt_date }}</td><td>{{ r.check_out_date|fmt_date }}</td><td>{{ r.total_price|money }}</td>
        <td><span class="badge {{ r.status }}">{{ STATUS_RU.get(r.status, r.status) }}</span></td>
        <td>
          {% if r.status == 'pending' %}
            <form class="inline" method="post" action="/admin/reservation/{{ r.reservation_id }}/markpaid"><button class="small">Оплачено</button></form>
          {% endif %}
          {% if r.status == 'confirmed' %}
            <form class="inline" method="post" action="/admin/reservation/{{ r.reservation_id }}/checkin"><button class="small">Заселить</button></form>
          {% endif %}
          {% if r.status == 'checked_in' %}
            <form class="inline" method="post" action="/admin/reservation/{{ r.reservation_id }}/complete"><button class="small">Выселить</button></form>
          {% endif %}
          {% if r.status in ('pending', 'confirmed') %}
            <form class="inline" method="post" action="/admin/reservation/{{ r.reservation_id }}/cancel"><button class="small red">Отменить</button></form>
          {% endif %}
        </td></tr>
      {% endfor %}</table>""", active="res", rows=rows, status=status, q=q)


@app.route("/admin/reservation/<int:rid>/<action>", methods=["POST"])
@admin_required
def admin_reservation_action(rid, action):
    if action == "cancel":
        transaction([
            ("UPDATE Reservations SET status='cancelled' WHERE reservation_id=%s "
             "AND status IN ('pending','confirmed')", (rid,)),
            ("UPDATE Transactions SET status='cancelled' WHERE reservation_id=%s AND status='created'", (rid,)),
        ])
        msg = f"Бронь №{rid} отменена"
    elif action == "checkin":
        execute("UPDATE Reservations SET status='checked_in' WHERE reservation_id=%s AND status='confirmed'", (rid,))
        msg = f"Гость по брони №{rid} заселён"
    elif action == "complete":
        execute("UPDATE Reservations SET status='completed' WHERE reservation_id=%s AND status='checked_in'", (rid,))
        msg = f"Бронь №{rid} завершена"
    elif action == "markpaid":
        rows = query("SELECT total_price FROM Reservations WHERE reservation_id=%s AND status='pending'", (rid,))
        if not rows:
            return back("/admin/reservations", "Бронь не ожидает оплаты", True)
        pid = next_id("Payments", "payment_id")
        transaction([
            ("UPDATE Reservations SET status='confirmed' WHERE reservation_id=%s AND status='pending'", (rid,)),
            ("""INSERT INTO Payments (payment_id, amount, payment_method, payment_date, status, reservation_id)
                VALUES (%s, %s, 'cash', %s, 'paid', %s)""", (pid, rows[0]["total_price"], date.today(), rid)),
        ])
        msg = f"Оплата брони №{rid} внесена (наличные)"
    else:
        return back("/admin/reservations", "Неизвестное действие", True)
    return back("/admin/reservations", msg)


@app.route("/admin/payments")
@admin_required
def admin_payments():
    rows = query("""
        SELECT p.payment_id, p.amount, p.payment_method, p.payment_date, p.status, p.reservation_id, g.full_name,
               tx.tx_code
        FROM Payments p
        JOIN Reservations r ON r.reservation_id = p.reservation_id
        JOIN Guests g ON g.guest_id = r.guest_id
        LEFT JOIN Transactions tx ON tx.payment_id = p.payment_id
        ORDER BY p.payment_date DESC, p.payment_id DESC""")
    by_method = query("""SELECT payment_method, COUNT(*) AS n, SUM(amount) AS total
                         FROM Payments WHERE status = 'paid' GROUP BY payment_method ORDER BY total DESC""")
    return page("Платежи", """
      <h1>Платежи</h1>
      <h2 style="margin-top:0">Оплачено по способам</h2>
      <div class="cards">
        {% for m in by_method %}<div class="stat"><b>{{ m.total|money }} тг</b>
          <span>{{ METHOD_RU.get(m.payment_method, m.payment_method) }}, платежей: {{ m.n }}</span></div>{% endfor %}
      </div>
      <h2>Все платежи</h2>
      <table><tr><th>№</th><th>Бронь</th><th>Гость</th><th>Способ</th><th>Транзакция</th><th>Дата</th><th>Сумма, тг</th><th>Статус</th></tr>
      {% for p in rows %}<tr><td>{{ p.payment_id }}</td><td>{{ p.reservation_id }}</td><td>{{ p.full_name }}</td>
        <td>{{ METHOD_RU.get(p.payment_method, p.payment_method) }}</td><td class="mono">{{ p.tx_code or '-' }}</td><td>{{ p.payment_date|fmt_date }}</td>
        <td>{{ p.amount|money }}</td><td>{{ p.status }}</td></tr>{% endfor %}
      </table>""", active="pay", rows=rows, by_method=by_method)


@app.route("/admin/transactions")
@admin_required
def admin_transactions():
    status = request.args.get("status", "")
    sql = """SELECT x.transaction_id, x.tx_code, x.reservation_id, x.method, x.amount, x.status,
                    x.created_at, x.paid_at, g.full_name
             FROM Transactions x
             JOIN Reservations r ON r.reservation_id = x.reservation_id
             JOIN Guests g ON g.guest_id = r.guest_id"""
    params = []
    if status:
        sql += " WHERE x.status = %s"
        params.append(status)
    rows = query(sql + " ORDER BY x.created_at DESC", params)
    summary = query("""SELECT status, COUNT(*) AS n, COALESCE(SUM(amount), 0) AS total
                       FROM Transactions GROUP BY status ORDER BY n DESC""")
    return page("Транзакции", """
      <h1>Транзакции оплаты</h1>
      <div class="cards">
        {% for s in summary %}<div class="stat"><b>{{ s.n }}</b>
          <span>{{ TX_STATUS_RU.get(s.status, s.status) }}, на {{ s.total|money }} тг</span></div>{% endfor %}
      </div>
      <form class="filters" method="get">
        <label>Статус <select name="status"><option value="">Все</option>
          {% for k, v in TX_STATUS_RU.items() %}<option value="{{ k }}" {{ 'selected' if k == status }}>{{ v }}</option>{% endfor %}
        </select></label><button style="margin-bottom:6px">Показать</button>
      </form>
      <table><tr><th>Код транзакции</th><th>Бронь</th><th>Гость</th><th>Способ</th><th>Сумма, тг</th>
        <th>Статус</th><th>Создана</th><th>Оплачена</th></tr>
      {% for x in rows %}<tr><td class="mono">{{ x.tx_code }}</td><td>{{ x.reservation_id }}</td><td>{{ x.full_name }}</td>
        <td>{{ METHOD_RU.get(x.method, x.method) }}</td><td>{{ x.amount|money }}</td>
        <td><span class="badge {{ x.status }}">{{ TX_STATUS_RU.get(x.status, x.status) }}</span></td>
        <td>{{ x.created_at|fmt_dt }}</td><td>{{ x.paid_at|fmt_dt }}</td></tr>{% endfor %}
      </table>""", active="tx", rows=rows, status=status, summary=summary)


@app.route("/admin/hotels", methods=["GET", "POST"])
@admin_required
def admin_hotels():
    if request.method == "POST":
        f = request.form
        execute("""INSERT INTO Hotels (hotel_id, name, address, city, stars, phone, image_url)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (next_id("Hotels", "hotel_id"), f["name"].strip(), f["address"].strip(), f["city"].strip(),
                 int(f["stars"]), f["phone"].strip() or None, f["image_url"].strip() or None))
        return back("/admin/hotels", "Отель добавлен")
    rows = query("""
        SELECT h.hotel_id, h.name, h.city, h.address, h.stars, h.phone, h.image_url, COUNT(ro.room_id) AS rooms
        FROM Hotels h LEFT JOIN Rooms ro ON ro.hotel_id = h.hotel_id
        GROUP BY h.hotel_id, h.name, h.city, h.address, h.stars, h.phone, h.image_url
        ORDER BY h.hotel_id""")
    return page("Отели", """
      <h1>Отели</h1>
      <form class="box" method="post">
        <b>Добавить отель</b><br>
        <label>Название <input name="name" required></label>
        <label>Город <input name="city" required></label>
        <label>Адрес <input name="address" required></label>
        <label>Звёзды <select name="stars">{% for n in range(5, 0, -1) %}<option>{{ n }}</option>{% endfor %}</select></label>
        <label>Телефон <input name="phone"></label>
        <label>Ссылка на картинку <input name="image_url" placeholder="необязательно"></label>
        <button>Добавить</button>
      </form>
      <table><tr><th></th><th>ID</th><th>Название</th><th>Город</th><th>Адрес</th><th>★</th><th>Номеров</th><th></th></tr>
      {% for h in rows %}<tr><td><img class="thumbimg" src="{{ hotel_img(h) }}" alt=""></td>
        <td>{{ h.hotel_id }}</td><td>{{ h.name }}</td><td>{{ h.city }}</td><td>{{ h.address }}</td>
        <td>{{ h.stars }}</td><td>{{ h.rooms }}</td>
        <td><a class="btn small ghost" href="/admin/hotels/{{ h.hotel_id }}">Изменить</a></td></tr>{% endfor %}
      </table>""", active="hotels", rows=rows)


@app.route("/admin/hotels/<int:hid>", methods=["GET", "POST"])
@admin_required
def admin_hotel_edit(hid):
    rows = query("SELECT * FROM Hotels WHERE hotel_id = %s", (hid,))
    if not rows:
        return back("/admin/hotels", "Отель не найден", True)
    if request.method == "POST":
        f = request.form
        execute("""UPDATE Hotels SET name=%s, city=%s, address=%s, stars=%s, phone=%s, image_url=%s
                   WHERE hotel_id=%s""",
                (f["name"].strip(), f["city"].strip(), f["address"].strip(), int(f["stars"]),
                 f["phone"].strip() or None, f["image_url"].strip() or None, hid))
        return back("/admin/hotels", "Данные отеля сохранены")
    return page("Изменить отель", """
      <h1>Изменить отель №{{ h.hotel_id }}</h1>
      <div class="box summary"><img src="{{ hotel_img(h) }}" alt="">
        <div class="muted">Чтобы поставить свою картинку, вставьте ссылку на изображение или путь вида
          <b>/static/hotels/1.jpg</b> (файл лежит в папке static рядом с app.py). Пустое поле вернёт
          иллюстрацию по умолчанию.</div></div>
      <form class="box" method="post">
        <label>Название <input name="name" value="{{ h.name }}" required></label>
        <label>Город <input name="city" value="{{ h.city }}" required></label>
        <label>Адрес <input name="address" value="{{ h.address }}" required></label>
        <label>Звёзды <select name="stars">{% for n in range(5, 0, -1) %}<option {{ 'selected' if n == h.stars }}>{{ n }}</option>{% endfor %}</select></label>
        <label>Телефон <input name="phone" value="{{ h.phone or '' }}"></label>
        <label>Картинка <input name="image_url" value="{{ h.image_url or '' }}" style="width:340px"></label><br>
        <button>Сохранить</button> <a class="btn ghost" href="/admin/hotels">Назад</a>
      </form>""", active="hotels", h=rows[0])


@app.route("/admin/rooms", methods=["GET", "POST"])
@admin_required
def admin_rooms():
    if request.method == "POST":
        f = request.form
        try:
            execute("""INSERT INTO Rooms (room_id, room_number, floor, status, hotel_id, room_type_id)
                       VALUES (%s, %s, %s, 'available', %s, %s)""",
                    (next_id("Rooms", "room_id"), f["room_number"].strip(), int(f["floor"] or 1),
                     int(f["hotel_id"]), int(f["room_type_id"])))
        except psycopg2.errors.UniqueViolation:
            return back("/admin/rooms", "В этом отеле уже есть номер с таким номером", True)
        return back("/admin/rooms", "Номер добавлен")
    hotel_id = request.args.get("hotel_id", "")
    hotels = query("SELECT hotel_id, name FROM Hotels ORDER BY name")
    types = query("SELECT room_type_id, name FROM RoomTypes ORDER BY room_type_id")
    sql = """SELECT ro.room_id, ro.room_number, ro.floor, ro.status, h.name AS hotel, t.name AS type
             FROM Rooms ro JOIN Hotels h ON h.hotel_id = ro.hotel_id
             JOIN RoomTypes t ON t.room_type_id = ro.room_type_id"""
    params = []
    if hotel_id:
        sql += " WHERE ro.hotel_id = %s"
        params.append(int(hotel_id))
    rows = query(sql + " ORDER BY h.name, ro.room_number", params)
    return page("Номера", """
      <h1>Номера</h1>
      <form class="box" method="post">
        <b>Добавить номер</b><br>
        <label>Отель <select name="hotel_id">{% for h in hotels %}<option value="{{ h.hotel_id }}">{{ h.name }}</option>{% endfor %}</select></label>
        <label>Номер <input name="room_number" size="6" required></label>
        <label>Этаж <input type="number" name="floor" value="1" style="width:80px"></label>
        <label>Тип <select name="room_type_id">{% for t in types %}<option value="{{ t.room_type_id }}">{{ t.name }}</option>{% endfor %}</select></label>
        <button>Добавить</button>
      </form>
      <form class="filters" method="get">
        <label>Показать отель <select name="hotel_id"><option value="">Все</option>
          {% for h in hotels %}<option value="{{ h.hotel_id }}" {{ 'selected' if h.hotel_id|string == hotel_id }}>{{ h.name }}</option>{% endfor %}
        </select></label><button style="margin-bottom:6px">Показать</button>
      </form>
      <table><tr><th>Отель</th><th>Номер</th><th>Этаж</th><th>Тип</th><th>Состояние</th></tr>
      {% for r in rows %}<tr><td>{{ r.hotel }}</td><td>{{ r.room_number }}</td><td>{{ r.floor }}</td><td>{{ r.type }}</td>
        <td><form class="inline" method="post" action="/admin/room/{{ r.room_id }}/status">
          <select name="status" onchange="this.form.submit()">
            {% for k, v in ROOM_STATUS_RU.items() %}<option value="{{ k }}" {{ 'selected' if k == r.status }}>{{ v }}</option>{% endfor %}
          </select></form></td></tr>{% endfor %}
      </table>""", active="rooms", rows=rows, hotels=hotels, types=types, hotel_id=hotel_id)


@app.route("/admin/room/<int:rid>/status", methods=["POST"])
@admin_required
def admin_room_status(rid):
    status = request.form.get("status")
    if status not in ROOM_STATUS_RU:
        return back("/admin/rooms", "Неизвестное состояние", True)
    execute("UPDATE Rooms SET status = %s WHERE room_id = %s", (status, rid))
    return back("/admin/rooms", "Состояние номера обновлено")


@app.route("/admin/prices")
@admin_required
def admin_prices():
    rows = query("""
        SELECT t.room_type_id, t.name, t.capacity, t.price_per_night, t.description, COUNT(ro.room_id) AS rooms
        FROM RoomTypes t LEFT JOIN Rooms ro ON ro.room_type_id = t.room_type_id
        GROUP BY t.room_type_id, t.name, t.capacity, t.price_per_night, t.description
        ORDER BY t.room_type_id""")
    return page("Цены", """
      <h1>Типы номеров и цены</h1>
      <table><tr><th></th><th>Тип</th><th>Мест</th><th>Номеров</th><th>Цена за ночь, тг</th></tr>
      {% for t in rows %}<tr><td><img class="thumbimg" src="/img/room/{{ t.room_type_id }}.svg" alt=""></td>
        <td><b>{{ t.name }}</b><br><span class="muted">{{ t.description or '' }}</span></td>
        <td>{{ t.capacity }}</td><td>{{ t.rooms }}</td>
        <td><form class="inline" method="post" action="/admin/price/{{ t.room_type_id }}">
          <input type="number" name="price" min="0" step="500" value="{{ t.price_per_night|int }}" style="width:130px">
          <button class="small">Сохранить</button></form></td></tr>{% endfor %}
      </table>""", active="prices", rows=rows)


@app.route("/admin/price/<int:tid>", methods=["POST"])
@admin_required
def admin_price(tid):
    try:
        price = int(request.form["price"])
        if price < 0:
            raise ValueError
    except (ValueError, KeyError):
        return back("/admin/prices", "Некорректная цена", True)
    execute("UPDATE RoomTypes SET price_per_night = %s WHERE room_type_id = %s", (price, tid))
    return back("/admin/prices", "Цена обновлена")


@app.route("/admin/employees", methods=["GET", "POST"])
@admin_required
def admin_employees():
    if request.method == "POST":
        f = request.form
        execute("""INSERT INTO Employees (employee_id, full_name, position, phone, hotel_id)
                   VALUES (%s, %s, %s, %s, %s)""",
                (next_id("Employees", "employee_id"), f["full_name"].strip(), f["position"].strip(),
                 f["phone"].strip() or None, int(f["hotel_id"])))
        return back("/admin/employees", "Сотрудник добавлен")
    hotels = query("SELECT hotel_id, name FROM Hotels ORDER BY name")
    rows = query("""SELECT e.employee_id, e.full_name, e.position, e.phone, h.name AS hotel
                    FROM Employees e JOIN Hotels h ON h.hotel_id = e.hotel_id ORDER BY h.name, e.full_name""")
    return page("Сотрудники", """
      <h1>Сотрудники</h1>
      <form class="box" method="post">
        <b>Добавить сотрудника</b><br>
        <label>ФИО <input name="full_name" required></label>
        <label>Должность <select name="position"><option>Manager</option><option>Receptionist</option>
          <option>Concierge</option><option>Housekeeper</option></select></label>
        <label>Телефон <input name="phone"></label>
        <label>Отель <select name="hotel_id">{% for h in hotels %}<option value="{{ h.hotel_id }}">{{ h.name }}</option>{% endfor %}</select></label>
        <button>Добавить</button>
      </form>
      <table><tr><th>ID</th><th>ФИО</th><th>Должность</th><th>Телефон</th><th>Отель</th></tr>
      {% for e in rows %}<tr><td>{{ e.employee_id }}</td><td>{{ e.full_name }}</td><td>{{ e.position }}</td>
        <td>{{ e.phone }}</td><td>{{ e.hotel }}</td></tr>{% endfor %}
      </table>""", active="emp", rows=rows, hotels=hotels)


@app.route("/admin/guests", methods=["GET", "POST"])
@admin_required
def admin_guests():
    if request.method == "POST":
        f = request.form
        try:
            execute("""INSERT INTO Guests (guest_id, full_name, email, phone, passport_number, date_of_birth)
                       VALUES (%s, %s, %s, %s, %s, %s)""",
                    (next_id("Guests", "guest_id"), f["full_name"], f["email"] or None, f["phone"] or None,
                     f["passport_number"] or None, f["date_of_birth"] or None))
        except psycopg2.errors.UniqueViolation:
            return back("/admin/guests", "Такой email или паспорт уже есть в базе", True)
        return back("/admin/guests", "Гость добавлен")
    rows = query("""SELECT g.*, u.email IS NOT NULL AS has_account
                    FROM Guests g LEFT JOIN Users u ON u.guest_id = g.guest_id ORDER BY g.guest_id""")
    return page("Гости", """
      <h1>Гости</h1>
      <form class="box" method="post">
        <b>Добавить гостя</b><br>
        <label>ФИО <input name="full_name" required></label>
        <label>Email <input type="email" name="email"></label>
        <label>Телефон <input name="phone"></label>
        <label>Паспорт <input name="passport_number"></label>
        <label>Дата рождения <input type="date" name="date_of_birth"></label>
        <button>Добавить</button>
      </form>
      <table><tr><th>ID</th><th>ФИО</th><th>Email</th><th>Телефон</th><th>Паспорт</th><th>Дата рождения</th><th>Аккаунт</th></tr>
      {% for r in rows %}<tr><td>{{ r.guest_id }}</td><td>{{ r.full_name }}</td><td>{{ r.email }}</td>
        <td>{{ r.phone }}</td><td>{{ r.passport_number }}</td><td>{{ r.date_of_birth|fmt_date }}</td>
        <td>{{ 'да' if r.has_account else 'нет' }}</td></tr>{% endfor %}
      </table>""", active="guests", rows=rows)


if __name__ == "__main__":
    app.run(host=HOST, port=PORT, debug=False)
