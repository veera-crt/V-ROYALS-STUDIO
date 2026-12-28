// console.js — Unified RBAC Operations Console for Admin & Manager roles
(function () {
  const esc = () => window.VRoyals.escapeHtml;
  const dec = () => window.VRoyals.decodeEntities;
  const toast = (m, t) => window.VRoyals.showToast(m, t);

  let isAdmin = false;
  let analyticsData = null;
  let chartPeriod = 'daily';
  let storeProducts = [];
  let pricingList = [];
  let usersList = [];
  let ordersList = [];
  let inquiriesList = [];
  let configsList = [];
  let broadcastData = { stats: {}, coupons: [], campaigns: [] };
  let mediaStudioData = { media: [], service_cards: [] };
  let storeGalleryItems = [];
  let currencySymbol = '₹';

  function showTableLoader(tbodyId, cols, title = 'Loading from Neon DB...') {
    const tbody = document.getElementById(tbodyId);
    if (!tbody) return;
    tbody.innerHTML = `<tr><td colspan="${cols}" style="padding:0;"><div class="table-doll-slot"></div></td></tr>`;
    const slot = tbody.querySelector('.table-doll-slot');
    if (slot && window.VRoyals && window.VRoyals.renderMascotLoader) {
      window.VRoyals.renderMascotLoader(slot, title, 'Fetching live PostgreSQL records...');
    }
  }

  // ── INIT & AUTH VERIFICATION (Authoritative server check) ──
  async function initConsole() {
    const gateLoader = document.getElementById('console-gate-loader');
    if (gateLoader && window.VRoyals && window.VRoyals.renderMascotLoader) {
      window.VRoyals.renderMascotLoader(gateLoader, 'Authenticating Staff Access...', 'Connecting to PostgreSQL & verifying RBAC role');
    }
    try {
      const stResp = await fetch('/api/user/status');
      const user = await stResp.json();
      if (!user.logged_in) {
        window.location.href = '/login?redirect=/admin';
        return;
      }
      if (!user.is_manager && !user.is_admin) {
        window.location.href = '/login?error=Staff permissions required';
        return;
      }

      isAdmin = Boolean(user.is_admin || user.role === 'admin');
      document.body.classList.add(isAdmin ? 'role-admin' : 'role-manager');

      const badge = document.getElementById('role-badge');
      const sub = document.getElementById('console-subtitle');
      if (isAdmin) {
        badge.textContent = 'ADMIN · FULL + MANAGER ACCESS';
        badge.className = 'badge badge-gold';
        sub.textContent = 'Executive Admin & Operations Suite';
      } else {
        badge.textContent = 'MANAGER · SALES & OPERATIONS';
        badge.className = 'badge badge-green';
        sub.textContent = 'Sales, Catalog & Client Operations';
      }

      document.getElementById('console-auth-gate').style.display = 'none';
      document.getElementById('console-shell').style.display = 'grid';

      const cfg = window.VRoyals.getConfigs();
      if (cfg && cfg.currency_symbol) currencySymbol = cfg.currency_symbol;

      bindConsoleEvents();
      initAutoSave();
      await refreshAll();
      // Restore last active tab seamlessly on reload
      try {
        const lastTab = sessionStorage.getItem('vr_console_tab');
        if (lastTab && document.getElementById(`tab-${lastTab}`)) {
          const btn = document.querySelector(`.console-tab-btn[data-tab="${lastTab}"]`);
          if (btn && btn.offsetParent !== null) switchTab(lastTab);
        }
      } catch (_) {}
    } catch (e) {
      toast('Failed to authenticate console session.', 'error');
    }
  }

  function switchTab(tabId) {
    document.querySelectorAll('.console-tab-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === tabId));
    document.querySelectorAll('.console-section').forEach(s => s.classList.toggle('active', s.id === `tab-${tabId}`));
    try { sessionStorage.setItem('vr_console_tab', tabId); } catch (_) {}
  }

  async function refreshAll() {
    const revWrap = document.getElementById('revenue-chart-wrap');
    if (revWrap && !analyticsData && window.VRoyals.renderMascotLoader) {
      const tooltip = document.getElementById('chart-tooltip');
      const slot = document.createElement('div');
      revWrap.innerHTML = '';
      if (tooltip) revWrap.appendChild(tooltip);
      revWrap.appendChild(slot);
      window.VRoyals.renderMascotLoader(slot, 'Crunching Revenue Telemetry...', 'Aggregating orders, taxes, and sales velocity');
    }

    showTableLoader('orders-tbody', 8, 'Loading Sales & Orders...');
    showTableLoader('inquiries-tbody', 6, 'Loading Client Inquiries...');
    showTableLoader('store-tbody', 6, 'Loading Store Catalog...');
    showTableLoader('pricing-tbody', 7, 'Loading Service Packages...');
    showTableLoader('access-tbody', 5, 'Loading Vault Grants...');
    showTableLoader('coupons-tbody', 6, 'Loading Promo Coupons...');
    showTableLoader('reviews-tbody', 6, 'Loading Client Reviews...');

    // Wave 1: Primary dashboard & storefront catalog
    await Promise.allSettled([loadAnalytics(), loadPricing(), loadStore(), loadOrders()]);
    // Wave 2: CRM, Vault, Coupons, Reviews, Users, Media Studio (Admin + Manager)
    await Promise.allSettled([loadInquiries(), loadUsers(), loadAccessGrants(), loadCoupons(), loadReviews(), loadMediaStudio()]);
    // Wave 3: Admin-only configs, broadcast overview & security logs
    if (isAdmin) {
      showTableLoader('email-logs-tbody', 5, 'Loading Email Delivery Logs...');
      showTableLoader('audit-logs-tbody', 6, 'Loading Security Audit Trail...');
      showTableLoader('broadcast-history-tbody', 6, 'Loading Broadcast History...');
      await Promise.allSettled([loadConfigs(), loadAuditLogs(), loadEmailLogs(), loadBroadcastOverview()]);
    }
  }

  // ── 1. ANALYTICS & SVG REVENUE CHART ──
  async function loadAnalytics() {
    try {
      const resp = await fetch('/api/manage/analytics');
      if (!resp.ok) return;
      analyticsData = await resp.json();
      renderKPIs(analyticsData.kpis);
      renderRevenueChart();
      renderCategoryBreakdown(analyticsData.category_breakdown || []);
      renderTopProducts(analyticsData.top_products || []);
      renderRecentOrders(analyticsData.recent_orders || []);
      document.getElementById('badge-orders').textContent = String(analyticsData.kpis.paid_orders || 0);
      document.getElementById('badge-inquiries').textContent = String(analyticsData.kpis.open_inquiries || 0);
    } catch (e) {}
  }

  function fmtMoney(n) {
    return `${currencySymbol}${Number(n || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
  }

  function renderKPIs(k) {
    const grid = document.getElementById('kpi-grid');
    if (!grid || !k) return;
    const cards = [
      { label: 'Gross Revenue', val: fmtMoney(k.gross_revenue), sub: `30d: ${fmtMoney(k.revenue_30d)} · Today: ${fmtMoney(k.revenue_today)}`, accent: true },
      { label: 'Net Sales (Ex-Tax)', val: fmtMoney(k.net_revenue), sub: `Discounts given: ${fmtMoney(k.total_discounts)}` },
      { label: 'Tax Collected', val: fmtMoney(k.total_tax), sub: 'Across captured & manual orders' },
      { label: 'Paid Orders', val: String(k.paid_orders), sub: `Avg Order: ${fmtMoney(k.avg_order_value)} · Pending: ${k.pending_checkouts}` },
      { label: 'Store Products', val: `${k.public_products} / ${k.total_products}`, sub: `${k.total_vault_grants} total vault unlocks` },
      { label: 'Registered Users', val: String(k.total_users), sub: `+${k.new_users_30d} joined in last 30d` },
      { label: 'Open Inquiries', val: String(k.open_inquiries), sub: `${k.total_inquiries} total contact leads` },
      { label: 'Client Rating', val: `${Number(k.avg_rating || 5).toFixed(1)}★`, sub: `From ${k.total_reviews} verified reviews` },
    ];
    grid.innerHTML = cards.map(c => `
      <div class="kpi-card">
        <span class="kpi-label">${esc()(c.label)}</span>
        <span class="kpi-val ${c.accent ? 'text-accent' : ''}">${esc()(c.val)}</span>
        <span class="kpi-sub">${esc()(c.sub)}</span>
      </div>`).join('');
  }

  function switchChartPeriod(period) {
    chartPeriod = period;
    document.querySelectorAll('[data-series]').forEach(b => b.classList.toggle('active', b.dataset.series === period));
    document.getElementById('chart-period-caption').textContent =
      period === 'daily' ? 'Last 30 days captured revenue' : 'Last 6 months captured revenue';
    renderRevenueChart();
  }

  function renderRevenueChart() {
    const wrap = document.getElementById('revenue-chart-wrap');
    if (!wrap || !analyticsData) return;
    const tooltip = document.getElementById('chart-tooltip');
    const series = chartPeriod === 'daily' ? (analyticsData.daily_series || []) : (analyticsData.monthly_series || []);
    if (!series.length) {
      wrap.innerHTML = '<div style="padding:3rem;text-align:center;color:var(--muted);">No order telemetry yet.</div>';
      return;
    }

    const w = 720;
    const h = 215;
    const padL = 46;
    const padR = 16;
    const padT = 18;
    const padB = 30;
    const maxVal = Math.max(100, ...series.map(d => Number(d.revenue || 0)));
    const plotW = w - padL - padR;
    const plotH = h - padT - padB;

    const pts = series.map((d, i) => {
      const x = padL + (series.length > 1 ? (i / (series.length - 1)) * plotW : plotW / 2);
      const y = padT + plotH - (Number(d.revenue || 0) / maxVal) * plotH;
      return { x, y, ...d };
    });

    const linePath = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ');
    const areaPath = `${linePath} L${pts[pts.length - 1].x.toFixed(1)},${padT + plotH} L${pts[0].x.toFixed(1)},${padT + plotH} Z`;

    const gridLines = [0, 0.25, 0.5, 0.75, 1].map(f => {
      const y = padT + plotH * (1 - f);
      const v = Math.round(maxVal * f);
      return `<line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" stroke="rgba(255,255,255,0.06)" stroke-width="1"/>
              <text x="${padL - 8}" y="${y + 4}" fill="#5a5a6a" font-size="10" text-anchor="end" font-family="Space Mono">${v >= 1000 ? (v / 1000).toFixed(1) + 'k' : v}</text>`;
    }).join('');

    const step = Math.max(1, Math.ceil(pts.length / 6));
    const xLabels = pts.filter((_, i) => i % step === 0 || i === pts.length - 1).map(p =>
      `<text x="${p.x}" y="${h - 8}" fill="#8a8a9a" font-size="10" text-anchor="middle" font-family="Space Mono">${esc()(p.label)}</text>`
    ).join('');

    const dots = pts.map((p, idx) => `
      <circle cx="${p.x}" cy="${p.y}" r="4.5" fill="#f5c518" stroke="#050508" stroke-width="2"
              class="chart-pt" data-idx="${idx}" style="cursor:pointer;"/>`).join('');

    wrap.innerHTML = '';
    wrap.appendChild(tooltip);
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
    svg.style.width = '100%';
    svg.style.height = '100%';
    svg.innerHTML = `
      <defs>
        <linearGradient id="vrGoldGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#f5c518" stop-opacity="0.38"/>
          <stop offset="100%" stop-color="#f5c518" stop-opacity="0.0"/>
        </linearGradient>
      </defs>
      ${gridLines}
      <path d="${areaPath}" fill="url(#vrGoldGrad)"/>
      <path d="${linePath}" fill="none" stroke="#f5c518" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
      ${xLabels}
      ${dots}`;
    wrap.appendChild(svg);

    svg.querySelectorAll('.chart-pt').forEach(dot => {
      dot.addEventListener('mouseenter', e => {
        const d = pts[Number(dot.dataset.idx)];
        tooltip.innerHTML = `<strong>${esc()(d.label)}</strong><br>${fmtMoney(d.revenue)} · ${d.orders} order(s)`;
        tooltip.style.display = 'block';
        const rect = wrap.getBoundingClientRect();
        tooltip.style.left = `${Math.min(rect.width - 140, Math.max(8, e.clientX - rect.left - 45))}px`;
        tooltip.style.top = `${Math.max(4, e.clientY - rect.top - 50)}px`;
      });
      dot.addEventListener('mouseleave', () => { tooltip.style.display = 'none'; });
    });
  }

  function renderCategoryBreakdown(list) {
    const el = document.getElementById('category-breakdown-list');
    if (!el) return;
    if (!list.length) { el.innerHTML = '<p style="font-size:0.85rem;">No category data available.</p>'; return; }
    const totalRev = Math.max(1, list.reduce((s, r) => s + Number(r.revenue || 0), 0));
    el.innerHTML = list.map(c => {
      const pct = Math.round((Number(c.revenue || 0) / totalRev) * 100);
      return `
        <div>
          <div style="display:flex;justify-content:space-between;font-size:0.86rem;">
            <span style="font-weight:600;text-transform:uppercase;font-family:var(--font-mono);font-size:0.75rem;">${esc()(c.category)} <span style="color:var(--muted);">(${c.product_count} kits)</span></span>
            <span class="mono text-accent">${fmtMoney(c.revenue)} · ${c.sales_count} sold</span>
          </div>
          <div class="cat-bar-track"><div class="cat-bar-fill" style="width:${Math.max(4, pct)}%;"></div></div>
        </div>`;
    }).join('');
  }

  function renderTopProducts(list) {
    const el = document.getElementById('top-products-list');
    if (!el) return;
    if (!list.length) { el.innerHTML = '<p style="font-size:0.85rem;">No product sales recorded yet.</p>'; return; }
    el.innerHTML = list.map((p, idx) => `
      <div style="display:flex;justify-content:space-between;align-items:center;padding:0.65rem 0.85rem;background:var(--surface2);border-radius:10px;border:1px solid var(--border);">
        <div style="display:flex;align-items:center;gap:0.65rem;">
          <span class="badge badge-gold">#${idx + 1}</span>
          <div>
            <div style="font-weight:600;font-size:0.9rem;">${esc()(p.title)}</div>
            <div style="font-size:0.75rem;color:var(--muted);">${p.sales_count} sale(s) · ${esc()(p.category)}</div>
          </div>
        </div>
        <span class="mono text-accent" style="font-weight:700;">${fmtMoney(p.revenue)}</span>
      </div>`).join('');
  }

  function renderRecentOrders(list) {
    const el = document.getElementById('recent-orders-list');
    if (!el) return;
    if (!list.length) { el.innerHTML = '<p style="font-size:0.85rem;">No transactions yet.</p>'; return; }
    el.innerHTML = list.map(o => {
      const bClass = o.status === 'captured' || o.status === 'manual' ? 'badge-green' : o.status === 'refunded' ? 'badge-red' : 'badge-muted';
      return `
        <div style="display:flex;justify-content:space-between;align-items:center;padding:0.6rem 0.8rem;border-bottom:1px solid var(--border);gap:0.5rem;">
          <div>
            <div style="font-weight:600;font-size:0.88rem;">${esc()(o.product)}</div>
            <div style="font-size:0.74rem;color:var(--muted);">${esc()(o.customer)} · ${o.created_at ? new Date(o.created_at).toLocaleDateString() : ''}</div>
          </div>
          <div style="text-align:right;">
            <div class="mono" style="font-weight:700;font-size:0.88rem;">${fmtMoney(o.amount)}</div>
            <span class="badge ${bClass}" style="font-size:0.58rem;padding:0.15rem 0.5rem;">${esc()(o.status)}</span>
          </div>
        </div>`;
    }).join('');
  }

  // ── 2. SALES & ORDERS ──
  async function loadOrders() {
    try {
      const resp = await fetch('/api/manage/orders');
      if (!resp.ok) return;
      ordersList = await resp.json();
      renderOrdersTable();
    } catch (e) {}
  }

  function renderOrdersTable() {
    const tbody = document.getElementById('orders-tbody');
    if (!tbody) return;
    const q = (document.getElementById('orders-search').value || '').toLowerCase().trim();
    const stFilter = document.getElementById('orders-status-filter').value;
    const filtered = ordersList.filter(o => {
      const stOk = !stFilter || o.status === stFilter;
      const qOk = !q ||
        (o.user_email || '').toLowerCase().includes(q) ||
        (o.customer_name || '').toLowerCase().includes(q) ||
        (o.product_title || '').toLowerCase().includes(q) ||
        (o.razorpay_order_id || '').toLowerCase().includes(q);
      return stOk && qOk;
    });

    if (!filtered.length) {
      tbody.innerHTML = '<tr><td colspan="8" style="text-align:center;color:var(--muted);">No orders match the current filter.</td></tr>';
      return;
    }

    tbody.innerHTML = '';
    filtered.forEach(o => {
      const tr = document.createElement('tr');
      const bCls = (o.status === 'captured' || o.status === 'manual') ? 'badge-green' : o.status === 'refunded' || o.status === 'failed' ? 'badge-red' : 'badge-muted';
      tr.innerHTML = `
        <td class="mono" style="font-size:0.78rem;">${o.created_at ? new Date(o.created_at).toLocaleString() : '-'}</td>
        <td><div style="font-weight:600;">${esc()(o.customer_name)}</div><div style="font-size:0.75rem;color:var(--muted);">${esc()(o.user_email)}</div></td>
        <td><div style="font-weight:600;">${esc()(o.product_title)}</div><div class="mono" style="font-size:0.72rem;color:var(--muted);">${esc()(o.razorpay_order_id)}</div></td>
        <td class="mono" style="font-size:0.76rem;color:var(--muted);">Base ${fmtMoney(o.base_amount)}${o.discount_amount > 0 ? ` · Disc -${fmtMoney(o.discount_amount)}` : ''} · Tax ${fmtMoney(o.tax_amount)}</td>
        <td class="mono text-accent" style="font-weight:700;">${fmtMoney(o.amount)}</td>
        <td><span class="badge ${bCls}">${esc()(o.status)}</span></td>
        <td><span class="badge ${o.invoice_sent ? 'badge-green' : 'badge-muted'}">${o.invoice_sent ? 'SENT' : 'PENDING'}</span></td>
        <td>
          <div style="display:flex;gap:0.4rem;flex-wrap:wrap;">
            <button type="button" class="btn btn-ghost btn-sm ord-resend-btn">Resend Invoice</button>
            <select class="c-inline-input ord-status-sel" style="width:110px;padding:0.35rem 0.5rem;font-size:0.76rem;">
              ${['captured','manual','created','refunded','failed'].map(s => `<option value="${s}" ${o.status === s ? 'selected' : ''}>${s}</option>`).join('')}
            </select>
          </div>
        </td>`;
      tr.querySelector('.ord-resend-btn').addEventListener('click', async ev => {
        const btn = ev.currentTarget;
        btn.disabled = true;
        btn.textContent = 'Sending...';
        const r = await fetch(`/api/manage/orders/${o.id}/resend-invoice`, { method: 'POST' });
        const d = await r.json();
        toast(r.ok ? (d.message || 'Invoice sent!') : (d.error || 'Failed'), r.ok ? 'success' : 'error');
        btn.disabled = false;
        btn.textContent = 'Resend Invoice';
        if (r.ok) loadOrders();
      });
      tr.querySelector('.ord-status-sel').addEventListener('change', async ev => {
        const newSt = ev.target.value;
        const r = await fetch(`/api/manage/orders/${o.id}/status`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ status: newSt })
        });
        if (r.ok) {
          toast('Order status updated.', 'success');
          loadOrders();
          loadAnalytics();
        } else {
          toast('Failed to update status.', 'error');
        }
      });
      tbody.appendChild(tr);
    });
  }

  function openManualOrderModal() {
    document.getElementById('manual-order-modal').classList.add('open');
  }

  // ── 3. CLIENT INQUIRIES ──
  async function loadInquiries() {
    try {
      const resp = await fetch('/api/manage/inquiries');
      if (!resp.ok) return;
      inquiriesList = await resp.json();
      renderInquiriesTable();
    } catch (e) {}
  }

  function renderInquiriesTable() {
    const tbody = document.getElementById('inquiries-tbody');
    if (!tbody) return;
    const st = document.getElementById('inq-status-filter').value;
    const rows = inquiriesList.filter(i => !st || i.status === st);
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="6" style="text-align:center;color:var(--muted);">No inquiries found.</td></tr>';
      return;
    }
    tbody.innerHTML = '';
    rows.forEach(i => {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td><div style="font-weight:600;">${esc()(i.name)}</div><div style="font-size:0.76rem;color:var(--accent);">${esc()(i.email)}</div></td>
        <td><div style="font-weight:600;">${esc()(i.service || 'General')}</div><div style="font-size:0.75rem;color:var(--muted);">${esc()(i.budget || 'Unset')}</div></td>
        <td style="max-width:290px;white-space:normal;font-size:0.84rem;color:var(--muted);">${esc()(i.message)}</td>
        <td>
          <select class="c-inline-input inq-status-sel" style="width:125px;padding:0.35rem 0.5rem;font-size:0.78rem;">
            ${['new','in_progress','quoted','closed'].map(s => `<option value="${s}" ${i.status === s ? 'selected' : ''}>${s.replace('_',' ')}</option>`).join('')}
          </select>
        </td>
        <td class="mono" style="font-size:0.75rem;">${i.created_at ? new Date(i.created_at).toLocaleDateString() : '-'}</td>
        <td><button type="button" class="btn btn-primary btn-sm inq-reply-btn">Reply Email</button></td>`;
      tr.querySelector('.inq-status-sel').addEventListener('change', async ev => {
        const r = await fetch(`/api/manage/inquiries/${i.id}/update`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ status: ev.target.value, admin_notes: i.admin_notes || '' })
        });
        if (r.ok) {
          toast('Inquiry status updated.', 'success');
          loadAnalytics();
        }
      });
      tr.querySelector('.inq-reply-btn').addEventListener('click', () => {
        document.getElementById('reply-inq-id').value = i.id;
        document.getElementById('reply-client-meta').textContent = `To: ${dec()(i.name)} <${i.email}>`;
        document.getElementById('reply-subject').value = `Re: ${dec()(i.service || 'Project Inquiry')} — V Royals Studio`;
        document.getElementById('reply-message').value = '';
        document.getElementById('reply-modal').classList.add('open');
      });
      tbody.appendChild(tr);
    });
  }

  // ── 4. STORE PRODUCTS ──
  async function loadStore() {
    try {
      const resp = await fetch('/api/store?all=true');
      if (!resp.ok) return;
      storeProducts = await resp.json();
      const tbody = document.getElementById('store-tbody');
      tbody.innerHTML = '';

      const accessSel = document.getElementById('access-project');
      const moSel = document.getElementById('mo-product');
      const cpSel = document.getElementById('cp-product');
      const cpPrevVal = cpSel ? cpSel.value : '';
      accessSel.innerHTML = '<option value="">-- Choose Product --</option>';
      moSel.innerHTML = '<option value="">-- Custom Service / Deal --</option>';
      if (cpSel) cpSel.innerHTML = '<option value="">All Store Products (Site-Wide)</option>';

      storeProducts.forEach(p => {
        const tr = document.createElement('tr');
        tr.innerHTML = `
          <td>
            <div style="display:flex;align-items:center;gap:0.75rem;">
              <img src="${esc()(window.VRoyals.safeUrl(p.thumbnail || 'assets/images/work_saas.png'))}" alt="" style="width:52px;height:34px;object-fit:cover;border-radius:6px;border:1px solid var(--border);"/>
              <div><div style="font-weight:600;">${esc()(p.title)}</div><div style="font-size:0.74rem;color:var(--muted);">v${esc()(p.version || '1.0')}</div></div>
            </div>
          </td>
          <td><span class="badge badge-gold">${esc()((p.category || '').toUpperCase())}</span></td>
          <td><span class="badge ${p.is_public ? 'badge-green' : 'badge-muted'}">${p.is_public ? 'PUBLIC' : 'PRIVATE'}</span></td>
          <td class="mono">${fmtMoney(p.sale_price)} ${p.sale_price < p.original_price ? `<span style="text-decoration:line-through;color:var(--muted);font-size:0.74rem;">${fmtMoney(p.original_price)}</span>` : ''}</td>
          <td class="mono">${p.downloads_count || 0}</td>
          <td>
            <div style="display:flex;gap:0.4rem;">
              <button type="button" class="btn btn-ghost btn-sm sp-edit-btn">Edit</button>
              <button type="button" class="btn btn-danger btn-sm sp-del-btn">Delete</button>
            </div>
          </td>`;
        tr.querySelector('.sp-edit-btn').addEventListener('click', () => editStoreProduct(p));
        tr.querySelector('.sp-del-btn').addEventListener('click', () => deleteStoreProduct(p.id, p.title));
        tbody.appendChild(tr);

        const opt1 = document.createElement('option');
        opt1.value = dec()(p.title);
        opt1.textContent = dec()(p.title);
        accessSel.appendChild(opt1);

        const opt2 = document.createElement('option');
        opt2.value = p.id;
        opt2.textContent = `${dec()(p.title)} (${fmtMoney(p.sale_price)})`;
        moSel.appendChild(opt2);

        if (cpSel) {
          const opt3 = document.createElement('option');
          opt3.value = p.id;
          opt3.textContent = `${dec()(p.title)} (${fmtMoney(p.sale_price)})`;
          cpSel.appendChild(opt3);
        }
      });
      if (cpSel && cpPrevVal) cpSel.value = cpPrevVal;
    } catch (e) {}
  }

  function editStoreProduct(p) {
    document.getElementById('store-item-id').value = p.id;
    document.getElementById('store-title').value = dec()(p.title);
    document.getElementById('store-category').value = p.category;
    document.getElementById('store-price').value = p.original_price;
    document.getElementById('store-sale-price').value = p.sale_price < p.original_price ? p.sale_price : '';
    document.getElementById('store-thumbnail').value = p.thumbnail || '';
    document.getElementById('store-tech').value = p.tech_stack || '';
    document.getElementById('store-desc').value = dec()(p.description || '');
    document.getElementById('store-source-link').value = p.source_code_link || '';
    document.getElementById('store-guide-link').value = p.guide_link || '';
    document.getElementById('store-demo-link').value = p.demo_url || '';
    document.getElementById('store-badge').value = p.badge_text || '';
    document.getElementById('store-version').value = p.version || '1.0';
    document.getElementById('store-is-public').checked = Boolean(p.is_public);
    const thumbClean = (p.thumbnail || '').trim();
    storeGalleryItems = (Array.isArray(p.gallery) ? p.gallery : [])
      .filter(g => g && g.url && g.url !== thumbClean)
      .map(g => ({ media_type: g.media_type === 'video' ? 'video' : 'image', url: g.url }));
    renderStoreGalleryList();
    document.getElementById('store-form-title').textContent = 'Edit Store Product';
    document.getElementById('store-submit-btn').textContent = 'Update Product';
    document.getElementById('store-cancel-btn').style.display = 'inline-flex';
    document.getElementById('store-product-form').scrollIntoView({ behavior: 'smooth' });
  }

  function resetStoreForm() {
    document.getElementById('store-item-id').value = '';
    document.getElementById('store-product-form').reset();
    document.getElementById('store-is-public').checked = true;
    document.getElementById('store-version').value = '1.0';
    storeGalleryItems = [];
    renderStoreGalleryList();
    document.getElementById('store-form-title').textContent = 'Add Store Product';
    document.getElementById('store-submit-btn').textContent = 'Save Product';
    document.getElementById('store-cancel-btn').style.display = 'none';
  }

  function renderStoreGalleryList() {
    const box = document.getElementById('store-gallery-list');
    if (!box) return;
    if (!storeGalleryItems.length) {
      box.innerHTML = '<span style="font-size:0.78rem;color:var(--muted);">No extra gallery slides yet (only primary thumbnail shown).</span>';
      return;
    }
    box.innerHTML = '';
    storeGalleryItems.forEach((g, idx) => {
      const chip = document.createElement('div');
      chip.style.cssText = 'width:118px;background:var(--surface);border:1px solid var(--border);border-radius:10px;overflow:hidden;display:flex;flex-direction:column;';
      const thumbHtml = window.VRoyals.buildMediaElementHtml(g, { alt: `Slide ${idx + 1}` });
      chip.innerHTML = `
        <div style="height:68px;overflow:hidden;background:#050508;">${thumbHtml}</div>
        <div style="display:flex;justify-content:space-between;align-items:center;padding:0.25rem 0.4rem;">
          <span class="mono" style="font-size:0.65rem;color:var(--muted);">${g.media_type === 'video' ? 'VIDEO' : 'IMG'} #${idx + 1}</span>
          <button type="button" class="sg-del" style="background:none;border:none;color:#fca5a5;font-size:0.8rem;cursor:pointer;">✕</button>
        </div>`;
      chip.querySelector('.sg-del').addEventListener('click', () => {
        storeGalleryItems.splice(idx, 1);
        renderStoreGalleryList();
      });
      box.appendChild(chip);
    });
  }

  async function deleteStoreProduct(id, title) {
    if (!confirm(`Delete "${dec()(title)}" from the store catalog?`)) return;
    const r = await fetch(`/api/admin/store/delete/${encodeURIComponent(id)}`, { method: 'POST' });
    const d = await r.json();
    if (r.ok && d.success) {
      toast('Product deleted.', 'success');
      loadStore();
      loadAnalytics();
    } else toast(d.error || 'Delete failed', 'error');
  }

  // ── 5. SERVICE PRICING ──
  async function loadPricing() {
    try {
      const resp = await fetch('/api/admin/pricing');
      if (!resp.ok) return;
      pricingList = await resp.json();
      const tbody = document.getElementById('pricing-tbody');
      tbody.innerHTML = '';

      pricingList.forEach(p => {
        const tr = document.createElement('tr');
        tr.dataset.pid = p.id;
        tr.innerHTML = `
          <td><input type="text" class="c-inline-input pr-name" value="${esc()(p.service_name)}" style="min-width:170px;"/></td>
          <td>
            <select class="c-inline-input pr-cat" style="width:140px;">
              ${['web','project','cybersecurity'].map(c => `<option value="${c}" ${p.category === c ? 'selected' : ''}>${c.toUpperCase()}</option>`).join('')}
            </select>
          </td>
          <td><input type="number" step="0.01" class="c-inline-input pr-base" value="${p.base_price}" style="width:105px;"/></td>
          <td><input type="number" step="0.01" class="c-inline-input pr-sale" value="${p.sale_price ?? ''}" placeholder="None" style="width:105px;"/></td>
          <td><input type="text" class="c-inline-input pr-del" value="${esc()(p.delivery_time || '')}" placeholder="e.g. 5 Days" style="width:120px;"/></td>
          <td><input type="checkbox" class="pr-active" ${p.is_active !== false ? 'checked' : ''} style="width:18px;height:18px;accent-color:var(--accent);"/></td>
          <td>
            <div style="display:flex;align-items:center;gap:0.45rem;">
              <button type="button" class="btn btn-primary btn-sm pr-save-btn">Save</button>
              <button type="button" class="btn btn-danger btn-sm pr-del-btn">Del</button>
            </div>
          </td>`;
        tr.querySelector('.pr-save-btn').addEventListener('click', () => saveSinglePrice(tr, p.id));
        tr.querySelector('.pr-del-btn').addEventListener('click', () => deletePricing(p.id, p.service_name));
        tbody.appendChild(tr);
      });
    } catch (e) {}
  }

  async function saveSinglePrice(tr, id) {
    const payload = {
      id,
      service_name: tr.querySelector('.pr-name').value.trim(),
      category: tr.querySelector('.pr-cat').value,
      base_price: parseFloat(tr.querySelector('.pr-base').value),
      sale_price: tr.querySelector('.pr-sale').value ? parseFloat(tr.querySelector('.pr-sale').value) : '',
      delivery_time: tr.querySelector('.pr-del').value.trim(),
      is_active: tr.querySelector('.pr-active').checked,
    };
    const r = await fetch('/api/admin/pricing/update', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    const d = await r.json();
    toast(r.ok && d.success ? 'Service pricing saved!' : (d.error || 'Update failed'), r.ok && d.success ? 'success' : 'error');
  }

  async function updateAllPrices() {
    const updates = [];
    document.querySelectorAll('#pricing-tbody tr[data-pid]').forEach(tr => {
      updates.push({
        id: Number(tr.dataset.pid),
        service_name: tr.querySelector('.pr-name').value.trim(),
        category: tr.querySelector('.pr-cat').value,
        base_price: parseFloat(tr.querySelector('.pr-base').value),
        sale_price: tr.querySelector('.pr-sale').value ? parseFloat(tr.querySelector('.pr-sale').value) : '',
        delivery_time: tr.querySelector('.pr-del').value.trim(),
        is_active: tr.querySelector('.pr-active').checked,
      });
    });
    const r = await fetch('/api/admin/pricing/batch-update', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(updates)
    });
    const d = await r.json();
    toast(r.ok && d.success ? 'All pricing updated!' : (d.error || 'Batch update failed'), r.ok && d.success ? 'success' : 'error');
  }

  function addNewPriceRow() {
    const tbody = document.getElementById('pricing-tbody');
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><input type="text" class="c-inline-input np-name" placeholder="New Service Name"/></td>
      <td><select class="c-inline-input np-cat"><option value="web">WEB</option><option value="project">PROJECT</option><option value="cybersecurity">CYBERSECURITY</option></select></td>
      <td><input type="number" class="c-inline-input np-base" placeholder="Base"/></td>
      <td><input type="number" class="c-inline-input np-sale" placeholder="Sale"/></td>
      <td><input type="text" class="c-inline-input np-del" placeholder="5 Days"/></td>
      <td>—</td>
      <td>
        <div style="display:flex;gap:0.4rem;">
          <button type="button" class="btn btn-primary btn-sm np-save">Add</button>
          <button type="button" class="btn btn-ghost btn-sm np-cancel">✕</button>
        </div>
      </td>`;
    tr.querySelector('.np-cancel').addEventListener('click', () => tr.remove());
    tr.querySelector('.np-save').addEventListener('click', async () => {
      const r = await fetch('/api/admin/pricing/add', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          service_name: tr.querySelector('.np-name').value.trim(),
          category: tr.querySelector('.np-cat').value,
          base_price: parseFloat(tr.querySelector('.np-base').value),
          sale_price: tr.querySelector('.np-sale').value ? parseFloat(tr.querySelector('.np-sale').value) : '',
          delivery_time: tr.querySelector('.np-del').value.trim(),
        })
      });
      const d = await r.json();
      if (r.ok && d.success) { toast('Service added!', 'success'); loadPricing(); }
      else toast(d.error || 'Failed to add service', 'error');
    });
    tbody.prepend(tr);
  }

  async function deletePricing(id, name) {
    if (!confirm(`Delete service "${dec()(name)}"?`)) return;
    const r = await fetch(`/api/admin/pricing/delete/${id}`, { method: 'POST' });
    if (r.ok) { toast('Service deleted.', 'success'); loadPricing(); }
  }

  // ── 6. VAULT ACCESS & USERS ──
  async function loadUsers() {
    try {
      const resp = await fetch('/api/admin/users');
      if (!resp.ok) return;
      usersList = await resp.json();

      const accessSel = document.getElementById('access-user');
      const moSel = document.getElementById('mo-user');
      accessSel.innerHTML = '<option value="">-- Choose User --</option>';
      moSel.innerHTML = '<option value="">-- Select Registered Client --</option>';
      usersList.forEach(u => {
        const opt = document.createElement('option');
        opt.value = u.id;
        opt.textContent = `${u.email} (${dec()(u.full_name || 'User')})`;
        accessSel.appendChild(opt);
        moSel.appendChild(opt.cloneNode(true));
      });
      if (isAdmin) renderUsersTable();
    } catch (e) {}
  }

  async function loadAccessGrants() {
    try {
      const resp = await fetch('/api/admin/access');
      if (!resp.ok) return;
      const grants = await resp.json();
      const tbody = document.getElementById('access-tbody');
      tbody.innerHTML = '';
      if (!grants.length) {
        tbody.innerHTML = '<tr><td colspan="5" style="text-align:center;color:var(--muted);">No vault access grants yet.</td></tr>';
        return;
      }
      grants.forEach(g => {
        const tr = document.createElement('tr');
        tr.innerHTML = `
          <td><div style="font-weight:600;">${esc()(g.full_name || 'User')}</div><div style="font-size:0.75rem;color:var(--muted);">${esc()(g.email)}</div></td>
          <td><span class="badge badge-gold">${esc()(g.title)}</span></td>
          <td>
            <div style="display:flex;gap:0.65rem;font-size:0.82rem;align-items:center;flex-wrap:wrap;">
              ${(g.drive_link || '').startsWith('github://')
                ? `<span class="badge badge-gold" title="${esc()(g.drive_link)}">GITHUB ASSET</span>`
                : `<a href="${esc()(window.VRoyals.safeUrl(g.drive_link))}" target="_blank" rel="noopener noreferrer" style="color:var(--accent);text-decoration:underline;">Legacy Link ↗</a>`}
              ${g.guide_link
                ? ((g.guide_link || '').startsWith('github://')
                  ? `<span class="badge badge-muted" title="${esc()(g.guide_link)}">GUIDE ASSET</span>`
                  : `<a href="${esc()(window.VRoyals.safeUrl(g.guide_link))}" target="_blank" rel="noopener noreferrer" style="color:var(--accent2);text-decoration:underline;">Guide ↗</a>`)
                : ''}
            </div>
          </td>
          <td class="mono" style="font-size:0.78rem;">${g.created_at ? new Date(g.created_at).toLocaleDateString() : '-'}</td>
          <td><button type="button" class="btn btn-danger btn-sm acc-revoke-btn">Revoke</button></td>`;
        tr.querySelector('.acc-revoke-btn').addEventListener('click', async () => {
          if (!confirm(`Revoke access to "${dec()(g.title)}" for ${g.email}?`)) return;
          const r = await fetch(`/api/admin/access/revoke/${g.id}`, { method: 'POST' });
          if (r.ok) { toast('Access revoked.', 'success'); loadAccessGrants(); }
        });
        tbody.appendChild(tr);
      });
    } catch (e) {}
  }

  // ── 7. COUPONS ──
  async function loadCoupons() {
    try {
      const resp = await fetch('/api/manage/coupons');
      if (!resp.ok) return;
      const coupons = await resp.json();
      const tbody = document.getElementById('coupons-tbody');
      tbody.innerHTML = '';
      if (!coupons.length) {
        tbody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--muted);">No promo coupons created yet.</td></tr>';
        return;
      }
      coupons.forEach(c => {
        const expText = c.expires_at ? new Date(c.expires_at).toLocaleString() : 'No expiry';
        const scopeBadge = c.applicable_product_title
          ? `<span class="badge badge-gold">Only: ${esc()(c.applicable_product_title)}</span>`
          : '<span class="badge badge-muted">All Products</span>';
        const tr = document.createElement('tr');
        tr.innerHTML = `
          <td>
            <div class="mono text-accent" style="font-weight:700;">${esc()(c.code)}</div>
            ${c.promo_title ? `<div style="font-size:0.76rem;font-weight:600;margin-top:2px;">${esc()(c.promo_title)}</div>` : ''}
            ${c.promo_message ? `<div style="font-size:0.72rem;color:var(--muted);max-width:220px;white-space:normal;">${esc()(c.promo_message)}</div>` : ''}
          </td>
          <td class="mono">${c.discount_type === 'percent' ? `${c.discount_value}%` : fmtMoney(c.discount_value)}</td>
          <td>${scopeBadge}</td>
          <td class="mono">${fmtMoney(c.min_order_amount)}<div style="font-size:0.7rem;color:var(--muted);">${esc()(expText)}</div></td>
          <td class="mono">${c.used_count} / ${c.max_uses === 0 ? '∞' : c.max_uses}</td>
          <td>
            <span class="badge ${c.is_active ? 'badge-green' : 'badge-muted'}">${c.is_active ? 'ACTIVE' : 'INACTIVE'}</span>
            ${c.is_featured ? '<div style="margin-top:4px;"><span class="badge badge-gold">SHOWCASE</span></div>' : ''}
          </td>
          <td>
            <div style="display:flex;gap:0.4rem;">
              <button type="button" class="btn btn-ghost btn-sm cp-edit-btn">Edit</button>
              <button type="button" class="btn btn-danger btn-sm cp-del-btn">Delete</button>
            </div>
          </td>`;
        tr.querySelector('.cp-edit-btn').addEventListener('click', () => {
          document.getElementById('cp-code').value = c.code;
          document.getElementById('cp-type').value = c.discount_type;
          document.getElementById('cp-value').value = c.discount_value;
          document.getElementById('cp-min').value = c.min_order_amount || 0;
          document.getElementById('cp-max').value = c.max_uses || 0;
          document.getElementById('cp-exp').value = c.expires_at ? c.expires_at.slice(0, 16) : '';
          if (document.getElementById('cp-product')) document.getElementById('cp-product').value = c.applicable_product_id || '';
          if (document.getElementById('cp-title')) document.getElementById('cp-title').value = dec()(c.promo_title || '');
          if (document.getElementById('cp-message')) document.getElementById('cp-message').value = dec()(c.promo_message || '');
          if (document.getElementById('cp-featured')) document.getElementById('cp-featured').checked = c.is_featured !== false;
          document.getElementById('coupon-form').scrollIntoView({ behavior: 'smooth' });
        });
        tr.querySelector('.cp-del-btn').addEventListener('click', async () => {
          const r = await fetch(`/api/manage/coupons/delete/${c.id}`, { method: 'POST' });
          if (r.ok) { toast('Coupon deleted.', 'success'); loadCoupons(); if (isAdmin) loadBroadcastOverview(); }
        });
        tbody.appendChild(tr);
      });
    } catch (e) {}
  }

  // ── 8. REVIEWS ──
  async function loadReviews() {
    try {
      const resp = await fetch('/api/manage/reviews');
      if (!resp.ok) return;
      const reviews = await resp.json();
      const tbody = document.getElementById('reviews-tbody');
      tbody.innerHTML = '';
      if (!reviews.length) {
        tbody.innerHTML = '<tr><td colspan="6" style="text-align:center;color:var(--muted);">No reviews submitted yet.</td></tr>';
        return;
      }
      reviews.forEach(r => {
        const tr = document.createElement('tr');
        tr.innerHTML = `
          <td style="font-weight:600;">${esc()(r.user_name || 'Client')}</td>
          <td><span class="badge badge-gold">${esc()(r.item_name || 'Studio')}</span></td>
          <td style="max-width:300px;white-space:normal;"><span class="text-accent">${'★'.repeat(r.rating || 5)}</span> · <span style="color:var(--muted);">${esc()(r.comment)}</span></td>
          <td><button type="button" class="btn btn-ghost btn-sm rev-app-btn">${r.is_approved !== false ? '✓ Approved' : 'Hidden'}</button></td>
          <td><button type="button" class="btn btn-ghost btn-sm rev-feat-btn">${r.is_featured ? '★ Featured' : 'Standard'}</button></td>
          <td><button type="button" class="btn btn-danger btn-sm rev-del-btn">Delete</button></td>`;
        tr.querySelector('.rev-app-btn').addEventListener('click', async () => {
          await fetch(`/api/manage/reviews/${r.id}/toggle`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ field: 'is_approved' }) });
          loadReviews();
        });
        tr.querySelector('.rev-feat-btn').addEventListener('click', async () => {
          await fetch(`/api/manage/reviews/${r.id}/toggle`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ field: 'is_featured' }) });
          loadReviews();
        });
        tr.querySelector('.rev-del-btn').addEventListener('click', async () => {
          if (!confirm('Delete this review permanently?')) return;
          await fetch(`/api/manage/reviews/${r.id}/delete`, { method: 'POST' });
          loadReviews();
        });
        tbody.appendChild(tr);
      });
    } catch (e) {}
  }

  // ── 9. ADMIN: TEAM & ROLES ──
  function renderUsersTable() {
    const tbody = document.getElementById('users-tbody');
    if (!tbody) return;
    const q = (document.getElementById('users-search')?.value || '').toLowerCase().trim();
    const list = usersList.filter(u => !q || (u.email || '').toLowerCase().includes(q) || (u.full_name || '').toLowerCase().includes(q));
    tbody.innerHTML = '';
    list.forEach(u => {
      const rCls = u.role === 'admin' ? 'badge-gold' : u.role === 'manager' ? 'badge-orange' : 'badge-muted';
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td><div style="font-weight:600;">${esc()(u.full_name || 'User')}</div><div style="font-size:0.76rem;color:var(--muted);">${esc()(u.email)}</div></td>
        <td><span class="badge ${rCls}">${esc()((u.role || 'user').toUpperCase())}</span></td>
        <td><span class="badge ${u.is_active ? 'badge-green' : 'badge-red'}">${u.is_active ? 'ACTIVE' : 'SUSPENDED'}</span></td>
        <td><span class="badge ${u.email_subscribed !== false ? 'badge-green' : 'badge-muted'}">${u.email_subscribed !== false ? 'SUBSCRIBED' : 'UNSUBSCRIBED'}</span></td>
        <td class="mono" style="font-size:0.75rem;">${u.last_login_at ? new Date(u.last_login_at).toLocaleDateString() : 'Never'}</td>
        <td>
          <div style="display:flex;gap:0.4rem;align-items:center;flex-wrap:wrap;">
            <select class="c-inline-input usr-role-sel" style="width:110px;padding:0.35rem;font-size:0.78rem;">
              <option value="user" ${u.role === 'user' ? 'selected' : ''}>User</option>
              <option value="manager" ${u.role === 'manager' ? 'selected' : ''}>Manager</option>
              <option value="admin" ${u.role === 'admin' ? 'selected' : ''}>Admin</option>
            </select>
            <button type="button" class="btn btn-ghost btn-sm usr-toggle-btn">${u.is_active ? 'Suspend' : 'Activate'}</button>
            <button type="button" class="btn btn-ghost btn-sm usr-pw-btn">Set PW</button>
          </div>
        </td>`;
      tr.querySelector('.usr-role-sel').addEventListener('change', async ev => {
        const r = await fetch(`/api/admin/users/${u.id}/role`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ role: ev.target.value, is_active: u.is_active })
        });
        const d = await r.json();
        toast(r.ok ? 'User role updated.' : (d.error || 'Error'), r.ok ? 'success' : 'error');
        loadUsers();
      });
      tr.querySelector('.usr-toggle-btn').addEventListener('click', async () => {
        const r = await fetch(`/api/admin/users/${u.id}/role`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ role: u.role, is_active: !u.is_active })
        });
        const d = await r.json();
        toast(r.ok ? 'Account status updated.' : (d.error || 'Error'), r.ok ? 'success' : 'error');
        loadUsers();
      });
      tr.querySelector('.usr-pw-btn').addEventListener('click', async () => {
        const pw = prompt(`Set new password for ${u.email} (min 8 chars, include letters + digits):`);
        if (!pw) return;
        const r = await fetch(`/api/admin/users/${u.id}/reset-password`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ password: pw })
        });
        const d = await r.json();
        toast(r.ok ? 'Password updated!' : (d.error || 'Failed'), r.ok ? 'success' : 'error');
      });
      tbody.appendChild(tr);
    });
  }

  // ── 10. ADMIN: SITE CONFIGURATIONS ──
  async function loadConfigs() {
    try {
      const resp = await fetch('/api/admin/configs');
      if (!resp.ok) return;
      configsList = await resp.json();
      const wrap = document.getElementById('configs-container');
      wrap.innerHTML = '';

      const byCat = {};
      configsList.forEach(c => {
        const cat = (c.category || 'general').toUpperCase();
        byCat[cat] = byCat[cat] || [];
        byCat[cat].push(c);
      });

      Object.entries(byCat).forEach(([cat, items]) => {
        const card = document.createElement('div');
        card.className = 'panel-card';
        card.style.marginBottom = '0';
        card.innerHTML = `<h4 style="margin-bottom:1rem;color:var(--accent);font-family:var(--font-mono);font-size:0.82rem;letter-spacing:0.12em;">${esc()(cat)} SETTINGS</h4><div class="config-group-grid"></div>`;
        const grid = card.querySelector('.config-group-grid');
        items.forEach(item => {
          const field = document.createElement('div');
          field.className = 'c-field';
          let control = '';
          if (item.value_type === 'boolean') {
            const checked = String(item.value).toLowerCase() === 'true';
            control = `
              <label style="display:flex;align-items:center;gap:0.55rem;cursor:pointer;padding:0.45rem 0;text-transform:none;font-family:var(--font-body);font-size:0.92rem;color:var(--text);">
                <input type="checkbox" class="cfg-input" data-key="${esc()(item.key)}" data-type="boolean" ${checked ? 'checked' : ''} style="width:18px;height:18px;accent-color:var(--accent);"/>
                <span>Enabled</span>
              </label>`;
          } else if (item.value_type === 'number') {
            control = `<input type="number" step="0.01" class="cfg-input" data-key="${esc()(item.key)}" data-type="number" value="${esc()(item.value)}"/>`;
          } else if ((item.value || '').length > 90 || item.key.includes('bio') || item.key.includes('subheadline')) {
            control = `<textarea rows="2" class="cfg-input" data-key="${esc()(item.key)}" data-type="string">${esc()(item.value)}</textarea>`;
          } else {
            control = `<input type="text" class="cfg-input" data-key="${esc()(item.key)}" data-type="string" value="${esc()(item.value)}"/>`;
          }
          field.innerHTML = `
            <label>${esc()(item.label)}</label>
            ${control}
            <span style="font-size:0.74rem;color:var(--muted);">${esc()(item.description)}</span>`;
          grid.appendChild(field);
        });
        wrap.appendChild(card);
      });
    } catch (e) {}
  }

  async function saveAllConfigs() {
    clearTimeout(cfgAutoSaveTimer);
    cfgPendingChanges = {};
    const payload = {};
    document.querySelectorAll('.cfg-input').forEach(el => {
      const k = el.dataset.key;
      payload[k] = el.dataset.type === 'boolean' ? el.checked : el.value;
    });
    const r = await fetch('/api/admin/configs/update', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    const d = await r.json();
    if (r.ok && d.success) {
      toast('Site configurations saved & applied!', 'success');
      if (payload.currency_symbol) currencySymbol = payload.currency_symbol;
    } else toast(d.error || 'Failed to save configs', 'error');
  }

  // ── 11. ADMIN: SECURITY, EMAIL & AUDIT LOGS ──
  async function loadAuditLogs() {
    try {
      const resp = await fetch('/api/admin/audit-logs');
      if (!resp.ok) return;
      const rows = await resp.json();
      const tbody = document.getElementById('audit-logs-tbody');
      tbody.innerHTML = rows.length ? rows.map(r => `
        <tr>
          <td><div style="font-weight:600;">${esc()(r.actor_email)}</div><div class="mono" style="font-size:0.7rem;color:var(--muted);">${esc()(r.actor_role)}</div></td>
          <td><span class="badge badge-gold">${esc()(r.action)}</span></td>
          <td class="mono" style="font-size:0.78rem;">${esc()(r.target_type)} ${r.target_id ? '#' + esc()(r.target_id) : ''}</td>
          <td style="max-width:260px;white-space:normal;font-size:0.8rem;color:var(--muted);">${esc()(r.details)}</td>
          <td class="mono" style="font-size:0.75rem;">${esc()(r.ip_address)}</td>
          <td class="mono" style="font-size:0.74rem;">${r.created_at ? new Date(r.created_at).toLocaleString() : '-'}</td>
        </tr>`).join('') : '<tr><td colspan="6" style="text-align:center;color:var(--muted);">No audit logs yet.</td></tr>';
    } catch (e) {}
  }

  async function loadEmailLogs() {
    try {
      const resp = await fetch('/api/admin/email-logs');
      if (!resp.ok) return;
      const rows = await resp.json();
      const tbody = document.getElementById('email-logs-tbody');
      tbody.innerHTML = rows.length ? rows.map(r => `
        <tr>
          <td style="font-weight:600;">${esc()(r.recipient)}</td>
          <td><span class="badge badge-muted">${esc()(r.email_type)}</span></td>
          <td>${esc()(r.subject)}</td>
          <td>
            <span class="badge ${r.status === 'sent' ? 'badge-green' : r.status === 'dev_mode' ? 'badge-gold' : 'badge-red'}">${esc()(r.status)}</span>
            ${r.error_message ? `<div style="font-size:0.72rem;color:#fca5a5;margin-top:0.2rem;">${esc()(r.error_message)}</div>` : ''}
          </td>
          <td class="mono" style="font-size:0.74rem;">${r.created_at ? new Date(r.created_at).toLocaleString() : '-'}</td>
        </tr>`).join('') : '<tr><td colspan="5" style="text-align:center;color:var(--muted);">No email activity logged yet.</td></tr>';
    } catch (e) {}
  }

  async function runSmtpTest() {
    const recipient = document.getElementById('smtp-test-email').value.trim();
    const resEl = document.getElementById('smtp-test-result');
    resEl.textContent = 'Testing SMTP handshake...';
    resEl.style.color = 'var(--muted)';
    const r = await fetch('/api/admin/smtp-test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ recipient })
    });
    const d = await r.json();
    resEl.textContent = r.ok ? d.message : (d.error || 'SMTP failed');
    resEl.style.color = r.ok ? 'var(--green)' : '#f87171';
    loadEmailLogs();
  }

  async function checkDbHealth() {
    const el = document.getElementById('db-health-result');
    const r = await fetch('/api/db-status');
    const d = await r.json();
    el.textContent = `${d.status.toUpperCase()}: ${d.message}`;
    el.style.color = r.ok ? 'var(--green)' : '#f87171';
  }

  async function clearServerCache() {
    const r = await fetch('/api/admin/cache/clear', { method: 'POST' });
    const d = await r.json();
    toast(d.message || 'Cache cleared', r.ok ? 'success' : 'error');
  }

  // ── 12. ADMIN: EMAIL BROADCAST STUDIO ──
  const BROADCAST_PRESETS = {
    feature_update: {
      type: 'feature_update',
      subject: 'New on V Royals Studio: Instant Client Vault & Spotlight Search',
      headline: 'Faster Vault Downloads & Global Search Are Live',
      promo: '',
      message: 'We just rolled out major upgrades across V Royals Studio — including instant Spotlight Search (⌘K), faster PostgreSQL Vault syncing, and improved invoice delivery.\n\nSign in anytime to explore the new experience and manage your builds seamlessly.',
      ctaLabel: 'Explore What’s New →',
      ctaUrl: '/index.html',
    },
    promo_offer: {
      type: 'promo_offer',
      subject: 'Member Exclusive: Unlock Special Savings on Store Source Kits',
      headline: 'Claim Your Limited-Time Studio Discount',
      promo: 'FIRST_ACTIVE',
      message: 'As a registered V Royals Studio member, use your exclusive promo code below at checkout to save on production source code kits and security toolkits.\n\nInstant repository access and verified email invoices are included with every order.',
      ctaLabel: 'Redeem at Project Store →',
      ctaUrl: '/projects.html',
    },
    product_launch: {
      type: 'product_launch',
      subject: 'Just Dropped: New Production Source Code & Security Kit',
      headline: 'Fresh Engineering Kit Now Available in Store',
      promo: '',
      message: 'A brand-new production architecture kit has just been added to the V Royals Studio Store — complete with hardened PostgreSQL schema, setup documentation, and instant Vault unlock.\n\nTake a look inside the store before launch pricing ends.',
      ctaLabel: 'View New Release →',
      ctaUrl: '/projects.html',
    },
  };

  async function loadBroadcastOverview() {
    try {
      const resp = await fetch('/api/admin/broadcast/overview');
      if (!resp.ok) return;
      broadcastData = await resp.json();
      renderBroadcastStats();
      populateBroadcastCoupons();
      renderBroadcastHistory();
      renderBroadcastPreview();
    } catch (e) {}
  }

  function renderBroadcastStats() {
    const s = broadcastData.stats || {};
    const grid = document.getElementById('broadcast-kpi-grid');
    if (grid) {
      const cards = [
        { label: 'Active Subscribers', val: String(s.subscribed_all || 0), sub: `Out of ${s.total_active_users || 0} active accounts`, accent: true },
        { label: 'Unsubscribed (Suppressed)', val: String(s.unsubscribed_count || 0), sub: 'Strictly excluded from promos' },
        { label: 'Subscribed Clients', val: String(s.clients_subscribed || 0), sub: 'Registered client accounts' },
        { label: 'Subscribed Buyers', val: String(s.buyers_subscribed || 0), sub: `Prospects: ${s.non_buyers_subscribed || 0}` },
      ];
      grid.innerHTML = cards.map(c => `
        <div class="kpi-card">
          <span class="kpi-label">${esc()(c.label)}</span>
          <span class="kpi-val ${c.accent ? 'text-accent' : ''}">${esc()(c.val)}</span>
          <span class="kpi-sub">${esc()(c.sub)}</span>
        </div>`).join('');
    }
    updateAudienceTargetCount();
  }

  function getSelectedAudienceCount() {
    const s = broadcastData.stats || {};
    const aud = document.getElementById('bc-audience')?.value || 'all_subscribed';
    if (aud === 'clients_only') return s.clients_subscribed || 0;
    if (aud === 'buyers_only') return s.buyers_subscribed || 0;
    if (aud === 'non_buyers_only') return s.non_buyers_subscribed || 0;
    return s.subscribed_all || 0;
  }

  function updateAudienceTargetCount() {
    const el = document.getElementById('bc-target-preview');
    if (!el) return;
    const target = getSelectedAudienceCount();
    const skipped = (broadcastData.stats || {}).unsubscribed_count || 0;
    el.textContent = `Will deliver to ${target} subscribed user(s) · ${skipped} unsubscribed suppressed`;
  }

  function populateBroadcastCoupons() {
    const sel = document.getElementById('bc-coupon-select');
    if (!sel) return;
    const curVal = sel.value;
    const coupons = broadcastData.coupons || [];
    sel.innerHTML = '<option value="">-- No Promo Code --</option>' + coupons.map(c => {
      const disc = c.discount_type === 'percent' ? `${c.discount_value}% OFF` : `${currencySymbol}${c.discount_value} OFF`;
      return `<option value="${esc()(c.code)}">${esc()(c.code)} (${esc()(disc)})</option>`;
    }).join('');
    if (curVal && coupons.some(c => c.code === curVal)) sel.value = curVal;
  }

  function applyBroadcastPreset(key) {
    const p = BROADCAST_PRESETS[key];
    if (!p) return;
    document.getElementById('bc-type').value = p.type;
    document.getElementById('bc-subject').value = p.subject;
    document.getElementById('bc-headline').value = p.headline;
    document.getElementById('bc-message').value = p.message;
    document.getElementById('bc-cta-label').value = p.ctaLabel;
    document.getElementById('bc-cta-url').value = p.ctaUrl;
    const firstCoupon = (broadcastData.coupons || [])[0];
    const promoCode = p.promo === 'FIRST_ACTIVE' ? (firstCoupon ? firstCoupon.code : '') : p.promo;
    document.getElementById('bc-promo-code').value = promoCode;
    const sel = document.getElementById('bc-coupon-select');
    if (sel) sel.value = promoCode || '';
    renderBroadcastPreview();
  }

  function renderBroadcastPreview() {
    const box = document.getElementById('bc-live-preview');
    if (!box) return;
    const typeMap = {
      feature_update: 'New Feature Release',
      promo_offer: 'Exclusive Member Offer',
      product_launch: 'New Vault Release',
      announcement: 'Studio Update',
    };
    const ctype = document.getElementById('bc-type')?.value || 'announcement';
    const headline = document.getElementById('bc-headline')?.value.trim() || 'V Royals Studio Update';
    const rawMsg = document.getElementById('bc-message')?.value.trim() || 'Your feature update or promo announcement preview will appear here...';
    const promoCode = (document.getElementById('bc-promo-code')?.value || '').trim().toUpperCase();
    const ctaLabel = document.getElementById('bc-cta-label')?.value.trim();
    const couponMatch = (broadcastData.coupons || []).find(c => (c.code || '').toUpperCase() === promoCode);
    const discLabel = couponMatch
      ? (couponMatch.discount_type === 'percent' ? `${couponMatch.discount_value}% OFF` : `${currencySymbol}${couponMatch.discount_value} OFF`)
      : '';

    const msgParas = rawMsg.split(/\n\n+/).map(p => `<p style="margin:0 0 10px;">${esc()(p).replace(/\n/g, '<br>')}</p>`).join('');
    const promoBlock = promoCode ? `
      <div style="margin:14px 0;padding:12px 14px;background:#141420;border:1px solid rgba(245,197,24,0.45);border-radius:12px;text-align:center;">
        <div style="font-size:10px;letter-spacing:0.18em;text-transform:uppercase;color:#8a8a9a;">Exclusive Promo Code</div>
        <div style="font-family:var(--font-mono);font-size:1.2rem;font-weight:700;letter-spacing:0.15em;color:#f5c518;margin-top:4px;">${esc()(promoCode)}</div>
        ${discLabel ? `<div style="font-size:0.78rem;color:#22c55e;font-weight:700;margin-top:3px;">${esc()(discLabel)}</div>` : ''}
      </div>` : '';
    const ctaBlock = ctaLabel ? `
      <div style="text-align:center;margin:16px 0 4px;">
        <span style="display:inline-block;background:linear-gradient(135deg,#f5c518 0%,#ff6b2c 100%);color:#050508;font-weight:700;padding:9px 20px;border-radius:999px;font-size:0.8rem;">${esc()(ctaLabel)}</span>
      </div>` : '';

    box.innerHTML = `
      <div style="height:3px;background:linear-gradient(90deg,#f5c518,#ff6b2c);"></div>
      <div style="padding:1.35rem 1.25rem;background:#0d0d14;">
        <div style="text-align:center;margin-bottom:1rem;">
          <div style="font-size:0.95rem;font-weight:700;letter-spacing:0.06em;text-transform:uppercase;">V <span style="color:#f5c518;">Royals</span> Studio</div>
          <div style="font-size:0.65rem;letter-spacing:0.2em;text-transform:uppercase;color:#8a8a9a;margin-top:3px;">${esc()(typeMap[ctype] || 'Studio Update')}</div>
        </div>
        <h4 style="margin:0 0 10px;font-size:1.05rem;">${esc()(headline)}</h4>
        <div style="font-size:0.82rem;line-height:1.6;color:#c7c7d1;">
          <p style="margin:0 0 10px;">Hi Member,</p>
          ${msgParas}
          ${promoBlock}
        </div>
        ${ctaBlock}
        <div style="height:1px;background:rgba(255,255,255,0.08);margin:16px 0 12px;"></div>
        <div style="text-align:center;font-size:0.7rem;color:#6c6c7c;line-height:1.55;">
          You received this email because you are subscribed to V Royals Studio updates.<br>
          Support Instagram: <span style="color:#f5c518;">@veerapandi_cybersecurity</span><br>
          <span style="text-decoration:underline;">Manage Email Preferences</span> · <span style="color:#f5c518;text-decoration:underline;">Unsubscribe</span>
        </div>
      </div>`;
  }

  function renderBroadcastHistory() {
    const tbody = document.getElementById('broadcast-history-tbody');
    if (!tbody) return;
    const rows = broadcastData.campaigns || [];
    tbody.innerHTML = rows.length ? rows.map(c => `
      <tr>
        <td class="mono" style="font-size:0.75rem;">${c.created_at ? new Date(c.created_at).toLocaleString() : '-'}</td>
        <td><span class="badge badge-gold">${esc()((c.campaign_type || '').replace('_', ' ').toUpperCase())}</span></td>
        <td>
          <div style="font-weight:600;">${esc()(c.subject)}</div>
          <div style="font-size:0.75rem;color:var(--muted);">${esc()(c.headline)}</div>
        </td>
        <td>${c.promo_code ? `<span class="badge badge-green">${esc()(c.promo_code)}</span>` : '<span style="color:var(--muted);">-</span>'}</td>
        <td><span class="badge badge-muted">${esc()(c.audience_filter)}</span></td>
        <td>
          <span class="badge badge-green">${c.sent_count}/${c.target_count} sent</span>
          ${c.failed_count ? `<span class="badge badge-red">${c.failed_count} failed</span>` : ''}
          <div style="font-size:0.72rem;color:var(--muted);margin-top:0.2rem;">${c.skipped_unsubscribed} unsubscribed skipped</div>
        </td>
      </tr>`).join('') : '<tr><td colspan="6" style="text-align:center;color:var(--muted);">No broadcast campaigns sent yet.</td></tr>';
  }

  function readBroadcastPayload() {
    return {
      campaign_type: document.getElementById('bc-type').value,
      audience_filter: document.getElementById('bc-audience').value,
      subject: document.getElementById('bc-subject').value.trim(),
      headline: document.getElementById('bc-headline').value.trim(),
      promo_code: document.getElementById('bc-promo-code').value.trim().toUpperCase(),
      message: document.getElementById('bc-message').value.trim(),
      cta_label: document.getElementById('bc-cta-label').value.trim(),
      cta_url: document.getElementById('bc-cta-url').value.trim(),
    };
  }

  // ── FORM SUBMISSIONS & LISTENERS ──
  function bindConsoleEvents() {
    document.querySelectorAll('.console-tab-btn').forEach(btn => {
      btn.addEventListener('click', () => switchTab(btn.dataset.tab));
    });
    document.getElementById('orders-search').addEventListener('input', renderOrdersTable);
    document.getElementById('orders-status-filter').addEventListener('change', renderOrdersTable);
    document.getElementById('inq-status-filter').addEventListener('change', renderInquiriesTable);
    document.getElementById('users-search')?.addEventListener('input', renderUsersTable);

    document.getElementById('access-project').addEventListener('change', e => {
      const p = storeProducts.find(item => dec()(item.title) === e.target.value);
      document.getElementById('access-link').value = p ? (p.source_code_link || '') : '';
      document.getElementById('access-guide-link').value = p ? (p.guide_link || '') : '';
    });

    document.getElementById('mo-product').addEventListener('change', e => {
      const p = storeProducts.find(item => item.id === e.target.value);
      if (p) {
        document.getElementById('mo-title').value = dec()(p.title);
        document.getElementById('mo-amount').value = Number(p.sale_price || 0).toFixed(0);
      }
    });

    document.getElementById('store-product-form').addEventListener('submit', async e => {
      e.preventDefault();
      const id = document.getElementById('store-item-id').value;
      const payload = {
        title: document.getElementById('store-title').value,
        category: document.getElementById('store-category').value,
        price: parseFloat(document.getElementById('store-price').value),
        sale_price: document.getElementById('store-sale-price').value ? parseFloat(document.getElementById('store-sale-price').value) : '',
        thumbnail_url: document.getElementById('store-thumbnail').value.trim(),
        tech_stack: document.getElementById('store-tech').value,
        description: document.getElementById('store-desc').value,
        source_code_link: document.getElementById('store-source-link').value,
        guide_link: document.getElementById('store-guide-link').value,
        demo_url: document.getElementById('store-demo-link').value,
        badge_text: document.getElementById('store-badge').value,
        version: document.getElementById('store-version').value,
        gallery: storeGalleryItems,
        is_public: document.getElementById('store-is-public').checked,
      };
      const url = id ? `/api/admin/store/update/${encodeURIComponent(id)}` : '/api/admin/store/add';
      const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
      const d = await r.json();
      if (r.ok && d.success) {
        toast(id ? 'Product updated!' : 'Product added!', 'success');
        resetStoreForm();
        loadStore();
        loadAnalytics();
      } else toast(d.error || 'Failed to save product', 'error');
    });

    document.getElementById('access-grant-form').addEventListener('submit', async e => {
      e.preventDefault();
      const r = await fetch('/api/admin/access/grant', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          user_id: parseInt(document.getElementById('access-user').value, 10),
          title: document.getElementById('access-project').value,
          drive_link: document.getElementById('access-link').value,
          guide_link: document.getElementById('access-guide-link').value,
          notify_email: document.getElementById('access-notify-email').checked,
        })
      });
      const d = await r.json();
      if (r.ok && d.success) {
        toast('Vault access granted!', 'success');
        e.target.reset();
        loadAccessGrants();
      } else toast(d.error || 'Grant failed', 'error');
    });

    document.getElementById('coupon-form').addEventListener('submit', async e => {
      e.preventDefault();
      const r = await fetch('/api/manage/coupons/save', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          code: document.getElementById('cp-code').value.trim(),
          discount_type: document.getElementById('cp-type').value,
          discount_value: parseFloat(document.getElementById('cp-value').value),
          min_order_amount: parseFloat(document.getElementById('cp-min').value || 0),
          max_uses: parseInt(document.getElementById('cp-max').value || 0, 10),
          expires_at: document.getElementById('cp-exp').value,
          applicable_product_id: document.getElementById('cp-product')?.value || '',
          promo_title: document.getElementById('cp-title')?.value.trim() || '',
          promo_message: document.getElementById('cp-message')?.value.trim() || '',
          is_featured: document.getElementById('cp-featured') ? document.getElementById('cp-featured').checked : true,
          is_active: true,
        })
      });
      const d = await r.json();
      if (r.ok && d.success) {
        toast('Promo code saved & synced to Storefront!', 'success');
        e.target.reset();
        if (document.getElementById('cp-featured')) document.getElementById('cp-featured').checked = true;
        loadCoupons();
        if (isAdmin) loadBroadcastOverview();
      } else toast(d.error || 'Failed to save coupon', 'error');
    });

    document.getElementById('inquiry-reply-form').addEventListener('submit', async e => {
      e.preventDefault();
      const id = document.getElementById('reply-inq-id').value;
      const btn = document.getElementById('reply-send-btn');
      btn.disabled = true;
      btn.textContent = 'Sending...';
      const r = await fetch(`/api/manage/inquiries/${id}/reply`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          subject: document.getElementById('reply-subject').value,
          message: document.getElementById('reply-message').value,
        })
      });
      const d = await r.json();
      btn.disabled = false;
      btn.textContent = 'Send Email Reply →';
      if (r.ok && d.success) {
        toast(d.message || 'Reply sent!', 'success');
        document.getElementById('reply-modal').classList.remove('open');
        loadInquiries();
      } else toast(d.error || 'Email failed', 'error');
    });

    document.getElementById('manual-order-form').addEventListener('submit', async e => {
      e.preventDefault();
      const r = await fetch('/api/manage/orders/create-manual', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          user_id: parseInt(document.getElementById('mo-user').value, 10),
          product_id: document.getElementById('mo-product').value || null,
          product_title: document.getElementById('mo-title').value.trim(),
          amount: parseFloat(document.getElementById('mo-amount').value),
          notes: document.getElementById('mo-notes').value.trim(),
          grant_vault: document.getElementById('mo-grant-vault').checked,
          send_invoice: document.getElementById('mo-send-inv').checked,
        })
      });
      const d = await r.json();
      if (r.ok && d.success) {
        toast('Manual sale recorded!', 'success');
        document.getElementById('manual-order-modal').classList.remove('open');
        e.target.reset();
        loadOrders();
        loadAnalytics();
        loadAccessGrants();
      } else toast(d.error || 'Failed to record sale', 'error');
    });

    document.getElementById('create-user-form')?.addEventListener('submit', async e => {
      e.preventDefault();
      const r = await fetch('/api/admin/users/create', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          full_name: document.getElementById('nu-name').value.trim(),
          email: document.getElementById('nu-email').value.trim(),
          password: document.getElementById('nu-password').value,
          role: document.getElementById('nu-role').value,
        })
      });
      const d = await r.json();
      if (r.ok && d.success) {
        toast(`Created ${d.user.role} account for ${d.user.email}`, 'success');
        e.target.reset();
        loadUsers();
      } else toast(d.error || 'Account creation failed', 'error');
    });

    // Email Broadcast Studio bindings
    ['bc-type', 'bc-subject', 'bc-headline', 'bc-promo-code', 'bc-message', 'bc-cta-label', 'bc-cta-url'].forEach(id => {
      document.getElementById(id)?.addEventListener('input', renderBroadcastPreview);
      document.getElementById(id)?.addEventListener('change', renderBroadcastPreview);
    });
    document.getElementById('bc-audience')?.addEventListener('change', updateAudienceTargetCount);
    document.getElementById('bc-coupon-select')?.addEventListener('change', e => {
      document.getElementById('bc-promo-code').value = e.target.value || '';
      renderBroadcastPreview();
    });

    document.getElementById('bc-test-btn')?.addEventListener('click', async e => {
      const btn = e.currentTarget;
      const msgEl = document.getElementById('bc-result-msg');
      btn.disabled = true;
      btn.textContent = 'Sending test...';
      if (msgEl) { msgEl.textContent = ''; }
      try {
        const r = await fetch('/api/admin/broadcast/test', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(readBroadcastPayload())
        });
        const d = await r.json();
        toast(r.ok ? d.message : (d.error || 'Test send failed'), r.ok ? 'success' : 'error');
        if (msgEl) {
          msgEl.textContent = r.ok ? d.message : (d.error || 'Test send failed');
          msgEl.style.color = r.ok ? 'var(--green)' : '#f87171';
        }
        loadEmailLogs();
      } catch (err) {
        toast('Network error while sending test.', 'error');
      }
      btn.disabled = false;
      btn.textContent = 'Send Test to My Email';
    });

    document.getElementById('broadcast-form')?.addEventListener('submit', async e => {
      e.preventDefault();
      const payload = readBroadcastPayload();
      const target = getSelectedAudienceCount();
      if (!confirm(`Send "${payload.subject}" to ${target} subscribed member(s)? Unsubscribed users are automatically excluded.`)) {
        return;
      }
      const btn = document.getElementById('bc-send-btn');
      const msgEl = document.getElementById('bc-result-msg');
      btn.disabled = true;
      btn.textContent = 'Broadcasting...';
      if (msgEl) { msgEl.textContent = 'Dispatching compliant emails...'; msgEl.style.color = 'var(--muted)'; }
      try {
        const r = await fetch('/api/admin/broadcast/send', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
        const d = await r.json();
        if (r.ok && d.success) {
          toast(d.message || 'Broadcast sent!', 'success');
          if (msgEl) { msgEl.textContent = d.message; msgEl.style.color = 'var(--green)'; }
          loadBroadcastOverview();
          loadEmailLogs();
          loadAuditLogs();
        } else {
          toast(d.error || 'Broadcast failed', 'error');
          if (msgEl) { msgEl.textContent = d.error || 'Broadcast failed'; msgEl.style.color = '#f87171'; }
        }
      } catch (err) {
        toast('Network error during broadcast.', 'error');
      }
      btn.disabled = false;
      btn.textContent = 'Broadcast to Subscribed Users →';
    });

    // Store Crop & Gallery Bindings
    document.getElementById('store-crop-thumb-btn')?.addEventListener('click', () => {
      openCropStudio({
        slotKey: 'store_gallery',
        aspect: 1.6,
        title: 'Crop & Upload Product Thumbnail',
        onDone: item => {
          document.getElementById('store-thumbnail').value = item.url;
          toast('Thumbnail cropped and uploaded!', 'success');
        }
      });
    });
    document.getElementById('store-add-gallery-img')?.addEventListener('click', () => {
      openCropStudio({
        slotKey: 'store_gallery',
        aspect: 1.6,
        title: 'Crop & Add Product Gallery Image',
        onDone: item => {
          storeGalleryItems.push({ media_type: 'image', url: item.url });
          renderStoreGalleryList();
        }
      });
    });
    document.getElementById('store-add-gallery-vid')?.addEventListener('click', () => {
      openCropStudio({
        slotKey: 'store_gallery',
        mode: 'url',
        title: 'Add Product Demo Video or Image URL',
        onDone: item => {
          storeGalleryItems.push({ media_type: item.media_type || 'video', url: item.url });
          renderStoreGalleryList();
        }
      });
    });

    // Service Card Form
    document.getElementById('service-card-form')?.addEventListener('submit', async e => {
      e.preventDefault();
      const idVal = document.getElementById('sc-id').value;
      const r = await fetch('/api/manage/service-cards/save', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          id: idVal ? Number(idVal) : null,
          title: document.getElementById('sc-title').value.trim(),
          description: document.getElementById('sc-desc').value.trim(),
          cta_label: document.getElementById('sc-cta-label').value.trim(),
          cta_url: document.getElementById('sc-cta-url').value.trim(),
          sort_order: parseInt(document.getElementById('sc-sort').value || 0, 10),
          is_active: true,
        })
      });
      const d = await r.json();
      if (r.ok && d.success) {
        toast('Core Service card saved!', 'success');
        resetServiceCardForm();
        loadMediaStudio();
      } else toast(d.error || 'Failed to save service card', 'error');
    });

    initCropStudioControls();
    renderStoreGalleryList();
  }

  // ── 13. HOMEPAGE MEDIA & CARDS STUDIO + INTERACTIVE CROP/ZOOM STUDIO ──
  const STANDARD_LABELS = [
    { slot: 'standard_01', num: '01 / SECURITY', title: 'Security-First Architecture', fallback: '/assets/images/work_security_audit.png' },
    { slot: 'standard_02', num: '02 / DELIVERY', title: 'Automated Client Vault', fallback: '/assets/images/work_saas.png' },
    { slot: 'standard_03', num: '03 / FRONTEND', title: 'Multi-Device Precision', fallback: '/assets/images/service_web.png' },
    { slot: 'standard_04', num: '04 / BACKEND', title: 'Scalable Data Systems', fallback: '/assets/images/service_project_dev.png' },
    { slot: 'standard_05', num: '05 / SUPPORT', title: 'Direct Engineering Support', fallback: '/assets/images/work_commercial.png' },
  ];

  async function loadMediaStudio() {
    try {
      const resp = await fetch('/api/manage/media/all');
      if (!resp.ok) return;
      mediaStudioData = await resp.json();
      renderHeroMediaGrid();
      renderStandardsMediaGrid();
      renderServiceCardsStudio();
    } catch (e) {}
  }

  async function deleteMediaItem(id) {
    if (!confirm('Remove this media slide?')) return;
    const r = await fetch(`/api/manage/media/delete/${id}`, { method: 'POST' });
    if (r.ok) {
      toast('Media removed.', 'success');
      loadMediaStudio();
    }
  }

  async function moveMediaOrder(list, idx, delta) {
    const swapIdx = idx + delta;
    if (swapIdx < 0 || swapIdx >= list.length) return;
    const copy = list.map(x => x.id);
    const tmp = copy[idx];
    copy[idx] = copy[swapIdx];
    copy[swapIdx] = tmp;
    const r = await fetch('/api/manage/media/reorder', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ids: copy })
    });
    if (r.ok) loadMediaStudio();
  }

  function renderHeroMediaGrid() {
    const grid = document.getElementById('hero-media-grid');
    if (!grid) return;
    const slides = (mediaStudioData.media || []).filter(m => m.slot_key === 'hero_slide');
    if (!slides.length) {
      grid.innerHTML = '<div style="grid-column:1/-1;color:var(--muted);font-size:0.86rem;">No hero slides saved yet. Add an image or video above.</div>';
      return;
    }
    grid.innerHTML = '';
    slides.forEach((s, idx) => {
      const card = document.createElement('div');
      card.className = 'media-item-card';
      card.innerHTML = `
        <div class="media-item-preview">${window.VRoyals.buildMediaElementHtml(s, { alt: s.title || 'Hero Slide' })}</div>
        <div style="padding:0.75rem;display:flex;flex-direction:column;gap:0.5rem;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:0.4rem;">
            <span class="badge ${s.media_type === 'video' ? 'badge-gold' : 'badge-green'}">SLIDE ${idx + 1} · ${s.media_type.toUpperCase()}</span>
          </div>
          <div style="font-size:0.82rem;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc()(s.title || `Slide #${idx + 1}`)}</div>
          <div style="display:flex;gap:0.35rem;flex-wrap:wrap;">
            <button type="button" class="btn btn-ghost btn-sm hm-up" ${idx === 0 ? 'disabled' : ''}>←</button>
            <button type="button" class="btn btn-ghost btn-sm hm-dn" ${idx === slides.length - 1 ? 'disabled' : ''}>→</button>
            <button type="button" class="btn btn-danger btn-sm hm-del" style="margin-left:auto;">Delete</button>
          </div>
        </div>`;
      card.querySelector('.hm-up').addEventListener('click', () => moveMediaOrder(slides, idx, -1));
      card.querySelector('.hm-dn').addEventListener('click', () => moveMediaOrder(slides, idx, 1));
      card.querySelector('.hm-del').addEventListener('click', () => deleteMediaItem(s.id));
      grid.appendChild(card);
    });
  }

  function renderStandardsMediaGrid() {
    const grid = document.getElementById('standards-media-grid');
    if (!grid) return;
    grid.innerHTML = '';
    const allMedia = mediaStudioData.media || [];
    STANDARD_LABELS.forEach(def => {
      const match = allMedia.filter(m => m.slot_key === def.slot).slice(-1)[0];
      const previewItem = match || { media_type: 'image', url: def.fallback, title: def.title };
      const box = document.createElement('div');
      box.className = 'std-admin-card';
      box.innerHTML = `
        <div>
          <div class="mono" style="font-size:0.68rem;color:var(--accent);font-weight:700;">${esc()(def.num)}</div>
          <div style="font-weight:700;font-size:0.95rem;margin-top:0.2rem;">${esc()(def.title)}</div>
        </div>
        <div class="std-admin-mini-preview">${window.VRoyals.buildMediaElementHtml(previewItem, { alt: def.title })}</div>
        <div style="display:flex;gap:0.45rem;flex-wrap:wrap;">
          <button type="button" class="btn btn-primary btn-sm st-crop-btn">Crop &amp; Zoom Image</button>
          <button type="button" class="btn btn-ghost btn-sm st-url-btn">URL / Video</button>
        </div>`;
      box.querySelector('.st-crop-btn').addEventListener('click', () => {
        openCropStudio({ slotKey: def.slot, aspect: 1.6, title: `${def.num} — Crop Bottom-Right Image`, replaceSlot: true });
      });
      box.querySelector('.st-url-btn').addEventListener('click', () => {
        openCropStudio({ slotKey: def.slot, mode: 'url', title: `${def.num} — Set Media URL or Video`, replaceSlot: true });
      });
      grid.appendChild(box);
    });
  }

  function editServiceCardForm(sc) {
    document.getElementById('sc-id').value = sc.id;
    document.getElementById('sc-title').value = dec()(sc.title);
    document.getElementById('sc-desc').value = dec()(sc.description);
    document.getElementById('sc-cta-label').value = dec()(sc.cta_label || 'Explore Service →');
    document.getElementById('sc-cta-url').value = sc.cta_url || 'services.html';
    document.getElementById('sc-sort').value = sc.sort_order || 0;
    document.getElementById('svc-card-form-title').textContent = `Edit Core Service: ${dec()(sc.title)}`;
    document.getElementById('sc-submit-btn').textContent = 'Update Service Card';
    document.getElementById('sc-cancel-btn').style.display = 'inline-flex';
    document.getElementById('service-card-form').scrollIntoView({ behavior: 'smooth' });
  }

  function resetServiceCardForm() {
    document.getElementById('sc-id').value = '';
    document.getElementById('service-card-form').reset();
    document.getElementById('sc-cta-label').value = 'Explore Service →';
    document.getElementById('sc-cta-url').value = 'services.html';
    document.getElementById('svc-card-form-title').textContent = 'Core Services — Homepage & Services Page (/services) Slideshows & Videos';
    document.getElementById('sc-submit-btn').textContent = 'Save Service Card';
    document.getElementById('sc-cancel-btn').style.display = 'none';
  }

  function renderServiceCardsStudio() {
    const listWrap = document.getElementById('service-cards-media-list');
    if (!listWrap) return;
    const cards = mediaStudioData.service_cards || [];
    const allMedia = mediaStudioData.media || [];
    if (!cards.length) {
      listWrap.innerHTML = '<div style="color:var(--muted);font-size:0.86rem;">No service cards created yet.</div>';
      return;
    }
    listWrap.innerHTML = '';
    cards.forEach(sc => {
      const slides = allMedia.filter(m => m.slot_key === 'service_card' && Number(m.ref_id) === Number(sc.id));
      const row = document.createElement('div');
      row.className = 'panel-card';
      row.style.cssText = 'margin:0;background:var(--surface2);padding:1.15rem;';
      row.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:flex-start;flex-wrap:wrap;gap:0.85rem;margin-bottom:0.85rem;">
          <div>
            <div style="display:flex;align-items:center;gap:0.5rem;flex-wrap:wrap;">
              <h4 style="margin:0;">${esc()(sc.title)}</h4>
              <span class="badge badge-gold">HOME + /SERVICES</span>
              <span class="badge badge-muted">${slides.length ? `${slides.length} SLIDE${slides.length > 1 ? 'S' : ''}` : 'DEFAULT IMAGE'}</span>
            </div>
            <p style="font-size:0.82rem;margin:0.25rem 0 0;color:var(--muted);">${esc()(sc.description)}</p>
          </div>
          <div style="display:flex;gap:0.4rem;flex-wrap:wrap;">
            <button type="button" class="btn btn-primary btn-sm sc-add-img">+ Crop Image</button>
            <button type="button" class="btn btn-ghost btn-sm sc-add-vid">+ Video / URL</button>
            <button type="button" class="btn btn-ghost btn-sm sc-edit-btn">Edit Card</button>
            <button type="button" class="btn btn-danger btn-sm sc-del-btn">Delete</button>
          </div>
        </div>
        <div class="media-thumb-grid sc-slides-wrap"></div>`;
      const slidesWrap = row.querySelector('.sc-slides-wrap');
      if (!slides.length) {
        slidesWrap.innerHTML = '<div style="grid-column:1/-1;font-size:0.8rem;color:var(--muted);">Using default built-in card graphic. Add multiple images or videos to activate &lt; &gt; carousel slides!</div>';
      } else {
        slides.forEach((s, idx) => {
          const item = document.createElement('div');
          item.className = 'media-item-card';
          item.style.background = 'var(--surface)';
          item.innerHTML = `
            <div class="media-item-preview">${window.VRoyals.buildMediaElementHtml(s, { alt: s.title || sc.title })}</div>
            <div style="padding:0.55rem;display:flex;align-items:center;gap:0.35rem;flex-wrap:wrap;">
              <span class="badge ${s.media_type === 'video' ? 'badge-gold' : 'badge-green'}">#${idx + 1} ${s.media_type.toUpperCase()}</span>
              <button type="button" class="btn btn-ghost btn-sm s-up" ${idx === 0 ? 'disabled' : ''}>←</button>
              <button type="button" class="btn btn-ghost btn-sm s-dn" ${idx === slides.length - 1 ? 'disabled' : ''}>→</button>
              <button type="button" class="btn btn-danger btn-sm s-del" style="margin-left:auto;">✕</button>
            </div>`;
          item.querySelector('.s-up').addEventListener('click', () => moveMediaOrder(slides, idx, -1));
          item.querySelector('.s-dn').addEventListener('click', () => moveMediaOrder(slides, idx, 1));
          item.querySelector('.s-del').addEventListener('click', () => deleteMediaItem(s.id));
          slidesWrap.appendChild(item);
        });
      }

      row.querySelector('.sc-add-img').addEventListener('click', () => {
        openCropStudio({ slotKey: 'service_card', refId: sc.id, aspect: 4 / 3, title: `${dec()(sc.title)} — Add Cropped Image Slide (Home & /services)` });
      });
      row.querySelector('.sc-add-vid').addEventListener('click', () => {
        openCropStudio({ slotKey: 'service_card', refId: sc.id, mode: 'url', title: `${dec()(sc.title)} — Add Video or Image URL (Home & /services)` });
      });
      row.querySelector('.sc-edit-btn').addEventListener('click', () => editServiceCardForm(sc));
      row.querySelector('.sc-del-btn').addEventListener('click', async () => {
        if (!confirm(`Delete service card "${dec()(sc.title)}" and its attached slides?`)) return;
        const r = await fetch(`/api/manage/service-cards/delete/${sc.id}`, { method: 'POST' });
        if (r.ok) { toast('Service card deleted.', 'success'); loadMediaStudio(); }
      });
      listWrap.appendChild(row);
    });
  }

  // Interactive HTML5 Canvas Crop + Zoom State
  let cropCtx = {
    slotKey: 'hero_slide',
    refId: 0,
    replaceSlot: false,
    mode: 'crop',
    aspect: 1.6,
    img: null,
    zoom: 1.0,
    panX: 0,
    panY: 0,
    dragging: false,
    lastX: 0,
    lastY: 0,
    onDone: null,
  };

  function setCropMode(mode) {
    cropCtx.mode = mode === 'url' ? 'url' : 'crop';
    document.querySelectorAll('#crop-mode-tabs .seg-btn').forEach(b => b.classList.toggle('active', b.dataset.cmode === cropCtx.mode));
    document.getElementById('crop-panel-upload').style.display = cropCtx.mode === 'crop' ? 'block' : 'none';
    document.getElementById('crop-panel-url').style.display = cropCtx.mode === 'url' ? 'block' : 'none';
  }

  function openCropStudio(opts = {}) {
    cropCtx.slotKey = opts.slotKey || 'hero_slide';
    cropCtx.refId = opts.refId || 0;
    cropCtx.replaceSlot = Boolean(opts.replaceSlot);
    cropCtx.aspect = Number(opts.aspect || 1.6);
    cropCtx.onDone = typeof opts.onDone === 'function' ? opts.onDone : null;
    cropCtx.zoom = 1.0;
    cropCtx.panX = 0;
    cropCtx.panY = 0;
    cropCtx.img = null;

    document.getElementById('crop-modal-title').textContent = opts.title || 'Upload, Crop & Zoom Media';
    const aspectVal = Math.abs(cropCtx.aspect - 16 / 9) < 0.01 ? '1.7778'
      : Math.abs(cropCtx.aspect - 4 / 3) < 0.01 ? '1.3333'
      : Math.abs(cropCtx.aspect - 1.6) < 0.01 ? '1.6'
      : Math.abs(cropCtx.aspect - 1) < 0.01 ? '1'
      : '1.6';
    document.getElementById('crop-aspect-select').value = aspectVal;
    document.getElementById('crop-zoom-range').value = '1';
    document.getElementById('crop-zoom-val').textContent = '1.00x';
    document.getElementById('crop-file-input').value = '';
    document.getElementById('crop-media-title').value = '';
    document.getElementById('url-media-title').value = '';
    document.getElementById('url-media-input').value = '';
    document.getElementById('crop-live-output').removeAttribute('src');
    document.getElementById('url-live-preview').innerHTML = 'Enter a valid URL above to preview';
    setCropMode(opts.mode || 'crop');
    drawCropCanvas();
    document.getElementById('media-crop-modal').classList.add('open');
  }

  function getCropDimensions() {
    const baseW = 640;
    const h = Math.round(baseW / cropCtx.aspect);
    return { w: baseW, h };
  }

  function renderCroppedCanvasToImage(targetWidth) {
    if (!cropCtx.img) return null;
    const { w, h } = getCropDimensions();
    const outW = targetWidth || w;
    const outH = Math.round(outW / cropCtx.aspect);
    const off = document.createElement('canvas');
    off.width = outW;
    off.height = outH;
    const ctx = off.getContext('2d');
    ctx.fillStyle = '#050508';
    ctx.fillRect(0, 0, outW, outH);

    const img = cropCtx.img;
    const baseScale = Math.max(outW / img.width, outH / img.height);
    const scale = baseScale * cropCtx.zoom;
    const drawW = img.width * scale;
    const drawH = img.height * scale;
    const ratio = outW / w;
    const maxPanX = Math.max(0, (drawW - outW) / 2);
    const maxPanY = Math.max(0, (drawH - outH) / 2);
    const clX = Math.max(-maxPanX, Math.min(maxPanX, cropCtx.panX * ratio));
    const clY = Math.max(-maxPanY, Math.min(maxPanY, cropCtx.panY * ratio));
    const dx = (outW - drawW) / 2 + clX;
    const dy = (outH - drawH) / 2 + clY;
    ctx.drawImage(img, dx, dy, drawW, drawH);
    return off.toDataURL('image/jpeg', 0.86);
  }

  function drawCropCanvas() {
    const canvas = document.getElementById('crop-canvas');
    if (!canvas) return;
    const { w, h } = getCropDimensions();
    canvas.width = w;
    canvas.height = h;
    const stage = document.getElementById('crop-canvas-stage');
    if (stage) stage.style.aspectRatio = String(cropCtx.aspect);
    const prevBox = document.querySelector('#crop-panel-upload .crop-preview-box');
    if (prevBox) prevBox.style.aspectRatio = String(cropCtx.aspect);

    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#07070c';
    ctx.fillRect(0, 0, w, h);

    if (!cropCtx.img) {
      ctx.fillStyle = '#8a8a9a';
      ctx.font = '600 15px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('Click "Choose Image File" above to crop & zoom', w / 2, h / 2);
      return;
    }

    const img = cropCtx.img;
    const baseScale = Math.max(w / img.width, h / img.height);
    const scale = baseScale * cropCtx.zoom;
    const drawW = img.width * scale;
    const drawH = img.height * scale;
    const maxPanX = Math.max(0, (drawW - w) / 2);
    const maxPanY = Math.max(0, (drawH - h) / 2);
    cropCtx.panX = Math.max(-maxPanX, Math.min(maxPanX, cropCtx.panX));
    cropCtx.panY = Math.max(-maxPanY, Math.min(maxPanY, cropCtx.panY));

    const dx = (w - drawW) / 2 + cropCtx.panX;
    const dy = (h - drawH) / 2 + cropCtx.panY;
    ctx.drawImage(img, dx, dy, drawW, drawH);

    // Subtle rule-of-thirds crop guide lines
    ctx.strokeStyle = 'rgba(245, 197, 24, 0.35)';
    ctx.lineWidth = 1;
    for (let i = 1; i <= 2; i++) {
      ctx.beginPath(); ctx.moveTo((w / 3) * i, 0); ctx.lineTo((w / 3) * i, h); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(0, (h / 3) * i); ctx.lineTo(w, (h / 3) * i); ctx.stroke();
    }

    const liveUrl = renderCroppedCanvasToImage(640);
    const outImg = document.getElementById('crop-live-output');
    if (outImg && liveUrl) outImg.src = liveUrl;
  }

  function initCropStudioControls() {
    document.querySelectorAll('#crop-mode-tabs .seg-btn').forEach(btn => {
      btn.addEventListener('click', () => setCropMode(btn.dataset.cmode));
    });

    document.getElementById('crop-file-input')?.addEventListener('change', e => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = ev => {
        const image = new Image();
        image.onload = () => {
          cropCtx.img = image;
          cropCtx.zoom = 1.0;
          cropCtx.panX = 0;
          cropCtx.panY = 0;
          document.getElementById('crop-zoom-range').value = '1';
          document.getElementById('crop-zoom-val').textContent = '1.00x';
          drawCropCanvas();
        };
        image.src = ev.target.result;
      };
      reader.readAsDataURL(file);
    });

    document.getElementById('crop-aspect-select')?.addEventListener('change', e => {
      cropCtx.aspect = parseFloat(e.target.value) || 1.6;
      drawCropCanvas();
    });

    function applyZoom(nextZ) {
      cropCtx.zoom = Math.max(1.0, Math.min(3.0, nextZ));
      document.getElementById('crop-zoom-range').value = String(cropCtx.zoom);
      document.getElementById('crop-zoom-val').textContent = `${cropCtx.zoom.toFixed(2)}x`;
      drawCropCanvas();
    }
    document.getElementById('crop-zoom-range')?.addEventListener('input', e => applyZoom(parseFloat(e.target.value)));
    document.getElementById('crop-zoom-in')?.addEventListener('click', () => applyZoom(cropCtx.zoom + 0.15));
    document.getElementById('crop-zoom-out')?.addEventListener('click', () => applyZoom(cropCtx.zoom - 0.15));
    document.getElementById('crop-reset-btn')?.addEventListener('click', () => {
      cropCtx.panX = 0;
      cropCtx.panY = 0;
      applyZoom(1.0);
    });

    const stage = document.getElementById('crop-canvas-stage');
    if (stage) {
      stage.addEventListener('pointerdown', e => {
        cropCtx.dragging = true;
        cropCtx.lastX = e.clientX;
        cropCtx.lastY = e.clientY;
        stage.setPointerCapture?.(e.pointerId);
      });
      stage.addEventListener('pointermove', e => {
        if (!cropCtx.dragging || !cropCtx.img) return;
        const rect = stage.getBoundingClientRect();
        const scaleFactor = getCropDimensions().w / (rect.width || 1);
        cropCtx.panX += (e.clientX - cropCtx.lastX) * scaleFactor;
        cropCtx.panY += (e.clientY - cropCtx.lastY) * scaleFactor;
        cropCtx.lastX = e.clientX;
        cropCtx.lastY = e.clientY;
        drawCropCanvas();
      });
      const stopDrag = () => { cropCtx.dragging = false; };
      stage.addEventListener('pointerup', stopDrag);
      stage.addEventListener('pointercancel', stopDrag);
    }

    const updateUrlPreview = () => {
      const box = document.getElementById('url-live-preview');
      const urlVal = document.getElementById('url-media-input')?.value.trim();
      const mtype = document.getElementById('url-media-type')?.value || 'image';
      if (!box) return;
      if (!urlVal) { box.innerHTML = 'Enter a valid URL above to preview'; return; }
      box.innerHTML = window.VRoyals.buildMediaElementHtml({ media_type: mtype, url: urlVal, title: 'URL Preview' });
    };
    document.getElementById('url-media-input')?.addEventListener('input', updateUrlPreview);
    document.getElementById('url-media-type')?.addEventListener('change', updateUrlPreview);

    document.getElementById('crop-save-btn')?.addEventListener('click', async e => {
      const btn = e.currentTarget;
      let payload = {
        slot_key: cropCtx.slotKey,
        ref_id: cropCtx.refId,
        replace_slot: cropCtx.replaceSlot,
        zoom_scale: cropCtx.zoom,
      };
      if (cropCtx.mode === 'crop') {
        if (!cropCtx.img) { toast('Please select an image file first.', 'error'); return; }
        const outWidth = cropCtx.slotKey === 'hero_slide' ? 1280 : 800;
        payload.media_type = 'image';
        payload.title = document.getElementById('crop-media-title').value.trim();
        payload.data_blob = renderCroppedCanvasToImage(outWidth);
      } else {
        const u = document.getElementById('url-media-input').value.trim();
        const mtype = document.getElementById('url-media-type').value;
        if (!u) { toast('Enter a valid media URL.', 'error'); return; }
        payload.media_type = mtype;
        payload.title = document.getElementById('url-media-title').value.trim();
        payload.url = u;
      }

      btn.disabled = true;
      btn.textContent = 'Saving...';
      try {
        const r = await fetch('/api/manage/media/save', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
        const d = await r.json();
        if (r.ok && d.success) {
          document.getElementById('media-crop-modal').classList.remove('open');
          toast('Media saved & published!', 'success');
          if (cropCtx.onDone) cropCtx.onDone(d.item);
          loadMediaStudio();
        } else {
          toast(d.error || 'Failed to save media.', 'error');
        }
      } catch (err) {
        toast('Network error saving media.', 'error');
      }
      btn.disabled = false;
      btn.textContent = 'Save Media';
    });
  }

  // ── GitHub Read-Only Release Picker (zero token exposure, /latest auto-resolve) ──
  let ghPickerTargetId = null;
  let ghPickerRepos = [];

  function fmtBytes(bytes) {
    const n = Number(bytes || 0);
    if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(2)} MB`;
    if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${n} B`;
  }

  let ghPickerSelectedRepo = '';

  function applyGitHubRef(refValue) {
    const target = ghPickerTargetId ? document.getElementById(ghPickerTargetId) : null;
    if (target) {
      target.value = refValue;
      target.dispatchEvent(new Event('change', { bubbles: true }));
    }
    document.getElementById('github-picker-modal')?.classList.remove('open');
    toast('Linked GitHub Release package!', 'success');
  }

  function renderGitHubCurrentRefNote() {
    const noteEl = document.getElementById('gh-picker-current-note');
    if (!noteEl) return;
    const currentVal = (ghPickerTargetId ? document.getElementById(ghPickerTargetId)?.value : '') || '';
    const trimmed = currentVal.trim();
    if (!trimmed) {
      noteEl.style.display = 'none';
      noteEl.textContent = '';
      return;
    }
    if (/\/asset\/\d+$/.test(trimmed)) {
      noteEl.style.display = 'block';
      noteEl.style.color = '#fbbf24';
      noteEl.textContent = `Current link is pinned to a specific version (${trimmed}). Click "Use Latest" to automatically deliver new releases.`;
    } else if (/\/latest\/.+/.test(trimmed)) {
      noteEl.style.display = 'block';
      noteEl.style.color = '#fbbf24';
      noteEl.textContent = `Current link only matches an exact filename (${trimmed}). If you renamed the ZIP in a newer release, click "Use Latest" instead.`;
    } else {
      noteEl.style.display = 'block';
      noteEl.style.color = 'var(--green)';
      noteEl.textContent = `Current link auto-tracks the latest release: ${trimmed}`;
    }
  }

  function renderGitHubRepoList() {
    const wrap = document.getElementById('gh-picker-repos');
    if (!wrap) return;
    const q = (document.getElementById('gh-picker-search')?.value || '').trim().toLowerCase();
    const list = ghPickerRepos.filter(r => !q || (r.name || '').toLowerCase().includes(q));
    if (!list.length) {
      wrap.innerHTML = '<div style="font-size:0.84rem;color:var(--muted);padding:0.75rem;">No matching repositories found. Check your GITHUB_TOKEN repository access.</div>';
      return;
    }
    wrap.innerHTML = '';
    list.forEach(r => {
      const isSelected = ghPickerSelectedRepo && ghPickerSelectedRepo.toLowerCase() === (r.name || '').toLowerCase();
      const row = document.createElement('div');
      row.style.cssText = `display:flex;justify-content:space-between;align-items:center;gap:0.65rem;padding:0.65rem 0.85rem;background:var(--surface2);border:1px solid ${isSelected ? 'var(--accent)' : 'var(--border)'};border-radius:12px;flex-wrap:wrap;`;
      row.innerHTML = `
        <div style="min-width:0;">
          <div style="font-weight:600;font-size:0.9rem;">${esc()(r.name)} <span class="badge ${r.private ? 'badge-gold' : 'badge-muted'}" style="margin-left:0.35rem;font-size:0.62rem;">${r.private ? 'PRIVATE' : 'PUBLIC'}</span></div>
          <div class="mono" style="font-size:0.72rem;color:var(--muted);">${esc()(r.latest_ref)}</div>
        </div>
        <div style="display:flex;gap:0.4rem;">
          <button type="button" class="btn btn-primary btn-sm gh-use-latest" title="Always serve the latest release ZIP even if the filename changes">Use Latest</button>
          <button type="button" class="btn btn-ghost btn-sm gh-view-rels">Pick File</button>
        </div>`;
      row.querySelector('.gh-use-latest').addEventListener('click', () => applyGitHubRef(r.latest_ref));
      row.querySelector('.gh-view-rels').addEventListener('click', () => {
        ghPickerSelectedRepo = r.name;
        renderGitHubRepoList();
        loadGitHubRepoReleases(r.name);
      });
      wrap.appendChild(row);
    });
  }

  async function loadGitHubRepoReleases(repoName) {
    const relWrap = document.getElementById('gh-picker-releases');
    if (!relWrap) return;
    ghPickerSelectedRepo = repoName;
    relWrap.innerHTML = `<div style="font-size:0.84rem;color:var(--muted);">Loading latest releases for <strong>${esc()(repoName)}</strong>...</div>`;
    try {
      const resp = await fetch(`/api/manage/github/repos/${encodeURIComponent(repoName)}/releases?_t=${Date.now()}`, { cache: 'no-store' });
      const data = await resp.json();
      if (!resp.ok) {
        relWrap.innerHTML = `<div style="font-size:0.84rem;color:#f87171;">${esc()(data.error || 'Could not load releases.')}</div>`;
        return;
      }
      const rels = data.releases || [];
      if (!rels.length) {
        relWrap.innerHTML = '<div style="font-size:0.84rem;color:var(--muted);">No published releases yet in this repo. Upload a ZIP in GitHub Releases first.</div>';
        return;
      }
      relWrap.innerHTML = '';
      rels.forEach(rel => {
        const box = document.createElement('div');
        box.style.cssText = 'margin-bottom:0.85rem;padding:0.75rem;background:rgba(255,255,255,0.02);border:1px solid var(--border);border-radius:12px;';
        const pubDate = rel.published_at ? new Date(rel.published_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '';
        box.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;flex-wrap:wrap;margin-bottom:0.5rem;">
          <div>
            <strong style="font-size:0.86rem;">${esc()(rel.name)} <span class="mono" style="color:var(--accent);font-size:0.75rem;">${esc()(rel.tag_name)}</span></strong>
            ${pubDate ? `<div style="font-size:0.7rem;color:var(--muted);">Released ${esc()(pubDate)}</div>` : ''}
          </div>
          <div style="display:flex;align-items:center;gap:0.35rem;">
            ${rel.is_latest ? '<span class="badge badge-green">LATEST</span>' : (rel.is_prerelease ? '<span class="badge badge-muted">PRERELEASE</span>' : '')}
            ${rel.is_latest && data.latest_ref ? '<button type="button" class="btn btn-primary btn-sm gh-rel-use-latest" title="Auto-tracks newest release ZIP even if renamed">Use Latest</button>' : ''}
          </div>
        </div>
        <div class="gh-assets-list" style="display:grid;gap:0.4rem;"></div>`;
        box.querySelector('.gh-rel-use-latest')?.addEventListener('click', () => applyGitHubRef(data.latest_ref));
        const aList = box.querySelector('.gh-assets-list');
        if (!rel.assets || !rel.assets.length) {
          aList.innerHTML = '<span style="font-size:0.78rem;color:var(--muted);">No attached release files.</span>';
        } else {
          rel.assets.forEach(a => {
            const aRow = document.createElement('div');
            aRow.style.cssText = 'display:flex;justify-content:space-between;align-items:center;gap:0.5rem;flex-wrap:wrap;font-size:0.8rem;';
            aRow.innerHTML = `
              <span>${esc()(a.name)} <span style="color:var(--muted);">(${fmtBytes(a.size)})</span></span>
              <div style="display:flex;gap:0.35rem;">
                ${rel.is_latest ? `<button type="button" class="btn btn-ghost btn-sm gh-pick-latest-file" title="Only tracks future releases that keep this exact filename">Track Filename</button>` : ''}
                <button type="button" class="btn btn-ghost btn-sm gh-pick-pinned" title="Locks download permanently to this exact file">Pin Version</button>
              </div>`;
            aRow.querySelector('.gh-pick-latest-file')?.addEventListener('click', () => applyGitHubRef(a.latest_file_ref));
            aRow.querySelector('.gh-pick-pinned').addEventListener('click', () => applyGitHubRef(a.asset_ref));
            aList.appendChild(aRow);
          });
        }
        relWrap.appendChild(box);
      });
    } catch (e) {
      relWrap.innerHTML = '<div style="font-size:0.84rem;color:#f87171;">Network error loading releases.</div>';
    }
  }

  async function openGitHubPicker(targetInputId, keepSelectedRepo = false) {
    ghPickerTargetId = targetInputId;
    if (!keepSelectedRepo) ghPickerSelectedRepo = '';
    const modal = document.getElementById('github-picker-modal');
    const reposWrap = document.getElementById('gh-picker-repos');
    const relWrap = document.getElementById('gh-picker-releases');
    if (!modal || !reposWrap) return;
    modal.classList.add('open');
    renderGitHubCurrentRefNote();
    reposWrap.innerHTML = '<div style="font-size:0.84rem;color:var(--muted);padding:0.75rem;">Loading private repositories from GitHub...</div>';
    if (relWrap && !keepSelectedRepo) {
      relWrap.innerHTML = '<div style="font-size:0.84rem;color:var(--muted);">Click <strong>Use Latest</strong> to auto-track future releases, or <strong>Pick File</strong> to inspect files.</div>';
    }
    try {
      const resp = await fetch(`/api/manage/github/repos?_t=${Date.now()}`, { cache: 'no-store' });
      const data = await resp.json();
      if (!resp.ok) {
        reposWrap.innerHTML = `<div style="font-size:0.84rem;color:#f87171;padding:0.75rem;">${esc()(data.error || 'Could not load GitHub repositories.')}</div>`;
        return;
      }
      const lbl = document.getElementById('gh-picker-owner-lbl');
      if (lbl && data.owner) lbl.textContent = `Connected read-only to ${data.owner}`;
      ghPickerRepos = data.repos || [];

      const matchingPrev = ghPickerSelectedRepo
        ? ghPickerRepos.find(r => (r.name || '').toLowerCase() === ghPickerSelectedRepo.toLowerCase())
        : null;
      const repoToLoad = matchingPrev ? matchingPrev.name : (ghPickerRepos.length === 1 ? ghPickerRepos[0].name : '');
      ghPickerSelectedRepo = repoToLoad;
      renderGitHubRepoList();
      if (repoToLoad) {
        loadGitHubRepoReleases(repoToLoad);
      } else if (relWrap) {
        relWrap.innerHTML = '<div style="font-size:0.84rem;color:var(--muted);">Pick a repository above to browse its releases.</div>';
      }
    } catch (e) {
      reposWrap.innerHTML = '<div style="font-size:0.84rem;color:#f87171;padding:0.75rem;">Network error contacting GitHub.</div>';
    }
  }

  document.addEventListener('click', e => {
    const btn = e.target && e.target.closest ? e.target.closest('.gh-picker-btn') : null;
    if (btn && btn.dataset.target) openGitHubPicker(btn.dataset.target);
  });
  document.getElementById('gh-picker-search')?.addEventListener('input', renderGitHubRepoList);
  document.getElementById('gh-picker-refresh-btn')?.addEventListener('click', () => openGitHubPicker(ghPickerTargetId, true));
  document.getElementById('github-picker-modal')?.addEventListener('click', e => {
    if (e.target && e.target.id === 'github-picker-modal') e.target.classList.remove('open');
  });

  // ── AUTO-SAVE ENGINE (Admin Live Config Save + Admin/Manager Safe Drafts) ──
  const AUTOSAVE_PREF_KEY = 'vr_console_autosave';
  const DRAFT_PREFIX = 'vr_console_draft:';
  const DRAFT_FORM_IDS = [
    'store-product-form',
    'service-card-form',
    'access-grant-form',
    'coupon-form',
    'broadcast-form',
    'manual-order-form',
  ];
  let autoSaveEnabled = true;
  let cfgAutoSaveTimer = null;
  let cfgPendingChanges = {};
  let cfgInFlight = false;

  function setAutoSaveStatus(text, variant = 'badge-muted') {
    const el = document.getElementById('autosave-status');
    if (!el) return;
    el.className = `badge ${variant}`;
    el.textContent = text;
  }

  function syncAutoSaveButton() {
    const btn = document.getElementById('autosave-toggle-btn');
    if (!btn) return;
    btn.textContent = autoSaveEnabled ? 'Auto-Save: ON' : 'Auto-Save: OFF';
    btn.style.borderColor = autoSaveEnabled ? 'rgba(34,197,94,0.45)' : '';
    btn.style.color = autoSaveEnabled ? 'var(--green)' : '';
    setAutoSaveStatus(autoSaveEnabled ? '● Auto-Save Ready' : '○ Auto-Save Paused', autoSaveEnabled ? 'badge-green' : 'badge-muted');
  }

  function fmtShortTime() {
    return new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  }

  function saveFormDraft(formEl) {
    if (!autoSaveEnabled || !formEl || !formEl.id) return;
    const data = {};
    let hasValue = false;
    formEl.querySelectorAll('input, select, textarea').forEach(field => {
      if (!field.id) return;
      // Security: never persist passwords or CSRF tokens in browser storage
      if (field.type === 'password' || field.type === 'file' || field.name === 'csrf_token') return;
      const val = field.type === 'checkbox' ? Boolean(field.checked) : field.value;
      data[field.id] = val;
      if (typeof val === 'string' && val.trim() !== '') hasValue = true;
    });
    try {
      if (hasValue) {
        sessionStorage.setItem(DRAFT_PREFIX + formEl.id, JSON.stringify(data));
        setAutoSaveStatus(`● Draft saved ${fmtShortTime()}`, 'badge-gold');
      } else {
        sessionStorage.removeItem(DRAFT_PREFIX + formEl.id);
      }
    } catch (_) {}
  }

  function clearFormDraft(formId) {
    try { sessionStorage.removeItem(DRAFT_PREFIX + formId); } catch (_) {}
    if (autoSaveEnabled) setAutoSaveStatus(`● Saved ${fmtShortTime()}`, 'badge-green');
  }

  function restoreFormDraft(formEl) {
    if (!formEl || !formEl.id) return;
    try {
      const raw = sessionStorage.getItem(DRAFT_PREFIX + formEl.id);
      if (!raw) return;
      const data = JSON.parse(raw);
      if (!data || typeof data !== 'object') return;
      let restored = false;
      Object.entries(data).forEach(([id, val]) => {
        const field = document.getElementById(id);
        if (!field || field.type === 'password' || field.type === 'file') return;
        if (field.type === 'checkbox') field.checked = Boolean(val);
        else if (typeof val === 'string') field.value = val;
        restored = true;
      });
      if (restored) {
        setAutoSaveStatus('● Draft restored', 'badge-gold');
      }
    } catch (_) {}
  }

  async function flushConfigAutoSave() {
    if (!autoSaveEnabled || !isAdmin) return;
    const keys = Object.keys(cfgPendingChanges);
    if (!keys.length || cfgInFlight) return;
    const batch = { ...cfgPendingChanges };
    cfgPendingChanges = {};
    cfgInFlight = true;
    setAutoSaveStatus('● Saving…', 'badge-gold');
    try {
      const r = await fetch('/api/admin/configs/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(batch),
      });
      const d = await r.json();
      if (r.ok && d.success) {
        if (batch.currency_symbol) currencySymbol = batch.currency_symbol;
        setAutoSaveStatus(`● Saved ${fmtShortTime()}`, 'badge-green');
      } else {
        setAutoSaveStatus('! Fix value to save', 'badge-red');
      }
    } catch (_) {
      cfgPendingChanges = { ...batch, ...cfgPendingChanges };
      setAutoSaveStatus('! Offline — retrying', 'badge-red');
    } finally {
      cfgInFlight = false;
    }
  }

  function initAutoSave() {
    try {
      const pref = localStorage.getItem(AUTOSAVE_PREF_KEY);
      if (pref === '0') autoSaveEnabled = false;
    } catch (_) {}
    syncAutoSaveButton();

    document.getElementById('autosave-toggle-btn')?.addEventListener('click', () => {
      autoSaveEnabled = !autoSaveEnabled;
      try { localStorage.setItem(AUTOSAVE_PREF_KEY, autoSaveEnabled ? '1' : '0'); } catch (_) {}
      syncAutoSaveButton();
      toast(autoSaveEnabled ? 'Auto-Save enabled.' : 'Auto-Save paused.', 'info');
    });

    // Safe sessionStorage draft auto-save for Admin & Manager forms (never auto-submits!)
    DRAFT_FORM_IDS.forEach(fid => {
      const formEl = document.getElementById(fid);
      if (!formEl) return;
      restoreFormDraft(formEl);
      let timer = null;
      const scheduleDraft = () => {
        clearTimeout(timer);
        timer = setTimeout(() => saveFormDraft(formEl), 350);
      };
      formEl.addEventListener('input', scheduleDraft);
      formEl.addEventListener('change', scheduleDraft);
      formEl.addEventListener('reset', () => {
        clearTimeout(timer);
        clearFormDraft(fid);
      });
    });

    // Live debounced server auto-save for Admin Site Configurations
    const cfgWrap = document.getElementById('configs-container');
    if (cfgWrap) {
      const queueCfg = e => {
        if (!autoSaveEnabled || !isAdmin) return;
        const el = e.target;
        if (!el || !el.classList || !el.classList.contains('cfg-input')) return;
        const k = el.dataset.key;
        if (!k) return;
        cfgPendingChanges[k] = el.dataset.type === 'boolean' ? el.checked : el.value;
        setAutoSaveStatus('● Unsaved changes…', 'badge-gold');
        clearTimeout(cfgAutoSaveTimer);
        cfgAutoSaveTimer = setTimeout(flushConfigAutoSave, 1000);
      };
      cfgWrap.addEventListener('input', queueCfg);
      cfgWrap.addEventListener('change', queueCfg);
    }

    window.addEventListener('beforeunload', e => {
      if (cfgInFlight || Object.keys(cfgPendingChanges).length > 0) {
        e.preventDefault();
        e.returnValue = '';
      }
    });
  }

  window.ConsoleApp = {
    refreshAll,
    switchTab,
    switchChartPeriod,
    openManualOrderModal,
    resetStoreForm,
    updateAllPrices,
    addNewPriceRow,
    saveAllConfigs,
    runSmtpTest,
    checkDbHealth,
    clearServerCache,
    applyBroadcastPreset,
    openCropStudio,
    resetServiceCardForm,
    openGitHubPicker,
    clearFormDraft,
  };

  window.addEventListener('DOMContentLoaded', initConsole);
})();
