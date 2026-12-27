"""End-to-end smoke test for Bookings, seat locking, Payments, and idempotency."""
import getpass
import json
import os
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = os.getenv("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
API = f"{BASE}/api/v1"


def req(method: str, url: str, body=None, token: str | None = None):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            parsed = json.loads(raw) if raw and "json" in resp.headers.get("Content-Type", "") else raw
            return resp.status, parsed
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = raw
        return e.code, parsed


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        print(f"PASS  {name}")
    else:
        print(f"FAIL  {name} -> {detail}")
        sys.exit(1)


def seats_left(batch: dict) -> int:
    if "available_seats" in batch and batch["available_seats"] is not None:
        return int(batch["available_seats"])
    return (
        int(batch.get("total_seats", 0))
        - int(batch.get("booked_seats", 0))
        - int(batch.get("reserved_seats", 0))
    )


def snapshot(batch: dict) -> dict:
    return {
        k: int(batch[k])
        for k in ("available_seats", "reserved_seats", "booked_seats")
        if k in batch and batch[k] is not None
    }


def fetch_batch(slug: str, batch_id: str) -> dict:
    code, batches = req("GET", f"{API}/trips/{urllib.parse.quote(slug)}/batches")
    check("Re-fetch trip batches (200)", code == 200 and isinstance(batches, list), f"got {code}: {batches}")
    for b in batches:
        if str(b.get("id")) == str(batch_id):
            return b
    check("Target batch still listed", False, f"batch {batch_id} not found on {slug}")
    return {}


def main():
    cust_email = os.getenv("CUSTOMER_EMAIL", "test.trekker@examplee.com")
    cust_pass = os.getenv("CUSTOMER_PASSWORD") or getpass.getpass(f"Password for {cust_email}: ")
    admin_email = os.getenv("ADMIN_EMAIL", "admin@symphonyofsummits.com")
    admin_pass = os.getenv("ADMIN_PASSWORD") or getpass.getpass(f"Password for {admin_email}: ")

    code, c_data = req("POST", f"{API}/auth/login", {"email": cust_email, "password": cust_pass})
    check("Customer login (200)", code == 200 and "access_token" in c_data, f"got {code}: {c_data}")
    c_tok = c_data["access_token"]

    code, a_data = req("POST", f"{API}/auth/login", {"email": admin_email, "password": admin_pass})
    check("Admin login (200)", code == 200 and "access_token" in a_data, f"got {code}: {a_data}")
    a_tok = a_data["access_token"]

    # Pick a batch with at least 1 open seat
    code, trips = req("GET", f"{API}/trips")
    check("List trips (200)", code == 200 and len(trips) > 0, f"got {code}: {trips}")

    chosen_slug, chosen_batch = None, None
    for t in trips:
        slug = t.get("slug")
        if not slug:
            continue
        b_code, batches = req("GET", f"{API}/trips/{urllib.parse.quote(slug)}/batches")
        if b_code != 200 or not isinstance(batches, list):
            continue
        for b in batches:
            if seats_left(b) >= 1:
                chosen_slug, chosen_batch = slug, b
                break
        if chosen_batch:
            break

    check(
        "Found batch with >= 1 available seat",
        chosen_batch is not None,
        "No open batch found — create one via POST /api/v1/admin/batches first",
    )
    batch_id = chosen_batch["id"]
    base_snap = snapshot(chosen_batch)
    print(f"INFO  Using trip={chosen_slug} batch={batch_id} baseline={base_snap}")

    traveller = {
        "is_lead": True,
        "full_name": "Smoke Test Trekker",
        "age": 28,
        "phone": "9999999999",
    }

    # --- Flow A: Create PENDING booking -> verify seat reserved -> cancel -> verify restored ---
    b1_id = None
    b1_cancelled = False
    try:
        code, b1 = req(
            "POST",
            f"{API}/bookings",
            {"batch_id": batch_id, "travellers": [traveller], "special_requests": "smoke-test-pending"},
            token=c_tok,
        )
        check("Create PENDING booking #1 (201)", code == 201 and str(b1.get("status")).lower() == "pending", f"got {code}: {b1}")
        b1_id = b1["id"]

        snap1 = snapshot(fetch_batch(chosen_slug, batch_id))
        if "reserved_seats" in base_snap:
            check("Batch reserved_seats +1", snap1["reserved_seats"] == base_snap["reserved_seats"] + 1, f"{base_snap} -> {snap1}")
        elif "available_seats" in base_snap:
            check("Batch available_seats -1", snap1["available_seats"] == base_snap["available_seats"] - 1, f"{base_snap} -> {snap1}")

        code, mine = req("GET", f"{API}/bookings", token=c_tok)
        check("Booking #1 visible in GET /bookings", code == 200 and any(x["id"] == b1_id for x in mine), f"got {code}")

        code, b1_det = req("GET", f"{API}/bookings/{b1_id}", token=c_tok)
        check("GET /bookings/{id} (200)", code == 200 and b1_det["id"] == b1_id, f"got {code}: {b1_det}")

        code, b1_c = req("POST", f"{API}/bookings/{b1_id}/cancel?reason=smoke+test+pending", token=c_tok)
        check(
            "Cancel PENDING booking #1 (200)",
            code == 200 and str(b1_c.get("status")).lower() == "cancelled",
            f"got {code}: {b1_c}",
        )
        b1_cancelled = True

        code, _ = req("POST", f"{API}/bookings/{b1_id}/cancel?reason=duplicate", token=c_tok)
        check("Double-cancel rejected (400)", code == 400, f"got {code}")

        snap_after_b1 = snapshot(fetch_batch(chosen_slug, batch_id))
        check("Seats restored after PENDING cancel", snap_after_b1 == base_snap, f"baseline={base_snap} got={snap_after_b1}")
    finally:
        if b1_id and not b1_cancelled:
            req("POST", f"{API}/bookings/{b1_id}/cancel?reason=smoke+cleanup", token=c_tok)

    # --- Flow B: Booking -> initiate UPI QR -> verify UTR -> RBAC -> admin approve -> idempotency -> cancel ---
    b2_id = None
    b2_cancelled = False
    try:
        code, b2 = req(
            "POST",
            f"{API}/bookings",
            {"batch_id": batch_id, "travellers": [traveller], "special_requests": "smoke-test-payment"},
            token=c_tok,
        )
        check("Create booking #2 (201)", code == 201 and str(b2.get("status")).lower() == "pending", f"got {code}: {b2}")
        b2_id = b2["id"]
        b2_code = b2["booking_code"]

        code, qr = req(
            "POST",
            f"{API}/payments/initiate",
            {"booking_id": b2_id, "amount": str(b2["total_amount"]), "is_advance": False},
            token=c_tok,
        )
        check(
            "Initiate UPI QR payment (200)",
            code == 200 and "payment_id" in qr and bool(qr.get("qr_png_base64")),
            f"got {code}: {qr}",
        )
        pid = qr["payment_id"]

        utr = f"SMOKEUTR{secrets.token_hex(4).upper()}"
        code, p_ver = req(
            "POST",
            f"{API}/payments/verify",
            {"payment_id": pid, "upi_txn_ref": utr},
            token=c_tok,
        )
        check("Submit UTR /verify (200, processing)", code == 200 and str(p_ver.get("status")).lower() == "processing", f"got {code}: {p_ver}")

        code, _ = req("POST", f"{API}/payments/verify", {"payment_id": pid, "upi_txn_ref": utr}, token=c_tok)
        check("Duplicate /verify rejected (400)", code == 400, f"got {code}")

        code, _ = req("POST", f"{API}/payments/admin/{pid}/approve", token=c_tok)
        check("Customer blocked from admin approve (403)", code == 403, f"got {code}")

        code, p_app = req("POST", f"{API}/payments/admin/{pid}/approve", token=a_tok)
        check("Admin approve payment (200, success)", code == 200 and str(p_app.get("status")).lower() == "success", f"got {code}: {p_app}")

        code, b2_conf = req("GET", f"{API}/bookings/{b2_id}", token=c_tok)
        check(
            "Booking #2 confirmed & balance_due=0",
            code == 200 and str(b2_conf.get("status")).lower() == "confirmed" and float(b2_conf.get("balance_due", -1)) == 0.0,
            f"got {code}: {b2_conf}",
        )

        snap_conf = snapshot(fetch_batch(chosen_slug, batch_id))
        if "booked_seats" in base_snap:
            check("Batch booked_seats +1", snap_conf["booked_seats"] == base_snap["booked_seats"] + 1, f"{base_snap} -> {snap_conf}")
        if "reserved_seats" in base_snap:
            check("Batch reserved_seats back at baseline", snap_conf["reserved_seats"] == base_snap["reserved_seats"], f"{base_snap} -> {snap_conf}")

        code, _ = req("POST", f"{API}/payments/admin/{pid}/approve", token=a_tok)
        check("Duplicate admin approve rejected (400)", code == 400, f"got {code}")

        code, _ = req("POST", f"{API}/payments/admin/{pid}/reject?reason=should+fail", token=a_tok)
        check("Reject already-approved payment rejected (400)", code == 400, f"got {code}")

        code, b2_c = req("POST", f"{API}/bookings/{b2_id}/cancel?reason=smoke+test+confirmed", token=c_tok)
        check("Cancel CONFIRMED booking #2 (200)", code == 200 and str(b2_c.get("status")).lower() == "cancelled", f"got {code}: {b2_c}")
        b2_cancelled = True

        snap_end = snapshot(fetch_batch(chosen_slug, batch_id))
        check("Seats restored to baseline after CONFIRMED cancel", snap_end == base_snap, f"baseline={base_snap} got={snap_end}")

        print("\nAll booking + payment smoke tests passed.")
        print(f"Check uvicorn terminal for email log mentioning: {b2_code}")
    finally:
        if b2_id and not b2_cancelled:
            req("POST", f"{API}/bookings/{b2_id}/cancel?reason=smoke+cleanup", token=c_tok)


if __name__ == "__main__":
    main()