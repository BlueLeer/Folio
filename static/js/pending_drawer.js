/** 全局「待核」侧栏（可从阅卷、争点、出稿任意位置打开；分列冲突、疑似同笔、原文待辨、未核进度与按需展开的可能遗漏）。 */

import { $, all, btn, esc, ib, icon, modal } from './dom.js'
import { S, actions, activeDocs, byId, docProgress, done } from './state.js'
import { askPrompt, close, dialog, toast } from './ui.js'
import { api } from './api.js'
import { draw, select, showWorkspace } from './viewer.js'

export function resolveLiveTarget(tg) {
  if (!tg || !S.c) return { status: 'missing', docObj: null, doc: '', page: 0, title: '原件已移除', item: '', sids: [], regions: [], precision: 'page' }
  const docs = S.c.docs || []
  const reqSids = (tg.sids?.length ? tg.sids : tg.sid ? [tg.sid] : []).map(String).filter(Boolean)
  const reqItem = String(tg.item || '').trim()
  const reqSrc = Array.isArray(tg.src) && tg.src.length >= 2 ? [String(tg.src[0]), Number(tg.src[1])] : null
  let docObj = null
  let page = 0
  let matchedItem = null
  let matchedSpans = []
  let precision = tg.precision || ''
  let status = 'missing'

  // 1) 优先按 sids 精确定位（要求所有命中 span 位于同一材料同一页）
  if (reqSids.length) {
    const sidSet = new Set(reqSids)
    const hits = []
    for (const d of docs) {
      for (const sp of d.spans || []) {
        if (sidSet.has(String(sp.id))) hits.push({ d, sp, pg: Number(sp.page || 0) })
      }
    }
    if (hits.length) {
      const locs = new Set(hits.map((h) => `${h.d.id}:${h.pg}`))
      docObj = hits[0].d
      page = hits[0].pg
      matchedSpans = hits.map((h) => h.sp)
      if (locs.size === 1) {
        matchedItem = reqItem ? (docObj.items || []).find((x) => x.id === reqItem && Number(x.page || 0) === page) || null : null
        precision = matchedItem ? 'item' : 'span'
        status = docObj.ignored ? 'ignored' : 'active'
      } else {
        status = 'ambiguous'
        precision = 'page'
      }
    }
  }

  // 2) 其次按 item_id 定位
  if (status === 'missing' && reqItem) {
    for (const d of docs) {
      const it = (d.items || []).find((x) => x.id === reqItem)
      if (it) {
        docObj = d
        page = Number(it.page || 0)
        matchedItem = it
        precision = 'item'
        status = d.ignored ? 'ignored' : 'active'
        break
      }
    }
  }

  // 3) 其次按不可变物理源页 src=[source_id, source_page] 定位
  if (status === 'missing' && reqSrc) {
    const locs = []
    for (const d of docs) {
      const refs = d.refs || []
      for (let i = 0; i < refs.length; i++) {
        const r = refs[i]
        if (Array.isArray(r) && String(r[0]) === reqSrc[0] && Number(r[1]) === reqSrc[1]) {
          locs.push({ d, pg: i })
        }
      }
    }
    if (locs.length === 1) {
      docObj = locs[0].d
      page = locs[0].pg
      precision = precision || 'page'
      status = docObj.ignored ? 'ignored' : 'active'
    } else if (locs.length > 1) {
      docObj = locs[0].d
      page = locs[0].pg
      precision = 'page'
      status = 'ambiguous'
    }
  }

  // 4) 最后按逻辑坐标 (doc, page) 定位（严格校验页码合法，绝不静默夹断到第 1 页）
  if (status === 'missing' && tg.doc) {
    const d = byId(tg.doc)
    const pgI = Number(tg.page || 0)
    const pageCnt = Number(d?.pages || d?.refs?.length || 1)
    if (d && Number.isInteger(pgI) && pgI >= 0 && pgI < pageCnt) {
      docObj = d
      page = pgI
      matchedItem = reqItem ? (d.items || []).find((x) => x.id === reqItem && Number(x.page || 0) === pgI) || null : null
      precision = precision || (matchedItem ? 'item' : reqSids.length ? 'span' : 'page')
      status = d.ignored ? 'ignored' : 'active'
    }
  }

  const liveRegions =
    matchedSpans.length
      ? matchedSpans.map((s) => s.box).filter((b) => Array.isArray(b) && b.length === 4)
      : Array.isArray(tg.regions) && tg.regions.length
        ? tg.regions
        : matchedItem?.regions?.length
          ? matchedItem.regions
          : matchedItem?.box
            ? [matchedItem.box]
            : []

  const fallbackTitle = tg.title && !/^E\d+$/.test(String(tg.title)) ? tg.title : '原件已变动'
  return {
    ...tg,
    docObj,
    doc: docObj ? docObj.id : tg.doc || '',
    page,
    title: docObj ? docObj.title || fallbackTitle : fallbackTitle,
    item: matchedItem ? matchedItem.id : '',
    matchedItem,
    matchedSpans,
    sids: reqSids,
    regions: liveRegions,
    precision: precision || 'page',
    status,
  }
}

export function navigateToTarget(tg, opts = {}) {
  const res = resolveLiveTarget(tg)
  if (res.status === 'missing' || !res.docObj) {
    toast('该出处对应原件页已移除或变动，未能定位')
    return false
  }
  if (res.status === 'ignored') {
    toast(`《${res.title}》当前处于「已忽略」状态，如需核对请先在目录底部恢复`)
    return false
  }
  if (opts.closeModal && modal.open) close(false)
  showWorkspace('reading')
  select(res.docObj, res.page)
  if (res.matchedItem) {
    S.tab = 0
    S.expanded = !res.matchedItem.key
    S.focus = res.regions.length ? { ...res.matchedItem, regions: res.regions } : res.matchedItem
  } else if (res.matchedSpans.length) {
    S.tab = 1
    S.focus = res.regions.length ? { ...res.matchedSpans[0], regions: res.regions } : res.matchedSpans[0]
  } else if (res.regions.length) {
    S.focus = { page: res.page, regions: res.regions }
  } else {
    S.focus = null
  }
  draw()
  $('.entry.on,.lineText.on')?.scrollIntoView({ block: 'center' })
  if (res.precision === 'page' && !res.matchedItem && !res.matchedSpans.length && !opts.silent) {
    toast(`已定位到《${res.title}》第 ${res.page + 1} 页（整页查看）`)
  }
  return true
}

function syncActiveTargetChips() {
  const nav = S.pendingNav
  all('#pending-drawer-wrap .pd-tg-chip').forEach((el) => {
    const k = el.dataset.navCard || ''
    const idx = Number(el.dataset.navIdx)
    const on = Boolean(nav && nav.caseId === S.c?.id && nav.cardKey === k && nav.activeIdx === idx)
    el.classList.toggle('is-active', on)
  })
}

const EXC_KIND_MAP = {
  unexplained_material: '这段原文尚未摘录',
  unabsorbed_qualifier: '邻近有限定条件',
  ocr_blind_region: '这一页有区域看不清',
  ocr_divergence: '识别有差异',
  ocr_low_confidence: '字迹较模糊',
  page_unreadable: '这一页看不清',
  doc_truncated: '长材料未读全',
}

export function collectPendingItems() {
  const c = S.c
  if (!c) {
    return {
      badgeCount: 0,
      reorgReviews: [],
      conflicts: [],
      chatClaims: [],
      duplicates: [],
      readIssues: [],
      lowConfDocs: [],
      lowConfTotal: 0,
      heuristics: [],
      docStats: { total: 0, full: 0, keyOnly: 0, pending: 0, unfinishedDocs: [] },
    }
  }

  // 0) 重新整理产生的失效/未匹配人工成果待核队列
  const reorgReviews = (c.reorg_manual_review || []).filter((r) => r && !r.resolved)

  // 1) 跨材料冲突与规则型提醒（统一消费 deliverables.internal.audit_items，区分核对提示、已处置与真实未处理冲突）
  const conflicts = []
  const auditNotices = []
  const disposedAudits = []
  const chatClaims = []
  const seenTopics = new Set()
  const dvTargets = c.decision_view?.targets || []
  for (let ti = 0; ti < dvTargets.length; ti++) {
    const t = dvTargets[ti]
    const dec = t.decision
    if (dec && dec.state === 'active') continue
    seenTopics.add(t.topic)
    conflicts.push({
      id: t.target_key,
      targetIdx: ti,
      factId: t.fact_id || '',
      topic: t.topic,
      text: t.text,
      stale: Boolean(dec && dec.stale),
      state: dec && dec.stale ? 'stale' : 'pending',
      source: 'decision',
      isConflict: true,
      targets: t.targets || (t.options || []).map((o) => ({ doc: o.doc, title: o.doc, page: o.page || 0, item: o.item || '', sids: o.sids || [], regions: o.regions || [] })),
    })
  }
  const internalAudits = c.deliverables?.internal?.audit_items
  if (Array.isArray(internalAudits)) {
    for (const a of internalAudits) {
      seenTopics.add(a.topic)
      const entry = {
        id: a.id,
        topic: a.topic,
        text: a.text,
        fingerprint: a.fingerprint || '',
        state: a.state || 'pending',
        stale: Boolean(a.stale),
        staleReason: a.stale_reason || '',
        reason: a.reason || '',
        actor: a.actor || '',
        linkedGapStatus: a.linked_gap_status || '',
        auditKind: a.audit_kind || 'reminder',
        isConflict: a.is_conflict !== false,
        source: 'audit',
        targets: a.targets || [],
      }
      if (entry.state === 'verified' || entry.state === 'to_gap' || entry.state === 'keep_divergence') {
        disposedAudits.push(entry)
      } else if (entry.auditKind === 'notice' && !entry.stale) {
        auditNotices.push(entry)
      } else {
        conflicts.push(entry)
      }
    }
    const seenChatKeys = new Set()
    for (let ci = 0; ci < (c.checks || []).length; ci++) {
      const a = c.checks[ci]
      if (a.source === 'case_facts') continue
      if (a.rule_id === 'chat_claim' || String(a.topic || '').startsWith('聊天陈述 ·')) {
        const tg0 = a.targets?.[0]
        const chatSig = `${a.topic}|${tg0?.doc || ''}|${tg0?.item || ci}`
        if (seenChatKeys.has(chatSig)) continue
        seenChatKeys.add(chatSig)
        chatClaims.push({
          id: `CHK-${ci}`,
          checkIdx: ci,
          topic: a.topic,
          text: a.text,
          stale: false,
          source: 'audit',
          targets: a.targets || [],
        })
      }
    }
  } else {
    for (let ci = 0; ci < (c.checks || []).length; ci++) {
      const a = c.checks[ci]
      if (a.source === 'case_facts' || seenTopics.has(a.topic)) continue
      seenTopics.add(a.topic)
      const topicStr = String(a.topic || '')
      const isNotice =
        topicStr === '企业名称相符' ||
        topicStr.startsWith('企业名称相符') ||
        topicStr === '入账核对' ||
        topicStr.startsWith('入账核对') ||
        topicStr.startsWith('多页拍照合同归组建议')
      const entry = {
        id: `CHK-${ci}`,
        checkIdx: ci,
        topic: a.topic,
        text: a.text,
        stale: false,
        state: 'pending',
        auditKind: isNotice ? 'notice' : 'reminder',
        isConflict: !isNotice,
        source: 'audit',
        targets: a.targets || [],
      }
      if (topicStr.startsWith('聊天陈述 ·')) {
        chatClaims.push(entry)
      } else if (isNotice) {
        auditNotices.push(entry)
      } else {
        conflicts.push(entry)
      }
    }
  }

  // 2) 疑似同笔凭证
  const duplicates = (c.ledger?.duplicate_candidates || []).filter((p) => p.status === 'pending')

  // 3) 原文待辨、留疑与结构硬盲区（低置信度「字迹较模糊」独立去重，绝不抵消同位置的律师主动留疑）
  const readIssues = []
  const lowConfByDoc = new Map()
  let lowConfTotal = 0
  const seenHighRead = new Set()
  const seenLowConf = new Set()
  const covExcs = c.coverage?.exceptions || []
  for (const ex of covExcs) {
    if (ex.source_layer !== 'structural') continue
    const sig = `${ex.doc}:${ex.page}:${ex.sid || ex.key}`
    const rec = {
      key: ex.key,
      kind: 'coverage',
      rawKind: ex.kind,
      label: EXC_KIND_MAP[ex.kind] || '原文待辨',
      doc: ex.doc,
      docTitle: ex.doc_title || ex.doc,
      page: ex.page || 0,
      sid: ex.sid || '',
      box: ex.box || [],
      title: ex.title,
      detail: ex.detail,
      linkedIssueId: ex.linked_issue_id || '',
    }
    if (ex.kind === 'ocr_low_confidence') {
      if (seenLowConf.has(sig)) continue
      seenLowConf.add(sig)
      lowConfTotal++
      let grp = lowConfByDoc.get(ex.doc)
      if (!grp) {
        grp = { doc: ex.doc, docTitle: rec.docTitle, items: [] }
        lowConfByDoc.set(ex.doc, grp)
      }
      grp.items.push(rec)
    } else {
      if (seenHighRead.has(sig)) continue
      seenHighRead.add(sig)
      readIssues.push(rec)
    }
  }
  const lowConfDocs = [...lowConfByDoc.values()].sort((a, b) => b.items.length - a.items.length)
  for (const d of activeDocs()) {
    for (const it of d.items || []) {
      if (!it.verify && it.status !== 'doubtful' && !it.recheck) continue
      const sig = `${d.id}:${it.page || 0}:${it.sid || it.id}`
      if (seenHighRead.has(sig)) continue
      seenHighRead.add(sig)
      readIssues.push({
        key: `ITEM-${d.id}-${it.id}`,
        kind: 'item',
        label: it.status === 'doubtful' ? '主动留疑' : it.recheck ? '原文已改待复核' : '原文待辨',
        doc: d.id,
        docTitle: d.title || d.id,
        page: it.page || 0,
        item: it.id,
        box: it.box || [],
        title: `${d.title} · ${it.title}`,
        detail: it.verify || it.text || '',
      })
    }
  }

  // 4) 可能遗漏（机器启发式建议，默认按需展开，不计入顶栏角标）
  const heuristics = covExcs
    .filter((ex) => ex.source_layer === 'heuristic')
    .map((ex) => ({
      key: ex.key,
      label: EXC_KIND_MAP[ex.kind] || '可能遗漏',
      doc: ex.doc,
      docTitle: ex.doc_title || ex.doc,
      page: ex.page || 0,
      sid: ex.sid || '',
      box: ex.box || [],
      title: ex.title,
      detail: ex.detail,
    }))

  // 5) 未核材料进度（单列）
  const act = activeDocs()
  let full = 0
  let keyOnly = 0
  let pending = 0
  const unfinishedDocs = []
  for (const d of act) {
    const p = docProgress(d)
    if (p.fullDone) full++
    else {
      if (p.state === 'key_only') keyOnly++
      else pending++
      unfinishedDocs.push({ doc: d, prog: p })
    }
  }

  // 顶栏角标只统计需要律师优先处置的核心待核（重整差异 + 高优冲突 + 疑似同笔 + 结构硬盲区/主动留疑；不含常规聊天摘要与批量低置信度字迹碎片）
  const badgeCount = reorgReviews.length + conflicts.length + duplicates.length + readIssues.length

  return {
    badgeCount,
    reorgReviews,
    conflicts,
    auditNotices,
    disposedAudits,
    chatClaims,
    duplicates,
    readIssues,
    lowConfDocs,
    lowConfTotal,
    heuristics,
    docStats: { total: act.length, full, keyOnly, pending, unfinishedDocs },
  }
}

export function pendingButtonHtml() {
  const { badgeCount } = collectPendingItems()
  return btn(
    'togglepending',
    '待核' + (badgeCount ? ` <em>${badgeCount}</em>` : ''),
    S.pendingDrawerOpen ? 'solid tiny pending-trigger' : 'outline tiny pending-trigger',
    false,
    '打开待核侧栏（处理冲突、原文待辨、疑似同笔与可能遗漏）',
  )
}

export function renderPendingDrawer() {
  const prevScroll = $('#pending-drawer-wrap .pd-body')?.scrollTop || 0
  $('#pending-drawer-wrap')?.remove()
  if (!S.pendingDrawerOpen || !S.c) return

  const data = collectPendingItems()
  const targetGroups = new Map()
  S._pendingTargetMap = targetGroups
  const host = modal.open ? modal : document.body
  const wrap = document.createElement('div')
  wrap.id = 'pending-drawer-wrap'
  wrap.className = 'pending-drawer-wrap'

  const registerTargetGroup = (cardKey, topic, targets) => {
    const resolved = (targets || []).map((tg) => resolveLiveTarget(tg))
    targetGroups.set(cardKey, { cardKey, topic, targets: resolved })
    return resolved
  }

  const renderTargetChip = (cardKey, tg, idx) => {
    const isActive = Boolean(
      S.pendingNav && S.pendingNav.caseId === S.c?.id && S.pendingNav.cardKey === cardKey && S.pendingNav.activeIdx === idx,
    )
    const isMuted = tg.status === 'ignored' || tg.status === 'missing'
    const shortTitle = (tg.title || '相关材料').length > 14 ? tg.title.slice(0, 14) + '…' : tg.title || '相关材料'
    const pgLabel = `P${(tg.page || 0) + 1}`
    const roleHtml = tg.role ? `<span class="pd-tg-role">${esc(tg.role)}</span>` : ''
    const stHint = tg.status === 'ignored' ? '（已忽略）' : tg.status === 'missing' ? '（已变动）' : ''
    const tip = [
      `${tg.title || '相关材料'} 第 ${(tg.page || 0) + 1} 页`,
      tg.role || '',
      tg.snippet ? `摘录：${tg.snippet}` : '',
      tg.precision === 'page' ? '整页查看' : '',
      stHint,
    ]
      .filter(Boolean)
      .join(' · ')
    return `<button type="button" class="pd-tg-chip${isActive ? ' is-active' : ''}${isMuted ? ' is-muted' : ''}" data-do="pdtarget:${encodeURIComponent(cardKey)}:${idx}" data-nav-card="${esc(cardKey)}" data-nav-idx="${idx}" title="${esc(tip)}"><span>${esc(shortTitle)} ${pgLabel}${esc(stHint)}</span>${roleHtml}</button>`
  }

  const renderTargetsStrip = (cardKey, resolvedTargets) => {
    if (!resolvedTargets || resolvedTargets.length < 2) return ''
    const maxInline = 4
    const head = resolvedTargets.slice(0, maxInline).map((tg, i) => renderTargetChip(cardKey, tg, i)).join('')
    const rest =
      resolvedTargets.length > maxInline
        ? `<details class="pd-tg-more"><summary>+${resolvedTargets.length - maxInline} 处</summary><div class="pd-tg-more-list">${resolvedTargets
            .slice(maxInline)
            .map((tg, i) => renderTargetChip(cardKey, tg, maxInline + i))
            .join('')}</div></details>`
        : ''
    return `<div class="pd-targets" aria-label="关联原件"><span class="pd-tg-label">关联原件（${resolvedTargets.length}处）：</span>${head}${rest}</div>`
  }

  const reorgHtml = data.reorgReviews.length
    ? data.reorgReviews
        .map((r) => {
          const isInv = r.status === 'invalidated'
          return `<div class="pd-card">
            <div class="pd-card-top"><strong>${esc(r.op_label || '人工操作')} · ${esc(r.doc_title || r.doc || '全卷')}</strong><span class="f-tag ${isInv ? 'danger' : 'warn'}">${isInv ? '失效待核' : '未匹配'}</span></div>
            <p>${esc(r.reason || '')}<br><small>旧值：${esc(String(r.old_value ?? '—'))}${r.new_value ? ` ｜ 新值：${esc(String(r.new_value))}` : ''}</small></p>
            <div class="line wrap">
              ${r.doc ? btn('jumpdiffrev:' + encodeURIComponent(r.review_id), '定位原图', 'outline tiny') : ''}
              ${
                isInv
                  ? btn('pdreorg:' + encodeURIComponent(r.review_id) + ':apply_old', '沿用旧值', 'solid tiny') +
                    btn('pdreorg:' + encodeURIComponent(r.review_id) + ':keep_new', '采用新值', 'plain tiny')
                  : (r.op_type === 'item_edit' || r.op_type === 'item_add'
                      ? btn('pdreorg:' + encodeURIComponent(r.review_id) + ':restore_as_manual', '手工补回', 'solid tiny')
                      : '') + btn('pdreorg:' + encodeURIComponent(r.review_id) + ':dismiss', '已知晓', 'plain tiny')
              }
            </div>
          </div>`
        })
        .join('')
    : ''

  const renderAuditActions = (cf, listKind, idx, cardKey, resolvedTargets) => {
    const tg0 = resolvedTargets?.[0]
    const encId = encodeURIComponent(cf.id)
    const jumpBtn =
      resolvedTargets?.length === 1 && tg0
        ? btn(
            'pdtarget:' + encodeURIComponent(cardKey) + ':0',
            '看原图',
            'outline tiny',
            false,
            `查看《${tg0.title || '相关材料'}》第 ${(tg0.page || 0) + 1} 页原图`,
          )
        : ''
    const issueBtn = btn('openissuesfor:' + listKind + ':' + idx, '去争点处理', 'plain tiny')
    if (cf.source !== 'audit' || !String(cf.id || '').startsWith('AUD-')) {
      return `${jumpBtn}${issueBtn}${btn('quickgap:conflict:' + idx, '加入补证', 'text tiny')}`
    }
    const moreMenu =
      btn('pdaudit:' + encId + ':keep_divergence', '保留分歧', 'plain tiny') +
      (cf.state === 'deferred'
        ? btn('pdaudit:' + encId + ':revert', '取消暂留', 'plain tiny')
        : btn('pdaudit:' + encId + ':defer', '暂不处理', 'plain tiny'))
    return (
      btn('pdaudit:' + encId + ':verified', '已核相符/说明', 'solid tiny') +
      jumpBtn +
      btn('pdaudit:' + encId + ':to_gap', '转补证', 'outline tiny') +
      issueBtn +
      `<details class="pd-more"><summary class="text tiny" aria-label="更多处理" title="保留分歧或暂不处理">更多…</summary><div class="pd-more-menu">${moreMenu}</div></details>`
    )
  }

  const conflictHtml = data.conflicts.length
    ? data.conflicts
        .map((cf, i) => {
          const cardKey = `conflict:${cf.id || i}`
          const resolvedTgs = registerTargetGroup(cardKey, cf.topic, cf.targets || [])
          const tagHtml = cf.stale
            ? '<span class="f-tag danger">原文已变·重开</span>'
            : cf.state === 'deferred'
              ? '<span class="f-tag">暂不处理</span>'
              : cf.source === 'audit'
                ? '<span class="f-tag warn">规则待核</span>'
                : '<span class="f-tag warn">冲突</span>'
          return `<div class="pd-card">
            <div class="pd-card-top"><strong>${esc(cf.topic)}</strong>${tagHtml}</div>
            <p>${esc(cf.text)}${cf.staleReason ? `<br><small class="muted">${esc(cf.staleReason)}</small>` : ''}</p>
            ${renderTargetsStrip(cardKey, resolvedTgs)}
            <div class="line wrap">
              ${renderAuditActions(cf, 'conflict', i, cardKey, resolvedTgs)}
            </div>
          </div>`
        })
        .join('')
    : '<p class="pd-empty">冲突与待核提醒 0 项</p>'

  const noticeHtml = (data.auditNotices || []).length
    ? `<details class="pd-heur-details"><summary>核对提示（${data.auditNotices.length} 项 · 非冲突，可核销或转补证）</summary>
        ${data.auditNotices
          .map((nt, i) => {
            const cardKey = `notice:${nt.id || i}`
            const resolvedTgs = registerTargetGroup(cardKey, nt.topic, nt.targets || [])
            return `<div class="pd-card">
              <div class="pd-card-top"><strong>${esc(nt.topic)}</strong><span class="f-tag ok">核对提示</span></div>
              <p>${esc(nt.text)}</p>
              ${renderTargetsStrip(cardKey, resolvedTgs)}
              <div class="line wrap">${renderAuditActions(nt, 'notice', i, cardKey, resolvedTgs)}</div>
            </div>`
          })
          .join('')}
      </details>`
    : ''

  const disposedAuditHtml = (data.disposedAudits || []).length
    ? `<details class="pd-heur-details"><summary>已处置的规则提醒（${data.disposedAudits.length} 项 · 可随时撤销）</summary>
        ${data.disposedAudits
          .map((da, idx) => {
            const cardKey = `done:${da.id || idx}`
            const resolvedTgs = registerTargetGroup(cardKey, da.topic, da.targets || [])
            const stTag =
              da.state === 'verified'
                ? '<span class="f-tag ok">已核相符/说明</span>'
                : da.state === 'to_gap'
                  ? `<span class="f-tag agr">已转补证（${da.linkedGapStatus === 'verified' ? '已核实' : da.linkedGapStatus === 'received' ? '已收到' : '待补'}）</span>`
                  : '<span class="f-tag warn">保留分歧</span>'
            return `<div class="pd-card">
              <div class="pd-card-top"><strong>${esc(da.topic)}</strong>${stTag}</div>
              <p>${esc(da.reason || da.text)}${da.actor ? ` <small class="muted">· ${esc(da.actor)}</small>` : ''}</p>
              ${renderTargetsStrip(cardKey, resolvedTgs)}
              <div class="line wrap">
                ${resolvedTgs.length === 1 ? btn('pdtarget:' + encodeURIComponent(cardKey) + ':0', '看原图', 'outline tiny') : ''}
                ${btn('openissuesfor:done:' + idx, '查看关联争点', 'plain tiny')}
                ${btn('pdaudit:' + encodeURIComponent(da.id) + ':revert', '撤销处理', 'outline tiny')}
              </div>
            </div>`
          })
          .join('')}
      </details>`
    : ''

  const dupHtml = data.duplicates.length
    ? data.duplicates
        .map(
          (p) => `<div class="pd-card">
            <div class="pd-card-top"><strong>疑似同笔 · ${esc(p.amount_yuan)} 元</strong><span class="f-tag warn">${p.match_strength === 'strong' ? '同流水号' : '同日同额'}</span></div>
            <p>${esc(p.reason)}</p>
            <div class="line wrap">${btn('pddedup:' + esc(p.pair_key), '对比凭证', 'solid tiny')}</div>
          </div>`,
        )
        .join('')
    : '<p class="pd-empty">疑似同笔 0 组</p>'

  const readHtml = data.readIssues.length
    ? data.readIssues
        .map((ri, i) => {
          const moreItems =
            (ri.kind === 'coverage' ? btn('pdcov:' + esc(ri.key) + ':confirm_irrelevant', '排除', 'plain tiny') : '') +
            btn(
              'quickgap:read:' + i,
              ri.rawKind === 'ocr_divergence' || ri.rawKind === 'ocr_blind_region' ? '调原件/补证' : '加入补证',
              'plain tiny',
            )
          const hasPrimary = ri.kind === 'coverage' && (ri.rawKind === 'ocr_divergence' || ri.rawKind === 'ocr_blind_region')
          return `<div class="pd-card">
            <div class="pd-card-top"><strong>${esc(ri.title)}</strong><span class="f-tag warn">${esc(ri.label)}</span></div>
            <p>${esc(ri.detail.slice(0, 110))}</p>
            <div class="line wrap">
              ${hasPrimary ? btn('pdcov:' + esc(ri.key) + ':ocr_reviewed', '已核原图', 'solid tiny') : ''}
              ${btn('pdjump:' + esc(ri.doc) + ':' + (ri.page || 0) + ':' + esc(ri.item || '') + ':' + esc(ri.sid || ''), '定位原图', 'outline tiny')}
              ${ri.kind === 'coverage' && ri.rawKind === 'ocr_divergence' ? btn('pdcovlink:' + esc(ri.key), '关联争点', 'plain tiny') : ''}
              ${
                hasPrimary
                  ? `<details class="pd-more"><summary class="text tiny" aria-label="更多处理">更多…</summary><div class="pd-more-menu">${moreItems}</div></details>`
                  : moreItems
              }
            </div>
          </div>`
        })
        .join('')
    : '<p class="pd-empty">原文待辨 0 项</p>'

  const ds = data.docStats
  const renderUnfinishedRow = ({ doc, prog }) =>
    `<div class="pd-doc-row"><span class="truncate">${esc(doc.title)}</span><div class="line">${
      prog.state === 'key_only'
        ? `<small class="pd-key-tag">重点已核 · 余 ${prog.pendingOther} 条</small>`
        : `<small class="muted">未核</small>`
    }${btn('pdopendoc:' + esc(doc.id) + ':' + (prog.state === 'key_only' ? '1' : '0'), prog.state === 'key_only' ? '看剩余' : '去阅卷', 'outline tiny')}</div></div>`
  const extraUnfinished = ds.unfinishedDocs.slice(8)
  const docProgHtml = `<div class="pd-doc-summary">
    <span>整份已核 <b>${ds.full} / ${ds.total}</b></span>
    ${ds.keyOnly ? `<span>重点已核 <b>${ds.keyOnly}</b></span>` : ''}
    ${ds.pending ? `<span>未核 <b>${ds.pending}</b></span>` : ''}
  </div>${
    ds.unfinishedDocs.length
      ? `<div class="pd-doc-list">${ds.unfinishedDocs.slice(0, 8).map(renderUnfinishedRow).join('')}</div>${
          extraUnfinished.length
            ? `<details class="pd-heur-details mt6"><summary>展开其余 ${extraUnfinished.length} 份未核材料</summary><div class="pd-doc-list">${extraUnfinished.map(renderUnfinishedRow).join('')}</div></details>`
            : ''
        }`
      : '<p class="pd-empty">全部有效材料已整份核完。</p>'
  }`

  const lowConfHtml = data.lowConfDocs.length
    ? `<details class="pd-heur-details"><summary>字迹较模糊（${data.lowConfDocs.length} 份材料 / ${data.lowConfTotal} 处 · 按材料汇总）</summary>
        <div class="pd-doc-list">${data.lowConfDocs
          .map((grp) => {
            return `<details><summary>${esc(grp.docTitle)} · ${grp.items.length} 处</summary>
              ${grp.items.map((ri) => `<div class="pd-card">
                <p>第 ${ri.page + 1} 页 · ${esc((ri.detail || ri.title || '').slice(0, 110))}</p>
                <div class="line wrap">
                  ${btn('pdjump:' + esc(ri.doc) + ':' + ri.page + '::' + esc(ri.sid), '定位原图', 'outline tiny')}
                  ${btn('pdcov:' + esc(ri.key) + ':ocr_reviewed', '已核原图', 'solid tiny')}
                  ${btn('pdcov:' + esc(ri.key) + ':confirm_irrelevant', '排除', 'text tiny')}
                </div></div>`).join('')}</details>`
          })
          .join('')}</div>
      </details>`
    : ''

  const chatClaimsHtml = data.chatClaims.length
    ? `<details class="pd-heur-details"><summary>聊天陈述待核（${data.chatClaims.length} 组 · 单方陈述）</summary>
        ${data.chatClaims
          .map((cf, idx) => {
            const cardKey = `chat:${cf.id || idx}`
            const resolvedTgs = registerTargetGroup(cardKey, cf.topic.replace(/^聊天陈述 ·\s*/, ''), cf.targets || [])
            return `<div class="pd-card">
              <div class="pd-card-top"><strong>${esc(cf.topic.replace(/^聊天陈述 ·\s*/, ''))}</strong><span class="f-tag">单方陈述</span></div>
              <p>${esc(cf.text.slice(0, 120))}${cf.text.length > 120 ? '…' : ''}</p>
              ${renderTargetsStrip(cardKey, resolvedTgs)}
              ${
                resolvedTgs.length === 1
                  ? `<div class="line wrap">${btn('pdtarget:' + encodeURIComponent(cardKey) + ':0', '看原图', 'outline tiny')}</div>`
                  : ''
              }
            </div>`
          })
          .join('')}
      </details>`
    : ''

  const heurHtml = data.heuristics.length
    ? `<details class="pd-heur-details"><summary>可能遗漏（${data.heuristics.length} 项 · 按需展开）</summary>
        ${data.heuristics
          .map(
            (h, i) => `<div class="pd-card">
              <div class="pd-card-top"><strong>${esc(h.docTitle)} 第 ${h.page + 1} 页</strong><span class="f-tag">${esc(h.label)}</span></div>
              <p>${esc(h.detail.slice(0, 110))}</p>
              <div class="line wrap">
                ${btn('pdjump:' + esc(h.doc) + ':' + (h.page || 0) + '::' + esc(h.sid || ''), '看原图并摘录', 'outline tiny')}
                ${btn('pdcov:' + esc(h.key) + ':keep_pending', '暂留', 'plain tiny')}
                ${btn('pdcov:' + esc(h.key) + ':confirm_irrelevant', '排除', 'text tiny')}
                ${btn('quickgap:heur:' + i, '加入补证', 'text tiny')}
              </div>
            </div>`,
          )
          .join('')}
      </details>`
    : '<p class="pd-empty">可能遗漏 0 项</p>'

  wrap.innerHTML = `<aside class="pending-drawer" role="dialog" aria-label="待核事项">
      <div class="pd-head bar">
        <h3>待核事项</h3>
        ${ib('closepending', 'close', '关闭待核侧栏')}
      </div>
      <div class="pd-stats-bar">
        ${data.reorgReviews.length ? `<span>重整差异 <b>${data.reorgReviews.length}</b></span>` : ''}
        <span>冲突 <b>${data.conflicts.length}</b></span>
        <span>疑似同笔 <b>${data.duplicates.length}</b></span>
        <span>待辨留疑 <b>${data.readIssues.length}</b></span>
        <span>可能遗漏 <b>${data.heuristics.length}</b></span>
        ${data.lowConfTotal ? `<span>模糊 <b>${data.lowConfDocs.length}份</b></span>` : ''}
      </div>
      <div class="pd-body">
        ${reorgHtml ? `<section class="pd-sec"><h4>重整人工差异待核（${data.reorgReviews.length}）</h4>${reorgHtml}</section>` : ''}
        <section class="pd-sec"><h4>冲突与待核提醒（${data.conflicts.length}）</h4>${conflictHtml}${noticeHtml}${disposedAuditHtml}</section>
        <section class="pd-sec"><h4>疑似同笔凭证（${data.duplicates.length}）</h4>${dupHtml}</section>
        <section class="pd-sec"><h4>原文待辨与留疑（${data.readIssues.length}）</h4>${readHtml}${lowConfHtml}</section>
        <section class="pd-sec"><h4>未核材料进度</h4>${docProgHtml}</section>
        ${chatClaimsHtml ? `<section class="pd-sec">${chatClaimsHtml}</section>` : ''}
        <section class="pd-sec">${heurHtml}</section>
      </div>
    </aside>
    <div class="pd-backdrop" data-do="closepending"></div>`

  host.append(wrap)
  if (prevScroll) {
    const bodyEl = wrap.querySelector('.pd-body')
    if (bodyEl) bodyEl.scrollTop = prevScroll
  }
  // 缓存供「加入补证」读取上下文
  S._pendingCache = data
}

export function syncPendingTriggerBtn() {
  document.querySelectorAll('.pending-trigger').forEach((btnEl) => {
    const tmp = document.createElement('div')
    tmp.innerHTML = pendingButtonHtml()
    btnEl.replaceWith(tmp.firstElementChild)
  })
}

Object.assign(actions, {
  togglepending: () => {
    S.pendingDrawerOpen = !S.pendingDrawerOpen
    renderPendingDrawer()
    syncPendingTriggerBtn()
  },
  closepending: () => {
    S.pendingDrawerOpen = false
    renderPendingDrawer()
    syncPendingTriggerBtn()
  },
  pdopendoc: (docId, expandRest = '0') => {
    const d = byId(docId)
    if (!d) return
    if (matchMedia('(max-width: 820px)').matches) {
      S.pendingDrawerOpen = false
      renderPendingDrawer()
      syncPendingTriggerBtn()
    }
    if (modal.open) close(false)
    showWorkspace('reading')
    select(d, 0)
    if (expandRest === '1') S.expanded = true
    draw()
  },
  pdtarget: (encCardKey, idxStr = '0') => {
    const cardKey = decodeURIComponent(encCardKey || '')
    const grp = S._pendingTargetMap?.get(cardKey)
    const idx = Math.max(0, Number(idxStr) || 0)
    const tg = grp?.targets?.[idx]
    if (!tg) return toast('未找到该原件出处，请重新打开待核侧栏')
    if (grp.targets.length >= 2) {
      S.pendingNav = {
        caseId: S.c?.id || '',
        cardKey,
        topic: grp.topic || '',
        targets: grp.targets,
        activeIdx: idx,
      }
    } else {
      S.pendingNav = null
    }
    if (matchMedia('(max-width: 820px)').matches) {
      S.pendingDrawerOpen = false
      renderPendingDrawer()
      syncPendingTriggerBtn()
    }
    const ok = navigateToTarget(tg, { closeModal: true })
    if (ok && S.pendingDrawerOpen) syncActiveTargetChips()
  },
  pdnavstep: (deltaStr = '1') => {
    const nav = S.pendingNav
    if (!nav || nav.caseId !== S.c?.id || !(nav.targets || []).length) return
    const total = nav.targets.length
    const delta = Number(deltaStr) || 1
    const nextIdx = (nav.activeIdx + delta + total) % total
    nav.activeIdx = nextIdx
    const ok = navigateToTarget(nav.targets[nextIdx], { closeModal: true })
    if (ok && S.pendingDrawerOpen) syncActiveTargetChips()
  },
  clearpendingnav: () => {
    S.pendingNav = null
    draw()
    if (S.pendingDrawerOpen) syncActiveTargetChips()
  },
  pdjump: (docId, pageStr = '0', itemId = '', sid = '') => {
    if (matchMedia('(max-width: 820px)').matches) {
      S.pendingDrawerOpen = false
      renderPendingDrawer()
      syncPendingTriggerBtn()
    }
    navigateToTarget(
      {
        doc: docId,
        page: Number(pageStr) || 0,
        item: itemId || '',
        sids: sid ? [sid] : [],
      },
      { closeModal: true },
    )
  },
  pddedup: async (pk) => {
    if (matchMedia('(max-width: 820px)').matches) {
      S.pendingDrawerOpen = false
      renderPendingDrawer()
      syncPendingTriggerBtn()
    }
    S.issueTab = 'table'
    await actions.issues()
    actions.issuededup(pk)
  },
  openissues: async (tab = 'table') => {
    if (matchMedia('(max-width: 820px)').matches) {
      S.pendingDrawerOpen = false
      renderPendingDrawer()
      syncPendingTriggerBtn()
    }
    S.issueTab = tab
    await actions.issues()
  },
  pdcov: async (key, action) => {
    let reason = ''
    if (action === 'confirm_irrelevant') {
      reason =
        (await askPrompt('请填写排除理由（必填），原件改动时会自动重新提醒。', '', {
          title: '排除待核项',
          okText: '确认排除',
          placeholder: '例如：该页为装订说明页，与争议无关',
        })) || ''
      if (!reason.trim()) return toast('未填写理由，已取消')
    } else if (action === 'ocr_reviewed') {
      reason =
        await askPrompt('可填写原图核对说明（选填，原件改动时自动重开）。', '已对照原图核对一致', {
          title: '标记已核原图',
          okText: '确认已核原图',
          placeholder: '例如：已核对原图，以清晰数字为准',
        })
      if (reason == null) return
    }
    await api(S.c.id + '/coverage', JSON.stringify({ key, action, reason }))
    S.c = await api(S.c.id)
    S.d = byId(S.d.id) || S.c.docs[0]
    renderPendingDrawer()
    syncPendingTriggerBtn()
    toast(
      action === 'confirm_irrelevant'
        ? '已排除'
        : action === 'ocr_reviewed'
          ? '已标记「已核原图」（原文改动将自动重开）'
          : '已暂留待核',
    )
  },
  pdcovlink: async (key) => {
    const origin = S.c
    const table = await api(origin.id + '/issues')
    if (origin !== S.c) return
    const options = (table.issues || []).map((g) =>
      `<option value="${esc(g.issue_id)}">${esc(g.issue_id)} · ${esc(g.title)}</option>`,
    ).join('')
    if (!options) return toast('当前尚无可关联的争点')
    dialog(
      '关联到争点',
      `<label>选择本案争点 <select id="pdIssueChoice"><option value="">请选择</option>${options}</select></label>`,
      btn('close', '取消', 'outline') + btn('pdsavelink:' + esc(key), '确认关联', 'solid'),
      'pdlink',
    )
  },
  pdsavelink: async (key) => {
    const issueId = $('#pdIssueChoice')?.value
    if (!issueId) return toast('请先选择争点')
    await api(
      S.c.id + '/coverage',
      JSON.stringify({ key, action: 'link_issue', issue_id: issueId.trim(), reason: `已关联争点 ${issueId.trim()}` }),
    )
    close()
    S.c = await api(S.c.id)
    S.d = byId(S.d.id) || S.c.docs[0]
    renderPendingDrawer()
    syncPendingTriggerBtn()
    toast(`已关联到争点 ${issueId.trim()}`)
  },
  pdaudit: async (encAuditId, action) => {
    const audit_id = decodeURIComponent(encAuditId)
    const item = (S.c?.deliverables?.internal?.audit_items || []).find((x) => x.id === audit_id)
    const fp = item?.fingerprint || ''
    if (action === 'to_gap') {
      const defaultQ = item?.saved_question || `关于「${item?.topic || '核查事项'}」，请协助核实并提供相应原始书面凭证或说明。`
      S.auditGapDraft = { audit_id, fingerprint: fp, topic: item?.topic || '' }
      dialog(
        '规则提醒转补证',
        `<div class="quick-gap-form">
          <small class="muted">保留已有问题和补证进度。转补证只记录后续工作。</small>
          <label class="mt8">内部转补证说明 <small>仅内部底稿可见</small><input id="agReason" maxlength="300" value="${esc('需委托人核实并补充原件凭证')}"></label>
          <label>给委托人看的问题 <small>已有问题请在委托人清单编辑</small><textarea id="agQuestion" ${item?.saved_question ? 'readonly' : ''} rows="3" maxlength="400">${esc(defaultQ)}</textarea></label>
        </div>`,
        btn('close', '取消', 'outline') + btn('saveauditgap', '确认转补证', 'solid'),
        'auditgap',
      )
      $('#agQuestion')?.focus()
      return
    }
    let reason = ''
    if (action === 'verified') {
      reason =
        (await askPrompt('请填写内部核对说明（必填，仅内部底稿留存，不进入对外稿；原文变更自动重开）。', '', {
          title: '已核相符 / 已核说明',
          okText: '确认已核',
          placeholder: '例如：已核对工商信息与银行回单，确认付款主体一致',
        })) || ''
      if (!reason.trim()) return toast('未填写理由，已取消')
    } else if (action === 'keep_divergence') {
      reason =
        (await askPrompt('请填写保留分歧的内部说明（必填，将如实保留于内部底稿与导出摘要）。', '', {
          title: '保留分歧',
          okText: '确认保留分歧',
          placeholder: '例如：两份文书薪资口径不同，留待庭审举证质证',
        })) || ''
      if (!reason.trim()) return toast('未填写理由，已取消')
    }
    S.c = await api(
      S.c.id + '/deliverables',
      JSON.stringify({ op: 'audit_dispose', audit_id, action, reason, fingerprint: fp }),
    )
    S.d = byId(S.d?.id) || S.c.docs[0]
    renderPendingDrawer()
    syncPendingTriggerBtn()
    if (S.workspace === 'deliverables') actions.deliverables()
    toast(
      action === 'verified'
        ? '已标记「已核相符/说明」，已退出未处理数'
        : action === 'keep_divergence'
          ? '已标记「保留分歧」（不自动销账）'
          : action === 'defer'
            ? '已标记「暂不处理」（仍保留于未处理提醒）'
            : '已撤销规则提醒处理',
    )
  },
  saveauditgap: async () => {
    const draft = S.auditGapDraft
    if (!draft) return
    const reason = $('#agReason')?.value.trim() || ''
    const question = $('#agQuestion')?.value.trim() || ''
    if (!reason && !question) return toast('请填写内部说明或补证问题')
    S.c = await api(
      S.c.id + '/deliverables',
      JSON.stringify({
        op: 'audit_dispose',
        audit_id: draft.audit_id,
        action: 'to_gap',
        reason,
        question,
        fingerprint: draft.fingerprint,
      }),
    )
    S.d = byId(S.d?.id) || S.c.docs[0]
    S.auditGapDraft = null
    close(false)
    renderPendingDrawer()
    syncPendingTriggerBtn()
    if (S.workspace === 'deliverables') actions.deliverables()
    toast('已转入委托人补证清单（未升级事实采信）')
  },
  pdreorg: async (encReviewId, action) => {
    const review_id = decodeURIComponent(encReviewId)
    S.c = await api(S.c.id + '/reading', JSON.stringify({ op: 'resolve_reorg_review', review_id, action }))
    S.d = byId(S.d.id) || S.c.docs[0]
    draw(true)
    renderPendingDrawer()
    syncPendingTriggerBtn()
    toast('已处理重整差异项')
  },
})
