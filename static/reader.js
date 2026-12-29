const $ = (s) => document.querySelector(s),
  all = (s) => [...document.querySelectorAll(s)]
const modal = $('#dialog'),
  app = $('#app')
const esc = (x) =>
  String(x ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
const glyph = {
  left: 'M15 6l-6 6 6 6',
  right: 'M9 6l6 6-6 6',
  down: 'M6 9l6 6 6-6',
  plus: 'M5 12h14M12 5v14',
  minus: 'M5 12h14',
  close: 'M6 6l12 12M18 6L6 18',
  check: 'M4 12l5 5L20 6',
  more: 'M5 12h.5M12 12h.5M19 12h.5',
  doc: 'M5 3h9l5 5v13H5z M14 3v6h5M9 13h6M9 17h5',
  folder: 'M3 6a1 1 0 0 1 1-1h6l2 2h8a1 1 0 0 1 1 1v11H3zM3 10h18',
  upload: 'M12 16V3M6 9l6-6 6 6M4 15v6h16v-6',
  arrow: 'M4 12h16M14 6l6 6-6 6',
  lock: 'M6 10h12v10H6zM8 10V7a4 4 0 0 1 8 0v3M12 14v2',
  edit: 'M16 4l4 4M4 20l5-1L21 7l-4-4L5 15z',
  flag: 'M5 21V4l6-1 4 2 5-1v10l-5 1-4-2-6 1',
  trash: 'M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7',
  rotate: 'M4 11a8 8 0 1 1 2 7M4 4v7h7',
  loc: 'M6 18L18 6M7 6h11v11',
  note: 'M4 4h16v11l-5 5H4zM14 20v-6h6M8 9h8M8 13h3',
  fit: 'M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5',
  star: 'M12 3l3 6 6 1-4.5 4.5 1 6-5.5-3-5.5 3 1-6L3 10l6-1z',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6',
  menu: 'M4 6h16M4 12h16M4 18h16',
  book: 'M12 6c-3-2-6-2-10-1v14c4-1 7-1 10 1 3-2 6-2 10-1V5c-4-1-7-1-10 1v14',
  copy: 'M9 8h11v13H9zM5 16H3V3h11v2',
}
const icon = (k, w = 17) =>
  `<svg width="${w}" height="${w}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${k === 'more' ? 3.2 : 1.7}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${glyph[k]}"/></svg>`
const btn = (a, t, cls = '', off = false, title = '') =>
  `<button type="button" data-do="${a}" class="${cls}" ${off ? 'disabled' : ''} ${title ? 'aria-label="' + esc(title) + '" title="' + esc(title) + '"' : ''}>${t}</button>`
const ib = (a, k, title, off = false) => btn(a, icon(k), 'ib', off, title)
const brand = `<a class="brand" href="#cases" title="理卷 · Folio"><img width="31" src="/static/logo.svg" alt="">理卷</a>`
const local = `<span class="local">${icon('lock', 15)}仅本机处理</span>`
let c,
  d,
  page = 0,
  tab = 0,
  expanded = false,
  allNotes = false,
  focus = null,
  zoom = 100,
  rotation = 0,
  selection = null
let unpacked = new Set(),
  files = [],
  timer,
  submitting = false,
  collapsed = new Set(),
  pending = null
const ordered = () => c.groups.flatMap((g) => c.docs.filter((x) => x.category === g))
const done = (x) => x.checked && x.items.every((i) => i.status === 'confirmed')
const byId = (id) => c.docs.find((x) => x.id === id)
const item = (id) => d.items.find((x) => x.id === id)
const field = (i) => c.records.find((r) => r.id === i.rid)
const findMark = (id) => c.docs.flatMap((x) => x.marks).find((x) => x.id === id)
const currentPage = () => d.spans.filter((s) => s.page === page)
const actions = {}
function toast(t) {
  clearTimeout(timer)
  const el = $('#toast')
  ;(modal.open ? modal : document.body).append(el)
  el.textContent = t
  timer = setTimeout(() => {
    el.textContent = ''
  }, 4500)
}
let activeModal = null
let evEditBaseline = null // { gid, title, form, purpose, note }
let lastEvEditFocus = null // { id, start, end }
let lastHash = location.hash

function readEvEditValues() {
  if (!editingEvDoc || !$('#evTitle')) return null
  return {
    gid: editingEvDoc,
    title: $('#evTitle')?.value ?? '',
    form: $('#evForm')?.value ?? '',
    purpose: $('#evPurpose')?.value ?? '',
    note: $('#evNote')?.value ?? '',
  }
}
function captureEvEditBaseline() {
  const cur = readEvEditValues()
  evEditBaseline = cur ? { ...cur } : null
}
function clearEvEditTracking() {
  evEditBaseline = null
  lastEvEditFocus = null
}
function clearEvEditState() {
  editingEvDoc = ''
  clearEvEditTracking()
}
function isEvEditDirty() {
  if (!modal.open || !editingEvDoc || !evEditBaseline || evEditBaseline.gid !== editingEvDoc) return false
  const cur = readEvEditValues()
  if (!cur) return false
  return (
    cur.title !== evEditBaseline.title ||
    cur.form !== evEditBaseline.form ||
    cur.purpose !== evEditBaseline.purpose ||
    cur.note !== evEditBaseline.note
  )
}
function confirmDiscardEvEdit() {
  return confirm('当前证据组有未保存的修订，确定放弃修改并继续吗？')
}
function recordEvFocus(el) {
  if (!el || !['evTitle', 'evForm', 'evPurpose', 'evNote'].includes(el.id)) return
  lastEvEditFocus = {
    id: el.id,
    start: typeof el.selectionStart === 'number' ? el.selectionStart : null,
    end: typeof el.selectionEnd === 'number' ? el.selectionEnd : null,
  }
}
function restoreEvEditFocus(fallbackEl, scrollTop) {
  if (typeof scrollTop === 'number') modal.scrollTop = scrollTop
  const target =
    (lastEvEditFocus?.id && $('#' + lastEvEditFocus.id)) ||
    (fallbackEl &&
    modal.contains(fallbackEl) &&
    ['evTitle', 'evForm', 'evPurpose', 'evNote'].includes(fallbackEl.id)
      ? fallbackEl
      : null) ||
    $('#evPurpose') ||
    $('#evTitle')
  if (target) {
    try {
      target.focus({ preventScroll: true })
    } catch {
      target.focus()
    }
    if (
      lastEvEditFocus &&
      lastEvEditFocus.id === target.id &&
      lastEvEditFocus.start !== null &&
      typeof target.setSelectionRange === 'function'
    ) {
      try {
        target.setSelectionRange(lastEvEditFocus.start, lastEvEditFocus.end ?? lastEvEditFocus.start)
      } catch {}
    }
  }
  if (typeof scrollTop === 'number') modal.scrollTop = scrollTop
}

function close(resetEdit = true) {
  document.body.append($('#toast'))
  modal.classList.remove('audit', 'wide-modal', 'issues-modal')
  modal.close()
  modal.innerHTML = ''
  activeModal = null
  if (resetEdit) clearEvEditState()
}
function dialog(title, content, footer = '', kind = 'generic') {
  close(kind !== 'deliverables')
  activeModal = { kind }
  modal.innerHTML = `<div class="bar"><h2>${title}</h2>${ib('close', 'close', '关闭')}</div>${content}${footer ? `<footer>${footer}</footer>` : ''}`
  modal.showModal()
}
function busy(t) {
  close()
  modal.innerHTML = `<div class="line"><div class="spin"></div><h2>${t}</h2></div><p>正在本机处理，完成后会自动打开。</p>`
  modal.showModal()
}
modal.oncancel = (e) => {
  if ($('.spin')) {
    e.preventDefault()
    return
  }
  if (isEvEditDirty()) {
    e.preventDefault()
    const activeEl = document.activeElement
    const scrollTop = modal.scrollTop
    if (confirmDiscardEvEdit()) {
      clearEvEditState()
      close()
    } else {
      restoreEvEditFocus(activeEl, scrollTop)
    }
    return
  }
  close()
}
modal.addEventListener('focusin', (e) => recordEvFocus(e.target))
modal.addEventListener('input', (e) => recordEvFocus(e.target))
modal.addEventListener('keyup', (e) => recordEvFocus(e.target))
modal.addEventListener('mouseup', (e) => recordEvFocus(e.target))
async function api(path, data, version) {
  const options = data
    ? {
        method: 'POST',
        body: data,
        headers: { 'X-Case': 'local', 'X-Version': String(version ?? c?.version ?? 0) },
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
async function save(op, data = {}, after) {
  const id = d.id,
    old = page
  c = await api(c.id + '/reading', JSON.stringify({ op, doc: id, page, ...data }))
  d = byId(id)
  page = Math.min(old, d.pages - 1)
  close()
  if (after) after()
  else draw(true)
}
function formFields() {
  return `<label>案件名称 <small>选填</small><input id="caseName" maxlength="180" placeholder="留空时根据材料自动命名" value="${esc(c?.name)}"></label>
 <label>案情介绍 <small>选填</small><textarea rows="4" maxlength="5000" id="brief" placeholder="例如，我代理卖方，买方收货后只付了部分货款。请重点关注付款期限和签收记录。">${esc(c?.brief)}</textarea></label>`
}
const caseFields = () => ({ name: $('#caseName').value, brief: $('#brief').value })
function header() {
  const top = $('#top')
  top.classList.remove('case-top')
  top.innerHTML =
    brand +
    `<span class="divider"></span><span class="subtitle">律师办案助手</span><div class="space"></div>${local}`
}
let caseList = []
async function cases() {
  header()
  $('#top').insertAdjacentHTML('beforeend', btn('create', icon('plus') + '新建案件', 'solid'))
  caseList = await api('list')
  app.innerHTML = `<div class="library"><div class="bar"><h1>全部案件</h1>${btn('demo', icon('book') + '体验模拟案卷', 'text')}</div>
 <div class="panel">${
   caseList
     .map(
       (x) => `<div class="case-row"><a href="#${x.id}" class="case-link">${icon('folder', 22)}<strong>${esc(x.name)}</strong>${x.demo ? '<em>模拟</em>' : ''}<span class="space"></span><small>已核对 ${x.checked} / ${x.count}</small><small>${x.time}</small>${icon('right')}</a>${ib('delcase:' + x.id, 'trash', '删除案件 ' + x.name)}</div>`,
     )
     .join('') || '<p>暂时没有案卷，可以从模拟案卷开始。</p>'
 }</div></div>`
}
function dropzone() {
  return `<button type="button" id="drop" data-do="pick">${icon('upload', 24)}<strong>点击上传或拖入材料</strong><small>PDF、Word（.docx）、JPG、PNG · 单次最多 60 MB</small></button><div id="queue"></div>`
}
function create() {
  header()
  $('#top').insertAdjacentHTML('beforeend', btn('cases', icon('folder') + '全部案件', 'outline'))
  app.innerHTML = `<div class="create"><div class="bar"><h1>新建案件</h1>${btn('demo', icon('book') + '体验模拟案卷', 'text')}</div>
 <section class="panel">${formFields()}<div class="label bar">案件材料 <small id="count"></small></div>${dropzone()}
 ${btn('submit', '开始整理案件' + icon('arrow'), 'solid wide', !files.length)}</section></div>`
  queue()
}
function queue() {
  $('#queue').innerHTML = files
    .map(
      (f, i) =>
        `<div class="line">${icon('doc')}<span class="truncate">${esc(f.name)}</span><div class="space"></div><small>${Math.max(1, Math.round(f.size / 1024))} KB</small>${ib('removefile:' + i, 'close', '移除')}</div>`,
    )
    .join('')
  if ($('#count')) $('#count').textContent = files.length ? files.length + ' 份文件' : ''
  $('[data-do=submit]').disabled = !files.length
}
async function addFiles(list) {
  const errors = []
  for (const f of list) {
    if (!/\.(jpe?g|png|pdf|docx)$/i.test(f.name)) {
      errors.push(f.name + ' 格式暂不支持')
      continue
    }
    if (files.reduce((a, b) => a + b.size, f.size) > 60 * 1024 * 1024) {
      errors.push('单次上传不能超过 60 MB')
      break
    }
    f.sha = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', await f.arrayBuffer())), (b) =>
      b.toString(16).padStart(2, '0'),
    ).join('')
    if (files.some((x) => x.sha === f.sha) || c?.sources.some((x) => x.sha === f.sha)) {
      if (!confirm(f.name + ' 与已添加的文件内容相同，仍保留副本吗？')) continue
      f.keep = true
    }
    files.push(f)
  }
  queue()
  if (errors.length) toast(errors.join(' · '))
}
const trackedJobs = new Map()
let jobPollTimer = null
const DISMISSED_JOBS_KEY = 'folio_dismissed_jobs'

function dismissedJobs() {
  try {
    return new Set(JSON.parse(sessionStorage.getItem(DISMISSED_JOBS_KEY) || '[]'))
  } catch {
    return new Set()
  }
}

function markJobDismissed(jid) {
  try {
    const s = dismissedJobs()
    s.add(jid)
    sessionStorage.setItem(DISMISSED_JOBS_KEY, JSON.stringify([...s].slice(-50)))
  } catch {}
}

async function restoreJobs() {
  try {
    const list = await api('jobs')
    if (!Array.isArray(list)) return
    const hidden = dismissedJobs()
    let hasActive = false
    for (const j of list) {
      if (j.status === 'queued' || j.status === 'running') {
        trackedJobs.set(j.id, { ...j, _opts: trackedJobs.get(j.id)?._opts || {} })
        hasActive = true
      } else if (!hidden.has(j.id)) {
        trackedJobs.set(j.id, { ...j, _opts: trackedJobs.get(j.id)?._opts || {} })
      }
    }
    renderJobDock()
    if (hasActive && !jobPollTimer) jobPollTimer = setInterval(pollJobs, 1200)
  } catch {}
}

function ensureJobDock() {
  let el = $('#job-dock')
  if (!el) {
    el = document.createElement('div')
    el.id = 'job-dock'
    document.body.append(el)
  }
  return el
}

function renderJobDock() {
  const list = [...trackedJobs.values()]
  const dock = ensureJobDock()
  if (!list.length) {
    dock.innerHTML = ''
    return
  }
  dock.innerHTML = list
    .map((j) => {
      const cls = j.status === 'done' ? 'ok' : j.status === 'error' ? 'err' : 'run'
      const openBtn =
        j.status === 'done' && j.result?.cid
          ? btn(
              'openjob:' + j.id,
              j.result.route === 'diff' ? '查看改前对比' : '打开案卷',
              'solid tiny',
            )
          : ''
      const dismissBtn =
        j.status === 'done' || j.status === 'error' ? btn('dismissjob:' + j.id, '关闭', 'text tiny') : ''
      const pct = j.status === 'done' ? 100 : j.progress || 0
      return `<div class="job-card ${cls}"><div class="job-top"><strong>${esc(j.title)}</strong><small>${j.elapsed_sec || 0}s</small></div><div class="job-stage">${esc(
        j.status === 'error' ? j.error : j.stage,
      )}</div><div class="job-bar"><span style="width:${pct}%"></span></div>${
        openBtn || dismissBtn ? `<div class="job-ops">${openBtn}${dismissBtn}</div>` : ''
      }</div>`
    })
    .join('')
}

function trackJob(job, opts = {}) {
  trackedJobs.set(job.id, { ...job, _opts: opts })
  renderJobDock()
  if (!jobPollTimer) jobPollTimer = setInterval(pollJobs, 1200)
}

async function pollJobs() {
  const active = [...trackedJobs.values()].filter((j) => j.status === 'queued' || j.status === 'running')
  if (!active.length) {
    clearInterval(jobPollTimer)
    jobPollTimer = null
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
        if (prev._opts?.autoOpenIfIdle && res.cid) {
          const onCreate = !/^[\da-f]{32}$/.test(location.hash.slice(1).split('/')[0])
          if (onCreate || (c && c.id === res.cid)) {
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
        }
      } else if (fresh.status === 'error') {
        toast('后台任务失败：' + fresh.error)
      }
    } catch {
      // 网络瞬断时下轮继续轮询
    }
  }
  renderJobDock()
}

async function start(mode) {
  const data = new FormData()
  data.append('mode', mode)
  data.append('smart', 1)
  const old = c?.docs.length || 0
  if (c) data.append('id', c.id)
  else if (mode === 'upload') for (const [k, v] of Object.entries(caseFields())) data.append(k, v)
  else data.append('brief', '代理卖方追索货款，关注付款约定、交付和转账。')
  if (mode === 'upload')
    for (const f of files) {
      data.append('files', f)
      if (f.keep) data.append('keep', f.sha)
    }
  const submit = $('[data-do=submit]')
  if (submit) submit.disabled = true
  // 用户上传真实材料走后台异步任务，不阻塞当前阅卷与保存；模拟演示秒级完成保持直出
  if (mode === 'upload') {
    data.append('async', '1')
    try {
      const job = await api('import?async=1', data)
      files = []
      close()
      trackJob(job, { autoOpenIfIdle: true })
      toast('已提交后台识别与整理，期间可继续阅卷或浏览其他案卷')
    } finally {
      if (submit) submit.disabled = false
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
    c = await api('import', data)
    files = []
    close()
    if (location.hash !== '#' + c.id) {
      history.pushState(null, '', '#' + c.id)
      lastHash = location.hash
    }
    select(c.docs[old])
    draw()
    if (c.errors.length) dialog('部分文件未导入', c.errors.map((e) => `<p>${esc(e)}</p>`).join(''))
  } finally {
    loading.remove()
    if (submit) submit.disabled = false
  }
}
function pageRotation(doc, n) {
  return doc.turns?.[doc.refs[n].join('/')] ?? doc.rotation ?? 0
}
function select(doc, n = 0) {
  unpacked.clear()
  d = doc
  page = n
  tab = 0
  focus = null
  selection = null
  expanded = false
  zoom = 100
  rotation = pageRotation(doc, n)
  allNotes = false
  collapsed.delete(doc.category)
}
async function route() {
  close()
  files = []
  c = null
  d = null
  collapsed.clear()
  const [id, startAt] = location.hash.slice(1).split('/')
  if (issueCaseId !== id) {
    issueCaseId = id
    issueTab = 'table'
    issueFilter = covLayerFilter = 'all'
    issueData = null
    issueRefStore = []
    issuePreview = emptyIssuePreview()
  }
  if (id === 'cases') return cases()
  if (!/^[\da-f]{32}$/.test(id)) return create()
  header()
  app.innerHTML = '<div class="create line"><i class="spin"></i>正在打开案卷…</div>'
  c = await api(id)
  select(byId(startAt) || ordered().find((x) => !done(x)) || ordered()[0])
  draw()
  if (startAt === 'checks') actions.audit()
  if (startAt === 'diff' && c.reorg_diff) actions.diff()
  if (startAt === 'facts') actions.facts()
  if (startAt === 'deliverables') actions.deliverables()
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
    files.splice(i, 1)
    queue()
  },
  append: () => {
    if (c.demo) {
      dialog(
        '补充模拟材料',
        '<p>将模拟退货单加入当前案卷，原有材料和笔记将保留。</p>',
        btn('extra', '补入退货单', 'solid'),
      )
      return
    }
    files = []
    dialog('补充材料', dropzone(), btn('submit', '整理材料', 'solid', true))
  },
  brief: () =>
    dialog(
      '案情介绍与案名',
      formFields() + '<small>案情仅用于辅助筛选重点事实。保存后重新排序，保留人工核对记录与已有笔记。</small>',
      btn('setbrief', '保存并更新重点', 'solid'),
      'brief',
    ),
  delcase: async (id) => {
    const info = c && c.id === id ? { id: c.id, name: c.display_name, count: c.docs.length, version: c.version } : caseList.find((x) => x.id === id)
    if (!info) return
    if (
      !confirm(
        `确定删除案件「${info.name}」（共 ${info.count} 份材料）？\n该案件的原件副本、识别记录和笔记将一并彻底删除，无法恢复。`,
      )
    )
      return
    await api(info.id + '/delete', '{}', info.version)
    close()
    toast('案件已删除')
    if (c && c.id === info.id) location.hash = 'cases'
    else await cases()
  },
  setbrief: async () => {
    const values = caseFields()
    busy('正在更新重点')
    try {
      await save('brief', values)
      toast('已更新重点事实')
    } catch (e) {
      close()
      throw e
    }
  },
})
$('#upload').onchange = (e) => {
  const list = [...e.target.files]
  e.target.value = ''
  addFiles(list).catch((e) => toast(e.message))
}
document.ondragover = (e) => {
  e.preventDefault()
  $('#drop')?.classList.add('over')
}
document.ondragleave = (e) => {
  if (!e.relatedTarget || e.target.id === 'drop') $('#drop')?.classList.remove('over')
}
document.ondrop = (e) => {
  e.preventDefault()
  if (!$('#drop')) return toast('请先打开新建案件或补充材料')
  $('#drop').classList.remove('over')
  addFiles([...e.dataTransfer.files]).catch((e) => toast(e.message))
}

const side = () => {
  const count = c.docs.filter(done).length
  return `<aside><div class="bar strip"><h2>材料目录</h2>${c.demo && c.docs.some((x) => x.kind === '退货单') ? '' : ib('append', 'plus', c.demo ? '补入模拟退货单' : '补充材料')}</div>
 <div class="directory">${c.groups
   .map((g, i) => {
     const docs = c.docs.filter((x) => x.category === g)
     if (!docs.length) return ''
     return `<div class="group">${btn('group:' + i, icon(collapsed.has(g) ? 'right' : 'down', 14) + esc(g) + `<small>${docs.length}</small>`, 'groupTitle')}
  ${
    collapsed.has(g)
      ? ''
      : docs
          .map(
            (x) => `<div class="file ${x === d ? 'active' : ''}">
   ${btn(
     'doc:' + x.id,
     icon('doc', 18) +
       `<span class="truncate">${esc(x.title)}</span>` +
       (done(x) ? icon('check', 15) : x.doubtful ? icon('flag', 15) : `<small>${x.pages}页</small>`),
     'doc',
     false,
     x.title,
   )}
   ${ib('manage:' + x.id, 'more', '整理 ' + x.title)}</div>`,
          )
          .join('')
  }</div>`
   })
   .join('')}</div>
 <div class="progress">${btn('sources', icon('folder') + '原始文件' + icon('right', 14), 'text')}
 <div class="bar"><span>已核对</span><b>${count} / ${c.docs.length} 份</b></div><progress value="${count}" max="${c.docs.length}"></progress></div></aside>`
}
let showFactPins = 'auto' // 'auto'（默认：<=8条全显，>8条显重点） | 'all' | 'off'
function itemBoxes(x) {
  return (x?.regions?.length ? x.regions : x?.boxes?.length ? x.boxes : [x?.box]).filter(Boolean)
}
function displayFacts() {
  if (!d) return []
  const key = paragraphs((d.items || []).filter((i) => i.key))
  const rest = (d.items || []).filter((i) => !i.key)
  return [
    ...key.map((it, i) => ({ it, idx: i + 1, isKey: true })),
    ...rest.map((it, i) => ({ it, idx: key.length + i + 1, isKey: false })),
  ]
}
function pageFactItems() {
  return displayFacts().filter(({ it }) => it.page === page && itemBoxes(it).length)
}
function pageFactBoxes() {
  if (showFactPins === 'off' || !d) return []
  const onPage = pageFactItems()
  const list =
    showFactPins === 'all' || onPage.length <= 8
      ? onPage
      : onPage.filter(({ it, isKey }) => isKey || (focus && focus.id === it.id))
  return list
    .map(({ it, idx, isKey }) => {
      const regs = itemBoxes(it)
      const x0 = Math.min(...regs.map((b) => b[0]))
      const y0 = Math.min(...regs.map((b) => b[1]))
      const x1 = Math.max(...regs.map((b) => b[0] + b[2]))
      const y1 = Math.max(...regs.map((b) => b[1] + b[3]))
      return { it, idx, isKey, box: [x0, y0, Math.max(0.01, x1 - x0), Math.max(0.01, y1 - y0)] }
    })
    .sort((a, b) => b.box[2] * b.box[3] - a.box[2] * a.box[3])
}
function pinLabel() {
  const onPage = pageFactItems()
  if (!onPage.length) return ''
  const shown = pageFactBoxes().length
  const txt =
    showFactPins === 'off'
      ? '事实标注: 关'
      : shown < onPage.length
        ? `事实标注: 重点(${shown}/${onPage.length})`
        : `事实标注: 全部(${shown})`
  return btn('togglepins', txt, showFactPins === 'off' ? 'plain tiny' : 'outline tiny', false, '点击切换：重点标注 / 全部标注 / 隐藏')
}
const NATURE_LABELS = {
  occ: '客观记载',
  agr: '约定',
  est: '试算推定',
  stmt_only: '单方陈述',
}
function toolbar() {
  const pin = pinLabel()
  return `<div class="strip bar"><strong class="truncate" title="${esc(d.title)}">${esc(d.title)}</strong>
 <div class="line pager">${ib('prev', 'left', '上一页', page === 0)}<span>${page + 1} / ${d.pages}</span>${ib('next', 'right', '下一页', page === d.pages - 1)}</div>
 <div class="line scale">${pin}${pin ? '<span class="divider"></span>' : ''}${ib('minus', 'minus', '缩小', zoom <= 50)}${btn('fit', zoom + '%', 'percent', false, '适应宽度')}${ib('plus', 'plus', '放大', zoom >= 300)}<span class="divider"></span>${ib('rotate', 'rotate', '旋转')}</div></div>`
}
function reviewToolsParts() {
  const classic = c.docs.some((x) => x.kind !== '其他') || c.demo
  const dvProg = c.decision_view?.progress
  const hasCaseFacts = Boolean(c.case_facts?.facts?.length)
  const pendingAudit = hasCaseFacts
    ? Math.max(0, (dvProg?.total || 0) - (dvProg?.decided || 0)) + (dvProg?.stale || 0)
    : (c.checks || []).length
  const dupPending = c.ledger?.summary?.duplicate_candidates_pending || 0
  const delivCount = c.deliverables?.evidence?.included_count || 0
  const expSt = c.deliverables?.export_status || {}
  const anyStale = Boolean(
    expSt.any_stale || expSt.draft?.is_stale || expSt.client_checklist?.is_stale || c.facts_export_status?.is_stale,
  )
  const staleDot = anyStale ? '<em class="stale-dot" title="已有事实、裁决或目录改动，部分旧导出已过期">旧稿过期</em>' : ''

  // 顶栏严格收敛为 3 个按办案顺序递进的主入口：① 事实与核查 → ② 争点与对账 → ③ 交付与出稿
  const primary =
    btn('facts', '事实与核查' + (pendingAudit ? ' <em>' + pendingAudit + '</em>' : ''), 'outline') +
    btn('issues', '争点与对账' + (dupPending ? ' <em>' + dupPending + '</em>' : ''), 'outline') +
    btn(
      'deliverables',
      '交付与出稿' + (!anyStale && delivCount ? ' <em>' + delivCount + '</em>' : '') + staleDot,
      'outline primary-entry',
    )

  // 低频运维、版本对比与高危删案统一收进最右侧「···」案件管理菜单
  const menu =
    btn('brief', icon('note', 15) + '案情介绍与案名', 'plain') +
    (!c.demo ? btn('reorg', icon('rotate', 15) + '重新整理案卷', 'plain') : '') +
    (c.reorg_diff ? btn('diff', icon('search', 15) + '查看改前对比', 'plain') : '') +
    (c.reprocessed_from
      ? `<a class="plain" href="#${c.reprocessed_from.id}">${icon('left', 15)}返回原案 · v${c.reprocessed_from.version}</a>`
      : '') +
    btn('brain', icon('edit', 15) + '全案精读配置（高级）', 'plain') +
    (classic ? `<a class="plain" href="/classic#${c.id}">${icon('right', 15)}旧版演示</a>` : '') +
    '<hr class="menu-sep">' +
    btn('delcase:' + c.id, icon('trash', 15) + '删除本案', 'plain danger')

  return { primary, menu }
}
function renderTopBar() {
  if (!c) return
  const top = $('#top')
  top.classList.add('case-top')
  const { primary, menu } = reviewToolsParts()
  top.innerHTML = `<div class="top-ident">${brand}<span class="divider top-crumb-part"></span>${btn(
    'cases',
    '全部案件',
    'crumb top-crumb-part',
  )}<span class="sep top-crumb-part">/</span><strong class="caseTitle truncate" title="${esc(
    c.display_name,
  )}">${esc(c.display_name)}</strong>${c.demo ? '<em class="demo-tag">模拟</em>' : ''}</div><div class="space top-spacer"></div>${local}<div class="top-primary">${primary}</div><details class="top-more"><summary class="outline" aria-label="案件管理" title="案件管理（案情、重整、改前对比、删案）">${icon(
    'more',
    16,
  )}<span class="more-lbl">管理</span></summary><div class="top-more-menu">${btn(
    'cases',
    icon('folder', 15) + '全部案件',
    'plain top-more-cases',
  )}${menu}</div></details>`
}
let factLinks = []
let decisionTargets = []
let factsTab = 'threads'
let tlGroupBy = 'time'
let delivTab = 'evidence'
let editingEvDoc = ''

function renderExportBannerFor(st, label) {
  if (!st || !st.has_exports) {
    return `<div class="exp-banner"><strong>${esc(label)}：</strong>当前版本 <b>v${c.version}</b>${
      st?.current_fp ? `（指纹 <code>${esc(st.current_fp.slice(0, 8))}</code>）` : ''
    }，尚未导出过 Word 稿件。</div>`
  }
  const latest = st.latest
  if (st.is_stale) {
    return `<div class="exp-banner stale"><strong>${esc(label)} · 旧稿已过期：</strong>上次导出 <b>v${latest.version}</b>（${esc(
      latest.exported_at,
    )} · 指纹 <code>${esc((latest.facts_fp || '').slice(0, 8))}</code>）后已有改动，请重新导出。</div>`
  }
  return `<div class="exp-banner fresh"><strong>${esc(label)} · 最新导出有效：</strong>v${latest.version}（${esc(
    latest.exported_at,
  )} · 指纹 <code>${esc((latest.facts_fp || '').slice(0, 8))}</code>）与当前卷宗一致。</div>`
}

function renderDeliverablesModal() {
  factLinks = []
  const reg = (t) => {
    const idx = factLinks.length
    factLinks.push(t)
    return idx
  }
  const dlv = c.deliverables || {}
  const ev = dlv.evidence || { rows: [], forms: [] }
  const ib = dlv.internal || { summary: {}, conflicts: [], stmt_only_facts: [], doc_issues: [], client_questions: [], excluded_docs: [] }
  const est = dlv.export_status || {}
  const sum = ib.summary || {}

  const tabs = [
    ['evidence', `① 对外《证据目录》（${ev.included_count || 0} 组）`],
    ['internal', `② 委托人清单与内部底稿（${sum.questions_total || 0}）`],
    ['history', '③ 全部文书与导出版本'],
  ]
  const tabBar = `<div class="f-tabs">${tabs
    .map(([k, lbl]) => btn('delivtab:' + k, lbl, delivTab === k ? 'solid tiny' : 'outline tiny'))
    .join('')}</div>`

  let bodyHtml = ''
  if (delivTab === 'evidence') {
    const banner = renderExportBannerFor(est.evidence, '对外《证据目录》')
    const statLine = `<div class="bar deliv-meta"><span>原始 <b>${ev.total_raw_docs || 0}</b> 份材料 → 已归为 <b>${
      ev.included_count || 0
    }</b> 组证据（纳入 ${ev.included_docs_count || 0} 件 / ${ev.included_pages || 0} 页${
      ev.excluded_count ? ` · 未入目录 ${ev.excluded_count} 件` : ''
    } · 待核 ${ev.pending_docs || 0} 组）</span>${
      ev.is_custom_groups ? btn('resetgroups', '恢复智能分组', 'text tiny') : ''
    }</div><small class="deliv-hint">按中国诉讼庭审惯例以「证据组」编排；拟对外稿与内部冲突/策略严格物理隔离，未入目录与重复副本不会带入对外目录。</small>`
    const allGroups = ev.rows || []
    const rowsHtml = allGroups
      .map((r, rIdx) => {
        const isEditing = editingEvDoc === r.gid
        const factPills = (r.linked_facts || [])
          .slice(0, 6)
          .map((lf) =>
            btn(
              'seefact:' + reg({ doc: lf.doc || r.doc_id, item: lf.item, page: lf.page, regions: lf.regions, sids: lf.sids }),
              esc(`${lf.id} · ${lf.title.slice(0, 14)}`) + icon('loc', 11),
              'anchor',
            ),
          )
          .join('')
        const docChips = (r.doc_details || [])
          .slice(0, 10)
          .map((dd) =>
            btn(
              'jumpdoc:' + dd.doc_id,
              esc(`${dd.doc_id} · ${dd.title.slice(0, 14)}`) + (dd.pages > 1 ? `(${dd.pages}页)` : ''),
              'anchor doc-chip',
            ),
          )
          .join('') +
          ((r.doc_details || []).length > 10
            ? `<span class="f-tag">…等共 ${r.doc_details.length} 件</span>`
            : '')
        const statusBadge = r.excluded
          ? '<span class="f-tag">整组未入目录</span>'
          : r.needs_review
            ? `<span class="f-tag warn" title="${esc((r.review_reasons || []).join('；'))}">待核：${esc((r.review_reasons || [])[0] || '待核对')}</span>`
            : '<span class="f-tag ok">已核对</span>'
        const otherGroups = allGroups.filter((og) => og.gid !== r.gid)
        const moveDocRows = (r.doc_details || [])
          .map(
            (dd) =>
              `<div class="ev-member"><span>${esc(dd.doc_id)} · ${esc(dd.title)}（${dd.pages}页）</span><div class="line">${
                r.doc_count > 1 ? btn('movedoc:' + dd.doc_id + ':__new__', '拆出单成一组', 'outline tiny') : ''
              }${btn('movedoc:' + dd.doc_id + ':__exclude__', '移出目录', 'text tiny')}</div></div>`,
          )
          .join('')
        const mergeCtrl = otherGroups.length
          ? `<div class="line" style="margin-top:8px"><small>整组合并到：</small><select id="mergeDst" style="width:auto;margin:0;padding:4px 8px">${otherGroups
              .map((og) => `<option value="${esc(og.gid)}">${esc(og.code)} · ${esc(og.title.slice(0, 18))}</option>`)
              .join('')}</select>${btn('mergegrp:' + r.gid, '确认合并', 'outline tiny')}</div>`
          : ''
        const editorHtml = isEditing
          ? `<div class="ev-edit"><label>证据组名称<input id="evTitle" value="${esc(r.title)}"></label><label>证据形态<select id="evForm">${(ev.forms || [])
              .map((f) => `<option ${f === r.form ? 'selected' : ''}>${esc(f)}</option>`)
              .join('')}</select></label><label>拟证明事项（保持客观克制表述）<textarea id="evPurpose" rows="3">${esc(
              r.purpose,
            )}</textarea></label><label>对外备注（选填，勿写内部策略）<input id="evNote" value="${esc(
              r.note || '',
            )}" placeholder="如：原件待庭审出示"></label><div class="line">${btn(
              'saveev:' + r.gid,
              '保存修订',
              'solid tiny',
            )}${btn('cancelev', '取消', 'outline tiny')}</div><div class="ev-members"><small>组内材料调配（共 ${
              r.doc_count
            } 件）：</small>${moveDocRows}${mergeCtrl}</div></div>`
          : `<div class="ev-body"><div><small>页数与形态：</small>共 <b>${r.pages}</b> 页（含 ${r.doc_count} 件） ｜ <b>${esc(
              r.form,
            )}</b></div><div class="ev-purpose"><small>证明目的：</small>${esc(r.purpose)}${
              r.purpose_edited ? ' <em class="manual">律师修订</em>' : ''
            }</div>${r.note ? `<div class="ev-note"><small>对外备注：</small>${esc(r.note)}</div>` : ''}<div class="tl-pills" style="margin-top:5px">${docChips}</div>${
              factPills ? `<div class="tl-pills" style="margin-top:4px"><small>关联事实：</small>${factPills}</div>` : ''
            }</div>`
        return `<section class="finding ev-card ${r.excluded ? 'is-excluded' : ''}"><div class="f-top"><h3><span class="ev-code">${esc(
          r.code,
        )}</span> ${esc(r.title)}</h3><div class="f-badges"><span class="f-tag">${esc(r.category)}</span>${statusBadge}</div></div>${editorHtml}<div class="ev-ops">${btn(
          'editev:' + r.gid,
          isEditing ? '收起编辑' : '编辑 / 调组',
          'outline tiny',
        )}${btn('movegrp:' + r.gid + ':up', '上移', 'text tiny', rIdx === 0)}${btn(
          'movegrp:' + r.gid + ':down',
          '下移',
          'text tiny',
          rIdx === allGroups.length - 1,
        )}${btn(
          'toggleev:' + r.gid + ':' + (r.excluded ? '0' : '1'),
          r.excluded ? '恢复整组入目录' : '整组移出目录',
          'text tiny',
        )}</div></section>`
      })
      .join('')
    const pool = ev.excluded_pool || []
    const poolHtml = pool.length
      ? `<div class="f-thread"><h4>未纳入对外目录的材料（${pool.length} 件 · 含系统检出的疑似重复照片）</h4>${pool
          .map(
            (ex) =>
              `<div class="ev-pool-row"><div><strong>${esc(ex.doc_id)} · ${esc(ex.title)}</strong>（${ex.pages} 页）<br><small>${esc(
                ex.reason,
              )}</small></div><div class="line">${btn('jumpdoc:' + ex.doc_id, '查看原图', 'text tiny')}${btn(
                'movedoc:' + ex.doc_id + ':__new__',
                '恢复入目录',
                'outline tiny',
              )}</div></div>`,
          )
          .join('')}</div>`
      : ''
    bodyHtml = banner + statLine + (rowsHtml || '<p>当前案卷暂无证据组。</p>') + poolHtml
  } else if (delivTab === 'internal') {
    const banner =
      `<div class="exp-banner stale"><strong>【内部工作底稿 · 严禁直接对外提交】</strong>本页汇集跨材料分歧、单方陈述警示、原件待辨项与委托人补证清单，与对外《证据目录》物理分离。</div>` +
      renderExportBannerFor(est.internal, '内部《核验底稿》')
    const qList = (ib.client_questions || [])
      .map((q, qi) => {
        const pills = (q.targets || [])
          .slice(0, 3)
          .map((tg) => btn('seefact:' + reg(tg), esc(`${tg.doc} · 第${(tg.page || 0) + 1}页`) + icon('loc', 11), 'anchor'))
          .join('')
        return `<div class="gap-row ${q.done ? 'done' : ''}"><div class="f-top"><div class="line">${btn(
          'togglegap:' + encodeURIComponent(q.key) + ':' + (q.done ? '0' : '1'),
          q.done ? '✓ 已核实' : '○ 待核实',
          q.done ? 'outline tiny' : 'solid tiny',
        )}<span class="f-tag ${q.priority === 'high' ? 'danger' : 'warn'}">${esc(q.category)}</span><strong>${qi + 1}. ${esc(
          q.question,
        )}</strong></div>${q.custom ? btn('delgap:' + encodeURIComponent(q.key), '删除', 'text tiny') : ''}</div><small>${esc(
          q.why,
        )}</small>${pills ? `<div class="tl-pills" style="margin-top:4px">${pills}</div>` : ''}</div>`
      })
      .join('')
    const addGapBox = `<div class="gap-add"><input id="newGapInput" placeholder="补充一条要发给委托人核实的问题（如：请补发2025年3月完整银行流水）">${btn(
      'addgap',
      '加入补证清单',
      'outline tiny',
    )}</div>`
    const cfHtml = (ib.conflicts || [])
      .map((x) => {
        const pills = (x.targets || [])
          .slice(0, 4)
          .map((tg) => btn('seefact:' + reg(tg), esc(`${tg.doc} · 第${(tg.page || 0) + 1}页`) + icon('loc', 11), 'anchor'))
          .join('')
        const badge =
          x.state === 'active'
            ? `<span class="f-tag ok">已裁决：${esc(x.chosen_label || '已确认')}</span>`
            : x.stale
              ? '<span class="f-tag danger">原裁决过期需复核</span>'
              : '<span class="f-tag warn">待律师裁决</span>'
        return `<div class="finding"><div class="f-top"><strong>${esc(x.topic)}</strong>${badge}</div><p>${esc(
          x.text,
        )}</p><div class="tl-pills">${pills}</div></div>`
      })
      .join('')
    const stmtHtml = (ib.stmt_only_facts || [])
      .map((sf) => {
        const pills = (sf.targets || [])
          .map((tg) => btn('seefact:' + reg(tg), esc(`${tg.doc} · 第${(tg.page || 0) + 1}页`) + icon('loc', 11), 'anchor'))
          .join('')
        return `<div class="finding"><div class="f-top"><strong>${esc(sf.id)} · ${esc(sf.title)}</strong><span class="f-tag warn">仅有单方陈述</span></div><div class="tl-pills">${pills}</div></div>`
      })
      .join('')
    bodyHtml =
      banner +
      `<div class="f-thread"><div class="bar"><h4>一、给委托人的补证核实清单（已完成 ${sum.questions_done || 0}/${
        sum.questions_total || 0
      }）</h4>${btn('copygaps', '一键复制发给委托人', 'outline tiny')}</div>${qList || '<p>暂无待补证核实问题。</p>'}${addGapBox}</div>` +
      `<div class="f-thread"><h4>二、跨材料冲突与核查异常（待决 ${sum.conflicts_pending || 0}/${sum.conflicts_total || 0}）</h4>${
        cfHtml || '<p>当前无跨材料冲突。</p>'
      }</div>` +
      (stmtHtml ? `<div class="f-thread"><h4>三、仅有单方陈述的事实（需补强客观佐证）</h4>${stmtHtml}</div>` : '')
  } else {
    const blocks = [
      ['对外《证据目录》', est.evidence, 'dldeliv:evidence', '导出证据目录 (.docx)'],
      ['拟发委托人《补证核实清单》', est.client_checklist, 'dldeliv:client_checklist', '导出委托人清单 (.docx)'],
      ['买卖合同《起诉状初稿》', est.draft, 'dldraft', '导出起诉状初稿 (.docx)'],
      ['内部《核验底稿与补证清单》', est.internal, 'dldeliv:internal', '导出内部底稿 (.docx)'],
      ['《全案事实交付稿》', est.facts, 'dlfacts:docx', '导出全案事实 (.docx)'],
    ]
    bodyHtml = blocks
      .map(([title, st, act, btnLbl]) => {
        const rows = ((st && st.history) || [])
          .map(
            (r) =>
              `<li><span>v${r.version} · .${esc(r.fmt)} · ${esc(r.exported_at)} · <code>${esc((r.facts_fp || '').slice(0, 8))}</code> · ${esc(
                r.filename || '',
              )}</span><span class="f-tag ${r.stale ? 'danger' : 'ok'}">${r.stale ? '已过期' : '当前有效'}</span></li>`,
          )
          .join('')
        const canExport = act !== 'dlfacts:docx' || Boolean(c.case_facts?.facts?.length)
        const extraBtns =
          act === 'dlfacts:docx' && canExport
            ? btn('dlfacts:html', '离线看板 (.html)', 'outline tiny') + btn('dlfacts:md', 'Markdown (.md)', 'outline tiny')
            : ''
        return `<div class="f-thread"><div class="bar"><h4>${esc(title)}</h4><div class="line">${
          canExport ? btn(act, btnLbl, 'outline tiny') + extraBtns : '<small>需先完成全案事实精读</small>'
        }</div></div>${renderExportBannerFor(st, title)}${
          rows ? `<ul class="exp-hist-list">${rows}</ul>` : '<small>暂无历史导出记录。</small>'
        }</div>`
      })
      .join('')
  }
  return tabBar + bodyHtml
}
function renderTimelineView(deliv) {
  const tl = deliv.timeline || { occurred: [], agreed: [], undated: [] }
  const reg = (r) => {
    const idx = factLinks.length
    factLinks.push({ doc: r.d, item: r.item, page: r.page, regions: r.regions, sids: r.sids })
    return idx
  }
  const renderRows = (title, items) => {
    if (!items.length) return ''
    return (
      `<div class="f-thread"><h4>${esc(title)}</h4>` +
      items
        .map((fr) => {
          const pills = (fr.recs || [])
            .map((r) => btn('seefact:' + reg(r), esc(`${r.d} · 第${(r.page || 0) + 1}页`) + icon('loc', 12), 'anchor'))
            .join('')
          return `<div class="tl-row"><div class="tl-when">${esc(fr.date_display)}</div><div class="tl-main"><div class="f-top"><strong>${esc(fr.id)} · ${esc(fr.title)}</strong><div class="f-badges"><span class="f-tag ${fr.state === 'agr' ? 'agr' : fr.state === 'est' ? 'est' : ''}">${esc(fr.state_label)}</span><span class="f-tag">${esc(fr.type_label)}</span>${fr.stmt_only ? '<span class="f-tag warn">仅有单方陈述</span>' : ''}${fr.has_conflict ? '<span class="f-tag danger">含待核分歧</span>' : ''}</div></div><div class="tl-pills">${pills}</div></div></div>`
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
    .map(([k, lbl]) => btn('tlgroup:' + k, lbl, tlGroupBy === k ? 'solid tiny' : 'outline tiny'))
    .join('')}</div>`
  if (tlGroupBy === 'time') {
    return (
      switcher +
      renderRows('已发生事实主轴', tl.occurred) +
      renderRows('合同/文件约定条款（不作已发生事实）', tl.agreed) +
      renderRows('未载明具体日期的事实', tl.undated)
    )
  }
  const all = deliv.chronicle || []
  const buckets = {}
  for (const fr of all) {
    const keys =
      tlGroupBy === 'type'
        ? [fr.type_label || fr.t]
        : [...new Set((fr.recs || []).map((r) => `${r.d} · ${r.doc_title || r.d}`))]
    for (const k of keys) (buckets[k] ||= []).push(fr)
  }
  return switcher + Object.entries(buckets).map(([k, list]) => renderRows(k, list)).join('')
}
function renderMatrixView(deliv) {
  const mx = deliv.matrix || { cols: [], rows: [] }
  if (!mx.rows.length) return '<p class="diff-summary">暂无可对照的事实矩阵。</p>'
  const reg = (it) => {
    const idx = factLinks.length
    factLinks.push({ doc: it.d, item: it.item, page: it.page, regions: it.regions, sids: it.sids })
    return idx
  }
  const head = mx.cols.map((col) => `<th title="${esc(col.title)}">${esc(col.id)}<br><small>${esc(col.title.slice(0, 8))}</small></th>`).join('')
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
function renderExportStatusBox() {
  const st = c.facts_export_status
  if (!st || !st.has_exports) {
    return `<div class="exp-banner">当前案卷版本 <b>v${c.version}</b>${st?.current_fp ? `（内容指纹 <code>${esc(st.current_fp.slice(0, 8))}</code>）` : ''}，尚未导出过交付稿。</div>`
  }
  const latest = st.latest
  const head = st.is_stale
    ? `<div class="exp-banner stale"><strong>旧导出已过期：</strong>上次导出 <b>v${latest.version}</b>（.${esc(latest.fmt)} · ${esc(latest.exported_at)}）后，事实、OCR 或律师裁决已变更，请重新导出最新稿件。</div>`
    : `<div class="exp-banner fresh"><strong>最新导出有效：</strong>v${latest.version}（.${esc(latest.fmt)} · ${esc(latest.exported_at)} · 指纹 <code>${esc((latest.facts_fp || '').slice(0, 8))}</code>）与当前事实一致。</div>`
  const rows = (st.history || [])
    .slice(0, 5)
    .map(
      (r) =>
        `<li><span>v${r.version} · .${esc(r.fmt)} · ${esc(r.exported_at)} · <code>${esc((r.facts_fp || '').slice(0, 8))}</code></span><span class="f-tag ${
          r.stale ? 'danger' : 'ok'
        }">${r.stale ? '已过期' : '当前有效'}</span></li>`,
    )
    .join('')
  return `${head}<details class="exp-hist"><summary>最近导出记录（${st.history.length} 条）</summary><ul>${rows}</ul></details>`
}
function renderNarrativeView(deliv) {
  const sec = (title, list) =>
    list && list.length
      ? `<div class="f-thread"><h4>${esc(title)}</h4><ul class="narr-list">${list.map((fr) => `<li>${esc(fr.narrative_line)}</li>`).join('')}</ul></div>`
      : ''
  const tl = deliv.timeline || {}
  return (
    renderExportStatusBox() +
    `<small>以下正文与导出 Word / 离线看板 / Markdown 共用同一数据源；未决与过期分歧已显式披露，不替律师定性。</small>` +
    sec('（一）已发生事实经过', tl.occurred) +
    sec('（二）合同/文件约定条款（不作已发生事实）', tl.agreed) +
    sec('（三）未载明具体日期的事实', tl.undated) +
    `<div class="brain-actions" style="margin-top:14px">` +
    btn('dlfacts:docx', '导出 Word (.docx)', 'solid') +
    btn('dlfacts:html', '导出离线看板 (.html)', 'outline') +
    btn('dlfacts:md', '导出 Markdown (.md)', 'outline') +
    `</div>`
  )
}
function renderDecisionCards(dv) {
  decisionTargets = (dv && dv.targets) || []
  if (!decisionTargets.length) return ''
  const prog = dv.progress || { total: 0, decided: 0, stale: 0, unmatched: 0 }
  const cards = decisionTargets
    .map((t, ti) => {
      const dec = t.decision
      let badge = '<span class="f-tag warn">待裁决</span>'
      if (dec && dec.state === 'active') {
        const lbl = dec.status === 'adopted' ? '已采信：' + dec.chosen_label : dec.status === 'dismissed' ? '已暂忽略' : '已确认核实'
        badge = `<span class="f-tag ok">${esc(lbl)}</span>`
      } else if (dec && dec.stale) {
        badge = `<span class="f-tag danger">原件变动需复核</span>`
      }
      const optBtns = (t.options || [])
        .map((o, oi) => {
          const isChosen = dec && dec.state === 'active' && dec.status === 'adopted' && dec.chosen_option_sig === o.sig
          const jumpIdx = factLinks.length
          factLinks.push({ doc: o.doc, item: o.item, page: o.page, regions: o.regions, sids: o.sids })
          return `<span class="dec-opt">${btn('seefact:' + jumpIdx, esc(o.label) + icon('loc', 12), 'anchor')}${
            t.kind === 'date_conflict' || t.kind === 'amount_conflict'
              ? btn('decide:' + ti + ':adopt:' + oi, isChosen ? '已采信' : '采信此项', isChosen ? 'solid tiny' : 'outline tiny')
              : ''
          }</span>`
        })
        .join('')
      const ops =
        dec && dec.state === 'active'
          ? btn('decide:' + ti + ':revert:-1', '撤销裁决', 'text tiny')
          : btn('decide:' + ti + ':confirm:-1', '确认已知晓', 'outline tiny') + btn('decide:' + ti + ':dismiss:-1', '暂忽略', 'text tiny')
      return `<section class="finding dec-card ${dec && dec.state === 'active' ? 'done' : ''}"><div class="f-top"><h3>${esc(t.topic)}</h3>${badge}</div><p>${esc(t.text)}</p>${
        dec && dec.stale ? `<small class="dec-warn">${esc(dec.stale_reason)}（原记录：${esc(dec.chosen_label || dec.status)}）</small>` : ''
      }<div class="dec-opts">${optBtns}</div><div class="dec-ops">${ops}</div></section>`
    })
    .join('')
  const unmatchedHtml = (dv.unmatched || []).length
    ? `<div class="dec-warn">另有 ${dv.unmatched.length} 条历史裁决未在新精读结果中匹配（未自动归档，请核对是否漏提）。</div>`
    : ''
  return `<div class="f-thread"><h4>冲突与待核裁决（已裁决 ${prog.decided} / ${prog.total}${prog.stale ? ' · 需复核 ' + prog.stale : ''}）</h4>${unmatchedHtml}${cards}</div>`
}
function renderCaseFacts(cf) {
  factLinks = []
  const regLink = (t) => {
    const idx = factLinks.length
    factLinks.push(t)
    return idx
  }
  const decHtml = renderDecisionCards(c.decision_view)
  const byIdFact = Object.fromEntries((cf.facts || []).map((f) => [f.id, f]))
  const used = new Set()
  const renderFactCard = (f) => {
    used.add(f.id)
    const badges = [
      `<span class="f-tag">${esc(f.type_label || f.t)}</span>`,
      `<span class="f-tag ${f.state === 'agr' ? 'agr' : f.state === 'est' ? 'est' : ''}">${esc(f.state_label || f.state)}</span>`,
      f.stmt_only ? '<span class="f-tag warn">仅有单方陈述</span>' : '',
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
        const meta = [r.d, `第${(r.page || 0) + 1}页`, r.s || r.raw, r.amt != null ? `${Number(r.amt).toLocaleString()}元` : '', r.nature]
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
  const deliv = c.facts_delivery
  const tabBar = `<div class="f-tabs">${[
    ['threads', '冲突与裁决'],
    ['checks', `材料交叉核查（${(c.checks || []).length}）`],
    ['timeline', '时间线'],
    ['matrix', '对照矩阵'],
    ['narrative', '事实经过'],
  ]
    .map(([k, lbl]) => btn('facttab:' + k, lbl, factsTab === k ? 'solid tiny' : 'outline tiny'))
    .join('')}</div>`
  const scopeStr = deliv && deliv.scope_notes ? ' · ' + deliv.scope_notes.join('；') : ''
  let bodyHtml = decHtml + threadHtml + (rest ? `<div class="f-thread"><h4>其余事实</h4>${rest}</div>` : '') + claimsHtml
  if (factsTab === 'checks') bodyHtml = `<small>按本卷当前记载做跨材料比对，点击任意材料芯片直达原图对应位置。</small>` + (reviewList() || '<p>暂无可比对的跨材料线索。</p>')
  else if (deliv && factsTab === 'timeline') bodyHtml = renderTimelineView(deliv)
  else if (deliv && factsTab === 'matrix') bodyHtml = renderMatrixView(deliv)
  else if (deliv && factsTab === 'narrative') bodyHtml = renderNarrativeView(deliv)
  return (
    `<small>整理来源：${esc(cf.engine || 'agent')} · 案由：${esc(cf.cause || '通用')} · 原图坐标回查 ${st.recs_total - (st.recs_rejected || 0)}/${st.recs_total || 0} 条${esc(scopeStr)}</small>` +
    (cf.summary ? `<p class="diff-summary">${esc(cf.summary)}</p>` : '') +
    tabBar +
    bodyHtml
  )
}
function renderLocalFactsAudit() {
  const tabBar = `<div class="f-tabs">${[
    ['checks', `跨材料核查（${(c.checks || []).length}）`],
    ['brain', '补充全案精读（可选）'],
  ]
    .map(([k, lbl]) => btn('facttab:' + k, lbl, (factsTab === 'brain' ? 'brain' : 'checks') === k ? 'solid tiny' : 'outline tiny'))
    .join('')}</div>`
  if (factsTab === 'brain') return tabBar + brainModalHtml()
  const tip = `<div class="exp-banner">当前展示本机离线跨材料核查线索；如需跨文档时间线与对照矩阵，可切换到「补充全案精读（可选）」。</div>`
  return tabBar + tip + (reviewList() || '<p>当前暂无跨材料核查线索。</p>')
}
function brainModalHtml() {
  return (
    `<small>${c.case_facts?.facts?.length ? '' : '当前还没有全案事实。'}日常阅卷、检索与摘录可在本机离线完成。任选下方一种方式生成精读副本，原案和笔记会保留。</small>` +
    `<div class="brain-box"><h4>方式一　使用自选模型接口生成</h4>` +
    `<label>接口地址 Base URL<input id="llmUrl" placeholder="例如 http://127.0.0.1:11434/v1 或 https://api.deepseek.com/v1"></label>` +
    `<label>模型名 Model<input id="llmModel" placeholder="例如 qwen3:14b / deepseek-chat / gpt-4.1"></label>` +
    `<label>API Key <small>本机 Ollama 可留空，不落盘</small><input id="llmKey" type="password" placeholder="sk-..."></label>` +
    `<p><small>点击生成会将案卷内容发送至所填接口。真实案卷请只用本机离线模型。</small></p><div class="brain-actions">${btn('runbrain', '调用模型生成精读副本', 'solid')}</div></div>` +
    `<div class="brain-box"><h4>方式二　手工导入事实 JSON</h4>` +
    `<p><small>请粘贴符合 <code>case-facts/1</code> 格式的 JSON，由本机核对原文和坐标。下载 OCR 包仅保存到本机，包内可能含敏感案卷内容。请勿向外部模型提供真实案卷。</small></p>` +
    `<div class="brain-actions"><a class="outline" href="/api/${c.id}/packet" download="${esc(c.id)}_packet.json">下载本卷 OCR 数据包</a></div>` +
    `<textarea id="factsJson" rows="6" placeholder='粘贴 {"cause":"...", "facts":[...]} JSON'></textarea>` +
    `<div class="brain-actions">${btn('importfacts', '导入并生成精读副本', 'outline')}</div></div>`
  )
}
function diffTable(diff) {
  const rows = (diff.metrics || [])
    .map(
      (m) =>
        `<tr><td>${esc(m.label)}</td><td class="num">${esc(m.before)}</td><td class="num">${esc(m.after)}</td><td class="num ${String(m.delta).startsWith('+') ? 'up' : String(m.delta).startsWith('-') ? 'down' : ''}">${esc(m.delta)}</td></tr>`,
    )
    .join('')
  const changes = (diff.doc_changes || [])
    .map(
      (ch) =>
        `<div class="diff-row">${btn('jumpdoc:' + ch.doc, esc(ch.doc) + ' · ' + esc(ch.filename), 'anchor')}<span>${esc(ch.summary)}</span></div>`,
    )
    .join('')
  return (
    `<small>对照原案：${esc(diff.source_name)}（v${diff.source_version}） · 模式：${diff.use_ai ? '含本地 AI（' + esc(diff.model_name) + '）' : '快速规则模式'} · 耗时 ${esc(diff.elapsed_sec)}s</small>` +
    `<p class="diff-summary">${esc(diff.summary || '')}</p>` +
    `<table class="diff-table"><thead><tr><th>核对指标</th><th>改前</th><th>改后</th><th>变化</th></tr></thead><tbody>${rows}</tbody></table>` +
    (changes
      ? `<h3 class="diff-head">单份材料变化（显示 ${diff.doc_changes.length} / 共 ${diff.doc_changes_total} 份，点击可跳转）</h3><div class="diff-list">${changes}</div>`
      : '<p class="diff-summary">各份材料分类与提取条数与原案一致。</p>') +
    (c.reprocessed_from
      ? '<div class="diff-foot"><a href="#' +
        c.reprocessed_from.id +
        '" class="text">返回原案 · v' +
        c.reprocessed_from.version +
        '</a></div>'
      : '')
  )
}
function reviewList() {
  return c.checks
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
function jumpTarget(link) {
  if (!link) return
  const targetDoc = byId(link.doc)
  if (!targetDoc) return
  close()
  select(targetDoc, link.page || 0)
  const matchedItem = link.item ? item(link.item) : null
  if (link.regions && link.regions.length) {
    focus = matchedItem ? { ...matchedItem, regions: link.regions } : { page: link.page || 0, regions: link.regions }
    if (matchedItem) expanded = !matchedItem.key
  } else if (matchedItem) {
    focus = matchedItem
    expanded = !focus.key
  }
  draw()
  $('.entry.on')?.scrollIntoView({ block: 'nearest' })
}
function jumpCheck(n, i) {
  jumpTarget(c.checks[n]?.targets?.[i])
}
function scheduleExportRefresh(delayMs = 600) {
  const origin = c
  const originModal = activeModal
  setTimeout(async () => {
    try {
      if (!origin || origin !== c) return
      const latest = await api(origin.id)
      if (origin !== c || latest.version !== c.version) return
      // 下载只影响导出记录，避免刷新整个案卷或替换正在编辑的输入。
      c.facts_export_status = latest.facts_export_status
      if (c.deliverables && latest.deliverables) {
        c.deliverables.export_status = latest.deliverables.export_status
      }
      renderTopBar()
      if (!originModal || !modal.open || activeModal !== originModal) return
      const scroll = modal.scrollTop
      if (originModal.kind === 'issues') {
        const banner = modal.querySelector('.exp-banner')
        if (banner) banner.outerHTML = renderExportBannerFor(c.deliverables?.export_status?.draft, '买卖合同《起诉状初稿》')
      } else if (originModal.kind === 'deliverables') {
        if (editingEvDoc || $('#newGapInput')?.value) return
        actions.deliverables()
      } else if (originModal.kind === 'facts') {
        actions.facts()
      }
      modal.scrollTop = scroll
    } catch {
      if (origin === c && originModal === activeModal) toast('未能更新导出记录，请重新打开窗口核对。')
    }
  }, delayMs)
}

Object.assign(actions, {
  audit: () => {
    factsTab = 'checks'
    actions.facts()
  },
  see: jumpCheck,
  seefact: (idx) => jumpTarget(factLinks[+idx]),
  facttab: (k) => {
    factsTab = k
    actions.facts()
  },
  tlgroup: (k) => {
    tlGroupBy = k
    actions.facts()
  },
  decide: async (ti, op, oi) => {
    const t = decisionTargets[+ti]
    if (!t) return
    const opt = +oi >= 0 ? (t.options || [])[+oi] : null
    const payload = {
      target_key: t.target_key,
      decision_id: t.decision?.decision_id || '',
      op,
      chosen_option_sig: opt ? opt.sig : '',
      fingerprint: t.fingerprint,
    }
    c = await api(c.id + '/decision', JSON.stringify(payload))
    d = byId(d.id) || c.docs[0]
    draw(true)
    actions.facts()
    toast(op === 'revert' ? '已撤销裁决并记入审计流水' : '裁决已保存，重跑与补传后自动保留')
  },
  deliverables: () => {
    const foot =
      delivTab === 'evidence'
        ? btn('dldeliv:evidence', '导出对外《证据目录》(.docx)', 'solid tiny') +
          btn('dldeliv:client_checklist', '导出委托人清单 (.docx)', 'outline tiny') +
          btn('dldeliv:internal', '导出内部底稿 (.docx)', 'outline tiny')
        : btn('dldeliv:internal', '导出《内部核验底稿》(.docx)', 'solid tiny') +
          btn('dldeliv:client_checklist', '导出委托人清单 (.docx)', 'outline tiny') +
          btn('dldeliv:evidence', '导出证据目录 (.docx)', 'outline tiny')
    dialog('交付与出稿（理卷 · Folio）', renderDeliverablesModal(), foot, 'deliverables')
    modal.classList.add('audit', 'wide-modal')
    if (delivTab === 'evidence' && editingEvDoc && $('#evTitle')) captureEvEditBaseline()
    else clearEvEditTracking()
  },
  delivtab: (k) => {
    delivTab = k
    clearEvEditState()
    actions.deliverables()
  },
  editev: (did) => {
    const prevScroll = modal.open && activeModal?.kind === 'deliverables' ? modal.scrollTop : 0
    editingEvDoc = editingEvDoc === did ? '' : did
    clearEvEditTracking()
    actions.deliverables()
    modal.scrollTop = prevScroll
  },
  cancelev: () => {
    const prevScroll = modal.open && activeModal?.kind === 'deliverables' ? modal.scrollTop : 0
    clearEvEditState()
    actions.deliverables()
    modal.scrollTop = prevScroll
  },
  saveev: async (gid) => {
    const payload = {
      op: 'group_edit',
      gid,
      title: $('#evTitle')?.value || '',
      form: $('#evForm')?.value || '',
      purpose: $('#evPurpose')?.value || '',
      note: $('#evNote')?.value || '',
    }
    const prevScroll = modal.scrollTop
    c = await api(c.id + '/deliverables', JSON.stringify(payload))
    d = byId(d.id) || c.docs[0]
    clearEvEditState()
    draw(true)
    actions.deliverables()
    modal.scrollTop = prevScroll
    toast('已保存证据组修订（重新整理时自动保留）')
  },
  toggleev: async (gid, flag) => {
    c = await api(c.id + '/deliverables', JSON.stringify({ op: 'group_edit', gid, excluded: flag === '1' }))
    d = byId(d.id) || c.docs[0]
    draw(true)
    actions.deliverables()
    toast(flag === '1' ? '已整组移出对外证据目录（原件完整保留）' : '已恢复纳入对外证据目录')
  },
  movegrp: async (gid, dir) => {
    c = await api(c.id + '/deliverables', JSON.stringify({ op: 'group_move', gid, dir }))
    d = byId(d.id) || c.docs[0]
    draw(true)
    actions.deliverables()
  },
  mergegrp: async (src_gid) => {
    const dst_gid = $('#mergeDst')?.value
    if (!dst_gid) return
    c = await api(c.id + '/deliverables', JSON.stringify({ op: 'group_merge', src_gid, dst_gid }))
    d = byId(d.id) || c.docs[0]
    clearEvEditState()
    draw(true)
    actions.deliverables()
    toast('已合并证据组')
  },
  movedoc: async (did, dst_gid) => {
    c = await api(c.id + '/deliverables', JSON.stringify({ op: 'doc_move', doc: did, dst_gid }))
    d = byId(d.id) || c.docs[0]
    draw(true)
    actions.deliverables()
    toast(dst_gid === '__exclude__' ? '已移出对外目录' : dst_gid === '__new__' ? '已拆出独立成组' : '已调整所属证据组')
  },
  resetgroups: async () => {
    if (!confirm('恢复为系统自动智能分组？你手动调整的组名、顺序和证明目的将被重置。')) return
    c = await api(c.id + '/deliverables', JSON.stringify({ op: 'reset_groups' }))
    d = byId(d.id) || c.docs[0]
    clearEvEditState()
    draw(true)
    actions.deliverables()
    toast('已恢复系统智能分组')
  },
  togglegap: async (encKey, flag) => {
    const key = decodeURIComponent(encKey)
    c = await api(c.id + '/deliverables', JSON.stringify({ op: 'gap_check', key, done: flag === '1' }))
    d = byId(d.id) || c.docs[0]
    draw(true)
    actions.deliverables()
  },
  addgap: async () => {
    const q = $('#newGapInput')?.value.trim()
    if (!q) return toast('请先填写需要核实的问题')
    c = await api(c.id + '/deliverables', JSON.stringify({ op: 'add_gap', question: q }))
    d = byId(d.id) || c.docs[0]
    draw(true)
    actions.deliverables()
    toast('已加入补证核实清单')
  },
  delgap: async (encKey) => {
    const key = decodeURIComponent(encKey)
    c = await api(c.id + '/deliverables', JSON.stringify({ op: 'remove_gap', key }))
    d = byId(d.id) || c.docs[0]
    draw(true)
    actions.deliverables()
  },
  copygaps: async () => {
    const qs = (c.deliverables?.internal?.client_questions || []).filter((q) => !q.done)
    if (!qs.length) return toast('当前没有未完成的补证问题')
    const txt =
      `您好，经初步核对「${c.display_name}」现有材料，以下事项烦请协助核实或补充凭证：\n\n` +
      qs.map((q, i) => `${i + 1}. ${q.question}`).join('\n')
    await navigator.clipboard.writeText(txt)
    toast(`已复制 ${qs.length} 条补证问题，可直接粘贴发给委托人`)
  },
  dldeliv: (kind) => {
    const a = document.createElement('a')
    a.href = `/api/${c.id}/deliverables/export/${kind}?v=${c.version}`
    a.download = ''
    document.body.append(a)
    a.click()
    a.remove()
    scheduleExportRefresh(600)
  },
  dlfacts: (fmt) => {
    const a = document.createElement('a')
    a.href = `/api/${c.id}/facts/export/${fmt}?v=${c.version}`
    a.download = ''
    document.body.append(a)
    a.click()
    a.remove()
    scheduleExportRefresh(600)
  },
  openjob: (jid) => {
    const j = trackedJobs.get(jid)
    if (!j?.result?.cid) return
    const res = j.result
    trackedJobs.delete(jid)
    markJobDismissed(jid)
    renderJobDock()
    if (res.route) location.hash = res.cid + '/' + res.route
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
  facts: () => {
    if (c.case_facts && c.case_facts.facts && c.case_facts.facts.length) {
      if (factsTab === 'brain') factsTab = 'threads'
      dialog(
        '事实与核查（点击任意记载直达原图高亮）',
        renderCaseFacts(c.case_facts),
        btn('brain', '更新全案精读 / 导入 JSON', 'outline tiny') +
          btn('deliverables', '前往「交付与出稿」', 'solid tiny'),
        'facts',
      )
      modal.classList.add('audit', 'wide-modal')
    } else {
      if (!['checks', 'brain'].includes(factsTab)) factsTab = 'checks'
      dialog(
        '事实与核查（本机离线）',
        renderLocalFactsAudit(),
        btn('deliverables', '前往「交付与出稿」', 'solid tiny'),
        'facts',
      )
      modal.classList.add('audit', 'wide-modal')
    }
  },
  brain: () => {
    dialog('补充全案事实（可选）', brainModalHtml(), '', 'brain')
    modal.classList.add('audit')
  },
  runbrain: async () => {
    const base_url = $('#llmUrl')?.value.trim()
    const model = $('#llmModel')?.value.trim()
    const api_key = $('#llmKey')?.value.trim()
    if (!base_url || !model) return toast('请填写接口地址与模型名')
    busy('正在调用自选模型精读并在本机逐字回查原图坐标')
    try {
      const result = await api(
        c.id + '/facts',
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
        c.id + '/facts',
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
      '重新整理案件',
      '<p>使用当前最新识别与梳理规则生成独立副本，<strong>原案、人工核对记录与笔记完整保留</strong>，并自动生成改前后对比表。</p>' +
        '<p><small>「含本地 AI」会跑完段落选重点与全量会话梳理（大卷约需 1–3 分钟）；「快速规则整理」仅跑版面分类与规则提取，几秒即可出对照结果。</small></p>',
      btn('reorg_fast', '快速规则整理', 'outline') + btn('reorg_ai', '重新整理（含本地 AI）', 'solid'),
    ),
  reorg_ai: async () => {
    const job = await api(c.id + '/reorganize?async=1', JSON.stringify({ use_ai: true, async: true }))
    close()
    trackJob(job)
    toast('已转入后台重新整理（含本地 AI），期间可继续阅卷与保存')
  },
  reorg_fast: async () => {
    const job = await api(c.id + '/reorganize?async=1', JSON.stringify({ use_ai: false, async: true }))
    close()
    trackJob(job)
    toast('已转入后台快速整理，完成后在右下角一键查看对比')
  },
  diff: () => {
    if (!c.reorg_diff) return toast('当前案卷暂无改前对比数据')
    dialog('重新整理 · 改前后对比', diffTable(c.reorg_diff), '', 'diff')
    modal.classList.add('audit')
  },
  jumpdoc: (eid) => {
    const target = byId(eid)
    if (!target) return
    close()
    select(target, 0)
    draw()
  },
  togglepins: () => {
    const onPage = pageFactItems()
    const autoPartial = onPage.length > 8 && onPage.some((x) => !x.isKey)
    if (showFactPins === 'auto') showFactPins = autoPartial ? 'all' : 'off'
    else if (showFactPins === 'all') showFactPins = 'off'
    else showFactPins = 'auto'
    const coords = [$('.paper')?.scrollLeft, $('.paper')?.scrollTop]
    $('.viewer .strip').outerHTML = toolbar()
    showPage(coords)
  },
  pickfact: (id) => {
    const found = displayFacts().find((x) => x.it.id === id)
    if (!found) return
    const { it, isKey } = found
    tab = 0
    if (!isKey) expanded = true
    focus = it
    draw(true)
    const el = $(`.entry[data-id="${CSS.escape(it.id)}"]`)
    if (el) {
      el.classList.add('on', 'flash')
      el.scrollIntoView({ behavior: 'smooth', block: 'center' })
      setTimeout(() => el.classList.remove('flash'), 900)
    }
  },
  reread: () => actions.reorg(),
  copyread: async () => actions.reorg_ai(),
})
function draw(keep = false) {
  clearSelection()
  const right = keep ? $('.body')?.scrollTop : 0,
    dir = $('.directory')?.scrollTop ?? 0
  const coords = keep ? [$('.paper')?.scrollLeft, $('.paper')?.scrollTop] : null
  renderTopBar()
  app.innerHTML = `<div class="desk">${side()}<section class="viewer">${toolbar()}<div class="paper"></div></section>
 <section class="inspector"><nav>${['提取事实', '识别全文', '笔记'].map((s, i) => btn('tab:' + i, s + (i === 2 && d.marks.length ? `<sup>${d.marks.length}</sup>` : ''), tab === i ? 'selected' : '')).join('')}</nav>
 ${[facts, ocr, notes][tab]()}</section></div>`
  const dirEl = $('.directory')
  if (dirEl) {
    dirEl.scrollTop = dir
    if (!keep) {
      const act = $('.file.active')
      if (act) {
        const dr = dirEl.getBoundingClientRect(),
          ar = act.getBoundingClientRect()
        if (ar.top < dr.top || ar.bottom > dr.bottom) act.scrollIntoView({ block: 'nearest', inline: 'nearest' })
      }
    }
  }
  $('.body').scrollTop = right
  showPage(coords)
}
const pos = (b) => `left:${b[0] * 100}%;top:${b[1] * 100}%;width:${b[2] * 100}%;height:${b[3] * 100}%`
function showPage(coords = null) {
  const paper = $('.paper')
  selection = null
  const factPinsHtml = pageFactBoxes()
    .map(({ it, idx, isKey, box }) => {
      const cls = [
        'fact-box',
        isKey ? 'is-key' : 'is-extra',
        it.status === 'confirmed' ? 'is-ok' : it.status === 'doubtful' ? 'is-bad' : '',
        box[1] < 0.035 ? 'tag-in' : '',
        focus && focus.id === it.id ? 'on' : '',
      ]
        .filter(Boolean)
        .join(' ')
      const prefix = it.status === 'confirmed' ? '✓ ' : it.status === 'doubtful' ? '? ' : ''
      const tip = `${it.title}：${(it.text || '').slice(0, 80)}（点击右侧定位）`
      return `<button type="button" data-do="pickfact:${esc(it.id)}" data-fid="${esc(it.id)}" class="${cls}" style="${pos(box)}" title="${esc(tip)}"><span class="fact-tag">${prefix}${idx} · ${esc((it.title || '事实').slice(0, 8))}</span></button>`
    })
    .join('')
  paper.innerHTML = `<div class="frame"><div class="sheet" title="点击已标注事实可快速定位；拖动空白处可高亮、划线、批注">
 <img alt="${esc(d.title)} 第 ${page + 1} 页" draggable="false" src="/api/${c.id}/page/${d.id}/${page}?v=${c.version}">
 ${factPinsHtml}
 ${d.marks
   .filter((m) => m.page === page && m.box)
   .map(
     (m) =>
       `<button type="button" data-do="mark:${m.id}" class="mark ${m.type}" style="${pos(m.box)}" title="${esc(m.text || m.quote || '查看标注')}"></button>`,
   )
   .join('')}
 <div id="point"></div></div></div>
 <div class="sourceBar">${sourceInfo()}</div>`
  const img = $('.sheet img')
  img.onload = () => {
    if (!img.isConnected) return
    fitPage()
    if (coords) paper.scrollTo(...coords)
    if (focus) point(!coords)
  }
  img.onerror = () => toast('原件预览加载失败，请检查文件是否完整')
  $('.sheet').onpointerdown = begin
}
function sourceInfo() {
  const [sid, n] = d.refs[page]
  const src = c.sources.find((x) => x.id === sid)
  return `<span>${esc(src.filename)} · 第 ${n + 1} 页</span><span>拖动框选可做批注</span>`
}
function fitPage() {
  const img = $('.sheet img')
  if (!img?.naturalWidth) return
  const base = $('.paper').clientWidth - 36
  const width = ['chat', 'bank', 'attendance'].includes(d.profile)
    ? Math.min(base, Math.max(355, (($('.paper').clientHeight - 44) * img.naturalWidth) / img.naturalHeight))
    : base
  const w = (width * zoom) / 100
  const ratio = img.naturalHeight / img.naturalWidth
  const sw = rotation % 180 ? w / ratio : w,
    sh = sw * ratio,
    h = rotation % 180 ? sw : sh
  $('.frame').style.cssText = `width:${w}px;height:${h}px`
  $('.sheet').style.cssText =
    `width:${sw}px;height:${sh}px;transform:translate(-50%,-50%) rotate(${rotation}deg)`
}
window.addEventListener('resize', fitPage)
function point(scroll = true) {
  const boxes = focus?.regions || focus?.boxes || [focus?.box].filter(Boolean)
  $('#point').innerHTML = boxes.map((b) => '<i class="point" style="' + pos(b) + '"></i>').join('')
  if (scroll && boxes.length) {
    const rects = all('.point').map((el) => el.getBoundingClientRect()),
      paper = $('.paper'),
      v = paper.getBoundingClientRect()
    const left = Math.min(...rects.map((r) => r.left)),
      right = Math.max(...rects.map((r) => r.right))
    const top = Math.min(...rects.map((r) => r.top)),
      bottom = Math.max(...rects.map((r) => r.bottom))
    if (top < v.top + 16 || bottom > v.bottom - 18 || left < v.left || right > v.right)
      paper.scrollBy({
        top: (top + bottom - v.top - v.bottom) / 2,
        left: (left + right - v.left - v.right) / 2,
        behavior: 'smooth',
      })
  }
}
function locate(x) {
  focus = x
  if (!x.box && !x.boxes?.length && tab !== 2) toast('此处仅有页码定位，请对照整页核对')
  if (page !== x.page) {
    page = x.page
    rotation = pageRotation(d, page)
    $('.viewer .strip').outerHTML = toolbar()
    showPage()
  } else point()
  all('.entry,.lineText,.memo').forEach((el) => el.classList.toggle('on', el.dataset.id === x.id))
  all('.fact-box').forEach((el) => el.classList.toggle('on', el.dataset.fid === x.id))
  if (innerWidth <= 760) $('.viewer').scrollIntoView({ block: 'nearest' })
}
function turn(n) {
  page = n
  rotation = pageRotation(d, page)
  focus = null
  $('.viewer .strip').outerHTML = toolbar()
  showPage()
  if (tab === 1) {
    all('.pageTitle')[page]?.scrollIntoView({ block: 'start' })
    $('.inspector footer').outerHTML = ocrFooter()
  }
}
function scale(n) {
  zoom = n
  $('.viewer .strip').outerHTML = toolbar()
  fitPage()
  point()
}
function begin(e) {
  if (e.button !== 0 || e.target.closest('button')) return
  clearSelection()
  e.stopPropagation()
  const sheet = $('.sheet'),
    r = sheet.getBoundingClientRect()
  function xy(ev) {
    const x = Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width))
    const y = Math.max(0, Math.min(1, (ev.clientY - r.top) / r.height))
    return [
      [x, y],
      [y, 1 - x],
      [1 - x, 1 - y],
      [1 - y, x],
    ][rotation / 90]
  }
  const [x, y] = xy(e)
  const rect = document.createElement('i')
  rect.className = 'region'
  sheet.append(rect)
  sheet.setPointerCapture(e.pointerId)
  function box(ev) {
    const [a, b] = xy(ev)
    return [Math.min(a, x), Math.min(b, y), Math.abs(a - x), Math.abs(b - y)]
  }
  sheet.onpointermove = (ev) => (rect.style.cssText = pos(box(ev)))
  sheet.onpointercancel = () => {
    rect.remove()
    sheet.onpointermove = null
    sheet.onpointerup = null
  }
  sheet.onpointerup = (ev) => {
    sheet.onpointermove = null
    sheet.onpointerup = null
    let b = box(ev)
    if (b[2] * sheet.clientWidth < 6 || b[3] * sheet.clientHeight < 4) {
      const line = currentPage().find(
        (s) =>
          s.box && x >= s.box[0] && x <= s.box[0] + s.box[2] && y >= s.box[1] && y <= s.box[1] + s.box[3],
      )
      if (!line) {
        rect.remove()
        return
      }
      b = line.box
    }
    if (!rect.isConnected) return
    rect.style.cssText = pos(b)
    const quote = currentPage()
      .filter(
        ({ box: v }) =>
          v && v[0] < b[0] + b[2] && v[0] + v[2] > b[0] && v[1] < b[1] + b[3] && v[1] + v[3] > b[1],
      )
      .map((s) => s.text)
      .join('\n')
    popup({ page, box: b, quote }, rect.getBoundingClientRect())
  }
}
function clearSelection() {
  $('.region')?.remove()
  $('.popup')?.remove()
  selection = null
}
function popup(sel, r) {
  if (!r || (!r.width && !r.height && !r.left && !r.top)) return
  $('.popup')?.remove()
  selection = sel
  document.body.insertAdjacentHTML(
    'beforeend',
    `<div class="popup">${btn('highlight', '高亮') + btn('underline', '划线') + btn('comment', '批注') + btn('add', '添加事实') + btn('copy', '复制', '', !sel.quote)}</div>`,
  )
  const pop = $('.popup')
  const topBar = ($('#top')?.getBoundingClientRect().bottom || 56) + 6
  const popH = pop.offsetHeight || 42
  pop.style.left =
    Math.max(6, Math.min(innerWidth - pop.offsetWidth - 6, r.left + (r.width - pop.offsetWidth) / 2)) + 'px'
  pop.style.top =
    (r.top - popH - 8 >= topBar
      ? r.top - popH - 8
      : Math.min(innerHeight - popH - 8, Math.max(topBar, r.bottom + 8))) + 'px'
}
document.addEventListener('pointerdown', (e) => {
  if (!e.target.closest('.popup,dialog') && !modal.open) clearSelection()
  const more = $('details.top-more[open]')
  if (more && !more.contains(e.target)) more.open = false
})
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !modal.open) {
    clearSelection()
    const more = $('details.top-more[open]')
    if (more) more.open = false
  }
})
function manage(id) {
  const x = byId(id)
  dialog(
    '整理材料',
    `<label>材料名称<input id="title" maxlength="180" value="${esc(x.title)}"></label>
 <label>所在分类<select id="category">${c.groups.map((g) => `<option ${g === x.category ? 'selected' : ''}>${g}</option>`).join('')}</select></label>
 <div class="line">${btn('split:' + id, '拆分材料', 'outline', x.pages === 1)}${btn('merge:' + id, '合并材料', 'outline', c.docs.length === 1)}</div>
 <p>${x.refs.map(([s, n], i) => `第 ${i + 1} 页 · ${esc(c.sources.find((v) => v.id === s).filename)} 第 ${n + 1} 页`).join('<br>')}</p>`,
    btn('meta:' + id, '保存', 'solid'),
  )
}
function sources() {
  dialog(
    '原始文件',
    '<p>下载原始文件。拆分、合并和批注不会更改原件。</p>' +
      c.sources
        .map(
          (s) =>
            `<a class="original" download href="/api/${c.id}/original/${s.id}">${icon('doc')}${esc(s.filename)} <small>${s.pages} 页</small>${icon('loc')}</a>`,
        )
        .join(''),
  )
}
Object.assign(actions, {
  doc: (id) => {
    select(byId(id))
    draw()
  },
  group: (i) => {
    const g = c.groups[i]
    if (collapsed.has(g)) collapsed.delete(g)
    else collapsed.add(g)
    const y = $('.directory').scrollTop
    $('aside').outerHTML = side()
    $('.directory').scrollTop = y
  },
  prev: () => turn(page - 1),
  next: () => turn(page + 1),
  plus: () => scale(zoom + 25),
  minus: () => scale(zoom - 25),
  fit: () => scale(100),
  rotate: () => {
    rotation = (rotation + 90) % 360
    scale(zoom)
  },
  tab: (n) => {
    tab = +n
    draw(true)
    $('.body').scrollTop = 0
    if (tab === 1) all('.pageTitle')[page]?.scrollIntoView({ block: 'start' })
  },
  manage,
  sources,
  meta: (id) =>
    save('meta', { doc: id, title: $('#title').value, category: $('#category').value }, () => {
      collapsed.delete(byId(id).category)
      draw(true)
    }),
  split: (id) =>
    dialog(
      '拆分材料',
      `<label>拆分位置<select id="at">${byId(id)
        .refs.slice(1)
        .map((_, i) => `<option value="${i + 1}">从第 ${i + 2} 页起拆为新材料</option>`)
        .join('')}</select></label>
 <label>新材料名称<input id="title" maxlength="180" value="${esc(byId(id).title)}（下）"></label><p>笔记随原页移动，两份材料需重新核对。</p>`,
      btn('dosplit:' + id, '确认拆分', 'solid'),
    ),
  merge: (id) =>
    dialog(
      '合并材料',
      `<label>追加到「${esc(byId(id).title)}」末尾的材料<select id="other">${ordered()
        .filter((x) => x.id !== id)
        .map((x) => `<option value="${x.id}">${esc(x.title)} · ${x.pages} 页</option>`)
        .join('')}</select></label><p>保留两份原件及笔记，沿用第一份材料的分类，合并后需重新核对。</p>`,
      btn('domerge:' + id, '确认合并', 'solid'),
    ),
  dosplit: (id) =>
    save('split', { doc: id, title: $('#title').value, at: +$('#at').value }, () => {
      select(byId(id))
      draw()
    }),
  domerge: (id) =>
    save('merge', { doc: id, other: $('#other').value }, () => {
      select(byId(id))
      draw()
    }),
  copy: async () => {
    await navigator.clipboard.writeText(selection.quote)
    clearSelection()
    toast('已复制原文')
  },
})

function entry(x, n) {
  const alert = x.status === 'doubtful',
    ok = x.status === 'confirmed'
  return `<article class="entry ${focus?.id === x.id ? 'on' : ''}" data-id="${x.id}">
 <div class="line"><span class="seq">${String(n + 1).padStart(2, '0')}</span><h3>${esc(x.title)}</h3>${alert ? '<em class="gold">待核实</em>' : ok ? icon('check', 15) : ''}
 <div class="space"></div><div class="entryTools">${x.boxes ? ib('unpack:' + x.id, 'edit', '展开逐项修改') : ib('pin:' + x.id, 'star', x.key ? '移至其他事实' : '标为重点') + ib('flag:' + x.id, 'flag', alert ? '取消待核实' : '标为待核实') + ib('edit:' + x.id, 'edit', '修改事实') + ib('remove:' + x.id, 'trash', '删除事实')}</div></div>
 <div class="sentence">${btn('locate:' + x.id, esc(x.text), 'prose')}</div>
 ${x.verify ? '<div class="needs"><small>' + esc(x.verify) + '</small>' + (x.code === 'patient' ? btn('edit:' + x.id, '填写姓名', 'text') : btn('verify:' + x.id, '对照无误', 'text')) + '</div>' : x.edited ? '<small class="manual">人工修订</small> ' : ''}
 ${x.recheck ? '<em class="gold">原文已改，请编辑核实</em>' : ''}
 ${btn('locate:' + x.id, '第 ' + (x.page + 1) + ' 页' + icon('loc', 13), 'source')}
 </article>`
}
// Narrative summaries use only passages from this page. Each passage remains editable.
function paragraphs(items) {
  const groups = [
    [
      '合同签订',
      ['卖方', '买方', '签约日期'],
      ([a, b, t]) => `合同载明，签约日期为${t}，卖方为${a}，买方为${b}。`,
    ],
    [
      '标的与价款',
      ['标的物', '含税单价', '合同总价'],
      ([a, b, t]) => `合同约定的标的物为${a}，含税单价${b}，总价${t}。`,
    ],
    [
      '发货记录',
      ['发货人', '收货人', '送货日期'],
      ([a, b, t]) => `${t}的送货单记载，发货人为${a}，收货人为${b}。`,
    ],
    [
      '开票记录',
      ['销售方', '购买方', '开票日期'],
      ([a, b, t]) => `发票载明，开票日期为${t}，销售方为${a}，购买方为${b}。`,
    ],
    [
      '转账双方',
      ['付款人', '收款人', '转账日期'],
      ([a, b, t]) => `${t}的转账回单列明，付款人为${a}，收款人为${b}。`,
    ],
    [
      '退货记录',
      ['退货方', '接收方', '退货日期'],
      ([a, b, t]) => `退货单记载，退货日期为${t}，退货方为${a}，接收方为${b}。`,
    ],
  ]
  const taken = new Set(),
    out = []
  for (const item of items) {
    if (taken.has(item.id)) continue
    const spec = groups.find(([, labels]) => labels.includes(item.title))
    const subset = spec ? items.filter((x) => x.page === item.page && spec[1].includes(x.title)) : []
    const list = spec?.[1].map((label) => subset.find((x) => x.title === label))
    if (
      subset.length !== 3 ||
      !list.every((x) => x && x.text.startsWith(x.title + '为') && !x.recheck && x.status === item.status)
    ) {
      out.push(item)
      continue
    }
    const id = 'group' + item.id
    if (unpacked.has(id)) {
      list.forEach((x) => taken.add(x.id))
      out.push(...list)
      continue
    }
    list.forEach((x) => taken.add(x.id))
    out.push({
      id,
      title: spec[0],
      page: item.page,
      status: item.status,
      boxes: list.map((x) => x.box).filter(Boolean),
      text: spec[2](list.map((x) => x.text.slice(x.title.length + 1).replace(/。$/, ''))),
    })
  }
  return out
}
function facts() {
  const key = paragraphs(d.items.filter((i) => i.key)),
    rest = d.items.filter((i) => !i.key)
  const pendingOther = rest.filter((i) => i.status !== 'confirmed').length
  const visible = d.items.filter((x) => expanded || x.key)
  const pendingCount = visible.filter((i) => i.status === 'pending' && !i.verify).length
  const unresolved = visible.filter((i) => i.verify || i.status === 'doubtful').length
  const reviewRest = !expanded && pendingOther && !pendingCount
  const next = c.docs.some((x) => x !== d && !done(x))
  const label =
    unresolved && !pendingCount && !reviewRest
      ? next
        ? '保留待核项，查看下一份'
        : '仍有待核项'
      : reviewRest
        ? '查看其余 ' + pendingOther + ' 条待核事实'
        : done(d)
          ? next
            ? '查看下一份'
            : '本份已核对'
          : !expanded && pendingOther
            ? next
              ? '确认重点并查看下一份'
              : '确认重点并查看其他事实'
            : next
              ? '确认并查看下一份'
              : '确认本份材料'
  return `<div class="body facts">${d.warnings.map((w) => `<div class="warn">${esc(w)}</div>`).join('')}
 <div class="bar heading"><h2>重点事实 <small>${key.length}</small></h2>${btn('add', icon('plus', 15) + '补充事实', 'text')}</div>
 ${key.map(entry).join('') || '<p>暂无重点事实，可在原件上框选补充。</p>'}
 ${rest.length ? btn('expand', icon(expanded ? 'down' : 'right', 15) + '其他事实 ' + rest.length + `<span class="space"></span><small>${pendingOther ? pendingOther + ' 条待核对' : '已核对'}</small>`, 'fold') : ''}
 ${expanded ? rest.map((x, i) => entry(x, key.length + i)).join('') : ''}
 <small class="engine">${d.second_pass ? '双引擎识别 · ' : ''}${d.reader === 'qwen' ? '本机 Qwen 辅助选取重点' : d.profile ? '按版面整理' : '本机规则提取'} · 请以原件为准</small></div>
 <footer>${unresolved ? '<small>' + unresolved + ' 条需单独核实，批量确认将跳过</small>' : !expanded && pendingOther ? `<small>折叠的 ${pendingOther} 条仍待核对</small>` : d.doubtful ? '<small>标记为待核实的事实会保留</small>' : ''}
 ${btn(reviewRest ? 'expand' : 'confirm', icon('check') + label, done(d) ? 'outline wide' : 'solid wide', (done(d) || Boolean(unresolved && !pendingCount && !reviewRest)) && !next)}</footer>`
}
function edit(id) {
  const x = item(id),
    r = field(x)
  locate(x)
  const box = all('.entry').find((el) => el.dataset.id === id)
  box.classList.add('editing')
  box.querySelector('.sentence').innerHTML = `<div class="inline">
 ${
   r
     ? `<input id="value" aria-label="${esc(x.title)}" maxlength="180" value="${esc(r.value)}">`
     : `<input id="label" maxlength="80" aria-label="标题" value="${esc(x.title)}"><textarea id="value" rows="3" maxlength="4000" aria-label="事实内容" placeholder="对照原件填写，无法核实可取消">${x.code === 'patient' && x.verify ? '' : esc(x.text)}</textarea>`
 }
 <div class="line">${btn('cancel', '取消') + btn('saveitem:' + id, '保存', 'solid')}</div></div>`
  $('#value').focus()
}
async function confirmFacts() {
  const ids = d.items.filter((x) => expanded || x.key).map((x) => x.id)
  const count = d.items.filter((x) => !ids.includes(x.id) && x.status !== 'confirmed').length
  await save('confirm', { ids }, () => {
    const held = d.items.filter((x) => x.verify || x.status === 'doubtful').length
    const docs = ordered(),
      k = docs.indexOf(d)
    const rest = [...docs.slice(k + 1), ...docs.slice(0, k)]
    const next =
      rest.find((x) => !done(x) && x.items.some((i) => i.status === 'pending' && i.key)) ||
      rest.find((x) => !done(x))
    if (next) select(next)
    else expanded = !!count || d.doubtful
    draw()
    toast(
      held
        ? '已保留 ' + held + ' 条待核项目'
        : count
          ? '已确认重点，另有 ' + count + ' 条仍待核对'
          : c.docs.every(done)
            ? '全部材料已核对'
            : '已保存核对结果',
    )
  })
}
function ocrFooter() {
  return `<footer>${btn('saveocr', icon('check') + (d.ocr_ok.includes(page) ? '本页文字已核对' : '确认第 ' + (page + 1) + ' 页文字'), 'solid wide')}</footer>`
}
function ocr() {
  return `<div class="body ocr">${d.second_pass ? '<small class="double">Apple Vision 与 PaddleOCR 已在本机复读。分歧处请对照原图。</small>' : ''}<div class="search">${icon('search', 16)}<input type="search" id="q" placeholder="搜索本份材料" aria-label="搜索本份材料"></div>
 ${d.refs
   .map((_, i) => {
     const lines = d.spans.filter((s) => s.page === i)
     return `<div class="pageTitle">第 ${i + 1} 页 ${d.ocr_ok.includes(i) ? ' · 已核对' : ''}</div>
 ${lines.map((s) => `<div class="lineText${focus?.id === s.id ? ' on' : ''}" data-id="${s.id}"><div class="textWrap">${btn('line:' + s.id, esc(s.text || '（空行）'), 'prose')}${s.vision_text || s.alternative ? '<details><summary>查看两次识别</summary>Vision · ' + esc(s.vision_text || s.original || s.text) + '<br>Paddle · ' + esc(s.vision_text ? s.original || s.text : s.alternative) + '</details>' : ''}</div>${ib('correct:' + s.id, 'edit', '修订文字')}</div>`).join('') || btn('blank:' + i, '补录本页文字', 'outline')}`
   })
   .join('')}<p id="noresult" hidden>未找到匹配文字</p></div>${ocrFooter()}`
}
function markCard(x, m) {
  const type = { highlight: '高亮', underline: '划线', comment: '原文批注', note: '自由笔记' }[m.type]
  return `<article class="memo" data-id="${m.id}"><div class="bar"><h3>${icon('note', 16)}${type}</h3>
 <div>${ib('editmark:' + m.id, 'edit', '编辑笔记') + ib('delmark:' + m.id, 'trash', '删除笔记')}</div></div>
 ${m.quote ? `<blockquote>${esc(m.quote)}</blockquote>` : ''}${m.text ? `<p>${esc(m.text)}</p>` : ''}
 ${btn('goto:' + x.id + ':' + m.id, esc(x.title) + ' · 第 ' + (m.page + 1) + ' 页 ' + icon('loc', 14), 'source')}</article>`
}
function notes() {
  const marks = (allNotes ? ordered() : [d])
    .flatMap((x) => x.marks.map((m) => [x, m]))
    .sort((a, b) => b[1].at.localeCompare(a[1].at))
  return `<div class="body"><div class="line noteScope">${btn('scope:0', '当前材料', allNotes ? '' : 'picked') + btn('scope:1', '全部笔记', allNotes ? 'picked' : '')}</div>
 ${btn('note', icon('plus') + '记录阅卷想法', 'outline wide')}
 ${marks.map(([x, m]) => markCard(x, m)).join('') || `<div class="empty">${icon('note', 34)}<h3>还没有笔记</h3><p>在原件上拖动框选，添加高亮、划线或批注。<br>也可以直接记录阅卷想法。</p></div>`}</div>`
}
function compose(kind, m) {
  const a = m || selection || { page, box: null, quote: '' }
  pending = { ...a, type: kind }
  const fact = kind === 'fact'
  dialog(
    fact ? '补充事实' : m ? '编辑笔记' : kind === 'comment' ? '添加批注' : '记录阅卷想法',
    `<small>${esc(m ? c.docs.find((x) => x.marks.includes(m)).title : d.title)} · 第 ${a.page + 1} 页</small>
 ${a.quote && !fact ? `<blockquote>${esc(a.quote)}</blockquote>` : ''}
 ${fact ? '<input id="name" maxlength="80" placeholder="事实标题（选填）">' : ''}
 <textarea id="memo" rows="5" maxlength="${fact ? 4000 : 10000}" placeholder="${fact ? '记录材料中记载的事实' : '写下你的想法…'}">${esc(m?.text ?? (fact ? a.quote : ''))}</textarea>`,
    btn('savememo', '保存', 'solid'),
  )
  $('#memo').focus()
}
async function storeMark(data) {
  const doc = data.id ? c.docs.find((x) => x.marks.some((m) => m.id === data.id)) : d
  await save('mark', { ...data, doc: doc.id }, () => {
    clearSelection()
    if (data.type === 'comment' || data.type === 'note') tab = 2
    focus = null
    draw(true)
    toast(data.remove ? '已删除笔记' : '已保存到笔记')
  })
}
Object.assign(actions, {
  locate: (id) => locate(item(id) || paragraphs(d.items.filter((i) => i.key)).find((x) => x.id === id)),
  unpack: (id) => {
    unpacked.add(id)
    focus = null
    draw(true)
    toast('已展开，可逐项核对或修改')
  },
  edit,
  cancel: () => draw(true),
  saveitem: (id) =>
    save('edit', { id, value: $('#value').value, text: $('#value').value, title: $('#label')?.value }),
  flag: (id) => save('flag', { id }),
  pin: (id) => save('pin', { id }),
  remove: (id) => {
    if (confirm('删除这条提取事实？关联的记载也会撤回，原件不变。')) return save('remove', { id })
  },
  expand: () => {
    expanded = !expanded
    draw(true)
    if (expanded)
      $('.body').scrollTop +=
        $('.fold').getBoundingClientRect().top - $('.body').getBoundingClientRect().top - 10
  },
  confirm: confirmFacts,
  line: (id) => {
    const s = d.spans.find((x) => x.id === id)
    locate(s)
    $('.inspector footer').outerHTML = ocrFooter()
  },
  correct: (id) => {
    actions.line(id)
    const s = d.spans.find((x) => x.id === id),
      el = all('.lineText').find((x) => x.dataset.id === id)
    el.innerHTML = `<div class="inline"><textarea id="correction" rows="3" maxlength="6000">${esc(s.text)}</textarea>
  <div class="line">${btn('cancel', '取消') + btn('fix:' + id, '保存修订', 'solid')}</div></div>`
    $('#correction').focus()
  },
  blank: (n) => {
    turn(+n)
    dialog(
      '补录文字',
      '<textarea id="correction" rows="6" maxlength="6000"></textarea>',
      btn('fix', '保存修订', 'solid'),
    )
  },
  fix: (id) =>
    save('ocr', id ? { lines: { [id]: $('#correction').value } } : { new: $('#correction').value }),
  saveocr: () =>
    save('ocr', { confirm: true }, () => {
      draw(true)
      toast('本页文字已核对')
    }),
  scope: (i) => {
    allNotes = !!+i
    draw(true)
  },
  note: () => compose('note'),
  add: () => compose('fact'),
  comment: () => compose('comment'),
  underline: () => storeMark({ ...selection, type: 'underline' }),
  highlight: () => storeMark({ ...selection, type: 'highlight' }),
  editmark: (id) => compose(findMark(id).type, findMark(id)),
  mark: (id) => {
    if (tab !== 2) {
      tab = 2
      draw(true)
    }
    const mark = findMark(id)
    locate(mark)
    $('.memo.on')?.scrollIntoView({ block: 'nearest' })
  },
  delmark: (id) => {
    if (confirm('同时删除这条笔记和原件上的标记？')) return storeMark({ id, remove: true })
  },
  goto: (id, mid) => {
    if (d.id !== id) {
      select(byId(id))
      tab = 2
      allNotes = true
      draw()
    }
    locate(findMark(mid))
    $('.memo.on')?.scrollIntoView({ block: 'nearest' })
  },
  savememo: () => {
    const text = $('#memo').value
    if (pending.type === 'fact')
      return save('add', { ...pending, text, title: $('#name').value }, () => {
        clearSelection()
        tab = 0
        draw()
        $('.entry:last-of-type')?.scrollIntoView({ block: 'nearest' })
      })
    return storeMark({ ...pending, text })
  },
})
document.addEventListener('input', (e) => {
  if (e.target.id !== 'q') return
  let count = 0
  for (const el of all('.lineText')) {
    el.hidden = !el.textContent.toLowerCase().includes(e.target.value.trim().toLowerCase())
    if (!el.hidden) count++
  }
  $('#noresult').hidden = !!count
})
document.addEventListener('mouseup', (e) => {
  const el = e.target.closest('.lineText')
  if (!el || !e.target.closest('.prose')) return
  const sel = window.getSelection()
  if (!sel || !sel.rangeCount || !sel.toString().trim()) return
  const rect = sel.getRangeAt(0).getBoundingClientRect()
  if (!rect.width && !rect.height) return
  const s = d.spans.find((x) => x.id === el.dataset.id)
  if (!s) return
  locate(s)
  popup({ page, box: s.box, quote: sel.toString().slice(0, 6000) }, rect)
})
document.addEventListener('click', async (e) => {
  const inMore = e.target.closest('details.top-more')
  if (inMore && e.target.closest('a, [data-do]')) inMore.open = false
  const b = e.target.closest('[data-do]')
  if (!b || submitting) return
  const [action, ...args] = b.dataset.do.split(':')
  if (action === 'line' && selection) return
  if (isEvEditDirty() && action === 'dldeliv') {
    toast('请先保存或取消证据组修订，再导出。')
    return
  }
  if (isEvEditDirty() && action !== 'saveev') {
    const scrollTop = modal.scrollTop
    if (!confirmDiscardEvEdit()) {
      restoreEvEditFocus(null, scrollTop)
      return
    }
  }
  if ($('.inline') && !['saveitem', 'fix', 'cancel', 'plus', 'minus', 'fit', 'rotate'].includes(action)) {
    if (!confirm('放弃本次未保存的修改？')) return
    draw(true)
  }
  submitting = true
  try {
    await actions[action](...args)
  } catch (err) {
    toast(err.message)
  } finally {
    submitting = false
  }
})
let issueCaseId = ''
let issueData = null
let issueTab = 'table'
let issueFilter = 'all'
let covLayerFilter = 'all'
let issueScrollTop = 0
let issueRefStore = []
let issuePreview = emptyIssuePreview()

function issueRefKey(ref) {
  if (!ref || !ref.doc) return ''
  return JSON.stringify([
    ref.doc, ref.page ?? 0, ref.item, ref.ref_id, ref.id, ref.sids, ref.regions, ref.quote, ref.label,
  ])
}

function issueEffectivePage(ref) {
  const targetDoc = byId(ref.doc)
  const totalPages = (targetDoc && targetDoc.pages) || ref.total_pages || 1
  const basePg = ref.page || 0
  const offset = issuePreview.level === 4 ? issuePreview.pageOffset || 0 : 0
  return Math.max(0, Math.min(totalPages - 1, basePg + offset))
}

function regIssueRef(ref) {
  const idx = issueRefStore.length
  issueRefStore.push(ref)
  return idx
}

function emptyIssuePreview(clearedNotice = '') {
  return { mode: 'empty', refIdx: -1, refKey: '', level: 1, pageOffset: 0, pairKey: '', txId: '', clearedNotice }
}

function renderIssuePreviewHtml() {
  if (!issueData) return '<div class="issue-empty">加载争点核验数据中…</div>'
  if (issuePreview.mode === 'dedup') {
    const pair = (issueData.dedup_pairs || []).find((p) => p.pair_key === issuePreview.pairKey)
    if (!pair) return '<div class="issue-empty">未找到该疑似重复凭证对。</div>'
    const vs = pair.voucher_details || []
    const cards = vs
      .map((v, i) => {
        const refIdx = regIssueRef(v.source_ref)
        return `<div class="dedup-card">
          <div class="line"><strong>凭证 ${i + 1} · ${esc(v.doc_title)}</strong><span class="pill">${esc(v.doc)} P${v.page + 1}</span></div>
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
    return `<div class="issue-drawer">
      <div class="line"><h4>双凭证并排对账（${pair.match_strength === 'strong' ? '强匹配·同参考号' : '弱匹配·同日同额'}）</h4><span class="pill">${esc(pair.status)}</span></div>
      <p class="hint">${esc(pair.reason)}</p>
      <div class="dedup-grid">${cards}</div>
      <label class="small-lbl">核对说明（仅留存本地审计流水）<input id="dedupReason" placeholder="例如：同流水号一笔款 / 银行分两笔入账" value="${esc(pair.decision_reason || '')}"></label>
      <div class="line wrap">
        ${btn('pairdec:' + pair.pair_key + ':same_tx', '确认为同一笔交易（只计一次）', 'solid tiny')}
        ${btn('pairdec:' + pair.pair_key + ':separate_tx', '确认为两笔独立交易', 'outline tiny')}
        ${btn('pairdec:' + pair.pair_key + ':pending', '信息不足，保留待核', 'plain tiny')}
      </div>
    </div>`
  }
  if (issuePreview.mode === 'alloc') {
    const tx = (issueData.transactions || []).find((t) => t.transaction_id === issuePreview.txId)
    if (!tx) return '<div class="issue-empty">未找到该笔交易记录。</div>'
    const curAllocs = (issueData.allocations || []).filter((a) => a.transaction_id === tx.transaction_id)
    const obOpts = (issueData.obligations || [])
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
    issuePreview.mode === 'source' && issuePreview.refIdx >= 0 ? issueRefStore[issuePreview.refIdx] : null
  const refValid = Boolean(ref && ref.doc && (!issuePreview.refKey || issueRefKey(ref) === issuePreview.refKey))
  if (!refValid) {
    return `<div class="issue-empty">
      ${issuePreview.clearedNotice ? `<div class="warn">${esc(issuePreview.clearedNotice)}</div>` : ''}
      <h4>原图 4 级渐进核验台</h4>
      <p>点击左侧表格任意「支持来源」「反证／限定」或「核对疑似同笔」，即可在不丢失左表滚动位置与筛选的前提下就地展开：</p>
      <ol>
        <li><b>L1 带上下文切片</b>（默认）：自动聚焦目标区域并保留表头/聊天前后轮次</li>
        <li><b>L2 完整段落 / 表格行 / 聊天轮次</b>：放大展示整段原文</li>
        <li><b>L3 整页原图</b>：全页视图叠高亮框</li>
        <li><b>L4 原件前后页</b>：就地翻看上下页并可一键跳转精修 OCR</li>
      </ol>
    </div>`
  }
  const lv = issuePreview.level || 1
  const targetDoc = byId(ref.doc)
  const totalPages = (targetDoc && targetDoc.pages) || ref.total_pages || 1
  const curPg = issueEffectivePage(ref)
  const rot = targetDoc && targetDoc.refs?.[curPg] ? pageRotation(targetDoc, curPg) : 0
  const imgUrl = `/api/${c.id}/page/${encodeURIComponent(ref.doc)}/${curPg}?v=${c.version}`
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
    [1, 'L1 上下文切片'],
    [2, 'L2 完整段落'],
    [3, 'L3 整页'],
    [4, 'L4 前后页'],
  ]
    .map(([k, lbl]) => btn('issuelv:' + k, lbl, lv === k ? 'solid tiny' : 'outline tiny'))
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
      ${btn('issuejump:' + issuePreview.refIdx, '跳回主阅卷页精修 OCR', 'outline tiny')}
    </div>
  </div>`
}

function fitIssuePreview() {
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

function bindIssuePreviewImg() {
  const img = $('#issuePreviewPane .viewer-frame img')
  if (!img) return
  if (img.complete && img.naturalWidth) fitIssuePreview()
  else img.onload = fitIssuePreview
}

function refreshIssuePreviewOnly() {
  const pane = $('#issuePreviewPane')
  if (pane) {
    pane.innerHTML = renderIssuePreviewHtml()
    bindIssuePreviewImg()
  }
}

function issuesModalFooter() {
  return (
    btn('dldraft', '导出买卖合同《起诉状初稿》(.docx)', 'solid tiny') +
    btn('dldeliv:evidence', '导出《证据目录》(.docx)', 'outline tiny') +
    btn('dldeliv:client_checklist', '导出《委托人补证清单》(.docx)', 'outline tiny')
  )
}

function renderIssuesModal(opts = {}) {
  issueRefStore = []
  if (!issueData) return '<p>正在加载争点核验表…</p>'
  const sum = issueData.summary || {}
  const lsum = issueData.ledger_summary || {}
  const cov = issueData.coverage || { layers: {}, queue_summary: {}, exceptions: [] }
  const estDraft = c.deliverables?.export_status?.draft
  const visiblePairKeys = new Set()
  const visibleTxIds = new Set()

  const tabsHtml = `<div class="f-tabs">
    ${btn('issuetab:table', `争点核验表（${sum.total_rows || 0}）`, issueTab === 'table' ? 'solid tiny' : 'outline tiny')}
    ${btn('issuetab:exceptions', `统一异常队列（${sum.coverage_exceptions || 0}${sum.coverage_stale ? ' · 过期 ' + sum.coverage_stale : ''}）`, issueTab === 'exceptions' ? 'solid tiny' : 'outline tiny')}
  </div>`

  const ledgerStrip = `<div class="ledger-strip">
    <span>已确认净实付：<b>${esc(lsum.confirmed_net_paid_yuan || '0.00')}</b></span>
    <span>已分配：<b>${esc(lsum.total_allocated_yuan || '0.00')} 元</b></span>
    <span>未归属：<b>${esc(lsum.total_unallocated_yuan || '0.00')} 元</b></span>
    <span>隔离单方自述：<b>${esc(lsum.stmt_only_claimed_yuan || '0.00')} 元</b></span>
    ${
      lsum.duplicate_candidates_pending
        ? `<span class="badge-warn">待裁决疑似重复凭证：${lsum.duplicate_candidates_pending} 组</span>`
        : '<span class="badge-ok">重复凭证已清零</span>'
    }
  </div>`

  let leftHtml = ''
  if (issueTab === 'table') {
    const filterBtns = [
      ['all', '全部争点'],
      ...(issueData.issues || []).map((g) => [g.issue_id, `${g.issue_id} ${g.title} (${g.row_count})`]),
    ]
      .map(([k, lbl]) => btn('issueflt:' + k, lbl, issueFilter === k ? 'solid tiny' : 'plain tiny'))
      .join('')
    const rows = (issueData.rows || []).filter((r) => issueFilter === 'all' || r.issue_id === issueFilter)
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
              return `<div class="cnt-item warn">${esc(ci.text)} ${btn('issuededup:' + ci.pair_key, '并排对账', 'solid tiny')}</div>`
            }
            const refBtn = ci.source_ref ? ' ' + btn('issueref:' + regIssueRef(ci.source_ref) + ':1', '看原图', 'anchor tiny') : ''
            return `<div class="cnt-item">${esc(ci.text)}${refBtn}</div>`
          })
          .join('')
        const actHtml =
          r.transaction_id && r.direction !== 'refund' && r.status !== 'pending_dedup'
            ? btn('issuealloc:' + r.transaction_id, '分配归属', 'outline tiny')
            : r.pair_key
            ? btn('issuededup:' + r.pair_key, '核对同笔', 'solid tiny')
            : ''
        return `<tr>
          <td data-label="争点"><span class="pill">${esc(r.issue_id)}</span><br><small>${esc(r.issue_title)}</small></td>
          <td data-label="待核命题">${esc(r.proposition)}</td>
          <td data-label="性质"><span class="kind-tag k-${esc(r.fact_kind)}">${esc(NATURE_LABELS[r.fact_kind] || r.fact_kind_label)}</span></td>
          <td data-label="支持来源">${supHtml ? `<div class="sup-list">${supHtml}</div>` : '<small>—</small>'}</td>
          <td data-label="反证／限定">${cntHtml || '<small class="muted">暂无反证/限定</small>'}</td>
          <td data-label="处理状态"><span class="st-tag st-${esc(r.status)}">${esc(r.status_label)}</span>${actHtml ? '<div class="mt4">' + actHtml + '</div>' : ''}</td>
        </tr>`
      })
      .join('')
    leftHtml = `<div class="line wrap issue-filters">${filterBtns}</div>
      <div class="issue-table-wrap">
        <table class="issue-tbl">
          <thead><tr><th>争点</th><th>待核命题</th><th>性质</th><th>支持来源</th><th>反证／限定</th><th>处理状态</th></tr></thead>
          <tbody>${trs || '<tr><td colspan="6">当前筛选下暂无核验行。</td></tr>'}</tbody>
        </table>
      </div>`
  } else {
    const ly = cov.layers || {}
    const layerBar = `<div class="layer-strip">
      <span>L1 材料：${ly.l1_materials?.imported || 0}/${ly.l1_materials?.total || 0}</span>
      <span>L2 可读页：${ly.l2_pages?.readable || 0} · 局部待核：${ly.l2_pages?.partial || 0} · 不可读：${ly.l2_pages?.unreadable || 0}</span>
      <span>L3 区块待核/失败：${(ly.l3_regions?.pending || 0) + (ly.l3_regions?.failed || 0)}</span>
      <span>L4 限定语告警：${ly.l4_refs?.qualify || 0}</span>
      <span>L5 待核：${ly.l5_review?.open || 0} · 过期：${ly.l5_review?.stale || 0}</span>
    </div>`
    const qs = cov.queue_summary || {}
    const covFltBtns = [
      ['all', `全部 (${qs.active_total || 0})`],
      ['structural', `硬盲区·结构 (${qs.structural_total || 0})`],
      ['heuristic', `启发式线索 (${qs.heuristic_total || 0})`],
    ]
      .map(([k, lbl]) => btn('covflt:' + k, lbl, covLayerFilter === k ? 'solid tiny' : 'plain tiny'))
      .join('')
    const filteredExcs = (cov.exceptions || []).filter(
      (ex) => covLayerFilter === 'all' || ex.source_layer === covLayerFilter,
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
        const layerBadge =
          ex.source_layer === 'structural'
            ? '<span class="st-tag st-pending_dedup">硬盲区</span>'
            : '<span class="st-tag st-pending">启发式线索</span>'
        return `<div class="exc-card ${ex.stale ? 'is-stale' : ''}">
          <div class="line wrap">
            ${layerBadge}
            <span class="pill">${esc(ex.kind)}</span>
            ${ex.stale ? '<span class="badge-warn">原处置已过期·需复核</span>' : ''}
            <strong>${esc(ex.title)}</strong>
          </div>
          <p>${esc(ex.detail)}</p>
          <div class="line wrap">
            ${btn('issueref:' + refIdx + ':1', '展开原图核查', 'outline tiny')}
            ${btn('covact:' + ex.key + ':confirm_irrelevant', '确认无关（填理由）', 'plain tiny')}
            ${btn('covact:' + ex.key + ':keep_pending', '暂留待核', 'plain tiny')}
          </div>
        </div>`
      })
      .join('')
    leftHtml =
      layerBar +
      `<div class="line wrap issue-filters">${covFltBtns}</div>` +
      (cards || '<p class="hint">当前筛选下异常队列已清空。</p>')
  }

  // 筛选或刷新会改变数组下标，只按原来源重新定位。
  if (issuePreview.mode === 'source') {
    const matchedIdx = issuePreview.refKey
      ? issueRefStore.findIndex((r) => issueRefKey(r) === issuePreview.refKey)
      : -1
    if (matchedIdx >= 0) {
      issuePreview.refIdx = matchedIdx
      issuePreview.clearedNotice = ''
    } else {
      issuePreview = emptyIssuePreview('当前筛选或队列已变更，原预览来源不在当前列表中，请从左侧重新选择来源查看原图。')
    }
  } else if (issuePreview.mode === 'dedup') {
    const exists = (issueData.dedup_pairs || []).some((p) => p.pair_key === issuePreview.pairKey)
    const inView = !opts.viewChanged || (issueTab === 'table' && visiblePairKeys.has(issuePreview.pairKey))
    if (!exists || !inView) {
      issuePreview = emptyIssuePreview('当前筛选或队列已变更，原对账凭证不在当前列表中，请从左侧重新选择。')
    }
  } else if (issuePreview.mode === 'alloc') {
    const exists = (issueData.transactions || []).some((t) => t.transaction_id === issuePreview.txId)
    const inView = !opts.viewChanged || (issueTab === 'table' && visibleTxIds.has(issuePreview.txId))
    if (!exists || !inView) {
      issuePreview = emptyIssuePreview('当前筛选或队列已变更，原款项分配记录不在当前列表中，请从左侧重新选择。')
    }
  }

  return `${renderExportBannerFor(estDraft, '买卖合同《起诉状初稿》')}
    ${tabsHtml}
    ${ledgerStrip}
    <div class="issue-split">
      <div id="issueLeftPane" class="issue-left">${leftHtml}</div>
      <div id="issuePreviewPane" class="issue-right">${renderIssuePreviewHtml()}</div>
    </div>`
}

async function openIssuesModal(keepScroll = false, opts = {}) {
  const origin = c
  const dialogAtRequest = activeModal
  const prevPane = $('#issueLeftPane')
  const prevScroll = keepScroll && prevPane ? prevPane.scrollTop : 0
  let nextData
  try {
    nextData = await api(c.id + '/issues')
  } catch (err) {
    if (err && err.status === 404) {
      throw new Error('争点核验暂不可用，请确认案件仍存在，并重启本机服务后重试')
    }
    throw err
  }
  if (origin !== c || activeModal !== dialogAtRequest) return
  issueData = nextData
  if (opts.nextTab !== undefined) issueTab = opts.nextTab
  if (opts.nextFilter !== undefined) issueFilter = opts.nextFilter
  if (opts.nextCovFilter !== undefined) covLayerFilter = opts.nextCovFilter
  if (opts.resetPreview) issuePreview = emptyIssuePreview()
  if (keepScroll) issueScrollTop = prevScroll
  dialog(`争点与对账（${esc(issueData.cause_template)}）`, renderIssuesModal(opts), issuesModalFooter(), 'issues')
  modal.classList.add('audit', 'wide-modal', 'issues-modal')
  const newPane = $('#issueLeftPane')
  if (newPane && keepScroll) newPane.scrollTop = issueScrollTop
  bindIssuePreviewImg()
}

Object.assign(actions, {
  issues: async () => {
    await openIssuesModal(false, { resetPreview: true })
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
    const ref = issueRefStore[+idx]
    if (!ref) return
    const prev = $('#issueLeftPane')
    if (prev) issueScrollTop = prev.scrollTop
    issuePreview = {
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
    issuePreview.level = +lv || 1
    if (issuePreview.level < 4) issuePreview.pageOffset = 0
    refreshIssuePreviewOnly()
  },
  issuepg: (delta) => {
    const ref = issuePreview.mode === 'source' ? issueRefStore[issuePreview.refIdx] : null
    if (!ref) return
    const targetDoc = byId(ref.doc)
    const totalPages = (targetDoc && targetDoc.pages) || ref.total_pages || 1
    const basePg = ref.page || 0
    const nextPg = Math.max(0, Math.min(totalPages - 1, basePg + (issuePreview.pageOffset || 0) + (+delta || 0)))
    issuePreview.pageOffset = nextPg - basePg
    refreshIssuePreviewOnly()
  },
  issuejump: (idx) => {
    const ref = issueRefStore[+idx]
    if (!ref || !ref.doc) return
    if (issuePreview.mode === 'source' && issuePreview.refKey && issueRefKey(ref) !== issuePreview.refKey) return
    const targetDoc = byId(ref.doc)
    if (!targetDoc) return
    const basePg = ref.page || 0
    const curPg = issueEffectivePage(ref)
    const isSamePg = curPg === basePg
    close()
    select(targetDoc, curPg)
    tab = 1
    let matchedSpan = null
    if (isSamePg) {
      const pageSpans = (targetDoc.spans || []).filter((s) => s.page === curPg)
      if (ref.sids && ref.sids.length) {
        matchedSpan = pageSpans.find((s) => ref.sids.includes(s.id)) || null
      }
      if (ref.regions && ref.regions.length) {
        focus = { page: curPg, regions: ref.regions, ...(matchedSpan ? { id: matchedSpan.id } : {}) }
      } else if (matchedSpan) {
        focus = matchedSpan
      }
    } else {
      focus = null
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
  issuededup: (pk) => {
    const prev = $('#issueLeftPane')
    if (prev) issueScrollTop = prev.scrollTop
    issuePreview = { mode: 'dedup', refIdx: -1, refKey: '', level: 1, pageOffset: 0, pairKey: pk, txId: '', clearedNotice: '' }
    refreshIssuePreviewOnly()
  },
  issuealloc: (tid) => {
    const prev = $('#issueLeftPane')
    if (prev) issueScrollTop = prev.scrollTop
    issuePreview = { mode: 'alloc', refIdx: -1, refKey: '', level: 1, pageOffset: 0, pairKey: '', txId: tid, clearedNotice: '' }
    refreshIssuePreviewOnly()
  },
  pairdec: async (pk, dec) => {
    const reason = $('#dedupReason')?.value.trim() || ''
    await api(c.id + '/ledger', JSON.stringify({ op: 'pair_decision', pair_key: pk, decision: dec, reason }))
    c = await api(c.id)
    d = byId(d.id) || c.docs[0]
    await openIssuesModal(true)
    toast(dec === 'same_tx' ? '已归并为同一笔交易，金额只计一次' : dec === 'separate_tx' ? '已确认为两笔独立交易' : '已保留待核')
  },
  savealloc: async (tid) => {
    const oid = $('#allocOb')?.value || ''
    const amt = $('#allocAmt')?.value || ''
    const note = $('#allocNote')?.value.trim() || ''
    await api(c.id + '/ledger', JSON.stringify({ op: 'set_allocation', transaction_id: tid, obligation_id: oid, amount: amt, note }))
    c = await api(c.id)
    d = byId(d.id) || c.docs[0]
    await openIssuesModal(true)
    toast('款项归属分配已保存并通过总额守恒校验')
  },
  rmalloc: async (tid, oid) => {
    await api(c.id + '/ledger', JSON.stringify({ op: 'remove_allocation', transaction_id: tid, obligation_id: oid }))
    c = await api(c.id)
    d = byId(d.id) || c.docs[0]
    await openIssuesModal(true)
    toast('已移除该笔合同分配')
  },
  addob: async () => {
    const title = $('#newObTitle')?.value.trim() || ''
    const amt = $('#newObAmt')?.value || ''
    if (!title || !amt) return toast('请填写合同/订单名称与约定金额')
    await api(c.id + '/ledger', JSON.stringify({ op: 'add_obligation', title, amount: amt }))
    c = await api(c.id)
    d = byId(d.id) || c.docs[0]
    await openIssuesModal(true)
    toast('已新增合同/订单义务，可用于跨合同款项拆分')
  },
  covact: async (key, action) => {
    let reason = ''
    if (action === 'confirm_irrelevant') {
      reason = prompt('请填写确认无关的简要理由（必填，防误销账）：') || ''
      if (!reason.trim()) return toast('未填写理由，已取消操作')
    }
    await api(c.id + '/coverage', JSON.stringify({ key, action, reason }))
    c = await api(c.id)
    d = byId(d.id) || c.docs[0]
    await openIssuesModal(true)
    toast(action === 'confirm_irrelevant' ? '已记录确认无关并留痕（底层 OCR 变动将自动标过期）' : '已标记暂留待核')
  },
  dldraft: () => {
    const a = document.createElement('a')
    a.href = `/api/${c.id}/draft/export/docx?v=${c.version}`
    a.download = ''
    document.body.append(a)
    a.click()
    a.remove()
    scheduleExportRefresh(800)
  },
})
window.onhashchange = () => {
  if (isEvEditDirty()) {
    const activeEl = document.activeElement
    const scrollTop = modal.scrollTop
    if (!confirmDiscardEvEdit()) {
      history.replaceState(null, '', lastHash || '#')
      restoreEvEditFocus(activeEl, scrollTop)
      return
    }
    clearEvEditState()
  }
  lastHash = location.hash
  route().catch((e) => toast(e.message))
}
window.onbeforeunload = (e) => {
  if ($('.inline') || files.length || $('#memo') || isEvEditDirty()) {
    e.preventDefault()
    e.returnValue = true
  }
}
restoreJobs()
route().catch((e) => {
  toast(e.message)
  location.hash = 'cases'
})
