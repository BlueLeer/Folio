// 在 MVP 根目录运行 node test_reader_ui.cjs。使用项目或 NODE_PATH 中的 playwright。
// 可用 PYTHON、READER_STATIC、BROWSER_CHANNEL 指定解释器、静态资源目录和浏览器。
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { execFileSync } = require('node:child_process')
const { createRequire } = require('node:module')
const { chromium } = createRequire(path.resolve('test_reader_ui.cjs'))('playwright')

const { sample, issues } = JSON.parse(execFileSync(
  process.env.PYTHON || '.venv/bin/python',
  ['-B', path.join(__dirname, 'reader_ui_fixture.py')],
  { encoding: 'utf8' },
))
const origin = 'https://folio.invalid'
const api = '/api/' + sample.id
const ui = path.resolve(process.env.READER_STATIC || 'static')
// 让翻页控件旁同时出现标注开关，复现中等窗口下点击被遮挡的条件。
const line = sample.docs[0].spans[0]
sample.docs[0].items.push({
  id: 'C1', title: '合同价款', key: true, text: line.text, page: 0,
  box: line.box, sids: [line.id], status: 'pending',
})

async function mock(route) {
  const req = route.request()
  const u = new URL(req.url())
  const k = u.pathname
  if (req.method() !== 'GET' || u.origin !== origin) return route.abort()
  if (k === '/') return route.fulfill({ path: path.join(ui, 'index.html') })
  if (['/static/reader.js', '/static/reader.css', '/static/logo.svg'].includes(k))
    return route.fulfill({ path: path.join(ui, path.basename(k)) })
  if (k === '/api/jobs') return route.fulfill({ json: [] })
  if (k === api) return route.fulfill({ json: sample })
  if (k === api + '/issues') return route.fulfill({ json: issues })
  if (k.startsWith(api + '/page/')) {
    const [id, page] = k.slice((api + '/page/').length).split('/')
    if (sample.docs.some(d => d.id === id && Number(page) >= 0 && Number(page) < d.pages))
      return route.fulfill({ contentType: 'image/svg+xml',
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="850" height="1100"><rect width="100%" height="100%" fill="white"/></svg>' })
  }
  return route.abort() // 无请求透传，禁止访问本地服务和外部网络
}

async function test(p) {
  const errors = []
  p.on('pageerror', err => errors.push(err.message))
  p.setDefaultTimeout(5000)
  const act = key => p.locator('[data-do="' + key + '"]').first().click()
  const firstRef = () => p.locator('#issueLeftPane [data-do^="issueref:"]').first().click()
  const preview = '#issuePreviewPane img'
  const source = api + '/page/E01/0'
  async function image(selector, url) {
    await p.waitForFunction(([sel, url]) => {
      const img = document.querySelector(sel)
      return img?.complete && img.naturalWidth && new URL(img.src).pathname === url &&
        (sel !== '.sheet img' || !!img.parentElement.style.width)
    }, [selector, url])
  }
  async function filter(key) {
    await act('issueflt:' + key)
    const count = issues.rows.filter(r => key === 'all' || r.issue_id === key).length
    await p.waitForFunction(n => document.querySelectorAll('.issue-tbl tbody tr').length === n, count)
  }

  await p.goto(origin + '/#' + sample.id)
  await p.locator('[data-do="togglepins"]').waitFor()
  for (const width of [1440, 1280, 1161, 1024, 900, 390]) {
    await p.setViewportSize({ width, height: 800 })
    const layout = await p.evaluate(() => {
      const rect = s => document.querySelector(s).getBoundingClientRect()
      const b = rect('[data-do="next"]')
      const hit = document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2)
      return {
        action: hit?.closest('button')?.dataset.do,
        overflow: document.documentElement.scrollWidth - innerWidth,
        title: rect('.caseTitle').width,
      }
    })
    assert.equal(layout.action, 'next', width + 'px 下一页被遮挡')
    assert.equal(layout.overflow, 0, width + 'px 页面横向溢出')
    assert.ok(layout.title > 0, width + 'px 未显示案名')
  }
  await p.setViewportSize({ width: 1440, height: 900 })
  await act('issues')
  await firstRef()
  await image(preview, source)
  await p.locator('.issue-hl').first().waitFor()
  await filter('I-03')
  const images = await p.locator(preview).evaluateAll(els => els.map(el => new URL(el.src).pathname))
  assert.ok(images.length === 0 || (images.length === 1 && images[0] === source), '筛选后错换来源')
  await filter('all')

  // 邻页跳转不应套用首页的框。返回原页时应保留有效高亮。
  for (const page of [1, 0]) {
    await firstRef()
    await image(preview, source)
    await act('issuelv:4')
    await act('issuepg:1')
    if (page === 0) await act('issuepg:-1')
    const url = api + '/page/E01/' + page
    await image(preview, url)
    await p.locator('[data-do^="issuejump:"]').click()
    await image('.sheet img', url)
    await p.locator('.inspector .body.ocr').waitFor()
    if (page === 0) await p.locator('#point .point').first().waitFor()
    assert.equal(await p.locator('#point .point').count() > 0, page === 0, '原图高亮与页码不符')
    await act('issues')
  }

  await filter('I-03')
  await firstRef()
  const selected = new URL(await p.locator(preview).getAttribute('src'), origin).pathname
  assert.notEqual(selected, source, '选择新来源后未更新原图')
  // 截获页面发起的下载动作，无需下载文件或写入导出侧车。
  await p.evaluate(() => {
    document.addEventListener('click', event => {
      if (!event.target.matches('a[download]')) return
      event.preventDefault()
      document.body.dataset.exportPath = event.target.pathname
    }, true)
  })
  await act('dldeliv:evidence')
  assert.equal(await p.locator('body').getAttribute('data-export-path'), api + '/deliverables/export/evidence')
  await p.waitForTimeout(1000) // 覆盖导出后 600–800ms 延迟更新，防止只在点击瞬间通过
  assert.ok(await p.locator('dialog[open] #issueLeftPane').isVisible(), '导出替换了争点窗口')
  assert.equal(await p.locator('.issue-tbl tbody tr').count(), issues.rows.filter(r => r.issue_id === 'I-03').length)
  await image(preview, selected)
  await act('close')

  await act('deliverables')
  await p.locator('[data-do^="editev:"]').first().click()
  const draft = '合成测试未保存的证明事项'
  const field = p.locator('#evPurpose')
  await field.fill(draft)
  for (const leave of [() => act('delivtab:internal'), () => p.keyboard.press('Escape')]) {
    const confirm = p.waitForEvent('dialog').then(async dialog => {
      await dialog.dismiss()
      assert.equal(dialog.type(), 'confirm', '未询问是否放弃编辑')
    })
    await Promise.all([confirm, leave()])
    await p.locator('#dialog[open] #evPurpose').waitFor()
    assert.equal(await field.inputValue(), draft, '拒绝离开后丢稿')
  }
  assert.deepEqual(errors, [])
}

async function main() {
  const channel = process.env.BROWSER_CHANNEL || (fs.existsSync(chromium.executablePath()) ? undefined : 'chrome')
  const browser = await chromium.launch({ channel, headless: true })
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' })
    await context.route('**/*', mock)
    await test(await context.newPage())
    console.log('PASS 6 种宽度、翻页点击、争点来源、跨页精修、导出视图、证据组草稿')
  } finally {
    await browser.close()
  }
}
main().catch(err => { console.error(err); process.exitCode = 1 })
