/* Token Ledger Panel Controller */
(function () {
  const I18N = {
    en: {
      brand: 'Token Ledger',
      sub: 'Local AI Compute Observatory',
      today: "Today's Equivalent Spend",
      period: 'Period Spend',
      cache: 'Prompt Cache Hit Rate',
      cacheDesc: 'Served from prompt cache',
      saved: 'Saved by Caching',
      savedTag: 'Avoided input cost',
      savedNote: 'Prompt cache efficiency dividend',
      spline: 'Daily Spend Rhythm',
      heatmap: '90-Day Burn Heatmap',
      heatLess: 'Quiet',
      heatMore: 'Peak Burn',
      sankey: 'Compute Cost Flow · Agent → Model → Project',
      sankeyHint: 'Hover any ribbon to trace spend',
      projects: 'Top Projects by Compute Cost',
      projHint: 'Click to filter',
      rightTitle: 'Models & Heavy Sessions',
      models: 'Models',
      sessions: 'Sessions',
      allAgents: 'All Agents',
      empty: 'No local coding agent sessions found for this filter.',
      activeDays: 'active days',
      budget: 'budget',
      sessionsUnit: 'sessions',
      cachedUnit: 'cached',
    },
    'zh-CN': {
      brand: '算力账本',
      sub: '本机 AI 算力与缓存效率观测台',
      today: '今日等效花费',
      period: '区间累计花费',
      cache: 'Prompt 缓存命中率',
      cacheDesc: '由上下文缓存直接命中',
      saved: '缓存省下金额',
      savedTag: '免除的重复输入费用',
      savedNote: '高效复用上下文带来的算力红利',
      spline: '每日算力消耗曲线',
      heatmap: '近 90 天烧钱热力图',
      heatLess: '静默',
      heatMore: '峰值',
      sankey: '算力流向桑基图 · Agent → 模型 → 项目',
      sankeyHint: '悬停任意流带查看路径花费',
      projects: '项目算力排行',
      projHint: '点击筛选',
      rightTitle: '模型分布与高耗会话',
      models: '按模型',
      sessions: '高耗会话',
      allAgents: '全部 Agent',
      empty: '当前筛选条件下暂无本机编码 Agent 记录。',
      activeDays: '天活跃',
      budget: '日预算',
      sessionsUnit: '次会话',
      cachedUnit: '缓存命中',
    },
  };

  const state = {
    lang: 'en',
    hostTheme: '',
    days: 30,
    currency: 'USD',
    usdCny: 7.25,
    currencyDirty: false,
    agent: '',
    project: '',
    rtab: 'models',
    snapshot: null,
  };

  const $ = (id) => document.getElementById(id);
  const L = (k) => (I18N[state.lang] || I18N.en)[k] || I18N.en[k] || k;

  function escapeHtml(s) {
    return String(s || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function fmtMoney(usd) {
    const val = Math.max(0, Number(usd || 0));
    if (state.currency === 'CNY') {
      const cny = val * state.usdCny;
      if (cny > 0 && cny < 0.01) return '¥<0.01';
      return `¥${cny.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    }
    if (val > 0 && val < 0.01) return '$<0.01';
    return `$${val.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }

  function fmtTokens(n) {
    const v = Math.max(0, Number(n || 0));
    if (v >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
    if (v >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
    if (v >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
    return String(Math.round(v));
  }

  function showTooltip(h, b, x, y) {
    const tt = $('tooltip');
    if (!h) {
      tt.classList.remove('show');
      return;
    }
    $('ttH').textContent = h;
    $('ttB').textContent = b || '';
    tt.style.left = `${Math.min(window.innerWidth - 240, x + 14)}px`;
    tt.style.top = `${Math.min(window.innerHeight - 76, y + 14)}px`;
    tt.classList.add('show');
  }

  function applyLang() {
    document.documentElement.lang = state.lang;
    $('brandTitle').textContent = L('brand');
    $('brandSub').textContent = L('sub');
    $('lToday').textContent = L('today');
    $('lPeriod').textContent = L('period');
    $('lCache').textContent = L('cache');
    $('lCacheDesc').textContent = L('cacheDesc');
    $('lSaved').textContent = L('saved');
    $('lSavedTag').textContent = L('savedTag');
    $('vSavedNote').textContent = L('savedNote');
    $('hSpline').textContent = L('spline');
    $('hHeatmap').textContent = L('heatmap');
    $('lHeatLess').textContent = L('heatLess');
    $('lHeatMore').textContent = L('heatMore');
    $('hSankey').textContent = L('sankey');
    $('lSankeyHint').textContent = L('sankeyHint');
    $('hProjects').textContent = L('projects');
    $('lProjHint').textContent = L('projHint');
    $('hRightTitle').textContent = L('rightTitle');
    $('tabModels').textContent = L('models');
    $('tabSessions').textContent = L('sessions');
  }

  async function detectLang() {
    try {
      const res = await fetch('/api/settings');
      if (res.ok) {
        const d = await res.json();
        const lang = String(d.ui_language || (d.settings && d.settings.ui_language) || '').toLowerCase();
        if (lang.startsWith('zh')) state.lang = 'zh-CN';
        else if (lang.startsWith('en')) state.lang = 'en';
      }
    } catch (_) {}
    applyLang();
  }

  function render() {
    const snap = state.snapshot;
    if (!snap) return;
    const theme = state.hostTheme || snap.theme || 'dark';
    document.body.classList.toggle('light', theme === 'light');
    document.querySelectorAll('#curSeg button').forEach((b) => {
      b.classList.toggle('active', b.dataset.cur === state.currency);
    });

    const s = snap.summary || {};
    $('vToday').textContent = fmtMoney(s.today_usd);
    $('vBurnRate').textContent = `${fmtMoney(s.burn_rate_hr)}/hr`;
    $('vTodayTokens').textContent = `${fmtTokens(s.today_tokens)} tokens`;
    $('vBudgetPct').textContent = `${s.daily_budget_pct || 0}% ${L('budget')}`;
    const fill = $('budgetFill');
    fill.style.width = `${Math.min(100, s.daily_budget_pct || 0)}%`;
    fill.classList.toggle('warn', (s.daily_budget_pct || 0) >= 85);

    $('vPeriod').textContent = fmtMoney(s.period_usd);
    $('vSessions').textContent = `${s.sessions || 0} ${L('sessionsUnit')}`;
    $('vPeriodTokens').textContent = `${fmtTokens(s.period_tokens)} tokens`;

    // Token composition stacked bar
    const stack = $('tokenStack');
    stack.innerHTML = '';
    const tot = Math.max(1, (s.in_tokens || 0) + (s.out_tokens || 0) + (s.cache_read_tokens || 0) + (s.cache_write_tokens || 0));
    const segs = [
      { v: s.cache_read_tokens || 0, c: 'var(--green)' },
      { v: s.in_tokens || 0, c: 'var(--accent)' },
      { v: s.cache_write_tokens || 0, c: 'var(--purple)' },
      { v: s.out_tokens || 0, c: 'var(--gold)' },
    ];
    for (const sg of segs) {
      if (!sg.v) continue;
      const div = document.createElement('div');
      div.className = 'stack-seg';
      div.style.width = `${Math.max(2, (sg.v / tot) * 100)}%`;
      div.style.background = sg.c;
      stack.appendChild(div);
    }

    // Cache gauge
    const pct = Math.max(0, Math.min(100, Number(s.cache_hit_pct || 0)));
    $('vCachePct').textContent = `${pct}%`;
    $('vCacheTokens').textContent = `${fmtTokens(s.cache_read_tokens)} ${L('cachedUnit')}`;
    const circ = 157.08;
    $('gaugeArc').setAttribute('stroke-dashoffset', String((circ * (1 - pct / 100)).toFixed(2)));

    $('vSaved').textContent = fmtMoney(s.cache_saved_usd);

    renderAgentBar(snap.agents || []);

    // Spline (trailing `state.days` days)
    const slice = (snap.daily || []).slice(-state.days);
    const peak = Math.max(0, ...slice.map((d) => d.usd || 0));
    $('vSplinePeak').textContent = peak > 0 ? `Peak ${fmtMoney(peak)}` : '';
    window.TokenLedgerCharts.renderSpline($('splineHost'), slice, fmtMoney, fmtTokens, showTooltip);

    // Heatmap (90 days)
    renderHeatmap((snap.daily || []).slice(-91));

    // Sankey
    window.TokenLedgerCharts.renderSankey($('sankeyHost'), snap.sankey, fmtMoney, showTooltip, L('empty'));

    renderProjects(snap.projects || []);
    renderRightList(snap);
  }

  function renderAgentBar(agents) {
    const bar = $('agentBar');
    bar.innerHTML = '';
    const allBtn = document.createElement('button');
    allBtn.className = 'pill-btn' + (!state.agent ? ' active' : '');
    allBtn.textContent = L('allAgents');
    allBtn.onclick = () => { state.agent = ''; poll(); };
    bar.appendChild(allBtn);

    for (const a of agents) {
      const btn = document.createElement('button');
      btn.className = 'pill-btn' + (state.agent === a.id ? ' active' : '');
      btn.textContent = `${a.name} · ${fmtMoney(a.usd)}`;
      btn.onclick = () => {
        state.agent = state.agent === a.id ? '' : a.id;
        poll();
      };
      bar.appendChild(btn);
    }
  }

  function renderHeatmap(days) {
    const grid = $('heatmapGrid');
    grid.innerHTML = '';
    const active = days.filter((d) => d.usd > 0).length;
    $('vActiveDays').textContent = `${active} ${L('activeDays')}`;
    const maxV = Math.max(0.01, ...days.map((d) => d.usd || 0));

    for (const d of days) {
      const cell = document.createElement('div');
      const r = (d.usd || 0) / maxV;
      let lvl = '';
      if (d.usd > 0) {
        if (r > 0.72) lvl = ' l4';
        else if (r > 0.42) lvl = ' l3';
        else if (r > 0.16) lvl = ' l2';
        else lvl = ' l1';
      }
      cell.className = 'heat-cell' + lvl;
      cell.addEventListener('mousemove', (e) => {
        showTooltip(
          d.date,
          `${fmtMoney(d.usd)} · ${fmtTokens(d.tokens)} · ${d.sessions} ${L('sessionsUnit')}`,
          e.clientX,
          e.clientY
        );
      });
      cell.addEventListener('mouseleave', () => showTooltip(null));
      grid.appendChild(cell);
    }
  }

  function renderProjects(projects) {
    const list = $('projectsList');
    list.innerHTML = '';
    if (!projects.length) {
      list.innerHTML = `<div class="empty">${L('empty')}</div>`;
      return;
    }
    const maxUsd = Math.max(0.01, ...projects.map((p) => p.usd || 0));
    for (const p of projects.slice(0, 10)) {
      const row = document.createElement('div');
      row.className = 'rank-row' + (state.project === p.name ? ' selected' : '');
      const pctW = Math.max(4, Math.round((p.usd / maxUsd) * 100));
      row.innerHTML = `
        <div class="rank-top">
          <span class="rank-name">${escapeHtml(p.name)}</span>
          <span class="rank-cost">${fmtMoney(p.usd)}</span>
        </div>
        <div class="progress-track"><div class="progress-fill" style="width:${pctW}%"></div></div>
        <div class="rank-sub">
          <span>${fmtTokens(p.tokens)} · ${p.sessions} ${L('sessionsUnit')}</span>
          <span class="tag">${p.cache_hit_pct}% cache</span>
        </div>
      `;
      row.onclick = () => {
        state.project = state.project === p.name ? '' : p.name;
        poll();
      };
      list.appendChild(row);
    }
  }

  function renderRightList(snap) {
    const list = $('rightList');
    list.innerHTML = '';
    if (state.rtab === 'models') {
      const models = snap.models || [];
      if (!models.length) {
        list.innerHTML = `<div class="empty">${L('empty')}</div>`;
        return;
      }
      const maxUsd = Math.max(0.01, ...models.map((m) => m.usd || 0));
      for (const m of models.slice(0, 10)) {
        const row = document.createElement('div');
        row.className = 'rank-row';
        const pctW = Math.max(4, Math.round((m.usd / maxUsd) * 100));
        row.innerHTML = `
          <div class="rank-top">
            <span class="rank-name">${escapeHtml(m.name)}</span>
            <span class="rank-cost">${fmtMoney(m.usd)}</span>
          </div>
          <div class="progress-track"><div class="progress-fill" style="width:${pctW}%;background:linear-gradient(90deg,var(--purple),var(--accent))"></div></div>
          <div class="rank-sub">
            <span>${fmtTokens(m.tokens)} · ${m.sessions} ${L('sessionsUnit')}</span>
            <span class="tag">${m.cache_hit_pct}% cache</span>
          </div>
        `;
        list.appendChild(row);
      }
      return;
    }

    const sessions = snap.sessions || [];
    if (!sessions.length) {
      list.innerHTML = `<div class="empty">${L('empty')}</div>`;
      return;
    }
    for (const s of sessions.slice(0, 12)) {
      const row = document.createElement('div');
      row.className = 'rank-row';
      const dt = new Date(s.last_ts).toLocaleDateString();
      row.innerHTML = `
        <div class="rank-top">
          <span class="rank-name">${escapeHtml(s.project)} <span style="opacity:.55;font-weight:400">· ${dt}</span></span>
          <span class="rank-cost">${fmtMoney(s.usd)}</span>
        </div>
        <div class="rank-sub">
          <span style="display:flex;gap:5px;align-items:center">
            <span class="tag agent">${escapeHtml(s.agent_name)}</span>
            <span class="tag model">${escapeHtml(s.model)}</span>
          </span>
          <span>${fmtTokens(s.tokens)} · ${s.cache_hit_pct}%</span>
        </div>
      `;
      list.appendChild(row);
    }
  }

  async function poll() {
    try {
      const params = new URLSearchParams({ days: String(state.days) });
      if (state.agent) params.set('agent', state.agent);
      if (state.project) params.set('project', state.project);
      const res = await fetch('/api/token-ledger/snapshot?' + params.toString());
      if (!res.ok) return;
      const snap = await res.json();
      if (snap.options) {
        state.usdCny = Number(snap.options.usd_cny || state.usdCny || 7.25);
        if (!state.currencyDirty && snap.options.currency) {
          state.currency = snap.options.currency;
        }
      }
      state.snapshot = snap;
      render();
    } catch (err) {
      console.warn('token-ledger poll failed:', err);
    }
  }

  // Bind segmented controls
  document.querySelectorAll('#daysSeg button').forEach((b) => {
    b.onclick = () => {
      document.querySelectorAll('#daysSeg button').forEach((x) => x.classList.remove('active'));
      b.classList.add('active');
      state.days = Number(b.dataset.days);
      poll();
    };
  });

  document.querySelectorAll('#curSeg button').forEach((b) => {
    b.onclick = async () => {
      const nextCur = b.dataset.cur;
      state.currency = nextCur;
      state.currencyDirty = true;
      if (state.snapshot && state.snapshot.options) {
        state.snapshot.options.currency = nextCur;
      }
      render();
      try {
        await fetch('/api/token-ledger/options', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ currency: nextCur }),
        });
      } catch (_) {}
      state.currencyDirty = false;
    };
  });

  document.querySelectorAll('#rightSeg button').forEach((b) => {
    b.onclick = () => {
      document.querySelectorAll('#rightSeg button').forEach((x) => x.classList.remove('active'));
      b.classList.add('active');
      state.rtab = b.dataset.rtab;
      if (state.snapshot) renderRightList(state.snapshot);
    };
  });

  window.addEventListener('resize', () => {
    if (state.snapshot) render();
  });

  // Host theme: the workbench posts { type: 'ihub:theme', theme } on load and on every switch.
  window.addEventListener('message', (e) => {
    if (e.source !== window.parent) return;
    const m = e.data;
    if (!m || m.type !== 'ihub:theme') return;
    if (m.theme !== 'light' && m.theme !== 'dark') return;
    state.hostTheme = m.theme;
    if (state.snapshot) render();
  });

  detectLang().then(() => {
    poll();
    setInterval(poll, 30000);
  });
})();
