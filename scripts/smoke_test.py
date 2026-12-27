"""End-to-end smoke test for Auth, Admin RBAC, CORS, TripUpdate, and Gear APIs."""
import getpass
import json
import os
import secrets
import sys
import urllib.error
import urllib.request
from datetime import date, timedelta

BASE = os.getenv("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
API = f"{BASE}/api/v1"


def req(method: str, url: str, body=None, token: str | None = None, extra_headers=None):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if extra_headers:
        headers.update(extra_headers)

    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            parsed = json.loads(raw) if raw and "json" in resp.headers.get("Content-Type", "") else raw
            return resp.status, parsed, {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = raw
        return e.code, parsed, {k.lower(): v for k, v in e.headers.items()}


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        print(f"PASS  {name}")
    else:
        print(f"FAIL  {name} -> {detail}")
        sys.exit(1)


def main():
    cust_email = os.getenv("CUSTOMER_EMAIL", "test.trekker@examplee.com")
    cust_pass = os.getenv("CUSTOMER_PASSWORD") or getpass.getpass(f"Password for {cust_email}: ")
    admin_email = os.getenv("ADMIN_EMAIL", "admin@symphonyofsummits.com")
    admin_pass = os.getenv("ADMIN_PASSWORD") or getpass.getpass(f"Password for {admin_email}: ")

    # 1. Health
    code, _, _ = req("GET", f"{BASE}/")
    if code != 200:
        code, _, _ = req("GET", f"{BASE}/health")
    check("Health check (GET / or /health)", code == 200, f"got {code}")

    # 2. Auth
    code, _, _ = req("POST", f"{API}/auth/login", {"email": cust_email, "password": "wrong-password-123"})
    check("Wrong password rejected (401)", code == 401, f"got {code}")

    code, c_data, _ = req("POST", f"{API}/auth/login", {"email": cust_email, "password": cust_pass})
    check("Customer login (200)", code == 200 and "access_token" in c_data, f"got {code}: {c_data}")
    c_tok = c_data["access_token"]

    code, _, _ = req("GET", f"{API}/auth/me", token=c_tok)
    check("Customer /auth/me (200)", code == 200, f"got {code}")

    code, a_data, _ = req("POST", f"{API}/auth/login", {"email": admin_email, "password": admin_pass})
    check("Admin login (200)", code == 200 and "access_token" in a_data, f"got {code}: {a_data}")
    a_tok = a_data["access_token"]

    # 3. Admin RBAC & TripUpdate
    code, _, _ = req("GET", f"{API}/admin/stats", token=c_tok)
    check("Customer blocked from /admin/stats (403)", code == 403, f"got {code}")

    code, _, _ = req("GET", f"{API}/admin/stats", token=a_tok)
    check("Admin /admin/stats (200)", code == 200, f"got {code}")

    code, trips, _ = req("GET", f"{API}/trips")
    check("Trips catalog (200)", code == 200 and isinstance(trips, list) and len(trips) > 0, f"got {code}")
    trip_id = trips[0]["id"]

    code, _, _ = req(
        "PATCH",
        f"{API}/admin/trips/{trip_id}",
        {"id": "00000000-0000-0000-0000-000000000000"},
        token=a_tok,
    )
    check("TripUpdate forbids 'id' (422)", code == 422, f"got {code}")

    # 4. CORS
    code, _, hdrs = req(
        "OPTIONS",
        f"{API}/trips",
        extra_headers={
            "Origin": "http://127.0.0.1:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    check(
        "CORS preflight 127.0.0.1:5173",
        code == 200 and hdrs.get("access-control-allow-origin") == "http://127.0.0.1:5173",
        f"got {code}, hdrs={hdrs}",
    )

    # 5. Gear lifecycle
    sku = f"SMOKE-{secrets.token_hex(3).upper()}"
    code, gear, _ = req(
        "POST",
        f"{API}/admin/gear",
        {
            "sku": sku,
            "name": "Smoke Test Jacket",
            "category": "clothing",
            "daily_rent": 150,
            "deposit": 1000,
            "total_stock": 3,
        },
        token=a_tok,
    )
    check("Admin create gear (201)", code == 201 and gear.get("available_stock") == 3, f"got {code}: {gear}")
    gid = gear["id"]

    try:
        start = (date.today() + timedelta(days=2)).isoformat()
        end = (date.today() + timedelta(days=4)).isoformat()

        code, rental, _ = req(
            "POST",
            f"{API}/gear/rentals",
            {"items": [{"gear_item_id": gid, "quantity": 2}], "start_date": start, "end_date": end},
            token=c_tok,
        )
        check(
            "Customer reserve 2 units (201, pricing)",
            code == 201 and float(rental.get("total_rent", 0)) == 900.0 and float(rental.get("total_deposit", 0)) == 2000.0,
            f"got {code}: {rental}",
        )

        _, g_mid, _ = req("GET", f"{API}/gear/{gid}")
        check("Stock decremented to 1", g_mid.get("available_stock") == 1, f"got {g_mid}")

        code, _, _ = req(
            "POST",
            f"{API}/gear/rentals",
            {"items": [{"gear_item_id": gid, "quantity": 2}], "start_date": start, "end_date": end},
            token=c_tok,
        )
        check("Over-stock rejected (409)", code == 409, f"got {code}")

        code, cancelled, _ = req("POST", f"{API}/gear/rentals/{rental['id']}/cancel", token=c_tok)
        check("Customer cancel rental (200)", code == 200 and cancelled.get("status") == "cancelled", f"got {code}: {cancelled}")

        _, g_after, _ = req("GET", f"{API}/gear/{gid}")
        check("Stock restored to 3 after cancel", g_after.get("available_stock") == 3, f"got {g_after}")
    finally:
        code, _, _ = req("PATCH", f"{API}/admin/gear/{gid}", {"is_active": False}, token=a_tok)
        print(f"{'PASS' if code == 200 else 'WARN'}  Deactivate smoke-test gear ({code})")

    print("\nAll smoke tests passed.")


if __name__ == "__main__":
    main()