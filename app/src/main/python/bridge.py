"""خواندن کانال تلگرام و انتشار در کانال روبیکا."""
import asyncio
import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

import requests
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError

EVERY_SECONDS = 10
MAX_MB = 50

STRONG = ["تبلیغ", "اسپانسر", "کد تخفیف", "فیلترشکن", "فیلتر شکن", "وی پی ان",
          "vpn", "کانفیگ", "پروکسی", "شرط بندی", "شرط‌بندی", "کازینو", "سیگنال رایگان"]
WEAK = ["تخفیف", "خرید", "فروش", "قیمت ویژه", "ثبت نام", "ثبت‌نام", "سفارش", "مشاوره",
        "رایگان", "عضو شوید", "عضو شو", "جوین", "کلیک کنید", "درآمد", "فرصت محدود"]
LINK = re.compile(r"(?:https?://|www\.|t\.me/|telegram\.me/)\S+", re.I)
MENTION = re.compile(r"(?<![\w.])@[A-Za-z]\w{3,}")

_lock = threading.Lock()
_stop = threading.Event()


# ---------- تنظیمات و گزارش ----------
def load_config(d):
    p = Path(d, "config.json")
    return p.read_text(encoding="utf-8") if p.exists() else "{}"


def username(text):
    return re.sub(r"^(https?://)?t\.me/|^@", "", text.strip()).strip("/ ")


def write_config(d, c):
    Path(d, "config.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")


def save_config(d, text):
    c = config(d)
    c.update(json.loads(text))
    write_config(d, c)


def config(d):
    return json.loads(load_config(d))


# ---------- مسیرها ----------
def routes(c):
    if "routes" in c:
        return c["routes"]
    if c.get("source") and str(c.get("chat_id", "")).startswith("c0"):  # تنظیمات نسخه قبل
        return [{"source": username(c["source"]), "platform": "rubika",
                 "dest": c["chat_id"], "sign": c.get("mine", "")}]
    return []


def route_key(r):
    return re.sub(r"\W", "_", f"{r['source']}_{r['platform']}_{r['dest']}".lower())


def add_route(d, source, platform, dest, sign):
    c = config(d)
    source, dest, sign = username(source), dest.strip(), username(sign)
    if not source or not dest:
        return "کانال مبدأ و مقصد را پر کنید."
    if platform == "telegram":
        dest = username(dest)
        if dest.lower() == source.lower():
            return "مبدأ و مقصد نباید یکی باشند."
    elif not dest.startswith("c0"):
        return "برای روبیکا chat_id کانال لازم است (با c0 شروع می‌شود)."
    new = {"source": source, "platform": platform, "dest": dest, "sign": sign}
    c["routes"] = [r for r in routes(c) if route_key(r) != route_key(new)] + [new]
    write_config(d, c)
    return "مسیر اضافه شد."


def remove_route(d, number):
    c = config(d)
    items = list(routes(c))
    if not number.isdigit() or not 1 <= int(number) <= len(items):
        return "شماره مسیر درست نیست."
    items.pop(int(number) - 1)
    c["routes"] = items
    write_config(d, c)
    return "مسیر حذف شد."


def list_routes(d):
    items = routes(config(d))
    names = {"rubika": "روبیکا", "telegram": "تلگرام"}
    return "\n".join(f"{i}. تلگرام {r['source']} ← {names[r['platform']]} {r['dest']}"
                     for i, r in enumerate(items, 1)) or "هنوز مسیری اضافه نشده."


def log(d, line):
    p = Path(d, "log.txt")
    old = p.read_text(encoding="utf-8").splitlines()[-99:] if p.exists() else []
    old.append(f"{datetime.now():%m-%d %H:%M} {line}")
    p.write_text("\n".join(old), encoding="utf-8")


def read_log(d):
    p = Path(d, "log.txt")
    if not p.exists():
        return "گزارشی نیست."
    return "\n".join(reversed(p.read_text(encoding="utf-8").splitlines()))


def safe(c, e):
    """متن خطا بدون توکن."""
    s = f"{type(e).__name__}: {e}"
    return s.replace(c["token"], "***") if c.get("token") else s


# ---------- روبیکا ----------
def check(r, step):
    r.raise_for_status()
    body = r.json()
    if body.get("status") != "OK":
        raise RuntimeError(f"Rubika {step}: {body.get('status')} {body.get('dev_message', '')}")
    return body.get("data", {})


def rubika(c, method, payload=None):
    url = f"https://botapi.rubika.ir/v3/{c['token']}/{method}"
    return check(requests.post(url, json=payload or {}, timeout=60), method)


def send_text(c, text):
    for i in range(0, len(text), 4000):
        rubika(c, "sendMessage", {"chat_id": c["dest"], "text": text[i:i + 4000]})


def upload(c, path, kind):
    """آپلود با نام ساده؛ در خطای سرور با نشانی تازه دوباره تلاش می‌کند."""
    ext = os.path.splitext(path)[1].lower()
    name = "file" + (ext if re.fullmatch(r"\.[a-z0-9]{1,5}", ext) else "")
    for attempt in range(3):
        url = rubika(c, "requestSendFile", {"type": kind})["upload_url"]
        with open(path, "rb") as f:
            r = requests.post(url, files={"file": (name, f)}, timeout=600)
        try:
            return check(r, f"upload {kind}")["file_id"]
        except (RuntimeError, requests.HTTPError):
            if attempt == 2:
                raise
            _stop.wait(3)


def send_file(c, path, kind, caption):
    file_id = upload(c, path, kind)
    rubika(c, "sendFile", {"chat_id": c["dest"], "file_id": file_id, "text": caption})


def find_chat(d):
    c = config(d)
    try:
        updates = rubika(c, "getUpdates", {"limit": 50}).get("updates", [])
    except Exception as e:
        return "خطا: " + safe(c, e)
    ids = sorted({u["chat_id"] for u in updates if u.get("chat_id")})
    channels = [i for i in ids if i.startswith("c0")]
    found = channels or ids
    if not found:
        return "چیزی پیدا نشد. یک پیام تازه در کانال بگذارید و دوباره بزنید."
    return "\n".join(found)


# ---------- ورود به تلگرام ----------
def credentials(c):
    """کاراکترهای نامرئی و فاصله‌ها را حذف و قالب مقادیر را بررسی می‌کند."""
    api_id = INVISIBLE.sub("", str(c.get("api_id", "")))
    api_hash = INVISIBLE.sub("", str(c.get("api_hash", ""))).lower()
    if not api_id.isdecimal():
        raise ValueError("api_id باید فقط عدد باشد")
    if not re.fullmatch(r"[0-9a-f]{32}", api_hash):
        raise ValueError(f"api_hash باید ۳۲ کاراکتر از 0-9 و a-f باشد؛ الان {len(api_hash)} کاراکتر است")
    return int(api_id), api_hash


def client_for(d, c):
    return TelegramClient(str(Path(d, "telegram")), *credentials(c),
                          connection_retries=3, timeout=20)


def send_code(d, phone):
    c = config(d)

    async def go():
        client = client_for(d, c)
        await client.connect()
        try:
            if await client.is_user_authorized():
                return "قبلاً وارد شده‌اید. دکمه شروع را بزنید."
            sent = await client.send_code_request(phone)
            Path(d, "login.json").write_text(json.dumps([phone, sent.phone_code_hash]))
            return "کد فرستاده شد. آن را وارد کنید."
        finally:
            await client.disconnect()

    try:
        return asyncio.run(go())
    except Exception as e:
        return "خطا: " + safe(c, e)


def sign_in(d, code, password):
    c = config(d)

    async def go():
        client = client_for(d, c)
        await client.connect()
        try:
            phone, code_hash = json.loads(Path(d, "login.json").read_text())
            try:
                await client.sign_in(phone, code, phone_code_hash=code_hash)
            except SessionPasswordNeededError:
                if not password:
                    return "رمز دو مرحله‌ای را وارد کنید و دوباره بزنید."
                await client.sign_in(password=password)
            return "ورود موفق بود. دکمه شروع را بزنید."
        finally:
            await client.disconnect()

    try:
        return asyncio.run(go())
    except Exception as e:
        return "خطا: " + safe(c, e)


# ---------- فیلتر و آماده‌سازی متن ----------
def is_ad(c, text, urls=(), has_buttons=False):
    t = drop_signature(text).lower().replace("ي", "ی").replace("ك", "ک")
    own = c["source"].lower()
    score = 3 * sum(w in t for w in STRONG) + sum(w in t for w in WEAK)
    links = LINK.findall(t) + [u.lower() for u in urls]
    if any("joinchat" in u or "t.me/+" in u for u in links):
        score += 3
    if any(own not in u for u in links):
        score += 1
    if any(m[1:] != own for m in MENTION.findall(t)):
        score += 1
    if has_buttons:
        score += 2
    return score >= 3


INVISIBLE = re.compile(r"[\s\u200b-\u200f\u2060-\u206f\ufeff]+")


def drop_signature(text):
    """سطرهای امضای کانال مبدأ (آیدی، لینک، 🆔) را از انتهای پیام حذف می‌کند."""
    lines = text.splitlines()
    while lines:
        last = lines[-1]
        short = len(last) <= 100
        if INVISIBLE.sub("", last) and not (
                short and ("🆔" in last or MENTION.search(last) or LINK.search(last))):
            break
        lines.pop()
    return "\n".join(lines)


def clean(c, text):
    text = MENTION.sub("", LINK.sub("", drop_signature(text)))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    footer = [f"منبع: {c['source']}"] if c.get("show_source", True) else []
    if c.get("sign"):
        footer.append("@" + c["sign"])
    return "\n\n".join(x for x in [text, "\n".join(footer)] if x)


def looks_ad(c, msg):
    if not c.get("filter_ads", True):
        return False
    urls = [e.url for e in (msg.entities or []) if getattr(e, "url", None)]
    buttons = [b for row in (msg.buttons or []) for b in row]
    urls += [b.url for b in buttons if b.url]
    return is_ad(c, msg.raw_text or "", urls, bool(buttons))


async def send_note(client, c, text):
    if c["platform"] == "telegram":
        await client.send_message(c["dest"], text[:4096], link_preview=False)
    else:
        send_text(c, text)


async def forward(client, c, msg):
    text = msg.raw_text or ""
    full = "" if msg.grouped_id and not text else clean(c, text)
    if msg.media is None or msg.file is None or msg.web_preview:
        if text:
            await send_note(client, c, full)
        return
    size = msg.file.size or 0
    if size > MAX_MB * 1024 * 1024:
        await send_note(client, c, clean(c, text + "\n(فایل به دلیل حجم زیاد منتقل نشد)"))
        return
    with tempfile.TemporaryDirectory() as tmp:
        path = await msg.download_media(file=tmp + os.sep)
        if not path:
            raise RuntimeError("دانلود فایل از تلگرام ناموفق بود")
        to_telegram = c["platform"] == "telegram"
        caption = full if len(full) <= (1024 if to_telegram else 4000) else ""
        if to_telegram:
            await client.send_file(c["dest"], path, caption=caption,
                                   voice_note=bool(msg.voice), video_note=bool(msg.video_note),
                                   supports_streaming=bool(msg.video))
        else:
            if msg.photo and size <= 10 * 1024 * 1024:
                kind = "Image"
            elif msg.video:
                kind = "Video"
            else:
                kind = "File"
            try:
                send_file(c, path, kind, caption)
            except RuntimeError:
                if kind == "File":
                    raise
                send_file(c, path, "File", caption)  # اگر عکس/ویدیو پذیرفته نشد
        if full and not caption:
            await send_note(client, c, full)


# ---------- حلقه اصلی ----------
async def pause(seconds):
    for _ in range(seconds):
        if _stop.is_set():
            return
        await asyncio.sleep(1)


NETWORK = (requests.ConnectionError, requests.Timeout, ConnectionError, asyncio.TimeoutError)


async def process(d, client, c, fails):
    """پیام‌های تازه یک مسیر را منتقل می‌کند."""
    key = route_key(c)
    state = Path(d, f"last_{key}.txt")
    old = Path(d, f"last_{c['source'].lower()}.txt")
    if not state.exists():
        if old.exists():  # ادامه از نسخه قبل
            state.write_text(old.read_text())
            old.unlink()
        else:
            latest = await client.get_messages(c["source"], limit=1)
            state.write_text(str(latest[0].id if latest else 0))
    last = int(state.read_text())
    batch = [m async for m in client.iter_messages(
        c["source"], min_id=last, reverse=True, limit=50)]
    ads = {m.grouped_id for m in batch if m.grouped_id and looks_ad(c, m)}
    for msg in batch:
        if _stop.is_set():
            return
        if (datetime.now(timezone.utc) - msg.date).total_seconds() < 20:
            return
        if getattr(msg, "action", None) is None:
            link = f"t.me/{c['source']}/{msg.id}"
            if looks_ad(c, msg) or msg.grouped_id in ads:
                log(d, f"تبلیغ رد شد: {link}")
            else:
                try:
                    await forward(client, c, msg)
                    log(d, f"ارسال شد: {link}")
                except NETWORK as e:
                    log(d, f"مشکل اتصال، دوباره تلاش می‌شود: {safe(c, e)}")
                    return
                except Exception as e:
                    n = fails[(key, msg.id)] = fails.get((key, msg.id), 0) + 1
                    log(d, f"خطا در {link} (تلاش {n}): {safe(c, e)}")
                    if n < 4:
                        return
                    log(d, f"ارسال نشد، دستی بفرستید: {link}")
        state.write_text(str(msg.id))
        await asyncio.sleep(1)


async def loop(d, c):
    fails = {}
    client = client_for(d, c)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            log(d, "اول وارد تلگرام شوید.")
            return
        log(d, f"شروع شد با {len(routes(c))} مسیر.")
        while not _stop.is_set():
            for route in routes(c):
                if _stop.is_set():
                    break
                try:
                    if not client.is_connected():
                        await client.connect()
                    await process(d, client, {**c, **route}, fails)
                except Exception as e:
                    log(d, f"خطا در مسیر {route['source']}: {safe(c, e)}")
            await pause(EVERY_SECONDS)
    finally:
        await client.disconnect()


def run(d):
    global _stop
    mine = threading.Event()
    _stop.set()
    with _lock:
        _stop = mine
        c = config(d)
        missing = [k for k in ("api_id", "api_hash") if not c.get(k)]
        items = routes(c)
        if any(r["platform"] == "rubika" for r in items) and not c.get("token"):
            missing.append("توکن ربات")
        if not items:
            missing.append("مسیر")
        if missing:
            log(d, "خالی است: " + ", ".join(missing))
            return
        try:
            asyncio.run(loop(d, c))
        except Exception as e:
            log(d, "خطا: " + safe(c, e))


def stop():
    _stop.set()
