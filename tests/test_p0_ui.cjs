// P0 前端交互验收测试：重整差异对比（版本提示 + 人工成果核算 + 原图定位 + 处置）、待核侧栏与争点三态核验。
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

// 注入合成重整差异、版本提示与未解决人工差异待核项
sample.reprocessed_from = { id: 'b'.repeat(32), version: 1, name: '合成原案' }
sample.source_live_status = {
  source_exists: true,
  base_version: 1,
  current_version: 2,
  version_changed: true,
  sidecars_changed: false,
  changed_sidecars: [],
  changed: true,
  notice: '基于 v1，原卷现为 v2，已保留两版且未自动合并',
}
sample.reorg_manual_review = [
  {
    review_id: 'REV-MO-0001',
    op_id: 'MO-0001',
    op_type: 'item_edit',
    op_label: '摘录修订',
    status: 'invalidated',
    doc: 'E01',
    doc_title: sample.docs[0].title,
    page: 0,
    item_id: sample.docs[0].items?.[0]?.id || '',
    source_ref: 'E01/P1',
    regions: [[0.1, 0.12, 0.6, 0.04]],
    source_anchor: { sids: [sample.docs[0].spans[0].id], boxes: [[0.1, 0.12, 0.6, 0.04]] },
    old_title: '合同总价(人工)',
    old_value: '10000元(旧人工值)',
    new_value: '10001元(新识别值)',
    reason: '底层原文内容已变化',
    resolved: false,
  },
]
sample.reorg_diff = {
  source_id: 'b'.repeat(32),
  source_name: '合成原案',
  source_version: 1,
  source_version_at_finish: 2,
  source_changed_during_run: true,
  version_notice: '基于 v1，原卷现为 v2，已保留两版且未自动合并',
  use_ai: false,
  model_name: '仅规则(未调用AI)',
  elapsed_sec: 0.12,
  summary: '人工操作 2 项（沿用 1，失效待核 1）',
  metrics: [{ label: '提取事实总条数', before: 2, after: 2, delta: '0' }],
  doc_changes: [],
  doc_changes_total: 0,
  manual_report: {
    accounting_ok: true,
    totals: { input: 2, kept: 1, invalidated: 1, unmatched: 0 },
    categories: [
      { op_type: 'doc_title', label: '材料改名', input: 1, kept: 1, invalidated: 0, unmatched: 0 },
      { op_type: 'item_edit', label: '摘录修订', input: 1, kept: 0, invalidated: 1, unmatched: 0 },
    ],
    kept: [{ op_id: 'MO-0000', op_label: '材料改名', doc: 'E01', doc_title: sample.docs[0].title, old_value: sample.docs[0].title }],
    invalidated: [sample.reorg_manual_review[0]],
    unmatched: [],
  },
}

// 模拟争点首行处于「已定位，未人工核对」
const targetRow = issues.rows.find((r) => r.fact_kind !== 'stmt_only' && r.fact_kind !== 'est') || issues.rows[0]
targetRow.status = 'located'
targetRow.status_label = '已定位，未人工核对'
targetRow.source_verified = false
targetRow.lawyer_adopted = false
issues.summary.located_unverified_rows = 1
issues.summary.source_verified_rows = 0
issues.summary.adopted_rows = 0

async function mock(route) {
  const req = route.request()
  const u = new URL(req.url())
  const k = u.pathname
  if (u.origin !== origin) return route.abort()
  if (req.method() === 'POST' && k === apiPrefix + '/reading') {
    const body = JSON.parse(req.postData() || '{}')
    if (body.op === 'resolve_reorg_review') {
      const hit = sample.reorg_manual_review.find((r) => r.review_id === body.review_id)
      if (hit) {
        hit.resolved = true
        hit.resolution = body.action
      }
      sample.version += 1
      return route.fulfill({ json: sample })
    }
  }
  if (req.method() === 'POST' && k === apiPrefix + '/coverage') {
    const body = JSON.parse(req.postData() || '{}')
    if (body.op === 'row_verify') {
      const r = issues.rows.find((x) => x.row_id === body.row_id)
      if (r && body.stage === 'source_verified') {
        r.status = 'source_verified'
        r.status_label = '已核对原文'
        r.source_verified = true
        issues.summary.located_unverified_rows = 0
        issues.summary.source_verified_rows = 1
      } else if (r && body.stage === 'adopted') {
        r.status = 'adopted'
        r.status_label = '律师采信'
        r.source_verified = true
        r.lawyer_adopted = true
        issues.summary.source_verified_rows = 0
        issues.summary.adopted_rows = 1
      }
      return route.fulfill({ json: sample.coverage || {} })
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
  if (k === apiPrefix + '/issues') return route.fulfill({ json: issues })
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

  // 1) 直达 /diff：校验版本提示 + 人工成果保护核算 + 旧值/新值 + 定位原图
  await p.goto(origin + '/#' + sample.id + '/diff')
  await p.locator('.diff-manual-box').waitFor()
  const modalText = await p.locator('dialog[open]').innerText()
  assert.ok(modalText.includes('基于 v1，原卷现为 v2'), '应展示原卷版本变动提示')
  assert.ok(modalText.includes('人工成果保护核算'), '应展示人工成果核算表')
  assert.ok(modalText.includes('10000元(旧人工值)') && modalText.includes('10001元(新识别值)'), '应并排展示旧值与新值')
  assert.ok(modalText.includes('底层原文内容已变化'), '应说明失效原因')

  // 点击定位原图，跳回阅卷并显示原图高亮框
  await p.locator('[data-do^="jumpdiffrev:"]').first().click()
  await p.locator('#point .point').first().waitFor()

  // 2) 打开全局待核侧栏：应展示重整人工差异待核，并可就地处置
  await p.locator('[data-do="togglepending"]').first().click()
  await p.locator('#pending-drawer-wrap').waitFor()
  const drawerTextBefore = await p.locator('#pending-drawer-wrap').innerText()
  assert.ok(drawerTextBefore.includes('重整人工差异待核'), '待核侧栏应单列重整差异待核')
  await p.locator('[data-do^="pdreorg:"][data-do$=":keep_new"]').first().click()
  await p.waitForFunction(() => !document.querySelector('#pending-drawer-wrap')?.innerText.includes('重整人工差异待核'))
  await p.locator('[data-do="closepending"]').first().click()

  // 3) 切换「争点」：校验未人工核对显示「已定位，未人工核对」，支持依次标记「已核对原文」与「律师采信」
  await p.locator('[data-do="issues"]').first().click()
  await p.locator('.issue-tbl').waitFor()
  const issueTxt0 = await p.locator('#workspace-issues').innerText()
  assert.ok(issueTxt0.includes('已定位，未人工核对'), '未经人工核对不得显示已核')
  assert.ok(issueTxt0.includes('已定位未核 1'), '汇总条应准确展示已定位未核计数')

  const rowEnc = encodeURIComponent(targetRow.row_id)
  await p.locator(`[data-do="rowver:${rowEnc}:source_verified"]`).click()
  await p.waitForFunction(() => document.querySelector('#workspace-issues')?.innerText.includes('已核对原文 1'))

  await p.locator(`[data-do="rowver:${rowEnc}:adopted"]`).click()
  await p.waitForFunction(() => document.querySelector('#workspace-issues')?.innerText.includes('律师采信 1'))

  // 4) 窄屏零横向溢出抽检
  for (const w of [1440, 1024, 390]) {
    await p.setViewportSize({ width: w, height: 800 })
    const overflow = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth)
    assert.equal(overflow, 0, w + 'px 争点页出现横向溢出')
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
    console.log('PASS P0 前端 UI 交互验收通过（重整版本提示、人工核算表、旧新值定位原图、待核侧栏处置、争点三态核验）')
  } finally {
    await browser.close()
  }
}

main().catch((err) => {
  console.error(err)
  process.exitCode = 1
})
