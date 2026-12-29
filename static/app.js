const $=id=>document.getElementById(id),root=$('root'),modal=$('modal')
const esc=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const shapes={file:'M5 3h9l5 5v13H5z M14 3v6h5M9 13h6M9 17h4',left:'M14 6l-6 6 6 6',right:'M10 6l6 6-6 6',plus:'M5 12h14M12 5v14',check:'M4 12l5 5L20 6',lock:'M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3',up:'M12 16V3M6 9l6-6 6 6M4 15v6h16v-6',down:'M12 3v13M6 10l6 6 6-6M4 15v6h16v-6',zoom:'M4 4h6M4 4v6M14 4h6v6M4 14v6h6M14 20h6v-6'}
const icon=k=>`<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="${shapes[k]}"/></svg>`
const btn=(a,label,cl='',disabled=false)=>`<button type="button" class="${cl}" data-a="${a}" ${disabled?'disabled':''}>${label}</button>`
let c,idx=0,tab=0,pg=0,focusBox=null,ocr=false,zoom=false,dirty=false,add=false,timer
const tabs=['待你决定','核对原件','事实要件','生成文书']
function msg(t){clearTimeout(timer);$('toast').textContent=t;timer=setTimeout(()=>$('toast').textContent='',4500)}
function busy(t){modal.innerHTML=`<div class="row"><div class="spin"></div><h2>${t}</h2></div><p class="small">本机处理，请稍候…</p>`;modal.showModal()}
modal.oncancel=e=>{if(modal.querySelector('.spin'))e.preventDefault()}
async function api(url,body,blob=false){
 const opts=body?{method:'POST',body,headers:{'X-Case':'local','X-Version':c?.version||0,...(typeof body=='string'?{'Content-Type':'application/json'}:{})}}:{}
 const res=await fetch('/api/'+url,opts)
 if(!res.ok)throw Error((await res.json().catch(()=>({}))).error||'操作失败，请检查文件和本地服务')
 return blob?res.blob():res.json()
}
const lock=`<span class="row small">${icon('lock')} 仅本机处理</span>`
async function home(){
 c=null;dirty=false;focusBox=null;location.hash=''
 $('tools').innerHTML=lock
 const cards=await api('list')
 root.innerHTML=`<div class="intro"><div class="hero"><div><span class="tag">买卖合同纠纷　·　卖方代理</span><h1>从一份案卷开始</h1><p>导入材料，逐笔核对货款，整理双方争点。<br>确认后生成证据目录和民事起诉状。</p>
 <div class="row">${btn('demo',icon('file')+'体验模拟案卷','primary')}${btn('upload',icon('up')+'导入材料','border')}</div>
 <small>可拖入 PDF、JPG 或 PNG，每份材料一个文件</small></div>
 <svg class="art" viewBox="0 0 320 285" aria-hidden="true"><ellipse cx="166" cy="253" rx="124" ry="13" fill="#edf2ee"/><g transform="rotate(-7 150 150)"><path d="M31 238V63Q31 50 45 50H116L138 71H268Q282 71 282 86V238Z" fill="#256558"/><rect x="65" y="43" width="185" height="181" rx="8" fill="#e1ebe5" stroke="#8fb1a4"/><g transform="rotate(12 170 130)"><rect x="78" y="26" width="180" height="204" rx="7" stroke="#9cb5a9" fill="#fffdf6"/><path d="M104 55h72" stroke="#23594f" stroke-width="7"/><path d="M104 78H226M104 94H226M104 110h85" stroke="#ccd9d0" stroke-width="4"/><circle cx="222" cy="61" r="16" fill="#f2e8ce"/><path d="M214 61l6 6 11-12" stroke="#a07a37" stroke-width="3" fill="none"/></g><path d="M31 233L19 119Q18 107 32 107H106L123 124H278Q292 124 292 137L281 233Q280 245 267 245H45Q32 245 31 233" fill="#98c4b0" stroke="#6aa48c"/><rect x="60" y="155" width="85" height="41" rx="4" fill="#faf9ed"/><path d="M71 169H123M71 180H108" stroke="#75968b" stroke-width="3"/></g></svg></div>
 ${cards.length?`<div class="recent"><h2>本机案卷</h2>${cards.map(x=>btn('open:'+x.id,`<span>${x.demo?'<span class="tag">模拟</span> ':''}${esc(x.name)}</span><small>${x.time}　v${x.version}　›</small>`,'between')).join('')}</div>`:''}</div>`
}
function select(i,page=null,box=null){
 idx=Math.max(0,Math.min(i,c.docs.length-1))
 pg=page!==null?page:c.docs[idx].page
 focusBox=box!==null?box:c.docs[idx].box
 zoom=ocr=dirty=false
}
async function start(mode,files=[]){
 busy('正在逐页识别材料')
 const body=new FormData();body.append('mode',mode)
 const old=add?c.docs.length:0
 if(add)body.append('id',c.id)
 for(const f of files)body.append('files',f)
 try{c=await api('import',body);select(old);tab=0;render();msg(c.errors.length?c.errors.join(' / '):`已导入 ${c.docs.length-old} 份材料，请处理待决定事项`)}
 finally{modal.close()}
}
function render(){
 location.hash=c.id
 const d=c.docs[idx],v=c.calc,pm=c.pack_meta||{}
 const exs=c.exceptions||[],es=c.export_status||{}
 const nUnconf=c.docs.filter(x=>!x.checked).length
 const p0Count=exs.filter(x=>x.priority==='P0').length
 const urgentCount=exs.filter(x=>x.priority!=='P2').length
 const staleTotal=['evidence','complaint'].reduce((a,k)=>a+(es[k]?.stale_sections?.length||0),0)
 const activeBox=focusBox&&pg===(focusBox._page??d.page)?focusBox:(pg===d.page?d.box:null)
 $('tools').innerHTML=btn('reading',icon('left')+'返回阅卷','border')+btn('home','全部案件','border')
 const more=c.demo?(c.docs.length<5?btn('extra',icon('plus')+'补入退货单','border'):''):btn('append',icon('plus')+'补充材料','border')
 const draftChip=staleTotal?`<span class="tag p1">文书 ${staleTotal} 处过期</span>`:(es.complaint?.exported||es.evidence?.exported?'<span class="tag">文书有效</span>':'<span>文书未生成</span>')
 root.innerHTML=`<div class="between heading"><div><div class="row"><h1>${esc(v.seller||'买卖合同纠纷')}${v.buyer?' 诉 '+esc(v.buyer):''}</h1>${c.demo?'<span class="tag">模拟案卷</span>':''}</div>
 <p class="small">${esc(pm.title||'买卖合同纠纷')}　·　${esc(v.order||'订单待核')}　·　v${c.version}</p>
 <div class="statusbar"><span>页数 ${v.pages?.parsed??0}/${v.pages?.total??0}${v.pages?.conserved?' ✓':' ⚠'}</span><span>记载已核 ${v.records_confirmed??0}/${v.records_total??0}</span><span>要件已核 ${v.elements_verified??0}/${v.elements_total??0}</span>${draftChip}</div></div>
 <div class="row">${more}${btn('tab:3',icon('down')+'生成 Word','primary')}</div></div>
 <div class="work"><aside class="panel side"><div class="between paneltop"><h3>案卷材料</h3><small>${c.docs.length} 份 · ${v.pages?.total??c.docs.reduce((a,b)=>a+b.pages,0)} 页</small></div><div class="list">${c.docs.map((x,i)=>btn('doc:'+i,`<span class="file">${icon('file')}</span><span class="desc"><b>${esc(x.title)}</b><small>${x.id}　${x.kind} · ${x.pages} 页</small></span>${x.doubtful?'<span class="dot bad" title="存疑"></span>':x.checked?'<span class="ok">'+icon('check')+'</span>':'<span class="dot"></span>'}`,'item '+(i===idx?'active':''))).join('')}</div><div class="sidefoot">${nUnconf?btn('next','待核对 '+nUnconf+' 份 '+icon('right'),'border'):btn('tab:2',icon('check')+'已核完 · 查看要件','selected')}</div></aside>
 <section class="panel center"><div class="between paneltop"><div class="row">${btn('img','原件',ocr?'':'selected')+btn('ocr','识别文本',ocr?'selected':'')}</div><div class="row">${btn('prev',icon('left'),'',pg===0)}<small>${pg+1} / ${d.pages}</small>${btn('forward',icon('right'),'',pg+1===d.pages)}${btn('zoom',zoom?'还原':'放大','',ocr)}</div></div><div class="paper">${ocr?`<pre>${esc(d.text[pg]||'本页未识别到文字，请检查原件。')}</pre>`:`<div class="sheet" style="width:${zoom?170:100}%"><img alt="材料原件" src="/api/${c.id}/page/${d.id}/${pg}">${activeBox?`<div class="box" style="left:${100*activeBox[0]-1}%;top:${100*activeBox[1]-0.4}%;width:${100*activeBox[2]+2}%;height:${100*activeBox[3]+0.8}%"></div>`:''}</div>`}</div></section>
 <section class="panel details"><div class="tabs">${tabs.map((t,i)=>{
  const badge=i===0&&urgentCount?`<span class="badge ${p0Count?'p0':''}">${urgentCount}</span>`:(i===3&&staleTotal?`<span class="badge">${staleTotal}</span>`:'')
  return btn('tab:'+i,t+badge,tab===i?'sel':'')
 }).join('')}</div><div class="content">${[queue,review,facts,output][tab]()}</div></section></div>
 <div class="between foot"><span>黄色标记对应原始识别区域。核对仅确认材料记载，不代表认可其证明力。</span><span>本机保存 · 案由包 v${esc(pm.version||'0.1')} · 内部草稿</span></div>`
 const img=document.querySelector('.sheet img')
 if(img&&activeBox)img.onload=()=>{
  const scroller=img.closest('.paper')
  if(scroller)scroller.scrollTop=Math.max(0,(activeBox[1]+activeBox[3])*img.height-scroller.clientHeight+90)
 }
 const item=document.querySelector('.active')
 if(item){
  item.parentElement.scrollLeft=Math.max(0,item.offsetLeft-item.parentElement.offsetLeft-12)
  if(item.offsetTop>item.parentElement.offsetTop+item.parentElement.clientHeight-80)item.parentElement.scrollTop=item.offsetTop-item.parentElement.offsetTop-12
 }
 const f=$('review')
 if(f){f.oninput=()=>dirty=true;f.onsubmit=save}
}
function queue(){
 const exs=c.exceptions||[]
 const urgent=exs.filter(x=>x.priority!=='P2'),later=exs.filter(x=>x.priority==='P2')
 const card=(e,idxInAll)=>{
  const cls=e.priority.toLowerCase()
  const btns=[]
  if(e.target?.doc_id)btns.push(btn('jump:'+idxInAll,'去原页核对','border'))
  else if(e.target?.draft_kind)btns.push(btn('tab:3','查看差异并重出','border'))
  else if(e.target?.tab!==undefined && !e.target?.client_prompt)btns.push(btn('tab:'+e.target.tab,'前往处理','border'))
  if(e.target?.client_prompt)btns.push(btn('copy:'+idxInAll,'复制补证话术','border'))
  return `<div class="excard ${cls}"><div class="between"><span class="tag ${cls}">${e.priority}${e.blocking?' · 阻断出稿':''}</span><small>${esc(e.impact)}</small></div><h3>${esc(e.title)}</h3><p>${esc(e.detail)}</p>${btns.length?`<div class="row">${btns.join('')}</div>`:''}</div>`
 }
 return bill()+(urgent.length
  ?`<div class="between"><h3>待决定事项（${urgent.length}）</h3><small>按影响排序</small></div><div class="section">${urgent.map(e=>card(e,exs.indexOf(e))).join('')}</div>`
  :`<div class="hint">当前无阻断或待核事项，可直接查看要件或生成 Word 草稿。</div><div class="row">${btn('tab:2','查看事实与要件','border')}${btn('tab:3','生成 Word','primary')}</div>`)
 +(later.length?`<h3 class="section">补证与提示（${later.length}）</h3>${later.map(e=>card(e,exs.indexOf(e))).join('')}`:'')
}
function review(){
 const d=c.docs[idx],kinds=c.pack_meta?.kinds||['合同','送货单','发票','回单','退货单','其他']
 const recs=(c.records||[]).filter(r=>r.doc_id===d.id&&r.status!=='retracted')
 const field=(k,l,full=true)=>`<label class="${full?'full':''}">${l}<input name="${k}" maxlength="180" value="${esc(d[k])}" ${k==='date'?'type="date"':''}></label>`
 const stTag=d.doubtful?'<span class="tag bad">存疑</span>':(d.checked?'<span class="tag">已核对</span>':'<span class="tag weak">待核对</span>')
 return `<div class="between"><h2>${d.id} · 核对原件</h2>${stTag}</div>
 <p class="small section">${d.box?'已定位至原件第 '+(d.page+1)+' 页，点击下方记载可定位对应原文。':'请按原件补充识别遗漏的字段。'}</p>
 ${d.text.some(t=>!t)?'<p class="warn">有页面未读出文字，请逐页人工查看。</p>':''}
 ${recs.length?`<div class="reclist">${recs.map(r=>btn('rec:'+r.id,`<span><b>${esc(r.label)}</b>　${esc(r.value||'（空）')}</span><small>${r.grounded?'原文可查':'非原文'} · P${r.page+1}</small>`,'recrow')).join('')}</div>`:''}
 <form id="review"><label>材料类别<select name="kind">${kinds.map(x=>`<option ${d.kind===x?'selected':''}>${x}</option>`).join('')}</select></label>
 ${field('date','材料日期',false)+field('amount','金额（元）'+(d.kind==='发票'?' · 不计入货款差额':d.kind==='送货单'?' · 可留空':''))+field('order','订单编号')+field('seller','卖方')+field('buyer','买方')+field('note',d.kind==='送货单'?'签收记载 / 待查事项':'备注（选填，不影响起诉状）')}
 <details class="full"><summary class="small">材料名称、修订理由与原始识别值</summary>${field('title','目录名称')}<label class="full">核对/修订理由（选填）<input name="reason" maxlength="180" placeholder="例如：原件清晰显示 128,000，修正识别误差"></label><p class="small">原金额 ${esc(d.initial.amount||'未提取')}　原日期 ${esc(d.initial.date||'未提取')}</p></details>
 <div class="btnpair full"><button type="submit" class="primary">${icon('check')}${c.docs.some((x,i)=>i!==idx&&!x.checked)?'确认并核对下一份':'确认并查看要件'}</button>${btn('doubt','标为存疑','border')}</div></form>`
}
function bill(){
 const v=c.calc
 return `<div class="bill"><small>暂计货款差额（元） · 推论型事实 F-BALANCE</small><div class="amount">¥ ${v.balance}</div><div class="math">合同 ${v.total} − 已付 ${v.paid}<br>− 退货 ${v.returned} · 发票不重复计入</div></div>`
}
function facts(){
 const els=c.elements||[]
 const pill=s=>s==='verified'?'':s==='weak'?'weak':s==='missing'?'bad':'neutral'
 return bill()+(c.calc.issues.length?`<div class="warn">${esc(c.calc.issues.join('、'))}，请勿直接引用金额。</div>`:'')
 +`<h3>要件与双方争点</h3><small>由案由包驱动，随核对状态实时计算</small>`
 +els.map((el,i)=>`<div class="issue"><div class="between"><h3>${esc(el.name)}${el.dispute?' · '+esc(el.dispute):''}</h3><span class="tag ${pill(el.status)}">${esc(el.status_label)}</span></div>
 <small>${el.related_doc_ids.length?el.related_doc_ids.join('、'):'暂无对应材料'}${el.reasons.length?' · '+esc(el.reasons.join('；')):''}</small>
 ${el.our_side?`<p><b>我方</b>${esc(el.our_side)}</p>`:''}
 ${el.opposing?`<p><b>对方可能提出</b>${esc(el.opposing)}</p>`:''}
 ${el.supplement?`<p><b>补证</b>${esc(el.supplement)}</p>`:''}
 ${el.client_prompt?`<div class="row" style="margin-top:6px">${btn('copyel:'+i,'复制给客户的话','border')}</div>`:''}</div>`).join('')
 +`<h3 class="section">事实时间线</h3><small>按材料日期排列，点击回看原件</small>`+[...c.docs].sort((a,b)=>(a.date||'末').localeCompare(b.date||'末')).map(d=>btn('doc:'+c.docs.indexOf(d),`<span><b>${d.id}</b>　${esc(d.date||'日期待查')}　${d.kind}</span><span>${esc(d.amount?Number(d.amount).toLocaleString('zh-CN',{maximumFractionDigits:2})+' 元':d.note||'—')}</span>`,'fact')).join('')
 +`<h3 class="section">法条与类案检索</h3><div class="hint">核查交付争点时，注意买受人否认交付且仅有专票和抵扣资料这一前提。另有送货单的，需单独审查证明力。<br><a href="https://cicc.court.gov.cn/html/1/380/385/12840.html" target="_blank" rel="noreferrer">买卖合同司法解释 · 2020 修正第五条 ↗</a></div>
 <p class="descText">建议检索词<br>买卖合同　交付　签收人身份　增值税专用发票</p><a href="https://rmfyalk.court.gov.cn/" target="_blank" rel="noreferrer">打开人民法院案例库 ↗</a><p class="small">仅提供核查入口，未自动检索或引用裁判。</p>`+btn('tab:3','查看文书','primary wide section')
}
function output(){
 const reasons=c.calc.issues,es=c.export_status||{}
 const reasonLabel={changed:'已变动',added:'新增行',removed:'已移除'}
 const draftCard=(k,title,desc,primary)=>{
  const st=es[k]||{exported:false,stale:false,stale_sections:[],fresh_sections:[],total_sections:0}
  let statusHtml=''
  if(st.exported){
   if(st.stale){
    statusHtml=`<div class="stalebox"><b>v${st.exported_version} 有 ${st.stale_sections.length} 处已过期</b>（其余 ${st.fresh_sections.length} 处未受影响）<ul>${st.stale_sections.map(s=>`<li><b>${esc(s.title)}</b> <small>[${reasonLabel[s.reason]||'变动'}]</small>${(s.changed_facts||[]).map(cf=>`<span class="diffline">${esc(cf.old)} → ${esc(cf.new)}</span>`).join('')}</li>`).join('')}</ul></div>`
     +(st.fresh_sections.length?`<details class="freshbox"><summary>查看未受影响的 ${st.fresh_sections.length} 处段落</summary><div>${st.fresh_sections.map(s=>esc(s.title)).join('、')}</div></details>`:'')
   }else{
    statusHtml=`<p class="small">v${st.exported_version} 已生成 · 全部 ${st.total_sections} 处段落均有效</p>`
   }
  }
  return `<div class="export"><h3>${title}　<small>.docx</small></h3><p class="small">${desc}</p>${statusHtml}${btn('export:'+k,icon('down')+'下载'+(primary?'起诉状':'证据目录'),primary?'primary':'border',primary&&reasons.length)}</div>`
 }
 return bill()+(reasons.length?`<div class="warn">${esc(reasons.join('、'))}。完成核对后可生成诉状。${btn('tab:0','去处理 ›','quiet')}</div>`:'')
 +draftCard('evidence','证据目录','含证据编号、原件页、卷内页和证明目的；每行独立追踪过期。',false)
 +draftCard('complaint','民事起诉状','含诉请、金额计算、事实与理由；改数仅让受影响段落过期。',true)
 +`<p class="small">仅供内部复核 · v${c.version}。核对签收权限、款项归属及诉请后再使用。已下载文件不会自动更新。</p>`
}
async function submitReview(status='confirmed'){
 const f=$('review'),submit=f.querySelector('button[type=submit]')
 submit.disabled=true
 try{
  const payload={...Object.fromEntries(new FormData(f)),status,page:pg}
  c=await api(c.id+'/review/'+c.docs[idx].id,JSON.stringify(payload))
  dirty=false
  let next=c.docs.findIndex(x=>!x.checked&&!x.doubtful)
  if(status==='doubtful'){tab=0;render();msg('已标为存疑，对外出稿将自动拦截');return}
  select(next<0?idx:next);tab=next<0?0:1;render()
  if(innerWidth<=735)document.querySelector(next<0?'.details':'.center').scrollIntoView()
 }catch(e){msg(e.message);submit.disabled=false}
}
async function save(e){e.preventDefault();await submitReview('confirmed')}
async function copyText(t){
 try{await navigator.clipboard.writeText(t);msg('已复制给客户的补证话术')}
 catch{msg(t)}
}
async function openCase(id){
 c=await api(id)
 select(Math.max(0,c.docs.findIndex(x=>!x.checked)))
 tab=2
 render()
}
async function act(action){
 const i=action.indexOf(':')
 const a=i<0?action:action.slice(0,i),k=i<0?'':action.slice(i+1)
 if(dirty&& !['img','ocr','zoom','prev','forward','rec','doubt'].includes(a)){
  if(!confirm('字段修改尚未确认，确定放弃本次修改？'))return
  dirty=false
 }
 if(a==='reading'){location.href='/#'+c.id;return}
 if(a==='home'){location.href='/#cases';return}
 if(a==='open')return openCase(k)
 if(a==='upload'||a==='append'){add=a==='append';$('files').click();return}
 if(a==='demo'||a==='extra'){add=a==='extra';return start(a)}
 if(a==='doubt')return submitReview('doubtful')
 if(a==='copy'){const ex=(c.exceptions||[])[Number(k)];if(ex?.target?.client_prompt)await copyText(ex.target.client_prompt);return}
 if(a==='copyel'){const el=(c.elements||[])[Number(k)];if(el?.client_prompt)await copyText(el.client_prompt);return}
 if(a==='jump'){
  const ex=(c.exceptions||[])[Number(k)]
  if(ex?.target?.doc_id){
   const di=c.docs.findIndex(d=>d.id===ex.target.doc_id)
   if(di>=0){
    const b=ex.target.box?Object.assign([...ex.target.box],{_page:ex.target.page??0}):null
    select(di,ex.target.page??c.docs[di].page,b)
   }
   tab=1
  }else if(ex?.target?.tab!==undefined){tab=ex.target.tab}
 }
 if(a==='rec'){
  const r=(c.records||[]).find(x=>x.id===k)
  if(r){
   pg=r.page
   focusBox=r.box?Object.assign([...r.box],{_page:r.page}):null
   ocr=false
  }
 }
 if(a==='doc'||a==='next'){select(a==='doc'?Number(k):Math.max(0,c.docs.findIndex(d=>!d.checked)));tab=1}
 if(a==='tab')tab=Number(k)
 if(a==='prev')pg--
 if(a==='forward')pg++
 if(a==='ocr'||a==='img')ocr=a==='ocr'
 if(a==='zoom')zoom=!zoom
 if(a==='export'){
  const blob=await api(c.id+'/export/'+k,'{}',true),link=document.createElement('a')
  link.href=URL.createObjectURL(blob);link.download=(c.demo?'模拟案卷-':'')+(k==='complaint'?'民事起诉状':'证据目录')+'-内部草稿-v'+c.version+'.docx';link.click()
  setTimeout(()=>URL.revokeObjectURL(link.href),15000)
  c=await api(c.id)
  msg('已生成 Word 草稿并记录段落指纹')
 }
 const values=dirty&&$('review')?new FormData($('review')):null
 render()
 if(values&&$('review'))for(const [key,v] of values)if($('review').elements[key])$('review').elements[key].value=v
 if(innerWidth<=735&&a==='tab')document.querySelector('.details').scrollIntoView()
}
document.addEventListener('click',e=>{const b=e.target.closest('[data-a]');if(b)act(b.dataset.a).catch(e=>msg(e.message))})
$('files').onchange=e=>{const fs=[...e.target.files];e.target.value='';if(fs.length)start('upload',fs).catch(e=>msg(e.message))}
document.ondragover=e=>e.preventDefault()
document.ondrop=e=>{e.preventDefault();if(c||modal.open)return msg('请在全部案卷页导入新案件');add=false;start('upload',e.dataTransfer.files).catch(e=>msg(e.message))}
window.onbeforeunload=e=>{if(dirty){e.preventDefault();e.returnValue=true}}
async function route(){let id=location.hash.slice(1);if(/^[a-f0-9]{32}$/.test(id))await openCase(id);else await home()}
window.onhashchange=()=>{if((c?.id||'')!==location.hash.slice(1))route().catch(()=>home())}
route().catch(()=>home())
