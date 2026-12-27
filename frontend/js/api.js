/* =========================================================
   Symphony of Summits — API client (talks to FastAPI backend)
   ========================================================= */
const API_BASE = (window.SOS_CONFIG && window.SOS_CONFIG.apiBase) || "http://127.0.0.1:8000/api/v1";

function emitAuthChanged() {
  window.dispatchEvent(
    new CustomEvent("sos:auth-changed", {
      detail: { loggedIn: Boolean(authStore.get()), user: authStore.getUser() },
    })
  );
}

const authStore = {
  get: () => localStorage.getItem("sos_token"),
  set: (t) => {
    localStorage.setItem("sos_token", t);
    emitAuthChanged();
  },
  getUser: () => {
    try {
      const raw = localStorage.getItem("sos_user");
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  },
  setUser: (u) => {
    if (u) localStorage.setItem("sos_user", JSON.stringify(u));
    else localStorage.removeItem("sos_user");
    emitAuthChanged();
  },
  clear: () => {
    localStorage.removeItem("sos_token");
    localStorage.removeItem("sos_user");
    emitAuthChanged();
  },
};

function formatError(data, status) {
  if (data && Array.isArray(data.detail)) {
    return data.detail
      .map((item) => {
        const loc = Array.isArray(item.loc)
          ? item.loc.filter((p) => p !== "body").join(".")
          : "";
        return loc ? `${loc}: ${item.msg}` : item.msg;
      })
      .join(" | ");
  }
  if (data && typeof data.detail === "string") return data.detail;
  if (data && typeof data.message === "string") return data.message;
  return `Request failed (${status})`;
}

async function request(path, { method = "GET", body, auth = false } = {}) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (auth) {
    const t = authStore.get();
    if (t) headers["Authorization"] = `Bearer ${t}`;
  }

  const opts = { method, headers };
  if (body !== undefined) opts.body = JSON.stringify(body);

  const r = await fetch(`${API_BASE}${path}`, opts);
  const text = await r.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }

  if (!r.ok) {
    if (auth && r.status === 401 && authStore.get()) {
      authStore.clear();
    }
    const err = new Error(formatError(data, r.status));
    err.status = r.status;
    err.data = data;
    throw err;
  }
  return data;
}

/* ---------- Trips ---------- */
const Trips = {
  list: (params = {}) => {
    const qs = new URLSearchParams(params).toString();
    return request(`/trips${qs ? "?" + qs : ""}`);
  },
  detail: (slug) => request(`/trips/${encodeURIComponent(slug)}`),
  batches: (slug) => request(`/trips/${encodeURIComponent(slug)}/batches`),
  upcoming: (limit = 30) => request(`/trips/by/upcoming?limit=${encodeURIComponent(limit)}`),
};

/* ---------- Leads (quote form) ---------- */
const Leads = {
  create: (payload) => request("/leads", { method: "POST", body: payload }),
  subscribeNewsletter: (email) =>
    request(`/leads/newsletter?email=${encodeURIComponent(email)}`, { method: "POST" }),
};

/* ---------- Auth ---------- */
const Auth = {
  signup: (payload) => request("/auth/signup", { method: "POST", body: payload }),
  login: (payload) => request("/auth/login", { method: "POST", body: payload }),
  me: () => request("/auth/me", { auth: true }),
  logout: () => authStore.clear(),
};

/* ---------- Bookings ---------- */
const Bookings = {
  create: (payload) => request("/bookings", { method: "POST", body: payload, auth: true }),
  mine: () => request("/bookings", { auth: true }),
  detail: (id) => request(`/bookings/${encodeURIComponent(id)}`, { auth: true }),
  cancel: (id, reason = "") =>
    request(`/bookings/${encodeURIComponent(id)}/cancel?reason=${encodeURIComponent(reason)}`, {
      method: "POST",
      auth: true,
    }),
};

/* ---------- Payments ---------- */
const Payments = {
  initiate: (payload) => request("/payments/initiate", { method: "POST", body: payload, auth: true }),
  verify: (payload) => request("/payments/verify", { method: "POST", body: payload, auth: true }),
};

/* ---------- Gear Rentals ---------- */
const Gear = {
  list: (params = {}) => {
    const qs = new URLSearchParams(params).toString();
    return request(`/gear${qs ? "?" + qs : ""}`);
  },
  detail: (id) => request(`/gear/${encodeURIComponent(id)}`),
  rent: (payload) => request("/gear/rentals", { method: "POST", body: payload, auth: true }),
  myRentals: () => request("/gear/rentals/me", { auth: true }),
  cancelRental: (id, reason = "") =>
    request(
      `/gear/rentals/${encodeURIComponent(id)}/cancel${reason ? `?reason=${encodeURIComponent(reason)}` : ""}`,
      { method: "POST", auth: true }
    ),
};

/* ---------- Stories & Instagram ---------- */
const Stories = {
  list: (limit = 6) => request(`/stories?limit=${encodeURIComponent(limit)}`),
  detail: (slug) => request(`/stories/${encodeURIComponent(slug)}`),
};
const Instagram = {
  feed: (limit = 6) => request(`/instagram?limit=${encodeURIComponent(limit)}`),
};

/* ---------- expose ---------- */
window.SOS = { API_BASE, Trips, Leads, Auth, Bookings, Payments, Gear, Stories, Instagram, authStore };