"""端到端流程与办案骨架不变式测试（使用临时目录，不影响真实案卷）。"""

import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import copy, json
from docx import Document
import app
from folio.classic import pack as pack_mod
from folio.classic import skeleton


def test_pack_validation():
    p = pack_mod.load()
    assert p['案由'].startswith('买卖合同纠纷')
    assert '合同' in p['_kinds'] and '其他' in p['_kinds']
    bad = copy.deepcopy(p)
    bad['材料类型']['合同']['关键'] = ['不存在的字段']
    try:
        pack_mod.validate(bad, '坏案由包')
        raise AssertionError('畸形案由包应当被拦截')
    except pack_mod.PackError:
        pass


def test_legacy_migration():
    data_dir = Path('data')
    if not data_dir.exists():
        return
    for p in data_dir.glob('*/case.json'):
        raw = json.loads(p.read_text(encoding='utf-8'))
        c = skeleton.migrate(copy.deepcopy(raw))
        graph = skeleton.summarize(c)
        assert not skeleton.verify_invariants(c), f'旧案卷迁移违规: {p}'
        assert graph['calc']['pages']['conserved']
        assert len(c['records']) > 0


def run():
    test_pack_validation()
    test_legacy_migration()

    client = app.app.test_client()

    def post(path, version=0, **kw):
        return client.post('/api/' + path, headers={'X-Case': 'local', 'X-Version': str(version)}, **kw)

    samples = sorted(Path('samples').glob('*.pdf'))

    def files(seq):
        return [(BytesIO(p.read_bytes()), p.name) for p in seq]

    # 1. 导入前 4 份 + 1 份重复文件
    r = post('import', data={'files': files(samples[:4] + [samples[0]])})
    case = r.get_json()
    assert len(case['errors']) == 1 and len(case['docs']) == 4
    assert sum(d['pages'] for d in case['docs']) == 5
    assert case['calc']['balance'] == '78,000.00', case['calc']
    assert case['calc']['pages']['conserved'] is True
    assert not skeleton.verify_invariants(app.load(case['id']))

    # 不变式：抽取记载全部带定位且原文可查
    assert len(case['records']) >= 15
    assert all(rec['grounded'] is True and rec['span_id'] for rec in case['records'])

    # 不变式：发票绝不进入差额计算输入
    bal_fact = next(f for f in case['facts'] if f['id'] == 'F-BALANCE')
    assert all(i['fact_id'] != 'F-E03-AMT' for i in bal_fact['inputs'])

    key = case['id']
    # 旧版本防护 / 未核阻断 / 非法金额拦截
    assert post(key + '/export/complaint', 1, json={}).status_code == 400
    assert post(key + '/review/E01', 0, json={}).status_code == 400
    assert post(key + '/review/E01', 1, json={'amount': '-1'}).status_code == 400

    # 2. 逐份核对 E01–E04
    for d in case['docs']:
        case = post(key + '/review/' + d['id'], case['version'], json={'reason': '对照原件无误'}).get_json()
    assert not case['calc']['issues'], case['calc']['issues']
    assert len(case['confirmations']) == 4
    assert all(cf['reason'] == '对照原件无误' for cf in case['confirmations'])

    # 3. 存疑阻断测试：把 E04 标为存疑 → 起诉状必须被阻断；恢复 confirmed 后放行
    case = post(key + '/review/E04', case['version'], json={'status': 'doubtful', 'reason': '待核付款附言'}).get_json()
    assert any(e['kind'] == 'doubtful_record' and e['priority'] == 'P0' for e in case['exceptions'])
    assert post(key + '/export/complaint', case['version'], json={}).status_code == 400
    case = post(key + '/review/E04', case['version'], json={'status': 'confirmed', 'reason': '已核附言一致'}).get_json()
    assert not case['calc']['issues']

    # 4. 导出两份 Word，建立段落级指纹基准
    for kind in ('complaint', 'evidence'):
        r = post(key + '/export/' + kind, case['version'], json={})
        assert r.status_code == 200
    case = client.get('/api/' + key).get_json()
    assert case['export_status']['complaint']['stale'] is False
    assert case['export_status']['evidence']['stale'] is False

    # 5. 精准过期测试 A：改 E01 合同的无关备注 → 起诉状 0 段落过期，证据目录仅 E01 一行过期
    case = post(key + '/review/E01', case['version'], json={'note': '内部核查：原件盖公章'}).get_json()
    assert case['export_status']['complaint']['stale'] is False, case['export_status']['complaint']
    assert [s['id'] for s in case['export_status']['evidence']['stale_sections']] == ['evidence.row.E01']

    # 6. 精准过期测试 B：改 E03 发票金额 → 起诉状仍 0 段落过期；出现合同-发票金额不一致 P1 例外
    case = post(key + '/review/E03', case['version'], json={'amount': '120000.00'}).get_json()
    assert case['export_status']['complaint']['stale'] is False, case['export_status']['complaint']
    assert any(e['kind'] == 'amount_conflict' and e['priority'] == 'P1' for e in case['exceptions'])
    # 改回 128000.00，冲突消失
    case = post(key + '/review/E03', case['version'], json={'amount': '128000.00'}).get_json()
    assert not any(e['kind'] == 'amount_conflict' for e in case['exceptions'])

    # 重新导出证据目录让两份文书都在基准线
    assert post(key + '/export/evidence', case['version'], json={}).status_code == 200

    # 7. 精准过期测试 C：补入 E05 退货确认单并确认 8,000 元
    case = post('import', case['version'], data={'id': key, 'files': files(samples[4:])}).get_json()
    assert case['calc']['balance'] == '70,000.00'
    case = post(key + '/review/E05', case['version'], json={}).get_json()

    comp_stale = {s['id'] for s in case['export_status']['complaint']['stale_sections']}
    comp_fresh = {s['id'] for s in case['export_status']['complaint']['fresh_sections']}
    assert comp_stale == {'complaint.claim', 'complaint.calc', 'complaint.timeline', 'complaint.materials'}, comp_stale
    assert comp_fresh == {'complaint.parties', 'complaint.delivery', 'complaint.signoff'}, comp_fresh

    ev_stale = {s['id']: s['reason'] for s in case['export_status']['evidence']['stale_sections']}
    ev_fresh = {s['id'] for s in case['export_status']['evidence']['fresh_sections']}
    assert ev_stale == {'evidence.summary': 'changed', 'evidence.row.E05': 'added', 'evidence.footer': 'changed'}, ev_stale
    assert {'evidence.header', 'evidence.row.E01', 'evidence.row.E02', 'evidence.row.E03', 'evidence.row.E04'} == ev_fresh, ev_fresh

    # 8. 精准过期测试 D：重出两份后，仅把 E05 金额改为 8100.05（非原文值）
    for kind in ('complaint', 'evidence'):
        assert post(key + '/export/' + kind, case['version'], json={}).status_code == 200
    case = post(key + '/review/E05', case['version'], json={'amount': '8100.05', 'reason': '手工折让测试'}).get_json()
    assert case['calc']['balance'] == '69,899.95'
    # 不变式：手改金额不在原句中 → grounded 必须为 False
    e05_amt = next(r for r in case['records'] if r['doc_id'] == 'E05' and r['field'] == 'amount')
    assert e05_amt['grounded'] is False
    # 仅诉请与计算段过期，时间线/材料清单/主体/签收/落款全部未过期
    assert {s['id'] for s in case['export_status']['complaint']['stale_sections']} == {'complaint.claim', 'complaint.calc'}
    assert {s['id'] for s in case['export_status']['evidence']['stale_sections']} == {'evidence.summary', 'evidence.row.E05'}

    # 9. Word 回读数字一致与卷内页码核对
    for kind in ('complaint', 'evidence'):
        r = post(key + '/export/' + kind, case['version'], json={})
        assert r.status_code == 200
        doc = Document(BytesIO(r.data))
        full_text = ''.join(p.text for p in doc.paragraphs)
        assert '69,899.95' in full_text
        if kind == 'evidence':
            assert [c.text for c in doc.tables[0].rows[-1].cells][4:6] == ['1', '6']

    # 10. 应有未有 + 要件薄弱测试：清空 E02 送货单签收人 → 报缺失例外且「已交付」标为薄弱
    case = post(key + '/review/E02', case['version'], json={'note': ''}).get_json()
    assert any(e['kind'] == 'missing_key_field' and '签收人' in e['title'] for e in case['exceptions'])
    deliv_el = next(el for el in case['elements'] if el['name'] == '已交付')
    assert deliv_el['status'] == 'weak' and deliv_el['client_prompt']

    # 11. 单份材料多笔金额记载测试：给 E04 回单新增第二笔未核金额 → 差额实时扣减 + 报 multi_amount P0 例外
    case = post(key + '/record/add/E04', case['version'], json={'field': 'amount', 'value': '1000.00', 'status': 'pending'}).get_json()
    assert case['calc']['balance'] == '68,899.95'
    assert any(e['kind'] == 'multi_amount' and e['priority'] == 'P0' for e in case['exceptions'])
    assert post(key + '/export/complaint', case['version'], json={}).status_code == 400

    # 12. 最终不变式全检 + 页面访问
    assert not skeleton.verify_invariants(app.load(key))
    assert client.get('/api/' + key + '/page/E01/1').status_code == 200
    print('PASS 案由包校验、旧案迁移、页数守恒、原文可查、存疑阻断、段落级精准过期、应有未有、多笔金额与 Word 回读全通过')


if __name__ == '__main__':
    with TemporaryDirectory() as td:
        app.ROOT = Path(td)
        run()
