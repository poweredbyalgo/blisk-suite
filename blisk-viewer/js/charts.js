/* blisk-viewer 二维图表：Canvas 2D，零依赖。
 *   campbell  坎贝尔图（模态分支 + EO 射线 + 工作带 + 共振交点）
 *   fsm       频率分离裕度条形图
 *   stress    各工况评定应力柱状图（对比许用）
 */
(function (NS) {
  'use strict';

  const FONT = '"Microsoft YaHei","Segoe UI",sans-serif';
  const MONO = '"Cascadia Mono",Consolas,monospace';
  const C = {
    bg: '#0d141d',
    grid: '#1c2735',
    gridStrong: '#27384c',
    axis: '#8c9db3',
    text: '#c9d7e8',
    dim: '#66788f',
    band: 'rgba(74,163,255,0.10)',
    bandEdge: 'rgba(74,163,255,0.55)',
    rated: 'rgba(243,181,67,0.85)',
    eo: 'rgba(150,168,190,0.55)',
    dot: '#9fb3c9',
    hot: '#ff6b6b',
    good: '#5ad1a0',
    bar1: '#4aa3ff',
    bar2: '#f3b543',
    allow: '#ff6b6b'
  };

  /* 统一画布初始化（按 DPR 放大，CSS 高度固定为属性 height） */
  function prep(canvas) {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const cssH = parseFloat(canvas.getAttribute('height')) || 220;
    const cssW = Math.max(260, canvas.clientWidth || 320);
    canvas.style.height = cssH + 'px';
    const wpx = Math.round(cssW * dpr), hpx = Math.round(cssH * dpr);
    if (canvas.width !== wpx || canvas.height !== hpx) {
      canvas.width = wpx;
      canvas.height = hpx;
    }
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);
    ctx.fillStyle = C.bg;
    ctx.fillRect(0, 0, cssW, cssH);
    return { ctx: ctx, w: cssW, h: cssH };
  }

  function fmt(v, n) {
    if (v === null || v === undefined || !isFinite(v)) return '—';
    const d = (n === undefined) ? 1 : n;
    return Number(v).toFixed(d);
  }

  function niceMax(v) {
    if (!(v > 0)) return 1;
    const p = Math.pow(10, Math.floor(Math.log10(v)));
    const m = v / p;
    const step = m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10;
    return step * p;
  }

  function line(ctx, x0, y0, x1, y1, color, width, dash) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = width || 1;
    if (dash) ctx.setLineDash(dash);
    ctx.beginPath();
    ctx.moveTo(x0, y0);
    ctx.lineTo(x1, y1);
    ctx.stroke();
    ctx.restore();
  }

  function ndColor(nd, ndMax) {
    const t = ndMax > 0 ? nd / ndMax : 0;
    return 'hsl(' + Math.round(205 - t * 190) + ',72%,64%)';
  }

  /* ============================================================ 坎贝尔图 */
  function campbell(canvas, chart) {
    const { ctx, w, h } = prep(canvas);
    if (!chart) return;
    const pad = { l: 56, r: 76, t: 26, b: 38 };
    const iw = w - pad.l - pad.r, ih = h - pad.t - pad.b;
    const rated = chart.rpm_rated || 0;
    const band = chart.band || [rated * 0.95, rated * 1.05];
    const branches = chart.branches || [];
    const excs = chart.excitations || [];
    const crossings = chart.crossings || [];

    let xmax = Math.max(band[1] * 1.22, rated * 1.35, 1);
    crossings.forEach(function (c) {
      if (c.rpm && c.rpm < rated * 3) xmax = Math.max(xmax, c.rpm * 1.08);
    });
    xmax = niceMax(xmax);

    let ymax = 0;
    branches.forEach(function (b) { ymax = Math.max(ymax, branchFreq(b, xmax)); });
    if (excs.length) {
      const eoMax = Math.max.apply(null, excs.map(function (e) { return e.eo; }));
      ymax = Math.max(ymax, eoMax * xmax / 60);
    }
    ymax = niceMax(ymax * 1.04) || 1;

    const X = function (rpm) { return pad.l + (rpm / xmax) * iw; };
    const Y = function (f) { return pad.t + ih - (f / ymax) * ih; };

    canvas.__map = function (mx, my) {
      const rpm = ((mx - pad.l) / iw) * xmax;
      const f = ((pad.t + ih - my) / ih) * ymax;
      if (mx < pad.l || mx > pad.l + iw) return null;
      return { rpm: rpm, f: f };
    };

    /* 网格 + 刻度 */
    const nx = 6, ny = 5;
    ctx.font = '10.5px ' + MONO;
    ctx.fillStyle = C.dim;
    for (let i = 0; i <= nx; i++) {
      const x = pad.l + (iw * i) / nx;
      line(ctx, x, pad.t, x, pad.t + ih, i === 0 ? C.gridStrong : C.grid, 1);
      ctx.textAlign = 'center';
      ctx.fillText(fmt(xmax * i / nx / 1000, 0) + 'k', x, pad.t + ih + 14);
    }
    for (let j = 0; j <= ny; j++) {
      const y = pad.t + (ih * j) / ny;
      line(ctx, pad.l, y, pad.l + iw, y, j === ny ? C.gridStrong : C.grid, 1);
      ctx.textAlign = 'right';
      ctx.fillText(fmt(ymax * (ny - j) / ny / 1000, 1) + 'k', pad.l - 8, y + 3);
    }
    ctx.textAlign = 'left';
    ctx.fillStyle = C.axis;
    ctx.font = '11px ' + FONT;
    ctx.fillText('转速 / (r·min⁻¹)', pad.l + iw / 2 - 34, h - 8);
    ctx.save();
    ctx.translate(12, pad.t + ih / 2 + 26);
    ctx.rotate(-Math.PI / 2);
    ctx.fillText('固有频率 / Hz', 0, 0);
    ctx.restore();

    /* 工作转速带 */
    const bx0 = X(band[0]), bx1 = X(band[1]);
    ctx.fillStyle = C.band;
    ctx.fillRect(bx0, pad.t, Math.max(1, bx1 - bx0), ih);
    line(ctx, bx0, pad.t, bx0, pad.t + ih, C.bandEdge, 1, [4, 3]);
    line(ctx, bx1, pad.t, bx1, pad.t + ih, C.bandEdge, 1, [4, 3]);
    ctx.fillStyle = C.bandEdge;
    ctx.font = '10px ' + MONO;
    ctx.textAlign = 'center';
    ctx.fillText('工作带', (bx0 + bx1) / 2, pad.t - 8);

    /* 额定转速 */
    line(ctx, X(rated), pad.t, X(rated), pad.t + ih, C.rated, 1.2, [6, 4]);
    ctx.fillStyle = C.rated;
    ctx.textAlign = 'left';
    ctx.fillText('额定 ' + fmt(rated, 0), X(rated) + 4, pad.t + 12);

    /* EO 射线：f = EO·rpm/60 */
    const eoMax = excs.length ? Math.max.apply(null, excs.map(function (e) { return e.eo; })) : 0;
    ctx.font = '9.5px ' + MONO;
    excs.forEach(function (e) {
      const fEnd = e.eo * xmax / 60;
      if (fEnd > ymax * 1.02) return;          /* 超出画幅的射线不画 */
      line(ctx, X(0), Y(0), X(xmax), Y(fEnd), C.eo, 1);
      ctx.fillStyle = C.dim;
      ctx.textAlign = 'left';
      ctx.fillText('EO' + e.eo, pad.l + iw + 5, Math.min(pad.t + ih - 2, Y(fEnd)) + 3);
    });

    /* 模态分支 f² = f0² + slope·ω² */
    const ndMax = chart.nd_used || 0;
    const showLabel = branches.length <= 26;
    branches.forEach(function (b) {
      ctx.beginPath();
      for (let i = 0; i <= 60; i++) {
        const rpm = (xmax * i) / 60;
        const f = branchFreq(b, rpm);
        const x = X(rpm), y = Y(f);
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }
      ctx.strokeStyle = ndColor(b.nd, ndMax);
      ctx.lineWidth = 1.5;
      ctx.globalAlpha = 0.92;
      ctx.stroke();
      ctx.globalAlpha = 1;
      if (showLabel) {
        const y = Y(branchFreq(b, rated));
        if (y > pad.t + 8 && y < pad.t + ih - 4) {
          ctx.fillStyle = ndColor(b.nd, ndMax);
          ctx.font = '9px ' + MONO;
          ctx.textAlign = 'right';
          ctx.fillText('ND' + b.nd, X(rated) - 4, y + 3);
        }
      }
    });

    /* 共振交点 */
    crossings.forEach(function (c) {
      if (!c.rpm || c.rpm > xmax || !c.f) return;
      const x = X(c.rpm), y = Y(c.f);
      const hot = c.in_band;
      ctx.beginPath();
      ctx.arc(x, y, hot ? 4.4 : 3, 0, Math.PI * 2);
      ctx.fillStyle = hot ? C.hot : C.dot;
      ctx.fill();
      if (hot) {
        ctx.beginPath();
        ctx.arc(x, y, 7.5, 0, Math.PI * 2);
        ctx.strokeStyle = 'rgba(255,107,107,0.55)';
        ctx.lineWidth = 1.2;
        ctx.stroke();
      }
    });

    /* 图例 */
    ctx.font = '10px ' + FONT;
    ctx.textAlign = 'left';
    const legend = [['红线=工作带内共振', C.hot], ['灰点=带外交点', C.dot],
                    ['彩色线=模态分支（颜色=节径）', '#8fd3c1']];
    let lx = pad.l + 2;
    legend.forEach(function (it) {
      ctx.fillStyle = it[1];
      ctx.fillRect(lx, pad.t - 19, 8, 3);
      ctx.fillStyle = C.dim;
      ctx.fillText(it[0], lx + 12, pad.t - 14);
      lx += ctx.measureText(it[0]).width + 26;
    });
  }

  function branchFreq(b, rpm) {
    const w = (2 * Math.PI * rpm) / 60;
    const v = b.f0 * b.f0 + b.slope * w * w;
    return v > 0 ? Math.sqrt(v) : 0;
  }

  /* ============================================================ FSM 条形图 */
  function fsm(canvas, chart) {
    const { ctx, w, h } = prep(canvas);
    if (!chart || !chart.fsm || !chart.fsm.length) return;
    const rows = chart.fsm.slice(0, 22);
    const limit = chart.fsm_limit || 5;
    const pad = { l: 128, r: 48, t: 14, b: 22 };
    const iw = w - pad.l - pad.r, ih = h - pad.t - pad.b;
    const vmax = Math.max(limit * 2.2,
                         Math.max.apply(null, rows.map(function (r) {
                           return isFinite(r.fsm) ? r.fsm : 0;
                         })) * 1.08);
    const bh = Math.max(6, Math.min(16, ih / rows.length - 3));
    const X = function (v) { return pad.l + (v / vmax) * iw; };

    canvas.__map = null;

    /* 阈值线 */
    const xl = X(limit);
    line(ctx, xl, pad.t - 4, xl, pad.t + ih + 4, C.allow, 1.1, [5, 4]);
    ctx.fillStyle = C.allow;
    ctx.font = '10px ' + MONO;
    ctx.textAlign = 'center';
    ctx.fillText('阈值 ' + fmt(limit, 1) + '%', xl, pad.t + ih + 14);

    ctx.font = '10px ' + MONO;
    rows.forEach(function (r, i) {
      const y = pad.t + i * (ih / rows.length);
      const pass = r.fsm >= limit;
      const v = isFinite(r.fsm) ? r.fsm : 0;
      const bw = Math.max(1.5, X(v) - pad.l);
      ctx.fillStyle = pass ? 'rgba(90,209,160,0.75)' : 'rgba(255,107,107,0.8)';
      ctx.fillRect(pad.l, y + 1, bw, bh);
      ctx.fillStyle = C.text;
      ctx.textAlign = 'right';
      ctx.font = '10px ' + MONO;
      ctx.fillText('ND' + r.nd + '·' + r.order + '阶·EO' + r.eo, pad.l - 8, y + bh - 1);
      ctx.textAlign = 'left';
      ctx.fillStyle = pass ? C.good : C.hot;
      ctx.fillText(fmt(v, 2) + '%', pad.l + bw + 5, y + bh - 1);
    });

    /* 顶部说明（不与阈值标签挤在一起） */
    ctx.fillStyle = C.dim;
    ctx.font = '10px ' + FONT;
    ctx.textAlign = 'left';
    ctx.fillText('仅列裕度最小的 ' + rows.length + ' 族（绿=通过 / 红=低于阈值）',
                 pad.l, pad.t + 9);
  }

  /* ============================================================ 应力柱状图 */
  function stress(canvas, rows, allow, conv) {
    const { ctx, w, h } = prep(canvas);
    if (!rows || !rows.length) {
      ctx.fillStyle = C.dim;
      ctx.font = '12px ' + FONT;
      ctx.textAlign = 'center';
      ctx.fillText('暂无工况数据', w / 2, h / 2);
      return;
    }
    const pad = { l: 52, r: 16, t: 22, b: 44 };
    const iw = w - pad.l - pad.r, ih = h - pad.t - pad.b;
    const series = [
      { key: 'vm_eval', name: '评定峰值 σ_vm', color: C.bar1 },
      { key: 'vm_junc', name: '榫头/接口 σ_vm', color: C.bar2 }
    ];
    let vmax = 0;
    rows.forEach(function (r) {
      series.forEach(function (s) { if (isFinite(r[s.key]) && r[s.key] > vmax) vmax = r[s.key]; });
    });
    if (allow && isFinite(allow)) vmax = Math.max(vmax, allow);
    vmax = niceMax(vmax * 1.12);
    const Y = function (v) { return pad.t + ih - (v / vmax) * ih; };
    const group = iw / rows.length;
    const bw = Math.min(34, group * 0.34);

    ctx.font = '10px ' + MONO;
    for (let j = 0; j <= 4; j++) {
      const y = pad.t + (ih * j) / 4;
      line(ctx, pad.l, y, pad.l + iw, y, C.grid, 1);
      ctx.fillStyle = C.dim;
      ctx.textAlign = 'right';
      ctx.fillText(fmt(vmax * (4 - j) / 4, 0), pad.l - 6, y + 3);
    }

    rows.forEach(function (r, i) {
      const cx = pad.l + group * (i + 0.5);
      series.forEach(function (s, k) {
        const v = r[s.key];
        if (!isFinite(v) || v <= 0) return;
        const x = cx + (k === 0 ? -bw - 1 : 1);
        const y = Y(v);
        ctx.fillStyle = s.color;
        ctx.fillRect(x, y, bw, pad.t + ih - y);
        ctx.fillStyle = C.text;
        ctx.font = '9px ' + MONO;
        ctx.textAlign = 'center';
        ctx.save();
        ctx.translate(x + bw / 2, y - 4);
        ctx.fillText(fmt(v, 0), 0, 0);
        ctx.restore();
      });
      ctx.fillStyle = C.text;
      ctx.font = '10.5px ' + MONO;
      ctx.textAlign = 'center';
      ctx.fillText(String(r.key), cx, pad.t + ih + 15);
      ctx.fillStyle = C.dim;
      ctx.font = '9px ' + MONO;
      ctx.fillText(fmt(r.rpm, 0) + ' rpm', cx, pad.t + ih + 28);
    });

    if (allow && isFinite(allow)) {
      const ya = Y(allow);
      line(ctx, pad.l, ya, pad.l + iw, ya, C.allow, 1.2, [6, 4]);
      ctx.fillStyle = C.allow;
      ctx.font = '10px ' + MONO;
      ctx.textAlign = 'right';
      ctx.fillText('许用 ' + fmt(allow, 0) + ' MPa', pad.l + iw - 3, ya - 4);
    }

    ctx.textAlign = 'left';
    ctx.font = '9.5px ' + FONT;
    let lx = pad.l;
    series.forEach(function (s) {
      ctx.fillStyle = s.color;
      ctx.fillRect(lx, pad.t - 14, 9, 3);
      ctx.fillStyle = C.dim;
      ctx.fillText(s.name, lx + 13, pad.t - 9);
      lx += ctx.measureText(s.name).width + 30;
    });
    ctx.fillStyle = C.axis;
    ctx.font = '10px ' + FONT;
    ctx.fillText('MPa', pad.l + iw - 26, pad.t + 12);

    canvas.__map = null;
  }

  /* ============================================================ 色标图（左侧） */
  function legend(canvas, cmap, lo, hi, unit, levels) {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const cssW = Math.max(120, canvas.clientWidth || 280);
    const cssH = parseFloat(canvas.getAttribute('height')) || 34;
    canvas.style.height = cssH + 'px';
    const wpx = Math.round(cssW * dpr), hpx = Math.round(cssH * dpr);
    if (canvas.width !== wpx || canvas.height !== hpx) {
      canvas.width = wpx; canvas.height = hpx;
    }
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);
    const barH = 12, top = 2;
    const n = levels > 1 ? levels : 128;
    const bw = cssW / n;
    for (let i = 0; i < n; i++) {
      const t = levels > 1 ? i / (n - 1) : i / (n - 1);
      ctx.fillStyle = NS.cssColor(cmap, t);
      ctx.fillRect(i * bw, top, Math.ceil(bw) + 0.5, barH);
    }
    ctx.strokeStyle = '#2a3a50';
    ctx.lineWidth = 1;
    ctx.strokeRect(0.5, top + 0.5, cssW - 1, barH - 1);
    ctx.font = '10px ' + MONO;
    ctx.fillStyle = C.text;
    ctx.textAlign = 'left';
    ctx.fillText(fmt(lo, 1), 1, cssH - 3);
    ctx.textAlign = 'right';
    ctx.fillText(fmt(hi, 1) + (unit ? ' ' + unit : ''), cssW - 1, cssH - 3);
    ctx.textAlign = 'center';
    ctx.fillStyle = C.dim;
    ctx.fillText(levels > 1 ? levels + ' 级等值' : '连续', cssW / 2, cssH - 3);
  }

  NS.charts = { campbell: campbell, fsm: fsm, stress: stress, legend: legend,
                fmt: fmt, C: C };
})(window.BLISK = window.BLISK || {});
