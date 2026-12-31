/* Portfolio Manager web client — no framework, no build step. */
(() => {
  'use strict';

  const state = {
    data: null,
    view: 'overview',
    currency: null,
    filter: '',
    hideZeroHoldings: false,
    sortKey: null,
    sortDirection: 'asc',
    modal: null,
    selectedSymbol: null,
    loading: false,
    reloadRequested: false,
    searchTimer: null,
  };

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const viewRoot = $('#view-root');
  const modalRoot = $('#modal-root');

  const icons = {
    arrow: '<path d="M5 12h14m-5-5 5 5-5 5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    chevron: '<path d="m9 18 6-6-6-6" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    close: '<path d="m6 6 12 12M18 6 6 18" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
    search: '<circle cx="11" cy="11" r="7" stroke="currentColor" stroke-width="1.8"/><path d="m16 16 5 5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
    plus: '<path d="M12 5v14M5 12h14" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
    bell: '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9ZM10 21h4" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    wallet: '<rect x="3" y="6" width="18" height="13" rx="3" stroke="currentColor" stroke-width="1.8"/><path d="M3 10h18M16 15h2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
    trend: '<path d="m3 17 6-6 4 4 8-9" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/><path d="M15 6h6v6" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    cash: '<rect x="3" y="6" width="18" height="13" rx="3" stroke="currentColor" stroke-width="1.8"/><path d="M3 10h18M16 15h2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
    trash: '<path d="M4 7h16M9 7V4h6v3m-9 0 1 14h10l1-14M10 11v6m4-6v6" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    refresh: '<path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    box: '<path d="m4 7 8-4 8 4-8 4-8-4Zm0 0v10l8 4 8-4V7M12 11v10" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
  };

  function icon(name) {
    return `<svg viewBox="0 0 24 24" fill="none" aria-hidden="true">${icons[name] || icons.box}</svg>`;
  }

  const themeStorageKey = 'portfolio-manager-theme';
  function savedTheme() {
    try {
      const value = localStorage.getItem(themeStorageKey);
      return value === 'light' || value === 'dark' ? value : null;
    } catch (_) { return null; }
  }
  function applyTheme(theme, persist = false) {
    const dark = theme === 'dark';
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
    const nextTheme = dark ? 'light' : 'dark';
    const button = $('[data-action="toggle-theme"]');
    if (button) {
      button.setAttribute('aria-label', `Switch to ${nextTheme} mode`);
      button.title = `Switch to ${nextTheme} mode`;
    }
    const themeColor = $('meta[name="theme-color"]');
    if (themeColor) themeColor.content = dark ? '#0e1723' : '#f5f7fa';
    if (persist) {
      try { localStorage.setItem(themeStorageKey, dark ? 'dark' : 'light'); } catch (_) { /* keep the theme for this session */ }
    }
  }

  function esc(value) {
    return String(value ?? '').replace(/[&<>"']/g, (character) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    })[character]);
  }

  async function api(path, options = {}) {
    const config = { ...options, headers: { ...(options.headers || {}) } };
    if (config.body && typeof config.body !== 'string') {
      config.headers['Content-Type'] = 'application/json';
      config.body = JSON.stringify(config.body);
    }
    const response = await fetch(path, config);
    let payload = {};
    try { payload = await response.json(); } catch (_) { /* handled below */ }
    if (!response.ok) throw new Error(payload.error || `Request failed (${response.status})`);
    return payload;
  }

  function money(value, currency = '', compact = false) {
    if (value === null || value === undefined || value === '' || Number.isNaN(Number(value))) return '—';
    const number = Number(value);
    const options = {
      minimumFractionDigits: compact ? 0 : 2,
      maximumFractionDigits: compact ? 1 : 2,
    };
    if (compact) options.notation = 'compact';
    let output;
    if (/^[A-Za-z]{3}$/.test(currency)) {
      try {
        output = new Intl.NumberFormat('en-US', { ...options, style: 'currency', currency: currency.toUpperCase() }).format(number);
      } catch (_) { output = `${currency} ${number.toLocaleString('en-US', options)}`; }
    } else {
      output = `${currency ? `${currency} ` : ''}${number.toLocaleString('en-US', options)}`;
    }
    return esc(output);
  }

  function signedMoney(value, currency = '', compact = false) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return '—';
    const number = Number(value);
    return `${number > 0 ? '+' : ''}${money(number, currency, compact)}`;
  }

  function number(value, digits = 2) {
    if (value === null || value === undefined || value === '' || Number.isNaN(Number(value))) return '—';
    return Number(value).toLocaleString('en-US', { maximumFractionDigits: digits });
  }

  function quantity(value) { return number(value, 4); }
  function percent(value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return '—';
    const n = Number(value);
    return `${n > 0 ? '+' : ''}${n.toFixed(2)}%`;
  }
  function changeClass(value) {
    if (value === null || value === undefined || Number(value) === 0) return 'neutral';
    return Number(value) > 0 ? 'positive' : 'negative';
  }
  function dateLabel(value, includeTime = true) {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return esc(value);
    return date.toLocaleString('en-US', includeTime
      ? { month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' }
      : { month: 'short', day: 'numeric', year: 'numeric' });
  }
  function localInputValue(date = new Date()) {
    const offset = date.getTimezoneOffset() * 60000;
    return new Date(date.getTime() - offset).toISOString().slice(0, 16);
  }
  function greeting() {
    const hour = new Date().getHours();
    if (hour < 12) return 'Good morning, investor.';
    if (hour < 18) return 'Good afternoon, investor.';
    return 'Good evening, investor.';
  }
  function avatarClass(region = '') {
    const value = String(region || '').toLowerCase();
    if (value.includes('canada')) return 'canada';
    if (value.includes('europe')) return 'europe';
    if (value.includes('asia') || value.includes('india') || value.includes('pacific') || value.includes('vietnam') || value.includes('malaysia')) return 'asia';
    return '';
  }
  function avatar(symbol, region = '') {
    return `<span class="stock-avatar ${avatarClass(region)}">${esc(String(symbol).replace(/[^A-Za-z0-9]/g, '').slice(0, 3) || '—')}</span>`;
  }
  function holding(symbol) { return state.data?.holdings.find((item) => item.symbol === symbol); }
  function hasTransactionHistory(symbol) {
    return (state.data?.transactions || []).some((transaction) => transaction.symbol === symbol);
  }
  function currentCurrency() {
    const currencies = Object.keys(state.data?.totals || {}).sort();
    if (state.currency && currencies.includes(state.currency)) return state.currency;
    const byExposure = [...currencies].sort((a, b) =>
      (state.data?.totals?.[b]?.holdings_value || 0) - (state.data?.totals?.[a]?.holdings_value || 0)
    );
    return byExposure[0] || state.currency || 'USD';
  }
  function currencyButtons() {
    const currencies = Object.keys(state.data?.totals || {}).sort();
    const choices = currencies.length ? currencies : ['USD'];
    const active = currentCurrency();
    return `<div class="currency-switch">${choices.map((currency) => `<button class="currency-button ${currency === active ? 'active' : ''}" data-action="currency" data-currency="${esc(currency)}">${esc(currency)}</button>`).join('')}</div>`;
  }
  function emptyState(title, copy, action = 'add-stock', actionLabel = 'Add your first stock') {
    return `<div class="empty-state"><span class="empty-icon">${icon('box')}</span><h3>${esc(title)}</h3><p>${esc(copy)}</p><button class="button button-primary button-small" data-action="${action}">${icon('plus')}${esc(actionLabel)}</button></div>`;
  }

  function updateChrome() {
    const titles = { overview: 'Overview', holdings: 'Holdings', activity: 'Activity', alerts: 'Price alerts' };
    const subtitles = {
      overview: 'A clear view of what you own and how it’s moving.',
      holdings: 'Your positions, watchlist, and every number that matters.',
      activity: 'A transparent record of every buy, sell, and cash movement.',
      alerts: 'One-shot targets that keep an eye on your next move.',
    };
    $('#page-title').textContent = titles[state.view] || 'Overview';
    $('#heading').textContent = state.view === 'overview' ? greeting() : titles[state.view] + '.';
    $('#subheading').textContent = subtitles[state.view] || subtitles.overview;
    $$('.nav-item[data-view]').forEach((item) => item.classList.toggle('active', item.dataset.view === state.view));
    const data = state.data;
    if (data) {
      $('#holdings-count').textContent = data.holdings.filter((item) => item.has_position).length;
      $('#alerts-count').textContent = data.alerts.length;
      const quoted = data.tracked_count > 0 && data.quote_count >= data.tracked_count;
      $('#quote-status').textContent = data.tracked_count === 0 ? 'No stocks yet' : quoted ? 'Quotes synced' : `${data.quote_count}/${data.tracked_count} quotes`;
      const dot = $('#source-dot');
      dot.className = `status-dot ${quoted ? '' : data.tracked_count ? 'loading' : ''}`;
      $('#provider-label').textContent = data.provider || 'Market data';
      $('#footer-updated').textContent = data.generated_at ? `Updated ${new Date(data.generated_at * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}` : '—';
    }
  }

  function render() {
    updateChrome();
    if (!state.data) return;
    if (state.view === 'holdings') viewRoot.innerHTML = renderHoldings();
    else if (state.view === 'activity') viewRoot.innerHTML = renderActivity();
    else if (state.view === 'alerts') viewRoot.innerHTML = renderAlerts();
    else viewRoot.innerHTML = renderOverview();
  }

  function renderOverview() {
    const data = state.data;
    const currency = currentCurrency();
    const total = data.totals[currency] || { value: 0, day: 0, day_pct: null, cash: 0, holdings_value: 0 };
    const holdings = data.holdings.filter((item) => item.currency === currency && item.has_position && item.value !== null && item.value > 0)
      .sort((a, b) => b.value - a.value);
    const allocationTotal = holdings.reduce((sum, item) => sum + item.value, 0);
    const colors = ['#6558d9', '#36b591', '#f0b35b', '#e77b8c', '#5b9bd5', '#a58bd4', '#7cb7a4', '#d49a6a'];
    const allocationItems = holdings.slice(0, 5).map((item) => ({ ...item }));
    if (holdings.length > 5) {
      allocationItems.push({
        symbol: 'Other',
        value: holdings.slice(5).reduce((sum, item) => sum + item.value, 0),
      });
    }
    const maxAllocation = allocationItems.length ? Math.max(...allocationItems.map((item) => item.value), 1) : 1;
    const allocationChart = allocationItems.map((item, index) => {
      const share = allocationTotal ? item.value / allocationTotal * 100 : 0;
      const label = item.symbol === 'Other' ? 'Other holdings' : item.symbol;
      return `<div class="allocation-row">
        <div class="allocation-meta"><span class="allocation-symbol" title="${esc(label)}">${esc(label)}</span><span class="allocation-value">${money(item.value, currency, true)}</span><span class="allocation-percent">${share.toFixed(0)}%</span></div>
        <div class="allocation-track" aria-hidden="true"><span class="allocation-fill" style="width:${Math.max(2, item.value / maxAllocation * 100)}%;background:${colors[index % colors.length]}"></span></div>
      </div>`;
    }).join('');
    const regions = Object.values(holdings.reduce((groups, item) => {
      const region = item.region || 'Unknown';
      groups[region] = groups[region] || { name: region, value: 0 };
      groups[region].value += item.value;
      return groups;
    }, {})).sort((a, b) => b.value - a.value).slice(0, 12);
    const maxRegion = regions.length ? regions[0].value : 1;
    const recent = data.transactions.slice(0, 5);
    const alerts = data.alerts.slice(0, 3);

    return `
      <section class="hero-grid">
        <div class="portfolio-hero">
          <div class="hero-top"><span class="hero-label">Total portfolio value</span>${currencyButtons()}</div>
          <div class="hero-value">${money(total.value, currency)}</div>
          <div class="hero-bottom"><span class="hero-change ${changeClass(total.day)}">${icon('trend')}${signedMoney(total.day, currency)} · ${percent(total.day_pct)}</span><span class="hero-caption">today · ${esc(currency)}</span></div>
        </div>
        <div class="card stat-card"><span class="stat-icon mint">${icon('trend')}</span><span class="stat-label">Today’s change</span><strong class="stat-value ${changeClass(total.day)}">${signedMoney(total.day, currency)}</strong><span class="stat-foot ${changeClass(total.day)}">${percent(total.day_pct)} vs previous close</span></div>
        <div class="card stat-card"><span class="stat-icon">${icon('cash')}</span><span class="stat-label">Cash balance</span><strong class="stat-value">${money(total.cash, currency)}</strong><span class="stat-foot">Available in ${esc(currency)}</span></div>
        <div class="card stat-card"><span class="stat-icon amber">${icon('bell')}</span><span class="stat-label">Armed alerts</span><strong class="stat-value">${data.alerts.length}</strong><span class="stat-foot">One-shot price targets</span></div>
      </section>

      <section class="overview-main-grid">
        <div class="card allocation-card">
          <div class="card-header"><div><h2 class="card-title">Portfolio allocation</h2><p class="card-subtitle">Market value · ${esc(currency)} · ${money(allocationTotal, currency, true)} invested</p></div><button class="card-link" data-view="holdings">View holdings ${icon('arrow')}</button></div>
          ${holdings.length ? `<div class="allocation-content"><div class="allocation-chart">${allocationChart}</div></div>` : emptyState('Nothing allocated yet', 'Add a stock and record a buy to see your allocation take shape.')}
        </div>
        <div class="card">
          <div class="card-header"><div><h2 class="card-title">Value by region</h2><p class="card-subtitle">Click a region to see its exact holdings</p></div></div>
          ${regions.length ? `<div class="region-list">${regions.map((region, index) => `<button type="button" class="region-row" data-action="region" data-region="${esc(region.name)}" title="View holdings in ${esc(region.name)}"><span class="region-name" title="${esc(region.name)}">${esc(region.name)}</span><span class="region-track"><span class="region-fill" style="width:${Math.max(3, region.value / maxRegion * 100)}%;background:${colors[index % colors.length]}"></span></span><span class="region-value">${money(region.value, currency, true)}</span></button>`).join('')}</div>` : '<div class="empty-state"><p>Region insights appear with your first holding.</p></div>'}
        </div>
      </section>

      <section class="section-grid">
        <div class="card table-card">
          <div class="card-header"><div><h2 class="card-title">Recent activity</h2><p class="card-subtitle">Your latest transactions</p></div><button class="card-link" data-view="activity">View all ${icon('arrow')}</button></div>
          ${recent.length ? `<div class="table-scroll"><table><thead><tr><th>Date</th><th>Security</th><th>Side</th><th>Quantity</th><th>Total</th></tr></thead><tbody>${recent.map(transactionRow).join('')}</tbody></table></div>` : emptyState('No activity yet', 'Your recorded trades will appear here.', 'trade', 'Record a trade')}
        </div>
        <div class="card">
          <div class="card-header"><div><h2 class="card-title">Price alerts</h2><p class="card-subtitle">Targets you’re watching</p></div><button class="card-link" data-view="alerts">Manage ${icon('arrow')}</button></div>
          ${alerts.length ? `<div class="alert-list">${alerts.map(alertItem).join('')}</div>` : `<div class="empty-state"><span class="empty-icon">${icon('bell')}</span><h3>No alerts armed</h3><p>Set a target from any holding and we’ll keep watch.</p><button class="button button-secondary button-small" data-view="holdings">Choose a holding</button></div>`}
        </div>
      </section>`;
  }

  function transactionRow(transaction) {
    return `<tr class="clickable" data-action="detail" data-symbol="${esc(transaction.symbol)}"><td class="numeric">${dateLabel(transaction.executed_at, false)}</td><td><div class="holding-cell">${avatar(transaction.symbol)}<div class="stock-identity"><span class="stock-symbol">${esc(transaction.symbol)}</span></div></div></td><td><span class="pill ${esc(transaction.side)}">${esc(transaction.side)}</span></td><td class="numeric">${quantity(transaction.quantity)}</td><td class="numeric value-cell">${money(transaction.total, transaction.currency)}</td></tr>`;
  }

  const holdingSortLabels = {
    symbol: 'Security',
    price: 'Price',
    change_pct: 'Day change',
    quantity: 'Quantity',
    avg_cost: 'Avg. cost',
    value: 'Market value',
    unrealized: 'Unrealized P/L',
  };

  function holdingSortHeader(key) {
    const label = holdingSortLabels[key];
    const active = state.sortKey === key;
    const direction = active ? state.sortDirection : null;
    const ariaSort = direction === 'asc' ? 'ascending' : direction === 'desc' ? 'descending' : 'none';
    const nextDirection = active && direction === 'asc' ? 'descending' : 'ascending';
    const indicator = direction === 'asc' ? '↑' : direction === 'desc' ? '↓' : '↕';
    const buttonLabel = active
      ? `${label}, sorted ${direction === 'asc' ? 'ascending' : 'descending'}. Sort ${nextDirection}`
      : `Sort by ${label} ascending`;
    return `<th scope="col" class="sortable" aria-sort="${ariaSort}"><button type="button" class="sort-button ${active ? 'active' : ''}" data-action="sort-holdings" data-sort-key="${key}" aria-label="${esc(buttonLabel)}" title="${esc(buttonLabel)}">${label}<span class="sort-indicator" aria-hidden="true">${indicator}</span></button></th>`;
  }

  function filteredHoldings() {
    const query = state.filter.trim().toLowerCase();
    // Current quantity determines visibility, not transaction history. This
    // also hides closed positions that still have earlier buys and sells.
    const rows = (state.data?.holdings || []).filter((item) =>
      (!state.hideZeroHoldings || item.has_position) &&
      (!query || item.symbol.toLowerCase().includes(query) || item.name.toLowerCase().includes(query))
    );
    if (!state.sortKey) return rows;

    const direction = state.sortDirection === 'asc' ? 1 : -1;
    const missing = (value) => value === null || value === undefined || value === '' || (typeof value === 'number' && Number.isNaN(value));
    return rows.sort((a, b) => {
      const aValue = a[state.sortKey];
      const bValue = b[state.sortKey];
      if (missing(aValue) || missing(bValue)) {
        if (missing(aValue) && missing(bValue)) return a.symbol.localeCompare(b.symbol);
        return missing(aValue) ? 1 : -1;
      }
      const comparison = state.sortKey === 'symbol'
        ? String(aValue).localeCompare(String(bValue), undefined, { sensitivity: 'base', numeric: true })
        : Number(aValue) - Number(bValue);
      return comparison === 0 ? a.symbol.localeCompare(b.symbol) : comparison * direction;
    });
  }

  function holdingRow(item) {
    const currency = item.currency || '';
    return `<tr class="clickable" data-action="detail" data-symbol="${esc(item.symbol)}">
      <td><div class="holding-cell">${avatar(item.symbol, item.region)}<div class="stock-identity"><span class="stock-symbol">${esc(item.symbol)} ${!item.has_position ? `<span class="pill">${hasTransactionHistory(item.symbol) ? 'closed' : 'watchlist'}</span>` : ''}</span><span class="stock-name" title="${esc(item.name)}">${esc(item.name)}</span></div></div></td>
      <td class="numeric">${item.price === null ? '—' : money(item.price, currency)}</td>
      <td class="numeric ${changeClass(item.change_pct)}">${percent(item.change_pct)}</td>
      <td class="numeric">${quantity(item.quantity)}</td>
      <td class="numeric">${item.avg_cost ? money(item.avg_cost, currency) : '—'}</td>
      <td class="numeric value-cell">${money(item.value, currency)}</td>
      <td class="numeric ${changeClass(item.unrealized)}">${item.unrealized === null ? '—' : signedMoney(item.unrealized, currency)}</td>
      <td><div class="row-actions"><button class="button button-secondary button-small" data-action="trade" data-side="buy" data-symbol="${esc(item.symbol)}">Buy</button><button class="button button-secondary button-small" data-action="trade" data-side="sell" data-symbol="${esc(item.symbol)}" ${!item.has_position ? 'disabled' : ''}>Sell</button></div></td>
    </tr>`;
  }

  function holdingsRows() {
    const rows = filteredHoldings();
    if (!rows.length) {
      const copy = state.hideZeroHoldings
        ? 'No open positions match. Zero-quantity symbols, including closed positions, are hidden.'
        : 'Try another ticker or company name.';
      return `<tr><td colspan="8">${emptyState('No matching holdings', copy, 'add-stock', 'Add a stock')}</td></tr>`;
    }
    return rows.map(holdingRow).join('');
  }

  function updateHoldingsResults() {
    const body = $('#holdings-body');
    if (body) body.innerHTML = holdingsRows();
    const count = $('#holdings-result-count');
    if (count) count.textContent = `${filteredHoldings().length} of ${state.data.holdings.length} securities`;
  }

  function renderHoldings() {
    const data = state.data;
    const held = data.holdings.filter((item) => item.has_position).length;
    const closed = data.holdings.filter((item) => !item.has_position && hasTransactionHistory(item.symbol)).length;
    const watchlist = data.holdings.length - held - closed;
    return `<div class="card table-card">
      <div class="card-header"><div><h2 class="card-title">Your portfolio</h2><p class="card-subtitle">${held} open position${held === 1 ? '' : 's'} · ${closed} closed · ${watchlist} watchlist entr${watchlist === 1 ? 'y' : 'ies'}</p></div><div class="table-toolbar"><div class="search-input-wrap">${icon('search')}<input class="input search-input" id="holding-filter" type="search" placeholder="Filter symbol or company…" value="${esc(state.filter)}" aria-label="Filter holdings"></div><label class="holdings-filter-toggle" title="Hide zero-quantity symbols, including closed positions with transaction history"><input type="checkbox" id="hide-zero-holdings" ${state.hideZeroHoldings ? 'checked' : ''}><span>Hide zero holdings</span></label></div></div>
      <div class="table-scroll"><table><thead><tr>${Object.keys(holdingSortLabels).map(holdingSortHeader).join('')}<th scope="col" aria-label="Actions"></th></tr></thead><tbody id="holdings-body">${holdingsRows()}</tbody></table></div><div class="table-footer"><span id="holdings-result-count">${filteredHoldings().length} of ${data.holdings.length} securities</span><span>Click a column to sort · select a row for details</span></div>
    </div>`;
  }

  function renderActivity() {
    const transactions = state.data.transactions;
    const buys = transactions.filter((item) => item.side === 'buy').length;
    const sells = transactions.filter((item) => item.side === 'sell').length;
    const cash = Object.entries(state.data.cash).sort(([a], [b]) => a.localeCompare(b));
    return `<section class="activity-summary"><div class="card mini-stat"><span>Trades recorded</span><strong>${transactions.length}</strong></div><div class="card mini-stat"><span>Buy orders</span><strong class="positive">${buys}</strong></div><div class="card mini-stat"><span>Sell orders</span><strong class="negative">${sells}</strong></div></section>
      <div class="activity-side"><div class="card table-card"><div class="card-header"><div><h2 class="card-title">Transaction history</h2><p class="card-subtitle">Newest first · fees included in totals</p></div><button class="button button-secondary button-small" data-action="trade">${icon('plus')} Record trade</button></div>${transactions.length ? `<div class="table-scroll"><table><thead><tr><th>Date & time</th><th>Security</th><th>Side</th><th>Quantity</th><th>Price</th><th>Total</th><th>Note</th></tr></thead><tbody>${transactions.map((transaction) => `<tr class="clickable" data-action="detail" data-symbol="${esc(transaction.symbol)}"><td class="numeric">${dateLabel(transaction.executed_at)}</td><td><span class="stock-symbol">${esc(transaction.symbol)}</span></td><td><span class="pill ${esc(transaction.side)}">${esc(transaction.side)}</span></td><td class="numeric">${quantity(transaction.quantity)}</td><td class="numeric">${money(transaction.price, transaction.currency)}</td><td class="numeric value-cell">${money(transaction.total, transaction.currency)}</td><td class="note-cell" title="${esc(transaction.note)}">${esc(transaction.note || '—')}</td></tr>`).join('')}</tbody></table></div>` : emptyState('No transactions yet', 'Record your first buy or sell to start your history.', 'trade', 'Record a trade')}</div>
      <div class="card"><div class="card-header"><div><h2 class="card-title">Cash balances</h2><p class="card-subtitle">Kept separate by currency</p></div><button class="card-link" data-action="cash">Manage ${icon('arrow')}</button></div>${cash.length ? `<div class="alert-list">${cash.map(([currency, amount]) => `<div class="alert-item"><span class="stat-icon mint">${icon('cash')}</span><div class="alert-item-copy"><strong>${esc(currency)}</strong><span>Available cash</span></div><strong class="numeric ${changeClass(amount)}">${money(amount, currency)}</strong></div>`).join('')}</div>` : '<div class="empty-state"><p>No cash recorded yet.</p><button class="button button-secondary button-small" data-action="cash">Add cash</button></div>'}</div></div>`;
  }

  function alertDescription(alert) {
    const target = alert.kind === 'percent' ? `${number(alert.price)}%` : money(alert.price, holding(alert.symbol)?.currency || '');
    const labels = { above: 'above', below: 'below', up: 'up by at least', down: 'down by at least' };
    return `${labels[alert.direction] || esc(alert.direction)} ${target}`;
  }

  function alertItem(alert) {
    const item = holding(alert.symbol);
    return `<div class="alert-item">${avatar(alert.symbol, item?.region)}<div class="alert-item-copy"><strong>${esc(alert.symbol)} <span class="muted">· ${esc(alert.kind === 'percent' ? 'daily change' : 'price level')}</span></strong><span>${alertDescription(alert)}</span></div><span class="pill alert-pill">armed</span><button class="icon-button" data-action="clear-alert" data-symbol="${esc(alert.symbol)}" title="Clear alert" aria-label="Clear ${esc(alert.symbol)} alert">${icon('close')}</button></div>`;
  }

  function renderAlerts() {
    const alerts = state.data.alerts;
    return `<div class="card"><div class="alert-hero"><div><h2>Your watchful eye</h2><p>Alerts fire once when a fresh quote reaches your target, then disarm automatically.</p></div><button class="button button-primary" data-action="alert">${icon('plus')} New alert</button></div>${alerts.length ? `<div class="alert-list">${alerts.map(alertItem).join('')}</div>` : emptyState('No price alerts armed', 'Choose a holding and set a price level or daily-change target.', 'alert', 'Create an alert')}</div>
      <div class="card mt-20"><div class="card-header"><div><h2 class="card-title">How alerts work</h2><p class="card-subtitle">Simple, one-shot notifications — no notification overload.</p></div></div><div class="alert-list"><div class="alert-item"><span class="stat-icon amber">${icon('bell')}</span><div class="alert-item-copy"><strong>Price level</strong><span>Notify me when a security moves above or below a target price.</span></div></div><div class="alert-item"><span class="stat-icon">${icon('trend')}</span><div class="alert-item-copy"><strong>Daily change</strong><span>Notify me when the day moves up or down by at least a chosen percentage.</span></div></div></div></div>`;
  }

  function modalShell(title, subtitle, body, footer = '', large = false) {
    return `<div class="modal-backdrop"><section class="modal ${large ? 'modal-large' : ''}" role="dialog" aria-modal="true" aria-label="${esc(title)}"><div class="modal-header"><div><h2>${esc(title)}</h2>${subtitle ? `<p>${subtitle}</p>` : ''}</div><button class="modal-close" data-action="close-modal" aria-label="Close dialog">${icon('close')}</button></div>${body}${footer ? `<div class="modal-footer">${footer}</div>` : ''}</section></div>`;
  }

  function openModal(html, type) {
    state.modal = type;
    modalRoot.innerHTML = html;
    document.body.classList.add('modal-open');
    setTimeout(() => $('input:not([type="hidden"]), select, button', modalRoot)?.focus(), 30);
  }

  function closeModal() {
    state.modal = null;
    state.selectedSymbol = null;
    modalRoot.innerHTML = '';
    document.body.classList.remove('modal-open');
  }

  function openRegion(regionName) {
    const currency = currentCurrency();
    const rows = (state.data?.holdings || []).filter((item) =>
      item.currency === currency &&
      item.has_position &&
      item.value !== null &&
      (item.region || 'Unknown') === regionName
    ).sort((a, b) => b.value - a.value);
    if (!rows.length) {
      toast('error', 'Region not found', `No priced ${currency} holdings are in ${regionName}.`);
      return;
    }
    const total = rows.reduce((sum, item) => sum + item.value, 0);
    const body = `<div class="modal-body region-modal-body">
      <div class="region-modal-summary"><div><span>Region market value</span><strong>${money(total, currency)}</strong></div><span class="pill">${rows.length} holding${rows.length === 1 ? '' : 's'} · ${esc(currency)}</span></div>
      <p class="region-modal-hint">The exact positions behind this region bar. Select one to open its book and history.</p>
      <div class="region-modal-list">${rows.map((item) => `<button type="button" class="region-holding-row" data-action="detail" data-symbol="${esc(item.symbol)}">
        <span class="region-holding-main">${avatar(item.symbol, item.region)}<span class="stock-identity"><span class="stock-symbol">${esc(item.symbol)}</span><span class="stock-name">${esc(item.name)}</span></span></span>
        <span class="region-holding-qty"><small>Quantity</small><strong>${quantity(item.quantity)}</strong></span>
        <span class="region-holding-value"><small>Market value</small><strong>${money(item.value, currency)}</strong></span>
        <span class="region-holding-change ${changeClass(item.change_pct)}">${percent(item.change_pct)}</span>
        ${icon('chevron')}
      </button>`).join('')}</div>
    </div>`;
    const footer = '<button class="button button-secondary" data-action="close-modal">Back to portfolio</button>';
    openModal(modalShell(`${regionName} holdings`, `Exact holdings in the ${esc(currency)} region bar`, body, footer, true), 'region');
  }

  function openDetail(symbol) {
    const item = holding(symbol);
    if (!item) { toast('error', 'Holding not found', `Could not find ${symbol}.`); return; }
    state.selectedSymbol = symbol;
    const transactions = state.data.transactions.filter((transaction) => transaction.symbol === symbol);
    const currency = item.currency || '';
    const alert = item.alert;
    const body = `<div class="detail-tabs"><button class="detail-tab active">Position & quote</button><button class="detail-tab" data-action="detail-history">Transaction history (${transactions.length})</button></div><div class="modal-body">
      <section class="detail-section"><div class="detail-stats"><div class="detail-stat"><span>Quantity</span><strong>${quantity(item.quantity)}</strong></div><div class="detail-stat"><span>Average cost</span><strong>${item.avg_cost ? money(item.avg_cost, currency) : '—'}</strong></div><div class="detail-stat"><span>Cost basis</span><strong>${money(item.cost_basis, currency)}</strong></div><div class="detail-stat"><span>Market value</span><strong>${money(item.value, currency)}</strong></div><div class="detail-stat"><span>Unrealized P/L</span><strong class="${changeClass(item.unrealized)}">${item.unrealized === null ? '—' : signedMoney(item.unrealized, currency)}</strong></div><div class="detail-stat"><span>Day change</span><strong class="${changeClass(item.day_change)}">${item.day_change === null ? '—' : signedMoney(item.day_change, currency)}</strong></div></div></section>
      <section class="detail-section"><h3 class="detail-section-title">Quote details <span class="pill">${esc(item.exchange || 'market')}</span></h3><div class="detail-stats"><div class="detail-stat"><span>Previous close</span><strong>${item.previous_close === null ? '—' : money(item.previous_close, currency)}</strong></div><div class="detail-stat"><span>Day range</span><strong>${item.day_low === null || item.day_high === null ? '—' : `${money(item.day_low, currency)} – ${money(item.day_high, currency)}`}</strong></div><div class="detail-stat"><span>Volume</span><strong>${item.volume === null ? '—' : number(item.volume, 0)}</strong></div><div class="detail-stat"><span>Market cap</span><strong>${item.market_cap === null ? '—' : money(item.market_cap, currency, true)}</strong></div><div class="detail-stat"><span>Region</span><strong>${esc(item.region || 'Unknown')}</strong></div><div class="detail-stat"><span>Quote status</span><strong class="${item.quote_error ? 'negative' : 'positive'}">${item.quote_error ? 'Needs refresh' : item.price === null ? 'Loading' : 'Synced'}</strong></div></div></section>
      <section class="detail-section"><h3 class="detail-section-title">Price alert</h3>${alert ? `<div class="detail-alert"><div class="detail-alert-copy"><strong>${esc(alert.direction)} · ${alert.kind === 'percent' ? `${number(alert.price)}% daily move` : money(alert.price, currency)}</strong><span>One-shot alert · fires on the next matching quote</span></div><button class="button button-secondary button-small" data-action="clear-alert" data-symbol="${esc(symbol)}">Clear</button></div>` : `<div class="detail-alert"><div class="detail-alert-copy"><strong>No alert armed</strong><span>Get notified when ${esc(symbol)} reaches your target.</span></div><button class="button button-secondary button-small" data-action="alert" data-symbol="${esc(symbol)}">Set alert</button></div>`}</section>
      <section class="detail-section"><h3 class="detail-section-title">Transaction history <span class="muted">${transactions.length} record${transactions.length === 1 ? '' : 's'}</span></h3>${transactions.length ? `<div class="detail-history">${transactions.map((transaction) => `<div class="history-row"><span class="history-date">${dateLabel(transaction.executed_at, false)}</span><span class="pill ${esc(transaction.side)}">${esc(transaction.side)}</span><span class="history-detail">${quantity(transaction.quantity)} @ ${money(transaction.price, transaction.currency)}${transaction.note ? ` · ${esc(transaction.note)}` : ''}</span><span class="history-total">${money(transaction.total, transaction.currency)}</span></div>`).join('')}</div>` : '<p class="muted">No transactions recorded for this security.</p>'}</section>
    </div>`;
    const footer = `<div class="detail-actions"><button class="button button-secondary" data-action="remove-stock" data-symbol="${esc(symbol)}">${icon('trash')} Remove</button><span style="flex:1"></span><button class="button button-secondary" data-action="trade" data-side="sell" data-symbol="${esc(symbol)}" ${!item.has_position ? 'disabled' : ''}>Sell</button><button class="button button-primary" data-action="trade" data-side="buy" data-symbol="${esc(symbol)}">${icon('plus')} Buy</button></div>`;
    openModal(modalShell(`${item.name}`, `<span class="stock-symbol">${esc(item.symbol)}</span> · ${esc(item.exchange || 'Unknown exchange')} · ${esc(currency || 'Unknown currency')}`, body, footer, true), 'detail');
    // Build a quote-focused header rather than squeezing the price into the title.
    const header = $('.modal-header', modalRoot);
    if (header) header.innerHTML = `<div class="detail-title">${avatar(item.symbol, item.region)}<div><h2>${esc(item.name)}</h2><p>${esc(item.symbol)} · ${esc(item.exchange || 'Unknown exchange')} · ${esc(currency || 'Unknown currency')}</p></div></div><div class="detail-price"><strong>${item.price === null ? '—' : money(item.price, currency)}</strong><span class="${changeClass(item.change_pct)}">${percent(item.change_pct)} today</span></div><button class="modal-close" data-action="close-modal" aria-label="Close dialog">${icon('close')}</button>`;
    $('.modal', modalRoot)?.classList.add('detail-modal');
  }

  function symbolOptions(selected) {
    const holdings = state.data?.holdings || [];
    return holdings.map((item) => `<option value="${esc(item.symbol)}" ${item.symbol === selected ? 'selected' : ''}>${esc(item.symbol)} — ${esc(item.name)}</option>`).join('');
  }

  function openTrade(symbol = '', side = 'buy') {
    const holdings = state.data?.holdings || [];
    const selected = symbol || holdings.find((item) => item.has_position)?.symbol || holdings[0]?.symbol || '';
    const item = holding(selected);
    if (!holdings.length) {
      openModal(modalShell('Record a trade', 'Add a stock to your workspace first.', emptyState('Your watchlist is empty', 'Search for a company or ticker to get started.', 'add-stock', 'Add a stock')), 'trade');
      return;
    }
    const body = `<form id="trade-form" class="form-grid"><div class="trade-preview full"><strong>${esc(selected || 'Select a security')}</strong><span>${item?.price === null || item?.price === undefined ? 'Quote loading' : `${money(item.price, item.currency)} · ${esc(item.currency)}`}</span></div>
      <div class="form-field full"><label for="trade-symbol">Security</label><select class="select" id="trade-symbol" name="symbol" required>${symbolOptions(selected)}</select></div>
      <div class="form-field"><label for="trade-side">Side</label><select class="select" id="trade-side" name="side"><option value="buy" ${side === 'buy' ? 'selected' : ''}>Buy</option><option value="sell" ${side === 'sell' ? 'selected' : ''}>Sell</option></select></div>
      <div class="form-field"><label for="trade-quantity">Quantity</label><input class="input" id="trade-quantity" name="quantity" type="number" min="0" step="any" placeholder="e.g. 10" required></div>
      <div class="form-field"><label for="trade-price">Price per share</label><input class="input" id="trade-price" name="price" type="number" min="0" step="any" value="${item?.price ?? ''}" placeholder="0.00" required></div>
      <div class="form-field"><label for="trade-currency">Currency</label><input class="input" id="trade-currency" name="currency" maxlength="8" value="${esc(item?.currency || '')}" placeholder="USD" required></div>
      <div class="form-field"><label for="trade-fee">Commission / fee <span class="optional">(optional)</span></label><input class="input" id="trade-fee" name="fee" type="number" min="0" step="any" value="0"></div>
      <div class="form-field"><label for="trade-when">Date & time</label><input class="input" id="trade-when" name="executed_at" type="datetime-local" value="${localInputValue()}" required></div>
      <div class="form-field full"><label for="trade-note">Note <span class="optional">(optional)</span></label><textarea class="textarea" id="trade-note" name="note" maxlength="256" placeholder="Why did you make this trade?"></textarea></div>
      <div class="form-error" role="alert"></div></form>`;
    const footer = `<button class="button button-secondary" data-action="close-modal">Cancel</button><button class="button button-primary" type="submit" form="trade-form">Record ${esc(side)}</button>`;
    openModal(modalShell(`Record ${side}`, 'Trades update your position, cost basis, and cash balance.', body, footer), 'trade');
  }

  function openCash() {
    const currencies = [...new Set([...Object.keys(state.data?.totals || {}), ...Object.keys(state.data?.cash || {})])].sort();
    const selected = currencies[0] || 'USD';
    const body = `<form id="cash-form" class="form-grid"><div class="form-field full"><label for="cash-currency">Currency</label><input class="input" id="cash-currency" name="currency" maxlength="8" value="${esc(selected)}" placeholder="USD" required></div><div class="form-field full"><label for="cash-amount">Amount</label><input class="input" id="cash-amount" name="amount" type="number" step="any" placeholder="e.g. 1000" required><p class="form-help">Use a positive amount to deposit, or a negative amount to withdraw.</p></div><div class="form-error full" role="alert"></div></form>`;
    openModal(modalShell('Cash & deposits', 'Cash stays separate for each currency and never counts toward day change.', body, '<button class="button button-secondary" data-action="close-modal">Cancel</button><button class="button button-primary" type="submit" form="cash-form">Save cash movement</button>'), 'cash');
  }

  function directionOptions(kind, selected = '') {
    const options = kind === 'percent' ? [['up', 'Is up by at least'], ['down', 'Is down by at least']] : [['above', 'Goes above the target'], ['below', 'Goes below the target']];
    return options.map(([value, label]) => `<option value="${value}" ${value === selected ? 'selected' : ''}>${label}</option>`).join('');
  }

  function openAlert(symbol = '') {
    const holdings = state.data?.holdings || [];
    const selected = symbol || holdings.find((item) => item.has_position)?.symbol || holdings[0]?.symbol || '';
    if (!holdings.length) { toast('error', 'Add a stock first', 'Price alerts need a security to watch.'); return; }
    const item = holding(selected);
    const existing = item?.alert;
    const kind = existing?.kind || 'price';
    const direction = existing?.direction || (kind === 'percent' ? 'up' : 'above');
    const target = existing?.price ?? item?.price ?? '';
    const body = `<form id="alert-form" class="form-grid"><div class="form-field full"><label for="alert-symbol">Security</label><select class="select" id="alert-symbol" name="symbol">${symbolOptions(selected)}</select></div><div class="form-field"><label for="alert-kind">Alert type</label><select class="select" id="alert-kind" name="kind"><option value="price" ${kind === 'price' ? 'selected' : ''}>Price level</option><option value="percent" ${kind === 'percent' ? 'selected' : ''}>Daily change %</option></select></div><div class="form-field"><label for="alert-direction">Notify me when the price</label><select class="select" id="alert-direction" name="direction">${directionOptions(kind, direction)}</select></div><div class="form-field full"><label for="alert-target" id="alert-target-label">Target price</label><input class="input" id="alert-target" name="target" type="number" min="0" step="any" value="${target}" placeholder="e.g. 25.00" required><p class="form-help" id="alert-target-help">The alert fires once when a fresh quote reaches this target.</p></div><div class="form-error full" role="alert"></div></form>`;
    openModal(modalShell(`Price alert · ${selected}`, 'One alert per security. Setting a new one replaces the old.', body, '<button class="button button-secondary" data-action="close-modal">Cancel</button><button class="button button-primary" type="submit" form="alert-form">Arm alert</button>'), 'alert');
  }

  function openAddStock() {
    const body = `<form id="add-stock-form"><div class="form-field"><label for="stock-search">Ticker or company name</label><div class="search-input-wrap">${icon('search')}<input class="input search-input" id="stock-search" name="query" type="search" placeholder="Try AAPL, Microsoft, or SHOP…" autocomplete="off" required></div></div><div class="quick-symbols"><button type="button" class="quick-symbol" data-action="quick-search" data-query="AAPL">AAPL</button><button type="button" class="quick-symbol" data-action="quick-search" data-query="MSFT">MSFT</button><button type="button" class="quick-symbol" data-action="quick-search" data-query="SHOP">SHOP</button><button type="button" class="quick-symbol" data-action="quick-search" data-query="IVV">IVV</button></div><div class="search-results" id="search-results"><p class="search-hint">Search the market to find a security to add.</p></div><div class="form-error" role="alert"></div></form>`;
    openModal(modalShell('Add a stock', 'Search by ticker or company. You can record a buy after adding it.', body, '<button class="button button-secondary" data-action="close-modal">Done</button>'), 'add-stock');
  }

  async function searchStocks(query) {
    const results = $('#search-results');
    if (!results) return;
    const requestedQuery = query;
    if (!query.trim()) { results.innerHTML = '<p class="search-hint">Search the market to find a security to add.</p>'; return; }
    results.innerHTML = '<p class="search-hint"><span class="spinner"></span> Searching…</p>';
    try {
      const payload = await api(`/api/search?q=${encodeURIComponent(query)}`);
      if (!$('#search-results') || $('#stock-search')?.value !== requestedQuery) return;
      if (!payload.results.length) { results.innerHTML = '<p class="search-hint">No results found. Try a ticker symbol.</p>'; return; }
      results.innerHTML = payload.results.map((result) => `<button type="button" class="search-result" data-action="add-stock-result" data-symbol="${esc(result.symbol)}">${avatar(result.symbol)}<span class="search-result-copy"><strong>${esc(result.symbol)}</strong><span>${esc(result.name || 'Unnamed security')}</span></span><span class="pill">${esc(result.exchange || 'Add')}</span></button>`).join('');
    } catch (error) { results.innerHTML = `<p class="search-hint negative">${esc(error.message)}</p>`; }
  }

  function addStock(symbol) {
    const button = $(`[data-action="add-stock-result"][data-symbol="${CSS.escape(symbol)}"]`);
    if (button) button.disabled = true;
    api('/api/stocks', { method: 'POST', body: { symbol } })
      .then(() => { closeModal(); toast('success', 'Stock added', `${symbol} is now in your workspace. Quotes are loading.`); return load(); })
      .catch((error) => { if (button) button.disabled = false; formError($('#add-stock-form'), error.message); });
  }

  function formError(form, message) {
    if (!form) return;
    const error = $('.form-error', form);
    if (error) { error.textContent = message; error.classList.add('visible'); }
  }

  function toast(type, title, message) {
    const region = $('#toast-region');
    const element = document.createElement('div');
    element.className = `toast ${type === 'error' ? 'error' : ''}`;
    element.innerHTML = `<div><strong>${esc(title)}</strong><span>${esc(message)}</span></div><button class="toast-close" data-action="dismiss-toast" aria-label="Dismiss">×</button>`;
    region.appendChild(element);
    setTimeout(() => element.remove(), 6000);
  }

  async function load(showError = false) {
    if (state.loading) {
      state.reloadRequested = true;
      return;
    }
    state.loading = true;
    $('.refresh-button')?.classList.add('loading');
    try {
      const data = await api('/api/portfolio');
      state.data = data;
      if (!state.currency || !data.totals[state.currency]) {
        state.currency = Object.keys(data.totals).sort((a, b) =>
          (data.totals[b].holdings_value || 0) - (data.totals[a].holdings_value || 0)
        )[0] || 'USD';
      }
      render();
    } catch (error) {
      if (showError || !state.data) {
        viewRoot.innerHTML = `<div class="card">${emptyState('We couldn’t open your portfolio', error.message, 'retry-load', 'Try again')}</div>`;
      }
    } finally {
      state.loading = false;
      $('.refresh-button')?.classList.remove('loading');
      if (state.reloadRequested) {
        state.reloadRequested = false;
        void load();
      }
    }
  }

  async function refreshQuotes() {
    const button = $('.refresh-button');
    button?.classList.add('loading');
    try {
      await api('/api/refresh', { method: 'POST', body: {} });
      toast('success', 'Refresh started', 'Fetching the latest quotes in the background.');
      setTimeout(() => load(), 1200);
    } catch (error) { toast('error', 'Refresh failed', error.message); }
    finally { setTimeout(() => button?.classList.remove('loading'), 1200); }
  }

  async function pollNotifications() {
    try {
      const payload = await api('/api/notifications');
      payload.notifications.forEach((notification) => toast('success', notification.title || 'Notification', notification.message));
    } catch (_) { /* polling should stay quiet */ }
  }

  function setView(view) {
    if (!['overview', 'holdings', 'activity', 'alerts'].includes(view)) view = 'overview';
    state.view = view;
    state.filter = '';
    document.body.classList.remove('sidebar-open');
    history.replaceState(null, '', `#${view}`);
    render();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  async function handleAction(action, element) {
    const symbol = element.dataset.symbol || '';
    if (action === 'toggle-sidebar') document.body.classList.toggle('sidebar-open');
    else if (action === 'toggle-theme') applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark', true);
    else if (action === 'close-modal') closeModal();
    else if (action === 'dismiss-toast') element.closest('.toast')?.remove();
    else if (action === 'refresh') await refreshQuotes();
    else if (action === 'retry-load') await load(true);
    else if (action === 'add-stock') openAddStock();
    else if (action === 'trade') openTrade(symbol, element.dataset.side || 'buy');
    else if (action === 'cash') openCash();
    else if (action === 'alert') openAlert(symbol);
    else if (action === 'region') openRegion(element.dataset.region || '');
    else if (action === 'sort-holdings') {
      const key = element.dataset.sortKey || '';
      if (!Object.prototype.hasOwnProperty.call(holdingSortLabels, key)) return;
      state.sortDirection = state.sortKey === key && state.sortDirection === 'asc' ? 'desc' : 'asc';
      state.sortKey = key;
      render();
    }
    else if (action === 'detail') openDetail(symbol);
    else if (action === 'detail-history') {
      const sections = $$('.detail-section', modalRoot);
      sections[sections.length - 1]?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
    else if (action === 'currency') { state.currency = element.dataset.currency; render(); }
    else if (action === 'add-stock-result') addStock(symbol);
    else if (action === 'quick-search') { const input = $('#stock-search'); if (input) { input.value = element.dataset.query; searchStocks(input.value); } }
    else if (action === 'clear-alert') {
      try { await api(`/api/alerts/${encodeURIComponent(symbol)}`, { method: 'DELETE' }); toast('success', 'Alert cleared', `${symbol} is no longer being watched.`); closeModal(); await load(); }
      catch (error) { toast('error', 'Could not clear alert', error.message); }
    } else if (action === 'remove-stock') {
      if (!window.confirm(`Remove ${symbol}? This is only possible when it has no position or transaction history.`)) return;
      try { await api(`/api/stocks/${encodeURIComponent(symbol)}`, { method: 'DELETE' }); toast('success', 'Stock removed', `${symbol} was removed from your workspace.`); closeModal(); await load(); }
      catch (error) { toast('error', 'Could not remove stock', error.message); }
    }
  }

  document.addEventListener('click', (event) => {
    if (event.target.classList?.contains('modal-backdrop')) { closeModal(); return; }
    const viewElement = event.target.closest('[data-view]');
    if (viewElement) { event.preventDefault(); setView(viewElement.dataset.view); return; }
    const actionElement = event.target.closest('[data-action]');
    if (actionElement) { event.preventDefault(); handleAction(actionElement.dataset.action, actionElement); }
  });

  document.addEventListener('submit', async (event) => {
    const form = event.target;
    if (!['trade-form', 'cash-form', 'alert-form', 'add-stock-form'].includes(form.id)) return;
    event.preventDefault();
    const error = $('.form-error', form); error?.classList.remove('visible');
    if (form.id === 'add-stock-form') { searchStocks(new FormData(form).get('query') || ''); return; }
    const submit = $(`button[type="submit"][form="${form.id}"]`);
    if (submit) submit.disabled = true;
    const values = Object.fromEntries(new FormData(form).entries());
    let path = '/api/trades';
    if (form.id === 'cash-form') path = '/api/cash';
    if (form.id === 'alert-form') path = '/api/alerts';
    try {
      const payload = await api(path, { method: 'POST', body: values });
      const wasDetail = state.modal === 'detail';
      closeModal();
      toast('success', form.id === 'trade-form' ? 'Trade recorded' : form.id === 'cash-form' ? 'Cash updated' : 'Alert armed', payload.message || 'Your portfolio is up to date.');
      await load();
      if (wasDetail && values.symbol) openDetail(values.symbol);
    } catch (err) { formError(form, err.message); }
    finally { if (submit) submit.disabled = false; }
  });

  document.addEventListener('input', (event) => {
    if (event.target.id === 'holding-filter') {
      state.filter = event.target.value;
      updateHoldingsResults();
    }
    if (event.target.id === 'stock-search') {
      clearTimeout(state.searchTimer);
      state.searchTimer = setTimeout(() => searchStocks(event.target.value), 300);
    }
  });

  document.addEventListener('change', (event) => {
    if (event.target.id === 'hide-zero-holdings') {
      state.hideZeroHoldings = event.target.checked;
      updateHoldingsResults();
    }
    if (event.target.id === 'trade-side') {
      const side = event.target.value;
      const title = $('.modal-header h2', modalRoot);
      const submit = $(`button[type="submit"][form="trade-form"]`, modalRoot);
      if (title) title.textContent = `Record ${side}`;
      if (submit) submit.textContent = `Record ${side}`;
    }
    if (event.target.id === 'alert-kind') {
      const kind = event.target.value;
      $('#alert-direction').innerHTML = directionOptions(kind);
      $('#alert-target-label').textContent = kind === 'percent' ? 'Target % (e.g. 5 = 5%)' : 'Target price';
      $('#alert-target').placeholder = kind === 'percent' ? 'e.g. 5' : 'e.g. 25.00';
      $('#alert-target-help').textContent = kind === 'percent' ? 'Fires once when the daily move reaches this percentage.' : 'Fires once when a fresh quote reaches this target.';
    }
    if (event.target.id === 'alert-symbol' || event.target.id === 'trade-symbol') {
      const item = holding(event.target.value);
      if (event.target.id === 'trade-symbol' && item) {
        $('#trade-price').value = item.price ?? '';
        $('#trade-currency').value = item.currency || '';
        $('.trade-preview strong').textContent = item.symbol;
        $('.trade-preview span').textContent = item.price === null ? 'Quote loading' : `${money(item.price, item.currency)} · ${item.currency}`;
      }
      if (event.target.id === 'alert-symbol' && item) {
        $('#alert-target').value = item.alert?.price ?? item.price ?? '';
      }
    }
  });

  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && state.modal) closeModal();
  });
  window.addEventListener('hashchange', () => setView(location.hash.replace('#', '') || 'overview'));

  const initialView = location.hash.replace('#', '') || 'overview';
  state.view = ['overview', 'holdings', 'activity', 'alerts'].includes(initialView) ? initialView : 'overview';
  applyTheme(document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light');
  const themePreference = window.matchMedia('(prefers-color-scheme: dark)');
  themePreference.addEventListener?.('change', (event) => {
    if (!savedTheme()) applyTheme(event.matches ? 'dark' : 'light');
  });
  load(true);
  setInterval(() => load(), 15000);
  setInterval(pollNotifications, 5000);
})();
