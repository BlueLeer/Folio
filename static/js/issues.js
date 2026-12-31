/** 「争点与对账」弹窗（6 列争点核验表、原图 4 级渐进展开、WP2 异常队列与 WP3 款项台账）。 */

import { $, NATURE_LABELS, all, btn, esc, modal } from './dom.js'
import { S, actions, byId, pageRotation } from './state.js'
import { askPrompt, close, dialog, toast } from './ui.js'
import { api, triggerExportDownload } from './api.js'
import { draw, ensureWorkspaceShell, select, showWorkspace } from './viewer.js'
import { renderExportBannerFor, renderMatrixView, renderTimelineView, renderTopBar } from './facts.js'
import { navigateToTarget } from './pending_drawer.js'

let issueReqSeq = 0

// 同页可能有多笔流水或多个时刻。按引用范围交集占比排序，完整命中优先。
function matchIssueRef(ref, target) {
  if (ref.doc !== target.doc || (ref.page ?? 0) !== (target.page ?? 0)) return 0
  if (target.item && target.item === ref.item) return 12
  const item = target.item && byId(target.doc)?.items?.find((it) => it.id === target.item)
  const wanted = new Set(target.sids?.length ? target.sids : item?.sids || [item?.sid].filter(Boolean))
  if (!wanted.size) return target.item ? 0 : 1
  const found = new Set(ref.sids || [])
  let common = 0
  for (const sid of found) if (wanted.has(sid)) common++
  return common ? 2 + (8 * common) / (wanted.size + found.size - common) : 0
}

export function issueRefKey(ref) {
  if (!ref || !ref.doc) return ''
  return JSON.stringify([
    ref.doc, ref.page ?? 0, ref.item, ref.ref_id, ref.id, ref.sids, ref.regions, ref.quote, ref.label,
  ])
}

export function issueEffectivePage(ref) {
  const targetDoc = byId(ref.doc)
  const totalPages = (targetDoc && targetDoc.pages) || ref.total_pages || 1
  const basePg = ref.page || 0
  const offset = S.issuePreview.level === 4 ? S.issuePreview.pageOffset || 0 : 0
  return Math.max(0, Math.min(totalPages - 1, basePg + offset))
}

export function regIssueRef(ref) {
  const idx = S.issueRefStore.length
  S.issueRefStore.push(ref)
  return idx
}

export function emptyIssuePreview(clearedNotice = '') {
  return { mode: 'empty', refIdx: -1, refKey: '', level: 1, pageOffset: 0, pairKey: '', txId: '', clearedNotice }
}

export const EXC_KIND_LABELS = {
  unexplained_material: '这段原文尚未摘录',
  unabsorbed_qualifier: '邻近有限定条件',
  ocr_blind_region: '这一页有区域看不清',
  ocr_divergence: '识别有差异',
  ocr_low_confidence: '字迹较模糊',
  page_unreadable: '这一页看不清',
  doc_truncated: '长材料未读全',
}

export function renderIssuePreviewHtml() {
  if (!S.issueData) return '<div class="issue-empty">加载争点核验数据中…</div>'
  if (S.issuePreview.mode === 'dedup') {
    const pair = (S.issueData.dedup_pairs || []).find((p) => p.pair_key === S.issuePreview.pairKey)
    if (!pair) return '<div class="issue-empty">未找到该疑似重复凭证对。</div>'
    const vs = pair.voucher_details || []
    const cards = vs
      .map((v, i) => {
        const refIdx = regIssueRef(v.source_ref)
        return `<div class="dedup-card">
          <div class="line"><strong>凭证 ${i + 1} · ${esc(v.doc_title)}</strong><span class="pill">第 ${v.page + 1} 页</span></div>
          <dl class="dedup-kv">
            <dt>金额</dt><dd><b>${esc(v.amount_yuan)} 元</b></dd>
            <dt>日期</dt><dd>${esc(v.occurred_at || '未载明')}</dd>
            <dt>银行参考号</dt><dd><code>${esc(v.bank_reference)}</code></dd>
            <dt>对方户名</dt><dd>${esc(v.counterparty)}</dd>
          </dl>
          <p class="dedup-quote">「${esc(v.quote)}」</p>
          ${btn('issueref:' + refIdx + ':1', '展开该凭证原图', 'outline tiny')}
        </div>`
      })
      .join('')
    const singleAmt = Number(pair.amount_fen || 0) / 100
    const fmtAmt = (n) => n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    return `<div class="issue-drawer">
      <div class="line"><h4>对比凭证（${pair.match_strength === 'strong' ? '同流水号' : '同日同额'}）</h4><span class="pill">${esc(pair.status === 'same_tx' ? '已确认为同一笔' : pair.status === 'separate_tx' ? '已确认为两笔' : '待确定')}</span></div>
      <p class="hint">${esc(pair.reason)}</p>
      <div class="dedup-grid">${cards}</div>
      <div class="dedup-impact">
        <div><strong>对余额的影响：</strong></div>
        <ul>
          <li>选「同一笔」：仅计一次 <b>${fmtAmt(singleAmt)} 元</b>（避免重复扣减欠款）</li>
          <li>选「两笔独立」：两笔均计入已付，合计 <b>${fmtAmt(singleAmt * 2)} 元</b></li>
          <li>选「暂不确定」：余额保持「待核」，不输出确定欠款额</li>
        </ul>
      </div>
      <label class="small-lbl">核对说明（仅内部留存）<input id="dedupReason" placeholder="例如：同流水号一笔款 / 银行分两笔入账" value="${esc(pair.decision_reason || '')}"></label>
      <div class="line wrap">
        ${btn('pairdec:' + pair.pair_key + ':same_tx', '同一笔（只计一次）', 'solid tiny')}
        ${btn('pairdec:' + pair.pair_key + ':separate_tx', '两笔独立', 'outline tiny')}
        ${btn('pairdec:' + pair.pair_key + ':pending', '暂不确定', 'plain tiny')}
      </div>
    </div>`
  }
  if (S.issuePreview.mode === 'alloc') {
    const tx = (S.issueData.transactions || []).find((t) => t.transaction_id === S.issuePreview.txId)
    if (!tx) return '<div class="issue-empty">未找到该笔交易记录。</div>'
    const curAllocs = (S.issueData.allocations || []).filter((a) => a.transaction_id === tx.transaction_id)
    const obOpts = (S.issueData.obligations || [])
      .map((o) => `<option value="${esc(o.obligation_id)}">${esc(o.title)}（约定 ${esc(o.agreed_yuan)} 元）</option>`)
      .join('')
    const allocList = curAllocs
      .map(
        (a) =>
          `<div class="line alloc-row"><span>${esc(a.obligation_title)}：<b>${esc(a.amount_yuan)} 元</b></span>${btn(
            'rmalloc:' + tx.transaction_id + ':' + a.obligation_id,
            '移除',
            'plain tiny',
          )}</div>`,
      )
      .join('')
    return `<div class="issue-drawer">
      <div class="line"><h4>跨合同款项分配 · ${esc(tx.transaction_id)}</h4><span class="pill">${esc(tx.amount_yuan)} 元</span></div>
      <p class="hint">总额守恒校验：已分配 <b>${(tx.allocated_fen / 100).toFixed(2)} 元</b> · 未归属 <b>${(tx.unallocated_fen / 100).toFixed(2)} 元</b>（超额将被系统拦截）。</p>
      <div class="alloc-list">${allocList || '<p class="hint">尚未分配合同归属。</p>'}</div>
      ${
        obOpts
          ? `<div class="alloc-form">
              <label class="small-lbl">目标合同/订单<select id="allocOb">${obOpts}</select></label>
              <label class="small-lbl">本次分配金额（元）<input id="allocAmt" type="number" step="0.01" min="0.01" placeholder="如 30000" value="${(tx.unallocated_fen / 100).toFixed(2)}"></label>
              <label class="small-lbl">分配说明（选填，仅内部）<input id="allocNote" placeholder="如：买方确认其中2万归属旧订单"></label>
              ${btn('savealloc:' + tx.transaction_id, '保存分配（校验守恒）', 'solid tiny')}
            </div>`
          : '<p class="hint">当前尚无合同义务记录，可先在下方新增一个合同/订单义务。</p>'
      }
      <details class="add-ob-box"><summary>+ 新增其他合同/旧订单义务（用于跨合同拆分）</summary>
        <div class="alloc-form">
          <label class="small-lbl">订单/合同名称<input id="newObTitle" placeholder="例如：2024年旧订单合同"></label>
          <label class="small-lbl">约定金额（元）<input id="newObAmt" type="number" step="0.01" min="0.01" placeholder="如 40000"></label>
          ${btn('addob', '新增合同义务', 'outline tiny')}
        </div>
      </details>
    </div>`
  }
  const ref =
    S.issuePreview.mode === 'source' && S.issuePreview.refIdx >= 0 ? S.issueRefStore[S.issuePreview.refIdx] : null
  const refValid = Boolean(ref && ref.doc && (!S.issuePreview.refKey || issueRefKey(ref) === S.issuePreview.refKey))
  if (!refValid) {
    return `<div class="issue-empty">
      ${S.issuePreview.clearedNotice ? `<div class="warn">${esc(S.issuePreview.clearedNotice)}</div>` : ''}
      <h4>原文核对</h4>
      <p>点击左侧任意出处即可在此展开原图，支持切换「原文 / 段落 / 整页 / 前后页」。</p>
    </div>`
  }
  const lv = S.issuePreview.level || 1
  const targetDoc = byId(ref.doc)
  const totalPages = (targetDoc && targetDoc.pages) || ref.total_pages || 1
  const curPg = issueEffectivePage(ref)
  const rot = targetDoc && targetDoc.refs?.[curPg] ? pageRotation(targetDoc, curPg) : 0
  const imgUrl = `/api/${S.c.id}/page/${encodeURIComponent(ref.doc)}/${curPg}?v=${S.c.version}`
  const isSamePg = curPg === (ref.page || 0)
  const hlHtml =
    isSamePg && ref.regions && ref.regions.length
      ? ref.regions
          .map(
            (b) =>
              `<span class="issue-hl" style="left:${(b[0] * 100).toFixed(2)}%;top:${(b[1] * 100).toFixed(2)}%;width:${(b[2] * 100).toFixed(2)}%;height:${(b[3] * 100).toFixed(2)}%"></span>`,
          )
          .join('')
      : ''
  const lvBtns = [
    [1, '原文'],
    [2, '段落'],
    [3, '整页'],
    [4, '前后页'],
  ]
    .map(([k, lbl]) => btn('issuelv:' + k, lbl, lv === k ? 'sub-tab is-on tiny' : 'sub-tab tiny'))
    .join('')
  const pagerHtml =
    lv === 4
      ? `<div class="line pager-bar">
          ${btn('issuepg:-1', '← 上一页', 'outline tiny', curPg <= 0)}
          <span>第 ${curPg + 1} / ${totalPages} 页</span>
          ${btn('issuepg:1', '下一页 →', 'outline tiny', curPg >= totalPages - 1)}
        </div>`
      : ''
  const ctxHtml =
    lv <= 2
      ? `<div class="issue-ctx">
          ${(ref.context_before || []).map((t) => `<p class="ctx-dim">${esc(t)}</p>`).join('')}
          ${ref.quote ? `<p class="ctx-hit">「${esc(ref.quote)}」</p>` : ''}
          ${(ref.context_after || []).map((t) => `<p class="ctx-dim">${esc(t)}</p>`).join('')}
        </div>`
      : ''
  return `<div class="issue-viewer">
    <div class="line wrap viewer-bar">
      <strong class="truncate">${esc(ref.doc_title)} · 第 ${curPg + 1} 页${rot ? `（旋转 ${rot}°）` : ''}</strong>
      <div class="line wrap">${lvBtns}</div>
    </div>
    ${pagerHtml}
    <div class="viewer-frame lv-${lv}" data-lv="${lv}" data-rot="${rot}">
      <div class="issue-rot-frame">
        <div class="issue-rot-sheet">
          <img src="${imgUrl}" alt="${esc(ref.doc_title)} 第 ${curPg + 1} 页" draggable="false">
          ${hlHtml}
        </div>
      </div>
    </div>
    ${ctxHtml}
    <div class="line wrap viewer-foot">
      ${btn('issuejump:' + S.issuePreview.refIdx, '校对原文', 'outline tiny')}
    </div>
  </div>`
}

export function fitIssuePreview() {
  const frame = $('#issuePreviewPane .viewer-frame')
  const img = frame?.querySelector('img')
  const rotFrame = frame?.querySelector('.issue-rot-frame')
  const sheet = frame?.querySelector('.issue-rot-sheet')
  if (!frame || !img || !img.naturalWidth || !rotFrame || !sheet) return
  const lv = +(frame.dataset.lv || 1)
  const rot = +(frame.dataset.rot || 0)
  const baseW = Math.max(240, frame.clientWidth - 16)
  const mul = lv === 1 ? 1.85 : lv === 2 ? 1.32 : 1.0
  const w = Math.round(baseW * mul)
  const ratio = img.naturalHeight / img.naturalWidth
  const sw = rot % 180 ? w / ratio : w
  const sh = sw * ratio
  const h = rot % 180 ? sw : sh
  rotFrame.style.cssText = `width:${Math.round(w)}px;height:${Math.round(h)}px`
  sheet.style.cssText = `width:${Math.round(sw)}px;height:${Math.round(sh)}px;transform:translate(-50%,-50%) rotate(${rot}deg)`
  const hl = frame.querySelector('.issue-hl')
  if (hl && lv <= 2) {
    const fr = frame.getBoundingClientRect()
    const hr = hl.getBoundingClientRect()
    frame.scrollBy({
      left: hr.left + hr.width / 2 - (fr.left + fr.width / 2),
      top: hr.top + hr.height / 2 - (fr.top + fr.height / 2),
      behavior: 'auto',
    })
  } else {
    frame.scrollTo(0, 0)
  }
}

export function bindIssuePreviewImg() {
  const img = $('#issuePreviewPane .viewer-frame img')
  if (!img) return
  if (img.complete && img.naturalWidth) fitIssuePreview()
  else img.onload = fitIssuePreview
}

export function refreshIssuePreviewOnly() {
  const pane = $('#issuePreviewPane')
  if (pane) {
    pane.innerHTML = renderIssuePreviewHtml()
    bindIssuePreviewImg()
  }
}

export function issuesModalFooter() {
  return btn('deliverables', '前往出稿', 'solid tiny')
}

export function renderIssuesModal(opts = {}) {
  S.issueRefStore = []
  if (!S.issueData) return '<p>正在加载争点数据…</p>'
  const sum = S.issueData.summary || {}
  const lsum = S.issueData.ledger_summary || {}
  const cov = S.issueData.coverage || { layers: {}, queue_summary: {}, exceptions: [] }
  const prof = S.issueData.cause_profile || S.c.cause_profile || {}
  const estDraft = prof.sales_draft_allowed ? S.c.deliverables?.export_status?.draft : null
  const visiblePairKeys = new Set()
  const visibleTxIds = new Set()
  const hasFin = Boolean(S.issueData.has_financial_data || lsum.has_financial_data)
  const defaultShowLedger =
    S.issueData.default_show_ledger !== undefined ? Boolean(S.issueData.default_show_ledger) : hasFin
  const accReady = Boolean(lsum.accounting_ready)
  const fmtMoneyOrStatus = (val, unit = ' 元') =>
    !val || val === '尚未核算' || String(val).includes('待核') ? esc(val || '尚未核算') : `${esc(val)}${unit}`

  const issueCatCnt =
    sum.issue_group_count ?? (S.issueData.issues || []).filter((g) => !['G-99', 'I-99', 'L-99'].includes(g.issue_id)).length
  const tabsHtml = `<div class="bar wrap mb6"><div class="f-tabs sub-tabs">
    ${btn('issuetab:table', `争点（${issueCatCnt}大项 · ${sum.total_rows || 0}条）`, S.issueTab === 'table' ? 'sub-tab is-on tiny' : 'sub-tab tiny')}
    ${btn('issuetab:timeline', '时间线', S.issueTab === 'timeline' ? 'sub-tab is-on tiny' : 'sub-tab tiny')}
    ${btn('issuetab:matrix', '对照表', S.issueTab === 'matrix' ? 'sub-tab is-on tiny' : 'sub-tab tiny')}
  </div><div class="line wrap">
    ${!defaultShowLedger ? btn('toggleledger', S.showLedger ? '收起款项对账' : '打开款项对账', 'outline tiny') : ''}
    ${btn('addcustomissue', '+ 自建争点', 'outline tiny')}
    ${btn('brief', prof.confirmed ? '案由：' + esc(prof.display_label || prof.cause || '已确认') : '设置案由与代理方', 'plain tiny')}
  </div></div>`

  const modeBanner =
    sum.issue_mode === 'mode_a'
      ? `<div class="issue-note-bar bar wrap"><small><strong>全案精读视图（模式 A${sum.facts_engine ? ` · ${esc(sum.facts_engine)}` : ''}）</strong>：已跨材料归并 <b>${sum.total_rows || 0}</b> 条事实命题，每条均经本机回查原图坐标。</small>${btn('brain', '重新/增量精读', 'plain tiny')}</div>`
      : `<div class="issue-note-bar bar wrap"><small><strong>纯本机初筛视图</strong>：当前按单文档摘录归类${
          sum.chat_collapsed_items
            ? `（已将 ${sum.chat_collapsed_items} 条零散聊天摘录折叠为 ${sum.chat_grouped_rows} 条线索）`
            : ''
        }，尚未跨材料归并；可启用本机 CLI / 外部强模型执行全案精读大幅降噪。</small>${btn('brain', '全案精读（模式 A）', 'outline tiny')}</div>`

  const draftScopeNote =
    modeBanner +
    (prof.confirmed && prof.draft_supported === false && prof.draft_support_note
      ? `<div class="issue-note-bar"><small>${esc(prof.draft_support_note)}</small></div>`
      : '')

  const isLaborLedger = S.issueData.ledger_mode === 'labor_income'
  const lis = S.issueData.labor_income_summary || {}
  const ledgerStrip =
    defaultShowLedger || S.showLedger
      ? isLaborLedger
        ? `<div class="ledger-strip">
    <span>银行入账合计：<b>${fmtMoneyOrStatus(lis.total_in_yuan || lsum.confirmed_in_yuan, accReady ? ' 元' : '')}</b></span>
    <span>付款方证据：<b>${lis.with_counterparty_count ?? 0}/${lis.tx_count ?? 0} 笔有原文户名</b></span>
    <span>计薪期：<b>${esc((lis.pay_periods || []).join('、') || '待核')}</b></span>
    ${lsum.stmt_only_count ? `<span>单方陈述未计入：<b>${esc(lsum.stmt_only_claimed_yuan)} 元</b></span>` : ''}
    ${
      lsum.duplicate_candidates_pending
        ? `<button type="button" class="badge-warn badge-warn-btn" data-do="issueflt:pending_dedup" title="点击筛选全部疑似同笔待核条目">疑似同笔待核：${lsum.duplicate_candidates_pending} 组 ▸</button>`
        : ''
    }
  </div>`
        : `<div class="ledger-strip">
    <span>已确认净实付：<b>${fmtMoneyOrStatus(lsum.confirmed_net_paid_yuan, accReady ? ' 元' : '')}</b></span>
    <span>已分配：<b>${fmtMoneyOrStatus(lsum.total_allocated_yuan)}</b></span>
    <span>未归属：<b>${fmtMoneyOrStatus(lsum.total_unallocated_yuan)}</b></span>
    ${lsum.stmt_only_count ? `<span>单方陈述未计入：<b>${esc(lsum.stmt_only_claimed_yuan)} 元</b></span>` : ''}
    ${
      lsum.duplicate_candidates_pending
        ? `<button type="button" class="badge-warn badge-warn-btn" data-do="issueflt:pending_dedup" title="点击筛选全部疑似同笔待核条目">疑似同笔待核：${lsum.duplicate_candidates_pending} 组 ▸</button>`
        : ''
    }
  </div>`
      : ''

  let leftHtml = ''
  if (S.issueTab === 'table') {
    const allRows = S.issueData.rows || []
    const isCatchAll = (iid) => iid === 'G-99' || iid === 'I-99' || iid === 'L-99'
    const coreRows = allRows.filter((r) => !isCatchAll(r.issue_id))
    const otherRowsCount = allRows.length - coreRows.length
    const hasCoreSplit = coreRows.length > 0 && otherRowsCount >= 12
    const effFilter = S.issueFilter === 'core' && !hasCoreSplit ? 'all' : S.issueFilter
    const filterItems = hasCoreSplit
      ? [
          ['core', `核心争点 (${coreRows.length})`],
          ...(S.issueData.issues || []).map((g) => [g.issue_id, `${g.issue_id} ${g.title} (${g.row_count})`]),
          ['all', `全部 (${allRows.length})`],
        ]
      : [
          ['all', '全部争点'],
          ...(S.issueData.issues || []).map((g) => [g.issue_id, `${g.issue_id} ${g.title} (${g.row_count})`]),
        ]
    const filterBtns =
      filterItems
        .map(([k, lbl]) => btn('issueflt:' + k, lbl, effFilter === k ? 'sub-tab is-on tiny' : 'sub-tab tiny'))
        .join('') +
      (effFilter === 'pending_dedup'
        ? btn('issueflt:all', '当前：疑似同笔待核 ×', 'sub-tab is-on tiny')
        : '')
    const rows = allRows.filter((r) =>
      effFilter === 'all'
        ? true
        : effFilter === 'core'
          ? !isCatchAll(r.issue_id)
          : effFilter === 'pending_dedup'
            ? r.status === 'pending_dedup' || Boolean(r.pair_key)
            : r.issue_id === effFilter,
    )
    const trs = rows
      .map((r) => {
        if (r.pair_key) visiblePairKeys.add(r.pair_key)
        if (r.transaction_id) visibleTxIds.add(r.transaction_id)
        const supHtml = (r.support_refs || [])
          .map((sr) => btn('issueref:' + regIssueRef(sr) + ':1', esc(sr.label), 'anchor tiny'))
          .join('')
        const cntHtml = (r.counter_items || [])
          .map((ci) => {
            if (ci.kind === 'duplicate_candidate') {
              if (ci.pair_key) visiblePairKeys.add(ci.pair_key)
              return `<div class="cnt-item warn">${esc(ci.text)}</div>`
            }
            const refBtn = ci.source_ref ? ' ' + btn('issueref:' + regIssueRef(ci.source_ref) + ':1', '看原图', 'anchor tiny') : ''
            return `<div class="cnt-item">${esc(ci.text)}${refBtn}</div>`
          })
          .join('')
        const encRowId = encodeURIComponent(r.row_id)
        const qualBlockHtml = r.counter_checked_qualified
          ? `<div class="cnt-item warn"><span class="f-tag warn">已核查，有限定</span> ${esc(r.counter_qualification_note)}<div class="line wrap mt4">${btn('counterqual:' + encRowId, '编辑限定', 'text tiny')}${btn('counterchk:' + encRowId + ':unchecked', '撤销', 'text tiny')}</div></div>`
          : r.counter_checked_none && !cntHtml
            ? `<div class="line wrap"><span class="f-tag ok">已核查，暂未发现</span>${btn('counterchk:' + encRowId + ':unchecked', '撤销', 'text tiny')}</div>`
            : `<div class="line wrap cnt-quiet-acts">${r.counter_check_stale ? '<span class="f-tag danger">原核查已失效</span>' : ''}${!cntHtml ? '<small class="muted nowrap">未核查</small>' : ''}<details class="cnt-more"><summary class="text tiny" title="登记反证或限定核查结果">核查 ▾</summary><div class="row-more-menu">${!cntHtml ? btn('counterchk:' + encRowId + ':checked_none', '标为无反证', 'plain tiny') : ''}${btn('counterqual:' + encRowId, '标为有限定…', 'plain tiny')}</div></details></div>`
        const canAdopt =
          !r.lawyer_adopted &&
          r.fact_kind !== 'stmt_only' &&
          r.fact_kind !== 'est' &&
          r.status !== 'pending_dedup' &&
          r.status !== 'pending_allocation'
        let primaryAct = ''
        const secondaryActs = []
        if (r.pair_key) {
          primaryAct = btn('issuededup:' + r.pair_key, '对比凭证', 'solid tiny')
        } else if (!isLaborLedger && r.transaction_id && r.direction !== 'refund' && r.status !== 'pending_dedup') {
          primaryAct = btn('issuealloc:' + r.transaction_id, '分配归属', 'outline tiny')
          if (!r.source_verified) {
            secondaryActs.push(btn('rowver:' + encRowId + ':source_verified', '标记已核原文', 'plain tiny'))
          }
          if (canAdopt) {
            secondaryActs.push(btn('rowver:' + encRowId + ':adopted', '标记律师采信', 'plain tiny'))
          }
        } else if (r.status !== 'pending_dedup') {
          if (!r.source_verified) {
            primaryAct = btn('rowver:' + encRowId + ':source_verified', '已核原文', 'outline tiny')
            if (canAdopt) {
              secondaryActs.push(btn('rowver:' + encRowId + ':adopted', '标记律师采信', 'plain tiny'))
            }
          } else if (canAdopt) {
            primaryAct = btn('rowver:' + encRowId + ':adopted', '采信', 'outline tiny')
          }
        }
        if (r.source_verified || r.lawyer_adopted || r.verification_stale) {
          secondaryActs.push(btn('rowver:' + encRowId + ':clear', '撤销核对', 'plain tiny'))
        }
        secondaryActs.push(btn('reassignopen:' + encRowId, '改归争点…', 'plain tiny'))
        if (r.manual_issue_override) {
          secondaryActs.push(btn('reassignundo:' + encRowId, '撤销改归', 'plain tiny'))
        }
        const addGapAct = btn('quickgap:issue:' + encRowId, '加入补证', 'text tiny')
        const rowMenuHtml = `<details class="row-more"><summary class="text tiny" aria-label="更多行操作" title="更多操作（改归争点、撤核）">···</summary><div class="row-more-menu">${secondaryActs.join('')}</div></details>`
        const issueMetaTags =
          (r.manual_issue_override ? '<span class="f-tag agr">人工改归</span>' : '') +
          (r.manual_issue_stale ? '<span class="f-tag warn">原文已改·原改归失效</span>' : '') +
          (r.invalid_issue_id ? `<span class="f-tag warn">原编号 ${esc(r.invalid_issue_id)} 无效·待分配</span>` : '') +
          ((r.ref_issue_ids || []).length
            ? `<small class="muted">另引用：${esc(r.ref_issue_ids.join('、'))}</small>`
            : '')
        const amtRoleHtml = r.amount_role_label
          ? `<span class="amt-role-tag r-${esc(r.amount_role)}">${esc(r.amount_role_label)}</span>`
          : ''
        return `<tr data-row-id="${esc(r.row_id)}" class="${S.focusedIssueRowId === r.row_id ? 'is-focused' : ''}">
          <td data-label="争点"><span class="pill">${esc(r.issue_id)}</span><br><small>${esc(r.issue_title)}</small>${issueMetaTags ? `<div class="mt4 line wrap">${issueMetaTags}</div>` : ''}</td>
          <td data-label="待核命题">${esc(r.proposition)}${isLaborLedger && r.direction === 'in' && r.transaction_id
            ? `<div class="mt4"><small>付款方：${esc(r.counterparty || '未见原文户名')}<br>计薪期：${esc(r.pay_period || '待核')}</small></div>` : ''}</td>
          <td data-label="性质"><span class="kind-tag k-${esc(r.fact_kind)}">${esc(NATURE_LABELS[r.fact_kind] || r.fact_kind_label)}</span>${amtRoleHtml}</td>
          <td data-label="支持来源">${supHtml ? `<div class="sup-list">${supHtml}</div>` : '<small>—</small>'}</td>
          <td data-label="反证／限定">${cntHtml}${qualBlockHtml}</td>
          <td data-label="状态"><span class="st-tag st-${esc(r.status)}">${esc(r.status_label)}</span><div class="mt4 line wrap row-acts">${primaryAct}${addGapAct}${rowMenuHtml}</div></td>
        </tr>`
      })
      .join('')
    const allGroups = S.issueData.issues || []
    const gapSlots = allGroups.filter((g) => !isCatchAll(g.issue_id) && (effFilter === 'all' || effFilter === 'core' || g.issue_id === effFilter))
    const showSlotStrip =
      S.issueData.catalog_source === 'labor_termination' ||
      gapSlots.some((g) => g.not_applicable || (g.workflow_cues || []).length > 0 || g.summary)
    let slotStripHtml = ''
    if (showSlotStrip && gapSlots.length) {
      const missCnt = gapSlots.filter((g) => g.gap_status === 'missing').length
      const stmtCnt = gapSlots.filter((g) => g.gap_status === 'stmt_only').length
      const cntCnt = gapSlots.filter((g) => g.gap_status === 'has_counter').length
      const naCnt = gapSlots.filter((g) => g.not_applicable).length
      const allCues = [...new Set(gapSlots.flatMap((g) => g.workflow_cues || []))]
      const sumBits = [
        missCnt ? `未见材料 ${missCnt}` : '',
        stmtCnt ? `仅单方陈述 ${stmtCnt}` : '',
        cntCnt ? `有相反材料 ${cntCnt}` : '',
        naCnt ? `不适用 ${naCnt}` : '',
      ].filter(Boolean)
      const autoOpen = effFilter !== 'all' && effFilter !== 'core'
      slotStripHtml = `<details class="issue-gap-details" ${autoOpen ? 'open' : ''}>
        <summary class="issue-gap-summary">
          <span class="gap-sum-title">要件与缺口核验（${gapSlots.length} 项${sumBits.length ? ' · ' + sumBits.join(' / ') : ''}）</span>
          ${allCues.map((c) => `<span class="issue-cue-pill">${esc(c)}</span>`).join('')}
        </summary>
        <div class="issue-gap-strip">${gapSlots
          .map((g) => {
            const cues = (g.workflow_cues || [])
              .map((c) => `<span class="issue-cue-pill">${esc(c)}</span>`)
              .join('')
            const naBtn = g.not_applicable
              ? btn('slotna:' + encodeURIComponent(g.issue_id) + ':0', '恢复适用', 'text tiny')
              : btn('slotna:' + encodeURIComponent(g.issue_id) + ':1', '标为不适用', 'text tiny')
            const gapBtn = g.not_applicable
              ? ''
              : btn('quickgap:slot:' + encodeURIComponent(g.issue_id), '加入补证', 'outline tiny')
            return `<div class="gap-slot-card ${g.not_applicable ? 'is-na' : ''}">
              <div class="line wrap">
                <button type="button" class="pill" data-do="issueflt:${esc(g.issue_id)}">${esc(g.issue_id)} ${esc(g.title)}</button>
                <span class="gap-badge g-${esc(g.gap_status || 'missing')}">${esc(g.gap_label || '未见材料')}</span>
                ${cues}
              </div>
              ${g.not_applicable && g.na_reason ? `<small class="muted">不适用理由：${esc(g.na_reason)}</small>` : g.summary ? `<small class="muted">${esc(g.summary)}</small>` : ''}
              <div class="line wrap mt4">${gapBtn}${naBtn}</div>
            </div>`
          })
          .join('')}</div>
      </details>`
    }
    const activeGroup = allGroups.find((g) => g.issue_id === effFilter)
    const refRowsHtml =
      activeGroup && (activeGroup.referenced_rows || []).length
        ? `<div class="ref-rows-box"><small><strong>关联引用自其他争点（不重复计数或计款）</strong></small>${activeGroup.referenced_rows
            .map(
              (rr) =>
                `<div class="ref-row-item"><span class="pill">${esc(rr.primary_issue_id)}</span><span>${esc(rr.proposition)}</span><small class="muted">${esc(rr.status_label)}</small></div>`,
            )
            .join('')}</div>`
        : ''
    const verSummaryHtml = `<div class="issue-ver-strip"><small>未处理 <b>${sum.unhandled_rows ?? sum.pending_rows ?? 0}</b> · 已定位未核 <b>${sum.located_unverified_rows ?? 0}</b> · 已核对原文 <b>${sum.source_verified_rows ?? 0}</b>${
      sum.stmt_only_verified_rows ? ` · 单方陈述已核原文 <b>${sum.stmt_only_verified_rows}</b>` : ''
    } · 律师采信 <b>${sum.adopted_rows ?? 0}</b></small></div>`
    const related = opts.relatedRows?.length ? `<div class="line wrap issue-filters">${opts.relatedRows.join('')}</div>` : ''
    leftHtml = `<div class="line wrap issue-filters">${filterBtns}</div>${related}${verSummaryHtml}${slotStripHtml}
      <div class="issue-table-wrap">
        <table class="issue-tbl">
          <thead><tr><th>争点</th><th>命题</th><th>性质</th><th>支持来源</th><th>反证／限定</th><th>状态</th></tr></thead>
          <tbody>${trs || '<tr><td colspan="6">当前筛选下暂无条目。</td></tr>'}</tbody>
        </table>
      </div>${refRowsHtml}`
  } else if (S.issueTab === 'timeline' || S.issueTab === 'matrix') {
    const deliv = S.c.facts_delivery
    if (!deliv) {
      const activeCnt = (S.c.docs || []).filter((x) => !x.ignored).length
      leftHtml = `<div class="issue-empty">
        <h4>${S.issueTab === 'timeline' ? '时间线' : '对照表'}暂无数据</h4>
        <p>${S.issueTab === 'timeline' ? '时间线' : '多材料对照表'}根据当前 ${activeCnt} 份有效材料的全案事实生成。点击下方按钮配置模型或导入事实后即可查看。</p>
        <div class="mt10">${btn('brain', '立即配置并生成全案事实', 'solid tiny')}</div>
      </div>`
    } else {
      S.factLinks = []
      leftHtml = S.issueTab === 'timeline' ? renderTimelineView(deliv) : renderMatrixView(deliv)
    }
  } else {
    const qs = cov.queue_summary || {}
    const covFltBtns = [
      ['all', `全部 (${qs.active_total || 0})`],
      ['structural', `原件待辨 (${qs.structural_total || 0})`],
      ['heuristic', `可能遗漏 (${qs.heuristic_total || 0})`],
    ]
      .map(([k, lbl]) => btn('covflt:' + k, lbl, S.covLayerFilter === k ? 'solid tiny' : 'plain tiny'))
      .join('')
    const filteredExcs = (cov.exceptions || []).filter(
      (ex) => S.covLayerFilter === 'all' || ex.source_layer === S.covLayerFilter,
    )
    const cards = filteredExcs
      .map((ex) => {
        const refIdx = regIssueRef({
          doc: ex.doc,
          doc_title: ex.doc_title,
          page: ex.page || 0,
          total_pages: byId(ex.doc)?.pages || 1,
          label: `${ex.doc_title} P${(ex.page || 0) + 1}`,
          sids: ex.sid ? [ex.sid] : [],
          regions: ex.box && ex.box.length ? [ex.box] : [],
          quote: ex.qualifier_clause || ex.span_text || ex.detail || '',
          context_before: [],
          context_after: [],
        })
        const kindLbl = EXC_KIND_LABELS[ex.kind] || '待核事项'
        return `<div class="exc-card ${ex.stale ? 'is-stale' : ''}">
          <div class="line wrap">
            <span class="pill">${esc(kindLbl)}</span>
            ${ex.stale ? '<span class="badge-warn">原处理已过期·需复核</span>' : ''}
            <strong>${esc(ex.title)}</strong>
          </div>
          <p>${esc(ex.detail)}</p>
          <div class="line wrap">
            ${btn('issueref:' + refIdx + ':1', '看原图', 'outline tiny')}
            ${btn('covact:' + ex.key + ':keep_pending', '暂留', 'plain tiny')}
            ${btn('covact:' + ex.key + ':confirm_irrelevant', '排除', 'plain tiny')}
          </div>
        </div>`
      })
      .join('')
    leftHtml =
      `<div class="line wrap issue-filters">${covFltBtns}</div>` +
      (cards || '<p class="hint">当前没有待核事项。</p>')
  }

  // 精准定位目标行时自动选中该行最匹配的原文预览
  if (opts.focusRowId) {
    const focusRow = (S.issueData.rows || []).find((r) => r.row_id === opts.focusRowId)
    if (focusRow) {
      const wantTargets = opts.focusTargets || []
      const rowRefs = [
        ...(focusRow.support_refs || []),
        ...(focusRow.counter_items || []).map((ci) => ci.source_ref).filter(Boolean),
      ]
      let bestRef = rowRefs[0] || null
      let bestScore = -1
      for (const rr of rowRefs) {
        let sc = 0
        for (const tg of wantTargets) {
          sc = Math.max(sc, matchIssueRef(rr, tg))
        }
        if (sc > bestScore) {
          bestScore = sc
          bestRef = rr
        }
      }
      if (bestRef) {
        const rk = issueRefKey(bestRef)
        const matchedIdx = S.issueRefStore.findIndex((r) => issueRefKey(r) === rk)
        if (matchedIdx >= 0) {
          S.issuePreview = {
            mode: 'source',
            refIdx: matchedIdx,
            refKey: rk,
            level: 1,
            pageOffset: 0,
            pairKey: '',
            txId: '',
            clearedNotice: '',
          }
        }
      }
    }
  } else if (S.issuePreview.mode === 'empty' && !S.issuePreview.clearedNotice && S.issueRefStore.length > 0 && S.issueTab === 'table') {
    const first = S.issueRefStore[0]
    if (first && first.doc) {
      S.issuePreview = {
        mode: 'source',
        refIdx: 0,
        refKey: issueRefKey(first),
        level: 1,
        pageOffset: 0,
        pairKey: '',
        txId: '',
        clearedNotice: '',
      }
    }
  } else if (S.issuePreview.mode === 'source') {
    const matchedIdx = S.issuePreview.refKey
      ? S.issueRefStore.findIndex((r) => issueRefKey(r) === S.issuePreview.refKey)
      : -1
    if (matchedIdx >= 0) {
      S.issuePreview.refIdx = matchedIdx
      S.issuePreview.clearedNotice = ''
    } else {
      S.issuePreview = emptyIssuePreview('来源已变化，请从左侧重新定位查看原图。')
    }
  } else if (S.issuePreview.mode === 'dedup') {
    const exists = (S.issueData.dedup_pairs || []).some((p) => p.pair_key === S.issuePreview.pairKey)
    const inView = !opts.viewChanged || (S.issueTab === 'table' && visiblePairKeys.has(S.issuePreview.pairKey))
    if (!exists || !inView) {
      S.issuePreview = emptyIssuePreview('来源已变化，请从左侧重新选择对比凭证。')
    }
  } else if (S.issuePreview.mode === 'alloc') {
    const exists = (S.issueData.transactions || []).some((t) => t.transaction_id === S.issuePreview.txId)
    const inView = !opts.viewChanged || (S.issueTab === 'table' && visibleTxIds.has(S.issuePreview.txId))
    if (!exists || !inView) {
      S.issuePreview = emptyIssuePreview('来源已变化，请从左侧重新选择分配记录。')
    }
  }

  return `${estDraft ? renderExportBannerFor(estDraft, '《起诉状初稿》') : ''}
    ${tabsHtml}
    ${draftScopeNote}
    ${ledgerStrip}
    <div class="issue-split">
      <div id="issueLeftPane" class="issue-left">${leftHtml}</div>
      <div id="issuePreviewPane" class="issue-right">${renderIssuePreviewHtml()}</div>
    </div>`
}

export async function openIssuesModal(keepScroll = false, opts = {}) {
  const origin = S.c
  const reqSeq = ++issueReqSeq
  const prevPane = $('#issueLeftPane')
  const prevScroll = opts.restoreScroll !== undefined ? opts.restoreScroll : keepScroll && prevPane ? prevPane.scrollTop : 0
  let nextData
  try {
    nextData = opts.loadedTable || await api(S.c.id + '/issues')
  } catch (err) {
    if (err && err.status === 404) {
      throw new Error('争点暂不可用，请确认案件仍存在，并重启本机服务后重试')
    }
    throw err
  }
  if (origin !== S.c || reqSeq !== issueReqSeq) return
  S.issueData = nextData
  if (opts.nextTab !== undefined) S.issueTab = opts.nextTab
  if (opts.nextFilter !== undefined) S.issueFilter = opts.nextFilter
  else if (opts.resetPreview) {
    const allR = S.issueData.rows || []
    const coreCnt = allR.filter((r) => r.issue_id !== 'G-99' && r.issue_id !== 'I-99' && r.issue_id !== 'L-99').length
    S.issueFilter = coreCnt > 0 && allR.length - coreCnt >= 12 ? 'core' : 'all'
  }
  if (opts.nextCovFilter !== undefined) S.covLayerFilter = opts.nextCovFilter
  if (opts.restorePreview) S.issuePreview = { ...opts.restorePreview }
  else if (opts.resetPreview) S.issuePreview = emptyIssuePreview()
  if (keepScroll || opts.restoreScroll !== undefined) S.issueScrollTop = prevScroll
  if (opts.focusRowId) S.focusedIssueRowId = opts.focusRowId
  else if (opts.resetPreview || opts.viewChanged) S.focusedIssueRowId = ''
  if (modal.open) close(false)
  ensureWorkspaceShell()
  const host = $('#workspace-issues')
  host.innerHTML = `<div class="ws-issues-inner">${renderIssuesModal(opts)}</div>`
  showWorkspace('issues')
  const newPane = $('#issueLeftPane')
  if (opts.focusRowId) {
    const focusedTr = $(`#issueLeftPane tr[data-row-id="${CSS.escape(opts.focusRowId)}"]`)
    focusedTr?.scrollIntoView({ block: 'center' })
  } else if (newPane && (keepScroll || opts.restoreScroll !== undefined)) {
    newPane.scrollTop = S.issueScrollTop
  }
  bindIssuePreviewImg()
}

window.addEventListener('resize', () => {
  if (S.workspace === 'issues') fitIssuePreview()
})

Object.assign(actions, {
  issues: async () => {
    await openIssuesModal(false, { resetPreview: true })
  },
  openissuesfor: async (listKind, rawIdx, encRowId) => {
    const cache = S._pendingCache
    const pool = listKind === 'notice' ? cache?.auditNotices : listKind === 'done' ? cache?.disposedAudits : cache?.conflicts
    const cf = pool?.[+rawIdx]
    if (!cf) return toast('请重新打开待核侧栏选择提醒')
    const origin = S.c
    const nextData =
      encRowId && S.issueData && S.issueData.case_id === S.c.id
        ? S.issueData
        : await api(S.c.id + '/issues')
    if (origin !== S.c) return
    const rows = nextData.rows || []
    let matchedRow = null
    // 1) 按 fact_id 或 counter_items.target_key 精确命中
    if (cf.factId) {
      matchedRow = rows.find((r) => r.fact_id === cf.factId) || null
    }
    if (!matchedRow && cf.id) {
      matchedRow =
        rows.find((r) => (r.counter_items || []).some((ci) => ci.target_key === cf.id)) || null
    }
    const ranked = []
    for (const row of rows) {
      const refs = [
        ...(row.support_refs || []),
        ...(row.counter_items || []).map((ci) => ci.source_ref).filter(Boolean),
      ]
      const scores = (cf.targets || []).map((tg) => Math.max(0, ...refs.map((rr) => matchIssueRef(rr, tg))))
      const score = Math.max(0, ...scores) + 0.25 * scores.reduce((n, value) => n + value, 0)
      if (score || row === matchedRow) ranked.push({ row, score })
    }
    ranked.sort((a, b) => b.score - a.score)
    if (encRowId) matchedRow = ranked.find(({ row }) => row.row_id === decodeURIComponent(encRowId))?.row
    else matchedRow ||= ranked[0]?.row
    if (!matchedRow) {
      // 争点表中无直接关联行：绝不打开无关总表，直接回到来源原图并保留完整多目标切换条
      const tgs = cf.targets || []
      if (tgs.length) {
        if (tgs.length >= 2) {
          S.pendingNav = {
            caseId: S.c.id,
            cardKey: `${listKind}:${cf.id || rawIdx}`,
            topic: cf.topic || '',
            targets: tgs,
            activeIdx: 0,
          }
        }
        navigateToTarget(tgs[0], { closeModal: true })
        toast(
          tgs.length >= 2
            ? `争点表中暂无直接关联行，已定位到第 1/${tgs.length} 处原件（可在顶部切换其余出处）`
            : '争点表中暂无直接关联行，已为您定位到原文出处',
        )
      } else {
        toast('争点表中暂无直接关联行或原文出处')
      }
      return
    }
    S.pendingDrawerOpen = false
    $('#pending-drawer-wrap')?.remove()
    await openIssuesModal(false, {
      loadedTable: nextData,
      nextTab: 'table',
      nextFilter: matchedRow.issue_id,
      focusRowId: matchedRow.row_id,
      focusTargets: cf.targets || [],
      relatedRows: ranked.filter(({ row }) => row !== matchedRow).map(({ row }) =>
        btn('openissuesfor:' + listKind + ':' + rawIdx + ':' + encodeURIComponent(row.row_id),
          '关联行 · ' + esc(row.issue_id) + ' ' + esc(row.proposition.slice(0, 22)), 'outline tiny')),

    })
  },
  issuetab: async (k) => {
    await openIssuesModal(false, { nextTab: k, viewChanged: true })
  },
  issueflt: async (k) => {
    await openIssuesModal(false, { nextFilter: k, viewChanged: true })
  },
  covflt: async (k) => {
    await openIssuesModal(false, { nextCovFilter: k, viewChanged: true })
  },
  issueref: (idx, lv = '1') => {
    const ref = S.issueRefStore[+idx]
    if (!ref) return
    const prev = $('#issueLeftPane')
    if (prev) S.issueScrollTop = prev.scrollTop
    S.issuePreview = {
      mode: 'source',
      refIdx: +idx,
      refKey: issueRefKey(ref),
      level: +lv || 1,
      pageOffset: 0,
      pairKey: '',
      txId: '',
      clearedNotice: '',
    }
    refreshIssuePreviewOnly()
    if (matchMedia('(max-width: 960px)').matches)
      $('#issuePreviewPane')?.scrollIntoView({ block: 'nearest' })
  },
  issuelv: (lv) => {
    S.issuePreview.level = +lv || 1
    if (S.issuePreview.level < 4) S.issuePreview.pageOffset = 0
    refreshIssuePreviewOnly()
  },
  issuepg: (delta) => {
    const ref = S.issuePreview.mode === 'source' ? S.issueRefStore[S.issuePreview.refIdx] : null
    if (!ref) return
    const targetDoc = byId(ref.doc)
    const totalPages = (targetDoc && targetDoc.pages) || ref.total_pages || 1
    const basePg = ref.page || 0
    const nextPg = Math.max(0, Math.min(totalPages - 1, basePg + (S.issuePreview.pageOffset || 0) + (+delta || 0)))
    S.issuePreview.pageOffset = nextPg - basePg
    refreshIssuePreviewOnly()
  },
  issuejump: (idx) => {
    const ref = S.issueRefStore[+idx]
    if (!ref || !ref.doc) return
    if (S.issuePreview.mode === 'source' && S.issuePreview.refKey && issueRefKey(ref) !== S.issuePreview.refKey) return
    const targetDoc = byId(ref.doc)
    if (!targetDoc) return
    const basePg = ref.page || 0
    const curPg = issueEffectivePage(ref)
    const isSamePg = curPg === basePg
    // 记录完整返回上下文（筛选、滚动位、页码、来源），编辑保存或取消后一次返回
    S.returnContext = {
      caseId: S.c.id,
      source: 'issues',
      issueTab: S.issueTab,
      issueFilter: S.issueFilter,
      covLayerFilter: S.covLayerFilter,
      scrollTop: $('#issueLeftPane')?.scrollTop ?? S.issueScrollTop ?? 0,
      preview: { ...S.issuePreview },
      docId: ref.doc,
      page: curPg,
      refLabel: `${ref.doc_title || ref.doc} 第 ${curPg + 1} 页`,
    }
    close(false)
    showWorkspace('reading')
    select(targetDoc, curPg)
    S.tab = 1
    let matchedSpan = null
    if (isSamePg) {
      const pageSpans = (targetDoc.spans || []).filter((s) => s.page === curPg)
      if (ref.sids && ref.sids.length) {
        matchedSpan = pageSpans.find((s) => ref.sids.includes(s.id)) || null
      }
      if (ref.regions && ref.regions.length) {
        S.focus = { page: curPg, regions: ref.regions, ...(matchedSpan ? { id: matchedSpan.id } : {}) }
      } else if (matchedSpan) {
        S.focus = matchedSpan
      }
    } else {
      S.focus = null
    }
    draw()
    if (isSamePg && matchedSpan) {
      const lineEl = all('.lineText').find((el) => el.dataset.id === matchedSpan.id)
      if (lineEl) {
        lineEl.classList.add('on')
        lineEl.scrollIntoView({ block: 'center' })
        return
      }
    }
    all('.pageTitle')[curPg]?.scrollIntoView({ block: 'start' })
  },
  returnctx: async () => {
    const ctx = S.returnContext
    if (!ctx || !S.c || ctx.caseId !== S.c.id) {
      S.returnContext = null
      return
    }
    S.returnContext = null
    draw(true)
    await openIssuesModal(true, {
      nextTab: ctx.issueTab,
      nextFilter: ctx.issueFilter,
      nextCovFilter: ctx.covLayerFilter,
      restoreScroll: ctx.scrollTop,
      restorePreview: ctx.preview,
    })
  },
  clearreturnctx: () => {
    S.returnContext = null
    draw(true)
  },
  issuededup: (pk) => {
    const prev = $('#issueLeftPane')
    if (prev) S.issueScrollTop = prev.scrollTop
    S.issuePreview = { mode: 'dedup', refIdx: -1, refKey: '', level: 1, pageOffset: 0, pairKey: pk, txId: '', clearedNotice: '' }
    refreshIssuePreviewOnly()
  },
  issuealloc: (tid) => {
    const prev = $('#issueLeftPane')
    if (prev) S.issueScrollTop = prev.scrollTop
    S.issuePreview = { mode: 'alloc', refIdx: -1, refKey: '', level: 1, pageOffset: 0, pairKey: '', txId: tid, clearedNotice: '' }
    refreshIssuePreviewOnly()
  },
  pairdec: async (pk, dec) => {
    const reason = $('#dedupReason')?.value.trim() || ''
    await api(S.c.id + '/ledger', JSON.stringify({ op: 'pair_decision', pair_key: pk, decision: dec, reason }))
    S.c = await api(S.c.id)
    S.d = byId(S.d.id) || S.c.docs[0]
    await openIssuesModal(true)
    toast(dec === 'same_tx' ? '已归并为同一笔交易，金额只计一次' : dec === 'separate_tx' ? '已确认为两笔独立交易' : '已保留待核')
  },
  savealloc: async (tid) => {
    const oid = $('#allocOb')?.value || ''
    const amt = $('#allocAmt')?.value || ''
    const note = $('#allocNote')?.value.trim() || ''
    await api(S.c.id + '/ledger', JSON.stringify({ op: 'set_allocation', transaction_id: tid, obligation_id: oid, amount: amt, note }))
    S.c = await api(S.c.id)
    S.d = byId(S.d.id) || S.c.docs[0]
    await openIssuesModal(true)
    toast('款项归属分配已保存并通过总额守恒校验')
  },
  rmalloc: async (tid, oid) => {
    await api(S.c.id + '/ledger', JSON.stringify({ op: 'remove_allocation', transaction_id: tid, obligation_id: oid }))
    S.c = await api(S.c.id)
    S.d = byId(S.d.id) || S.c.docs[0]
    await openIssuesModal(true)
    toast('已移除该笔合同分配')
  },
  addob: async () => {
    const title = $('#newObTitle')?.value.trim() || ''
    const amt = $('#newObAmt')?.value || ''
    if (!title || !amt) return toast('请填写合同/订单名称与约定金额')
    await api(S.c.id + '/ledger', JSON.stringify({ op: 'add_obligation', title, amount: amt }))
    S.c = await api(S.c.id)
    S.d = byId(S.d.id) || S.c.docs[0]
    await openIssuesModal(true)
    toast('已新增合同/订单义务，可用于跨合同款项拆分')
  },
  covact: async (key, action) => {
    let reason = ''
    if (action === 'confirm_irrelevant') {
      reason =
        (await askPrompt('请填写排除理由（必填），后续原件改动会自动重新提醒。', '', {
          title: '排除待核项',
          okText: '确认排除',
          placeholder: '例如：该页为装订说明页，与争议无关',
        })) || ''
      if (!reason.trim()) return toast('未填写理由，已取消操作')
    }
    await api(S.c.id + '/coverage', JSON.stringify({ key, action, reason }))
    S.c = await api(S.c.id)
    S.d = byId(S.d.id) || S.c.docs[0]
    await openIssuesModal(true)
    toast(action === 'confirm_irrelevant' ? '已排除（原件改动时会自动重新提醒）' : '已暂留待核')
  },
  counterchk: async (encRowId, status) => {
    const row_id = decodeURIComponent(encRowId)
    await api(S.c.id + '/coverage', JSON.stringify({ op: 'counter_check', row_id, status }))
    S.c = await api(S.c.id)
    S.d = byId(S.d.id) || S.c.docs[0]
    await openIssuesModal(true)
    toast(status === 'checked_none' ? '已标为「已核查，暂未发现」' : '已撤销反证核查状态')
  },
  counterqual: async (encRowId) => {
    const row_id = decodeURIComponent(encRowId)
    const row = (S.issueData?.rows || []).find((r) => r.row_id === row_id)
    const prevNote = row?.counter_qualification_note || ''
    const note =
      (await askPrompt(
        '请输入内部限定说明（必填，仅内部留存、不进入对外稿；底层原文变更时自动失效，可随时撤销）。',
        prevNote,
        {
          title: '已核查，有限定',
          okText: '保存限定说明',
          placeholder: '例如：该收据附有验收合格前提条件，需另核验收记录',
          maxLength: 300,
        },
      )) || ''
    if (!note.trim()) return toast('未填写限定说明，已取消')
    await api(S.c.id + '/coverage', JSON.stringify({ op: 'counter_check', row_id, status: 'checked_qualified', note: note.trim() }))
    S.c = await api(S.c.id)
    S.d = byId(S.d.id) || S.c.docs[0]
    await openIssuesModal(true)
    toast('已标为「已核查，有限定」（仅内部留存）')
  },
  rowver: async (encRowId, stage) => {
    const row_id = decodeURIComponent(encRowId)
    await api(S.c.id + '/coverage', JSON.stringify({ op: 'row_verify', row_id, stage }))
    S.c = await api(S.c.id)
    S.d = byId(S.d.id) || S.c.docs[0]
    await openIssuesModal(true)
    toast(
      stage === 'adopted'
        ? '已记为「律师采信」（证据变动时将自动失效提醒）'
        : stage === 'source_verified'
          ? '已记为「已核对原文」（不改变单方陈述性质）'
          : '已撤销该行人工核对记录',
    )
  },
  reassignopen: (encRowId) => {
    const rowId = decodeURIComponent(encRowId)
    const row = (S.issueData?.rows || []).find((r) => r.row_id === rowId)
    const groups = S.issueData?.issues || []
    if (!row || !groups.length) return
    const curRefs = new Set(row.ref_issue_ids || [])
    const optsHtml = groups
      .map(
        (g) =>
          `<option value="${esc(g.issue_id)}" ${g.issue_id === row.issue_id ? 'selected' : ''}>${esc(g.issue_id)} · ${esc(g.title)}</option>`,
      )
      .join('')
    const refChecks = groups
      .map(
        (g) =>
          `<label class="inline-check"><input type="checkbox" class="reassign-ref-chk" value="${esc(g.issue_id)}" ${curRefs.has(g.issue_id) ? 'checked' : ''}> ${esc(g.issue_id)} ${esc(g.title)}</label>`,
      )
      .join('')
    dialog(
      '改归争点',
      `<div class="quick-gap-form">
        <small class="muted">当前事实：${esc(row.proposition)}</small>
        <label class="mt8">主归属争点 <small>单条事实仅设 1 个主归属，原文未变时重整保留</small><select id="reassignPrimary">${optsHtml}</select></label>
        <div class="mt8"><small class="muted">辅助引用到其他争点（选填，不重复计数或计款）</small><div class="reassign-refs-grid">${refChecks}</div></div>
      </div>`,
      btn('close', '取消', 'outline') + btn('reassignsave:' + encRowId, '保存归属', 'solid'),
      'reassign',
    )
  },
  reassignsave: async (encRowId) => {
    const row_id = decodeURIComponent(encRowId)
    const issue_id = $('#reassignPrimary')?.value || ''
    if (!issue_id) return toast('请选择主归属争点')
    const ref_issue_ids = all('.reassign-ref-chk')
      .filter((el) => el.checked && el.value !== issue_id)
      .map((el) => el.value)
    await api(S.c.id + '/coverage', JSON.stringify({ op: 'reassign_issue', row_id, issue_id, ref_issue_ids }))
    S.c = await api(S.c.id)
    S.d = byId(S.d.id) || S.c.docs[0]
    close(false)
    await openIssuesModal(true)
    toast('已更新争点归属（原文未变时重整将保留人工选择）')
  },
  reassignundo: async (encRowId) => {
    const row_id = decodeURIComponent(encRowId)
    await api(S.c.id + '/coverage', JSON.stringify({ op: 'reassign_issue', row_id, action: 'revert' }))
    S.c = await api(S.c.id)
    S.d = byId(S.d.id) || S.c.docs[0]
    await openIssuesModal(true)
    toast('已撤销人工改归')
  },
  slotna: async (encIssueId, flag) => {
    const issue_id = decodeURIComponent(encIssueId)
    const na = flag === '1'
    let reason = ''
    if (na) {
      reason =
        (await askPrompt('请填写该争点不适用的简要理由（必填，仅内部留存）。', '', {
          title: '标记争点不适用',
          okText: '确认标记',
          placeholder: '例如：本案双方未发生调岗降薪',
        })) || ''
      if (!reason.trim()) return toast('未填写理由，已取消')
    }
    await api(S.c.id + '/coverage', JSON.stringify({ op: 'issue_slot_na', issue_id, na, reason }))
    S.c = await api(S.c.id)
    S.d = byId(S.d.id) || S.c.docs[0]
    await openIssuesModal(true)
    toast(na ? '已将该争点标为「不适用」' : '已恢复该争点适用状态')
  },
  toggleledger: async () => {
    S.showLedger = !S.showLedger
    await openIssuesModal(true)
  },
  addcustomissue: async () => {
    const title = await askPrompt('请输入自定义争点名称。', '', {
      title: '自建争点',
      okText: '添加',
      placeholder: '例如：是否存在违法解除',
      maxLength: 60,
    })
    if (!title || !title.trim()) return
    S.c = await api(S.c.id + '/reading', JSON.stringify({ op: 'custom_issue', action: 'add', title: title.trim() }))
    S.d = byId(S.d.id) || S.c.docs[0]
    await openIssuesModal(true)
    toast('已新增争点「' + title.trim() + '」')
  },
  dldraft: () => triggerExportDownload(`/api/${S.c.id}/draft/export/docx?v=${S.c.version}`, 800),
})
