'use strict';

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

let report, delivery, graph, validation, metaInfo = null;
let paths = [], selectedPath = 0, selectedSample = null;
let gl, program, surfaceVAO, axisVAO, chosenVAO, missingVAO;
let surfaceCount = 0, axisCount = 0, chosenCount = 0, missingCount = 0;
let yaw = 0.7, pitch = -0.4, zoom = 1, center = [0, 0, 0], extent = 1;
let viewZoom = 1, probeVAO, probeCount = 0, surfacePositions, surfaceIndices;
let chartHits = [];
let interactionStarted = false;
let lightCanvas = false;
let allFailures = [];

const scene = $('#scene');
const chart = $('#chart');
const resultBase = new URL('.', window.location.href);
const apiURL = (p) => new URL(p.replace(/^\//, ''), resultBase).href;

const finite = (x) => typeof x === 'number' && Number.isFinite(x);
const fmt = (x) => (finite(x) ? Number(x.toPrecision(7)).toString() : '未测量');
const pct = (x) => (finite(x) ? (x * 100).toFixed(2) + '%' : '未评分');

/* ---------------- Theme & Tabs ---------------- */
function applyTheme(theme) {
  const normalized = theme === 'light' ? 'light' : 'dark';
  document.documentElement.dataset.theme = normalized;
  try { localStorage.setItem('root_measurer_theme', normalized); } catch { /* ignore */ }
  const btn = $('#viewer_theme_toggle');
  if (btn) btn.textContent = normalized === 'dark' ? '浅色模式' : '深色模式';
  if (paths.length) plot();
}

applyTheme((() => { try { return localStorage.getItem('root_measurer_theme') || 'dark'; } catch { return 'dark'; } })());

if ($('#viewer_theme_toggle')) {
  if (window.self !== window.top) {
    $('#viewer_theme_toggle').hidden = true;
  } else {
    $('#viewer_theme_toggle').onclick = () => {
      applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
    };
  }
}

window.addEventListener('message', (ev) => {
  if (ev.origin === window.location.origin && ev.data?.type === 'root-measurer-theme') {
    applyTheme(ev.data.theme);
  }
});

window.addEventListener('storage', (ev) => {
  if (ev.key === 'root_measurer_theme' && ev.newValue) applyTheme(ev.newValue);
});

function switchTab(name) {
  for (const panel of $$('.tab-panel')) {
    panel.hidden = panel.id !== 'tab_' + name;
  }
  for (const btn of $$('.tab-btn')) {
    const on = btn.dataset.tab === name;
    btn.classList.toggle('active', on);
    btn.setAttribute('aria-selected', String(on));
  }
}

window.__rootViewerSwitchTab = switchTab;
for (const btn of $$('.tab-btn')) {
  btn.onclick = () => switchTab(btn.dataset.tab);
}
if ($('#viewer_jump_cli')) {
  $('#viewer_jump_cli').onclick = () => switchTab('export');
}

function setViewportModeHint(text) {
  const pill = $('#viewport_mode_pill');
  if (!pill) return;
  if (text) {
    pill.textContent = text;
    pill.hidden = false;
  } else {
    pill.hidden = true;
  }
}
window.__rootViewerSetModeHint = setViewportModeHint;

/* ---------------- WebGL2 Scene ---------------- */
function shader(kind, source) {
  const s = gl.createShader(kind);
  gl.shaderSource(s, source);
  gl.compileShader(s);
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(s));
  return s;
}

function initGL() {
  gl = scene.getContext('webgl2', { antialias: true, alpha: false });
  if (!gl) throw Error('此浏览器未启用 WebGL2');
  const vertex = `#version 300 es
  in vec3 position; uniform vec3 center; uniform float extent,yaw,pitch,zoom,aspect; out vec3 world;
  void main(){
    vec3 p=(position-center)/extent;
    float a=p.x*cos(yaw)+p.z*sin(yaw), b=-p.x*sin(yaw)+p.z*cos(yaw);
    float y=p.y*cos(pitch)-b*sin(pitch), z=p.y*sin(pitch)+b*cos(pitch);
    gl_Position=vec4(1.7*zoom*a/aspect,1.7*zoom*y,z*.35,1.);
    gl_PointSize=5.5;
    world=p;
  }`;
  const fragment = `#version 300 es
  precision highp float; in vec3 world; uniform vec4 color; uniform bool shade; out vec4 outColor;
  void main(){
    float light=1.;
    if(shade){
      vec3 n=normalize(cross(dFdx(world),dFdy(world)));
      light=.45+.55*abs(dot(n,normalize(vec3(.3,.7,1.))));
    }
    outColor=vec4(color.rgb*light,color.a);
  }`;
  program = gl.createProgram();
  gl.attachShader(program, shader(gl.VERTEX_SHADER, vertex));
  gl.attachShader(program, shader(gl.FRAGMENT_SHADER, fragment));
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(program));
  gl.useProgram(program);
  gl.enable(gl.BLEND);
  gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
  gl.disable(gl.CULL_FACE);
}

function vao(positions, indices) {
  const v = gl.createVertexArray();
  gl.bindVertexArray(v);
  const b = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, b);
  gl.bufferData(gl.ARRAY_BUFFER, positions, gl.STATIC_DRAW);
  const at = gl.getAttribLocation(program, 'position');
  gl.enableVertexAttribArray(at);
  gl.vertexAttribPointer(at, 3, gl.FLOAT, false, 0, 0);
  if (indices) {
    const i = gl.createBuffer();
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, i);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, indices, gl.STATIC_DRAW);
  }
  return v;
}

function setUniforms() {
  const d = Math.min(2, window.devicePixelRatio || 1);
  const r = scene.getBoundingClientRect();
  if (r.width < 2 || r.height < 2) return false;
  scene.width = Math.max(1, Math.round(r.width * d));
  scene.height = Math.max(1, Math.round(r.height * d));
  gl.viewport(0, 0, scene.width, scene.height);
  gl.uniform3fv(gl.getUniformLocation(program, 'center'), center);
  const aspect = r.width / r.height;
  const bounds = report.model_bounds;
  let rx = 0, ry = 0;
  for (let mask = 0; mask < 8; mask++) {
    const p = center.map((v, i) => (((mask >> i) & 1 ? bounds.maximum[i] : bounds.minimum[i]) - v) / extent);
    const a = p[0] * Math.cos(yaw) + p[2] * Math.sin(yaw);
    const b = -p[0] * Math.sin(yaw) + p[2] * Math.cos(yaw);
    const y = p[1] * Math.cos(pitch) - b * Math.sin(pitch);
    rx = Math.max(rx, Math.abs(a));
    ry = Math.max(ry, Math.abs(y));
  }
  const fit = 0.9 / Math.max(1.7 * rx / aspect, 1.7 * ry, 1e-12);
  for (const [name, value] of Object.entries({ extent, yaw, pitch, zoom: zoom * fit, aspect })) {
    gl.uniform1f(gl.getUniformLocation(program, name), value);
  }
  return true;
}

function primitive(v, count, kind, color, shade, indexed = true) {
  if (!v || !count) return;
  gl.bindVertexArray(v);
  gl.uniform4fv(gl.getUniformLocation(program, 'color'), color);
  gl.uniform1i(gl.getUniformLocation(program, 'shade'), shade);
  if (indexed) gl.drawElements(kind, count, gl.UNSIGNED_INT, 0);
  else gl.drawArrays(kind, 0, count);
}

function draw() {
  if (!gl || !report) return;
  if (!setUniforms()) return;
  viewZoom = gl.getUniform(program, gl.getUniformLocation(program, 'zoom'));
  if (lightCanvas) {
    gl.clearColor(0.95, 0.97, 0.985, 1);
  } else {
    gl.clearColor(0.04, 0.08, 0.11, 1);
  }
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  gl.enable(gl.DEPTH_TEST);
  gl.depthMask(false);
  const surfaceColor = lightCanvas ? [0.22, 0.44, 0.56, Number($('#opacity').value)] : [0.48, 0.68, 0.77, Number($('#opacity').value)];
  if ($('#surface').checked) primitive(surfaceVAO, surfaceCount, gl.TRIANGLES, surfaceColor, true);
  gl.disable(gl.DEPTH_TEST);
  if ($('#axis').checked) {
    const axisColor = lightCanvas ? [0.05, 0.52, 0.44, 1] : [0.24, 0.91, 0.79, 1];
    const chosenColor = lightCanvas ? [0.88, 0.48, 0.04, 1] : [1, 0.74, 0.25, 1];
    primitive(axisVAO, axisCount, gl.LINES, axisColor, false);
    primitive(chosenVAO, chosenCount, gl.LINES, chosenColor, false, false);
  }
  const probeColor = lightCanvas ? [0.76, 0.1, 0.72, 1] : [1, 0.25, 0.93, 1];
  primitive(probeVAO, probeCount, gl.LINES, probeColor, false, false);
  if ($('#missing')?.checked ?? true) {
    primitive(missingVAO, missingCount, gl.POINTS, [0.95, 0.26, 0.31, 1], false, false);
  }
  gl.depthMask(true);
  if (paths.length && !interactionStarted) bootInteraction();
}

function highlightSegments(points) {
  const segments = [];
  for (let i = 0; i + 1 < points.length; i++) {
    if (points[i] && points[i + 1]) segments.push(...points[i], ...points[i + 1]);
  }
  if (probeVAO) gl.deleteVertexArray(probeVAO);
  probeVAO = vao(new Float32Array(segments));
  probeCount = segments.length / 3;
  draw();
}

function projectPoint(point) {
  const r = scene.getBoundingClientRect();
  const p = point.map((v, i) => (v - center[i]) / extent);
  const a = p[0] * Math.cos(yaw) + p[2] * Math.sin(yaw);
  const b = -p[0] * Math.sin(yaw) + p[2] * Math.cos(yaw);
  const y = p[1] * Math.cos(pitch) - b * Math.sin(pitch);
  return [
    r.width / 2 + 1.7 * viewZoom * a * r.height / 2,
    r.height / 2 - 1.7 * viewZoom * y * r.height / 2,
    p[1] * Math.sin(pitch) + b * Math.cos(pitch),
  ];
}

function sceneRay(x, y) {
  const r = scene.getBoundingClientRect();
  const a = (2 * x / r.width - 1) * (r.width / r.height) / (1.7 * viewZoom);
  const v = (1 - 2 * y / r.height) / (1.7 * viewZoom);
  const inverse = (a, v, z) => {
    const py = v * Math.cos(pitch) + z * Math.sin(pitch);
    const b = -v * Math.sin(pitch) + z * Math.cos(pitch);
    return [a * Math.cos(yaw) - b * Math.sin(yaw), py, a * Math.sin(yaw) + b * Math.cos(yaw)];
  };
  const o = inverse(a, v, -3);
  const d = inverse(0, 0, 1);
  return { origin: o.map((val, i) => val * extent + center[i]), direction: d };
}

/* ---------------- Path Table & Radius Chart ---------------- */
function tablePaths() {
  const points = graph?.points || [];
  const rows = report.radius_curve?.rows || [];
  const sampling = report.radius_curve?.sampling;
  const byNode = new Map(rows.map((r) => [r.node_id, r]));
  const byEdge = new Map(rows.filter((r) => r.node_ids).map((r) => [[...r.node_ids].sort((a, b) => a - b).join(','), r]));
  return (delivery.path_definitions || []).map((p) => {
    let arc = 0;
    const samples = [];
    const ids = p.node_ids;
    for (let i = 0; i + 1 < ids.length; i++) {
      const a = ids[i], b = ids[i + 1];
      const length = Math.hypot(...points[a].map((v, k) => v - points[b][k]));
      if (sampling === 'node_halfedge') {
        if (i === 0) samples.push({ ...byNode.get(a), arc_position: arc });
        samples.push({ ...byNode.get(b), arc_position: arc + length });
      } else {
        samples.push({ ...byEdge.get([a, b].sort((x, y) => x - y).join(',')), arc_position: arc + length / 2 });
      }
      arc += length;
    }
    return { ...p, samples };
  });
}

function choosePath() {
  selectedPath = Number($('#path').value) || 0;
  selectedSample = null;
  const path = paths[selectedPath];
  if (!path) return;
  const positions = [];
  for (let i = 0; i + 1 < path.node_ids.length; i++) {
    positions.push(...graph.points[path.node_ids[i]], ...graph.points[path.node_ids[i + 1]]);
  }
  if (chosenVAO) gl.deleteVertexArray(chosenVAO);
  chosenVAO = vao(new Float32Array(positions));
  chosenCount = positions.length / 3;
  const value = {
    path_id: path.path_id,
    component_id: path.component_id,
    closed: path.closed,
    length: path.length * (report.scale_mm_per_model_unit ?? 1),
    units: report.scale_mm_per_model_unit == null ? report.coordinate_units : 'mm',
    start_status: path.start_status,
    end_status: path.end_status,
    node_count: path.node_ids.length,
  };
  $('#detail').textContent = JSON.stringify(value, null, 2);
  plot();
  draw();
}

function plot() {
  const d = window.devicePixelRatio || 1;
  const r = chart.getBoundingClientRect();
  if (r.width < 10 || r.height < 10) return;
  chart.width = Math.round(r.width * d);
  chart.height = Math.round(r.height * d);
  const c = chart.getContext('2d');
  c.setTransform(d, 0, 0, d, 0, 0);
  c.clearRect(0, 0, r.width, r.height);
  chartHits = [];
  const path = paths[selectedPath];
  if (!path) return;

  const styles = getComputedStyle(document.documentElement);
  const borderColor = styles.getPropertyValue('--border').trim() || '#354b59';
  const mutedColor = styles.getPropertyValue('--muted').trim() || '#a9bdc8';
  const accentColor = styles.getPropertyValue('--accent').trim() || '#2ec4a6';
  const dangerColor = styles.getPropertyValue('--danger').trim() || '#f06c75';
  const warnColor = styles.getPropertyValue('--warn').trim() || '#f2b354';

  const samples = path.samples;
  const ymax = Math.max(1e-12, ...samples.map((s) => s.radius || 0)) * 1.12;
  const xmax = Math.max(path.length, 1e-12);
  const left = 52, right = 16, top = 16, bottom = 30;
  const pw = Math.max(10, r.width - left - right);
  const ph = Math.max(10, r.height - top - bottom);

  // Subtle horizontal gridlines
  c.strokeStyle = borderColor;
  c.lineWidth = 1;
  c.setLineDash([3, 3]);
  for (let i = 1; i <= 3; i++) {
    const gy = top + (ph * i) / 4;
    c.beginPath();
    c.moveTo(left, gy);
    c.lineTo(r.width - right, gy);
    c.stroke();
  }
  c.setLineDash([]);

  // Axes
  c.strokeStyle = mutedColor;
  c.beginPath();
  c.moveTo(left, top);
  c.lineTo(left, r.height - bottom);
  c.lineTo(r.width - right, r.height - bottom);
  c.stroke();

  const factor = report.scale_mm_per_model_unit ?? 1;
  const unit = report.scale_mm_per_model_unit == null ? '模型单位' : 'mm';
  c.fillStyle = mutedColor;
  c.font = '11px system-ui';
  c.fillText(fmt(ymax * factor) + ' ' + unit, 4, top + 4);
  c.fillText('0', left - 14, r.height - bottom + 4);
  c.fillText('0', left, r.height - 10);
  const xLabel = fmt(xmax * factor) + ' ' + unit;
  c.fillText(xLabel, Math.max(left + 30, r.width - right - c.measureText(xLabel).width), r.height - 10);

  for (const s of samples) {
    const x = left + (s.arc_position / xmax) * pw;
    const y = s.radius == null ? r.height - bottom : r.height - bottom - (s.radius / ymax) * ph;
    const isSelected = selectedSample === s;
    c.fillStyle = s.radius == null ? dangerColor : accentColor;
    c.beginPath();
    c.arc(x, y, isSelected ? 5 : 3, 0, Math.PI * 2);
    c.fill();
    if (isSelected) {
      c.strokeStyle = warnColor;
      c.lineWidth = 2;
      c.stroke();
    }
    chartHits.push({ x, y, s });
  }
}

/* ---------------- Data Fetching & Plugins ---------------- */
async function getJSON(url) {
  const r = await fetch(apiURL(url));
  if (!r.ok) throw Error(url + ': ' + r.status);
  return r.json();
}

function mountValidationCard(box) {
  const slot = $('#slot_validation');
  if (slot) slot.append(box);
  else $('#acceptance').parentElement.insertAdjacentElement('afterend', box);
}

async function showReconstruction() {
  try {
    const value = await getJSON('/reconstruction_comparison.json');
    if (!value.available) return;
    const box = document.createElement('div');
    box.className = 'card';
    box.id = 'reconstruction';
    const heading = document.createElement('h2');
    heading.textContent = '重建＋测量的 GT 对比';
    heading.style.marginBottom = '8px';
    box.append(heading);
    const m = value.metrics;
    const text = document.createElement('p');
    text.textContent = `全图长度相对误差 ${pct(m.total_length_relative_error)}；未对应参考路径 ${m.missing_reference_paths} 条，额外输出路径 ${m.extra_output_paths} 条。半径条件误差 ${pct(m.radius_weighted_relative_error)}，配对区间占完整参考弧长 ${pct(m.radius_error_paired_reference_fraction)}。`;
    box.append(text);
    const note = document.createElement('p');
    note.className = 'muted';
    note.textContent = '参考为已保存的同源渲染器重放三角面，未认证历史表面的字节身份。此项包含重建误差，与测量器自身精度验收分开。';
    box.append(note);
    const actions = document.createElement('div');
    actions.className = 'action-row';
    for (const [url, label] of [['/export/reconstruction', 'GT 对比 CSV'], ['/reconstruction_comparison.json', 'GT 对比 JSON']]) {
      const a = document.createElement('a');
      a.className = 'action btn-sm';
      a.href = apiURL(url);
      a.textContent = label;
      actions.append(a);
    }
    box.append(actions);
    mountValidationCard(box);
  } catch { /* optional */ }
}

async function showConnectedValidation() {
  const box = document.createElement('div');
  box.className = 'card';
  box.id = 'connected_validation';
  const title = document.createElement('h2');
  title.textContent = '整连通截面测量验收';
  title.style.marginBottom = '8px';
  box.append(title);
  try {
    const value = await getJSON('/connected_validation.json');
    const text = document.createElement('p');
    if (!value.available) {
      text.textContent = '该结果尚无整连通截面的独立精度评分。交互查询会按原实体重新计算；旧版单分支评分不能替代这一口径。';
    } else {
      const m = value.metrics;
      text.textContent = `${value.precision_pass ? '此输入固定精度门槛通过。' : '此输入未通过全部固定精度门槛。'} 总长误差 ${pct(m.total_length_relative_error)}；半径误差 ${pct(m.radius_weighted_relative_error)}；参考半径弧长覆盖 ${pct(m.C_radius_ref)}；输出中心线半径有效率 ${pct(m.V_radius_out)}。`;
    }
    box.append(text);
    const note = document.createElement('p');
    note.className = 'muted';
    note.textContent = '半径为整个连通材料截面的面积等效半径；分叉混合截面保留并标注，孔洞面积扣除。单分支指标另列，两个覆盖率使用各自完整弧长分母。';
    box.append(note);
    if (value.output_section_audit) {
      const s = value.output_section_audit.summary;
      const p = document.createElement('p');
      p.textContent = `全部输出截面的独立几何复核：可配对弧长 ${pct(s.paired_arc_fraction)}，资格差异 ${s.availability_disagreements} 个站点。`;
      box.append(p);
    }
    if (value.available) {
      const a = document.createElement('a');
      a.className = 'action btn-sm';
      a.href = apiURL('/connected_validation.json');
      a.textContent = '查看绑定评分 JSON';
      box.append(a);
    }
  } catch (error) {
    box.append('评分证据读取失败：' + error.message);
  }
  mountValidationCard(box);
}

function bootInteraction() {
  interactionStarted = true;
  import('/model_delivery_interaction.js')
    .then((m) => m.installRootInteraction({
      report, paths, graph, scene,
      project: projectPoint,
      ray: sceneRay,
      surface: () => [surfacePositions, surfaceIndices],
      selected: () => selectedPath,
      select: (i) => { $('#path').value = i; choosePath(); },
      highlight: highlightSegments,
      container: $('#slot_interaction') || null,
      onModeChange: (label) => setViewportModeHint(label),
    }))
    .catch((e) => {
      const p = document.createElement('p');
      p.textContent = '交互测量不可用：' + e.message;
      ($('#slot_interaction') || $('#detail')).append(p);
    });
}

function renderIssues() {
  const q = ($('#issue_filter')?.value || '').trim().toLowerCase();
  const list = allFailures.filter((f) => {
    if (!q) return true;
    const text = (f.code + ' ' + (f.position ? f.position.join(' ') : '')).toLowerCase();
    return text.includes(q);
  });
  const box = $('#issues');
  box.replaceChildren();
  for (const f of list.slice(0, 60)) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'issue';
    b.textContent = f.code + (f.position ? ' @ ' + f.position.map((v) => v.toPrecision(4)).join(', ') : '');
    b.onclick = () => {
      $('#detail').textContent = JSON.stringify({
        ...f,
        endpoint: (report.geometric_endpoints || []).find((e) => e.node_id === f.node_id),
      }, null, 2);
    };
    box.append(b);
  }
  if (!list.length) {
    const p = document.createElement('small');
    p.className = 'muted';
    p.textContent = allFailures.length ? '无匹配的故障项。' : '当前测量没有记录缺失或未解决项。';
    box.append(p);
  }
}

async function copyCliText(text, btn) {
  try {
    if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text);
    const old = btn.textContent;
    btn.textContent = '已复制 ✓';
    setTimeout(() => { btn.textContent = old; }, 1300);
  } catch { /* ignore */ }
}

function qArg(s) {
  return /^[A-Za-z0-9_./:\\-]+$/.test(s) ? s : '"' + s.replace(/"/g, '`"') + '"';
}

function renderResultCliCommands() {
  const container = $('#cli_commands');
  if (!container) return;
  container.replaceChildren();
  const meas = metaInfo?.measurement_path || '<path_to_model_measurement.json>';
  const prefix = metaInfo?.prefix || '<path_to_run_prefix>';
  const firstPath = paths[0]?.path_id || 'path00000';
  const items = [
    ['查看结果摘要 (inspect)', `root-measurer inspect ${qArg(meas)}`],
    ['只读网页独立查看 (view)', `root-measurer view ${qArg(prefix)} --open-browser`],
    ['导出全部参数 CSV (export)', `root-measurer export ${qArg(prefix)} --kind parameters --output ${qArg('exports/model_parameters.csv')}`],
    ['增量计算形态指标 (morphology)', `root-measurer morphology ${qArg(meas)} --output ${qArg('analysis/morph_z_down')} --vertical-axis z --down-sign -1`],
    ['增量计算表型分布 (phenotype)', `root-measurer phenotype ${qArg(meas)} --output ${qArg('traits/run01/model')}`],
    ['现场查询根段弧长 (length)', `root-measurer length ${qArg(meas)} --path ${firstPath} --start 0.0 --end 0.5`],
    ['现场查询截面半径 (radius)', `root-measurer radius ${qArg(meas)} --path ${firstPath} --arc 0.5`],
  ];
  for (const [title, cmd] of items) {
    const item = document.createElement('div');
    item.className = 'cli-item';
    const head = document.createElement('div');
    head.className = 'cli-item-head';
    const strong = document.createElement('strong');
    strong.style.fontSize = '12.5px';
    strong.textContent = title;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-sm';
    btn.textContent = '复制';
    btn.onclick = () => copyCliText(cmd, btn);
    head.append(strong, btn);
    const pre = document.createElement('pre');
    pre.className = 'cli-box';
    pre.style.margin = '0';
    pre.textContent = cmd;
    item.append(head, pre);
    container.append(item);
  }
}

/* ---------------- Main Boot ---------------- */
async function main() {
  [report, delivery] = await Promise.all([getJSON('/measurement.json'), getJSON('/delivery.json')]);
  graph = report.candidate_centerline;
  validation = await getJSON('/validation.json');
  metaInfo = await getJSON('/meta.json').catch(() => null);
  initGL();

  const whole = await getJSON('/connected_validation.json').catch(() => ({ available: false }));
  if (whole.available) {
    validation = {
      ...validation,
      precision_status: whole.precision_pass ? 'PASSED_FIXED_GEOMETRY_GATES' : 'FAILED_FIXED_GATES',
      full_length_acceptance: whole.precision_pass ? 'PASSED_FIXED_LENGTH_GATES' : validation.full_length_acceptance,
      metrics: { ...(validation.metrics || {}), C_axis_ref: whole.metrics.C_axis_ref },
    };
  }

  const bounds = report.model_bounds;
  center = bounds.minimum.map((v, i) => (v + bounds.maximum[i]) / 2);
  extent = Math.max(...bounds.maximum.map((v, i) => v - bounds.minimum[i]), 1e-12);

  const [pos, ind] = await Promise.all([
    fetch(apiURL('/surface_positions.bin')).then((r) => r.arrayBuffer()),
    fetch(apiURL('/surface_indices.bin')).then((r) => r.arrayBuffer()),
  ]);
  surfacePositions = new Float32Array(pos);
  surfaceIndices = new Uint32Array(ind);
  surfaceVAO = vao(surfacePositions, surfaceIndices);
  surfaceCount = ind.byteLength / 4;

  if (graph) {
    const pts = new Float32Array(graph.points.flat());
    const indices = [];
    graph.adjacency.forEach((row, a) => row.forEach((b) => { if (a < b) indices.push(a, b); }));
    axisVAO = vao(pts, new Uint32Array(indices));
    axisCount = indices.length;
    const misses = (report.radius_curve?.rows || []).filter((r) => r.radius == null).flatMap((r) => r.position);
    graph.adjacency.forEach((row, i) => { if (!row.length) misses.push(...graph.points[i]); });
    (report.geometric_endpoints || []).filter((e) => e.status === 'endpoint_unresolved').forEach((e) => misses.push(...graph.points[e.node_id]));
    missingVAO = vao(new Float32Array(misses));
    missingCount = misses.length / 3;
  }

  const inherited = report.provenance.mode === 'inherited';
  const reused = ['reused_axis_new_sections', 'reused_mesh_target_new_challenges'].includes(report.provenance.mode);
  const coverage = { ...delivery.summary.coverage, ...(validation.metrics || {}) };

  if ($('#case_heading')) $('#case_heading').textContent = delivery.case_label;
  if (metaInfo?.run_id && $('#meta_run_badge')) {
    $('#meta_run_badge').textContent = metaInfo.run_id + (metaInfo.updated_at ? ' · ' + metaInfo.updated_at : '');
    $('#meta_run_badge').hidden = false;
  }
  if ($('#meta_stage_badge')) {
    $('#meta_stage_badge').textContent = report.entity_binding
      ? (report.entity_binding.stage === 'source_negative_indices' ? '原始占据' : '已实体化交付')
      : 'PLY 原三角面';
    $('#meta_stage_badge').hidden = false;
  }
  if ($('#meta_scale_badge')) {
    $('#meta_scale_badge').textContent = report.scale_mm_per_model_unit == null ? '未标定（模型单位）' : `毫米标定 (${report.scale_mm_per_model_unit} mm/unit)`;
    $('#meta_scale_badge').hidden = false;
  }
  if ($('#meta_precision_badge')) {
    const pBadge = $('#meta_precision_badge');
    if (validation.precision_status === 'PASSED_FIXED_GEOMETRY_GATES') {
      pBadge.textContent = '固定精度通过';
      pBadge.className = 'badge badge-good';
    } else if (validation.precision_status === 'FAILED_FIXED_GATES') {
      pBadge.textContent = '固定精度未通过';
      pBadge.className = 'badge badge-danger';
    } else {
      pBadge.textContent = '精度未评分';
      pBadge.className = 'badge';
    }
    pBadge.hidden = false;
  }

  $('#binding').textContent =
    delivery.case_label + ' · ' +
    (inherited ? '继承的同源完整模型结果' : reused ? (report.entity_binding ? '复用已核验轴，重测当前截面' : '复用同源网格目标轴，执行新挑战与原面测量') : (report.entity_binding ? '本次实体自动测量' : '本次网格自动测量')) + ' · ' +
    (report.entity_binding ? (report.entity_binding.stage === 'source_negative_indices' ? '原始占据阶段' : '已实体化交付阶段') : '独立 PLY 原三角面测量') + ' · ' +
    (report.scale_mm_per_model_unit == null ? '模型单位（未标定）' : '已设置毫米尺度');

  const scale = report.scale_mm_per_model_unit;
  const length = report.length?.value;
  for (const [value, label] of [
    [fmt(scale == null ? length : length * scale), '已提取长度 (' + (scale == null ? '模型单位' : 'mm') + ')'],
    [delivery.summary.paths, '路径'],
    [delivery.summary.automatic_nodes, '中心线节点'],
    [pct(coverage.V_radius_out), '单分支半径有效率'],
    [pct(coverage.C_axis_ref), '参考中心线覆盖率'],
    [pct(coverage.C_radius_ref), '单分支参考半径覆盖率'],
  ]) {
    const e = document.createElement('div');
    e.className = 'stat';
    e.textContent = value;
    const t = document.createElement('small');
    t.textContent = label;
    e.append(t);
    $('#stats').append(e);
  }

  const ends = report.geometric_endpoints || [];
  const estimated = ends.filter((e) => e.status === 'geometric_surface_estimate').length;
  $('#acceptance').textContent =
    (inherited ? '来源：已核验旧体部及半径报告，未重新提取。' : reused ? '来源：复用同源自动轴，重新计算端部及半径。' : (report.entity_binding ? '来源：实体元数据与 NPZ 直接计算。' : '来源：网格派生轴，半径使用原三角面；分辨率挑战不等于精度验收。')) +
    ` 几何表面端点估计：${estimated}/${ends.length}；不代表物理根尖。` +
    (estimated < ends.length ? ' 存在未解决几何端点，当前长度不能认证为完整端到端长度。' : '') +
    (validation.runtime_status?.startsWith('BLOCKED') || report.status === 'NATIVE_MEASUREMENT_BLOCKED' ? ' 运行状态：测量阻塞。' : ' 运行状态：已产生测量与导出，异常保留。') +
    (validation.precision_status === 'PASSED_FIXED_GEOMETRY_GATES' ? ' 此输入的固定几何精度指标通过。' : validation.precision_status === 'FAILED_FIXED_GATES' ? ' 此输入的固定精度指标未通过，请查看评分报告。' : validation.precision_status === 'REFERENCE_NOT_COMPARABLE' ? ' 参考与有限输入实体不等价，不能据此验收精度。' : ' 精度未评分；参考覆盖率未知。') +
    (validation.checks?.topology === false ? ' 参考路径连接匹配未通过，覆盖数值仅为当前候选对应统计。' : '') +
    (validation.full_length_acceptance === 'BLOCKED' ? ' 完整长度验收：阻塞。' : validation.full_length_acceptance === 'PASSED_FIXED_LENGTH_GATES' ? ' 此输入的固定完整长度指标通过。' : validation.complete_length_status === 'PARTIAL_COMPONENTS_WITHOUT_UNIQUE_AXIS' ? ' 孤立分量无唯一轴，完整模型长度仍不认证。' : ' 完整长度精度尚未认证。');

  $('#surface_note').textContent += delivery.surface.all_original_faces_displayed
    ? ` 原模型完整边界 ${delivery.surface.triangles} 个三角面，未降采样。`
    : ` 完整边界 ${delivery.surface.quads} 个四边面，未降采样。`;

  for (const [key, label] of [['paths', '路径 CSV'], ['samples', '沿线 CSV'], ['graph', '中心线 JSON']]) {
    const a = document.createElement('a');
    a.className = 'action';
    a.href = apiURL('/export/' + key);
    a.download = '';
    a.textContent = label;
    $('#downloads').append(a);
  }

  if (delivery.parameters) {
    const params = await getJSON('/parameters.json');
    const card = $('#parameter_card');
    card.hidden = false;
    const unitLabel = (value) => value.replace(/normalized_model_coordinates|normalized_model_units|model_units/g, '模型单位').replace('count', '');
    const byName = Object.fromEntries(params.metrics.map((m) => [m.parameter, m]));
    $('#stats').replaceChildren();
    for (const key of [
      params.complete_model_length_available ? 'model_length' : 'extracted_axis_length',
      byName.connected_section_radius_mean ? 'connected_section_radius_mean' : 'radius_mean',
      byName.connected_section_diameter_mean ? 'connected_section_diameter_mean' : 'diameter_mean',
      'volume',
      'surface_area',
    ]) {
      const m = byName[key];
      if (!m) continue;
      const e = document.createElement('div');
      e.className = 'stat';
      e.textContent = m.value == null ? '未能可靠测得' : fmt(m.value);
      const label = document.createElement('small');
      label.textContent = m.label + (unitLabel(m.unit) ? ' (' + unitLabel(m.unit) + ')' : '') + (m.covered_arc_fraction == null ? '' : ' · ' + pct(m.covered_arc_fraction));
      e.append(label);
      $('#stats').append(e);
    }
    for (const [value, label] of [
      [pct(coverage.V_radius_out), '单分支半径有效率'],
      [estimated + '/' + ends.length, '几何端点'],
      [delivery.summary.paths, '几何路径'],
    ]) {
      const e = document.createElement('div');
      e.className = 'stat';
      e.textContent = value;
      const t = document.createElement('small');
      t.textContent = label;
      e.append(t);
      $('#stats').append(e);
    }

    const morphologyKeys = new Set((params.morphology?.metrics || []).map((m) => m.parameter));
    const tableWrap = document.createElement('div');
    tableWrap.className = 'table-wrap';
    const tbl = document.createElement('table');
    tbl.innerHTML = '<thead><tr><th>参数</th><th>数值</th><th>单位</th><th>有效弧长</th></tr></thead>';
    const tbody = document.createElement('tbody');
    for (const metric of params.metrics.filter((m) => !morphologyKeys.has(m.parameter))) {
      const tr = document.createElement('tr');
      const tdName = document.createElement('td');
      tdName.textContent = metric.label;
      const tdVal = document.createElement('td');
      tdVal.className = 'num';
      tdVal.textContent = metric.value == null ? '未能可靠测得' : (metric.unit === 'count' ? String(metric.value) : fmt(metric.value));
      const tdUnit = document.createElement('td');
      tdUnit.textContent = unitLabel(metric.unit) || '—';
      const tdCov = document.createElement('td');
      tdCov.className = 'num';
      tdCov.textContent = metric.covered_arc_fraction == null ? '—' : pct(metric.covered_arc_fraction);
      tr.append(tdName, tdVal, tdUnit, tdCov);
      tbody.append(tr);
    }
    tbl.append(tbody);
    tableWrap.append(tbl);
    $('#parameters').replaceChildren(tableWrap);

    import('/model_delivery_morphology.js')
      .then((m) => m.installMorphology({
        apiURL,
        after: card,
        container: $('#slot_morphology') || null,
        initialSettings: params.morphology?.settings,
      }))
      .catch((e) => console.error('形态指标加载失败', e));

    for (const [key, label] of [['parameters', '参数 CSV'], ['parameters_json', '参数 JSON']]) {
      const a = document.createElement('a');
      a.className = 'action';
      a.href = apiURL('/export/' + key);
      a.download = '';
      a.textContent = label;
      $('#downloads').append(a);
    }
  }

  const g = await getJSON('/graph.json');
  delivery.path_definitions = g.paths;
  paths = tablePaths();
  if ($('#path_count_badge')) $('#path_count_badge').textContent = paths.length + ' 条路径';
  paths.forEach((p, i) => {
    const o = document.createElement('option');
    o.value = i;
    o.textContent = p.path_id + ' · ' + fmt(p.length * (scale || 1)) + (scale ? ' mm' : ' 模型单位');
    $('#path').append(o);
  });

  allFailures = [...(report.failures || [])].sort(
    (a, b) => (b.code === 'GEOMETRIC_ENDPOINT_UNRESOLVED' ? 2 : b.code.endsWith('PIPELINE_BLOCKED') ? 3 : 0)
            - (a.code === 'GEOMETRIC_ENDPOINT_UNRESOLVED' ? 2 : a.code.endsWith('PIPELINE_BLOCKED') ? 3 : 0)
  );
  if ($('#issue_badge')) {
    $('#issue_badge').textContent = String(allFailures.length);
    $('#issue_badge').className = 'badge ' + (allFailures.length ? 'badge-warn' : 'badge-good');
  }
  $('#issue_count').textContent = `${allFailures.length} 项；下方显示前 60 项，完整记录保留在 CSV / 测量 JSON。`;
  renderIssues();
  renderResultCliCommands();

  choosePath();
  draw();
  showConnectedValidation();
  showReconstruction();
  window.nativeDeliveryReady = true;

  import('/model_delivery_phenotyping.js')
    .then((m) => m.installPhenotyping({
      apiURL, report, graph, paths, scene,
      project: projectPoint,
      after: $('#parameter_card') || $('#downloads').parentElement,
      container: $('#slot_phenotyping') || null,
      highlight: highlightSegments,
      onPickModeChange: (active) => setViewportModeHint(active ? '表型选点模式：左键点击轴节点，右键旋转' : ''),
      onReviewCount: (pending) => {
        const badge = $('#tab_review_badge');
        if (!badge) return;
        badge.textContent = String(pending);
        badge.hidden = !pending;
      },
    }))
    .then(() => { window.nativePhenotypesReady = true; })
    .catch((e) => {
      const p = document.createElement('p');
      p.textContent = '根轴性状未能加载：' + e.message;
      ($('#slot_phenotyping') || $('#detail')).append(p);
    });
}

/* ---------------- Scene & Chart Interactions ---------------- */
let drag = null;
scene.onpointerdown = (e) => { drag = [e.clientX, e.clientY]; scene.setPointerCapture(e.pointerId); };
scene.onpointermove = (e) => {
  if (!drag) return;
  yaw += (e.clientX - drag[0]) * 0.008;
  pitch = Math.max(-1.5, Math.min(1.5, pitch + (e.clientY - drag[1]) * 0.008));
  drag = [e.clientX, e.clientY];
  draw();
};
scene.onpointerup = () => { drag = null; };
scene.onwheel = (e) => {
  e.preventDefault();
  zoom = Math.max(0.1, Math.min(50, zoom * Math.exp(-e.deltaY * 0.001)));
  draw();
};

const CAM_PRESETS = {
  iso: [0.7, -0.4],
  px: [Math.PI / 2, 0],
  py: [0, 0],
  pz: [0, -Math.PI / 2 + 0.02],
};

for (const btn of $$('[data-cam]')) {
  btn.onclick = () => {
    const preset = CAM_PRESETS[btn.dataset.cam];
    if (!preset) return;
    [yaw, pitch] = preset;
    zoom = 1;
    draw();
  };
}

$('#reset').onclick = () => { yaw = 0.7; pitch = -0.4; zoom = 1; draw(); };

if ($('#canvas_bg_toggle')) {
  $('#canvas_bg_toggle').onclick = () => {
    lightCanvas = !lightCanvas;
    $('#canvas_bg_toggle').textContent = lightCanvas ? '暗底' : '亮底';
    draw();
  };
}

for (const name of ['surface', 'axis', 'missing', 'opacity']) {
  const el = $('#' + name);
  if (el) {
    el.oninput = () => {
      if (name === 'opacity' && $('#opacity_val')) {
        $('#opacity_val').textContent = Math.round(Number(el.value) * 100) + '%';
      }
      draw();
    };
  }
}

$('#path').onchange = choosePath;
if ($('#issue_filter')) $('#issue_filter').oninput = renderIssues;

chart.onclick = (e) => {
  const r = chart.getBoundingClientRect();
  const x = e.clientX - r.left;
  const y = e.clientY - r.top;
  const best = chartHits.map((p) => ({ ...p, d: Math.hypot(p.x - x, p.y - y) })).sort((a, b) => a.d - b.d)[0];
  if (best && best.d < 16) {
    selectedSample = best.s;
    const sample = best.s;
    const f = report.scale_mm_per_model_unit ?? 1;
    $('#detail').textContent = JSON.stringify({
      path_id: paths[selectedPath]?.path_id,
      units: report.scale_mm_per_model_unit == null ? report.coordinate_units : 'mm',
      arc_position: sample.arc_position * f,
      radius: sample.radius == null ? null : sample.radius * f,
      position: sample.position?.map((v) => v * f),
      normal: sample.normal,
      status: sample.status,
      available: sample.available,
      centroid_offset: sample.centroid_offset == null ? null : sample.centroid_offset * f,
    }, null, 2);
    plot();
  }
};

if (typeof ResizeObserver !== 'undefined') {
  const ro = new ResizeObserver(() => { draw(); plot(); });
  ro.observe(scene);
  ro.observe(chart);
}
window.onresize = () => { draw(); plot(); };

main().catch((e) => {
  $('#binding').textContent = '读取失败：' + e.message;
  console.error(e);
});
