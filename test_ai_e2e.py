# -*- coding: utf-8 -*-
"""محاكاة الوركر كاملة: 3 قراءات vision + أغلبية + إرسال حتى القبول."""
import sys, io, base64, re, requests
from collections import Counter
sys.stdout.reconfigure(encoding="utf-8")

tok = "PUT_CLOUDFLARE_API_TOKEN_HERE"
acct = "PUT_CLOUDFLARE_ACCOUNT_ID_HERE"
H = {"Authorization": f"Bearer {tok}"}
AI = f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/run/@cf/meta/llama-3.2-11b-vision-instruct"
PROMPT = ("رمز تحقق من 5 أرقام (0-9) مع خطوط ضجيج. اكتب الأرقام الخمسة "
          "بالترتيب. أجب بـ5 أرقام فقط بدون أي شيء آخر.")

PAGE = "https://svc.ptc.gov.ye/4g/"
CAP = "https://svc.ptc.gov.ye/wp-content/plugins/query4g-bill-api/securimage/securimage_show.php?namespace=q4g_one_captcha"

s = requests.Session()
s.headers.update({"User-Agent": "Mozilla/5.0"})

def vision_read(b64):
    r = requests.post(AI, headers=H, json={"messages": [{"role": "user", "content": [
        {"type": "text", "text": PROMPT},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}]}],
        "max_tokens": 40}, timeout=120)
    try:
        txt = r.json()["result"]["response"]
    except (KeyError, TypeError, ValueError):
        return ""
    d = re.sub(r"\D", "", str(txt))
    return d if re.fullmatch(r"\d{5}", d) else ""

total_ok = 0
for rnd in range(3):
    html = s.get(PAGE, timeout=30).text
    nonce = re.search(r'name="qb4g_nonce_field" value="([0-9a-fA-F]+)"', html).group(1)
    img = s.get(CAP, timeout=30).content
    b64 = base64.b64encode(img).decode()
    reads = [vision_read(b64) for _ in range(3)]
    good = [r for r in reads if r]
    if good:
        vote = Counter(good).most_common(1)[0][0]
    else:
        vote = None
    print(f"round {rnd}: reads={reads} vote={vote}")
    accepted = False
    for cand in ([vote] + good if vote else good):
        p = s.post(PAGE, data={"qb4g_nonce_field": nonce, "_wp_http_referer": "/4g/",
            "qb4g_submit": "YES", "phone4gidnew": "101000000",
            "captcha_code_q4Gbill": cand, "qsubmitnew": "استعلام"}, timeout=40)
        p.encoding = "utf-8"
        if "transdetail" in p.text:
            m = re.search(r"الرصيد المتاح\s*</th>\s*<td[^>]*>\s*<span[^>]*>([\d.]+)", p.text)
            print(f"  -> ACCEPTED with {cand}")
            accepted = True
            break
        elif "خطأ في رمز" not in p.text:
            print(f"  -> {cand}: صامت")
    if not accepted and vote is None:
        print("  -> لا قراءات صالحة؛ جولة جديدة")
    total_ok += 1 if accepted else 0
print(f"\nE2E success: {total_ok}/3")