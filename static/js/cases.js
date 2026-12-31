/** 全部案件列表、新建案件、文件队列与全局拖放导入。 */

import { $, app, brand, btn, esc, ib, icon, local } from './dom.js'
import { S, actions, ignoredDocs, loadResumePoint, trackedJobs } from './state.js'
import { askConfirm, busy, close, dialog, toast } from './ui.js'
import { api, save } from './api.js'
import { markJobDismissed, renderJobDock, trackJob } from './jobs.js'
import { draw, select } from './viewer.js'

export function formFields(includeCause = true) {
  const prof = S.c?.cause_profile || {}
  const causeVal = S.c?.cause ?? prof.cause ?? ''
  const roleVal = S.c?.party_role ?? prof.party_role ?? ''
  const subtypeVal = S.c?.cause_subtype ?? prof.cause_subtype ?? ''
  const confirmed = Boolean(prof.confirmed)
  const causeOpts = [
    '',
    '买卖合同纠纷',
    '劳动争议',
    '民间借贷纠纷',
    '建设工程施工合同纠纷',
    '房屋租赁合同纠纷',
    '侵权责任纠纷',
    '其他民事纠纷',
  ]
  const subtypeOpts = ['', '解除争议', '货款追索', '薪酬加班争议', '工伤待遇争议', '其他争议']
  const roleOpts = ['', '卖方代理', '买方代理', '原告', '被告', '劳动者', '用人单位', '申请人', '被申请人']
  const causeBlock = includeCause
    ? `<div class="cause-grid">
 <label>案由 <small>选填，可后补</small><input id="caseCause" list="causeList" maxlength="80" placeholder="例如：劳动争议、买卖合同纠纷" value="${esc(causeVal)}"><datalist id="causeList">${causeOpts.filter(Boolean).map((x) => `<option value="${esc(x)}"></option>`).join('')}</datalist></label>
 <label>代理方 <small>选填，可后补</small><input id="caseRole" list="roleList" maxlength="40" placeholder="例如：卖方代理、劳动者" value="${esc(roleVal)}"><datalist id="roleList">${roleOpts.filter(Boolean).map((x) => `<option value="${esc(x)}"></option>`).join('')}</datalist></label>
 <label>争议子类型 <small>选填；劳动争议选「解除争议」启用专项核验</small><input id="caseSubtype" list="subtypeList" maxlength="40" placeholder="例如：解除争议" value="${esc(subtypeVal)}"><datalist id="subtypeList">${subtypeOpts.filter(Boolean).map((x) => `<option value="${esc(x)}"></option>`).join('')}</datalist></label>
</div>${
        S.c
          ? `<label class="inline-check"><input type="checkbox" id="caseCauseConfirmed" ${confirmed ? 'checked' : ''}> 已确认上述案由、子类型与代理方（将按所选类别启用对应核验模板）</label>`
          : ''
      }`
    : ''
  return `<label>案件名称 <small>选填</small><input id="caseName" maxlength="180" placeholder="留空时根据材料自动命名" value="${esc(S.c?.name)}"></label>
 ${causeBlock}
 <label>案情介绍 <small>选填</small><textarea rows="4" maxlength="5000" id="brief" placeholder="例如，代理卖方追索货款，重点关注付款期限和签收记录。">${esc(S.c?.brief)}</textarea></label>`
}

export const caseFields = () => {
  const subtype = $('#caseSubtype')?.value?.trim() || ''
  return {
    name: $('#caseName')?.value || '',
    brief: $('#brief')?.value || '',
    cause: $('#caseCause')?.value?.trim() || '',
    party_role: $('#caseRole')?.value?.trim() || '',
    cause_subtype: subtype,
    issue_template: subtype.includes('解除') ? 'labor_termination' : '',
    cause_confirmed: Boolean($('#caseCauseConfirmed')?.checked),
  }
}

export function header() {
  const top = $('#top')
  top.classList.remove('case-top')
  top.innerHTML =
    brand +
    `<span class="divider"></span><span class="subtitle">律师办案助手</span><div class="space"></div>${local}`
}

function renderCaseRowHtml(x, isFirst) {
  const timeLabel = x.updated_at ? `最近修改 ${esc(x.updated_at)}` : `创建于 ${esc(x.created || x.time)}`
  const resume = loadResumePoint(x.id)
  const tabName = ['摘录', '原文', '笔记'][resume?.tab || 0] || '摘录'
  const whereText = resume?.docTitle
    ? `上次：${resume.docTitle} · 第 ${(resume.page || 0) + 1} 页（${tabName}）`
    : x.next_doc_title
      ? `下一份：${x.next_doc_title}`
      : ''
  const supp = x.supplements || { pending: 0, received: 0, verified: 0 }
  const suppBits = [
    supp.pending ? `待补 ${supp.pending}` : '',
    supp.received ? `已收到 ${supp.received}` : '',
    supp.verified ? `已核实 ${supp.verified}` : '',
  ].filter(Boolean)
  const badges = [
    `<span class="case-stat-pill">整份已核 ${x.checked} / ${x.count}</span>`,
    x.pending_items ? `<span class="case-stat-pill is-warn">待核 ${x.pending_items}</span>` : '',
    suppBits.length ? `<span class="case-stat-pill">补证：${esc(suppBits.join(' · '))}</span>` : '',
  ]
    .filter(Boolean)
    .join('')
  return `<div class="case-row ${isFirst ? 'is-recent' : ''}">
    <a href="#${x.id}" class="case-link">
      <span class="case-icon-badge">${icon('folder', 18)}</span>
      <span class="case-meta-col">
        <span class="case-title-line"><strong>${esc(x.name)}</strong>${x.demo ? '<em>模拟</em>' : ''}</span>
        <small>${timeLabel}${whereText ? ' · ' + esc(whereText) : ''}</small>
      </span>
      <span class="case-badges">${badges}</span>
      ${isFirst ? '<span class="solid tiny resume-cta">继续阅卷</span>' : icon('right')}
    </a>
    ${ib('delcase:' + x.id, 'trash', '删除案件 ' + x.name)}
  </div>`
}

export function renderCaseListBody() {
  const el = $('#caseListPanel')
  if (!el) return
  const q = (S.caseQuery || '').trim().toLowerCase()
  const filtered = (S.caseList || []).filter((x) => !q || (x.name || '').toLowerCase().includes(q))
  el.innerHTML =
    filtered.map((x, i) => renderCaseRowHtml(x, i === 0 && !q)).join('') ||
    (q
      ? '<p>没有匹配的案件。</p>'
      : '<p>暂时没有案卷，可点击右上角「新建案件」导入材料，或先体验模拟案卷。</p>')
}

export async function cases(preloadedList = null) {
  header()
  $('#top').insertAdjacentHTML('beforeend', btn('create', icon('plus') + '新建案件', 'solid'))
  S.caseList = preloadedList || (await api('list'))
  const searchBox = S.caseList.length > 1
    ? `<div class="case-search-bar"><div class="search">${icon('search', 15)}<input type="search" id="caseSearch" placeholder="搜索案件名称…" value="${esc(S.caseQuery)}" aria-label="搜索案件"></div></div>`
    : ''
  app.innerHTML = `<div class="library">
 <section class="qs-hero">
   <div class="qs-hero-copy">
     <h1>全部案件</h1>
   </div>
   <div class="qs-hero-actions">
     ${btn('demo', icon('book') + '体验模拟案卷', 'outline')}
   </div>
 </section>
 ${searchBox}
 <div class="panel" id="caseListPanel"></div></div>`
  renderCaseListBody()
}

export function dropzone() {
  return `<button type="button" id="drop" data-do="pick">${icon('upload', 24)}<strong>点击上传或拖入材料</strong><small>PDF、Word（.docx）、JPG、PNG · 支持大批量导入（自动分批上传）</small></button><div id="queue"></div>`
}

export function create() {
  header()
  $('#top').insertAdjacentHTML('beforeend', btn('cases', icon('folder') + '全部案件', 'outline'))
  app.innerHTML = `<div class="create">
 <section class="qs-hero">
   <div class="qs-hero-copy">
     <h1>新建案件</h1>
   </div>
   <div class="qs-hero-actions">${btn('demo', icon('book') + '体验模拟案卷', 'outline')}</div>
 </section>
 <section class="panel">${formFields(true)}<div class="label bar">案件材料 <small id="count"></small></div>${dropzone()}
 ${btn('submit', '开始整理案件' + icon('arrow'), 'solid wide', !S.files.length)}</section></div>`
  queue()
}

export function queue() {
  $('#queue').innerHTML = S.files
    .map(
      (f, i) =>
        `<div class="line">${icon('doc')}<span class="truncate">${esc(f.name)}</span><div class="space"></div><small>${Math.max(1, Math.round(f.size / 1024))} KB</small>${ib('removefile:' + i, 'close', '移除')}</div>`,
    )
    .join('')
  if ($('#count')) {
    const totalMb = S.files.reduce((a, b) => a + b.size, 0) / (1024 * 1024)
    $('#count').textContent = S.files.length
      ? `${S.files.length} 份文件${totalMb >= 1 ? ` · ${totalMb.toFixed(1)} MB` : ''}`
      : ''
  }
  $('[data-do=submit]').disabled = !S.files.length
}

export async function addFiles(list) {
  const errors = []
  for (const f of list) {
    if (!/\.(jpe?g|png|pdf|docx)$/i.test(f.name)) {
      errors.push(f.name + ' 格式暂不支持')
      continue
    }
    if (f.size > 75 * 1024 * 1024) {
      errors.push(f.name + ' 单个文件超过 75 MB')
      continue
    }
    f.sha = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', await f.arrayBuffer())), (b) =>
      b.toString(16).padStart(2, '0'),
    ).join('')
    if (S.files.some((x) => x.sha === f.sha) || S.c?.sources.some((x) => x.sha === f.sha)) {
      if (
        !(await askConfirm(f.name + ' 与已添加的文件内容相同，仍保留副本吗？', {
          title: '文件重复',
          okText: '保留副本',
        }))
      )
        continue
      f.keep = true
    }
    S.files.push(f)
  }
  queue()
  if (errors.length) toast(errors.join(' · '))
}

export async function start(mode) {
  const data = new FormData()
  data.append('mode', mode)
  data.append('smart', 1)
  const old = S.c?.docs.length || 0
  if (S.c) {
    data.append('id', S.c.id)
    if (S.pendingLinkGapKey) data.append('link_gap_key', S.pendingLinkGapKey)
  } else if (mode === 'upload') {
    const cf = caseFields()
    data.append('name', cf.name)
    data.append('brief', cf.brief)
    if (cf.cause) data.append('cause', cf.cause)
    if (cf.party_role) data.append('party_role', cf.party_role)
    if (cf.cause && cf.party_role) data.append('cause_confirmed', '1')
  } else data.append('brief', '代理卖方追索货款，关注付款约定、交付和转账。')
  if (mode === 'upload')
    for (const f of S.files) {
      data.append('files', f)
      if (f.keep) data.append('keep', f.sha)
    }
  const submit = $('[data-do=submit]')
  if (submit) submit.disabled = true
  // 用户上传真实材料走后台异步任务，不阻塞当前阅卷与保存；超过 38 MB 或 40 份自动分批暂存再一次合并提交
  if (mode === 'upload') {
    const MAX_BATCH_BYTES = 38 * 1024 * 1024
    const MAX_BATCH_FILES = 40
    const batches = []
    let cur = []
    let curBytes = 0
    for (const f of S.files) {
      if (cur.length && (curBytes + f.size > MAX_BATCH_BYTES || cur.length >= MAX_BATCH_FILES)) {
        batches.push(cur)
        cur = []
        curBytes = 0
      }
      cur.push(f)
      curBytes += f.size
    }
    if (cur.length) batches.push(cur)

    const origBtnHtml = submit ? submit.innerHTML : ''
    try {
      let job
      if (batches.length <= 1) {
        data.append('async', '1')
        job = await api('import?async=1', data)
      } else {
        let uploadId = ''
        for (let bi = 0; bi < batches.length; bi++) {
          if (submit) submit.textContent = `正在分批上传（${bi + 1} / ${batches.length}）…`
          const fd = new FormData()
          if (uploadId) fd.append('upload_id', uploadId)
          for (const f of batches[bi]) {
            fd.append('files', f)
            if (f.keep) fd.append('keep', f.sha)
          }
          const stRes = await api('import/stage', fd)
          uploadId = stRes.upload_id
        }
        if (submit) submit.textContent = '正在启动后台整理…'
        const commitData = new FormData()
        commitData.append('upload_id', uploadId)
        commitData.append('mode', mode)
        commitData.append('smart', 1)
        commitData.append('async', '1')
        if (S.c) {
          commitData.append('id', S.c.id)
          if (S.pendingLinkGapKey) commitData.append('link_gap_key', S.pendingLinkGapKey)
        } else {
          const cf = caseFields()
          commitData.append('name', cf.name)
          commitData.append('brief', cf.brief)
          if (cf.cause) commitData.append('cause', cf.cause)
          if (cf.party_role) commitData.append('party_role', cf.party_role)
          if (cf.cause && cf.party_role) commitData.append('cause_confirmed', '1')
        }
        job = await api('import/commit?async=1', commitData)
      }
      S.files = []
      const linkedGap = S.pendingLinkGapKey
      S.pendingLinkGapKey = ''
      close()
      trackJob(job, { autoOpenIfIdle: true })
      toast(
        linkedGap
          ? '已提交补证材料识别，完成后将自动标为「已收到」并关联原问题'
          : batches.length > 1
            ? `已分 ${batches.length} 批完成上传并启动后台整理，期间可继续阅卷`
            : '已提交后台识别与整理，期间可继续阅卷或浏览其他案卷',
      )
    } finally {
      if (submit) {
        submit.innerHTML = origBtnHtml
        submit.disabled = false
      }
    }
    return
  }
  const loading = document.createElement('dialog')
  loading.innerHTML =
    '<div class="line"><div class="spin"></div><h2>正在整理材料</h2></div><p>本机识别文字、整理目录并提取重点事实…</p>'
  document.body.append(loading)
  loading.oncancel = (e) => e.preventDefault()
  loading.showModal()
  try {
    S.c = await api('import', data)
    S.files = []
    const linkedGap = S.pendingLinkGapKey
    S.pendingLinkGapKey = ''
    close()
    if (location.hash !== '#' + S.c.id) {
      history.pushState(null, '', '#' + S.c.id)
      S.lastHash = location.hash
    }
    select(S.c.docs[old])
    draw()
    if (linkedGap) toast('已补入材料并关联原补证问题（状态：已收到，请核实后确认）')
    if (S.c.errors.length) dialog('部分文件未导入', S.c.errors.map((e) => `<p>${esc(e)}</p>`).join(''))
  } finally {
    loading.remove()
    if (submit) submit.disabled = false
  }
}

$('#upload').onchange = (e) => {
  const list = [...e.target.files]
  e.target.value = ''
  addFiles(list).catch((e) => toast(e.message))
}

document.ondragover = (e) => {
  if (S.dragDocIds) return
  e.preventDefault()
  $('#drop')?.classList.add('over')
}

document.ondragleave = (e) => {
  if (S.dragDocIds) return
  if (!e.relatedTarget || e.target.id === 'drop') $('#drop')?.classList.remove('over')
}

document.ondrop = (e) => {
  if (S.dragDocIds) return
  e.preventDefault()
  if (!$('#drop')) return toast('请先打开新建案件或补充材料')
  $('#drop').classList.remove('over')
  addFiles([...e.dataTransfer.files]).catch((e) => toast(e.message))
}

Object.assign(actions, {
  close: () => close(true),
  create: () => (location.hash = 'new'),
  cases: () => (location.hash = 'cases'),
  demo: () => start('demo'),
  extra: () => start('extra'),
  submit: () => start('upload'),
  pick: () => $('#upload').click(),
  removefile: (i) => {
    S.files.splice(i, 1)
    queue()
  },
  append: () => {
    if (S.c.demo) {
      dialog(
        '补充模拟材料',
        '<p>将模拟退货单加入当前案卷，原有材料和笔记将保留。</p>',
        btn('extra', '补入退货单', 'solid'),
      )
      return
    }
    S.files = []
    dialog('补充材料', dropzone(), btn('submit', '整理材料', 'solid', true))
  },
  brief: () =>
    dialog(
      '案情与案由设置',
      formFields(true),
      btn('setbrief', '保存设置', 'solid'),
      'brief',
    ),
  delcase: async (id) => {
    const info =
      S.c && S.c.id === id
        ? {
            id: S.c.id,
            name: S.c.display_name,
            total_count: S.c.docs.length,
            ignored: ignoredDocs().length,
            version: S.c.version,
          }
        : S.caseList.find((x) => x.id === id)
    if (!info) return
    const total = info.total_count ?? info.count
    const igHint = info.ignored ? `，其中含 ${info.ignored} 份已忽略` : ''
    if (
      !(await askConfirm(
        `确定删除案件「${info.name}」（共 ${total} 份材料${igHint}）？\n该案件的全部原件副本、识别记录和笔记将彻底删除，无法恢复。`,
        { title: '删除案件', okText: '彻底删除', danger: true },
      ))
    )
      return
    await api(info.id + '/delete', '{}', info.version)
    for (const [jid, j] of [...trackedJobs.entries()]) {
      if (j.cid === info.id || j.result?.cid === info.id) {
        trackedJobs.delete(jid)
        markJobDismissed(jid)
      }
    }
    renderJobDock()
    close()
    toast('案件已删除')
    if (S.c && S.c.id === info.id) location.hash = 'cases'
    else await cases()
  },
  setbrief: async () => {
    const values = caseFields()
    const briefChanged = (values.brief || '') !== (S.c?.brief || '')
    busy(briefChanged ? '正在按新案情重筛重点摘录…' : '正在保存案情与案由设置…')
    try {
      const prevWs = S.workspace
      await save('brief', values, () => {
        draw(true)
      })
      const sum = S.c?.brief_update_summary
      if (prevWs === 'issues' && actions.issues) {
        await actions.issues()
      }
      if (!sum) {
        toast('已保存案情与案由设置')
        return
      }
      const prof = S.c?.cause_profile || {}
      const tplLabel =
        prof.issue_template === 'labor_termination' || String(prof.cause_subtype || '').includes('解除')
          ? '劳动争议 · 劳动合同解除专项核验'
          : prof.sales_draft_allowed
            ? '买卖合同纠纷（含起诉状初稿）'
            : '全案由通用争点核验'
      const metaHtml = sum.meta_changes?.length
        ? `<ul class="brief-sum-list">${sum.meta_changes.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>`
        : '<p class="muted">案名、案由与案情介绍内容均未发生变化。</p>'
      let rankHtml = ''
      if (sum.reranked) {
        if (sum.docs_changed?.length) {
          const rows = sum.docs_changed
            .slice(0, 8)
            .map((dc) => {
              const parts = [
                dc.added?.length ? `新增重点：${dc.added.join('、')}` : '',
                dc.removed?.length ? `移至其余：${dc.removed.join('、')}` : '',
              ]
                .filter(Boolean)
                .join('；')
              return `<li>${btn('jumpdoc:' + dc.id, esc(dc.title), 'anchor tiny')} <small>${esc(parts)}</small></li>`
            })
            .join('')
          rankHtml = `<p><strong>重点摘录已重筛（${esc(sum.rank_mode)}）</strong>：共扫描 ${sum.docs_scanned} 份有效材料，<b>${sum.docs_changed.length}</b> 份有变化（新增 ${sum.added_count} 条重点、移出 ${sum.removed_count} 条${sum.protected_count ? `；已保护 ${sum.protected_count} 条手动置顶/修订` : ''}）。</p><ul class="brief-sum-docs">${rows}</ul>`
        } else {
          rankHtml = `<p><strong>重点摘录已复核（${esc(sum.rank_mode)}）</strong>：扫描 ${sum.docs_scanned} 份有效材料，重点摘录与此前一致（未增减${sum.protected_count ? `，已保护 ${sum.protected_count} 条手动置顶/修订` : ''}）。</p>`
        }
      } else {
        rankHtml = `<p><strong>重点摘录未重跑</strong>：本次未修改「案情介绍」正文，已跳过耗时的重点重排，保留原有重点摘录。</p>`
      }
      const extraNotes = [
        `当前启用争点模板：<b>${esc(tplLabel)}</b>（切到「争点」页即可按新口径核验）。`,
        sum.has_chat_docs ? '聊天记录会话梳理未自动重跑；如需按新案情重理聊天，请点「管理 → 重新整理案卷 → 完整整理」。' : '',
        S.c?.deliverables?.export_status?.any_stale ? '部分既有导出文件已标为过期，出稿前建议重新导出。' : '',
      ]
        .filter(Boolean)
        .map((x) => `<li>${x}</li>`)
        .join('')
      dialog(
        '已更新案情与案由设置',
        `<div class="brief-sum-box">
          <h4>1. 本次变更内容</h4>${metaHtml}
          <h4>2. 对卷内重点的影响</h4>${rankHtml}
          <h4>3. 联动生效与提示</h4><ul class="brief-sum-list">${extraNotes}</ul>
        </div>`,
        btn('issues', '前往「争点」查看', 'outline') + btn('close', '知道了', 'solid'),
        'brief_summary',
      )
    } catch (e) {
      close()
      throw e
    }
  },
})
