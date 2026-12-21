// shared.js — Unified Navigation, CSRF Security, Site Config Hydration, Command Palette (⌘K), Reviews & Telemetry
(function () {
  const DEFAULT_CONFIGS = {
    studio_name: 'V Royals Studio',
    studio_tagline: 'Engineering Excellence & Cyber Precision',
    availability_status: 'Available for new projects',
    availability_active: true,
    hero_headline: 'Premium Web, Project & Security Services',
    hero_subheadline: 'Building secure, high-performance digital products and scalable systems — through engineering excellence and technical precision.',
    tax_rate_percent: 12,
    currency_symbol: '₹',
    instagram_handle: '@veerapandi_cybersecurity',
    instagram_url: 'https://www.instagram.com/veerapandi_cybersecurity/',
    youtube_channel_name: 'Cybersecurity with Veera',
    youtube_url: 'https://www.youtube.com/channel/UCPUS-XlXHCF4PntvyV-WVKg',
    github_url: 'https://github.com/veera-crt',
    twitter_url: 'https://x.com',
    footer_copyright: 'V Royals Studio. All rights reserved.',
  };

  let csrfToken = document.querySelector('meta[name="csrf-token"]')?.getAttribute('content') || '';
  let cachedConfigs = { ...DEFAULT_CONFIGS };
  let cachedStoreProducts = [];
  let cachedPricing = [];
  let currentUser = null;

  // ── HTML Escaping & Entity Decoding (XSS Defense) ──
  function decodeEntities(str) {
    if (str === null || str === undefined) return '';
    const s = String(str);
    if (!s.includes('&')) return s;
    const txt = document.createElement('textarea');
    txt.innerHTML = s;
    return txt.value;
  }

  function escapeHtml(str) {
    if (str === null || str === undefined) return '';
    const clean = decodeEntities(String(str));
    return clean
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function safeUrl(url, fallback = '#') {
    if (!url || typeof url !== 'string') return fallback;
    const trimmed = url.trim();
    if (trimmed.startsWith('/') && !trimmed.startsWith('//')) return trimmed;
    try {
      const parsed = new URL(trimmed, window.location.origin);
      if (parsed.protocol === 'http:' || parsed.protocol === 'https:') return trimmed;
    } catch (e) {}
    return fallback;
  }

  // ── Global Fetch Interceptor for Same-Origin CSRF Token & DB Telemetry Pill ──
  const originalFetch = window.fetch.bind(window);
  let activeApiRequests = 0;
  let dbPillTimer = null;
  const DOLL_PHRASES = [
    'Syncing with Neon DB...',
    'Decrypting Vault...',
    'Fetching Live Telemetry...',
    'Polishing Metrics...',
  ];

  function getDollSvgMarkup(mini = false) {
    const idSuffix = mini ? 'mini' : Math.random().toString(36).slice(2, 7);
    return `
      <svg class="${mini ? '' : 'vr-doll-svg'}" viewBox="0 0 80 80" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <defs>
          <linearGradient id="vrCrown-${idSuffix}" x1="24" y1="8" x2="56" y2="20" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stop-color="#f5c518"/>
            <stop offset="100%" stop-color="#ff6b2c"/>
          </linearGradient>
          <linearGradient id="vrBody-${idSuffix}" x1="18" y1="20" x2="62" y2="70" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stop-color="#1d1d2e"/>
            <stop offset="100%" stop-color="#0d0d14"/>
          </linearGradient>
        </defs>
        <!-- Tiny Royal Crown Antenna -->
        <path d="M29 19L32 10L40 15L48 10L51 19Z" fill="url(#vrCrown-${idSuffix})" stroke="#f5c518" stroke-width="1.4" stroke-linejoin="round"/>
        <circle cx="40" cy="8.5" r="2.2" fill="#f5c518"/>
        <!-- Arms -->
        <g class="vr-doll-arm-l">
          <rect x="9" y="42" width="9" height="17" rx="4.5" fill="#141420" stroke="rgba(245,197,24,0.45)" stroke-width="1.4"/>
        </g>
        <g class="vr-doll-arm-r">
          <rect x="62" y="42" width="9" height="17" rx="4.5" fill="#141420" stroke="rgba(245,197,24,0.45)" stroke-width="1.4"/>
        </g>
        <!-- Head / Capsule Doll Body -->
        <rect x="17" y="19" width="46" height="40" rx="18" fill="url(#vrBody-${idSuffix})" stroke="rgba(245,197,24,0.55)" stroke-width="1.6"/>
        <!-- Glass Visor -->
        <rect x="23" y="26" width="34" height="20" rx="9" fill="#050508" stroke="rgba(255,255,255,0.12)" stroke-width="1"/>
        <!-- Cheek Blushes -->
        <circle cx="26.5" cy="40" r="2.2" fill="#ff6b2c" opacity="0.55"/>
        <circle cx="53.5" cy="40" r="2.2" fill="#ff6b2c" opacity="0.55"/>
        <!-- Interactive Tracking Eyes -->
        <g class="vr-doll-eyes">
          <circle cx="33" cy="35.5" r="3.6" fill="#f5c518"/>
          <circle cx="47" cy="35.5" r="3.6" fill="#f5c518"/>
          <circle class="vr-doll-pupil" cx="33.8" cy="34.8" r="1.3" fill="#050508"/>
          <circle class="vr-doll-pupil" cx="47.8" cy="34.8" r="1.3" fill="#050508"/>
        </g>
        <!-- Tiny Smile -->
        <path d="M36 42.5C37.8 44.3 42.2 44.3 44 42.5" stroke="#22c55e" stroke-width="1.8" stroke-linecap="round"/>
        <!-- Lower Torso / Feet -->
        <rect x="27" y="59" width="26" height="10" rx="5" fill="#141420" stroke="rgba(255,255,255,0.14)" stroke-width="1.2"/>
        <circle cx="34" cy="64" r="1.6" fill="#22c55e"/>
        <circle cx="40" cy="64" r="1.6" fill="#f5c518"/>
        <circle cx="46" cy="64" r="1.6" fill="#ff6b2c"/>
      </svg>`;
  }

  function ensureDbPill() {
    let pill = document.getElementById('vr-db-pill');
    if (!pill && document.body) {
      pill = document.createElement('div');
      pill.id = 'vr-db-pill';
      pill.className = 'vr-db-pill';
      pill.title = 'Tap Royal Bot';
      pill.innerHTML = `${getDollSvgMarkup(true)}<span id="vr-db-pill-text">Syncing DB...</span>`;
      pill.addEventListener('click', () => {
        const nextPhrase = DOLL_PHRASES[Math.floor(Math.random() * DOLL_PHRASES.length)];
        document.getElementById('vr-db-pill-text').textContent = nextPhrase;
        pill.style.transform = 'scale(1.06)';
        setTimeout(() => { pill.style.transform = ''; }, 180);
      });
      document.body.appendChild(pill);
    }
    return pill;
  }

  function trackDbRequest(delta) {
    activeApiRequests = Math.max(0, activeApiRequests + delta);
    const pill = ensureDbPill();
    if (!pill) return;
    if (activeApiRequests > 0) {
      clearTimeout(dbPillTimer);
      dbPillTimer = setTimeout(() => {
        if (activeApiRequests > 0) pill.classList.add('active');
      }, 160);
    } else {
      clearTimeout(dbPillTimer);
      pill.classList.remove('active');
    }
  }

  function renderMascotLoader(targetEl, title = 'Syncing with Database...', subtitle = 'Click me while I fetch your data!') {
    if (!targetEl) return;
    targetEl.innerHTML = `
      <div class="vr-doll-loader">
        <div class="vr-doll-stage" title="Click Royal Bot!">
          <div class="vr-doll-orbit"></div>
          <div class="vr-doll-glow"></div>
          ${getDollSvgMarkup(false)}
        </div>
        <div class="vr-doll-title">${escapeHtml(title)}</div>
        <div class="vr-doll-sub">${escapeHtml(subtitle)}</div>
        <div class="vr-doll-hint">Interactive Bot · Move cursor or tap me</div>
      </div>`;

    const stage = targetEl.querySelector('.vr-doll-stage');
    const titleEl = targetEl.querySelector('.vr-doll-title');
    if (stage) {
      stage.addEventListener('click', () => {
        stage.classList.remove('excited');
        void stage.offsetWidth;
        stage.classList.add('excited');
        if (titleEl) {
          titleEl.textContent = DOLL_PHRASES[Math.floor(Math.random() * DOLL_PHRASES.length)];
        }
      });
    }
  }

  // Interactive cursor-tracking eyes for every visible Royal Doll loader
  document.addEventListener('mousemove', e => {
    const dolls = document.querySelectorAll('.vr-doll-stage svg');
    if (!dolls.length) return;
    dolls.forEach(svg => {
      const rect = svg.getBoundingClientRect();
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      const dx = Math.max(-1.6, Math.min(1.6, (e.clientX - cx) / 140));
      const dy = Math.max(-1.3, Math.min(1.3, (e.clientY - cy) / 140));
      svg.querySelectorAll('.vr-doll-pupil').forEach((p, idx) => {
        const baseX = idx === 0 ? 33.4 : 47.4;
        const baseY = 35.2;
        p.setAttribute('cx', (baseX + dx).toFixed(2));
        p.setAttribute('cy', (baseY + dy).toFixed(2));
      });
    });
  }, { passive: true });

  window.fetch = async function (input, init = {}) {
    const urlStr = typeof input === 'string' ? input : (input && input.url) || '';
    const method = (init.method || 'GET').toUpperCase();
    const isSameOrigin = urlStr.startsWith('/') || urlStr.startsWith(window.location.origin);
    const isApiCall = isSameOrigin && urlStr.includes('/api/');

    if (isSameOrigin && ['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
      if (!csrfToken) {
        try {
          const st = await originalFetch('/api/user/status');
          const stJson = await st.json();
          if (stJson.csrf_token) csrfToken = stJson.csrf_token;
        } catch (e) {}
      }
      const headers = new Headers(init.headers || {});
      if (csrfToken && !headers.has('X-CSRF-Token')) {
        headers.set('X-CSRF-Token', csrfToken);
      }
      init = { ...init, headers };
    }

    if (isApiCall) trackDbRequest(1);
    try {
      return await originalFetch(input, init);
    } finally {
      if (isApiCall) trackDbRequest(-1);
    }
  };

  // ── Floating Toast Notification ──
  function showToast(message, type = 'info') {
    let toast = document.getElementById('vr-global-toast');
    if (!toast) {
      toast = document.createElement('div');
      toast.id = 'vr-global-toast';
      toast.className = 'vr-toast';
      toast.innerHTML = '<span id="vr-toast-dot"></span><span id="vr-toast-text"></span>';
      document.body.appendChild(toast);
    }
    const dot = document.getElementById('vr-toast-dot');
    const txt = document.getElementById('vr-toast-text');
    dot.textContent = type === 'success' ? '✓' : type === 'error' ? '!' : '•';
    dot.style.color = type === 'success' ? 'var(--green)' : type === 'error' ? '#f87171' : 'var(--accent)';
    dot.style.fontWeight = '800';
    txt.textContent = message;
    toast.className = `vr-toast visible ${type}`;
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => toast.classList.remove('visible'), 3600);
  }

  // ── Unified Navbar & Mobile Drawer Injection (Single Source of Truth) ──
  function ensureUnifiedNav() {
    const nav = document.getElementById('main-nav');
    if (!nav) return;

    // Normalize footer copyright year across all pages
    const yr = document.getElementById('footer-year');
    if (yr) yr.textContent = new Date().getFullYear();

    // Active nav highlight (supports both /services and /services.html)
    const rawPath = location.pathname.split('/').pop() || 'index.html';
    const normPath = rawPath.replace(/\.html$/, '') || 'index';
    document.querySelectorAll('.nav-links a, .mobile-drawer a').forEach(a => {
      const href = (a.getAttribute('href') || '').split('?')[0].split('#')[0];
      const normHref = href.replace(/^\//, '').replace(/\.html$/, '') || 'index';
      if (normHref === normPath) {
        a.classList.add('active');
      }
    });

    // Inject Command Palette (⌘K) button inside nav right actions if not already present
    const navLinks = nav.querySelector('.nav-links');
    if (navLinks && !nav.querySelector('.cmd-trigger-btn')) {
      const li = document.createElement('li');
      li.innerHTML = `
        <button type="button" class="cmd-trigger-btn" id="cmd-open-btn" title="Quick Search (⌘K)" aria-label="Open quick search">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
          <span>Search</span>
          <span class="cmd-kbd">⌘K</span>
        </button>`;
      navLinks.insertBefore(li, navLinks.firstChild);
    }

    // Ensure mobile search button next to hamburger on mobile
    const ham = document.getElementById('hamburger');
    if (ham && !document.getElementById('mobile-cmd-btn')) {
      const wrap = document.createElement('div');
      wrap.className = 'mobile-nav-controls';
      wrap.style.cssText = 'display:none;align-items:center;gap:0.5rem;';
      const searchBtn = document.createElement('button');
      searchBtn.id = 'mobile-cmd-btn';
      searchBtn.type = 'button';
      searchBtn.className = 'hamburger';
      searchBtn.setAttribute('aria-label', 'Quick Search');
      searchBtn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>';
      searchBtn.addEventListener('click', openCommandPalette);
      ham.parentNode.insertBefore(wrap, ham);
      wrap.appendChild(searchBtn);
      wrap.appendChild(ham);

      const mq = window.matchMedia('(max-width: 1080px)');
      const syncMobileCtrl = () => {
        wrap.style.display = mq.matches ? 'flex' : 'none';
      };
      mq.addEventListener('change', syncMobileCtrl);
      syncMobileCtrl();
    }

    // Ensure mobile drawer exists even on legal pages
    let drawer = document.getElementById('mobile-drawer');
    if (ham && drawer) {
      ham.addEventListener('click', () => {
        const open = ham.classList.toggle('open');
        drawer.classList.toggle('open', open);
        document.body.style.overflow = open ? 'hidden' : '';
      });
      drawer.querySelectorAll('a').forEach(a => {
        a.addEventListener('click', () => {
          ham.classList.remove('open');
          drawer.classList.remove('open');
          document.body.style.overflow = '';
        });
      });
    }

    window.addEventListener('scroll', () => {
      nav.classList.toggle('scrolled', window.scrollY > 30);
    }, { passive: true });
  }

  // ── Scroll Reveal Observer ──
  const ro = new IntersectionObserver(entries => {
    entries.forEach(entry => {
      if (entry.isIntersecting) {
        const delay = Number(entry.target.dataset.delay || 0);
        setTimeout(() => entry.target.classList.add('visible'), delay);
        ro.unobserve(entry.target);
      }
    });
  }, { threshold: 0.06, rootMargin: '0px 0px -30px 0px' });

  function observeReveals(root = document) {
    root.querySelectorAll('.reveal').forEach((el, idx) => {
      if (!el.dataset.delay) el.dataset.delay = String((idx % 6) * 55);
      ro.observe(el);
    });
  }

  // ── Apply Site Configurations Dynamically ──
  async function loadSiteConfigs() {
    try {
      const resp = await fetch('/api/config');
      const data = await resp.json();
      if (data.csrf_token) csrfToken = data.csrf_token;
      if (data.configs) {
        cachedConfigs = { ...DEFAULT_CONFIGS, ...data.configs };
        applySiteConfigs(cachedConfigs);
      }
    } catch (e) {
      // Fallback safely to defaults
    }
  }

  function applySiteConfigs(cfg) {
    // Announcement Banner
    if (cfg.announcement_enabled && cfg.announcement_text && !location.pathname.startsWith('/admin') && !location.pathname.startsWith('/manager')) {
      let bar = document.getElementById('vr-announcement-bar');
      if (!bar) {
        bar = document.createElement('div');
        bar.id = 'vr-announcement-bar';
        bar.className = 'announcement-bar active';
        document.body.prepend(bar);
      }
      const link = safeUrl(cfg.announcement_link || 'projects.html', 'projects.html');
      bar.innerHTML = `<span class="live-indicator-dot"></span><span>${escapeHtml(cfg.announcement_text)}</span><a href="${escapeHtml(link)}">Explore →</a>`;
      document.body.classList.add('has-announcement');
    }

    // Dynamic text bindings via data-config attributes
    document.querySelectorAll('[data-config]').forEach(el => {
      const key = el.getAttribute('data-config');
      if (cfg[key] !== undefined && cfg[key] !== '') {
        el.textContent = decodeEntities(cfg[key]);
      }
    });

    document.querySelectorAll('[data-config-href]').forEach(el => {
      const key = el.getAttribute('data-config-href');
      if (cfg[key]) {
        el.setAttribute('href', safeUrl(cfg[key], '#'));
      }
    });

    // Social links in footer
    if (cfg.youtube_url) {
      document.querySelectorAll('.social-btn[aria-label="YouTube"], .social-yt').forEach(a => a.href = safeUrl(cfg.youtube_url));
    }
    if (cfg.instagram_url) {
      document.querySelectorAll('.social-btn[aria-label="Instagram"], .social-ig').forEach(a => a.href = safeUrl(cfg.instagram_url));
    }
    if (cfg.github_url) {
      document.querySelectorAll('.social-btn[aria-label="GitHub"], .social-gh').forEach(a => a.href = safeUrl(cfg.github_url));
    }
    if (cfg.twitter_url) {
      document.querySelectorAll('.social-btn[aria-label="Twitter"], .social-tw').forEach(a => a.href = safeUrl(cfg.twitter_url));
    }

    // Availability dot
    const dot = document.getElementById('hero-availability-dot');
    if (dot) {
      dot.style.background = cfg.availability_active ? 'var(--green)' : 'var(--accent2)';
    }

    // Maintenance Mode overlay for non-staff on public pages
    const isProtectedConsole = location.pathname.startsWith('/admin') || location.pathname.startsWith('/manager') || location.pathname.startsWith('/login');
    const isStaff = currentUser && (currentUser.is_admin || currentUser.is_manager);
    if (cfg.maintenance_mode && !isProtectedConsole && !isStaff) {
      if (!document.getElementById('vr-maintenance-overlay')) {
        const ov = document.createElement('div');
        ov.id = 'vr-maintenance-overlay';
        ov.style.cssText = 'position:fixed;inset:0;z-index:9999;background:rgba(5,5,8,0.96);backdrop-filter:blur(24px);display:flex;align-items:center;justify-content:center;padding:24px;text-align:center;';
        ov.innerHTML = `
          <div style="max-width:480px;background:var(--surface);border:1px solid var(--border-hi);border-radius:28px;padding:3rem 2rem;">
            <span class="badge badge-gold" style="margin-bottom:1.25rem;">Scheduled Upgrade</span>
            <h2 style="margin-bottom:0.75rem;">We're Polishing Things.</h2>
            <p style="margin-bottom:1.75rem;">V Royals Studio is undergoing scheduled improvements and will be back online shortly.</p>
            <a href="/login" class="btn btn-ghost btn-sm">Staff Sign In</a>
          </div>`;
        document.body.appendChild(ov);
      }
    }
  }

  // ── Auth State Synchronization ──
  async function updateNavAuth() {
    const cached = sessionStorage.getItem('vroyals_user');
    if (cached) {
      try {
        applyNavAuth(JSON.parse(cached));
      } catch (e) {}
    }

    try {
      const resp = await fetch('/api/user/status');
      const user = await resp.json();
      if (user.csrf_token) csrfToken = user.csrf_token;
      currentUser = user;
      if (user.logged_in) {
        sessionStorage.setItem('vroyals_user', JSON.stringify(user));
        applyNavAuth(user);
      } else {
        sessionStorage.removeItem('vroyals_user');
        applyNavAuth({ logged_in: false });
      }
      applySiteConfigs(cachedConfigs);
    } catch (e) {
      console.warn('Auth status check failed:', e);
    }
  }

  function applyNavAuth(user) {
    if (user && user.logged_in) {
      document.documentElement.classList.add('user-logged-in');
      const firstName = decodeEntities((user.full_name || 'User').split(' ')[0]);
      document.querySelectorAll('.user-name-placeholder').forEach(el => { el.textContent = firstName; });

      document.querySelectorAll('.user-avatar-placeholder').forEach(el => {
        if (user.avatar && safeUrl(user.avatar, '') !== '') {
          el.innerHTML = `<img src="${escapeHtml(user.avatar)}" alt="" style="width:22px;height:22px;border-radius:50%;display:block;object-fit:cover;">`;
        } else {
          el.innerHTML = `<span style="width:22px;height:22px;border-radius:50%;background:rgba(245,197,24,0.2);color:var(--accent);display:inline-flex;align-items:center;justify-content:center;font-size:0.7rem;font-weight:700;">${escapeHtml(firstName.charAt(0).toUpperCase())}</span>`;
        }
      });

      const isAdmin = Boolean(user.is_admin || user.role === 'admin');
      const isManager = Boolean(user.is_manager || user.role === 'manager' || isAdmin);
      const consoleHref = isAdmin ? '/admin' : '/manager';
      const consoleLabel = isAdmin ? 'Admin' : 'Manager';

      if (isManager) {
        document.querySelectorAll('.nav-links').forEach(navLinks => {
          let existing = navLinks.querySelector('.nav-admin-link');
          if (!existing) {
            existing = document.createElement('li');
            existing.className = 'nav-admin-link';
            const yourItems = navLinks.querySelector('li.nav-logged-in');
            if (yourItems) navLinks.insertBefore(existing, yourItems);
            else navLinks.appendChild(existing);
          }
          existing.innerHTML = `<a href="${consoleHref}" style="color:var(--accent2);font-weight:600;background:rgba(255,107,44,0.1);border:1px solid rgba(255,107,44,0.25);">${consoleLabel}</a>`;
        });

        document.querySelectorAll('.mobile-drawer').forEach(drawer => {
          let existingMob = drawer.querySelector('.nav-admin-link-mobile');
          if (!existingMob) {
            existingMob = document.createElement('a');
            existingMob.className = 'nav-admin-link-mobile';
            const yourItemsMob = drawer.querySelector('a.nav-logged-in');
            if (yourItemsMob) drawer.insertBefore(existingMob, yourItemsMob);
            else drawer.appendChild(existingMob);
          }
          existingMob.href = consoleHref;
          existingMob.style.color = 'var(--accent2)';
          existingMob.textContent = `${consoleLabel} Console`;
        });
      } else {
        document.querySelectorAll('.nav-admin-link, .nav-admin-link-mobile').forEach(el => el.remove());
      }

      // Show sleek personalized status chip in hero instead of overwriting hero H1
      const heroBanner = document.getElementById('hero-personal-greeting');
      if (heroBanner) {
        heroBanner.style.display = 'inline-flex';
        heroBanner.innerHTML = `Welcome back, <strong>${escapeHtml(firstName)}</strong> · <a href="${isManager ? consoleHref : 'my-reels.html'}" style="color:var(--accent);font-weight:600;">${isManager ? `Open ${consoleLabel} Console →` : 'Open My Vault →'}</a>`;
      }
    } else {
      document.documentElement.classList.remove('user-logged-in');
      document.querySelectorAll('.nav-admin-link, .nav-admin-link-mobile').forEach(el => el.remove());
      const heroBanner = document.getElementById('hero-personal-greeting');
      if (heroBanner) heroBanner.style.display = 'none';
    }
  }

  // ── Command Palette (⌘K) ──
  function ensureCommandPalette() {
    if (document.getElementById('vr-cmd-backdrop')) return;
    const backdrop = document.createElement('div');
    backdrop.id = 'vr-cmd-backdrop';
    backdrop.className = 'cmd-backdrop';
    backdrop.innerHTML = `
      <div class="cmd-modal" role="dialog" aria-modal="true" aria-label="Quick Launcher">
        <div class="cmd-input-row">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="var(--accent)" stroke-width="2.2"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
          <input type="text" id="vr-cmd-input" placeholder="Search pages, source code kits, cybersecurity services..." autocomplete="off"/>
          <button type="button" id="vr-cmd-close" class="cmd-kbd" style="cursor:pointer;">ESC</button>
        </div>
        <div class="cmd-results" id="vr-cmd-results"></div>
      </div>`;
    document.body.appendChild(backdrop);

    backdrop.addEventListener('click', e => {
      if (e.target === backdrop) closeCommandPalette();
    });
    document.getElementById('vr-cmd-close').addEventListener('click', closeCommandPalette);
    document.getElementById('vr-cmd-input').addEventListener('input', e => renderCommandResults(e.target.value));
  }

  async function openCommandPalette() {
    ensureCommandPalette();
    const bd = document.getElementById('vr-cmd-backdrop');
    bd.classList.add('open');
    const inp = document.getElementById('vr-cmd-input');
    inp.value = '';
    inp.focus();

    if (!cachedStoreProducts.length) {
      try {
        const r = await fetch('/api/store');
        if (r.ok) cachedStoreProducts = await r.json();
      } catch (e) {}
    }
    if (!cachedPricing.length) {
      try {
        const r = await fetch('/api/pricing');
        if (r.ok) cachedPricing = await r.json();
      } catch (e) {}
    }
    renderCommandResults('');
  }

  function closeCommandPalette() {
    const bd = document.getElementById('vr-cmd-backdrop');
    if (bd) bd.classList.remove('open');
  }

  function renderCommandResults(queryRaw) {
    const container = document.getElementById('vr-cmd-results');
    if (!container) return;
    const q = (queryRaw || '').trim().toLowerCase();

    const pages = [
      { title: 'Home', sub: 'Studio showcase & live telemetry', href: 'index.html', badge: 'Page' },
      { title: 'Services & Quote Estimator', sub: 'Web, Project Dev & Cybersecurity packages', href: 'services.html', badge: 'Page' },
      { title: 'Digital Vault Store', sub: 'Full source code & security kits', href: 'projects.html', badge: 'Store' },
      { title: 'YouTube Hub', sub: `${cachedConfigs.youtube_channel_name || 'Cybersecurity with Veera'} tutorials & stats`, href: 'youtube.html', badge: 'Media' },
      { title: 'About Founder', sub: 'Meet Veerapandi & engineering stack', href: 'about.html', badge: 'About' },
      { title: 'Contact & Project Scoping', sub: 'Start a project or request security audit', href: 'contact.html', badge: 'Contact' },
    ];
    if (currentUser && currentUser.logged_in) {
      pages.push({ title: 'My Client Vault', sub: 'Purchased kits, guides & invoices', href: 'my-reels.html', badge: 'Vault' });
      if (currentUser.is_admin) pages.push({ title: 'Admin Control Center', sub: 'Full analytics, roles, configs & security', href: '/admin', badge: 'Admin' });
      else if (currentUser.is_manager) pages.push({ title: 'Manager Operations Console', sub: 'Sales analytics, orders & inventory', href: '/manager', badge: 'Manager' });
    } else {
      pages.push({ title: 'Sign In / Create Account', sub: 'Access your vault & invoices', href: 'login.html', badge: 'Auth' });
    }

    const matchedPages = pages.filter(p => !q || p.title.toLowerCase().includes(q) || p.sub.toLowerCase().includes(q));
    const matchedStore = cachedStoreProducts.filter(p =>
      !q || (p.title || '').toLowerCase().includes(q) || (p.category || '').toLowerCase().includes(q) || (p.tech_stack || '').toLowerCase().includes(q)
    ).slice(0, 6);
    const matchedServices = cachedPricing.filter(s =>
      !q || (s.service || '').toLowerCase().includes(q) || (s.category || '').toLowerCase().includes(q)
    ).slice(0, 4);

    let htmlOut = '';
    if (matchedPages.length) {
      htmlOut += '<div class="cmd-group-label">Navigation</div>';
      htmlOut += matchedPages.map(p => `
        <a href="${escapeHtml(p.href)}" class="cmd-item">
          <div><div class="cmd-item-title">${escapeHtml(p.title)}</div><div class="cmd-item-sub">${escapeHtml(p.sub)}</div></div>
          <span class="badge badge-muted">${escapeHtml(p.badge)}</span>
        </a>`).join('');
    }
    if (matchedStore.length) {
      htmlOut += '<div class="cmd-group-label">Digital Store</div>';
      htmlOut += matchedStore.map(p => `
        <a href="project-details.html?id=${encodeURIComponent(p.id)}" class="cmd-item">
          <div><div class="cmd-item-title">${escapeHtml(p.title)}</div><div class="cmd-item-sub">${escapeHtml(p.category)} · ${escapeHtml(p.tech_stack || 'Source Code')}</div></div>
          <span class="badge badge-gold">${escapeHtml(cachedConfigs.currency_symbol || '₹')}${Number(p.sale_price || 0).toFixed(0)}</span>
        </a>`).join('');
    }
    if (matchedServices.length) {
      htmlOut += '<div class="cmd-group-label">Services</div>';
      htmlOut += matchedServices.map(s => `
        <a href="services.html" class="cmd-item">
          <div><div class="cmd-item-title">${escapeHtml(s.service)}</div><div class="cmd-item-sub">${escapeHtml(s.category)} service</div></div>
          <span class="badge badge-green">${escapeHtml(cachedConfigs.currency_symbol || '₹')}${Number(s.discounted_price || 0).toFixed(0)}</span>
        </a>`).join('');
    }
    if (!htmlOut) {
      htmlOut = '<div style="padding:2rem;text-align:center;color:var(--muted);">No matching items found.</div>';
    }
    container.innerHTML = htmlOut;
  }

  document.addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      const bd = document.getElementById('vr-cmd-backdrop');
      if (bd && bd.classList.contains('open')) closeCommandPalette();
      else openCommandPalette();
    } else if (e.key === 'Escape') {
      closeCommandPalette();
    }
  });

  // ── Animated Overall Stats Counters ──
  const animateStats = async () => {
    try {
      const resp = await fetch('/api/stats/overall?_t=' + Date.now(), { cache: 'no-store' });
      const data = await resp.json();
      const map = {
        'stat-projects': data.projects,
        'stat-clients': data.clients,
        'stat-rating': data.rating,
        'stat-years': data.years,
      };
      for (const [id, val] of Object.entries(map)) {
        const el = document.getElementById(id);
        if (!el) continue;
        el.dataset.target = val;
        el.style.fontVariantNumeric = 'tabular-nums';
        const target = parseFloat(val) || 0;
        const isFloat = id === 'stat-rating';
        const duration = 1600;
        const startTime = performance.now();
        let suffix = '+';
        if (id === 'stat-rating') suffix = '★';
        else if (id === 'stat-years') suffix = 'yr';
        const easeOut = t => (t === 1 ? 1 : 1 - Math.pow(2, -10 * t));

        const step = now => {
          const progress = Math.min((now - startTime) / duration, 1);
          const cur = target * easeOut(progress);
          el.textContent = (progress === 1 ? target : cur).toFixed(isFloat ? 1 : 0) + suffix;
          if (progress < 1) requestAnimationFrame(step);
        };
        requestAnimationFrame(step);
      }
    } catch (e) {}
  };

  // ── YouTube Live Telemetry ──
  // ── YouTube Live Telemetry (0 while syncing + smooth count-up + featured embed) ──
  const ytPrevValues = {};
  function animateCountUp(el, targetRaw) {
    if (!el) return;
    const target = Math.max(0, parseInt(targetRaw, 10) || 0);
    const key = el.id || 'yt';
    const startVal = ytPrevValues[key] || 0;
    ytPrevValues[key] = target;

    const fmt = new Intl.NumberFormat();
    if (startVal === target) {
      el.textContent = fmt.format(target);
      return;
    }

    el.style.fontVariantNumeric = 'tabular-nums';
    const duration = 1450;
    const startTime = performance.now();
    const easeOutExpo = t => (t === 1 ? 1 : 1 - Math.pow(2, -10 * t));

    const step = now => {
      const progress = Math.min((now - startTime) / duration, 1);
      const current = Math.round(startVal + (target - startVal) * easeOutExpo(progress));
      el.textContent = fmt.format(progress === 1 ? target : current);
      if (progress < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  const fetchYouTubeStats = async () => {
    try {
      const resp = await fetch('/api/stats/youtube');
      const data = await resp.json();
      if (!data.error) {
        ['yt-subs', 'yt-subs-page'].forEach(id => animateCountUp(document.getElementById(id), data.full_subs));
        ['yt-views', 'yt-views-page'].forEach(id => animateCountUp(document.getElementById(id), data.full_views));
        animateCountUp(document.getElementById('yt-videos-count'), data.videos);
      }
    } catch (e) {}
  };

  function updateShowcaseEmbed(latestVideo) {
    const box = document.getElementById('yt-showcase-embed');
    if (!box) return;
    if (latestVideo && latestVideo.id && !box.dataset.loaded) {
      box.dataset.loaded = '1';
      const safeVid = encodeURIComponent(latestVideo.id);
      box.innerHTML = `<iframe src="https://www.youtube.com/embed/${safeVid}" title="${escapeHtml(latestVideo.title || `${cachedConfigs.youtube_channel_name || 'Cybersecurity with Veera'} Video`)}" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" allowfullscreen loading="lazy"></iframe>`;
    } else if (!box.dataset.loaded) {
      box.innerHTML = `<div style="width:100%;height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:0.75rem;padding:1.5rem;text-align:center;">
        <p style="font-size:0.9rem;">Watch our latest tutorials &amp; cybersecurity breakdowns on YouTube.</p>
        <a href="${escapeHtml(safeUrl(cachedConfigs.youtube_url, 'https://www.youtube.com/channel/UCPUS-XlXHCF4PntvyV-WVKg'))}" target="_blank" rel="noopener noreferrer" class="btn btn-primary btn-sm">Open YouTube Channel →</a>
      </div>`;
    }
  }

  let ytNextPageToken = null;
  const renderVideos = (videos, clear = false) => {
    const grid = document.getElementById('yt-grid');
    if (!grid) return;
    if (clear) grid.innerHTML = '';
    if (!videos || !videos.length) {
      if (clear) {
        grid.innerHTML = '<div style="grid-column:1/-1;text-align:center;padding:3rem;color:var(--muted);">No videos found matching your search.</div>';
      }
      return;
    }
    videos.forEach(v => {
      const card = document.createElement('div');
      card.className = 'vid-card v-card reveal visible';
      card.style.padding = '0';
      const vidId = encodeURIComponent(v.id);
      card.innerHTML = `
        <a href="https://www.youtube.com/watch?v=${vidId}" target="_blank" rel="noopener noreferrer" class="vid-thumb-link">
          <div class="vid-thumb">
            <img src="${escapeHtml(safeUrl(v.thumbnail, ''))}" alt="${escapeHtml(v.title)}" loading="lazy" />
            <div class="play-overlay"><span class="play-icon">▶</span></div>
          </div>
        </a>
        <div class="vid-info">
          <div class="vid-title">${escapeHtml(v.title)}</div>
          <div class="vid-meta">${v.published ? new Date(v.published).toLocaleDateString() : ''}</div>
        </div>`;
      grid.appendChild(card);
    });
  };

  const fetchRecentVideos = async (token = null) => {
    const grid = document.getElementById('yt-grid');
    if (!grid) return;
    if (!token) {
      grid.innerHTML = '<div class="v-card" style="grid-column:1/-1;" id="yt-doll-slot"></div>';
      renderMascotLoader(document.getElementById('yt-doll-slot'), 'Loading YouTube Feed...', `Fetching latest uploads from ${cachedConfigs.youtube_channel_name || 'Cybersecurity with Veera'}`);
    }
    try {
      const url = token ? `/api/youtube/videos?pageToken=${encodeURIComponent(token)}` : '/api/youtube/videos';
      const resp = await fetch(url);
      const data = await resp.json();
      if (data.videos && data.videos.length) {
        if (!token) updateShowcaseEmbed(data.videos[0]);
        renderVideos(data.videos, !token);
        ytNextPageToken = data.nextPageToken;
        const btnWrap = document.getElementById('load-more-wrap');
        if (btnWrap) btnWrap.style.display = ytNextPageToken ? 'flex' : 'none';
      } else if (!token) {
        updateShowcaseEmbed(null);
        grid.innerHTML = `
          <div class="v-card" style="grid-column:1/-1;text-align:center;padding:3rem;">
            <p style="margin-bottom:1rem;">Watch all tutorials, security walkthroughs, and project breakdowns directly on our channel.</p>
            <a href="${escapeHtml(safeUrl(cachedConfigs.youtube_url, 'https://youtube.com'))}" target="_blank" rel="noopener noreferrer" class="btn btn-primary btn-sm">Open YouTube Channel →</a>
          </div>`;
        const btnWrap = document.getElementById('load-more-wrap');
        if (btnWrap) btnWrap.style.display = 'none';
      }
    } catch (e) {}
  };

  // ── Client Testimonials Carousel ──
  async function initReviews() {
    const footer = document.querySelector('.site-footer');
    if (!footer || location.pathname.startsWith('/admin') || location.pathname.startsWith('/manager') || location.pathname.includes('login') || location.pathname.includes('signup') || location.pathname.includes('forgot-password')) {
      return;
    }

    try {
      const resp = await fetch('/api/reviews');
      const reviews = await resp.json();
      if (!Array.isArray(reviews) || reviews.length === 0) return;

      const sec = document.createElement('section');
      sec.className = 'reviews-section reveal visible';
      sec.id = 'dynamic-reviews-section';
      sec.innerHTML = `
        <div class="container">
          <div style="text-align:center;margin-bottom:2.5rem;">
            <div class="section-label">Verified Client Proof</div>
            <h2>Client <span class="text-accent">Success.</span></h2>
          </div>
          <div class="reviews-viewport">
            <div class="reviews-track" id="reviews-track"></div>
          </div>
          ${reviews.length > 1 ? `
          <div class="reviews-controls">
            <button type="button" class="rev-nav-btn" id="rev-prev" aria-label="Previous review">←</button>
            <div class="rev-dots" id="rev-dots"></div>
            <button type="button" class="rev-nav-btn" id="rev-next" aria-label="Next review">→</button>
          </div>` : ''}
        </div>`;
      footer.parentNode.insertBefore(sec, footer);

      const track = document.getElementById('reviews-track');
      const dotsWrap = document.getElementById('rev-dots');

      reviews.forEach((r, idx) => {
        const rating = Math.max(1, Math.min(5, Number(r.rating) || 5));
        const stars = '★'.repeat(rating) + '☆'.repeat(5 - rating);
        const card = document.createElement('div');
        card.className = 'review-card';
        const avatarHtml = r.avatar_url && safeUrl(r.avatar_url, '')
          ? `<img src="${escapeHtml(r.avatar_url)}" alt="${escapeHtml(r.user_name || 'Client')}" loading="lazy"/>`
          : `<div style="width:46px;height:46px;border-radius:50%;background:rgba(245,197,24,0.12);border:1.5px solid var(--accent);display:flex;align-items:center;justify-content:center;color:var(--accent);font-weight:700;">${escapeHtml((r.user_name || 'C').charAt(0).toUpperCase())}</div>`;

        card.innerHTML = `
          <div class="review-stars">${stars}</div>
          <p class="review-text">“${escapeHtml(r.comment)}”</p>
          <div class="review-user">
            ${avatarHtml}
            <div>
              <div class="rev-name">${escapeHtml(r.user_name || 'Verified Client')}</div>
              <div class="rev-role">${escapeHtml(r.user_role || 'Verified Client')}${r.item_name ? ` · ${escapeHtml(r.item_name)}` : ''}</div>
            </div>
          </div>`;
        track.appendChild(card);

        if (dotsWrap) {
          const dot = document.createElement('button');
          dot.type = 'button';
          dot.className = `rev-dot ${idx === 0 ? 'active' : ''}`;
          dot.style.border = 'none';
          dot.addEventListener('click', () => goToSlide(idx));
          dotsWrap.appendChild(dot);
        }
      });

      if (reviews.length > 1) {
        let index = 0;
        let paused = false;
        const total = reviews.length;

        function goToSlide(i) {
          index = ((i % total) + total) % total;
          track.style.transform = `translateX(${index * -100}%)`;
          if (dotsWrap) {
            dotsWrap.querySelectorAll('.rev-dot').forEach((d, di) => d.classList.toggle('active', di === index));
          }
        }

        document.getElementById('rev-prev')?.addEventListener('click', () => goToSlide(index - 1));
        document.getElementById('rev-next')?.addEventListener('click', () => goToSlide(index + 1));
        sec.addEventListener('mouseenter', () => paused = true);
        sec.addEventListener('mouseleave', () => paused = false);

        setInterval(() => {
          if (!paused) goToSlide(index + 1);
        }, 5500);
      }
    } catch (e) {}
  }

  // ── Homepage Store Preview ──
  async function initStorePreview() {
    const grid = document.getElementById('index-store-grid');
    if (!grid) return;

    grid.innerHTML = '<div class="v-card" style="grid-column:1/-1;" id="idx-store-doll-slot"></div>';
    renderMascotLoader(document.getElementById('idx-store-doll-slot'), 'Fetching Featured Kits...', 'Syncing live store catalog');

    try {
      const resp = await fetch('/api/store');
      const products = await resp.json();
      if (!Array.isArray(products) || products.length === 0) {
        grid.innerHTML = '<div class="v-card" style="grid-column:1/-1;text-align:center;padding:2.5rem;"><p>New digital assets launching soon.</p></div>';
        return;
      }
      cachedStoreProducts = products;
      grid.innerHTML = '';

      if (products.length === 1) {
        grid.style.gridTemplateColumns = '1fr';
      } else if (products.length === 2) {
        grid.style.gridTemplateColumns = 'repeat(auto-fit, minmax(320px, 1fr))';
      } else {
        grid.style.gridTemplateColumns = '';
      }

      products.slice(0, 3).forEach((p, idx) => {
        const card = document.createElement('div');
        card.className = 'v-card reveal visible';
        card.style.cssText = products.length === 1
          ? 'display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:2rem;align-items:center;'
          : 'display:flex;flex-direction:column;height:100%;';
        if (idx === 1) card.style.borderColor = 'rgba(245,197,24,0.32)';

        const badge = p.badge_text || (idx === 1 ? 'Popular' : p.category.toUpperCase());
        const thumbHtml = p.thumbnail
          ? `<a href="project-details.html?id=${encodeURIComponent(p.id)}" class="service-card-img" style="${products.length === 1 ? 'margin-bottom:0;' : 'margin-bottom:1.25rem;'}display:block;"><img src="${escapeHtml(safeUrl(p.thumbnail))}" alt="${escapeHtml(p.title)}" loading="lazy"/></a>`
          : '';

        const bodyInner = `
          <div style="display:flex;flex-direction:column;height:100%;">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:0.75rem;gap:0.5rem;">
              <span class="badge ${idx === 1 ? 'badge-gold' : 'badge-muted'}">${escapeHtml(badge)}</span>
              ${p.discount_percent > 0 ? `<span class="badge badge-green">${Math.round(p.discount_percent)}% OFF</span>` : ''}
            </div>
            <h4>${escapeHtml(p.title)}</h4>
            <p class="line-clamp-3" style="font-size:0.9rem;margin-top:0.5rem;flex:1;">${escapeHtml(p.description)}</p>
            <div class="store-card-footer" style="display:flex;justify-content:space-between;align-items:center;margin-top:1.5rem;padding-top:1.1rem;border-top:1px solid var(--border);">
              <div>
                <span class="price-tag">${escapeHtml(cachedConfigs.currency_symbol || '₹')}${Number(p.sale_price || 0).toFixed(0)}</span>
                ${p.sale_price < p.original_price ? `<span style="text-decoration:line-through;color:var(--muted);font-size:0.78rem;margin-left:0.4rem;">${escapeHtml(cachedConfigs.currency_symbol || '₹')}${Number(p.original_price).toFixed(0)}</span>` : ''}
              </div>
              <a href="project-details.html?id=${encodeURIComponent(p.id)}" class="btn ${idx === 1 || products.length === 1 ? 'btn-primary' : 'btn-ghost'} btn-sm">Inspect →</a>
            </div>
          </div>`;

        card.innerHTML = `${thumbHtml}${bodyInner}`;
        grid.appendChild(card);
      });
    } catch (e) {}
  }

  // Expose shared utilities globally
  window.VRoyals = {
    escapeHtml,
    decodeEntities,
    safeUrl,
    showToast,
    renderMascotLoader,
    getDollSvgMarkup,
    openCommandPalette,
    closeCommandPalette,
    getConfigs: () => cachedConfigs,
    getCurrentUser: () => currentUser,
    getCsrfToken: () => csrfToken,
    refreshAuth: updateNavAuth,
  };

  // Boot sequence
  ensureUnifiedNav();
  observeReveals();

  document.getElementById('cmd-open-btn')?.addEventListener('click', openCommandPalette);

  const statsSection = document.querySelector('.hero-stats');
  if (statsSection) {
    const statsObs = new IntersectionObserver(entries => {
      if (entries[0].isIntersecting) {
        animateStats();
        statsObs.unobserve(entries[0].target);
      }
    }, { threshold: 0.05 });
    statsObs.observe(statsSection);
    if (statsSection.getBoundingClientRect().top < window.innerHeight) {
      animateStats();
    }
  }

  if (document.getElementById('yt-subs') || document.getElementById('yt-subs-page')) {
    fetchYouTubeStats();
    setInterval(fetchYouTubeStats, 60000);
  }
  if (document.getElementById('yt-showcase-embed') && !document.getElementById('yt-grid')) {
    // Homepage showcase video fetch
    fetch('/api/youtube/videos')
      .then(r => r.json())
      .then(d => updateShowcaseEmbed(d.videos && d.videos[0] ? d.videos[0] : null))
      .catch(() => updateShowcaseEmbed(null));
  }
  if (document.getElementById('yt-grid')) {
    fetchRecentVideos();
    document.getElementById('load-more-btn')?.addEventListener('click', () => {
      if (ytNextPageToken) fetchRecentVideos(ytNextPageToken);
    });
    const ytSearch = document.getElementById('yt-search');
    if (ytSearch) {
      let timer;
      ytSearch.addEventListener('input', e => {
        clearTimeout(timer);
        timer = setTimeout(async () => {
          const q = e.target.value.trim();
          if (!q) {
            fetchRecentVideos();
            return;
          }
          try {
            const resp = await fetch(`/api/youtube/search?q=${encodeURIComponent(q)}`);
            const videos = await resp.json();
            if (Array.isArray(videos)) {
              renderVideos(videos, true);
              const bw = document.getElementById('load-more-wrap');
              if (bw) bw.style.display = 'none';
            }
          } catch (err) {}
        }, 400);
      });
    }
  }

  loadSiteConfigs();
  initStorePreview();
  initReviews();
  updateNavAuth();
})();
