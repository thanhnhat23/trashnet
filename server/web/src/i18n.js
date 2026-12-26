// Read once per page load so module-level labels and live updates agree.
export const english = (() => {
  try { return localStorage.getItem('tn_lang') === 'en'; }
  catch { return false; }
})();
export const tr = (vi, en) => english ? en : vi;
export const locale = tr('vi-VN', 'en-US');
