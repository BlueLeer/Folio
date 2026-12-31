/** 左侧材料目录、批量整理模式、快速移动、合并与智能目录规划弹窗。 */

import { $, all, btn, esc, ib, icon, modal } from './dom.js'
import { S, actions, activeDocs, byId, docProgress, done, ignoredDocs, ordered } from './state.js'
import { askConfirm, askPrompt, busy, close, dialog, toast } from './ui.js'
import { api, save } from './api.js'
import { trackJob } from './jobs.js'
import { draw, select } from './viewer.js'

export function docMatchesDir(x) {
  if (S.dirFilter === 'pending' && done(x)) return false
  if (S.dirFilter === 'doubtful' && !x.doubtful) return false
  const q = S.dirQuery.trim().toLowerCase()
  if (q && !(x.title || '').toLowerCase().includes(q) && !(x.filename || '').toLowerCase().includes(q)) return false
  return true
}

export function visibleOrderedDocs() {
  return ordered().filter((x) => !S.collapsed.has(x.category) && docMatchesDir(x))
}

export function activeSelectedIds() {
  const valid = []
  for (const id of S.orgSelected) {
    const doc = byId(id)
    if (doc && !doc.ignored) valid.push(id)
    else S.orgSelected.delete(id)
  }
  return valid
}

export function dupHintDocIds() {
  const s = new Set()
  for (const a of S.c?.checks || []) {
    const isDup = a.rule_id ? a.rule_id === 'duplicate_photo' : (a.topic || '').startsWith('疑似重复')
    if (!isDup) continue
    const tgs = a.targets || []
    if (tgs.length >= 2) {
      for (const t of tgs.slice(1)) if (t.doc) s.add(t.doc)
    }
  }
  return s
}

export function redrawSideOnly() {
  const aside = $('aside')
  if (!aside) return
  const dirPrev = $('.directory')
  const y = dirPrev?.scrollTop ?? 0
  const x = dirPrev?.scrollLeft ?? 0
  const hadFocus = document.activeElement?.id === 'dirSearch'
  const posSel = hadFocus ? [document.activeElement.selectionStart, document.activeElement.selectionEnd] : null
  aside.outerHTML = side()
  const dir = $('.directory')
  if (dir) {
    dir.scrollTop = y
    dir.scrollLeft = x
  }
  if (hadFocus) {
    const inp = $('#dirSearch')
    if (inp) {
      inp.focus()
      if (posSel && posSel[0] !== null) inp.setSelectionRange(posSel[0], posSel[1])
    }
  }
}

export const side = () => {
  const actList = activeDocs()
  const igList = ignoredDocs()
  const count = actList.filter(done).length
  const keyOnlyCount = actList.filter((x) => docProgress(x).state === 'key_only').length
  const customSet = new Set(S.c.custom_groups || [])
  const dupHints = dupHintDocIds()
  const hasFilter = Boolean(S.dirQuery.trim() || S.dirFilter !== 'all')
  const filterLabels = { all: '全部', pending: '未核', doubtful: '待核' }
  const nextFilter = { all: 'pending', pending: 'doubtful', doubtful: 'all' }[S.dirFilter]
  const selIds = activeSelectedIds()
  const selCount = selIds.length
  const visSet = new Set(visibleOrderedDocs().map((x) => x.id))
  const hiddenSelCount = selIds.filter((id) => !visSet.has(id)).length

  const groupsHtml = S.c.groups
    .map((g, i) => {
      const allInGroup = actList.filter((x) => x.category === g)
      const docs = allInGroup.filter(docMatchesDir)
      const isCustom = customSet.has(g)
      if (!docs.length && (!isCustom || hasFilter)) return ''
      const allSel = docs.length > 0 && docs.every((x) => S.orgSelected.has(x.id))
      const gTools = S.orgMode
        ? docs.length
          ? btn('selgroup:' + i, allSel ? '取消' : '全选', 'g-mini')
          : ''
        : isCustom
          ? `<span class="g-custom-ops">${ib('rencat:' + i, 'edit', '重命名分类')}${!allInGroup.length ? ib('delcat:' + i, 'trash', '删除空分类') : ''}</span>`
          : ''
      return `<div class="group" data-drop-cat="${esc(g)}"><div class="groupHead">${btn(
        'group:' + i,
        icon(S.collapsed.has(g) ? 'right' : 'down', 14) +
          `<span class="truncate">${esc(g)}</span><small>${docs.length}</small>`,
        'groupTitle',
      )}${gTools}</div>
  ${
    S.collapsed.has(g)
      ? ''
      : docs.length
        ? docs
            .map((x) => {
              const checked = S.orgSelected.has(x.id)
              const dupMark = dupHints.has(x.id) ? '<em class="dup-pill" title="疑似重复拍摄">重复</em>' : ''
              if (S.orgMode) {
                return `<div class="file org-row ${checked ? 'picked' : ''} ${x === S.d ? 'active' : ''}" draggable="true" data-doc-id="${esc(x.id)}">
   <button type="button" data-do="togglesel:${esc(x.id)}" class="doc org-doc" title="${esc(x.title)}">
    <span class="chk ${checked ? 'on' : ''}">${checked ? icon('check', 12) : ''}</span>
    <span class="doc-title">${esc(x.title)}</span>${dupMark}<small class="doc-pages">${x.pages}页</small>
   </button></div>`
              }
              const prog = docProgress(x)
              const statusMark = prog.fullDone
                ? `<span class="doc-st is-done" title="整份已核">${icon('check', 11)}整份已核</span>`
                : prog.state === 'key_only'
                  ? `<span class="doc-st is-key-done" title="重点已核，余 ${prog.pendingOther} 条未核">重点已核 · 余${prog.pendingOther}</span>`
                  : ''
              const riskMark = prog.unresolved
                ? `<span class="doc-st is-doubt" title="有 ${prog.unresolved} 条待核或留疑">${icon('doubt', 12)}待核 ${prog.unresolved}</span>`
                : ''
              return `<div class="file ${x === S.d ? 'active' : ''}" draggable="true" data-doc-id="${esc(x.id)}">
   <button type="button" data-do="doc:${esc(x.id)}" class="doc doc-card" title="${esc(x.title)}">
    <span class="doc-top">${icon('doc', 15)}<span class="doc-title">${esc(x.title)}</span></span>
    <span class="doc-sub"><span class="doc-meta"><small class="doc-pages">${x.pages}页</small>${dupMark}${statusMark}${riskMark}</span></span>
   </button>
   <div class="file-ops">${ib('popmove:' + x.id, 'move', '移至分类 / 新建分类')}${ib('quickignore:' + x.id, 'eyeoff', '一键忽略（可撤销）')}${ib('manage:' + x.id, 'more', '整理 ' + x.title)}</div></div>`
            })
            .join('')
        : '<div class="empty-cat-hint">可拖入材料到此分类</div>'
  }</div>`
    })
    .join('')

  const newCatSlot = `<div class="drop-new-cat" data-drop-new="1">${btn('newcat', icon('plus', 14) + '新建分类（或拖入材料）', 'text tiny')}</div>`

  const ignoredSection = `<div class="group ignored-group ${igList.length ? '' : 'empty-ig'}" data-drop-ignore="1">
   <div class="groupHead">${btn(
     'toggleig',
     icon(S.ignoredCollapsed ? 'right' : 'down', 14) +
       `<span class="truncate">已忽略材料</span><small>${igList.length}</small>`,
     'groupTitle ignored-title',
   )}</div>
   ${
     S.ignoredCollapsed || !igList.length
       ? ''
       : igList
           .map(
             (x) => `<div class="file ignored-file ${x === S.d ? 'active' : ''}" data-doc-id="${esc(x.id)}">
    ${btn(
      'doc:' + x.id,
      icon('eyeoff', 15) + `<span class="doc-title">${esc(x.title)}</span>`,
      'doc doc-ignored',
      false,
      (x.title || '') + (x.ignored_reason ? ' · ' + x.ignored_reason : ''),
    )}
    <div class="file-ops always-show">${ib('unignore:' + x.id, 'restore', '恢复至原分类')}</div></div>`,
           )
           .join('')
   }</div>`

  const bottomHtml = S.orgMode
    ? `<div class="progress batch-bar">
   <div class="bar"><span>已选 <b>${selCount}</b> 份${hiddenSelCount ? `<small class="ig-stat">（含隐藏 ${hiddenSelCount}）</small>` : ''}</span>${btn('toggleorg', '退出整理', 'text tiny')}</div>
   <div class="batch-ops">
    ${btn('openmerge', icon('merge', 14) + '合并' + (selCount >= 2 ? `(${selCount})` : ''), 'solid tiny', selCount < 2, '合并所选多份材料')}
    ${btn('popmove:__batch__', icon('move', 14) + '移分类', 'outline tiny', selCount < 1, '批量移动到分类或新建分类')}
    ${btn('batchignore', icon('eyeoff', 14) + '忽略', 'outline tiny', selCount < 1, '批量忽略所选材料')}
   </div></div>`
    : `<div class="progress">${btn('sources', icon('folder') + '原始文件' + icon('right', 14), 'text')}
 <div class="bar"><span>整份已核</span><b>${count} / ${actList.length} 份${keyOnlyCount ? `<small class="ig-stat"> · 重点 ${keyOnlyCount}</small>` : ''}${igList.length ? `<small class="ig-stat"> · 忽略 ${igList.length}</small>` : ''}</b></div><progress value="${count}" max="${Math.max(1, actList.length)}"></progress></div>`

  return `<aside class="${S.orgMode ? 'in-org' : ''}"><div class="bar strip"><h2>材料目录</h2><div class="strip-ops">${ib('orgplan', 'organize', '整理建议')}${btn('toggleorg', icon('checklist', 15), S.orgMode ? 'ib on' : 'ib', false, S.orgMode ? '退出批量整理' : '批量多选整理')}${S.c.demo && S.c.docs.some((x) => x.kind === '退货单') ? '' : ib('append', 'plus', S.c.demo ? '补入模拟退货单' : '补充材料')}</div></div>
 <div class="dir-filter"><div class="dir-search">${icon('search', 14)}<input type="search" id="dirSearch" placeholder="筛选目录…" value="${esc(S.dirQuery)}" aria-label="筛选材料目录"></div>${btn('dirflt:' + nextFilter, filterLabels[S.dirFilter], S.dirFilter === 'all' ? 'plain tiny' : 'outline tiny', false, '切换筛选：全部 / 未核对 / 待核实')}</div>
 <div class="directory">${groupsHtml || '<p class="dir-empty">没有匹配的材料</p>'}${newCatSlot}${ignoredSection}</div>
 ${bottomHtml}<div class="side-resizer" role="separator" aria-orientation="vertical" aria-label="调节材料目录宽度" title="拖拽调节目录宽度（双击恢复默认）"></div></aside>`
}

export function closeMovePop() {
  S.movePop = null
  $('#move-pop')?.remove()
}

export function movePopListHtml() {
  const q = (S.movePop?.query || '').trim()
  const ql = q.toLowerCase()
  const activeCountByCat = new Map()
  for (const x of activeDocs()) activeCountByCat.set(x.category, (activeCountByCat.get(x.category) || 0) + 1)
  const customSet = new Set(S.c.custom_groups || [])
  const sortedGroups = [...S.c.groups].sort((a, b) => {
    const ea = a === q ? 10 : 0
    const eb = b === q ? 10 : 0
    const sa = ea + (customSet.has(a) ? 2 : 0) + (activeCountByCat.get(a) ? 1 : 0)
    const sb = eb + (customSet.has(b) ? 2 : 0) + (activeCountByCat.get(b) ? 1 : 0)
    return sb - sa
  })
  const matched = sortedGroups.filter((g) => !ql || g.toLowerCase().includes(ql))
  const exactExists = S.c.groups.some((g) => g === q)
  const reserved = ['已忽略材料', '已忽略', '全部', '未分类'].includes(q)
  const createHtml =
    q && !exactExists && !reserved
      ? `<button type="button" class="move-opt create-opt" data-do="domove-create">${icon('plus', 14)}创建分类「${esc(q)}」并移入</button>`
      : ''
  const listHtml = matched
    .map((g) => {
      const cnt = activeCountByCat.get(g) || 0
      const tag = customSet.has(g) ? '<em>自定义</em>' : ''
      return `<button type="button" class="move-opt" data-do="domove" data-cat="${esc(g)}"><span class="truncate">${esc(g)}</span>${tag}<small>${cnt}</small></button>`
    })
    .join('')
  return `${createHtml}${listHtml || '<div class="empty-cat-hint">无匹配分类</div>'}`
}

export function renderMovePop(listOnly = false) {
  if (!S.movePop || !S.c) return
  let pop = $('#move-pop')
  if (listOnly && pop && pop.querySelector('.move-pop-list')) {
    pop.querySelector('.move-pop-list').innerHTML = movePopListHtml()
    return
  }
  if (!pop) {
    pop = document.createElement('div')
    pop.id = 'move-pop'
    pop.className = 'move-pop'
    document.body.append(pop)
  }
  pop.innerHTML = `<div class="move-pop-head"><strong>移至分类${S.movePop.docs.length > 1 ? `（${S.movePop.docs.length} 份）` : ''}</strong>${ib('closepop', 'close', '关闭')}</div>
 <input id="moveCatInput" maxlength="24" placeholder="搜索分类，或输入新分类名回车创建…" value="${esc(S.movePop.query || '')}">
 <div class="move-pop-list">${movePopListHtml()}</div>`
  const w = 248,
    h = Math.min(340, pop.offsetHeight || 280)
  const x = Math.max(12, Math.min(innerWidth - w - 12, S.movePop.x))
  const y = Math.max(70, Math.min(innerHeight - h - 12, S.movePop.y))
  pop.style.left = x + 'px'
  pop.style.top = y + 'px'
  const inp = $('#moveCatInput')
  if (inp) {
    inp.focus()
    inp.setSelectionRange(inp.value.length, inp.value.length)
  }
}

export function naturalCmp(a, b) {
  return String(a || '').localeCompare(String(b || ''), 'zh-CN', { numeric: true, sensitivity: 'base' })
}

export function autoMergeTitle(docs) {
  const first = byId(docs[0])
  if (!first) return ''
  return docs.length > 1 ? `${first.title}（共 ${docs.length} 份）` : first.title
}

export function openMergeModal(docIds) {
  const valid = [...new Set((docIds || []).filter((id) => byId(id) && !byId(id).ignored))]
  if (!valid.length) return toast('请先选择有效材料')
  const first = byId(valid[0])
  S.mergeDraft = {
    docs: valid,
    title: autoMergeTitle(valid),
    titleEdited: false,
    category: first.category || '其他材料',
    newCategory: '',
    query: '',
    catFilter: '__all__',
    onlyUnselected: false,
    lastClickedId: null,
  }
  renderMergeModal()
}

export function filteredMergeCandidates() {
  if (!S.mergeDraft) return []
  const selectedSet = new Set(S.mergeDraft.docs)
  const cat = S.mergeDraft.catFilter || '__all__'
  const onlyUnsel = Boolean(S.mergeDraft.onlyUnselected)
  const terms = String(S.mergeDraft.query || '')
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)
  return ordered().filter((x) => {
    if (cat !== '__all__' && x.category !== cat) return false
    if (onlyUnsel && selectedSet.has(x.id)) return false
    if (terms.length) {
      const hay = `${x.title || ''}\n${x.filename || ''}\n${x.category || ''}`.toLowerCase()
      if (!terms.every((t) => hay.includes(t))) return false
    }
    return true
  })
}

export function reorderMergeQueue(fromIdx, toIdx) {
  if (!S.mergeDraft) return
  const arr = S.mergeDraft.docs
  if (fromIdx < 0 || fromIdx >= arr.length || toIdx < 0 || toIdx > arr.length) return
  if (fromIdx === toIdx || fromIdx + 1 === toIdx) return
  const [moved] = arr.splice(fromIdx, 1)
  const insertAt = fromIdx < toIdx ? toIdx - 1 : toIdx
  arr.splice(insertAt, 0, moved)
  updateMergeModalBody()
}

export function updateMergeModalBody(opts = {}) {
  if (!S.mergeDraft || S.activeModal?.kind !== 'merge') return
  const pickerEl = $('#mergePickerList')
  const queueEl = $('#mergeQueueList')
  if (!pickerEl || !queueEl) return

  const prevPickerScroll = pickerEl.scrollTop
  const prevQueueScroll = queueEl.scrollTop

  S.mergeDraft.docs = S.mergeDraft.docs.filter((id) => byId(id) && !byId(id).ignored)
  const docs = S.mergeDraft.docs.map((id) => byId(id)).filter(Boolean)
  if (!S.mergeDraft.titleEdited && docs.length) {
    S.mergeDraft.title = autoMergeTitle(S.mergeDraft.docs)
    const titleInput = $('#mergeTitle')
    if (titleInput && document.activeElement !== titleInput) titleInput.value = S.mergeDraft.title
  }
  const totalPages = docs.reduce((a, x) => a + (x.pages || 1), 0)

  const titleHead = $('#mergeModalTitle')
  if (titleHead) titleHead.textContent = `合并多份材料（已选 ${docs.length} 份 · 共 ${totalPages} 页）`

  const clearQBtn = $('#mergeSearchClear')
  if (clearQBtn) clearQBtn.hidden = !String(S.mergeDraft.query || '').trim()

  const onlyBtn = $('#mergeOnlyUnselBtn')
  if (onlyBtn) {
    onlyBtn.classList.toggle('is-on', Boolean(S.mergeDraft.onlyUnselected))
    onlyBtn.setAttribute('aria-pressed', String(Boolean(S.mergeDraft.onlyUnselected)))
  }

  const allActive = ordered()
  const visible = filteredMergeCandidates()
  const orderMap = new Map(S.mergeDraft.docs.map((id, i) => [id, i]))
  const hasFilter =
    Boolean(String(S.mergeDraft.query || '').trim()) ||
    (S.mergeDraft.catFilter && S.mergeDraft.catFilter !== '__all__') ||
    Boolean(S.mergeDraft.onlyUnselected)

  const pickerStat = $('#mergePickerCount')
  if (pickerStat) {
    pickerStat.textContent = hasFilter ? `匹配 ${visible.length} / ${allActive.length} 份` : `共 ${allActive.length} 份`
  }

  const pickAllBtn = $('#mergePickAllBtn')
  if (pickAllBtn) {
    const unselCount = visible.filter((x) => !orderMap.has(x.id)).length
    if (unselCount > 0) {
      pickAllBtn.textContent = `全选当前 (${unselCount})`
      pickAllBtn.disabled = false
    } else if (visible.length > 0) {
      pickAllBtn.textContent = `移出当前 (${visible.length})`
      pickAllBtn.disabled = false
    } else {
      pickAllBtn.textContent = '全选当前'
      pickAllBtn.disabled = true
    }
  }

  if (visible.length) {
    pickerEl.innerHTML = visible
      .map((x) => {
        const ordIdx = orderMap.has(x.id) ? orderMap.get(x.id) : -1
        const picked = ordIdx >= 0
        return `<button type="button" class="merge-cand${picked ? ' is-picked' : ''}" data-do="mtoggle:${esc(x.id)}" data-doc-id="${esc(x.id)}" aria-pressed="${picked}">
   <span class="chk${picked ? ' on' : ''}" aria-hidden="true">${picked ? icon('check', 12) : ''}</span>
   <img class="merge-cand-thumb" src="/api/${S.c.id}/page/${x.id}/0?v=${S.c.version}" alt="" loading="lazy">
   <span class="merge-cand-meta">
    <strong class="truncate" title="${esc(x.title)}">${esc(x.title)}</strong>
    <small><span class="merge-cat-chip">${esc(x.category)}</span><span class="truncate" title="${esc(x.filename)}">${esc(x.filename)} · ${x.pages} 页</span></small>
   </span>
   ${picked ? `<span class="merge-ord-badge" title="位于合并队列第 ${ordIdx + 1} 位">#${ordIdx + 1}</span>` : `<span class="merge-add-hint" aria-hidden="true">${icon('plus', 14)}</span>`}
  </button>`
      })
      .join('')
  } else {
    pickerEl.innerHTML = `<div class="merge-empty">
   <p>${hasFilter ? '没有符合当前筛选条件的材料' : '当前没有可合并的材料'}</p>
   ${hasFilter ? btn('mresetflt', '重置筛选条件', 'outline tiny') : ''}
  </div>`
  }

  const queueStat = $('#mergeQueueCount')
  if (queueStat) queueStat.textContent = `已选 ${docs.length} 份 · 共 ${totalPages} 页`

  const clearBtn = $('#mergeClearBtn')
  if (clearBtn) clearBtn.disabled = docs.length === 0

  for (const sb of all('[data-do^="msort:"]')) sb.disabled = docs.length < 2

  if (docs.length) {
    const rows = docs
      .map(
        (x, i) => `<div class="merge-item" draggable="true" data-midx="${i}">
   <span class="seq">${i + 1}</span>
   <img class="merge-thumb" src="/api/${S.c.id}/page/${x.id}/0?v=${S.c.version}" alt="" loading="lazy">
   <div class="merge-meta"><strong class="truncate" title="${esc(x.title)}">${esc(x.title)}</strong><small class="truncate">${esc(x.filename)} · ${esc(x.category)} · ${x.pages} 页</small></div>
   <div class="merge-ops">${ib('mup:' + i, 'up', '上移', i === 0)}${ib('mdown:' + i, 'down', '下移', i === docs.length - 1)}${ib('mrem:' + i, 'close', '移出合并列表')}</div></div>`,
      )
      .join('')
    const oneMoreHint =
      docs.length === 1
        ? '<div class="merge-queue-tip">再从左侧勾选至少 1 份材料，即可合并为 1 份文件。</div>'
        : ''
    queueEl.innerHTML = rows + oneMoreHint
  } else {
    queueEl.innerHTML = `<div class="merge-empty">
   <p>尚未选择材料</p>
   <small>请在左侧搜索并勾选至少 2 份需要合并的材料（支持点击多选、Shift 连选及全选当前）。</small>
  </div>`
  }

  const submitBtn = $('#mergeSubmitBtn')
  if (submitBtn) {
    submitBtn.textContent = `确认合并 ${docs.length} 份（${totalPages} 页）`
    submitBtn.disabled = docs.length < 2
  }

  pickerEl.scrollTop = prevPickerScroll
  queueEl.scrollTop = opts.scrollQueueToEnd ? queueEl.scrollHeight : prevQueueScroll
}

export function renderMergeModal() {
  if (!S.mergeDraft) return
  const docs = S.mergeDraft.docs.map((id) => byId(id)).filter(Boolean)
  if (!S.mergeDraft.titleEdited && docs.length) {
    S.mergeDraft.title = autoMergeTitle(S.mergeDraft.docs)
  }
  const totalPages = docs.reduce((a, x) => a + (x.pages || 1), 0)
  const allActive = ordered()
  const catCounts = new Map()
  for (const x of allActive) catCounts.set(x.category, (catCounts.get(x.category) || 0) + 1)
  const catFilterOpts =
    `<option value="__all__">全部分类（${allActive.length}）</option>` +
    S.c.groups
      .filter((g) => catCounts.has(g))
      .map(
        (g) =>
          `<option value="${esc(g)}" ${g === S.mergeDraft.catFilter ? 'selected' : ''}>${esc(g)}（${catCounts.get(g)}）</option>`,
      )
      .join('')

  dialog(
    `<span id="mergeModalTitle">合并多份材料（已选 ${docs.length} 份 · 共 ${totalPages} 页）</span>`,
    `<div class="merge-fields">
   <label>合并后名称<input id="mergeTitle" maxlength="180" value="${esc(S.mergeDraft.title)}"></label>
   <label>归入分类<select id="mergeCat">${S.c.groups.map((g) => `<option ${g === S.mergeDraft.category ? 'selected' : ''}>${esc(g)}</option>`).join('')}</select></label>
   <label>或新建分类 <small>选填</small><input id="mergeNewCat" maxlength="24" placeholder="留空使用上方分类" value="${esc(S.mergeDraft.newCategory || '')}"></label>
  </div>
  <div class="merge-split">
   <section class="merge-pane merge-picker-pane" aria-label="待选材料">
    <div class="merge-pane-head">
     <div class="line"><h3>待选材料</h3><small id="mergePickerCount"></small></div>
     <div class="line"><button type="button" id="mergePickAllBtn" data-do="mpickall" class="outline tiny">全选当前</button></div>
    </div>
    <div class="merge-filter-bar">
     <div class="merge-search">
      ${icon('search', 14)}
      <input id="mergeSearch" type="text" placeholder="搜索标题、文件名或分类（空格分隔多词）…" value="${esc(S.mergeDraft.query || '')}" autocomplete="off">
      <button type="button" id="mergeSearchClear" data-do="mclearq" class="ib merge-clear-btn" title="清空搜索" aria-label="清空搜索" hidden>${icon('close', 13)}</button>
     </div>
     <select id="mergeCatFilter" class="inline-select" aria-label="按分类筛选">${catFilterOpts}</select>
     <button type="button" id="mergeOnlyUnselBtn" data-do="monlyunsel" class="outline tiny merge-unsel-btn" aria-pressed="false" title="只显示尚未加入右侧合并队列的材料">仅看未选</button>
    </div>
    <div class="merge-cand-list" id="mergePickerList"></div>
   </section>
   <section class="merge-pane merge-queue-pane" aria-label="合并顺序">
    <div class="merge-pane-head">
     <div class="line"><h3>合并顺序</h3><small id="mergeQueueCount"></small></div>
     <button type="button" id="mergeClearBtn" data-do="mclear" class="text tiny">清空队列</button>
    </div>
    <div class="merge-sort-bar">
     <small class="merge-order-hint">从第 1 页往后拼接 · 可拖拽调序</small>
     <div class="line">
      ${btn('msort:name', '按文件名', 'outline tiny', docs.length < 2, '按文件名自然排序')}
      ${btn('msort:title', '按标题', 'outline tiny', docs.length < 2, '按标题自然排序')}
      ${btn('msort:rev', '反转', 'outline tiny', docs.length < 2, '反转合并顺序')}
     </div>
    </div>
    <div class="merge-list" id="mergeQueueList"></div>
   </section>
  </div>`,
    `<div class="merge-foot">
   <small class="merge-foot-note">合并后可随时按页拆分，笔记与标注随页保留。</small>
   <div class="line">
    ${btn('close', '取消', 'outline')}
    <button type="button" id="mergeSubmitBtn" data-do="domerge" class="solid" ${docs.length < 2 ? 'disabled' : ''}>确认合并 ${docs.length} 份（${totalPages} 页）</button>
   </div>
  </div>`,
    'merge',
  )
  modal.classList.add('merge-modal')
  updateMergeModalBody()
}

export function syncMergeDraftInputs() {
  if (!S.mergeDraft) return
  if ($('#mergeTitle')) {
    const val = $('#mergeTitle').value
    if (val !== S.mergeDraft.title) S.mergeDraft.titleEdited = true
    S.mergeDraft.title = val
  }
  if ($('#mergeCat')) S.mergeDraft.category = $('#mergeCat').value
  if ($('#mergeNewCat')) S.mergeDraft.newCategory = $('#mergeNewCat').value
}

export function setActiveOrgPlan(plan) {
  S.orgPlan = plan || null
  S.expandedOrgMerges.clear()
  S.orgChecks.clear()
  S.orgChecksPlanId = plan?.plan_id || ''
  if (!plan) return
  ;(plan.merge_proposals || []).forEach((m, i) => S.orgChecks.set(`merge:${i}`, Boolean(m.default_checked)))
  ;(plan.category_proposals || []).forEach((cp, i) => S.orgChecks.set(`cat:${i}`, Boolean(cp.default_checked)))
  ;(plan.move_proposals || []).forEach((mv, i) => S.orgChecks.set(`move:${i}`, Boolean(mv.default_checked)))
  ;(plan.ignore_proposals || []).forEach((ig, i) => S.orgChecks.set(`ignore:${i}`, Boolean(ig.default_checked)))
}

export function orgChkVal(kind, idx, fallback) {
  const k = `${kind}:${idx}`
  return S.orgChecks.has(k) ? S.orgChecks.get(k) : Boolean(fallback)
}

export function openOrgPlanModal() {
  if (S.orgPlan && S.orgChecksPlanId !== (S.orgPlan.plan_id || '')) setActiveOrgPlan(S.orgPlan)
  const engines = S.c.organizer_engines || [
    { id: 'rules', label: '本机规则', available: true, is_external: false, desensitize_default: false, isolation_note: '仅在本机处理' },
  ]
  if (!engines.some((e) => e.id === S.orgEngine && e.available)) {
    S.orgEngine = (engines.find((e) => e.available) || engines[0]).id
  }
  const curEng = engines.find((e) => e.id === S.orgEngine) || engines[0]
  const engOpts = engines
    .map(
      (e) =>
        `<option value="${esc(e.id)}" ${e.id === S.orgEngine ? 'selected' : ''} ${e.available ? '' : 'disabled'}>${esc(e.label)}${e.available ? '' : '（未检测到）'}</option>`,
    )
    .join('')
  const cliNotice = curEng.is_external
    ? `<div class="org-cli-box">
     <small class="org-local-tip">接收方：${esc(curEng.label)} · 发送 ${activeDocs().length} 份有效材料目录摘要（已排除 ${ignoredDocs().length} 份忽略材料）</small>
     <label class="org-desens"><input type="checkbox" id="orgDesens" ${S.orgDesensitize ? 'checked' : ''}> 自动脱敏姓名/证件/手机号/地址/机构名（推荐）</label>
     <label class="org-desens"><input type="checkbox" id="orgAuth" ${S.orgAuthorized ? 'checked' : ''}> 确认本次发送上述目录摘要</label>
    </div>`
    : ''

  let bodyHtml = `<div class="org-toolbar">
   <div class="line"><label class="org-eng-lbl">方式 <select id="orgEngineSel">${engOpts}</select></label>
   ${btn('runorgplan', icon('organize', 14) + (S.orgPlan ? '重新检查' : '生成整理建议'), 'solid', curEng.is_external && !S.orgAuthorized)}</div>
   ${cliNotice}</div>`

  let hasAnyProposal = false
  if (!S.orgPlan) {
    bodyHtml += `<p class="org-none">点击「生成整理建议」，检查多页合并、分类调整与重复材料。</p>`
  } else {
    const p = S.orgPlan
    const isStale = p.case_version !== S.c.version
    const merges = p.merge_proposals || []
    const cats = p.category_proposals || []
    const moves = p.move_proposals || []
    const ignores = p.ignore_proposals || []
    hasAnyProposal = merges.length + cats.length + moves.length + ignores.length > 0
    const checkedCount = p.stats?.active_docs ?? activeDocs().length
    const staleBanner = isStale
      ? '<div class="warn">材料已改动，请重新检查后再应用。</div>'
      : ''
    const warnsHtml = (p.warnings || []).map((w) => `<div class="warn">${esc(w)}</div>`).join('')

    if (!hasAnyProposal) {
      bodyHtml += `${staleBanner}${warnsHtml}<p class="org-none">已检查 ${checkedCount} 份，暂无整理建议。</p>`
    } else {
      const mergeHtml = merges
        .map((m, i) => {
          const expandedAll = S.expandedOrgMerges.has(i)
          const shownDocs = expandedAll ? m.docs : m.docs.slice(0, 8)
          const moreBtn =
            m.docs.length > 8
              ? btn('toggleorgthumbs:' + i, expandedAll ? '收起预览' : `展开全部 ${m.docs.length} 张`, 'text tiny')
              : ''
          return `<label class="org-card ${m.review_note || m.missing_hint ? 'guarded' : ''}"><input type="checkbox" class="op-chk" data-kind="merge" data-idx="${i}" ${orgChkVal('merge', i, m.default_checked) ? 'checked' : ''} ${isStale ? 'disabled' : ''}>
      <div class="org-card-body">
       <div class="bar"><strong>${esc(m.title)}</strong><span class="f-tag">${esc(m.category)} · ${m.docs.length} 份 / ${m.total_pages} 页</span></div>
       <small>${esc(m.reason)}</small>
       ${m.missing_hint ? `<div class="org-miss">${esc(m.missing_hint)}</div>` : ''}
       ${m.review_note ? `<div class="org-guard">${esc(m.review_note)}</div>` : ''}
       <div class="org-thumbs">${shownDocs
         .map((did, k) => `<span class="org-mini-thumb" title="${esc(m.doc_titles?.[k] || did)}"><img src="/api/${S.c.id}/page/${did}/0?v=${S.c.version}" alt="" loading="lazy"><i>${k + 1}</i></span>`)
         .join('')}${moreBtn}</div>
      </div></label>`
        })
        .join('')

      const catMoveItems = [
        ...cats.map(
          (cp, i) => `<label class="org-card ${cp.review_note ? 'guarded' : ''}"><input type="checkbox" class="op-chk" data-kind="cat" data-idx="${i}" ${orgChkVal('cat', i, cp.default_checked) ? 'checked' : ''} ${isStale ? 'disabled' : ''}>
      <div class="org-card-body">
       <div class="bar"><strong>${cp.is_new ? '<em class="new-badge">新建分类</em> ' : ''}${esc(cp.name)}</strong><span class="f-tag">${cp.docs.length} 份</span></div>
       <small>${esc(cp.reason)} · 包含：${esc((cp.doc_titles || cp.docs).slice(0, 4).join('、'))}${cp.docs.length > 4 ? ' 等' : ''}</small>
       ${cp.review_note ? `<div class="org-guard">${esc(cp.review_note)}</div>` : ''}
      </div></label>`,
        ),
        ...moves.map(
          (mv, i) => `<label class="org-card"><input type="checkbox" class="op-chk" data-kind="move" data-idx="${i}" ${orgChkVal('move', i, mv.default_checked) ? 'checked' : ''} ${isStale ? 'disabled' : ''}>
      <div class="org-card-body">
       <div class="bar"><strong>${esc(mv.doc_title)}</strong><span class="f-tag">${esc(mv.from_category)} → ${esc(mv.to_category)}</span></div>
       <small>${esc(mv.reason)}</small>
      </div></label>`,
        ),
      ].join('')

      const kindMap = { duplicate: '疑似重复', low_quality: '疑似空白/低质', irrelevant: '疑似无关' }
      const igHtml = ignores.length
        ? `<div class="line mb6">${btn('igpick:dup', '仅勾严格副本', 'outline tiny', isStale)}${btn('igpick:none', '取消全部勾选', 'outline tiny', isStale)}</div>` +
          ignores
            .map(
              (ig, i) => `<label class="org-card ${ig.guarded ? 'guarded' : ''}"><input type="checkbox" class="op-chk" data-kind="ignore" data-idx="${i}" ${orgChkVal('ignore', i, ig.default_checked) ? 'checked' : ''} ${isStale ? 'disabled' : ''}>
      <img class="merge-thumb" src="/api/${S.c.id}/page/${ig.doc}/0?v=${S.c.version}" alt="" loading="lazy">
      <div class="org-card-body">
       <div class="bar"><strong>${esc(ig.doc_title)}</strong><span class="f-tag ${ig.kind === 'duplicate' ? 'warn' : ''}">${kindMap[ig.kind] || '建议忽略'}</span></div>
       <small>${esc(ig.reason)}${ig.keeper_doc ? `（保留件：${esc(ig.keeper_title || ig.keeper_doc)}）` : ''}</small>
       ${ig.guard_warning ? `<div class="org-guard">${esc(ig.guard_warning)}</div>` : ''}
      </div></label>`,
            )
            .join('')
        : ''

      const sections = [
        merges.length ? `<section><h3>合并多文件 <small>${merges.length} 组</small></h3>${mergeHtml}</section>` : '',
        cats.length + moves.length
          ? `<section><h3>分类调整 <small>${cats.length + moves.length} 项</small></h3>${catMoveItems}</section>`
          : '',
        ignores.length ? `<section><h3>建议忽略 <small>${ignores.length} 份</small></h3>${igHtml}</section>` : '',
      ]
        .filter(Boolean)
        .join('')
      bodyHtml += `${staleBanner}${warnsHtml}<div class="org-sections">${sections}</div>`
    }
  }

  const isStale = Boolean(S.orgPlan && S.orgPlan.case_version !== S.c.version)
  const footer =
    S.orgPlan && hasAnyProposal
      ? `<small id="orgSelSummary"></small>${btn('applyorgplan', isStale ? '重新检查后应用' : '应用已选建议', 'solid', isStale)}`
      : ''
  dialog('整理建议', bodyHtml, footer, 'orgplan')
  modal.classList.add('wide-modal')
  if (S.orgPlan && hasAnyProposal) updateOrgPlanSummary()
}

export function updateOrgPlanSummary() {
  const el = $('#orgSelSummary')
  if (!el) return
  const isStale = Boolean(S.orgPlan && S.orgPlan.case_version !== S.c.version)
  const chks = all('.op-chk:checked')
  const m = chks.filter((x) => x.dataset.kind === 'merge').length
  const cm = chks.filter((x) => x.dataset.kind === 'cat' || x.dataset.kind === 'move').length
  const ig = chks.filter((x) => x.dataset.kind === 'ignore').length
  el.textContent = isStale ? '案卷版本已变化，需重新生成提案' : `已勾选：合并 ${m} 组 · 分类/移动 ${cm} 项 · 忽略 ${ig} 份`
  const applyBtn = $('[data-do="applyorgplan"]')
  if (applyBtn) applyBtn.disabled = isStale || m + cm + ig === 0
}

export function pickNextActiveDoc(excludeIds = []) {
  const ex = new Set(excludeIds)
  const list = ordered()
  const idx = list.findIndex((x) => x.id === S.d?.id)
  const rest = idx >= 0 ? [...list.slice(idx + 1), ...list.slice(0, idx)] : list
  return rest.find((x) => !ex.has(x.id) && !done(x)) || rest.find((x) => !ex.has(x.id)) || S.c.docs[0]
}

export function sources() {
  dialog(
    '原始文件',
    '<p>下载原始文件。拆分、合并和批注不会更改原件。</p>' +
      S.c.sources
        .map(
          (s) =>
            `<a class="original" download href="/api/${S.c.id}/original/${s.id}">${icon('doc')}${esc(s.filename)} <small>${s.pages} 页</small>${icon('download', 15)}</a>`,
        )
        .join(''),
  )
}

export async function performCategoryMove(docs, cat, isNew) {
  const originCid = S.c.id
  const wasExisted = S.c.groups.includes(cat)
  const prevItems = docs.map((id) => {
    const x = byId(id)
    return { doc: id, category: x?.category || '其他材料', manual: Boolean(x?.manual) }
  })
  closeMovePop()
  await save('batch_move', { docs, category: cat, unignore: true }, () => {
    if (S.orgMode) {
      S.orgSelected.clear()
      S.orgMode = false
    }
    draw(true)
    toast(`已移入「${cat}」（${docs.length} 份）`, async () => {
      if (!S.c || S.c.id !== originCid) return
      S.c = await api(
        S.c.id + '/reading',
        JSON.stringify({
          op: 'restore_categories',
          items: prevItems,
          remove_empty_groups: isNew || !wasExisted ? [cat] : [],
        }),
      )
      S.d = byId(S.d?.id) || ordered()[0] || S.c.docs[0]
      draw(true)
      toast('已撤销移动')
    })
  })
}

Object.assign(actions, {
  doc: (id) => {
    select(byId(id))
    draw()
  },
  group: (i) => {
    const g = S.c.groups[i]
    if (S.collapsed.has(g)) S.collapsed.delete(g)
    else S.collapsed.add(g)
    redrawSideOnly()
  },
  toggleig: () => {
    S.ignoredCollapsed = !S.ignoredCollapsed
    redrawSideOnly()
  },
  dirflt: (next) => {
    S.dirFilter = next
    redrawSideOnly()
  },
  toggleorg: () => {
    S.orgMode = !S.orgMode
    S.orgSelected.clear()
    S.orgLastPicked = null
    closeMovePop()
    redrawSideOnly()
  },
  togglesel: (id, ev) => {
    const list = visibleOrderedDocs().map((x) => x.id)
    if (ev?.shiftKey && S.orgLastPicked && list.includes(S.orgLastPicked) && list.includes(id)) {
      const a = list.indexOf(S.orgLastPicked),
        b = list.indexOf(id)
      const [lo, hi] = a < b ? [a, b] : [b, a]
      for (let i = lo; i <= hi; i++) S.orgSelected.add(list[i])
    } else if (S.orgSelected.has(id)) {
      S.orgSelected.delete(id)
    } else {
      S.orgSelected.add(id)
    }
    S.orgLastPicked = id
    redrawSideOnly()
  },
  selgroup: (i) => {
    const g = S.c.groups[+i]
    const docs = activeDocs().filter((x) => x.category === g && docMatchesDir(x))
    const allSel = docs.length > 0 && docs.every((x) => S.orgSelected.has(x.id))
    for (const x of docs) {
      if (allSel) S.orgSelected.delete(x.id)
      else S.orgSelected.add(x.id)
    }
    redrawSideOnly()
  },
  newcat: async () => {
    const name = await askPrompt('请输入新分类名称（1–24 字）。', '', {
      title: '新建分类',
      okText: '创建',
      placeholder: '例如：岗位调整与通知',
      maxLength: 24,
    })
    if (!name || !name.trim()) return
    return save('group_op', { action: 'create', name: name.trim() }, () => {
      S.collapsed.delete(name.trim())
      draw(true)
      toast('已创建分类「' + name.trim() + '」')
    })
  },
  rencat: async (i) => {
    const old = S.c.groups[+i]
    const name = await askPrompt(`请输入「${old}」的新名称。`, old, {
      title: '重命名分类',
      okText: '保存',
      maxLength: 24,
    })
    if (!name || !name.trim() || name.trim() === old) return
    return save('group_op', { action: 'rename', old, name: name.trim() }, () => {
      draw(true)
      toast('已重命名为「' + name.trim() + '」')
    })
  },
  delcat: async (i) => {
    const name = S.c.groups[+i]
    if (
      !(await askConfirm(`确定删除空分类「${name}」？`, {
        title: '删除空分类',
        okText: '确认删除',
        danger: true,
      }))
    )
      return
    return save('group_op', { action: 'delete', name }, () => {
      draw(true)
      toast('已删除空分类「' + name + '」')
    })
  },
  popmove: (target, ev) => {
    const docs = target === '__batch__' ? activeSelectedIds() : [target].filter((id) => byId(id))
    if (!docs.length) return toast('请先选择有效材料')
    const r = ev?.target?.closest('button')?.getBoundingClientRect()
    S.movePop = {
      docs,
      x: r ? r.right + 6 : 260,
      y: r ? r.top : 140,
      query: '',
    }
    renderMovePop()
  },
  closepop: () => closeMovePop(),
  domove: async (_unused, ev) => {
    if (!S.movePop) return
    const cat = ev?.target?.closest('[data-cat]')?.dataset?.cat
    if (!cat) return
    return performCategoryMove([...S.movePop.docs], cat, false)
  },
  'domove-create': async () => {
    if (!S.movePop) return
    const cat = ($('#moveCatInput')?.value || S.movePop.query || '').trim()
    if (!cat) return
    return performCategoryMove([...S.movePop.docs], cat, true)
  },
  quickignore: async (id) => {
    const x = byId(id)
    if (!x) return
    const isCurrent = S.d?.id === id
    const nextDoc = isCurrent ? pickNextActiveDoc([id]) : null
    const originCid = S.c.id
    S.orgSelected.delete(id)
    await save('ignore', { doc: id, ignored: true, reason: '无实质价值/已忽略' }, () => {
      if (isCurrent && nextDoc && nextDoc.id !== id && byId(nextDoc.id)) select(byId(nextDoc.id))
      draw(!isCurrent)
      toast(`已忽略「${x.title}」`, async () => {
        if (!S.c || S.c.id !== originCid) return
        S.c = await api(S.c.id + '/reading', JSON.stringify({ op: 'ignore', doc: id, ignored: false }))
        const target = byId(S.d?.id) || byId(id) || ordered()[0] || S.c.docs[0]
        if (target) {
          S.d = target
          S.page = Math.min(S.page, Math.max(0, S.d.pages - 1))
        }
        draw(true)
        toast('已恢复「' + x.title + '」')
      })
    })
  },
  unignore: async (id) => {
    const x = byId(id)
    if (!x) return
    await save('ignore', { doc: id, ignored: false }, () => {
      S.collapsed.delete(byId(id)?.category)
      select(byId(id))
      draw(true)
      toast('已恢复「' + x.title + '」')
    })
  },
  batchignore: async () => {
    let ids = activeSelectedIds()
    if (!ids.length) return
    const visSet = new Set(visibleOrderedDocs().map((x) => x.id))
    const hidden = ids.filter((id) => !visSet.has(id))
    if (hidden.length) {
      if (
        !(await askConfirm(
          `当前已选 ${ids.length} 份材料中有 ${hidden.length} 份处于筛选或折叠隐藏状态。\n确认全部忽略，还是返回调整？`,
          { title: '批量忽略材料', okText: `忽略全部 ${ids.length} 份`, cancelText: '返回调整', danger: true },
        ))
      ) {
        return
      }
    }
    const curAffected = ids.includes(S.d?.id)
    const nextDoc = curAffected ? pickNextActiveDoc(ids) : null
    const originCid = S.c.id
    await save('ignore', { docs: ids, ignored: true, reason: '批量整理忽略' }, () => {
      S.orgSelected.clear()
      S.orgMode = false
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
        toast(`已恢复 ${ids.length} 份材料`)
      })
    })
  },
  undo: async () => {
    if (!S.undoAction) return
    if (!S.c || S.undoAction.cid !== S.c.id) {
      S.undoAction = null
      return
    }
    const act = S.undoAction
    await act.run()
    if (S.undoAction === act) S.undoAction = null
  },
  openmerge: () => openMergeModal(activeSelectedIds()),
  toggleorgthumbs: (i) => {
    const idx = +i
    if (S.expandedOrgMerges.has(idx)) S.expandedOrgMerges.delete(idx)
    else S.expandedOrgMerges.add(idx)
    openOrgPlanModal()
  },
  msort: (mode) => {
    syncMergeDraftInputs()
    if (!S.mergeDraft || S.mergeDraft.docs.length < 2) return
    if (mode === 'rev') S.mergeDraft.docs.reverse()
    else if (mode === 'name') S.mergeDraft.docs.sort((a, b) => naturalCmp(byId(a)?.filename, byId(b)?.filename))
    else if (mode === 'title') S.mergeDraft.docs.sort((a, b) => naturalCmp(byId(a)?.title, byId(b)?.title))
    updateMergeModalBody()
  },
  mup: (i) => {
    syncMergeDraftInputs()
    const idx = +i
    if (!S.mergeDraft || idx <= 0) return
    ;[S.mergeDraft.docs[idx - 1], S.mergeDraft.docs[idx]] = [S.mergeDraft.docs[idx], S.mergeDraft.docs[idx - 1]]
    updateMergeModalBody()
  },
  mdown: (i) => {
    syncMergeDraftInputs()
    const idx = +i
    if (!S.mergeDraft || idx >= S.mergeDraft.docs.length - 1) return
    ;[S.mergeDraft.docs[idx], S.mergeDraft.docs[idx + 1]] = [S.mergeDraft.docs[idx + 1], S.mergeDraft.docs[idx]]
    updateMergeModalBody()
  },
  mrem: (i) => {
    syncMergeDraftInputs()
    if (!S.mergeDraft) return
    S.mergeDraft.docs.splice(+i, 1)
    updateMergeModalBody()
  },
  mtoggle: (id, ev) => {
    syncMergeDraftInputs()
    if (!S.mergeDraft || !byId(id) || byId(id).ignored) return
    const vis = filteredMergeCandidates().map((x) => x.id)
    const already = S.mergeDraft.docs.includes(id)
    let added = false
    if (ev?.shiftKey && S.mergeDraft.lastClickedId && vis.includes(S.mergeDraft.lastClickedId) && vis.includes(id)) {
      const a = vis.indexOf(S.mergeDraft.lastClickedId)
      const b = vis.indexOf(id)
      const [lo, hi] = a < b ? [a, b] : [b, a]
      const slice = vis.slice(lo, hi + 1)
      if (!already) {
        for (const did of slice) {
          if (!S.mergeDraft.docs.includes(did)) {
            S.mergeDraft.docs.push(did)
            added = true
          }
        }
      } else {
        const dropSet = new Set(slice)
        S.mergeDraft.docs = S.mergeDraft.docs.filter((did) => !dropSet.has(did))
      }
    } else if (already) {
      S.mergeDraft.docs = S.mergeDraft.docs.filter((did) => did !== id)
    } else {
      S.mergeDraft.docs.push(id)
      added = true
    }
    S.mergeDraft.lastClickedId = id
    updateMergeModalBody({ scrollQueueToEnd: added })
  },
  mpickall: () => {
    syncMergeDraftInputs()
    if (!S.mergeDraft) return
    const vis = filteredMergeCandidates().map((x) => x.id)
    if (!vis.length) return
    const unsel = vis.filter((id) => !S.mergeDraft.docs.includes(id))
    if (unsel.length) {
      S.mergeDraft.docs.push(...unsel)
      updateMergeModalBody({ scrollQueueToEnd: true })
    } else {
      const visSet = new Set(vis)
      S.mergeDraft.docs = S.mergeDraft.docs.filter((id) => !visSet.has(id))
      updateMergeModalBody()
    }
  },
  monlyunsel: () => {
    if (!S.mergeDraft) return
    S.mergeDraft.onlyUnselected = !S.mergeDraft.onlyUnselected
    updateMergeModalBody()
  },
  mclearq: () => {
    if (!S.mergeDraft) return
    S.mergeDraft.query = ''
    const inp = $('#mergeSearch')
    if (inp) {
      inp.value = ''
      inp.focus()
    }
    updateMergeModalBody()
  },
  mresetflt: () => {
    if (!S.mergeDraft) return
    S.mergeDraft.query = ''
    S.mergeDraft.catFilter = '__all__'
    S.mergeDraft.onlyUnselected = false
    const inp = $('#mergeSearch')
    if (inp) inp.value = ''
    const sel = $('#mergeCatFilter')
    if (sel) {
      sel.value = '__all__'
      sel.dispatchEvent(new Event('change'))
    }
    updateMergeModalBody()
  },
  mclear: () => {
    syncMergeDraftInputs()
    if (!S.mergeDraft || !S.mergeDraft.docs.length) return
    S.mergeDraft.docs = []
    updateMergeModalBody()
  },
  orgplan: async (planId = '') => {
    const reqCid = S.c?.id
    if (!reqCid) return
    if (planId || !S.orgPlan || S.orgPlan.case_version !== S.c.version) {
      try {
        const q = planId ? '?plan_id=' + encodeURIComponent(planId) : ''
        const res = await api(reqCid + '/organize/plan' + q)
        if (!S.c || S.c.id !== reqCid) return
        if (res?.plan && !res.stale) {
          setActiveOrgPlan(res.plan)
        } else if (!planId) {
          const plan = await api(reqCid + '/organize/plan', JSON.stringify({ engine: 'rules', desensitize: false }))
          if (!S.c || S.c.id !== reqCid) return
          setActiveOrgPlan(plan)
        } else if (res?.plan) {
          setActiveOrgPlan(res.plan)
        }
      } catch {}
    }
    openOrgPlanModal()
  },
  runorgplan: async () => {
    const eng = $('#orgEngineSel')?.value || S.orgEngine || 'rules'
    S.orgEngine = eng
    const engInfo = (S.c.organizer_engines || []).find((e) => e.id === eng)
    if ($('#orgDesens')) S.orgDesensitize = $('#orgDesens').checked
    else S.orgDesensitize = Boolean(engInfo?.desensitize_default)
    if ($('#orgAuth')) S.orgAuthorized = $('#orgAuth').checked
    if (engInfo?.is_external && !S.orgAuthorized) {
      return toast('请先勾选显式授权后再调用本机 CLI 规划引擎')
    }

    if (eng === 'rules') {
      const reqCid = S.c.id
      busy('正在生成规则整理提案')
      try {
        const plan = await api(reqCid + '/organize/plan', JSON.stringify({ engine: 'rules', desensitize: false }))
        if (!S.c || S.c.id !== reqCid) return
        setActiveOrgPlan(plan)
        openOrgPlanModal()
      } catch (e) {
        close()
        throw e
      }
      return
    }
    const authSnapshot = Boolean(S.orgAuthorized)
    S.orgAuthorized = false // 单次授权：提交前即清变量并取消勾选，失败也不会复用
    if ($('#orgAuth')) $('#orgAuth').checked = false
    const runBtn = $('[data-do="runorgplan"]')
    if (runBtn) runBtn.disabled = true
    const job = await api(
      S.c.id + '/organize/plan?async=1',
      JSON.stringify({ engine: eng, desensitize: S.orgDesensitize, authorized: authSnapshot, async: true }),
    )
    close()
    trackJob(job, { autoOpenIfIdle: false })
    toast(`已提交后台自上而下规划（${eng}），可在右下角查看进度`)
  },
  igpick: (mode) => {
    if (!S.orgPlan) return
    for (const chk of all('.op-chk[data-kind="ignore"]')) {
      const idx = +chk.dataset.idx
      const ig = S.orgPlan.ignore_proposals?.[idx]
      const val = mode === 'dup' ? Boolean(ig?.default_checked) : false
      chk.checked = val
      S.orgChecks.set(`ignore:${idx}`, val)
    }
    updateOrgPlanSummary()
  },
  applyorgplan: async () => {
    if (!S.orgPlan) return
    if (S.orgPlan.case_version !== S.c.version) return toast('提案已过期，请重新生成提案后再应用')
    const merges = [],
      categories = [],
      moves = [],
      ignores = []
    const mergedDocsSet = new Set()
    for (const chk of all('.op-chk:checked')) {
      const k = chk.dataset.kind,
        idx = +chk.dataset.idx
      if (k === 'merge') {
        const m = S.orgPlan.merge_proposals?.[idx]
        if (m) {
          merges.push({ docs: m.docs, title: m.title, category: m.category })
          for (const did of m.docs) mergedDocsSet.add(did)
        }
      } else if (k === 'cat') {
        const cp = S.orgPlan.category_proposals?.[idx]
        if (cp) {
          categories.push(cp.name)
          moves.push({ docs: cp.docs, category: cp.name })
        }
      } else if (k === 'move') {
        const mv = S.orgPlan.move_proposals?.[idx]
        if (mv) moves.push({ doc: mv.doc, category: mv.to_category })
      } else if (k === 'ignore') {
        const ig = S.orgPlan.ignore_proposals?.[idx]
        if (ig) ignores.push({ doc: ig.doc, reason: ig.reason })
      }
    }
    const cleanIgnores = ignores.filter((ig) => !mergedDocsSet.has(ig.doc))
    const skippedConflict = ignores.length - cleanIgnores.length
    if (!merges.length && !categories.length && !moves.length && !cleanIgnores.length) return
    const prevDocId = S.d?.id
    const expVer = S.orgPlan.case_version
    const pid = S.orgPlan.plan_id || ''
    await save(
      'apply_plan',
      { plan_id: pid, expected_case_version: expVer, plan: { categories, merges, moves, ignores: cleanIgnores } },
      () => {
        setActiveOrgPlan(null)
        S.orgMode = false
        S.orgSelected.clear()
        const stillActive = prevDocId && byId(prevDocId) && !byId(prevDocId).ignored
        if (stillActive) {
          S.d = byId(prevDocId)
          S.page = Math.min(S.page, Math.max(0, S.d.pages - 1))
          draw(true)
        } else {
          select(ordered()[0] || S.c.docs[0])
          draw()
        }
        toast(
          `已应用整理提案：合并 ${merges.length} 组、归类 ${moves.length} 项、忽略 ${cleanIgnores.length} 份` +
            (skippedConflict ? `（已跳过 ${skippedConflict} 项与合并冲突的忽略）` : ''),
        )
      },
    )
  },
  sources,
  meta: (id) => {
    const newCat = ($('#newCategory')?.value || '').trim()
    const category = newCat || $('#category').value
    return save('meta', { doc: id, title: $('#title').value, category }, () => {
      S.collapsed.delete(byId(id).category)
      draw(true)
    })
  },
  merge: (id) => openMergeModal([id]),
  domerge: () => {
    syncMergeDraftInputs()
    if (!S.mergeDraft || S.mergeDraft.docs.length < 2) return toast('请至少选择两份材料合并')
    const docs = [...S.mergeDraft.docs]
    const title = (S.mergeDraft.title || '').trim()
    const category = (S.mergeDraft.newCategory || '').trim() || S.mergeDraft.category
    return save('merge', { doc: docs[0], docs, title, category }, () => {
      S.mergeDraft = null
      S.orgMode = false
      S.orgSelected.clear()
      select(byId(docs[0]) || ordered()[0] || S.c.docs[0])
      draw()
      toast(`已合并 ${docs.length} 份材料`)
    })
  },
})
