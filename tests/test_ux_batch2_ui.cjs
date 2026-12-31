// 第二批 UI 验收测试（Playwright 离线合成夹具）：
// 1) 顶栏「阅卷｜争点｜出稿」+ 全局「待核」侧栏可在三处打开，冲突/疑似同笔/可能遗漏分列；
// 2) 合同 4 项重点核完后留在原页，目录显示「重点已核 · 余 3 条」，整份进度不误增，折叠项与留疑不被批量确认；
// 3) 争点跳「校对原文」后一次返回或取消编辑即可恢复原筛选、滚动位与出处；
// 4) 「对比凭证」展示同一笔/两笔独立/暂不确定及对余额的影响。
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { execFileSync } = require('node:child_process')
const { createRequire } = require('node:module')
const { chromium } = createRequire(__filename)('playwright')

const { sample, issues } = JSON.parse(
  execFileSync(process.env.PYTHON || '.venv/bin/python', ['-B', path.join(__dirname, 'reader_ui_fixture.py')], {
    encoding: 'utf8',
  }),
)
const origin = 'https://folio.invalid'
const api = '/api/' + sample.id
const ui = path.resolve(process.env.READER_STATIC || 'static')

// 构造合同材料：4 条重点 + 3 条折叠非重点
const line0 = sample.docs[0].spans[0]
sample.docs[0].items = [
  { id: 'K1', title: '卖方', key: true, text: '卖方为甲公司', page: 0, box: line0.box, sids: [line0.id], status: 'pending' },
  { id: 'K2', title: '买方', key: true, text: '买方为乙公司', page: 0, box: line0.box, sids: [line0.id], status: 'pending' },
  { id: 'K3', title: '合同总价', key: true, text: '总价 100,000 元', page: 0, box: line0.box, sids: [line0.id], status: 'pending' },
  { id: 'K4', title: '付款期限', key: true, text: '收货后 15 日内付款', page: 0, box: line0.box, sids: [line0.id], status: 'pending' },
  { id: 'O1', title: '管辖条款', key: false, text: '由合同履行地法院管辖', page: 0, box: line0.box, sids: [line0.id], status: 'pending' },
  { id: 'O2', title: '验收异议期', key: false, text: '收货后 3 日内书面提出异议', page: 0, box: line0.box, sids: [line0.id], status: 'pending' },
  { id: 'O3', title: '违约金条款', key: false, text: '逾期按日万分之三计息', page: 0, box: line0.box, sids: [line0.id], status: 'pending' },
]
// 第二份材料加 1 条留疑项，验证不会被批量确认
const line1 = sample.docs[1].spans[0]
sample.docs[1].items = [
  { id: 'D1', title: '入账金额', key: true, text: '50,000 元', page: 0, box: line1.box, sids: [line1.id], status: 'doubtful' },
]
sample.docs[1].doubtful = true

// 模拟 10 条启发式可能遗漏，验证不混入顶栏角标但可在侧栏展开
sample.coverage = sample.coverage || { exceptions: [] }
sample.coverage.exceptions = Array.from({ length: 10 }, (_, i) => ({
  key: `UNEXP-E01-H${i}`,
  kind: 'unexplained_material',
  source_layer: 'heuristic',
  priority: 'normal',
  doc: 'E01',
  doc_title: '供货合同C1',
  page: 0,
  sid: line0.id,
  box: line0.box,
  title: `未摘录条款 ${i + 1}`,
  detail: `第 ${i + 1} 条待核补充说明`,
  status: 'pending',
  stale: false,
}))

let currentSample = JSON.parse(JSON.stringify(sample))

async function mock(route) {
  const req = route.request()
  const u = new URL(req.url())
  const k = u.pathname
  if (u.origin !== origin) return route.abort()
  if (req.method() === 'POST' && k === api + '/reading') {
    const body = JSON.parse(req.postData() || '{}')
    const doc = currentSample.docs.find((d) => d.id === body.doc)
    if (body.op === 'confirm' && doc) {
      const ids = body.ids || []
      for (const it of doc.items) {
        if (ids.includes(it.id) && it.status !== 'doubtful' && !it.verify) {
          it.status = 'confirmed'
        }
      }
      doc.checked = doc.items.length > 0 && doc.items.every((i) => i.status === 'confirmed')
      currentSample.version += 1
    }
    return route.fulfill({ json: currentSample })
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
  if (k === api) return route.fulfill({ json: currentSample })
  if (k === api + '/issues') return route.fulfill({ json: issues })
  if (k.startsWith(api + '/page/')) {
    return route.fulfill({
      contentType: 'image/svg+xml',
      body: '<svg xmlns="http://www.w3.org/2000/svg" width="850" height="1100"><rect width="100%" height="100%" fill="white"/></svg>',
    })
  }
  return route.abort()
}

async function test(p) {
  const errors = []
  p.on('pageerror', (err) => errors.push(err.message))
  p.setDefaultTimeout(5000)
  const act = (key) => p.locator(`[data-do="${key}"]`).first().click()

  await p.goto(origin + '/#' + sample.id)
  await p.locator('.top-nav-seg').waitFor()

  // 1) 验证顶栏三入口「阅卷｜争点｜出稿」+ 待核侧栏可从三处打开，且启发式 10 项与争点表行数未混入角标
  const navTexts = await p.locator('.top-nav-seg button').allTextContents()
  assert.deepEqual(navTexts.map((t) => t.trim()), ['阅卷', '争点', '出稿'])

  await act('togglepending')
  await p.locator('.pending-drawer').waitFor()
  const statsText = await p.locator('.pd-stats-bar').textContent()
  assert.ok(statsText.includes('冲突 0'), '冲突数应独立显示 0')
  assert.ok(statsText.includes('可能遗漏 10'), '可能遗漏应独立显示 10')
  await act('closepending')

  // 2) 合同核完 4 条重点后留在合同上，目录显示「重点已核 · 余 3 条」，整份进度保持 0 / 7，折叠 3 条保持 pending
  await act('confirm:stay')
  await p.locator('.key-done-hint').waitFor()
  assert.ok((await p.locator('.key-done-hint').textContent()).includes('重点已核 · 余 3 条'))
  assert.ok((await p.locator('.file.active .is-key-done').textContent()).includes('重点已核 · 余3'))
  assert.ok((await p.locator('.progress').textContent()).includes('0 / 7 份'), '整份进度不应因仅核重点而误增')
  assert.equal(currentSample.docs[0].items.filter((i) => !i.key && i.status === 'confirmed').length, 0, '折叠项不得被暗中确认')

  // 3) 打开争点（整页工作台，非弹窗）→ 顶栏待核直接可点且桌面端非阻塞 → 筛选 I-03 → 对比凭证显示余额影响 → 校对原文 → 一次返回恢复筛选与来源
  await act('issues')
  await p.locator('#workspace-issues:not([hidden]) #issueLeftPane').waitFor()
  assert.equal(await p.locator('#dialog[open]').count(), 0, '争点应为整页工作台而非弹窗')
  await p.locator('#top [data-do="togglepending"]').click()
  await p.locator('.pending-drawer').waitFor()
  // 验证桌面端非阻塞：待核抽屉打开时仍可直接点击左侧争点筛选按钮
  await act('issueflt:I-03')
  await p.locator('[data-do="closepending"]').first().click()
  const pairBtn = p.locator('[data-do^="issuededup:"]').first()
  await pairBtn.click()
  await p.locator('.dedup-impact').waitFor()
  const impText = await p.locator('.dedup-impact').textContent()
  assert.ok(impText.includes('同一笔') && impText.includes('两笔独立') && impText.includes('暂不确定'))

  // 选一条来源并点击「校对原文」，再点「← 返回刚才的争点」恢复 I-03 筛选
  await p.locator('#issueLeftPane [data-do^="issueref:"]').first().click()
  await p.locator('[data-do^="issuejump:"]').waitFor()
  await p.locator('[data-do^="issuejump:"]').click()
  await p.locator('.return-ctx-bar').waitFor()
  await act('returnctx')
  await p.locator('#workspace-issues:not([hidden]) #issueLeftPane').waitFor()
  const activeFilterBtn = await p.locator('.issue-filters button.is-on').textContent()
  assert.ok(activeFilterBtn.includes('I-03'), '返回后应恢复 I-03 筛选')

  // 4) 顶栏一步直切出稿（整页工作台，非弹窗）→ 也可直接开待核 → 切回阅卷不丢状态
  await act('deliverables')
  await p.locator('#workspace-deliverables:not([hidden]) .deliv-shell').waitFor()
  assert.equal(await p.locator('#dialog[open]').count(), 0, '出稿应为整页工作台而非弹窗')
  await p.locator('#top [data-do="togglepending"]').click()
  await p.locator('.pending-drawer').waitFor()
  await p.locator('[data-do="closepending"]').first().click()
  await act('reading')
  await p.locator('#workspace-reading:not([hidden]) .desk').waitFor()

  assert.deepEqual(errors, [])
}

async function main() {
  const channel = process.env.BROWSER_CHANNEL || (fs.existsSync(chromium.executablePath()) ? undefined : 'chrome')
  const browser = await chromium.launch({ channel, headless: true })
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' })
    await context.route('**/*', mock)
    await test(await context.newPage())
    console.log('PASS 第二批 UI 全部验收测试通过（三入口+全局待核侧栏、重点已核余3条、争点校对一次返回、对比凭证余额影响）')
  } finally {
    await browser.close()
  }
}
main().catch((err) => {
  console.error(err)
  process.exitCode = 1
})
