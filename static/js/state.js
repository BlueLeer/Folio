/** 应用全局共享状态（S）、派生选择器与动作注册表（actions）。 */

export const S = {
  c: undefined,
  d: undefined,
  page: 0,
  tab: 0,
  expanded: false,
  allNotes: false,
  focus: null,
  zoom: 100,
  rotation: 0,
  selection: null,
  unpacked: new Set(),
  files: [],
  timer: undefined,
  submitting: false,
  collapsed: new Set(),
  pending: null,
  orgMode: false,
  orgSelected: new Set(),
  orgLastPicked: null,
  dirQuery: '',
  dirFilter: 'all',
  ignoredCollapsed: true,
  dragDocIds: null,
  movePop: null,
  mergeDraft: null,
  manageDraft: null,
  orgPlan: null,
  orgEngine: 'rules',
  orgDesensitize: true,
  orgAuthorized: false,
  expandedOrgMerges: new Set(),
  orgChecks: new Map(),
  orgChecksPlanId: '',
  undoAction: null,
  workspace: 'reading',
  activeModal: null,
  evEditBaseline: null,
  lastEvEditFocus: null,
  lastHash: location.hash,
  caseList: [],
  jobPollTimer: null,
  showFactPins: 'auto',
  factLinks: [],
  decisionTargets: [],
  factsTab: 'threads',
  tlGroupBy: 'time',
  delivTab: 'external',
  editingEvDoc: '',
  showLedger: false,
  outboundPreview: null,
  cliEngines: [],
  selectedCliEngine: '',
  cliDesensitize: true,
  cliIncremental: false,
  cliAuthorized: false,
  pendingDrawerOpen: false,
  pendingNav: null,
  returnContext: null,
  caseQuery: '',
  pendingLinkGapKey: '',
  quickGapDraft: null,
  editingGapKey: '',
  issueCaseId: '',
  issueData: null,
  issueTab: 'table',
  issueFilter: 'all',
  covLayerFilter: 'all',
  issueScrollTop: 0,
  issueRefStore: [],
  focusedIssueRowId: '',
  auditGapDraft: null,
  issuePreview: { mode: 'empty', refIdx: -1, refKey: '', level: 1, pageOffset: 0, pairKey: '', txId: '', clearedNotice: '' },
}

export const activeDocs = () => S.c.docs.filter((x) => !x.ignored)

export const ignoredDocs = () => S.c.docs.filter((x) => x.ignored)

export const ordered = () => S.c.groups.flatMap((g) => S.c.docs.filter((x) => !x.ignored && x.category === g))

export const done = (x) => !x.ignored && x.checked && x.items.every((i) => i.status === 'confirmed')

export function docProgress(x) {
  if (!x || x.ignored) {
    return {
      keyTotal: 0,
      keyDoneCount: 0,
      pendingKey: 0,
      otherTotal: 0,
      pendingOther: 0,
      unresolved: 0,
      keyDone: false,
      fullDone: false,
      hasRisk: false,
      state: 'ignored',
    }
  }
  const items = x.items || []
  const keyItems = items.filter((i) => i.key)
  const otherItems = items.filter((i) => !i.key)
  const keyDoneCount = keyItems.filter((i) => i.status === 'confirmed').length
  const pendingKey = keyItems.filter((i) => i.status === 'pending' && !i.verify && !i.recheck).length
  const pendingOther = otherItems.filter((i) => i.status !== 'confirmed').length
  const unresolved = items.filter((i) => i.verify || i.status === 'doubtful' || i.recheck).length
  const keyDone = keyItems.length > 0 && keyItems.every((i) => i.status === 'confirmed')
  const fullDone = done(x)
  const hasRisk = unresolved > 0 || Boolean((x.warnings || []).length)
  const state = fullDone ? 'full' : keyDone && pendingOther > 0 ? 'key_only' : 'pending'
  return {
    keyTotal: keyItems.length,
    keyDoneCount,
    pendingKey,
    otherTotal: otherItems.length,
    pendingOther,
    unresolved,
    keyDone,
    fullDone,
    hasRisk,
    state,
  }
}

export const byId = (id) => S.c.docs.find((x) => x.id === id)

export const item = (id) => S.d.items.find((x) => x.id === id)

export const field = (i) => S.c.records.find((r) => r.id === i.rid)

export const findMark = (id) => S.c.docs.flatMap((x) => x.marks).find((x) => x.id === id)

export const currentPage = () => S.d.spans.filter((s) => s.page === S.page)

export const actions = {}

export const trackedJobs = new Map()

export function pageRotation(doc, n) {
  return doc.turns?.[doc.refs[n].join('/')] ?? doc.rotation ?? 0
}

export function saveResumePoint(cid, doc, page = 0, tab = 0) {
  if (!cid || !doc?.id) return
  try {
    const pg = Math.max(0, Number(page) || 0)
    const ref = Array.isArray(doc.refs?.[pg]) && doc.refs[pg].length >= 2 ? [String(doc.refs[pg][0]), Number(doc.refs[pg][1])] : null
    localStorage.setItem(
      'folio:resume:' + cid,
      JSON.stringify({
        docId: doc.id,
        docTitle: doc.title || doc.id,
        page: pg,
        src: ref,
        tab: [0, 1, 2].includes(Number(tab)) ? Number(tab) : 0,
        at: Date.now(),
      }),
    )
  } catch {}
}

export function loadResumePoint(cid) {
  if (!cid) return null
  try {
    const raw = localStorage.getItem('folio:resume:' + cid)
    if (!raw) return null
    const obj = JSON.parse(raw)
    if (!obj || typeof obj !== 'object' || !obj.docId) return null
    return obj
  } catch {
    return null
  }
}
