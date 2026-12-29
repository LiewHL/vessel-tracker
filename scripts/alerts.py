import json
import os
import sys
import urllib.request
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (
    DATA_DIR, LATEST, NEAR_NM, haversine_nm, iso, load_roster, nearest_port, now_utc, parse_iso, staff_of,
    place_label, read_json, write_json,
)
from insights import SGT, active_in, areas_at, load_areas
import notify

STATE = os.path.join(DATA_DIR, "alerts_state.json")
LOG = os.path.join(DATA_DIR, "alerts_log.json")
QUIET_DAYS = 7
QUIET_PAUSED = True   # no live AIS source since 23 Dec 2026; set to False once a new one is running
WEATHER = os.path.join(DATA_DIR, "weather.json")
ROUGH_WAVE_M = 6.0
ROUGH_WIND_KN = 48.0
GDACS_URL = ("https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH"
             "?eventlist=TC&alertlevel=Green;Orange;Red")


def fetch_storms():
    try:
        req = urllib.request.Request(GDACS_URL, headers={"User-Agent": "vessel-tracker/1.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=25) as r:
            data = json.load(r)
    except Exception as exc:
        print(f"Storm check skipped (GDACS unavailable: {type(exc).__name__}).")
        return None
    out = []
    for f in data.get("features", []):
        p = f.get("properties") or {}
        if str(p.get("iscurrent", "")).lower() != "true":
            continue
        try:
            lon, lat = (float(c) for c in (f.get("geometry") or {}).get("coordinates", [])[:2])
        except (TypeError, ValueError):
            continue
        eid = p.get("eventid")
        out.append({"id": str(eid), "name": p.get("eventname") or p.get("name") or "Tropical cyclone",
                    "level": p.get("alertlevel", ""), "lat": lat, "lon": lon,
                    "url": f"https://www.gdacs.org/report.aspx?eventtype=TC&eventid={eid}"})
    return out


def sgt(dt):
    return dt.astimezone(SGT).strftime("%d %b %H:%M SGT")


ASSESS_WEEKS = (12, 20)


def assessment_reminders(roster, state, today):
    """Email the IF once when a code on board starts assessment week 12 or 20 (counting days on board)."""
    due = {}
    for v in roster:
        p = v["period"]
        st = staff_of(v["id"])
        if p["status"] != "onboard" or not st:
            continue
        s = state.setdefault(v["id"], {"areas": [], "out": {}, "quiet": False, "storms": {}, "seen": ""})
        sent = s.setdefault("assess", [])
        for i, w in enumerate(ASSESS_WEEKS, 1):
            first = (w - 1) * 7 + 1
            if first <= p["days"] < first + 7 and f"w{w}" not in sent:
                due.setdefault(st, []).append((i, w, v, p["days"]))
                sent.append(f"w{w}")
    for st, items in sorted(due.items()):
        lines = ["Assessment week started (counting days on board):", ""]
        lines += [f"- {v['id']} {v['vessel_name']}: assessment {i} (week {w}) · day {d} on board" for i, w, v, d in items]
        lines += ["", "Check the dashboard for the ship's position and status."]
        subj = (f"Assessment week {items[0][1]}: {items[0][2]['id']}" if len(items) == 1
                else f"Assessment weeks: {len(items)} codes")
        notify.send(subj, "\n".join(lines), send_to=st)
    if due:
        print(f"Assessment reminders: {sum(len(x) for x in due.values())} sent to {len(due)} IF(s).")


def main():
    now = now_utc()
    today = now.astimezone(SGT).date()
    roster = [v for v in load_roster() if v["period"]["status"] in ("onboard", "nodates")]
    latest = read_json(LATEST, {})
    state = read_json(STATE, {})
    log = read_json(LOG, [])
    areas, cfg = load_areas()
    storm_nm = float(cfg.get("storm_distance_nm", 300))
    storms = fetch_storms()
    wx = read_json(WEATHER, {}).get("ships", {})
    alerts = []

    for v in roster:
        s = state.setdefault(v["id"], {"areas": [], "out": {}, "quiet": False, "storms": {}, "seen": ""})
        q = latest.get(v["id"]) or {}
        seen = parse_iso(q.get("last_seen_utc"))
        lat, lon = q.get("latitude"), q.get("longitude")
        if seen is None or lat is None or lon is None:
            continue
        where = place_label(lat, lon) or f"{lat:.3f}, {lon:.3f}"
        name = f"{v['id']} {v['vessel_name']}"
        new_fix = q.get("last_seen_utc") != s.get("seen")

        if new_fix:
            now_in = set(areas_at(lat, lon, areas))
            before = set(s.get("areas", []))
            for a in sorted(now_in - before):
                alerts.append(("Entered risk area", name, f"{name} entered {a}. Position {where}, {sgt(seen)}."))
            kept = set()
            for a in before:
                if a in now_in:
                    s["out"].pop(a, None)
                    kept.add(a)
                    continue
                s["out"][a] = s["out"].get(a, 0) + 1
                if s["out"][a] >= 2:
                    s["out"].pop(a, None)
                    alerts.append(("Left risk area", name, f"{name} has left {a}. Position {where}, {sgt(seen)}."))
                else:
                    kept.add(a)
            s["areas"] = sorted(kept | now_in)

        age_days = (now - seen).total_seconds() / 86400
        np_ = nearest_port(lat, lon)
        covered = bool(np_ and np_[2] <= NEAR_NM)
        if age_days >= QUIET_DAYS and covered and not s.get("quiet") and not QUIET_PAUSED:
            s["quiet"] = True
            alerts.append(("Gone quiet", name, f"{name} has not been heard for {int(age_days)} days. "
                           f"Last position {where}, {sgt(seen)} (normally good coverage there)."))
        elif age_days < QUIET_DAYS and s.get("quiet"):
            s["quiet"] = False
            alerts.append(("Back in contact", name, f"{name} is being heard again. Position {where}, {sgt(seen)}."))

        if storms and age_days <= 3:
            for st in storms:
                d = haversine_nm(lat, lon, st["lat"], st["lon"])
                if d <= storm_nm and st["id"] not in s["storms"]:
                    s["storms"][st["id"]] = iso(now)
                    lvl = f" ({st['level']} alert)" if st["level"] else ""
                    alerts.append(("Storm nearby", name, f"{name} is about {d:.0f} nm from tropical cyclone "
                                   f"{st['name']}{lvl}. Ship position {where}, {sgt(seen)}. Details: {st['url']}"))
        w = wx.get(v["id"]) or {}
        wave, wnd = w.get("max24_wave_m"), w.get("max24_wind_kn")
        rough = (wave is not None and wave >= ROUGH_WAVE_M) or (wnd is not None and wnd >= ROUGH_WIND_KN)
        last = parse_iso(s.get("rough"))
        if rough and age_days <= 2 and (last is None or now - last >= timedelta(hours=24)):
            s["rough"] = iso(now)
            parts = [f"waves up to {wave:.1f} m" if wave is not None else "", f"wind up to {wnd:.0f} kn" if wnd is not None else ""]
            alerts.append(("Rough weather", name, f"{name}: forecast {' and '.join(p for p in parts if p)} in the next 24 h "
                           f"near its last position {where}, {sgt(seen)}."))
        elif not rough and s.get("rough") and last and now - last >= timedelta(hours=24):
            s.pop("rough", None)
        s["storms"] = {k: t for k, t in s["storms"].items()
                       if (parse_iso(t) or now) > now - timedelta(days=30)}
        s["seen"] = q.get("last_seen_utc")

    assessment_reminders(roster, state, today)
    write_json(STATE, state)
    if alerts:
        for kind, ship, text in alerts:
            log.append({"t": iso(now), "kind": kind, "ship": ship.split(" ")[0], "text": text})
        write_json(LOG, log[-2000:])
        order = ["Entered risk area", "Storm nearby", "Rough weather", "Gone quiet", "Left risk area", "Back in contact"]
        lines = []
        for kind in order + sorted({k for k, _, _ in alerts} - set(order)):
            items = [t for k, _, t in alerts if k == kind]
            if items:
                lines += [kind.upper(), *[f"- {t}" for t in items], ""]
        lines += [f"Risk area list last updated {cfg.get('updated', '?')} (config/risk_areas.json).",
                  "Positions come from shore-based AIS and may be delayed. Check the dashboard for the latest."]
        first = alerts[0]
        subject = (f"Vessel alert: {first[0].lower()} - {first[1]}" if len(alerts) == 1
                   else f"Vessel alerts: {len(alerts)} new")
        notify.send(subject, "\n".join(lines))
        by_staff = {}
        for kind, ship, text in alerts:
            st = staff_of(ship.split(" ")[0])
            if st:
                by_staff.setdefault(st, []).append((kind, ship, text))
        for st, items in sorted(by_staff.items()):
            body = []
            for kind in order + sorted({k for k, _, _ in items} - set(order)):
                its = [t for k, _, t in items if k == kind]
                if its:
                    body += [kind.upper(), *[f"- {t}" for t in its], ""]
            body += ["Positions come from shore-based AIS and may be delayed. Check the dashboard for the latest."]
            subj = (f"Vessel alert: {items[0][0].lower()} - {items[0][1]}" if len(items) == 1
                    else f"Vessel alerts: {len(items)} new")
            notify.send(subj, "\n".join(body), send_to=st)
    print(f"Alerts: {len(alerts)} new; storms checked: {'no' if storms is None else len(storms)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
