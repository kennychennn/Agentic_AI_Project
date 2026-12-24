"""Exact read-only fact projection from the verified candidate set."""
from dataclasses import replace
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from fractions import Fraction
from src.scheduling.curing.preview import ARCHIVE, ROOT
from .decision_semantic_guard import scope, valid_pool, UNITS

LABELS=dict(setup='換線時間',rate='整體準時率',a_rate='A 級準時率',delay='累計延遲',late='延遲工單',a_late='A 級延遲工單')
LABELS.update(not_on='未準時工單',a_not_on='A 級未準時工單',unfinished='未排完工單',a_unfinished='A 級未排完工單')

def fmt(v,places=2):
    x=Fraction(v)
    d=Decimal(x.numerator)/x.denominator
    return format(d.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP),','+f'.{places}f')

def fingerprint(scene):
    digest=sha256(scene.encode())
    for f in [ARCHIVE,*sorted((ROOT/'outputs').rglob('*'))]:
        if f.is_file():
            if f.is_symlink():raise ValueError('unexpected source')
            digest.update(str(f.relative_to(ROOT)).encode()+b'\0'+sha256(f.read_bytes()).digest())
    return digest.hexdigest()

def snapshot(agent,loader):
    scene=agent.scenario.id
    revision=fingerprint(scene)
    saved=getattr(agent,'_snapshot',None)
    if not saved or saved[0]!=revision:
        rows=tuple(loader(scene))
        ev=scope(scene,candidates=rows)
        if not valid_pool(ev) or fingerprint(scene)!=revision:raise ValueError('source revision')
        agent._snapshot=(revision,rows,ev)
    return agent._snapshot

def display(r,m):
    if m in r['counts']:
        n,d=r['counts'][m]
        return f"{n}/{d}（{fmt(r[m])}%）"
    return fmt(r[m],1 if m=='delay' else 0)+' '+UNITS[m]

def _project(req,ev,rev):
    ops=req['requested_operations']
    names=req['subjects']
    baseline=req['baseline']
    if not valid_pool(ev) or req['scenario']!=ev.scene:raise ValueError('scope')
    result=[]
    for m in req['metrics']:
        higher=m.endswith('rate')
        pool=list(ev.peers()) if 'rank' in ops or 'tradeoff' in ops or 'cause' in ops else names
        if 'delta' in ops and baseline not in pool:pool=[*pool,baseline]
        for k in pool:
            row=ev.rows[k]
            value=row[m]
            f=dict(scene=ev.scene,strategy=k,metric=m,raw_value=row['counts'].get(m,str(value)),
                   exact_value=str(value),display_value=display(row,m),unit=UNITS[m],baseline=None,
                   formula='100*n/d' if higher else 'd-n-unfinished' if m in ('late','a_late') else 'KPI',
                   source=('outputs/curing/manual.csv' if k=='manual' else
                           f"outputs/curing/strategies/{row['dataset']}/{k}/schedule.csv") if row['dataset'] in
                           ('static_42_360','E03_45_120','manual') else row['dataset'],source_sha256=row['sha'],revision=rev,
                   comparison_direction='higher' if higher else 'lower',evidence_scope=req['comparison_scope'])
            if k!='manual':
                f['rank'],f['ties']=ev.rank(k,m,higher)
                f['minimum']=ev.rank(k,m,False)[0]==1
                f['maximum']=ev.rank(k,m,True)[0]==1
            if 'delta' in ops and k==names[0]:
                base=ev.rows[baseline]
                b=base[m]
                diff=value-b
                f.update(baseline=baseline,baseline_sha256=base['sha'],denominator=str(b),difference=str(diff),
                         absolute_difference=str(abs(diff)),savings=str(diff if higher else -diff),
                         relative_change=str(100*diff/b) if b else None,percentage_point_change=str(diff) if higher else None,
                         comparison_formula='current - baseline; relative = 100 * difference / baseline')
                if higher:f['count_difference']=row['counts'][m][0]-base['counts'][m][0]
            result.append(f)
    return result


def projection(req,part):
    op=part['operation']
    metric=part['metric']
    return dict(req,subjects=part['subjects'],baseline=part['baseline'],comparison_scope=part['scope'],
        metrics=['rate','setup'] if op=='tradeoff' else [metric],
        requested_operations=[op]+(['relative'] if part.get('relative') else []),
        unsupported_parts=[],ambiguities=[],required_facts=[],required_explanations=[])


def collect(req,ev,rev):
    # Retain evidence privately for an independent pass over the delivered text.
    if hasattr(req,'__dict__'):req.evidence=(ev,rev)
    if 'clauses' not in req:
        if 'a_rate' in req['metrics'] and any(not r['counts']['a_rate'][1] for r in ev.peers().values()):
            req['unsupported_parts']=['A 級有零樣本，無法核算準時率或完整排名。']
            return []
        return _project(req,ev,rev)
    out=[]
    for index,part in enumerate(req['clauses']):
        if part['unavailable'] or part['ambiguity']:continue
        if part['metric']=='a_rate' and any(not r['counts']['a_rate'][1] for r in ev.peers().values()):
            part['unavailable']='A 級有零樣本，無法計算完整的準時率比較。'
            req['unresolved'].append(part['unavailable'])
            continue
        for f in _project(projection(req,part),ev,rev):
            m=f['metric']
            f.update(clause=index,population=part['population'],source_unit=f['unit'],target_unit=part['target_unit'])
            if part['operation']=='count':
                row = ev.rows[f['strategy']]
                prefix = 'a_' if m.startswith('a_') else ''
                n,d = row['counts'][prefix+'rate']
                f.update(on=n, total=d, late=int(row[prefix+'late']), unfinished=int(row[prefix+'unfinished']),
                         formula={'late':'total - on - unfinished','not_on':'total - on',
                                  'unfinished':'orders by status'}[m.removeprefix('a_')])
            if part['operation'] in ('convert','delta') and f['unit']!=part['target_unit'] and m in ('delay','setup'):
                factor=Fraction(1,60) if f['unit']=='分鐘' else Fraction(60)
                exact=Fraction(f.get('absolute_difference',f['exact_value']))*factor
                precision=0 if part['target_unit']=='分鐘' and exact.denominator==1 else 2
                f.update(conversion_factor=str(factor),converted_exact=str(exact),precision=precision,converted_display=fmt(exact,precision))
            out.append(f)
    return out
