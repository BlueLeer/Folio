/** DOM/HTML/SVG 基础工具与常量（Quicksilver 几何线性图标体系）。 */

export const $ = (s) => document.querySelector(s),
  all = (s) => [...document.querySelectorAll(s)]

export const modal = $('#dialog'),
  app = $('#app')

export const esc = (x) =>
  String(x ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')

export const glyph = {
  left: 'M15 6l-6 6 6 6',
  right: 'M9 6l6 6-6 6',
  down: 'M6 9l6 6 6-6',
  up: 'M6 15l6-6 6 6',
  plus: 'M5 12h14M12 5v14',
  minus: 'M5 12h14',
  close: 'M6 6l12 12M18 6L6 18',
  check: 'M4.5 12.5l5 5L19.5 6.5',
  more: 'M5 12h.01M12 12h.01M19 12h.01',
  doc: 'M6 3h8l4 4v14H6zM14 3v5h4M9.5 13h5M9.5 17h3.5',
  folder: 'M3.5 6.5a1.5 1.5 0 0 1 1.5-1.5h4.5l2 2h7.5a1.5 1.5 0 0 1 1.5 1.5v9a1.5 1.5 0 0 1-1.5 1.5H5a1.5 1.5 0 0 1-1.5-1.5z',
  upload: 'M12 15.5V4M7 8.5L12 3.5l5 5M4 16v3a1.5 1.5 0 0 0 1.5 1.5h13A1.5 1.5 0 0 0 20 19v-3',
  download: 'M12 4.5v11M7.5 11.5L12 16l4.5-4.5M4.5 19.5h15',
  arrow: 'M4.5 12h15M14 6.5L19.5 12 14 17.5',
  edit: 'M15.5 4.5l4 4M4.5 19.5l4.5-1L19.5 8l-4-4L5 14.5z',
  doubt: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM9.6 9.5a2.4 2.4 0 1 1 3.7 2c-.8.5-1.3 1-1.3 2M12 17h.01',
  doubt_clear: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM8.5 12.5l2.3 2.3 4.8-5',
  trash: 'M4.5 6.5h15M9.5 6.5V4h5v2.5M6.5 6.5l1 13.5h9l1-13.5M10 10.5v6M14 10.5v6',
  rotate: 'M19.5 12a7.5 7.5 0 1 1-2.2-5.3L19.5 8.8M19.5 4.5v4.5H15',
  refresh: 'M20 7v4.5h-4.5M4 17v-4.5h4.5M19.2 10.5A7.5 7.5 0 0 0 6.7 7.3L4.5 9.5M4.8 13.5a7.5 7.5 0 0 0 12.5 3.2l2.2-2.2',
  loc: 'M12 12m-5.5 0a5.5 5.5 0 1 0 11 0a5.5 5.5 0 1 0-11 0M12 3v3M12 18v3M3 12h3M18 12h3',
  note: 'M4.5 4.5h15v10.5L15 19.5H4.5zM15 19.5V15h4.5M8.5 9.5h7M8.5 13h3.5',
  brief: 'M6 4h12a1.5 1.5 0 0 1 1.5 1.5v13A1.5 1.5 0 0 1 18 20H6a1.5 1.5 0 0 1-1.5-1.5v-13A1.5 1.5 0 0 1 6 4zM8.5 8.5h7M8.5 12h7M8.5 15.5h4.5',
  sliders: 'M4.5 7h4M12.5 7h7M10.5 7m-2 0a2 2 0 1 0 4 0a2 2 0 1 0-4 0M4.5 12h9M17.5 12h2M15.5 12m-2 0a2 2 0 1 0 4 0a2 2 0 1 0-4 0M4.5 17h3M11.5 17h8M9.5 17m-2 0a2 2 0 1 0 4 0a2 2 0 1 0-4 0',
  diff: 'M4.5 5.5h15v13h-15zM12 5.5v13M7.5 9.5h2M7.5 13.5h2M14.5 9.5h2M14.5 13.5h2',
  search: 'M11 4.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zm5 11.5l4 4',
  book: 'M12 6c-2.8-1.6-5.6-1.6-8.5-.8v13.3c2.9-.8 5.7-.8 8.5.8 2.8-1.6 5.6-1.6 8.5-.8V5.2c-2.9-.8-5.7-.8-8.5.8v13.3',
  organize: 'M4.5 6.5h9M4.5 12h15M4.5 17.5h9M17.5 5l1 2.2 2.2 1-2.2 1-1 2.2-1-2.2-2.2-1 2.2-1z',
  checklist: 'M4.5 7l1.8 1.8L9 6M12 7.5h7.5M4.5 13l1.8 1.8L9 12M12 13.5h7.5M4.5 18.5h15',
  merge: 'M7 5v4.5a4 4 0 0 0 4 4h2a4 4 0 0 0 4-4V5M12 13.5v6.5M9.5 17.5L12 20l2.5-2.5',
  extract: 'M13.5 4.5H6.5a1.5 1.5 0 0 0-1.5 1.5v12a1.5 1.5 0 0 0 1.5 1.5h7M11 12h8.5M16.5 8.5L20 12l-3.5 3.5',
  eyeoff: 'M3.5 3.5l17 17M10.5 10.5a2.2 2.2 0 0 0 3 3M9.8 5.3A10 10 0 0 1 12 5c5.8 0 9 7 9 7a16 16 0 0 1-3.2 4.1M6.3 6.3A16 16 0 0 0 3 12s3.2 7 9 7a9.4 9.4 0 0 0 4.2-1',
  restore: 'M4.5 12a7.5 7.5 0 1 0 2.2-5.3L4.5 8.8M4.5 4.5v4.5h4.5',
  move: 'M3.5 6.5a1.5 1.5 0 0 1 1.5-1.5h4.5l2 2h7.5a1.5 1.5 0 0 1 1.5 1.5v9a1.5 1.5 0 0 1-1.5 1.5H5a1.5 1.5 0 0 1-1.5-1.5zM9.5 13h5M12.5 10.5L15 13l-2.5 2.5',
  cut: 'M6 7a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zm0 5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zm2.2-1.2L20 5M8.2 13.2L20 19',
  undo: 'M9 7L4 12l5 5M4 12h10a5 5 0 0 1 0 10h-2',
  redo: 'M15 7l5 5-5 5M20 12H10a5 5 0 0 0 0 10h2',
  expand: 'M15 4h5v5M9 20H4v-5M20 4l-6.5 6.5M4 20l6.5-6.5',
  unpack: 'M5 12h14M12 4.5l-3 3m3-3l3 3M12 19.5l-3-3m3 3l3-3',
  promote: 'M7 17l5-5 5 5M7 11l5-5 5 5',
  demote: 'M7 7l5 5 5-5M7 13l5 5 5-5',
}

export const icon = (k, w = 16) =>
  `<svg width="${w}" height="${w}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${k === 'more' ? 2.8 : 1.65}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${glyph[k]}"/></svg>`

export const btn = (a, t, cls = '', off = false, title = '') =>
  `<button type="button" data-do="${a}" class="${cls}" ${off ? 'disabled' : ''} ${title ? 'aria-label="' + esc(title) + '" title="' + esc(title) + '"' : ''}>${t}</button>`

export const ib = (a, k, title, off = false) => btn(a, icon(k), 'ib', off, title)

export const brand = `<a class="brand" href="#cases" title="理卷 · Folio"><img width="26" height="26" src="/static/logo.svg" alt=""><span>理卷</span></a>`

export const local = `<span class="local" title="当前使用本机处理"><span class="lime-dot" aria-hidden="true"></span>本机处理</span>`

export const NATURE_LABELS = {
  occ: '客观记载',
  agr: '约定',
  est: '试算推定',
  stmt_only: '单方陈述',
}

export const pos = (b) => `left:${b[0] * 100}%;top:${b[1] * 100}%;width:${b[2] * 100}%;height:${b[3] * 100}%`
