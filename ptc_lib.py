# -*- coding: utf-8 -*-
"""
ptc_lib.py — محرك الاستعلام عن رصيد يمن فورجي (PTC) من svc.ptc.gov.ye.

الاستخدام:
    from ptc_lib import BalanceQuery, format_balance
    q = BalanceQuery()
    info = q.query("101000000")        # -> dict
    print(format_balance(info))
"""
from __future__ import annotations

import io
import random
import re
import time

import requests
from PIL import Image, ImageOps, ImageFilter

try:
    import numpy as np
    from rapidocr_onnxruntime import RapidOCR
except ImportError:  # لم تُثبّت بعد
    np = None
    RapidOCR = None

PAGE_URL = "https://svc.ptc.gov.ye/4g/"
CAPTCHA_URL = ("https://svc.ptc.gov.ye/wp-content/plugins/"
               "query4g-bill-api/securimage/securimage_show.php"
               "?namespace=q4g_one_captcha")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# رسائل الموقع (لاحظ أن الموقع يكتب "خطاء" بالهمزة على الألف + "تجاوزت" لحد الاستعلام)
CAPTCHA_ERR = "في رمز التحقق"
LIMIT_MARKERS = ("تجاوزت", "لايمكنك", "لا يمكنك")


def _rand_ip() -> str:
    """IP عشوائي نحقنه في X-Forwarded-For — الموقع يحترمه ويحتسب الحد به."""
    return (f"{random.randint(11, 223)}.{random.randint(1, 254)}."
            f"{random.randint(1, 254)}.{random.randint(1, 254)}")


class QueryError(Exception):
    """فشل الاستعلام (كابتشا تعذّرت قراءتها، رقم خاطئ، ...)."""


def normalize_phone(raw: str) -> str:
    """يحوّل رقم المستخدم إلى صيغة الموقع 10XXXXXXXX."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("967"):
        digits = digits[3:]
    if digits.startswith("0") and len(digits) == 10:
        digits = digits[1:]
    return digits


def valid_phone(raw: str) -> bool:
    d = normalize_phone(raw)
    # الموقع يقبل 10XXXXXXXX (9 أرقام تبدأ بـ 10). نتساهل مع 7XXXXXXXX أيضاً.
    return bool(re.fullmatch(r"(?:10\d{7}|7\d{8})", d))


def _txt(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()


class BalanceQuery:
    def __init__(self, max_solves: int = 6, ocr=None):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": UA})
        self.max_solves = max_solves
        if ocr is not None:
            self.ocr = ocr
        elif RapidOCR is not None:
            self.ocr = RapidOCR()
        else:
            raise QueryError("rapidocr_onnxruntime غير مثبّتة. "
                             "شغّل: pip install rapidocr-onnxruntime")
        self._nonce: str | None = None
        self._candidates: list[str] = []   # رموز مرشّحة للصورة الحالية
        self._silent_streak = 0            # مرات متتالية ردّ فيها الموقع بصمت
        self._down_until = 0.0             # انتهاء التبريد عند انقطاع الموقع

    # ---------- OCR ----------
    def _d5(self, arr, **kw):
        """يعيد نصّاً من 5 أرقام إن قرأه المحلّل، وإلا None."""
        res, _ = self.ocr(arr, **kw)
        d = re.sub(r"\D", "", "".join(r[1] for r in (res or [])))
        return d if re.fullmatch(r"\d{5}", d) else None

    @staticmethod
    def _up(im, x=4):
        return im.resize((im.width * x, im.height * x), Image.LANCZOS)

    def _grid(self, pil, bases, thresholds, xs=(4,)):
        out = []
        for base in bases:
            for t in thresholds:
                th = base.point(lambda p, t=t: 255 if p > t else 0)
                for im in (th, ImageOps.invert(th)):
                    for x in xs:
                        d = self._d5(np.array(self._up(im, x)))
                        if d and d not in out:
                            out.append(d)
        return out

    def _read_captcha(self, pil: Image.Image) -> list[str]:
        """شبكة قياسية؛ وإن خبت، تُجرَّب شبكة إنقاذ أوسع."""
        g = pil.convert("L")
        std_bases = (g, ImageOps.autocontrast(g),
                     g.filter(ImageFilter.MedianFilter(3)))
        cands = self._grid(pil, std_bases, (130, 150))
        if cands:
            return cands
        # ----- طبقة الإنقاذ للصور الصعبة -----
        rescue = []
        fine_bases = (g, ImageOps.autocontrast(g),
                      g.filter(ImageFilter.MedianFilter(3)),
                      g.filter(ImageFilter.MedianFilter(5)),
                      g.filter(ImageFilter.GaussianBlur(1)))
        rescue += self._grid(pil, fine_bases, (100, 140, 180))
        rescue += self._grid(pil, std_bases, (140,), xs=(2, 6))
        ac = ImageOps.autocontrast(g)
        th = ac.point(lambda p: 255 if p > 140 else 0)
        d = self._d5(np.array(self._up(th)), det=False)
        if d and d not in rescue:
            rescue.append(d)
        er = ac.filter(ImageFilter.MinFilter(3))
        th2 = er.point(lambda p: 255 if p > 130 else 0)
        for im in (th2, ImageOps.invert(th2)):
            d = self._d5(np.array(self._up(im)))
            if d and d not in rescue:
                rescue.append(d)
        # تصفية التكرار مع الحفاظ على الترتيب
        seen, out = set(), []
        for c in rescue:
            if c not in seen:
                seen.add(c)
                out.append(c)
        return out

    # ---------- الشبكة ----------
    def _solve(self):
        """يجلب الصفحة + صورة الرمز، ويخزّن nonce ومرشّحات القراءة."""
        self.session.headers["X-Forwarded-For"] = _rand_ip()
        html = self.session.get(PAGE_URL, timeout=30).text
        m = re.search(r'name="qb4g_nonce_field" value="([0-9a-fA-F]+)"', html)
        if not m:
            raise QueryError("تعذّر إيجاد nonce في الصفحة.")
        self._nonce = m.group(1)
        r = self.session.get(CAPTCHA_URL, timeout=30)
        pil = Image.open(io.BytesIO(r.content))
        self._candidates = self._read_captcha(pil)

    def _post(self, phone: str, code: str) -> str:
        data = {
            "qb4g_nonce_field": self._nonce,
            "_wp_http_referer": "/4g/",
            "qb4g_submit": "YES",
            "phone4gidnew": phone,
            "captcha_code_q4Gbill": code,
            "qsubmitnew": "استعلام",
        }
        # IP جديد لكل إرسال: يحطّم عدّاد حدّ الاستعلام المبني على IP
        p = self.session.post(PAGE_URL, data=data,
                              headers={"X-Forwarded-For": _rand_ip()},
                              timeout=40)
        p.encoding = "utf-8"
        return p.text

    @staticmethod
    def _is_limit(html: str) -> bool:
        plain = re.sub(r"<[^>]+>", " ", html)
        return any(m in plain for m in LIMIT_MARKERS)

    # ---------- التحليل ----------
    @staticmethod
    def parse(html: str) -> dict | None:
        m = re.search(r'<table class="transdetail".*?</table>', html, re.S)
        if not m:
            return None
        rows = re.findall(r"<tr.*?</tr>", m.group(0), re.S)
        out: dict = {}
        section = None
        for row in rows:
            colspan = re.search(r'colspan\s*=\s*["\']?2', row)
            th = re.search(r"<th[^>]*>(.*?)</th>", row, re.S)
            td = re.search(r"<td[^>]*>(.*?)</td>", row, re.S)
            if colspan and not th:
                section = _txt(td.group(1)) if td else None
                continue
            if th and td:
                label = _txt(th.group(1))
                value = _txt(td.group(1))
                key = (f"{section}::{label}"
                       if (section and label == "الرصيد المتاح") else label)
                out[key] = value
        return out or None

    # ---------- الاستعلام الكامل ----------
    def query(self, raw_phone: str) -> dict:
        phone = normalize_phone(raw_phone)
        if not valid_phone(phone):
            raise QueryError(f"رقم غير صالح: {raw_phone} (المتوقع 10XXXXXXXX)")

        # قاطعة الدائرة: إن صمت الموقع مرات متتالية، لا نهدر وقتاً في إعادة المحاولة
        if time.time() < self._down_until:
            raise QueryError("الموقع لم يستجب مؤخراً — ستُعاد المحاولة تلقائياً بعد دقائق.")

        solves = 0
        while solves < self.max_solves:
            if not self._candidates:
                self._solve()          # حلّ الرمز (مرة واحدة ثم يُعاد استخدامه)
                solves += 1
                if not self._candidates:
                    continue           # صورة صعبة → صورة جديدة
            saw_err = False            # هل رفض الموقع رمزاً؟ (أي أنه حيّ)
            all_silent = True
            for c in self._candidates:
                html = None
                for _ in range(5):     # عند حدّ الاستعلام: IP جديد وأعد فوراً
                    html = self._post(phone, c)
                    if not self._is_limit(html):
                        break
                else:
                    raise QueryError(
                        "تجاوزت حدود الاستعلام المسموح بها في الموقع حتى بعد "
                        "تبديل IP — انتظر دقائق ثم أعد المحاولة.")
                info = self.parse(html)
                if info:               # جدول النتيجة = رمز مقبول
                    self._silent_streak = 0
                    self._down_until = 0.0
                    info["_phone"] = phone
                    info["_solves"] = solves
                    return info
                if CAPTCHA_ERR in re.sub(r"<[^>]+>", " ", html):
                    saw_err = True
                    all_silent = False
            self._candidates = []      # استنفدت المرشّحات → حلّ جديد
            if all_silent and not saw_err:
                # لا نتيجة ولا رفض = تعذّر حقيقي (انقطاع/صيانة)
                self._silent_streak += 1
                if self._silent_streak >= 2:
                    self._down_until = time.time() + 300
                    raise QueryError(
                        "الموقع لا يعيد النتائج الآن (ربما صيانة أو انقطاع مؤقت). "
                        "سأعيد المحاولة تلقائياً بعد ~5 دقائق.")
            else:
                self._silent_streak = 0
        raise QueryError(f"تعذّر اجتياز التحقق بعد {self.max_solves} محاولة قراءة للرمز.")


def format_balance(info: dict) -> str:
    """ينسّق نتيجة الاستعلام نصاً جاهزاً للتيلجرام."""
    phone = info.get("_phone", info.get("رقم الهاتف", ""))
    lines = [f"📱 الرصيد لرقم {phone}"]

    def add(label, key=None):
        v = info.get(key or label)
        if v:
            lines.append(f"• {label}: {v}")

    add("الباقة", "الباقة")
    add("الرصيد المالي", "الرصيد المالي")
    add("مكالمات داخل الشبكة", "رصيد المكالمات داخل الشبكة")
    add("رصيد الاتصال المتاح", "رصيد اتصال خارج الشبكة::الرصيد المتاح")
    add("رصيد الاتصال الإجمالي", "الرصيد الإجمالي")
    add("البيانات المتاح", "رصيد البيانات::الرصيد المتاح")
    add("تاريخ الانتهاء", "تاريخ انتهاء الرصيد")
    return "\n".join(lines)