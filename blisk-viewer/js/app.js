/* blisk-viewer 主控：轮询 /api/rev → 拉 /api/state → 渲染三栏。
 *
 * 前端与技能**完全独立**：页面只读 `/api/state`（技能 POST /api/push 累积），
 * 不依赖任何服务端模板或数据格式转换；也可用 `?api=http://127.0.0.1:8123`
 * 指向其它端口，直接双击 index.html 也能连上（服务端开了 CORS）。
 */
(function () {
  'use strict';

  const NS = window.BLISK;
  const CH = NS.charts;
  const $ = function (id) { return document.getElementById(id); };

  const FIELDS = {
    vm:   { label: 'σ_vm（von Mises）', short: 'σ_vm', unit: 'MPa', digits: 1 },
    ur:   { label: 'u_r（径向位移）', short: 'u_r', unit: 'mm', digits: 3 },
    umag: { label: '|u|（位移幅值）', short: '|u|', unit: 'mm', digits: 3 },
    r:    { label: 'r（半径，几何参照）', short: 'r', unit: 'mm', digits: 1 }
  };

  const state = {
    proj: null,
    data: {},
    rev: -1,
    base: '',
    online: false,
    updated: null
  };

  const ui = {
    caseKey: null,
    field: 'vm',
    rangeMode: 'eval',
    cmap: 'turbo',
    bandLevels: 0,
    radiusCache: {},
    sectorSig: null
  };

  let viewer = null;
  let pins = [];

  /* ============================================================ 工具 */
  function apiBase() {
    const q = new URLSearchParams(window.location.search).get('api');
    if (q) return q.replace(/\/+$/, '');
    if (window.location.protocol === 'http:' || window.location.protocol === 'https:') {
      return '';
    }
    return 'http://127.0.0.1:8123';
  }

  function num(v, d) {
    if (v === null || v === undefined || !isFinite(v)) return '—';
    const dd = d === undefined ? 1 : d;
    return Number(v).toFixed(dd);
  }

  function mpa(v, d) {
    if (v === null || v === undefined || !isFinite(v)) return '—';
    return num(v / 1e6, d === undefined ? 1 : d);
  }

  function esc(s) {
    return String(s === null || s === undefined ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function d(proj) { return state.data[proj || state.proj] || {}; }

  function hasMesh(proj) {
    const x = state.data[proj];
    return !!(x && x.mesh && x.mesh.tris && x.mesh.tris.length);
  }

  function meshSig(m) {
    if (!m) return '';
    return [m.n_node, m.tris.length, m.sectors, num(m.angle_deg, 3)].join(':');
  }

  function radiusValues(mesh) {
    if (!mesh) return null;
    const key = meshSig(mesh);
    if (!ui.radiusCache[key]) {
      const n = mesh.nodes.length;
      const arr = new Float32Array(n);
      for (let i = 0; i < n; i++) {
        arr[i] = Math.hypot(mesh.nodes[i][0], mesh.nodes[i][1]);
      }
      ui.radiusCache[key] = arr;
    }
    return ui.radiusCache[key];
  }

  /* ============================================================ 连接 */
  function setConn(ok, updated) {
    state.online = ok;
    const dot = $('connDot');
    dot.className = 'dot ' + (ok ? 'live' : 'off');
    $('connText').textContent = ok ? '已连接' : '未连接（' + (state.base || '同源') + '）';
    if (updated) { state.updated = updated; $('connTime').textContent = updated; }
    else if (!ok) { $('connTime').textContent = '—'; }
  }

  async function poll() {
    let rev = null;
    try {
      const r = await fetch(state.base + '/api/rev', { cache: 'no-store' });
      if (r.ok) {
        const j = await r.json();
        setConn(true, j.updated);
        if (typeof j.rev === 'number') rev = j.rev;
      }
    } catch (e) { /* 服务未起：下面直接试 /api/state 并报未连接 */ }
    if (rev === null) {
      await loadState();
    } else if (rev !== state.rev) {
      state.rev = rev;
      await loadState();
    }
    setTimeout(poll, 1600);
  }

  async function loadState() {
    try {
      const r = await fetch(state.base + '/api/state', { cache: 'no-store' });
      if (!r.ok) throw new Error('bad status');
      state.data = await r.json();
      setConn(true);
      render();
    } catch (e) {
      setConn(false);
    }
  }

  function reload() {
    state.rev = -1;
    loadState();
  }

  /* ============================================================ 渲染入口 */
  function render() {
    const avail = Object.keys(state.data).filter(hasMesh);
    if (!state.proj) {
      state.proj = avail.indexOf('strength') >= 0 ? 'strength' : (avail[0] || 'strength');
    }
    if (!state.pinned && !hasMesh(state.proj) && avail.length && avail[0] !== state.proj) {
      state.proj = avail[0];
    }
    renderTabs();
    renderVerdict();
    renderCases();
    applyMesh();
    applyField();
    renderMetrics();
    renderModelInfo();
    renderCharts();
    renderTables();
    const wait = $('waiting');
    const proj = state.proj;
    const any = hasMesh(proj) || !!d(proj).chart || !!d(proj).summary;
    if (any) wait.classList.add('hide');
    else wait.classList.remove('hide');
    if (!hasMesh(proj)) {
      $('hudTitle').textContent = proj === 'vibration' ? '振动 · 坎贝尔/FSM' : '静强度';
      $('hudSub').textContent = any ? '本次未推送三维网格（只收到图表/汇总数据）'
                                    : '等待技能推送网格…';
      $('probeBody').textContent = '—';
    }
  }

  function renderTabs() {
    Array.prototype.forEach.call(document.querySelectorAll('.tab'), function (b) {
      const p = b.getAttribute('data-proj');
      b.classList.toggle('active', p === state.proj);
      const has = hasMesh(p);
      b.textContent = (p === 'strength' ? '静强度' : '振动') + (has ? ' ●' : ' ○');
    });
  }

  /* ============================================================ 结论卡 */
  function verdictLevel(v) {
    if (!v) return '';
    if (v.indexOf('不通过') >= 0 || v.indexOf('阻断') >= 0 || v.indexOf('失败') >= 0) return 'bad';
    if (v.indexOf('降级') >= 0 || v.indexOf('警示') >= 0) return 'warn';
    if (v.indexOf('通过') >= 0) return 'pass';
    return '';
  }

  function renderVerdict() {
    const proj = state.proj;
    const x = d(proj);
    let v = null, note = '';
    if (proj === 'strength') {
      const s = x.summary;
      if (s) {
        v = s.verdict;
        const rows = s.rows || [];
        const worst = rows.reduce(function (a, b) {
          return (isFinite(b.vm_eval) && (!a || b.vm_eval > a.vm_eval)) ? b : a;
        }, null);
        if (worst) {
          note = '最不利 ' + worst.key + '（' + worst.name + '）评定峰值 ' +
                 mpa(worst.vm_eval, 1) + ' MPa · ' + num(worst.rpm, 0) + ' r/min';
        }
        if (s.conv && s.conv.exceeds) note += '；网格加密对照已越许用';
      }
    } else {
      const c = x.chart;
      if (c) {
        v = c.verdict;
        const worst = (c.fsm || [])[0];
        if (worst) {
          note = '最小 FSM ' + num(worst.fsm, 2) + '%（阈值 ' + num(c.fsm_limit, 1) + '%）' +
                 ' · ND' + worst.nd + ' ' + worst.order + '阶 vs EO' + worst.eo;
        }
      }
    }
    const card = $('verdict');
    card.className = 'verdict ' + verdictLevel(v);
    $('verdictValue').textContent = v || '—';
    $('verdictNote').textContent = note || (hasMesh(proj) ? '已收到结果数据' : '等待技能运行…');
  }

  /* ============================================================ 工况列表 */
  function renderCases() {
    const box = $('caseList');
    box.innerHTML = '';
    if (state.proj !== 'strength') {
      const c = d('vibration').chart;
      $('caseHint').textContent = '';
      if (!c) { box.innerHTML = '<div class="empty">振动分析无工况矩阵（按转速点求解）</div>'; return; }
      const rows = (c.matrix || []).map(function (m) {
        return '<div class="case-item"><span class="case-key">ND' + m.nd + '</span>' +
               '<span class="case-name">第 ' + m.order + ' 阶模态</span>' +
               '<span class="case-meta">' + Object.keys(m.points).length + ' 转速点</span></div>';
      });
      box.innerHTML = rows.slice(0, 6).join('') +
        (rows.length > 6 ? '<div class="empty">共 ' + rows.length + ' 个模态族…</div>' : '');
      return;
    }
    const cases = d('strength').case;
    if (!cases || !Object.keys(cases).length) {
      box.innerHTML = '<div class="empty">暂无工况数据</div>';
      return;
    }
    const keys = Object.keys(cases);
    if (!ui.caseKey || keys.indexOf(ui.caseKey) < 0) {
      ui.caseKey = keys.indexOf('S3') >= 0 ? 'S3' : keys[0];
    }
    $('caseHint').textContent = keys.length + ' 个';
    keys.forEach(function (k) {
      const c = cases[k] || {};
      const el = document.createElement('div');
      el.className = 'case-item' + (k === ui.caseKey ? ' active' : '');
      el.innerHTML = '<span class="case-key">' + esc(k) + '</span>' +
        '<span class="case-name">' + esc(c.name || '') + '</span>' +
        '<span class="case-meta">' + num(c.rpm, 0) + '</span>';
      el.addEventListener('click', function () { ui.caseKey = k; render(); });
      box.appendChild(el);
    });
  }

  /* ============================================================ 网格 */
  function applyMesh() {
    const m = d().mesh;
    if (!m || !viewer) return;
    const sig = state.proj + '|' + meshSig(m);
    if (viewer.meshSig !== sig) {
      viewer.setMesh(m);
      viewer.meshSig = sig;
      viewer.setCmap(ui.cmap);
      viewer.setBands(ui.bandLevels);
      viewer.setWire($('wire').checked);
      viewer.setSpin($('spin').checked);
      const slider = $('sectors');
      slider.max = String(Math.max(1, m.sectors || 1));
      slider.value = String(viewer.sectorCount);
      $('sectorVal').textContent = viewer.sectorCount + ' / ' + (m.sectors || 1);
      if (state.proj === 'vibration') ui.field = 'r';
      else if (ui.field === 'r' || !FIELDS[ui.field]) ui.field = 'vm';
    }
    renderFieldButtons();
    $('hudSub').textContent = [
      '节点 ' + (m.n_node || 0), '单元 ' + (m.n_elem || 0),
      '扇区 ' + (m.sectors || 1) + ' × ' + num(m.angle_deg, 2) + '°',
      'R ' + num((m.bounds || {}).r_max, 1) + ' mm'
    ].join(' · ');
  }

  function renderFieldButtons() {
    const box = $('fieldBtns');
    const proj = state.proj;
    const cases = d(proj).case || {};
    const c = cases[ui.caseKey];
    let list = ['vm', 'ur', 'umag', 'r'];
    if (proj === 'vibration') list = ['r'];
    else if (!c) list = ['r'];
    const html = list.map(function (k) {
      return '<button data-field="' + k + '" class="' + (k === ui.field ? 'active' : '') +
             '">' + FIELDS[k].short + '</button>';
    }).join('');
    if (box.dataset.html !== html) {
      box.innerHTML = html;
      box.dataset.html = html;
    }
    Array.prototype.forEach.call(box.querySelectorAll('button'), function (b) {
      b.onclick = function () {
        ui.field = b.getAttribute('data-field');
        render();
      };
    });
  }

  /* ============================================================ 场量 */
  function currentValues() {
    const proj = state.proj;
    if (ui.field === 'r') return radiusValues(d(proj).mesh);
    const c = (d(proj).case || {})[ui.caseKey];
    if (!c) return null;
    const v = c[ui.field];
    return (v && v.length) ? v : null;
  }

  function percentileRange(values, loP, hiP) {
    const arr = [];
    const step = Math.max(1, Math.floor(values.length / 40000));
    for (let i = 0; i < values.length; i += step) {
      const v = values[i];
      if (v !== null && v !== undefined && isFinite(v)) arr.push(v);
    }
    if (!arr.length) return [0, 1];
    arr.sort(function (a, b) { return a - b; });
    const lo = arr[Math.max(0, Math.floor(loP * (arr.length - 1)))];
    const hi = arr[Math.min(arr.length - 1, Math.ceil(hiP * (arr.length - 1)))];
    return hi > lo ? [lo, hi] : [lo, lo + 1e-6];
  }

  function globalRange() {
    const cases = d('strength').case || {};
    let lo = Infinity, hi = -Infinity;
    Object.keys(cases).forEach(function (k) {
      const arr = cases[k] && cases[k][ui.field];
      if (!arr) return;
      for (let i = 0; i < arr.length; i++) {
        const v = arr[i];
        if (v === null || v === undefined || !isFinite(v)) continue;
        if (v < lo) lo = v;
        if (v > hi) hi = v;
      }
    });
    if (!(hi > lo)) return null;
    return [lo, hi];
  }

  function applyField() {
    if (!viewer || !viewer.mesh) return;
    const values = currentValues();
    let range = null;
    if (ui.rangeMode === 'eval') range = evalRange(values);
    else if (ui.rangeMode === 'p99' && values) range = percentileRange(values, 0.01, 0.99);
    else if (ui.rangeMode === 'global') range = globalRange();
    if (range) viewer.setField(values, range[0], range[1]);
    else viewer.setField(values);

    const lo = viewer.range[0], hi = viewer.range[1];
    drawLegend(lo, hi);
    updatePins(values, lo, hi);
    updateHud(values, lo, hi);
  }

  /* 评定峰值作色标上限：奇异带被剔除，正好把"真实承载区"拉开对比。
     只对等效应力 σ_vm 有意义（其他场量没有对应的评定量）。 */
  function evalRange(values) {
    if (ui.field !== 'vm') return null;
    const c = (d('strength').case || {})[ui.caseKey];
    const mt = c && c.metrics;
    if (!mt || !isFinite(mt.vm_eval) || mt.vm_eval <= 0) return null;
    const auto = viewer.autoRange(values);
    const hi = mt.vm_eval / 1e6;
    return hi > auto[0] ? [auto[0], hi] : null;
  }

  function drawLegend(lo, hi) {
    const f = FIELDS[ui.field] || FIELDS.r;
    CH.legend($('legend'), ui.cmap, lo, hi, f.unit, ui.bandLevels);
    let note = '';
    if (ui.rangeMode === 'eval') {
      note = '色标上限 = 评定峰值 ' + num(hi, 1) + ' ' + f.unit +
             '（已剔除叶根奇异带，超出部分饱和为最高色），真实全峰值见「峰值位置」。';
    } else if (ui.rangeMode === 'p99') {
      note = '色标 ' + num(lo, f.digits) + ' ~ ' + num(hi, f.digits) + ' ' + f.unit +
             ' 为 P1–P99 截断值（只影响配色），真实极值见「峰值位置」与报告表格。';
    } else if (ui.rangeMode === 'global') {
      note = '色标为全部工况统一范围，便于横向比较。';
    } else {
      note = '色标为全范围（含奇异峰值），可能压暗大部分区域。';
    }
    $('legendNote').textContent = note;
  }

  function updateHud(values, lo, hi) {
    const proj = state.proj;
    const c = proj === 'strength' ? (d('strength').case || {})[ui.caseKey] : null;
    const f = FIELDS[ui.field] || FIELDS.r;
    const m = d(proj).mesh || {};
    $('hudTitle').textContent = c
      ? (c.key + ' · ' + (c.name || ''))
      : (proj === 'vibration' ? '振动 · 周期对称模态' : '静强度 · 三维应力场');
    $('hudSub').textContent = f.label + '  ' + num(lo, f.digits) + ' ~ ' +
      num(hi, f.digits) + ' ' + f.unit + ' ｜ 节点 ' + (m.n_node || 0) +
      ' · 单元 ' + (m.n_elem || 0) + ' · 扇区 ' + (m.sectors || 1) + '×' +
      num(m.angle_deg, 2) + '°';
  }

  function updatePins(values, lo, hi) {
    const mesh = d().mesh;
    const overlay = $('overlay');
    pins.forEach(function (p) { if (p.el && p.el.parentNode) p.el.parentNode.removeChild(p.el); });
    pins = [];
    const probe = $('probeBody');
    if (!values || !mesh) { probe.textContent = '—'; return; }
    const f = FIELDS[ui.field] || FIELDS.r;

    let iMax = -1, iMin = -1, vMax = -Infinity, vMin = Infinity;
    for (let i = 0; i < values.length; i++) {
      const v = values[i];
      if (v === null || v === undefined || !isFinite(v)) continue;
      if (v > vMax) { vMax = v; iMax = i; }
      if (v < vMin) { vMin = v; iMin = i; }
    }
    if (iMax < 0) { probe.textContent = '—'; return; }
    const nodes = mesh.nodes;
    const pMax = nodes[iMax], pMin = nodes[iMin];
    const rMax = Math.hypot(pMax[0], pMax[1]), rMin = Math.hypot(pMin[0], pMin[1]);

    function addPin(p, cls, text, sector) {
      const el = document.createElement('div');
      el.className = 'pin ' + cls;
      el.textContent = text;
      overlay.appendChild(el);
      pins.push({ el: el, pos: p, sector: sector });
    }
    const sector = Math.max(0, Math.min(viewer.sectorCount - 1, Math.floor(viewer.sectorCount / 2)));
    addPin(pMax, 'max', 'MAX ' + num(vMax, f.digits) + ' ' + f.unit, sector);
    addPin(pMin, 'min', 'MIN ' + num(vMin, f.digits) + ' ' + f.unit, sector);

    probe.innerHTML =
      '<div>MAX ' + num(vMax, f.digits) + ' ' + f.unit + '</div>' +
      '<div>r ' + num(rMax, 1) + ' · z ' + num(pMax[2], 1) + ' mm · 节点 ' + (iMax + 1) + '</div>' +
      '<div style="margin-top:4px">MIN ' + num(vMin, f.digits) + ' ' + f.unit + '</div>' +
      '<div>r ' + num(rMin, 1) + ' · z ' + num(pMin[2], 1) + ' mm · 节点 ' + (iMin + 1) + '</div>';
  }

  function tickPins() {
    if (viewer && pins.length) {
      pins.forEach(function (p) {
        const s = viewer.projectPin(p);
        if (!s) { p.el.style.display = 'none'; return; }
        p.el.style.display = '';
        p.el.style.left = s.x.toFixed(1) + 'px';
        p.el.style.top = s.y.toFixed(1) + 'px';
      });
    }
    requestAnimationFrame(tickPins);
  }

  /* ============================================================ 指标 / 模型 */
  function kvTable(el, rows) {
    el.innerHTML = '<tbody>' + rows.map(function (r) {
      return '<tr><td>' + esc(r[0]) + '</td><td>' + r[1] + '</td></tr>';
    }).join('') + '</tbody>';
  }

  function renderMetrics() {
    const proj = state.proj;
    if (proj === 'strength') {
      const c = (d('strength').case || {})[ui.caseKey];
      if (!c) { kvTable($('metrics'), [['状态', '等待工况数据']]); return; }
      const mt = c.metrics || {};
      kvTable($('metrics'), [
        ['工况', esc(c.key + ' · ' + (c.name || ''))],
        ['转速', num(c.rpm, 0) + ' r/min'],
        ['评定峰值 σ_vm', mpa(mt.vm_eval, 1) + ' MPa'],
        ['全场峰值 σ_vm', mpa(mt.vm_all, 1) + ' MPa'],
        ['榫头/接口 σ_vm', mpa(mt.vm_junc, 1) + ' MPa'],
        ['轮毂 σ_vm', mpa(mt.vm_bore, 1) + ' MPa'],
        ['轮缘 σ_vm', mpa(mt.vm_rim, 1) + ' MPa'],
        ['轮毂环向 σ_h', mpa(mt.sth_bore_max, 1) + ' MPa'],
        ['叶尖径向位移 u_r', num(mt.ur_tip, 4) + ' mm']
      ]);
      return;
    }
    const ch = d('vibration').chart;
    if (!ch) { kvTable($('metrics'), [['状态', '等待振动结果']]); return; }
    const worst = (ch.fsm || [])[0] || {};
    const inband = (ch.crossings || []).filter(function (c) { return c.in_band; });
    kvTable($('metrics'), [
      ['额定转速', num(ch.rpm_rated, 0) + ' r/min'],
      ['工作带', num((ch.band || [])[0], 0) + ' ~ ' + num((ch.band || [])[1], 0)],
      ['最小 FSM', num(worst.fsm, 2) + ' %（阈值 ' + num(ch.fsm_limit, 1) + '%）'],
      ['最不利', 'ND' + (worst.nd === undefined ? '—' : worst.nd) + ' ' +
        (worst.order === undefined ? '' : worst.order + ' 阶') + ' / EO' + (worst.eo || '—')],
      ['带内共振交点', String(inband.length) + ' 个'],
      ['模态分支', String((ch.branches || []).length) + ' 族'],
      ['节径上限', 'ND0 ~ ND' + (ch.nd_used || 0)],
      ['激励阶次', (ch.excitations || []).map(function (e) { return 'EO' + e.eo; }).join(' ') || '—']
    ]);
  }

  function renderModelInfo() {
    const m = d().mesh;
    const b = (m && m.bounds) || {};
    const meta = (state.proj === 'strength' ? (d('strength').summary || {}).meta
                                            : (d('vibration').chart || {}).meta) || {};
    const rows = [
      ['节点 / 单元', (m ? (m.n_node || 0) + ' / ' + (m.n_elem || 0) : '—')],
      ['扇区 × 角度', (m ? (m.sectors || 1) + ' × ' + num(m.angle_deg, 2) + '°' : '—')],
      ['轴孔 / 轮缘半径', num(b.r_min, 1) + ' / ' + num(b.r_max, 1) + ' mm'],
      ['轴向范围 z', num(b.z_min, 1) + ' ~ ' + num(b.z_max, 1) + ' mm'],
      ['材料', esc(meta.material || '—')]
    ];
    if (meta.rpm_rated) rows.push(['额定转速', num(meta.rpm_rated, 0) + ' r/min']);
    kvTable($('modelInfo'), rows);
  }

  /* ============================================================ 图表 */
  function renderCharts() {
    const vib = state.proj === 'vibration';
    $('blockCampbell').classList.toggle('hidden', !vib);
    $('blockFsm').classList.toggle('hidden', !vib);
    $('blockStress').classList.toggle('hidden', vib);

    if (vib) {
      const ch = d('vibration').chart;
      if (ch) {
        CH.campbell($('campbell'), ch);
        CH.fsm($('fsm'), ch);
      }
    } else {
      const s = d('strength').summary;
      if (s) {
        /* 结算数据是 Pa，图表用 MPa（显示口径统一） */
        const rows = (s.rows || []).map(function (r) {
          return {
            key: r.key, name: r.name, rpm: r.rpm,
            vm_eval: isFinite(r.vm_eval) ? r.vm_eval / 1e6 : null,
            vm_junc: isFinite(r.vm_junc) ? r.vm_junc / 1e6 : null
          };
        });
        const allow = (s.conv && isFinite(s.conv.allow)) ? s.conv.allow / 1e6 : null;
        CH.stress($('stress'), rows, allow, s.conv);
      }
    }
  }

  /* ============================================================ 表 */
  function buildTable(headers, rows) {
    return '<table class="data"><thead><tr>' +
      headers.map(function (h) { return '<th>' + h + '</th>'; }).join('') +
      '</tr></thead><tbody>' + rows + '</tbody></table>';
  }

  function renderTables() {
    if (state.proj === 'strength') {
      $('blockCrossRef').classList.add('hidden');
      const s = d('strength').summary;
      if (!s || !s.rows || !s.rows.length) {
        $('summaryTable').innerHTML = '<div class="empty">等待强度结果</div>';
        return;
      }
      let body = s.rows.map(function (r) {
        return '<tr><td><span class="k">' + esc(r.key) + '</span>' +
          '<div class="n">' + esc(r.name || '') + ' · ' + num(r.rpm, 0) + '</div></td>' +
          '<td class="num">' + mpa(r.vm_eval, 1) + '</td>' +
          '<td class="num">' + mpa(r.vm_junc, 1) + '</td>' +
          '<td class="num">' + mpa(r.sth_bore, 1) + '</td>' +
          '<td class="num">' + num(r.ur_tip, 4) + '</td></tr>';
      }).join('');
      let note = '';
      if (s.conv) {
        body += '<tr><td><span class="k">lc</span><div class="n">网格加密对照 ' +
          num(s.conv.lc * 1e3, 2) + ' mm</div></td>' +
          '<td class="num">' + mpa(s.conv.vm_conv, 1) + '</td>' +
          '<td class="num">—</td><td class="num">—</td><td class="num">—</td></tr>';
        note = '<div class="tnote">许用 ' + mpa(s.conv.allow, 0) + ' MPa（' +
          esc(s.conv.key || '') + '）；加密后 ' + mpa(s.conv.vm_conv, 0) +
          ' MPa' + (s.conv.exceeds ? '<span class="tag bad">越过许用</span>'
                                   : '<span class="tag pass">未越限</span>') + '</div>';
      }
      $('summaryTable').innerHTML = buildTable(
        ['工况', 'σ评定/MPa', '榫头/MPa', '环向/MPa', 'u_r/mm'], body) + note;
      return;
    }

    $('blockCrossRef').classList.remove('hidden');
    const ch = d('vibration').chart;
    if (!ch) {
      $('summaryTable').innerHTML = '<div class="empty">等待振动结果</div>';
      $('crossTable').innerHTML = '<div class="empty">等待振动结果</div>';
      return;
    }
    const rows = (ch.fsm || []).slice(0, 18).map(function (r) {
      return '<tr><td><span class="k">ND' + r.nd + ' · ' + r.order + '阶</span></td>' +
        '<td class="num">' + r.eo + '</td>' +
        '<td class="num">' + num(r.f_n, 1) + '</td>' +
        '<td class="num">' + num(r.f_exc, 1) + '</td>' +
        '<td class="num">' + num(r.fsm, 2) + '</td>' +
        '<td><span class="tag ' + (r.pass ? 'pass' : 'bad') + '">' +
        (r.pass ? '通过' : '不通过') + '</span></td></tr>';
    }).join('');
    $('summaryTable').innerHTML = buildTable(
      ['模态', 'EO', 'f_n/Hz', 'f_EO/Hz', 'FSM%', '评定'], rows);

    const cross = (ch.crossings || []).filter(function (c) { return c.rpm; }).slice(0, 18);
    const cbody = cross.map(function (c) {
      return '<tr><td class="num">' + num(c.rpm, 0) + '</td>' +
        '<td><span class="k">ND' + c.nd + ' · ' + c.order + '阶</span></td>' +
        '<td class="num">' + c.eo + '</td>' +
        '<td class="num">' + num(c.f, 1) + '</td>' +
        '<td><span class="tag ' + (c.in_band ? 'bad' : 'warn') + '">' +
        (c.in_band ? '带内' : '带外') + '</span></td></tr>';
    }).join('');
    $('crossTable').innerHTML = cbody
      ? buildTable(['转速', '模态', 'EO', 'f/Hz', '位置'], cbody)
      : '<div class="empty">无正转速交点</div>';
  }

  /* ============================================================ 交互绑定 */
  function bind() {
    Array.prototype.forEach.call(document.querySelectorAll('.tab'), function (b) {
      b.addEventListener('click', function () {
        const p = b.getAttribute('data-proj');
        if (p === state.proj) return;
        state.proj = p;
        ui.caseKey = null;
        ui.field = p === 'vibration' ? 'r' : 'vm';
        render();
      });
    });

    $('cmap').addEventListener('change', function (e) {
      ui.cmap = e.target.value;
      if (viewer) viewer.setCmap(ui.cmap);
      drawLegend(viewer ? viewer.range[0] : 0, viewer ? viewer.range[1] : 1);
    });

    $('rangeMode').addEventListener('change', function (e) {
      ui.rangeMode = e.target.value;
      applyField();
    });

    $('sectors').addEventListener('input', function (e) {
      const n = parseInt(e.target.value, 10) || 1;
      if (viewer) viewer.setSectorCount(n);
      $('sectorVal').textContent = n + ' / ' + (viewer ? viewer.nSectors : n);
      $('overlay').innerHTML = '';
      pins.forEach(function (p) { p.el = null; });
      pins = [];
      const vals = currentValues();
      if (vals && viewer) updatePins(vals, viewer.range[0], viewer.range[1]);
    });

    $('wire').addEventListener('change', function (e) {
      if (viewer) viewer.setWire(e.target.checked);
    });
    $('spin').addEventListener('change', function (e) {
      if (viewer) viewer.setSpin(e.target.checked);
    });
    $('smooth').addEventListener('change', function (e) {
      if (viewer) { viewer.setSmooth(e.target.checked); }
    });
    $('bands').addEventListener('change', function (e) {
      ui.bandLevels = e.target.checked ? 12 : 0;
      if (viewer) viewer.setBands(ui.bandLevels);
      drawLegend(viewer ? viewer.range[0] : 0, viewer ? viewer.range[1] : 1);
    });

    Array.prototype.forEach.call(document.querySelectorAll('.chip'), function (b) {
      b.addEventListener('click', function () {
        if (viewer) viewer.setView(b.getAttribute('data-view'));
      });
    });

    $('btnReload').addEventListener('click', reload);

    /* 坎贝尔图悬停读数 */
    const cv = $('campbell');
    cv.addEventListener('mousemove', function (e) {
      if (!cv.__map) return;
      const rect = cv.getBoundingClientRect();
      const p = cv.__map(e.clientX - rect.left, e.clientY - rect.top);
      const tip = $('tooltip');
      if (!p) { tip.classList.remove('show'); return; }
      tip.textContent = '转速 ' + num(p.rpm, 0) + ' r/min\n频率 ' + num(p.f, 1) + ' Hz';
      tip.style.left = (e.clientX + 14) + 'px';
      tip.style.top = (e.clientY + 12) + 'px';
      tip.classList.add('show');
    });
    cv.addEventListener('mouseleave', function () { $('tooltip').classList.remove('show'); });

    /* 应力柱悬停：给出工况明细 */
    const st = $('stress');
    st.addEventListener('mousemove', function (e) {
      const rect = st.getBoundingClientRect();
      const s = (d('strength').summary || {}).rows || [];
      if (!s.length) return;
      const padL = 52, padR = 16;
      const iw = rect.width - padL - padR;
      const i = Math.floor((e.clientX - rect.left - padL) / (iw / s.length));
      const tip = $('tooltip');
      if (i < 0 || i >= s.length) { tip.classList.remove('show'); return; }
      const r = s[i];
      tip.textContent = r.key + ' · ' + (r.name || '') + '\nσ评定 ' + mpa(r.vm_eval, 1) +
        ' MPa · 榫头 ' + mpa(r.vm_junc, 1) + ' MPa\n' + num(r.rpm, 0) + ' r/min';
      tip.style.left = (e.clientX + 14) + 'px';
      tip.style.top = (e.clientY + 12) + 'px';
      tip.classList.add('show');
    });
    st.addEventListener('mouseleave', function () { $('tooltip').classList.remove('show'); });
  }

  /* ============================================================ 启动 */
  function boot() {
    state.base = apiBase();
    const p = new URLSearchParams(window.location.search).get('proj');
    if (p === 'strength' || p === 'vibration') {
      state.proj = p;
      state.pinned = true;
      ui.field = p === 'vibration' ? 'r' : 'vm';
    }
    try {
      viewer = new NS.Viewer($('gl'));
    } catch (e) {
      $('waiting').innerHTML = '<div class="w-title">无法初始化三维视图</div>' +
        '<div class="w-sub">' + esc(e.message) + '</div>';
      return;
    }
    bind();
    loadState();
    poll();
    requestAnimationFrame(tickPins);
    let rt = null;
    window.addEventListener('resize', function () {
      clearTimeout(rt);
      rt = setTimeout(function () { if (!state.data || !Object.keys(state.data).length) return; render(); }, 200);
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
