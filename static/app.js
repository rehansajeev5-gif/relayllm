const $ = id => document.getElementById(id);
const currency = value => `$${Number(value).toFixed(4)}`;
const title = name => ({openai: 'OpenAI', anthropic: 'Anthropic', ollama: 'Ollama'}[name] || name || '—');
const keys = {engineering: 'relay-demo-eng', research: 'relay-demo-research', sandbox: 'relay-demo-sandbox'};
const symbols = {openai: '✳', anthropic: '✺', ollama: '◈'};
let data = null;
let adminKey = '';
let demo = true;
let chartBars = [];

function element(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content !== undefined) node.textContent = content;
  return node;
}

function displayReason(reason) {
  if (reason === 'http_503') return 'HTTP 503';
  if (reason.startsWith('http_')) return reason.replace('http_', 'HTTP ');
  return reason.replaceAll('_', ' ');
}

function outcome(request) {
  return request.status === 'success' && request.attempts.length > 1 ? 'fallback' : request.status;
}

function trace(attempts, container) {
  attempts.forEach(attempt => {
    const row = element('div', 'trace');
    row.append(element('strong', '', `${title(attempt.provider)} · ${displayReason(attempt.reason)}`));
    row.append(element('span', `status ${attempt.status === 'failed' ? 'failed' : attempt.status === 'skipped' ? 'blocked' : ''}`, attempt.status));
    row.append(element('code', '', `${attempt.latency_ms} ms`));
    container.append(row);
  });
}

function renderProviders() {
  const list = $('providerList');
  const branch = document.querySelector('.branch');
  const focusedProvider = document.activeElement?.dataset.provider;
  const preferred = $('route').value;
  const order = data.providers.map(provider => provider.name);
  if (preferred !== 'auto' && order.includes(preferred)) {
    order.splice(order.indexOf(preferred), 1);
    order.unshift(preferred);
  }
  list.replaceChildren();
  branch.replaceChildren();
  branch.style.setProperty('--provider-count', Math.max(1, data.providers.length));
  $('topology').style.setProperty('--provider-count', Math.max(1, data.providers.length));
  const healthy = data.providers.filter(provider => provider.state === 'closed').length;
  $('providersCount').textContent = `${healthy}/${data.providers.length} closed`;
  $('providersCount').parentElement.classList.toggle('degraded', healthy < data.providers.length);
  const latest = data.requests[0];
  const attempts = latest ? latest.attempts : [];
  data.providers.forEach(provider => {
    const attempt = attempts.find(item => item.provider === provider.name);
    const routeClass = attempt ? ({success: 'route-active', failed: 'route-error', skipped: 'route-skip'}[attempt.status] || '') : '';
    const line = element('div', routeClass);
    branch.append(line);
    const selected = $('route').value === provider.name;
    const row = element('button', `provider ${routeClass}${selected ? ' selected' : ''}`);
    row.type = 'button';
    row.dataset.provider = provider.name;
    row.setAttribute('aria-label', `Prefer ${title(provider.name)} for the next request`);
    row.setAttribute('aria-pressed', String(selected));
    row.title = `Choose ${title(provider.name)} as preferred provider`;
    const detail = element('div');
    const name = element('strong');
    name.append(title(provider.name), element('span', 'priority', `P${order.indexOf(provider.name) + 1}`));
    detail.append(name, element('small', '', provider.model));
    const stateText = ({closed: '● Closed', open: '● Open', 'half-open': '● Probe'})[provider.state] || provider.state;
    const state = element('div', `provider-state ${provider.state}`, stateText);
    state.append(element('small', '', provider.state === 'open' ? `${provider.retry_in}s left` : `${provider.completed} done`));
    row.append(element('div', 'provider-icon', symbols[provider.name]), detail, state);
    row.addEventListener('click', () => {
      $('route').value = provider.name;
      renderProviders();
    });
    list.append(row);
  });
  if (!data.providers.length) list.append(element('div', 'empty', 'No configured providers.'));
  if (focusedProvider) Array.from(list.querySelectorAll('[data-provider]')).find(node => node.dataset.provider === focusedProvider)?.focus({preventScroll: true});
}

function renderLatest() {
  const latest = data.requests[0];
  const list = $('latestTrace');
  list.replaceChildren();
  $('latestDetails').disabled = !latest;
  if (!latest) {
    $('latestRequest').textContent = 'Awaiting request';
    list.append(element('div', 'trace-empty', 'Run a request to visualize each gateway attempt.'));
    return;
  }
  $('latestRequest').textContent = `${latest.id} · ${latest.latency} ms`;
  const admission = element('div', `trace-step ${latest.status === 'blocked' ? 'failed' : 'success'}`);
  const admissionTitle = element('strong');
  admissionTitle.append(element('i', 'step-dot'), 'Admission');
  admission.append(admissionTitle, element('small', '', latest.status === 'blocked' ? displayReason(latest.error) : 'Checks passed'));
  list.append(admission);
  latest.attempts.forEach(attempt => {
    list.append(element('span', 'step-arrow', '→'));
    const step = element('div', `trace-step ${attempt.status}`);
    const label = element('strong');
    label.append(element('i', 'step-dot'), title(attempt.provider));
    step.append(label, element('small', '', `${displayReason(attempt.reason)} · ${attempt.latency_ms}ms`));
    step.title = `${title(attempt.provider)}: ${displayReason(attempt.reason)} (${attempt.latency_ms} ms)`;
    list.append(step);
  });
}

function updateOptions(select, options) {
  const selected = select.value;
  const current = Array.from(select.options).map(option => option.value).join('|');
  if (current === options.map(option => option[0]).join('|')) return;
  select.replaceChildren();
  options.forEach(([value, label]) => select.append(new Option(label, value)));
  if (options.some(option => option[0] === selected)) select.value = selected;
}

function renderTeams() {
  const list = $('teamList');
  list.replaceChildren();
  data.teams.forEach(team => {
    const row = element('div', 'team');
    const heading = element('div', 'team-title');
    heading.append(element('strong', '', team.name), element('span', '', `${currency(team.spent / 1e6)} / $${(team.budget / 1e6).toFixed(3)}`));
    const bar = element('div', 'bar');
    const used = Math.min(100, (team.spent + team.reserved) * 100 / team.budget);
    const meter = element('div', used > 75 ? 'warning' : '');
    meter.style.width = `${used}%`;
    bar.title = `${used.toFixed(1)}% of daily budget spent or reserved`;
    bar.append(meter);
    const meta = element('div', 'team-meta');
    const available = element('span');
    const bucket = element('span', 'bucket-meter');
    const fill = element('span');
    fill.style.width = `${Math.min(100, team.available * 100 / team.capacity)}%`;
    bucket.append(fill);
    available.append(bucket, `${team.available.toLocaleString()} / ${team.capacity.toLocaleString()} tokens`);
    meta.append(available, element('span', '', `+${team.refill}/s`));
    row.append(heading, bar, meta);
    list.append(row);
  });
}

function showDetails(request) {
  const content = $('dialogContent');
  content.replaceChildren();
  content.append(element('p', '', `${request.id} · ${request.team} · ${new Date(request.created * 1000).toLocaleString()}`));
  content.append(element('p', '', `Status: ${outcome(request)} | Route: ${request.requested} | Final provider: ${title(request.provider)}`));
  const metrics = element('div', 'dialog-metrics');
  [['Latency', `${request.latency} ms`], ['Cost', currency(request.cost / 1e6)], ['Tokens', String(request.input_tokens + request.output_tokens)]].forEach(([label, value]) => {
    const card = element('div');
    card.append(element('small', '', label), element('strong', '', value));
    metrics.append(card);
  });
  content.append(metrics);
  if (request.error) content.append(element('p', 'status failed', displayReason(request.error)));
  trace(request.attempts, content);
  $('dialog').showModal();
}

function renderRequests() {
  const body = $('requestRows');
  body.replaceChildren();
  if (!data) return;
  const filter = $('filter').value;
  const query = $('search').value.trim().toLowerCase();
  const rows = data.requests.filter(request => {
    const matchesStatus = filter === 'all' || request.status === filter;
    const searchText = `${request.id} ${request.team} ${request.provider || ''} ${request.status} ${outcome(request)}`.toLowerCase();
    return matchesStatus && searchText.includes(query);
  });
  $('journalCount').textContent = rows.length;
  $('tableEmpty').hidden = rows.length > 0;
  $('tableEmpty').textContent = data.requests.length ? 'No requests match your search and filter.' : 'No requests yet. Run a simulation to populate the journal.';
  rows.slice(0, 20).forEach(request => {
    const row = element('tr');
    const requestCell = element('td', '', request.id);
    requestCell.append(element('span', 'request-time', new Date(request.created * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'})));
    row.append(requestCell, element('td', '', request.team), element('td', '', title(request.provider)));
    const statusCell = element('td');
    const status = outcome(request);
    statusCell.append(element('span', `status ${status}`, status));
    row.append(statusCell, element('td', '', `${request.latency} ms`), element('td', '', currency(request.cost / 1e6)));
    const cell = element('td');
    const button = element('button', 'details', 'Inspect ↗');
    button.addEventListener('click', () => showDetails(request));
    cell.append(button);
    row.append(cell);
    body.append(row);
  });
}

function renderChart() {
  if (!data) return;
  const rows = data.requests.slice(0, 20).reverse();
  $('chartEmpty').hidden = rows.length > 0;
  const canvas = $('chart');
  const ratio = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  canvas.width = w * ratio;
  canvas.height = h * ratio;
  const ctx = canvas.getContext('2d');
  ctx.scale(ratio, ratio);
  chartBars = [];
  if (!rows.length) return;
  const max = Math.max(100, Math.ceil(Math.max(...rows.map(request => request.latency)) / 100) * 100);
  const left = 45, right = 5, top = 9, bottom = h - 24;
  ctx.font = '10px Consolas';
  ctx.fillStyle = '#8d9d9f';
  ctx.strokeStyle = '#334044';
  for (let i = 0; i <= 4; i++) {
    const y = top + (bottom - top) * i / 4;
    ctx.setLineDash(i === 4 ? [] : [3, 4]);
    ctx.beginPath();
    ctx.moveTo(left, y);
    ctx.lineTo(w - right, y);
    ctx.stroke();
    ctx.fillText(`${Math.round(max * (1 - i / 4))}ms`, 0, y + 3);
  }
  ctx.setLineDash([]);
  const slots = Math.max(rows.length, 10);
  const space = (w - left - right) / slots;
  const start = slots - rows.length;
  const colors = {success: '#79e0c0', fallback: '#f0b47a', failed: '#f09796', blocked: '#f09796'};
  rows.forEach((request, index) => {
    const barHeight = Math.max(3, (bottom - top) * request.latency / max);
    const x = left + (start + index) * space + 3;
    const barWidth = Math.max(3, space - 7);
    const status = outcome(request);
    ctx.fillStyle = colors[status];
    ctx.fillRect(x, bottom - barHeight, barWidth, barHeight);
    chartBars.push({x, width: barWidth, request});
  });
  ctx.fillStyle = '#8d9d9f';
  ctx.fillText('OLDEST', left, h - 5);
  ctx.fillText('LATEST', w - 41, h - 5);
}

function render() {
  const totals = data.totals;
  const total = totals.total || 0;
  const success = totals.succeeded || 0;
  $('total').textContent = total.toLocaleString();
  $('success').textContent = total ? `${(success / total * 100).toFixed(1)}%` : '—';
  $('successSub').textContent = `${success} passed · ${totals.failed || 0} failed · ${totals.blocked || 0} blocked`;
  $('successBar').style.width = total ? `${success / total * 100}%` : '0';
  $('latency').textContent = totals.p95_ms ? `${totals.p95_ms} ms` : '—';
  $('spend').textContent = currency(totals.cost / 1e6);
  updateOptions($('team'), data.teams.map(team => [team.name, team.name]));
  updateOptions($('route'), [['auto', 'Auto · priority'], ...data.providers.map(provider => [provider.name, `${title(provider.name)} first`])]);
  renderProviders();
  renderLatest();
  renderTeams();
  renderRequests();
  renderChart();
}

async function refresh() {
  try {
    const response = await fetch('/api/status', {headers: adminKey ? {Authorization: `Bearer ${adminKey}`} : {}});
    if (response.status === 401) {
      $('connection').classList.add('offline');
      $('connection').lastChild.textContent = ' Access required';
      if (!$('authDialog').open) $('authDialog').showModal();
      return;
    }
    if (!response.ok) throw new Error('Gateway unavailable');
    data = await response.json();
    demo = data.demo;
    $('connection').classList.remove('offline');
    $('connection').lastChild.textContent = ' Gateway online';
    $('lastUpdated').textContent = new Date().toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'});
    $('modeLabel').textContent = demo ? 'Demo environment' : 'Live environment';
    $('modeSub').textContent = demo ? 'Local simulation' : 'Configured providers';
    if (data.storage === 'instance-local') $('modeSub').textContent = demo ? 'Hosted simulation' : 'Instance-local state';
    $('storageLabel').textContent = data.storage === 'instance-local' ? 'Instance-local demo state · Refreshes every 5s' : 'SQLite persistent state · Refreshes every 5s';
    $('playMode').textContent = demo ? 'SIMULATION' : 'LIVE';
    $('teamKeyWrap').hidden = demo;
    $('teamSelectWrap').hidden = !demo;
    $('teamKey').required = !demo;
    $('scenario').disabled = !demo;
    if (!demo) $('scenario').value = 'normal';
    if ($('authDialog').open) $('authDialog').close();
    render();
  } catch (error) {
    $('connection').classList.add('offline');
    $('connection').lastChild.textContent = ' Gateway offline';
  }
}

$('requestForm').addEventListener('submit', async event => {
  event.preventDefault();
  const button = $('send');
  button.disabled = true;
  button.firstElementChild.textContent = 'Routing request…';
  const result = $('result');
  result.replaceChildren(element('p', '', 'Checking quota and routing to available providers…'));
  try {
    const response = await fetch('/v1/chat/completions', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', Authorization: `Bearer ${demo ? keys[$('team').value] : $('teamKey').value}`, 'X-Relay-Scenario': $('scenario').value},
      body: JSON.stringify({model: $('route').value, messages: [{role: 'user', content: $('prompt').value}], max_tokens: Number($('maxTokens').value)})
    });
    const payload = await response.json();
    result.replaceChildren();
    const heading = element('div', 'result-heading');
    if (!response.ok) {
      heading.append(element('span', 'error', `● Request ${response.status === 429 ? 'blocked' : 'failed'}`), element('code', '', `HTTP ${response.status}`));
      result.append(heading, element('p', '', payload.error?.message || JSON.stringify(payload.detail)));
    } else {
      const relay = payload.relay;
      heading.append(element('span', 'green', `● ${title(relay.provider)} ${relay.fallback ? '· fallback successful' : '· completed'}`), element('code', '', `${relay.latency_ms} ms`));
      result.append(heading, element('p', 'result-response', payload.choices[0].message.content));
      trace(relay.attempts, result);
    }
  } catch (error) {
    result.replaceChildren(element('p', '', `Connection error: ${error.message}`));
  } finally {
    button.disabled = false;
    button.firstElementChild.textContent = 'Run request';
    await refresh();
  }
});

$('refresh').addEventListener('click', refresh);
$('filter').addEventListener('change', renderRequests);
$('search').addEventListener('input', renderRequests);
$('route').addEventListener('change', () => { if (data) renderProviders(); });
$('latestDetails').addEventListener('click', () => { if (data?.requests[0]) showDetails(data.requests[0]); });
$('closeDialog').addEventListener('click', () => $('dialog').close());
$('adminForm').addEventListener('submit', event => { event.preventDefault(); adminKey = $('adminKey').value; refresh(); });
const updatePromptCount = () => { $('promptCount').textContent = `${$('prompt').value.length} chars`; };
$('prompt').addEventListener('input', updatePromptCount);
$('prompt').addEventListener('keydown', event => {
  if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && !$('send').disabled) {
    event.preventDefault();
    $('requestForm').requestSubmit();
  }
});
const chart = $('chart');
chart.addEventListener('pointermove', event => {
  const hit = chartBars.find(bar => event.offsetX >= bar.x && event.offsetX <= bar.x + bar.width);
  const tooltip = $('chartTooltip');
  tooltip.hidden = !hit;
  if (hit) {
    tooltip.textContent = `${title(hit.request.provider)} · ${hit.request.latency} ms · ${outcome(hit.request)}`;
    tooltip.style.left = `${Math.min(event.offsetX + 8, chart.clientWidth - tooltip.offsetWidth - 4)}px`;
    tooltip.style.top = `${Math.max(0, event.offsetY - 35)}px`;
  }
});
chart.addEventListener('pointerleave', () => { $('chartTooltip').hidden = true; });
document.querySelectorAll('.sidebar nav a[href^="#"]').forEach(link => link.addEventListener('click', () => {
  document.querySelectorAll('.sidebar nav a').forEach(item => item.classList.remove('active'));
  link.classList.add('active');
}));
window.addEventListener('resize', renderChart);
updatePromptCount();
refresh();
setInterval(refresh, 5000);
