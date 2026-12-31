/** 顶栏工作台与「事实与核查」弹窗（时间线、矩阵、裁决、模式 A 精读、改前对比）。 */

import { $, brand, btn, esc, icon, local, modal } from './dom.js'
import { S, actions, byId, item } from './state.js'
import { busy, close, dialog, toast } from './ui.js'
import { api, save, triggerExportDownload } from './api.js'
import { trackJob } from './jobs.js'
import { draw, select, showWorkspace } from './viewer.js'
import { navigateToTarget, pendingButtonHtml } from './pending_drawer.js'

export function reviewToolsParts() {
  const classic = S.c.docs.some((x) => x.kind !== '其他') || S.c.demo
  const expSt = S.c.deliverables?.export_status || {}
  const anyStale = Boolean(
    expSt.any_stale || expSt.draft?.is_stale || expSt.client_checklist?.is_stale || S.c.facts_export_status?.is_stale,
  )
  const staleDot = anyStale ? '<em class="stale-dot" title="材料已改，请重新导出">旧稿过期</em>' : ''
  const activeNav = ['reading', 'issues', 'deliverables'].includes(S.workspace) ? S.workspace : 'reading'

  // 顶栏简化为「阅卷｜争点｜出稿」+ 右侧常驻「待核 N」
  const primary =
    `<div class="top-nav-seg" role="navigation" aria-label="主导航">` +
    btn('reading', '阅卷', activeNav === 'reading' ? 'nav-seg-btn is-on' : 'nav-seg-btn') +
    btn('issues', '争点', activeNav === 'issues' ? 'nav-seg-btn is-on' : 'nav-seg-btn') +
    btn('deliverables', '出稿' + staleDot, activeNav === 'deliverables' ? 'nav-seg-btn is-on' : 'nav-seg-btn') +
    `</div>` +
    pendingButtonHtml()

  // 低频运维、模型设置与高危删案收进右侧「···」菜单
  const menu =
    btn('brief', icon('brief', 15) + '案情与案由设置', 'plain') +
    btn('brain', icon('sliders', 15) + '模型与全案精读设置', 'plain') +
    (!S.c.demo ? btn('reorg', icon('refresh', 15) + '重新整理案卷', 'plain') : '') +
    (S.c.reorg_diff ? btn('diff', icon('diff', 15) + '查看改前对比', 'plain') : '') +
    (S.c.reprocessed_from
      ? `<a class="plain" href="#${S.c.reprocessed_from.id}">${icon('left', 15)}返回原案 · ${
          S.c.source_live_status?.changed && S.c.source_live_status?.current_version
            ? `基于 v${S.c.reprocessed_from.version}（现 v${S.c.source_live_status.current_version}）`
            : `v${S.c.reprocessed_from.version}`
        }</a>`
      : '') +
    (classic ? `<a class="plain" href="/classic#${S.c.id}">${icon('right', 15)}旧版演示</a>` : '') +
    '<hr class="menu-sep">' +
    btn('delcase:' + S.c.id, icon('trash', 15) + '删除本案', 'plain danger')

  return { primary, menu }
}

export function renderTopBar() {
  if (!S.c) return
  const top = $('#top')
  top.classList.add('case-top')
  const { primary, menu } = reviewToolsParts()
  top.innerHTML = `<div class="top-ident">${brand}<span class="divider top-crumb-part"></span>${btn(
    'cases',
    `<span class="crumb-back">${icon('left', 14)}</span>全部案件`,
    'crumb top-crumb-part',
  )}<span class="sep top-crumb-part">/</span><strong class="caseTitle truncate" title="${esc(
    S.c.display_name,
  )}">${esc(S.c.display_name)}</strong>${S.c.demo ? '<em class="demo-tag">模拟</em>' : ''}</div><div class="space top-spacer"></div>${local}<div class="top-primary">${primary}</div><details class="top-more"><summary class="outline" aria-label="案件管理" title="案件管理（案情、重整、改前对比、删案）">${icon(
    'more',
    16,
  )}<span class="more-lbl">管理</span></summary><div class="top-more-menu">${btn(
    'cases',
    icon('folder', 15) + '全部案件',
    'plain top-more-cases',
  )}${menu}</div></details>`
}

export function renderExportBannerFor(st, label) {
  if (!st || !st.has_exports || !st.is_stale) return ''
  const latest = st.latest
  return `<div class="exp-banner stale"><strong>${esc(label)} · 材料已改，请重新导出</strong>（上次导出：v${latest.version} · ${esc(
    latest.exported_at,
  )}）</div>`
}

export function renderTimelineView(deliv) {
  const tl = deliv.timeline || { occurred: [], agreed: [], undated: [] }
  const reg = (r) => {
    const idx = S.factLinks.length
    S.factLinks.push({ doc: r.d, item: r.item, page: r.page, regions: r.regions, sids: r.sids })
    return idx
  }
  const renderRows = (title, items) => {
    if (!items.length) return ''
    return (
      `<div class="f-thread"><h4>${esc(title)}</h4>` +
      items
        .map((fr) => {
          const pills = (fr.recs || [])
            .map((r) => btn('seefact:' + reg(r), esc(`${byId(r.d)?.title || r.doc_title || '相关材料'} · 第${(r.page || 0) + 1}页`) + icon('loc', 12), 'anchor'))
            .join('')
          const stateBadge = fr.stmt_only
            ? '<span class="f-tag warn">单方陈述</span>'
            : `<span class="f-tag ${fr.state === 'agr' ? 'agr' : fr.state === 'est' ? 'est' : ''}">${esc(fr.state_label)}</span>`
          return `<div class="tl-row"><div class="tl-when">${esc(fr.date_display)}</div><div class="tl-main"><div class="f-top"><strong>${esc(fr.id)} · ${esc(fr.title)}</strong><div class="f-badges">${stateBadge}<span class="f-tag">${esc(fr.type_label)}</span>${fr.has_conflict ? '<span class="f-tag danger">含待核分歧</span>' : ''}</div></div><div class="tl-pills">${pills}</div></div></div>`
        })
        .join('') +
      '</div>'
    )
  }
  const switcher = `<div class="tl-switch">${[
    ['time', '按时间主轴'],
    ['type', '按事件类型泳道'],
    ['doc', '按材料泳道'],
  ]
    .map(([k, lbl]) => btn('tlgroup:' + k, lbl, S.tlGroupBy === k ? 'solid tiny' : 'outline tiny'))
    .join('')}</div>`
  if (S.tlGroupBy === 'time') {
    return (
      switcher +
      renderRows('已发生事实主轴', tl.occurred) +
      renderRows('合同/文件约定条款（不作已发生事实）', tl.agreed) +
      renderRows('未载明具体日期的事实', tl.undated)
    )
  }
  const all = deliv.chronicle || []
  const buckets = new Map()
  for (const fr of all) {
    if (S.tlGroupBy === 'type') {
      const k = fr.type_label || fr.t
      if (!buckets.has(k)) buckets.set(k, { label: k, list: [] })
      buckets.get(k).list.push(fr)
    } else {
      const seenDocIds = new Set()
      for (const r of fr.recs || []) {
        if (!r.d || seenDocIds.has(r.d)) continue
        seenDocIds.add(r.d)
        if (!buckets.has(r.d)) {
          buckets.set(r.d, { label: byId(r.d)?.title || r.doc_title || '相关材料', list: [] })
        }
        buckets.get(r.d).list.push(fr)
      }
    }
  }
  // 若按材料泳道有两份完全同名材料，按稳定出现顺序自动附加“第1份/第2份”消歧
  if (S.tlGroupBy !== 'type') {
    const labelCount = {}
    for (const b of buckets.values()) labelCount[b.label] = (labelCount[b.label] || 0) + 1
    const seenLabel = {}
    for (const b of buckets.values()) {
      if (labelCount[b.label] > 1) {
        seenLabel[b.label] = (seenLabel[b.label] || 0) + 1
        b.label = `${b.label}（第${seenLabel[b.label]}份）`
      }
    }
  }
  return switcher + [...buckets.values()].map((b) => renderRows(b.label, b.list)).join('')
}

export function renderMatrixView(deliv) {
  const mx = deliv.matrix || { cols: [], rows: [] }
  if (!mx.rows.length) return '<p class="diff-summary">暂无可对照的事实矩阵。</p>'
  const reg = (it) => {
    const idx = S.factLinks.length
    S.factLinks.push({ doc: it.d, item: it.item, page: it.page, regions: it.regions, sids: it.sids })
    return idx
  }
  const head = mx.cols.map((col) => `<th title="${esc(col.title)}">${esc(col.title.slice(0, 10))}</th>`).join('')
  const body = mx.rows
    .map((row) => {
      const tds = mx.cols
        .map((col) => {
          const list = row.cells[col.id] || []
          if (!list.length) return '<td class="mx-empty">—</td>'
          return (
            '<td>' +
            list
              .map((it) => {
                const bits = [it.date, it.amt != null ? Number(it.amt).toLocaleString() + '元' : '', it.nature].filter(Boolean).join(' · ')
                return btn('seefact:' + reg(it), esc(bits || it.q.slice(0, 14)) + icon('loc', 11), 'anchor mx-btn')
              })
              .join('') +
            '</td>'
          )
        })
        .join('')
      return `<tr class="${row.has_conflict ? 'mx-conflict' : ''}"><td><strong>${esc(row.fact_id)}</strong> ${esc(row.title)}<br><small>${esc(row.status_summary)}</small></td>${tds}</tr>`
    })
    .join('')
  return `<div class="mx-wrap"><table class="mx-table"><thead><tr><th>事实</th>${head}</tr></thead><tbody>${body}</tbody></table></div>`
}

export function renderExportStatusBox() {
  const st = S.c.facts_export_status
  if (!st || !st.has_exports) return ''
  const latest = st.latest
  const head = st.is_stale
    ? `<div class="exp-banner stale"><strong>材料已改，请重新导出</strong>（上次导出：v${latest.version} · .${esc(latest.fmt)} · ${esc(latest.exported_at)}）</div>`
    : ''
  const rows = (st.history || [])
    .slice(0, 5)
    .map(
      (r) =>
        `<li><span>v${r.version} · .${esc(r.fmt)} · ${esc(r.exported_at)}</span><span class="f-tag ${
          r.stale ? 'danger' : 'ok'
        }">${r.stale ? '已过期' : '当前有效'}</span></li>`,
    )
    .join('')
  return `${head}<details class="exp-hist"><summary>导出记录（${st.history.length} 条）</summary><ul>${rows}</ul></details>`
}

export function renderNarrativeView(deliv) {
  const sec = (title, list) =>
    list && list.length
      ? `<div class="f-thread"><h4>${esc(title)}</h4><ul class="narr-list">${list.map((fr) => `<li>${esc(fr.narrative_line)}</li>`).join('')}</ul></div>`
      : ''
  const tl = deliv.timeline || {}
  return (
    renderExportStatusBox() +
    sec('（一）已发生事实经过', tl.occurred) +
    sec('（二）合同/文件约定条款（不作已发生事实）', tl.agreed) +
    sec('（三）未载明具体日期的事实', tl.undated) +
    `<div class="brain-actions mt14">` +
    btn('dlfacts:docx', '导出 Word (.docx)', 'solid') +
    `<details class="inline-details"><summary>备用格式</summary><div class="line mt6">${btn('dlfacts:html', '离线看板 (.html)', 'outline tiny')}${btn('dlfacts:md', 'Markdown (.md)', 'outline tiny')}</div></details>` +
    `</div>`
  )
}

export function renderDecisionCards(dv) {
  S.decisionTargets = (dv && dv.targets) || []
  if (!S.decisionTargets.length) return ''
  const prog = dv.progress || { total: 0, decided: 0, stale: 0, unmatched: 0 }
  const cards = S.decisionTargets
    .map((t, ti) => {
      const dec = t.decision
      let badge = '<span class="f-tag warn">待处理</span>'
      if (dec && dec.state === 'active') {
        const lbl = dec.status === 'adopted' ? '已采用：' + dec.chosen_label : dec.status === 'dismissed' ? '已暂留' : '已确认'
        badge = `<span class="f-tag ok">${esc(lbl)}</span>`
      } else if (dec && dec.stale) {
        badge = `<span class="f-tag danger">原件变动需复核</span>`
      }
      const optBtns = (t.options || [])
        .map((o, oi) => {
          const isChosen = dec && dec.state === 'active' && dec.status === 'adopted' && dec.chosen_option_sig === o.sig
          const jumpIdx = S.factLinks.length
          S.factLinks.push({ doc: o.doc, item: o.item, page: o.page, regions: o.regions, sids: o.sids })
          return `<span class="dec-opt">${btn('seefact:' + jumpIdx, esc(o.label) + icon('loc', 12), 'anchor')}${
            t.kind === 'date_conflict' || t.kind === 'amount_conflict'
              ? btn('decide:' + ti + ':adopt:' + oi, isChosen ? '已采用' : '选择采用', isChosen ? 'solid tiny' : 'outline tiny')
              : ''
          }</span>`
        })
        .join('')
      const ops =
        dec && dec.state === 'active'
          ? btn('decide:' + ti + ':revert:-1', '撤销', 'text tiny')
          : btn('decide:' + ti + ':confirm:-1', '确认已知晓', 'outline tiny') + btn('decide:' + ti + ':dismiss:-1', '暂忽略', 'text tiny')
      return `<section class="finding dec-card ${dec && dec.state === 'active' ? 'done' : ''}"><div class="f-top"><h3>${esc(t.topic)}</h3>${badge}</div><p>${esc(t.text)}</p>${
        dec && dec.stale ? `<small class="dec-warn">${esc(dec.stale_reason)}（原记录：${esc(dec.chosen_label || dec.status)}）</small>` : ''
      }<div class="dec-opts">${optBtns}</div><div class="dec-ops">${ops}</div></section>`
    })
    .join('')
  const unmatchedHtml = (dv.unmatched || []).length
    ? `<div class="dec-warn">另有 ${dv.unmatched.length} 条原记录未在本次结果中匹配，请核对是否遗漏。</div>`
    : ''
  return `<div class="f-thread"><h4>冲突与待处理（已处理 ${prog.decided} / ${prog.total}${prog.stale ? ' · 需复核 ' + prog.stale : ''}）</h4>${unmatchedHtml}${cards}</div>`
}

export function renderCaseFacts(cf) {
  S.factLinks = []
  const regLink = (t) => {
    const idx = S.factLinks.length
    S.factLinks.push(t)
    return idx
  }
  const decHtml = renderDecisionCards(S.c.decision_view)
  const byIdFact = Object.fromEntries((cf.facts || []).map((f) => [f.id, f]))
  const used = new Set()
  const renderFactCard = (f) => {
    used.add(f.id)
    const badges = [
      `<span class="f-tag">${esc(f.type_label || f.t)}</span>`,
      f.stmt_only
        ? '<span class="f-tag warn">单方陈述</span>'
        : `<span class="f-tag ${f.state === 'agr' ? 'agr' : f.state === 'est' ? 'est' : ''}">${esc(f.state_label || f.state)}</span>`,
    ].join('')
    const recs = (f.recs || [])
      .map((r) => {
        const idx = regLink({
          doc: r.d,
          item: r.item,
          page: r.page,
          regions: r.regions,
          sids: r.sids,
          title: r.doc_title || r.d,
        })
        const docName = byId(r.d)?.title || r.doc_title || '相关材料'
        const meta = [docName, `第${(r.page || 0) + 1}页`, r.s || r.raw, r.amt != null ? `${Number(r.amt).toLocaleString()}元` : '', r.nature]
          .filter(Boolean)
          .join(' · ')
        return `<div class="f-rec">${btn('seefact:' + idx, esc(meta) + icon('loc', 13), 'anchor')}<small>“${esc(r.q)}”</small></div>`
      })
      .join('')
    return `<section class="finding f-card"><div class="f-top"><h3>${esc(f.id)} · ${esc(f.title)}</h3><div class="f-badges">${badges}</div></div><div class="f-recs">${recs}</div></section>`
  }
  const threadHtml = (cf.threads || [])
    .map((th) => {
      const cards = (th.facts || []).map((id) => byIdFact[id]).filter(Boolean).map(renderFactCard).join('')
      return cards ? `<div class="f-thread"><h4>${esc(th.title)}</h4>${cards}</div>` : ''
    })
    .join('')
  const rest = (cf.facts || []).filter((f) => !used.has(f.id)).map(renderFactCard).join('')
  const claimsHtml = (cf.claims || []).length
    ? `<div class="f-thread"><h4>单方主张 / 诉请（不作事实）</h4>${cf.claims
        .map((cl) => {
          const idx = regLink({ doc: cl.d, item: cl.item, page: cl.page, regions: cl.regions, sids: cl.sids })
          return `<div class="f-rec">${btn('seefact:' + idx, esc(cl.who + ' · ' + cl.title) + icon('loc', 13), 'anchor')}<small>“${esc(cl.q)}”</small></div>`
        })
        .join('')}</div>`
    : ''
  const st = cf.stats || {}
  const deliv = S.c.facts_delivery
  const tabBar = `<div class="f-tabs">${[
    ['threads', '冲突与裁决'],
    ['checks', `材料交叉核查（${(S.c.checks || []).length}）`],
    ['timeline', '时间线'],
    ['matrix', '对照矩阵'],
    ['narrative', '事实经过'],
  ]
    .map(([k, lbl]) => btn('facttab:' + k, lbl, S.factsTab === k ? 'solid tiny' : 'outline tiny'))
    .join('')}</div>`
  const scopeStr = deliv && deliv.scope_notes ? ' · ' + deliv.scope_notes.join('；') : ''
  let bodyHtml = decHtml + threadHtml + (rest ? `<div class="f-thread"><h4>其余事实</h4>${rest}</div>` : '') + claimsHtml
  if (S.factsTab === 'checks') bodyHtml = `<small>按本卷当前记载做跨材料比对，点击任意材料芯片直达原图对应位置。</small>` + (reviewList() || '<p>暂无可比对的跨材料线索。</p>')
  else if (deliv && S.factsTab === 'timeline') bodyHtml = renderTimelineView(deliv)
  else if (deliv && S.factsTab === 'matrix') bodyHtml = renderMatrixView(deliv)
  else if (deliv && S.factsTab === 'narrative') bodyHtml = renderNarrativeView(deliv)
  return (
    (cf.summary ? `<p class="diff-summary">${esc(cf.summary)}</p>` : '') +
    tabBar +
    bodyHtml
  )
}

export function renderLocalFactsAudit() {
  const tabBar = `<div class="f-tabs">${[
    ['checks', `跨材料核查（${(S.c.checks || []).length}）`],
    ['brain', '外部精读设置'],
  ]
    .map(([k, lbl]) => btn('facttab:' + k, lbl, (S.factsTab === 'brain' ? 'brain' : 'checks') === k ? 'solid tiny' : 'outline tiny'))
    .join('')}</div>`
  if (S.factsTab === 'brain') return tabBar + brainModalHtml()
  return tabBar + (reviewList() || '<p>暂无跨材料核查线索。时间线与对照矩阵需生成全案事实后展示。</p>')
}

export function brainModalHtml() {
  const prev = S.outboundPreview
  const engines = S.cliEngines || []
  const availEngines = engines.filter((e) => e.available)
  const curEng = S.selectedCliEngine || availEngines[0]?.id || engines[0]?.id || ''
  const hasFacts = Boolean(S.c?.case_facts?.facts?.length)
  const cliOptsHtml = engines.length
    ? engines
        .map(
          (e) =>
            `<option value="${esc(e.id)}" ${e.id === curEng ? 'selected' : ''} ${e.available ? '' : 'disabled'}>${esc(e.label)}${
              e.available ? '' : '（本机未安装）'
            }</option>`,
        )
        .join('')
    : '<option value="">正在探测本机已装 CLI…</option>'
  const curSpec = engines.find((e) => e.id === curEng)
  const cliPrev = prev && prev.mode === 'cli' ? prev : null
  const apiPrev = prev && prev.mode !== 'cli' ? prev : null

  const cliPrevHtml = cliPrev
    ? `<div class="org-cli-box mt8">
       <div><strong>外发前核对（本机 CLI 模式）</strong></div>
       <small>调用引擎：${esc(cliPrev.service || curEng)} · 隔离策略：${esc(cliPrev.model || '')}</small><br>
       <small>发送范围：<b>${cliPrev.active_doc_count}</b> 份有效材料${
         cliPrev.ignored_excluded_count ? `（已排除 ${cliPrev.ignored_excluded_count} 份已忽略材料）` : ''
       } · 字段：${esc((cliPrev.fields_sent || []).join('、'))} · 脱敏：${esc(cliPrev.desensitize_label)}</small>
       ${cliPrev.blocked ? `<div class="warn mt6">${esc(cliPrev.blocked_reason)}</div>` : ''}
       ${
         !cliPrev.blocked
           ? `<label class="line mt8"><input type="checkbox" id="cliAuthChk" ${S.cliAuthorized ? 'checked' : ''}><span>我已核对以上发送范围，显式授权本次调用（结果将在本机逐字回查原图坐标并生成独立副本，不改原案）</span></label>
              <div class="brain-actions mt8">${btn('runcli', '确认授权并后台全案精读', 'solid tiny')}${btn('clearpreview', '取消', 'outline tiny')}</div>`
           : ''
       }
      </div>`
    : ''

  const apiPrevHtml = apiPrev
    ? `<div class="org-cli-box mt8">
       <div><strong>外发前核对</strong></div>
       <small>接收服务：${esc(apiPrev.service || '（未填）')} · 模型：${esc(apiPrev.model || '（未填）')}</small><br>
       <small>发送范围：<b>${apiPrev.active_doc_count}</b> 份有效材料${
         apiPrev.ignored_excluded_count ? `（已排除 ${apiPrev.ignored_excluded_count} 份已忽略材料）` : ''
       } · 字段：${esc((apiPrev.fields_sent || []).join('、'))} · 脱敏：${esc(apiPrev.desensitize_label)}</small>
       ${apiPrev.blocked ? `<div class="warn mt6">${esc(apiPrev.blocked_reason)}</div>` : ''}
       ${
         !apiPrev.blocked
           ? `<div class="brain-actions mt8">${btn('runbrain', '确认范围并发送生成副本', 'solid tiny')}${btn('clearpreview', '取消', 'outline tiny')}</div>`
           : ''
       }
      </div>`
    : ''

  return (
    `<div class="brain-box">
      <h4>使用本机 AI CLI 执行全案精读（模式 A · 跨材料归并降噪）</h4>
      <small class="muted">将全卷有效材料的行号 OCR 数据包交给已登录的本机 CLI（Codex / Claude / Antigravity 等）通读归并，回到本机后逐字回查 OCR 坐标验真并生成独立副本，可将数百条零散摘录收敛为 15–40 条核心争点事实。</small>
      <label class="mt8">选择本机 CLI 引擎<select id="cliEngineSel">${cliOptsHtml}</select></label>
      ${curSpec ? `<small class="muted">${esc(curSpec.isolation_note || '')}</small>` : ''}
      <label class="line mt6"><input type="checkbox" id="cliDesensChk" ${S.cliDesensitize ? 'checked' : ''}><span>外发前自动脱敏（推荐：隐藏姓名、证件号、手机号、账号与机构名，返回后本机还原并核对原图）</span></label>
      ${
        hasFacts
          ? `<label class="line mt4"><input type="checkbox" id="cliIncChk" ${S.cliIncremental ? 'checked' : ''}><span>仅增量精读尚未覆盖的新增材料</span></label>`
          : ''
      }
      <div class="brain-actions mt8">${btn('previewcli', '预览外发范围', 'outline', !availEngines.length)}</div>
      ${!availEngines.length && engines.length ? '<small class="muted">未检测到已安装的 codex / claude / agy / codebuddy CLI，可使用下方自定义接口或手工导入。</small>' : ''}
      ${cliPrevHtml}
    </div>` +
    `<details class="brain-box" ${apiPrev ? 'open' : ''}><summary>连接自定义 OpenAI 兼容接口（本机 Ollama / 云端 API）</summary>` +
    `<label class="mt8">接口地址<input id="llmUrl" placeholder="例如 http://127.0.0.1:11434/v1" value="${esc(apiPrev?.service || '')}"></label>` +
    `<label>模型名<input id="llmModel" placeholder="例如 qwen3:14b" value="${esc(apiPrev?.model || '')}"></label>` +
    `<label>API Key <small>本机服务可留空，不落盘</small><input id="llmKey" type="password" placeholder="sk-..."></label>` +
    `<div class="brain-actions">${btn('previewbrain', '预览发送范围', 'outline')}</div>${apiPrevHtml}</details>` +
    `<details class="brain-box"><summary>手工导入事实 JSON / 下载 OCR 数据包</summary>` +
    `<div class="brain-actions mt8"><a class="outline tiny" href="/api/${S.c.id}/packet" download="${esc(S.c.id)}_packet.json">下载本卷 OCR 数据包（仅含有效材料）</a></div>` +
    `<textarea id="factsJson" rows="5" placeholder='粘贴 {"cause":"...", "facts":[...]} JSON'></textarea>` +
    `<div class="brain-actions">${btn('importfacts', '导入并生成精读副本', 'outline tiny')}</div></details>`
  )
}

export function diffTable(diff) {
  const liveSt = S.c?.source_live_status
  const versionNotice = (liveSt?.changed && liveSt.notice) || diff.version_notice || ''
  const versionBanner = versionNotice
    ? `<div class="warn"><strong>版本保护提示：</strong>${esc(versionNotice)}</div>`
    : ''

  // 人工整理成果保护核算（优先置顶展示）
  const mr = diff.manual_report
  let manualHtml = ''
  if (mr && mr.totals && mr.totals.input > 0) {
    const mt = mr.totals
    const liveReviewsById = Object.fromEntries(
      (S.c?.reorg_manual_review || []).map((r) => [r.review_id, r]),
    )
    const catRows = (mr.categories || [])
      .map(
        (cat) =>
          `<tr><td>${esc(cat.label)}</td><td class="num">${cat.input}</td><td class="num up">${cat.kept}</td><td class="num ${cat.invalidated ? 'down' : ''}">${cat.invalidated}</td><td class="num ${cat.unmatched ? 'down' : ''}">${cat.unmatched}</td></tr>`,
      )
      .join('')

    const pendingItems = [...(mr.invalidated || []), ...(mr.unmatched || [])].map((entry) => ({
      ...entry,
      ...(liveReviewsById[entry.review_id] || {}),
    }))

    const renderReviewCard = (r) => {
      const isInv = r.status === 'invalidated'
      const badge = r.resolved
        ? `<span class="f-tag ok">已处理（${esc(r.resolution || '完成')}）</span>`
        : isInv
          ? '<span class="f-tag danger">失效待核</span>'
          : '<span class="f-tag warn">未匹配待核</span>'
      const locBtn = r.doc
        ? btn('jumpdiffrev:' + encodeURIComponent(r.review_id), '定位原图', 'outline tiny')
        : ''
      const opsHtml = r.resolved
        ? ''
        : isInv
          ? btn('reorgrev:' + encodeURIComponent(r.review_id) + ':apply_old', '沿用旧值', 'solid tiny') +
            btn('reorgrev:' + encodeURIComponent(r.review_id) + ':keep_new', '采用新识别', 'outline tiny')
          : (r.op_type === 'item_edit' || r.op_type === 'item_add'
              ? btn('reorgrev:' + encodeURIComponent(r.review_id) + ':restore_as_manual', '补回为人工摘录', 'solid tiny')
              : '') + btn('reorgrev:' + encodeURIComponent(r.review_id) + ':dismiss', '已知晓忽略', 'outline tiny')
      return `<div class="diff-rev-card ${r.resolved ? 'is-done' : ''}">
        <div class="f-top"><strong>${esc(r.op_label || r.op_type)} · ${esc(r.doc_title || r.doc || '全卷')}${r.doc ? ` 第 ${(r.page || 0) + 1} 页` : ''}</strong>${badge}</div>
        ${r.reason ? `<p class="diff-rev-reason">${esc(r.reason)}</p>` : ''}
        <div class="diff-kv">
          <div><small>旧值：</small><span>${esc(String(r.old_value ?? '—'))}</span></div>
          ${r.new_value !== undefined && r.new_value !== '' ? `<div><small>新值：</small><span>${esc(String(r.new_value))}</span></div>` : ''}
        </div>
        <div class="line wrap mt4">${locBtn}${opsHtml}</div>
      </div>`
    }

    const keptHtml = (mr.kept || []).length
      ? `<details class="diff-kept-details"><summary>已沿用的人工成果（${mr.kept.length} 项）</summary><div class="diff-list mt6">${mr.kept
          .map(
            (k) =>
              `<div class="diff-row">${
                k.doc ? btn('jumpdoc:' + esc(k.doc), esc(k.doc_title || k.doc), 'anchor tiny') : '<span class="pill">全卷</span>'
              }<span><b>${esc(k.op_label)}</b>：${esc(String(k.old_value ?? ''))}</span></div>`,
          )
          .join('')}</div></details>`
      : ''

    manualHtml = `<div class="diff-manual-box">
      <div class="f-top"><h3 class="diff-head">人工成果保护核算</h3><span class="f-tag ${mt.invalidated || mt.unmatched ? 'warn' : 'ok'}">共 ${mt.input} 项 · 沿用 ${mt.kept} · 失效 ${mt.invalidated} · 未匹配 ${mt.unmatched}</span></div>
      <table class="diff-table"><thead><tr><th>人工操作</th><th>输入</th><th>沿用</th><th>失效待核</th><th>未匹配</th></tr></thead><tbody>${catRows}</tbody></table>
      ${pendingItems.length ? `<div class="diff-rev-list">${pendingItems.map(renderReviewCard).join('')}</div>` : ''}
      ${keptHtml}
    </div>`
  }

  const rows = (diff.metrics || [])
    .map(
      (m) =>
        `<tr><td>${esc(m.label)}</td><td class="num">${esc(m.before)}</td><td class="num">${esc(m.after)}</td><td class="num ${String(m.delta).startsWith('+') ? 'up' : String(m.delta).startsWith('-') ? 'down' : ''}">${esc(m.delta)}</td></tr>`,
    )
    .join('')
  const changes = (diff.doc_changes || [])
    .map(
      (ch) =>
        `<div class="diff-row">${btn('jumpdoc:' + ch.doc, esc(byId(ch.doc)?.title || ch.title || ch.filename), 'anchor')}<span>${esc(ch.summary)}</span></div>`,
    )
    .join('')
  return (
    versionBanner +
    `<small>对照原案：${esc(diff.source_name)}（v${diff.source_version}） · 模式：${diff.use_ai ? '含本地 AI（' + esc(diff.model_name) + '）' : '快速规则模式'} · 耗时 ${esc(diff.elapsed_sec)}s</small>` +
    `<p class="diff-summary">${esc(diff.summary || '')}</p>` +
    manualHtml +
    `<table class="diff-table"><thead><tr><th>核对指标</th><th>改前</th><th>改后</th><th>变化</th></tr></thead><tbody>${rows}</tbody></table>` +
    (changes
      ? `<h3 class="diff-head">单份材料变化（显示 ${diff.doc_changes.length} / 共 ${diff.doc_changes_total} 份，点击可跳转）</h3><div class="diff-list">${changes}</div>`
      : '<p class="diff-summary">各份材料分类与提取条数与原案一致。</p>') +
    (S.c.reprocessed_from
      ? '<div class="diff-foot"><a href="#' +
        S.c.reprocessed_from.id +
        '" class="text">返回原案 · v' +
        S.c.reprocessed_from.version +
        '</a></div>'
      : '')
  )
}

export function reviewList() {
  return S.c.checks
    .map(
      (a, n) =>
        '<section class="finding"><h3>' +
        esc(a.topic) +
        '</h3><p>' +
        esc(a.text) +
        '</p><div>' +
        a.targets
          .map((r, i) => btn('see:' + n + ':' + i, esc(r.title) + icon('loc', 13), 'anchor'))
          .join('') +
        '</div></section>',
    )
    .join('')
}

export function jumpTarget(link) {
  if (!link) return
  navigateToTarget(link, { closeModal: true })
}

export function jumpCheck(n, i) {
  jumpTarget(S.c.checks[n]?.targets?.[i])
}

Object.assign(actions, {
  reading: () => {
    close()
    if (!$('#workspace-reading .desk') && S.c && S.d) {
      S.workspace = 'reading'
      draw(true)
    } else {
      showWorkspace('reading')
    }
  },
  audit: () => {
    S.factsTab = 'checks'
    actions.facts()
  },
  see: jumpCheck,
  seefact: (idx) => jumpTarget(S.factLinks[+idx]),
  facttab: async (k) => {
    S.factsTab = k
    if (k === 'brain' && S.c?.id && !(S.cliEngines || []).length) {
      try {
        const res = await api(S.c.id + '/facts/engines')
        S.cliEngines = res?.engines || []
        if (!S.selectedCliEngine) S.selectedCliEngine = S.cliEngines.find((e) => e.available)?.id || ''
      } catch {}
    }
    actions.facts()
  },
  tlgroup: (k) => {
    S.tlGroupBy = k
    if (S.workspace === 'issues') actions.issuetab('timeline')
    else actions.facts()
  },
  decide: async (ti, op, oi) => {
    const t = S.decisionTargets[+ti]
    if (!t) return
    const opt = +oi >= 0 ? (t.options || [])[+oi] : null
    const payload = {
      target_key: t.target_key,
      decision_id: t.decision?.decision_id || '',
      op,
      chosen_option_sig: opt ? opt.sig : '',
      fingerprint: t.fingerprint,
    }
    S.c = await api(S.c.id + '/decision', JSON.stringify(payload))
    S.d = byId(S.d.id) || S.c.docs[0]
    draw(true)
    actions.facts()
    toast(op === 'revert' ? '已撤销裁决并记入审计流水' : '裁决已保存，重跑与补传后自动保留')
  },
  dlfacts: (fmt) => triggerExportDownload(`/api/${S.c.id}/facts/export/${fmt}?v=${S.c.version}`, 600),
  facts: () => {
    if (S.c.case_facts && S.c.case_facts.facts && S.c.case_facts.facts.length) {
      if (S.factsTab === 'brain') S.factsTab = 'threads'
      dialog(
        '事实与核查（点击任意记载直达原图高亮）',
        renderCaseFacts(S.c.case_facts),
        btn('brain', '更新全案精读 / 导入 JSON', 'outline tiny') +
          btn('deliverables', '前往「交付与出稿」', 'solid tiny'),
        'facts',
      )
      modal.classList.add('audit', 'wide-modal')
    } else {
      if (!['checks', 'brain'].includes(S.factsTab)) S.factsTab = 'checks'
      dialog(
        '事实与核查（本机离线）',
        renderLocalFactsAudit(),
        btn('deliverables', '前往「交付与出稿」', 'solid tiny'),
        'facts',
      )
      modal.classList.add('audit', 'wide-modal')
    }
  },
  brain: async () => {
    S.outboundPreview = null
    S.cliAuthorized = false
    if (S.c?.id) {
      try {
        const res = await api(S.c.id + '/facts/engines')
        S.cliEngines = res?.engines || []
        if (!S.selectedCliEngine || !S.cliEngines.some((e) => e.id === S.selectedCliEngine && e.available)) {
          S.selectedCliEngine = S.cliEngines.find((e) => e.available)?.id || ''
        }
      } catch {
        S.cliEngines = []
      }
    }
    dialog('全案精读（模式 A）与模型设置', brainModalHtml(), '', 'brain')
    modal.classList.add('audit')
  },
  clearpreview: () => {
    S.outboundPreview = null
    S.cliAuthorized = false
    if (S.activeModal?.kind === 'brain') {
      dialog('全案精读（模式 A）与模型设置', brainModalHtml(), '', 'brain')
      modal.classList.add('audit')
    } else actions.facts()
  },
  previewcli: async () => {
    const engine = $('#cliEngineSel')?.value || S.selectedCliEngine
    if (!engine) return toast('当前未检测到可用的本机 CLI 引擎')
    S.selectedCliEngine = engine
    S.cliDesensitize = Boolean($('#cliDesensChk')?.checked ?? true)
    S.cliIncremental = Boolean($('#cliIncChk')?.checked ?? false)
    S.cliAuthorized = false
    S.outboundPreview = await api(
      S.c.id + '/facts/preview',
      JSON.stringify({
        mode: 'cli',
        engine,
        desensitized: S.cliDesensitize,
        incremental: S.cliIncremental,
      }),
    )
    if (S.activeModal?.kind === 'brain') {
      dialog('全案精读（模式 A）与模型设置', brainModalHtml(), '', 'brain')
      modal.classList.add('audit')
    } else actions.facts()
  },
  runcli: async () => {
    const engine = S.outboundPreview?.engine || $('#cliEngineSel')?.value || S.selectedCliEngine
    if (!engine) return toast('请先选择本机 CLI 引擎')
    const authChecked = Boolean($('#cliAuthChk')?.checked)
    if (!authChecked) return toast('请先勾选显式外发授权确认框')
    S.outboundPreview = null
    S.cliAuthorized = false
    const job = await api(
      S.c.id + '/facts?async=1',
      JSON.stringify({
        mode: 'cli',
        engine,
        desensitized: S.cliDesensitize,
        incremental: S.cliIncremental,
        authorized: true,
        create_copy: true,
        async: true,
      }),
    )
    close()
    trackJob(job)
    toast('已转入后台执行全案精读（模式 A），完成后可在右下角一键查看精读争点')
  },
  previewbrain: async () => {
    const base_url = $('#llmUrl')?.value.trim()
    const model = $('#llmModel')?.value.trim()
    if (!base_url || !model) return toast('请先填写接口地址与模型名')
    const keyVal = $('#llmKey')?.value || ''
    S.outboundPreview = await api(S.c.id + '/facts/preview', JSON.stringify({ mode: 'api', base_url, model, incremental: false }))
    if (S.activeModal?.kind === 'brain') {
      dialog('全案精读（模式 A）与模型设置', brainModalHtml(), '', 'brain')
      modal.classList.add('audit')
    } else {
      actions.facts()
    }
    if ($('#llmKey') && keyVal) $('#llmKey').value = keyVal
  },
  runbrain: async () => {
    const base_url = $('#llmUrl')?.value.trim()
    const model = $('#llmModel')?.value.trim()
    const api_key = $('#llmKey')?.value.trim()
    if (!base_url || !model) return toast('请填写接口地址与模型名')
    S.outboundPreview = null
    busy('正在调用接口精读并在本机核对原图坐标')
    try {
      const result = await api(
        S.c.id + '/facts',
        JSON.stringify({ mode: 'api', base_url, model, api_key, create_copy: true }),
      )
      location.hash = result.id + '/facts'
    } finally {
      close()
    }
  },
  importfacts: async () => {
    const raw = $('#factsJson')?.value.trim()
    if (!raw) return toast('请先粘贴通用事实 JSON')
    busy('正在本机逐字回查 OCR 坐标并绑定原图')
    try {
      const result = await api(
        S.c.id + '/facts',
        JSON.stringify({ facts: raw, engine: 'manual-import', create_copy: true }),
      )
      location.hash = result.id + '/facts'
    } finally {
      close()
    }
  },
  verify: (id) => save('verify', { id }),
  reorg: () =>
    dialog(
      '重新整理案卷',
      '<p>按最新规则生成一份独立副本，<strong>原案、核对记录和笔记都会保留</strong>，完成后可查看改前后对比。</p>' +
        '<p>完整整理会重新筛选重点和梳理对话（材料多时约 1–3 分钟）；快速整理仅按规则重新分类提取，几秒完成。</p>',
      btn('reorg_fast', '快速整理', 'outline') + btn('reorg_ai', '完整整理', 'solid'),
    ),
  reorg_ai: async () => {
    const job = await api(S.c.id + '/reorganize?async=1', JSON.stringify({ use_ai: true, async: true }))
    close()
    trackJob(job)
    toast('已转入后台重新整理（含本地 AI），期间可继续阅卷与保存')
  },
  reorg_fast: async () => {
    const job = await api(S.c.id + '/reorganize?async=1', JSON.stringify({ use_ai: false, async: true }))
    close()
    trackJob(job)
    toast('已转入后台快速整理，完成后在右下角一键查看对比')
  },
  diff: () => {
    if (!S.c.reorg_diff) return toast('当前案卷暂无改前对比数据')
    dialog('重新整理 · 改前后对比', diffTable(S.c.reorg_diff), '', 'diff')
    modal.classList.add('audit', 'wide-modal')
  },
  jumpdiffrev: (encReviewId) => {
    const rid = decodeURIComponent(encReviewId)
    const rev = (S.c?.reorg_manual_review || []).find((r) => r.review_id === rid)
    if (!rev || !rev.doc) return toast('未找到对应原件位置')
    jumpTarget({
      doc: rev.doc,
      page: rev.page || 0,
      item: rev.item_id || '',
      regions: rev.regions || rev.source_anchor?.boxes || [],
      sids: rev.source_anchor?.sids || [],
    })
  },
  reorgrev: async (encReviewId, action) => {
    const review_id = decodeURIComponent(encReviewId)
    await save('resolve_reorg_review', { review_id, action }, () => {
      draw(true)
      if (S.activeModal?.kind === 'diff' && S.c?.reorg_diff) {
        dialog('重新整理 · 改前后对比', diffTable(S.c.reorg_diff), '', 'diff')
        modal.classList.add('audit', 'wide-modal')
      }
      toast('已处理重整差异项并记入审计流水')
    })
  },
  jumpdoc: (eid) => {
    const target = byId(eid)
    if (!target) return
    close(false)
    showWorkspace('reading')
    select(target, 0)
    draw()
  },
  reread: () => actions.reorg(),
  copyread: async () => actions.reorg_ai(),
})
