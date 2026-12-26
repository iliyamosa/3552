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

EVERY_SECONDS = 30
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


def save_config(d, text):
    c = json.loads(text)
    c["source"] = re.sub(r"^(https?://)?t\.me/|^@", "", c["source"]).strip("/ ")
    Path(d, "config.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")


def config(d):
    return json.loads(load_config(d))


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
def check(r):
    r.raise_for_status()
    body = r.json()
    if body.get("status") != "OK":
        raise RuntimeError(f"Rubika: {body.get('status')} {body.get('dev_message', '')}")
    return body.get("data", {})


def rubika(c, method, payload=None):
    url = f"https://botapi.rubika.ir/v3/{c['token']}/{method}"
    return check(requests.post(url, json=payload or {}, timeout=60))


def send_text(c, text):
    for i in range(0, len(text), 4000):
        rubika(c, "sendMessage", {"chat_id": c["chat_id"], "text": text[i:i + 4000]})


def send_file(c, path, kind, caption):
    url = rubika(c, "requestSendFile", {"type": kind})["upload_url"]
    with open(path, "rb") as f:
        r = requests.post(url, files={"file": (os.path.basename(path), f)}, timeout=600)
    file_id = check(r)["file_id"]
    rubika(c, "sendFile", {"chat_id": c["chat_id"], "file_id": file_id, "text": caption})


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
def client_for(d, c):
    return TelegramClient(str(Path(d, "telegram")), int(c["api_id"]), c["api_hash"],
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
    t = text.lower().replace("ي", "ی").replace("ك", "ک")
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
    if c.get("mine"):
        footer.append("@" + c["mine"].lstrip("@"))
    return "\n\n".join(x for x in [text, "\n".join(footer)] if x)


def looks_ad(c, msg):
    urls = [e.url for e in (msg.entities or []) if getattr(e, "url", None)]
    buttons = [b for row in (msg.buttons or []) for b in row]
    urls += [b.url for b in buttons if b.url]
    return is_ad(c, msg.raw_text or "", urls, bool(buttons))


async def forward(c, msg):
    text = msg.raw_text or ""
    full = "" if msg.grouped_id and not text else clean(c, text)
    if msg.media is None or msg.file is None or msg.web_preview:
        if text:
            send_text(c, full)
        return
    size = msg.file.size or 0
    if size > MAX_MB * 1024 * 1024:
        send_text(c, clean(c, text + "\n(فایل به دلیل حجم زیاد منتقل نشد)"))
        return
    if msg.photo:
        kind = "Image" if size <= 10 * 1024 * 1024 else "File"
    elif msg.video:
        kind = "Video"
    else:
        kind = "File"
    with tempfile.TemporaryDirectory() as tmp:
        path = await msg.download_media(file=tmp + os.sep)
        if len(full) <= 4000:
            send_file(c, path, kind, full)
        else:
            send_file(c, path, kind, "")
            send_text(c, full)


# ---------- حلقه اصلی ----------
async def pause(seconds):
    for _ in range(seconds):
        if _stop.is_set():
            return
        await asyncio.sleep(1)


async def loop(d, c):
    state = Path(d, f"last_{c['source'].lower()}.txt")
    fails = {}
    client = client_for(d, c)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            log(d, "اول وارد تلگرام شوید.")
            return
        log(d, "شروع شد.")
        while not _stop.is_set():
            try:
                if not client.is_connected():
                    await client.connect()
                if not state.exists():
                    latest = await client.get_messages(c["source"], limit=1)
                    state.write_text(str(latest[0].id if latest else 0))
                last = int(state.read_text())
                batch = [m async for m in client.iter_messages(
                    c["source"], min_id=last, reverse=True, limit=50)]
                ads = {m.grouped_id for m in batch if m.grouped_id and looks_ad(c, m)}
                for msg in batch:
                    if _stop.is_set():
                        break
                    if (datetime.now(timezone.utc) - msg.date).total_seconds() < 60:
                        break
                    if getattr(msg, "action", None) is None:
                        if looks_ad(c, msg) or msg.grouped_id in ads:
                            log(d, f"تبلیغ رد شد: t.me/{c['source']}/{msg.id}")
                        else:
                            try:
                                await forward(c, msg)
                                log(d, f"ارسال شد: {msg.id}")
                            except Exception as e:
                                fails[msg.id] = fails.get(msg.id, 0) + 1
                                log(d, f"خطا در {msg.id}: {safe(c, e)}")
                                if fails[msg.id] < 5:
                                    break
                    state.write_text(str(msg.id))
                    await asyncio.sleep(2)
            except Exception as e:
                log(d, "خطا: " + safe(c, e))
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
        missing = [k for k in ("source", "api_id", "api_hash", "token", "chat_id") if not c.get(k)]
        if missing:
            log(d, "خانه‌های خالی: " + ", ".join(missing))
            return
        try:
            asyncio.run(loop(d, c))
        except Exception as e:
            log(d, "خطا: " + safe(c, e))


def stop():
    _stop.set()
