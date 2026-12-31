/** 「出稿」弹窗（按收件人严格隔离：对外材料 / 给委托人 / 内部底稿；单视图单主导出按钮）。 */

import { $, btn, esc, icon, modal } from './dom.js'
import { S, actions, activeDocs, byId, docProgress } from './state.js'
import { askConfirm, captureEvEditBaseline, clearEvEditState, clearEvEditTracking, close, dialog, toast } from './ui.js'
import { api, runDeliverableOp, triggerExportDownload } from './api.js'
import { renderExportBannerFor, renderTopBar } from './facts.js'
import { renderPendingDrawer, syncPendingTriggerBtn } from './pending_drawer.js'
import { draw, ensureWorkspaceShell, select, showWorkspace } from './viewer.js'

function normDelivTab(tab) {
  if (tab === 'evidence' || tab === 'external') return 'external'
  if (tab === 'client') return 'client'
  return 'internal'
}

function renderHistoryDetails(entries) {
  const valid = entries.filter(([, st]) => st && st.has_exports)
  if (!valid.length) return ''
  const items = valid
    .map(([label, st]) => {
      const rows = (st.history || [])
        .slice(0, 6)
        .map(
          (r) =>
            `<li><span>${esc(label)} · v${r.version} · .${esc(r.fmt)} · ${esc(r.exported_at)} · <code>${esc((r.facts_fp || '').slice(0, 8))}</code></span><span class="f-tag ${
              r.stale ? 'danger' : 'ok'
            }">${r.stale ? '已过期' : '有效'}</span></li>`,
        )
        .join('')
      return rows
    })
    .join('')
  return items ? `<details class="exp-hist mt10"><summary>历史版本与内容指纹</summary><ul class="exp-hist-list">${items}</ul></details>` : ''
}

export function renderDeliverablesModal() {
  S.factLinks = []
  const reg = (t) => {
    const idx = S.factLinks.length
    S.factLinks.push(t)
    return idx
  }
  const activeTab = normDelivTab(S.delivTab)
  S.delivTab = activeTab

  const dlv = S.c.deliverables || {}
  const ev = dlv.evidence || { rows: [], forms: [] }
  const ib = dlv.internal || { summary: {}, conflicts: [], stmt_only_facts: [], doc_issues: [], client_questions: [], excluded_docs: [] }
  const cli = dlv.client_checklist || { summary: {}, questions: [] }
  const est = dlv.export_status || {}
  const sum = ib.summary || {}
  const prof = S.c.cause_profile || {}
  const pendingCliCount = (cli.questions || []).filter((q) => (q.status || (q.done ? 'verified' : 'pending')) === 'pending').length

  const tabs = [
    ['external', `对外材料（${ev.included_count || 0} 组）`],
    ['client', `给委托人${pendingCliCount ? `（${pendingCliCount}）` : ''}`],
    ['internal', `内部底稿`],
  ]
  const warnings = [
    ev.pending_docs && `${ev.pending_docs} 组证据未整份核完`,
    sum.identity_anomaly_count && `${sum.identity_anomaly_count} 项身份信息待核，请核对原件`,
    sum.conflicts_pending && `${sum.conflicts_pending} 项分歧待处理`,
    sum.decisions_stale && `${sum.decisions_stale} 项原有处理需复核`,
    sum.audit_kept_divergence && `${sum.audit_kept_divergence} 项保留分歧`,
    sum.audit_gap_pending && `${sum.audit_gap_pending} 项提醒已转补证，尚未核实`,
    S.c.ledger?.summary?.duplicate_candidates_pending && '疑似同笔交易待核',
    S.c.reorg_manual_review?.some((r) => r && !r.resolved) && '重整差异待核',
  ].filter(Boolean)
  const hasPendingEv = warnings.length > 0
  const primaryExportBtn =
    activeTab === 'external'
      ? (hasPendingEv
          ? btn('togglepending', '去处理待核项', 'solid tiny') +
            btn('dldeliv:evidence', '导出对外《证据目录（待核草稿）》(.docx)', 'outline tiny')
          : btn('dldeliv:evidence', '导出对外《证据目录》(.docx)', 'solid tiny'))
      : activeTab === 'client'
        ? btn('dldeliv:client_checklist', '导出《委托人补证清单》(.docx)', 'solid tiny')
        : btn('dldeliv:internal', '导出《内部核验底稿》(.docx)', 'solid tiny')
  const tabBar = `<div class="deliv-head bar wrap"><div class="f-tabs sub-tabs">${tabs
    .map(([k, lbl]) => btn('delivtab:' + k, lbl, activeTab === k ? 'sub-tab is-on tiny' : 'sub-tab tiny'))
    .join('')}</div><div class="line wrap">${primaryExportBtn}</div></div>`

  let bodyHtml = ''
  if (activeTab === 'external') {
    const banner =
      renderExportBannerFor(est.evidence, '对外《证据目录》') +
      (prof.sales_draft_allowed ? renderExportBannerFor(est.draft, '《民事起诉状初稿》') : '')
    const draftNotice = hasPendingEv
      ? `<div class="warn">${warnings.join('。')}。现在下载将标为「待核草稿」，内部核查意见不会写入对外文件。</div>`
      : ''
    const statLine = `<div class="bar deliv-meta"><span>共 <b>${ev.included_count || 0}</b> 组证据（${
      ev.included_docs_count || 0
    } 件 / ${ev.included_pages || 0} 页）</span>${
      ev.is_custom_groups ? btn('resetgroups', '恢复自动分组', 'text tiny') : ''
    }</div>`

    const allGroups = ev.rows || []
    const rowsHtml = allGroups
      .map((r, rIdx) => {
        const isEditing = S.editingEvDoc === r.gid
        const docChips = (r.doc_details || [])
          .slice(0, 10)
          .map((dd) =>
            btn(
              'jumpdoc:' + dd.doc_id,
              esc(dd.title.slice(0, 18)) + (dd.pages > 1 ? ` (${dd.pages}页)` : ''),
              'anchor doc-chip',
              false,
              dd.title,
            ),
          )
          .join('')
        const pendingDoc = (r.doc_details || []).find((dd) => !dd.checked)
        const pendingDocObj = pendingDoc ? byId(pendingDoc.doc_id) : null
        const pendingDocProg = pendingDocObj ? docProgress(pendingDocObj) : null
        const remCount = pendingDocProg
          ? pendingDocProg.state === 'key_only'
            ? pendingDocProg.pendingOther
            : pendingDocProg.pendingKey + pendingDocProg.pendingOther + pendingDocProg.unresolved
          : 0
        const statusBadge = r.excluded
          ? '<span class="f-tag">未入目录</span>'
          : r.needs_review
            ? pendingDoc
              ? btn(
                  'pdopendoc:' + pendingDoc.doc_id + ':' + (pendingDocProg?.state === 'key_only' ? '1' : '0'),
                  remCount ? `待核 · 看剩余 ${remCount} 条` : '待核 · 去核对',
                  'outline tiny',
                )
              : `<span class="f-tag warn">待核</span>`
            : '<span class="f-tag ok">已核</span>'
        const otherGroups = allGroups.filter((og) => og.gid !== r.gid)
        const moveDocRows = (r.doc_details || [])
          .map(
            (dd) =>
              `<div class="ev-member"><span>${esc(dd.title)}（${dd.pages}页）</span><div class="line">${
                r.doc_count > 1 ? btn('movedoc:' + dd.doc_id + ':__new__', '拆出单成一组', 'outline tiny') : ''
              }${btn('movedoc:' + dd.doc_id + ':__exclude__', '移出目录', 'text tiny')}</div></div>`,
          )
          .join('')
        const mergeCtrl = otherGroups.length
          ? `<div class="line mt8"><small>整组合并到：</small><select id="mergeDst" class="inline-select">${otherGroups
              .map((og) => `<option value="${esc(og.gid)}">${esc(og.code)} · ${esc(og.title.slice(0, 18))}</option>`)
              .join('')}</select>${btn('mergegrp:' + r.gid, '确认合并', 'outline tiny')}</div>`
          : ''
        const purposeIsPlaceholder = !r.purpose_edited && String(r.purpose || '').startsWith('待律师核填')
        const editorHtml = isEditing
          ? `<div class="ev-edit"><label>证据组名称<input id="evTitle" value="${esc(r.title)}"></label><label>证据形态<select id="evForm">${(ev.forms || [])
              .map((f) => `<option ${f === r.form ? 'selected' : ''}>${esc(f)}</option>`)
              .join('')}</select></label><label>证明目的<textarea id="evPurpose" rows="3" placeholder="填写拟证明事项">${esc(
              purposeIsPlaceholder ? '' : r.purpose,
            )}</textarea></label><label>对外备注 <small>选填</small><input id="evNote" value="${esc(
              r.note || '',
            )}" placeholder="如：原件待庭审出示"></label><div class="line">${btn(
              'saveev:' + r.gid,
              '保存',
              'solid tiny',
            )}${btn('cancelev', '取消', 'outline tiny')}</div><div class="ev-members"><small>组内材料（共 ${
              r.doc_count
            } 件）：</small>${moveDocRows}${mergeCtrl}</div></div>`
          : `<div class="ev-body"><div><small>页数与形态：</small>共 <b>${r.pages}</b> 页（${r.doc_count} 件） ｜ <b>${esc(
              r.form,
            )}</b></div><div class="ev-purpose"><small>证明目的：</small>${
              purposeIsPlaceholder ? '<span class="muted">待填写</span>' : esc(r.purpose)
            }${r.purpose_edited ? ' <em class="manual">已修改</em>' : ''}</div>${
              r.note ? `<div class="ev-note"><small>对外备注：</small>${esc(r.note)}</div>` : ''
            }<div class="tl-pills mt6">${docChips}</div></div>`
        return `<section class="finding ev-card ${r.excluded ? 'is-excluded' : ''}"><div class="f-top"><h3><span class="ev-code">${esc(
          r.code,
        )}</span> ${esc(r.title)}</h3><div class="f-badges"><span class="f-tag">${esc(r.category)}</span>${statusBadge}</div></div>${editorHtml}<div class="ev-ops">${btn(
          'editev:' + r.gid,
          isEditing ? '收起' : '编辑 / 调组',
          'outline tiny',
        )}${btn('movegrp:' + r.gid + ':up', '上移', 'text tiny', rIdx === 0)}${btn(
          'movegrp:' + r.gid + ':down',
          '下移',
          'text tiny',
          rIdx === allGroups.length - 1,
        )}${btn(
          'toggleev:' + r.gid + ':' + (r.excluded ? '0' : '1'),
          r.excluded ? '恢复入目录' : '移出目录',
          'text tiny',
        )}</div></section>`
      })
      .join('')

    const pool = ev.excluded_pool || []
    const poolHtml = pool.length
      ? `<details class="f-thread"><summary>未入对外目录的材料（${pool.length} 件）</summary>${pool
          .map(
            (ex) =>
              `<div class="ev-pool-row"><div><strong>${esc(ex.title)}</strong>（${ex.pages} 页）<br><small>${esc(
                ex.reason,
              )}</small></div><div class="line">${btn('jumpdoc:' + ex.doc_id, '查看原图', 'text tiny')}${btn(
                'movedoc:' + ex.doc_id + ':__restore__',
                '恢复入目录',
                'outline tiny',
              )}</div></div>`,
          )
          .join('')}</details>`
      : ''

    const salesSummaryBits = [
      `已关联 ${ev.included_count || 0} 组证据（${ev.included_docs_count || 0} 件）`,
      hasPendingEv ? `含 ${warnings.length} 类待核提醒，导出稿将保留待核占位` : '卷内重点已核就绪',
    ].join(' · ')
    const salesCard = prof.sales_draft_allowed
      ? `<div class="f-thread"><div class="bar wrap"><div><h4>民事起诉状初稿（${esc(prof.display_label)}）</h4><small class="muted">${esc(salesSummaryBits)}</small></div>${btn(
          'dldraft',
          hasPendingEv ? '导出对外《民事起诉状（待核草稿）》(.docx)' : '导出对外《民事起诉状初稿》(.docx)',
          'outline tiny',
        )}</div></div>`
      : `<div class="f-thread"><div class="bar"><small class="muted">专用文书初稿需先确认案由与代理方（当前：${esc(
          prof.display_label || '未指定',
        )}）</small>${btn('brief', '设置案由与代理方', 'text tiny')}</div></div>`

    bodyHtml =
      banner +
      draftNotice +
      statLine +
      (rowsHtml || '<p>暂无证据组。</p>') +
      poolHtml +
      salesCard +
      renderHistoryDetails([
        ['证据目录', est.evidence],
        ...(prof.sales_draft_allowed ? [['起诉状初稿', est.draft]] : []),
      ])
  } else if (activeTab === 'client') {
    // 严格消费 client_checklist 白名单投影：零内部备注、零内部理由、零冲突诊断
    const banner =
      `<div class="audience-banner is-client"><span class="f-tag agr">发给委托人</span><span>仅含补证沟通问题清单，已自动剥离内部冲突诊断、争议理由与办案批注。</span></div>` +
      renderExportBannerFor(est.client_checklist, '《委托人补证清单》')
    const qs = cli.questions || []
    const statusOf = (q) => q.status || (q.done ? 'verified' : 'pending')
    const pendingQs = qs.filter((q) => statusOf(q) === 'pending')
    const receivedQs = qs.filter((q) => statusOf(q) === 'received')
    const verifiedQs = qs.filter((q) => statusOf(q) === 'verified')
    const copyBtn = pendingQs.length
      ? btn('copygaps', `复制 ${pendingQs.length} 条待补事项`, 'solid tiny')
      : ''
    const stLabel = { pending: '待补', received: '已收到', verified: '已核实' }
    const stCls = { pending: 'warn', received: 'agr', verified: 'ok' }
    const qList = qs
      .map((q, qi) => {
        const st = statusOf(q)
        const isEditingQ = S.editingGapKey === q.key
        const bodyQ = isEditingQ
          ? `<div class="inline mt6"><textarea id="editGapText" rows="2" maxlength="400">${esc(q.question)}</textarea><div class="line mt4">${btn('savegapq:' + encodeURIComponent(q.key), '保存问句', 'solid tiny')}${btn('canceleditgap', '取消', 'outline tiny')}</div></div>`
          : `<strong>${qi + 1}. ${esc(q.question)}</strong>`
        const nextOps =
          st === 'pending'
            ? btn('uploadgap:' + encodeURIComponent(q.key), '补入材料', 'outline tiny') +
              btn('setgapst:' + encodeURIComponent(q.key) + ':received', '标为已收到', 'plain tiny') +
              btn('setgapst:' + encodeURIComponent(q.key) + ':verified', '已核实', 'text tiny')
            : st === 'received'
              ? btn('setgapst:' + encodeURIComponent(q.key) + ':verified', '确认已核实', 'solid tiny') +
                btn('setgapst:' + encodeURIComponent(q.key) + ':pending', '退回待补', 'text tiny')
              : btn('setgapst:' + encodeURIComponent(q.key) + ':pending', '重新打开', 'text tiny')
        return `<div class="gap-row ${st === 'verified' ? 'done' : ''}"><div class="f-top"><div class="line wrap"><span class="f-tag ${stCls[st]}">${stLabel[st]}</span>${bodyQ}</div><div class="line">${
          !isEditingQ ? btn('editgapq:' + encodeURIComponent(q.key), '改问句', 'text tiny') : ''
        }${q.custom ? btn('delgap:' + encodeURIComponent(q.key), '删除', 'text tiny') : ''}</div></div><div class="line wrap mt4">${nextOps}</div></div>`
      })
      .join('')
    const addGapBox = `<div class="gap-add"><input id="newGapInput" placeholder="输入发给委托人的补证问题（如：请补发2025年3月完整银行流水）">${btn(
      'addgap',
      '添加',
      'outline tiny',
    )}</div>`
    bodyHtml =
      banner +
      `<div class="f-thread"><div class="bar wrap"><h4>拟发委托人的待补事项（待补 ${pendingQs.length} · 已收到 ${receivedQs.length} · 已核实 ${verifiedQs.length}）</h4>${copyBtn}</div>${
        qList || '<p>当前没有待补证问题。</p>'
      }${addGapBox}</div>` +
      renderHistoryDetails([['委托人补证清单', est.client_checklist]])
  } else {
    // 内部底稿
    const banner =
      `<div class="audience-banner is-internal"><span class="f-tag danger">仅限内部留存</span><span>包含冲突分析、未核疑点、单方陈述与办案批注，严禁直接对外提交或发送对方。</span></div>` +
      renderExportBannerFor(est.internal, '内部《核验底稿》')
    const actDocs = activeDocs()
    const docOpts = actDocs.map((d) => `<option value="${esc(d.id)}">${esc(d.title)}</option>`).join('')
    const liveTitleOf = (tg) => {
      const liveDoc = tg?.doc ? byId(tg.doc) : null
      return liveDoc?.title || tg?.title || '相关材料'
    }
    const renderTargetPills = (tgs, prefix = '', maxInline = 4) => {
      const list = tgs || []
      if (!list.length) return ''
      const makePill = (tg) => {
        const roleTag = tg.role ? ` · ${tg.role}` : ''
        const deadTag = tg.status === 'ignored' ? '（已忽略）' : tg.status === 'missing' ? '（已移除）' : ''
        const label = `${prefix}${liveTitleOf(tg)} 第${(tg.page || 0) + 1}页${roleTag}${deadTag}`
        return btn('seefact:' + reg(tg), esc(label) + icon('loc', 11), tg.status === 'missing' || tg.status === 'ignored' ? 'anchor is-muted' : 'anchor')
      }
      const head = list.slice(0, maxInline).map(makePill).join('')
      if (list.length <= maxInline) return head
      const rest = list.slice(maxInline).map(makePill).join('')
      return `${head}<details class="tg-more"><summary class="anchor">+${list.length - maxInline} 处</summary><div class="tl-pills mt4">${rest}</div></details>`
    }
    const suppTrackHtml = (ib.client_questions || [])
      .map((q) => {
        const st = q.status || (q.done ? 'verified' : 'pending')
        const stLabel = { pending: '待补', received: '已收到', verified: '已核实' }[st]
        const stCls = { pending: 'warn', received: 'agr', verified: 'ok' }[st]
        const srcPills = renderTargetPills(q.targets || [], '原出处：', 3)
        const linkedPills = (q.linked_docs || [])
          .map((did) => {
            const dObj = byId(did)
            return btn('jumpdoc:' + did, `补入材料：${esc(dObj?.title || '相关材料')}`, 'anchor doc-chip')
          })
          .join('')
        const linkCtrl =
          st !== 'verified' && actDocs.length
            ? `<div class="line wrap mt4"><select id="linkDoc_${esc(q.key)}" class="inline-select">${docOpts}</select>${btn('linkgapdoc:' + encodeURIComponent(q.key), '关联已入卷材料', 'outline tiny')}${
                st === 'received' ? btn('setgapst:' + encodeURIComponent(q.key) + ':verified', '确认已核实', 'solid tiny') : ''
              }</div>`
            : ''
        return `<div class="finding"><div class="f-top"><strong>${esc(q.question)}</strong><span class="f-tag ${stCls}">${stLabel}</span></div>${
          q.why ? `<small class="muted">内部理由：${esc(q.why)}</small>` : ''
        }<div class="tl-pills mt4">${srcPills}${linkedPills}</div>${linkCtrl}</div>`
      })
      .join('')
    const idWarnBanner =
      sum.identity_anomaly_count > 0
        ? `<div class="warn mb6">【身份与主体差异提醒】卷内尚有 <b>${sum.identity_anomaly_count}</b> 项姓名/证件号/主体身份差异未办结，对外出稿前请先核对原件。</div>`
        : ''
    const cfHtml = (ib.conflicts || [])
      .map((x) => {
        const pills = renderTargetPills(x.targets || [], '', 4)
        let badge = ''
        let auditOps = ''
        if (x.source === 'case_facts') {
          const decSt = x.decision_status || ''
          const activeLbl =
            decSt === 'confirmed'
              ? '已核知晓'
              : decSt === 'dismissed'
                ? '已标暂忽略'
                : `已采用：${esc(x.chosen_label || '已确认')}`
          badge =
            x.state === 'active'
              ? `<span class="f-tag ok">${activeLbl}</span>`
              : x.stale
                ? '<span class="f-tag danger">原选择过期需复核</span>'
                : '<span class="f-tag warn">待处理</span>'
        } else {
          const encId = encodeURIComponent(x.id)
          if (x.state === 'verified') {
            badge = '<span class="f-tag ok">已核相符/说明</span>'
            auditOps = btn('pdaudit:' + encId + ':revert', '撤销处理', 'text tiny')
          } else if (x.state === 'to_gap') {
            const gLbl = x.linked_gap_status === 'verified' ? '补证已核实' : x.linked_gap_status === 'received' ? '已收到待核' : '待补'
            badge = `<span class="f-tag agr">已转补证（${gLbl}）</span>`
            auditOps = btn('pdaudit:' + encId + ':revert', '撤销处理', 'text tiny')
          } else if (x.state === 'keep_divergence') {
            badge = '<span class="f-tag warn">保留分歧</span>'
            auditOps = btn('pdaudit:' + encId + ':revert', '撤销处理', 'text tiny')
          } else if (x.stale) {
            badge = '<span class="f-tag danger">原文已变·重开</span>'
            auditOps =
              btn('pdaudit:' + encId + ':verified', '已核相符/说明', 'outline tiny') +
              btn('pdaudit:' + encId + ':to_gap', '转补证', 'plain tiny') +
              btn('pdaudit:' + encId + ':keep_divergence', '保留分歧', 'plain tiny')
          } else {
            badge =
              x.audit_kind === 'notice'
                ? '<span class="f-tag ok">核对提示</span>'
                : x.state === 'deferred'
                  ? '<span class="f-tag">暂不处理</span>'
                  : '<span class="f-tag warn">待处理</span>'
            auditOps =
              btn('pdaudit:' + encId + ':verified', '已核相符/说明', 'outline tiny') +
              btn('pdaudit:' + encId + ':to_gap', '转补证', 'plain tiny') +
              btn('pdaudit:' + encId + ':keep_divergence', '保留分歧', 'plain tiny')
          }
        }
        const reasonLine = x.reason ? `<div class="mt4"><small class="muted">内部说明：${esc(x.reason)}${x.actor ? ` · ${esc(x.actor)}` : ''}</small></div>` : ''
        return `<div class="finding"><div class="f-top"><strong>${esc(x.topic)}</strong>${badge}</div><p>${esc(
          x.text,
        )}</p>${reasonLine}<div class="tl-pills">${pills}</div>${auditOps ? `<div class="line wrap mt6">${auditOps}</div>` : ''}</div>`
      })
      .join('')
    const stmtHtml = (ib.stmt_only_facts || [])
      .map((sf) => {
        const pills = renderTargetPills(sf.targets || [], '', 4)
        return `<div class="finding"><div class="f-top"><strong>${esc(sf.id)} · ${esc(sf.title)}</strong><span class="f-tag warn">单方陈述</span></div><div class="tl-pills">${pills}</div></div>`
      })
      .join('')
    const hasCaseFacts = Boolean(S.c.case_facts?.facts?.length)
    const extraFormats = hasCaseFacts
      ? `<details class="exp-hist mt10"><summary>全案事实备用格式</summary><div class="line mt6">${btn('dlfacts:docx', '全案事实 (.docx)', 'outline tiny')}${btn('dlfacts:html', '离线看板 (.html)', 'outline tiny')}${btn('dlfacts:md', 'Markdown (.md)', 'outline tiny')}</div></details>`
      : ''
    const auditStatBits = [
      `待处理 ${sum.conflicts_pending || 0}/${sum.conflicts_total || 0}`,
      sum.audit_verified ? `已核 ${sum.audit_verified}` : '',
      sum.audit_to_gap ? `转补证 ${sum.audit_to_gap}` : '',
      sum.audit_kept_divergence ? `保留分歧 ${sum.audit_kept_divergence}` : '',
    ]
      .filter(Boolean)
      .join(' · ')
    bodyHtml =
      banner +
      idWarnBanner +
      (suppTrackHtml ? `<div class="f-thread"><h4>补证追踪与原问题回溯（待补 ${sum.questions_pending || 0} · 已收到 ${sum.questions_received || 0} · 已核实 ${sum.questions_done || 0}）</h4>${suppTrackHtml}</div>` : '') +
      `<div class="f-thread"><h4>跨材料冲突与规则提醒（${auditStatBits}）</h4>${
        cfHtml || '<p>当前无跨材料冲突。</p>'
      }</div>` +
      (stmtHtml ? `<div class="f-thread"><h4>单方陈述（未计入客观事实）</h4>${stmtHtml}</div>` : '') +
      extraFormats +
      renderHistoryDetails([
        ['内部底稿', est.internal],
        ['全案事实', est.facts],
      ])
  }
  return tabBar + bodyHtml
}

Object.assign(actions, {
  deliverables: () => {
    const activeTab = normDelivTab(S.delivTab)
    S.delivTab = activeTab
    if (modal.open) close(false)
    ensureWorkspaceShell()
    const host = $('#workspace-deliverables')
    host.innerHTML = `<div class="deliv-shell">${renderDeliverablesModal()}</div>`
    showWorkspace('deliverables')
    if (activeTab === 'external' && S.editingEvDoc && $('#evTitle')) captureEvEditBaseline()
    else clearEvEditTracking()
  },
  delivtab: (k) => {
    S.delivTab = normDelivTab(k)
    clearEvEditState()
    actions.deliverables()
  },
  editev: (did) => {
    const pane = $('#workspace-deliverables')
    const prevScroll = pane ? pane.scrollTop : 0
    S.editingEvDoc = S.editingEvDoc === did ? '' : did
    clearEvEditTracking()
    actions.deliverables()
    if (pane) pane.scrollTop = prevScroll
  },
  cancelev: () => {
    const pane = $('#workspace-deliverables')
    const prevScroll = pane ? pane.scrollTop : 0
    clearEvEditState()
    actions.deliverables()
    if (pane) pane.scrollTop = prevScroll
  },
  saveev: (gid) =>
    runDeliverableOp(
      {
        op: 'group_edit',
        gid,
        title: $('#evTitle')?.value || '',
        form: $('#evForm')?.value || '',
        purpose: $('#evPurpose')?.value || '',
        note: $('#evNote')?.value || '',
      },
      { msg: '已保存修订', resetEdit: true, preserveScroll: true },
    ),
  toggleev: (gid, flag) =>
    runDeliverableOp(
      { op: 'group_edit', gid, excluded: flag === '1' },
      { msg: flag === '1' ? '已移出对外目录' : '已恢复入对外目录' },
    ),
  movegrp: (gid, dir) => runDeliverableOp({ op: 'group_move', gid, dir }),
  mergegrp: (src_gid) => {
    const dst_gid = $('#mergeDst')?.value
    if (!dst_gid) return
    return runDeliverableOp({ op: 'group_merge', src_gid, dst_gid }, { msg: '已合并证据组', resetEdit: true })
  },
  movedoc: (did, dst_gid) =>
    runDeliverableOp(
      { op: 'doc_move', doc: did, dst_gid },
      { msg: dst_gid === '__exclude__' ? '已移出对外目录' : dst_gid === '__new__' ? '已拆出单成一组' : '已调整所属证据组' },
    ),
  resetgroups: async () => {
    if (
      !(await askConfirm('恢复为自动分组？手动调整的组名、顺序和证明目的将被重置。', {
        title: '恢复自动分组',
        okText: '确认恢复',
        danger: true,
      }))
    )
      return
    return runDeliverableOp({ op: 'reset_groups' }, { msg: '已恢复自动分组', resetEdit: true })
  },
  togglegap: (encKey, flag) =>
    runDeliverableOp({ op: 'gap_check', key: decodeURIComponent(encKey), status: flag === '1' ? 'verified' : 'pending' }),
  setgapst: (encKey, status) =>
    runDeliverableOp(
      { op: 'gap_check', key: decodeURIComponent(encKey), status },
      { msg: status === 'verified' ? '已确认核实' : status === 'received' ? '已标为已收到（请核实后再确认解决）' : '已设为待补' },
    ),
  editgapq: (encKey) => {
    S.editingGapKey = decodeURIComponent(encKey)
    actions.deliverables()
    $('#editGapText')?.focus()
  },
  canceleditgap: () => {
    S.editingGapKey = ''
    actions.deliverables()
  },
  savegapq: (encKey) => {
    const q = $('#editGapText')?.value.trim()
    if (!q) return toast('请填写给委托人的问句')
    S.editingGapKey = ''
    return runDeliverableOp({ op: 'gap_check', key: decodeURIComponent(encKey), question: q }, { msg: '已更新对客问句' })
  },
  linkgapdoc: (encKey) => {
    const key = decodeURIComponent(encKey)
    const sel = document.getElementById('linkDoc_' + key)
    const did = sel?.value
    if (!did) return
    return runDeliverableOp(
      { op: 'gap_check', key, linked_doc: did },
      { msg: '已关联补入材料，状态更新为「已收到」（尚未自动核实）' },
    )
  },
  uploadgap: (encKey) => {
    S.pendingLinkGapKey = decodeURIComponent(encKey)
    actions.append()
  },
  quickgap: (srcKind, rawId) => {
    let why = ''
    let question = ''
    let targets = []
    let category = '补证事项'
    let matter_key = ''
    if (srcKind === 'slot') {
      const iid = decodeURIComponent(rawId)
      const grp = (S.issueData?.issues || []).find((g) => g.issue_id === iid)
      if (grp) {
        matter_key = grp.issue_id
        category = grp.title?.slice(0, 12) || '争点补证'
        const cues = (grp.workflow_cues || []).join('；')
        why = `争点「${grp.issue_id} ${grp.title}」：${cues || grp.gap_label || grp.summary || '证据缺口待补'}`
        question = grp.default_gap_question || `关于「${grp.title}」，烦请协助补充相关原始书面或电子凭证。`
        targets = (grp.rows || [])
          .flatMap((r) => r.support_refs || [])
          .slice(0, 12)
          .map((sr) => ({
            doc: sr.doc,
            title: sr.doc_title || byId(sr.doc)?.title || '相关材料',
            page: sr.page || 0,
            sids: sr.sids || [],
            regions: sr.regions || [],
          }))
      }
    } else if (srcKind === 'issue') {
      const rowId = decodeURIComponent(rawId)
      const row = (S.issueData?.rows || []).find((r) => r.row_id === rowId)
      if (row) {
        matter_key = row.issue_id || ''
        category = row.issue_title?.slice(0, 12) || '争点补证'
        why = `争点「${row.issue_title}」：${row.proposition}`
        question = `关于「${row.proposition.slice(0, 60)}」，烦请核实并补充相关书面凭证或清晰原件。`
        targets = (row.support_refs || []).slice(0, 12).map((sr) => ({
          doc: sr.doc,
          title: sr.doc_title || byId(sr.doc)?.title || '相关材料',
          page: sr.page || 0,
          sids: sr.sids || [],
          regions: sr.regions || [],
        }))
      }
    } else if (srcKind === 'item') {
      const itId = decodeURIComponent(rawId)
      const it = (S.d?.items || []).find((x) => x.id === itId)
      if (it && S.d) {
        category = '原件补证'
        why = `${S.d.title} 第 ${(it.page || 0) + 1} 页「${it.title}」：${it.verify || '律师留疑'}`
        question = `请协助核对《${S.d.title}》第 ${(it.page || 0) + 1} 页「${it.title}」，如有更清晰的完整原件照片或补充凭证请发给我们。`
        targets = [{ doc: S.d.id, title: S.d.title, page: it.page || 0, item: it.id, sids: it.sids || [], regions: it.regions || (it.box ? [it.box] : []) }]
      }
    } else if (S._pendingCache) {
      const idx = +rawId
      const item =
        srcKind === 'conflict'
          ? S._pendingCache.conflicts?.[idx]
          : srcKind === 'read'
            ? S._pendingCache.readIssues?.[idx]
            : S._pendingCache.heuristics?.[idx]
      if (item) {
        category = srcKind === 'conflict' ? '冲突核实' : '原件待辨'
        why = item.topic || item.title || ''
        question =
          srcKind === 'conflict'
            ? `关于「${item.topic}」，现有材料记载存在差异，请协助核实并提供相应原始凭证。`
            : `请协助核对《${item.docTitle}》第 ${(item.page || 0) + 1} 页相关内容，如有更清晰原件或补充材料请发给我们。`
        targets = item.targets?.length
          ? item.targets.slice(0, 16)
          : item.doc
            ? [{ doc: item.doc, title: item.docTitle || byId(item.doc)?.title || '相关材料', page: item.page || 0, item: item.item || '', sids: item.sid ? [item.sid] : [], regions: item.box?.length ? [item.box] : [] }]
            : []
      }
    }
    const prevWorkspace = S.workspace || 'reading'
    S.quickGapDraft = { category, matter_key, why, question, targets, prevWorkspace }
    const srcDesc = targets.length ? targets.map((t) => `${t.title || t.doc} 第 ${(t.page || 0) + 1} 页`).join('、') : '当前案卷'
    dialog(
      '加入补证清单',
      `<div class="quick-gap-form">
        <small class="muted">内部出处（不发给委托人）：${esc(srcDesc)}</small>
        <label class="mt8">内部理由 <small>仅内部底稿可见</small><input id="qgWhy" maxlength="240" value="${esc(why)}"></label>
        <label>给委托人看的问题 <small>复制和导出委托人清单时使用</small><textarea id="qgQuestion" rows="3" maxlength="400">${esc(question)}</textarea></label>
      </div>`,
      btn('close', '取消', 'outline') + btn('savequickgap', '加入补证清单', 'solid'),
      'quickgap',
    )
    $('#qgQuestion')?.focus()
  },
  savequickgap: async () => {
    const draft = S.quickGapDraft
    const question = $('#qgQuestion')?.value.trim()
    const why = $('#qgWhy')?.value.trim() || draft?.why || ''
    if (!question) return toast('请填写给委托人看的问题')
    S.c = await api(
      S.c.id + '/deliverables',
      JSON.stringify({
        op: 'add_gap',
        matter_key: draft?.matter_key || '',
        category: draft?.category || '补证事项',
        question,
        why,
        targets: draft?.targets || [],
      }),
    )
    S.d = byId(S.d?.id) || S.c.docs[0]
    const prevWs = draft?.prevWorkspace || 'reading'
    S.quickGapDraft = null
    close(false)
    draw(true)
    if (prevWs === 'issues') await actions.issues()
    else if (prevWs === 'deliverables') actions.deliverables()
    else showWorkspace('reading')
    if (S.pendingDrawerOpen) {
      renderPendingDrawer()
      syncPendingTriggerBtn()
    }
    toast('已加入补证清单（可到「出稿 → 给委托人」复制）')
  },
  addgap: () => {
    const q = $('#newGapInput')?.value.trim()
    if (!q) return toast('请先填写需要核实的问题')
    return runDeliverableOp({ op: 'add_gap', question: q }, { msg: '已加入待补事项' })
  },
  delgap: (encKey) => runDeliverableOp({ op: 'remove_gap', key: decodeURIComponent(encKey) }),
  copygaps: async () => {
    // 严格只从 client_checklist 白名单取 status==='pending' 的对客问句，绝不包含内部备注、内部理由或已完成项
    const qs = (S.c.deliverables?.client_checklist?.questions || []).filter(
      (q) => (q.status || (q.done ? 'verified' : 'pending')) === 'pending',
    )
    if (!qs.length) return toast('当前没有待补事项')
    const txt =
      `您好，以下事项烦请协助核实或补充材料：\n\n` + qs.map((q, i) => `${i + 1}. ${q.question}`).join('\n')
    await navigator.clipboard.writeText(txt)
    toast('已复制')
  },
  dldeliv: (kind) => triggerExportDownload(`/api/${S.c.id}/deliverables/export/${kind}?v=${S.c.version}`, 600),
})
