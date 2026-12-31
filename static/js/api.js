/** 后端 API 请求封装、乐观锁保存与导出状态刷新。 */

import { $, modal } from './dom.js'
import { S, actions, byId, ordered } from './state.js'
import { clearEvEditState, close, toast } from './ui.js'
import { draw } from './viewer.js'
import { renderExportBannerFor, renderTopBar } from './facts.js'

export async function api(path, data, version) {
  const options = data
    ? {
        method: 'POST',
        body: data,
        headers: { 'X-Case': 'local', 'X-Version': String(version ?? S.c?.version ?? 0) },
      }
    : {}
  if (typeof data === 'string') options.headers['Content-Type'] = 'application/json'
  const res = await fetch('/api/' + path, options)
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    const err = new Error(body.error || '操作失败，请刷新页面后重试')
    err.status = res.status
    throw err
  }
  return res.json()
}

export async function save(op, data = {}, after) {
  const id = S.d?.id,
    old = S.page
  S.orgAuthorized = false
  S.c = await api(S.c.id + '/reading', JSON.stringify({ op, doc: id, page: S.page, ...data }))
  S.d = byId(id) || (data.docs?.length && byId(data.docs[0])) || ordered()[0] || S.c.docs[0]
  S.page = Math.min(old, Math.max(0, (S.d?.pages || 1) - 1))
  close()
  if (after) after()
  else draw(true)
}

export function scheduleExportRefresh(delayMs = 600) {
  const origin = S.c
  const originWs = S.workspace
  const originModal = S.activeModal
  setTimeout(async () => {
    try {
      if (!origin || origin !== S.c) return
      const latest = await api(origin.id)
      if (origin !== S.c || latest.version !== S.c.version) return
      // 下载只影响导出记录，避免刷新整个案卷或替换正在编辑的输入。
      S.c.facts_export_status = latest.facts_export_status
      if (S.c.deliverables && latest.deliverables) {
        S.c.deliverables.export_status = latest.deliverables.export_status
      }
      renderTopBar()
      if (originWs === 'issues' && S.workspace === 'issues') {
        const banner = $('#workspace-issues .exp-banner')
        if (banner && S.c.cause_profile?.sales_draft_allowed) {
          banner.outerHTML = renderExportBannerFor(S.c.deliverables?.export_status?.draft, '《起诉状初稿》')
        }
      } else if (originWs === 'deliverables' && S.workspace === 'deliverables') {
        if (S.editingEvDoc || $('#newGapInput')?.value) return
        const pane = $('#workspace-deliverables')
        const scroll = pane ? pane.scrollTop : 0
        actions.deliverables()
        if (pane) pane.scrollTop = scroll
      } else if (originModal && modal.open && S.activeModal === originModal && originModal.kind === 'facts') {
        const scroll = modal.scrollTop
        actions.facts()
        modal.scrollTop = scroll
      }
    } catch {
      if (origin === S.c && originWs === S.workspace) toast('未能更新导出记录，请重新切换页面核对。')
    }
  }, delayMs)
}

export function triggerExportDownload(url, delayMs = 600) {
  const a = document.createElement('a')
  a.href = url
  a.download = ''
  document.body.append(a)
  a.click()
  a.remove()
  scheduleExportRefresh(delayMs)
}

export async function runDeliverableOp(payload, { msg = '', resetEdit = false, preserveScroll = false } = {}) {
  const pane = $('#workspace-deliverables')
  const prevScroll = preserveScroll && pane ? pane.scrollTop : null
  S.c = await api(S.c.id + '/deliverables', JSON.stringify(payload))
  S.d = byId(S.d.id) || S.c.docs[0]
  if (resetEdit) clearEvEditState()
  draw(true)
  if (S.workspace === 'deliverables') actions.deliverables()
  if (prevScroll !== null && pane) pane.scrollTop = prevScroll
  if (msg) toast(msg)
}
