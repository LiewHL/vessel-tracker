import json, os, sys, urllib.error, urllib.parse, urllib.request
from datetime import timedelta
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gfw
from common import now_utc

API = "https://gateway.api.globalfishingwatch.org/v3"
TOK = os.environ.get("GFW_TOKEN", "").strip()


def req(method, params, body=None):
    url = API + "/4wings/report?" + urllib.parse.urlencode(params)
    r = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                               headers={"Authorization": f"Bearer {TOK}", "Content-Type": "application/json",
                                        "Accept": "application/json", "User-Agent": "voyage-monitor/1.0"})
    try:
        with urllib.request.urlopen(r, timeout=180) as x:
            return x.status, json.load(x)
    except urllib.error.HTTPError as e:
        try:
            msg = e.read().decode("utf-8", "replace")[:160].replace("\n", " ")
        except Exception:
            msg = ""
        return f"{e.code} {msg}", None
    except Exception as e:
        return type(e).__name__, None


def summarise(d):
    n, last = 0, ""
    for blk in (d or {}).get("entries") or []:
        for _, rs in (blk.items() if isinstance(blk, dict) else []):
            for r in rs or []:
                n += 1
                last = max(last, str(r.get("date", "")))
                keys = sorted(r.keys())
    return n, last


def main():
    now = now_utc(); today = now.date()
    print(f"Now {now:%Y-%m-%d %H:%M} UTC")
    world = {"geojson": {"type": "Polygon", "coordinates": [[[-180, -85], [180, -85], [180, 85], [-180, 85], [-180, -85]]]}}
    for n, (mmsi, per) in enumerate(sorted(gfw.windows(today).items()), 1):
        ids = gfw.vessel_ids(mmsi, per[0][4], per[0][5], TOK)
        if not ids:
            print(f"Ship {n}: no GFW id"); continue
        flt = "vessel_id in (" + ",".join(f"'{i}'" for i in ids) + ")"
        for res in ("HOURLY", "DAILY"):
            p = {"spatial-resolution": "HIGH", "temporal-resolution": res, "group-by": "VESSEL_ID",
                 "datasets[0]": "public-global-presence:latest", "filters[0]": flt,
                 "date-range": f"{today - timedelta(days=14)},{today}", "format": "JSON", "spatial-aggregation": "false"}
            st, d = req("POST", p, world)
            cnt, last = summarise(d) if d else (0, "")
            print(f"Ship {n} {res}: response {st}; cells {cnt}; latest {last or '-'}")
        if n >= 2:
            break


main()
