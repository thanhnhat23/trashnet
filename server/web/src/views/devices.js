import { english, locale, tr } from '../i18n.js';
import { api } from '../api/client.js';
import { h, toast } from '../components/dom.js';
import { DeviceRow, STEP_TEXT, Segmented, Stepper, Tip, fmtGrams, fmtVnd } from '../components/widgets.js';
import { store } from '../state/store.js';

const GROUPS = [
  [tr('Mâm quay', 'Turntable'), [
    ['neutral_us', tr('Xung đứng yên (µs)', 'Neutral pulse (µs)'), 1],
    ['delta_us', tr('Biên độ quay Δ (µs)', 'Drive offset Δ (µs)'), 5],
    ['t90_fwd_ms', tr('Quay 90° thuận (ms)', '90° forward (ms)'), 10],
    ['t90_rev_ms', tr('Quay 90° nghịch (ms)', '90° reverse (ms)'), 10],
    ['t180_fwd_ms', tr('Quay 180° thuận (ms)', '180° forward (ms)'), 10],
    ['t180_rev_ms', tr('Quay 180° nghịch (ms)', '180° reverse (ms)'), 10],
    ['ramp_ms', tr('Tăng/giảm tốc (ms)', 'Ramp time (ms)'), 10],
    ['brake_ms', 'Phanh (ms)', 5],
    ['brake_us', tr('Lực phanh (µs)', 'Braking pulse (µs)'), 5],
  ]],
  [tr('Servo hất', 'Dump servo'), [
    ['dump_rest', tr('Góc nghỉ', 'Rest angle'), 1],
    ['dump_target', tr('Góc hất', 'Dump angle'), 1],
    ['dump_fwd_ms', tr('Thời gian mở (ms)', 'Opening time (ms)'), 50],
    ['dump_hold_ms', tr('Giữ mở (ms)', 'Hold open (ms)'), 100],
    ['dump_rev_ms', tr('Thời gian đóng (ms)', 'Closing time (ms)'), 50],
  ]],
  [tr('Nắp (ngăn 3)', 'Lid (bin 3)'), [
    ['lid_rest', tr('Góc nắp đóng', 'Closed angle'), 1],
    ['lid_open', tr('Góc nắp mở', 'Open angle'), 1],
    ['lid_settle_ms', tr('Chờ nắp mở (ms)', 'Wait for lid (ms)'), 50],
    ['lid_hold_ms', tr('Giữ nắp mở tối thiểu (ms)', 'Minimum open time (ms)'), 100],
    ['lid_quiet_ms', tr('Nghỉ sau mỗi lần sắp xếp trước khi tay mở nắp (ms)', 'Hand sensor delay after sorting (ms)'), 100],
  ]],
  [tr('Cân (HX711)', 'Scale (HX711)'), [
    ['scale_full_g', tr('Thùng đầy khi nặng (g)', 'Full at (g)'), 100],
    ['scale_min_item_g', tr('Bỏ qua vật nhẹ hơn (g)', 'Ignore items below (g)'), 1],
  ]],
  [tr('Cảm biến', 'Sensors'), [
    ['full_cm', tr('CB1: ngưỡng đầy (cm)', 'CB1 full threshold (cm)'), 0.5],
    ['lid_cm', tr('CB2: ngưỡng mở nắp (cm)', 'CB2 lid threshold (cm)'), 0.5],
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
    const a = s.connected ? s.actuator : null;
    if (!a?.online) { status.replaceChildren(h('span', { class: 'muted' }, tr('Actuator chưa kết nối', 'Actuator offline'))); }
    else {
      const busy = a.state && a.state !== 'idle';
      const mk = (t, cls = '') => h('span', { class: `pill ${cls}` }, t);
      status.replaceChildren(
        mk(busy ? (english ? `${STEP_TEXT[a.step] || 'running'}` : `Đang ${STEP_TEXT[a.step] || 'chạy'}`) : tr('Sẵn sàng', 'Ready'), busy ? 'warn' : 'ok'),
        ...(a.camera_sync === 'saved' ? [mk(tr('Camera đã lưu Wi-Fi', 'Camera saved Wi-Fi settings'), 'ok')] : []),
        ...(!s.devices.cam?.online ? [mk(tr('Nếu CAM chưa vào Wi-Fi sau 20 giây, kết nối TrashNet-CAM-XXXX rồi mở http://192.168.4.1 để chọn cùng mạng với AC.', 'If the camera has no Wi-Fi after 20 seconds, join TrashNet-CAM-XXXX and open http://192.168.4.1 to select the actuator’s network.'), 'warn')] : []),
        ...(a.rssi < 0 ? [mk(`Wi-Fi actuator ${a.rssi} dBm`)] : []),
        ...(a.reset_reason ? [mk(tr(`Lần khởi động gần nhất: ${a.reset_reason}`, `Last reset: ${a.reset_reason}`))] : []),
        mk(a.tray_lost ? tr('Cần căn mâm', 'Alignment required') : (english ? `Bin ${a.position}` : `Ngăn ${a.position}`), a.tray_lost ? 'warn' : ''),
        mk((english ? `CB1 bin ${a.lid_bin ?? 3}: ${a.dist_full_cm ?? '--'} cm` : `CB1 ngăn ${a.lid_bin ?? 3}: ${a.dist_full_cm ?? '--'} cm`)),
        mk((english ? `CB2 lid: ${a.dist_lid_cm ?? '--'} cm` : `CB2 nắp: ${a.dist_lid_cm ?? '--'} cm`)),
        ...(a.scale_ok ? [mk((english ? `Bin 2: ${fmtGrams(a.weight_g)}` : `Thùng 2: ${fmtGrams(a.weight_g)}`))] : (a.scale_bin ? [mk(tr('Cân: mất tín hiệu', 'Scale offline'), 'bad')] : [])),
        ...(a.full ? a.full.map((f, i) => mk(`${i + 1}`, f ? 'bad' : 'ok')) : []));
    }
    const warn = a?.tray_lost ? tr('Mất vị trí mâm: nhích mâm về ngăn 1 rồi bấm "Đặt làm Home".', 'Position lost. Jog the tray to bin 1 and select Set home.')
      : (a?.needs_home ? tr('Mâm có thể đã lệch: kiểm tra ngăn 1, nếu lệch thì jog và "Đặt làm Home".', 'Check alignment at bin 1. Jog if needed, then select Set home.') : null);
    alerts.replaceChildren(...(warn ? [h('div', { class: 'alert' }, warn)] : []));
  }

  function manualRow(role, label) {
    const input = h('input', { type: 'text', placeholder: `${label}: http://192.168.x.x`, value: '' });
    const key = h('input', { type: 'password', placeholder: 'key' });
    return h('div', { class: 'row' }, input, key, h('button', {
      onClick: async () => {
        try { await api.post('/devices/manual', { role, url: input.value, key: key.value || null }); toast(tr('Đã lưu', 'Saved')); } catch (e) { toast(e.message); }
      },
    }, tr('Lưu', 'Save')));
  }

  async function saveCalib() {
    try { await api.post('/actuator/calib', calib); toast(tr('Đã lưu', 'Saved')); } catch (e) { toast(e.message); }
  }

  function renderCalib() {
    if (!calib) { calibBox.replaceChildren(h('div', { class: 'muted' }, tr('Không đọc được (actuator offline?)', 'Read failed. Is the actuator online?'))); return; }
    const trim = calib.trim_ms || [0, 0, 0, 0];
    const field = ([key, label, step]) => h('label', { class: 'field' }, label,
      Stepper({ value: calib[key], step, onChange: (v) => { calib[key] = v; } }));
    const groups = GROUPS.map(([title, fields]) => {
      const extra = [];
      if (title === tr('Mâm quay', 'Turntable')) {
        extra.push(h('label', { class: 'field' }, tr('Ngăn 4 quay theo', 'Bin 4 direction'),
          Segmented([{ value: 1, label: tr('Thuận', 'Forward') }, { value: -1, label: tr('Nghịch', 'Reverse') }], calib.bin4_dir ?? 1,
            (v) => { calib.bin4_dir = v; renderCalib(); })));
        extra.push(h('label', { class: 'field' }, tr('Trim ngăn (ms)', 'Bin trim (ms)'),
          h('span', { class: 'trim' },
            trim.map((v, i) => Stepper({ value: v, step: 10, onChange: (n) => { calib.trim_ms[i] = n; } })))));
      }
      if (title.startsWith(tr('Nắp', 'Lid'))) {
        extra.push(h('div', { class: 'btn-line' }, h('button', {
          onClick: async () => { [calib.lid_rest, calib.lid_open] = [calib.lid_open, calib.lid_rest]; await saveCalib(); renderCalib(); },
        }, tr('Đảo chiều nắp', 'Reverse lid direction'))));
      }
      return h('details', { class: 'acc' }, h('summary', {}, title),
        h('div', { class: 'acc-body' }, ...fields.filter(([k]) => k in calib).map(field), ...extra));
    });
    calibBox.replaceChildren(...groups, h('button', { class: 'primary btn-block', onClick: saveCalib }, tr('Lưu hiệu chuẩn', 'Save calibration')));
  }

  async function loadCalib() {
    try { calib = await api.get('/actuator/calib'); } catch { calib = null; }
    renderCalib();
    renderScale();
  }

  /* ---- load cell card: live weight, tare, calibration with a known mass, price per kg ---- */
  const scaleBox = h('div', { class: 'panel scale-panel' });
  let price = 2000, calGrams = 500, scaleKey = '';
  api.get('/settings').then((s) => { price = (s.price_per_kg || {}).ewaste ?? 2000; renderScale(true); }).catch(() => {});

  const scaleCall = (path, body, ok) => async () => {
    try { await api.post(path, body); toast(ok); } catch (e) { toast(e.message); }
  };

  function renderScale(force = false) {
    const a = store.get().connected ? store.get().actuator : null;
    const w = a?.scale_ok ? a.weight_g : null;
    const fullG = calib?.scale_full_g > 0 ? calib.scale_full_g : 4000;
    const key = JSON.stringify([!!a?.online, a?.scale_ok, a?.scale_stable, a?.scale_cal, w, a?.bin_value_vnd, price, fullG]);
    if (!force && key === scaleKey) return;
    scaleKey = key;
    if (!a?.online) { scaleBox.replaceChildren(h('h3', {}, tr('Cân (thùng 2)', 'Scale (bin 2)')), h('div', { class: 'muted' }, tr('Actuator chưa kết nối', 'Actuator offline'))); return; }
    if (a.scale_ok === undefined) { scaleBox.replaceChildren(h('h3', {}, tr('Cân (thùng 2)', 'Scale (bin 2)')), h('div', { class: 'muted' }, tr('Firmware chưa hỗ trợ cân: nạp lại actuator.', 'Update the actuator firmware to enable weighing.'))); return; }
    const pct = w == null ? 0 : Math.max(0, Math.min(100, (w / fullG) * 100));
    const priceInput = Stepper({ value: price, step: 500, min: 0, max: 1000000, onChange: (v) => { price = v; } });
    const calInput = Stepper({ value: calGrams, step: 50, min: 10, max: 5000, onChange: (v) => { calGrams = v; } });
    scaleBox.replaceChildren(
      h('h3', {}, tr('Cân (thùng 2) ', 'Scale (bin 2) '), Tip(tr('Load cell 5 kg + HX711 đặt dưới thùng 2. Rác Pin & Điện tử được cân và quy ra tiền.', 'A 5 kg load cell and HX711 under bin 2 measure e-waste and estimate its value.'))),
      a.scale_ok ? h('div', { class: 'scale-read' },
        h('div', {}, h('b', { class: 'mono' }, fmtGrams(w)), h('span', { class: 'muted' }, a.scale_stable ? tr(' · ổn định', ' · stable') : tr(' · đang dao động', ' · settling'))),
        h('div', { class: 'bin-value' }, tr('Giá trị hiện tại trong thùng · ', 'Current bin value · '),
          h('b', {}, Number.isFinite(a.bin_value_vnd) ? fmtVnd(a.bin_value_vnd) : '—')),
        h('div', { class: 'bar' }, h('i', { style: { width: `${pct}%`, background: 'var(--accent, #2f7d5b)' } })),
        h('div', { class: 'muted small' }, (english ? `Full ≈ ${fmtGrams(fullG)} ≈ ${fmtVnd((fullG / 1000) * price)}` : `Đầy ≈ ${fmtGrams(fullG)} ≈ ${fmtVnd((fullG / 1000) * price)}`)))
        : h('div', { class: 'alert' }, tr('Không đọc được HX711: kiểm tra dây DT (G32), SCK (G33), VCC 3V3, GND.', 'HX711 unavailable. Check DT (G32), SCK (G33), 3V3 and GND.')),
      a.scale_ok && !a.scale_cal ? h('div', { class: 'alert' }, tr('Chưa hiệu chuẩn: số gam chỉ là ước lượng. Trừ bì khi cân trống, rồi đặt vật mẫu đã biết khối lượng và bấm Hiệu chuẩn.', 'Uncalibrated readings are estimates. Tare the empty scale, place a known mass on it and select Calibrate.')) : '',
      h('div', { class: 'btn-line' }, h('button', { onClick: scaleCall('/actuator/scale/tare', {}, tr('Đã trừ bì', 'Tared')) }, tr('Trừ bì (cân trống)', 'Tare empty scale'))),
      h('label', { class: 'field' }, tr('Khối lượng mẫu (g)', 'Reference mass (g)'), calInput,
        Tip(tr('Đặt vật mẫu đã biết khối lượng (ví dụ chai nước 500 g) lên khay thùng 2 rồi bấm Hiệu chuẩn.', 'Place a known mass such as a 500 g bottle on the bin 2 platform, then select Calibrate.'))),
      h('div', { class: 'btn-line' }, h('button', { onClick: () => scaleCall('/actuator/scale/cal', { grams: calGrams }, tr('Đã hiệu chuẩn', 'Calibrated'))() }, tr('Hiệu chuẩn', 'Calibrate'))),
      h('label', { class: 'field' }, tr('Giá Pin & Điện tử (đ/kg)', 'E-waste price (VND/kg)'), priceInput,
        Tip(tr('Số tiền quy đổi = khối lượng × giá. Loại rác khác để 0 đ.', 'Value equals weight times price. Other categories have zero value.'))),
      h('div', { class: 'btn-line' }, h('button', { onClick: async () => {
        try { await api.patch('/settings', { values: { price_per_kg: { ewaste: price } } }); toast(tr('Đã lưu giá', 'Price saved')); } catch (e) { toast(e.message); }
      } }, tr('Lưu giá', 'Save price'))));
  }

  /* ---- config backup: the server mirrors the board's calibration into var/device_config.json ---- */
  const backupBox = h('div', { class: 'panel' });
  async function renderBackup() {
    let b = null;
    try { b = await api.get('/actuator/backup'); } catch { /* server too old */ }
    if (!b) { backupBox.replaceChildren(); return; }
    const when = b.updated ? new Date(b.updated * 1000).toLocaleString(locale) : tr('chưa có', 'none yet');
    backupBox.replaceChildren(
      h('h3', {}, tr('Sao lưu cấu hình ', 'Configuration backup '), Tip(tr('Mỗi lần bạn lưu hiệu chuẩn (web hoặc terminal) hay trừ bì/hiệu chuẩn cân, server chép vào file này. Sau khi xóa flash (clean_flash), mạch trống sẽ tự nhận lại từ file khi mở web.', 'The server saves calibration and tare changes here. After a flash erase, opening this page restores the backup to a blank board.'))),
      h('div', { class: 'muted small', style: { overflowWrap: 'anywhere' } }, `File: ${b.path}`, h('br', {}), (english ? `Updated: ${when}` : `Cập nhật: ${when}`)),
      h('div', { class: 'btn-line' }, h('button', { disabled: !b.has_calib, onClick: async () => {
        try { await api.post('/actuator/backup/restore'); toast(tr('Đã nạp cấu hình vào mạch', 'Configuration restored')); loadCalib(); } catch (e) { toast(e.message); }
      } }, tr('Khôi phục vào mạch', 'Restore to board'))));
  }

  const rescan = h('button', { class: 'primary' }, tr('Kết nối lại', 'Reconnect'));
  rescan.addEventListener('click', async () => {
    rescan.disabled = true; rescan.textContent = tr('Đang tìm…', 'Searching…');
    try {
      const r = await api.post('/devices/rescan');
      store.set({ devices: Object.fromEntries(r.devices.map((x) => [x.role, x])) });
      toast(r.devices.every((x) => x.online) ? tr('Đã kết nối lại', 'Reconnected') : tr('Chưa thấy thiết bị', 'No devices found'));
    } catch (err) { toast(err.message); } finally { rescan.disabled = false; rescan.textContent = tr('Kết nối lại', 'Reconnect'); }
  });

  const bins = [1, 2, 3, 4].map((n) => h('button', { onClick: act({ action: 'rotate', bin: n }) }, (english ? `Bin ${n}` : `Ngăn ${n}`)));
  const jog = [[-1, 30], [-1, 10], [1, 10], [1, 30]].map(([dir, ms]) =>
    h('button', { onClick: act({ action: 'jog', dir, ms }) }, `${dir > 0 ? '+' : '−'}${ms}`));
  const group = (title, ...buttons) => h('section', { 'aria-label': title },
    h('h3', {}, title), h('div', { class: 'btn-line' }, ...buttons));

  root.replaceChildren(
    h('h2', {}, tr('Thiết bị', 'Devices')),
    h('div', { class: 'panel' }, devices, status, h('div', { class: 'btn-line', style: { marginTop: 'var(--s2)' } }, rescan),
      h('details', { class: 'acc flat' }, h('summary', {}, tr('Nhập địa chỉ tay', 'Enter address manually')), h('div', { class: 'acc-body' }, manualRow('cam', 'CAM'), manualRow('actuator', 'Actuator')))),
    alerts,
    h('h2', {}, tr('Thử nhanh', 'Quick tests')),
    h('div', { class: 'panel quick-tests' },
      group(tr('Quay mâm tới', 'Rotate to'), ...bins),
      group(tr('Nắp và hất', 'Lid and tray'),
        h('button', { onClick: act({ action: 'lid_open' }) }, tr('Mở nắp', 'Open lid')),
        h('button', { onClick: act({ action: 'lid_close' }) }, tr('Đóng nắp', 'Close lid')),
        h('button', { onClick: act({ action: 'dump' }) }, tr('Hất rác', 'Tip tray'))),
      group(tr('Căn chỉnh mâm (ms)', 'Align tray (ms)'), ...jog,
        h('button', { class: 'set-home', onClick: act({ action: 'home_set' }, tr('Đã đặt Home', 'Home set')) }, tr('Đặt làm Home', 'Set home')))),
    scaleBox,
    h('h2', {}, tr('Hiệu chuẩn', 'Calibrate')), calibBox, backupBox);

  renderDevices();
  renderScale(true);
  loadCalib();
  renderBackup();
  const bk = setInterval(renderBackup, 10000);
  const off = store.on(() => { renderDevices(); renderScale(); });
  return () => { off(); clearInterval(bk); };
}
