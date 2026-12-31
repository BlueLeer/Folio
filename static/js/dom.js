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
  plus: 'M5 12h14M12 5v14',
  minus: 'M5 12h14',
  close: 'M6 6l12 12M18 6L6 18',
  check: 'M4.5 12.5l5 5L19.5 6.5',
  more: 'M5 12h.01M12 12h.01M19 12h.01',
  doc: 'M6 3h8l4 4v14H6zM14 3v5h4M9.5 13h5M9.5 17h3.5',
  folder: 'M3.5 6.5a1.5 1.5 0 0 1 1.5-1.5h4.5l2 2h7.5a1.5 1.5 0 0 1 1.5 1.5v9a1.5 1.5 0 0 1-1.5 1.5H5a1.5 1.5 0 0 1-1.5-1.5z',
  upload: 'M12 15.5V4M7 8.5L12 3.5l5 5M4 16v3a1.5 1.5 0 0 0 1.5 1.5h13A1.5 1.5 0 0 0 20 19v-3',
  arrow: 'M4.5 12h15M14 6.5L19.5 12 14 17.5',
  lock: 'M6 10.5h12v9.5H6zM8.5 10.5V7.5a3.5 3.5 0 0 1 7 0v3M12 14.5v2',
  edit: 'M15.5 4.5l4 4M4.5 19.5l4.5-1L19.5 8l-4-4L5 14.5z',
  flag: 'M5.5 20.5V4.5h11l-2.5 5 2.5 5h-11',
  trash: 'M4.5 6.5h15M9.5 6.5V4h5v2.5M6.5 6.5l1 13.5h9l1-13.5M10 10.5v6M14 10.5v6',
  rotate: 'M4.5 11.5a7.5 7.5 0 1 1 2 6.5M4.5 4.5v7h7',
  loc: 'M6.5 17.5L17.5 6.5M8 6.5h9.5V16',
  note: 'M4.5 4.5h15v10.5L15 19.5H4.5zM15 19.5V15h4.5M8.5 9.5h7M8.5 13h3.5',
  fit: 'M4.5 9V4.5H9m6 0h4.5V9M4.5 15v4.5H9m6 0h4.5V15',
  star: 'M12 3.5l2.6 5.5 6 .8-4.3 4.2 1 6L12 17.2 6.7 20l1-6-4.3-4.2 6-.8z',
  search: 'M11 4.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zm5 11.5l4 4',
  menu: 'M4.5 6.5h15M4.5 12h15M4.5 17.5h15',
  book: 'M12 6c-2.8-1.6-5.6-1.6-8.5-.8v13.3c2.9-.8 5.7-.8 8.5.8 2.8-1.6 5.6-1.6 8.5-.8V5.2c-2.9-.8-5.7-.8-8.5.8v13.3',
  copy: 'M9 8.5h10.5v11H9zM5.5 15.5h-1v-11h10.5v1',
  spark: 'M12 3.5l2 5.8 5.8 2-5.8 2-2 5.8-2-5.8-5.8-2 5.8-2z',
  layers: 'M12 4l8.5 4.5L12 13 3.5 8.5 12 4zM3.5 12.5L12 17l8.5-4.5M3.5 16.5L12 21l8.5-4.5',
  eyeoff: 'M3.5 3.5l17 17M10.5 10.5a2.2 2.2 0 0 0 3 3M9.8 5.3A10 10 0 0 1 12 5c5.8 0 9 7 9 7a16 16 0 0 1-3.2 4.1M6.3 6.3A16 16 0 0 0 3 12s3.2 7 9 7a9.4 9.4 0 0 0 4.2-1',
  restore: 'M4.5 12a7.5 7.5 0 1 0 2.2-5.3L4.5 8.8M4.5 4.5v4.5h4.5',
  move: 'M3.5 6.5a1.5 1.5 0 0 1 1.5-1.5h4.5l2 2h7.5a1.5 1.5 0 0 1 1.5 1.5v9a1.5 1.5 0 0 1-1.5 1.5H5a1.5 1.5 0 0 1-1.5-1.5zM9.5 13h5M12.5 10.5L15 13l-2.5 2.5',
  up: 'M6 15l6-6 6 6',
  cut: 'M6 7a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zm0 5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zm2.2-1.2L20 5M8.2 13.2L20 19',
  undo: 'M9 7L4 12l5 5M4 12h10a5 5 0 0 1 0 10h-2',
  redo: 'M15 7l5 5-5 5M20 12H10a5 5 0 0 0 0 10h2',
  expand: 'M15 4h5v5M9 20H4v-5M20 4l-6.5 6.5M4 20l6.5-6.5',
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
