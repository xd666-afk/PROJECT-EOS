const chronicleView = {page: 1, request: 0};
const chronicleImportance = {landmark: '关键转折', major: '大事记', minor: '时间线'};
const chronicleMetrics = {
  battles: '交战场次', sieges: '围城次数', casualties_by_country: '部队损失（支）', tile_capture_events: '地块易手次数',
  captured_cities: '易主城池', outcome: '已记录的结果', city_transfers: '城池易主详情',
  recorded_tribute_terms: '已登记的贡金条款', annexation: '吞并记录', food_shortage: '缺粮量',
  population_loss: '人口损失', shortage_months: '缺粮月数', stability: '稳定度',
  food_loss: '粮食损失', treasury_loss: '财政损失', crisis_type: '危机类型', population: '人口', tiles: '地块数',
  name: '名称', era: '分卷', technology: '研究', intensity: '事态强度',
  observed_change: '同期净变化', situation_id: '事态编号', preset_id: '事件预设',
  treasury: '财政', food: '粮食', fallen: '被吞并国家', cities: '城池',
  city: '城池', city_id: '城池编号', from: '缴付方', to: '收取方',
  building: '设施', label: '设施名称', share: '比例', days: '约定日数', daily: '日计价'
};

function chronicleFilters() {
  return Object.fromEntries([...new FormData($('chronicleFilters'))].filter(([, value]) => value));
}

function closeChronicle() {
  ++chronicleView.request;
  $('chronicleModal').hidden = true;
}

function openChronicle() {
  $('chronicleModal').hidden = false;
  loadChronicle(1);
}

function chronicleOptions(name, values, emptyLabel) {
  const select = $('chronicleFilters').elements.namedItem(name);
  const current = select.value;
  select.replaceChildren(new Option(emptyLabel, ''), ...values.map(([id, label]) => new Option(label, id)));
  if (values.some(([id]) => id === current)) select.value = current;
}

function chronicleMetric(value, labels) {
  if (Array.isArray(value)) return value.length ? value.map(item => chronicleMetric(item, labels)).join('、') : '无';
  if (value !== null && typeof value === 'object') {
    return Object.entries(value).map(([key, item]) => `${labels[key] || key} ${chronicleMetric(item, labels)}`).join('、');
  }
  return value == null ? '未记载' : labels[value] || String(value);
}

function renderChronicle(data) {
  chronicleView.page = data.page;
  chronicleOptions('era', data.eras.map(era => [era.id, era.label]), '全部时代');
  chronicleOptions('country_id', Object.entries(data.countries), '全部国家');
  $('chroniclePages').hidden = data.pages <= 1;
  $('chroniclePrevious').disabled = data.page === 1;
  $('chronicleNext').disabled = data.page === data.pages;
  const status = `${data.calendar.label} · ${data.total} 条记录`;
  $('chronicleStatus').textContent = data.pages > 1 ? `${status} · 第 ${data.page} / ${data.pages} 页` : status;
  const labels = data.eras.reduce((result, era) => ({...result, [era.id]: era.label}), {});
  const metricLabels = {...chronicleMetrics, ...data.countries};
  let previousEra;
  $('chronicleRecords').innerHTML = data.records.map(({fact, entry}, index) => {
    const heading = fact.era_id !== previousEra ? `<h3 class="chronicle-volume">${esc(labels[fact.era_id])}</h3>` : '';
    previousEra = fact.era_id;
    const tile = entry.links.tile;
    const compile = data.llm_configured && fact.importance !== 'minor' && entry.source_mode === 'mock'
      ? `<button data-chronicle-compile="${esc(fact.fact_id)}">用模型选稿</button>` : '';
    const evidence = Object.entries(fact.metrics).map(([key, value]) =>
      `<dt>${esc(chronicleMetrics[key] || key)}</dt><dd>${esc(chronicleMetric(value, metricLabels))}</dd>`).join('');
    return `${heading}<details class="chronicle-record ${fact.importance}" ${index === 0 ? 'open' : ''}>
      <summary><time>${esc(entry.date_label)}</time><small>${chronicleImportance[fact.importance]}</small><strong>${esc(entry.title)}</strong></summary>
      ${sceneArt(fact.category,entry.title)}<p>${esc(stageText(entry.body))}</p>
      <p class="chronicle-epilogue">${esc(entry.epilogue)}</p>
      <details class="chronicle-facts"><summary>事实依据</summary>
        <p>${esc(fact.actors.join('、'))}${entry.links.event_sequence ? ' · 日志 #' + entry.links.event_sequence : ''}</p>
        <dl>${evidence}</dl>
      </details>
      ${tile || compile ? `<div class="chronicle-actions">${tile ? `<button data-chronicle-tile="${tile.join(',')}">定位地块</button>` : ''}${compile}</div>` : ''}
    </details>`;
  }).join('') || '<p>当前筛选没有记录。世界演进后，新的大事会陆续入册。</p>';
}

async function loadChronicle(page) {
  const request = ++chronicleView.request;
  $('chronicleStatus').textContent = '正在读取记载…';
  try {
    const query = new URLSearchParams({...chronicleFilters(), page});
    const response = await fetch('/api/chronicle?' + query, {cache: 'no-store'});
    const data = await response.json();
    if (request !== chronicleView.request) return;
    if (!response.ok || !data.ok) throw Error(data.error);
    renderChronicle(data);
  } catch (error) {
    if (request === chronicleView.request) $('chronicleStatus').textContent = '载入失败，请刷新重试。';
  }
}

$('chronicleClose').onclick = () => openDeck('world');
$('chronicleFilters').onsubmit = event => { event.preventDefault(); loadChronicle(1); };
$('chronicleFilters').onchange = () => loadChronicle(1);
$('chroniclePrevious').onclick = () => loadChronicle(chronicleView.page - 1);
$('chronicleNext').onclick = () => loadChronicle(chronicleView.page + 1);
$('chronicleExport').onclick = async () => {
  try {
    const response = await fetch('/api/chronicle/export', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(chronicleFilters())
    });
    if (!response.ok || !response.headers.get('Content-Type')?.startsWith('text/markdown')) throw Error();
    const url = URL.createObjectURL(await response.blob());
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = 'project-eos-chronicle.md';
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    showToast('编年史导出失败，请重试', true);
  }
};

$('chronicleRecords').onclick = async event => {
  const button = event.target.closest('button');
  if (!button) return;
  if (button.dataset.chronicleTile) {
    const [col, row] = button.dataset.chronicleTile.split(',').map(Number);
    await openDeck('world');
    if (getTile(col, row)) focusTile(col, row);
  } else if (button.dataset.chronicleCompile) {
    button.disabled = true;
    const request = chronicleView.request;
    try {
      const response = await fetch('/api/chronicle/compile', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({fact_id: button.dataset.chronicleCompile})
      });
      const data = await response.json();
      if (request !== chronicleView.request) return;
      if (!data.ok) throw Error(data.error);
      if (data.entry.source_mode === 'llm') await loadChronicle(chronicleView.page);
    } catch (error) {
      if (request === chronicleView.request) showToast(error.message || '选稿失败，请重试', true);
    } finally {
      button.disabled = false;
    }
  }
};
