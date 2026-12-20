"""An obligation ledger for the actual reply and its displayed lines."""
import re
from fractions import Fraction
from .decision_semantic_guard import NAMES, normalize, policy


def obligations(req, facts):
    ops=req['requested_operations']
    required=[]
    explain=[]
    if 'tradeoff' in ops or 'cause' in ops:
        required+=['card','relative positions']
        explain+=['priority','grouping','risk','limit']
        if 'cause' in ops:explain+=['verdict','controls']
    if 'recommendation' in ops:explain+=['constraints','eligibility']
    for m in req['metrics']:
        if 'definition' in ops and m.endswith('rate'):explain += [m+'.'+s for s in ('numerator','denominator','formula')]
        if 'unit' in ops:explain.append(m+'.unit')
        if 'delta' in ops:
            required.extend([m+'.difference',m+'.baseline'])
            if 'relative' in ops or m=='setup':required.append(m+'.relative')
        if 'rank' in ops and ('tradeoff' not in ops or 'tie' in ops):
            required.extend([m+'.scope',m+'.top'])
            required.extend(m+'.rank.'+x['strategy'] for x in facts if x['metric']==m)
            if 'count_gap' in ops and m.endswith('rate'):required.append(m+'.count_gap')
        if not set(ops)&{'cause','tradeoff'} or 'delta' in ops:
            required.extend(m+'.value.'+k for k in req['subjects'])
    req.update(required_facts=required,required_explanations=explain)


def inspect(req, visible, proofs, source, contradictions=()):
    # Check each complete value-bearing clause, including owner and operation.
    missing=lambda keys:[k for k in keys if not proofs.get(k) or proofs[k] not in visible]
    f=req['required_facts']
    e=req['required_explanations']
    mf,me=missing(f),missing(e)
    unexpected=[line for line in visible.splitlines() if line and line not in source]
    contradictions=list(contradictions)
    if unexpected:contradictions.append('outside_verified_render')
    status=('INCORRECT' if contradictions else 'UNSUPPORTED' if req['unsupported_parts'] else
            'NEEDS_CLARIFICATION' if req['requires_clarification'] else 'PARTIAL' if mf or me or not visible else 'COMPLETE')
    return dict(required_facts=f,required_explanations=e,covered_facts=[k for k in f if k not in mf],
                covered_explanations=[k for k in e if k not in me],missing_facts=mf,missing_explanations=me,
                unsupported_claims=unexpected,contradictions=contradictions,irrelevant_answer=not visible or bool((f or e) and mf==f and me==e),
                clarification_required=req['requires_clarification'],completeness_status=status,
                validation_reasons=mf+me+contradictions+req['ambiguities']+req['unsupported_parts'])


def prose_complete(req,text,ev):
    """Conservative coverage for the optional explanation channel, after semantic validation."""
    if not text or policy(text) or not ev.focus:return False
    s=normalize(text)
    row=ev.rows[ev.focus]
    n,d=row['counts']['rate']
    from .decision_facts import fmt
    tests=[NAMES[ev.focus],str(row['setup'])+'分鐘',f'{n}/{d}',fmt(row['rate'])+'%',
           '先.*再','集中.*可能.*換線','急單.*等待.*風險','無法證實因果|不能證明因果']
    if ev.focus=='cost_first':tests+=['先保產量.*再.*換線.*報廢.*換模.*交期']
    if 'rank' in req['requested_operations']:
        if ev.rank(ev.focus,'setup',False)[0]!=1 or ev.rank(ev.focus,'rate',False)[0]!=1:return False
        tests+=[str(len(ev.peers()))+'種','換線[^。]*最短','準時率[^。]*最低']
    if req['causal_question']:tests+=['^現有資料無法證實','控制比較|逐單分析']
    return not set(req['requested_operations'])&{'delta','definition','tie','unit'} and all(re.search(p,s) for p in tests)


def equivalent(s):
    # Only meaning-preserving changes. Keep polarity, digits and ownership.
    s=re.sub(r'\s+','',s)
    s=re.sub(r'在(?=[一二三四五六七八九十0-9]+種正式策略中)','',s)
    for a,b in [('相對節約','相對節省'),('並列第一','並列最高'),
                ('目前資料不足以證明','現有資料無法證實'),('分母為所有','分母是全部')]:
        s=s.replace(a,b)
    return s


def review(req,item):
    """Re-project from the verified inputs. Never trust the supplied lines or proof."""
    from .decision_facts import collect
    from .decision_response import _assemble
    from .decision_semantic_guard import semantic
    from copy import deepcopy
    spec=deepcopy(dict(req))
    candidates,decision,generated=getattr(req,'inputs',((),None,None))
    evidence=getattr(req,'evidence',None)
    errors=[]
    if evidence:
        pool,revision=evidence
        facts=collect(spec,pool,revision)
        if generated:
            errors.extend(semantic(generated,pool)[0])
    elif not (spec['unsupported_parts'] or spec['ambiguities']):
        return inspect(spec,'',{},[],['unverified_source'])
    else:facts=[]
    # A descriptive card has a separate data path. Bind it to the very same
    # schedule, numerator and denominator as the numeric projections.
    if facts and set(spec['requested_operations']) & {'cause','tradeoff'}:
        for card in candidates:
            row=pool.rows.get(card.strategy)
            if (not row or row['sha']!=card.schedule_sha or card.scenario!=pool.scene
                or row['counts']['rate']!=(card.on,card.total) or row['counts']['a_rate']!=(card.a_on,card.a_total)
                or row['setup']!=card.change_min or row['delay']!=Fraction(str(card.delay_h))):
                errors.append('card_source_mismatch')
                break
    expected,tags=_assemble(spec,facts,candidates,decision,generated)
    shown=[item['text'],*item['lines']]
    if item.get('headline') or item.get('metrics') or item.get('other'):
        errors.append('unexpected_card')
    actual=[equivalent(line) for line in shown if line.strip()]
    canonical=list(map(equivalent,expected))
    if actual!=canonical:
        if any(line not in canonical or actual.count(line)>canonical.count(line) for line in actual):
            errors.append('unverified_or_contradictory_text')
        elif all(line in actual for line in canonical):
            errors.append('invalid_clause_order')
    audit=inspect(spec,'\n'.join(actual),{k:equivalent(v) for k,v in tags.items()},canonical,errors)
    if not errors and (spec.get('unresolved') or actual!=canonical):
        if actual!=canonical or facts:
            audit['completeness_status']='PARTIAL'
        elif not spec['ambiguities']:
            audit['completeness_status']='UNSUPPORTED'
        audit['validation_reasons']+=spec.get('unresolved',[])
    audit['visible_match']=actual==canonical and not errors
    return audit
