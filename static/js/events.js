/** Hash 路由与全局 DOM 事件委托（输入、快捷键、拖拽、点击与离开守卫）。 */

import { $, all, app, modal } from './dom.js'
import { S, actions, byId, done, loadResumePoint, ordered } from './state.js'
import { askConfirm, askPrompt, clearEvEditState, close, confirmDiscardEvEdit, isEvEditDirty, restoreEvEditFocus, toast } from './ui.js'
import { api, save } from './api.js'
import { cases, create, header, renderCaseListBody } from './cases.js'
import { activeSelectedIds, closeMovePop, openOrgPlanModal, performCategoryMove, pickNextActiveDoc, redrawSideOnly, renderMovePop, reorderMergeQueue, updateMergeModalBody, updateOrgPlanSummary, visibleOrderedDocs } from './directory.js'
import { handleManageChange, handleManageInput, handleManageKeydown, reorderManagePage } from './manage.js'
import { draw, locate, popup, select } from './viewer.js'
import { emptyIssuePreview } from './issues.js'

export async function route() {
  close(true)
  $('#pending-drawer-wrap')?.remove()
  S.pendingDrawerOpen = false
  S.workspace = 'reading'
  S.files = []
  S.c = null
  S.d = null
  S.collapsed.clear()
  S.orgMode = false
  S.orgSelected.clear()
  S.orgLastPicked = null
  S.dirQuery = ''
  S.dirFilter = 'all'
  S.ignoredCollapsed = true
  S.orgPlan = null
  S.orgEngine = 'rules'
  S.orgDesensitize = true
  S.orgAuthorized = false
  S.expandedOrgMerges.clear()
  S.orgChecks.clear()
  S.orgChecksPlanId = ''
  S.undoAction = null
  S.returnContext = null
  S.pendingNav = null
  S.pendingDrawerOpen = false
  S.showLedger = false
  S.outboundPreview = null
  closeMovePop()
  const [id, startAt, startParam] = location.hash.slice(1).split('/')
  if (S.issueCaseId !== id) {
    S.issueCaseId = id
    S.issueTab = 'table'
    S.issueFilter = S.covLayerFilter = 'all'
    S.issueData = null
    S.issueRefStore = []
    S.issuePreview = emptyIssuePreview()
  }
  if (id === 'new') return create()
  if (id === 'cases') return cases()
  if (!id) {
    // 有案件时默认进入「案件」，空库才默认打开「新建」
    const list = await api('list')
    S.caseList = list
    if (list.length) {
      history.replaceState(null, '', '#cases')
      S.lastHash = '#cases'
      return cases(list)
    }
    return create()
  }
  if (!/^[\da-f]{32}$/.test(id)) return create()
  header()
  app.innerHTML = '<div class="create line"><i class="spin"></i>正在打开案卷…</div>'
  S.c = await api(id)
  const saved = !startAt ? loadResumePoint(id) : null
  let resumeDoc = null
  let resumePage = 0
  if (saved?.src && Array.isArray(saved.src) && saved.src.length >= 2) {
    for (const d of S.c.docs || []) {
      if (d.ignored) continue
      const pIdx = (d.refs || []).findIndex((r) => Array.isArray(r) && String(r[0]) === String(saved.src[0]) && Number(r[1]) === Number(saved.src[1]))
      if (pIdx >= 0) {
        resumeDoc = d
        resumePage = pIdx
        break
      }
    }
  }
  if (!resumeDoc && saved?.docId) {
    const d = byId(saved.docId)
    if (d && !d.ignored) {
      resumeDoc = d
      resumePage = Math.min(Math.max(0, Number(saved.page) || 0), Math.max(0, (d.pages || 1) - 1))
    }
  }
  if (resumeDoc) {
    select(resumeDoc, resumePage, saved.tab || 0)
  } else {
    select(byId(startAt) || ordered().find((x) => !done(x)) || ordered()[0] || S.c.docs[0])
  }
  draw()
  if (startAt === 'checks') actions.audit()
  if (startAt === 'diff' && S.c.reorg_diff) actions.diff()
  if (startAt === 'facts') actions.facts()
  if (startAt === 'issues') actions.issues()
  if (startAt === 'deliverables') actions.deliverables()
  if (startAt === 'orgplan') actions.orgplan(startParam || '')
}

const _desktopBridge = () => window.webkit?.messageHandlers?.folioWindow
let _topRegionRaf = 0
const _syncDesktopTopRegion = () => {
  const bridge = _desktopBridge()
  if (!bridge) return
  if (_topRegionRaf) return
  _topRegionRaf = requestAnimationFrame(() => {
    _topRegionRaf = 0
    const top = $('#top')
    const h = top ? top.getBoundingClientRect().height : 52
    const modalOpen = Boolean(document.querySelector('dialog[open]'))
    const rects = []
    if (top && !modalOpen) {
      for (const el of top.querySelectorAll('a, button, summary, input, select, textarea, .top-more-menu')) {
        const r = el.getBoundingClientRect()
        if (r.width > 0 && r.height > 0) {
          rects.push([r.left - 2, r.top - 2, r.width + 4, r.height + 4])
        }
      }
    }
    bridge.postMessage({ type: 'topRegion', height: h, modalOpen, rects })
  })
}
if (_desktopBridge()) {
  const topEl = $('#top')
  if (topEl) {
    new MutationObserver(_syncDesktopTopRegion).observe(topEl, { childList: true, subtree: true, attributes: true })
    if (typeof ResizeObserver !== 'undefined') new ResizeObserver(_syncDesktopTopRegion).observe(topEl)
  }
  const dlgEl = $('#dialog')
  if (dlgEl) {
    new MutationObserver(_syncDesktopTopRegion).observe(dlgEl, { attributes: true, attributeFilter: ['open'] })
  }
  window.addEventListener('resize', _syncDesktopTopRegion)
  window.addEventListener('hashchange', _syncDesktopTopRegion)
  _syncDesktopTopRegion()
}

document.addEventListener('input', (e) => {
  if (e.target.id === 'caseSearch') {
    S.caseQuery = e.target.value
    renderCaseListBody()
    return
  }
  if (e.target.id === 'dirSearch') {
    S.dirQuery = e.target.value
    redrawSideOnly()
    return
  }
  if (e.target.id === 'moveCatInput' && S.movePop) {
    S.movePop.query = e.target.value
    renderMovePop(true)
    return
  }
  if (handleManageInput(e.target)) return
  if (e.target.id === 'mergeSearch' && S.mergeDraft) {
    S.mergeDraft.query = e.target.value
    updateMergeModalBody()
    return
  }
  if (e.target.id === 'mergeTitle' && S.mergeDraft) {
    S.mergeDraft.title = e.target.value
    S.mergeDraft.titleEdited = true
    return
  }
  if (e.target.id === 'mergeNewCat' && S.mergeDraft) {
    S.mergeDraft.newCategory = e.target.value
    return
  }
  if (e.target.id !== 'q') return
  let count = 0
  for (const el of all('.lineText')) {
    el.hidden = !el.textContent.toLowerCase().includes(e.target.value.trim().toLowerCase())
    if (!el.hidden) count++
  }
  $('#noresult').hidden = !!count
})

document.addEventListener('change', (e) => {
  if (handleManageChange(e.target)) return
  if (e.target.id === 'mergeCatFilter' && S.mergeDraft) {
    S.mergeDraft.catFilter = e.target.value || '__all__'
    updateMergeModalBody()
    return
  }
  if (e.target.id === 'mergeCat' && S.mergeDraft) {
    S.mergeDraft.category = e.target.value
    return
  }
  if (e.target.id === 'orgEngineSel') {
    S.orgEngine = e.target.value
    const engInfo = (S.c?.organizer_engines || []).find((x) => x.id === S.orgEngine)
    S.orgDesensitize = Boolean(engInfo?.desensitize_default)
    S.orgAuthorized = false
    openOrgPlanModal()
    return
  }
  if (e.target.id === 'orgDesens') {
    S.orgDesensitize = e.target.checked
    S.orgAuthorized = false // 切换脱敏策略须重新确认授权
    const authEl = $('#orgAuth')
    if (authEl) authEl.checked = false
    const runBtn = $('[data-do="runorgplan"]')
    if (runBtn) runBtn.disabled = true
    return
  }
  if (e.target.id === 'orgAuth') {
    S.orgAuthorized = e.target.checked
    const runBtn = $('[data-do="runorgplan"]')
    if (runBtn) runBtn.disabled = !S.orgAuthorized
    return
  }
  if (e.target.classList?.contains('op-chk')) {
    S.orgChecks.set(`${e.target.dataset.kind}:${e.target.dataset.idx}`, Boolean(e.target.checked))
    updateOrgPlanSummary()
  }
})

document.addEventListener('keydown', (e) => {
  if (handleManageKeydown(e)) return
  if (e.key === 'Escape' && S.pendingDrawerOpen && !modal.open) {
    actions.closepending()
    return
  }
  if (e.key === 'Escape' && S.movePop) {
    closeMovePop()
    return
  }
  if (e.key === 'Enter' && !e.isComposing && e.target.id === 'moveCatInput' && S.movePop) {
    e.preventDefault()
    const firstBtn = $('#move-pop .move-opt')
    if (firstBtn) firstBtn.click()
  }
})

const SIDE_W_KEY = 'folio:side-w'
try {
  const savedW = Number(localStorage.getItem(SIDE_W_KEY))
  if (savedW >= 200 && savedW <= 440) {
    document.documentElement.style.setProperty('--side-w', savedW + 'px')
  }
} catch {}

let sideResizing = false

document.addEventListener('pointerdown', (e) => {
  if (e.target.closest('.side-resizer')) {
    e.preventDefault()
    sideResizing = true
    document.body.classList.add('is-resizing-side')
    return
  }
  if (S.movePop && !e.target.closest('#move-pop') && !e.target.closest('[data-do^="popmove:"]')) {
    closeMovePop()
  }
})

document.addEventListener('pointermove', (e) => {
  if (!sideResizing) return
  const maxW = Math.min(440, Math.max(240, Math.floor(innerWidth * 0.38)))
  const w = Math.round(Math.max(200, Math.min(maxW, e.clientX)))
  document.documentElement.style.setProperty('--side-w', w + 'px')
})

function endSideResize() {
  if (!sideResizing) return
  sideResizing = false
  document.body.classList.remove('is-resizing-side')
  const raw = document.documentElement.style.getPropertyValue('--side-w')
  const w = parseInt(raw, 10)
  if (w >= 200 && w <= 440) {
    try {
      localStorage.setItem(SIDE_W_KEY, String(w))
    } catch {}
  }
}

document.addEventListener('pointerup', endSideResize)
document.addEventListener('pointercancel', endSideResize)

document.addEventListener('dblclick', (e) => {
  const thumb = e.target.closest('.mg-page-thumb-wrap')
  if (thumb && S.manageDraft) {
    const card = thumb.closest('.mg-page-card[data-mg-page]')
    if (card) {
      e.preventDefault()
      actions.mgzoom(card.dataset.mgPage)
      return
    }
  }
  if (!e.target.closest('.side-resizer')) return
  document.documentElement.style.removeProperty('--side-w')
  try {
    localStorage.removeItem(SIDE_W_KEY)
  } catch {}
})

let mergeDragIdx = null
let manageDragPage = null

document.addEventListener('dragstart', (e) => {
  const mgCard = e.target.closest('.mg-page-card[data-mg-page]')
  if (mgCard && S.manageDraft) {
    manageDragPage = Number(mgCard.dataset.mgPage)
    e.dataTransfer.effectAllowed = 'move'
    try {
      e.dataTransfer.setData('text/plain', String(manageDragPage))
    } catch {}
    mgCard.classList.add('is-dragging')
    return
  }
  const mItem = e.target.closest('.merge-item[data-midx]')
  if (mItem && S.mergeDraft) {
    mergeDragIdx = Number(mItem.dataset.midx)
    e.dataTransfer.effectAllowed = 'move'
    try {
      e.dataTransfer.setData('text/plain', String(mergeDragIdx))
    } catch {}
    mItem.classList.add('is-dragging')
    return
  }
  const row = e.target.closest('.file[data-doc-id]')
  if (!row || !S.c) return
  const did = row.dataset.docId
  S.dragDocIds = S.orgMode && S.orgSelected.has(did) ? activeSelectedIds() : [did]
  e.dataTransfer.effectAllowed = 'move'
  try {
    e.dataTransfer.setData('application/x-folio-docs', JSON.stringify(S.dragDocIds))
  } catch {}
  $('aside')?.classList.add('dragging')
})

document.addEventListener('dragend', () => {
  if (manageDragPage !== null) {
    manageDragPage = null
    all('.mg-page-card.is-dragging, .mg-page-card.drop-before, .mg-page-card.drop-after').forEach((el) =>
      el.classList.remove('is-dragging', 'drop-before', 'drop-after'),
    )
  }
  if (mergeDragIdx !== null) {
    mergeDragIdx = null
    all('.merge-item.is-dragging, .merge-item.drop-before, .merge-item.drop-after').forEach((el) =>
      el.classList.remove('is-dragging', 'drop-before', 'drop-after'),
    )
  }
  S.dragDocIds = null
  $('aside')?.classList.remove('dragging')
  all('.drop-over').forEach((el) => el.classList.remove('drop-over'))
})

document.addEventListener('dragover', (e) => {
  if (manageDragPage !== null) {
    const mgCard = e.target.closest('.mg-page-card[data-mg-page]')
    all('.mg-page-card.drop-before, .mg-page-card.drop-after').forEach((el) => {
      if (el !== mgCard) el.classList.remove('drop-before', 'drop-after')
    })
    if (!mgCard) return
    e.preventDefault()
    e.dataTransfer.dropEffect = 'move'
    const rect = mgCard.getBoundingClientRect()
    const after = e.clientX > rect.left + rect.width / 2
    mgCard.classList.toggle('drop-before', !after)
    mgCard.classList.toggle('drop-after', after)
    return
  }
  if (mergeDragIdx !== null) {
    const mItem = e.target.closest('.merge-item[data-midx]')
    all('.merge-item.drop-before, .merge-item.drop-after').forEach((el) => {
      if (el !== mItem) el.classList.remove('drop-before', 'drop-after')
    })
    if (!mItem) return
    e.preventDefault()
    e.dataTransfer.dropEffect = 'move'
    const rect = mItem.getBoundingClientRect()
    const after = e.clientY > rect.top + rect.height / 2
    mItem.classList.toggle('drop-before', !after)
    mItem.classList.toggle('drop-after', after)
    return
  }
  if (!S.dragDocIds) return
  const zone = e.target.closest('[data-drop-cat],[data-drop-new],[data-drop-ignore]')
  all('.drop-over').forEach((el) => {
    if (el !== zone) el.classList.remove('drop-over')
  })
  if (!zone) return
  e.preventDefault()
  e.dataTransfer.dropEffect = 'move'
  zone.classList.add('drop-over')
})

document.addEventListener('drop', async (e) => {
  if (manageDragPage !== null) {
    const fromPage = manageDragPage
    manageDragPage = null
    const mgCard = e.target.closest('.mg-page-card[data-mg-page]')
    all('.mg-page-card.is-dragging, .mg-page-card.drop-before, .mg-page-card.drop-after').forEach((el) =>
      el.classList.remove('is-dragging', 'drop-before', 'drop-after'),
    )
    if (!mgCard || !S.manageDraft) return
    e.preventDefault()
    const rect = mgCard.getBoundingClientRect()
    const after = e.clientX > rect.left + rect.width / 2
    reorderManagePage(fromPage, Number(mgCard.dataset.mgPage), after)
    return
  }
  if (mergeDragIdx !== null) {
    const fromIdx = mergeDragIdx
    mergeDragIdx = null
    const mItem = e.target.closest('.merge-item[data-midx]')
    all('.merge-item.is-dragging, .merge-item.drop-before, .merge-item.drop-after').forEach((el) =>
      el.classList.remove('is-dragging', 'drop-before', 'drop-after'),
    )
    if (!mItem || !S.mergeDraft) return
    e.preventDefault()
    const rect = mItem.getBoundingClientRect()
    const targetIdx = Number(mItem.dataset.midx) + (e.clientY > rect.top + rect.height / 2 ? 1 : 0)
    reorderMergeQueue(fromIdx, targetIdx)
    return
  }
  if (!S.dragDocIds) return
  const ids = [...S.dragDocIds].filter((id) => byId(id))
  S.dragDocIds = null
  $('aside')?.classList.remove('dragging')
  all('.drop-over').forEach((el) => el.classList.remove('drop-over'))
  const zone = e.target.closest('[data-drop-cat],[data-drop-new],[data-drop-ignore]')
  if (!zone || !ids.length) return
  e.preventDefault()
  if (
    $('.inline') &&
    !(await askConfirm('当前有未保存的行内修改，放弃并移动材料吗？', {
      title: '放弃未保存的修改',
      okText: '放弃并移动',
      danger: true,
    }))
  )
    return
  if (zone.dataset.dropIgnore) {
    const visSet = new Set(visibleOrderedDocs().map((x) => x.id))
    const hidden = ids.filter((id) => !visSet.has(id))
    if (hidden.length) {
      if (
        !(await askConfirm(
          `本次拖入包含 ${hidden.length} 份筛选或折叠隐藏中的已选材料（共 ${ids.length} 份）。\n确认全部忽略吗？`,
          { title: '忽略所选材料', okText: `忽略全部 ${ids.length} 份`, danger: true },
        ))
      ) {
        return
      }
    }
    const curAffected = ids.includes(S.d?.id)
    const nextDoc = curAffected ? pickNextActiveDoc(ids) : null
    const originCid = S.c.id
    for (const id of ids) S.orgSelected.delete(id)
    await save('ignore', { docs: ids, ignored: true, reason: '拖入已忽略区' }, () => {
      if (S.orgMode) {
        S.orgSelected.clear()
        S.orgMode = false
      }
      if (curAffected && nextDoc && byId(nextDoc.id)) select(byId(nextDoc.id))
      draw(!curAffected)
      toast(`已忽略 ${ids.length} 份材料`, async () => {
        if (!S.c || S.c.id !== originCid) return
        S.c = await api(S.c.id + '/reading', JSON.stringify({ op: 'ignore', docs: ids, ignored: false }))
        const target = byId(S.d?.id) || ordered()[0] || S.c.docs[0]
        if (target) {
          S.d = target
          S.page = Math.min(S.page, Math.max(0, S.d.pages - 1))
        }
        draw(true)
        toast('已撤销忽略')
      })
    })
    return
  }
  let targetCat = zone.dataset.dropCat || ''
  let isNew = false
  if (zone.dataset.dropNew) {
    const name = await askPrompt('请输入新建分类名称（1–24 字）。', '', {
      title: '新建分类并移入',
      okText: '创建并移入',
      maxLength: 24,
    })
    if (!name || !name.trim()) return
    targetCat = name.trim()
    isNew = true
  }
  if (!targetCat) return
  await performCategoryMove(ids, targetCat, isNew)
})

document.addEventListener('mouseup', (e) => {
  const el = e.target.closest('.lineText')
  if (!el || !e.target.closest('.prose')) return
  const sel = window.getSelection()
  if (!sel || !sel.rangeCount || !sel.toString().trim()) return
  const rect = sel.getRangeAt(0).getBoundingClientRect()
  if (!rect.width && !rect.height) return
  const s = S.d.spans.find((x) => x.id === el.dataset.id)
  if (!s) return
  locate(s)
  popup({ page: S.page, box: s.box, quote: sel.toString().slice(0, 6000) }, rect)
})

document.addEventListener('click', async (e) => {
  const inMore = e.target.closest('details.top-more')
  if (inMore && e.target.closest('a, [data-do]')) inMore.open = false
  const b = e.target.closest('[data-do]')
  if (!b || S.submitting) return
  const [action, ...args] = b.dataset.do.split(':')
  if (action === 'line' && S.selection) return
  if (isEvEditDirty() && action === 'dldeliv') {
    toast('请先保存或取消证据组修订，再导出。')
    return
  }
  if (isEvEditDirty() && action !== 'saveev') {
    const pane = $('#workspace-deliverables')
    const scrollTop = pane ? pane.scrollTop : 0
    if (!(await confirmDiscardEvEdit())) {
      restoreEvEditFocus(null, scrollTop)
      return
    }
    clearEvEditState()
  }
  if ($('.inline') && !['saveitem', 'fix', 'cancel', 'plus', 'minus', 'fit', 'rotate'].includes(action)) {
    if (
      !(await askConfirm('放弃本次未保存的修改吗？', {
        title: '放弃未保存的修改',
        okText: '放弃修改',
        cancelText: '继续编辑',
        danger: true,
      }))
    )
      return
    draw(true)
  }
  S.submitting = true
  try {
    if (action === 'togglesel' || action === 'popmove' || action === 'domove' || action === 'mtoggle' || action === 'mgpick') await actions[action](args[0], e)
    else await actions[action](...args)
  } catch (err) {
    toast(err.message)
  } finally {
    S.submitting = false
  }
})

window.onhashchange = async () => {
  if (isEvEditDirty()) {
    const targetHash = location.hash
    const activeEl = document.activeElement
    const pane = $('#workspace-deliverables')
    const scrollTop = pane ? pane.scrollTop : 0
    history.replaceState(null, '', S.lastHash || '#')
    if (!(await confirmDiscardEvEdit())) {
      restoreEvEditFocus(activeEl, scrollTop)
      return
    }
    clearEvEditState()
    history.replaceState(null, '', targetHash)
  }
  S.lastHash = location.hash
  route().catch((e) => toast(e.message))
}

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && S.pendingDrawerOpen && !modal.open && !$('#qs-alert-dialog[open]')) {
    e.preventDefault()
    actions.closepending()
  }
})

window.onbeforeunload = (e) => {
  if ($('.inline') || S.files.length || $('#memo') || isEvEditDirty()) {
    e.preventDefault()
    e.returnValue = true
  }
}
