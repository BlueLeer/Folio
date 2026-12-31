// 前端多目标原图跳转与去 E 编号交互验收（100% 合成离线 mock，零外部请求、不接触真实案卷）
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { execFileSync } = require('node:child_process')
const { createRequire } = require('node:module')
const { chromium } = createRequire(__filename)('playwright')

const { sample } = JSON.parse(
  execFileSync(process.env.PYTHON || '.venv/bin/python', ['-B', path.join(__dirname, 'reader_ui_fixture.py')], {
    encoding: 'utf8',
  }),
)

const origin = 'https://folio.invalid'
const ui = path.resolve(process.env.READER_STATIC || 'static')
const baseDoc = sample.docs[0]
const makeDoc = (id, title, category, pages, texts, refs, spans, items) => ({
  ...JSON.parse(JSON.stringify(baseDoc)),
  id,
  title,
  category,
  pages,
  refs,
  text: texts,
  spans,
  items,
  marks: [],
  warnings: [],
  checked: false,
  ignored: false,
})

sample.groups = ['合同材料', '通知与函件', '沟通记录']
sample.sources = [
  { id: 'SRC_A', filename: '劳动合同.pdf', pages: 2, sha: 'sha-a' },
  { id: 'SRC_B', filename: '岗位调整通知书.pdf', pages: 1, sha: 'sha-b' },
  ...Array.from({ length: 5 }, (_, k) => ({ id: `SRC_C${k}`, filename: `微信沟通记录${k + 1}.png`, pages: 1, sha: `sha-c${k}` })),
]
sample.docs = [
  makeDoc(
    'E72',
    '劳动合同',
    '合同材料',
    2,
    ['封面', '税前基本工资 12000 元/月'],
    [
      ['SRC_A', 0],
      ['SRC_A', 1],
    ],
    [{ id: 'S72-1', page: 1, text: '税前基本工资 12000 元/月', box: [0.1, 0.3, 0.8, 0.36] }],
    [{ id: 'I72-0', title: '封面', text: '封面', page: 0, key: true, status: 'pending' }],
  ),
  makeDoc(
    'E83',
    '岗位调整通知书',
    '通知与函件',
    1,
    ['薪酬标准为 6000 元/月'],
    [['SRC_B', 0]],
    [{ id: 'S83-0', page: 0, text: '薪酬标准为 6000 元/月', box: [0.1, 0.4, 0.8, 0.46] }],
    [{ id: 'I83-0', title: '薪资条款', text: '薪酬标准为 6000 元/月', page: 0, key: true, status: 'pending' }],
  ),
  ...Array.from({ length: 5 }, (_, k) =>
    makeDoc(
      `E9${k}`,
      `微信沟通记录${k + 1}`,
      '沟通记录',
      1,
      [`4月${k + 2}日 工作安排`],
      [[`SRC_C${k}`, 0]],
      [{ id: `SC-${k}`, page: 0, text: `4月${k + 2}日 工作安排`, box: [0.1, 0.2, 0.6, 0.26] }],
      [{ id: `IC-${k}`, title: '沟通记录', text: `4月${k + 2}日 工作安排`, page: 0, key: true, status: 'pending' }],
    ),
  ),
]
sample.checks = []
sample.decision_view = { targets: [] }
sample.coverage.exceptions = []
sample.ledger.duplicate_candidates = []
sample.deliverables.internal.audit_items = [
  {
    id: 'AUD-SAL-1',
    rule_id: 'salary_standard_delta',
    topic: '薪资标准差异待核',
    text: '《劳动合同》（合同约定）记载“税前基本工资12000元/月”，《岗位调整通知书》（单方通知）记载“薪酬标准为6000元/月”。',
    state: 'pending',
    audit_kind: 'reminder',
    is_conflict: true,
    fingerprint: 'fp-sal-1',
    targets: [
      { doc: 'E72', page: 1, title: '劳动合同', item: '', sids: ['S72-1'], src: ['SRC_A', 1], role: '合同约定', precision: 'span' },
      { doc: 'E83', page: 0, title: '岗位调整通知书', item: 'I83-0', sids: ['S83-0'], src: ['SRC_B', 0], role: '单方通知', precision: 'item' },
    ],
  },
  {
    id: 'AUD-CHAT-6',
    rule_id: 'period_chat_overlap',
    topic: '同期沟通记录线索 · 岗位调整通知书',
    text: '《岗位调整通知书》涉及期间，卷内共有 5 份微信截图落在该期间内。',
    state: 'pending',
    audit_kind: 'reminder',
    is_conflict: true,
    fingerprint: 'fp-chat-6',
    targets: [
      { doc: 'E83', page: 0, title: '岗位调整通知书', item: 'I83-0', src: ['SRC_B', 0], role: '期间主文书' },
      ...Array.from({ length: 5 }, (_, k) => ({
        doc: `E9${k}`,
        page: 0,
        title: `微信沟通记录${k + 1}`,
        item: `IC-${k}`,
        src: [`SRC_C${k}`, 0],
        role: '同期沟通',
      })),
    ],
  },
]

const api = '/api/' + sample.id

async function mock(route) {
  const req = route.request()
  const u = new URL(req.url())
  const k = u.pathname
  if (req.method() !== 'GET' || u.origin !== origin) return route.abort()
  if (k === '/') return route.fulfill({ path: path.join(ui, 'index.html') })
  if (k.startsWith('/static/')) {
    const rel = k.slice('/static/'.length)
    const target = path.resolve(ui, rel)
    if (target.startsWith(ui + path.sep) && fs.existsSync(target) && fs.statSync(target).isFile()) {
      return route.fulfill({ path: target })
    }
  }
  if (k === '/api/jobs' || k === '/api/list') return route.fulfill({ json: [] })
  if (k === api) return route.fulfill({ json: sample })
  if (k.startsWith(api + '/page/')) {
    return route.fulfill({
      contentType: 'image/svg+xml',
      body: '<svg xmlns="http://www.w3.org/2000/svg" width="850" height="1100"><rect width="100%" height="100%" fill="white"/></svg>',
    })
  }
  return route.abort()
}

async function main() {
  const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'chrome', headless: true })
  try {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 820 } })
    const page = await ctx.newPage()
    page.setDefaultTimeout(8000)
    const errors = []
    page.on('pageerror', (e) => {
      errors.push(e.message)
      console.error('PAGEERROR:', e.message)
    })
    page.on('console', (m) => {
      if (m.type() === 'error') console.error('CONSOLE:', m.text())
    })
    await page.route('**/*', mock)

    await page.goto(`${origin}/#${sample.id}`)
    await page.locator('[data-do="togglepending"]').waitFor()
    await page.click('[data-do="togglepending"]')
    await page.waitForSelector('#pending-drawer-wrap')

    // 1) 待核侧栏正文与芯片中不应出现 E72 / E83 内部编号
    const drawerText = await page.textContent('#pending-drawer-wrap')
    assert(!drawerText.includes('E72') && !drawerText.includes('E83'), `Unexpected E-code in drawer: ${drawerText}`)

    // 2) 薪资卡片有两个直达原件芯片，点击芯片1跳到劳动合同第2页，点击芯片2跳到岗位调整通知书第1页，且宽屏侧栏不关闭
    const salChips = page.locator('#pending-drawer-wrap .pd-card').first().locator('.pd-tg-chip')
    assert.strictEqual(await salChips.count(), 2, 'Salary card should render 2 direct target chips')

    await salChips.nth(0).click()
    await page.waitForTimeout(150)
    assert(await page.isVisible('#pending-drawer-wrap'), 'Drawer should remain open on wide screen')
    assert(await salChips.nth(0).evaluate((el) => el.classList.contains('is-active')), 'Chip 0 should be active')
    const head1 = await page.textContent('.viewer .strip')
    assert(head1.includes('劳动合同') && head1.includes('2 / 2'), `Expected 劳动合同 page 2/2, got: ${head1}`)

    await salChips.nth(1).click()
    await page.waitForTimeout(150)
    assert(await salChips.nth(1).evaluate((el) => el.classList.contains('is-active')), 'Chip 1 should be active')
    assert(!(await salChips.nth(0).evaluate((el) => el.classList.contains('is-active'))), 'Chip 0 should no longer be active')
    const head2 = await page.textContent('.viewer .strip')
    assert(head2.includes('岗位调整通知书'), `Expected 岗位调整通知书, got: ${head2}`)

    // 3) 6目标卡片应默认展示4枚芯片 + "+2 处" 展开后可点击第6个目标
    const chatCard = page.locator('#pending-drawer-wrap .pd-card').nth(1)
    await chatCard.locator('.pd-tg-more summary').click()
    const allChatChips = chatCard.locator('.pd-tg-chip')
    assert.strictEqual(await allChatChips.count(), 6, '6-target card should expose all 6 targets')
    await allChatChips.nth(5).click()
    await page.waitForTimeout(150)
    const head6 = await page.textContent('.viewer .strip')
    assert(head6.includes('微信沟通记录5'), `Expected 微信沟通记录5, got: ${head6}`)

    // 4) 关闭侧栏后，顶部同组对照切换条「下一处」可循环切换
    await page.click('[data-do="closepending"]')
    await page.waitForSelector('.return-ctx-bar.is-nav-group')
    await page.click('.return-ctx-bar.is-nav-group button:has-text("下一处")')
    await page.waitForTimeout(150)
    const headCycle = await page.textContent('.viewer .strip')
    assert(headCycle.includes('岗位调整通知书'), `Expected cycle back to 岗位调整通知书, got: ${headCycle}`)

    assert.strictEqual(errors.length, 0, `Page errors: ${errors.join('; ')}`)
    console.log('PASS 多目标原图直达芯片、展开全部6出处、无内部E编号及顶栏切换验收通过')
  } finally {
    await browser.close()
  }
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})
