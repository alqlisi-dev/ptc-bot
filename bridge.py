# -*- coding: utf-8 -*-
"""
bridge.py — جسر ربط البوت بواجهة المعايرة (Webhook) وإشعارات تيلجرام.

يستخدمه `ptc_daily.py` (المجدول) و `ptc_bot.py` (عند الطلب):
  • extract_data_gb : استخراج الجيجابايت المتبقية من نتيجة PTC.
  • calibrate       : إرسال الرصيد المتبقي إلى رابط Webhook لمعايرة العدّاد (اختياري).
  • send_tg         : إرسال إشعار إلى تيلجرام عبر sendMessage فقط.
  • load_cfg        : قراءة config.json.
"""
from __future__ import annotations

import json
import os
import re

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")


def load_cfg() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def extract_data_gb(info: dict) -> float | None:
    """يستخرج رقم الجيجابايت من حقل «رصيد البيانات المتاح» مثل '150.87 GB'."""
    raw = str(info.get("رصيد البيانات::الرصيد المتاح", "") or "")
    m = re.search(r"([\d.,]+)", raw)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def calibrate(cfg: dict, gb: float) -> dict | None:
    """يعاير العدّاد في الخادم الخارجي (اختياري). يرجع {'ok':..., 'rem_gb':...} أو None."""
    base = (cfg.get("sales_worker") or "").rstrip("/")
    if not base:
        return None
    try:
        r = requests.get(
            f"{base}/tg-report",
            params={"secret": cfg.get("sales_secret") or "",
                    "cmd": f"/bal {gb:.2f}",
                    "format": "json"},
            timeout=45,
        )
        j = r.json()
        if j.get("ok"):
            s = j.get("summary") or {}
            return {"ok": True, "rem_gb": s.get("rem_gb"),
                    "used_since_gb": s.get("used_since_gb")}
        return j
    except (requests.RequestException, ValueError):
        return None


def send_tg(cfg: dict, text: str) -> bool:
    """يرسل رسالة إلى محادثة المدير عبر بوت تيلجرام."""
    token = (cfg.get("tg_bot_token") or "").strip()
    admin = (cfg.get("tg_admin_id") or "").strip()
    if not token or not admin:
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": admin, "text": text},
            timeout=30,
        )
        return bool(r.json().get("ok"))
    except (requests.RequestException, ValueError):
        return False