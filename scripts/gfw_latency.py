import os, sys
from datetime import timedelta
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gfw
from common import now_utc

CN = {"CHN", "HKG", "MAC"}


def main():
    tok = os.environ.get("GFW_TOKEN", "").strip()
    now = now_utc()
    today = now.date()
    print(f"Now: {now:%Y-%m-%d %H:%M} UTC")
    rows = []
    for n, (mmsi, per) in enumerate(sorted(gfw.windows(today).items()), 1):
        d = gfw.call("/vessels/search", {"query": mmsi, "datasets[0]": "public-global-vessel-identity:latest"}, tok)
        last_tx = ""
        for e in d.get("entries") or []:
            for s in e.get("selfReportedInfo") or []:
                if str(s.get("ssvid")) == mmsi:
                    last_tx = max(last_tx, str(s.get("transmissionDateTo") or ""))
        ids = gfw.vessel_ids(mmsi, per[0][4], per[0][5], tok)
        vis = gfw.port_visits(ids, (today - timedelta(days=60)).isoformat(), (today + timedelta(days=1)).isoformat(), tok) if ids else []
        def flag(v):
            pv = v.get("port_visit") or {}
            a = pv.get("startAnchorage") or pv.get("endAnchorage") or {}
            return a.get("flag", "")
        last_end = max((gfw.gtime(v.get("end")) for v in vis if gfw.gtime(v.get("end"))), default=None)
        cn = [v for v in vis if flag(v) in CN]
        last_cn = max((gfw.gtime(v.get("end")) for v in cn if gfw.gtime(v.get("end"))), default=None)
        lt = gfw.gtime(last_tx)
        age = lambda t: f"{(now - t).total_seconds() / 3600:.0f} h" if t else "-"
        print(f"Ship {n}: last AIS in GFW {lt:%Y-%m-%d %H:%M} ({age(lt)} old) · " if lt else f"Ship {n}: last AIS in GFW - · ",
              f"port visits 60 d: {len(vis)} (China/HK/Macao {len(cn)}) · latest visit end {age(last_end)} ago · latest China visit end {age(last_cn)} ago")
        short = [v for v in cn if gfw.gtime(v.get('end')) and gfw.gtime(v.get('start')) and (gfw.gtime(v['end']) - gfw.gtime(v['start'])) < timedelta(hours=12)]
        if cn:
            print(f"   China visits shorter than 12 h: {len(short)} of {len(cn)}")


main()
