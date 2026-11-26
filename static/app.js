const OFFLINE_KEY = "o2a_offline_orders_v1";
let state = {
  token: localStorage.getItem("o2a_token") || null,
  user: JSON.parse(localStorage.getItem("o2a_user") || "null"),
  simulateOffline: false,
  activeTab: null,
};

function toast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), 3200);
}

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  if (state.token) headers["Authorization"] = `Bearer ${state.token}`;
  const res = await fetch(path, { ...opts, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Error ${res.status}`);
  return data;
}

function isOffline() {
  return !navigator.onLine || state.simulateOffline;
}

function updateNetBadge() {
  const el = document.getElementById("net-status");
  if (isOffline()) {
    el.textContent = "Offline (Queue Active)";
    el.className = "badge badge-warn";
  } else {
    el.textContent = "Online";
    el.className = "badge badge-success";
  }
}

window.addEventListener("online", () => {
  updateNetBadge();
  syncOfflineOrders();
});
window.addEventListener("offline", updateNetBadge);

async function syncOfflineOrders() {
  if (isOffline() || !state.token) return;
  const q = JSON.parse(localStorage.getItem(OFFLINE_KEY) || "[]");
  if (!q.length) return;
  const remaining = [];
  let synced = 0;
  for (const ord of q) {
    try {
      await api("/api/sales/orders", { method: "POST", body: JSON.stringify(ord) });
      synced++;
    } catch {
      remaining.push(ord);
    }
  }
  localStorage.setItem(OFFLINE_KEY, JSON.stringify(remaining));
  if (synced > 0) {
    toast(`Synced ${synced} offline order(s) to factory!`);
    renderCurrentTab();
  }
}

async function initAuth() {
  const demo = await api("/api/auth/demo-users").catch(() => ({ users: [] }));
  const box = document.getElementById("demo-buttons");
  box.innerHTML = "";
  for (const u of demo.users) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn-secondary btn-sm";
    btn.textContent = `${u.full_name} (${u.role})`;
    btn.onclick = () => doLogin(u.username, "pass123");
    box.appendChild(btn);
  }
}

async function doLogin(username, password) {
  try {
    const res = await api("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
    state.token = res.access_token;
    state.user = res.user;
    localStorage.setItem("o2a_token", state.token);
    localStorage.setItem("o2a_user", JSON.stringify(state.user));
    enterApp();
  } catch (e) {
    toast(e.message);
  }
}

document.getElementById("login-form").onsubmit = (e) => {
  e.preventDefault();
  doLogin(document.getElementById("username").value, document.getElementById("password").value);
};

document.getElementById("logout-btn").onclick = () => {
  state.token = null;
  state.user = null;
  localStorage.removeItem("o2a_token");
  localStorage.removeItem("o2a_user");
  document.getElementById("login-view").classList.remove("hidden");
  document.getElementById("app-view").classList.add("hidden");
  document.getElementById("user-badge").classList.add("hidden");
  document.getElementById("logout-btn").classList.add("hidden");
};

const ROLE_TABS = {
  salesman: [
    { id: "salesman_order", label: "New Mobile Order" },
    { id: "salesman_history", label: "My Orders & Sales" },
  ],
  admin: [
    { id: "admin_orders", label: "Orders & Approvals" },
    { id: "admin_invoices", label: "GST Invoices & Payments" },
    { id: "stock_view", label: "Stock Balances" },
  ],
  production: [
    { id: "prod_run", label: "BOM Production Run" },
    { id: "prod_purchase", label: "Raw Material Purchase" },
    { id: "stock_view", label: "Stock & Order Plan" },
  ],
  auditor: [
    { id: "auditor_reports", label: "Monthly Audit Reports (Read-Only)" },
  ],
  owner: [
    { id: "owner_dash", label: "Owner Executive Dashboard" },
    { id: "admin_orders", label: "Orders" },
    { id: "admin_invoices", label: "Invoices" },
    { id: "prod_run", label: "Production & Costing" },
    { id: "auditor_reports", label: "Audit Reports" },
  ],
};

function enterApp() {
  document.getElementById("login-view").classList.add("hidden");
  document.getElementById("app-view").classList.remove("hidden");
  const badge = document.getElementById("user-badge");
  badge.textContent = `${state.user.full_name} · ${state.user.role.toUpperCase()}`;
  badge.classList.remove("hidden");
  document.getElementById("logout-btn").classList.remove("hidden");

  const tabs = ROLE_TABS[state.user.role] || [];
  state.activeTab = tabs[0]?.id;
  renderTabs(tabs);
  renderCurrentTab();
  syncOfflineOrders();
}

function renderTabs(tabs) {
  const box = document.getElementById("role-tabs");
  box.innerHTML = "";
  for (const t of tabs) {
    const b = document.createElement("button");
    b.className = `tab-btn ${state.activeTab === t.id ? "active" : ""}`;
    b.textContent = t.label;
    b.onclick = () => {
      state.activeTab = t.id;
      renderTabs(tabs);
      renderCurrentTab();
    };
    box.appendChild(b);
  }
}

async function renderCurrentTab() {
  const container = document.getElementById("tab-content");
  container.innerHTML = `<div class="card">Loading...</div>`;
  try {
    if (state.activeTab === "salesman_order") await renderSalesmanOrder(container);
    else if (state.activeTab === "salesman_history") await renderSalesmanHistory(container);
    else if (state.activeTab === "admin_orders") await renderAdminOrders(container);
    else if (state.activeTab === "admin_invoices") await renderAdminInvoices(container);
    else if (state.activeTab === "prod_run") await renderProductionRun(container);
    else if (state.activeTab === "prod_purchase") await renderPurchase(container);
    else if (state.activeTab === "stock_view") await renderStockView(container);
    else if (state.activeTab === "auditor_reports") await renderAuditorReports(container);
    else if (state.activeTab === "owner_dash") await renderOwnerDash(container);
  } catch (e) {
    container.innerHTML = `<div class="card" style="color: var(--danger);">Error: ${e.message}</div>`;
  }
}

async function renderSalesmanOrder(el) {
  const [{ customers }, { items }] = await Promise.all([
    api("/api/masters/customers"),
    api("/api/masters/items?category=finished_good"),
  ]);
  const offlineQ = JSON.parse(localStorage.getItem(OFFLINE_KEY) || "[]");

  el.innerHTML = `
    <div class="card">
      <div class="row-flex" style="justify-content: space-between; margin-bottom: 10px;">
        <h2 style="margin:0;">Place Field Order (Mobile)</h2>
        <div class="row-flex">
          <button id="toggle-offline-btn" class="btn-secondary btn-sm">${state.simulateOffline ? "Go Online" : "Simulate Offline"}</button>
          ${offlineQ.length ? `<button id="sync-now-btn" class="btn-warn btn-sm">Sync Queue (${offlineQ.length})</button>` : ""}
        </div>
      </div>
      <form id="sales-order-form">
        <label>Customer (Retailer / Distributor)</label>
        <select id="ord-cust">${customers.map(c => `<option value="${c.id}">${c.name} (${c.state})</option>`).join("")}</select>
        <label>Product</label>
        <select id="ord-item">${items.map(i => `<option value="${i.id}" data-price="${i.selling_price_rupees}">${i.name} — Rs.${i.selling_price_rupees}/pkt (Stock: ${i.current_stock})</option>`).join("")}</select>
        <label>Quantity (Packets)</label>
        <input id="ord-qty" type="number" min="1" value="150" required />
        <label>Notes</label>
        <input id="ord-notes" type="text" placeholder="Optional delivery note" />
        <button type="submit" style="width:100%;">Submit Order</button>
      </form>
    </div>
  `;

  document.getElementById("toggle-offline-btn").onclick = () => {
    state.simulateOffline = !state.simulateOffline;
    updateNetBadge();
    renderSalesmanOrder(el);
  };
  const syncBtn = document.getElementById("sync-now-btn");
  if (syncBtn) syncBtn.onclick = syncOfflineOrders;

  document.getElementById("sales-order-form").onsubmit = async (e) => {
    e.preventDefault();
    const payload = {
      customer_id: Number(document.getElementById("ord-cust").value),
      client_offline_id: `off-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      notes: document.getElementById("ord-notes").value || null,
      lines: [{ item_id: Number(document.getElementById("ord-item").value), qty_packets: Number(document.getElementById("ord-qty").value) }],
    };
    if (isOffline()) {
      const q = JSON.parse(localStorage.getItem(OFFLINE_KEY) || "[]");
      q.push(payload);
      localStorage.setItem(OFFLINE_KEY, JSON.stringify(q));
      toast("Saved offline! Will auto-sync when network returns.");
      renderSalesmanOrder(el);
      return;
    }
    try {
      const res = await api("/api/sales/orders", { method: "POST", body: JSON.stringify(payload) });
      toast(`Order ${res.order_no} submitted (Rs. ${res.total_taxable_rupees})${res.shortages?.length ? " — Stock shortage flagged!" : ""}`);
      renderSalesmanOrder(el);
    } catch (err) {
      toast(err.message);
    }
  };
}

async function renderSalesmanHistory(el) {
  const { orders } = await api("/api/sales/orders");
  const byCust = {};
  for (const o of orders) {
    byCust[o.customer_name] = (byCust[o.customer_name] || 0) + o.total_taxable_rupees;
  }
  el.innerHTML = `
    <div class="card">
      <h2>My Orders</h2>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Order No</th><th>Date</th><th>Customer</th><th>Items</th><th>Taxable (Rs)</th><th>Status</th></tr></thead>
          <tbody>
            ${orders.map(o => `
              <tr>
                <td><b>${o.order_no}</b></td>
                <td>${o.order_date}</td>
                <td>${o.customer_name}</td>
                <td>${o.lines.map(l => `${l.item_name} x ${l.qty_packets}`).join("<br>")}</td>
                <td>Rs. ${o.total_taxable_rupees.toFixed(2)}</td>
                <td><span class="badge ${o.status === 'dispatched' ? 'badge-success' : o.status === 'rejected' ? 'badge-danger' : 'badge-info'}">${o.status}</span></td>
              </tr>`).join("")}
          </tbody>
        </table>
      </div>
    </div>
    <div class="card">
      <h3>Customer-wise Sales Summary</h3>
      <table><thead><tr><th>Customer</th><th>Total Order Value (Rs)</th></tr></thead>
      <tbody>${Object.entries(byCust).map(([k, v]) => `<tr><td>${k}</td><td>Rs. ${v.toFixed(2)}</td></tr>`).join("")}</tbody></table>
    </div>
  `;
}

async function renderAdminOrders(el) {
  const { orders } = await api("/api/sales/orders");
  el.innerHTML = `
    <div class="card">
      <h2>Incoming Orders & Stock Verification</h2>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Order</th><th>Customer (State)</th><th>Items & Stock Check</th><th>Taxable</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>
            ${orders.map(o => `
              <tr>
                <td><b>${o.order_no}</b><br><small>${o.order_date} · ${o.salesman_name}</small></td>
                <td>${o.customer_name}<br><small>${o.customer_state} (${o.is_interstate ? "IGST" : "CGST+SGST"})</small></td>
                <td>${o.lines.map(l => `${l.item_name}: <b>${l.qty_packets}</b> pkts (Avail: ${l.available_stock})${l.shortage_packets > 0 && o.status === 'submitted' ? ` <span class="badge badge-danger">Shortage ${l.shortage_packets}</span>` : ""}`).join("<br>")}</td>
                <td>Rs. ${o.total_taxable_rupees.toFixed(2)}</td>
                <td><span class="badge ${o.status === 'dispatched' ? 'badge-success' : o.status === 'rejected' ? 'badge-danger' : 'badge-info'}">${o.status}</span></td>
                <td>
                  ${o.status === 'submitted' ? `
                    <button class="btn-success btn-sm" onclick="window._approveOrder(${o.id})">Approve</button>
                    <button class="btn-danger btn-sm" onclick="window._rejectOrder(${o.id})">Reject</button>
                  ` : ""}
                  ${o.status === 'approved' ? `<button class="btn-sm" onclick="window._createInvoice(${o.id})">Raise GST Invoice</button>` : ""}
                  ${o.invoice ? `<small>${o.invoice.invoice_no}</small>` : ""}
                </td>
              </tr>`).join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;

  window._approveOrder = async (id) => {
    try { await api(`/api/sales/orders/${id}/approve`, { method: "POST", body: JSON.stringify({ action: "approve" }) }); toast("Order approved!"); renderCurrentTab(); }
    catch (e) { toast(e.message); }
  };
  window._rejectOrder = async (id) => {
    try { await api(`/api/sales/orders/${id}/approve`, { method: "POST", body: JSON.stringify({ action: "reject", notes: "Rejected by admin" }) }); toast("Order rejected"); renderCurrentTab(); }
    catch (e) { toast(e.message); }
  };
  window._createInvoice = async (id) => {
    try { const r = await api(`/api/sales/orders/${id}/invoice`, { method: "POST" }); toast(`Invoice ${r.invoice_no} created (Rs. ${r.total_amount_rupees})`); renderCurrentTab(); }
    catch (e) { toast(e.message); }
  };
}

async function renderAdminInvoices(el) {
  const { invoices } = await api("/api/sales/invoices");
  el.innerHTML = `
    <div class="card">
      <h2>GST Tax Invoices, Dispatch & Collections</h2>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Invoice</th><th>Customer</th><th>Taxable</th><th>GST</th><th>Total</th><th>Paid / Due</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>
            ${invoices.map(inv => {
              const gstText = inv.is_interstate ? `IGST: ${inv.igst_rupees}` : `CGST: ${inv.cgst_rupees} + SGST: ${inv.sgst_rupees}`;
              const waMsg = encodeURIComponent(`Tax Invoice ${inv.invoice_no} for ${inv.customer_name}: Total Rs.${inv.total_amount_rupees}, Due Rs.${inv.outstanding_rupees}`);
              return `
                <tr>
                  <td><b>${inv.invoice_no}</b><br><small>${inv.invoice_date}</small></td>
                  <td>${inv.customer_name}<br><small>${inv.place_of_supply}</small></td>
                  <td>Rs. ${inv.taxable_rupees.toFixed(2)}</td>
                  <td><small>${gstText}</small></td>
                  <td><b>Rs. ${inv.total_amount_rupees.toFixed(2)}</b></td>
                  <td>Paid: Rs. ${inv.paid_amount_rupees.toFixed(2)}<br><span style="color:${inv.outstanding_rupees > 0 ? 'var(--danger)' : 'var(--success)'};">Due: Rs. ${inv.outstanding_rupees.toFixed(2)}</span></td>
                  <td><span class="badge ${inv.status === 'dispatched' ? 'badge-success' : inv.status === 'cancelled' ? 'badge-danger' : 'badge-warn'}">${inv.status}</span></td>
                  <td class="row-flex">
                    <a class="btn btn-secondary btn-sm" href="/api/sales/invoices/${inv.id}/pdf?token=${encodeURIComponent(state.token)}" target="_blank">PDF</a>
                    <a class="btn btn-secondary btn-sm" href="https://wa.me/?text=${waMsg}" target="_blank">WhatsApp</a>
                    ${inv.status === 'posted' ? `<button class="btn-success btn-sm" onclick="window._dispatchInv(${inv.id})">Dispatch</button>` : ""}
                    ${inv.status !== 'cancelled' && inv.outstanding_rupees > 0 ? `<button class="btn-sm" onclick="window._payInv(${inv.id}, ${inv.outstanding_rupees})">Pay</button>` : ""}
                    ${inv.status !== 'cancelled' ? `<button class="btn-danger btn-sm" onclick="window._cnInv(${inv.id})">Credit Note</button>` : ""}
                  </td>
                </tr>`;
            }).join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;
  window._dispatchInv = async (id) => {
    try { await api(`/api/sales/invoices/${id}/dispatch`, { method: "POST" }); toast("Dispatched! Finished goods stock updated."); renderCurrentTab(); }
    catch (e) { toast(e.message); }
  };
  window._payInv = async (id, maxDue) => {
    const val = prompt(`Enter payment amount in Rs (Due: ${maxDue}):`, maxDue);
    if (!val) return;
    try { const r = await api(`/api/sales/invoices/${id}/payments`, { method: "POST", body: JSON.stringify({ amount_rupees: Number(val), payment_mode: "upi" }) }); toast(`Receipt ${r.receipt_no} recorded! Remaining due: Rs.${r.outstanding_rupees}`); renderCurrentTab(); }
    catch (e) { toast(e.message); }
  };
  window._cnInv = async (id) => {
    const reason = prompt("Reason for Credit Note cancellation:");
    if (!reason) return;
    try { const r = await api(`/api/sales/invoices/${id}/credit-note`, { method: "POST", body: JSON.stringify({ reason }) }); toast(`Cancelled via Credit Note ${r.credit_note_no}`); renderCurrentTab(); }
    catch (e) { toast(e.message); }
  };
}

async function renderProductionRun(el) {
  const [{ boms }, { runs }] = await Promise.all([api("/api/masters/boms"), api("/api/production/runs")]);
  const bom = boms[0];
  const rawLines = bom.lines.filter(l => l.line_type === "raw_material");

  el.innerHTML = `
    <div class="grid-2">
      <div class="card">
        <h2>Log BOM Production Run</h2>
        <form id="prod-run-form">
          <label>Product / BOM</label>
          <select id="run-bom">${boms.map(b => `<option value="${b.id}">${b.name} (Expected: ${b.expected_yield_packets} pkts)</option>`).join("")}</select>
          <label>Batches</label>
          <input id="run-batches" type="number" step="0.5" min="0.5" value="1" required />
          <div id="raw-inputs">
            ${rawLines.map(l => `
              <label>${l.item_name} (Std: ${l.standard_qty} ${l.unit} · Stock: ${l.current_stock})</label>
              <div class="row-flex">
                <input class="raw-qty" data-item="${l.item_id}" type="number" step="0.01" value="${l.standard_qty}" style="flex:2;" required />
                <select class="raw-unit" data-item="${l.item_id}" style="flex:1;">
                  <option value="${l.base_unit}" selected>${l.base_unit}</option>
                  ${l.base_unit === "kg" ? '<option value="g">g</option>' : ""}
                  ${l.base_unit === "litre" ? '<option value="ml">ml</option>' : ""}
                </select>
              </div>
            `).join("")}
          </div>
          <div class="grid-2">
            <div><label>Actual Good Packets</label><input id="run-good" type="number" value="188" required /></div>
            <div><label>Damaged Pouches</label><input id="run-dmg" type="number" value="6" required /></div>
            <div><label>Cartons Used</label><input id="run-cartons" type="number" value="9" required /></div>
            <div><label>Labour Cost (Rs)</label><input id="run-labour" type="number" value="1200" required /></div>
          </div>
          <label>Gas & Power Overhead (Rs)</label>
          <input id="run-overhead" type="number" value="600" required />
          <button type="submit" style="width:100%;">Save Production Run & Update Stock</button>
        </form>
      </div>

      <div class="card">
        <h2>Recent Production Runs & Variances</h2>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Run</th><th>Output</th><th>Yield Var</th><th>Material Variances</th><th>Cost/Pkt</th><th></th></tr></thead>
            <tbody>
              ${runs.map(r => `
                <tr>
                  <td><b>${r.run_no}</b><br><small>${r.product}</small></td>
                  <td>${r.actual_good_packets} / ${r.expected_output_packets} pkts<br><small>Dmg: ${r.damaged_pouches}, Cartons: ${r.cartons_used}</small></td>
                  <td><span class="badge ${r.yield_flagged ? 'badge-danger' : 'badge-success'}">${r.yield_variance_pct}%</span></td>
                  <td>${r.consumptions.map(c => `${c.item_name}: ${c.actual_qty}/${c.planned_qty} ${c.unit} ${c.is_flagged ? `<span class="badge badge-danger">${c.variance_pct}%</span>` : ""}`).join("<br>")}</td>
                  <td><b>Rs. ${r.cost_per_packet_rupees.toFixed(2)}</b><br><small>Margin: Rs. ${r.margin_per_packet_rupees.toFixed(2)}</small></td>
                  <td><button class="btn-secondary btn-sm" onclick="window._editOverheads(${r.id}, ${r.labour_cost_rupees}, ${r.overhead_cost_rupees})">Overheads</button></td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `;

  document.getElementById("prod-run-form").onsubmit = async (e) => {
    e.preventDefault();
    const raw_consumptions = Array.from(document.querySelectorAll(".raw-qty")).map(inp => {
      const item_id = Number(inp.dataset.item);
      const unit = document.querySelector(`.raw-unit[data-item="${item_id}"]`).value;
      return { item_id, actual_qty: Number(inp.value), unit };
    });
    try {
      const res = await api("/api/production/runs", {
        method: "POST",
        body: JSON.stringify({
          bom_id: Number(document.getElementById("run-bom").value),
          batches: Number(document.getElementById("run-batches").value),
          raw_consumptions,
          actual_good_packets: Number(document.getElementById("run-good").value),
          damaged_pouches: Number(document.getElementById("run-dmg").value),
          cartons_used: Number(document.getElementById("run-cartons").value),
          labour_cost_rupees: Number(document.getElementById("run-labour").value),
          overhead_cost_rupees: Number(document.getElementById("run-overhead").value),
        }),
      });
      toast(`Saved ${res.run_no}: Cost Rs.${res.cost_per_packet_rupees}/pkt (Yield var ${res.yield_variance_pct}%)`);
      renderCurrentTab();
    } catch (err) { toast(err.message); }
  };

  window._editOverheads = async (id, l, o) => {
    const nl = prompt("Labour cost (Rs):", l);
    const no = prompt("Gas & Power overhead (Rs):", o);
    if (nl === null || no === null) return;
    try {
      const r = await api(`/api/production/runs/${id}/overheads`, { method: "PATCH", body: JSON.stringify({ labour_cost_rupees: Number(nl), overhead_cost_rupees: Number(no) }) });
      toast(`Updated! New Cost/Packet: Rs. ${r.cost_per_packet_rupees}`);
      renderCurrentTab();
    } catch (e) { toast(e.message); }
  };
}

async function renderPurchase(el) {
  const [{ suppliers }, { items }, { purchases }] = await Promise.all([
    api("/api/masters/suppliers"),
    api("/api/masters/items"),
    api("/api/production/purchases"),
  ]);
  const rawPkg = items.filter(i => i.category !== "finished_good");

  el.innerHTML = `
    <div class="grid-2">
      <div class="card">
        <h2>Record Raw Material / Packaging Purchase</h2>
        <form id="pur-form">
          <label>Supplier</label>
          <select id="pur-sup">${suppliers.map(s => `<option value="${s.id}">${s.name}</option>`).join("")}</select>
          <label>Item</label>
          <select id="pur-item">${rawPkg.map(i => `<option value="${i.id}" data-unit="${i.base_unit}">${i.name} (${i.base_unit})</option>`).join("")}</select>
          <div class="grid-2">
            <div><label>Quantity</label><input id="pur-qty" type="number" step="0.01" value="60" required /></div>
            <div><label>Rate per Unit (Rs)</label><input id="pur-rate" type="number" step="0.01" value="45" required /></div>
          </div>
          <label>Supplier Invoice Ref</label>
          <input id="pur-ref" type="text" placeholder="e.g. TAM-2026-88" />
          <button type="submit" style="width:100%;">Save Purchase & Update Stock</button>
        </form>
      </div>
      <div class="card">
        <h2>Purchase History</h2>
        <table>
          <thead><tr><th>No</th><th>Date</th><th>Supplier</th><th>Items</th><th>Total (Rs)</th></tr></thead>
          <tbody>${purchases.map(p => `<tr><td><b>${p.purchase_no}</b></td><td>${p.purchase_date}</td><td>${p.supplier_name}</td><td>${p.lines.map(l => `${l.item_name} (${l.qty} ${l.unit} @ Rs.${l.rate_rupees})`).join("<br>")}</td><td>Rs. ${p.total_amount_rupees.toFixed(2)}</td></tr>`).join("")}</tbody>
        </table>
      </div>
    </div>
  `;

  document.getElementById("pur-form").onsubmit = async (e) => {
    e.preventDefault();
    const sel = document.getElementById("pur-item");
    const unit = sel.options[sel.selectedIndex].dataset.unit;
    try {
      const r = await api("/api/production/purchases", {
        method: "POST",
        body: JSON.stringify({
          supplier_id: Number(document.getElementById("pur-sup").value),
          invoice_ref: document.getElementById("pur-ref").value || null,
          lines: [{ item_id: Number(sel.value), qty: Number(document.getElementById("pur-qty").value), unit, rate_rupees: Number(document.getElementById("pur-rate").value) }],
        }),
      });
      toast(`Purchase ${r.purchase_no} recorded (Rs. ${r.total_amount_rupees})`);
      renderCurrentTab();
    } catch (err) { toast(err.message); }
  };
}

async function renderStockView(el) {
  const [{ items }, { plan }] = await Promise.all([api("/api/masters/items"), api("/api/production/plan-from-orders")]);
  el.innerHTML = `
    <div class="card">
      <h2>Live Ledger-Derived Stock Balances</h2>
      <div class="table-wrap">
        <table>
          <thead><tr><th>SKU</th><th>Item</th><th>Category</th><th>Balance</th><th>Unit</th><th>WAC (Rs)</th><th>Alert</th></tr></thead>
          <tbody>${items.map(i => `<tr><td>${i.sku}</td><td><b>${i.name}</b></td><td>${i.category}</td><td><b>${i.current_stock}</b></td><td>${i.base_unit}</td><td>Rs. ${i.wac_cost_rupees.toFixed(2)}</td><td>${i.low_stock ? '<span class="badge badge-danger">Low Stock</span>' : '<span class="badge badge-success">OK</span>'}</td></tr>`).join("")}</tbody>
        </table>
      </div>
    </div>
    <div class="card">
      <h3>Production Plan from Pending Orders</h3>
      <table><thead><tr><th>Product</th><th>Pending Orders</th><th>In Stock</th><th>Shortage</th><th>Recommended Batches</th></tr></thead>
      <tbody>${plan.map(p => `<tr><td>${p.item_name}</td><td>${p.pending_order_packets}</td><td>${p.current_stock_packets}</td><td>${p.shortage_packets}</td><td><b>${p.recommended_batches} batch(es)</b></td></tr>`).join("")}</tbody></table>
    </div>
  `;
}

async function renderAuditorReports(el) {
  const data = await api("/api/reports/audit-bundle");
  const tok = encodeURIComponent(state.token);
  el.innerHTML = `
    <div class="card">
      <div class="row-flex" style="justify-content: space-between;">
        <h2 style="margin:0;">Monthly Auditor Reports (Read-Only)</h2>
        <div class="row-flex">
          <a class="btn btn-success btn-sm" href="/api/reports/export/xlsx?token=${tok}">Export Excel (.xlsx)</a>
          <a class="btn btn-sm" href="/api/reports/export/pdf?token=${tok}" target="_blank">Export PDF</a>
          <a class="btn btn-secondary btn-sm" href="/api/reports/export/csv?report=stock_ledger&token=${tok}">Stock Ledger CSV</a>
          <a class="btn btn-secondary btn-sm" href="/api/reports/export/tally-xml?token=${tok}">Tally XML</a>
        </div>
      </div>
    </div>

    <div class="card">
      <h3>1. Sales Register & GST Summary (GSTR-1 / 3B Shape)</h3>
      <div class="table-wrap">
        <table><thead><tr><th>Invoice</th><th>Date</th><th>Customer</th><th>Taxable</th><th>CGST</th><th>SGST</th><th>IGST</th><th>Total</th><th>Paid</th><th>Due</th></tr></thead>
        <tbody>${data.sales_register.map(r => `<tr><td>${r.invoice_no}</td><td>${r.invoice_date}</td><td>${r.customer_name}</td><td>${r.taxable_rupees}</td><td>${r.cgst_rupees}</td><td>${r.sgst_rupees}</td><td>${r.igst_rupees}</td><td><b>${r.total_rupees}</b></td><td>${r.paid_rupees}</td><td>${r.outstanding_rupees}</td></tr>`).join("")}</tbody></table>
      </div>
    </div>

    <div class="card">
      <h3>2. Stock Summary (Opening + Receipts − Issues = Closing)</h3>
      <div class="table-wrap">
        <table><thead><tr><th>SKU</th><th>Item</th><th>Category</th><th>Opening</th><th>Receipts</th><th>Issues/Sales</th><th>Closing</th><th>Unit</th><th>WAC (Rs)</th></tr></thead>
        <tbody>${data.stock_summary.map(s => `<tr><td>${s.sku}</td><td><b>${s.name}</b></td><td>${s.category}</td><td>${s.opening}</td><td>${s.receipts}</td><td>${s.issues_or_sales}</td><td><b>${s.closing}</b></td><td>${s.unit}</td><td>${s.wac_rupees}</td></tr>`).join("")}</tbody></table>
      </div>
    </div>

    <div class="card">
      <h3>3. Production Variance & Costing Report</h3>
      <div class="table-wrap">
        <table><thead><tr><th>Run</th><th>Product</th><th>Expected</th><th>Actual</th><th>Yield Var</th><th>Material (Rs)</th><th>Labour+OH (Rs)</th><th>Total (Rs)</th><th>Cost/Pkt</th></tr></thead>
        <tbody>${data.production_report.map(p => `<tr><td>${p.run_no}</td><td>${p.product}</td><td>${p.expected_packets}</td><td>${p.actual_good_packets}</td><td><span class="badge ${p.yield_flagged ? 'badge-danger' : 'badge-success'}">${p.yield_variance_pct}%</span></td><td>${p.material_cost_rupees}</td><td>${(p.labour_cost_rupees + p.overhead_cost_rupees).toFixed(2)}</td><td>${p.total_cost_rupees}</td><td><b>Rs. ${p.cost_per_packet_rupees}</b></td></tr>`).join("")}</tbody></table>
      </div>
    </div>

    <div class="card">
      <h3>4. Customer Outstanding & Ageing</h3>
      <table><thead><tr><th>Customer</th><th>Total Due (Rs)</th><th>0-30 Days</th><th>31-60 Days</th><th>61-90 Days</th><th>90+ Days</th></tr></thead>
      <tbody>${data.outstanding_ageing.map(a => `<tr><td><b>${a.customer_name}</b></td><td><b>Rs. ${a.total_outstanding_rupees}</b></td><td>${a.bucket_0_30}</td><td>${a.bucket_31_60}</td><td>${a.bucket_61_90}</td><td>${a.bucket_90_plus}</td></tr>`).join("")}</tbody></table>
    </div>
  `;
}

async function renderOwnerDash(el) {
  const d = await api("/api/reports/owner-dashboard");
  el.innerHTML = `
    <div class="grid-4" style="margin-bottom: 18px;">
      <div class="kpi"><div class="label">Today's Orders</div><div class="val">${d.orders_today_count} (Rs. ${d.orders_today_rupees})</div></div>
      <div class="kpi"><div class="label">Total Orders</div><div class="val">${d.total_orders_count} (Rs. ${d.total_orders_rupees})</div></div>
      <div class="kpi"><div class="label">Total Outstanding Dues</div><div class="val" style="color:var(--danger);">Rs. ${d.total_outstanding_rupees}</div></div>
      <div class="kpi"><div class="label">Variance Alerts (&gt;3%)</div><div class="val" style="color:var(--warn);">${d.variance_alerts.length}</div></div>
    </div>
    <div class="grid-2">
      <div class="card">
        <h3>Latest Cost per Packet & Margin</h3>
        <table><thead><tr><th>Run</th><th>Product</th><th>Cost/Pkt</th><th>Sell Price</th><th>Margin</th></tr></thead>
        <tbody>${d.latest_costing.map(c => `<tr><td>${c.run_no}</td><td>${c.product}</td><td>Rs. ${c.cost_per_packet_rupees}</td><td>Rs. ${c.selling_price_rupees}</td><td><b style="color:var(--success);">Rs. ${c.margin_rupees}</b></td></tr>`).join("")}</tbody></table>
      </div>
      <div class="card">
        <h3>Variance Alerts (&gt;3% Tolerance)</h3>
        <table><thead><tr><th>Run</th><th>Product</th><th>Yield Var</th><th>Material Flag</th></tr></thead>
        <tbody>${d.variance_alerts.map(v => `<tr><td>${v.run_no}</td><td>${v.product}</td><td><span class="badge badge-danger">${v.yield_variance_pct}%</span></td><td>${v.material_name ? `${v.material_name}: ${v.variance_pct}%` : "-"}</td></tr>`).join("")}</tbody></table>
      </div>
    </div>
  `;
}

updateNetBadge();
initAuth();
if (state.token && state.user) enterApp();
