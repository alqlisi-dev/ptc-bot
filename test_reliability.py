# -*- coding: utf-8 -*-
"""اختبار الموثوقية + سرعة إعادة استخدام الرمز: 6 استعلامات متتالية."""
import sys, time
sys.stdout.reconfigure(encoding="utf-8")
from ptc_lib import BalanceQuery, QueryError, format_balance

q = BalanceQuery()
ok = 0
for i in range(1, 7):
    t0 = time.time()
    try:
        info = q.query("101000000")
        ok += 1
        dt = time.time() - t0
        data = [l for l in format_balance(info).splitlines() if "البيانات" in l]
        print(f"q{i}: OK {dt:5.1f}s solves={info['_solves']} | {data[0].strip() if data else ''}")
    except QueryError as e:
        print(f"q{i}: FAIL {time.time()-t0:.1f}s -> {e}")
print(f"SUCCESS: {ok}/6")