/* =========================================================
   Symphony of Summits — site interactions
   ========================================================= */

function sosEscape(value) {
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
window.sosEscape = sosEscape;

function safeUrl(url, fallback = "#") {
  if (!url) return fallback;
  try {
    const parsed = new URL(url, window.location.origin);
    return ["http:", "https:", "data:"].includes(parsed.protocol) ? parsed.href : fallback;
  } catch {
    return fallback;
  }
}

// Nav scroll state (sync immediately in case page loads scrolled)
const nav = document.getElementById("nav");
if (nav) {
  const syncNavScroll = () => nav.classList.toggle("scrolled", window.scrollY > 40);
  syncNavScroll();
  window.addEventListener("scroll", syncNavScroll, { passive: true });
}

/* ---------- TOAST ---------- */
let toastTimer = null;
function toast(msg) {
  const t = document.getElementById("toast");
  if (!t) return alert(msg);
  t.textContent = msg;
  t.classList.add("show");
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), 3500);
}
window.toast = toast;

/* ---------- QUOTE MODAL ---------- */
function openQuote(subject) {
  const modal = document.getElementById("modal");
  if (!modal) return;
  modal.classList.add("open");
  const ta = modal.querySelector("textarea");
  if (ta) {
    ta.placeholder = subject
      ? `Regarding ${subject} — tell us your dates, group size and requirements`
      : "Your requirements";
  }
  if (subject) modal.dataset.subject = subject;
  else delete modal.dataset.subject;
}
function closeQuote() {
  const modal = document.getElementById("modal");
  if (!modal) return;
  modal.classList.remove("open");
  delete modal.dataset.subject;
}
window.openQuote = openQuote;
window.closeQuote = closeQuote;

/* ---------- QUOTE FORM SUBMIT ---------- */
async function submitQuote(e) {
  e.preventDefault();
  const form = e.target;
  const submitBtn = form.querySelector('button[type="submit"], button:not([type])');
  const inputs = form.querySelectorAll("input, select, textarea");

  const getField = (name, fallbackIdx) => {
    const el = form.querySelector(`[name="${name}"]`) || inputs[fallbackIdx];
    return el ? el.value.trim() : "";
  };

  const modal = document.getElementById("modal");
  const isFromModal = Boolean(modal && modal.classList.contains("open") && modal.contains(form));
  const travellersRaw = getField("travellers_count", 5);
  const ta = form.querySelector("textarea");
  const messageRaw = ta ? ta.value.trim() : "";

  const payload = {
    full_name: getField("full_name", 0),
    email: getField("email", 1),
    phone: getField("phone", 2),
    city: getField("city", 3) || null,
    preferred_date:
      (form.querySelector('[name="preferred_date"]') || (inputs[4] && inputs[4].type === "date" ? inputs[4] : null))
        ?.value || null,
    travellers_count: travellersRaw ? parseInt(travellersRaw, 10) || null : null,
    message: messageRaw,
    source: isFromModal ? "quote_modal" : "website_form",
  };

  if (isFromModal && modal.dataset.subject) {
    payload.message = `[${modal.dataset.subject}] ${payload.message}`.trim();
  }

  if (submitBtn) submitBtn.disabled = true;
  try {
    await window.SOS.Leads.create(payload);
    form.reset();
    if (isFromModal) closeQuote();
    toast("Thank you! We'll get back to you on WhatsApp shortly.");
  } catch (err) {
    toast("Sorry — " + err.message);
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}
window.submitQuote = submitQuote;

/* ---------- AUTO LOCATION PROMPT ---------- */
function saveAndExposeLocation(pos) {
  const coords = {
    lat: Number(pos.coords.latitude.toFixed(5)),
    lng: Number(pos.coords.longitude.toFixed(5)),
    accuracy_m: Math.round(pos.coords.accuracy),
    updated_at: new Date().toISOString(),
  };
  window.SOS_LOCATION = coords;
  try {
    localStorage.setItem("sos_location", JSON.stringify(coords));
  } catch {
    // ignore storage errors (e.g. restricted private mode)
  }
  window.dispatchEvent(new CustomEvent("sos:location-updated", { detail: coords }));
}

async function requestLocationOnLoad() {
  if (!navigator.geolocation) return;

  let state = "prompt";
  if (navigator.permissions && typeof navigator.permissions.query === "function") {
    try {
      const status = await navigator.permissions.query({ name: "geolocation" });
      state = status.state; // "granted" | "prompt" | "denied"
    } catch {
      // fall through and call getCurrentPosition directly
    }
  }

  // Already blocked — browsers won't show the prompt again automatically
  if (state === "denied") return;

  navigator.geolocation.getCurrentPosition(
    (pos) => {
      saveAndExposeLocation(pos);
      if (state === "prompt") {
        toast("Location enabled — we'll personalize recommendations.");
      }
    },
    () => {
      // Silently ignore dismiss/deny so reloads aren't noisy
    },
    { enableHighAccuracy: false, timeout: 10000, maximumAge: 600000 }
  );
}

/* ---------- MODAL BACKDROP & ESC ---------- */
const modal = document.getElementById("modal");
if (modal) {
  modal.addEventListener("click", (e) => {
    if (e.target.id === "modal") closeQuote();
  });
}
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    const qModal = document.getElementById("modal");
    if (qModal && qModal.classList.contains("open")) closeQuote();
  }
});

/* ---------- TRIP CARDS & EVENT DELEGATION ---------- */
const DEFAULT_TRIP_IMG =
  "https://images.unsplash.com/photo-1551632811-561732d1e306?auto=format&fit=crop&w=1000&q=85";

function tripCardHTML(t) {
  const diff = (t.difficulty || "").toUpperCase();
  const img = safeUrl(t.cover_image, DEFAULT_TRIP_IMG);
  const slug = sosEscape(t.slug);
  const title = sosEscape(t.title);
  const region = sosEscape(t.region || t.country || "");
  const subtitle = sosEscape(t.subtitle || "");
  const price = Number(t.base_price || 0).toLocaleString("en-IN");

  return `
    <article class="card" data-slug="${slug}" data-title="${title}">
      <div class="trip-img" style="background-image:url('${sosEscape(img)}')">
        ${diff ? `<span class="badge">${sosEscape(diff)}</span>` : ""}
      </div>
      <div class="card-body">
        <h3>${title}</h3>
        <div class="meta">
          ${region ? `<span>${region}</span>` : ""}
          <span>${sosEscape(t.duration_days)} Days</span>
          ${t.max_altitude_m ? `<span>${Number(t.max_altitude_m).toLocaleString("en-IN")}m</span>` : ""}
        </div>
        <p>${subtitle}</p>
        <div class="price" style="gap:8px;flex-wrap:wrap">
          <div>
            <strong>From ₹${price}</strong>
            <small>per person</small>
          </div>
          <div style="display:flex;gap:8px;align-items:center">
            <button type="button" class="btn" style="padding:8px 14px;font-size:13px"
                    data-action="book" data-slug="${slug}" data-title="${title}">Book</button>
            <button type="button" class="arrow" title="Request quote"
                    data-action="quote" data-title="${title}">→</button>
          </div>
        </div>
      </div>
    </article>`;
}

function wireTripGridActions() {
  const grid = document.getElementById("tripsGrid");
  if (!grid || grid.dataset.actionsWired === "1") return;
  grid.dataset.actionsWired = "1";

  grid.addEventListener("click", (e) => {
    const bookBtn = e.target.closest('[data-action="book"]');
    if (bookBtn) {
      if (typeof window.openTripBatches === "function") {
        window.openTripBatches(bookBtn.dataset.slug, bookBtn.dataset.title);
      } else {
        toast("Booking module failed to load.");
      }
      return;
    }
    const quoteBtn = e.target.closest('[data-action="quote"]');
    if (quoteBtn) {
      openQuote(quoteBtn.dataset.title);
    }
  });
}

/* ---------- LOAD TRIPS FROM API ---------- */
async function loadFeaturedTrips() {
  const grid = document.getElementById("tripsGrid");
  if (!grid) return;
  try {
    const trips = await window.SOS.Trips.list({ featured: true, per_page: 6 });
    if (!trips || !trips.length) return; // keep static fallback
    grid.innerHTML = trips.map(tripCardHTML).join("");
  } catch (err) {
    console.warn("Falling back to static trip cards:", err.message);
  }
}

/* ---------- TRIP CATEGORY CHIPS FILTER (scoped to #trips) ---------- */
function wireChips() {
  const chips = document.querySelectorAll("#trips .chip");
  const grid = document.getElementById("tripsGrid");
  if (!grid) return;

  chips.forEach((c) => {
    c.addEventListener("click", async () => {
      chips.forEach((x) => x.classList.remove("active"));
      c.classList.add("active");
      try {
        const params = {};
        if (c.dataset.category) params.category = c.dataset.category;
        if (c.dataset.difficulty) params.difficulty = c.dataset.difficulty;
        if (c.dataset.scope) params.scope = c.dataset.scope;
        const trips = await window.SOS.Trips.list(params);
        if (!trips || !trips.length) {
          grid.innerHTML = `<p style="grid-column:1/-1;text-align:center;color:var(--muted)">No trips found for this filter.</p>`;
        } else {
          grid.innerHTML = trips.map(tripCardHTML).join("");
        }
      } catch (err) {
        toast("Could not load trips: " + err.message);
      }
    });
  });

  // Visual toggle only for Packages chips so they do not overwrite #tripsGrid
  const pkgChips = document.querySelectorAll("#packages .chip");
  pkgChips.forEach((c) => {
    c.addEventListener("click", () => {
      pkgChips.forEach((x) => x.classList.remove("active"));
      c.classList.add("active");
    });
  });
}

/* ---------- QUICK SEARCH BAR ---------- */
function wireSearchBar() {
  const bar = document.querySelector(".searchbar");
  const grid = document.getElementById("tripsGrid");
  if (!bar || !grid) return;
  const btn = bar.querySelector("button");
  const selects = bar.querySelectorAll("select");
  if (!btn || selects.length < 3) return;

  btn.removeAttribute("onclick");
  btn.addEventListener("click", async () => {
    const regionVal = selects[0].value.trim();
    const typeVal = selects[1].value.trim().toLowerCase();
    const diffVal = selects[2].value.trim().toLowerCase();

    const params = {};
    if (regionVal && regionVal.toLowerCase() !== "himalayas") {
      params.region = regionVal;
    }
    const categoryMap = {
      trek: "trek",
      expedition: "expedition",
      pilgrimage: "pilgrimage",
      package: "package",
    };
    if (categoryMap[typeVal]) params.category = categoryMap[typeVal];
    if (diffVal && diffVal !== "all levels") params.difficulty = diffVal;

    const tripsSection = document.getElementById("trips");
    if (tripsSection) tripsSection.scrollIntoView({ behavior: "smooth" });

    document.querySelectorAll("#trips .chip").forEach((x) => x.classList.remove("active"));
    try {
      const trips = await window.SOS.Trips.list(params);
      if (!trips || !trips.length) {
        grid.innerHTML = `<p style="grid-column:1/-1;text-align:center;color:var(--muted)">No trips matched those search filters.</p>`;
      } else {
        grid.innerHTML = trips.map(tripCardHTML).join("");
      }
    } catch (err) {
      toast("Could not search trips: " + err.message);
    }
  });
}

/* ---------- STORIES CTA ---------- */
function wireStoriesLink() {
  const btn = document.querySelector("#stories .social button");
  if (!btn) return;
  btn.addEventListener("click", () => {
    window.location.href = "pages/blog.html";
  });
}

/* ---------- NAV ACCOUNT CONTROLS (top-right inside .nav-actions) ---------- */
let _navAuthGlobalWired = false;

function ensureNavAuthStyles() {
  if (document.getElementById("sosNavAuthStyles")) return;
  const style = document.createElement("style");
  style.id = "sosNavAuthStyles";
  style.textContent = `
    #sosNavAuth {
      position: relative;
      display: inline-flex;
      align-items: center;
      flex-shrink: 0;
    }
    #nav .sos-nav-auth-btn {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 9px 15px;
      border-radius: 999px;
      border: 1px solid rgba(255, 255, 255, 0.28);
      background: rgba(255, 255, 255, 0.1);
      color: #f8fafc;
      font: inherit;
      font-size: 13.5px;
      font-weight: 600;
      line-height: 1;
      white-space: nowrap;
      cursor: pointer;
      backdrop-filter: blur(6px);
      -webkit-backdrop-filter: blur(6px);
      transition: background 0.16s ease, border-color 0.16s ease, color 0.16s ease;
    }
    #nav .sos-nav-auth-btn:hover {
      background: rgba(255, 255, 255, 0.18);
      border-color: rgba(244, 123, 32, 0.8);
    }
    #nav .sos-nav-auth-btn:focus-visible {
      outline: 2px solid #f47b20;
      outline-offset: 2px;
    }
    #nav.scrolled .sos-nav-auth-btn {
      background: #f8fafc;
      border-color: #cbd5e1;
      color: #0f172a;
      backdrop-filter: none;
      -webkit-backdrop-filter: none;
    }
    #nav.scrolled .sos-nav-auth-btn:hover {
      background: #fff3e8;
      border-color: #f47b20;
      color: #c2410c;
    }
    #sosNavAuth .sos-auth-menu {
      position: absolute;
      top: calc(100% + 10px);
      right: 0;
      min-width: 215px;
      padding: 6px;
      border-radius: 14px;
      background: #ffffff;
      color: #0f172a;
      border: 1px solid rgba(15, 23, 42, 0.1);
      box-shadow: 0 18px 40px rgba(2, 6, 23, 0.24);
      z-index: 200;
      display: grid;
      gap: 2px;
      text-align: left;
    }
    #sosNavAuth .sos-auth-menu[hidden] { display: none; }
    #sosNavAuth .sos-auth-menu-head {
      padding: 9px 11px 8px;
      margin-bottom: 4px;
      border-bottom: 1px solid #f1f5f9;
    }
    #sosNavAuth .sos-auth-menu-head strong {
      display: block;
      font-size: 13.5px;
      font-weight: 700;
      color: #0f172a;
      line-height: 1.3;
    }
    #sosNavAuth .sos-auth-menu-head small {
      display: block;
      font-size: 12px;
      color: #64748b;
      margin-top: 2px;
      word-break: break-word;
    }
    #sosNavAuth .sos-auth-menu-item {
      width: 100%;
      padding: 9px 11px;
      border: none;
      border-radius: 9px;
      background: transparent;
      color: #1e293b;
      font: inherit;
      font-size: 13.5px;
      font-weight: 600;
      text-align: left;
      cursor: pointer;
      transition: background 0.14s ease, color 0.14s ease;
    }
    #sosNavAuth .sos-auth-menu-item:hover {
      background: #fff3e8;
      color: #c2410c;
    }
    #sosNavAuth .sos-auth-menu-item.danger {
      color: #b91c1c;
      margin-top: 2px;
      border-top: 1px solid #f1f5f9;
      border-radius: 0 0 9px 9px;
      padding-top: 10px;
    }
    #sosNavAuth .sos-auth-menu-item.danger:hover {
      background: #fef2f2;
      color: #991b1b;
    }
    @media (max-width: 640px) {
      #nav .sos-nav-auth-btn {
        padding: 7px 11px;
        font-size: 12.5px;
      }
    }
  `;
  document.head.appendChild(style);
}

function closeNavAuthMenu() {
  const menu = document.getElementById("sosAuthMenu");
  const trigger = document.getElementById("sosAccountMenuBtn");
  if (menu) menu.hidden = true;
  if (trigger) trigger.setAttribute("aria-expanded", "false");
}

function wireNavAuthGlobalListeners() {
  if (_navAuthGlobalWired) return;
  _navAuthGlobalWired = true;
  document.addEventListener("click", (e) => {
    const slot = document.getElementById("sosNavAuth");
    if (slot && !slot.contains(e.target)) closeNavAuthMenu();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeNavAuthMenu();
  });
}

function renderNavAuthControls() {
  ensureNavAuthStyles();
  wireNavAuthGlobalListeners();

  let slot = document.getElementById("sosNavAuth");
  if (!slot) {
    const actions = document.querySelector("#nav .nav-actions") || document.getElementById("nav");
    if (!actions) return;
    slot = document.createElement("span");
    slot.id = "sosNavAuth";
    const ctaBtn = actions.querySelector(".btn");
    if (ctaBtn && actions.contains(ctaBtn)) actions.insertBefore(slot, ctaBtn);
    else actions.appendChild(slot);
  }

  const userIcon = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>`;
  const chevronIcon = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>`;

  const loggedIn = Boolean(window.SOS && window.SOS.authStore && window.SOS.authStore.get());
  if (loggedIn) {
    const user = window.SOS.authStore.getUser();
    const fullName = user && user.full_name ? String(user.full_name).trim() : "";
    const firstName = fullName ? fullName.split(/\s+/)[0] : "Account";
    const email = user && user.email ? String(user.email).trim() : "";

    slot.innerHTML = `
      <button type="button" class="sos-nav-auth-btn" id="sosAccountMenuBtn" aria-haspopup="menu" aria-expanded="false">
        ${userIcon}
        <span>${sosEscape(firstName)}</span>
        ${chevronIcon}
      </button>
      <div class="sos-auth-menu" id="sosAuthMenu" role="menu" hidden>
        ${(fullName || email) ? `
          <div class="sos-auth-menu-head">
            ${fullName ? `<strong>${sosEscape(fullName)}</strong>` : ""}
            ${email ? `<small>${sosEscape(email)}</small>` : ""}
          </div>` : ""}
        <button type="button" class="sos-auth-menu-item" role="menuitem" id="sosMenuBookings">My Trek Bookings</button>
        <button type="button" class="sos-auth-menu-item" role="menuitem" id="sosMenuGear">Gear Rentals</button>
        <button type="button" class="sos-auth-menu-item danger" role="menuitem" id="sosMenuLogout">Logout</button>
      </div>`;

    const menuBtn = slot.querySelector("#sosAccountMenuBtn");
    const menu = slot.querySelector("#sosAuthMenu");

    menuBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = menu.hidden;
      menu.hidden = !willOpen;
      menuBtn.setAttribute("aria-expanded", willOpen ? "true" : "false");
    });
    slot.querySelector("#sosMenuBookings").addEventListener("click", () => {
      closeNavAuthMenu();
      if (typeof window.openMyBookings === "function") window.openMyBookings("bookings");
    });
    slot.querySelector("#sosMenuGear").addEventListener("click", () => {
      closeNavAuthMenu();
      if (typeof window.openMyBookings === "function") window.openMyBookings("gear");
    });
    slot.querySelector("#sosMenuLogout").addEventListener("click", () => {
      closeNavAuthMenu();
      window.SOS.Auth.logout();
      toast("Logged out.");
    });
  } else {
    slot.innerHTML = `
      <button type="button" class="sos-nav-auth-btn" id="sosLoginBtn">
        ${userIcon}
        <span>Login</span>
      </button>`;
    slot.querySelector("#sosLoginBtn").addEventListener("click", () => {
      if (typeof window.openLoginModal === "function") window.openLoginModal({ mode: "login" });
    });
  }
}

async function hydrateCurrentUser() {
  if (!window.SOS || !window.SOS.authStore || !window.SOS.authStore.get()) return;
  try {
    const me = await window.SOS.Auth.me();
    window.SOS.authStore.setUser(me);
    renderNavAuthControls();
  } catch {
    // 401 is already cleared by api.js
  }
}

/* ---------- INSTAGRAM FEED ---------- */
async function loadInstagram() {
  const rail = document.getElementById("igRail");
  if (!rail) return;
  try {
    const posts = await window.SOS.Instagram.feed(4);
    if (!posts || !posts.length) {
      rail.style.display = "none";
      return;
    }
    const container = rail.querySelector(".ig-posts");
    if (!container) return;
    container.innerHTML = posts
      .map((p) => {
        const href = sosEscape(safeUrl(p.permalink, "#"));
        const src = sosEscape(safeUrl(p.thumbnail_url || p.media_url, ""));
        return src
          ? `<a href="${href}" target="_blank" rel="noopener noreferrer">
              <img class="ig-thumb" src="${src}" alt="instagram">
            </a>`
          : "";
      })
      .join("");
  } catch {
    rail.style.display = "none";
  }
}

/* ---------- NEWSLETTER FORM (footer) ---------- */
function wireNewsletter() {
  const form = document.getElementById("newsletterForm");
  if (!form) return;
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = form.querySelector("input");
    const btn = form.querySelector("button");
    const email = input ? input.value.trim() : "";
    if (!email) return;
    if (btn) btn.disabled = true;
    try {
      await window.SOS.Leads.subscribeNewsletter(email);
      form.reset();
      toast("Subscribed. Watch your inbox for trail stories.");
    } catch (err) {
      toast("Subscription failed — " + err.message);
    } finally {
      if (btn) btn.disabled = false;
    }
  });
}

/* ---------- IG RAIL CLOSE ---------- */
document.addEventListener("click", (e) => {
  if (e.target.classList && e.target.classList.contains("ig-close")) {
    const rail = document.getElementById("igRail");
    if (rail) rail.style.display = "none";
  }
});

/* ---------- INIT ---------- */
window.addEventListener("sos:auth-changed", renderNavAuthControls);

document.addEventListener("DOMContentLoaded", () => {
  wireTripGridActions();
  renderNavAuthControls();
  hydrateCurrentUser();
  loadFeaturedTrips();
  wireChips();
  wireSearchBar();
  wireStoriesLink();
  loadInstagram();
  wireNewsletter();
  requestLocationOnLoad();
});