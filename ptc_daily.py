# -*- coding: utf-8 -*-
"""
ptc_daily.py — الاستعلام المجدول 3 مرات يومياً (9:00 / 15:00 / 00:00).

الخطوات في كل تشغيل:
  1. يستعلم من موقع PTC عن الرصيد للرقم المحدد في config.json.
  2. يرسل بيانات الجيجا المتبقية إلى رابط المعايرة (bridge.py) إن كان مضبوطاً.
  3. يرسل رسالة إشعار إلى تيلجرام عبر sendMessage.
  4. يسجّل كل تشغيل في ptc_daily.log ويعدّه في daily_state.json (يُصفَّر يومياً).

التشغيل اليدوي:
    python ptc_daily.py
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bridge as sb
from ptc_lib import BalanceQuery, QueryError

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(HERE, "daily_state.json")
LOG_PATH = os.path.join(HERE, "ptc_daily.log")


def log(msg: str) -> None:
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} | {msg}"
    print(line)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def run_count_today() -> int:
    """عدّاد الاستعلامات اليوم (1/3، 2/3، 3/3) — يُصفَّر تلقائياً كل يوم."""
    today = f"{datetime.now():%Y-%m-%d}"
    state = {}
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        pass
    if state.get("date") != today:
        state = {"date": today, "count": 0}
    state["count"] += 1
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    return state["count"]


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    cfg = sb.load_cfg()
    phone = (cfg.get("ptc_phone") or "").strip()
    if not phone:
        log("لم يتم تحديد ptc_phone في config.json.")
        return 1
    n = run_count_today()

    log(f"=== استعلام مجدول ({n}/3 اليوم) ===")

    # 1) الاستعلام من PTC
    try:
        q = BalanceQuery()
        info = q.query(phone)
    except QueryError as e:
        log(f"فشل الاستعلام: {e}")
        sb.send_tg(cfg, f"⚠️ تعذّر استعلام PTC هذه المرة ({e}).\nسيُعاد المحاولة في الميعاد القادم.")
        return 1

    # 2) استخراج بيانات الجيجا الحقيقية
    gb = sb.extract_data_gb(info)
    if gb is None:
        raw = info.get("رصيد البيانات::الرصيد المتاح", "")
        log(f"لا توجد بيانات جيجا في النتيجة: {raw!r}")
        sb.send_tg(cfg, f"⚠️ تم الاستعلام لكن لم يُعثر على حقل البيانات ({raw!r}).")
        return 1

    # 3) معايرة العدّاد (اختياري)
    res = sb.calibrate(cfg, gb)
    calib_ok = bool(res and res.get("ok"))
    log(f"معايرة: gb={gb} -> {res}" if calib_ok else f"فشل معايرة الووركر: {res}")

    # 4) رسالة تيلجرام
    expire = info.get("تاريخ انتهاء الرصيد", "-")
    pkg = info.get("الباقة", "-")
    lines = [
        f"📡 رصيد PTC الحقيقي (استعلام {n}/3 اليوم)",
        f"🕐 {datetime.now():%H:%M}",
        f"• البيانات المتبقية: {gb} GB",
        f"• الباقة: {pkg} | تنتهي: {expire}",
    ]
    lines.append("✅ تمت معايرة العدّاد بنجاح."
                 if calib_ok else "⚠️ لم تتم المعايرة الخارجية هذه المرة.")
    sb.send_tg(cfg, "\n".join(lines))
    log("تم الإرسال.")
    return 0


if __name__ == "__main__":
    sys.exit(main())