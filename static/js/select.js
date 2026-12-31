/** Quicksilver 自定义下拉菜单增强器：自动接管全站所有 <select>，彻底消除 macOS 原生米色蓝条弹出菜单。 */

import { esc, icon } from './dom.js'

let activePortal = null

function closeActiveMenu(restoreFocus = false) {
  if (!activePortal) return
  const { wrap, btn, menu, onDocDown, onKey, onScroll } = activePortal
  activePortal = null
  wrap.classList.remove('is-open')
  btn.setAttribute('aria-expanded', 'false')
  menu.remove()
  document.removeEventListener('pointerdown', onDocDown, true)
  document.removeEventListener('keydown', onKey, true)
  window.removeEventListener('scroll', onScroll, true)
  window.removeEventListener('resize', onScroll)
  if (restoreFocus && btn.isConnected) btn.focus()
}

function syncTrigger(sel, btn) {
  const opt = sel.options[sel.selectedIndex] || sel.options[0]
  const lbl = btn.querySelector('.qs-select-val')
  if (lbl) lbl.textContent = opt ? opt.textContent : ''
  btn.disabled = sel.disabled
}

function openMenu(sel, wrap, btn) {
  if (activePortal && activePortal.sel === sel) {
    closeActiveMenu(true)
    return
  }
  closeActiveMenu(false)

  const menu = document.createElement('div')
  menu.className = 'qs-select-menu'
  menu.setAttribute('role', 'listbox')

  const opts = [...sel.options]
  menu.innerHTML = opts
    .map((o, idx) => {
      const selected = idx === sel.selectedIndex
      const disabled = o.disabled
      return `<button type="button" class="qs-select-opt${selected ? ' is-selected' : ''}" role="option" aria-selected="${selected}" data-idx="${idx}" ${
        disabled ? 'disabled' : ''
      }><span class="qs-select-opt-text">${esc(o.textContent)}</span>${
        selected ? `<span class="qs-select-check" aria-hidden="true">${icon('check', 14)}</span>` : ''
      }</button>`
    })
    .join('')

  // 放在所属 <dialog>（Top Layer）或 document.body 内，确保不被 overflow 容器裁切且浮于弹窗之上
  const host = wrap.closest('dialog[open]') || document.body
  host.append(menu)

  const place = () => {
    const r = btn.getBoundingClientRect()
    const vw = window.innerWidth
    const vh = window.innerHeight
    const width = Math.min(Math.max(r.width, 210), vw - 24)
    menu.style.width = width + 'px'
    const menuH = Math.min(menu.scrollHeight || 220, 280)
    const spaceBelow = vh - r.bottom - 12
    const spaceAbove = r.top - 12
    const openUp = spaceBelow < Math.min(menuH, 160) && spaceAbove > spaceBelow
    const top = openUp ? Math.max(10, r.top - menuH - 6) : Math.min(vh - menuH - 10, r.bottom + 6)
    const left = Math.max(10, Math.min(r.left, vw - width - 10))
    menu.style.top = Math.round(top) + 'px'
    menu.style.left = Math.round(left) + 'px'
    menu.style.maxHeight = Math.max(120, Math.min(280, openUp ? spaceAbove - 8 : spaceBelow - 8)) + 'px'
  }
  place()

  wrap.classList.add('is-open')
  btn.setAttribute('aria-expanded', 'true')

  const selectIndex = (idx) => {
    const target = sel.options[idx]
    if (!target || target.disabled) return
    const changed = sel.selectedIndex !== idx
    sel.selectedIndex = idx
    syncTrigger(sel, btn)
    closeActiveMenu(true)
    if (changed) {
      sel.dispatchEvent(new Event('change', { bubbles: true }))
    }
  }

  menu.addEventListener('click', (e) => {
    const item = e.target.closest('.qs-select-opt')
    if (!item || item.disabled) return
    e.preventDefault()
    e.stopPropagation()
    selectIndex(Number(item.dataset.idx))
  })

  const onDocDown = (e) => {
    if (menu.contains(e.target) || wrap.contains(e.target)) return
    closeActiveMenu(false)
  }

  const onScroll = (e) => {
    if (e && e.target && menu.contains(e.target)) return
    if (!btn.isConnected) {
      closeActiveMenu(false)
      return
    }
    place()
  }

  const onKey = (e) => {
    if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      closeActiveMenu(true)
      return
    }
    const enabled = [...menu.querySelectorAll('.qs-select-opt:not(:disabled)')]
    if (!enabled.length) return
    const cur = enabled.indexOf(document.activeElement)
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      const next = enabled[(cur + 1 + enabled.length) % enabled.length]
      next?.focus()
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      const prev = enabled[(cur - 1 + enabled.length) % enabled.length]
      prev?.focus()
    } else if (e.key === 'Enter' || e.key === ' ') {
      if (document.activeElement && menu.contains(document.activeElement)) {
        e.preventDefault()
        selectIndex(Number(document.activeElement.dataset.idx))
      }
    }
  }

  document.addEventListener('pointerdown', onDocDown, true)
  document.addEventListener('keydown', onKey, true)
  window.addEventListener('scroll', onScroll, true)
  window.addEventListener('resize', onScroll)

  activePortal = { sel, wrap, btn, menu, onDocDown, onKey, onScroll }
  const curOpt = menu.querySelector('.qs-select-opt.is-selected:not(:disabled)')
  curOpt?.scrollIntoView({ block: 'nearest' })
}

function enhanceOne(sel) {
  if (!sel || sel.dataset.qsEnhanced === '1') return
  sel.dataset.qsEnhanced = '1'

  const wrap = document.createElement('span')
  wrap.className = 'qs-select'
  if (sel.classList.contains('inline-select')) wrap.classList.add('is-inline')
  if (sel.closest('.org-eng-lbl')) wrap.classList.add('is-org')
  if (sel.closest('.small-lbl')) wrap.classList.add('is-small')
  if (sel.closest('.ev-edit')) wrap.classList.add('is-ev')

  const btn = document.createElement('button')
  btn.type = 'button'
  btn.className = 'qs-select-btn'
  btn.setAttribute('aria-haspopup', 'listbox')
  btn.setAttribute('aria-expanded', 'false')
  btn.innerHTML = `<span class="qs-select-val truncate"></span><span class="qs-select-chev" aria-hidden="true">${icon('down', 15)}</span>`

  sel.parentNode.insertBefore(wrap, sel)
  // 把触发按钮放在隐藏原生 <select> 之前，确保点击外层 <label> 文案时激活自定义下拉而非原生弹窗
  wrap.append(btn, sel)
  sel.classList.add('qs-native-select')
  sel.tabIndex = -1
  sel.setAttribute('aria-hidden', 'true')

  syncTrigger(sel, btn)

  btn.addEventListener('click', (e) => {
    e.preventDefault()
    e.stopPropagation()
    openMenu(sel, wrap, btn)
  })
  btn.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      openMenu(sel, wrap, btn)
    }
  })
  sel.addEventListener('change', () => syncTrigger(sel, btn))
}

export function enhanceSelects(root = document) {
  if (!root || !root.querySelectorAll) return
  root.querySelectorAll('select:not([data-qs-enhanced="1"])').forEach(enhanceOne)
}

export function initCustomSelects() {
  enhanceSelects(document)
  const mo = new MutationObserver((mutations) => {
    if (activePortal && !activePortal.wrap.isConnected) closeActiveMenu(false)
    for (const m of mutations) {
      for (const node of m.addedNodes) {
        if (node.nodeType !== 1) continue
        if (node.tagName === 'SELECT') enhanceOne(node)
        else if (node.querySelector && node.querySelector('select')) enhanceSelects(node)
      }
    }
  })
  mo.observe(document.body, { childList: true, subtree: true })
}
