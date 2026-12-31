"""案由包加载与校验：律师写配置，程序只负责检查格式。"""
from pathlib import Path
import yaml

from folio.core.config import PROJECT_ROOT

PACKS = PROJECT_ROOT / 'packs'
DEFAULT = '买卖合同-卖方追款'
ENGINE_FIELDS = {'seller', 'buyer', 'order', 'date', 'amount', 'note'}


class PackError(ValueError):
    pass


def load(name=DEFAULT):
    path = PACKS / f'{name}.yaml'
    data = yaml.safe_load(path.read_text(encoding='utf-8'))
    return validate(data, path.name)


def validate(p, src='案由包'):
    def need(cond, msg):
        if not cond:
            raise PackError(f'{src}：{msg}')
    for k in ['案由', '版本', '字段', '材料类型', '计算', '主体来源', '要件']:
        need(k in p, f'缺少「{k}」')
    fields = p['字段']
    need(set(fields.values()) <= ENGINE_FIELDS, f'「字段」只能映射到 {sorted(ENGINE_FIELDS)}')
    kinds = p['材料类型']
    need('其他' in kinds, '「材料类型」须包含「其他」')
    for kind, spec in kinds.items():
        for tier in ['应有', '关键', '必填']:
            spec.setdefault(tier, [])
            unknown = [f for f in spec[tier] if f not in fields]
            need(not unknown, f'{kind}.{tier} 含未定义字段 {unknown}')
        need(set(spec['必填']) <= set(spec['关键']) | set(spec['应有']), f'{kind}.必填 应同时出现在应有或关键中')
        spec.setdefault('证明目的', kinds.get('其他', {}).get('证明目的', ''))
    calc = p['计算']
    for part in ['加', '减', '不计入']:
        calc.setdefault(part, {})
        bad = [k for k in calc[part] if k not in kinds]
        need(not bad, f'计算.{part} 含未定义材料类型 {bad}')
    need(len(calc['加']) == 1, '计算.加 目前只支持一类主材料')
    need(p['主体来源'] in kinds, '主体来源 须为已定义的材料类型')
    for el in p['要件']:
        need('名称' in el, '每个要件须有「名称」')
        el.setdefault('判断材料', el.get('期望材料', []))
        for k in ['期望材料', '相关材料', '判断材料']:
            el.setdefault(k, [])
            bad = [x for x in el[k] if x not in kinds]
            need(not bad, f'要件「{el["名称"]}」.{k} 含未定义材料类型 {bad}')
    # 反查表：内部字段 → 在本案由中的中文名
    p['_label'] = {v: k for k, v in fields.items()}
    p['_kinds'] = list(kinds)
    return p
