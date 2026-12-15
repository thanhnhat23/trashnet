import { api } from '../api/client.js';
import { h, toast } from '../components/dom.js';
import { DeviceRow, STEP_TEXT, Segmented, Stepper, Tip, fmtGrams, fmtVnd } from '../components/widgets.js';
import { store } from '../state/store.js';

const GROUPS = [
  ['Mâm quay', [
    ['neutral_us', 'Xung đứng yên (µs)', 1],
    ['delta_us', 'Biên độ quay Δ (µs)', 5],
    ['t90_fwd_ms', 'Quay 90° thuận (ms)', 10],
    ['t90_rev_ms', 'Quay 90° nghịch (ms)', 10],
    ['t180_fwd_ms', 'Quay 180° thuận (ms)', 10],
    ['t180_rev_ms', 'Quay 180° nghịch (ms)', 10],
    ['ramp_ms', 'Tăng/giảm tốc (ms)', 10],
    ['brake_ms', 'Phanh (ms)', 5],
    ['brake_us', 'Lực phanh (µs)', 5],
  ]],
  ['Servo hất', [
    ['dump_rest', 'Góc nghỉ', 1],
    ['dump_target', 'Góc hất', 1],
    ['dump_fwd_ms', 'Thời gian mở (ms)', 50],
    ['dump_hold_ms', 'Giữ mở (ms)', 100],
    ['dump_rev_ms', 'Thời gian đóng (ms)', 50],
  ]],
  ['Nắp (ngăn 3)', [
    ['lid_rest', 'Góc nắp đóng', 1],
    ['lid_open', 'Góc nắp mở', 1],
    ['lid_settle_ms', 'Chờ nắp mở (ms)', 50],
    ['lid_hold_ms', 'Giữ nắp mở tối thiểu (ms)', 100],
    ['lid_quiet_ms', 'Nghỉ sau mỗi lần sắp xếp trước khi tay mở nắp (ms)', 100],
  ]],
  ['Cân (HX711)', [
    ['scale_full_g', 'Thùng đầy khi nặng (g)', 100],
    ['scale_min_item_g', 'Bỏ qua vật nhẹ hơn (g)', 1],
  ]],
  ['Cảm biến', [
    ['full_cm', 'CB1: ngưỡng đầy (cm)', 0.5],
    ['lid_cm', 'CB2: ngưỡng mở nắp (cm)', 0.5],
  ]],
];

export function mount(root) {
  const devices = h('div', {});
  const status = h('div', { class: 'pills' });
  const alerts = h('div', {});
  const calibBox = h('div', {});
  let calib = null;

  const act = (body, msg) => async () => {
    try { await api.post('/actuator/control', body); if (msg) toast(msg); } catch (e) { toast(e.message); }
  };

  function renderDevices() {
    const s = store.get();
    devices.replaceChildren(DeviceRow(s.devices.cam, 'ESP32-CAM'), DeviceRow(s.devices.actuator, 'Actuator'));
    const a = s.actuator;
    if (!a?.online) { status.replaceChildren(h('span', { class: 'muted' }, 'Actuator offline')); }
    else {
      const busy = a.state && a.state !== 'idle';
      const mk = (t, cls = '') => h('span', { class: `pill ${cls}` }, t);
      status.replaceChildren(
        mk(busy ? `Đang ${STEP_TEXT[a.step] || 'chạy'}` : 'Sẵn sàng', busy ? 'warn' : 'ok'),
        mk(`Ngăn ${a.position}`),
        mk(`CB1 ngăn ${a.lid_bin ?? 3}: ${a.dist_full_cm ?? '--'} cm`),
        mk(`CB2 nắp: ${a.dist_lid_cm ?? '--'} cm`),
        ...(a.scale_ok ? [mk(`Thùng 2: ${fmtGrams(a.weight_g)}`)] : (a.scale_bin ? [mk('Cân: mất tín hiệu', 'bad')] : [])),
        ...(a.full ? a.full.map((f, i) => mk(`${i + 1}`, f ? 'bad' : 'ok')) : []));
    }
    const warn = a?.tray_lost ? 'Mất vị trí mâm: nhích mâm về ngăn 1 rồi bấm "Đặt làm Home".'
      : (a?.needs_home ? 'Mâm có thể đã lệch: kiểm tra ngăn 1, nếu lệch thì jog và "Đặt làm Home".' : null);
    alerts.replaceChildren(...(warn ? [h('div', { class: 'alert' }, warn)] : []));
  }

  function manualRow(role, label) {
    const input = h('input', { type: 'text', placeholder: `${label}: http://192.168.x.x`, value: '' });
    const key = h('input', { type: 'password', placeholder: 'key' });
    return h('div', { class: 'row' }, input, key, h('button', {
      onClick: async () => {
        try { await api.post('/devices/manual', { role, url: input.value, key: key.value || null }); toast('Đã lưu'); } catch (e) { toast(e.message); }
      },
    }, 'Lưu'));
  }

  async function saveCalib() {
    try { await api.post('/actuator/calib', calib); toast('Đã lưu'); } catch (e) { toast(e.message); }
  }

  function renderCalib() {
    if (!calib) { calibBox.replaceChildren(h('div', { class: 'muted' }, 'Không đọc được (actuator offline?)')); return; }
    const trim = calib.trim_ms || [0, 0, 0, 0];
    const field = ([key, label, step]) => h('label', { class: 'field' }, label,
      Stepper({ value: calib[key], step, onChange: (v) => { calib[key] = v; } }));
    const groups = GROUPS.map(([title, fields]) => {
      const extra = [];
      if (title === 'Mâm quay') {
        extra.push(h('label', { class: 'field' }, 'Ngăn 4 quay theo',
          Segmented([{ value: 1, label: 'Thuận' }, { value: -1, label: 'Nghịch' }], calib.bin4_dir ?? 1,
            (v) => { calib.bin4_dir = v; renderCalib(); })));
        extra.push(h('label', { class: 'field' }, 'Trim ngăn (ms)',
          h('span', { class: 'trim' },
            trim.map((v, i) => Stepper({ value: v, step: 10, onChange: (n) => { calib.trim_ms[i] = n; } })))));
      }
      if (title.startsWith('Nắp')) {
        extra.push(h('div', { class: 'btn-line' }, h('button', {
          onClick: async () => { [calib.lid_rest, calib.lid_open] = [calib.lid_open, calib.lid_rest]; await saveCalib(); renderCalib(); },
        }, 'Đảo chiều nắp')));
      }
      return h('details', { class: 'acc' }, h('summary', {}, title),
        h('div', { class: 'acc-body' }, ...fields.filter(([k]) => k in calib).map(field), ...extra));
    });
    calibBox.replaceChildren(...groups, h('button', { class: 'primary btn-block', onClick: saveCalib }, 'Lưu hiệu chuẩn'));
  }

  async function loadCalib() {
    try { calib = await api.get('/actuator/calib'); } catch { calib = null; }
    renderCalib();
  }

  /* ---- load cell card: live weight, tare, calibration with a known mass, price per kg ---- */
  const scaleBox = h('div', { class: 'panel' });
  let price = 2000, calGrams = 500, scaleKey = '';
  api.get('/settings').then((s) => { price = (s.price_per_kg || {}).ewaste ?? (s.price_per_kg || {}).glass ?? 2000; renderScale(true); }).catch(() => {});

  const scaleCall = (path, body, ok) => async () => {
    try { await api.post(path, body); toast(ok); } catch (e) { toast(e.message); }
  };

  function renderScale(force = false) {
    const a = store.get().actuator;
    const w = a?.scale_ok ? a.weight_g : null;
    const key = JSON.stringify([!!a?.online, a?.scale_ok, a?.scale_stable, a?.scale_cal, w, price]);
    if (!force && key === scaleKey) return;
    scaleKey = key;
    if (!a?.online) { scaleBox.replaceChildren(h('h3', {}, 'Cân (thùng 2)'), h('div', { class: 'muted' }, 'Actuator offline')); return; }
    if (a.scale_ok === undefined) { scaleBox.replaceChildren(h('h3', {}, 'Cân (thùng 2)'), h('div', { class: 'muted' }, 'Firmware chưa hỗ trợ cân: nạp lại actuator.')); return; }
    const pct = w == null ? 0 : Math.max(0, Math.min(100, (w / 5000) * 100));
    const fullG = calib?.scale_full_g ?? 4000;
    const priceInput = Stepper({ value: price, step: 500, min: 0, max: 1000000, onChange: (v) => { price = v; } });
    const calInput = Stepper({ value: calGrams, step: 50, min: 10, max: 5000, onChange: (v) => { calGrams = v; } });
    scaleBox.replaceChildren(
      h('h3', {}, 'Cân (thùng 2) ', Tip('Load cell 5 kg + HX711 đặt dưới thùng 2. Rác Pin & Điện tử được cân và quy ra tiền.')),
      a.scale_ok ? h('div', { class: 'scale-read' },
        h('b', { class: 'mono' }, fmtGrams(w)), h('span', { class: 'muted' }, a.scale_stable ? ' · ổn định' : ' · đang dao động'),
        h('div', { class: 'bar' }, h('i', { style: { width: `${pct}%`, background: 'var(--accent, #2f7d5b)' } })),
        h('div', { class: 'muted small' }, `Đầy ≈ ${fmtGrams(fullG)} ≈ ${fmtVnd((fullG / 1000) * price)}`))
        : h('div', { class: 'alert' }, 'Không đọc được HX711: kiểm tra dây DT (G32), SCK (G33), VCC 3V3, GND.'),
      a.scale_ok && !a.scale_cal ? h('div', { class: 'alert' }, 'Chưa hiệu chuẩn: số gam chỉ là ước lượng. Trừ bì khi cân trống, rồi đặt vật mẫu đã biết khối lượng và bấm Hiệu chuẩn.') : null,
      h('div', { class: 'btn-line' }, h('button', { onClick: scaleCall('/actuator/scale/tare', {}, 'Đã trừ bì') }, 'Trừ bì (cân trống)')),
      h('label', { class: 'field' }, 'Khối lượng mẫu (g)', calInput,
        Tip('Đặt vật mẫu đã biết khối lượng (ví dụ chai nước 500 g) lên khay thùng 2 rồi bấm Hiệu chuẩn.')),
      h('div', { class: 'btn-line' }, h('button', { onClick: () => scaleCall('/actuator/scale/cal', { grams: calGrams }, 'Đã hiệu chuẩn')() }, 'Hiệu chuẩn')),
      h('label', { class: 'field' }, 'Giá Pin & Điện tử (đ/kg)', priceInput,
        Tip('Số tiền quy đổi = khối lượng × giá. Loại rác khác để 0 đ.')),
      h('div', { class: 'btn-line' }, h('button', { onClick: async () => {
        try { await api.patch('/settings', { values: { price_per_kg: { ewaste: price } } }); toast('Đã lưu giá'); } catch (e) { toast(e.message); }
      } }, 'Lưu giá')));
  }

  /* ---- config backup: the server mirrors the board's calibration into var/device_config.json ---- */
  const backupBox = h('div', { class: 'panel' });
  async function renderBackup() {
    let b = null;
    try { b = await api.get('/actuator/backup'); } catch { /* server too old */ }
    if (!b) { backupBox.replaceChildren(); return; }
    const when = b.updated ? new Date(b.updated * 1000).toLocaleString('vi-VN') : 'chưa có';
    backupBox.replaceChildren(
      h('h3', {}, 'Sao lưu cấu hình ', Tip('Mỗi lần bạn lưu hiệu chuẩn (web hoặc terminal) hay trừ bì/hiệu chuẩn cân, server chép vào file này. Sau khi xóa flash (clean_flash), mạch trống sẽ tự nhận lại từ file khi mở web.')),
      h('div', { class: 'muted small' }, `File: ${b.path}`, h('br', {}), `Cập nhật: ${when}`),
      h('div', { class: 'btn-line' }, h('button', { disabled: !b.has_calib, onClick: async () => {
        try { await api.post('/actuator/backup/restore'); toast('Đã nạp cấu hình vào mạch'); loadCalib(); } catch (e) { toast(e.message); }
      } }, 'Khôi phục vào mạch')));
  }

  const rescan = h('button', { class: 'primary' }, 'Kết nối lại');
  rescan.addEventListener('click', async () => {
    rescan.disabled = true; rescan.textContent = 'Đang tìm…';
    try {
      const r = await api.post('/devices/rescan');
      store.set({ devices: Object.fromEntries(r.devices.map((x) => [x.role, x])) });
      toast(r.devices.every((x) => x.online) ? 'Đã kết nối lại' : 'Chưa thấy thiết bị');
    } catch (err) { toast(err.message); } finally { rescan.disabled = false; rescan.textContent = 'Kết nối lại'; }
  });

  const bins = [1, 2, 3, 4].map((n) => h('button', { onClick: act({ action: 'rotate', bin: n }) }, `Ngăn ${n}`));
  const jog = [[-1, 30], [-1, 10], [1, 10], [1, 30]].map(([dir, ms]) =>
    h('button', { onClick: act({ action: 'jog', dir, ms }) }, `${dir > 0 ? '+' : '−'}${ms}`));

  root.replaceChildren(
    h('h2', {}, 'Thiết bị'),
    h('div', { class: 'panel' }, devices, status, h('div', { class: 'btn-line', style: { marginTop: 'var(--s2)' } }, rescan),
      h('details', { class: 'acc flat' }, h('summary', {}, 'Nhập địa chỉ tay'), h('div', { class: 'acc-body' }, manualRow('cam', 'CAM'), manualRow('actuator', 'Actuator')))),
    alerts,
    h('h2', {}, 'Thử nhanh'),
    h('div', { class: 'panel' }, h('h3', {}, 'Quay mâm tới'), h('div', { class: 'btn-line' }, bins)),
    h('div', { class: 'panel' }, h('h3', {}, 'Nắp và hất'),
      h('div', { class: 'btn-line' },
        h('button', { onClick: act({ action: 'lid_open' }) }, 'Mở nắp'),
        h('button', { onClick: act({ action: 'lid_close' }) }, 'Đóng nắp'),
        h('button', { onClick: act({ action: 'dump' }) }, 'Hất rác'))),
    h('div', { class: 'panel' }, h('h3', {}, 'Căn chỉnh mâm (ms)'),
      h('div', { class: 'btn-line' }, jog, h('button', { onClick: act({ action: 'home_set' }, 'Đã đặt Home') }, 'Đặt làm Home'))),
    scaleBox,
    h('h2', {}, 'Hiệu chuẩn'), calibBox, backupBox);

  renderDevices();
  renderScale(true);
  loadCalib();
  renderBackup();
  const bk = setInterval(renderBackup, 10000);
  const off = store.on(() => { renderDevices(); renderScale(); });
  return () => { off(); clearInterval(bk); };
}
