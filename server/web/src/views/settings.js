import { english, locale, tr } from '../i18n.js';
import { api, apiKey, setApiKey } from '../api/client.js';
import { h, toast } from '../components/dom.js';
import { Stepper, Switch, Tip } from '../components/widgets.js';
import { store } from '../state/store.js';

/* Every setting: readable name, what it does, and what to type. kind: pct = 0..1 shown as %, num, sel, bool. */
const SECTIONS = [
  {
    title: tr('Nhận diện', 'Detection'), desc: tr('Model nhìn rác thế nào và khi nào thì coi là chắc chắn.', 'How the model detects items and decides when to commit.'),
    items: [
      { key: 'det_conf', kind: 'pct', name: tr('Ngưỡng nhìn thấy vật', 'Detection threshold'), model: true,
        tip: tr('Từ mức này model mới coi là trên khay có vật. Thấp: nhạy hơn nhưng dễ báo nhầm bóng hoặc vết bẩn. Cao: dễ bỏ sót vật nhỏ hoặc mờ. Mặc định 20%.', 'Minimum score to detect an item. Lower values may include shadows or stains. Higher values may miss small or blurry objects. Default 20%.') },
      { key: 'presence_min_diff', kind: 'num', step: 1, min: 1, max: 60, name: tr('Độ nhạy khay trắng', 'White tray sensitivity'), unit: tr('mức xám', 'gray levels'),
        tip: tr('So với ảnh khay trống: lệch bao nhiêu mức xám thì coi là có vật. Dùng khi model không thấy vật, ví dụ giấy trắng trên khay trắng. Nhỏ: nhạy hơn nhưng dễ nhầm khi ánh sáng đổi. Nên đặt 8–20.', 'Minimum brightness difference from the empty reference when the model misses an item such as white paper. Lower values are more sensitive to lighting. Suggested range 8–20.') },
      { key: 'vote_frames', kind: 'num', step: 1, min: 1, max: 7, name: tr('Số ảnh mỗi lần', 'Frames per sort'), unit: tr('ảnh', 'frames'),
        tip: tr('Mỗi lần phân loại chụp ngần này ảnh rồi lấy kết quả theo đa số. Nhiều ảnh: chắc hơn nhưng chậm hơn khoảng 0,1–0,3 giây mỗi ảnh. Mặc định 5 ảnh, cần ít nhất 3 ảnh đồng ý.', 'The majority of frames decides the bin. More frames take longer. By default 3 out of 5 must agree.') },
      { key: 'blur_min', kind: 'num', step: 5, min: 0, max: 500, name: tr('Độ nét tối thiểu', 'Minimum sharpness'), adv: true,
        tip: tr('Ảnh kém nét hơn mức này thì chụp lại (tối đa 3 lần). Nếu máy chụp lại liên tục thì giảm xuống. Nên đặt 30–80.', 'Retry blurry captures up to three attempts. Lower this value if captures keep repeating. Suggested range 30–80.') },
      { key: 'min_area_frac', kind: 'pct', step: 0.005, max: 0.2, name: tr('Kích thước vật tối thiểu', 'Minimum item size'), adv: true,
        tip: tr('Tính theo phần trăm khung hình. Vật nhỏ hơn mức này bị bỏ qua (coi là bụi hoặc nhiễu). Nên đặt 1–3%.', 'Percentage of the frame. Smaller changes are treated as noise. Suggested range 1–3%.') },
      { key: 'det_min_area_frac', kind: 'pct', step: 0.001, max: 0.1, name: tr('Box nhỏ nhất được tính', 'Minimum box area'), adv: true,
        tip: tr('Box nhỏ hơn mức này (theo phần trăm khung hình) bị coi là nhiễu. Nên đặt 0,2–1%.', 'Ignore smaller boxes as noise. Suggested range 0.2–1% of the frame.') },
      { key: 'det_max_area_frac', kind: 'pct', step: 0.05, max: 1, name: tr('Box lớn nhất được tính', 'Maximum box area'), adv: true,
        tip: tr('Mặc định 90%. Giảm giới hạn có thể bỏ sót lon hoặc vật gần camera.', 'Default 90%. Lower values can exclude cans or other items close to the camera.') },
      { key: 'al_pool', kind: 'bool', name: tr('Lưu ảnh model không chắc', 'Save uncertain images'), adv: true,
        tip: tr('Tự lưu ảnh model không chắc hoặc phân vân giữa hai lớp vào thư mục al_pool của server, để gắn nhãn lại và huấn luyện vòng sau (xem ml/al_review.py --pool).', 'Keep uncertain or closely scored frames in al_pool for review and retraining with ml/al_review.py --pool.') },
      { key: 'al_pool_margin', kind: 'pct', step: 0.01, max: 0.5, name: tr('Phân vân khi hai lớp chênh dưới', 'Save if top scores differ by less than'), adv: true,
        tip: tr('Nếu điểm của hai lớp gốc cao nhất chênh nhau ít hơn mức này thì cũng lưu ảnh vào al_pool. Nên đặt 10–20%.', 'Save frames in al_pool when the top two raw scores are close. Suggested range 10–20%.') },
      { key: 'tau', kind: 'pct', name: tr('Ngưỡng tin cậy (model cũ)', 'Confidence threshold (legacy)'), model: true, adv: true, legacy: true,
        tip: tr('Chỉ dùng khi không có model YOLO (chế độ phân loại cũ).', 'Used only with the legacy classifier when YOLO is unavailable.') },
      { key: 'delta', kind: 'pct', name: tr('Chênh lệch top-2 (model cũ)', 'Top-two margin (legacy)'), model: true, adv: true, legacy: true,
        tip: tr('Chế độ cũ: nếu hai loại cao nhất chênh nhau ít hơn mức này thì coi là không chắc.', 'The legacy classifier marks closer scores as uncertain.') },
    ],
  },
  {
    title: tr('Tự động', 'Automatic'), desc: tr('Khi bật Tự động phân loại ở trang Live.', 'Applies when automatic sorting is enabled on Live.'),
    items: [
      { key: 'auto_interval_sec', kind: 'num', step: 0.5, min: 0.5, max: 30, name: tr('Kiểm tra khay mỗi', 'Check tray every'), unit: tr('giây', 'seconds'),
        tip: tr('Máy nhìn khay bao lâu một lần để xem có rác mới chưa. Cần thấy vật 2 lần liên tiếp mới phân loại. Ngắn: phản ứng nhanh hơn nhưng tốn CPU hơn. Nên đặt 1–3.', 'Require two positive checks in a row. Shorter intervals increase CPU load. Suggested range 1–3.') },
      { key: 'cooldown_sec', kind: 'num', step: 0.5, min: 0, max: 30, name: tr('Nghỉ sau mỗi lần', 'Cooldown after sorting'), unit: tr('giây', 'seconds'),
        tip: tr('Chờ sau mỗi lần hất để rác rơi hẳn và khay đứng yên rồi mới nhìn tiếp. Nên đặt 1–3.', 'Allow the item to drop and the tray to settle. Suggested range 1–3.') },
      { key: 'job_timeout_sec', kind: 'num', step: 5, min: 10, max: 120, name: tr('Chờ actuator tối đa', 'Actuator timeout'), unit: tr('giây', 'seconds'), adv: true,
        tip: tr('Quá thời gian này mà mâm chưa xong thì báo "Actuator không phản hồi". Nên đặt 30.', 'Report an actuator timeout if the job takes longer. Suggested value 30.') },
    ],
  },
  {
    title: 'Camera', desc: '',
    items: [
      { key: 'capture.res', kind: 'sel', name: tr('Độ phân giải chụp', 'Capture resolution'),
        options: [['vga', 'VGA 640×480'], ['svga', 'SVGA 800×600'], ['xga', 'XGA 1024×768']],
        tip: tr('SVGA là mức cân bằng. XGA nét hơn nhưng chụp chậm hơn và stream giật hơn. Khi giống độ phân giải đang stream, máy lấy ảnh thẳng từ stream nên không bị đứng hình.', 'SVGA balances speed and detail. XGA is sharper but slower. Matching the stream resolution allows direct frame capture.') },
      { key: 'capture_from_stream', kind: 'bool', name: tr('Chụp từ luồng stream', 'Capture from stream'),
        tip: tr('Bật: lấy ảnh từ stream đang chạy nên nhanh hơn và camera không bị đứng hình khi phân loại. Tắt: lần nào cũng chụp riêng bằng /capture.', 'Read the active stream to avoid interruptions. When off, use /capture for each frame.') },
      { key: 'capture.flash', kind: 'bool', name: tr('Bật flash khi chụp', 'Flash on capture'), adv: true,
        tip: tr('Nháy đèn mỗi lần chụp. Khi bật, máy phải chụp riêng (không lấy từ stream).', 'Fire the flash for each photo. Requires a separate capture outside the stream.') },
      { key: 'capture.q', kind: 'num', step: 1, min: 5, max: 30, name: tr('Nén JPEG', 'JPEG compression'), adv: true,
        tip: tr('Số nhỏ thì ảnh đẹp hơn nhưng file lớn hơn. Nên đặt 10–12.', 'Lower values give better quality and larger files. Suggested range 10–12.') },
    ],
  },
];

const getK = (o, k) => k.split('.').reduce((x, p) => x?.[p], o);
const setK = (o, k, v) => { const ps = k.split('.'); const last = ps.pop(); ps.reduce((x, p) => x[p], o)[last] = v; };

export function mount(root) {
  let cfg = null, saved = '', meta = {};
  const saveBtn = h('button', { class: 'primary', disabled: true }, tr('Lưu thay đổi', 'Save changes'));
  const bar = h('div', { class: 'savebar' }, h('span', { class: 'small0' }, tr('Có thay đổi chưa lưu', 'Unsaved changes')), saveBtn);
  const body = h('div', { class: 'settings' });

  // Devices owns prices. A settings tab opened earlier must never write them back.
  const values = () => { const { api_key, device_keys, price_per_kg, _meta, ...v } = cfg; return v; };
  const dirty = () => { const d = JSON.stringify(values()) !== saved; saveBtn.disabled = !d; bar.classList.toggle('show', d); };

  saveBtn.addEventListener('click', async () => {
    try {
      const r = await api.patch('/settings', { values: values() });
      cfg = { ...r, _meta: meta };
      saved = JSON.stringify(values()); dirty(); toast(tr('Đã lưu', 'Saved'));
    } catch (e) { toast(e.message); }
  });

  function control(it) {
    const v = getK(cfg, it.key);
    const set = (x) => { setK(cfg, it.key, x); dirty(); };
    if (it.kind === 'bool') {
      return h('button', { class: `switch ${v ? 'on' : ''}`, role: 'switch', 'aria-label': it.name, 'aria-checked': String(!!v),
        onClick: () => { set(!getK(cfg, it.key)); render(); } }, h('i', {}));
    }
    if (it.kind === 'sel') {
      const sel = h('select', {}, it.options.map(([val, t]) => h('option', { value: val, selected: val === v }, t)));
      sel.addEventListener('change', () => set(sel.value));
      return sel;
    }
    if (it.kind === 'pct') {
      const eff = v ?? meta.model?.[it.key] ?? 0;
      const max = it.max ?? 1, step = it.step ?? 0.01;
      const fmt = (x) => `${Math.round(Number(x) * 1000) / 10}%`;
      const out = h('span', { class: 'mono val' }, fmt(eff));
      const range = h('input', { type: 'range', min: 0, max, step, value: eff });
      const auto = it.model ? h('button', { class: `chipbtn ${v == null ? 'on' : ''}`, title: tr('Dùng giá trị model đã hiệu chỉnh', 'Use the calibrated model value'),
        onClick: () => { set(null); render(); } }, tr('Theo model', 'Use model')) : null;
      range.addEventListener('input', () => { out.textContent = fmt(range.value); set(Number(range.value)); auto?.classList.remove('on'); });
      return h('span', { class: 'ctl' }, range, out, auto);
    }
    return h('span', { class: 'ctl' }, Stepper({ value: v, step: it.step, min: it.min, max: it.max, onChange: set }),
      it.unit ? h('span', { class: 'muted small0 unit' }, it.unit) : null);
  }

  const row = (it) => h('div', { class: 'set-row' }, h('div', { class: 'set-name' }, it.name, Tip(it.tip)), control(it));

  function thresholdCard() {
    const defaults = meta.defaults?.det_tau_by_class;
    if (!defaults || !cfg.det_tau_by_class) {
      return h('section', { class: 'set-card' }, row({ key: 'det_tau', kind: 'pct', model: true,
        name: tr('Ngưỡng chung', 'Global threshold'), tip: tr('Cập nhật server để chỉnh ngưỡng theo lớp.', 'Update the server for per-class thresholds.') }));
    }
    const names = { Paper: tr('Giấy', 'Paper'), Battery: tr('Pin', 'Battery'), Electronic: tr('Điện tử', 'Electronic'), Plastic: tr('Nhựa', 'Plastic'), Mask: tr('Khẩu trang', 'Mask'), Metal: tr('Kim loại', 'Metal') };
    const refresh = [];
    const sync = () => { refresh.forEach(fn => fn()); dirty(); };
    const slider = (name) => {
      const key = name ? 'det_tau_by_class.' + name : 'det_tau';
      const label = name ? names[name] || name : tr('Ngưỡng chung', 'Global threshold');
      const range = h('input', { type: 'range', min: 0, max: 100, step: 1, id: key });
      const output = h('output', { class: 'mono val', for: key });
      const follow = h('button', { class: 'chipbtn', 'aria-label': name ? label + tr(' theo ngưỡng chung', ' uses global threshold') : tr('Ngưỡng chung theo model', 'Model threshold'),
        onClick: () => { setK(cfg, key, null); sync(); } }, name ? tr('Theo chung', 'Use global') : tr('Theo model', 'Use model'));
      refresh.push(() => {
        const value = getK(cfg, key);
        const pct = Math.round(100 * (value ?? cfg.det_tau ?? meta.model?.det_tau ?? 0.35));
        range.value = pct;
        range.setAttribute('aria-valuetext', pct + '%');
        output.textContent = pct + '%';
        follow.classList.toggle('on', value == null);
        follow.setAttribute('aria-pressed', String(value == null));
      });
      range.addEventListener('input', () => { setK(cfg, key, Number(range.value) / 100); sync(); });
      return h('div', { class: 'set-row' },
        h('label', { class: 'set-name', for: key }, label, name && name !== label ? h('span', { class: 'muted' }, name) : null),
        h('span', { class: 'ctl' }, range, output, follow));
    };
    const reset = h('button', { class: 'chipbtn', onClick: () => {
      cfg.det_tau = null;
      cfg.det_tau_by_class = { ...defaults };
      sync();
    } }, tr('Khôi phục mặc định', 'Restore defaults'));
    const card = h('section', { class: 'set-card thresholds' },
      h('header', {}, h('div', {}, h('h3', {}, tr('Ngưỡng theo lớp', 'Per-class thresholds')), reset),
        h('p', {}, tr('Mỗi ảnh đạt ngưỡng được tính một phiếu. Cần quá nửa số ảnh cùng chọn một ngăn. Pin và điện tử cùng bỏ phiếu cho ngăn 2.', 'Each qualifying frame casts one vote. A bin needs a majority. Battery and Electronic both vote for bin 2.'))),
      slider(null), Object.keys(defaults).map(slider),
      h('p', { class: 'muted small' }, tr('Khẩu trang và kim loại luôn vào ngăn 3. Ngưỡng hai lớp này chỉ ảnh hưởng đến mức chắc chắn và việc lưu ảnh cần xem lại.', 'Masks and metal go to bin 3. Their thresholds affect confidence and review sampling.')));
    refresh.forEach(fn => fn());
    return card;
  }

  const modelSlot = h('div', {});
  function validation(m) {
    const splits = [['val_real', tr('Camera', 'Camera')], ['val_mixed', tr('Hỗn hợp', 'Mixed')]]
      .filter(([id]) => m.validation?.[id]);
    if (!splits.length) return h('p', { class: 'muted small' },
      tr('Chưa có báo cáo đánh giá khớp với model này.', 'No matching validation report for this model.'));
    const rows = [['val_images', tr('Ảnh đánh giá', 'Validation images')], ['map50', 'mAP50'],
      ['map50_95', 'mAP50–95'], ['precision', 'Precision'], ['recall', 'Recall']];
    return h('table', { class: 'tbl validation' },
      h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, tr('Chỉ số', 'Metric')),
        splits.map(([, title]) => h('th', { scope: 'col' }, title)))),
      h('tbody', {}, rows.map(([key, label]) => h('tr', {}, h('th', { scope: 'row' }, label),
        splits.map(([id]) => {
          const v = m.validation[id][key];
          return h('td', { class: 'mono' }, key === 'val_images' ? v : `${(100 * v).toFixed(2)}%`);
        })))));
  }

  function modelCard() {
    const m = meta.detector;
    if (!m?.file) return '';
    const pc = (v) => (v == null ? '--' : `${(v * 100).toFixed(1)}%`);
    const when = m.mtime ? new Date(m.mtime * 1000).toLocaleDateString(locale) : '--';
    const line = (k, v) => h('div', { class: 'set-row' }, h('div', { class: 'set-name' }, k), h('span', { class: 'mono' }, v));
    return h('section', { class: 'set-card' },
      h('header', {}, h('h3', {}, tr('Model AI đang chạy', 'Active AI model')), h('p', {}, m.source || '')),
      line('File', `${m.file}${m.size_mb ? ` · ${m.size_mb} MB` : ''} · ${when}`),
      line((english ? `Classes (${m.classes?.length ?? 0})` : `Lớp (${m.classes?.length ?? 0})`), (m.classes || []).join(', ') || '--'),
      validation(m),
      line(tr('Ngưỡng mặc định', 'Default thresholds'), (english ? `detect ${pc(m.conf)} · confident ${pc(m.tau)} · locate ${pc(m.conf_low)}` : `nhìn thấy ${pc(m.conf)} · chắc chắn ${pc(m.tau)} · tìm vật ${pc(m.conf_low)}`)),
      line(tr('Tốc độ suy luận', 'Inference time'), m.calls ? (english ? `${m.ms_avg} ms/frame (last ${m.ms_last} ms, ${m.calls} calls)` : `${m.ms_avg} ms/ảnh (gần nhất ${m.ms_last} ms, ${m.calls} lần)`) : tr('chưa chạy lần nào', 'no calls yet')),
      meta.pool ? line(tr('Ảnh đã lưu để huấn luyện', 'Saved training images'), (english ? `${meta.pool.uncertain} uncertain · ${meta.pool.empty} empty` : `${meta.pool.uncertain} không chắc · ${meta.pool.empty} khay trống`)) : null);
  }

  function render() {
    const open = [...body.querySelectorAll('details.set-adv')].map((d) => d.open);
    const theme = h('select', {}, [['', tr('Theo hệ thống', 'System')], ['light', tr('Sáng', 'Light')], ['dark', tr('Tối', 'Dark')]].map(([v, t]) =>
      h('option', { value: v, selected: v === (localStorage.getItem('tn_theme') || '') }, t)));
    theme.addEventListener('change', () => {
      if (theme.value) document.documentElement.dataset.theme = theme.value;
      else delete document.documentElement.dataset.theme;
      try { localStorage.setItem('tn_theme', theme.value); } catch { /* ignore */ }
    });
    const key = h('input', { type: 'password', value: apiKey(), placeholder: tr('để trống nếu không đặt', 'leave blank if unset') });
    key.addEventListener('change', () => { setApiKey(key.value); toast(tr('Đã lưu key cho trình duyệt này', 'Key saved in this browser')); });

    const cards = SECTIONS.map((sec) => {
      const items = sec.items.filter((it) => !(it.legacy && meta.detect_mode));
      const main = items.filter((it) => !it.adv), adv = items.filter((it) => it.adv);
      return h('section', { class: 'set-card' },
        h('header', {}, h('h3', {}, sec.title), sec.desc ? h('p', {}, sec.desc) : null),
        main.map(row),
        adv.length ? h('details', { class: 'set-adv' }, h('summary', {}, tr('Nâng cao', 'Advanced')), adv.map(row)) : null);
    });
    cards.forEach((c, i) => { const d = c.querySelector('details'); if (d && open[i]) d.open = true; });
    modelSlot.replaceChildren(modelCard());
    body.replaceChildren(h('h2', {}, tr('Cài đặt', 'Settings')), thresholdCard(), modelSlot, ...cards,
      h('section', { class: 'set-card' }, h('header', {}, h('h3', {}, tr('Giao diện & bảo mật', 'Appearance and security'))),
        h('div', { class: 'set-row' }, h('div', { class: 'set-name' }, tr('Chủ đề', 'Theme')), theme),
        h('div', { class: 'set-row' }, h('div', { class: 'set-name' }, 'API key',
          Tip(tr('Chỉ cần khi server có đặt API key. Key được lưu trong trình duyệt này và gửi kèm các lệnh điều khiển.', 'Only needed if the server requires an API key. This browser stores the key and sends it with control requests.'))), key)),
      h('p', { class: 'muted small0', style: { textAlign: 'center' } }, (english ? `Server: ${meta.build || 'older build without early results'}` : `Server: ${meta.build || 'bản cũ (chưa có kết quả sớm)'}`)),
      bar);
    dirty();
  }

  let version = 0;
  async function refreshModel() {
    const current = ++version;
    const info = await api.get('/info').catch(() => null);
    if (!info || current !== version) return;
    Object.assign(meta, { build: info.build, detector: info.detector, pool: info.pool });
    modelSlot.replaceChildren(modelCard());
  }
  let model = store.get().model;
  const off = store.on((s) => {
    if (s.model === model) return;
    model = s.model;
    if (cfg && model?.state === 'ready') refreshModel();
  });
  api.get('/settings').then((s) => {
    meta = s._meta || {};
    cfg = s;
    saved = JSON.stringify(values());
    render();
    refreshModel();
  }).catch((e) => toast(e.message));

  root.replaceChildren(body);
  return off;
}
