"""办案骨架核心：原件-页-片段-记载-事实-要件-例外-段落级依赖指纹。

设计原则：
1. 记载（Record）与事实（Fact）分离：记载是原页字面内容，事实是命题与推论。
2. 依赖指纹精确到文书段落：上游变动只让真正引用了它的段落过期。
3. 案由包驱动：应有/关键/必填字段、计算公式、要件与补证话术均来自 pack。
"""
from decimal import Decimal
import hashlib, json
from folio.ingest import scanner as ingest
from folio.classic import pack as pack_mod

PRIORITY_ORDER = {'P0': 0, 'P1': 1, 'P2': 2}
ELEMENT_STATUS_LABEL = {
    'verified': '材料已核',
    'weak': '薄弱',
    'missing': '缺材料',
    'needs_judgment': '需律师判断',
}


def fp(obj):
    """生成稳定内容指纹（12 位十六进制）。"""
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:12]


def fmt_money(val):
    if val is None or val == '':
        return ''
    return f'{Decimal(str(val)):,.2f}'


def record_fp(r):
    return fp([r.get('doc_id'), r.get('field'), r.get('value', ''), r.get('status', 'pending')])


def _find_quote_in_text(doc, field, value):
    """兼容旧案卷迁移：尽量在已存文本中找到对应原句。"""
    if not value:
        return '', 0
    for pno, page_text in enumerate(doc.get('text') or []):
        for line in page_text.splitlines():
            if ingest.is_grounded(field, value, line):
                return line, pno
    return '', doc.get('page', 0)


def migrate(c, p=None):
    """将旧版 case.json 无损升级到骨架结构（幂等）。"""
    p = p or pack_mod.load(c.get('pack') or pack_mod.DEFAULT)
    c.setdefault('pack', pack_mod.DEFAULT)
    c.setdefault('docs', [])
    c.setdefault('exports', {})
    c.setdefault('history', [])
    c.setdefault('confirmations', [])
    c.setdefault('custom_facts', [])

    labels = p['_label']
    for d in c['docs']:
        # S1 页数守恒记录
        if 'page_records' not in d:
            texts = d.get('text') or []
            n_pages = int(d.get('pages') or len(texts))
            d['page_records'] = [
                {
                    'page': i,
                    'status': 'parsed' if (i < len(texts) and texts[i].strip()) else 'failed',
                    'reason': '' if (i < len(texts) and texts[i].strip()) else '本页未识别到文字，请人工查看原件',
                    'span_count': len(texts[i].splitlines()) if (i < len(texts) and texts[i].strip()) else 0,
                }
                for i in range(n_pages)
            ]
        # S2 文字片段（旧案卷按行兜底）
        if 'spans' not in d:
            spans = []
            for pno, page_text in enumerate(d.get('text') or []):
                for lno, line in enumerate(page_text.splitlines()):
                    spans.append({
                        'id': f"S-{d['id']}-{pno}-{lno}",
                        'page': pno,
                        'text': line,
                        'box': d.get('box') if pno == d.get('page', 0) else None,
                        'origin': 'top-left',
                        'score': None,
                        'engine': 'legacy',
                    })
            d['spans'] = spans
        d.setdefault('doubtful', False)

    # S3 记载表（从 doc 拆出）
    if 'records' not in c:
        records = []
        for d in c['docs']:
            init = d.get('initial') or {}
            status = 'doubtful' if d.get('doubtful') else ('confirmed' if d.get('checked') else 'pending')
            for field in ['seller', 'buyer', 'order', 'date', 'amount', 'note']:
                val = d.get(field, '')
                init_val = init.get(field, '')
                if not val and not init_val:
                    continue
                quote, qpage = _find_quote_in_text(d, field, val or init_val)
                box = d.get('box') if ((field == 'amount' and d.get('kind') != '送货单') or (field == 'note' and d.get('kind') == '送货单')) else None
                rec = {
                    'id': f"R-{d['id']}-{field}-1",
                    'doc_id': d['id'],
                    'field': field,
                    'label': labels.get(field, field),
                    'value': val,
                    'initial_value': init_val,
                    'span_id': None,
                    'page': d.get('page', qpage) if box else qpage,
                    'box': box,
                    'quote': quote,
                    'score': None,
                    'grounded': ingest.is_grounded(field, val, quote),
                    'engine': 'legacy',
                    'status': status,
                }
                rec['fingerprint'] = record_fp(rec)
                records.append(rec)
        c['records'] = records
    else:
        for r in c['records']:
            r.setdefault('label', labels.get(r['field'], r['field']))
            r.setdefault('grounded', ingest.is_grounded(r['field'], r.get('value', ''), r.get('quote', '')))
            r['fingerprint'] = record_fp(r)

    # 确认记录迁移
    if not c['confirmations'] and c['history']:
        for h in c['history']:
            changed = h.get('old') != h.get('new')
            c['confirmations'].append({
                'at': h.get('at', ''),
                'target_type': 'doc',
                'target_id': h.get('id', ''),
                'action': 'edit' if changed else 'confirm',
                'old': h.get('old', {}),
                'new': h.get('new', {}),
                'reason': '',
                'page': 0,
                'actor': '律师',
            })
    return c


def attach_doc_records(c, doc, candidates, p):
    """将引擎产出的候选记载挂载到案件 records 表，分配稳定编号。"""
    eid = doc['id']
    counts = {}
    new_recs = []
    for cand in candidates:
        field = cand['field']
        counts[field] = counts.get(field, 0) + 1
        rec = {
            'id': f'R-{eid}-{field}-{counts[field]}',
            'doc_id': eid,
            'field': field,
            'label': p['_label'].get(field, field),
            'value': cand.get('value', ''),
            'initial_value': cand.get('initial_value', cand.get('value', '')),
            'span_id': cand.get('span_id'),
            'page': cand.get('page', 0),
            'box': cand.get('box'),
            'quote': cand.get('quote', ''),
            'score': cand.get('score'),
            'grounded': ingest.is_grounded(field, cand.get('value', ''), cand.get('quote', '')),
            'engine': cand.get('engine', ingest.EXTRACT_ENGINE),
            'status': cand.get('status', 'pending'),
        }
        rec['fingerprint'] = record_fp(rec)
        c['records'].append(rec)
        new_recs.append(rec)
    return new_recs


def active_records(c, doc_id=None, field=None):
    out = []
    for r in c.get('records', []):
        if r.get('status') == 'retracted':
            continue
        if doc_id is not None and r.get('doc_id') != doc_id:
            continue
        if field is not None and r.get('field') != field:
            continue
        out.append(r)
    return out


def sync_doc_from_records(c, doc):
    """根据该材料的有效记载同步 doc 上的兼容字段。"""
    eid = doc['id']
    for field in ['seller', 'buyer', 'order', 'date', 'note']:
        recs = active_records(c, eid, field)
        doc[field] = recs[0]['value'] if recs else ''
    amt_recs = [r for r in active_records(c, eid, 'amount') if r.get('value')]
    if len(amt_recs) == 1:
        doc['amount'] = amt_recs[0]['value']
    elif len(amt_recs) > 1:
        doc['amount'] = f"{sum((Decimal(r['value']) for r in amt_recs), Decimal('0')):.2f}"
    else:
        doc['amount'] = ''


def next_record_number(c, eid, field):
    # A split can move an existing ID to another virtual document.
    prefix = f'R-{eid}-{field}-'
    return 1 + max((int(r['id'][len(prefix):]) for r in c['records']
                    if r['id'].startswith(prefix) and r['id'][len(prefix):].isdigit()), default=0)


def upsert_doc_review(c, doc, changes, status, reason, page, at, p):
    """处理对整份材料的核对提交：同步更新 records、doc 与 confirmations。"""
    eid = doc['id']
    labels = p['_label']
    old_snapshot = {k: doc.get(k, '') for k in changes}
    old_status = 'doubtful' if doc.get('doubtful') else ('confirmed' if doc.get('checked') else 'pending')

    for field in ['seller', 'buyer', 'order', 'date', 'amount', 'note']:
        new_val = changes[field]
        existing = active_records(c, eid, field)
        if existing:
            primary = existing[0]
            # 若原先有多条金额记载而律师在整件表单中填写了新总值，仅在未改动汇总值时保留多条，否则以律师修订为准
            if field == 'amount' and len(existing) > 1:
                current_sum = f"{sum((Decimal(r['value']) for r in existing if r.get('value')), Decimal('0')):.2f}"
                if new_val == current_sum or (new_val and Decimal(new_val) == Decimal(current_sum)):
                    for r in existing:
                        r['status'] = status
                        r['fingerprint'] = record_fp(r)
                    continue
                for extra in existing[1:]:
                    extra['status'] = 'retracted'
                    extra['fingerprint'] = record_fp(extra)
            if primary['value'] != new_val:
                primary['value'] = new_val
                primary['grounded'] = ingest.is_grounded(field, new_val, primary.get('quote', ''))
                primary['engine'] = 'lawyer' if not primary['grounded'] else primary.get('engine', 'lawyer')
            primary['status'] = status
            primary['fingerprint'] = record_fp(primary)
        elif new_val:
            seq = next_record_number(c, eid, field)
            quote, qpage = _find_quote_in_text(doc, field, new_val)
            rec = {
                'id': f'R-{eid}-{field}-{seq}',
                'doc_id': eid,
                'field': field,
                'label': labels.get(field, field),
                'value': new_val,
                'initial_value': '',
                'span_id': None,
                'page': page if page is not None else qpage,
                'box': None,
                'quote': quote,
                'score': None,
                'grounded': ingest.is_grounded(field, new_val, quote),
                'engine': 'lawyer',
                'status': status,
            }
            rec['fingerprint'] = record_fp(rec)
            c['records'].append(rec)

    doc.update(changes)
    doc['checked'] = (status == 'confirmed')
    doc['doubtful'] = (status == 'doubtful')

    action = 'doubt' if status == 'doubtful' else ('edit' if old_snapshot != changes else 'confirm')
    c['history'].append(dict(at=at, id=eid, old=old_snapshot, new=changes, status=status, reason=reason))
    c['confirmations'].append({
        'at': at,
        'target_type': 'doc',
        'target_id': eid,
        'action': action,
        'old': {**old_snapshot, 'status': old_status},
        'new': {**changes, 'status': status},
        'reason': reason,
        'page': page if page is not None else doc.get('page', 0),
        'actor': '律师',
    })


def update_single_record(c, rid, new_value, status, reason, page, at):
    """处理单条记载的确认、修订、存疑或撤回。"""
    rec = next((r for r in c['records'] if r['id'] == rid), None)
    if not rec:
        return None
    doc = next((d for d in c['docs'] if d['id'] == rec['doc_id']), None)
    old = {'value': rec['value'], 'status': rec['status']}
    if new_value is not None and new_value != rec['value']:
        rec['value'] = new_value
        rec['grounded'] = ingest.is_grounded(rec['field'], new_value, rec.get('quote', ''))
        if not rec['grounded']:
            rec['engine'] = 'lawyer'
    if status:
        rec['status'] = status
    rec['fingerprint'] = record_fp(rec)
    if doc:
        sync_doc_from_records(c, doc)
        doc_recs = active_records(c, doc['id'])
        if any(r['status'] == 'doubtful' for r in doc_recs):
            doc['doubtful'], doc['checked'] = True, False
        elif doc_recs and all(r['status'] == 'confirmed' for r in doc_recs):
            doc['doubtful'], doc['checked'] = False, True
        else:
            doc['doubtful'] = False
    action = {'confirmed': 'confirm', 'doubtful': 'doubt', 'retracted': 'retract'}.get(rec['status'], 'edit')
    if old['value'] != rec['value'] and action == 'confirm':
        action = 'edit'
    c['confirmations'].append({
        'at': at,
        'target_type': 'record',
        'target_id': rid,
        'action': action,
        'old': old,
        'new': {'value': rec['value'], 'status': rec['status']},
        'reason': reason,
        'page': page if page is not None else rec.get('page', 0),
        'actor': '律师',
    })
    return rec


def add_record(c, eid, field, value, status, reason, page, at, p):
    """在单份材料下新增一条记载（例如同份对账单里的第二笔金额）。"""
    doc = next((d for d in c['docs'] if d['id'] == eid), None)
    if not doc:
        return None
    seq = next_record_number(c, eid, field)
    quote, qpage = _find_quote_in_text(doc, field, value)
    rec = {
        'id': f'R-{eid}-{field}-{seq}',
        'doc_id': eid,
        'field': field,
        'label': p['_label'].get(field, field),
        'value': value,
        'initial_value': '',
        'span_id': None,
        'page': page if page is not None else qpage,
        'box': None,
        'quote': quote,
        'score': None,
        'grounded': ingest.is_grounded(field, value, quote),
        'engine': 'lawyer',
        'status': status,
    }
    rec['fingerprint'] = record_fp(rec)
    c['records'].append(rec)
    sync_doc_from_records(c, doc)
    c['confirmations'].append({
        'at': at,
        'target_type': 'record',
        'target_id': rec['id'],
        'action': 'edit',
        'old': {},
        'new': {'field': field, 'value': value, 'status': status},
        'reason': reason,
        'page': rec['page'],
        'actor': '律师',
    })
    return rec


def _doc_status(doc, recs):
    if doc.get('doubtful') or any(r['status'] == 'doubtful' for r in recs):
        return 'doubtful'
    if doc.get('checked') and all(r['status'] == 'confirmed' for r in recs):
        return 'confirmed'
    return 'pending'


def build_facts(c, p):
    """S4 事实构建：从记载生成记载型事实与推论型事实，每个事实带内容指纹。"""
    docs = c.get('docs', [])
    calc_cfg = p['计算']
    add_kinds = calc_cfg['加']
    sub_kinds = calc_cfg['减']
    excl_kinds = calc_cfg['不计入']
    party_kind = p['主体来源']

    facts = []

    def push(fid, label, statement, nature, status, value, supports=None, opposes=None, **extra):
        item = {
            'id': fid,
            'label': label,
            'statement': statement,
            'nature': nature,       # recorded | inferred | statement | opposing
            'status': status,       # pending | confirmed | doubtful | retracted
            'value': value,
            'supports': supports or [],
            'opposes': opposes or [],
            **extra,
        }
        # 指纹绑定事实的核心语义：性质、状态、值、反驳记载、计算输入（不因新增一致佐证误判过期）
        rec_fps = {r['id']: r['fingerprint'] for r in c.get('records', [])}
        item['fingerprint'] = fp({
            'id': fid,
            'nature': nature,
            'status': status,
            'value': value,
            'opposes': [(rid, rec_fps.get(rid, '')) for rid in item['opposes']],
            'inputs': extra.get('inputs', []),
        })
        facts.append(item)
        return item

    # 1. 主体与订单号事实（以「主体来源」为准，其他材料中相同值记为支持、不同值记为反驳）
    primary_docs = [d for d in docs if d['kind'] == party_kind]
    primary_doc = primary_docs[0] if len(primary_docs) == 1 else (primary_docs[0] if primary_docs else None)
    for fid, field, label in [
        ('F-PARTY-SELLER', 'seller', '卖方主体'),
        ('F-PARTY-BUYER', 'buyer', '买方主体'),
        ('F-ORDER', 'order', '案涉订单编号'),
    ]:
        val = ''
        supports, opposes = [], []
        status = 'pending'
        if primary_doc:
            precs = [r for r in active_records(c, primary_doc['id'], field) if r.get('value')]
            if precs:
                val = precs[0]['value']
                supports.append(precs[0]['id'])
                status = _doc_status(primary_doc, precs)
        for d in docs:
            if primary_doc and d['id'] == primary_doc['id']:
                continue
            for r in active_records(c, d['id'], field):
                if not r.get('value'):
                    continue
                if val and r['value'] == val:
                    supports.append(r['id'])
                elif val and r['value'] != val:
                    opposes.append(r['id'])
        if opposes and status == 'confirmed':
            # 有冲突记载时仍需律师核清，不视为无争议已核
            status = 'pending'
        stmt = f'{label}：{val}' if val else f'{label}：待核'
        push(fid, label, stmt, 'recorded', status, val, supports, opposes, field=field, doc_id=primary_doc['id'] if primary_doc else '')

    # 2. 逐份材料的金额、交付、时间线、清单、证据目录行事实
    bound_cur = 1
    calc_inputs = []
    total_amt, paid_amt, ret_amt = Decimal('0'), Decimal('0'), Decimal('0')
    amt_kinds = {**add_kinds, **sub_kinds, **excl_kinds}

    for d in docs:
        eid, kind = d['id'], d['kind']
        pg = int(d.get('pages') or 0)
        if pg > 0:
            bound_end = bound_cur + pg - 1
            bound_txt = str(bound_cur) if pg == 1 else f'{bound_cur}–{bound_end}'
            bound_cur = bound_end + 1
        else:
            bound_txt = '【待核对】'

        # 2a. 金额类事实
        amt_recs = [r for r in active_records(c, eid, 'amount') if r.get('value')]
        amt_sum = sum((Decimal(r['value']) for r in amt_recs), Decimal('0')) if amt_recs else Decimal('0')
        amt_str = f'{amt_sum:.2f}' if amt_recs else ''
        if kind in amt_kinds or amt_recs:
            role_label = amt_kinds.get(kind, '金额记载')
            st = _doc_status(d, amt_recs) if amt_recs else ('doubtful' if d.get('doubtful') else 'pending')
            stmt = f'{eid} {d["title"]}（{role_label}）：{fmt_money(amt_str)} 元' if amt_str else f'{eid} {d["title"]}（{role_label}）：缺金额'
            f_amt = push(
                f'F-{eid}-AMT',
                f'{eid} {role_label}',
                stmt,
                'recorded',
                st,
                amt_str,
                [r['id'] for r in amt_recs],
                doc_id=eid,
                kind=kind,
                field='amount',
                in_balance=(kind in add_kinds or kind in sub_kinds),
            )
            if kind in add_kinds:
                total_amt += amt_sum
                calc_inputs.append({'fact_id': f_amt['id'], 'label': f'{eid} {role_label}', 'amount': amt_str or '0.00', 'sign': '+', 'fingerprint': f_amt['fingerprint'], 'status': st})
            elif kind in sub_kinds:
                if kind == '回单':
                    paid_amt += amt_sum
                else:
                    ret_amt += amt_sum
                calc_inputs.append({'fact_id': f_amt['id'], 'label': f'{eid} {role_label}', 'amount': amt_str or '0.00', 'sign': '-', 'fingerprint': f_amt['fingerprint'], 'status': st})

        # 2b. 交付/签收事实（送货单）
        if kind == '送货单':
            note_recs = [r for r in active_records(c, eid, 'note') if r.get('value')]
            note_val = note_recs[0]['value'] if note_recs else ''
            st = _doc_status(d, note_recs) if note_recs else ('doubtful' if d.get('doubtful') else 'pending')
            stmt = f'{eid} 签收记载：{note_val}' if note_val else f'{eid} 签收记载：未识别到签收人'
            push(f'F-{eid}-DELIVERY', f'{eid} 签收记载', stmt, 'recorded', st, note_val, [r['id'] for r in note_recs], doc_id=eid, kind=kind, field='note')

        # 2c. 时间线事实（只依赖 date / title / id，改无关备注不触发变化）
        date_recs = [r for r in active_records(c, eid, 'date') if r.get('value')]
        date_val = date_recs[0]['value'] if date_recs else ''
        if date_val:
            st = _doc_status(d, date_recs)
            push(
                f'F-{eid}-EVENT',
                f'{eid} 凭证日期',
                f'{date_val} {d["title"]}（{eid}）',
                'recorded',
                st,
                {'date': date_val, 'title': d['title'], 'id': eid},
                [r['id'] for r in date_recs],
                doc_id=eid,
                kind=kind,
                field='date',
            )

        # 2d. 材料清单元数据事实（只依赖 id / title，供起诉状随案材料清单段使用）
        push(
            f'F-{eid}-META',
            f'{eid} 材料名称',
            f'{eid}{d["title"]}',
            'recorded',
            'confirmed' if d.get('checked') else ('doubtful' if d.get('doubtful') else 'pending'),
            {'id': eid, 'title': d['title']},
            doc_id=eid,
            kind=kind,
        )

        # 2e. 证据目录单行事实（供 evidence.row.{eid} 精确追踪）
        purpose = p['材料类型'].get(kind, p['材料类型']['其他'])['证明目的']
        row_recs = active_records(c, eid)
        row_val = {
            'id': eid,
            'title': d['title'],
            'kind': kind,
            'date': date_val,
            'amount': fmt_money(amt_str) if amt_str else '',
            'pages': pg,
            'bound_pages': bound_txt,
            'purpose': purpose,
            'note': d.get('note', ''),
        }
        push(
            f'F-{eid}-ROW',
            f'证据目录 {eid} 行',
            f'{eid} {d["title"]}（{kind}）',
            'recorded',
            _doc_status(d, row_recs) if row_recs else ('confirmed' if d.get('checked') else 'pending'),
            row_val,
            [r['id'] for r in row_recs],
            doc_id=eid,
            kind=kind,
        )

    # 3. 卷宗计数推论事实（供证据目录尾部说明使用）
    total_pages = bound_cur - 1
    push(
        'F-DOCS-COUNT',
        '随案材料统计',
        f'共 {len(docs)} 份材料、原件计 {total_pages} 页',
        'inferred',
        'confirmed' if docs and all(d.get('checked') for d in docs) else 'pending',
        {'count': len(docs), 'pages': total_pages},
        inputs=[{'fact_id': f'F-{d["id"]}-META', 'pages': int(d.get('pages') or 0)} for d in docs],
    )

    # 4. 推论型事实：暂计货款差额（由程序按案由包公式计算，绝不计入发票）
    balance = total_amt - paid_amt - ret_amt
    add_kind_name = next(iter(add_kinds))
    contract_count = sum(1 for d in docs if d['kind'] == add_kind_name)
    if any(i['status'] == 'doubtful' for i in calc_inputs):
        bal_status = 'doubtful'
    elif contract_count == 1 and balance > 0 and calc_inputs and all(i['status'] == 'confirmed' for i in calc_inputs):
        bal_status = 'confirmed'
    else:
        bal_status = 'pending'

    bal_val = {
        'total': f'{total_amt:,.2f}',
        'paid': f'{paid_amt:,.2f}',
        'returned': f'{ret_amt:,.2f}',
        'balance': f'{balance:,.2f}',
        'raw_balance': f'{balance:.2f}',
    }
    push(
        'F-BALANCE',
        calc_cfg['名称'],
        f"{calc_cfg['名称']} {bal_val['balance']} 元（合同 {bal_val['total']} − 已付 {bal_val['paid']} − 退货 {bal_val['returned']}）",
        'inferred',
        bal_status,
        bal_val,
        formula=f"{next(iter(add_kinds.values()))} - {' - '.join(sub_kinds.values())}",
        inputs=calc_inputs,
    )

    # 5. 附加自定义事实（例如陈述型、对方主张，用于测试与扩展）
    for cf in c.get('custom_facts', []):
        push(
            cf['id'],
            cf.get('label', cf['id']),
            cf.get('statement', ''),
            cf.get('nature', 'statement'),
            cf.get('status', 'pending'),
            cf.get('value', ''),
            cf.get('supports', []),
            cf.get('opposes', []),
        )

    return facts


def build_elements(c, facts_map, p):
    """S5 要件映射：按案由包要件定义计算各要件证明状态。"""
    docs = c.get('docs', [])
    out = []
    for el in p['要件']:
        expected_kinds = el.get('期望材料', [])
        judge_kinds = el.get('判断材料', expected_kinds)
        related_kinds = el.get('相关材料') or expected_kinds
        expected_docs = [d for d in docs if d['kind'] in expected_kinds]
        related_docs = [d for d in docs if d['kind'] in related_kinds]
        has_evidence = any(d['kind'] in judge_kinds for d in docs)

        reasons = []
        if not expected_kinds:
            # 消极事实（如「无其他扣减」），卷里没退货单不等于已证明无扣减，须律师判断
            judge_docs = [d for d in docs if d['kind'] in judge_kinds]
            if any(not d.get('checked') or d.get('doubtful') for d in judge_docs):
                status = 'weak'
                reasons.append('相关扣减材料待核对或存疑')
            else:
                status = 'needs_judgment'
                reasons.append('需排查是否存在未入卷的退货、折让或质量异议')
        elif not expected_docs:
            status = 'missing'
            reasons.append(f"缺少{' / '.join(expected_kinds)}")
        else:
            weak_reasons = []
            for d in expected_docs:
                if d.get('doubtful'):
                    weak_reasons.append(f'{d["id"]} 标为存疑')
                elif not d.get('checked'):
                    weak_reasons.append(f'{d["id"]} 尚未核对')
                spec = p['材料类型'].get(d['kind'], {})
                for key_cn in spec.get('关键', []):
                    field = p['字段'][key_cn]
                    if not d.get(field):
                        weak_reasons.append(f'{d["id"]} 缺关键字段「{key_cn}」')
            if weak_reasons:
                status = 'weak'
                reasons.extend(weak_reasons)
            else:
                status = 'verified'

        fact_ids = [
            f['id'] for f in facts_map.values()
            if f.get('doc_id') in {d['id'] for d in related_docs}
            and f['id'].endswith(('-AMT', '-DELIVERY'))
        ]
        out.append({
            'name': el['名称'],
            'dispute': el.get('争点', ''),
            'status': status,
            'status_label': ELEMENT_STATUS_LABEL[status],
            'expected_kinds': expected_kinds,
            'related_doc_ids': [d['id'] for d in related_docs],
            'fact_ids': fact_ids,
            'has_evidence': has_evidence,
            'our_side': el.get('我方_有材料' if has_evidence else '我方_缺材料', ''),
            'opposing': el.get('常见抗辩', ''),
            'supplement': el.get('补证', ''),
            'client_prompt': el.get('补证话术', ''),
            'reasons': reasons,
        })
    return out


def build_draft_sections(c, facts_map, p):
    """构建两份文书的段落依赖图（每段绑定引用事实 ID 及其当前指纹）。"""
    docs = c.get('docs', [])
    dated_fids = [f'F-{d["id"]}-EVENT' for d in sorted(docs, key=lambda x: x.get('date', '')) if d.get('date') and f'F-{d["id"]}-EVENT' in facts_map]
    delivery_fids = [f'F-{d["id"]}-DELIVERY' for d in docs if d['kind'] == '送货单' and f'F-{d["id"]}-DELIVERY' in facts_map]
    meta_fids = [f'F-{d["id"]}-META' for d in docs if f'F-{d["id"]}-META' in facts_map]

    def make_sec(sec_id, title, dep_ids, assertion=False):
        deps = {fid: facts_map[fid]['fingerprint'] for fid in dep_ids if fid in facts_map}
        dep_vals = {fid: {'label': facts_map[fid]['label'], 'statement': facts_map[fid]['statement']} for fid in dep_ids if fid in facts_map}
        return {
            'id': sec_id,
            'title': title,
            'deps': list(deps.keys()),
            'dep_fingerprints': deps,
            'dep_snapshots': dep_vals,
            'assertion': assertion,
            'fingerprint': fp({'id': sec_id, 'deps': deps}),
        }

    complaint = [
        make_sec('complaint.parties', '原被告主体信息', ['F-PARTY-SELLER', 'F-PARTY-BUYER'], assertion=True),
        make_sec('complaint.claim', '诉讼请求（第 1 项货款差额）', ['F-ORDER', 'F-BALANCE'], assertion=True),
        make_sec('complaint.calc', '事实与理由 · 账目计算段', ['F-PARTY-SELLER', 'F-PARTY-BUYER', 'F-ORDER', 'F-BALANCE'], assertion=True),
        make_sec('complaint.timeline', '事实与理由 · 凭证时间线', dated_fids, assertion=False),
        make_sec('complaint.delivery', '事实与理由 · 送货与签收记载', delivery_fids, assertion=False),
        make_sec('complaint.materials', '事实与理由 · 随案材料清单', meta_fids, assertion=False),
        make_sec('complaint.signoff', '具状人落款', ['F-PARTY-SELLER'], assertion=True),
    ]

    evidence = [
        make_sec('evidence.header', '表头 · 订单与双方信息', ['F-ORDER', 'F-PARTY-SELLER', 'F-PARTY-BUYER'], assertion=False),
        make_sec('evidence.summary', '账目摘要与签收记载', ['F-BALANCE', *delivery_fids], assertion=False),
        *[make_sec(f'evidence.row.{d["id"]}', f'证据条目 {d["id"]} {d["title"]}', [f'F-{d["id"]}-ROW'], assertion=False) for d in docs],
        make_sec('evidence.footer', '材料份数、总页数与提交人', ['F-DOCS-COUNT', 'F-PARTY-SELLER'], assertion=False),
    ]
    return {'complaint': complaint, 'evidence': evidence}


def compute_export_status(c, sections_by_kind, facts_map):
    """按段落依赖指纹精确计算每份文书的过期状态与变更明细。"""
    out = {}
    for kind in ('evidence', 'complaint'):
        cur_secs = sections_by_kind[kind]
        cur_map = {s['id']: s for s in cur_secs}
        saved = c.get('exports', {}).get(kind)
        if not saved:
            out[kind] = {
                'exported': False,
                'exported_version': None,
                'stale': False,
                'stale_sections': [],
                'fresh_sections': [{'id': s['id'], 'title': s['title']} for s in cur_secs],
                'total_sections': len(cur_secs),
            }
            continue
        # 兼容旧整数版本格式
        if isinstance(saved, int):
            stale = saved != c.get('version')
            out[kind] = {
                'exported': True,
                'exported_version': saved,
                'stale': stale,
                'legacy': True,
                'stale_sections': [{'id': s['id'], 'title': s['title'], 'reason': 'changed', 'changed_facts': []} for s in cur_secs] if stale else [],
                'fresh_sections': [] if stale else [{'id': s['id'], 'title': s['title']} for s in cur_secs],
                'total_sections': len(cur_secs),
            }
            continue

        saved_secs = saved.get('sections', {})
        stale_secs, fresh_secs = [], []
        for s in cur_secs:
            sid = s['id']
            if sid not in saved_secs:
                stale_secs.append({'id': sid, 'title': s['title'], 'reason': 'added', 'changed_facts': []})
            elif saved_secs[sid].get('fingerprint') != s['fingerprint']:
                old_deps = saved_secs[sid].get('dep_fingerprints', {})
                old_snaps = saved_secs[sid].get('dep_snapshots', {})
                new_deps = s['dep_fingerprints']
                changed_facts = []
                for fid in sorted(set(old_deps) | set(new_deps)):
                    if old_deps.get(fid) != new_deps.get(fid):
                        cur_f = facts_map.get(fid)
                        old_info = old_snaps.get(fid, {})
                        changed_facts.append({
                            'id': fid,
                            'label': (cur_f['label'] if cur_f else old_info.get('label', fid)),
                            'old': old_info.get('statement', '（新增）'),
                            'new': cur_f['statement'] if cur_f else '（已移除）',
                        })
                stale_secs.append({'id': sid, 'title': s['title'], 'reason': 'changed', 'changed_facts': changed_facts})
            else:
                fresh_secs.append({'id': sid, 'title': s['title']})
        for sid, sinfo in saved_secs.items():
            if sid not in cur_map:
                stale_secs.append({'id': sid, 'title': sinfo.get('title', sid), 'reason': 'removed', 'changed_facts': []})

        out[kind] = {
            'exported': True,
            'exported_version': saved.get('version'),
            'exported_at': saved.get('exported_at', ''),
            'stale': bool(stale_secs),
            'stale_sections': stale_secs,
            'fresh_sections': fresh_secs,
            'total_sections': len(cur_secs),
        }
    return out


def build_exceptions(c, facts_map, elements, export_status, p):
    """生成结构化例外队列，按 P0 > P1 > P2 排序。"""
    docs = c.get('docs', [])
    ex = []
    add_kind = next(iter(p['计算']['加']))
    party_kind = p['主体来源']

    def push(ex_id, priority, kind, title, detail, impact, blocking=False, target=None, actions=None):
        ex.append({
            'id': ex_id,
            'priority': priority,
            'kind': kind,
            'title': title,
            'detail': detail,
            'impact': impact,
            'blocking': blocking,
            'target': target or {},
            'actions': actions or [],
        })

    # 1. 页数守恒 / 识别失败页（P0）
    for d in docs:
        prs = d.get('page_records', [])
        if len(prs) != int(d.get('pages') or 0):
            push(f'EX-P0-pages-{d["id"]}', 'P0', 'page_conservation', f'{d["id"]} 页数记录不一致', f'登记 {d["pages"]} 页，实际记录 {len(prs)} 页', '全卷完整性', True, {'doc_id': d['id'], 'page': 0, 'tab': 0}, ['去原页核对'])
        failed = [pr for pr in prs if pr['status'] == 'failed']
        if failed and not d.get('checked'):
            pnos = '、'.join(str(pr['page'] + 1) for pr in failed)
            push(f'EX-P0-blank-{d["id"]}', 'P0', 'page_failed', f'{d["id"]} 第 {pnos} 页未识别到文字', '可能为扫描模糊、印章遮挡或空白页，请人工查看原件', f'{d["id"]} 完整性', False, {'doc_id': d['id'], 'page': failed[0]['page'], 'tab': 0}, ['去原页核对'])

    # 2. 账目/主合同结构异常（P0 阻断）
    if sum(1 for d in docs if d['kind'] == add_kind) != 1:
        push('EX-P0-contract-count', 'P0', 'calc_invalid', f'当前仅支持一份主{add_kind}，请核对分类', f'当前识别为「{add_kind}」的材料共 {sum(1 for d in docs if d["kind"] == add_kind)} 份', '诉请①', True, {'tab': 0}, ['去原页核对'])

    bal_fact = facts_map['F-BALANCE']
    if Decimal(bal_fact['value']['raw_balance']) <= 0:
        push('EX-P0-nonpos-balance', 'P0', 'calc_invalid', '未形成正数差额', bal_fact['statement'], '诉请①', True, {'tab': 1}, ['核对账目'])

    # 3. 应有未有（关键/必填字段缺失）与同材料多金额、存疑记载
    for d in docs:
        eid, kind = d['id'], d['kind']
        spec = p['材料类型'].get(kind, p['材料类型']['其他'])
        # 存疑（P0 阻断）
        doc_recs = active_records(c, eid)
        if d.get('doubtful') or any(r['status'] == 'doubtful' for r in doc_recs):
            push(f'EX-P0-doubt-{eid}', 'P0', 'doubtful_record', f'{eid} {d["title"]} 标为存疑', '律师已标记存疑，对外出稿前需核清', f'{eid} 确认状态', True, {'doc_id': eid, 'page': d.get('page', 0), 'tab': 0}, ['去原页核对'])

        # 同材料多条金额记载（P0/P1）
        amt_recs = [r for r in active_records(c, eid, 'amount') if r.get('value')]
        if len(amt_recs) > 1 and not all(r['status'] == 'confirmed' for r in amt_recs):
            vals = '、'.join(fmt_money(r['value']) for r in amt_recs)
            push(f'EX-P0-multiamt-{eid}', 'P0', 'multi_amount', f'{eid} 识别出 {len(amt_recs)} 笔金额', f'金额分别为 {vals} 元，请对照原件确认归属与合并方式', '诉请①', True, {'doc_id': eid, 'page': amt_recs[0]['page'], 'tab': 0}, ['去原页核对'])

        # 必填 / 关键 / 应有字段缺失（核心防漏读机制）
        for tier, prio_unconf, prio_conf, is_block_req in [
            ('必填', 'P0', 'P0', True),
            ('关键', 'P0', 'P1', False),
            ('应有', 'P2', 'P2', False),
        ]:
            for cn in spec.get(tier, []):
                field = p['字段'][cn]
                # 避免已在更高档报过
                if tier == '关键' and cn in spec.get('必填', []):
                    continue
                if tier == '应有' and (cn in spec.get('必填', []) or cn in spec.get('关键', [])):
                    continue
                if not d.get(field):
                    if is_block_req:
                        title = f'{eid} 缺{cn}'
                        detail = f'{kind}必须明确「{cn}」（未识别到，可能漏读或原件缺失）'
                        prio = prio_conf if d.get('checked') else prio_unconf
                        blocking = True
                    elif tier == '关键':
                        if d.get('checked'):
                            title = f'{eid} 原件缺少关键记载「{cn}」'
                            detail = '律师已看过原件，仍为空；会影响对应要件证明力'
                            prio = prio_conf
                        else:
                            title = f'{eid} 未识别到「{cn}」（疑似漏识别）'
                            detail = '漏读不会留下低分提示，请对照原件确认是否有此记载'
                            prio = prio_unconf
                        blocking = False
                    else:
                        title = f'{eid} 缺应有字段「{cn}」'
                        detail = f'{kind}通常应记载「{cn}」，请按需补充'
                        prio = prio_unconf
                        blocking = False
                    push(
                        f'EX-{prio}-miss-{eid}-{field}',
                        prio,
                        'missing_key_field' if tier in ('必填', '关键') else 'missing_expected_field',
                        title,
                        detail,
                        '诉请①' if field == 'amount' else f'{eid} 完整性',
                        blocking,
                        {'doc_id': eid, 'page': d.get('page', 0), 'tab': 0},
                        ['去原页核对'],
                    )

    # 4. 跨材料主体/订单号不一致（P1 阻断）与合同-发票金额不一致（P1 提示）
    for field, cn in [('buyer', '买方'), ('seller', '卖方'), ('order', '订单编号')]:
        vals = sorted({d[field] for d in docs if d.get(field)})
        if len(vals) > 1:
            push(f'EX-P1-conflict-{field}', 'P1', 'field_conflict', f'{cn}不一致', f'不同材料记载了多个值：{" vs ".join(vals)}', '主体与交易关联', True, {'tab': 0}, ['核对材料'])

    contracts = [d for d in docs if d['kind'] == add_kind and d.get('amount')]
    invoices = [d for d in docs if d['kind'] == '发票' and d.get('amount')]
    if len(contracts) == 1 and len(invoices) == 1 and Decimal(contracts[0]['amount']) != Decimal(invoices[0]['amount']):
        push(
            'EX-P1-amt-contract-invoice',
            'P1',
            'amount_conflict',
            '合同总价与发票金额不一致',
            f'{contracts[0]["id"]} 合同 {fmt_money(contracts[0]["amount"])} 元，与 {invoices[0]["id"]} 发票 {fmt_money(invoices[0]["amount"])} 元不符',
            '诉请①',
            False,
            {'doc_id': contracts[0]['id'], 'page': contracts[0].get('page', 0), 'box': contracts[0].get('box'), 'tab': 0},
            ['去原页核对'],
        )

    # 5. 待核对材料（P1 阻断）
    for d in docs:
        if not d.get('checked') and not d.get('doubtful'):
            push(
                f'EX-P1-unconf-{d["id"]}',
                'P1',
                'unconfirmed_doc',
                f'{d["id"]} {d["title"]} 待对图核对',
                f'{d["kind"]} · {d["pages"]} 页，核对原件记载后方可引用进起诉状',
                '诉请与文书',
                True,
                {'doc_id': d['id'], 'page': d.get('page', 0), 'box': d.get('box'), 'tab': 0},
                ['去原页核对'],
            )

    # 6. 段落级文书过期（P1）
    for kind, label in [('complaint', '民事起诉状'), ('evidence', '证据目录')]:
        st = export_status[kind]
        if st['stale']:
            titles = '、'.join(s['title'] for s in st['stale_sections'][:3])
            more = f' 等 {len(st["stale_sections"])} 处' if len(st['stale_sections']) > 3 else ''
            push(
                f'EX-P1-stale-{kind}',
                'P1',
                'stale_draft',
                f'{label} 有 {len(st["stale_sections"])} 处已过期',
                f'受影响段落：{titles}{more}；其余 {len(st["fresh_sections"])} 处未受影响',
                label,
                False,
                {'tab': 2, 'draft_kind': kind},
                ['查看差异并重出'],
            )

    # 7. 薄弱/缺失要件 → 补证任务（P2）
    for el in elements:
        if el['status'] in ('missing', 'weak') and el['client_prompt']:
            push(
                f'EX-P2-el-{el["name"]}',
                'P2',
                'weak_element',
                f'要件「{el["name"]}」{el["status_label"]}',
                '；'.join(el['reasons']),
                f'要件：{el["name"]}',
                False,
                {'tab': 1, 'client_prompt': el['client_prompt']},
                ['复制补证话术'],
            )

    ex.sort(key=lambda x: (PRIORITY_ORDER[x['priority']], 0 if x['blocking'] else 1, x['id']))
    return ex


def check_export_allowed(kind, facts_map, sections_by_kind, exceptions):
    """硬规则：检查是否允许生成对外/正式草稿，返回阻断理由列表。"""
    if kind != 'complaint':
        return []
    reasons = [e['title'] for e in exceptions if e['blocking']]
    # 断言可溯不变式：所有 assertion 段落引用的事实必须是 recorded/inferred 且 confirmed
    for sec in sections_by_kind['complaint']:
        if not sec['assertion']:
            continue
        for fid in sec['deps']:
            f = facts_map.get(fid)
            if not f:
                reasons.append(f'段落「{sec["title"]}」引用的事实 {fid} 不存在')
            elif f['nature'] not in ('recorded', 'inferred'):
                reasons.append(f'段落「{sec["title"]}」不得引用{f["nature"]}事实 {fid}')
            elif f['status'] != 'confirmed':
                msg = f'{f["label"]}尚未确认（状态：{f["status"]}）'
                if msg not in reasons and not any('待对图核对' in r or '缺' in r or '存疑' in r or '不一致' in r or '差额' in r or '主合同' in r for r in reasons):
                    reasons.append(msg)
    # 去重保序
    seen, uniq = set(), []
    for r in reasons:
        if r not in seen:
            seen.add(r)
            uniq.append(r)
    return uniq


def summarize(c, p=None):
    """一次计算完整案件图景：facts、elements、sections、export_status、exceptions 与兼容 calc。"""
    p = p or pack_mod.load(c.get('pack') or pack_mod.DEFAULT)
    migrate(c, p)
    facts = build_facts(c, p)
    facts_map = {f['id']: f for f in facts}
    elements = build_elements(c, facts_map, p)
    sections_by_kind = build_draft_sections(c, facts_map, p)
    export_status = compute_export_status(c, sections_by_kind, facts_map)
    exceptions = build_exceptions(c, facts_map, elements, export_status, p)
    blocking_issues = check_export_allowed('complaint', facts_map, sections_by_kind, exceptions)

    bal = facts_map['F-BALANCE']['value']
    total_pages = sum(int(d.get('pages') or 0) for d in c['docs'])
    parsed_pages = sum(sum(1 for pr in d.get('page_records', []) if pr['status'] == 'parsed') for d in c['docs'])
    failed_pages = sum(sum(1 for pr in d.get('page_records', []) if pr['status'] == 'failed') for d in c['docs'])
    excluded_pages = sum(sum(1 for pr in d.get('page_records', []) if pr['status'] == 'excluded') for d in c['docs'])

    calc = {
        'seller': facts_map['F-PARTY-SELLER']['value'],
        'buyer': facts_map['F-PARTY-BUYER']['value'],
        'order': facts_map['F-ORDER']['value'],
        'total': bal['total'],
        'paid': bal['paid'],
        'returned': bal['returned'],
        'balance': bal['balance'],
        'issues': blocking_issues,
        'pages': {
            'total': total_pages,
            'parsed': parsed_pages,
            'failed': failed_pages,
            'excluded': excluded_pages,
            'conserved': (parsed_pages + failed_pages + excluded_pages == total_pages),
        },
        'records_confirmed': sum(1 for r in active_records(c) if r['status'] == 'confirmed'),
        'records_total': len(active_records(c)),
        'elements_verified': sum(1 for e in elements if e['status'] == 'verified'),
        'elements_total': len(elements),
    }

    return {
        'pack_meta': {
            'name': c['pack'],
            'title': p['案由'],
            'version': p['版本'],
            'party': p.get('代理方', '卖方'),
            'kinds': p['_kinds'],
            'calc_note': p['计算'].get('说明', ''),
        },
        'calc': calc,
        'facts': facts,
        'elements': elements,
        'exceptions': exceptions,
        'sections': sections_by_kind,
        'export_status': export_status,
    }


def verify_invariants(c, p=None):
    """程序级不变式自检（供测试与换引擎回归调用），返回违规列表（空 = 全通过）。"""
    p = p or pack_mod.load(c.get('pack') or pack_mod.DEFAULT)
    graph = summarize(c, p)
    violations = []

    # 不变式 1：页数守恒
    pg = graph['calc']['pages']
    if not pg['conserved']:
        violations.append(f'页数不守恒：{pg}')
    for d in c['docs']:
        prs = d.get('page_records', [])
        if len(prs) != int(d.get('pages') or 0):
            violations.append(f'{d["id"]} 页记录数 {len(prs)} != 页数 {d["pages"]}')

    # 不变式 2：记载原文可查标记准确
    for r in c.get('records', []):
        expected = ingest.is_grounded(r['field'], r.get('value', ''), r.get('quote', ''))
        if bool(r.get('grounded')) != expected:
            violations.append(f'{r["id"]} grounded={r.get("grounded")} 与原文比对结果 {expected} 不符')

    # 不变式 3：发票绝不参与差额相加
    bal_fact = next(f for f in graph['facts'] if f['id'] == 'F-BALANCE')
    for inp in bal_fact.get('inputs', []):
        f = next((x for x in graph['facts'] if x['id'] == inp['fact_id']), None)
        if f and f.get('kind') in p['计算'].get('不计入', {}):
            violations.append(f'不计入材料 {f["id"]} 混入了差额计算')

    return violations
