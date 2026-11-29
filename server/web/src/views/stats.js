import { api } from '../api/client.js';
import { h } from '../components/dom.js';
import { Columns, Donut, StatTile, fmtGrams, fmtVnd } from '../components/widgets.js';
import { store } from '../state/store.js';

export function mount(root) {
  const body = h('div', {});
  let alive = true;

  api.get('/history/stats').then((s) => {
    if (!alive) return;
    const bins = store.get().labels;
    const items = bins.map((b) => ({ label: b.name_vi, value: s.by_label[b.id] || 0, color: b.color }));
    body.replaceChildren(
      h('div', { class: 'tile-row' },
        StatTile('Đã phân loại', s.total),
        StatTile('Độ tin cậy trung bình', `${Math.round((s.avg_confidence || 0) * 100)}%`),
        StatTile('Không chắc', s.uncertain, 'đưa vào ngăn khác'),
        ...(s.weighed ? [StatTile('Khối lượng đã cân', fmtGrams(s.weight_g), `${s.weighed} lần cân`),
          StatTile('Quy đổi tiền', fmtVnd(s.price_vnd), 'theo giá đặt ở Thiết bị')] : [])),
      h('h2', {}, 'Theo loại rác'),
      Donut(items),
      ...(Object.keys(s.by_item || {}).length ? [
        h('h2', {}, 'Theo lớp của model (7 lớp)'),
        h('table', { class: 'tbl' },
          h('thead', {}, h('tr', {}, ['Lớp', 'Số lần', 'Độ tin cậy TB', 'Không chắc'].map((t) => h('th', {}, t)))),
          h('tbody', {}, Object.entries(s.by_item).map(([k, v]) => h('tr', {},
            h('td', {}, k), h('td', {}, v.n), h('td', {}, `${Math.round(v.avg_conf * 100)}%`), h('td', {}, v.uncertain || 0)))))] : []),
      h('h2', {}, '14 ngày gần nhất'),
      s.by_day.length ? Columns(s.by_day.map((d) => ({ label: d.day.slice(5), value: d.n })))
        : h('div', { class: 'muted' }, 'Chưa có dữ liệu.'));
  });

  root.replaceChildren(body);
  return () => { alive = false; };
}
