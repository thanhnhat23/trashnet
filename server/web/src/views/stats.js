import { english, tr } from '../i18n.js';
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
    const items = bins.map((b) => ({ label: b.displayName, value: s.by_label[b.id] || 0, color: b.color }));
    body.replaceChildren(
      h('div', { class: 'tile-row' },
        StatTile(tr('Đã phân loại', 'Items sorted'), s.total),
        StatTile(tr('Độ tin cậy trung bình', 'Average confidence'), `${Math.round((s.avg_confidence || 0) * 100)}%`),
        StatTile(tr('Không chắc', 'Uncertain'), s.uncertain, tr('đưa vào ngăn khác', 'sent to Other')),
        ...(s.weighed ? [StatTile(tr('Khối lượng đã cân', 'Measured weight'), fmtGrams(s.weight_g), (english ? `${s.weighed} weighings` : `${s.weighed} lần cân`)),
          StatTile(tr('Quy đổi tiền', 'Estimated value'), fmtVnd(s.price_vnd), tr('theo giá đặt ở Thiết bị', 'using the price under Devices'))] : [])),
      h('h2', {}, tr('Theo loại rác', 'By category')),
      Donut(items),
      ...(Object.keys(s.by_item || {}).length ? [
        h('h2', {}, tr('Theo lớp của model', 'By model class')),
        h('table', { class: 'tbl' },
          h('thead', {}, h('tr', {}, [tr('Lớp', 'Class'), tr('Số lần', 'Count'), tr('Độ tin cậy TB', 'Avg. confidence'), tr('Không chắc', 'Uncertain')].map((t) => h('th', {}, t)))),
          h('tbody', {}, Object.entries(s.by_item).map(([k, v]) => h('tr', {},
            h('td', {}, k), h('td', {}, v.n), h('td', {}, `${Math.round(v.avg_conf * 100)}%`), h('td', {}, v.uncertain || 0)))))] : []),
      h('h2', {}, tr('14 ngày gần nhất', 'Last 14 days')),
      s.by_day.length ? Columns(s.by_day.map((d) => ({ label: d.day.slice(5), value: d.n })))
        : h('div', { class: 'muted' }, tr('Chưa có dữ liệu.', 'No data yet.')));
  });

  root.replaceChildren(body);
  return () => { alive = false; };
}
