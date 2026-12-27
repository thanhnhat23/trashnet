import { english, locale, tr } from '../i18n.js';
import { api } from '../api/client.js';
import { h } from '../components/dom.js';
import { Columns, Donut, StatTile, fmtGrams, fmtVnd } from '../components/widgets.js';
import { store } from '../state/store.js';

const percent = (value) => `${Math.round(value * 100)}%`;
const count = (n) => n.toLocaleString(locale);
const totalWeight = (grams) => grams >= 1000 ? fmtGrams(grams)
  : `${Math.max(0, grams).toLocaleString(locale, { maximumFractionDigits: 1 })} g`;

function daily(rows) {
  const days = new Map(rows.map(({ day, n }) => [day, n]));
  const today = new Date();
  const items = Array.from({ length: 14 }, (_, index) => {
    const date = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 13 + index);
    const mm = String(date.getMonth() + 1).padStart(2, '0');
    const dd = String(date.getDate()).padStart(2, '0');
    return { label: english ? `${mm}/${dd}` : `${dd}/${mm}`, value: days.get(`${date.getFullYear()}-${mm}-${dd}`) || 0 };
  });
  const total = items.reduce((sum, item) => sum + item.value, 0);
  return panel(tr('14 ngày gần nhất', 'Last 14 days'), tr(`${count(total)} lượt`, `${count(total)} sorted`),
    total ? Columns(items) : h('p', { class: 'stats-empty muted' }, tr('Chưa có lượt trong 14 ngày qua.', 'No sorts in the last 14 days.')));
}

function panel(title, note, content) {
  return h('section', { class: 'stats-panel' },
    h('div', { class: 'stats-head' }, h('h2', {}, title), h('span', { class: 'muted' }, note)), content);
}

function classes(byItem) {
  const rows = Object.entries(byItem).sort((a, b) => b[1].n - a[1].n);
  const total = rows.reduce((sum, [, v]) => sum + v.n, 0);
  const titles = [tr('Lớp', 'Class'), tr('Số lượt', 'Count'), tr('Tin cậy TB', 'Avg. confidence'), tr('Không chắc', 'Uncertain')];
  return panel(tr('Theo lớp AI', 'By model class'), tr(`${count(total)} lượt có nhãn AI`, `${count(total)} labeled items`),
    h('table', { class: 'tbl class-table' },
      h('thead', {}, h('tr', {}, titles.map((t) => h('th', { scope: 'col' }, t)))),
      h('tbody', {}, rows.map(([name, v]) => h('tr', {},
        h('th', { scope: 'row' }, name),
        h('td', {}, h('div', { class: 'class-count' },
          h('span', { class: 'bar', 'aria-hidden': 'true' }, h('i', { style: { width: percent(v.n / rows[0][1].n) } })), count(v.n))),
        h('td', {}, percent(v.avg_conf)),
        h('td', { class: v.uncertain ? '' : 'muted' }, count(v.uncertain || 0)))))));
}

export function mount(root) {
  const body = h('div', { class: 'stats' }, tr('Đang tải…', 'Loading…'));
  let alive = true;
  let prices = store.get().prices;
  let history, valueTile;
  function updateValue() {
    if (!history || !prices) return;
    const total = Object.entries(history.by_label_weight || {}).reduce((sum, [label, grams]) =>
      sum + Math.max(0, grams) * Math.max(0, prices[label] || 0), 0);
    valueTile.querySelector('.tile-value').textContent = history.weighed ? fmtVnd(total / 1000) : '—';
  }
  const off = store.on((s) => {
    if (s.prices && prices !== s.prices) {
      prices = s.prices;
      updateValue();
    }
  });
  api.get('/history/stats').then(async (s) => {
    if (!prices) {
      const settings = await api.get('/settings').catch(() => null);
      prices ??= settings?.price_per_kg;
    }
    if (!alive) return;
    history = s;
    valueTile = StatTile(tr('Tổng giá trị', 'Total value'), '—', tr('Theo đơn giá hiện tại', 'At current rates'));
    updateValue();
    const bins = store.get().labels.map((b) => ({ label: b.displayName, value: s.by_label[b.id] || 0, color: b.color }));
    body.replaceChildren(
      h('div', { class: 'tile-row' },
        StatTile(tr('Đã phân loại', 'Items sorted'), count(s.total), tr('Toàn bộ lịch sử', 'All time')),
        StatTile(tr('Độ tin cậy trung bình', 'Average confidence'), s.total ? percent(s.avg_confidence) : '—', tr('Điểm dự đoán AI', 'AI predictions')),
        StatTile(tr('Không chắc', 'Uncertain'), count(s.uncertain), tr('Vào ngăn Rác khác', 'Sent to Other')),
        StatTile(tr('Tổng khối lượng', 'Measured weight'), s.weighed ? totalWeight(s.weight_g) : '—', tr(`${s.weighed} lần cân`, `${s.weighed} weighings`)),
        valueTile),
      h('div', { class: 'stats-charts' },
        panel(tr('Theo loại rác', 'By category'), tr('Toàn bộ lịch sử', 'All time'), Donut(bins, tr('lượt', 'sorted'))),
        daily(s.by_day)),
      ...(Object.keys(s.by_item || {}).length ? [classes(s.by_item)] : []));
  }).catch(() => {
    if (alive) body.textContent = tr('Không tải được thống kê. Hãy tải lại trang.', 'Could not load statistics. Reload the page.');
  });
  root.replaceChildren(body);
  return () => { alive = false; off(); };
}
