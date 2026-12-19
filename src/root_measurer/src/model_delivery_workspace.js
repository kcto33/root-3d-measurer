'use strict';

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const token = document.querySelector('meta[name="root-local-token"]')?.content || '';

const PHASES = {
  mesh_resolution: '网格分辨率与相位挑战',
  mesh_axis_body: '网格中心线体部校正',
  load_entity: '读取原生实体',
  entity_loaded: '实体读取完成',
  skeleton: '自动提取中心线',
  skeleton_complete: '骨架生成完成',
  body_correction: '体部校正',
  graph_quotient: '保留真实环的图表示',
  junction_correction: '分叉原面校正',
  junction_correction_complete: '分叉校正完成',
  geometric_endpoints: '有限实体端部追踪',
  axis_candidate: '补充端部测量',
  axis_candidate_progress: '补充中心线与端点计算',
  axis_candidate_selected: '端部候选通过，继续测量',
  radius: '原实体截面半径',
  exports_and_original_boundary: '生成导出及边界显示',
  measurement_written: '保存测量结果',
  complete: '结果已生成',
  pipeline_blocked: '测量阻塞',
};

const CLI_CHEATSHEET = [
  ['gui', '工作台', '启动本机 HTTP 工作台（127.0.0.1），支持预载入模型路径'],
  ['view', '查看器', '以只读本地网页打开单份测量结果或运行目录'],
  ['demo', '演示', '现场生成 straight / curve / branching_y / loop 合成实体'],
  ['import-volume', '导入', '将 .npy / .npz / .tif 体素转换为 SHA 绑定原生实体包'],
  ['measure', '测量', '自动测量原生实体、三维体素或闭合三角网格 PLY'],
  ['batch', '批量', '顺序测量 JSON 清单或多个直接路径，保留全部失败与分母'],
  ['list', '巡检', '列出工作区全部历史单模型结果与批次（含运行号、时间与状态）'],
  ['inspect', '巡检', '只读查看工作区、结果、批次、实体、体素或 PLY 的元数据与参数'],
  ['export', '导出', '校验 SHA 绑定后导出 paths/samples/graph/parameters/morphology/depth_profile'],
  ['morphology', '分析', '增量计算 17 项植物形态指标与 10 层深度分布，不改写原测量'],
  ['phenotype', '分析', '增量计算直径/方向/空间分布与人工确认根轴性状，导出 7 个文件'],
  ['length', '查询', '计算显式指定单段或多段有序根段的三维弧长'],
  ['radius', '查询', '在连续轴位置现场计算原实体连通截面等效半径'],
  ['score', '评分', '对照独立 reference_graph.json 执行分离式精度评分'],
];

const stateCache = {
  workspace: 'runs/default',
  version: '0.3.2',
  entities: [],
  jobs: [],
  batches: [],
  deliveries: [],
};

let currentResultId = '';
let selectedEntityId = '';
let operationError = '';
let inputKinds = {};
let pendingJobId = '';
let activeView = 'single';

/* ---------------- Theme Management ---------------- */
function applyTheme(theme) {
  const normalized = theme === 'light' ? 'light' : 'dark';
  document.documentElement.dataset.theme = normalized;
  localStorage.setItem('root_measurer_theme', normalized);
  $('#theme_toggle').textContent = normalized === 'dark' ? '浅色模式' : '深色模式';
  const frame = $('#viewer');
  if (frame?.contentWindow) {
    try {
      frame.contentWindow.postMessage({ type: 'root-measurer-theme', theme: normalized }, window.location.origin);
    } catch { /* ignore */ }
  }
}

applyTheme(localStorage.getItem('root_measurer_theme') || 'dark');
$('#theme_toggle').onclick = () => {
  applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
};

window.addEventListener('storage', (ev) => {
  if (ev.key === 'root_measurer_theme' && ev.newValue) applyTheme(ev.newValue);
});

/* ---------------- View Switching ---------------- */
function switchView(view) {
  activeView = view;
  for (const name of ['single', 'batch', 'viewer', 'cli']) {
    $('#view_' + name).hidden = name !== view;
  }
  for (const btn of $$('.nav-btn')) {
    const on = btn.dataset.view === view;
    btn.classList.toggle('active', on);
    btn.setAttribute('aria-selected', String(on));
  }
  $('#main_stage').classList.toggle('viewer-mode', view === 'viewer');
  if (view === 'cli') renderBuilderCli();
}

for (const btn of $$('.nav-btn')) {
  btn.onclick = () => switchView(btn.dataset.view);
}

/* ---------------- HTTP & Helpers ---------------- */
async function post(url, data) {
  const response = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Root-Local-Token': token },
    body: JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok) throw Error(result.error || response.status);
  return result;
}

async function copyText(text, buttonEl) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.append(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
    }
    if (buttonEl) {
      const prev = buttonEl.textContent;
      buttonEl.textContent = '已复制 ✓';
      setTimeout(() => { buttonEl.textContent = prev; }, 1400);
    }
  } catch {
    if (buttonEl) buttonEl.textContent = '请手动复制';
  }
}

function quoteArg(value, shell = 'powershell') {
  const str = String(value);
  if (/^[A-Za-z0-9_./:\\-]+$/.test(str)) return str;
  if (shell === 'posix') return "'" + str.replace(/'/g, "'\\''") + "'";
  return '"' + str.replace(/"/g, '`"') + '"';
}

function parseVectorInput(id) {
  const raw = $(id).value.trim();
  if (!raw) return null;
  const values = raw.split(/[,\s]+/).map(Number);
  if (values.some((v) => !Number.isFinite(v))) throw Error('体素参数必须是有限数值');
  return values;
}

function volumeOptions() {
  const pitch = $('#voxel_pitch').value;
  const target = $('#voxel_resample_pitch').value;
  return {
    voxel_pitch: pitch ? Number(pitch) : null,
    voxel_spacing: parseVectorInput('#voxel_spacing'),
    voxel_labels: parseVectorInput('#voxel_labels'),
    voxel_axis_order: $('#voxel_axis_order').value,
    voxel_threshold: Number($('#voxel_threshold').value || 0),
    voxel_array_key: $('#voxel_array_key').value.trim() || null,
    voxel_unit: $('#voxel_unit').value || null,
    voxel_metadata: $('#voxel_metadata').value.trim() || null,
    voxel_resample_pitch: target ? Number(target) : null,
  };
}

function safeVolumeOptions() {
  try { return volumeOptions(); } catch { return null; }
}

function showMeshSettings() {
  const kind = inputKinds[$('#entity').value];
  $('#mesh_settings').hidden = kind !== 'triangle_ply';
  if (kind === 'voxel_volume') $('#voxel_settings').open = true;
  updateSingleCliPreview();
}

/* ---------------- Real-time CLI Previews ---------------- */
function appendVoxelFlags(parts, opts, shell, short = false) {
  if (!opts) return;
  const p = short ? '--' : '--voxel-';
  if (opts.voxel_pitch != null) parts.push(p + 'pitch', String(opts.voxel_pitch));
  if (opts.voxel_spacing?.length === 3) parts.push(p + 'spacing', ...opts.voxel_spacing.map(String));
  if (opts.voxel_axis_order && opts.voxel_axis_order !== 'auto') parts.push(p + 'axis-order', opts.voxel_axis_order);
  if (opts.voxel_labels?.length) parts.push(p + 'labels', ...opts.voxel_labels.map(String));
  else if (opts.voxel_threshold && opts.voxel_threshold !== 0) parts.push(p + 'threshold', String(opts.voxel_threshold));
  if (opts.voxel_unit) parts.push(p + 'unit', opts.voxel_unit);
  if (opts.voxel_array_key) parts.push(p + 'array-key', quoteArg(opts.voxel_array_key, shell));
  if (opts.voxel_metadata) parts.push(p + 'metadata', quoteArg(opts.voxel_metadata, shell));
  if (opts.voxel_resample_pitch != null) parts.push(p + 'resample-pitch', String(opts.voxel_resample_pitch));
}

function buildMeasureCommand(shell = 'powershell') {
  const entity = stateCache.entities.find((e) => e.id === $('#entity').value);
  const modelPath = entity?.path || $('#entity_path').value.trim() || '<模型路径>';
  const parts = ['root-measurer', 'measure', quoteArg(modelPath, shell), '--workspace', quoteArg(stateCache.workspace, shell)];
  const scale = $('#scale').value.trim();
  if (scale) parts.push('--scale-mm', scale);
  const workers = Number($('#section_workers').value || 1);
  if (workers !== 1) parts.push('--section-workers', String(workers));
  const vAxis = $('#vertical_axis').value;
  const dSign = $('#down_sign').value;
  if (vAxis !== 'z') parts.push('--vertical-axis', vAxis);
  if (dSign !== '-1') parts.push('--down-sign', dSign);
  const kind = entity?.input_kind;
  if (kind === 'triangle_ply') {
    const mp = $('#mesh_pitch').value.trim();
    const mr = $('#mesh_reason').value.trim();
    if (mp) parts.push('--mesh-target-pitch', mp);
    if (mr) parts.push('--mesh-target-reason', quoteArg(mr, shell));
  }
  if (kind === 'voxel_volume' || !kind) {
    appendVoxelFlags(parts, safeVolumeOptions(), shell, false);
  }
  return parts.join(' ');
}

function buildBatchCommand(shell = 'powershell') {
  const manifest = $('#batch_manifest').value.trim();
  const raw = $('#batch_inputs').value.trim();
  const parts = ['root-measurer', 'batch'];
  if (manifest) {
    parts.push(quoteArg(manifest, shell));
  } else if (raw && !raw.startsWith('{') && !raw.startsWith('[')) {
    const lines = raw.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    if (lines.length) parts.push(...lines.slice(0, 6).map((p) => quoteArg(p, shell)));
    else parts.push(quoteArg('inputs.json', shell));
  } else {
    parts.push(quoteArg('inputs.json', shell));
  }
  parts.push('--workspace', quoteArg(stateCache.workspace, shell));
  const scale = $('#scale').value.trim();
  if (scale) parts.push('--scale-mm', scale);
  const workers = Number($('#section_workers').value || 1);
  if (workers !== 1) parts.push('--section-workers', String(workers));
  const vAxis = $('#vertical_axis').value;
  const dSign = $('#down_sign').value;
  if (vAxis !== 'z') parts.push('--vertical-axis', vAxis);
  if (dSign !== '-1') parts.push('--down-sign', dSign);
  appendVoxelFlags(parts, safeVolumeOptions(), shell, false);
  return parts.join(' ');
}

function updateSingleCliPreview() {
  $('#single_cli_preview').textContent = buildMeasureCommand('powershell');
  $('#batch_cli_preview').textContent = buildBatchCommand('powershell');
}

/* ---------------- Status Badges & Run Identity ---------------- */
function provenanceLabel(mode) {
  if (mode === 'inherited') return '继承';
  if (mode === 'reused_axis_new_sections') return '复用轴/新截面';
  if (mode === 'reused_mesh_target_new_challenges') return '复用目标轴';
  return '本次测量';
}

function lengthBadgeInfo(delivery) {
  const st = delivery.complete_length_status || '';
  if (delivery.runtime_status?.startsWith('BLOCKED')) return ['阻塞', 'badge-danger'];
  if (st === 'GEOMETRIC_ENDPOINT_ESTIMATES_AVAILABLE' || st === 'CLOSED_AXES_NO_GEOMETRIC_ENDPOINTS') return ['完整轴', 'badge-good'];
  if (st.startsWith('BLOCKED') || st.startsWith('PARTIAL')) return ['部分轴', 'badge-warn'];
  return ['已输出', ''];
}

function precisionBadgeInfo(delivery) {
  const p = delivery.precision_status;
  if (p === 'PASSED_FIXED_GEOMETRY_GATES') return ['评分通过', 'badge-good'];
  if (p === 'FAILED_FIXED_GATES') return ['评分未过', 'badge-danger'];
  if (p === 'REFERENCE_NOT_COMPARABLE') return ['参考不可比', 'badge-warn'];
  return ['未评分', ''];
}

function openResult(resultId, switchToViewer = true) {
  if (!resultId) return;
  currentResultId = resultId;
  const rec = stateCache.deliveries.find((d) => d.id === resultId);
  const frame = $('#viewer');
  const targetUrl = '/result/' + resultId + '/';
  if (frame.getAttribute('src') !== targetUrl) {
    frame.src = targetUrl;
  }
  frame.hidden = false;
  $('#viewer_empty').hidden = true;
  if ($('#viewer_select')) $('#viewer_select').value = resultId;
  const openTab = $('#viewer_open_tab');
  openTab.href = targetUrl;
  openTab.hidden = false;
  if (rec) {
    $('#viewer_run_badge').textContent = rec.run_id || resultId.slice(0, 8);
    $('#viewer_run_badge').hidden = false;
    $('#viewer_time_badge').textContent = rec.updated_at || '';
    $('#viewer_time_badge').hidden = !rec.updated_at;
  }
  renderResultsList();
  if (switchToViewer) switchView('viewer');
}

function renderResultsList() {
  const container = $('#results');
  const q = ($('#result_filter').value || '').trim().toLowerCase();
  const list = stateCache.deliveries.filter((d) => {
    if (!q) return true;
    const hay = [d.run_id, d.label, d.updated_at, d.provenance, d.precision_status, d.complete_length_status].join(' ').toLowerCase();
    return hay.includes(q);
  });
  $('#results_count_hint').textContent = list.length + ' / ' + stateCache.deliveries.length + ' 项';
  container.replaceChildren();
  if (!list.length) {
    const empty = document.createElement('small');
    empty.className = 'muted';
    empty.style.padding = '8px 4px';
    empty.textContent = stateCache.deliveries.length ? '没有匹配的运行记录。' : '尚无测量结果；开始自动测量后显示在此处。';
    container.append(empty);
    return;
  }
  for (const result of list) {
    const a = document.createElement('a');
    a.className = 'result-item' + (result.id === currentResultId ? ' active' : '');
    a.href = '/result/' + result.id + '/';

    const top = document.createElement('div');
    top.className = 'result-item-top';
    const title = document.createElement('span');
    title.className = 'result-item-title';
    title.textContent = result.label;
    title.title = result.label;
    const runBadge = document.createElement('span');
    runBadge.className = 'badge badge-accent mono';
    runBadge.textContent = result.run_id || result.id.slice(0, 6);
    top.append(title, runBadge);

    const meta = document.createElement('div');
    meta.className = 'result-item-meta';
    const [lenText, lenCls] = lengthBadgeInfo(result);
    const [precText, precCls] = precisionBadgeInfo(result);
    for (const [text, cls] of [[lenText, lenCls], [precText, precCls], [provenanceLabel(result.provenance), '']]) {
      const b = document.createElement('span');
      b.className = 'badge' + (cls ? ' ' + cls : '');
      b.textContent = text;
      meta.append(b);
    }

    const foot = document.createElement('div');
    foot.className = 'result-item-meta';
    const vRad = result.summary?.coverage?.V_radius_out;
    foot.textContent = (result.updated_at || '') + (typeof vRad === 'number' ? ' · 有效半径 ' + (vRad * 100).toFixed(1) + '%' : '');

    a.append(top, meta, foot);
    a.onclick = (e) => {
      e.preventDefault();
      openResult(result.id, true);
    };
    container.append(a);
  }
}

function syncViewerSelect() {
  const sel = $('#viewer_select');
  sel.replaceChildren();
  for (const r of stateCache.deliveries) {
    const o = document.createElement('option');
    o.value = r.id;
    o.textContent = `${r.run_id || r.id.slice(0, 6)} · ${r.label} (${r.updated_at || provenanceLabel(r.provenance)})`;
    sel.append(o);
  }
  if (currentResultId && stateCache.deliveries.some((d) => d.id === currentResultId)) {
    sel.value = currentResultId;
  }
}

/* ---------------- Refresh Polling ---------------- */
async function refresh(preferred) {
  try {
    const state = await fetch('/api/state').then((r) => r.json());
    stateCache.workspace = state.workspace || stateCache.workspace;
    stateCache.version = state.version || stateCache.version;
    stateCache.entities = state.entities || [];
    stateCache.jobs = state.jobs || [];
    stateCache.batches = state.batches || [];
    stateCache.deliveries = state.deliveries || [];

    $('#app_version').textContent = 'v' + stateCache.version;
    $('#workspace_path').textContent = stateCache.workspace;
    $('#workspace_path').title = stateCache.workspace;
    $('#nav_entities_count').textContent = String(stateCache.entities.length);
    $('#nav_batches_count').textContent = String(stateCache.batches.length);
    $('#nav_results_count').textContent = String(stateCache.deliveries.length);

    const entity = $('#entity');
    selectedEntityId = preferred || entity.value || selectedEntityId;
    entity.replaceChildren();
    inputKinds = {};
    for (const value of stateCache.entities) {
      inputKinds[value.id] = value.input_kind || 'native_entity';
      const o = document.createElement('option');
      o.value = value.id;
      const kindLabel = value.input_kind === 'triangle_ply' ? '三角网格' : value.input_kind === 'voxel_volume' ? '三维体素' : '原生实体';
      o.textContent = `${value.label} · ${kindLabel}`;
      entity.append(o);
    }
    if ([...entity.options].some((o) => o.value === selectedEntityId)) {
      entity.value = selectedEntityId;
    }
    showMeshSettings();

    // Render jobs
    const jobsEl = $('#jobs');
    jobsEl.replaceChildren();
    let running = false;
    let runningBanner = null;
    if (!stateCache.jobs.length) {
      const empty = document.createElement('small');
      empty.className = 'muted';
      empty.textContent = '尚无本次会话的任务记录。选择模型并点击“开始自动测量”。';
      jobsEl.append(empty);
    }
    for (const job of [...stateCache.jobs].reverse()) {
      running ||= job.running;
      const card = document.createElement('div');
      card.className = 'job-card job';
      const p = job.progress || {};
      const statusText = job.running
        ? (PHASES[p.phase] || '准备中')
        : job.supervision?.stop_reason === 'USER_CANCELLED'
          ? '已取消'
          : job.measurement_blocked
            ? '完整测量阻塞（保留部分结果）'
            : job.exit_code === 0
              ? '运行结束'
              : '运行失败（保留日志）';
      const badgeCls = job.running
        ? 'badge-info'
        : job.supervision?.stop_reason === 'USER_CANCELLED' || job.measurement_blocked
          ? 'badge-warn'
          : job.exit_code === 0
            ? 'badge-good'
            : 'badge-danger';

      const head = document.createElement('div');
      head.className = 'job-card-head';
      const name = document.createElement('strong');
      name.textContent = job.entity_label;
      const badge = document.createElement('span');
      badge.className = 'badge ' + badgeCls;
      badge.textContent = statusText;
      head.append(name, badge);
      card.append(head);

      const meta = document.createElement('small');
      meta.className = 'muted num';
      const progressText = p.processed
        ? ` · 进度 ${p.processed}/${p.total}`
        : p.nodes_processed
          ? ` · 节点 ${p.nodes_processed}/${p.total_nodes}`
          : '';
      meta.textContent = `耗时 ${Math.round(job.elapsed_seconds)} 秒${progressText}`;
      card.append(meta);

      if (job.running && ((p.processed && p.total) || (p.nodes_processed && p.total_nodes))) {
        const ratio = p.processed ? p.processed / p.total : p.nodes_processed / p.total_nodes;
        const track = document.createElement('div');
        track.className = 'progress-track';
        const fill = document.createElement('div');
        fill.className = 'progress-fill';
        fill.style.width = Math.min(100, Math.max(4, ratio * 100)).toFixed(1) + '%';
        track.append(fill);
        card.append(track);
      }

      const actions = document.createElement('div');
      actions.className = 'action-row';
      if (job.running) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'btn-danger btn-sm';
        b.textContent = '取消测量';
        b.onclick = async () => { await post('/api/cancel', { job_id: job.id }); await refresh(); };
        actions.append(b);
        runningBanner = { label: job.entity_label, status: statusText, elapsed: Math.round(job.elapsed_seconds), cancel: b.onclick };
      } else if (job.result_id) {
        const openBtn = document.createElement('button');
        openBtn.type = 'button';
        openBtn.className = 'btn-sm';
        openBtn.textContent = '查看 3D 结果 →';
        openBtn.onclick = () => openResult(job.result_id, true);
        actions.append(openBtn);
      }
      if (actions.childElementCount) card.append(actions);
      jobsEl.append(card);
    }

    // Render batches
    const batchesEl = $('#batches');
    batchesEl.replaceChildren();
    if (!stateCache.batches.length) {
      const empty = document.createElement('small');
      empty.className = 'muted';
      empty.textContent = '尚无批量测量历史。';
      batchesEl.append(empty);
    }
    for (const batch of [...stateCache.batches].reverse()) {
      running ||= batch.running;
      const card = document.createElement('div');
      card.className = 'job-card';

      const head = document.createElement('div');
      head.className = 'job-card-head';
      const title = document.createElement('strong');
      title.textContent = `${batch.run_id || batch.id.slice(0, 6)} · ${batch.total} 个模型`;
      const bStatus = document.createElement('span');
      bStatus.className = 'badge ' + (batch.running ? 'badge-info' : batch.summary ? (batch.summary.failed_count ? 'badge-warn' : 'badge-good') : 'badge-warn');
      bStatus.textContent = batch.running
        ? `计算第 ${(batch.progress?.index ?? 0) + 1}/${batch.total}`
        : batch.summary
          ? (batch.summary.failed_count ? '完成（含失败）' : '完成')
          : '待确认';
      head.append(title, bStatus);
      card.append(head);

      const desc = document.createElement('small');
      desc.className = 'muted';
      desc.textContent = batch.summary
        ? `${batch.updated_at ? batch.updated_at + ' · ' : ''}完整几何轴 ${batch.summary.measurements.filter((r) => r.complete_length).length}/${batch.total}；失败 ${batch.summary.failed_count || 0}，取消 ${batch.summary.cancelled_count || 0}`
        : batch.running
          ? `已耗时 ${Math.round(batch.elapsed_seconds)} 秒`
          : `${batch.updated_at ? batch.updated_at + ' · ' : ''}尚无结束汇总，已有进度记录保留。`;
      card.append(desc);

      const actions = document.createElement('div');
      actions.className = 'action-row';
      if (batch.running) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'btn-danger btn-sm';
        b.textContent = '取消批量任务';
        b.onclick = async () => { await post('/api/cancel', { batch_id: batch.id }); await refresh(); };
        actions.append(b);
        runningBanner = { label: `批量 (${batch.total})`, status: bStatus.textContent, elapsed: Math.round(batch.elapsed_seconds), cancel: b.onclick };
      }
      if (batch.summary) {
        const fmts = batch.summary.schema === 'root-measurer-batch-v002' ? ['csv', 'json', 'parameters'] : ['csv', 'json'];
        for (const format of fmts) {
          const a = document.createElement('a');
          a.className = 'btn btn-sm';
          a.href = `/api/batches/${batch.id}/${format}`;
          a.textContent = format === 'parameters' ? '全部参数 CSV' : '批量汇总 ' + format.toUpperCase();
          actions.append(a);
        }
      } else if (Object.keys(batch.progress || {}).length) {
        const a = document.createElement('a');
        a.className = 'btn btn-sm';
        a.href = `/api/batches/${batch.id}/progress`;
        a.textContent = '已有进度 JSONL';
        actions.append(a);
      }
      if (actions.childElementCount) card.append(actions);
      batchesEl.append(card);
    }

    // Topbar & Sidebar active job indicator
    $('#live_status_dot').className = 'status-dot' + (running ? ' running' : '');
    $('#live_status_text').textContent = running ? '测量运行中' : '本机就绪';
    const foot = $('#sidebar_active_job');
    if (runningBanner) {
      foot.hidden = false;
      foot.replaceChildren();
      const row = document.createElement('div');
      row.className = 'job-card-head';
      const info = document.createElement('small');
      info.textContent = `${runningBanner.label} · ${runningBanner.status} (${runningBanner.elapsed}s)`;
      const cbtn = document.createElement('button');
      cbtn.type = 'button';
      cbtn.className = 'btn-danger btn-sm';
      cbtn.textContent = '取消';
      cbtn.onclick = runningBanner.cancel;
      row.append(info, cbtn);
      foot.append(row);
    } else {
      foot.hidden = true;
    }

    $('#start').disabled = running || !stateCache.entities.length;
    $('#batch_start').disabled = running;

    const msg = $('#message');
    if (operationError) {
      msg.textContent = operationError;
      msg.className = 'banner bad';
    } else {
      msg.className = 'banner';
      msg.textContent = running
        ? '测量进行中，可随时取消；已完成的测量结果仍可在左侧自由查看。'
        : stateCache.entities.length
          ? '已载入模型，可直接开始自动测量。每次运行自动分配独立 run 目录并保留全部溯源日志。'
          : '请点击“选择本地文件”或粘贴原生实体目录/JSON、三维体素 (.npy/.npz/.tif) 或闭合三角网格 (.ply) 路径。';
    }

    // Auto-open completed pending job
    const completed = stateCache.jobs.find(
      (j) => j.id === pendingJobId && !j.running && j.result_id && stateCache.deliveries.some((r) => r.id === j.result_id)
    );
    if (completed) {
      pendingJobId = '';
      openResult(completed.result_id, true);
    } else {
      syncViewerSelect();
      renderResultsList();
      if (!currentResultId && stateCache.deliveries.length) {
        openResult(stateCache.deliveries[0].id, false);
      }
    }
    updateSingleCliPreview();
  } catch (e) {
    $('#message').textContent = '无法连接本地工作台服务：' + e.message;
    $('#message').className = 'banner bad';
  }
}

/* ---------------- Interactive CLI Builder Tab ---------------- */
const CLI_SCHEMAS = {
  measure: {
    hint: '受监督工作进程执行自动测量，不覆盖历史运行；体素与 PLY 参数按需附加。',
    fields: [
      { id: 'model', label: '模型路径（实体 / 体素 / PLY）', default: () => stateCache.entities.find((e) => e.id === $('#entity').value)?.path || 'runs/demo_inputs/straight' },
      { id: 'workspace', label: '工作区目录', default: () => stateCache.workspace },
      { id: 'scale_mm', label: '--scale-mm（可选）', default: () => $('#scale').value.trim() },
      { id: 'section_workers', label: '--section-workers', default: () => $('#section_workers').value || '1' },
      { id: 'vertical_axis', label: '--vertical-axis', options: ['z', 'y', 'x'], default: () => $('#vertical_axis').value },
      { id: 'down_sign', label: '--down-sign', options: ['-1', '1'], default: () => $('#down_sign').value },
      { id: 'voxel_pitch', label: '--voxel-pitch（体素可选）', default: () => $('#voxel_pitch').value.trim() },
      { id: 'voxel_unit', label: '--voxel-unit（体素可选）', options: ['', 'mm', 'cm', 'um', 'nm', 'm'], default: () => $('#voxel_unit').value },
    ],
    build(v, q) {
      const a = ['root-measurer', 'measure', q(v.model || '<model>'), '--workspace', q(v.workspace || 'runs/default')];
      if (v.scale_mm) a.push('--scale-mm', v.scale_mm);
      if (v.section_workers && v.section_workers !== '1') a.push('--section-workers', v.section_workers);
      if (v.vertical_axis && v.vertical_axis !== 'z') a.push('--vertical-axis', v.vertical_axis);
      if (v.down_sign && v.down_sign !== '-1') a.push('--down-sign', v.down_sign);
      if (v.voxel_pitch) a.push('--voxel-pitch', v.voxel_pitch);
      if (v.voxel_unit) a.push('--voxel-unit', v.voxel_unit);
      return a;
    },
  },
  batch: {
    hint: '可传入 JSON 清单路径，也可空格分隔直接传入多个模型路径。',
    fields: [
      { id: 'inputs', label: '清单 JSON 或多个模型路径（空格分隔）', default: () => $('#batch_manifest').value.trim() || 'runs/inputs.json' },
      { id: 'workspace', label: '工作区目录', default: () => stateCache.workspace },
      { id: 'section_workers', label: '--section-workers', default: () => $('#section_workers').value || '1' },
      { id: 'scale_mm', label: '--scale-mm（默认尺度，可选）', default: () => $('#scale').value.trim() },
    ],
    build(v, q) {
      const items = (v.inputs || 'inputs.json').trim().split(/\s+/).filter(Boolean);
      const a = ['root-measurer', 'batch', ...items.map(q), '--workspace', q(v.workspace || 'runs/default')];
      if (v.section_workers && v.section_workers !== '1') a.push('--section-workers', v.section_workers);
      if (v.scale_mm) a.push('--scale-mm', v.scale_mm);
      return a;
    },
  },
  'import-volume': {
    hint: '仅执行格式转换并写入 SHA 绑定原生实体包，不启动测量监督器。',
    fields: [
      { id: 'source', label: '三维体素文件 (.npy/.npz/.tif)', default: () => 'root_ct.tif' },
      { id: 'output', label: '--output（新实体包目录）', default: () => 'runs/imported_solid' },
      { id: 'pitch', label: '--pitch（等距间距，可选）', default: () => $('#voxel_pitch').value.trim() || '0.05' },
      { id: 'axis_order', label: '--axis-order', options: ['auto', 'xyz', 'zyx'], default: () => $('#voxel_axis_order').value },
      { id: 'unit', label: '--unit（可选）', options: ['', 'mm', 'cm', 'um', 'nm', 'm'], default: () => $('#voxel_unit').value || 'mm' },
      { id: 'labels', label: '--labels（空格分隔整数，可选）', default: () => $('#voxel_labels').value.trim() },
    ],
    build(v, q) {
      const a = ['root-measurer', 'import-volume', q(v.source || 'volume.tif'), '--output', q(v.output || 'runs/imported_solid')];
      if (v.pitch) a.push('--pitch', v.pitch);
      if (v.axis_order && v.axis_order !== 'auto') a.push('--axis-order', v.axis_order);
      if (v.unit) a.push('--unit', v.unit);
      if (v.labels) a.push('--labels', ...v.labels.split(/[,\s]+/).filter(Boolean));
      return a;
    },
  },
  list: {
    hint: '列出工作区全部单模型结果与批量历史，含运行号、更新时间、完整轴和评分状态。',
    fields: [
      { id: 'workspace', label: '--workspace', default: () => stateCache.workspace },
      { id: 'kind', label: '--kind', options: ['all', 'deliveries', 'batches'], default: () => 'all' },
    ],
    build(v, q) {
      const a = ['root-measurer', 'list', '--workspace', q(v.workspace || 'runs/default')];
      if (v.kind && v.kind !== 'all') a.push('--kind', v.kind);
      return a;
    },
  },
  inspect: {
    hint: '自动识别并只读检查工作区、运行目录、测量结果、批次、原生实体、体素文件或 PLY。',
    fields: [
      { id: 'target', label: '检查目标路径', default: () => currentDelivery()?.measurement_path || stateCache.workspace },
      { id: 'array_key', label: '--array-key（多数组 NPZ 可选）', default: () => '' },
    ],
    build(v, q) {
      const a = ['root-measurer', 'inspect', q(v.target || stateCache.workspace)];
      if (v.array_key) a.push('--array-key', q(v.array_key));
      return a;
    },
  },
  view: {
    hint: '启动只读本机 HTTP 查看器直接浏览单份测量交付（无需打开整个工作台）。',
    fields: [
      { id: 'target', label: '运行目录 / *_delivery.json / 前缀', default: () => currentDelivery()?.prefix || 'runs/default/results/model_delivery_local/run001' },
      { id: 'port', label: '--port（0 为自动分配）', default: () => '0' },
    ],
    build(v, q) {
      const a = ['root-measurer', 'view', q(v.target || '<target>')];
      if (v.port && v.port !== '0') a.push('--port', v.port);
      a.push('--open-browser');
      return a;
    },
  },
  export: {
    hint: '校验原测量与源实体 SHA 绑定后导出 CSV/JSON；已有目标文件拒绝覆盖。',
    fields: [
      { id: 'target', label: '运行目录 / 交付 / 测量路径', default: () => currentDelivery()?.prefix || 'runs/default/results/model_delivery_local/run001' },
      { id: 'kind', label: '--kind', options: ['parameters', 'parameters_json', 'paths', 'samples', 'graph', 'morphology', 'morphology_json', 'depth_profile'], default: () => 'parameters' },
      { id: 'output', label: '--output（新文件路径）', default: () => 'exports/model_parameters.csv' },
    ],
    build(v, q) {
      return ['root-measurer', 'export', q(v.target || '<target>'), '--kind', v.kind || 'parameters', '--output', q(v.output || 'exports/out.csv')];
    },
  },
  morphology: {
    hint: '对已有测量增量计算 17 项原实体形态指标与 10 层深度分布，生成 3 个文件。',
    fields: [
      { id: 'measurement', label: '*_measurement.json 路径', default: () => currentDelivery()?.measurement_path || 'runs/default/results/model_delivery_local/run001/model_measurement.json' },
      { id: 'output', label: '--output（未使用的新前缀）', default: () => 'runs/analysis/morph_z_down' },
      { id: 'vertical_axis', label: '--vertical-axis', options: ['z', 'y', 'x'], default: () => $('#vertical_axis').value },
      { id: 'down_sign', label: '--down-sign', options: ['-1', '1'], default: () => $('#down_sign').value },
    ],
    build(v, q) {
      return ['root-measurer', 'morphology', q(v.measurement), '--output', q(v.output), '--vertical-axis', v.vertical_axis, '--down-sign', v.down_sign];
    },
  },
  phenotype: {
    hint: '增量计算直径分级、空间分布与根轴性状；另存 7 个文件，支持 --root-base 与 --annotations。',
    fields: [
      { id: 'measurement', label: '*_measurement.json 路径', default: () => currentDelivery()?.measurement_path || 'runs/default/results/model_delivery_local/run001/model_measurement.json' },
      { id: 'output', label: '--output（未使用的新前缀）', default: () => 'runs/traits/run01/model' },
      { id: 'root_base', label: '--root-base（节点 ID，可选）', default: () => '' },
      { id: 'diameter_thresholds', label: '--diameter-thresholds（空格分隔，可选）', default: () => '0.5 1.0 2.0' },
    ],
    build(v, q) {
      const a = ['root-measurer', 'phenotype', q(v.measurement), '--output', q(v.output)];
      if (v.root_base) a.push('--root-base', v.root_base);
      if (v.diameter_thresholds) a.push('--diameter-thresholds', ...v.diameter_thresholds.trim().split(/[,\s]+/).filter(Boolean));
      return a;
    },
  },
  length: {
    hint: '计算显式指定路径区间的三维弧长（模型单位）；可用多个 --interval 拼接相连根段。',
    fields: [
      { id: 'measurement', label: '*_measurement.json 路径', default: () => currentDelivery()?.measurement_path || 'runs/default/results/model_delivery_local/run001/model_measurement.json' },
      { id: 'path', label: '--path', default: () => 'path00000' },
      { id: 'start', label: '--start（模型单位弧长）', default: () => '0.1' },
      { id: 'end', label: '--end（模型单位弧长）', default: () => '0.8' },
    ],
    build(v, q) {
      return ['root-measurer', 'length', q(v.measurement), '--path', q(v.path), '--start', v.start || '0', '--end', v.end || '1'];
    },
  },
  radius: {
    hint: '在指定路径弧长位置现场计算原实体连通截面等效半径（不插值已保存样本）。',
    fields: [
      { id: 'measurement', label: '*_measurement.json 路径', default: () => currentDelivery()?.measurement_path || 'runs/default/results/model_delivery_local/run001/model_measurement.json' },
      { id: 'path', label: '--path', default: () => 'path00000' },
      { id: 'arc', label: '--arc（模型单位弧长）', default: () => '0.5' },
      { id: 'normal', label: '--normal NX NY NZ（可选）', default: () => '' },
    ],
    build(v, q) {
      const a = ['root-measurer', 'radius', q(v.measurement), '--path', q(v.path), '--arc', v.arc || '0.5'];
      if (v.normal) a.push('--normal', ...v.normal.trim().split(/[,\s]+/).filter(Boolean));
      return a;
    },
  },
  score: {
    hint: '使用独立参考图评分并写出绑定测量 SHA 的 connected_section_validation sidecar。',
    fields: [
      { id: 'measurement', label: '*_measurement.json 路径', default: () => currentDelivery()?.measurement_path || 'runs/default/results/model_delivery_local/run001/model_measurement.json' },
      { id: 'reference', label: '--reference（reference_graph.json）', default: () => 'runs/demo_inputs/straight/reference_graph.json' },
      { id: 'output', label: '--output（评分输出 JSON）', default: () => 'runs/analysis/score.json' },
    ],
    build(v, q) {
      return ['root-measurer', 'score', q(v.measurement), '--reference', q(v.reference), '--output', q(v.output)];
    },
  },
  demo: {
    hint: '生成小型可复现合成原生实体及参考图，便于本地快速验证。',
    fields: [
      { id: 'output', label: '--output（输出根目录）', default: () => 'runs/demo_inputs' },
      { id: 'case', label: '--case', options: ['straight', 'curve', 'branching_y', 'loop'], default: () => 'straight' },
    ],
    build(v, q) {
      return ['root-measurer', 'demo', '--output', q(v.output || 'runs/demo_inputs'), '--case', v.case || 'straight'];
    },
  },
  gui: {
    hint: '启动本地浏览器测量工作台，仅监听 127.0.0.1。',
    fields: [
      { id: 'workspace', label: '--workspace', default: () => stateCache.workspace },
      { id: 'input', label: '--input（可选预载入路径）', default: () => '' },
      { id: 'port', label: '--port（0 自动分配）', default: () => '0' },
    ],
    build(v, q) {
      const a = ['root-measurer', 'gui', '--workspace', q(v.workspace || 'runs/default')];
      if (v.input) a.push('--input', q(v.input));
      if (v.port && v.port !== '0') a.push('--port', v.port);
      a.push('--open-browser');
      return a;
    },
  },
};

function currentDelivery() {
  return stateCache.deliveries.find((d) => d.id === currentResultId) || stateCache.deliveries[0] || null;
}

function buildCliFields() {
  const cmd = $('#cli_subcommand').value;
  const schema = CLI_SCHEMAS[cmd];
  const box = $('#cli_dynamic_fields');
  box.replaceChildren();
  for (const field of schema.fields) {
    const wrap = document.createElement('div');
    const lbl = document.createElement('label');
    lbl.setAttribute('for', 'cli_f_' + field.id);
    lbl.textContent = field.label;
    let ctrl;
    if (field.options) {
      ctrl = document.createElement('select');
      for (const opt of field.options) {
        const o = document.createElement('option');
        o.value = opt;
        o.textContent = opt || '（不指定）';
        ctrl.append(o);
      }
      ctrl.value = field.default();
    } else {
      ctrl = document.createElement('input');
      ctrl.type = 'text';
      ctrl.value = field.default();
    }
    ctrl.id = 'cli_f_' + field.id;
    ctrl.oninput = renderBuilderCli;
    ctrl.onchange = renderBuilderCli;
    wrap.append(lbl, ctrl);
    box.append(wrap);
  }
  $('#builder_cli_hint').textContent = schema.hint;
  renderBuilderCli();
}

function renderBuilderCli() {
  const cmd = $('#cli_subcommand').value;
  const schema = CLI_SCHEMAS[cmd];
  if (!schema) return;
  const shell = $('#cli_shell_mode').value;
  const values = {};
  for (const field of schema.fields) {
    values[field.id] = ($('#cli_f_' + field.id)?.value ?? '').trim();
  }
  const args = schema.build(values, (s) => quoteArg(s, shell));
  const fmt = $('#cli_output_format').value;
  if (cmd !== 'gui' && cmd !== 'view') {
    if (fmt === 'text') args.push('--format', 'text');
    else if (fmt === 'json') args.push('--format', 'json');
    else if (fmt === 'json_pretty') args.push('--format', 'json', '--pretty');
  }
  $('#builder_cli_output').textContent = args.join(' ');
}

function renderCheatsheet() {
  const body = $('#cli_cheatsheet_body');
  body.replaceChildren();
  for (const [cmd, cat, desc] of CLI_CHEATSHEET) {
    const tr = document.createElement('tr');
    const tdCmd = document.createElement('td');
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-sm mono';
    btn.textContent = cmd;
    btn.onclick = () => {
      $('#cli_subcommand').value = cmd;
      buildCliFields();
    };
    tdCmd.append(btn);
    const tdCat = document.createElement('td');
    const badge = document.createElement('span');
    badge.className = 'badge';
    badge.textContent = cat;
    tdCat.append(badge);
    const tdDesc = document.createElement('td');
    tdDesc.textContent = desc;
    tr.append(tdCmd, tdCat, tdDesc);
    body.append(tr);
  }
}

/* ---------------- Event Wiring ---------------- */
$('#pick').onclick = async () => {
  try {
    const result = await post('/api/select-entity', {});
    if (result.entity) selectedEntityId = result.entity.id;
    operationError = '';
    await refresh(selectedEntityId);
  } catch (e) {
    operationError = e.message;
    $('#message').textContent = e.message;
    $('#message').className = 'banner bad';
  }
};

$('#entity').onchange = showMeshSettings;

$('#add_entity').onclick = async () => {
  try {
    const result = await post('/api/register-entity', { path: $('#entity_path').value });
    selectedEntityId = result.entity.id;
    operationError = '';
    await refresh(selectedEntityId);
  } catch (e) {
    operationError = e.message;
    $('#message').textContent = operationError;
    $('#message').className = 'banner bad';
  }
};

$('#start').onclick = async () => {
  try {
    const raw = $('#scale').value;
    const pitch = $('#mesh_pitch').value;
    const workers = Number($('#section_workers').value || 1);
    const job = await post('/api/jobs', {
      entity_id: $('#entity').value,
      vertical_axis: $('#vertical_axis').value,
      down_sign: Number($('#down_sign').value),
      section_workers: workers,
      scale_mm: raw ? Number(raw) : null,
      mesh_target_pitch: pitch ? Number(pitch) : null,
      mesh_target_reason: $('#mesh_reason').value,
      ...volumeOptions(),
    });
    pendingJobId = job.job_id;
    operationError = '';
    await refresh();
  } catch (e) {
    operationError = e.message;
    $('#message').textContent = e.message;
    $('#message').className = 'banner bad';
  }
};

$('#batch_start').onclick = async () => {
  try {
    const text = $('#batch_inputs').value.trim();
    const raw = $('#scale').value;
    const workers = Number($('#section_workers').value || 1);
    let payload = text.startsWith('{')
      ? JSON.parse(text)
      : { inputs: text.startsWith('[') ? JSON.parse(text) : text.split(/\r?\n/).map((s) => s.trim()).filter(Boolean) };
    payload.defaults = {
      vertical_axis: $('#vertical_axis').value,
      down_sign: Number($('#down_sign').value),
      section_workers: workers,
      scale_mm: raw ? Number(raw) : null,
      mesh_target_pitch: $('#mesh_pitch').value ? Number($('#mesh_pitch').value) : null,
      mesh_target_reason: $('#mesh_reason').value,
      ...volumeOptions(),
      ...(payload.defaults || {}),
    };
    if ($('#batch_manifest').value.trim()) payload.manifest_path = $('#batch_manifest').value.trim();
    await post('/api/batches', payload);
    operationError = '';
    await refresh();
  } catch (e) {
    operationError = e.message;
    $('#message').textContent = e.message;
    $('#message').className = 'banner bad';
  }
};

$('#fill_batch_sample').onclick = () => {
  $('#batch_inputs').value = JSON.stringify({
    defaults: { section_workers: 2, vertical_axis: 'z', down_sign: -1 },
    inputs: [
      { id: 'root_ct', path: 'root_ct.tif', voxel_spacing: [0.05, 0.05, 0.2], voxel_unit: 'mm', voxel_labels: [1], voxel_resample_pitch: 0.05 },
      { id: 'root_solid', path: 'demo_inputs/straight', scale_mm: 100 },
    ],
  }, null, 2);
  updateSingleCliPreview();
};

$('#result_filter').oninput = renderResultsList;
$('#viewer_select').onchange = () => openResult($('#viewer_select').value, true);
$('#viewer_cli_jump').onclick = () => {
  $('#cli_subcommand').value = 'inspect';
  buildCliFields();
  switchView('cli');
};
$('#goto_cli_from_single').onclick = () => {
  $('#cli_subcommand').value = 'measure';
  buildCliFields();
  switchView('cli');
};

$('#copy_single_cli').onclick = () => copyText($('#single_cli_preview').textContent, $('#copy_single_cli'));
$('#copy_batch_cli').onclick = () => copyText($('#batch_cli_preview').textContent, $('#copy_batch_cli'));
$('#copy_builder_cli').onclick = () => copyText($('#builder_cli_output').textContent, $('#copy_builder_cli'));

$('#cli_subcommand').onchange = buildCliFields;
$('#cli_shell_mode').onchange = renderBuilderCli;
$('#cli_output_format').onchange = renderBuilderCli;

for (const id of [
  '#scale', '#vertical_axis', '#down_sign', '#section_workers', '#entity_path',
  '#mesh_pitch', '#mesh_reason', '#voxel_pitch', '#voxel_spacing', '#voxel_axis_order',
  '#voxel_threshold', '#voxel_labels', '#voxel_unit', '#voxel_array_key',
  '#voxel_metadata', '#voxel_resample_pitch', '#batch_inputs', '#batch_manifest',
]) {
  $(id)?.addEventListener('input', updateSingleCliPreview);
  $(id)?.addEventListener('change', updateSingleCliPreview);
}

renderCheatsheet();
buildCliFields();
refresh();
setInterval(refresh, 2000);
