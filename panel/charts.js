/* Token Ledger Custom High-DPI SVG Charts: Spline Area Chart & Interactive Sankey Flow */
(function () {
  const SVG_NS = 'http://www.w3.org/2000/svg';

  function el(tag, attrs, parent) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      node.setAttribute(k, String(v));
    }
    if (parent) parent.appendChild(node);
    return node;
  }

  function renderSpline(host, daily, fmtMoney, fmtTok, onHover) {
    host.innerHTML = '';
    if (!daily || !daily.length) return;
    const W = Math.max(320, host.clientWidth || 540);
    const H = 200;
    const padL = 46;
    const padR = 14;
    const padT = 16;
    const padB = 26;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const maxV = Math.max(0.05, ...daily.map((d) => d.usd || 0)) * 1.12;
    const svg = el('svg', { viewBox: `0 0 ${W} ${H}`, width: '100%', height: H }, host);

    // Gradient defs
    const defs = el('defs', {}, svg);
    const grad = el('linearGradient', { id: 'tlAreaGrad', x1: '0', y1: '0', x2: '0', y2: '1' }, defs);
    el('stop', { offset: '0%', 'stop-color': 'var(--accent)', 'stop-opacity': '0.38' }, grad);
    el('stop', { offset: '100%', 'stop-color': 'var(--accent)', 'stop-opacity': '0.0' }, grad);

    // Horizontal guide lines
    for (let i = 0; i <= 3; i++) {
      const y = padT + (plotH * i) / 3;
      const val = maxV * (1 - i / 3);
      el('line', {
        x1: padL, y1: y, x2: W - padR, y2: y,
        stroke: 'var(--border)', 'stroke-dasharray': i === 3 ? '' : '3 4',
      }, svg);
      const lbl = el('text', {
        x: padL - 7, y: y + 3.5, 'text-anchor': 'end',
        fill: 'var(--subtle)', 'font-size': '10', 'font-variant-numeric': 'tabular-nums',
      }, svg);
      lbl.textContent = fmtMoney(val);
    }

    const pts = daily.map((d, i) => ({
      x: padL + (daily.length > 1 ? (plotW * i) / (daily.length - 1) : plotW / 2),
      y: padT + plotH - ((d.usd || 0) / maxV) * plotH,
      d,
    }));

    // Smooth monotone-ish Catmull-Rom cubic Bezier path
    let lineD = `M ${pts[0].x.toFixed(1)} ${pts[0].y.toFixed(1)}`;
    for (let i = 0; i < pts.length - 1; i++) {
      const p0 = pts[Math.max(0, i - 1)];
      const p1 = pts[i];
      const p2 = pts[i + 1];
      const p3 = pts[Math.min(pts.length - 1, i + 2)];
      const cp1x = p1.x + (p2.x - p0.x) / 6;
      const cp1y = Math.max(padT, Math.min(padT + plotH, p1.y + (p2.y - p0.y) / 6));
      const cp2x = p2.x - (p3.x - p1.x) / 6;
      const cp2y = Math.max(padT, Math.min(padT + plotH, p2.y - (p3.y - p1.y) / 6));
      lineD += ` C ${cp1x.toFixed(1)} ${cp1y.toFixed(1)}, ${cp2x.toFixed(1)} ${cp2y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
    }
    const areaD = `${lineD} L ${pts[pts.length - 1].x.toFixed(1)} ${(padT + plotH).toFixed(1)} L ${pts[0].x.toFixed(1)} ${(padT + plotH).toFixed(1)} Z`;

    el('path', { d: areaD, fill: 'url(#tlAreaGrad)' }, svg);
    el('path', {
      d: lineD, fill: 'none', stroke: 'var(--accent)',
      'stroke-width': '2.2', 'stroke-linecap': 'round', 'stroke-linejoin': 'round',
    }, svg);

    // X-axis date labels (5 evenly spaced)
    const tickCount = Math.min(5, pts.length);
    for (let i = 0; i < tickCount; i++) {
      const idx = tickCount > 1 ? Math.round((i * (pts.length - 1)) / (tickCount - 1)) : 0;
      const p = pts[idx];
      const lbl = el('text', {
        x: p.x, y: H - 6, 'text-anchor': 'middle',
        fill: 'var(--subtle)', 'font-size': '10',
      }, svg);
      lbl.textContent = p.d.date.slice(5);
    }

    // Interactive hover guide & dot
    const guide = el('line', {
      x1: 0, y1: padT, x2: 0, y2: padT + plotH,
      stroke: 'var(--gold)', 'stroke-width': '1', 'stroke-dasharray': '3 3', opacity: '0',
    }, svg);
    const dot = el('circle', {
      cx: 0, cy: 0, r: 4.5, fill: 'var(--gold)', stroke: 'var(--card-solid)', 'stroke-width': '2', opacity: '0',
    }, svg);

    const overlay = el('rect', {
      x: padL, y: padT, width: plotW, height: plotH, fill: 'transparent', style: 'cursor:crosshair',
    }, svg);

    overlay.addEventListener('mousemove', (e) => {
      const rect = svg.getBoundingClientRect();
      const mx = ((e.clientX - rect.left) / rect.width) * W;
      let best = pts[0];
      let bestD = Infinity;
      for (const p of pts) {
        const d = Math.abs(p.x - mx);
        if (d < bestD) { bestD = d; best = p; }
      }
      guide.setAttribute('x1', best.x);
      guide.setAttribute('x2', best.x);
      guide.setAttribute('opacity', '0.75');
      dot.setAttribute('cx', best.x);
      dot.setAttribute('cy', best.y);
      dot.setAttribute('opacity', '1');
      if (onHover) {
        onHover(
          best.d.date,
          `${fmtMoney(best.d.usd)} · ${fmtTok(best.d.tokens)}${best.d.top_model ? ' · ' + best.d.top_model : ''}`,
          e.clientX,
          e.clientY
        );
      }
    });
    overlay.addEventListener('mouseleave', () => {
      guide.setAttribute('opacity', '0');
      dot.setAttribute('opacity', '0');
      if (onHover) onHover(null);
    });
  }

  function renderSankey(host, sankey, fmtMoney, onHover, emptyText) {
    host.innerHTML = '';
    const links = (sankey && sankey.links) || [];
    if (!links.length) {
      host.innerHTML = `<div class="empty">${emptyText || 'No flow data yet.'}</div>`;
      return;
    }

    const W = Math.max(460, host.clientWidth || 920);
    const H = 276;
    const padY = 16;
    const nodeW = 10;
    const colX = [12, Math.round(W * 0.45), W - 12 - nodeW];
    const palette = {
      a: '#38bdf8',
      m: '#a78bfa',
      p: '#f5c451',
    };

    // Compute totals per node
    const nodeTotals = new Map();
    const ensure = (id) => {
      if (!nodeTotals.has(id)) nodeTotals.set(id, { id, col: id[0], label: id.slice(2), inV: 0, outV: 0 });
      return nodeTotals.get(id);
    };
    for (const l of links) {
      ensure(l.source).outV += l.value;
      ensure(l.target).inV += l.value;
    }

    const cols = { a: [], m: [], p: [] };
    for (const n of nodeTotals.values()) {
      n.val = Math.max(n.inV, n.outV);
      if (cols[n.col]) cols[n.col].push(n);
    }
    for (const k of ['a', 'm', 'p']) {
      cols[k].sort((x, y) => y.val - x.val);
    }

    const availH = H - padY * 2;
    const gap = 10;
    const colIdx = { a: 0, m: 1, p: 2 };
    const layoutNodes = new Map();

    for (const k of ['a', 'm', 'p']) {
      const list = cols[k];
      if (!list.length) continue;
      const totalV = list.reduce((s, n) => s + n.val, 0) || 1;
      const usableH = Math.max(40, availH - gap * (list.length - 1));
      let y = padY;
      for (const n of list) {
        const h = Math.max(14, (n.val / totalV) * usableH);
        const rec = { ...n, x: colX[colIdx[k]], y, h, outOff: 0, inOff: 0 };
        layoutNodes.set(n.id, rec);
        y += h + gap;
      }
    }

    const svg = el('svg', { viewBox: `0 0 ${W} ${H}`, width: '100%', height: H }, host);
    const defs = el('defs', {}, svg);
    const linkEls = [];

    links.forEach((l, idx) => {
      const src = layoutNodes.get(l.source);
      const dst = layoutNodes.get(l.target);
      if (!src || !dst) return;
      const sh = Math.max(2, (l.value / src.val) * src.h);
      const dh = Math.max(2, (l.value / dst.val) * dst.h);
      const sy0 = src.y + src.outOff;
      const dy0 = dst.y + dst.inOff;
      src.outOff += sh;
      dst.inOff += dh;

      const x0 = src.x + nodeW;
      const x1 = dst.x;
      const cx = (x0 + x1) * 0.5;
      const d = [
        `M ${x0} ${sy0}`,
        `C ${cx} ${sy0}, ${cx} ${dy0}, ${x1} ${dy0}`,
        `L ${x1} ${dy0 + dh}`,
        `C ${cx} ${dy0 + dh}, ${cx} ${sy0 + sh}, ${x0} ${sy0 + sh}`,
        'Z',
      ].join(' ');

      const gid = `tlSankeyG${idx}`;
      const lg = el('linearGradient', { id: gid, x1: '0%', y1: '0%', x2: '100%', y2: '0%' }, defs);
      el('stop', { offset: '0%', 'stop-color': palette[src.col] || '#38bdf8', 'stop-opacity': '0.42' }, lg);
      el('stop', { offset: '100%', 'stop-color': palette[dst.col] || '#f5c451', 'stop-opacity': '0.42' }, lg);

      const path = el('path', {
        d, fill: `url(#${gid})`, style: 'transition:opacity .15s ease;cursor:pointer',
      }, svg);
      path.dataset.src = l.source;
      path.dataset.dst = l.target;
      linkEls.push(path);

      path.addEventListener('mousemove', (e) => {
        linkEls.forEach((p) => (p.style.opacity = p === path ? '1' : '0.18'));
        if (onHover) onHover(`${src.label} → ${dst.label}`, fmtMoney(l.value), e.clientX, e.clientY);
      });
      path.addEventListener('mouseleave', () => {
        linkEls.forEach((p) => (p.style.opacity = '1'));
        if (onHover) onHover(null);
      });
    });

    // Draw nodes + crisp labels
    for (const n of layoutNodes.values()) {
      const col = palette[n.col] || '#38bdf8';
      const rect = el('rect', {
        x: n.x, y: n.y, width: nodeW, height: n.h, rx: 4, fill: col, style: 'cursor:pointer',
      }, svg);
      rect.addEventListener('mouseenter', (e) => {
        linkEls.forEach((p) => {
          const hit = p.dataset.src === n.id || p.dataset.dst === n.id;
          p.style.opacity = hit ? '1' : '0.15';
        });
        if (onHover) onHover(n.label, fmtMoney(n.val), e.clientX, e.clientY);
      });
      rect.addEventListener('mouseleave', () => {
        linkEls.forEach((p) => (p.style.opacity = '1'));
        if (onHover) onHover(null);
      });

      const isRight = n.col === 'p';
      const tx = isRight ? n.x - 8 : n.x + nodeW + 8;
      const anchor = isRight ? 'end' : 'start';
      const label = el('text', {
        x: tx, y: n.y + n.h / 2 + 4, 'text-anchor': anchor,
        fill: 'var(--text)', 'font-size': '11.5', 'font-weight': '500',
      }, svg);
      label.textContent = `${n.label} (${fmtMoney(n.val)})`;
    }
  }

  window.TokenLedgerCharts = { renderSpline, renderSankey };
})();
