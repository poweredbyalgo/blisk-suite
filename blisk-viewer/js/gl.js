/* blisk-viewer 三维渲染：零依赖 WebGL（无 three.js）。
 *
 * 数据口径（与 fe_core/viewer.py 一致）：
 *   mesh {nodes[[x,y,z] mm], tris[[i,j,k]], sectors, angle_deg, bounds, n_node, n_elem}
 *   field 每节点一个标量（与 nodes 同序，缺失为 null/NaN）
 *
 * 渲染策略：
 *   * 只上传**一个扇区**的几何（位置/法线/颜色 + 线框），每个扇区用 uRot
 *     绕 z 轴旋转后单独一次 drawArray —— 36 扇区也只有 36 次调用，显存不爆；
 *   * 平面着色（每面法线）+ 主光/补光/边缘光，云图色由标量场经色标 LUT 生成；
 *   * 支持等值线分层（把标量量化成 N 档，得到经典 FE 条纹云图）。
 */
(function (NS) {
  'use strict';

  /* ---------------------------------------------------------------- 4x4 矩阵 */
  function m4() { return new Float32Array(16); }

  function m4Identity(out) {
    out.fill(0);
    out[0] = out[5] = out[10] = out[15] = 1;
    return out;
  }

  function m4Mul(out, a, b) {           /* out = a * b（列主序） */
    const r = new Float32Array(16);
    for (let c = 0; c < 4; c++) {
      const b0 = b[c * 4], b1 = b[c * 4 + 1], b2 = b[c * 4 + 2], b3 = b[c * 4 + 3];
      r[c * 4] = a[0] * b0 + a[4] * b1 + a[8] * b2 + a[12] * b3;
      r[c * 4 + 1] = a[1] * b0 + a[5] * b1 + a[9] * b2 + a[13] * b3;
      r[c * 4 + 2] = a[2] * b0 + a[6] * b1 + a[10] * b2 + a[14] * b3;
      r[c * 4 + 3] = a[3] * b0 + a[7] * b1 + a[11] * b2 + a[15] * b3;
    }
    out.set(r);
    return out;
  }

  function m4Perspective(out, fovy, aspect, near, far) {
    const f = 1 / Math.tan(fovy / 2);
    out.fill(0);
    out[0] = f / aspect;
    out[5] = f;
    out[10] = (far + near) / (near - far);
    out[11] = -1;
    out[14] = 2 * far * near / (near - far);
    return out;
  }

  function m4LookAt(out, eye, center, up) {
    let zx = eye[0] - center[0], zy = eye[1] - center[1], zz = eye[2] - center[2];
    let n = Math.hypot(zx, zy, zz) || 1;
    zx /= n; zy /= n; zz /= n;
    /* x = normalize(cross(up, z)) */
    let xx = up[1] * zz - up[2] * zy;
    let xy = up[2] * zx - up[0] * zz;
    let xz = up[0] * zy - up[1] * zx;
    n = Math.hypot(xx, xy, xz);
    if (n < 1e-8) { xx = 1; xy = 0; xz = 0; n = 1; }
    xx /= n; xy /= n; xz /= n;
    /* y = cross(z, x) */
    const yx = zy * xz - zz * xy;
    const yy = zz * xx - zx * xz;
    const yz = zx * xy - zy * xx;
    out[0] = xx; out[4] = xy; out[8] = xz;
    out[12] = -(xx * eye[0] + xy * eye[1] + xz * eye[2]);
    out[1] = yx; out[5] = yy; out[9] = yz;
    out[13] = -(yx * eye[0] + yy * eye[1] + yz * eye[2]);
    out[2] = zx; out[6] = zy; out[10] = zz;
    out[14] = -(zx * eye[0] + zy * eye[1] + zz * eye[2]);
    out[3] = 0; out[7] = 0; out[11] = 0; out[15] = 1;
    return out;
  }

  function m4Clip(m, p) {
    const x = p[0], y = p[1], z = p[2];
    return [
      m[0] * x + m[4] * y + m[8] * z + m[12],
      m[1] * x + m[5] * y + m[9] * z + m[13],
      m[2] * x + m[6] * y + m[10] * z + m[14],
      m[3] * x + m[7] * y + m[11] * z + m[15]
    ];
  }

  /* ---------------------------------------------------------------- 色标 */
  const CMAPS = {
    turbo: [[0.00, [0.19, 0.07, 0.23]], [0.14, [0.27, 0.42, 0.89]],
            [0.29, [0.24, 0.74, 0.54]], [0.43, [0.64, 0.86, 0.17]],
            [0.57, [1.00, 0.75, 0.20]], [0.71, [1.00, 0.47, 0.12]],
            [0.85, [0.85, 0.24, 0.04]], [1.00, [0.48, 0.02, 0.01]]],
    jet:   [[0.00, [0.00, 0.00, 0.50]], [0.12, [0.00, 0.00, 1.00]],
            [0.37, [0.00, 1.00, 1.00]], [0.62, [1.00, 1.00, 0.00]],
            [0.87, [1.00, 0.00, 0.00]], [1.00, [0.50, 0.00, 0.00]]],
    viridis: [[0.00, [0.27, 0.00, 0.33]], [0.25, [0.23, 0.32, 0.55]],
              [0.50, [0.13, 0.57, 0.55]], [0.75, [0.37, 0.79, 0.38]],
              [1.00, [0.99, 0.91, 0.14]]],
    rdbu:  [[0.00, [0.19, 0.21, 0.58]], [0.25, [0.46, 0.68, 0.82]],
            [0.50, [0.96, 0.96, 0.96]], [0.75, [0.96, 0.43, 0.26]],
            [1.00, [0.65, 0.00, 0.15]]],
    gray:  [[0.00, [0.10, 0.10, 0.10]], [1.00, [0.98, 0.98, 0.98]]]
  };

  function colorAt(name, t) {
    const stops = CMAPS[name] || CMAPS.turbo;
    if (!(t >= 0)) t = 0;
    if (t > 1) t = 1;
    for (let i = 1; i < stops.length; i++) {
      if (t <= stops[i][0]) {
        const t0 = stops[i - 1][0], t1 = stops[i][0];
        const k = (t - t0) / ((t1 - t0) || 1);
        const a = stops[i - 1][1], b = stops[i][1];
        return [a[0] + (b[0] - a[0]) * k,
                a[1] + (b[1] - a[1]) * k,
                a[2] + (b[2] - a[2]) * k];
      }
    }
    return stops[stops.length - 1][1];
  }

  function cssColor(name, t) {
    const c = colorAt(name, t);
    return 'rgb(' + Math.round(c[0] * 255) + ',' + Math.round(c[1] * 255) +
           ',' + Math.round(c[2] * 255) + ')';
  }

  /* ---------------------------------------------------------------- 着色器 */
  const VS_FILL = [
    'attribute vec3 aPos;',
    'attribute vec3 aNrm;',
    'attribute vec3 aCol;',
    'uniform mat4 uMVP;',
    'uniform mat3 uNM;',
    'uniform mat3 uRot;',
    'varying vec3 vNrm;',
    'varying vec3 vCol;',
    'void main() {',
    '  vec3 p = uRot * aPos;',
    '  vec3 n = uRot * aNrm;',
    '  vNrm = uNM * n;',
    '  vCol = aCol;',
    '  gl_Position = uMVP * vec4(p, 1.0);',
    '}'
  ].join('\n');

  const FS_FILL = [
    'precision mediump float;',
    'varying vec3 vNrm;',
    'varying vec3 vCol;',
    'void main() {',
    '  vec3 N = normalize(vNrm);',
    '  if (!gl_FrontFacing) N = -N;',
    '  vec3 L = vec3(0.0, 0.0, 1.0);',              // 头灯
    '  vec3 F = normalize(vec3(-0.5, 0.6, 0.55));',  // 补光
    '  float key = max(dot(N, L), 0.0);',
    '  float fill = max(dot(N, F), 0.0);',
    '  float rim = pow(1.0 - abs(dot(N, L)), 2.0) * 0.16;',
    '  float shade = 0.34 + 0.60 * key + 0.26 * fill + rim;',
    '  gl_FragColor = vec4(vCol * shade + vec3(0.045), 1.0);',
    '}'
  ].join('\n');

  const VS_LINE = [
    'attribute vec3 aPos;',
    'uniform mat4 uMVP;',
    'uniform mat3 uRot;',
    'void main() {',
    '  gl_Position = uMVP * vec4(uRot * aPos, 1.0);',
    '}'
  ].join('\n');

  const FS_LINE = [
    'precision mediump float;',
    'uniform vec4 uColor;',
    'void main() { gl_FragColor = uColor; }'
  ].join('\n');

  function compile(gl, type, src) {
    const s = gl.createShader(type);
    gl.shaderSource(s, src);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
      throw new Error('着色器编译失败：' + gl.getShaderInfoLog(s));
    }
    return s;
  }

  function program(gl, vs, fs) {
    const p = gl.createProgram();
    gl.attachShader(p, compile(gl, gl.VERTEX_SHADER, vs));
    gl.attachShader(p, compile(gl, gl.FRAGMENT_SHADER, fs));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
      throw new Error('着色器链接失败：' + gl.getProgramInfoLog(p));
    }
    return p;
  }

  /* ---------------------------------------------------------------- Viewer */
  function Viewer(canvas) {
    this.canvas = canvas;
    const opts = { antialias: true, alpha: false, depth: true, stencil: false,
                   premultipliedAlpha: false, preserveDrawingBuffer: false };
    const gl = this.gl = canvas.getContext('webgl', opts) ||
                          canvas.getContext('experimental-webgl', opts);
    if (!gl) throw new Error('当前浏览器不支持 WebGL');

    this.progFill = program(gl, VS_FILL, FS_FILL);
    this.progLine = program(gl, VS_LINE, FS_LINE);
    this.loc = {
      fill: { aPos: gl.getAttribLocation(this.progFill, 'aPos'),
              aNrm: gl.getAttribLocation(this.progFill, 'aNrm'),
              aCol: gl.getAttribLocation(this.progFill, 'aCol'),
              uMVP: gl.getUniformLocation(this.progFill, 'uMVP'),
              uNM: gl.getUniformLocation(this.progFill, 'uNM'),
              uRot: gl.getUniformLocation(this.progFill, 'uRot') },
      line: { aPos: gl.getAttribLocation(this.progLine, 'aPos'),
              uMVP: gl.getUniformLocation(this.progLine, 'uMVP'),
              uRot: gl.getUniformLocation(this.progLine, 'uRot'),
              uColor: gl.getUniformLocation(this.progLine, 'uColor') }
    };

    this.buf = { pos: gl.createBuffer(), nrm: gl.createBuffer(),
                 col: gl.createBuffer(), line: gl.createBuffer() };

    this.mesh = null;
    this.values = null;
    this.range = [0, 1];
    this.cmap = 'turbo';
    this.bandLevels = 0;             // 0=连续，>0=等值线分层数
    this.sectorCount = 1;
    this.showWire = false;
    this.spin = false;   // 默认不自转，避免干扰观察；需要时勾选"自转"
    this.smooth = false;
    this.projection = true;          // 透视/正交（预留）
    this.cam = { az: 0.75, el: 0.50, dist: 100, fov: 0.62,
                 target: [0, 0, 0] };
    this.baseDist = 100;
    this.center = [0, 0, 0];
    this.radius = 10;
    this.sectorVerts = 0;
    this.sectorLines = 0;
    this.pins = [];                  // [{pos:[..], sector:n, cls, text}]
    this.mvp = m4();
    this.view = m4();
    this.proj = m4();
    this.vw = 0; this.vh = 0;
    this._srgb = [0, 0, 0];

    this._bindEvents();
    this._resize();
    this._lastT = 0;
    const self = this;
    this._loop = function (t) {
      const dt = self._lastT ? Math.min(64, t - self._lastT) : 16;
      self._lastT = t;
      if (self.spin && !self._dragging) {
        self.cam.az += dt * 0.00035;
      }
      self.render();
      self.raf = requestAnimationFrame(self._loop);
    };
    this.raf = requestAnimationFrame(this._loop);
  }

  Viewer.prototype._bindEvents = function () {
    const c = this.canvas, self = this;
    this._dragging = false;

    c.addEventListener('contextmenu', function (e) { e.preventDefault(); });

    c.addEventListener('pointerdown', function (e) {
      c.setPointerCapture && c.setPointerCapture(e.pointerId);
      self._dragging = true;
      self._mode = (e.button === 2 || e.shiftKey || e.altKey) ? 'pan' : 'rotate';
      self._last = [e.clientX, e.clientY];
      c.style.cursor = self._mode === 'pan' ? 'grabbing' : 'grabbing';
    });

    c.addEventListener('pointermove', function (e) {
      if (!self._dragging || !self._last) return;
      const dx = e.clientX - self._last[0];
      const dy = e.clientY - self._last[1];
      self._last = [e.clientX, e.clientY];
      if (self._mode === 'pan') {
        self._pan(dx, dy);
      } else {
        self.cam.az -= dx * 0.0075;
        self.cam.el += dy * 0.0075;
        const lim = Math.PI / 2 - 0.02;
        self.cam.el = Math.max(-lim, Math.min(lim, self.cam.el));
      }
    });

    function end(e) {
      self._dragging = false;
      self._last = null;
      c.style.cursor = 'default';
      if (c.releasePointerCapture && e && e.pointerId !== undefined) {
        try { c.releasePointerCapture(e.pointerId); } catch (err) { /* ignore */ }
      }
    }
    c.addEventListener('pointerup', end);
    c.addEventListener('pointercancel', end);
    c.addEventListener('pointerleave', function (e) { if (!self._dragging) return; end(e); });

    c.addEventListener('wheel', function (e) {
      e.preventDefault();
      const k = Math.exp((e.deltaY > 0 ? 1 : -1) * 0.12);
      self.cam.dist = Math.max(self.radius * 0.55,
                               Math.min(self.radius * 14, self.cam.dist * k));
    }, { passive: false });

    c.addEventListener('dblclick', function () { self.reset(); });
  };

  Viewer.prototype._eye = function () {
    const c = this.cam, el = c.el, az = c.az;
    return [c.target[0] + c.dist * Math.cos(el) * Math.cos(az),
            c.target[1] + c.dist * Math.cos(el) * Math.sin(az),
            c.target[2] + c.dist * Math.sin(el)];
  };

  Viewer.prototype._pan = function (dx, dy) {
    const c = this.cam;
    const eye = this._eye();
    let fx = c.target[0] - eye[0], fy = c.target[1] - eye[1], fz = c.target[2] - eye[2];
    const fl = Math.hypot(fx, fy, fz) || 1;
    fx /= fl; fy /= fl; fz /= fl;
    /* right = normalize(cross(forward, up)) */
    let rx = fy * 1 - fz * 0;
    let ry = fz * 0 - fx * 1;
    let rz = fx * 0 - fy * 0;
    const rl = Math.hypot(rx, ry, rz) || 1;
    rx /= rl; ry /= rl; rz /= rl;
    /* up' = cross(right, forward) */
    const ux = ry * fz - rz * fy;
    const uy = rz * fx - rx * fz;
    const uz = rx * fy - ry * fx;
    const k = 2 * c.dist * Math.tan(c.fov / 2) / Math.max(1, this.vh);
    c.target[0] += (-rx * dx + ux * dy) * k;
    c.target[1] += (-ry * dx + uy * dy) * k;
    c.target[2] += (-rz * dx + uz * dy) * k;
  };

  Viewer.prototype.reset = function () {
    this.cam.az = 0.75;
    this.cam.el = 0.50;
    this.cam.dist = this.baseDist;
    this.cam.target = this.center.slice();
  };

  Viewer.prototype.setView = function (name) {
    const c = this.cam;
    const lim = Math.PI / 2 - 0.02;
    if (name === 'top') { c.el = lim; c.az = -Math.PI / 2; }
    else if (name === 'front') { c.el = 0.0; c.az = -Math.PI / 2; }
    else if (name === 'side') { c.el = 0.0; c.az = 0; }
    else { c.el = 0.50; c.az = 0.75; }
  };

  /* ---------------------------------------------------------------- 网格 */
  Viewer.prototype.setMesh = function (mesh) {
    this.mesh = mesh;
    const b = mesh.bounds || {};
    this.nSectors = Math.max(1, mesh.sectors || 1);
    this.angle = (mesh.angle_deg || 0) * Math.PI / 180;
    this.nNodes = mesh.nodes.length;
    this.center = [0, 0, ((b.z_min || 0) + (b.z_max || 0)) / 2];
    const zHalf = Math.abs(((b.z_max || 0) - (b.z_min || 0)) / 2);
    this.radius = Math.max(Math.hypot(b.r_max || 1, zHalf), 1e-3);
    this.baseDist = this.radius * 3.4;
    this.cam.dist = this.baseDist;
    this.cam.target = this.center.slice();

    const nTri = mesh.tris.length;
    /* 默认显示全部扇区，但三角形总数过大时先给一部分，避免首帧卡顿 */
    this.sectorCount = this.nSectors;
    const budget = 420000;
    if (nTri * this.nSectors > budget) {
      this.sectorCount = Math.max(1, Math.floor(budget / Math.max(1, nTri)));
    }

    this._buildGeometry();
    this._colorize();
  };

  Viewer.prototype._buildGeometry = function () {
    const gl = this.gl;
    const nodes = this.mesh.nodes, tris = this.mesh.tris;
    const nTri = tris.length;
    const pos = new Float32Array(nTri * 9);
    const nrm = new Float32Array(nTri * 9);
    const line = new Float32Array(nTri * 18);
    const fn = new Float32Array(nTri * 3);
    const nn = this.smooth ? new Float32Array(this.nNodes * 3) : null;
    let pi = 0, li = 0, t, k, tri;

    /* 第一遍：面法线（朝外定向），平滑模式同时累加到节点法线 */
    for (t = 0; t < nTri; t++) {
      tri = tris[t];
      const a = nodes[tri[0]], b = nodes[tri[1]], c = nodes[tri[2]];
      const ax = a[0], ay = a[1], az = a[2];
      const bx = b[0], by = b[1], bz = b[2];
      const cx = c[0], cy = c[1], cz = c[2];
      const ux = bx - ax, uy = by - ay, uz = bz - az;
      const vx = cx - ax, vy = cy - ay, vz = cz - az;
      let nx = uy * vz - uz * vy;
      let ny = uz * vx - ux * vz;
      let nz = ux * vy - uy * vx;
      const nl = Math.hypot(nx, ny, nz);
      if (nl > 1e-12) { nx /= nl; ny /= nl; nz /= nl; } else { nx = 0; ny = 0; nz = 1; }
      /* 朝外定向（相对轴心），让光照稳定 */
      const mx = (ax + bx + cx) / 3, my = (ay + by + cy) / 3;
      const mz = (az + bz + cz) / 3 - this.center[2];
      if (nx * mx + ny * my + nz * mz < 0) { nx = -nx; ny = -ny; nz = -nz; }
      fn[t * 3] = nx; fn[t * 3 + 1] = ny; fn[t * 3 + 2] = nz;
      if (nn) {
        for (k = 0; k < 3; k++) {
          const ni = tri[k] * 3;
          nn[ni] += nx; nn[ni + 1] += ny; nn[ni + 2] += nz;
        }
      }
    }

    /* 第二遍：写位置、法线、线框 */
    for (t = 0; t < nTri; t++) {
      tri = tris[t];
      const a = nodes[tri[0]], b = nodes[tri[1]], c = nodes[tri[2]];
      const ax = a[0], ay = a[1], az = a[2];
      const bx = b[0], by = b[1], bz = b[2];
      const cx = c[0], cy = c[1], cz = c[2];

      pos[pi] = ax; pos[pi + 1] = ay; pos[pi + 2] = az;
      pos[pi + 3] = bx; pos[pi + 4] = by; pos[pi + 5] = bz;
      pos[pi + 6] = cx; pos[pi + 7] = cy; pos[pi + 8] = cz;

      if (nn) {
        for (k = 0; k < 3; k++) {
          const ni = tri[k] * 3;
          let nx = nn[ni], ny = nn[ni + 1], nz = nn[ni + 2];
          const l = Math.hypot(nx, ny, nz);
          if (l > 1e-12) { nx /= l; ny /= l; nz /= l; }
          else { nx = fn[t * 3]; ny = fn[t * 3 + 1]; nz = fn[t * 3 + 2]; }
          nrm[pi + k * 3] = nx; nrm[pi + k * 3 + 1] = ny; nrm[pi + k * 3 + 2] = nz;
        }
      } else {
        const nx = fn[t * 3], ny = fn[t * 3 + 1], nz = fn[t * 3 + 2];
        for (k = 0; k < 3; k++) {
          nrm[pi + k * 3] = nx; nrm[pi + k * 3 + 1] = ny; nrm[pi + k * 3 + 2] = nz;
        }
      }
      pi += 9;

      /* 线框：三条边 */
      const edges = [[ax, ay, az, bx, by, bz], [bx, by, bz, cx, cy, cz],
                     [cx, cy, cz, ax, ay, az]];
      for (let e = 0; e < 3; e++) {
        const E = edges[e];
        line[li] = E[0]; line[li + 1] = E[1]; line[li + 2] = E[2];
        line[li + 3] = E[3]; line[li + 4] = E[4]; line[li + 5] = E[5];
        li += 6;
      }
    }

    this.posData = pos;
    this.sectorVerts = nTri * 3;
    this.sectorLines = li / 3;
    this.lineVerts = li / 3;

    gl.bindBuffer(gl.ARRAY_BUFFER, this.buf.pos);
    gl.bufferData(gl.ARRAY_BUFFER, pos, gl.STATIC_DRAW);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buf.nrm);
    gl.bufferData(gl.ARRAY_BUFFER, nrm, gl.STATIC_DRAW);
    if (this.lineVerts > 0) {
      gl.bindBuffer(gl.ARRAY_BUFFER, this.buf.line);
      gl.bufferData(gl.ARRAY_BUFFER, line, gl.STATIC_DRAW);
    }
  };

  Viewer.prototype.setSmooth = function (on) {
    this.smooth = !!on;
    if (this.mesh) this._buildGeometry();
  };

  /* ---------------------------------------------------------------- 场量 → 颜色 */
  Viewer.prototype.setField = function (values, lo, hi) {
    this.values = values || null;
    let a = lo, b = hi;
    if (a === undefined || b === undefined || a === null || b === null) {
      const r = this.autoRange(this.values);
      a = r[0]; b = r[1];
    }
    if (!(b > a)) b = a + 1e-6;
    this.range = [a, b];
    this._colorize();
  };

  Viewer.prototype.autoRange = function (values) {
    let lo = Infinity, hi = -Infinity;
    if (values) {
      for (let i = 0; i < values.length; i++) {
        const v = values[i];
        if (v === null || v === undefined || !isFinite(v)) continue;
        if (v < lo) lo = v;
        if (v > hi) hi = v;
      }
    }
    if (!(hi > lo)) { lo = 0; hi = 1; }
    return [lo, hi];
  };

  Viewer.prototype._colorize = function () {
    const gl = this.gl;
    const tris = this.mesh ? this.mesh.tris : [];
    const nTri = tris.length;
    const col = new Float32Array(Math.max(1, nTri * 9));
    const [lo, hi] = this.range;
    const span = (hi - lo) || 1e-9;
    const levels = this.bandLevels;
    /* 256 级色标查找表 */
    const lut = new Float32Array(256 * 3);
    for (let i = 0; i < 256; i++) {
      const c = colorAt(this.cmap, i / 255);
      lut[i * 3] = c[0]; lut[i * 3 + 1] = c[1]; lut[i * 3 + 2] = c[2];
    }
    const vals = this.values;
    for (let t = 0; t < nTri; t++) {
      const tri = tris[t];
      for (let k = 0; k < 3; k++) {
        const v = vals ? vals[tri[k]] : null;
        let x = (v === null || v === undefined || !isFinite(v)) ? 0 : (v - lo) / span;
        if (x < 0) x = 0; else if (x > 1) x = 1;
        let idx;
        if (levels > 1) {
          const q = Math.min(levels - 1, Math.floor(x * levels));
          idx = Math.round(q / (levels - 1) * 255);
        } else {
          idx = Math.round(x * 255);
        }
        const o = t * 9 + k * 3;
        col[o] = lut[idx * 3];
        col[o + 1] = lut[idx * 3 + 1];
        col[o + 2] = lut[idx * 3 + 2];
      }
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buf.col);
    gl.bufferData(gl.ARRAY_BUFFER, col, gl.DYNAMIC_DRAW);
  };

  Viewer.prototype.setSectorCount = function (n) {
    this.sectorCount = Math.max(1, Math.min(this.nSectors, Math.round(n)));
  };

  Viewer.prototype.setCmap = function (name) {
    this.cmap = name || 'turbo';
    this._colorize();
  };

  Viewer.prototype.setBands = function (levels) {
    this.bandLevels = levels || 0;
    this._colorize();
  };

  Viewer.prototype.setWire = function (on) { this.showWire = !!on; };
  Viewer.prototype.setSpin = function (on) { this.spin = !!on; };

  /* 峰值/谷值标记：[{pos, sector, cls, text}] */
  Viewer.prototype.setPins = function (pins) {
    this.pins = pins || [];
  };

  Viewer.prototype.projectPin = function (pin) {
    if (!this.mesh) return null;
    const th = (pin.sector || 0) * this.angle;
    const c = Math.cos(th), s = Math.sin(th);
    const p = pin.pos;
    const q = [p[0] * c - p[1] * s, p[0] * s + p[1] * c, p[2]];
    const clip = m4Clip(this.mvp, q);
    if (clip[3] <= 1e-6) return null;
    const x = clip[0] / clip[3], y = clip[1] / clip[3];
    return { x: (x * 0.5 + 0.5) * this.vw, y: (0.5 - y * 0.5) * this.vh,
             behind: false };
  };

  /* ---------------------------------------------------------------- 绘制 */
  Viewer.prototype._resize = function () {
    const c = this.canvas;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(1, Math.round((c.clientWidth || 640) * dpr));
    const h = Math.max(1, Math.round((c.clientHeight || 480) * dpr));
    if (c.width !== w || c.height !== h) {
      c.width = w;
      c.height = h;
    }
    this.vw = c.clientWidth || 640;
    this.vh = c.clientHeight || 480;
  };

  Viewer.prototype.render = function () {
    this._resize();
    const gl = this.gl;
    gl.viewport(0, 0, this.canvas.width, this.canvas.height);
    gl.disable(gl.SCISSOR_TEST);
    gl.clearColor(0.035, 0.047, 0.062, 1);
    gl.depthMask(true);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.DEPTH_TEST);
    gl.depthFunc(gl.LEQUAL);
    gl.disable(gl.CULL_FACE);

    const aspect = this.vw / Math.max(1, this.vh);
    const near = Math.max(0.05, this.cam.dist * 0.02);
    const far = this.cam.dist * 20 + this.radius * 8;
    m4Perspective(this.proj, this.cam.fov, aspect, near, far);
    m4LookAt(this.view, this._eye(), this.cam.target, [0, 0, 1]);
    m4Mul(this.mvp, this.proj, this.view);

    if (!this.mesh) return;

    const nm = new Float32Array([this.view[0], this.view[1], this.view[2],
                                 this.view[4], this.view[5], this.view[6],
                                 this.view[8], this.view[9], this.view[10]]);

    /* ---- 填充 ---- */
    gl.useProgram(this.progFill);
    gl.uniformMatrix4fv(this.loc.fill.uMVP, false, this.mvp);
    gl.uniformMatrix3fv(this.loc.fill.uNM, false, nm);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buf.pos);
    gl.enableVertexAttribArray(this.loc.fill.aPos);
    gl.vertexAttribPointer(this.loc.fill.aPos, 3, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buf.nrm);
    gl.enableVertexAttribArray(this.loc.fill.aNrm);
    gl.vertexAttribPointer(this.loc.fill.aNrm, 3, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buf.col);
    gl.enableVertexAttribArray(this.loc.fill.aCol);
    gl.vertexAttribPointer(this.loc.fill.aCol, 3, gl.FLOAT, false, 0, 0);

    gl.enable(gl.POLYGON_OFFSET_FILL);
    gl.polygonOffset(1.6, 2.0);
    const nSec = Math.max(1, Math.min(this.sectorCount, this.nSectors));
    for (let s = 0; s < nSec; s++) {
      const th = s * this.angle, c = Math.cos(th), sn = Math.sin(th);
      gl.uniformMatrix3fv(this.loc.fill.uRot, false,
                          new Float32Array([c, sn, 0, -sn, c, 0, 0, 0, 1]));
      gl.drawArrays(gl.TRIANGLES, 0, this.sectorVerts);
    }
    gl.disable(gl.POLYGON_OFFSET_FILL);

    /* ---- 线框 ---- */
    if (this.showWire && this.lineVerts > 0) {
      gl.useProgram(this.progLine);
      gl.uniformMatrix4fv(this.loc.line.uMVP, false, this.mvp);
      gl.uniform4f(this.loc.line.uColor, 0.09, 0.13, 0.19, 1.0);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.buf.line);
      gl.enableVertexAttribArray(this.loc.line.aPos);
      gl.vertexAttribPointer(this.loc.line.aPos, 3, gl.FLOAT, false, 0, 0);
      for (let s = 0; s < nSec; s++) {
        const th = s * this.angle, c = Math.cos(th), sn = Math.sin(th);
        gl.uniformMatrix3fv(this.loc.line.uRot, false,
                            new Float32Array([c, sn, 0, -sn, c, 0, 0, 0, 1]));
        gl.drawArrays(gl.LINES, 0, this.lineVerts);
      }
    }
  };

  NS.Viewer = Viewer;
  NS.colorAt = colorAt;
  NS.cssColor = cssColor;
})(window.BLISK = window.BLISK || {});
