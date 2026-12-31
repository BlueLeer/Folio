"""旧卷升级、同名提醒、按页回查与劳动明细回归。"""
import hashlib
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tests.test_p0_issues_and_audit import _make_rule_audit_case
from folio.deliverables import deliverables as dl, drafts

def test_upgrade():
    from folio.trust import snapshot
    from folio.facts.case_facts import _infer_date_role
    assert _infer_date_role(dict(loc="证明书落款", q="处置意见")) == "issue"
    assert _infer_date_role(dict(q="日期不确定", date_role="print")) == "unknown"
    c=_make_rule_audit_case()
    c['custom_gaps']=[dict(key='Q-CUSTOM-1', category='核名',question='核对登记姓名')]
    assert dl.build_internal_brief(c)['summary']['identity_anomaly_count'] >= 1
    assert snapshot.resolve_case_snapshot(c,audience='external')['pending_gate']['has_pending_blockers']
    c['custom_gaps']=[]
    orig=next(r for r in dl.build_internal_brief(c)['conflicts'] if r['topic']=='企业名称相符')
    docs={d['id']:d for d in c['docs']}
    anchors=[]
    for t in orig['targets']:
        ref=docs[t['doc']]['refs'][t['page']]
        anchors.append(f"{ref[0]}p{ref[1]}:{t['item']}")
    sig='企业名称相符|'+','.join(sorted(set(anchors)))
    legacy='AUD-'+hashlib.sha1(sig.encode()).hexdigest()[:10]
    qkey=dl._audit_gap_key(legacy)
    c['gap_checks']={qkey:dict(status='received',question='旧卷已改写的问题',note='内部追踪')}
    dl.apply_audit_disposition(c,dict(audit_id=orig['id'],action='to_gap',reason='内部核对',question='不得覆盖'))
    assert list(c['gap_checks'])==[qkey]
    ib=dl.build_internal_brief(c)
    q=next(q for q in ib['client_questions'] if q['key']==qkey)
    assert q['status']=='received' and q['question']=='旧卷已改写的问题'
    assert len(dl.reconcile_audit_checks(c,audits=[dict(topic='同名',targets=[t]) for t in orig['targets']]))==2
    cp=docs['E02']['items'][0]
    cp['edited']=True
    cp['text']='手工补充的付款人'
    cp['values']['counterparty']=cp['text']
    docs['E02']['spans'][0]['text']='对方户名未展示'
    for s in docs['E03']['spans']+docs['E03']['items']:
        s['text']=s['text'].replace('2025年1月工资','转入')
    tbl=drafts.build_issue_table(c)
    assert tbl['labor_income_summary']['with_counterparty_count']==0
    assert all('入账期' not in r.get('pay_period','') for r in tbl['rows'])
    assert all('计薪' not in r['proposition'] for r in tbl['rows'] if r.get('transaction_id'))

if __name__=='__main__':
    test_upgrade()
    print('PASS 旧卷补证、同名提醒和付款方证据来源')
