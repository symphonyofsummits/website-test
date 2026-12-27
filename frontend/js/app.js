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

// Nav scroll state
const nav = document.getElementById("nav");
if (nav) {
  window.addEventListener("scroll", () => nav.classList.toggle("scrolled", window.scrollY > 40));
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
  if (ta && subject) {
    ta.placeholder = `Regarding ${subject} — tell us your dates, group size and requirements`;
  }
  modal.dataset.subject = subject || "";
}
function closeQuote() {
  const modal = document.getElementById("modal");
  if (modal) modal.classList.remove("open");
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
    source: "quote_modal",
  };

  const modal = document.getElementById("modal");
  if (modal && modal.dataset.subject) {
    payload.message = `[${modal.dataset.subject}] ${payload.message}`.trim();
  }

  if (submitBtn) submitBtn.disabled = true;
  try {
    await window.SOS.Leads.create(payload);
    form.reset();
    closeQuote();
    toast("Thank you! We'll get back to you on WhatsApp shortly.");
  } catch (err) {
    toast("Sorry — " + err.message);
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}
window.submitQuote = submitQuote;

/* ---------- LOCATION BUTTON ---------- */
const locBtn = document.getElementById("locationBtn");
if (locBtn) {
  locBtn.onclick = () => {
    if (navigator.geolocation) {
      navigator.geolocation.getCurrentPosition(
        () => toast("Location enabled — we'll personalize recommendations."),
        () => toast("Location permission not granted.")
      );
    } else {
      toast("Location is not supported in this browser.");
    }
  };
}

/* ---------- MODAL BACKDROP CLICK ---------- */
const modal = document.getElementById("modal");
if (modal) {
  modal.addEventListener("click", (e) => {
    if (e.target.id === "modal") closeQuote();
  });
}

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

/* ---------- CATEGORY CHIPS FILTER ---------- */
function wireChips() {
  const chips = document.querySelectorAll(".chip");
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
}

/* ---------- NAV ACCOUNT CONTROLS ---------- */
function renderNavAuthControls() {
  const links = document.querySelector("#nav .links") || document.getElementById("nav");
  if (!links) return;

  let slot = document.getElementById("sosNavAuth");
  if (!slot) {
    slot = document.createElement("span");
    slot.id = "sosNavAuth";
    slot.style.cssText = "display:inline-flex;align-items:center;gap:12px;margin-left:8px";
    links.appendChild(slot);
  }

  const loggedIn = Boolean(window.SOS.authStore.get());
  if (loggedIn) {
    const user = window.SOS.authStore.getUser();
    const label = user && user.full_name ? user.full_name.split(" ")[0] : "My Bookings";
    slot.innerHTML = `
      <a href="#my-bookings" id="sosMyBookingsLink">${sosEscape(label)} · Bookings</a>
      <a href="#logout" id="sosLogoutLink" style="opacity:.75">Logout</a>`;
    slot.querySelector("#sosMyBookingsLink").onclick = (e) => {
      e.preventDefault();
      if (typeof window.openMyBookings === "function") window.openMyBookings();
    };
    slot.querySelector("#sosLogoutLink").onclick = (e) => {
      e.preventDefault();
      window.SOS.Auth.logout();
      toast("Logged out.");
    };
  } else {
    slot.innerHTML = `<a href="#login" id="sosLoginLink">Login</a>`;
    slot.querySelector("#sosLoginLink").onclick = (e) => {
      e.preventDefault();
      if (typeof window.openLoginModal === "function") window.openLoginModal();
    };
  }
}

async function hydrateCurrentUser() {
  if (!window.SOS.authStore.get()) return;
  try {
    const me = await window.SOS.Auth.me();
    window.SOS.authStore.setUser(me);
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
  loadInstagram();
  wireNewsletter();
});
