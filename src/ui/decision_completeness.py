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
        if req.get('check_wait'):explain+=['waiting_check','delivery_check']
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


def _requested_scope(question, actual, pool):
    """Derive explicit obligations from the raw request even if clauses were lost."""
    from .decision_semantic_guard import NAME, ALIASES
    from .decision_facts import fmt
    owners = list(dict.fromkeys(ALIASES[m[0]] for m in re.finditer(NAME, question)))
    visible = ''.join(s for s in actual if not s.startswith('模型說明'))
    errors = []
    count = re.search('幾[張筆]|多少[張筆]|張數|筆數', question)
    if count and re.search('逾期|晚交|延遲|遲交|未準時|未排完', question):
        rush_only = (re.search('急單(?!優先)',question)
                     and not re.search('整體|全部|A級|VIP工單|VIP客戶', question))
        if rush_only:
            if '急單' not in visible or re.search(r'(?:延遲|未準時|未排完)\d+張', visible):
                errors.append('outside_requested_population')
        elif (len(owners)>1 and re.search('各|分別|先[報列].*再[報列]',question)
              and not re.search('換線|準時率|累計|總延遲|排名|急單(?!優先)',question)):
            for owner in owners:
                if not any(line.startswith(NAMES[owner]+'的') and '工單共' in line for line in actual):
                    errors.append('missing_subject.'+owner)
    if not count and re.search('交期|期限',question) and re.search('完工|完成',question):
        if re.search('等於|剛好|正好|恰好|同一刻|壓線', question) and '準時率' not in question:
            if '剛好在交期完成也算準時' not in visible:
                errors.append('missing_due_boundary')
    if not count and re.search('等了多久|等多久|等待時間|等候時間',question) and re.search('晚交|逾期|遲交',question):
        if not all(word in visible for word in ('可開工','實際開工','預計完工','交期')):
            errors.append('missing_time_inputs')
    # Validate obligations against the raw wording and source rows, even when
    # a parser drops a clause. Do not accept totals as evidence of a difference.
    if (len(owners)==2 and all(k in pool.rows for k in owners)
            and re.search('(?:多出|少了|少掉|多了|相差|差|多|少)(?:了)?(?:多少|幾)(?:張|筆|單)',question)
            and re.search('延遲|逾期|遲交|晚交',question)
            and not re.search('急單(?!優先)|未準時|未排完|累計|總延遲|排名|最高|最低',question)):
        a_group = bool(re.search('A級|VIP工單|VIP客戶',question))
        if not (a_group and re.search('整體|全部',question)):
            a,b = owners
            def late(key):
                row=pool.rows[key]
                prefix='a_' if a_group else ''
                on,total=row['counts'][prefix+'rate']
                return total-on-row[prefix+'unfinished']
            diff=late(a)-late(b)
            if not diff:
                ok='張數相同，相差0張' in visible
            else:
                label=('A級' if a_group else '')+'延遲工單'
                ok=any(NAMES[x]+'的'+label+'比'+NAMES[y]+('多' if n>0 else '少')+str(abs(n))+'張' in visible
                       for x,y,n in ((a,b,diff),(b,a,-diff)))
            if not ok:
                errors.append('missing_or_wrong_count_gap')
    if re.search('因果|怎麼驗證|如何驗證|歸因|原因.{0,4}歸[給到在於]|歸咎|(?:比對|對照).{0,6}驗得',question) and '換線' in question and not count:
        if not all(word in visible for word in ('固定','逐單','控制比較')):
            errors.append('missing_experiment')
    if (len(owners)==2 and '換線' in question and not re.search('排名|次數|幾次|總延遲|累計延遲',question)
            and all(k in pool.rows for k in owners)):
        anchor = re.search('('+NAME+')(?:作為|當作|當|為|作)(?:比較)?(?:基準|底|基線|參照)',question)
        switched = re.search(r'(?:從|由|原本|原先|原來|之前|本來|先前)[^。?]{0,14}(?:'+NAME+r')'
                             r'.{0,12}(?:改|轉|換)[回用到排為成採].{0,10}(?:'+NAME+r')',question)
        hours = re.search('小時|鐘頭',question) and re.search('差|省|多或少|少或多|[多少](?:花費?|耗|用|了)?(?:幾|多少)',question)
        if (anchor or switched) and (hours or re.search('省|減少|增加|相差',question)) and (anchor or not re.search('分別|各自',question)):
            base = ALIASES[anchor[1]] if anchor else owners[0]
            owner = next(k for k in owners if k != base)
            other = pool.rows[base]['setup']
            diff = pool.rows[owner]['setup']-other
            prefix = '以'+NAMES[base]+'為基準，'+NAMES[owner]+'的換線時間'
            direction = '節省' if diff<0 else '多用' if diff>0 else '持平'
            if not any(line.startswith(prefix) and direction in line and
                       (not hours or fmt(abs(diff)/60)+'小時' in line) for line in actual):
                errors.append('incorrect_comparison_basis')
            if other:
                movement='節省' if diff<0 else '增加' if diff>0 else '變化'
                relative='相對'+movement+'約'+fmt(100*abs(diff)/other)+'%'
                if relative not in visible:
                    errors.append('incorrect_denominator')
    return errors


def _check_question(question, clauses, actual, evidence):
    """Cross-check explicit requests even if a requirement went missing upstream."""
    from .decision_semantic_guard import NAME, ALIASES
    if not evidence:
        return []
    from .decision_facts import fmt
    pool, _ = evidence
    errors = _requested_scope(question, actual, pool)
    if clauses is None:
        return errors
    # Directly derive the values from the original pool, outside the renderer.
    for clause in clauses:
        if clause['unavailable'] or clause['ambiguity']:
            continue
        key = clause['subjects'][0]
        owner, row = NAMES[key], pool.rows[key]
        metric, op = clause['metric'], clause['operation']
        if op == 'count':
            prefix = 'a_' if metric.startswith('a_') else ''
            group = 'A級' if prefix else '整體'
            on, total = row['counts'][prefix+'rate']
            unfinished = row[prefix+'unfinished']
            counts = f'共{total}張，準時{on}張，延遲{total-on-unfinished}張'
            detail = f'未排完{unfinished}張（合計未準時{total-on}張）'
            detailed = unfinished or metric.removeprefix('a_') != 'late'
            if not any(line.startswith(owner+'的'+group+'工單') and counts in line and
                       (not detailed or detail in line) for line in actual):
                errors.append('incorrect_population.' + key)
        if metric == 'setup' and clause['target_unit'] == '小時' and op in ('convert','delta'):
            minutes = row['setup']
            lead = owner + '的換線時間為'
            if op == 'delta':
                base = clause['baseline']
                minutes = abs(minutes - pool.rows[base]['setup'])
                lead = '以' + NAMES[base] + '為基準，' + owner + '的換線時間'
            if not any(line.startswith(lead) and fmt(minutes / 60) + '小時' in line for line in actual):
                errors.append('incorrect_setup_hours.' + key)
    for piece in re.split(r'[,;。?!]|以及|並且', question):
        owners = {ALIASES[m[0]] for m in re.finditer(NAME, piece)}
        if len(owners) > 1 and re.search('分別|各自|各(?!種|項)', piece):
            for owner in owners:
                parts = [p for p in clauses if p['subjects'] == [owner] or p['operation'] == 'rank']
                if not parts or (any(not (p['unavailable'] or p['ambiguity']) for p in parts)
                                 and not any(NAMES[owner] in line for line in actual)):
                    errors.append('missing_subject.' + owner)
        if '換線' not in piece:
            continue
        if re.search('次數|幾次|多少次', piece) and not any(p['metric']=='frequency' for p in clauses):
            errors.append('missing_frequency')
        if (len(owners) == 2 and '小時' in piece and re.search('相差|差幾|省幾|少幾|多幾', piece)
                and not re.search('累計延遲|總延遲|延遲時數|幾次|次數|第幾|排名', piece)):
            if not any(p['metric']=='setup' and p['operation']=='delta' and p['target_unit']=='小時'
                       and set(p['subjects'])==owners for p in clauses):
                errors.append('missing_setup_difference_hours')
    return errors


def review(req,item):
    """Re-project from the verified inputs. Never trust the supplied lines or proof."""
    from .decision_facts import collect
    from .decision_response import _assemble
    from .decision_semantic_guard import semantic
    from .decision_delivery import delivery_errors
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
    errors.extend(_check_question(getattr(req, 'question', ''), spec.get('clauses'), actual, evidence))
    # A broken renderer might omit the same evidence on both passes.
    # Independently check what was actually displayed, including compound answers.
    if facts and set(spec['requested_operations']) & {'cause','tradeoff'}:
        # Check the rendered text even if the renderer produced the same
        # mistaken statement during reconstruction.
        for line in actual:
            errors.extend(delivery_errors(normalize(line)))
        visible = ''.join(actual)
        if 'cause' in spec['requested_operations'] and not all(
                bit in visible for bit in ('無法證實','工單順序','機台分配','控制比較','逐單')):
            errors.append('missing_control_comparison')
        if spec.get('check_wait') and not all(
                bit in visible for bit in ('合批','較晚開工','可開工時間','實際開工時間','預計完工時間','交期','仍可能準時')):
            errors.append('missing_risk_verification')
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
