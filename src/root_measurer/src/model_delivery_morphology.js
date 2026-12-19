// Additive original-input analysis: orientation changes never rewrite measurement.
export async function installMorphology({ apiURL, after, container, initialSettings = {} }) {
  const card = document.createElement('section');
  card.className = 'card';
  card.id = 'morphology_card';

  const header = document.createElement('div');
  header.className = 'card-header';
  const heading = document.createElement('h2');
  heading.textContent = '植物形态指标';
  const badge = document.createElement('span');
  badge.className = 'badge';
  badge.textContent = '17 项 + 10 层深度';
  header.append(heading, badge);
  card.append(header);

  const controls = document.createElement('div');
  controls.className = 'form-grid-3';
  controls.style.alignItems = 'end';

  const axisWrap = document.createElement('div');
  const axisLbl = document.createElement('label');
  axisLbl.setAttribute('for', 'morph_vertical_axis');
  axisLbl.textContent = '竖直轴';
  const axis = document.createElement('select');
  axis.id = 'morph_vertical_axis';
  axis.setAttribute('aria-label', '形态指标竖直轴');
  for (const v of ['x', 'y', 'z']) {
    const o = document.createElement('option');
    o.value = v;
    o.textContent = v.toUpperCase() + ' 轴竖直';
    axis.append(o);
  }
  axis.value = initialSettings.vertical_axis ?? 'z';
  axisWrap.append(axisLbl, axis);

  const signWrap = document.createElement('div');
  const signLbl = document.createElement('label');
  signLbl.setAttribute('for', 'morph_down_sign');
  signLbl.textContent = '向下方向';
  const sign = document.createElement('select');
  sign.id = 'morph_down_sign';
  sign.setAttribute('aria-label', '形态指标向下方向');
  for (const [v, t] of [[-1, '负方向向下'], [1, '正方向向下']]) {
    const o = document.createElement('option');
    o.value = v;
    o.textContent = t;
    sign.append(o);
  }
  sign.value = initialSettings.down_sign ?? -1;
  signWrap.append(signLbl, sign);

  const apply = document.createElement('button');
  apply.type = 'button';
  apply.className = 'btn-primary';
  apply.textContent = '更新形态指标';

  controls.append(axisWrap, signWrap, apply);
  card.append(controls);

  const body = document.createElement('div');
  card.append(body);

  if (container) container.replaceChildren(card);
  else after.before(card);

  const format = (v) => (v == null ? '不可用' : Number(v).toLocaleString('zh-CN', { maximumSignificantDigits: 5 }));
  const text = (parent, tag, content, cls = '') => {
    const e = document.createElement(tag);
    e.textContent = content;
    if (cls) e.className = cls;
    parent.append(e);
    return e;
  };
  const unit = (u) => u.replace(/normalized_model_coordinates|normalized_model_units|model_units/g, '模型单位').replace('dimensionless', '无量纲').replace('degree', '°');
  const status = (s) => (
    s.includes('UNAVAILABLE') ? '缺少合格依据' :
    s.includes('PARTIAL') ? '仅已提取轴' :
    s.includes('LOW_LINEARITY') ? '有限尺度／线性较弱' :
    s.includes('INSUFFICIENT') ? '尺度范围不足' :
    s.includes('BUDGET') ? '计算预算不足' :
    s.includes('FINITE_SCALE') ? '有限尺度估计' :
    s.includes('AXIS_REQUIRED') ? '缺少中心线' :
    s.includes('INPUT_RESOLUTION') ? '缺少分辨率' :
    s.includes('UNQUALIFIED') ? '未认证' : '几何描述／精度另验'
  );

  function table(parent, headers, rows) {
    const wrap = document.createElement('div');
    wrap.className = 'table-wrap';
    const t = document.createElement('table');
    const thead = document.createElement('thead');
    const head = document.createElement('tr');
    for (const h of headers) text(head, 'th', h);
    thead.append(head);
    const tbody = document.createElement('tbody');
    for (const row of rows) {
      const tr = document.createElement('tr');
      for (const v of row) text(tr, 'td', v, 'num');
      tbody.append(tr);
    }
    t.append(thead, tbody);
    wrap.append(t);
    parent.append(wrap);
  }

  function details(title, open = false) {
    const d = document.createElement('details');
    d.open = open;
    text(d, 'summary', title);
    body.append(d);
    return d;
  }

  async function load() {
    apply.disabled = true;
    body.replaceChildren();
    text(body, 'p', '正在核对原输入并计算形态指标…', 'muted');
    const query = '?' + new URLSearchParams({ vertical_axis: axis.value, down_sign: sign.value });
    try {
      const response = await fetch(apiURL('/morphology.json') + query);
      const value = await response.json();
      if (!response.ok) throw Error(value.error || response.status);
      body.replaceChildren();
      const metrics = Object.fromEntries(value.metrics.map((m) => [m.parameter, m]));

      const summary = document.createElement('div');
      summary.className = 'morph-kpi-grid';
      body.append(summary);
      for (const key of ['fractal_dimension_3d', 'root_depth', 'horizontal_spread', 'volume_solidity']) {
        const m = metrics[key];
        const cell = document.createElement('div');
        cell.className = 'morph-kpi';
        text(cell, 'small', m.label);
        text(cell, 'div', format(m.value) + ' ' + unit(m.unit), 'morph-kpi-val');
        text(cell, 'small', status(m.status));
        summary.append(cell);
      }

      text(
        body,
        'p',
        value.settings.vertical_axis.toUpperCase() + ' 轴' + (value.settings.down_sign < 0 ? '负' : '正') + '方向向下。深度零点取实体最上边界；未指定土壤表面。' +
        (value.partial_axis ? '中心线尚不完整：轴相关指标仅描述当前提取部分，凸包内根长密度不予输出。' : ''),
        'muted'
      );

      const profile = details('根长与实体体积的深度分布（10 层）', true);
      text(profile, 'p', '10 个等深区间；根长按完整线段在区间内的弧长积分，体积按原始占据单元与区间重叠体积积分。', 'muted');
      const maxLen = Math.max(1e-12, ...value.depth_profile.map((r) => r.axis_length || 0));
      const barsWrap = document.createElement('div');
      barsWrap.className = 'ph-bars';
      for (const r of value.depth_profile) {
        const line = document.createElement('div');
        line.className = 'ph-bar';
        text(line, 'span', `${format(r.depth_start)}–${format(r.depth_end)}`);
        const track = document.createElement('div');
        track.className = 'ph-track';
        const fill = document.createElement('div');
        fill.className = 'ph-fill';
        fill.style.width = ((r.axis_length || 0) / maxLen * 100).toFixed(1) + '%';
        track.append(fill);
        line.append(track);
        text(line, 'span', r.axis_length_fraction == null ? '—' : (r.axis_length_fraction * 100).toFixed(1) + '%');
        barsWrap.append(line);
      }
      profile.append(barsWrap);
      table(
        profile,
        ['深度区间 (' + unit(value.unit) + ')', '根长', '根长占比', '实体体积 (' + unit(value.unit) + '³)'],
        value.depth_profile.map((r) => [
          format(r.depth_start) + '–' + format(r.depth_end),
          format(r.axis_length),
          r.axis_length_fraction == null ? '不可用' : format(r.axis_length_fraction * 100) + '%',
          format(r.solid_volume),
        ])
      );

      const all = details('全部形态指标与资格状态（' + value.metrics.length + ' 项）');
      table(all, ['指标', '数值', '单位', '状态'], value.metrics.map((m) => [m.label, format(m.value), unit(m.unit), status(m.status)]));

      const fd = value.fractal;
      const f = details('分形维数的尺度与拟合依据');
      text(f, 'p', '三维中心线盒计数；不是实体体积的维数。使用全部合格二倍尺度、8 种网格偏移，不自动挑选最好看的拟合区间。', 'muted');
      text(f, 'p', `有效尺度 ${fd.scales.length} 级；跨度 ${format(fd.scale_ratio)} 倍；R² = ${format(fd.r_squared)}。` + (fd.dimension == null ? '当前分辨率或尺度范围不足，未给出维数。' : '这是有限尺度估计，拟合优度不能证明具有真实分形性质。'));
      if (fd.phase_dimensions) {
        text(f, 'p', `各网格偏移的斜率范围：${format(Math.min(...fd.phase_dimensions))}–${format(Math.max(...fd.phase_dimensions))}。`, 'muted');
      }
      table(f, ['盒边长 (' + unit(value.unit) + ')', '平均盒数', '8 种偏移盒数'], fd.scales.map((s) => [format(s.box_size), format(s.mean_count), s.phase_counts.join(' / ')]));

      const downloads = document.createElement('div');
      downloads.className = 'action-row';
      downloads.style.marginTop = '12px';
      for (const [route, label] of [['morphology', '形态指标 CSV'], ['morphology_json', '形态完整 JSON'], ['depth_profile', '深度分布 CSV']]) {
        const a = text(downloads, 'a', label, 'action btn-sm');
        a.href = apiURL('/export/' + route) + query;
        a.download = '';
      }
      body.append(downloads);
      text(body, 'small', '以上导出使用当前方向设置。原始参数 CSV 保留测量时设置。分叉为几何图节点，未推断主根／侧根级次、干重或真实土芯根长密度。');
      card.dataset.ready = 'true';
      card.dataset.verticalAxis = value.settings.vertical_axis;
      card.dataset.downSign = value.settings.down_sign;
    } catch (error) {
      body.replaceChildren();
      text(body, 'p', '形态指标不可用：' + error.message, 'bad');
      card.dataset.ready = 'false';
    } finally {
      apply.disabled = false;
    }
  }

  apply.onclick = load;
  await load();
}
