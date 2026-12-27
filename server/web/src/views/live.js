import { english, locale, tr } from '../i18n.js';
import { api } from '../api/client.js';
import { h, toast } from '../components/dom.js';
import { BinDot, ResultCard, STEP_TEXT, StatusDot, Switch, fmtVnd } from '../components/widgets.js';
import { store } from '../state/store.js';

function sensorReadings(a, connected) {
  const offline = !connected || a?.online === false;
  const live = connected && a?.online;
  const bin = a?.lid_bin ?? 3;
  const full = a?.full?.[bin - 1];
  const reading = (label, value, unit, kind, status) => {
    const valid = live && Number.isFinite(value);
    return h('div', {},
      h('span', { class: 'small muted' }, label),
      h('strong', { class: 'mono' }, valid ? Math.max(0, value).toLocaleString(locale, { maximumFractionDigits: 1 }) + ' ' + unit : '—'),
      h('span', { class: 'small' }, offline ? StatusDot('bad', connected ? tr('Actuator chưa phản hồi', 'Actuator unresponsive') : tr('Mất kết nối server', 'Server disconnected'))
        : !a ? StatusDot('', tr('Đang chờ', 'Waiting')) : StatusDot(kind, status)));
  };
  const distance = (label, cm, flag, yes, no, active) =>
    reading(label, cm, 'cm', flag ? active : cm == null || flag == null ? 'warn' : 'ok',
      flag ? yes : cm == null ? tr('Không có hồi âm', 'No response') : flag == null ? tr('Chưa rõ', 'Unknown') : no);
  const weight = a?.scale_ok ? a.weight_g : null;
  return [
    a?.lid_open ? reading((english ? `CB1 · Bin ${bin}` : `CB1 · Ngăn ${bin}`), null, 'cm', 'warn', tr('Nắp mở · tạm ngừng đo', 'Lid open · paused'))
      : distance((english ? `CB1 · Bin ${bin}` : `CB1 · Ngăn ${bin}`), a?.dist_full_cm, full, tr('Đầy', 'Full'), tr('Chưa đầy', 'Space available'), 'bad'),
    distance(tr('CB2 · Nắp', 'CB2 · Lid'), a?.dist_lid_cm, a?.lid_detected, tr('Có tay', 'Hand detected'), tr('Không có tay', 'No hand'), 'ok'),
    reading(a?.scale_bin ? (english ? `Scale · Bin ${a.scale_bin}` : `Cân · Ngăn ${a.scale_bin}`) : tr('Cân', 'Scale'), weight, 'g',
      weight == null ? 'bad' : a.scale_cal && a.scale_stable ? 'ok' : 'warn',
      weight == null ? tr('Mất tín hiệu', 'Signal lost') : !a.scale_cal ? tr('Chưa hiệu chuẩn', 'Uncalibrated') : a.scale_stable ? tr('Ổn định', 'Stable') : tr('Dao động', 'Settling')),
    h('div', { class: 'bin-value' },
      h('span', { class: 'small' }, tr('Giá trị hiện tại trong thùng', 'Current bin value')),
      h('strong', { class: 'mono' }, live && Number.isFinite(weight) && Number.isFinite(a.bin_value_vnd)
        ? fmtVnd(a.bin_value_vnd) : '—')),
  ];
}

export function mount(root) {
  const sensors = h('section', { class: 'panel sensors', 'aria-label': tr('Cảm biến và cân', 'Sensors and scale') });
  const img = h('img', { alt: 'camera' });
  const overlay = h('div', { 'aria-hidden': 'true' });
  const stage = h('div', { class: 'stage' }, img, overlay);
  const resultBox = h('div', { class: 'live-result', 'aria-live': 'polite', 'aria-atomic': 'true' });
  const stateLine = h('div', { class: 'muted small', role: 'status', 'aria-live': 'polite' });
  const alerts = h('div', { role: 'alert', 'aria-live': 'assertive' });
  const modelBox = h('div', {});
  const switches = h('div', {});
  const capture = h('button', { class: 'primary btn-block' }, tr('Chụp & phân loại', 'Capture & sort'));
  const ref = h('button', {}, tr('Chụp khay trống', 'Capture empty tray'));
  let overlayTimer;
  let flashOn = false;
  let flashPending = false;
  let tab = 'auto';
  let legacyLidOpen = false;   // fallback for older boards
  let running = 0, runStart = 0;   // bin whose scenario was started from the remote, and when
  const tabsBox = h('div', { class: 'tabs' });
  const autoPane = h('div', { class: 'live-auto' });
  const remotePane = h('div', { class: 'live-remote' });

  const run = (fn) => async () => { try { await fn(); } catch (e) { toast(e.message); } };
  const guard = (btn, fn) => btn.addEventListener('click', async () => {
    btn.dataset.pending = '1';
    btn.disabled = true;
    try { await fn(); } catch (e) { toast(e.message); } finally { delete btn.dataset.pending; render(); }
  });

  guard(capture, async () => {
    const r = await api.post('/sort/capture', {});
    if (r.reason === 'tray_obstructed') toast(tr('Không xác nhận được vật trên khay. Đã hủy lệnh quay.', 'Item not confirmed. Rotation cancelled.'));
    if (r.error === 'no_reference') toast(tr('Hãy bấm "Chụp khay trống" khi khay chưa có rác.', 'Select Capture empty tray with nothing on the tray.'));
    else if (r.error === 'model_loading') toast(tr('Mô hình AI đang nạp, chờ vài giây.', 'AI model loading. Please wait.'));
    else if (r.error) toast(r.error === 'bin_full' ? tr('Ngăn đầy: hãy đổ rác trước', 'Bin full. Empty it first.') : r.error);
    store.set({ result: r });
  });
  guard(ref, async () => {
    let r = await api.post('/camera/empty');
    if (r.error === 'tray_not_empty') {
      const items = [...new Set(r.detections.map((d) => d.item))].join(', ');
      const confirmed = window.confirm(
        (english ? `Detected ${items}. Check the tray. If it is empty, select OK to retake and save the reference.` : `Mô hình phát hiện ${items}. Hãy kiểm tra khay. Nếu khay đang trống, bấm OK để chụp lại và lưu mẫu nền.`),
      );
      if (!confirmed) return;
      r = await api.post('/camera/empty', { confirmed_empty: true });
    }
    if (r.ok) toast(tr('Đã lưu ảnh khay trống (dùng làm mẫu nền để huấn luyện)', 'Empty tray saved as a background sample.'));
    else toast(r.error);
  });

  async function reconnect(btn) {
    btn.disabled = true; btn.textContent = tr('Đang tìm…', 'Searching…');
    try {
      const r = await api.post('/devices/rescan');
      store.set({ devices: Object.fromEntries(r.devices.map((x) => [x.role, x])) });
      toast(r.devices.every((x) => x.online) ? tr('Đã kết nối lại', 'Reconnected') : tr('Chưa thấy thiết bị: kiểm tra nguồn và Wi-Fi', 'No devices found. Check power and Wi-Fi.'));
    } catch (e) { toast(e.message); } finally { btn.disabled = false; btn.textContent = tr('Kết nối lại', 'Reconnect'); }
  }

  function drawBoxes(r) {
    clearTimeout(overlayTimer);
    overlay.replaceChildren();
    const detections = r?.detections || (r?.box ? [r] : []);
    if (!detections.length || !r.frame) return;
    const [w, hgt] = r.frame;
    const imgRatio = w / hgt, boxRatio = stage.clientWidth / stage.clientHeight;
    const scale = imgRatio > boxRatio ? stage.clientWidth / w : stage.clientHeight / hgt;
    const offX = (stage.clientWidth - w * scale) / 2, offY = (stage.clientHeight - hgt * scale) / 2;
    overlay.replaceChildren(...detections.map((d) => {
      const [x1, y1, x2, y2] = d.box;
      return h('div', { class: 'bbox', style: {
        left: `${offX + x1 * scale}px`, top: `${offY + y1 * scale}px`,
        width: `${(x2 - x1) * scale}px`, height: `${(y2 - y1) * scale}px`, borderColor: store.bin(d.label).color,
      } }, r.detections ? h('span', { class: 'bbox-label' }, d.item) : null);
    }));
    overlayTimer = setTimeout(() => overlay.replaceChildren(), 4000);
  }

  // Re-render a part only when the state it shows changed (SSE ticks every second; rebuilding everything made
  // buttons flicker and lose hover/focus).
  const last = {};
  const changed = (part, key) => { const k = JSON.stringify(key); if (last[part] === k) return false; last[part] = k; return true; };

  function render() {
    const s = store.get();
    const moving = ['pending', 'sent'].includes(s.result?.dispatch?.state);
    if (changed('result', [s.result, moving ? s.sort.step : null, s.labels.length])) {
      resultBox.replaceChildren(ResultCard(s.result, s.sort));
      if (changed('boxes', s.result?.ts)) drawBoxes(s.result);
    }
    const step = STEP_TEXT[s.sort.step] || s.sort.step;
    const STATE_TEXT = { capture: tr('chụp ảnh', 'capturing'), detect: tr('nhận diện', 'classifying'), classify: tr('nhận diện', 'classifying'), presence: tr('tìm vật', 'locating item'), verify: tr('kiểm tra lại khay', 'rechecking tray'), dispatch: tr('gửi lệnh', 'sending command'), wait: step || tr('chờ mâm', 'waiting for tray'), cooldown: tr('chờ lượt tiếp theo', 'waiting for next cycle') };
    if (changed('state', [s.connected, s.sort.state, step, s.sort.reason, s.sort.tray_misaligned])) {
      if (!s.connected) {
        stateLine.replaceChildren(StatusDot('bad', tr('Mất cập nhật trực tiếp. Đang kết nối lại…', 'Live updates lost. Reconnecting…')));
      } else if (s.sort.tray_misaligned && s.sort.state === 'idle') {
        stateLine.replaceChildren(StatusDot('warn', tr('Kiểm tra vị trí khay', 'Check tray alignment')));
      } else if (s.sort.reason === 'tray_obstructed') {
        stateLine.replaceChildren(StatusDot('warn', tr('Không xác nhận được vật trên khay. Đã hủy lệnh quay.', 'Item not confirmed. Rotation cancelled.')));
      } else {
        stateLine.replaceChildren(StatusDot(s.sort.state === 'idle' ? 'ok' : 'warn',
          s.sort.state === 'idle' ? tr('Sẵn sàng', 'Ready') : (english ? `${STATE_TEXT[s.sort.state] || s.sort.state}…` : `Đang ${STATE_TEXT[s.sort.state] || s.sort.state}…`)));
      }
    }

    const m = s.model;
    const mState = m?.state || 'ready';
    if (changed('model', [mState, m?.error])) modelBox.replaceChildren(...(mState === 'loading'
      ? [h('div', { class: 'alert' }, h('i', { class: 'spin' }), tr(' Đang nạp mô hình AI… các chức năng khác vẫn dùng được.', ' Loading AI model… Other controls are available.'))]
      : mState === 'error' ? [h('div', { class: 'alert' }, StatusDot('bad', (english ? `Model load failed: ${m.error || 'unknown error'}` : `Không nạp được mô hình: ${m.error || 'không rõ lỗi'}`)))] : []));
    capture.disabled = !!capture.dataset.pending || !s.connected || s.sort.state !== 'idle' || mState !== 'ready';
    ref.disabled = !!ref.dataset.pending || !s.connected;

    const down = ['cam', 'actuator'].filter((r) => !s.devices[r]?.online).map((r) => (r === 'cam' ? 'ESP32-CAM' : 'Actuator'));
    const a = s.actuator;
    const lidOpen = a?.lid_open ?? legacyLidOpen;
    if (changed('sensors', [s.connected, a?.online, a?.lid_bin, a?.full, a?.dist_full_cm, a?.dist_lid_cm,
      a?.lid_open, a?.lid_detected, a?.scale_bin, a?.scale_ok, a?.weight_g, a?.bin_value_vnd, a?.scale_cal, a?.scale_stable])) {
      sensors.replaceChildren(...sensorReadings(a, s.connected));
    }
    const full = (a?.full || []).map((f, i) => (f ? i + 1 : 0)).filter(Boolean);
    const brownout = s.devices.cam?.info?.brownout_boot;
    if (!changed('alerts', [down, full, !!a?.tray_lost, !!a?.needs_home, s.sort.tray_misaligned, brownout])) { /* unchanged */ } else {
    const items = [];
    if (s.sort.tray_misaligned) items.push(h('div', { class: 'alert' }, StatusDot('bad',
      tr('Auto đã tạm dừng vì khay có dấu hiệu lệch. Kiểm tra vị trí ngăn 1 và đặt lại Home trong Thiết bị trước khi bật Auto.',
        'Auto paused because the tray appears misaligned. Check bin 1 and set Home in Devices before restarting Auto.'))));
    else if (a?.needs_home && !a.tray_lost) items.push(h('div', { class: 'alert' }, StatusDot('warn',
      tr('Đến lượt kiểm tra vị trí ngăn 1. Nếu lệch, chỉnh lại Home trong Thiết bị.',
        'Check alignment at bin 1. If needed, reset Home in Devices.'))));
    if (brownout) items.push(h('div', { class: 'alert' }, StatusDot('warn',
      tr('ESP32-CAM vừa khởi động lại do sụt áp. Kiểm tra nguồn camera.', 'ESP32-CAM restarted after a brownout. Check camera power.'))));
    if (down.length) {
      const b = h('button', { class: 'primary' }, tr('Kết nối lại', 'Reconnect'));
      b.addEventListener('click', () => reconnect(b));
      items.push(h('div', { class: 'alert' }, h('span', { class: 'grow' }, StatusDot('bad', (english ? `${down.join(', ')} offline` : `${down.join(', ')} chưa kết nối`))), b));
    }
    if (full.length) {
      const nameOf = (n) => `${n} - ${store.get().labels.find((b) => b.bin === n)?.displayName || ''}`.trim();
      items.push(h('div', { class: 'alert' }, h('span', { class: 'grow' }, StatusDot('bad',
        (english ? `Full bins — ${full.map(nameOf).join(', ')}. Items for these bins stay on the tray until emptied. Other bins remain available.` : `Ngăn đầy: ${full.map(nameOf).join('; ')}. Rác thuộc ngăn này được giữ lại trên khay cho đến khi bạn đổ rác; các ngăn khác vẫn chạy bình thường.`)))));
    }
    if (a?.tray_lost) items.push(h('div', { class: 'alert' }, h('span', { class: 'grow' }, StatusDot('warn', tr('Mất vị trí mâm: chỉnh về ngăn 1 rồi bấm "Đặt làm Home" ở tab Thiết bị.', 'Position lost. Align with bin 1 and select Set home under Devices.')))));
    alerts.replaceChildren(...items);
    }

    if (changed('switches', [s.sort.auto, flashOn, flashPending, s.connected])) {
      switches.replaceChildren(
      Switch(tr('Tự động phân loại', 'Automatic sorting'), s.sort.auto, run(async () => { await api.post('/sort/auto', { enabled: !store.get().sort.auto }); })),
      Switch(tr('Đèn flash', 'Flash'), flashOn, run(async () => {
        flashPending = true;
        render();
        try {
          const reply = await api.post('/camera/flash', { on: !flashOn });
          flashOn = reply.flash;
        } finally {
          flashPending = false;
          render();
        }
      })));
      const [auto, flash] = switches.querySelectorAll('button');
      auto.disabled = !s.connected && !s.sort.auto;
      flash.disabled = !s.connected || flashPending;
    }

    if (changed('tabs', tab)) tabsBox.replaceChildren(...[['auto', tr('Tự động', 'Automatic')], ['remote', tr('Điều khiển', 'Controls')]].map(([k, label]) =>
      h('button', { class: tab === k ? 'on' : '', onClick: () => { tab = k; render(); } }, label)));
    autoPane.style.display = tab === 'auto' ? '' : 'none';
    remotePane.style.display = tab === 'remote' ? '' : 'none';
    if (running && a?.state === 'idle' && Date.now() - runStart > 1500) running = 0;
    const busy = !s.connected || s.sort.state !== 'idle' || (a && a.state && a.state !== 'idle');
    if (changed('remote', [running, busy, lidOpen, a?.state, a?.step, s.labels.length])) remotePane.replaceChildren(
      h('div', { class: 'remote' }, s.labels.slice().sort((x, y) => x.bin - y.bin).map((b) =>
        BinDot(b, { active: running === b.bin, onClick: async () => {
          if (lidOpen) { toast(tr('Đóng nắp trước khi quay mâm', 'Close the lid before rotating')); return; }
          if (running || busy) { toast(tr('Đang chạy, chờ xong rồi bấm tiếp', 'Wait for the current action to finish')); return; }
          running = b.bin; runStart = Date.now(); render();
          try { await api.post('/actuator/control', { action: 'bin', bin: b.bin }); } catch (e) { running = 0; toast(e.message); render(); }
        } }))),
      h('div', { class: 'remote-acts' },
        h('button', { class: 'act-btn', disabled: !!(running || busy), onClick: run(async () => {
          await api.post('/actuator/control', { action: lidOpen ? 'lid_close' : 'lid_open' });
          legacyLidOpen = !lidOpen; render();
        }) }, lidOpen ? tr('Đóng nắp', 'Close lid') : tr('Mở nắp', 'Open lid')),
        h('button', { class: 'act-btn', disabled: !!(running || busy || lidOpen), onClick: run(async () => { await api.post('/actuator/control', { action: 'dump' }); }) }, tr('Hất rác', 'Tip tray'))),
      h('div', { class: 'remote-foot muted small' }, a?.state && a.state !== 'idle'
        ? (english ? `${a.step && a.step !== 'idle' ? (STEP_TEXT[a.step] || a.step) : 'running'}…` : `Đang ${a.step && a.step !== 'idle' ? (STEP_TEXT[a.step] || a.step) : 'chạy'}…`)
        : lidOpen ? tr('Đóng nắp để tiếp tục phân loại', 'Close the lid to resume sorting') : tr('Chạm vào loại rác để chạy cả kịch bản', 'Select a category to run a full cycle')));
  }

  autoPane.append(resultBox, stateLine, capture,
    h('div', { class: 'panel', style: { marginTop: 'var(--s3)' } }, switches, h('div', { class: 'btn-line' }, ref)));
  // Stream: fps badge + watchdog. The <img> stays silent when MJPEG stalls, so ask the server how fresh the
  // last frame is and reconnect after 3 s without frames.
  const fps = h('span', { class: 'fps' }, '');
  stage.append(fps);
  const connect = () => { img.src = `/api/v1/camera/stream?t=${Date.now()}`; };
  let stale = 0;
  const watch = setInterval(async () => {
    if (document.hidden) return;
    try {
      const st = await api.get('/camera/stats');
      const dead = st.clients === 0 || st.age_ms == null || st.age_ms > 3000;
      fps.textContent = dead ? tr('mất hình', 'video lost') : `${Math.round(st.fps)} fps`;
      fps.className = `fps ${dead ? 'bad' : st.fps < 6 ? 'warn' : ''}`;
      stale = dead ? stale + 1 : 0;
      if (stale >= 2 && store.get().devices.cam?.online) { stale = 0; connect(); }
    } catch { fps.textContent = ''; }
  }, 1500);
  const onVis = () => { if (!document.hidden) connect(); else img.src = ''; };   // no bandwidth for a hidden tab
  document.addEventListener('visibilitychange', onVis);
  connect();
  const off = store.on(render);
  render();

  root.classList.add('wide');
  root.replaceChildren(h('div', { class: 'grid live' },
    h('div', { class: 'live-camera' }, h('h2', {}, 'Camera'), stage),
    h('div', { class: 'live-sidebar' },
      modelBox,
      alerts,
      tabsBox,
      autoPane, remotePane,
      sensors)));

  return () => { root.classList.remove('wide'); off(); img.src = ''; clearTimeout(overlayTimer); clearInterval(watch); document.removeEventListener('visibilitychange', onVis); };
}
