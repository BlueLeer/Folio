/** 单材料宽屏整理工作台：单页预览与属性编辑 + 多页可视化切分、抽页、抽出忽略、拖拽调序与高清大图预览。 */

import { $, all, btn, esc, ib, icon, modal } from './dom.js'
import { S, actions, activeDocs, byId, ordered, pageRotation } from './state.js'
import { askConfirm, close, dialog, toast } from './ui.js'
import { save } from './api.js'
import { draw, select } from './viewer.js'

function baseTitleOf(raw) {
  return String(raw || '')
    .trim()
    .replace(/（\d{2,}）$/, '')
    .replace(/（[上下]）$/, '')
}

function pageSourceInfo(doc, p) {
  const ref = doc?.refs?.[p]
  if (!ref) return { filename: doc?.filename || '', srcPage: p + 1 }
  const src = (S.c?.sources || []).find((s) => s.id === ref[0])
  return { filename: src?.filename || ref[0], srcPage: (ref[1] ?? 0) + 1 }
}

export function formatPageRanges(pages) {
  if (!pages || !pages.length) return ''
  const runs = []
  let start = pages[0],
    prev = pages[0]
  for (let i = 1; i < pages.length; i++) {
    const cur = pages[i]
    if (cur === prev + 1) {
      prev = cur
    } else {
      runs.push(start === prev ? `${start + 1}` : `${start + 1}–${prev + 1}`)
      start = prev = cur
    }
  }
  runs.push(start === prev ? `${start + 1}` : `${start + 1}–${prev + 1}`)
  return `原第 ${runs.join('、')} 页`
}

function draftSnapshot(draft) {
  return JSON.stringify({
    groups: draft.groups.map((g) => ({ ...g, pages: [...g.pages] })),
    retainKey: draft.retainKey,
    nextKeySeq: draft.nextKeySeq,
    activeGroupKey: draft.activeGroupKey,
  })
}

function pushUndo(draft) {
  draft.undoStack.push(draftSnapshot(draft))
  if (draft.undoStack.length > 40) draft.undoStack.shift()
  draft.redoStack = []
}

function restoreSnap(draft, raw) {
  const snap = JSON.parse(raw)
  draft.groups = snap.groups
  draft.retainKey = snap.retainKey
  draft.nextKeySeq = snap.nextKeySeq
  draft.activeGroupKey = snap.activeGroupKey
  draft.selectedPages.clear()
}

function flatPagesOrder(draft) {
  return draft.groups.flatMap((g) => g.pages)
}

function findGroupByPage(draft, p) {
  for (let gi = 0; gi < draft.groups.length; gi++) {
    const li = draft.groups[gi].pages.indexOf(p)
    if (li >= 0) return { gi, li, group: draft.groups[gi] }
  }
  return null
}

function autoNextGroupTitle(draft, doc) {
  const base = baseTitleOf(draft.groups[0]?.title || doc.title) || doc.title
  const activeCnt = draft.groups.filter((g) => !g.ignored).length
  const num = String(activeCnt + 1).padStart(2, '0')
  return `${base}（${num}）`
}

function isStructuralChange(draft, doc) {
  if (!draft || !doc) return false
  if (draft.groups.length !== 1) return true
  const g0 = draft.groups[0]
  if (Boolean(g0.ignored) !== Boolean(doc.ignored)) return true
  if (g0.pages.length !== doc.pages) return true
  for (let i = 0; i < doc.pages; i++) {
    if (g0.pages[i] !== i) return true
  }
  return false
}

function isAnyDirty(draft, doc) {
  if (!draft || !doc) return false
  if (isStructuralChange(draft, doc)) return true
  const g0 = draft.groups[0]
  const cat = (g0.newCategory || '').trim() || g0.category
  return (g0.title || '').trim() !== (doc.title || '').trim() || cat !== (doc.category || '')
}

function ensureRetainKey(draft) {
  if (draft.groups.some((g) => g.key === draft.retainKey)) return
  const firstActive = draft.groups.find((g) => !g.ignored) || draft.groups[0]
  draft.retainKey = firstActive ? firstActive.key : ''
}

function groupBadgeLabel(draft, g) {
  if (g.ignored) return '忽略'
  const activeGroups = draft.groups.filter((x) => !x.ignored)
  const idx = activeGroups.indexOf(g)
  return String(idx + 1).padStart(2, '0')
}

export function openManageModal(docId) {
  const doc = byId(docId)
  if (!doc) return toast('未找到对应材料')
  S.manageDraft = {
    docId: doc.id,
    pagesCount: doc.pages,
    mode: 'cut',
    groups: [
      {
        key: 'g0',
        title: doc.title,
        titleEdited: false,
        category: doc.category || '其他材料',
        newCategory: '',
        pages: [...Array(doc.pages).keys()],
        ignored: Boolean(doc.ignored),
      },
    ],
    retainKey: 'g0',
    nextKeySeq: 1,
    activeGroupKey: 'g0',
    selectedPages: new Set(),
    lastPickedPage: null,
    lightboxPage: null,
    lightboxZoom: 100,
    undoStack: [],
    redoStack: [],
  }
  if (doc.pages <= 1) {
    renderSingleManageModal()
  } else {
    renderMultiManageModal()
  }
}

function renderSingleManageModal() {
  const draft = S.manageDraft
  const doc = byId(draft?.docId)
  if (!draft || !doc) return
  const g0 = draft.groups[0]
  const srcInfo = pageSourceInfo(doc, 0)
  const rot = pageRotation(doc, 0)
  const rotStyle = rot ? `style="transform:rotate(${rot}deg)"` : ''

  dialog(
    `<span class="mg-head-title">整理材料<small class="mg-head-sub">${esc(srcInfo.filename)} · 第 ${srcInfo.srcPage} 页</small></span>`,
    `<div class="mg-single-grid">
   <div class="mg-single-preview">
    <button type="button" class="mg-single-img-btn" data-do="mgzoom:0" title="点击放大查看原图">
     <img src="/api/${S.c.id}/page/${doc.id}/0?v=${S.c.version}" alt="${esc(doc.title)}" ${rotStyle}>
     <span class="mg-zoom-chip">${icon('expand', 13)} 放大查看</span>
    </button>
   </div>
   <div class="mg-single-form">
    <label>材料名称<input id="mgTitle_g0" data-mg-title="g0" maxlength="180" value="${esc(g0.title)}"></label>
    <label>所在分类<select id="mgCat_g0" data-mg-cat="g0">${S.c.groups
      .map((g) => `<option value="${esc(g)}" ${g === g0.category ? 'selected' : ''}>${esc(g)}</option>`)
      .join('')}</select></label>
    <label>或新建分类 <small>留空使用上方分类</small><input id="mgNewCat_g0" data-mg-newcat="g0" maxlength="24" placeholder="例如：岗位调整与通知" value="${esc(g0.newCategory || '')}"></label>
    <div class="mg-single-actions">
     ${btn('mgmerge', icon('layers', 14) + '合并多份材料…', 'outline', activeDocs().length <= 1)}
     ${doc.ignored ? btn('unignore:' + doc.id, icon('restore', 14) + '恢复此材料', 'outline') : ''}
    </div>
   </div>
  </div>`,
    `<div class="mg-foot">
   <div class="space"></div>
   <div class="line">
    ${btn('close', '取消', 'outline')}
    <button type="button" id="mgSubmitBtn" data-do="mgsave" class="solid">保存修改</button>
   </div>
  </div>`,
    'manage',
  )
  modal.classList.add('manage-modal', 'is-single')
}

function renderMultiManageModal() {
  const draft = S.manageDraft
  const doc = byId(draft?.docId)
  if (!draft || !doc) return
  const srcCount = new Set(doc.refs.map((r) => r[0])).size
  const headSub = `共 ${doc.pages} 页 · 来自 ${srcCount} 个原始文件`

  dialog(
    `<span class="mg-head-title">整理与拆分材料<small class="mg-head-sub">${esc(headSub)}</small></span>`,
    `<div class="mg-wb">
   <section class="mg-left" aria-label="页面预览与拆分操作">
    <div class="mg-toolbar" id="mgToolbar"></div>
    <div class="mg-pick-bar" id="mgPickBar" hidden></div>
    <div class="mg-canvas" id="mgCanvas"></div>
   </section>
   <section class="mg-right" aria-label="整理结果清单">
    <div class="mg-right-head">
     <div class="line"><h3>整理结果</h3><small id="mgResStat"></small></div>
     ${btn('mgmerge', icon('layers', 13) + '合并其它材料', 'outline tiny', activeDocs().length <= 1)}
    </div>
    <div class="mg-res-list" id="mgResList"></div>
   </section>
  </div>`,
    `<div class="mg-foot">
   <div class="mg-foot-left">
    <div class="line">
     ${btn('mgundo', icon('undo', 13) + '撤销', 'outline tiny', true, '撤销上一步拆分/调序 (⌘Z)')}
     ${btn('mgredo', icon('redo', 13) + '重做', 'outline tiny', true, '重做 (⇧⌘Z)')}
    </div>
    <small id="mgFootSummary" class="mg-foot-note"></small>
   </div>
   <div class="line">
    ${btn('close', '取消', 'outline')}
    <button type="button" id="mgSubmitBtn" data-do="mgsave" class="solid">保存修改</button>
   </div>
  </div>`,
    'manage',
  )
  modal.classList.add('manage-modal', 'is-multi')
  updateMultiManageUI()
}

export function updateMultiManageUI(opts = {}) {
  const draft = S.manageDraft
  const doc = byId(draft?.docId)
  if (!draft || !doc || S.activeModal?.kind !== 'manage' || doc.pages <= 1) return
  const canvasEl = $('#mgCanvas')
  const resListEl = $('#mgResList')
  if (!canvasEl || !resListEl) return

  const prevCanvasScroll = canvasEl.scrollTop
  const prevResScroll = resListEl.scrollTop

  ensureRetainKey(draft)
  const structural = isStructuralChange(draft, doc)
  const activeGroups = draft.groups.filter((g) => !g.ignored)
  const ignoredGroups = draft.groups.filter((g) => g.ignored)
  const activePages = activeGroups.reduce((a, g) => a + g.pages.length, 0)
  const ignoredPages = ignoredGroups.reduce((a, g) => a + g.pages.length, 0)

  // 1) 顶部工具条
  const tbEl = $('#mgToolbar')
  if (tbEl) {
    const canCutCur = S.d?.id === doc.id && S.page > 0 && S.page < doc.pages
    const modeTools =
      draft.mode === 'cut'
        ? `${canCutCur ? btn('mgcutcur', icon('cut', 13) + `从当前第 ${S.page + 1} 页切`, 'outline tiny', false, `在当前阅读的第 ${S.page + 1} 页处切分`) : ''}
           ${btn('mgstep:1', '每页独立', 'outline tiny', false, '将每一页拆为单独一份材料')}
           ${btn('mgstep:2', '每2页一份', 'outline tiny', doc.pages < 3, '每 2 页拆为一份材料')}
           ${btn('mgreset', '重置', 'text tiny', !structural, '恢复为未拆分的原始页序')}`
        : `<small class="mg-mode-tip">点击勾选任意页（支持 Shift 连选），可抽离中间夹页或废页</small>`

    tbEl.innerHTML = `<div class="mg-mode-seg" role="tablist" aria-label="编辑模式">
     <button type="button" data-do="mgmode:cut" class="mg-seg-btn${draft.mode === 'cut' ? ' is-on' : ''}" role="tab" aria-selected="${draft.mode === 'cut'}">${icon('cut', 13)}按页切分</button>
     <button type="button" data-do="mgmode:pick" class="mg-seg-btn${draft.mode === 'pick' ? ' is-on' : ''}" role="tab" aria-selected="${draft.mode === 'pick'}">${icon('check', 13)}勾选抽页</button>
    </div>
    <div class="mg-tb-actions">${modeTools}</div>`
  }

  // 2) 勾选抽页上下文操作条
  const pickBarEl = $('#mgPickBar')
  if (pickBarEl) {
    const selN = draft.selectedPages.size
    const showPickBar = draft.mode === 'pick'
    pickBarEl.hidden = !showPickBar
    if (showPickBar) {
      const allSelected = selN >= draft.pagesCount
      pickBarEl.innerHTML = `<span class="mg-pick-stat">已勾选 <b>${selN}</b> / ${draft.pagesCount} 页</span>
       <div class="line">
        ${btn('mgextract:keep', icon('layers', 13) + '抽为新材料', 'solid tiny', selN === 0 || allSelected, allSelected ? '不能全选全部页面抽离' : '将勾选页面抽为一份新材料，其余页自动接续')}
        ${btn('mgextract:ignore', icon('eyeoff', 13) + '抽出并忽略', 'outline tiny', selN === 0 || allSelected, '将勾选的空白页/无关页单独抽出并标记为已忽略（原件保留）')}
        ${btn('mgpickclear', '清空勾选', 'text tiny', selN === 0)}
       </div>`
    }
  }

  // 3) 左侧按结果分组渲染页面缩略图网格
  const curViewerPage = S.d?.id === doc.id ? S.page : -1
  canvasEl.innerHTML = draft.groups
    .map((g, gi) => {
      const badge = groupBadgeLabel(draft, g)
      const isAct = g.key === draft.activeGroupKey
      const canMergePrev = gi > 0 && Boolean(draft.groups[gi - 1].ignored) === Boolean(g.ignored)
      const headOps = g.ignored
        ? btn('mgmergeback:' + g.key, icon('restore', 12) + '移回主材料', 'text tiny')
        : canMergePrev
          ? btn('mguncut:' + g.key, '取消切分（并回上一份）', 'text tiny')
          : ''
      const cardsHtml = g.pages
        .map((p, li) => {
          const srcInfo = pageSourceInfo(doc, p)
          const rot = pageRotation(doc, p)
          const rotStyle = rot ? `style="transform:rotate(${rot}deg)"` : ''
          const isSel = draft.selectedPages.has(p)
          const isCur = p === curViewerPage
          const canCutHere = draft.mode === 'cut' && !g.ignored && li > 0
          return `<div class="mg-page-card${isSel ? ' is-sel' : ''}${isCur ? ' is-cur' : ''}" draggable="true" data-mg-page="${p}" data-mg-group="${esc(g.key)}">
     <div class="mg-page-thumb-wrap" data-do="${draft.mode === 'pick' ? 'mgpick:' + p : 'mgfocusg:' + g.key}">
      <img src="/api/${S.c.id}/page/${doc.id}/${p}?v=${S.c.version}" alt="原第 ${p + 1} 页" loading="lazy" decoding="async" ${rotStyle}>
      <span class="mg-page-seq">${li + 1}</span>
      ${isCur ? '<span class="mg-cur-dot" title="当前主阅读器正在查看此页">当前页</span>' : ''}
      ${
        draft.mode === 'pick'
          ? `<span class="mg-pick-chk chk${isSel ? ' on' : ''}">${isSel ? icon('check', 11) : ''}</span>`
          : ''
      }
      <button type="button" class="mg-thumb-zoom" data-do="mgzoom:${p}" title="放大查看高清原图（双击也可放大）" aria-label="放大查看第 ${p + 1} 页">${icon('expand', 12)}</button>
      ${
        canCutHere
          ? `<button type="button" class="mg-cut-pill" data-do="mgcut:${p}" title="从原第 ${p + 1} 页起切分为新材料">${icon('cut', 11)}从此页拆</button>`
          : ''
      }
     </div>
     <div class="mg-page-cap" title="${esc(srcInfo.filename)} · 第 ${srcInfo.srcPage} 页">
      <span class="mono">原第 ${p + 1} 页</span>
      <small class="truncate">${esc(srcInfo.filename)}</small>
     </div>
    </div>`
        })
        .join('')

      return `<div class="mg-group-band${isAct ? ' is-active' : ''}${g.ignored ? ' is-ignored' : ''}" data-mg-band="${esc(g.key)}">
    <div class="mg-band-head">
     <div class="line min0">
      <span class="mg-badge${g.ignored ? ' is-ign' : ''}">${esc(badge)}</span>
      <strong class="truncate" data-mg-ltitle="${esc(g.key)}">${esc(g.title)}</strong>
      <small class="mono">${g.pages.length} 页</small>
     </div>
     ${headOps}
    </div>
    <div class="mg-page-grid">${cardsHtml}</div>
   </div>`
    })
    .join('')

  // 4) 右侧结果编辑清单
  const resStatEl = $('#mgResStat')
  if (resStatEl) {
    resStatEl.textContent = ignoredPages
      ? `${activeGroups.length} 份 · ${activePages} 页（忽略 ${ignoredPages} 页）`
      : `${activeGroups.length} 份 · 共 ${activePages} 页`
  }

  resListEl.innerHTML = draft.groups
    .map((g) => {
      const badge = groupBadgeLabel(draft, g)
      const isAct = g.key === draft.activeGroupKey
      const isRetain = g.key === draft.retainKey
      const rangeStr = formatPageRanges(g.pages)
      const canMergeBack = draft.groups.length > 1 && !isRetain
      return `<div class="mg-res-card${isAct ? ' is-active' : ''}${g.ignored ? ' is-ignored' : ''}" data-mg-rcard="${esc(g.key)}">
    <div class="mg-res-top" data-do="mgfocusg:${esc(g.key)}">
     <span class="mg-badge${g.ignored ? ' is-ign' : ''}">${esc(badge)}</span>
     <span class="mg-res-pages truncate" title="${esc(rangeStr)}">${esc(rangeStr)} · <b>${g.pages.length} 页</b></span>
     ${isRetain && draft.groups.length > 1 ? '<span class="mg-retain-tag" title="保留原材料编号">主材料</span>' : ''}
     ${canMergeBack ? btn('mgmergeback:' + g.key, g.ignored ? '移回' : '并回', 'text tiny', false, '将此分组页面合并回主材料') : ''}
    </div>
    <div class="mg-res-fields">
     <input class="mg-res-title" data-mg-title="${esc(g.key)}" maxlength="180" placeholder="输入材料名称…" value="${esc(g.title)}" aria-label="材料名称">
     <div class="mg-res-cat-row">
      <select class="inline-select" data-mg-cat="${esc(g.key)}" aria-label="归入分类">${S.c.groups
        .map((cat) => `<option value="${esc(cat)}" ${cat === g.category ? 'selected' : ''}>${esc(cat)}</option>`)
        .join('')}</select>
      <input class="mg-res-newcat" data-mg-newcat="${esc(g.key)}" maxlength="24" placeholder="或新建分类…" value="${esc(g.newCategory || '')}" aria-label="新建分类">
     </div>
    </div>
   </div>`
    })
    .join('')

  // 5) 底部撤销/重做、页数守恒核对与主按钮
  const undoBtn = $('[data-do="mgundo"]')
  if (undoBtn) undoBtn.disabled = draft.undoStack.length === 0
  const redoBtn = $('[data-do="mgredo"]')
  if (redoBtn) redoBtn.disabled = draft.redoStack.length === 0

  const footSum = $('#mgFootSummary')
  if (footSum) {
    if (!structural) {
      footSum.textContent = `共 ${doc.pages} 页`
    } else if (draft.groups.length === 1) {
      footSum.textContent = `共 ${doc.pages} 页，页序已调整`
    } else {
      footSum.textContent = `共 ${doc.pages} 页，分成 ${activeGroups.length} 份${
        ignoredPages ? `，另有 ${ignoredPages} 页将忽略` : ''
      }`
    }
  }

  const submitBtn = $('#mgSubmitBtn')
  if (submitBtn) {
    if (!structural) submitBtn.textContent = '保存修改'
    else if (draft.groups.length === 1) submitBtn.textContent = '保存新页序'
    else submitBtn.textContent = `确认拆分为 ${draft.groups.length} 份`
  }

  canvasEl.scrollTop = prevCanvasScroll
  resListEl.scrollTop = prevResScroll

  if (opts.scrollToGroup) {
    const band = $(`[data-mg-band="${opts.scrollToGroup}"]`)
    band?.scrollIntoView({ block: 'nearest' })
  }
  if (draft.lightboxPage !== null) renderManageLightbox()
}

export function renderManageLightbox() {
  const draft = S.manageDraft
  const doc = byId(draft?.docId)
  $('#mgLightbox')?.remove()
  if (!draft || !doc || draft.lightboxPage === null) return

  const p = draft.lightboxPage
  const flat = flatPagesOrder(draft)
  const posIdx = flat.indexOf(p)
  const loc = findGroupByPage(draft, p)
  const srcInfo = pageSourceInfo(doc, p)
  const rot = pageRotation(doc, p)
  const zoom = draft.lightboxZoom || 100
  const imgStyle =
    zoom === 100
      ? `max-height:100%;max-width:100%;width:auto;height:auto;${rot ? `transform:rotate(${rot}deg);` : ''}`
      : `width:${zoom}%;max-width:none;height:auto;${rot ? `transform:rotate(${rot}deg);` : ''}`
  const canCut = doc.pages > 1 && loc && !loc.group.ignored && loc.li > 0
  const canUncut =
    doc.pages > 1 &&
    loc &&
    !loc.group.ignored &&
    loc.li === 0 &&
    loc.gi > 0 &&
    !draft.groups[loc.gi - 1].ignored
  const badge = loc ? groupBadgeLabel(draft, loc.group) : '01'

  const lb = document.createElement('div')
  lb.id = 'mgLightbox'
  lb.className = 'mg-lightbox'
  lb.setAttribute('role', 'dialog')
  lb.setAttribute('aria-label', `高清预览 原第 ${p + 1} 页`)
  lb.innerHTML = `<div class="mg-lb-bar">
   <div class="mg-lb-info min0">
    <span class="mg-badge${loc?.group.ignored ? ' is-ign' : ''}">${esc(badge)}</span>
    <strong class="truncate">${esc(loc?.group.title || doc.title)}</strong>
    <small class="mono">原第 ${p + 1} 页 / 共 ${doc.pages} 页 · ${esc(srcInfo.filename)} 第 ${srcInfo.srcPage} 页</small>
   </div>
   <div class="line">
    ${
      canCut
        ? btn('mgcut:' + p, icon('cut', 13) + '从此页另起一份 (S)', 'btn-lime tiny')
        : canUncut
          ? btn('mgcut:' + p, '取消此处切分 (S)', 'outline tiny')
          : ''
    }
    ${btn('mglbz:100', '适屏', zoom === 100 ? 'solid tiny' : 'outline tiny')}
    ${btn('mglbz:150', '150%', zoom === 150 ? 'solid tiny' : 'outline tiny')}
    ${btn('mglbz:200', '200%', zoom === 200 ? 'solid tiny' : 'outline tiny')}
    ${ib('mglbclose', 'close', '关闭预览 (Esc)')}
   </div>
  </div>
  <div class="mg-lb-stage">
   ${doc.pages > 1 ? `<button type="button" class="mg-lb-nav prev" data-do="mglbnav:-1" ${posIdx <= 0 ? 'disabled' : ''} title="上一页 (←)">${icon('left', 22)}</button>` : ''}
   <div class="mg-lb-canvas${zoom === 100 ? ' is-fit' : ''}">
    <img src="/api/${S.c.id}/page/${doc.id}/${p}?v=${S.c.version}" alt="原第 ${p + 1} 页" style="${imgStyle}">
   </div>
   ${doc.pages > 1 ? `<button type="button" class="mg-lb-nav next" data-do="mglbnav:1" ${posIdx < 0 || posIdx >= flat.length - 1 ? 'disabled' : ''} title="下一页 (→)">${icon('right', 22)}</button>` : ''}
  </div>`
  modal.append(lb)
}

export function reorderManagePage(fromPage, toPage, insertAfter) {
  const draft = S.manageDraft
  if (!draft || fromPage === toPage) return
  const src = findGroupByPage(draft, fromPage)
  const dst = findGroupByPage(draft, toPage)
  if (!src || !dst) return
  pushUndo(draft)

  // 从源组移除
  src.group.pages.splice(src.li, 1)
  if (!src.group.pages.length) {
    draft.groups.splice(src.gi, 1)
  }
  ensureRetainKey(draft)

  // 定位目标页的新位置并插入
  const dstNow = findGroupByPage(draft, toPage)
  if (!dstNow) return
  const insIdx = dstNow.li + (insertAfter ? 1 : 0)
  dstNow.group.pages.splice(insIdx, 0, fromPage)
  draft.activeGroupKey = dstNow.group.key
  updateMultiManageUI()
}

export function handleManageInput(target) {
  const draft = S.manageDraft
  if (!draft) return false
  if (target.dataset?.mgTitle) {
    const key = target.dataset.mgTitle
    const g = draft.groups.find((x) => x.key === key)
    if (g) {
      g.title = target.value
      g.titleEdited = true
      const lbl = $(`[data-mg-ltitle="${key}"]`)
      if (lbl) lbl.textContent = target.value || '未命名材料'
    }
    return true
  }
  if (target.dataset?.mgNewcat) {
    const key = target.dataset.mgNewcat
    const g = draft.groups.find((x) => x.key === key)
    if (g) g.newCategory = target.value
    return true
  }
  return false
}

export function handleManageChange(target) {
  const draft = S.manageDraft
  if (!draft) return false
  if (target.dataset?.mgCat) {
    const key = target.dataset.mgCat
    const g = draft.groups.find((x) => x.key === key)
    if (g) g.category = target.value
    return true
  }
  return false
}

export function handleManageKeydown(e) {
  const draft = S.manageDraft
  if (!draft || S.activeModal?.kind !== 'manage') return false
  const tag = e.target?.tagName
  const inInput = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT'

  // Lightbox 快捷键：Esc / ← / → / S
  if (draft.lightboxPage !== null) {
    if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      actions.mglbclose()
      return true
    }
    if (e.key === 'ArrowLeft') {
      e.preventDefault()
      actions.mglbnav('-1')
      return true
    }
    if (e.key === 'ArrowRight') {
      e.preventDefault()
      actions.mglbnav('1')
      return true
    }
    if ((e.key === 's' || e.key === 'S') && !e.metaKey && !e.ctrlKey && !e.altKey) {
      e.preventDefault()
      actions.mgcut(String(draft.lightboxPage))
      return true
    }
    return false
  }

  // 草稿撤销 / 重做（仅非输入框焦点时接管 ⌘Z / ⇧⌘Z）
  if (!inInput && (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z') {
    e.preventDefault()
    if (e.shiftKey) actions.mgredo()
    else actions.mgundo()
    return true
  }
  return false
}

Object.assign(actions, {
  manage: (id) => openManageModal(id),
  split: (id) => openManageModal(id),
  mgmode: (mode) => {
    const draft = S.manageDraft
    if (!draft || (mode !== 'cut' && mode !== 'pick')) return
    draft.mode = mode
    if (mode === 'cut') draft.selectedPages.clear()
    updateMultiManageUI()
  },
  mgfocusg: (key) => {
    const draft = S.manageDraft
    if (!draft) return
    draft.activeGroupKey = key
    all('[data-mg-band]').forEach((el) => el.classList.toggle('is-active', el.dataset.mgBand === key))
    all('[data-mg-rcard]').forEach((el) => el.classList.toggle('is-active', el.dataset.mgRcard === key))
    const band = $(`[data-mg-band="${key}"]`)
    band?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  },
  mgcut: (pageStr) => {
    const draft = S.manageDraft
    const doc = byId(draft?.docId)
    if (!draft || !doc) return
    const p = Number(pageStr)
    const loc = findGroupByPage(draft, p)
    if (!loc || loc.group.ignored) return
    if (loc.li > 0) {
      pushUndo(draft)
      const tailPages = loc.group.pages.slice(loc.li)
      loc.group.pages = loc.group.pages.slice(0, loc.li)
      const ng = {
        key: 'g' + draft.nextKeySeq++,
        title: autoNextGroupTitle(draft, doc),
        titleEdited: false,
        category: loc.group.category,
        newCategory: loc.group.newCategory || '',
        pages: tailPages,
        ignored: false,
      }
      draft.groups.splice(loc.gi + 1, 0, ng)
      draft.activeGroupKey = ng.key
      updateMultiManageUI({ scrollToGroup: ng.key })
    } else if (loc.gi > 0 && !draft.groups[loc.gi - 1].ignored) {
      pushUndo(draft)
      const prev = draft.groups[loc.gi - 1]
      prev.pages.push(...loc.group.pages)
      if (draft.retainKey === loc.group.key) draft.retainKey = prev.key
      draft.groups.splice(loc.gi, 1)
      draft.activeGroupKey = prev.key
      updateMultiManageUI({ scrollToGroup: prev.key })
    }
  },
  mgcutcur: () => {
    const draft = S.manageDraft
    if (!draft || S.d?.id !== draft.docId || S.page <= 0) return
    actions.mgcut(String(S.page))
  },
  mguncut: (key) => {
    const draft = S.manageDraft
    if (!draft) return
    const gi = draft.groups.findIndex((g) => g.key === key)
    if (gi <= 0) return
    const prev = draft.groups[gi - 1]
    const cur = draft.groups[gi]
    if (Boolean(prev.ignored) !== Boolean(cur.ignored)) return
    pushUndo(draft)
    prev.pages.push(...cur.pages)
    if (draft.retainKey === cur.key) draft.retainKey = prev.key
    draft.groups.splice(gi, 1)
    draft.activeGroupKey = prev.key
    updateMultiManageUI({ scrollToGroup: prev.key })
  },
  mgstep: (stepStr) => {
    const draft = S.manageDraft
    const doc = byId(draft?.docId)
    const step = Math.max(1, Number(stepStr) || 1)
    if (!draft || !doc || doc.pages <= step) return
    pushUndo(draft)
    const base = baseTitleOf(draft.groups[0]?.title || doc.title) || doc.title
    const cat = draft.groups[0]?.category || doc.category || '其他材料'
    const newCat = draft.groups[0]?.newCategory || ''
    const allPages = flatPagesOrder(draft)
    const groups = []
    for (let i = 0; i < allPages.length; i += step) {
      const idx = groups.length
      groups.push({
        key: idx === 0 ? 'g0' : 'g' + draft.nextKeySeq++,
        title: idx === 0 ? `${base}（01）` : `${base}（${String(idx + 1).padStart(2, '0')}）`,
        titleEdited: false,
        category: cat,
        newCategory: newCat,
        pages: allPages.slice(i, i + step),
        ignored: false,
      })
    }
    draft.groups = groups
    draft.retainKey = groups[0].key
    draft.activeGroupKey = groups[0].key
    draft.selectedPages.clear()
    updateMultiManageUI()
  },
  mgreset: () => {
    const draft = S.manageDraft
    const doc = byId(draft?.docId)
    if (!draft || !doc || !isStructuralChange(draft, doc)) return
    pushUndo(draft)
    const g0 = draft.groups.find((g) => g.key === draft.retainKey) || draft.groups[0]
    draft.groups = [
      {
        key: 'g0',
        title: g0?.titleEdited ? g0.title : doc.title,
        titleEdited: Boolean(g0?.titleEdited),
        category: g0?.category || doc.category || '其他材料',
        newCategory: g0?.newCategory || '',
        pages: [...Array(doc.pages).keys()],
        ignored: Boolean(doc.ignored),
      },
    ]
    draft.retainKey = 'g0'
    draft.activeGroupKey = 'g0'
    draft.selectedPages.clear()
    updateMultiManageUI()
  },
  mgpick: (pageStr, ev) => {
    const draft = S.manageDraft
    if (!draft) return
    const p = Number(pageStr)
    const flat = flatPagesOrder(draft)
    const already = draft.selectedPages.has(p)
    if (ev?.shiftKey && draft.lastPickedPage !== null && flat.includes(draft.lastPickedPage) && flat.includes(p)) {
      const a = flat.indexOf(draft.lastPickedPage)
      const b = flat.indexOf(p)
      const [lo, hi] = a < b ? [a, b] : [b, a]
      for (const pg of flat.slice(lo, hi + 1)) {
        if (!already) draft.selectedPages.add(pg)
        else draft.selectedPages.delete(pg)
      }
    } else if (already) {
      draft.selectedPages.delete(p)
    } else {
      draft.selectedPages.add(p)
    }
    draft.lastPickedPage = p
    updateMultiManageUI()
  },
  mgpickclear: () => {
    if (!S.manageDraft) return
    S.manageDraft.selectedPages.clear()
    updateMultiManageUI()
  },
  mgextract: (kind) => {
    const draft = S.manageDraft
    const doc = byId(draft?.docId)
    if (!draft || !doc) return
    const sel = draft.selectedPages
    if (!sel.size) return
    if (sel.size >= draft.pagesCount) {
      return toast('已勾选全部页面，无法抽离；如需整体忽略请在目录行操作')
    }
    pushUndo(draft)
    const orderedPicked = flatPagesOrder(draft).filter((p) => sel.has(p))
    for (const g of draft.groups) {
      g.pages = g.pages.filter((p) => !sel.has(p))
    }
    draft.groups = draft.groups.filter((g) => g.pages.length > 0)
    ensureRetainKey(draft)

    let targetKey = ''
    if (kind === 'ignore') {
      const existingIgn = draft.groups.find((g) => g.ignored)
      if (existingIgn) {
        existingIgn.pages.push(...orderedPicked)
        targetKey = existingIgn.key
      } else {
        const ng = {
          key: 'g' + draft.nextKeySeq++,
          title: `${baseTitleOf(doc.title) || doc.title}（抽出忽略页）`,
          titleEdited: false,
          category: doc.category || '其他材料',
          newCategory: '',
          pages: orderedPicked,
          ignored: true,
        }
        draft.groups.push(ng)
        targetKey = ng.key
      }
    } else {
      const ng = {
        key: 'g' + draft.nextKeySeq++,
        title: autoNextGroupTitle(draft, doc),
        titleEdited: false,
        category: doc.category || '其他材料',
        newCategory: '',
        pages: orderedPicked,
        ignored: false,
      }
      const firstIgnIdx = draft.groups.findIndex((g) => g.ignored)
      if (firstIgnIdx >= 0) draft.groups.splice(firstIgnIdx, 0, ng)
      else draft.groups.push(ng)
      targetKey = ng.key
    }
    draft.selectedPages.clear()
    draft.activeGroupKey = targetKey
    updateMultiManageUI({ scrollToGroup: targetKey })
  },
  mgmergeback: (key) => {
    const draft = S.manageDraft
    if (!draft || draft.groups.length <= 1) return
    const idx = draft.groups.findIndex((g) => g.key === key)
    if (idx < 0) return
    const target = draft.groups.find((g) => g.key === draft.retainKey && g.key !== key) || draft.groups.find((g) => g.key !== key)
    if (!target) return
    pushUndo(draft)
    target.pages.push(...draft.groups[idx].pages)
    draft.groups.splice(idx, 1)
    ensureRetainKey(draft)
    draft.activeGroupKey = target.key
    updateMultiManageUI({ scrollToGroup: target.key })
  },
  mgundo: () => {
    const draft = S.manageDraft
    if (!draft || !draft.undoStack.length) return
    draft.redoStack.push(draftSnapshot(draft))
    restoreSnap(draft, draft.undoStack.pop())
    updateMultiManageUI()
  },
  mgredo: () => {
    const draft = S.manageDraft
    if (!draft || !draft.redoStack.length) return
    draft.undoStack.push(draftSnapshot(draft))
    restoreSnap(draft, draft.redoStack.pop())
    updateMultiManageUI()
  },
  mgzoom: (pageStr) => {
    const draft = S.manageDraft
    if (!draft) return
    draft.lightboxPage = Number(pageStr)
    draft.lightboxZoom = 100
    renderManageLightbox()
  },
  mglbclose: () => {
    if (!S.manageDraft) return
    S.manageDraft.lightboxPage = null
    $('#mgLightbox')?.remove()
  },
  mglbz: (z) => {
    if (!S.manageDraft || S.manageDraft.lightboxPage === null) return
    S.manageDraft.lightboxZoom = Number(z) || 100
    renderManageLightbox()
  },
  mglbnav: (deltaStr) => {
    const draft = S.manageDraft
    if (!draft || draft.lightboxPage === null) return
    const flat = flatPagesOrder(draft)
    const cur = flat.indexOf(draft.lightboxPage)
    const next = cur + Number(deltaStr)
    if (next < 0 || next >= flat.length) return
    draft.lightboxPage = flat[next]
    renderManageLightbox()
  },
  mgmerge: async () => {
    const draft = S.manageDraft
    const doc = byId(draft?.docId)
    if (!draft || !doc) return
    if (isAnyDirty(draft, doc)) {
      if (
        !(await askConfirm('当前整理工作台有未保存的修改或拆分草稿，放弃草稿并进入合并吗？', {
          title: '放弃整理草稿',
          okText: '放弃并合并',
          danger: true,
        }))
      )
        return
    }
    actions.merge(doc.id)
  },
  mgsave: async () => {
    const draft = S.manageDraft
    const doc = byId(draft?.docId)
    if (!draft || !doc) return

    // 单页或无结构变动时直接走 meta 或 recompose
    const structural = isStructuralChange(draft, doc)
    if (!structural) {
      const g0 = draft.groups[0]
      const title = (g0.title || '').trim() || doc.title
      const category = (g0.newCategory || '').trim() || g0.category
      await save('meta', { doc: doc.id, title, category }, () => {
        S.manageDraft = null
        S.collapsed.delete(byId(doc.id)?.category)
        draw(true)
        toast('已保存材料信息')
      })
      return
    }

    const groupsPayload = draft.groups.map((g) => ({
      key: g.key,
      title: (g.title || '').trim() || doc.title,
      category: (g.newCategory || '').trim() || g.category,
      pages: [...g.pages],
      ignored: Boolean(g.ignored),
    }))
    const activeCnt = groupsPayload.filter((g) => !g.ignored).length
    const ignCnt = groupsPayload.filter((g) => g.ignored).length
    const targetDocId = doc.id

    await save(
      'recompose',
      { doc: doc.id, retain_key: draft.retainKey, groups: groupsPayload },
      () => {
        S.manageDraft = null
        for (const gp of groupsPayload) {
          if (!gp.ignored && gp.category) S.collapsed.delete(gp.category)
        }
        const nextDoc = byId(targetDocId) || ordered()[0] || S.c.docs[0]
        if (nextDoc) select(nextDoc)
        draw()
        if (groupsPayload.length === 1) {
          toast('已保存新的页面顺序')
        } else {
          toast(
            `已拆分为 ${activeCnt} 份材料${ignCnt ? `（另抽出忽略 ${ignCnt} 份）` : ''}`,
          )
        }
      },
    )
  },
})
