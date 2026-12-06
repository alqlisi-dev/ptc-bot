# -*- coding: utf-8 -*-
"""ptc_query.py — استعلام سطر أوامر: python ptc_query.py <رقم1> [رقم2 ...]"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
from ptc_lib import BalanceQuery, QueryError, format_balance

def main(argv):
    phones = argv[1:]
    if not phones:
        print("الاستخدام: python ptc_query.py <رقم1> [رقم2 ...]")
        return 1
    q = BalanceQuery()
    ok = 0
    for p in phones:
        try:
            info = q.query(p)
            print(format_balance(info))
            print(f"(اجتاز التحقق في جولة {info.get('_solves')})")
            ok += 1
        except QueryError as e:
            print(f"⚠️ {p}: {e}")
        print()
    return 0 if ok == len(phones) else 1

if __name__ == "__main__":
    sys.exit(main(sys.argv))