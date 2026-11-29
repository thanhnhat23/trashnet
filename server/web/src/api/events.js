import { toast } from '../components/dom.js';
import { store } from '../state/store.js';

/** Subscribe to server-sent events and mirror them into the store. */
export function connectEvents() {
  const es = new EventSource('/api/v1/events');
  const parse = (e) => JSON.parse(e.data);

  es.addEventListener('hello', (e) => {
    const d = parse(e);
    store.set({
      connected: true,
      devices: Object.fromEntries(d.devices.map((x) => [x.role, x])),
      sort: { state: d.state, auto: d.auto },
      model: d.model || null,
    });
  });
  es.addEventListener('device', (e) => {
    const d = parse(e);
    store.set({ devices: { ...store.get().devices, [d.role]: d } });
  });
  es.addEventListener('sort', (e) => store.set({ sort: parse(e) }));
  es.addEventListener('restore', () => toast('Mạch trống: đã nạp lại cấu hình đã sao lưu'));
  es.addEventListener('model', (e) => store.set({ model: parse(e) }));
  es.addEventListener('result', (e) => store.set({ result: parse(e) }));
  es.addEventListener('bin_full', (e) => {
    const d = parse(e);
    const name = store.get().labels.find((b) => b.bin === d.bin)?.name_vi || `ngăn ${d.bin}`;
    const why = d.weight_g != null ? ` (${Math.round(d.weight_g)} g)` : d.dist_cm != null ? ` (${d.dist_cm} cm)` : '';
    toast(d.full ? `Ngăn ${d.bin} - ${name} đầy${why}: hãy đổ rác` : `Ngăn ${d.bin} - ${name} đã trống, tiếp tục phân loại`);
  });
  es.addEventListener('actuator', (e) => store.set({ actuator: parse(e) }));
  es.onerror = () => store.set({ connected: false });
  es.onopen = () => store.set({ connected: true });
  return () => es.close();
}
