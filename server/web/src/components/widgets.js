import { english, locale, tr } from '../i18n.js';
import { h, svgIcon } from './dom.js';
import { store } from '../state/store.js';

export function StatusDot(kind, text) {
  return h('span', {}, h('i', { class: `dot ${kind}` }), text);
}

export function BinBadge(label) {
  const b = store.bin(label);
  return h('span', { style: { color: b.color || 'inherit', fontWeight: 600 } }, b.displayName || label);
}

export const STEP_TEXT = {
  preweigh: tr('chờ cân ổn định trước khi quay', 'waiting for the scale to settle'),
  rotate: tr('quay mâm', 'rotating the tray'), lid_open: tr('mở nắp', 'opening the lid'), dump: tr('hất rác', 'tipping the tray'), lid_close: tr('đóng nắp', 'closing the lid'), weigh: tr('cân', 'weighing'), measure: tr('đo ngăn', 'measuring the bin'), return: tr('về ngăn 1', 'returning to bin 1'),
  jog: tr('nhích mâm', 'jogging the tray'), servo: tr('chỉnh servo', 'adjusting the servo'),
};

/** Info bubble: hover or tap (focus) shows the text. */
export function Tip(text) {
  return h('span', { class: 'tip', tabindex: '0', role: 'note', 'aria-label': text, 'data-tip': text }, 'i');
}

function dispatchLine(r, sort) {
  const d = r.dispatch;
  if (!d) return null;
  const moving = d.state === 'pending' || d.state === 'sent';
  if (moving) {
    const step = sort?.step && sort.step !== 'idle' ? STEP_TEXT[sort.step] || sort.step : null;
    return h('div', { class: 'disp run' }, h('i', { class: 'spin' }), step ? (english ? `${step}…` : `Đang ${step}…`) : (english ? `Sending to bin ${r.bin}…` : `Đang gửi tới ngăn ${r.bin}…`));
  }
  const text = r.error === 'actuator_restarted'
    ? tr(`AC đã khởi động lại (${r.reset_reason}). Kiểm tra mâm trước khi chạy tiếp.`, `Actuator restarted (${r.reset_reason}). Check the tray before resuming.`)
    : r.error === 'needs_home'
    ? tr('Căn mâm về ngăn 1 rồi đặt Home.', 'Align the tray with bin 1 and set home.')
    : r.unconfirmed
    ? tr('Chưa xác nhận được lệnh. Kiểm tra mâm trước khi chạy tiếp.', 'Command unconfirmed. Check the tray before resuming.')
    : {
    done: (english ? `Sorted into bin ${r.bin} · ${(d.ms / 1000).toFixed(1)} s` : `Đã hất vào ngăn ${r.bin} · ${(d.ms / 1000).toFixed(1)} s`), timeout: tr('Actuator không phản hồi', 'Actuator timed out'),
    busy: tr('Actuator đang bận', 'Actuator busy'), bin_full: (english ? `Bin ${r.bin} full. Item held.` : `Ngăn ${r.bin} đầy, chưa hất`), error: tr('Lỗi actuator', 'Actuator error'),
  }[d.state] || d.state;
  const glyph = d.state === 'done'
    ? svgIcon('M20 6L9 17l-5-5', 'svg-ic sm', '0 0 24 24', '2')
    : svgIcon('M12 8v5M12 16.5h.01M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z', 'svg-ic sm', '0 0 24 24', '2');
  return h('div', { class: `disp ${d.state === 'done' ? 'ok' : 'bad'}` }, glyph, text);
}

/** Result: winner + confidence, how far ahead of the runner-up, and the model's score for every bin. */
export function ResultCard(r, sort) {
  if (!r) return h('div', { class: 'res-card muted' }, tr('Chưa có kết quả.', 'No results yet.'));
  if (r.has_object === false) return h('div', { class: 'res-card muted' }, tr('Khay trống', 'Empty tray'));
  if (r.detections?.length > 1) {
    return h('div', { class: 'res-card' },
      h('strong', {}, (english ? `Detected ${r.detections.length} items` : `Phát hiện ${r.detections.length} món`)),
      h('div', { class: 'raw-chips' },
        r.detections.map((d) => h('span', { class: 'chip' }, `${d.item} ${pctText(d.confidence)}`))),
      r.source === 'upload' ? null : h('div', { class: 'verdict warn' },
        tr('Khay đang giữ các món. Hãy để lại một món để phân loại.', 'Multiple items on the tray. Leave just one to sort.')));
  }
  const b = store.bin(r.label);
  const scores = r.scores || r.probs || {};
  const rows = store.get().labels.map((x) => ({ ...x, v: Number(scores[x.id] || 0) })).sort((x, y) => y.v - x.v);
  const [first, second] = rows;
  const margin = r.margin ?? (first && second ? first.v - second.v : 0);
  const [kind, verdict] = r.uncertain ? ['bad', tr('Không chắc → bỏ vào Rác khác', 'Uncertain → Other')]
    : margin >= 0.3 ? ['ok', tr('Chắc chắn', 'High confidence')] : margin >= 0.1 ? ['warn', tr('Khá chắc', 'Likely')] : ['bad', tr('Phân vân', 'Uncertain')];
  const gap = second && second.v > 0 ? (english ? ` · ${Math.round(margin * 100)} pts ahead of ${second.displayName}` : ` · hơn ${second.displayName} ${Math.round(margin * 100)} điểm`) : '';
  const pct = (v) => (v > 0 && v < 0.01 ? '<1%' : `${Math.round(v * 100)}%`);
  return h('div', { class: 'res-card' },
    h('div', { class: 'result' },
      h('span', { style: { color: b.color } }, `${b.displayName || r.label}`, h('small', {}, (english ? `Bin ${r.bin}` : `Ngăn ${r.bin}`))),
      h('span', { class: 'pct', style: { color: b.color } }, `${Math.round((r.confidence || 0) * 100)}%`)),
    h('div', { class: `verdict ${kind}` }, verdict + gap, r.blurry ? h('span', { class: 'muted' }, tr(' · ảnh hơi mờ', ' · slightly blurry')) : null),
    rows.length ? h('div', { class: 'scores', title: tr('Điểm model cho từng ngăn (YOLO chấm từng loại riêng, không cộng thành 100%)', 'YOLO scores each class independently. Bin scores need not add up to 100%.') },
      rows.map((x) => h('div', { class: `score-row ${x.id === first.id ? 'win' : ''}` },
        h('span', { class: 'score-name' }, h('b', {}, x.bin), x.displayName),
        h('span', { class: 'score-bar' }, h('i', { style: { width: `${Math.max(0, Math.min(1, x.v)) * 100}%`, background: x.color } })),
        h('span', { class: 'score-val mono' }, pct(x.v))))) : null,
    weightLine(r),
    dispatchLine(r, sort),
    r.item || r.timing || Object.keys(r.raw_scores || {}).length ? h('details', { class: 'ai-details small' },
      h('summary', {}, tr('Chi tiết AI', 'AI details'), r.item ? ` · ${r.item} ${pct(r.item_conf || 0)}` : ''),
      rawLines(r),
      r.timing ? h('div', { class: 'muted small0' },
        (english ? `AI ${Math.round(r.timing.detect_ms)} ms/frame · total ${(r.timing.total_ms / 1000).toFixed(1)} s` : `AI ${Math.round(r.timing.detect_ms)} ms/ảnh · cả lần ${(r.timing.total_ms / 1000).toFixed(1)} s`)) : null) : null);
}

const pctText = (v) => (v > 0 && v < 0.01 ? '<1%' : `${Math.round(v * 100)}%`);

/** What the model itself saw (its raw classes, English names) next to what the system decided: for tuning the training. */
function rawLines(r) {
  const raw = Object.entries(r.raw_scores || {}).sort((a, b) => b[1] - a[1]);
  if (!r.item && !raw.length) return null;
  return h('div', { class: 'raw', title: tr('Điểm của từng lớp gốc của model YOLO, dùng để điều chỉnh việc huấn luyện', 'Raw YOLO class scores for training review') },
    r.item ? h('div', { class: 'raw-item' }, h('b', {}, `${r.item} ${pctText(r.item_conf || 0)}`), h('span', { class: 'muted' }, tr(' · lớp model nhìn thấy', ' · detected class'))) : null,
    raw.length > 1 ? h('div', { class: 'raw-chips' }, raw.map(([k, v]) => h('span', { class: `chip ${k === r.item ? 'win' : ''}` }, `${k} ${pctText(v)}`))) : null);
}

/** Format grams: 42 g, 1,25 kg. */
export function fmtGrams(g) {
  if (g == null) return '--';
  g = Math.max(0, g);
  return g >= 1000 ? `${(g / 1000).toLocaleString(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} kg` : `${Math.round(g)} g`;
}
export const fmtVnd = (v) => `${Math.round(Math.max(0, v || 0)).toLocaleString(locale)} ${english ? 'VND' : 'đ'}`;

/** Weight and price of the item (only the bin with the load cell reports them). */
function weightLine(r) {
  if (!r.weighed) return null;
  if (r.weight_g == null) return h('div', { class: 'weight muted' }, tr('Không cân được vật này', 'Could not weigh this item'));
  return h('div', { class: 'weight' }, tr('Lượt vừa cân · ', 'Last item · '), h('b', {}, fmtGrams(r.weight_g)),
    r.price_vnd ? h('span', {}, ` · ≈ ${fmtVnd(r.price_vnd)}`) : null);
}

/** Segmented control: [{value,label}], selected value gets filled. */
export function Segmented(options, value, onPick) {
  return h('div', { class: 'seg' }, options.map((o) =>
    h('button', { class: o.value === value ? 'on' : '', onClick: () => onPick(o.value) }, o.label)));
}

/** Switch row: label on the left, toggle on the right. */
export function Switch(label, checked, onToggle) {
  const sw = h('button', { class: `switch ${checked ? 'on' : ''}`, role: 'switch', 'aria-checked': String(!!checked),
    onClick: onToggle }, h('i', {}));
  return h('div', { class: 'switch-row' }, h('span', {}, label), sw);
}

/** Number input with - / + buttons. */
export function Stepper({ value, step = 1, min = -1e9, max = 1e9, onChange }) {
  const input = h('input', { type: 'number', value, step });
  const set = (v) => {
    const n = Math.min(max, Math.max(min, Number(v)));
    input.value = n;
    onChange?.(n);
  };
  input.addEventListener('change', () => set(input.value));
  return h('span', { class: 'stepper' },
    h('button', { onClick: () => set(Number(input.value) - step) }, '−'),
    input,
    h('button', { onClick: () => set(Number(input.value) + step) }, '+'));
}

export function DeviceRow(d, name) {
  return h('div', { class: 'dev' },
    h('i', { class: `dot ${d?.online ? 'ok' : 'bad'}` }),
    h('div', { class: 'grow' }, h('div', { class: 'dev-name' }, name),
      h('div', { class: 'muted mono small0' }, d?.url ? d.url.replace(/^https?:\/\//, '') : tr('chưa tìm thấy', 'not found'))));
}

const NS = 'http://www.w3.org/2000/svg';
function svg(tag, attrs = {}, ...kids) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  for (const kid of kids) if (kid != null) el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  return el;
}

/** Number tile: small label, big value. */
export function StatTile(label, value, hint) {
  return h('div', { class: 'tile' }, h('div', { class: 'muted small' }, label),
    h('div', { class: 'tile-value' }, value), hint ? h('div', { class: 'muted small' }, hint) : null);
}

/** Horizontal bars with the value and share written next to every bar (identity never relies on colour alone). */
export function BarChart(items) {
  const max = Math.max(1, ...items.map((i) => i.value));
  const total = items.reduce((a, i) => a + i.value, 0) || 1;
  return h('div', { class: 'bars' }, items.map((i) => h('div', { class: 'bar-row', title: `${i.label}: ${i.value}` },
    h('span', { class: 'bar-label' }, i.label),
    h('div', { class: 'bar' }, h('i', { style: { width: `${(i.value / max) * 100}%`, background: i.color || 'var(--text)' } })),
    h('span', { class: 'mono bar-val' }, `${i.value} · ${Math.round((i.value / total) * 100)}%`))));
}

/** Donut: share of each item; centre shows the total. Legend with values sits beside it. */
export function Donut(items, centreLabel = tr('tổng', 'total')) {
  const total = items.reduce((a, i) => a + i.value, 0);
  const R = 52, C = 2 * Math.PI * R, GAP = 2;
  const root = svg('svg', { viewBox: '0 0 140 140', width: 140, height: 140, role: 'img', 'aria-label': tr('Tỉ lệ theo loại rác', 'Waste breakdown') });
  root.append(svg('circle', { cx: 70, cy: 70, r: R, fill: 'none', stroke: 'var(--line)', 'stroke-width': 16 }));
  let acc = 0;
  if (total > 0) for (const i of items) {
    const len = (i.value / total) * C;
    if (len > 0) {
      const arc = svg('circle', { cx: 70, cy: 70, r: R, fill: 'none', stroke: i.color, 'stroke-width': 16,
        'stroke-dasharray': `${Math.max(0, len - GAP)} ${C}`, 'stroke-dashoffset': -acc, transform: 'rotate(-90 70 70)' },
      svg('title', {}, `${i.label}: ${i.value}`));
      root.append(arc);
    }
    acc += len;
  }
  root.append(svg('text', { x: 70, y: 70, 'text-anchor': 'middle', 'font-size': 26, 'font-weight': 600, fill: 'currentColor' }, total),
    svg('text', { x: 70, y: 90, 'text-anchor': 'middle', 'font-size': 11, fill: 'var(--muted)' }, centreLabel));
  const legend = h('div', { class: 'legend' }, items.map((i) => h('div', { class: 'legend-row' },
    h('i', { class: 'swatch', style: { background: i.color } }), h('span', { class: 'grow' }, i.label),
    h('b', { class: 'mono' }, i.value))));
  return h('div', { class: 'donut' }, root, legend);
}

/** Column chart over time: thin rounded columns, faint grid, only the maximum labelled; hover/tap gives the exact value. */
export function Columns(items, { height = 140 } = {}) {
  const W = 560, padL = 28, padB = 20, padT = 14, n = items.length;
  const max = Math.max(1, ...items.map((i) => i.value));
  const top = Math.ceil(max / 4) * 4 || 4;
  const bw = Math.min(28, ((W - padL) / Math.max(n, 1)) * 0.6), step = (W - padL) / Math.max(n, 1);
  const el = svg('svg', { viewBox: `0 0 ${W} ${height + padB + padT}`, width: '100%', role: 'img', 'aria-label': tr('Số lần phân loại theo ngày', 'Daily sorts') });
  for (let g = 0; g <= 4; g++) {
    const y = padT + height - (g / 4) * height;
    el.append(svg('line', { x1: padL, x2: W, y1: y, y2: y, stroke: 'var(--line)', 'stroke-width': 1 }),
      svg('text', { x: padL - 6, y: y + 4, 'text-anchor': 'end', 'font-size': 10, fill: 'var(--muted)' }, Math.round((g / 4) * top)));
  }
  const peak = items.findIndex((i) => i.value === max && max > 0);
  items.forEach((it, k) => {
    const x = padL + k * step + (step - bw) / 2, bh = (it.value / top) * height, y = padT + height - bh;
    const g = svg('g', {}, svg('title', {}, `${it.label}: ${it.value}`),
      svg('rect', { x, y: it.value ? y : padT + height - 1, width: bw, height: it.value ? bh : 1, rx: 4, fill: 'var(--text)', opacity: 0.85 }),
      svg('rect', { x: padL + k * step, y: padT, width: step, height, fill: 'transparent' }));
    el.append(g);
    if (k === peak) el.append(svg('text', { x: x + bw / 2, y: y - 4, 'text-anchor': 'middle', 'font-size': 11, 'font-weight': 600, fill: 'currentColor' }, it.value));
    if (n <= 7 || k % 2 === 0) el.append(svg('text', { x: x + bw / 2, y: height + padT + 14, 'text-anchor': 'middle', 'font-size': 10, fill: 'var(--muted)' }, it.label));
  });
  return el;
}

/** Round bin button: number inside, bin name below. */
export function BinDot(bin, { active, onClick }) {
  return h('button', { class: `bin-dot ${active ? 'on' : ''}`, style: { '--c': bin.color }, onClick },
    h('span', { class: 'bin-circle' }, bin.bin), h('span', { class: 'bin-name' }, bin.displayName));
}
