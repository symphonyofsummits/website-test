/* =========================================================
   Symphony of Summits — batches, booking, UPI QR, login,
   My Bookings & Rentals, and live Gear Rental grid
   Exposes:
     openTripBatches(tripSlug, tripTitle)
     openBookingFlow({ tripSlug, batchId, trip, batch, travellersCount })
     openPaymentQR(booking, { advanceAmount })
     openLoginModal({ mode, onSuccess })
     openMyBookings(initialTab)
     openGearRentalModal()
     loadGearCatalog()
   ========================================================= */

function _esc(value) {
  if (typeof window.sosEscape === "function") return window.sosEscape(value);
  return String(value ?? "").replace(/[&<>"']/g, (ch) => {
    switch (ch) {
      case "&": return "&amp;";
      case "<": return "&lt;";
      case ">": return "&gt;";
      case '"': return "&quot;";
      case "'": return "&#39;";
      default: return ch;
    }
  });
}

function _safeUrl(url) {
  if (!url) return "";
  try {
    const parsed = new URL(url, window.location.origin);
    return ["http:", "https:"].includes(parsed.protocol) ? parsed.href : "";
  } catch {
    return "";
  }
}

function _inr(n) {
  return `₹${Number(n || 0).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;
}

function _fmtDate(d) {
  if (!d) return "—";
  const raw = String(d);
  let dt;
  if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) {
    const [y, m, day] = raw.split("-").map(Number);
    dt = new Date(y, m - 1, day);
  } else {
    dt = new Date(raw);
  }
  if (Number.isNaN(dt.getTime())) return raw;
  return dt.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}

function _todayLocalISO() {
  const d = new Date();
  const yyyy = d.getFullYear();
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}`;
}

function _addDaysISO(iso, days) {
  const parts = iso.split("-").map(Number);
  const d = new Date(parts[0], parts[1] - 1, parts[2] + days);
  const yyyy = d.getFullYear();
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}`;
}

function _seatsLeft(batch) {
  if (batch.seats_available !== undefined && batch.seats_available !== null) {
    return Number(batch.seats_available);
  }
  if (batch.available_seats !== undefined && batch.available_seats !== null) {
    return Number(batch.available_seats);
  }
  return (
    Number(batch.total_seats || 0) -
    Number(batch.booked_seats || 0) -
    Number(batch.reserved_seats || 0)
  );
}

function _ensureStyles() {
  if (document.getElementById("sosBookingStyles")) return;
  const style = document.createElement("style");
  style.id = "sosBookingStyles";
  style.textContent = `
    .sos-modal-card { max-width: 580px; width: 92vw; max-height: 88vh; overflow-y: auto; text-align: left; }
    .sos-form { display: grid; gap: 10px; margin-top: 14px; }
    .sos-row-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
    .sos-row-3 { display: grid; grid-template-columns: 1.6fr 0.7fr 1fr; gap: 8px; }
    @media (max-width: 540px) { .sos-row-2, .sos-row-3 { grid-template-columns: 1fr; } }
    .sos-input { width: 100%; padding: 10px 12px; border: 1px solid #d1d5db; border-radius: 8px; font: inherit; box-sizing: border-box; }
    .sos-label { font-size: 12px; font-weight: 600; color: #374151; display: block; margin-bottom: 4px; }
    .sos-tabs { display: flex; gap: 8px; margin: 14px 0 4px; border-bottom: 1px solid #e5e7eb; padding-bottom: 8px; }
    .sos-tab { border: none; background: transparent; padding: 6px 14px; border-radius: 8px; font: inherit; font-weight: 600; color: #6b7280; cursor: pointer; }
    .sos-tab:focus { outline: none; }
    .sos-tab:focus-visible { outline: 2px solid #f47b20; outline-offset: 2px; }
    .sos-tab.active { background: #fff3e8; color: #c2410c; }
    .sos-box { border: 1px solid #e5e7eb; border-radius: 10px; padding: 12px; margin-top: 10px; background: #fafafa; }
    .sos-batch { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
    .sos-badge { display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: .04em; }
    .sos-badge.pending, .sos-badge.reserved, .sos-badge.processing, .sos-badge.picked_up, .sos-badge.in_use { background: #fef3c7; color: #92400e; }
    .sos-badge.confirmed, .sos-badge.returned, .sos-badge.success { background: #dcfce7; color: #166534; }
    .sos-badge.cancelled, .sos-badge.overdue, .sos-badge.damaged, .sos-badge.failed { background: #fee2e2; color: #991b1b; }
    .sos-badge.completed { background: #dbeafe; color: #1e40af; }
    .sos-btn-ghost { background: transparent; border: 1px solid #d1d5db; color: #374151; padding: 8px 14px; border-radius: 8px; font: inherit; cursor: pointer; }
    .sos-btn-danger { background: #fee2e2; border: 1px solid #fca5a5; color: #991b1b; padding: 8px 12px; border-radius: 8px; font: inherit; cursor: pointer; }
    .sos-summary { font-size: 13px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 12px; }
    .sos-muted { color: var(--muted, #6b7280); font-size: 13px; }
    .sos-err { color: #b91c1c; font-size: 13px; margin-top: 6px; min-height: 18px; }
    .sos-gear-meta { font-size: 12px; color: var(--muted, #6b7280); margin: 4px 0 8px; }
    .sos-gear-price { font-weight: 700; font-size: 14px; margin-bottom: 8px; }
    .sos-gear-price small { font-weight: 500; color: var(--muted, #6b7280); font-size: 11px; display: block; }
    .sos-qty { display: inline-flex; align-items: center; gap: 8px; justify-content: center; margin-top: 4px; }
    .sos-qty button { width: 28px; height: 28px; border-radius: 7px; border: 1px solid #d1d5db; background: #fff; cursor: pointer; font-weight: 700; font-size: 15px; line-height: 1; }
    .sos-qty button:disabled { opacity: .45; cursor: not-allowed; }
    .sos-gear-bar { display: flex; justify-content: center; align-items: center; gap: 12px; flex-wrap: wrap; margin-top: 24px; }
    .sos-gear-thumb { width: 64px; height: 64px; object-fit: cover; border-radius: 10px; margin: 0 auto 8px; display: block; }
  `;
  document.head.appendChild(style);
}

function _openModal(id, innerHtml, extraCardClass = "") {
  _ensureStyles();
  const existing = document.getElementById(id);
  if (existing) existing.remove();

  const overlay = document.createElement("div");
  overlay.className = "modal open";
  overlay.id = id;
  overlay.innerHTML = `<div class="modal-card sos-modal-card ${extraCardClass}">
    <button type="button" class="close" aria-label="Close">×</button>
    ${innerHtml}
  </div>`;

  const close = () => {
    overlay.remove();
    document.removeEventListener("keydown", onEsc);
  };
  const onEsc = (e) => {
    if (e.key === "Escape") close();
  };

  overlay.querySelector(".close").addEventListener("click", close);
  overlay.addEventListener("click", (e) => {
    if (e.target === overlay) close();
  });
  document.addEventListener("keydown", onEsc);
  document.body.appendChild(overlay);
  return { overlay, close };
}

/* ---------- 1. BATCH PICKER ---------- */
async function openTripBatches(tripSlug, tripTitle = "") {
  const { overlay, close } = _openModal(
    "tripBatchesModal",
    `<div class="kicker">Select departure batch</div>
     <h2>${_esc(tripTitle || tripSlug)}</h2>
     <p class="sos-muted" id="sosBatchesBody">Loading available batches…</p>`
  );
  const body = overlay.querySelector("#sosBatchesBody");

  try {
    const [trip, batches] = await Promise.all([
      window.SOS.Trips.detail(tripSlug),
      window.SOS.Trips.batches(tripSlug),
    ]);
    const list = Array.isArray(batches) ? batches : [];
    const active = list.filter((b) => String(b.status || "open").toLowerCase() !== "cancelled");

    if (!active.length) {
      body.innerHTML = `
        <p class="sos-muted" style="margin:12px 0">No open batches scheduled right now.</p>
        <button type="button" class="btn" id="sosCustomDateBtn">Request a custom date</button>`;
      body.querySelector("#sosCustomDateBtn").onclick = () => {
        close();
        if (typeof window.openQuote === "function") window.openQuote(trip.title || tripTitle);
      };
      return;
    }

    const basePrice = Number(trip.base_price || 0);
    const gstPct = Number(trip.gst_pct || 0);
    const advAmt = Number(trip.advance_amount || 0);

    body.innerHTML = `
      <p class="sos-muted" style="margin:6px 0 12px">
        ${gstPct ? `+ ${gstPct}% GST · ` : ""}${advAmt > 0 ? `Advance ${_inr(advAmt)} to confirm` : "Pay full amount to confirm"}
      </p>
      <div id="sosBatchList">
        ${active
          .map((b) => {
            const left = _seatsLeft(b);
            const price = Number(b.price_override ?? basePrice);
            const full = left <= 0 || String(b.status || "").toLowerCase() === "sold_out";
            return `
              <div class="sos-box sos-batch">
                <div>
                  <strong>${_esc(_fmtDate(b.start_date))}${b.end_date ? ` – ${_esc(_fmtDate(b.end_date))}` : ""}</strong>
                  <div class="sos-muted">${_inr(price)} / person · ${full ? "Sold out" : `${left} seat${left === 1 ? "" : "s"} left`}</div>
                </div>
                <button type="button" class="btn" data-batch-id="${_esc(b.id)}" ${full ? "disabled" : ""}>
                  ${full ? "Full" : "Select"}
                </button>
              </div>`;
          })
          .join("")}
      </div>`;

    body.querySelectorAll("[data-batch-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const batch = active.find((b) => String(b.id) === btn.dataset.batchId);
        close();
        openBookingFlow({ tripSlug, batchId: batch.id, trip, batch });
      });
    });
  } catch (err) {
    body.innerHTML = `<p class="sos-err">Could not load batches: ${_esc(err.message)}</p>`;
  }
}
window.openTripBatches = openTripBatches;

/* ---------- 2. BOOKING FORM ---------- */
async function openBookingFlow({ tripSlug, batchId, trip = null, batch = null, travellersCount = 1 }) {
  if (!window.SOS.authStore.get()) {
    toast("Please login first to book a trek");
    openLoginModal({
      onSuccess: () => openBookingFlow({ tripSlug, batchId, trip, batch, travellersCount }),
    });
    return;
  }

  if ((!trip || !batch) && tripSlug) {
    try {
      const [t, batches] = await Promise.all([
        trip ? Promise.resolve(trip) : window.SOS.Trips.detail(tripSlug),
        batch ? Promise.resolve([batch]) : window.SOS.Trips.batches(tripSlug),
      ]);
      trip = t;
      batch = batch || (batches || []).find((b) => String(b.id) === String(batchId)) || null;
    } catch (err) {
      toast("Could not load trip details: " + err.message);
      return;
    }
  }

  const maxSeats = batch ? Math.max(1, Math.min(20, _seatsLeft(batch))) : 20;
  const user = window.SOS.authStore.getUser();
  const unitPrice = batch ? Number(batch.price_override ?? trip?.base_price ?? 0) : 0;
  const gstPct = Number(trip?.gst_pct || 0);
  const advanceAmt = Number(trip?.advance_amount || 0);

  const { overlay, close } = _openModal(
    "bookingModal",
    `<div class="kicker">Traveller details</div>
     <h2>${_esc(trip ? trip.title : "Book your trek")}</h2>
     ${batch ? `<div class="sos-muted">${_esc(_fmtDate(batch.start_date))}${batch.end_date ? ` – ${_esc(_fmtDate(batch.end_date))}` : ""} · ${_inr(unitPrice)}/person</div>` : ""}
     <form class="sos-form" id="sosBookingForm">
       <div id="sosTravellerRows"></div>
       <button type="button" class="sos-btn-ghost" id="sosAddTravellerBtn">+ Add traveller</button>
       <div class="sos-row-2">
         <div>
           <label class="sos-label">Pickup point (optional)</label>
           <input class="sos-input" name="pickup_point" placeholder="e.g. Dehradun ISBT">
         </div>
         <div>
           <label class="sos-label">Coupon code (optional)</label>
           <input class="sos-input" name="coupon_code" placeholder="SUMMIT10">
         </div>
       </div>
       <div>
         <label class="sos-label">Special requests (optional)</label>
         <input class="sos-input" name="special_requests" placeholder="Dietary needs, gear notes…">
       </div>
       <div class="sos-summary" id="sosPriceSummary"></div>
       <div class="sos-err" id="sosBookingErr"></div>
       <button type="submit" class="btn" id="sosCreateBookingBtn">Reserve Seats &amp; Continue to Pay</button>
     </form>`
  );

  const rowsWrap = overlay.querySelector("#sosTravellerRows");
  const summaryEl = overlay.querySelector("#sosPriceSummary");
  const errEl = overlay.querySelector("#sosBookingErr");
  const addBtn = overlay.querySelector("#sosAddTravellerBtn");
  let count = 0;

  function updateSummary() {
    const n = rowsWrap.querySelectorAll(".sos-traveller-card").length;
    addBtn.disabled = n >= maxSeats;
    if (unitPrice <= 0) {
      summaryEl.textContent = `${n} traveller${n === 1 ? "" : "s"} — exact total will be calculated by the server.`;
      return;
    }
    const base = unitPrice * n;
    const gst = (base * gstPct) / 100;
    const estTotal = base + gst;
    summaryEl.innerHTML = `
      <strong>Estimated total: ${_inr(estTotal)}</strong>
      <span class="sos-muted"> (${n} × ${_inr(unitPrice)}${gstPct ? ` + ${gstPct}% GST` : ""}; coupon applied on submit)</span>`;
  }

  function addTravellerRow(prefill = {}) {
    count += 1;
    const isFirst = rowsWrap.children.length === 0;
    const card = document.createElement("div");
    card.className = "sos-box sos-traveller-card";
    card.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
        <strong style="font-size:13px">${isFirst ? "Lead traveller" : `Traveller #${count}`}</strong>
        ${isFirst ? "" : `<button type="button" class="sos-btn-danger" style="padding:4px 8px;font-size:12px" data-remove>Remove</button>`}
      </div>
      <div class="sos-row-3">
        <input class="sos-input" data-f="full_name" placeholder="Full name" required value="${_esc(prefill.full_name || "")}">
        <input class="sos-input" data-f="age" type="number" min="1" max="119" placeholder="Age" required value="${_esc(prefill.age || "")}">
        <input class="sos-input" data-f="phone" placeholder="Phone" ${isFirst ? "required" : ""} value="${_esc(prefill.phone || "")}">
      </div>
      <div class="sos-row-2" style="margin-top:8px">
        <select class="sos-input" data-f="gender">
          <option value="">Gender (optional)</option>
          <option value="male">Male</option>
          <option value="female">Female</option>
          <option value="other">Other</option>
          <option value="prefer_not_to_say">Prefer not to say</option>
        </select>
        <input class="sos-input" data-f="emergency_contact_phone" placeholder="Emergency phone (optional)">
      </div>`;
    const rm = card.querySelector("[data-remove]");
    if (rm) {
      rm.addEventListener("click", () => {
        card.remove();
        updateSummary();
      });
    }
    rowsWrap.appendChild(card);
    updateSummary();
  }

  addTravellerRow({
    full_name: user?.full_name || "",
    phone: user?.phone || "",
  });
  for (let i = 1; i < Math.min(travellersCount, maxSeats); i += 1) {
    addTravellerRow();
  }

  addBtn.addEventListener("click", () => {
    if (rowsWrap.children.length < maxSeats) addTravellerRow();
  });

  overlay.querySelector("#sosBookingForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    errEl.textContent = "";
    const submitBtn = overlay.querySelector("#sosCreateBookingBtn");

    const travellers = Array.from(rowsWrap.querySelectorAll(".sos-traveller-card")).map((card, i) => {
      const val = (k) => card.querySelector(`[data-f="${k}"]`).value.trim();
      const age = parseInt(val("age"), 10);
      const t = { is_lead: i === 0, full_name: val("full_name"), age };
      const phone = val("phone");
      const gender = val("gender");
      const emPhone = val("emergency_contact_phone");
      if (phone) t.phone = phone;
      if (gender) t.gender = gender;
      if (emPhone) t.emergency_contact_phone = emPhone;
      return t;
    });

    if (travellers.some((t) => !t.full_name || Number.isNaN(t.age) || t.age < 1 || t.age > 119)) {
      errEl.textContent = "Please enter a valid name and age (1–119) for every traveller.";
      return;
    }

    const form = e.target;
    const payload = { batch_id: batchId, travellers };
    const pickup = form.pickup_point.value.trim();
    const coupon = form.coupon_code.value.trim();
    const reqNote = form.special_requests.value.trim();
    if (pickup) payload.pickup_point = pickup;
    if (coupon) payload.coupon_code = coupon;
    if (reqNote) payload.special_requests = reqNote;

    submitBtn.disabled = true;
    try {
      const booking = await window.SOS.Bookings.create(payload);
      close();
      toast(`Booking created: ${booking.booking_code}`);
      openPaymentQR(booking, { advanceAmount: advanceAmt });
    } catch (err) {
      errEl.textContent = err.message;
    } finally {
      submitBtn.disabled = false;
    }
  });
}
window.openBookingFlow = openBookingFlow;

/* ---------- 3. PAYMENT QR MODAL ---------- */
async function openPaymentQR(booking, { advanceAmount = 0 } = {}) {
  const total = Number(booking.total_amount || 0);
  const alreadyPaid = Number(booking.advance_paid || 0);
  const balanceDue = Number(booking.balance_due ?? Math.max(total - alreadyPaid, 0));
  const adv = Number(advanceAmount || booking.advance_amount || 0);

  if (balanceDue <= 0) {
    toast("This booking is already paid in full.");
    openMyBookings("bookings");
    return;
  }

  const canSplit = adv > 0 && alreadyPaid === 0 && adv < balanceDue;

  const { overlay, close } = _openModal(
    "qrModal",
    `<div class="kicker">Pay via UPI · ${_esc(booking.booking_code)}</div>
     <div id="sosQrBody"></div>`,
    "qr-modal"
  );
  const body = overlay.querySelector("#sosQrBody");

  async function renderQR(amount) {
    const payAmt = Number(amount);
    const isAdvance = payAmt < total;
    body.innerHTML = `<p class="sos-muted">Generating UPI QR for ${_inr(payAmt)}…</p>`;

    try {
      const qr = await window.SOS.Payments.initiate({
        booking_id: booking.id,
        amount: payAmt.toFixed(2),
        is_advance: isAdvance,
        method: "upi_qr",
      });

      const qrAmount = Number(qr.amount || payAmt);
      const upiLink = qr.upi_uri && /^upi:\/\//i.test(qr.upi_uri) ? qr.upi_uri : "";

      body.innerHTML = `
        <div class="qr-amount" style="text-align:center">${_inr(qrAmount)}</div>
        <img class="qr-img" src="data:image/png;base64,${_esc(qr.qr_png_base64)}" alt="UPI QR" style="display:block;margin:10px auto">
        <div class="vpa" style="text-align:center">
          <span>${_esc(qr.upi_vpa)}</span>
          <button type="button" class="sos-btn-ghost" id="sosCopyVpaBtn" style="padding:3px 8px;font-size:11px;margin-left:6px">Copy</button>
        </div>
        ${upiLink ? `<a class="btn" href="${_esc(upiLink)}" style="display:block;text-align:center;margin:10px auto">Open in UPI App</a>` : ""}
        <div class="instructions">
          <b>How to pay:</b><br>
          1. Open any UPI app (GPay, PhonePe, Paytm, BHIM)<br>
          2. Scan the QR code above and pay ${_inr(qrAmount)}<br>
          3. Enter the 12-digit UTR / Transaction ID below<br>
          4. We'll verify and confirm your booking shortly
        </div>
        <input class="sos-input utr-input" id="utrInput" placeholder="Enter 12-digit UTR number" maxlength="22" style="margin-top:10px">
        <div class="sos-err" id="sosUtrErr"></div>
        <button type="button" class="btn blue" id="sosSubmitUtrBtn" style="width:100%;margin-top:8px">Confirm Payment</button>
        <button type="button" class="sos-btn-ghost" id="sosPayLaterBtn" style="width:100%;margin-top:8px">Pay later (view in My Bookings)</button>
        <p class="sos-muted" style="font-size:11px;margin-top:12px">
          Transaction ref: ${_esc(qr.txn_ref)} · Expires in 15 minutes
        </p>`;

      body.querySelector("#sosCopyVpaBtn").addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(qr.upi_vpa);
          toast("UPI ID copied.");
        } catch {
          toast(qr.upi_vpa);
        }
      });

      body.querySelector("#sosPayLaterBtn").addEventListener("click", () => {
        close();
        openMyBookings("bookings");
      });

      body.querySelector("#sosSubmitUtrBtn").addEventListener("click", async (e) => {
        const btn = e.currentTarget;
        const utr = body.querySelector("#utrInput").value.trim();
        const errEl = body.querySelector("#sosUtrErr");
        errEl.textContent = "";
        if (utr.length < 6) {
          errEl.textContent = "Please enter a valid UTR (at least 6 characters).";
          return;
        }
        btn.disabled = true;
        try {
          await window.SOS.Payments.verify({ payment_id: qr.payment_id, upi_txn_ref: utr });
          close();
          toast("Payment submitted! We'll verify and confirm shortly.");
          openMyBookings("bookings");
        } catch (err) {
          errEl.textContent = err.message;
        } finally {
          btn.disabled = false;
        }
      });
    } catch (err) {
      body.innerHTML = `<p class="sos-err">Could not generate QR: ${_esc(err.message)}</p>`;
    }
  }

  if (canSplit) {
    body.innerHTML = `
      <h2 style="margin-bottom:8px">Choose payment amount</h2>
      <p class="sos-muted">Balance due: ${_inr(balanceDue)} · Advance to hold seats: ${_inr(adv)}</p>
      <div style="display:grid;gap:10px;margin-top:14px">
        <button type="button" class="btn" id="sosPayAdvBtn">Pay Advance — ${_inr(adv)}</button>
        <button type="button" class="sos-btn-ghost" id="sosPayFullBtn">Pay Full Balance — ${_inr(balanceDue)}</button>
      </div>`;
    body.querySelector("#sosPayAdvBtn").onclick = () => renderQR(adv);
    body.querySelector("#sosPayFullBtn").onclick = () => renderQR(balanceDue);
  } else {
    renderQR(balanceDue);
  }
}
window.openPaymentQR = openPaymentQR;

/* ---------- 4. LOGIN / SIGNUP MODAL ---------- */
function openLoginModal({ mode = "login", onSuccess = null } = {}) {
  let activeMode = mode;

  const { overlay, close } = _openModal(
    "loginModal",
    `<div class="kicker">Account</div>
     <h2 id="sosAuthTitle">Welcome back</h2>
     <div class="sos-tabs">
       <button type="button" class="sos-tab" data-mode="login">Login</button>
       <button type="button" class="sos-tab" data-mode="signup">Sign Up</button>
     </div>
     <form class="sos-form" id="sosAuthForm">
       <div id="sosSignupFields" style="display:none;gap:10px">
         <input class="sos-input" name="full_name" placeholder="Full name">
         <input class="sos-input" name="phone" placeholder="Phone (+91…)">
       </div>
       <input class="sos-input" type="email" name="email" placeholder="Email" required autocomplete="email">
       <input class="sos-input" type="password" name="password" placeholder="Password" required autocomplete="current-password">
       <div class="sos-err" id="sosAuthErr"></div>
       <button type="submit" class="btn" id="sosAuthSubmit">Login</button>
     </form>`
  );

  const form = overlay.querySelector("#sosAuthForm");
  const signupWrap = overlay.querySelector("#sosSignupFields");
  const titleEl = overlay.querySelector("#sosAuthTitle");
  const submitBtn = overlay.querySelector("#sosAuthSubmit");
  const errEl = overlay.querySelector("#sosAuthErr");

  function setMode(next) {
    activeMode = next;
    errEl.textContent = "";
    overlay.querySelectorAll(".sos-tab").forEach((t) => {
      t.classList.toggle("active", t.dataset.mode === next);
    });
    const isSignup = next === "signup";
    signupWrap.style.display = isSignup ? "grid" : "none";
    form.full_name.required = isSignup;
    form.phone.required = isSignup;
    form.password.autocomplete = isSignup ? "new-password" : "current-password";
    titleEl.textContent = isSignup ? "Create your account" : "Welcome back";
    submitBtn.textContent = isSignup ? "Create Account" : "Login";
  }

  overlay.querySelectorAll(".sos-tab").forEach((t) => {
    t.addEventListener("click", () => setMode(t.dataset.mode));
  });
  setMode(activeMode);

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    errEl.textContent = "";
    const email = form.email.value.trim();
    const password = form.password.value;

    submitBtn.disabled = true;
    try {
      const tokens =
        activeMode === "signup"
          ? await window.SOS.Auth.signup({
              email,
              password,
              full_name: form.full_name.value.trim(),
              phone: form.phone.value.trim(),
            })
          : await window.SOS.Auth.login({ email, password });

      window.SOS.authStore.set(tokens.access_token);
      try {
        const me = await window.SOS.Auth.me();
        window.SOS.authStore.setUser(me);
      } catch {
        // non-fatal
      }
      close();
      toast(activeMode === "signup" ? "Account created!" : "Logged in successfully");
      if (typeof onSuccess === "function") onSuccess();
    } catch (err) {
      errEl.textContent = err.message;
    } finally {
      submitBtn.disabled = false;
    }
  });
}
window.openLoginModal = openLoginModal;

/* ---------- 5. LIVE GEAR RENTAL GRID & CHECKOUT ---------- */
const GEAR_ICONS = {
  backpack: "🎒",
  footwear: "🥾",
  clothing: "🧥",
  sleeping: "🛏️",
  navigation: "🧭",
  safety: "⛑️",
  cooking: "🍳",
  climbing: "🧗",
  accessories: "🧊",
};

const _gearState = {
  items: [],
  itemsById: new Map(),
  cart: new Map(), // gear_item_id -> qty
  loadedLive: false,
};

function _lineRent(item, days, qty) {
  const daily = Number(item.daily_rent || 0);
  if (item.weekly_rent !== null && item.weekly_rent !== undefined && days >= 7) {
    const weeks = Math.floor(days / 7);
    const rem = days % 7;
    return (Number(item.weekly_rent) * weeks + daily * rem) * qty;
  }
  return daily * days * qty;
}

function _cartTotals(days = 1) {
  let count = 0;
  let dailyRent = 0;
  let estRent = 0;
  let deposit = 0;
  for (const [id, qty] of _gearState.cart.entries()) {
    const item = _gearState.itemsById.get(id);
    if (!item || qty <= 0) continue;
    count += qty;
    dailyRent += Number(item.daily_rent || 0) * qty;
    estRent += _lineRent(item, days, qty);
    deposit += Number(item.deposit || 0) * qty;
  }
  return { count, dailyRent, estRent, deposit };
}

function _renderGearBar() {
  const section = document.getElementById("gear");
  if (!section || !_gearState.loadedLive) return;

  let bar = document.getElementById("sosGearCartBar");
  if (!bar) {
    bar = document.createElement("div");
    bar.id = "sosGearCartBar";
    bar.className = "sos-gear-bar";
    const ctaWrap = section.querySelector('button[onclick*="Gear rental enquiry"]')?.parentElement;
    if (ctaWrap) {
      ctaWrap.innerHTML = "";
      ctaWrap.appendChild(bar);
    } else {
      section.appendChild(bar);
    }
  }

  const { count, dailyRent, deposit } = _cartTotals();
  bar.innerHTML = `
    ${count > 0 ? `<span class="sos-muted"><b>${count}</b> item${count === 1 ? "" : "s"} · ${_inr(dailyRent)}/day + ${_inr(deposit)} deposit</span>` : `<span class="sos-muted">Select gear items above to build your rental kit</span>`}
    <button type="button" class="btn" id="sosRentCartBtn" ${count === 0 ? "disabled" : ""}>
      ${count > 0 ? `Rent Selected (${count})` : "Rent Selected Gear"}
    </button>
    <button type="button" class="sos-btn-ghost" id="sosGearEnquiryBtn">Custom Enquiry</button>`;

  bar.querySelector("#sosRentCartBtn").onclick = () => openGearRentalModal();
  bar.querySelector("#sosGearEnquiryBtn").onclick = () => {
    if (typeof window.openQuote === "function") window.openQuote("Gear rental enquiry");
  };
}

function _renderGearGrid() {
  const grid = document.querySelector("#gear .gear-grid") || document.getElementById("gearGrid");
  if (!grid || !_gearState.loadedLive) return;

  grid.innerHTML = _gearState.items
    .map((g) => {
      const id = String(g.id);
      const avail = Number(g.available_stock || 0);
      const qty = _gearState.cart.get(id) || 0;
      const maxQty = Math.min(20, avail);
      const firstImg = Array.isArray(g.image_urls) && g.image_urls.length ? _safeUrl(g.image_urls[0]) : "";
      const icon = GEAR_ICONS[String(g.category || "").toLowerCase()] || "🎒";
      const subParts = [g.brand, g.size].filter(Boolean).join(" · ");

      return `
        <div class="gear-card" data-gear-id="${_esc(id)}">
          ${firstImg
            ? `<img class="sos-gear-thumb" src="${_esc(firstImg)}" alt="${_esc(g.name)}">`
            : `<div class="gear-icon">${icon}</div>`}
          <h4>${_esc(g.name)}</h4>
          ${subParts ? `<small>${_esc(subParts)}</small>` : `<small>${_esc(g.category || "Gear")}</small>`}
          <div class="sos-gear-meta">${avail > 0 ? `${avail} in stock` : "Out of stock"}</div>
          <div class="sos-gear-price">
            ${_inr(g.daily_rent)}/day
            <small>Deposit ${_inr(g.deposit)}</small>
          </div>
          ${avail <= 0
            ? `<button type="button" class="sos-btn-ghost" disabled style="padding:6px 12px;font-size:12px">Out of stock</button>`
            : qty === 0
              ? `<button type="button" class="btn" style="padding:6px 14px;font-size:12px" data-gear-add="${_esc(id)}">+ Add</button>`
              : `<div class="sos-qty">
                   <button type="button" data-gear-dec="${_esc(id)}" aria-label="Decrease">−</button>
                   <strong>${qty}</strong>
                   <button type="button" data-gear-inc="${_esc(id)}" aria-label="Increase" ${qty >= maxQty ? "disabled" : ""}>+</button>
                 </div>`}
        </div>`;
    })
    .join("");

  _renderGearBar();
}

async function loadGearCatalog() {
  const grid = document.querySelector("#gear .gear-grid") || document.getElementById("gearGrid");
  if (!grid || !window.SOS || !window.SOS.Gear) return;

  try {
    const items = await window.SOS.Gear.list();
    const active = Array.isArray(items) ? items.filter((g) => g.is_active !== false) : [];
    if (!active.length) return; // keep static cards until live inventory exists

    _gearState.items = active;
    _gearState.itemsById = new Map(active.map((g) => [String(g.id), g]));
    for (const [id, q] of Array.from(_gearState.cart.entries())) {
      const item = _gearState.itemsById.get(id);
      if (!item || Number(item.available_stock || 0) <= 0) _gearState.cart.delete(id);
      else if (q > Number(item.available_stock)) _gearState.cart.set(id, Number(item.available_stock));
    }
    _gearState.loadedLive = true;
    _renderGearGrid();
  } catch (err) {
    console.warn("Keeping static gear grid:", err.message);
  }
}
window.loadGearCatalog = loadGearCatalog;

function _wireGearGridEvents() {
  const grid = document.querySelector("#gear .gear-grid") || document.getElementById("gearGrid");
  if (!grid || grid.dataset.gearWired === "1") return;
  grid.dataset.gearWired = "1";

  grid.addEventListener("click", (e) => {
    const add = e.target.closest("[data-gear-add]");
    if (add) {
      const id = add.dataset.gearAdd;
      _gearState.cart.set(id, 1);
      _renderGearGrid();
      return;
    }
    const inc = e.target.closest("[data-gear-inc]");
    if (inc) {
      const id = inc.dataset.gearInc;
      const item = _gearState.itemsById.get(id);
      const maxQty = item ? Math.min(20, Number(item.available_stock || 0)) : 20;
      const next = Math.min(maxQty, (_gearState.cart.get(id) || 0) + 1);
      _gearState.cart.set(id, next);
      _renderGearGrid();
      return;
    }
    const dec = e.target.closest("[data-gear-dec]");
    if (dec) {
      const id = dec.dataset.gearDec;
      const next = (_gearState.cart.get(id) || 0) - 1;
      if (next <= 0) _gearState.cart.delete(id);
      else _gearState.cart.set(id, next);
      _renderGearGrid();
    }
  });
}

async function openGearRentalModal() {
  if (!_cartTotals().count) {
    toast("Add at least one gear item first.");
    return;
  }
  if (!window.SOS.authStore.get()) {
    toast("Please login first to rent gear.");
    openLoginModal({ onSuccess: openGearRentalModal });
    return;
  }

  const today = _todayLocalISO();
  const defaultEnd = _addDaysISO(today, 3);
  const selectedRows = Array.from(_gearState.cart.entries())
    .map(([id, qty]) => ({ item: _gearState.itemsById.get(id), qty }))
    .filter((x) => x.item && x.qty > 0);

  const { overlay, close } = _openModal(
    "gearRentalModal",
    `<div class="kicker">Reserve trekking gear</div>
     <h2>Your Gear Kit</h2>
     <div class="sos-box">
       ${selectedRows
         .map(
           ({ item, qty }) => `
           <div style="display:flex;justify-content:space-between;gap:8px;font-size:13px;padding:4px 0">
             <span><strong>${_esc(item.name)}</strong> × ${qty}</span>
             <span class="sos-muted">${_inr(Number(item.daily_rent) * qty)}/day · dep ${_inr(Number(item.deposit) * qty)}</span>
           </div>`
         )
         .join("")}
     </div>
     <form class="sos-form" id="sosGearForm">
       <div class="sos-row-2">
         <div>
           <label class="sos-label">Pickup date</label>
           <input class="sos-input" type="date" name="start_date" min="${today}" value="${today}" required>
         </div>
         <div>
           <label class="sos-label">Return date</label>
           <input class="sos-input" type="date" name="end_date" min="${today}" value="${defaultEnd}" required>
         </div>
       </div>
       <div>
         <label class="sos-label">Link to trek booking (optional)</label>
         <select class="sos-input" name="booking_id" id="sosGearBookingSel">
           <option value="">Standalone rental (no trek linked)</option>
         </select>
       </div>
       <div>
         <label class="sos-label">Pickup hub / notes (optional)</label>
         <input class="sos-input" name="pickup_notes" placeholder="e.g. Pickup at Manali base camp, shoe size UK 9">
       </div>
       <div class="sos-summary" id="sosGearEstimate"></div>
       <div class="sos-err" id="sosGearErr"></div>
       <button type="submit" class="btn" id="sosGearSubmitBtn">Reserve Gear</button>
     </form>`
  );

  const form = overlay.querySelector("#sosGearForm");
  const estEl = overlay.querySelector("#sosGearEstimate");
  const errEl = overlay.querySelector("#sosGearErr");
  const bookingSel = overlay.querySelector("#sosGearBookingSel");

  // Populate linkable bookings quietly
  window.SOS.Bookings.mine()
    .then((rows) => {
      const active = (rows || []).filter((b) => String(b.status || "").toLowerCase() !== "cancelled");
      for (const b of active) {
        const opt = document.createElement("option");
        opt.value = b.id;
        opt.textContent = `${b.booking_code}${b.trip_title ? ` — ${b.trip_title}` : ""}`;
        bookingSel.appendChild(opt);
      }
    })
    .catch(() => {});

  function updateEstimate() {
    const startVal = form.start_date.value;
    const endVal = form.end_date.value;
    if (!startVal || !endVal || endVal < startVal) {
      estEl.textContent = "Return date must be on or after pickup date.";
      return;
    }
    const [sy, sm, sd] = startVal.split("-").map(Number);
    const [ey, em, ed] = endVal.split("-").map(Number);
    const ms = Date.UTC(ey, em - 1, ed) - Date.UTC(sy, sm - 1, sd);
    const days = Math.max(1, Math.round(ms / 86400000) + 1);
    const { estRent, deposit } = _cartTotals(days);
    estEl.innerHTML = `
      <strong>Estimated rent: ${_inr(estRent)}</strong> (${days} day${days === 1 ? "" : "s"}) +
      <strong>Refundable deposit: ${_inr(deposit)}</strong>
      <div class="sos-muted" style="font-size:11px;margin-top:2px">Exact rental total is calculated by the server on submit.</div>`;
  }

  form.start_date.addEventListener("change", () => {
    if (form.end_date.value < form.start_date.value) form.end_date.value = form.start_date.value;
    form.end_date.min = form.start_date.value;
    updateEstimate();
  });
  form.end_date.addEventListener("change", updateEstimate);
  updateEstimate();

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    errEl.textContent = "";
    if (form.end_date.value < form.start_date.value) {
      errEl.textContent = "Return date must be on or after pickup date.";
      return;
    }

    const payload = {
      items: selectedRows.map(({ item, qty }) => ({ gear_item_id: item.id, quantity: qty })),
      start_date: form.start_date.value,
      end_date: form.end_date.value,
    };
    if (form.booking_id.value) payload.booking_id = form.booking_id.value;
    const notes = form.pickup_notes.value.trim();
    if (notes) payload.pickup_notes = notes;

    const btn = overlay.querySelector("#sosGearSubmitBtn");
    btn.disabled = true;
    try {
      const rental = await window.SOS.Gear.rent(payload);
      _gearState.cart.clear();
      close();
      toast(`Gear reserved: ${rental.rental_code}`);
      loadGearCatalog();
      openMyBookings("gear");
    } catch (err) {
      errEl.textContent = err.message;
    } finally {
      btn.disabled = false;
    }
  });
}
window.openGearRentalModal = openGearRentalModal;

/* ---------- 6. MY BOOKINGS & GEAR RENTALS MODAL ---------- */
async function openMyBookings(initialTab = "bookings") {
  if (!window.SOS.authStore.get()) {
    openLoginModal({ onSuccess: () => openMyBookings(initialTab) });
    return;
  }

  let activeTab = initialTab;
  const { overlay, close } = _openModal(
    "myBookingsModal",
    `<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;padding-right:28px">
       <div>
         <div class="kicker">Dashboard</div>
         <h2>My Bookings</h2>
       </div>
       <button type="button" class="sos-btn-ghost" id="sosRefreshDash">Refresh</button>
     </div>
     <div class="sos-tabs">
       <button type="button" class="sos-tab" data-dash-tab="bookings">Treks</button>
       <button type="button" class="sos-tab" data-dash-tab="gear">Gear Rentals</button>
     </div>
     <div id="sosDashBody" style="margin-top:8px"><p class="sos-muted">Loading…</p></div>`
  );
  const bodyEl = overlay.querySelector("#sosDashBody");

  function syncTabs() {
    overlay.querySelectorAll("[data-dash-tab]").forEach((t) => {
      t.classList.toggle("active", t.dataset.dashTab === activeTab);
    });
  }

  async function loadBookingsTab() {
    bodyEl.innerHTML = `<p class="sos-muted">Loading trek bookings…</p>`;
    try {
      const items = await window.SOS.Bookings.mine();
      if (!items || !items.length) {
        bodyEl.innerHTML = `<p class="sos-muted">You don't have any trek bookings yet.</p>`;
        return;
      }

      bodyEl.innerHTML = items
        .map((b) => {
          const st = String(b.status || "pending").toLowerCase();
          const paySt = String(b.latest_payment_status || "").toLowerCase();
          const underVerification = paySt === "processing";
          const balance = Number(b.balance_due || 0);
          const paid = Number(b.advance_paid || 0);
          const isCancelled = st === "cancelled";
          const canPay = !isCancelled && balance > 0 && !underVerification;
          const canCancel = st === "pending" || st === "confirmed";
          const names = Array.isArray(b.travellers)
            ? b.travellers.map((t) => t.full_name).filter(Boolean).join(", ")
            : "";

          const moneyLine = isCancelled
            ? `Total: <b>${_inr(b.total_amount)}</b> · Paid: ${_inr(paid)}${paid > 0 ? ` <span class="sos-muted">(refund status pending)</span>` : ""}`
            : `Total: <b>${_inr(b.total_amount)}</b> · Paid: ${_inr(paid)} · Balance: <b>${_inr(balance)}</b>`;

          return `
            <div class="sos-box">
              <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;flex-wrap:wrap">
                <div>
                  <strong>${_esc(b.booking_code)}</strong>
                  ${b.trip_title ? `<div style="font-size:13px;font-weight:600;margin-top:2px">${_esc(b.trip_title)}</div>` : ""}
                </div>
                <div style="display:flex;gap:6px;flex-wrap:wrap">
                  <span class="sos-badge ${_esc(st)}">${_esc(st)}</span>
                  ${underVerification && !isCancelled ? `<span class="sos-badge processing">Payment under verification</span>` : ""}
                </div>
              </div>
              <div class="sos-muted" style="margin-top:6px">
                ${b.start_date ? `${_esc(_fmtDate(b.start_date))}${b.end_date ? ` – ${_esc(_fmtDate(b.end_date))}` : ""} · ` : ""}
                ${_esc(b.travellers_count)} traveller${b.travellers_count === 1 ? "" : "s"}${names ? `: ${_esc(names)}` : ""}
              </div>
              <div style="font-size:13px;margin-top:6px">${moneyLine}</div>
              ${underVerification && !isCancelled
                ? `<div class="sos-muted" style="font-size:12px;margin-top:4px">
                     UTR ${_esc(b.latest_payment_utr || "")} submitted${b.latest_payment_amount ? ` (${_inr(b.latest_payment_amount)})` : ""} — we'll verify and confirm shortly.
                   </div>`
                : ""}
              <div class="sos-muted" style="font-size:12px;margin-top:4px">Created ${_esc(_fmtDate(b.created_at))}</div>
              <div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap">
                ${canPay ? `<button type="button" class="btn" style="padding:7px 14px;font-size:13px" data-pay="${_esc(b.id)}">Pay ${_inr(balance)}</button>` : ""}
                ${canCancel ? `<button type="button" class="sos-btn-danger" style="font-size:13px" data-cancel="${_esc(b.id)}">Cancel</button>` : ""}
              </div>
            </div>`;
        })
        .join("");

      bodyEl.querySelectorAll("[data-pay]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const booking = items.find((x) => String(x.id) === btn.dataset.pay);
          if (booking) {
            close();
            openPaymentQR(booking, { advanceAmount: Number(booking.advance_amount || 0) });
          }
        });
      });

      bodyEl.querySelectorAll("[data-cancel]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const booking = items.find((x) => String(x.id) === btn.dataset.cancel);
          if (!booking) return;
          const reason = window.prompt(`Cancel ${booking.booking_code}? Optional reason:`);
          if (reason === null) return;
          btn.disabled = true;
          try {
            await window.SOS.Bookings.cancel(booking.id, reason.trim());
            toast(`Cancelled ${booking.booking_code}`);
            loadBookingsTab();
          } catch (err) {
            toast("Cancel failed: " + err.message);
            btn.disabled = false;
          }
        });
      });
    } catch (err) {
      bodyEl.innerHTML = `<p class="sos-err">Could not load bookings: ${_esc(err.message)}</p>`;
    }
  }

  async function loadGearTab() {
    bodyEl.innerHTML = `<p class="sos-muted">Loading gear rentals…</p>`;
    try {
      const rentals = await window.SOS.Gear.myRentals();
      if (!rentals || !rentals.length) {
        bodyEl.innerHTML = `<p class="sos-muted">You don't have any gear rentals yet.</p>`;
        return;
      }

      const needsLookup = rentals.some(
        (r) => Array.isArray(r.items) && r.items.some((line) => !line.gear_name)
      );
      if (needsLookup && !_gearState.itemsById.size) {
        try {
          const catalog = await window.SOS.Gear.list();
          (catalog || []).forEach((g) => _gearState.itemsById.set(String(g.id), g));
        } catch {
          // non-fatal
        }
      }

      bodyEl.innerHTML = rentals
        .map((r) => {
          const st = String(r.status || "reserved").toLowerCase();
          const canCancel = st === "reserved";
          const itemLabels = Array.isArray(r.items)
            ? r.items
                .map((line) => {
                  const g = _gearState.itemsById.get(String(line.gear_item_id));
                  const name = line.gear_name || (g ? g.name : "Gear item");
                  return `${_esc(name)} × ${line.quantity}`;
                })
                .join(", ")
            : "";

          return `
            <div class="sos-box">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
                <strong>${_esc(r.rental_code)}</strong>
                <span class="sos-badge ${_esc(st)}">${_esc(st.replace(/_/g, " "))}</span>
              </div>
              <div class="sos-muted" style="margin-top:6px">
                ${_esc(_fmtDate(r.start_date))} – ${_esc(_fmtDate(r.end_date))}
                ${itemLabels ? ` · ${itemLabels}` : ""}
              </div>
              <div style="font-size:13px;margin-top:6px">
                Rent: <b>${_inr(r.total_rent)}</b> · Deposit: <b>${_inr(r.total_deposit)}</b>
                ${Number(r.damage_charges || 0) > 0 ? ` · Damage: <b>${_inr(r.damage_charges)}</b>` : ""}
              </div>
              ${r.pickup_notes ? `<div class="sos-muted" style="font-size:12px;margin-top:4px">Notes: ${_esc(r.pickup_notes)}</div>` : ""}
              ${canCancel ? `
                <div style="margin-top:10px">
                  <button type="button" class="sos-btn-danger" style="font-size:13px" data-cancel-rental="${_esc(r.id)}">Cancel Rental</button>
                </div>` : ""}
            </div>`;
        })
        .join("");

      bodyEl.querySelectorAll("[data-cancel-rental]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const rental = rentals.find((x) => String(x.id) === btn.dataset.cancelRental);
          if (!rental || !window.confirm(`Cancel gear rental ${rental.rental_code}?`)) return;
          btn.disabled = true;
          try {
            await window.SOS.Gear.cancelRental(rental.id);
            toast(`Cancelled ${rental.rental_code}`);
            loadGearCatalog();
            loadGearTab();
          } catch (err) {
            toast("Cancel failed: " + err.message);
            btn.disabled = false;
          }
        });
      });
    } catch (err) {
      bodyEl.innerHTML = `<p class="sos-err">Could not load rentals: ${_esc(err.message)}</p>`;
    }
  }

  function loadCurrent() {
    syncTabs();
    if (activeTab === "gear") loadGearTab();
    else loadBookingsTab();
  }

  overlay.querySelectorAll("[data-dash-tab]").forEach((t) => {
    t.addEventListener("click", () => {
      activeTab = t.dataset.dashTab;
      loadCurrent();
    });
  });
  overlay.querySelector("#sosRefreshDash").addEventListener("click", loadCurrent);
  loadCurrent();
}
window.openMyBookings = openMyBookings;

/* ---------- INIT LIVE GEAR GRID ---------- */
document.addEventListener("DOMContentLoaded", () => {
  _wireGearGridEvents();
  loadGearCatalog();
});