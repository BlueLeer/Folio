/** 弹窗、轻提示、遮罩与证据编辑草稿脏状态追踪。 */

import { $, btn, esc, ib, modal } from './dom.js'
import { S } from './state.js'

export function toast(t, undoFn = null) {
  clearTimeout(S.timer)
  const originCid = S.c?.id || ''
  S.undoAction = typeof undoFn === 'function' ? { cid: originCid, run: undoFn } : null
  const el = $('#toast')
  ;(modal.open ? modal : document.body).append(el)
  if (S.undoAction) {
    el.innerHTML = `<span>${esc(t)}</span>${btn('undo', '撤销', 'toast-undo')}`
  } else {
    el.textContent = t
  }
  S.timer = setTimeout(() => {
    el.textContent = ''
    S.undoAction = null
  }, S.undoAction ? 6500 : 4500)
}

export function readEvEditValues() {
  if (!S.editingEvDoc || !$('#evTitle')) return null
  return {
    gid: S.editingEvDoc,
    title: $('#evTitle')?.value ?? '',
    form: $('#evForm')?.value ?? '',
    purpose: $('#evPurpose')?.value ?? '',
    note: $('#evNote')?.value ?? '',
  }
}

export function captureEvEditBaseline() {
  const cur = readEvEditValues()
  S.evEditBaseline = cur ? { ...cur } : null
}

export function clearEvEditTracking() {
  S.evEditBaseline = null
  S.lastEvEditFocus = null
}

export function clearEvEditState() {
  S.editingEvDoc = ''
  clearEvEditTracking()
}

export function isEvEditDirty() {
  if (S.workspace !== 'deliverables' || !S.editingEvDoc || !S.evEditBaseline || S.evEditBaseline.gid !== S.editingEvDoc)
    return false
  const cur = readEvEditValues()
  if (!cur) return false
  return (
    cur.title !== S.evEditBaseline.title ||
    cur.form !== S.evEditBaseline.form ||
    cur.purpose !== S.evEditBaseline.purpose ||
    cur.note !== S.evEditBaseline.note
  )
}

function getAlertDialog() {
  let el = $('#qs-alert-dialog')
  if (!el) {
    el = document.createElement('dialog')
    el.id = 'qs-alert-dialog'
    el.className = 'qs-alert-dialog'
    document.body.append(el)
  }
  return el
}

export function askConfirm(message, { title = '请确认操作', okText = '确定', cancelText = '取消', danger = false } = {}) {
  return new Promise((resolve) => {
    const dlg = getAlertDialog()
    let settled = false
    const finish = (val) => {
      if (settled) return
      settled = true
      dlg.oncancel = null
      dlg.onclick = null
      dlg.onkeydown = null
      if (dlg.open) dlg.close()
      dlg.innerHTML = ''
      resolve(val)
    }
    const linesHtml = String(message || '')
      .split('\n')
      .map((ln) => `<p>${esc(ln)}</p>`)
      .join('')
    dlg.innerHTML = `<div class="qs-alert-head"><h3>${esc(title)}</h3></div>
      <div class="qs-alert-body">${linesHtml}</div>
      <div class="qs-alert-foot">
        <button type="button" class="outline" data-qs-cancel>${esc(cancelText)}</button>
        <button type="button" class="${danger ? 'solid qs-danger-btn' : 'solid'}" data-qs-ok>${esc(okText)}</button>
      </div>`
    dlg.oncancel = (e) => {
      e.preventDefault()
      finish(false)
    }
    dlg.onclick = (e) => {
      if (e.target === dlg) {
        finish(false)
        return
      }
      if (e.target.closest('[data-qs-ok]')) finish(true)
      else if (e.target.closest('[data-qs-cancel]')) finish(false)
    }
    dlg.onkeydown = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        finish(false)
      }
    }
    if (dlg.open) dlg.close()
    dlg.setAttribute('tabindex', '-1')
    dlg.showModal()
    dlg.focus({ preventScroll: true })
  })
}

export function askPrompt(
  message,
  defaultValue = '',
  { title = '请输入', okText = '确定', cancelText = '取消', placeholder = '', maxLength = 200 } = {},
) {
  return new Promise((resolve) => {
    const dlg = getAlertDialog()
    let settled = false
    const finish = (val) => {
      if (settled) return
      settled = true
      dlg.oncancel = null
      dlg.onclick = null
      dlg.onkeydown = null
      if (dlg.open) dlg.close()
      dlg.innerHTML = ''
      resolve(val)
    }
    dlg.innerHTML = `<div class="qs-alert-head"><h3>${esc(title)}</h3></div>
      <div class="qs-alert-body">
        <p>${esc(message)}</p>
        <input id="qsPromptInput" maxlength="${maxLength}" placeholder="${esc(placeholder)}" value="${esc(defaultValue)}">
      </div>
      <div class="qs-alert-foot">
        <button type="button" class="outline" data-qs-cancel>${esc(cancelText)}</button>
        <button type="button" class="solid" data-qs-ok>${esc(okText)}</button>
      </div>`
    const submit = () => finish(dlg.querySelector('#qsPromptInput')?.value ?? '')
    dlg.oncancel = (e) => {
      e.preventDefault()
      finish(null)
    }
    dlg.onclick = (e) => {
      if (e.target === dlg) {
        finish(null)
        return
      }
      if (e.target.closest('[data-qs-ok]')) submit()
      else if (e.target.closest('[data-qs-cancel]')) finish(null)
    }
    dlg.onkeydown = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        finish(null)
      } else if (e.key === 'Enter' && !e.isComposing) {
        e.preventDefault()
        submit()
      }
    }
    if (dlg.open) dlg.close()
    dlg.showModal()
    const inp = dlg.querySelector('#qsPromptInput')
    if (inp) {
      inp.focus()
      inp.select()
    }
  })
}

export function confirmDiscardEvEdit() {
  return askConfirm('当前证据组有未保存的修订，确定放弃修改并继续吗？', {
    title: '放弃未保存的修订',
    okText: '放弃修改',
    cancelText: '继续编辑',
    danger: true,
  })
}

export function recordEvFocus(el) {
  if (!el || !['evTitle', 'evForm', 'evPurpose', 'evNote'].includes(el.id)) return
  S.lastEvEditFocus = {
    id: el.id,
    start: typeof el.selectionStart === 'number' ? el.selectionStart : null,
    end: typeof el.selectionEnd === 'number' ? el.selectionEnd : null,
  }
}

export function restoreEvEditFocus(fallbackEl, scrollTop) {
  const host = $('#workspace-deliverables') || modal
  if (typeof scrollTop === 'number' && host) host.scrollTop = scrollTop
  const target =
    (S.lastEvEditFocus?.id && $('#' + S.lastEvEditFocus.id)) ||
    (fallbackEl &&
    host?.contains(fallbackEl) &&
    ['evTitle', 'evForm', 'evPurpose', 'evNote'].includes(fallbackEl.id)
      ? fallbackEl
      : null) ||
    $('#evPurpose') ||
    $('#evTitle')
  if (target) {
    try {
      target.focus({ preventScroll: true })
    } catch {
      target.focus()
    }
    if (
      S.lastEvEditFocus &&
      S.lastEvEditFocus.id === target.id &&
      S.lastEvEditFocus.start !== null &&
      typeof target.setSelectionRange === 'function'
    ) {
      try {
        target.setSelectionRange(S.lastEvEditFocus.start, S.lastEvEditFocus.end ?? S.lastEvEditFocus.start)
      } catch {}
    }
  }
  if (typeof scrollTop === 'number' && host) host.scrollTop = scrollTop
}

export function close(resetEdit = false, keepModalKind = '') {
  document.body.append($('#toast'))
  modal.classList.remove('audit', 'wide-modal', 'issues-modal', 'merge-modal', 'manage-modal', 'is-single', 'is-multi')
  if (modal.open) modal.close()
  modal.innerHTML = ''
  S.activeModal = null
  if (keepModalKind !== 'merge') S.mergeDraft = null
  if (keepModalKind !== 'manage') S.manageDraft = null
  S.orgAuthorized = false
  if (resetEdit) clearEvEditState()
}

export function dialog(title, content, footer = '', kind = 'generic', headerExtra = '') {
  close(false, kind)
  S.activeModal = { kind }
  modal.setAttribute('tabindex', '-1')
  modal.innerHTML = `<div class="bar"><h2>${title}</h2><div class="line">${headerExtra}${ib('close', 'close', '关闭')}</div></div>${content}${footer ? `<footer>${footer}</footer>` : ''}`
  modal.showModal()
  // 避免打开弹窗时焦点自动落到右上角「×」关闭按钮出现粗黑圆框
  modal.focus({ preventScroll: true })
}

export function busy(t) {
  close()
  modal.innerHTML = `<div class="line"><div class="spin"></div><h2>${t}</h2></div><p>正在本机处理，完成后会自动打开。</p>`
  modal.showModal()
}

modal.oncancel = (e) => {
  if ($('.spin')) {
    e.preventDefault()
    return
  }
  if (S.pendingDrawerOpen) {
    e.preventDefault()
    S.pendingDrawerOpen = false
    $('#pending-drawer-wrap')?.remove()
    return
  }
  if (S.activeModal?.kind === 'manage' && S.manageDraft && S.manageDraft.lightboxPage !== null) {
    e.preventDefault()
    S.manageDraft.lightboxPage = null
    const lb = $('#mgLightbox')
    if (lb) lb.remove()
    return
  }
  if (isEvEditDirty()) {
    e.preventDefault()
    const activeEl = document.activeElement
    const scrollTop = modal.scrollTop
    confirmDiscardEvEdit().then((ok) => {
      if (ok) {
        clearEvEditState()
        close()
      } else {
        restoreEvEditFocus(activeEl, scrollTop)
      }
    })
    return
  }
  close()
}

document.addEventListener('focusin', (e) => recordEvFocus(e.target))

document.addEventListener('input', (e) => recordEvFocus(e.target))

document.addEventListener('keyup', (e) => recordEvFocus(e.target))

document.addEventListener('mouseup', (e) => recordEvFocus(e.target))
