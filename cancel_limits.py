#!/usr/bin/env python3
"""Cancel the NHL props dashboard's unfilled ProphetX limit orders shortly before puck drop.

Runs on a timer in GitHub Actions (.github/workflows/cancel-limits.yml), so it works
with the dashboard closed. It only touches orders the dashboard posted as limit
orders (external_id starts with "nhll-"), and it only ever cancels: it never places
an order. Needs two repository secrets: PROPHETX_ACCESS_KEY and PROPHETX_SECRET_KEY.
Optional: NHL_TOURNAMENT_ID, if the league lookup ever fails.

Set DRY_RUN=1 to list what would be cancelled without cancelling anything.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

BASE_URL = "https://cash.api.prophetx.co/partner"
LIMIT_PREFIX = "nhll-"         # must match LIMIT_PREFIX in dashboard.py
CANCEL_MIN = int(os.getenv("CANCEL_MIN") or 40)   # cancel when puck drop is this close (GitHub's timer can run late)
LOOKBACK_DAYS = 3


def call(method, path, token=None, params=None, body=None):
    """One ProphetX request. Returns (status code, parsed JSON or {})."""
    url = BASE_URL + path
    if params:
        url += "?" + "&".join(f"{k}={v}" for k, v in params.items())
    headers = {"Content-Type": "application/json", "User-Agent": "nhl-cancel-limits"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue
            return e.code, {}
        except Exception:
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue
            return 0, {}
    return 0, {}


def parse_tip(s):
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def open_limit_orders(token):
    now = int(time.time())
    code, js = call("GET", "/v4/mm/get_order_history", token,
                    params={"from": now - LOOKBACK_DAYS * 86400, "to": now, "limit": 1000})
    if code != 200:
        raise RuntimeError(f"order list returned {code}")
    out = []
    for o in ((js or {}).get("data") or {}).get("orders") or []:
        if not str(o.get("external_id") or "").startswith(LIMIT_PREFIX):
            continue
        if str(o.get("status") or "").lower() not in ("open", "inactive"):
            continue
        if str(o.get("matching_status") or "").lower() == "fully_matched":
            continue
        out.append(o)
    return out


def nhl_tournament_id(token):
    """ProphetX's league number for the NHL (same lookup the dashboard uses)."""
    override = (os.getenv("NHL_TOURNAMENT_ID") or "").strip()
    if override:
        return override
    code, js = call("GET", "/mm/get_tournaments", token)
    if code != 200:
        raise RuntimeError(f"league list returned {code}")
    data = (js or {}).get("data") or {}
    items = data.get("tournaments") if isinstance(data, dict) else data
    for t in items or []:
        if isinstance(t, dict) and str(t.get("name") or "").strip().lower() in ("nhl", "national hockey league"):
            return str(t.get("id") or t.get("tournament_id"))
    raise RuntimeError("NHL not found in the league list; set NHL_TOURNAMENT_ID")


def tip_times(token):
    code, js = call("GET", "/mm/get_sport_events", token, params={"tournament_id": nhl_tournament_id(token)})
    if code == 404:
        return {}      # no NHL games listed right now: every open limit order is for a game that has started
    if code != 200:
        raise RuntimeError(f"event list returned {code}")
    events = ((js or {}).get("data") or {}).get("sport_events") or []
    return {str(e.get("event_id")): parse_tip(e.get("scheduled")) for e in events}


def main():
    access, secret = os.getenv("PROPHETX_ACCESS_KEY"), os.getenv("PROPHETX_SECRET_KEY")
    dry = str(os.getenv("DRY_RUN") or "").lower() in ("1", "true", "yes")
    if not access or not secret:
        print("Not set up yet: add the PROPHETX_ACCESS_KEY and PROPHETX_SECRET_KEY repository secrets. Nothing was done.")
        return 0

    code, js = call("POST", "/auth/login", body={"access_key": access, "secret_key": secret})
    token = ((js or {}).get("data") or {}).get("access_token")
    if code != 200 or not token:
        print(f"ProphetX login failed (status {code}). Nothing was cancelled.")
        return 1

    try:
        orders = open_limit_orders(token)
    except RuntimeError as ex:
        print(f"Could not read orders ({ex}). Nothing was cancelled.")
        return 1
    if not orders:
        print("No unfilled limit orders. Nothing to do.")
        return 0

    try:
        tips = tip_times(token)
    except RuntimeError as ex:
        print(f"Could not read game times ({ex}). Nothing was cancelled; {len(orders)} limit order(s) still open.")
        return 1

    now = datetime.now(timezone.utc)
    cutoff = now + timedelta(minutes=CANCEL_MIN)
    cancelled = failed = waiting = 0
    for o in orders:
        oid = o.get("order_id") or o.get("id")
        tip = tips.get(str(o.get("sport_event_id") or ""))
        # A game that is no longer in the upcoming list has started or been pulled: cancel.
        if tip is not None and tip > cutoff:
            waiting += 1
            print(f"Keep   order {oid}: starts in {int((tip - now).total_seconds() // 60)} min")
            continue
        why = "game not in the upcoming list" if tip is None else f"starts in {int((tip - now).total_seconds() // 60)} min"
        if dry:
            print(f"Would cancel order {oid}: {why}")
            continue
        code, _ = call("POST", "/v4/mm/cancel_order", token,
                       body={"order_id": oid, "external_id": o.get("external_id")})
        if code in (200, 201):
            cancelled += 1
            print(f"Cancelled order {oid}: {why}")
        else:
            failed += 1
            print(f"FAILED to cancel order {oid} (status {code}): {why}")

    print(f"Done. Cancelled {cancelled}, failed {failed}, left waiting {waiting}." + (" (dry run)" if dry else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
