import { english, tr } from '../i18n.js';

const BASE = '/api/v1';

function errorMessage(detail) {
  if (detail === 'invalid_price_per_kg') return tr('Đơn giá phải từ 0 đến 1.000.000 đ/kg.', 'Enter a rate from 0 to 1,000,000 VND/kg.');
  if (detail === 'needs_home') return tr('Căn mâm về ngăn 1 rồi đặt Home.', 'Align with bin 1 and set home.');
  if (detail === 'invalid api key') return tr('Khóa API không hợp lệ.', 'Invalid API key.');
  if (!english || typeof detail !== 'string') return detail;
  const full = detail.match(/^Ngăn (\d+) đã đầy/);
  if (full) return `Empty bin ${full[1]} before sorting.`;
  const messages = new Map([
    ['Actuator đang bận, thử lại sau', 'Actuator busy. Try again shortly.'],
    ['Actuator đang chạy, đợi xong rồi thử lại', 'Wait for the actuator to finish and retry.'],
    ['Số cân chưa ổn định, đợi 1–2 giây rồi thử lại', 'Scale unstable. Wait 1–2 seconds and retry.'],
    ['Không đọc được tín hiệu cân: kiểm tra dây HX711 và khối lượng mẫu (10–5000 g)', 'Check the HX711 wiring and reference mass (10–5000 g).'],
    ['Danh sách lớp nhận diện không hợp lệ.', 'Invalid detection classes.'],
    ['Ngưỡng phân loại phải từ 0% đến 100%.', 'Thresholds must be between 0% and 100%.'],
  ]);
  return messages.get(detail) || detail;
}

export function apiKey() {
  try { return localStorage.getItem('tn_key') || ''; } catch { return ''; }
}

export function setApiKey(value) {
  try { localStorage.setItem('tn_key', value); } catch { /* storage unavailable */ }
}

async function call(method, path, body) {
  const headers = {};
  if (body !== undefined) headers['content-type'] = 'application/json';
  if (apiKey()) headers['x-api-key'] = apiKey();
  const res = await fetch(BASE + path, {
    method, headers, body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(errorMessage(data.detail || res.statusText)), { status: res.status });
  return data;
}

export const api = {
  get: (p) => call('GET', p),
  post: (p, b = {}) => call('POST', p, b),
  patch: (p, b = {}) => call('PATCH', p, b),
  del: (p) => call('DELETE', p),
};
