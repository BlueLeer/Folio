// P1 前端交互验收测试：劳动争议解除专项争点视图、默认收起对账、四态缺口槽位、改归争点/撤销、不适用与从争点直接加入补证。
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { execFileSync } = require('node:child_process')
const { createRequire } = require('node:module')
const { chromium } = createRequire(__filename)('playwright')

const { sample, issues } = JSON.parse(
  execFileSync(
    process.env.PYTHON || '.venv/bin/python',
    ['-B', path.join(__dirname, 'reader_ui_fixture.py')],
    { encoding: 'utf8' },
  ),
)

const origin = 'https://folio.invalid'
const apiPrefix = '/api/' + sample.id
const ui = path.resolve(process.env.READER_STATIC || 'static')

// 构造劳动合同解除专项争点合成态
sample.cause = '劳动争议'
sample.party_role = '劳动者'
sample.cause_subtype = '解除争议'
sample.issue_template = 'labor_termination'
sample.cause_confirmed = true
sample.cause_profile = {
  cause: '劳动争议',
  party_role: '劳动者',
  cause_subtype: '解除争议',
  issue_template: 'labor_termination',
  active_template_id: 'labor_termination',
  confirmed: true,
  is_sales_cause: false,
  is_labor_cause: true,
  sales_draft_allowed: false,
  labor_termination_enabled: true,
  draft_supported: false,
  draft_support_note: '劳动争议当前暂未开放专用仲裁申请书/起诉状 Word 初稿，请优先导出《证据目录》《内部核验底稿》与《委托人补证清单》。',
  default_show_ledger: false,
  display_label: '劳动争议 · 解除争议（劳动者）',
}

const laborRows = [
  {
    row_id: 'ROW-FACT-F01',
    issue_id: 'L-01',
    issue_title: '解除理由与送达程序',
    proposition: '公司发出解除劳动合同通知书',
    fact_kind: 'occ',
    fact_kind_label: '客观记载',
    amount_role: 'claimed',
    amount_role_label: '主张金额',
    support_refs: issues.rows[0].support_refs,
    counter_items: [],
    status: 'located',
    status_label: '已定位，未人工核对',
    source_verified: false,
    lawyer_adopted: false,
    manual_issue_override: false,
    ref_issue_ids: [],
    counter_checked_none: false,
  },
  {
    row_id: 'ROW-FACT-F02',
    issue_id: 'L-03',
    issue_title: '指称违纪与离岗事实核验',
    proposition: '经理要求去服务大厅取件并盖章',
    fact_kind: 'stmt_only',
    fact_kind_label: '单方陈述',
    amount_role: '',
    amount_role_label: '',
    support_refs: issues.rows[0].support_refs,
    counter_items: [],
    status: 'stmt_only',
    status_label: '单方陈述待补证',
    source_verified: false,
    lawyer_adopted: false,
    manual_issue_override: false,
    ref_issue_ids: [],
    counter_checked_none: false,
  },
]

const laborIssues = {
  ...issues,
  catalog_source: 'labor_termination',
  cause_template: '劳动争议 · 解除争议（劳动者）',
  cause_profile: sample.cause_profile,
  has_financial_data: false,
  default_show_ledger: false,
  summary: {
    total_rows: 2,
    located_unverified_rows: 1,
    source_verified_rows: 0,
    adopted_rows: 0,
    human_verified_rows: 0,
    verified_rows: 0,
    pending_rows: 2,
    pending_duplicates: 0,
    coverage_exceptions: 0,
    coverage_stale: 0,
  },
  rows: laborRows,
  issues: [
    {
      issue_id: 'L-01',
      title: '解除理由与送达程序',
      summary: '核对解除通知、送达及通知工会程序',
      default_gap_question: '请补充解除通知原件与送达签收记录。',
      not_applicable: false,
      na_reason: '',
      gap_status: 'located_pending',
      gap_label: '已有材料待核',
      workflow_cues: [],
      row_count: 1,
      referenced_rows: [],
      rows: [laborRows[0]],
    },
    {
      issue_id: 'L-02',
      title: '规章制度依据与民主公示',
      summary: '核对规章制度文本、民主程序及签收公示',
      default_gap_question: '请补充公司援引的规章制度文本及签收公示凭证。',
      not_applicable: false,
      na_reason: '',
      gap_status: 'missing',
      gap_label: '未见材料',
      workflow_cues: [],
      row_count: 0,
      referenced_rows: [],
      rows: [],
    },
    {
      issue_id: 'L-03',
      title: '指称违纪与离岗事实核验',
      summary: '核对违纪与离岗时段及同日工作履行',
      default_gap_question: '请补充争议时段的工作沟通及成果。',
      not_applicable: false,
      na_reason: '',
      gap_status: 'stmt_only',
      gap_label: '仅单方陈述',
      workflow_cues: ['有工作沟通，外出授权待补'],
      row_count: 1,
      referenced_rows: [],
      rows: [laborRows[1]],
    },
    {
      issue_id: 'L-04',
      title: '外出授权与请假审批',
      summary: '核对争议时段的外勤审批或主管派工指令',
      default_gap_question: '请补充争议时段的外勤审批或主管外出授权凭证。',
      not_applicable: false,
      na_reason: '',
      gap_status: 'missing',
      gap_label: '未见材料',
      workflow_cues: [],
      row_count: 0,
      referenced_rows: [],
      rows: [],
    },
    {
      issue_id: 'L-05',
      title: '调岗降薪与报酬核算',
      summary: '核对调岗降薪与工资发放标准',
      default_gap_question: '请补充银行工资流水与调岗异议记录。',
      not_applicable: false,
      na_reason: '',
      gap_status: 'missing',
      gap_label: '未见材料',
      workflow_cues: [],
      row_count: 0,
      referenced_rows: [],
      rows: [],
    },
  ],
}

let addedGaps = []

async function mock(route) {
  const req = route.request()
  const u = new URL(req.url())
  const k = u.pathname
  if (u.origin !== origin) return route.abort()

  if (req.method() === 'POST' && k === apiPrefix + '/coverage') {
    const body = JSON.parse(req.postData() || '{}')
    if (body.op === 'reassign_issue') {
      const r = laborIssues.rows.find((x) => x.row_id === body.row_id)
      if (r) {
        if (body.action === 'revert') {
          r.issue_id = 'L-03'
          r.issue_title = '指称违纪与离岗事实核验'
          r.manual_issue_override = false
          r.ref_issue_ids = []
        } else {
          const g = laborIssues.issues.find((x) => x.issue_id === body.issue_id)
          r.issue_id = body.issue_id
          r.issue_title = g ? g.title : body.issue_id
          r.manual_issue_override = true
          r.ref_issue_ids = body.ref_issue_ids || []
        }
      }
      return route.fulfill({ json: sample.coverage || {} })
    }
    if (body.op === 'issue_slot_na') {
      const g = laborIssues.issues.find((x) => x.issue_id === body.issue_id)
      if (g) {
        g.not_applicable = Boolean(body.na)
        g.na_reason = body.reason || ''
        g.gap_status = body.na ? 'not_applicable' : 'missing'
        g.gap_label = body.na ? '不适用' : '未见材料'
      }
      return route.fulfill({ json: sample.coverage || {} })
    }
  }
  if (req.method() === 'POST' && k === apiPrefix + '/deliverables') {
    const body = JSON.parse(req.postData() || '{}')
    if (body.op === 'add_gap') {
      addedGaps.push(body)
      sample.version += 1
      return route.fulfill({ json: sample })
    }
  }
  if (req.method() !== 'GET') return route.abort()
  if (k === '/') return route.fulfill({ path: path.join(ui, 'index.html') })
  if (k.startsWith('/static/')) {
    const rel = k.slice('/static/'.length)
    const target = path.resolve(ui, rel)
    if (target.startsWith(ui + path.sep) && fs.existsSync(target) && fs.statSync(target).isFile())
      return route.fulfill({ path: target })
  }
  if (k === '/api/jobs') return route.fulfill({ json: [] })
  if (k === apiPrefix) return route.fulfill({ json: sample })
  if (k === apiPrefix + '/issues') return route.fulfill({ json: laborIssues })
  if (k.startsWith(apiPrefix + '/page/')) {
    return route.fulfill({
      contentType: 'image/svg+xml',
      body: '<svg xmlns="http://www.w3.org/2000/svg" width="850" height="1100"><rect width="100%" height="100%" fill="white"/></svg>',
    })
  }
  return route.abort()
}

async function run(p) {
  const errors = []
  p.on('pageerror', (err) => errors.push(err.message))
  p.setDefaultTimeout(5000)

  await p.goto(origin + '/#' + sample.id)
  await p.locator('[data-do="issues"]').first().click()
  await p.locator('.issue-gap-details').waitFor()

  // 1) 默认收起款项对账 + 顶部缺口默认折叠为轻摘要条（但仍直观露出外勤授权待补提示）+ 展示文书支持说明
  assert.equal(await p.locator('.ledger-strip').count(), 0, '劳动解除视图默认应收起款项对账条')
  assert.equal(await p.locator('.issue-gap-details[open]').count(), 0, '全部争点视图下缺口槽位默认应折叠为摘要条以减少视觉负担')
  const txt = await p.locator('#workspace-issues').innerText()
  assert.ok(txt.includes('暂未开放专用仲裁申请书/起诉状 Word 初稿'), '应明确提示暂未开放专用文书')
  assert.ok(txt.includes('有工作沟通，外出授权待补'), '折叠摘要条也应直观露出外勤授权待补提示')
  assert.ok(txt.includes('未见材料') && txt.includes('仅单方陈述'), '应分开展示缺口状态')
  assert.ok(txt.includes('主张金额'), '涉金额事实应标明主张/实付/试算口径')

  // 手动点击「打开款项对账」可按需展开
  await p.locator('[data-do="toggleledger"]').click()
  await p.locator('.ledger-strip').waitFor()
  await p.locator('[data-do="toggleledger"]').click()

  // 2) 展开要件缺口摘要条，直接从争点槽位 L-04 点击「加入补证」，校验携带 matter_key='L-04'
  await p.locator('.issue-gap-summary').click()
  await p.locator('[data-do="quickgap:slot:L-04"]').click()
  await p.locator('#qgQuestion').waitFor()
  await p.locator('[data-do="savequickgap"]').click()
  await p.waitForFunction(() => !document.querySelector('#qgQuestion'))
  assert.equal(addedGaps.length, 1)
  assert.equal(addedGaps[0].matter_key, 'L-04')

  // 3) 打开行内「···」菜单点击「改归争点」将 F02 改归到 L-04 并引用 L-03，校验「人工改归」与「撤销改归」
  const f02Enc = encodeURIComponent('ROW-FACT-F02')
  const f02RowLoc = p.locator('.issue-tbl tbody tr', { hasText: '经理要求去服务大厅取件并盖章' })
  await f02RowLoc.locator('.row-more > summary').click()
  await p.locator(`[data-do="reassignopen:${f02Enc}"]`).click()
  await p.locator('#reassignPrimary').selectOption('L-04')
  await p.locator('.reassign-ref-chk[value="L-03"]').check()
  await p.locator(`[data-do="reassignsave:${f02Enc}"]`).click()
  await p.waitForFunction(() => document.querySelector('#workspace-issues')?.innerText.includes('人工改归'))
  await f02RowLoc.locator('.row-more > summary').click()
  await p.locator(`[data-do="reassignundo:${f02Enc}"]`).click()
  await p.waitForFunction(() => !document.querySelector('#workspace-issues')?.innerText.includes('人工改归'))

  // 4) 展开缺口条将槽位 L-05 标为「不适用」并填写理由
  if ((await p.locator('.issue-gap-details[open]').count()) === 0) {
    await p.locator('.issue-gap-summary').click()
  }
  await p.locator('[data-do="slotna:L-05:1"]').click()
  await p.locator('#qs-alert-dialog[open] input').fill('本案不涉及调岗降薪')
  await p.locator('#qs-alert-dialog[open] [data-qs-ok]').click()
  await p.waitForFunction(() => {
    const det = document.querySelector('.issue-gap-details')
    return det && det.textContent.includes('不适用理由：本案不涉及调岗降薪')
  })

  // 5) 零横向溢出检查
  for (const w of [1440, 1024, 390]) {
    await p.setViewportSize({ width: w, height: 800 })
    const overflow = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth)
    assert.equal(overflow, 0, w + 'px 劳动解除争点页横向溢出')
  }

  assert.deepEqual(errors, [])
}

async function main() {
  const channel = process.env.BROWSER_CHANNEL || (fs.existsSync(chromium.executablePath()) ? undefined : 'chrome')
  const browser = await chromium.launch({ channel, headless: true })
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' })
    await context.route('**/*', mock)
    await run(await context.newPage())
    console.log('PASS P1 前端 UI 交互验收通过（劳动解除专项缺口、默认收起对账、槽位直加补证、人工改归/撤销与不适用）')
  } finally {
    await browser.close()
  }
}

main().catch((err) => {
  console.error(err)
  process.exitCode = 1
})
