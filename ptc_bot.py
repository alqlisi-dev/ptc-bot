# -*- coding: utf-8 -*-
"""
ptc_bot.py — بوت تيلجرام للاستعلام عن رصيد يمن فورجي (PTC) بدون تحقّق يدوي.

التشغيل:
    1) ضع توكن البوت في config.json  {"bot_token": "123:ABC..."}
    2) python ptc_bot.py

الأوامر:
    /start            ترحيب + مساعدة
    /balance  أو /رصيد    استعلام كل الأرقام المحفوظة
    /fresh            استعلام إجباري من الموقع (تخطّي النسخة المحفوظة)
    /add <رقم>        إضافة رقم للمتابعة
    /del <رقم>        حذف رقم
    /list             عرض الأرقام المحفوظة
    /help             المساعدة
    اكتب رقماً فقط (مثال 101000000) ليستعلم عن ذلك الرقم وحده.

كل استعلام ناجح يمكنه معايرة العدّاد تلقائياً عبر `bridge.py` (إن كان مفعّلاً في
config.json). والضغط المتكرر خلال cache_minutes لا يستعلم من الموقع مرة أخرى —
يعيد آخر نتيجة (لا تكرار).
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bridge as sb
from ptc_lib import BalanceQuery, QueryError, format_balance, normalize_phone, valid_phone

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
NUMBERS_PATH = os.path.join(HERE, "numbers.json")
CACHE_PATH = os.path.join(HERE, "last_cache.json")

API = "https://api.telegram.org/bot{token}/{method}"


# ---------- الإعداد والأرقام ----------
def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_numbers():
    nums = load_json(NUMBERS_PATH, [])
    return [str(n) for n in nums] if isinstance(nums, list) else []


def save_numbers(nums):
    save_json(NUMBERS_PATH, nums)


# ---------- الاستعلام مع المعايرة ومنع التكرر ----------
def query_one(q: BalanceQuery, phone: str, cache_min: int, force: bool = False) -> str:
    """استعلام رقم واحد + معايرة اختيارية، مع كاش ضد التكرر."""
    cache = load_json(CACHE_PATH, {})
    ent = cache.get(phone)
    now = time.time()
    if (ent and not force and isinstance(ent.get("ts"), (int, float))
            and (now - ent["ts"]) < cache_min * 60):
        age = max(1, int((now - ent["ts"]) // 60))
        return (str(ent.get("text", "")) +
                f"\n♻️ نتيجة محفوظة من {age} دقيقة — لم أعد الاستعلام تفادياً للتكرر."
                f"\nللاستعلام الإجباري من الموقع: /fresh")
    info = q.query(phone)          # قد يرفع QueryError
    text = format_balance(info)
    gb = sb.extract_data_gb(info)
    if gb is not None:
        res = sb.calibrate(sb.load_cfg(), gb)
        if res and res.get("ok"):
            text += f"\n✅ تمت معايرة العدّاد على {gb:.2f} GB"
    cache[phone] = {"ts": now, "text": text}
    save_json(CACHE_PATH, cache)
    return text


# ---------- تيلجرام ----------
class Telegram:
    def __init__(self, token):
        self.token = token
        self.base = API.format(token=token, method="")

    def call(self, method, **params):
        url = f"{self.base}{method}"
        r = requests.post(url, json=params, timeout=60)
        try:
            return r.json()
        except ValueError:
            return {"ok": False, "description": r.text[:200]}

    def send(self, chat_id, text, reply_to=None):
        # تقسيم الرسائل الطويلة
        for i in range(0, max(1, len(text)), 3900):
            chunk = text[i:i + 3900]
            self.call("sendMessage", chat_id=chat_id, text=chunk)

    def typing(self, chat_id):
        self.call("sendChatAction", chat_id=chat_id, action="typing")


HELP = (
    "🤖 بوت رصيد يمن فورجي (PTC)\n\n"
    "يستعلم عن رصيدك من svc.ptc.gov.ye ويعرض تفاصيل الباقة والبيانات المتبقية.\n"
    "يدعم عدة أرقام مع كاش لمنع التكرار، وإمكانية المعايرة التلقائية عبر الإعدادات.\n\n"
    "الأوامر:\n"
    "• /balance أو /رصيد — استعلام كل الأرقام المحفوظة\n"
    "• /fresh — استعلام إجباري من الموقع (تخطّي النسخة المحفوظة)\n"
    "• /add <رقم> — إضافة رقم (مثال: /add 101000000)\n"
    "• /del <رقم> — حذف رقم\n"
    "• /list — عرض الأرقام المحفوظة\n"
    "• اكتب رقماً فقط ليستعلم عن ذلك الرقم وحده\n"
    "\n💡 الاستعلام المجدول يعمل 3 مرات يومياً (9:00 / 15:00 / 00:00)، "
    "والضغط المتكرر يعيد آخر نتيجة بلا استعلام جديد.\n"
)


def handle(update, tg: Telegram, q: BalanceQuery):
    msg = update.get("message") or update.get("edited_message")
    if not msg:
        return
    chat_id = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()
    nums = load_numbers()
    try:
        cache_min = int(sb.load_cfg().get("cache_minutes") or 30)
    except (OSError, ValueError, TypeError):
        cache_min = 30

    def reply(t):
        tg.send(chat_id, t)

    # رقم مرسل مباشرة
    if text and not text.startswith("/"):
        if valid_phone(text):
            tg.typing(chat_id)
            try:
                reply(query_one(q, normalize_phone(text), cache_min))
            except QueryError as e:
                reply(f"⚠️ {e}")
        else:
            reply("اكتب رقم هاتف صالح (مثال 101000000) أو /help للمساعدة.")
        return

    low = text.lower()
    cmd = low.split()[0] if low.startswith("/") else ""
    arg = text.split(None, 1)[1].strip() if len(text.split(None, 1)) > 1 else ""

    if cmd in ("/start", "/help"):
        reply(HELP + ("\nأرقامك المحفوظة: " + "، ".join(nums) if nums else ""))

    elif cmd in ("/list", "/الارقام", "/أرقام"):
        reply("📋 الأرقام المحفوظة:\n" + "\n".join(f"• {n}" for n in nums) if nums
              else "لا توجد أرقام محفوظة. أضف واحداً بـ /add <رقم>")

    elif cmd == "/add":
        if not arg or not valid_phone(arg):
            reply("الصيغة: /add 101000000")
        else:
            n = normalize_phone(arg)
            if n in nums:
                reply(f"الرقم {n} محفوظ مسبقاً.")
            else:
                nums.append(n)
                save_numbers(nums)
                reply(f"✅ أُضيف الرقم {n}. أرسل /balance للاستعلام عن الكل.")

    elif cmd in ("/del", "/remove", "/حذف"):
        if not arg:
            reply("الصيغة: /del 101000000")
        else:
            n = normalize_phone(arg)
            if n in nums:
                nums.remove(n)
                save_numbers(nums)
                reply(f"🗑️ حُذف الرقم {n}.")
            else:
                reply(f"الرقم {n} غير محفوظ.")

    elif cmd in ("/balance", "/رصيد", "/balances", "/fresh", "/اجباري"):
        force = cmd in ("/fresh", "/اجباري")
        targets = [arg] if arg and valid_phone(arg) else nums
        if not targets:
            reply("لا توجد أرقام محفوظة. أضف واحداً بـ /add <رقم>")
            return
        tg.typing(chat_id)
        if force:
            reply("⏳ استعلام إجباري من الموقع ...")
        else:
            reply(f"⏳ جارٍ الاستعلام عن {len(targets)} رقم ...")
        for t in targets:
            try:
                reply(query_one(q, normalize_phone(t), cache_min, force=force))
            except QueryError as e:
                reply(f"⚠️ {normalize_phone(t)}: {e}")

    elif cmd:
        reply("أمر غير معروف. أرسل /help")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    cfg = load_json(CONFIG_PATH, {})
    token = (cfg.get("bot_token") or os.environ.get("BOT_TOKEN") or "").strip()
    if not token or token == "PUT_TOKEN_HERE":
        print("ضع توكن البوت في config.json:")
        print('  {"bot_token": "123456:ABC-..."}')
        print("احصل عليه من @BotFather في تيلجرام.")
        sys.exit(1)

    tg = Telegram(token)
    print("... جلب معلومات البوت")
    me = tg.call("getMe")
    if not me.get("ok"):
        print("توكن غير صالح:", me)
        sys.exit(1)
    print(f"البوت: @{me['result']['username']} — يعمل. (أوقفه بـ Ctrl+C)")

    q = BalanceQuery()  # يحمّل نماذج OCR مرة واحدة
    offset = 0
    while True:
        try:
            upd = tg.call("getUpdates", timeout=30, offset=offset,
                          allowed_updates=["message"])
            for u in upd.get("result", []):
                offset = max(offset, u["update_id"] + 1)
                try:
                    handle(u, tg, q)
                except Exception:
                    traceback.print_exc()
                    try:
                        tg.send(u["message"]["chat"]["id"], "⚠️ حدث خطأ غير متوقع.")
                    except Exception:
                        pass
        except requests.RequestException as e:
            print("شبكة:", e, "— إعادة المحاولة بعد 5 ثوانٍ")
            time.sleep(5)
        except KeyboardInterrupt:
            print("توقف.")
            break


if __name__ == "__main__":
    main()