/** 右栏检视面板：提取事实、识别全文（OCR 修订）与笔记标注。 */

import { $, all, btn, esc, ib, icon } from './dom.js'
import { S, actions, activeDocs, byId, docProgress, done, field, findMark, item, ordered } from './state.js'
import { askConfirm, dialog, toast } from './ui.js'
import { save } from './api.js'
import { clearSelection, draw, locate, select, turn } from './viewer.js'

function compareExcerpt(x) {
  if (!x.edited && !x.verify && !x.recheck && x.status !== 'doubtful') return ''
  const ids = new Set(x.sids?.length ? x.sids : [x.sid].filter(Boolean))
  const lines = (S.d?.spans || []).filter((s) => ids.has(s.id))
  if (!lines.length) return ''
  const readings = lines.map((s) =>
    [...new Set([s.original, s.vision_text, s.alternative, s.text].filter(Boolean))].map(esc).join(' ／ '),
  )
  return `<details class="excerpt-compare"><summary>对照识别文字与摘录</summary>
    <p>识别及修订读数<br>${readings.join('<br>')}</p>
    <p>当前摘录<br>${esc(x.text)}</p>
    ${btn('locate:' + x.id, '定位左侧原图', 'outline tiny')}</details>`
}

export function entry(x, n) {
  const alert = x.status === 'doubtful',
    ok = x.status === 'confirmed'
  const isStmtDoc = S.d?.profile === 'chat' || S.d?.profile === 'sms'
  return `<article class="entry ${S.focus?.id === x.id ? 'on' : ''}" data-id="${x.id}">
 <div class="line"><span class="seq">${String(n + 1).padStart(2, '0')}</span><h3>${esc(x.title)}</h3>${isStmtDoc ? '<span class="f-tag warn">单方陈述</span>' : ''}${alert ? '<em class="gold">待核实</em>' : ok ? `<span class="ok-mark" title="${isStmtDoc ? '已核对原文（不代表采信该说法）' : '已核对原文'}">${icon('check', 15)}</span>` : ''}
 <div class="space"></div><div class="entryTools">${x.boxes ? ib('unpack:' + x.id, 'unpack', '展开逐项修改') : ib('pin:' + x.id, x.key ? 'demote' : 'promote', x.key ? '移至其余摘录' : '提为重点摘录') + ib('flag:' + x.id, alert ? 'doubt_clear' : 'doubt', alert ? '取消待核实' : '标为待核实') + ib('edit:' + x.id, 'edit', '修改摘录') + ib('remove:' + x.id, 'trash', '删除摘录')}</div></div>
 <div class="sentence">${btn('locate:' + x.id, esc(x.text), 'prose')}</div>
 ${compareExcerpt(x)}
 ${x.verify ? '<div class="needs"><small>' + esc(x.verify) + '</small>' + (x.code === 'patient' ? btn('edit:' + x.id, '填写姓名', 'text') : btn('verify:' + x.id, '对照无误', 'text')) + btn('quickgap:item:' + encodeURIComponent(x.id), '加入补证', 'text') + '</div>' : x.status === 'doubtful' ? '<div class="needs"><small>已留疑</small>' + btn('quickgap:item:' + encodeURIComponent(x.id), '加入补证', 'text') + '</div>' : x.edited ? '<small class="manual">人工修订</small> ' : ''}
 ${x.recheck ? '<em class="gold">原文已改，请编辑核实</em>' : ''}
 ${btn('locate:' + x.id, '第 ' + (x.page + 1) + ' 页' + icon('loc', 13), 'source')}
 </article>`
}

export function paragraphs(items) {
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
    if (S.unpacked.has(id)) {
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

function nextUnfinishedDoc() {
  const docs = ordered()
  const k = docs.indexOf(S.d)
  const rest = k >= 0 ? [...docs.slice(k + 1), ...docs.slice(0, k)] : docs
  return (
    rest.find((x) => !done(x) && x.items.some((i) => i.status === 'pending' && i.key)) ||
    rest.find((x) => !done(x)) ||
    null
  )
}

export function returnContextBar() {
  const ctx = S.returnContext
  if (ctx && S.c && ctx.caseId === S.c.id) {
    return `<div class="return-ctx-bar">
      <span>正在核对：${esc(ctx.refLabel || S.d?.title || '')}</span>
      <div class="line">${btn('returnctx', '← 返回刚才的争点', 'solid tiny')}${ib('clearreturnctx', 'close', '收起返回条')}</div>
    </div>`
  }
  const nav = S.pendingNav
  if (nav && S.c && nav.caseId === S.c.id && (nav.targets || []).length >= 2) {
    const total = nav.targets.length
    const curIdx = Math.min(Math.max(0, nav.activeIdx || 0), total - 1)
    const curTg = nav.targets[curIdx]
    const curDoc = curTg?.doc ? byId(curTg.doc) : null
    const curLabel = `${curDoc?.title || curTg?.title || '相关材料'} 第 ${(curTg?.page || 0) + 1} 页`
    return `<div class="return-ctx-bar is-nav-group">
      <span class="truncate">对照查看（${curIdx + 1}/${total}）：<strong>${esc(nav.topic || '')}</strong> · ${esc(curLabel)}</span>
      <div class="line">${btn('pdnavstep:-1', '上一处', 'outline tiny')}${btn('pdnavstep:1', '下一处', 'outline tiny')}${ib('clearpendingnav', 'close', '关闭对照切换条')}</div>
    </div>`
  }
  return ''
}

export function facts() {
  const key = paragraphs(S.d.items.filter((i) => i.key)),
    rest = S.d.items.filter((i) => !i.key)
  const prog = docProgress(S.d)
  const pendingOther = prog.pendingOther
  const visible = S.d.items.filter((x) => S.expanded || x.key)
  const pendingVisible = visible.filter((i) => i.status === 'pending' && !i.verify && !i.recheck).length
  const unresolvedVisible = visible.filter((i) => i.verify || i.status === 'doubtful' || i.recheck).length
  const hasNext = Boolean(nextUnfinishedDoc())
  const keyOnlyDone = !S.expanded && prog.state === 'key_only'

  let footerHint = ''
  let primaryBtn = ''
  let secondaryBtn = ''

  if (prog.fullDone) {
    primaryBtn = hasNext
      ? btn('nextdoc', '下一份' + icon('right', 14), 'solid wide')
      : btn('confirm:stay', icon('check') + '整份已核', 'outline wide', true)
  } else if (keyOnlyDone) {
    footerHint = `<small class="key-done-hint">重点已核 · 余 ${pendingOther} 条</small>`
    primaryBtn = btn('expand', `看剩余 ${pendingOther} 条`, 'solid wide')
    secondaryBtn = hasNext ? btn('nextdoc', '下一份', 'outline') : ''
  } else if (unresolvedVisible && !pendingVisible) {
    footerHint = `<small>${unresolvedVisible} 条待核或留疑，不会随批量确认跳过</small>`
    primaryBtn = hasNext
      ? btn('nextdoc', '保留待核，下一份', 'outline wide')
      : btn('confirm:stay', '仍有待核项', 'outline wide', true)
  } else if (!S.expanded && pendingOther > 0) {
    // 默认「核完重点」留在当前页；提供单次「核重点并继续」（有风险时禁跳）
    const displayKeyCount = key.filter((x) => x.status !== 'confirmed').length || key.length
    footerHint = `<small>核完重点后将留在当前材料；折叠的 ${pendingOther} 条保持未核</small>`
    primaryBtn = btn('confirm:stay', icon('check') + `核完 ${displayKeyCount} 项重点`, 'solid wide')
    if (hasNext && !prog.hasRisk) {
      secondaryBtn = btn('confirm:next', '核重点并继续', 'outline', false, '仅本次跳到下一份，不自动延续')
    } else if (hasNext && prog.hasRisk) {
      secondaryBtn = btn('nextdoc', '保留待核，下一份', 'outline')
    }
  } else {
    if (unresolvedVisible) footerHint = `<small>${unresolvedVisible} 条待核或留疑将保留，其余批量确认</small>`
    primaryBtn = btn('confirm:stay', icon('check') + (pendingVisible ? `确认本份（${pendingVisible} 条）` : '确认本份材料'), 'solid wide')
    if (hasNext && !prog.hasRisk) {
      secondaryBtn = btn('confirm:next', '确认并下一份', 'outline', false, '仅本次跳到下一份')
    }
  }

  const ignoredBanner = S.d.ignored
    ? `<div class="warn bar"><span>本份材料已在目录中忽略（${esc(S.d.ignored_reason || '无实质价值')}），不会计入对外证据目录。</span>${btn('unignore:' + S.d.id, '恢复材料', 'outline tiny')}</div>`
    : ''
  return `${returnContextBar()}<div class="body facts">${ignoredBanner}${S.d.warnings.map((w) => `<div class="warn">${esc(w)}</div>`).join('')}
 <div class="bar heading"><h2>重点摘录 <small>${key.length}</small></h2>${btn('add', icon('plus', 15) + '补充摘录', 'text')}</div>
 ${key.map(entry).join('') || '<p>暂无重点摘录，可在原件上框选补充。</p>'}
 ${rest.length ? btn('expand', icon(S.expanded ? 'down' : 'right', 15) + '其余摘录 ' + rest.length + `<span class="space"></span><small>${pendingOther ? '余 ' + pendingOther + ' 条未核' : '已核'}</small>`, 'fold') : ''}
 ${S.expanded ? rest.map((x, i) => entry(x, key.length + i)).join('') : ''}</div>
 <footer>${footerHint}
 <div class="footer-row">${primaryBtn}${secondaryBtn}${S.d.ignored ? '' : ib('quickignore:' + S.d.id, 'eyeoff', '忽略此材料并查看下一份')}</div></footer>`
}

export function edit(id) {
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

export async function confirmFacts(mode = 'stay') {
  const ids = S.d.items.filter((x) => S.expanded || x.key).map((x) => x.id)
  const hadRiskBefore = docProgress(S.d).hasRisk
  await save('confirm', { ids }, () => {
    const prog = docProgress(S.d)
    const shouldAdvance = mode === 'next' && !hadRiskBefore && !prog.hasRisk
    if (shouldAdvance) {
      const nxt = nextUnfinishedDoc()
      if (nxt) {
        select(nxt)
        draw()
        toast(
          prog.pendingOther
            ? `上一份重点已核（余 ${prog.pendingOther} 条），已切至下一份`
            : '已核完上一份，已切至下一份',
        )
        return
      }
    }
    draw(true)
    toast(
      prog.unresolved
        ? `已保留 ${prog.unresolved} 条待核项，未自动跳过`
        : prog.pendingOther
          ? `重点已核 · 余 ${prog.pendingOther} 条未核`
          : activeDocs().every(done)
            ? '全部材料已整份核完'
            : '本份已整份核完',
    )
  })
}

export function ocrFooter() {
  return `<footer>${btn('saveocr', icon('check') + (S.d.ocr_ok.includes(S.page) ? '本页原文已核对' : '确认第 ' + (S.page + 1) + ' 页原文'), 'solid wide')}</footer>`
}

export function ocr() {
  return `${returnContextBar()}<div class="body ocr"><div class="search">${icon('search', 16)}<input type="search" id="q" placeholder="搜索本份材料" aria-label="搜索本份材料"></div>
 ${S.d.refs
   .map((_, i) => {
     const lines = S.d.spans.filter((s) => s.page === i)
     return `<div class="pageTitle">第 ${i + 1} 页 ${S.d.ocr_ok.includes(i) ? ' · 已核对' : ''}</div>
 ${lines.map((s) => `<div class="lineText${S.focus?.id === s.id ? ' on' : ''}" data-id="${s.id}"><div class="textWrap">${btn('line:' + s.id, esc(s.text || '（空行）'), 'prose')}${s.vision_text || s.alternative ? '<details><summary>识别有差异 · 看原图</summary>读数一 · ' + esc(s.vision_text || s.original || s.text) + '<br>读数二 · ' + esc(s.vision_text ? s.original || s.text : s.alternative) + '</details>' : ''}</div>${ib('correct:' + s.id, 'edit', '修订文字')}</div>`).join('') || btn('blank:' + i, '补录本页文字', 'outline')}`
   })
   .join('')}<p id="noresult" hidden>未找到匹配文字</p></div>${ocrFooter()}`
}

export function markCard(x, m) {
  const type = { highlight: '高亮', underline: '划线', comment: '原文批注', note: '自由笔记' }[m.type]
  return `<article class="memo" data-id="${m.id}"><div class="bar"><h3>${icon('note', 16)}${type}</h3>
 <div>${ib('editmark:' + m.id, 'edit', '编辑笔记') + ib('delmark:' + m.id, 'trash', '删除笔记')}</div></div>
 ${m.quote ? `<blockquote>${esc(m.quote)}</blockquote>` : ''}${m.text ? `<p>${esc(m.text)}</p>` : ''}
 ${btn('goto:' + x.id + ':' + m.id, esc(x.title) + ' · 第 ' + (m.page + 1) + ' 页 ' + icon('loc', 14), 'source')}</article>`
}

export function notes() {
  const marks = (S.allNotes ? ordered() : [S.d])
    .flatMap((x) => x.marks.map((m) => [x, m]))
    .sort((a, b) => b[1].at.localeCompare(a[1].at))
  return `<div class="body"><div class="line noteScope">${btn('scope:0', '当前材料', S.allNotes ? '' : 'picked') + btn('scope:1', '全部笔记', S.allNotes ? 'picked' : '')}</div>
 ${btn('note', icon('plus') + '记录阅卷想法', 'outline wide')}
 ${marks.map(([x, m]) => markCard(x, m)).join('') || `<div class="empty">${icon('note', 34)}<h3>还没有笔记</h3><p>在原件上拖动框选，添加高亮、划线或批注。<br>也可以直接记录阅卷想法。</p></div>`}</div>`
}

export function compose(kind, m) {
  const a = m || S.selection || { page: S.page, box: null, quote: '' }
  S.pending = { ...a, type: kind }
  const fact = kind === 'fact'
  dialog(
    fact ? '补充事实' : m ? '编辑笔记' : kind === 'comment' ? '添加批注' : '记录阅卷想法',
    `<small>${esc(m ? S.c.docs.find((x) => x.marks.includes(m)).title : S.d.title)} · 第 ${a.page + 1} 页</small>
 ${a.quote && !fact ? `<blockquote>${esc(a.quote)}</blockquote>` : ''}
 ${fact ? '<input id="name" maxlength="80" placeholder="事实标题（选填）">' : ''}
 <textarea id="memo" rows="5" maxlength="${fact ? 4000 : 10000}" placeholder="${fact ? '记录材料中记载的事实' : '写下你的想法…'}">${esc(m?.text ?? (fact ? a.quote : ''))}</textarea>`,
    btn('savememo', '保存', 'solid'),
  )
  $('#memo').focus()
}

export async function storeMark(data) {
  const doc = data.id ? S.c.docs.find((x) => x.marks.some((m) => m.id === data.id)) : S.d
  await save('mark', { ...data, doc: doc.id }, () => {
    clearSelection()
    if (data.type === 'comment' || data.type === 'note') S.tab = 2
    S.focus = null
    draw(true)
    toast(data.remove ? '已删除笔记' : '已保存到笔记')
  })
}

Object.assign(actions, {
  locate: (id) => locate(item(id) || paragraphs(S.d.items.filter((i) => i.key)).find((x) => x.id === id)),
  unpack: (id) => {
    S.unpacked.add(id)
    S.focus = null
    draw(true)
    toast('已展开，可逐项核对或修改')
  },
  edit,
  cancel: () => {
    if (S.returnContext && S.c && S.returnContext.caseId === S.c.id && $('#correction')) {
      return actions.returnctx()
    }
    draw(true)
  },
  saveitem: (id) =>
    save('edit', { id, value: $('#value').value, text: $('#value').value, title: $('#label')?.value }),
  flag: (id) => save('flag', { id }),
  pin: (id) => {
    const wasKey = Boolean(item(id)?.key)
    return save('pin', { id }, () => {
      draw(true)
      toast(wasKey ? '已移至下方「其余摘录」' : '已提为「重点摘录」')
    })
  },
  remove: async (id) => {
    if (
      await askConfirm('删除这条摘录后，关联的记载也会撤回，原件保持不变。', {
        title: '删除摘录',
        okText: '确认删除',
        danger: true,
      })
    )
      return save('remove', { id })
  },
  expand: () => {
    S.expanded = !S.expanded
    draw(true)
    if (S.expanded)
      $('.body').scrollTop +=
        $('.fold').getBoundingClientRect().top - $('.body').getBoundingClientRect().top - 10
  },
  nextdoc: () => {
    const nxt = nextUnfinishedDoc()
    if (!nxt) return toast('没有更多未核材料')
    select(nxt)
    draw()
  },
  confirm: (mode = 'stay') => confirmFacts(mode),
  line: (id) => {
    const s = S.d.spans.find((x) => x.id === id)
    locate(s)
    $('.inspector footer').outerHTML = ocrFooter()
  },
  correct: (id) => {
    actions.line(id)
    const s = S.d.spans.find((x) => x.id === id),
      el = all('.lineText').find((x) => x.dataset.id === id)
    const hasRet = Boolean(S.returnContext && S.c && S.returnContext.caseId === S.c.id)
    el.innerHTML = `<div class="inline"><textarea id="correction" rows="3" maxlength="6000">${esc(s.text)}</textarea>
  <div class="line">${btn('cancel', hasRet ? '取消并返回' : '取消') + btn('fix:' + id, hasRet ? '保存并返回争点' : '保存修订', 'solid')}</div></div>`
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
    save('ocr', id ? { lines: { [id]: $('#correction').value } } : { new: $('#correction').value }, () => {
      if (S.returnContext && S.c && S.returnContext.caseId === S.c.id) {
        actions.returnctx()
        toast('已保存修订并返回争点')
      } else {
        draw(true)
        toast('已保存原文修订')
      }
    }),
  saveocr: () =>
    save('ocr', { confirm: true }, () => {
      draw(true)
      toast('本页文字已核对')
    }),
  scope: (i) => {
    S.allNotes = !!+i
    draw(true)
  },
  note: () => compose('note'),
  add: () => compose('fact'),
  comment: () => compose('comment'),
  underline: () => storeMark({ ...S.selection, type: 'underline' }),
  highlight: () => storeMark({ ...S.selection, type: 'highlight' }),
  editmark: (id) => compose(findMark(id).type, findMark(id)),
  mark: (id) => {
    if (S.tab !== 2) {
      S.tab = 2
      draw(true)
    }
    const mark = findMark(id)
    locate(mark)
    $('.memo.on')?.scrollIntoView({ block: 'nearest' })
  },
  delmark: async (id) => {
    if (
      await askConfirm('同时删除这条笔记和原件上的标记？', {
        title: '删除笔记',
        okText: '确认删除',
        danger: true,
      })
    )
      return storeMark({ id, remove: true })
  },
  goto: (id, mid) => {
    if (S.d.id !== id) {
      select(byId(id))
      S.tab = 2
      S.allNotes = true
      draw()
    }
    locate(findMark(mid))
    $('.memo.on')?.scrollIntoView({ block: 'nearest' })
  },
  savememo: () => {
    const text = $('#memo').value
    if (S.pending.type === 'fact')
      return save('add', { ...S.pending, text, title: $('#name').value }, () => {
        clearSelection()
        S.tab = 0
        draw()
        $('.entry:last-of-type')?.scrollIntoView({ block: 'nearest' })
      })
    return storeMark({ ...S.pending, text })
  },
})
