/** 中栏原件预览、事实叠层标注、缩放旋转、框选与浮动工具条。 */

import { $, all, app, btn, esc, ib, modal, pos } from './dom.js'
import { S, actions, currentPage, pageRotation, saveResumePoint } from './state.js'
import { toast } from './ui.js'
import { side } from './directory.js'
import { facts, notes, ocr, ocrFooter, paragraphs } from './inspector.js'
import { renderTopBar } from './facts.js'

export function select(doc, n = 0, tab = 0) {
  S.unpacked.clear()
  S.d = doc
  S.page = Math.max(0, Math.min((doc?.pages || 1) - 1, Number(n) || 0))
  S.tab = [0, 1, 2].includes(Number(tab)) ? Number(tab) : 0
  S.focus = null
  S.selection = null
  S.expanded = false
  S.zoom = 100
  S.rotation = pageRotation(doc, S.page)
  S.allNotes = false
  S.collapsed.delete(doc.category)
  if (S.c?.id && doc) saveResumePoint(S.c.id, doc, S.page, S.tab)
}

export function itemBoxes(x) {
  return (x?.regions?.length ? x.regions : x?.boxes?.length ? x.boxes : [x?.box]).filter(Boolean)
}

export function displayFacts() {
  if (!S.d) return []
  const key = paragraphs((S.d.items || []).filter((i) => i.key))
  const rest = (S.d.items || []).filter((i) => !i.key)
  return [
    ...key.map((it, i) => ({ it, idx: i + 1, isKey: true })),
    ...rest.map((it, i) => ({ it, idx: key.length + i + 1, isKey: false })),
  ]
}

export function pageFactItems() {
  return displayFacts().filter(({ it }) => it.page === S.page && itemBoxes(it).length)
}

export function pageFactBoxes() {
  if (S.showFactPins === 'off' || !S.d) return []
  const onPage = pageFactItems()
  const list =
    S.showFactPins === 'all' || onPage.length <= 8
      ? onPage
      : onPage.filter(({ it, isKey }) => isKey || (S.focus && S.focus.id === it.id))
  return list
    .map(({ it, idx, isKey }) => {
      const regs = itemBoxes(it)
      const x0 = Math.min(...regs.map((b) => b[0]))
      const y0 = Math.min(...regs.map((b) => b[1]))
      const x1 = Math.max(...regs.map((b) => b[0] + b[2]))
      const y1 = Math.max(...regs.map((b) => b[1] + b[3]))
      return { it, idx, isKey, box: [x0, y0, Math.max(0.01, x1 - x0), Math.max(0.01, y1 - y0)] }
    })
    .sort((a, b) => b.box[2] * b.box[3] - a.box[2] * a.box[3])
}

export function pinLabel() {
  const onPage = pageFactItems()
  if (!onPage.length) return ''
  const shown = pageFactBoxes().length
  const txt =
    S.showFactPins === 'off'
      ? '事实标注: 关'
      : shown < onPage.length
        ? `事实标注: 重点(${shown}/${onPage.length})`
        : `事实标注: 全部(${shown})`
  return btn('togglepins', txt, S.showFactPins === 'off' ? 'plain tiny' : 'outline tiny', false, '点击切换：重点标注 / 全部标注 / 隐藏')
}

export function toolbar() {
  const pin = pinLabel()
  return `<div class="strip bar"><strong class="truncate" title="${esc(S.d.title)}">${esc(S.d.title)}</strong>
 <div class="line pager">${ib('prev', 'left', '上一页', S.page === 0)}<span>${S.page + 1} / ${S.d.pages}</span>${ib('next', 'right', '下一页', S.page === S.d.pages - 1)}</div>
 <div class="line scale">${pin}${pin ? '<span class="divider"></span>' : ''}${ib('minus', 'minus', '缩小', S.zoom <= 50)}${btn('fit', S.zoom + '%', 'percent', false, '适应宽度')}${ib('plus', 'plus', '放大', S.zoom >= 300)}<span class="divider"></span>${ib('rotate', 'rotate', '旋转')}</div></div>`
}

export function ensureWorkspaceShell() {
  let ws = $('#case-workspace')
  if (!ws) {
    app.innerHTML = `<div id="case-workspace" class="case-workspace">
      <div id="workspace-reading" class="ws-pane ws-reading"></div>
      <div id="workspace-issues" class="ws-pane ws-issues" hidden></div>
      <div id="workspace-deliverables" class="ws-pane ws-deliverables" hidden></div>
    </div>`
    ws = $('#case-workspace')
  }
  return ws
}

export function showWorkspace(kind = 'reading') {
  const next = ['reading', 'issues', 'deliverables'].includes(kind) ? kind : 'reading'
  ensureWorkspaceShell()
  S.workspace = next
  const panes = [
    ['reading', $('#workspace-reading')],
    ['issues', $('#workspace-issues')],
    ['deliverables', $('#workspace-deliverables')],
  ]
  for (const [k, el] of panes) {
    if (!el) continue
    const on = k === next
    el.hidden = !on
    el.classList.toggle('is-active', on)
  }
  renderTopBar()
  if (next === 'reading') {
    requestAnimationFrame(() => {
      if (S.workspace === 'reading') fitPage()
    })
  }
}

export function draw(keep = false) {
  clearSelection()
  ensureWorkspaceShell()
  const readingPane = $('#workspace-reading')
  const right = keep ? $('.body')?.scrollTop : 0,
    dirElPrev = $('.directory'),
    dir = dirElPrev?.scrollTop ?? 0,
    dirLeft = dirElPrev?.scrollLeft ?? 0
  const coords = keep ? [$('.paper')?.scrollLeft, $('.paper')?.scrollTop] : null
  renderTopBar()
  readingPane.innerHTML = `<div class="desk">${side()}<section class="viewer">${toolbar()}<div class="paper"></div></section>
 <section class="inspector"><nav>${['摘录', '原文', '笔记'].map((s, i) => btn('tab:' + i, s + (i === 2 && S.d.marks.length ? `<sup>${S.d.marks.length}</sup>` : ''), S.tab === i ? 'selected' : '')).join('')}</nav>
 ${[facts, ocr, notes][S.tab]()}</section></div>`
  readingPane.hidden = S.workspace !== 'reading'
  readingPane.classList.toggle('is-active', S.workspace === 'reading')
  const dirEl = $('.directory')
  if (dirEl) {
    dirEl.scrollTop = dir
    dirEl.scrollLeft = dirLeft
    if (!keep) {
      const act = $('.file.active')
      if (act) {
        const dr = dirEl.getBoundingClientRect(),
          ar = act.getBoundingClientRect()
        if (ar.top < dr.top || ar.bottom > dr.bottom) act.scrollIntoView({ block: 'nearest', inline: 'nearest' })
      }
    }
  }
  if ($('.body')) $('.body').scrollTop = right
  showPage(coords)
}

export function showPage(coords = null) {
  const paper = $('.paper')
  S.selection = null
  const factPinsHtml = pageFactBoxes()
    .map(({ it, idx, isKey, box }) => {
      const cls = [
        'fact-box',
        isKey ? 'is-key' : 'is-extra',
        it.status === 'confirmed' ? 'is-ok' : it.status === 'doubtful' ? 'is-bad' : '',
        box[1] < 0.035 ? 'tag-in' : '',
        S.focus && S.focus.id === it.id ? 'on' : '',
      ]
        .filter(Boolean)
        .join(' ')
      const prefix = it.status === 'confirmed' ? '✓ ' : it.status === 'doubtful' ? '? ' : ''
      const tip = `${it.title}：${(it.text || '').slice(0, 80)}（点击右侧定位）`
      return `<button type="button" data-do="pickfact:${esc(it.id)}" data-fid="${esc(it.id)}" class="${cls}" style="${pos(box)}" title="${esc(tip)}"><span class="fact-tag">${prefix}${idx} · ${esc((it.title || '事实').slice(0, 8))}</span></button>`
    })
    .join('')
  paper.innerHTML = `<div class="frame"><div class="sheet" title="点击已标注事实可快速定位；拖动空白处可高亮、划线、批注">
 <img alt="${esc(S.d.title)} 第 ${S.page + 1} 页" draggable="false" src="/api/${S.c.id}/page/${S.d.id}/${S.page}?v=${S.c.version}">
 ${factPinsHtml}
 ${S.d.marks
   .filter((m) => m.page === S.page && m.box)
   .map(
     (m) =>
       `<button type="button" data-do="mark:${m.id}" class="mark ${m.type}" style="${pos(m.box)}" title="${esc(m.text || m.quote || '查看标注')}"></button>`,
   )
   .join('')}
 <div id="point"></div></div></div>
 <div class="sourceBar">${sourceInfo()}</div>`
  const img = $('.sheet img')
  img.onload = () => {
    if (!img.isConnected) return
    fitPage()
    if (coords) paper.scrollTo(...coords)
    if (S.focus) point(!coords)
  }
  img.onerror = () => toast('原件预览加载失败，请检查文件是否完整')
  $('.sheet').onpointerdown = begin
}

export function sourceInfo() {
  const [sid, n] = S.d.refs[S.page]
  const src = S.c.sources.find((x) => x.id === sid)
  return `<span>${esc(src.filename)} · 第 ${n + 1} 页</span><span>拖动框选可做批注</span>`
}

export function fitPage() {
  const readingPane = $('#workspace-reading')
  if (readingPane && readingPane.hidden) return
  const paper = $('.paper')
  const img = $('.sheet img')
  if (!paper || !img?.naturalWidth || paper.clientWidth <= 40) return
  const base = paper.clientWidth - 36
  const width = ['chat', 'bank', 'attendance'].includes(S.d.profile)
    ? Math.min(base, Math.max(355, ((paper.clientHeight - 44) * img.naturalWidth) / img.naturalHeight))
    : base
  const w = (width * S.zoom) / 100
  const ratio = img.naturalHeight / img.naturalWidth
  const sw = S.rotation % 180 ? w / ratio : w,
    sh = sw * ratio,
    h = S.rotation % 180 ? sw : sh
  $('.frame').style.cssText = `width:${w}px;height:${h}px`
  $('.sheet').style.cssText =
    `width:${sw}px;height:${sh}px;transform:translate(-50%,-50%) rotate(${S.rotation}deg)`
}

window.addEventListener('resize', fitPage)

export function point(scroll = true) {
  const boxes = S.focus?.regions || S.focus?.boxes || [S.focus?.box].filter(Boolean)
  $('#point').innerHTML = boxes.map((b) => '<i class="point" style="' + pos(b) + '"></i>').join('')
  if (scroll && boxes.length) {
    const rects = all('.point').map((el) => el.getBoundingClientRect()),
      paper = $('.paper'),
      v = paper.getBoundingClientRect()
    const left = Math.min(...rects.map((r) => r.left)),
      right = Math.max(...rects.map((r) => r.right))
    const top = Math.min(...rects.map((r) => r.top)),
      bottom = Math.max(...rects.map((r) => r.bottom))
    if (top < v.top + 16 || bottom > v.bottom - 18 || left < v.left || right > v.right)
      paper.scrollBy({
        top: (top + bottom - v.top - v.bottom) / 2,
        left: (left + right - v.left - v.right) / 2,
        behavior: 'smooth',
      })
  }
}

export function locate(x) {
  S.focus = x
  if (!x.box && !x.boxes?.length && S.tab !== 2) toast('此处仅有页码定位，请对照整页核对')
  if (S.page !== x.page) {
    S.page = x.page
    S.rotation = pageRotation(S.d, S.page)
    $('.viewer .strip').outerHTML = toolbar()
    showPage()
  } else point()
  all('.entry,.lineText,.memo').forEach((el) => el.classList.toggle('on', el.dataset.id === x.id))
  all('.fact-box').forEach((el) => el.classList.toggle('on', el.dataset.fid === x.id))
  if (innerWidth <= 760) $('.viewer').scrollIntoView({ block: 'nearest' })
}

export function turn(n) {
  S.page = n
  S.rotation = pageRotation(S.d, S.page)
  S.focus = null
  if (S.c?.id && S.d) saveResumePoint(S.c.id, S.d, S.page, S.tab)
  $('.viewer .strip').outerHTML = toolbar()
  showPage()
  if (S.tab === 1) {
    all('.pageTitle')[S.page]?.scrollIntoView({ block: 'start' })
    $('.inspector footer').outerHTML = ocrFooter()
  }
}

export function scale(n) {
  S.zoom = n
  $('.viewer .strip').outerHTML = toolbar()
  fitPage()
  point()
}

export function begin(e) {
  if (e.button !== 0 || e.target.closest('button')) return
  clearSelection()
  e.stopPropagation()
  const sheet = $('.sheet'),
    r = sheet.getBoundingClientRect()
  function xy(ev) {
    const x = Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width))
    const y = Math.max(0, Math.min(1, (ev.clientY - r.top) / r.height))
    return [
      [x, y],
      [y, 1 - x],
      [1 - x, 1 - y],
      [1 - y, x],
    ][S.rotation / 90]
  }
  const [x, y] = xy(e)
  const rect = document.createElement('i')
  rect.className = 'region'
  sheet.append(rect)
  sheet.setPointerCapture(e.pointerId)
  function box(ev) {
    const [a, b] = xy(ev)
    return [Math.min(a, x), Math.min(b, y), Math.abs(a - x), Math.abs(b - y)]
  }
  sheet.onpointermove = (ev) => (rect.style.cssText = pos(box(ev)))
  sheet.onpointercancel = () => {
    rect.remove()
    sheet.onpointermove = null
    sheet.onpointerup = null
  }
  sheet.onpointerup = (ev) => {
    sheet.onpointermove = null
    sheet.onpointerup = null
    let b = box(ev)
    if (b[2] * sheet.clientWidth < 6 || b[3] * sheet.clientHeight < 4) {
      const line = currentPage().find(
        (s) =>
          s.box && x >= s.box[0] && x <= s.box[0] + s.box[2] && y >= s.box[1] && y <= s.box[1] + s.box[3],
      )
      if (!line) {
        rect.remove()
        return
      }
      b = line.box
    }
    if (!rect.isConnected) return
    rect.style.cssText = pos(b)
    const quote = currentPage()
      .filter(
        ({ box: v }) =>
          v && v[0] < b[0] + b[2] && v[0] + v[2] > b[0] && v[1] < b[1] + b[3] && v[1] + v[3] > b[1],
      )
      .map((s) => s.text)
      .join('\n')
    popup({ page: S.page, box: b, quote }, rect.getBoundingClientRect())
  }
}

export function clearSelection() {
  $('.region')?.remove()
  $('.popup')?.remove()
  S.selection = null
}

export function popup(sel, r) {
  if (!r || (!r.width && !r.height && !r.left && !r.top)) return
  $('.popup')?.remove()
  S.selection = sel
  document.body.insertAdjacentHTML(
    'beforeend',
    `<div class="popup">${btn('highlight', '高亮') + btn('underline', '划线') + btn('comment', '批注') + btn('add', '添加事实') + btn('copy', '复制', '', !sel.quote)}</div>`,
  )
  const pop = $('.popup')
  const topBar = ($('#top')?.getBoundingClientRect().bottom || 56) + 6
  const popH = pop.offsetHeight || 42
  pop.style.left =
    Math.max(6, Math.min(innerWidth - pop.offsetWidth - 6, r.left + (r.width - pop.offsetWidth) / 2)) + 'px'
  pop.style.top =
    (r.top - popH - 8 >= topBar
      ? r.top - popH - 8
      : Math.min(innerHeight - popH - 8, Math.max(topBar, r.bottom + 8))) + 'px'
}

document.addEventListener('pointerdown', (e) => {
  if (!e.target.closest('.popup,dialog') && !modal.open) clearSelection()
  const more = $('details.top-more[open]')
  if (more && !more.contains(e.target)) more.open = false
})

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !modal.open) {
    clearSelection()
    const more = $('details.top-more[open]')
    if (more) more.open = false
  }
})

Object.assign(actions, {
  togglepins: () => {
    const onPage = pageFactItems()
    const autoPartial = onPage.length > 8 && onPage.some((x) => !x.isKey)
    if (S.showFactPins === 'auto') S.showFactPins = autoPartial ? 'all' : 'off'
    else if (S.showFactPins === 'all') S.showFactPins = 'off'
    else S.showFactPins = 'auto'
    const coords = [$('.paper')?.scrollLeft, $('.paper')?.scrollTop]
    $('.viewer .strip').outerHTML = toolbar()
    showPage(coords)
  },
  pickfact: (id) => {
    const found = displayFacts().find((x) => x.it.id === id)
    if (!found) return
    const { it, isKey } = found
    S.tab = 0
    if (!isKey) S.expanded = true
    S.focus = it
    draw(true)
    const el = $(`.entry[data-id="${CSS.escape(it.id)}"]`)
    if (el) {
      el.classList.add('on', 'flash')
      el.scrollIntoView({ behavior: 'smooth', block: 'center' })
      setTimeout(() => el.classList.remove('flash'), 900)
    }
  },
  prev: () => turn(S.page - 1),
  next: () => turn(S.page + 1),
  plus: () => scale(S.zoom + 25),
  minus: () => scale(S.zoom - 25),
  fit: () => scale(100),
  rotate: () => {
    S.rotation = (S.rotation + 90) % 360
    scale(S.zoom)
  },
  tab: (n) => {
    S.tab = +n
    if (S.c?.id && S.d) saveResumePoint(S.c.id, S.d, S.page, S.tab)
    draw(true)
    $('.body').scrollTop = 0
    if (S.tab === 1) all('.pageTitle')[S.page]?.scrollIntoView({ block: 'start' })
  },
  copy: async () => {
    await navigator.clipboard.writeText(S.selection.quote)
    clearSelection()
    toast('已复制原文')
  },
})
