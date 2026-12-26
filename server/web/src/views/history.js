import { english, locale, tr } from '../i18n.js';
import { api } from '../api/client.js';
import { h, svgIcon, toast } from '../components/dom.js';
import { fmtGrams, fmtVnd } from '../components/widgets.js';
import { store } from '../state/store.js';

const IC_DOWNLOAD = ['M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4', 'M7 10l5 5 5-5', 'M12 15V3'];
const IC_TRASH = ['M3 6h18', 'M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6', 'M10 11v6', 'M14 11v6'];
const IC_SEARCH = ['M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16z', 'M21 21l-4.35-4.35'];
const IC_GRID = ['M3 3h7v7H3z', 'M14 3h7v7h-7z', 'M14 14h7v7h-7z', 'M3 14h7v7H3z'];
const IC_LIST = ['M8 6h13', 'M8 12h13', 'M8 18h13', 'M3 6h.01', 'M3 12h.01', 'M3 18h.01'];
const IC_CLOCK = ['M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z', 'M12 6v6l4 2'];
const IC_IMAGE = ['M3 5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z', 'M8.5 10a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3z', 'M21 15l-5-5L5 21'];
const IC_CLOSE = ['M18 6L6 18', 'M6 6l12 12'];

function confidenceText(rec) {
  if (rec.uncertain && !rec.item && rec.confidence === 0) return tr('Chưa nhận diện', 'Unidentified');
  return `${Math.round((rec.confidence || 0) * 100)}%`;
}

function fmtTime(ts) {
  const d = new Date(ts * 1000);
  const pad = (n) => String(n).padStart(2, '0');
  return `${pad(d.getHours())}:${pad(d.getMinutes())} · ${pad(d.getDate())}/${pad(d.getMonth() + 1)}`;
}

export function mount(root) {
  let alive = true;
  let selectedLabel = '';
  let viewMode = 'grid'; // 'grid' | 'table'
  let searchText = '';
  let allItems = [];

  const countBadge = h('span', { class: 'hist-count' }, tr('0 bản ghi', '0 records'));
  const filterWrap = h('div', { class: 'hist-filters' });
  const contentWrap = h('div', {});

  const searchInput = h('input', { type: 'search', placeholder: tr('Tìm lớp, vật thể…', 'Search classes or items…'), 'aria-label': tr('Tìm theo lớp hoặc vật thể', 'Search by class or item') });
  const gridBtn = h('button', { type: 'button', class: 'on', 'aria-pressed': 'true', 'aria-label': tr('Xem dạng lưới', 'Grid view'), title: tr('Xem dạng lưới', 'Grid view') }, svgIcon(IC_GRID));
  const tableBtn = h('button', { type: 'button', 'aria-pressed': 'false', 'aria-label': tr('Xem dạng bảng', 'Table view'), title: tr('Xem dạng bảng', 'Table view') }, svgIcon(IC_LIST));

  const csvBtn = h('a', { class: 'btn', href: '/api/v1/history/export.csv', download: 'trashnet-history.csv' },
    svgIcon(IC_DOWNLOAD), h('span', {}, tr('Tải CSV', 'Download CSV')));
  const clearBtn = h('button', { type: 'button', class: 'btn-danger' },
    svgIcon(IC_TRASH), h('span', {}, tr('Xóa tất cả', 'Delete all')));

  function openLightbox(rec) {
    if (!rec.thumb) return;
    const prevFocus = document.activeElement;
    const b = store.bin(rec.label);
    const close = () => {
      modal.remove();
      window.removeEventListener('keydown', onKey);
      if (prevFocus && typeof prevFocus.focus === 'function') prevFocus.focus();
    };
    const onKey = (e) => { if (e.key === 'Escape') close(); };
    const closeBtn = h('button', { type: 'button', onClick: close }, svgIcon(IC_CLOSE), tr('Đóng', 'Close'));
    const modal = h('div', {
      class: 'hist-modal', role: 'dialog', 'aria-modal': 'true',
      'aria-label': (english ? `View photo of ${b.displayName || rec.label}` : `Xem ảnh ${b.displayName || rec.label}`),
      onClick: (e) => { if (e.target === modal) close(); },
    },
      h('div', { class: 'hist-modal-card' },
        h('img', { src: rec.thumb, alt: (english ? `Sorted item ${b.displayName || rec.label}` : `Ảnh phân loại ${b.displayName || rec.label}`) }),
        h('div', { class: 'hist-modal-foot' },
          h('div', {},
            h('strong', { style: { color: b.color } }, (english ? `${b.displayName || rec.label} · Bin ${rec.bin || b.bin || '?'}` : `${b.displayName || rec.label} · Ngăn ${rec.bin || b.bin || '?'}`)),
            h('span', { class: 'mono muted', style: { marginLeft: '10px', fontSize: '12.5px' } },
              `${confidenceText(rec)} · ${new Date(rec.ts * 1000).toLocaleString(locale)}`),
            rec.item ? h('div', { class: 'muted small0' }, `YOLO: ${rec.item} (${Math.round((rec.item_conf || 0) * 100)}%)`) : null),
          closeBtn)));
    window.addEventListener('keydown', onKey);
    document.body.append(modal);
    closeBtn.focus();
  }

  async function deleteOne(id) {
    try {
      await api.del(`/history/${id}`);
      allItems = allItems.filter((x) => x.id !== id);
      renderFilters();
      renderList();
    } catch (e) {
      toast(e.message);
    }
  }

  function renderFilters() {
    const counts = {};
    for (const r of allItems) counts[r.label] = (counts[r.label] || 0) + 1;
    const labels = store.get().labels || [];
    const btns = [
      h('button', {
        type: 'button',
        class: `hist-filter ${selectedLabel === '' ? 'on' : ''}`,
        onClick: () => { selectedLabel = ''; renderFilters(); renderList(); },
      }, tr('Tất cả ', 'All '), h('span', { class: 'mono' }, `(${allItems.length})`)),
      ...labels.map((b) => h('button', {
        type: 'button',
        class: `hist-filter ${selectedLabel === b.id ? 'on' : ''}`,
        onClick: () => { selectedLabel = b.id; renderFilters(); renderList(); },
      }, h('i', { class: 'swatch', style: { background: b.color } }), `${b.displayName} `, h('span', { class: 'mono' }, `(${counts[b.id] || 0})`))),
    ];
    filterWrap.replaceChildren(...btns);
  }

  function getFiltered() {
    const q = searchText.trim().toLowerCase();
    return allItems.filter((r) => {
      if (selectedLabel && r.label !== selectedLabel) return false;
      if (!q) return true;
      const b = store.bin(r.label);
      const hay = `${r.label} ${b.displayName || ''} ${r.item || ''} ${fmtTime(r.ts)}`.toLowerCase();
      return hay.includes(q);
    });
  }

  function renderCard(rec) {
    const b = store.bin(rec.label);
    const pct = confidenceText(rec);
    const thumbEl = rec.thumb
      ? h('img', { src: rec.thumb, loading: 'lazy', decoding: 'async', width: 320, height: 240, alt: b.displayName || rec.label })
      : h('div', { class: 'hist-thumb-empty' }, svgIcon(IC_IMAGE, 'svg-ic lg'));

    return h('article', { class: 'hist-card' },
      h('button', { type: 'button', class: 'hist-thumb', 'aria-label': (english ? `Enlarge photo of ${b.displayName || rec.label}` : `Phóng to ảnh ${b.displayName || rec.label}`), onClick: () => openLightbox(rec) },
        thumbEl,
        h('div', { class: 'hist-overlay-top' },
          h('span', { class: 'hist-bin-tag' },
            h('i', { class: 'swatch', style: { background: b.color } }),
            `${b.displayName || rec.label}`),
          h('span', { class: 'hist-conf-tag' }, pct))),
      h('div', { class: 'hist-body' },
        h('div', { class: 'hist-row' },
          h('span', { class: 'hist-item-name' }, rec.item ? `${rec.item} · ${Math.round((rec.item_conf || 0) * 100)}%` : (english ? `Bin ${rec.bin || b.bin || '?'}` : `Ngăn ${rec.bin || b.bin || '?'}`)),
          rec.uncertain ? h('span', { class: 'hist-warn-tag' }, tr('Không chắc', 'Uncertain')) : null),
        h('div', { class: 'hist-meta-row' },
          h('span', { class: 'hist-time' }, svgIcon(IC_CLOCK), fmtTime(rec.ts)),
          rec.weight_g != null
            ? h('span', { class: 'hist-weight' }, fmtGrams(rec.weight_g), rec.price_vnd ? ` · ${fmtVnd(rec.price_vnd)}` : '')
            : h('span', { class: 'mono' }, (english ? `Bin ${rec.bin || b.bin || '?'}` : `Ngăn ${rec.bin || b.bin || '?'}`))),
        h('div', { class: 'hist-foot' },
          h('span', { class: 'mono muted', style: { fontSize: '11px' } }, `#${rec.id}`),
          h('button', { type: 'button', class: 'hist-del-btn', onClick: () => deleteOne(rec.id) }, svgIcon(IC_TRASH), tr('Xóa', 'Delete')))));
  }

  function renderTable(items) {
    return h('div', { class: 'hist-table-wrap' },
      h('table', { class: 'hist-table' },
        h('thead', {}, h('tr', {},
          h('th', {}, tr('Ảnh', 'Photo')),
          h('th', {}, tr('Ngăn phân loại', 'Destination')),
          h('th', {}, tr('Lớp YOLO', 'YOLO class')),
          h('th', {}, tr('Tin cậy', 'Confidence')),
          h('th', {}, tr('Cân nặng', 'Weight')),
          h('th', {}, tr('Thời gian', 'Time')),
          h('th', { style: { textAlign: 'right' } }, ''))),
        h('tbody', {}, items.map((rec) => {
          const b = store.bin(rec.label);
          return h('tr', {},
            h('td', {}, rec.thumb
              ? h('img', { class: 'hist-mini-thumb', src: rec.thumb, loading: 'lazy', decoding: 'async', width: 52, height: 39, alt: rec.label, onClick: () => openLightbox(rec) })
              : h('span', { class: 'muted mono' }, '--')),
            h('td', {},
              h('span', { style: { display: 'inline-flex', alignItems: 'center', gap: '6px', fontWeight: 600 } },
                h('i', { class: 'swatch', style: { background: b.color } }),
                `${b.displayName || rec.label}`),
              rec.uncertain ? h('span', { class: 'hist-warn-tag', style: { marginLeft: '6px' } }, tr('Không chắc', 'Uncertain')) : null),
            h('td', { class: 'mono' }, rec.item ? `${rec.item} (${Math.round((rec.item_conf || 0) * 100)}%)` : '--'),
            h('td', { class: 'mono', style: { fontWeight: 600 } }, confidenceText(rec)),
            h('td', { class: 'mono' }, rec.weight_g != null ? `${fmtGrams(rec.weight_g)}${rec.price_vnd ? ` · ${fmtVnd(rec.price_vnd)}` : ''}` : '--'),
            h('td', { class: 'mono muted' }, fmtTime(rec.ts)),
            h('td', { style: { textAlign: 'right' } },
              h('button', { type: 'button', class: 'hist-del-btn', onClick: () => deleteOne(rec.id) }, svgIcon(IC_TRASH), tr('Xóa', 'Delete'))));
        }))));
  }

  function renderList() {
    const items = getFiltered();
    countBadge.textContent = (english ? `${items.length} ${items.length === 1 ? 'record' : 'records'}` : `${items.length} bản ghi`);
    if (!items.length) {
      contentWrap.replaceChildren(
        h('div', { class: 'hist-empty' },
          svgIcon(IC_CLOCK, 'svg-ic lg'),
          h('div', { style: { fontWeight: 600, color: 'var(--text)' } }, allItems.length ? tr('Không có bản ghi khớp bộ lọc', 'No matching records') : tr('Chưa có lịch sử phân loại', 'No sorting history yet')),
          h('div', { style: { fontSize: '12.5px' } }, tr('Các lượt chụp và phân loại rác sẽ tự động lưu tại đây.', 'Captured items and sorting results will appear here.'))));
      return;
    }
    if (viewMode === 'table') {
      contentWrap.replaceChildren(renderTable(items));
    } else {
      contentWrap.replaceChildren(h('div', { class: 'hist-grid' }, items.map(renderCard)));
    }
  }

  async function load() {
    const data = await api.get('/history?limit=200');
    if (!alive) return;
    allItems = data.items || [];
    renderFilters();
    renderList();
  }

  let searchTimer;
  searchInput.addEventListener('input', () => {
    searchText = searchInput.value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(renderList, 120);
  });
  gridBtn.addEventListener('click', () => {
    viewMode = 'grid';
    gridBtn.classList.add('on'); gridBtn.setAttribute('aria-pressed', 'true');
    tableBtn.classList.remove('on'); tableBtn.setAttribute('aria-pressed', 'false');
    renderList();
  });
  tableBtn.addEventListener('click', () => {
    viewMode = 'table';
    tableBtn.classList.add('on'); tableBtn.setAttribute('aria-pressed', 'true');
    gridBtn.classList.remove('on'); gridBtn.setAttribute('aria-pressed', 'false');
    renderList();
  });

  clearBtn.addEventListener('click', async () => {
    if (!confirm(tr('Xóa toàn bộ lịch sử phân loại?', 'Delete all sorting history?'))) return;
    try { await api.del('/history'); load(); toast(tr('Đã xóa toàn bộ lịch sử', 'Sorting history cleared')); } catch (e) { toast(e.message); }
  });

  const head = h('div', { class: 'hist-head' },
    h('div', { class: 'hist-title-group' }, h('h1', { class: 'hist-title' }, tr('Lịch sử phân loại', 'Sorting history')), countBadge),
    h('div', { class: 'hist-actions' },
      h('div', { class: 'hist-view-seg' }, gridBtn, tableBtn),
      csvBtn, clearBtn));

  const toolbar = h('div', { class: 'hist-toolbar' },
    filterWrap,
    h('div', { class: 'hist-search' }, svgIcon(IC_SEARCH), searchInput));

  root.replaceChildren(head, toolbar, contentWrap);
  load();
  let lastResultId = store.get().result?.id || '';
  const off = store.on((s) => {
    const rid = s.result?.id;
    if (rid && rid !== lastResultId) { lastResultId = rid; load(); }
  });
  return () => { alive = false; clearTimeout(searchTimer); off(); };
}
