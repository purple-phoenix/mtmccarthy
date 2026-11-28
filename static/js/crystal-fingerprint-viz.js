// Crystal Fingerprint Threshold Explorer
// A simulated room of Bluetooth LE devices, placed by crystal offset (ppm) and
// modulation index. Some devices change address during the session. A matcher
// links an old address to a new one when the two sit within a threshold
// (in combined sigma) on both measures together.
//
// Everything here is SYNTHETIC and seeded: no real device, recording or
// address is involved. Because the room is simulated we know which links are
// right, which the real page never can. The viz shows both sides:
//   - how many true address changes the threshold links
//   - how many pairs of addresses heard at the same time (which must be two
//     transmitters, the "free negatives") fall inside the threshold by chance
(function () {
  // CORE-START ────────────────────────────────────────────────────────────────
  const SEED = 33;
  const SESSION = 900;        // seconds, a 15 minute session
  const SILENT_WINDOW = 30;   // a new address must start within 30 s of the old one stopping
  const MIN_PACKETS = 10;     // fewer packets than this is no measurement
  const PPM_NOISE = 0.18;     // per-packet offset noise, ppm
  const INDEX_NOISE = 0.007;  // per-packet modulation index noise

  function mulberry32(a) {
    return function () {
      a |= 0; a = (a + 0x6D2B79F5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function buildRoom(seed) {
    const rand = mulberry32(seed);
    const gauss = () => {
      const u = Math.max(rand(), 1e-12), v = rand();
      return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v);
    };
    const between = (lo, hi) => lo + rand() * (hi - lo);

    // ── Physical devices ───────────────────────────────────────────────────────
    const devices = [];
    const addDevice = (maker, ppm, index, opts) => {
      devices.push(Object.assign({
        id: devices.length, maker, ppm, index,
        drift: gauss() * 0.05,       // ppm of drift over the whole session
        rate: between(0.5, 1.6),     // packets per second
        rotates: true, swaps: 1, twin: false,
      }, opts || {}));
    };
    // A crowd of same-model phones: crystals cut close together.
    for (let i = 0; i < 7; i++) {
      addDevice('A', -3.48 + between(0, 0.4), 0.5 + gauss() * 0.0016, i === 0 ? { twin: true } : {});
    }
    // The rest of the room.
    addDevice('A', 2.9 + gauss() * 0.1, 0.4981, { swaps: 2 });
    addDevice('A', 4.7 + gauss() * 0.1, 0.4975, { drift: 0.7 });  // warming up fast
    addDevice('A', -0.85 + gauss() * 0.1, 0.501, { drift: -0.4 });
    addDevice('B', -0.1 + gauss() * 0.1, 0.5004, { swaps: 2 });
    addDevice('B', -6.2 + gauss() * 0.1, 0.4962, {});
    addDevice('B', -10.9, 0.4977, { rotates: false, rate: 4 });   // fixed address
    addDevice('B', -1.7, 0.5014, { rotates: false, rate: 4 });    // fixed address

    // ── Addresses: each device's life cut into segments at its swap times ──────
    const addresses = [];
    const addAddress = (dev, start, end, changeable) => {
      addresses.push({ id: addresses.length, dev: dev.id, maker: dev.maker, start, end, changeable });
    };
    let crowdSwap = null;
    for (const dev of devices) {
      if (!dev.rotates) { addAddress(dev, 0, SESSION, false); continue; }
      const times = [];
      for (let s = 0; s < dev.swaps; s++) times.push(between(130, 770));
      times.sort((p, q) => p - q);
      if (times.length === 2 && times[1] - times[0] < 120) times[1] = times[0] + 120;
      // Two phones in the crowd change address within seconds of each other:
      // the case where one new address can fit two old ones.
      if (dev.id === 2) crowdSwap = times[0];
      if (dev.id === 3 && crowdSwap !== null) times[0] = crowdSwap + 6;
      let from = 0;
      for (const t of times) { addAddress(dev, from, t, true); from = t + 1; }
      addAddress(dev, from, SESSION, true);
      // One phone advertises under a second address the whole time.
      if (dev.twin) addAddress(dev, 0, SESSION, true);
    }

    // ── Measurements: mean and sigma of an address over a time window ──────────
    const measure = (addr, t0, t1) => {
      const dev = devices[addr.dev];
      const n = Math.floor((t1 - t0) * dev.rate);
      if (n < MIN_PACKETS) return null;
      const mid = (t0 + t1) / 2;
      const sp = PPM_NOISE / Math.sqrt(n), si = INDEX_NOISE / Math.sqrt(n);
      return {
        ppm: dev.ppm + dev.drift * (mid / SESSION) + gauss() * sp,
        index: dev.index + gauss() * si,
        sp, si,
      };
    };
    const separation = (m1, m2) => {
      if (!m1 || !m2) return Infinity;
      return Math.hypot(
        (m1.ppm - m2.ppm) / Math.hypot(m1.sp, m2.sp),
        (m1.index - m2.index) / Math.hypot(m1.si, m2.si)
      );
    };

    for (const a of addresses) a.life = measure(a, a.start, a.end);

    // ── Swap candidates: an old address stops, a new one starts soon after ─────
    // sep.minute compares the minute either side of the swap; sep.life compares
    // each address's whole life (where drift has had time to grow).
    const swaps = [];
    for (const fresh of addresses) {
      if (fresh.start === 0 || !fresh.changeable) continue;
      for (const old of addresses) {
        if (old.id === fresh.id || old.maker !== fresh.maker || !old.changeable) continue;
        if (old.end >= SESSION) continue;
        const gap = fresh.start - old.end;
        if (gap < -2 || gap > SILENT_WINDOW) continue;
        swaps.push({
          from: old.id, to: fresh.id, same: old.dev === fresh.dev,
          sep: {
            minute: separation(
              measure(old, Math.max(old.start, old.end - 60), old.end),
              measure(fresh, fresh.start, Math.min(fresh.end, fresh.start + 60))
            ),
            life: separation(old.life, fresh.life),
          },
        });
      }
    }

    // ── Free negatives: changeable addresses of one maker heard together ───────
    const pairs = [];
    for (let i = 0; i < addresses.length; i++) {
      for (let j = i + 1; j < addresses.length; j++) {
        const p = addresses[i], q = addresses[j];
        if (p.maker !== q.maker || !p.changeable || !q.changeable) continue;
        const t0 = Math.max(p.start, q.start), t1 = Math.min(p.end, q.end);
        if (t1 - t0 < 10) continue;
        const m0 = Math.max(t0, t1 - 60);
        pairs.push({
          from: p.id, to: q.id, same: p.dev === q.dev,
          sep: {
            minute: separation(measure(p, m0, t1), measure(q, m0, t1)),
            life: separation(measure(p, t0, t1), measure(q, t0, t1)),
          },
        });
      }
    }
    return { devices, addresses, swaps, pairs };
  }

  function tally(room, mode, threshold) {
    const hit = (x) => x.sep[mode] <= threshold;
    const trueSwaps = room.swaps.filter((s) => s.same);
    const linked = trueSwaps.filter(hit);
    const wrong = room.swaps.filter((s) => !s.same && hit(s));
    const chance = room.pairs.filter(hit);
    return {
      trueTotal: trueSwaps.length, linked, wrong,
      pairTotal: room.pairs.length, chance,
      chanceSame: chance.filter((p) => p.same).length,
    };
  }
  // CORE-END ──────────────────────────────────────────────────────────────────

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { buildRoom, tally, SEED };
    return;
  }

  const container = document.getElementById('crystal-fingerprint-viz');
  if (!container) return;

  const ROOM = buildRoom(SEED);
  const state = { threshold: 2, mode: 'minute' };

  // ── Palette ──────────────────────────────────────────────────────────────────
  const INK = '#14213a';       // the plot's background, a radio scope at night
  const DOT = '#e3eaf6';
  const TEAL = '#58d6c2';      // a true address change, linked
  const CORAL = '#ff8a75';     // a link to the wrong device
  const AMBER = '#f5b84a';     // two addresses heard together that match by chance
  const TEAL_DARK = '#0b7d6e';
  const AMBER_DARK = '#9a6200';
  const CORAL_DARK = '#c2412c';
  const TEXT = '#1f2937';
  const MUTED = '#4b5563';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  function svgEl(name, attrs, text) {
    const node = document.createElementNS(SVG_NS, name);
    for (const k in attrs) node.setAttribute(k, attrs[k]);
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function el(tag, css, text) {
    const node = document.createElement(tag);
    if (css) node.style.cssText = css;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // ── Skeleton (built once, so the slider keeps focus while you drag) ──────────
  const panel = el('div', 'font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:' + TEXT + ';');

  const notice = el('p',
    'margin:0 0 16px;padding:10px 14px;border-left:4px solid ' + AMBER_DARK + ';background:#fff8e8;font-size:14px;line-height:1.5;color:' + TEXT + ';',
    'Simulated data. This room is generated from a fixed seed, so it is the same on every visit. No real device or recording is shown.');
  panel.appendChild(notice);

  const controls = el('div', 'display:flex;flex-wrap:wrap;gap:16px 32px;align-items:flex-end;margin-bottom:18px;');

  const sliderWrap = el('div', 'flex:1 1 260px;min-width:0;');
  const sliderLabel = el('label', 'display:block;font-size:15px;font-weight:600;margin-bottom:6px;');
  sliderLabel.setAttribute('for', 'crystal-threshold');
  const slider = el('input', 'width:100%;height:28px;accent-color:#6d4bd8;cursor:pointer;');
  slider.type = 'range';
  slider.id = 'crystal-threshold';
  slider.min = '0.5'; slider.max = '6'; slider.step = '0.1'; slider.value = String(state.threshold);
  const sliderHint = el('div', 'display:flex;justify-content:space-between;font-size:13px;color:' + MUTED + ';',
    '');
  sliderHint.appendChild(el('span', '', 'strict (0.5)'));
  sliderHint.appendChild(el('span', '', 'loose (6)'));
  sliderWrap.appendChild(sliderLabel);
  sliderWrap.appendChild(slider);
  sliderWrap.appendChild(sliderHint);
  controls.appendChild(sliderWrap);

  const modeSet = el('fieldset', 'flex:1 1 260px;min-width:0;border:0;padding:0;margin:0;');
  modeSet.appendChild(el('legend', 'font-size:15px;font-weight:600;margin-bottom:6px;padding:0;', 'What the matcher compares'));
  [['minute', 'The minute either side of a swap'], ['life', 'Each address over its whole life']].forEach(([value, text]) => {
    const row = el('label', 'display:flex;align-items:center;gap:8px;font-size:15px;line-height:1.4;padding:3px 0;cursor:pointer;');
    const radio = el('input', 'width:18px;height:18px;accent-color:#6d4bd8;flex:none;');
    radio.type = 'radio'; radio.name = 'crystal-mode'; radio.value = value;
    radio.checked = value === state.mode;
    radio.addEventListener('change', () => { state.mode = value; update(); });
    row.appendChild(radio);
    row.appendChild(el('span', '', text));
    modeSet.appendChild(row);
  });
  controls.appendChild(modeSet);
  panel.appendChild(controls);

  const stats = el('div', 'display:flex;flex-wrap:wrap;gap:12px 28px;margin-bottom:16px;');
  stats.setAttribute('role', 'status');
  stats.setAttribute('aria-live', 'polite');
  panel.appendChild(stats);

  const roomTitle = el('p', 'margin:0 0 6px;font-size:14px;font-weight:600;', 'The whole room: one dot per address');
  const roomPlot = el('div', '');
  const crowdTitle = el('p', 'margin:14px 0 6px;font-size:14px;font-weight:600;', 'Zoomed in: the crowd of same-model phones near -3.3 ppm');
  const crowdPlot = el('div', '');
  const curveTitle = el('p', 'margin:18px 0 6px;font-size:14px;font-weight:600;', 'Both rates across every threshold');
  const curvePlot = el('div', '');
  [roomTitle, roomPlot, crowdTitle, crowdPlot, curveTitle, curvePlot].forEach((n) => panel.appendChild(n));

  panel.appendChild(el('p', 'margin:14px 0 0;font-size:13px;line-height:1.55;color:' + MUTED + ';',
    'Hollow dots are addresses that change, filled dots are fixed ones. In the simulation we know which dots are the same phone. On a real receiver nobody does, which is why the pairs heard together are the only labels there are.'));

  container.appendChild(panel);

  // ── Stats, which double as the legend ────────────────────────────────────────
  function statBlock(color, dash, figure, label, detail) {
    const block = el('div', 'flex:1 1 170px;min-width:0;');
    const key = svgEl('svg', { width: 36, height: 8, 'aria-hidden': 'true' });
    key.appendChild(svgEl('line', { x1: 0, y1: 4, x2: 36, y2: 4, stroke: color, 'stroke-width': 3, 'stroke-dasharray': dash }));
    block.appendChild(key);
    block.appendChild(el('div', 'font-size:26px;font-weight:700;line-height:1.2;font-variant-numeric:tabular-nums;', figure));
    block.appendChild(el('div', 'font-size:14px;line-height:1.4;', label));
    if (detail) block.appendChild(el('div', 'font-size:13px;line-height:1.4;color:' + MUTED + ';', detail));
    return block;
  }

  function percent(part, whole) {
    return whole ? (100 * part / whole).toFixed(part / whole < 0.1 ? 1 : 0) + '%' : '0%';
  }

  // ── Scatter plot ─────────────────────────────────────────────────────────────
  function drawScatter(host, t, xMin, xMax, ticks, height, label) {
    const width = Math.max(280, host.clientWidth || 640);
    const pad = { l: 52, r: 14, t: 30, b: 34 };
    const yMin = 0.4945, yMax = 0.5055;
    const X = (v) => pad.l + (v - xMin) / (xMax - xMin) * (width - pad.l - pad.r);
    const Y = (v) => height - pad.b - (v - yMin) / (yMax - yMin) * (height - pad.t - pad.b);
    const svg = svgEl('svg', { width, height, viewBox: '0 0 ' + width + ' ' + height, role: 'img', 'aria-label': label });
    svg.style.cssText = 'display:block;max-width:100%;border-radius:10px;background:' + INK + ';';
    const clipId = host === roomPlot ? 'crystal-clip-room' : 'crystal-clip-crowd';
    const defs = svgEl('defs', {});
    const clip = svgEl('clipPath', { id: clipId });
    clip.appendChild(svgEl('rect', { x: pad.l, y: pad.t, width: width - pad.l - pad.r, height: height - pad.t - pad.b }));
    defs.appendChild(clip);
    svg.appendChild(defs);

    for (const tick of ticks) {
      svg.appendChild(svgEl('line', { x1: X(tick), y1: pad.t, x2: X(tick), y2: height - pad.b, stroke: 'rgba(255,255,255,0.10)' }));
      svg.appendChild(svgEl('text', { x: X(tick), y: height - pad.b + 15, fill: '#c3cee0', 'font-size': 12, 'text-anchor': 'middle' },
        (tick > 0 ? '+' : '') + tick));
    }
    svg.appendChild(svgEl('text', { x: width - pad.r, y: height - 4, fill: '#c3cee0', 'font-size': 12, 'text-anchor': 'end' }, 'crystal offset, ppm'));
    for (const tick of [0.496, 0.5, 0.504]) {
      svg.appendChild(svgEl('line', { x1: pad.l, y1: Y(tick), x2: width - pad.r, y2: Y(tick), stroke: 'rgba(255,255,255,0.10)' }));
      svg.appendChild(svgEl('text', { x: pad.l - 6, y: Y(tick) + 4, fill: '#c3cee0', 'font-size': 12, 'text-anchor': 'end' }, tick.toFixed(3)));
    }
    svg.appendChild(svgEl('text', { x: 10, y: 18, fill: '#c3cee0', 'font-size': 12 }, 'modulation index'));

    const layer = svgEl('g', { 'clip-path': 'url(#' + clipId + ')' });
    const pos = (id) => { const m = ROOM.addresses[id].life; return m ? [X(m.ppm), Y(m.index)] : null; };
    const link = (item, color, dash, w) => {
      const a = pos(item.from), b = pos(item.to);
      if (!a || !b) return;
      layer.appendChild(svgEl('line', { x1: a[0], y1: a[1], x2: b[0], y2: b[1], stroke: color, 'stroke-width': w, 'stroke-dasharray': dash, 'stroke-linecap': 'round' }));
    };
    t.chance.forEach((p) => link(p, AMBER, '', 1.5));
    t.wrong.forEach((s) => link(s, CORAL, '3 4', 3));
    t.linked.forEach((s) => link(s, TEAL, '7 5', 2.5));
    for (const a of ROOM.addresses) {
      const p = pos(a.id);
      if (!p) continue;
      layer.appendChild(svgEl('circle', {
        cx: p[0], cy: p[1], r: 4.5,
        fill: a.changeable ? INK : DOT, stroke: DOT, 'stroke-width': 1.6,
      }));
    }
    svg.appendChild(layer);
    host.innerHTML = '';
    host.appendChild(svg);
  }

  // ── Rate curves across all thresholds ────────────────────────────────────────
  function drawCurves(host) {
    const width = Math.max(280, host.clientWidth || 640);
    const height = 190;
    const pad = { l: 44, r: 14, t: 14, b: 34 };
    const X = (v) => pad.l + (v - 0.5) / 5.5 * (width - pad.l - pad.r);
    const Y = (v) => height - pad.b - v * (height - pad.t - pad.b);
    const svg = svgEl('svg', {
      width, height, viewBox: '0 0 ' + width + ' ' + height, role: 'img',
      'aria-label': 'Line chart: as the threshold loosens from 0.5 to 6 sigma, the share of true address changes linked rises, and so does the share of pairs heard together that match by chance.',
    });
    svg.style.cssText = 'display:block;max-width:100%;border-radius:10px;background:#ffffff;border:1px solid #e5e7eb;';
    for (const tick of [0, 0.5, 1]) {
      svg.appendChild(svgEl('line', { x1: pad.l, y1: Y(tick), x2: width - pad.r, y2: Y(tick), stroke: '#e5e7eb' }));
      svg.appendChild(svgEl('text', { x: pad.l - 6, y: Y(tick) + 4, fill: MUTED, 'font-size': 12, 'text-anchor': 'end' }, tick * 100 + '%'));
    }
    for (const tick of [1, 2, 3, 4, 5, 6]) {
      svg.appendChild(svgEl('text', { x: X(tick), y: height - pad.b + 15, fill: MUTED, 'font-size': 12, 'text-anchor': 'middle' }, tick));
    }
    svg.appendChild(svgEl('text', { x: width - pad.r, y: height - 4, fill: MUTED, 'font-size': 12, 'text-anchor': 'end' }, 'threshold, sigma'));

    let recall = '', chance = '';
    for (let i = 5; i <= 60; i++) {
      const thr = i / 10;
      const t = tally(ROOM, state.mode, thr);
      const cmd = i === 5 ? 'M' : 'L';
      recall += cmd + X(thr).toFixed(1) + ' ' + Y(t.linked.length / t.trueTotal).toFixed(1);
      chance += cmd + X(thr).toFixed(1) + ' ' + Y(t.chance.length / t.pairTotal).toFixed(1);
    }
    svg.appendChild(svgEl('path', { d: recall, fill: 'none', stroke: TEAL_DARK, 'stroke-width': 2.5, 'stroke-dasharray': '7 5' }));
    svg.appendChild(svgEl('path', { d: chance, fill: 'none', stroke: AMBER_DARK, 'stroke-width': 2.5 }));

    const now = tally(ROOM, state.mode, state.threshold);
    const x = X(state.threshold);
    svg.appendChild(svgEl('line', { x1: x, y1: pad.t, x2: x, y2: height - pad.b, stroke: '#6d4bd8', 'stroke-width': 1.5 }));
    svg.appendChild(svgEl('circle', { cx: x, cy: Y(now.linked.length / now.trueTotal), r: 5, fill: TEAL_DARK }));
    svg.appendChild(svgEl('circle', { cx: x, cy: Y(now.chance.length / now.pairTotal), r: 5, fill: AMBER_DARK }));

    const end = tally(ROOM, state.mode, 6);
    const recallY = Y(end.linked.length / end.trueTotal), chanceY = Y(end.chance.length / end.pairTotal);
    svg.appendChild(svgEl('text', { x: width - pad.r - 4, y: recallY > pad.t + 24 ? recallY - 9 : recallY + 20, fill: TEAL_DARK, 'font-size': 12, 'font-weight': 600, 'text-anchor': 'end', stroke: '#ffffff', 'stroke-width': 4, 'paint-order': 'stroke' }, 'true changes linked'));
    svg.appendChild(svgEl('text', { x: width - pad.r - 4, y: chanceY - 8, fill: AMBER_DARK, 'font-size': 12, 'font-weight': 600, 'text-anchor': 'end', stroke: '#ffffff', 'stroke-width': 4, 'paint-order': 'stroke' }, 'chance matches'));
    host.innerHTML = '';
    host.appendChild(svg);
  }

  // ── Update ───────────────────────────────────────────────────────────────────
  function update() {
    const t = tally(ROOM, state.mode, state.threshold);
    const thr = state.threshold.toFixed(1);
    sliderLabel.textContent = 'Match threshold: ' + thr + ' sigma';
    slider.setAttribute('aria-valuetext', thr + ' sigma');

    stats.innerHTML = '';
    stats.appendChild(statBlock(TEAL_DARK, '7 5', t.linked.length + ' of ' + t.trueTotal,
      'true address changes linked',
      t.linked.length < t.trueTotal ? (t.trueTotal - t.linked.length) + ' missed at this threshold' : 'none missed'));
    stats.appendChild(statBlock(AMBER_DARK, '', t.chance.length + ' of ' + t.pairTotal,
      'pairs heard together that match (' + percent(t.chance.length, t.pairTotal) + ')',
      t.chanceSame ? (t.chanceSame === 1 ? '1 of them is' : t.chanceSame + ' of them are') + ' one phone using two addresses: mislabelled negatives' : (t.chance.length ? 'all of them are two different devices' : 'none at this threshold')));
    stats.appendChild(statBlock(CORAL_DARK, '3 4', String(t.wrong.length),
      t.wrong.length === 1 ? 'link to the wrong device' : 'links to the wrong device',
      'a new address tied to another phone’s old one'));

    const summary = t.linked.length + ' of ' + t.trueTotal + ' true address changes linked, ' +
      t.chance.length + ' of ' + t.pairTotal + ' pairs heard together match by chance, ' +
      t.wrong.length + ' wrong links, at a threshold of ' + thr + ' sigma.';
    drawScatter(roomPlot, t, -12, 6.5, [-10, -5, 0, 5], 200,
      'Scatter plot of every simulated address by crystal offset and modulation index. ' + summary);
    drawScatter(crowdPlot, t, -3.56, -3.02, [-3.5, -3.4, -3.3, -3.2, -3.1], 250,
      'The same plot zoomed in on a crowd of same-model phones between -3.5 and -3.1 ppm. ' + summary);
    drawCurves(curvePlot);
  }

  slider.addEventListener('input', () => { state.threshold = parseFloat(slider.value); update(); });
  let resizeTimer = null;
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(update, 120);
  });
  update();
})();
