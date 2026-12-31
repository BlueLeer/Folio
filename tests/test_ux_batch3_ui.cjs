// 第三批 UI 验收测试（Playwright 离线合成夹具）：
// 1) 有案卷时根路径默认进「全部案件」，显示「继续阅卷」、实际修改时间、上次位置与补证三态；空库默认进「新建案件」；
// 2) 一次点击回到上次阅读的材料、页码与检视栏（原文）；
// 3) 在争点/待核中点击「加入补证」，编辑对客问句，给委托人页复制仅含待补问句且不含内部理由；空清单不显示复制按钮。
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

let listMode = 'nonempty'
let currentSample = JSON.parse(JSON.stringify(sample))
// 初始清空 client_checklist 验证空清单隐藏复制按钮
currentSample.deliverables.client_checklist.questions = []
currentSample.deliverables.internal.client_questions = []

async function mock(route) {
  const req = route.request()
  const u = new URL(req.url())
  const k = u.pathname
  if (u.origin !== origin) return route.abort()
  if (req.method() === 'POST' && k === api + '/deliverables') {
    const body = JSON.parse(req.postData() || '{}')
    if (body.op === 'add_gap') {
      const q = {
        key: 'Q-CUSTOM-TEST1',
        priority: 'normal',
        category: body.category || '补证事项',
        question: body.question,
        why: body.why || '',
        targets: body.targets || [],
        status: 'pending',
        done: false,
        linked_docs: [],
        custom: true,
      }
      currentSample.deliverables.internal.client_questions.push(q)
      currentSample.deliverables.client_checklist.questions.push({
        key: q.key,
        priority: q.priority,
        category: q.category,
        question: q.question,
        status: q.status,
        done: false,
        custom: true,
      })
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
  if (k === '/api/list') {
    if (listMode === 'empty') return route.fulfill({ json: [] })
    return route.fulfill({
      json: [
        {
          id: sample.id,
          name: sample.display_name,
          count: sample.docs.length,
          total_count: sample.docs.length,
          ignored: 0,
          checked: 0,
          pending_items: 2,
          supplements: { pending: 1, received: 1, verified: 0 },
          next_doc_id: 'E01',
          next_doc_title: '供货合同C1',
          version: currentSample.version,
          demo: false,
          time: '12-30 18:00',
          updated_at: '12-30 18:00',
          created: '12-29 20:05',
        },
      ],
    })
  }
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

  // 1) 空库启动根路径 → 默认进入「新建案件」
  listMode = 'empty'
  await p.goto(origin + '/')
  await p.locator('.create h1').waitFor()
  assert.equal((await p.locator('.create h1').textContent()).trim(), '新建案件')

  // 2) 先打开案卷翻到第 2 页并切到「原文」tab（记录续办位置）
  listMode = 'nonempty'
  await p.goto(origin + '/#' + sample.id)
  await p.locator('[data-do="next"]').waitFor()
  await act('next')
  await act('tab:1')
  await p.locator('.inspector .body.ocr').waitFor()

  // 3) 重新访问根路径 → 默认进「全部案件」（仅 1 个新建案件按钮），显示「继续阅卷」、实际修改时间、上次位置与补证三态
  await p.goto(origin + '/')
  await p.locator('.library h1').waitFor()
  assert.equal(await p.locator('[data-do="create"]').count(), 1, '主页不应有重复的新建案件按钮')
  const rowText = await p.locator('.case-row.is-recent').textContent()
  assert.ok(rowText.includes('继续阅卷'), '首行应有继续阅卷')
  assert.ok(rowText.includes('最近修改 12-30 18:00'), '应显示实际修改时间')
  assert.ok(rowText.includes('第 2 页（原文）'), '应显示上次阅卷位置')
  assert.ok(rowText.includes('待补 1') && rowText.includes('已收到 1'), '应显示补证三态')

  // 4) 一次点击回到上次阅读位置（第 2 页 + 原文 tab）
  await p.locator('.case-row.is-recent a.case-link').click()
  await p.locator('.inspector .body.ocr').waitFor()
  assert.ok((await p.locator('.pager span').textContent()).includes('2 / 2'), '应直接恢复到第 2 页')

  // 5) 空补证清单不显示复制按钮
  await act('deliverables')
  await act('delivtab:client')
  assert.equal(await p.locator('[data-do="copygaps"]').count(), 0, '空清单不应显示复制按钮')

  // 6) 在争点中就地「加入补证」，编辑对客问句，然后到「给委托人」检查按钮文字与剪贴板隔离
  await act('issues')
  await p.locator('[data-do^="quickgap:issue:"]').first().click()
  await p.locator('#qgQuestion').waitFor()
  await p.locator('#qgWhy').fill('INTERNAL_SECRET_WHY_5566')
  await p.locator('#qgQuestion').fill('请补充清晰签收原件照片。')
  await act('savequickgap')
  await p.locator('#workspace-issues:not([hidden]) #issueLeftPane').waitFor()

  // 模拟剪贴板并验证复制内容零内部理由
  await p.evaluate(() => {
    window.__copied = ''
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: async (t) => { window.__copied = t } },
    })
  })
  await act('deliverables')
  await act('delivtab:client')
  const copyBtnText = await p.locator('[data-do="copygaps"]').textContent()
  assert.equal(copyBtnText.trim(), '复制 1 条待补事项')
  await act('copygaps')
  const copied = await p.evaluate(() => window.__copied)
  assert.ok(copied.includes('请补充清晰签收原件照片。'))
  assert.ok(!copied.includes('INTERNAL_SECRET_WHY_5566'), '剪贴板绝不得泄漏内部理由')

  assert.deepEqual(errors, [])
}

async function main() {
  const channel = process.env.BROWSER_CHANNEL || (fs.existsSync(chromium.executablePath()) ? undefined : 'chrome')
  const browser = await chromium.launch({ channel, headless: true })
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' })
    await context.route('**/*', mock)
    await test(await context.newPage())
    console.log('PASS 第三批 UI 全部验收测试通过（空库新建/有案进列表、单新建按钮、一键续办恢复页码与Tab、就地补证与对客剪贴板零泄漏）')
  } finally {
    await browser.close()
  }
}
main().catch((err) => {
  console.error(err)
  process.exitCode = 1
})
