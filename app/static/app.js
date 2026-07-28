/* Chat UI controller.
 *
 * Drives POST /ask/stream and renders each turn. The streaming endpoint exists
 * because a request takes 20-50s — two LLM round trips on a quantized 7B — and a
 * bare spinner over that long reads as a hang. Naming the current stage and showing
 * elapsed time is what makes the wait legible.
 */
(() => {
  'use strict';

  const $ = (sel) => document.querySelector(sel);
  const thread = $('#thread');
  const form = $('#composer');
  const input = $('#input');
  const sendBtn = $('#send');
  const homeBtn = $('#home-btn');

  let busy = false;

  /* -------------------------------------------------------------------- home */

  // Captured before the first question removes it, so "back to start" restores the
  // real opening screen rather than a re-implementation of it that can drift.
  const welcomeTemplate = $('#welcome').cloneNode(true);

  function bindExamples(root) {
    root.querySelectorAll('.chip').forEach((chip) => {
      chip.addEventListener('click', () => {
        input.value = chip.textContent.trim();
        autoGrow();
        form.requestSubmit();
      });
    });
  }

  function syncHomeButton() {
    // Nothing to go back to on the opening screen, so the control stays hidden
    // until there is a conversation to leave.
    if (homeBtn) homeBtn.hidden = !thread.querySelector('.turn');
  }

  function goHome() {
    if (busy) return;                  // never discard a request that is in flight
    thread.innerHTML = '';
    const fresh = welcomeTemplate.cloneNode(true);
    thread.appendChild(fresh);
    bindExamples(fresh);
    input.value = '';
    autoGrow();
    syncHomeButton();
    input.focus();
  }

  // Bound defensively: if a stale cached index.html is paired with a fresh app.js,
  // these elements are absent and an unguarded addEventListener would throw here,
  // killing the whole script — so the page would lose sending and health too, not
  // just the home button.
  [homeBtn, $('#brand-home')].forEach((el) => el && el.addEventListener('click', goHome));

  /* ------------------------------------------------------------------ theme */

  const savedTheme = localStorage.getItem('theme');
  if (savedTheme) document.documentElement.dataset.theme = savedTheme;

  $('#theme-toggle').addEventListener('click', () => {
    const root = document.documentElement;
    const isDark = root.dataset.theme
      ? root.dataset.theme === 'dark'
      : matchMedia('(prefers-color-scheme: dark)').matches;
    root.dataset.theme = isDark ? 'light' : 'dark';
    localStorage.setItem('theme', root.dataset.theme);
    // Charts read colours from CSS vars at draw time, so re-render on theme change.
    document.querySelectorAll('[data-chart-payload]').forEach(redrawChart);
  });

  /* ----------------------------------------------------------------- health */

  const healthPill = $('#health-pill');

  async function pollHealth() {
    const dot = healthPill.querySelector('.dot');
    const label = healthPill.querySelector('.health-label');
    try {
      const res = await fetch('/health');
      const body = await res.json();
      const down = body.dependencies.filter((d) => !d.healthy).map((d) => d.name);
      if (!down.length) {
        dot.dataset.state = 'healthy';
        label.textContent = 'Connected';
        healthPill.title = 'Database and language model are both reachable';
      } else {
        dot.dataset.state = down.length === 2 ? 'down' : 'degraded';
        const names = down.map((n) => (n === 'llm' ? 'Model' : 'Database'));
        label.textContent = `${names.join(' & ')} offline`;
        healthPill.title =
          down.includes('llm')
            ? 'The Colab notebook or ngrok tunnel is unreachable. Restart it and update LLM_ENDPOINT_URL in .env.'
            : 'MySQL is unreachable. Check the server and your .env credentials.';
      }
    } catch {
      dot.dataset.state = 'down';
      label.textContent = 'Backend offline';
      healthPill.title = 'The API is not responding. Is uvicorn running?';
    }
  }

  healthPill.addEventListener('click', pollHealth);
  pollHealth();
  setInterval(pollHealth, 30000);

  /* --------------------------------------------------------------- composer */

  function autoGrow() {
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 160) + 'px';
  }
  input.addEventListener('input', autoGrow);

  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      form.requestSubmit();
    }
  });

  bindExamples(document);

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const q = input.value.trim();
    if (!q || busy) return;
    input.value = '';
    autoGrow();
    ask(q);
  });

  /* ----------------------------------------------------------------- render */

  function scrollDown() {
    requestAnimationFrame(() => { thread.scrollTop = thread.scrollHeight; });
  }

  function addUserTurn(question) {
    const welcome = thread.querySelector('#welcome');
    if (welcome) welcome.remove();
    const turn = document.createElement('div');
    turn.className = 'turn user';
    const bubble = document.createElement('div');
    bubble.className = 'bubble';
    bubble.textContent = question;
    turn.appendChild(bubble);
    thread.appendChild(turn);
    syncHomeButton();
    scrollDown();
  }

  function addPendingTurn() {
    const turn = document.createElement('div');
    turn.className = 'turn assistant';
    turn.innerHTML = `
      <div class="card">
        <div class="steps"></div>
        <div class="elapsed">0.0s elapsed</div>
      </div>`;
    thread.appendChild(turn);
    scrollDown();

    const started = performance.now();
    const elapsedEl = turn.querySelector('.elapsed');
    const timer = setInterval(() => {
      elapsedEl.textContent = ((performance.now() - started) / 1000).toFixed(1) + 's elapsed';
    }, 100);

    return { turn, timer, started, stepsEl: turn.querySelector('.steps'), elapsedEl };
  }

  function renderSteps(stepsEl, steps, doneCount) {
    stepsEl.innerHTML = '';
    steps.forEach((s, i) => {
      const row = document.createElement('div');
      row.className = 'step';
      row.dataset.state = i < doneCount ? 'done' : i === doneCount ? 'active' : 'todo';
      row.innerHTML = `<span class="marker"></span><span>${Charts.escapeHtml(s.label)}</span>`;
      stepsEl.appendChild(row);
    });
  }

  /** Minimal SQL highlighting — keywords, strings, numbers. Escapes first. */
  function highlightSql(sql) {
    const KEYWORDS = /\b(SELECT|FROM|WHERE|GROUP BY|ORDER BY|HAVING|LIMIT|JOIN|LEFT|RIGHT|INNER|OUTER|ON|AS|AND|OR|NOT|IN|IS|NULL|DESC|ASC|WITH|UNION|ALL|DISTINCT|COUNT|SUM|AVG|MIN|MAX|CASE|WHEN|THEN|ELSE|END|BETWEEN|LIKE)\b/gi;
    return Charts.escapeHtml(sql)
      .replace(/&#39;[^&]*?&#39;/g, (m) => `<span class="sql-str">${m}</span>`)
      .replace(KEYWORDS, (m) => `<span class="sql-kw">${m}</span>`)
      .replace(/\b(\d+(?:\.\d+)?)\b/g, '<span class="sql-num">$1</span>');
  }

  function buildTable(columns, rows) {
    const scroll = document.createElement('div');
    scroll.className = 'table-scroll';
    const table = document.createElement('table');

    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    columns.forEach((c) => {
      const th = document.createElement('th');
      th.textContent = c;
      hr.appendChild(th);
    });
    thead.appendChild(hr);
    table.appendChild(thead);

    const tbody = document.createElement('tbody');
    rows.forEach((row) => {
      const tr = document.createElement('tr');
      columns.forEach((c) => {
        const td = document.createElement('td');
        const v = row[c];
        if (Charts.isNum(v)) {
          td.className = 'num';
          td.textContent = v.toLocaleString();
        } else {
          td.textContent = v === null || v === undefined ? '—' : String(v);
        }
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    scroll.appendChild(table);
    return scroll;
  }

  /** Inner width of an element, excluding its own padding.
   *  `clientWidth` includes padding, so sizing an SVG from it overflows the content
   *  box and gives the card a nested horizontal scrollbar. */
  function contentWidth(host) {
    const cs = getComputedStyle(host);
    const w = host.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    return Math.max(260, Math.floor(w) || 520);
  }

  function redrawChart(host) {
    const payload = JSON.parse(host.dataset.chartPayload);
    host.innerHTML = '';
    const node = Charts.render(payload.chart_spec, payload.columns, payload.rows, contentWidth(host));
    if (node) host.appendChild(node);
  }

  function renderResult(turn, timer, data, elapsedMs) {
    clearInterval(timer);
    const { sql, columns, rows, analysis, chart_spec } = data;

    // Ask the renderer whether it can actually draw this, rather than assuming a
    // non-"table" chart_type means a chart exists. A spec naming a text column as
    // the y-axis is valid per the contract but unplottable, and offering a tab
    // that renders nothing reads as a broken page.
    const chartable = Charts.canRender(chart_spec, columns, rows);

    turn.innerHTML = `
      <div class="card">
        <div class="analysis"></div>
        <div class="tabs" role="tablist">
          ${chartable ? '<button class="tab" role="tab" data-panel="chart">Chart</button>' : ''}
          <button class="tab" role="tab" data-panel="table">Table</button>
          <button class="tab" role="tab" data-panel="sql">SQL</button>
        </div>
        ${chartable ? '<div class="panel" data-panel="chart" role="tabpanel" hidden></div>' : ''}
        <div class="panel" data-panel="table" role="tabpanel" hidden></div>
        <div class="panel" data-panel="sql" role="tabpanel" hidden></div>
      </div>`;

    turn.querySelector('.analysis').textContent = analysis;

    // Table — always present, so no value is ever reachable only via the chart.
    const tablePanel = turn.querySelector('.panel[data-panel="table"]');
    if (rows.length) {
      tablePanel.appendChild(buildTable(columns, rows));
      const note = document.createElement('p');
      note.className = 'row-note';
      note.textContent =
        rows.length >= 200
          ? '200 rows shown — the result was capped at the row limit.'
          : `${rows.length} row${rows.length === 1 ? '' : 's'} · ${((elapsedMs || 0) / 1000).toFixed(1)}s`;
      tablePanel.appendChild(note);
    } else {
      tablePanel.innerHTML = '<p class="row-note">The query returned no rows.</p>';
    }

    // SQL
    const sqlPanel = turn.querySelector('.panel[data-panel="sql"]');
    const pre = document.createElement('pre');
    pre.className = 'sql';
    pre.innerHTML = highlightSql(sql);
    sqlPanel.appendChild(pre);
    const copy = document.createElement('button');
    copy.className = 'copy-btn';
    copy.type = 'button';
    copy.textContent = 'Copy SQL';
    copy.addEventListener('click', async () => {
      await navigator.clipboard.writeText(sql);
      copy.textContent = 'Copied';
      setTimeout(() => { copy.textContent = 'Copy SQL'; }, 1600);
    });
    sqlPanel.appendChild(copy);

    // Chart
    if (chartable) {
      const chartPanel = turn.querySelector('.panel[data-panel="chart"]');
      chartPanel.dataset.chartPayload = JSON.stringify({ chart_spec, columns, rows });
    }

    // Tabs
    const tabs = [...turn.querySelectorAll('.tab')];
    const panels = [...turn.querySelectorAll('.panel')];
    function select(name) {
      tabs.forEach((t) => t.setAttribute('aria-selected', String(t.dataset.panel === name)));
      panels.forEach((p) => { p.hidden = p.dataset.panel !== name; });
      const shown = panels.find((p) => p.dataset.panel === name);
      if (shown && shown.dataset.chartPayload && !shown.firstChild) redrawChart(shown);
      scrollDown();
    }
    tabs.forEach((t) => t.addEventListener('click', () => select(t.dataset.panel)));
    select(chartable ? 'chart' : 'table');

    scrollDown();
  }

  const ERROR_HINTS = {
    UNSAFE_SQL:
      'The generated query was not read-only, so it was rejected before touching the database. Nothing was changed.',
    SQL_GENERATION_FAILED:
      'The model could not turn that into a query. Try naming the tables or columns you have in mind.',
    QUERY_EXECUTION_FAILED:
      'The query was valid SQL but the database rejected it — usually a column or table that does not exist. Try rephrasing.',
    QUERY_TIMEOUT:
      'The query took longer than 10 seconds and was stopped. Try narrowing it with a filter or a date range.',
    LLM_UNAVAILABLE:
      'The language model is unreachable. Check the Colab notebook is still running and that LLM_ENDPOINT_URL in .env matches the current ngrok URL.',
    DATABASE_UNAVAILABLE:
      'The database is unreachable. Check MySQL is running and the credentials in .env are correct.',
    INVALID_QUESTION: 'A question must be between 1 and 1000 characters.',
    INTERNAL_ERROR: 'Something unexpected went wrong. The server log has the detail.',
  };

  function renderError(turn, timer, code, message) {
    clearInterval(timer);
    turn.innerHTML = `
      <div class="card error-card">
        <div class="error-head">
          <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor"
               stroke-width="2" stroke-linecap="round">
            <circle cx="12" cy="12" r="9" /><path d="M12 7.5v5.5M12 16.2v.3" />
          </svg>
          <span>Could not answer that</span>
          <span class="error-code">${Charts.escapeHtml(code)}</span>
        </div>
        <div class="error-body">
          <p></p>
          <p class="error-hint"></p>
        </div>
      </div>`;
    turn.querySelector('.error-body p').textContent = message;
    turn.querySelector('.error-hint').textContent = ERROR_HINTS[code] || '';
    scrollDown();
  }

  /* -------------------------------------------------------------- streaming */

  async function ask(question) {
    busy = true;
    sendBtn.disabled = true;
    addUserTurn(question);
    const { turn, timer, stepsEl } = addPendingTurn();

    let steps = [];
    let done = 0;

    try {
      const res = await fetch('/ask/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question }),
      });

      if (!res.ok) {
        // Request-level validation failures never open a stream.
        let body = {};
        try { body = await res.json(); } catch { /* non-JSON error */ }
        renderError(turn, timer, body.error || 'INTERNAL_ERROR',
          body.message || `Request failed with status ${res.status}.`);
        return;
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      while (true) {
        const { value, done: finished } = await reader.read();
        if (finished) break;
        buffer += decoder.decode(value, { stream: true });

        // SSE frames are separated by a blank line.
        let split;
        while ((split = buffer.indexOf('\n\n')) !== -1) {
          const frame = buffer.slice(0, split).trim();
          buffer = buffer.slice(split + 2);
          if (!frame.startsWith('data:')) continue;

          const evt = JSON.parse(frame.slice(5).trim());
          if (evt.type === 'steps') {
            steps = evt.steps;
            renderSteps(stepsEl, steps, 0);
          } else if (evt.type === 'step_done') {
            done += 1;
            renderSteps(stepsEl, steps, done);
          } else if (evt.type === 'result') {
            renderResult(turn, timer, evt.data, evt.elapsed_ms);
          } else if (evt.type === 'error') {
            renderError(turn, timer, evt.error, evt.message);
          }
        }
      }
    } catch (err) {
      renderError(turn, timer, 'INTERNAL_ERROR',
        'Lost connection to the backend. Is uvicorn still running?');
    } finally {
      clearInterval(timer);
      busy = false;
      sendBtn.disabled = false;
      input.focus();
      pollHealth();
    }
  }

  /* ------------------------------------------------------------------ resize */

  let resizeTimer;
  addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      document.querySelectorAll('.panel[data-chart-payload]:not([hidden])').forEach(redrawChart);
    }, 180);
  });

  input.focus();
})();
