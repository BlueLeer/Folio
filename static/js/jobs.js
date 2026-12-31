/** 右下角非阻塞后台任务浮窗（#job-dock）与轮询恢复。 */

import { $, btn, esc, modal } from './dom.js'
import { S, actions, trackedJobs } from './state.js'
import { dialog, isEvEditDirty, toast } from './ui.js'
import { api } from './api.js'
import { openOrgPlanModal, setActiveOrgPlan } from './directory.js'
import { route } from './events.js'

export const DISMISSED_JOBS_KEY = 'folio_dismissed_jobs'

export function dismissedJobs() {
  const out = new Set()
  for (const store of [localStorage, sessionStorage]) {
    try {
      const arr = JSON.parse(store.getItem(DISMISSED_JOBS_KEY) || '[]')
      if (Array.isArray(arr)) arr.forEach((x) => out.add(x))
    } catch {}
  }
  return out
}

export function markJobDismissed(jid) {
  const s = dismissedJobs()
  s.add(jid)
  const payload = JSON.stringify([...s].slice(-80))
  try {
    localStorage.setItem(DISMISSED_JOBS_KEY, payload)
  } catch {}
  try {
    sessionStorage.setItem(DISMISSED_JOBS_KEY, payload)
  } catch {}
}

function currentHashCaseId() {
  const seg = location.hash.slice(1).split('/')[0]
  return /^[\da-f]{32}$/.test(seg) ? seg : ''
}

export async function restoreJobs() {
  try {
    const list = await api('jobs')
    if (!Array.isArray(list)) return
    const hidden = dismissedJobs()
    const activeCid = S.c?.id || currentHashCaseId()
    let hasActive = false
    for (const j of list) {
      if (j.status === 'queued' || j.status === 'running') {
        trackedJobs.set(j.id, { ...j, _opts: trackedJobs.get(j.id)?._opts || {} })
        hasActive = true
      } else if (!hidden.has(j.id)) {
        // 已完成的普通导入任务若用户已在查看该案卷（且无错误），自动收起不再遮挡工作台
        if (
          j.status === 'done' &&
          !j.result?.errors?.length &&
          !j.result?.route &&
          activeCid &&
          j.result?.cid === activeCid
        ) {
          markJobDismissed(j.id)
          continue
        }
        trackedJobs.set(j.id, { ...j, _opts: trackedJobs.get(j.id)?._opts || {} })
      }
    }
    renderJobDock()
    if (hasActive && !S.jobPollTimer) S.jobPollTimer = setInterval(pollJobs, 1200)
  } catch {}
}

export function ensureJobDock() {
  let el = $('#job-dock')
  if (!el) {
    el = document.createElement('div')
    el.id = 'job-dock'
    document.body.append(el)
  }
  return el
}

export function renderJobDock() {
  const list = [...trackedJobs.values()]
  const dock = ensureJobDock()
  if (!list.length) {
    dock.innerHTML = ''
    return
  }
  const dismissibleCount = list.filter((j) => j.status === 'done' || j.status === 'error').length
  const clearAllBar =
    dismissibleCount >= 2
      ? `<div class="job-dock-bar">${btn('dismissalljobs', `关闭已完成 (${dismissibleCount})`, 'text tiny')}</div>`
      : ''
  dock.innerHTML = clearAllBar + list
    .map((j) => {
      const cls = j.status === 'done' ? 'ok' : j.status === 'error' ? 'err' : 'run'
      const openBtn =
        j.status === 'done' && j.result?.cid
          ? btn(
              'openjob:' + j.id,
              j.result.route === 'diff'
                ? '查看改前对比'
                : j.result.route === 'orgplan'
                  ? '查看整理提案'
                  : j.result.route === 'issues'
                    ? '查看精读争点'
                    : '打开案卷',
              'solid tiny',
            )
          : ''
      const dismissBtn =
        j.status === 'done' || j.status === 'error' ? btn('dismissjob:' + j.id, '关闭', 'text tiny') : ''
      const pct = j.status === 'done' ? 100 : j.progress || 0
      const dot = j.status === 'running' || j.status === 'queued'
        ? '<span class="lime-dot lime-dot--pulse" aria-hidden="true"></span>'
        : j.status === 'done'
          ? '<span class="lime-dot" aria-hidden="true"></span>'
          : ''
      return `<div class="job-card ${cls}"><div class="job-top"><strong>${dot}${esc(j.title)}</strong><small>${j.elapsed_sec || 0}s</small></div><div class="job-stage">${esc(
        j.status === 'error' ? j.error : j.stage,
      )}</div><div class="job-bar"><span style="width:${pct}%"></span></div>${
        openBtn || dismissBtn ? `<div class="job-ops">${openBtn}${dismissBtn}</div>` : ''
      }</div>`
    })
    .join('')
}

export function trackJob(job, opts = {}) {
  trackedJobs.set(job.id, { ...job, _opts: opts })
  renderJobDock()
  if (!S.jobPollTimer) S.jobPollTimer = setInterval(pollJobs, 1200)
}

export async function pollJobs() {
  const active = [...trackedJobs.values()].filter((j) => j.status === 'queued' || j.status === 'running')
  if (!active.length) {
    clearInterval(S.jobPollTimer)
    S.jobPollTimer = null
    return
  }
  for (const prev of active) {
    try {
      const fresh = await api('jobs/' + prev.id)
      const merged = { ...fresh, _opts: prev._opts }
      trackedJobs.set(prev.id, merged)
      if (fresh.status === 'done') {
        const res = fresh.result || {}
        toast(fresh.title + ' 已完成')
        if (res.route === 'orgplan' && res.plan_id && S.c && S.c.id === res.cid) {
          const reqCid = S.c.id
          const busyUi = modal.open || Boolean($('.inline')) || isEvEditDirty()
          if (!busyUi) {
            try {
              const fetched = await api(reqCid + '/organize/plan?plan_id=' + encodeURIComponent(res.plan_id))
              const stillSafe = S.c && S.c.id === reqCid && !modal.open && !$('.inline') && !isEvEditDirty()
              const isNewer =
                !S.orgPlan ||
                S.orgPlan.case_version !== fetched?.plan?.case_version ||
                String(fetched?.plan?.submitted_at || '') >= String(S.orgPlan.submitted_at || '')
              if (fetched?.plan && stillSafe && isNewer) {
                setActiveOrgPlan(fetched.plan)
                trackedJobs.delete(prev.id)
                markJobDismissed(prev.id)
                openOrgPlanModal()
                continue
              }
            } catch {}
          }
          continue
        }
        if (prev._opts?.autoOpenIfIdle && res.cid) {
          const onCreate = !/^[\da-f]{32}$/.test(location.hash.slice(1).split('/')[0])
          if (onCreate || (S.c && S.c.id === res.cid)) {
            trackedJobs.delete(prev.id)
            markJobDismissed(prev.id)
            if (res.route) location.hash = res.cid + '/' + res.route
            else if (location.hash === '#' + res.cid) route()
            else location.hash = res.cid
            if (res.errors?.length)
              setTimeout(
                () => dialog('部分文件未导入', res.errors.map((e) => `<p>${esc(e)}</p>`).join('')),
                300,
              )
          }
        } else if (res.cid && S.c && S.c.id === res.cid && !res.errors?.length) {
          // 当前已在目标案卷内：短暂停留 6 秒后自动收起，避免长期停留遮挡页面
          const autoId = prev.id
          setTimeout(() => {
            const cur = trackedJobs.get(autoId)
            if (cur && cur.status === 'done') {
              trackedJobs.delete(autoId)
              markJobDismissed(autoId)
              renderJobDock()
            }
          }, 6000)
        }
      } else if (fresh.status === 'error') {
        toast('后台任务失败：' + fresh.error)
      }
    } catch (err) {
      if (err?.status === 404) {
        trackedJobs.delete(prev.id)
        markJobDismissed(prev.id)
      }
      // 其他网络瞬断时下轮继续轮询
    }
  }
  renderJobDock()
}

Object.assign(actions, {
  openjob: async (jid) => {
    const j = trackedJobs.get(jid)
    if (!j?.result?.cid) return
    const res = j.result
    trackedJobs.delete(jid)
    markJobDismissed(jid)
    renderJobDock()
    if (res.route === 'orgplan' && S.c && S.c.id === res.cid) {
      const reqCid = S.c.id
      const q = res.plan_id ? '?plan_id=' + encodeURIComponent(res.plan_id) : ''
      const fetched = await api(reqCid + '/organize/plan' + q)
      if (!S.c || S.c.id !== reqCid) return
      if (fetched?.plan) setActiveOrgPlan(fetched.plan)
      openOrgPlanModal()
      return
    }
    if (res.route === 'orgplan' && res.plan_id) location.hash = res.cid + '/orgplan/' + res.plan_id
    else if (res.route) location.hash = res.cid + '/' + res.route
    else if (location.hash === '#' + res.cid) route()
    else location.hash = res.cid
    if (res.errors?.length)
      setTimeout(() => dialog('部分文件未导入', res.errors.map((e) => `<p>${esc(e)}</p>`).join('')), 300)
  },
  dismissjob: (jid) => {
    trackedJobs.delete(jid)
    markJobDismissed(jid)
    renderJobDock()
  },
  dismissalljobs: () => {
    for (const [jid, j] of [...trackedJobs.entries()]) {
      if (j.status === 'done' || j.status === 'error') {
        trackedJobs.delete(jid)
        markJobDismissed(jid)
      }
    }
    renderJobDock()
  },
})
