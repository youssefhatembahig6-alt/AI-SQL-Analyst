/* SVG chart renderer.
 *
 * Hand-rolled rather than pulling a charting library: the backend only ever emits
 * five chart types, the marks are fully specified, and a self-contained page has no
 * CDN to fail. Specs applied throughout: bars <=24px with a 4px rounded data-end
 * square at the baseline, 2px lines with round joins, markers >=8px carrying a 2px
 * surface ring, hairline solid gridlines, and selective direct labels.
 *
 * Colour comes from CSS custom properties, so light/dark swap in one place and both
 * modes stay on the validated palette.
 */
const Charts = (() => {
  const NS = 'http://www.w3.org/2000/svg';

  const SERIES = ['--series-1', '--series-2', '--series-3', '--series-4', '--series-5', '--series-6'];
  const MAX_BARS = 25;
  const MAX_SLICES = 6;

  /* ------------------------------------------------------------------ util */

  function el(name, attrs = {}, ...kids) {
    const node = document.createElementNS(NS, name);
    for (const [k, v] of Object.entries(attrs)) {
      if (v !== null && v !== undefined) node.setAttribute(k, String(v));
    }
    for (const kid of kids) if (kid) node.appendChild(kid);
    return node;
  }

  function text(str, attrs = {}) {
    const node = el('text', attrs);
    node.textContent = str;
    return node;
  }

  const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

  function fmtNum(v) {
    if (v === null || v === undefined) return '—';
    if (typeof v !== 'number') return String(v);
    const abs = Math.abs(v);
    if (abs >= 1e9) return (v / 1e9).toFixed(1).replace(/\.0$/, '') + 'B';
    if (abs >= 1e6) return (v / 1e6).toFixed(1).replace(/\.0$/, '') + 'M';
    if (abs >= 1e4) return (v / 1e3).toFixed(1).replace(/\.0$/, '') + 'K';
    if (Number.isInteger(v)) return v.toLocaleString();
    return Number(v.toFixed(2)).toLocaleString();
  }

  /** Round an axis maximum up to a clean number, and pick its tick step. */
  function niceScale(max, targetTicks = 5) {
    if (max <= 0) return { max: 1, ticks: [0, 1] };
    const raw = max / targetTicks;
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const norm = raw / mag;
    const step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10) * mag;
    const top = Math.ceil(max / step) * step;
    const ticks = [];
    for (let t = 0; t <= top + step / 2; t += step) ticks.push(t);
    return { max: top, ticks };
  }

  /** Rough text width at a given font size — enough to size gutters and decide
   *  whether a label fits. Labels are never clipped; they are dropped instead. */
  const textWidth = (s, size = 11) => String(s).length * size * 0.58;

  function truncate(s, maxChars) {
    s = String(s);
    return s.length <= maxChars ? s : s.slice(0, maxChars - 1) + '…';
  }

  const isNum = (v) => typeof v === 'number' && Number.isFinite(v);

  /* --------------------------------------------------------------- tooltip */

  let tipEl = null;
  function tip() {
    if (!tipEl) {
      tipEl = document.createElement('div');
      tipEl.className = 'tip';
      document.body.appendChild(tipEl);
    }
    return tipEl;
  }

  /** Attach a hover tooltip. `pad` widens the hit area beyond the mark itself,
   *  so small dots stay reachable without pixel-hunting. */
  function hoverable(node, html) {
    node.style.cursor = 'default';
    node.addEventListener('mouseenter', () => {
      const t = tip();
      t.innerHTML = html;
      t.dataset.show = '1';
    });
    node.addEventListener('mousemove', (e) => {
      const t = tip();
      const w = t.offsetWidth, h = t.offsetHeight;
      let x = e.clientX + 14, y = e.clientY - h - 10;
      if (x + w > window.innerWidth - 8) x = e.clientX - w - 14;
      if (y < 8) y = e.clientY + 18;
      t.style.left = x + 'px';
      t.style.top = y + 'px';
    });
    node.addEventListener('mouseleave', () => { tip().dataset.show = '0'; });
    return node;
  }

  const rowTip = (label, valueLabel, value) =>
    `<div>${escapeHtml(label)}</div><div><span class="tip-key">${escapeHtml(valueLabel)}: </span><span class="tip-val">${escapeHtml(fmtNum(value))}</span></div>`;

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) =>
      ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  /* ------------------------------------------------------------ horizontal bar */

  function barChart({ labels, values, xName, yName, width }) {
    const n = labels.length;
    const gutterL = Math.min(170, Math.max(70, Math.max(...labels.map((l) => textWidth(truncate(l, 26)))) + 12));
    const gutterR = 56;
    const top = 8, bottom = 26;

    const band = Math.max(22, Math.min(38, 340 / Math.max(n, 1)));
    const barH = Math.min(24, band - 8);           // cap thickness; leftover is air
    const plotH = band * n;
    const height = top + plotH + bottom;
    const plotW = Math.max(120, width - gutterL - gutterR);

    const { max, ticks } = niceScale(Math.max(...values, 0));
    const x = (v) => (v / max) * plotW;

    const svg = el('svg', { class: 'chart', width, height, viewBox: `0 0 ${width} ${height}`, role: 'img' });
    const g = el('g', { transform: `translate(${gutterL},${top})` });

    for (const t of ticks) {
      g.appendChild(el('line', { class: 'grid-line', x1: x(t), y1: 0, x2: x(t), y2: plotH }));
      g.appendChild(text(fmtNum(t), { class: 'axis-label', x: x(t), y: plotH + 15, 'text-anchor': 'middle' }));
    }
    g.appendChild(el('line', { class: 'axis-line', x1: 0, y1: 0, x2: 0, y2: plotH }));

    const fill = cssVar(SERIES[0]);
    labels.forEach((label, i) => {
      const v = values[i] || 0;
      const w = Math.max(x(v), v > 0 ? 2 : 0);
      const y = i * band + (band - barH) / 2;
      const r = Math.min(4, w);

      // Square at the baseline, 4px rounded at the data-end.
      const d = w <= r
        ? `M0,${y} h${w} v${barH} h${-w} Z`
        : `M0,${y} H${w - r} A${r},${r} 0 0 1 ${w},${y + r} V${y + barH - r} A${r},${r} 0 0 1 ${w - r},${y + barH} H0 Z`;

      const bar = el('path', { d, fill });
      hoverable(bar, rowTip(label, yName, v));
      g.appendChild(bar);

      // Value at the tip — outside the bar, so it is never clipped by a short one.
      g.appendChild(text(fmtNum(v), {
        class: 'value-label', x: w + 7, y: y + barH / 2 + 4, 'text-anchor': 'start',
      }));

      const t = text(truncate(label, 26), {
        class: 'axis-label', x: -10, y: y + barH / 2 + 4, 'text-anchor': 'end',
      });
      t.appendChild(el('title', {})).textContent = String(label);
      g.appendChild(t);
    });

    svg.appendChild(g);
    return svg;
  }

  /* ------------------------------------------------------------------- line */

  function lineChart({ labels, values, xName, yName, width }) {
    const gutterL = Math.max(44, textWidth(fmtNum(Math.max(...values))) + 16);
    const gutterR = 16, top = 12, bottom = 34;
    const height = 260;
    const plotW = Math.max(120, width - gutterL - gutterR);
    const plotH = height - top - bottom;

    const lo = Math.min(0, ...values);
    const { max, ticks } = niceScale(Math.max(...values, 0));
    const y = (v) => plotH - ((v - lo) / (max - lo || 1)) * plotH;
    const x = (i) => (values.length === 1 ? plotW / 2 : (i / (values.length - 1)) * plotW);

    const svg = el('svg', { class: 'chart', width, height, viewBox: `0 0 ${width} ${height}`, role: 'img' });
    const g = el('g', { transform: `translate(${gutterL},${top})` });

    for (const t of ticks) {
      g.appendChild(el('line', { class: 'grid-line', x1: 0, y1: y(t), x2: plotW, y2: y(t) }));
      g.appendChild(text(fmtNum(t), { class: 'axis-label', x: -9, y: y(t) + 4, 'text-anchor': 'end' }));
    }
    g.appendChild(el('line', { class: 'axis-line', x1: 0, y1: plotH, x2: plotW, y2: plotH }));

    const stroke = cssVar(SERIES[0]);
    const d = values.map((v, i) => `${i ? 'L' : 'M'}${x(i)},${y(v)}`).join(' ');
    g.appendChild(el('path', {
      d, fill: 'none', stroke, 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round',
    }));

    // Markers only when they will not crowd; each carries a 2px surface ring.
    const surface = cssVar('--surface-1');
    if (values.length <= 40) {
      values.forEach((v, i) => {
        const dot = el('circle', {
          cx: x(i), cy: y(v), r: 4, fill: stroke, stroke: surface, 'stroke-width': 2,
        });
        // Invisible larger hit target so hover does not require pixel accuracy.
        const hit = el('circle', { cx: x(i), cy: y(v), r: 12, fill: 'transparent' });
        hoverable(hit, rowTip(labels[i], yName, v));
        g.appendChild(dot);
        g.appendChild(hit);
      });
    }

    // Direct-label the endpoint only — never every point.
    if (values.length) {
      const last = values.length - 1;
      g.appendChild(text(fmtNum(values[last]), {
        class: 'value-label', x: x(last) - 6, y: y(values[last]) - 11, 'text-anchor': 'end',
      }));
    }

    // Thin out x labels until they stop colliding.
    const every = Math.max(1, Math.ceil((labels.length * 62) / plotW));
    labels.forEach((label, i) => {
      if (i % every && i !== labels.length - 1) return;
      g.appendChild(text(truncate(label, 12), {
        class: 'axis-label', x: x(i), y: plotH + 18, 'text-anchor': 'middle',
      }));
    });

    svg.appendChild(g);
    return svg;
  }

  /* -------------------------------------------------------------------- pie */

  function pieChart({ labels, values, yName, width }) {
    const size = Math.min(260, width);
    const R = size / 2 - 34, cx = size / 2, cy = size / 2;
    const total = values.reduce((a, b) => a + b, 0) || 1;

    const svg = el('svg', { class: 'chart', width: size, height: size, viewBox: `0 0 ${size} ${size}`, role: 'img' });
    const surface = cssVar('--surface-1');

    let angle = -Math.PI / 2;
    values.forEach((v, i) => {
      const sweep = (v / total) * Math.PI * 2;
      const a0 = angle, a1 = angle + sweep;
      angle = a1;

      const large = sweep > Math.PI ? 1 : 0;
      const p0 = [cx + R * Math.cos(a0), cy + R * Math.sin(a0)];
      const p1 = [cx + R * Math.cos(a1), cy + R * Math.sin(a1)];
      // The 2px surface-coloured stroke IS the surface gap between slices.
      const slice = el('path', {
        d: `M${cx},${cy} L${p0[0]},${p0[1]} A${R},${R} 0 ${large} 1 ${p1[0]},${p1[1]} Z`,
        fill: cssVar(SERIES[i % SERIES.length]),
        stroke: surface,
        'stroke-width': 2,
      });
      const pct = ((v / total) * 100).toFixed(v / total < 0.1 ? 1 : 0);
      hoverable(slice, `${rowTip(labels[i], yName, v)}<div class="tip-key">${pct}% of total</div>`);
      svg.appendChild(slice);

      // Direct % label, only where the slice is wide enough to hold it.
      if (sweep > 0.35) {
        const mid = (a0 + a1) / 2;
        const lr = R * 0.68;
        svg.appendChild(text(`${pct}%`, {
          class: 'value-label',
          x: cx + lr * Math.cos(mid),
          y: cy + lr * Math.sin(mid) + 4,
          'text-anchor': 'middle',
          fill: '#fff',
        }));
      }
    });

    return svg;
  }

  /* ---------------------------------------------------------------- scatter */

  function scatterChart({ xs, ys, labels, xName, yName, width }) {
    const gutterL = Math.max(46, textWidth(fmtNum(Math.max(...ys))) + 16);
    const gutterR = 16, top = 12, bottom = 38;
    const height = 280;
    const plotW = Math.max(120, width - gutterL - gutterR);
    const plotH = height - top - bottom;

    const yScale = niceScale(Math.max(...ys, 0));
    const xScale = niceScale(Math.max(...xs, 0));
    const px = (v) => (v / (xScale.max || 1)) * plotW;
    const py = (v) => plotH - (v / (yScale.max || 1)) * plotH;

    const svg = el('svg', { class: 'chart', width, height, viewBox: `0 0 ${width} ${height}`, role: 'img' });
    const g = el('g', { transform: `translate(${gutterL},${top})` });

    for (const t of yScale.ticks) {
      g.appendChild(el('line', { class: 'grid-line', x1: 0, y1: py(t), x2: plotW, y2: py(t) }));
      g.appendChild(text(fmtNum(t), { class: 'axis-label', x: -9, y: py(t) + 4, 'text-anchor': 'end' }));
    }
    for (const t of xScale.ticks) {
      g.appendChild(text(fmtNum(t), { class: 'axis-label', x: px(t), y: plotH + 17, 'text-anchor': 'middle' }));
    }
    g.appendChild(el('line', { class: 'axis-line', x1: 0, y1: plotH, x2: plotW, y2: plotH }));

    const fill = cssVar(SERIES[0]);
    const surface = cssVar('--surface-1');
    xs.forEach((xv, i) => {
      g.appendChild(el('circle', {
        cx: px(xv), cy: py(ys[i]), r: 4.5, fill, stroke: surface, 'stroke-width': 2,
      }));
      const hit = el('circle', { cx: px(xv), cy: py(ys[i]), r: 13, fill: 'transparent' });
      hoverable(hit, `<div>${escapeHtml(labels[i] ?? '')}</div>
        <div><span class="tip-key">${escapeHtml(xName)}: </span><span class="tip-val">${fmtNum(xv)}</span></div>
        <div><span class="tip-key">${escapeHtml(yName)}: </span><span class="tip-val">${fmtNum(ys[i])}</span></div>`);
      g.appendChild(hit);
    });

    g.appendChild(text(xName, { class: 'axis-label', x: plotW / 2, y: plotH + 34, 'text-anchor': 'middle' }));
    svg.appendChild(g);
    return svg;
  }

  /* ----------------------------------------------------------------- legend */

  function legend(labels) {
    const wrap = document.createElement('div');
    wrap.className = 'legend';
    labels.forEach((label, i) => {
      const item = document.createElement('span');
      item.className = 'legend-item';
      const sw = document.createElement('span');
      sw.className = 'legend-swatch';
      sw.style.background = `var(${SERIES[i % SERIES.length]})`;
      item.append(sw, document.createTextNode(label));
      wrap.appendChild(item);
    });
    return wrap;
  }

  /* ------------------------------------------------------------------ entry */

  /**
   * Whether this spec can actually be drawn against this result set.
   *
   * The caller uses it to decide whether to offer a Chart tab at all. An empty
   * chart tab is worse than none: it reads as a broken page. The backend applies
   * the same rules, so this is a second line of defence rather than the only one.
   */
  function canRender(spec, columns, rows) {
    if (!rows || !rows.length || !spec) return false;
    if (spec.chart_type === 'table') return false;
    if (!spec.y || !columns.includes(spec.y)) return false;

    const ys = rows.map((r) => Number(r[spec.y]));
    if (!ys.every(Number.isFinite)) return false;

    if (spec.chart_type === 'scatter') {
      if (!spec.x || !columns.includes(spec.x)) return false;
      if (!rows.map((r) => Number(r[spec.x])).every(Number.isFinite)) return false;
    }
    return true;
  }

  /**
   * Render `chart_spec` against the result set.
   * Returns null when the data cannot support a chart, so the caller falls back
   * to the table — which always exists, so no value is ever gated behind a chart.
   */
  function render(spec, columns, rows, width) {
    if (!canRender(spec, columns, rows)) return null;
    const type = spec.chart_type;

    const xKey = spec.x && columns.includes(spec.x) ? spec.x : null;
    const yKey = spec.y;

    const frag = document.createDocumentFragment();
    const title = document.createElement('p');
    title.className = 'chart-title';
    title.textContent = xKey ? `${yKey} by ${xKey}` : yKey;
    frag.appendChild(title);

    const wrap = document.createElement('div');
    wrap.className = 'chart-wrap';

    let labels = rows.map((r) => (xKey ? String(r[xKey] ?? '') : ''));
    let values = rows.map((r) => (isNum(r[yKey]) ? r[yKey] : Number(r[yKey])));
    if (values.some((v) => !Number.isFinite(v))) return null;

    let note = '';

    if (type === 'pie') {
      // Part-to-whole reads at a glance only; past six slices it stops working.
      const pairs = labels.map((l, i) => [l, values[i]]).sort((a, b) => b[1] - a[1]);
      let shown = pairs;
      if (pairs.length > MAX_SLICES) {
        const head = pairs.slice(0, MAX_SLICES - 1);
        const tail = pairs.slice(MAX_SLICES - 1).reduce((a, p) => a + p[1], 0);
        shown = [...head, ['Other', tail]];
        note = `${pairs.length - (MAX_SLICES - 1)} smaller categories folded into “Other”. Full detail in the table.`;
      }
      labels = shown.map((p) => p[0]);
      values = shown.map((p) => p[1]);
      wrap.appendChild(pieChart({ labels, values, yName: yKey, width }));
      frag.appendChild(wrap);
      frag.appendChild(legend(labels));           // >=2 series always gets a legend
    } else if (type === 'scatter') {
      const xs = rows.map((r) => Number(r[xKey]));
      if (xs.some((v) => !Number.isFinite(v))) return null;
      wrap.appendChild(scatterChart({ xs, ys: values, labels, xName: xKey, yName: yKey, width }));
      frag.appendChild(wrap);
    } else if (type === 'line') {
      wrap.appendChild(lineChart({ labels, values, xName: xKey, yName: yKey, width }));
      frag.appendChild(wrap);
    } else {
      if (labels.length > MAX_BARS) {
        const pairs = labels.map((l, i) => [l, values[i]]).sort((a, b) => b[1] - a[1]).slice(0, MAX_BARS);
        labels = pairs.map((p) => p[0]);
        values = pairs.map((p) => p[1]);
        note = `Showing the top ${MAX_BARS} of ${rows.length} rows. All rows are in the table.`;
      }
      wrap.appendChild(barChart({ labels, values, xName: xKey, yName: yKey, width }));
      frag.appendChild(wrap);
    }

    if (note) {
      const p = document.createElement('p');
      p.className = 'row-note';
      p.textContent = note;
      frag.appendChild(p);
    }
    return frag;
  }

  return { render, canRender, fmtNum, isNum, escapeHtml };
})();
