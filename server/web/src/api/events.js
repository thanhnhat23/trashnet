import { english, tr } from '../i18n.js';
import { toast } from '../components/dom.js';
import { store } from '../state/store.js';

/** Subscribe to server-sent events and mirror them into the store. */
export function connectEvents() {
  let last = Date.now();
  const touch = () => { last = Date.now(); };
  let es = subscribe(touch);
  // A silent socket can stay open even after the Wi-Fi link has gone.
  const watchdog = setInterval(() => {
    if (Date.now() - last < 16000) return;
    es.close();
    store.set({ connected: false });
    touch();
    es = subscribe(touch);
  }, 2000);
  return () => {
    clearInterval(watchdog);
    es.close();
  };
}

function subscribe(touch) {
  const es = new EventSource('/api/v1/events');
  const parse = (e) => {
    touch();
    return JSON.parse(e.data);
  };
  es.addEventListener('pulse', touch);

  es.addEventListener('hello', (e) => {
    const d = parse(e);
    store.set({
      connected: true,
      prices: d.prices,
      devices: Object.fromEntries(d.devices.map((x) => [x.role, x])),
      sort: { state: d.state, auto: d.auto, tray_misaligned: d.tray_misaligned,
        step: d.state === 'wait' && d.result?.job_id && d.result.job_id === d.actuator?.job_id
          ? d.actuator.step : null },
      result: d.result ?? null,
      actuator: d.actuator ?? null,
      model: d.model || null,
    });
  });
  es.addEventListener('device', (e) => {
    const d = parse(e);
    store.set({ devices: { ...store.get().devices, [d.role]: d } });
  });
  es.addEventListener('sort', (e) => store.set({ sort: parse(e) }));
  es.addEventListener('prices', (e) => store.set({ prices: parse(e) }));
  es.addEventListener('restore', () => toast(tr('Mạch trống: đã nạp lại cấu hình đã sao lưu', 'Restored the saved configuration to the blank board')));
  es.addEventListener('model', (e) => store.set({ model: parse(e) }));
  es.addEventListener('result', (e) => store.set({ result: parse(e) }));
  es.addEventListener('bin_full', (e) => {
    const d = parse(e);
    const name = store.get().labels.find((b) => b.bin === d.bin)?.displayName || (english ? `bin ${d.bin}` : `ngăn ${d.bin}`);
    const why = d.weight_g != null ? ` (${Math.round(Math.max(0, d.weight_g))} g)` : d.dist_cm != null ? ` (${Math.max(0, d.dist_cm)} cm)` : '';
    toast(d.full ? (english ? `Bin ${d.bin} - ${name} full${why}. Please empty it.` : `Ngăn ${d.bin} - ${name} đầy${why}: hãy đổ rác`) : (english ? `Bin ${d.bin} - ${name} emptied. Resuming sorting.` : `Ngăn ${d.bin} - ${name} đã trống, tiếp tục phân loại`));
  });
  es.addEventListener('actuator', (e) => store.set({ actuator: parse(e) }));
  es.onerror = () => store.set({ connected: false });
  // Wait for hello to restore a complete snapshot before enabling controls.
  return es;
}
