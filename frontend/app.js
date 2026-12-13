// Uses relative /api/v2/... on Vercel (via vercel.json rewrite) and localhost:8000 in local dev.
const isLocalDev =
  window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1";
const API_BASE = isLocalDev ? "http://localhost:8000" : "";

const PAGE_LIMIT = 5;
let nextCursor = null;
let loadedPayouts = [];

const merchantSelect = document.getElementById("merchantSelect");
const statusFilter = document.getElementById("statusFilter");
const refreshBtn = document.getElementById("refreshBtn");
const loadMoreBtn = document.getElementById("loadMoreBtn");
const statusBanner = document.getElementById("statusBanner");
const payoutRows = document.getElementById("payoutRows");

function formatCents(cents, currency = "USD") {
  const sign = cents < 0 ? "-" : "";
  const abs = Math.abs(Math.trunc(cents));
  const dollars = Math.floor(abs / 100).toLocaleString("en-US");
  const rem = String(abs % 100).padStart(2, "0");
  return `${sign}$${dollars}.${rem} ${currency}`;
}

function showBanner(msg, isWarning = false) {
  statusBanner.textContent = msg;
  statusBanner.style.background = isWarning
    ? "rgba(245, 158, 11, 0.14)"
    : "rgba(239, 68, 68, 0.14)";
  statusBanner.style.borderColor = isWarning
    ? "rgba(245, 158, 11, 0.4)"
    : "rgba(239, 68, 68, 0.4)";
  statusBanner.style.color = isWarning ? "#fde68a" : "#fecaca";
  statusBanner.classList.remove("hidden");
}

function clearBanner() {
  statusBanner.classList.add("hidden");
}

async function fetchWithColdStartRetry(url, maxRetries = 3) {
  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    try {
      const res = await fetch(url, { cache: "no-store" });
      if ((res.status === 502 || res.status === 503 || res.status === 504) && attempt < maxRetries) {
        const delayMs = 1500 * Math.pow(2, attempt);
        showBanner(
          `Waking up Render settlement engine (HTTP ${res.status})... retrying in ${(delayMs / 1000).toFixed(1)}s`,
          true
        );
        await new Promise((r) => setTimeout(r, delayMs));
        continue;
      }
      return res;
    } catch (err) {
      if (attempt < maxRetries) {
        const delayMs = 1500 * Math.pow(2, attempt);
        showBanner(
          `Connecting to Render settlement engine... retrying in ${(delayMs / 1000).toFixed(1)}s`,
          true
        );
        await new Promise((r) => setTimeout(r, delayMs));
        continue;
      }
      throw err;
    }
  }
}

function renderTable() {
  document.getElementById("rowCount").textContent = String(loadedPayouts.length);
  const sumCents = loadedPayouts.reduce((acc, p) => acc + p.amount_cents, 0);
  document.getElementById("pageSum").textContent = formatCents(sumCents, "USD");

  if (loadedPayouts.length === 0) {
    payoutRows.innerHTML = `<tr><td colspan="5" class="muted">No payouts found.</td></tr>`;
    return;
  }

  payoutRows.innerHTML = loadedPayouts
    .map(
      (p) => `
      <tr>
        <td><code>${p.id}</code></td>
        <td><span class="pill ${p.status}">${p.status}</span></td>
        <td>${formatCents(p.amount_cents, p.currency)}</td>
        <td>${p.ledger_entry_count}</td>
        <td>${p.created_at}</td>
      </tr>
    `
    )
    .join("");
}

async function loadPayouts(reset = true) {
  clearBanner();
  const merchantId = merchantSelect.value;
  const status = statusFilter.value;

  if (reset) {
    nextCursor = null;
    loadedPayouts = [];
    payoutRows.innerHTML = `<tr><td colspan="5" class="muted">Loading v2 payouts...</td></tr>`;
  }

  const params = new URLSearchParams({ limit: String(PAGE_LIMIT) });
  if (nextCursor) params.set("cursor", nextCursor);
  if (status) params.set("status", status);

  try {
    const res = await fetchWithColdStartRetry(
      `${API_BASE}/api/v2/merchants/${merchantId}/payouts?${params.toString()}`
    );
    const payload = await res.json();

    if (!res.ok) {
      const errCode = payload?.error?.code || `HTTP_${res.status}`;
      const errMsg = payload?.error?.message || "Request failed";
      throw new Error(`${errCode}: ${errMsg}`);
    }

    clearBanner();
    document.getElementById("merchantBalance").textContent = formatCents(
      payload.merchant.balance_cents,
      payload.merchant.currency
    );

    // Deduplicate by ID defensively when appending pages
    const seen = new Set(loadedPayouts.map((p) => p.id));
    for (const item of payload.data) {
      if (!seen.has(item.id)) {
        loadedPayouts.push(item);
        seen.add(item.id);
      }
    }

    nextCursor = payload.pagination.next_cursor;
    loadMoreBtn.disabled = !payload.pagination.has_more;
    document.getElementById("pageInfo").textContent = payload.pagination.has_more
      ? `More available (cursor active)`
      : `End of ledger`;

    renderTable();
  } catch (err) {
    showBanner(`API Error: ${err.message}`);
    if (reset) {
      payoutRows.innerHTML = `<tr><td colspan="5" class="muted">Failed to load data.</td></tr>`;
    }
  }
}

merchantSelect.addEventListener("change", () => loadPayouts(true));
statusFilter.addEventListener("change", () => loadPayouts(true));
refreshBtn.addEventListener("click", () => loadPayouts(true));
loadMoreBtn.addEventListener("click", () => loadPayouts(false));

loadPayouts(true);
