"""Render trusted projections. Never let free-form prose replace a required fact."""
from fractions import Fraction as F
from src.ai import agent as ai
from .decision_facts import LABELS,fmt
from .decision_semantic_guard import NAMES
from .decision_routes import describe
from .decision_completeness import obligations,inspect

WAITING = '等待時間＝實際開工時間減去可開工時間。缺少任一時點，就無法判定等了多久。'
DEADLINE = '請將預計完工時間與交期相比。完工比原計畫晚仍可能準時，剛好在交期完成也算準時。超過交期才算預計晚交，實際晚交須核對實際完工時間。'


def _single(req,facts,candidates,decision,generated=None):
    ops=req['requested_operations']
    names=req['subjects']
    key=names[0] if names else None
    name=NAMES.get(key,'')
    by={(x['strategy'],x['metric']):x for x in facts}
    lines=[]
    proof={}
    def add(line,**tags):
        lines.append(line)
        proof.update(tags)
    def block(tag,line):
        add(line,**{tag:line})
    if req['unsupported_parts'] or req['ambiguities']:
        lines.extend(req['unsupported_parts'] or req['ambiguities'])
    else:
        obligations(req,facts)
        if 'recommendation' in ops:
            c=decision['constraints']
            limit='、'.join(label+'至少 '+c[k]+'%' for label,k in [('整體','overall_pct'),('A 級','a_pct')] if c.get(k))
            ok=key in decision['feasible_candidates']
            why='符合' if ok else '不符合'
            reason='、'.join(NAMES[k] for k in decision['feasible_candidates']) or '無'
            objective='合格方案中換線最短。' if key in decision['recommended_strategies'] and decision['objective']=='change_min' else ''
            block('constraints',f'目前門檻為{limit or "未設定"}。')
            block('eligibility',f'{name}{why}門檻。合格方案共 {len(decision["feasible_candidates"])} 種，{reason}。{objective}')
        if 'tradeoff' in ops or 'cause' in ops:
            if 'cause' in ops:block('verdict','現有資料無法證實確定因果關係。')
            method='先保產量，再依換線、報廢與換模排序，較後才考量交期' if key=='cost_first' else ai.METHODS[key]
            priority=name+'，'+method+'。'
            setup=by[key,'setup']
            rate=by[key,'rate']
            size=len({f['strategy'] for f in facts if f['strategy']!='manual'})
            numeral='零一二三四五六七八九'[size] if size<10 else str(size)
            position=numeral+'種正式策略中，換線時間'+('最短' if setup['minimum'] else '並非最短')+'，整體準時率'+('最低' if rate['minimum'] else '並非最低')+'。'
            body='策略排序｜'+priority+position
            if 'cause' in ops:
                lines[0]+=body
                proof.update(priority=priority,**{'relative positions':position})
            else:add(body,priority=priority,**{'relative positions':position})
            if generated:lines.append('模型說明｜'+generated)
            block('card','正式班表依據｜'+describe(next(c for c in candidates if c.strategy==key)))
            grouping='集中相同規格可能縮短換線。'
            risk='若急單需要等待同規格合批，可能較晚開工，交期緩衝也可能縮短。'
            limit='僅憑班表比較無法證實因果。'
            add(risk+grouping+limit,grouping=grouping,risk=risk,limit=limit)
            if 'cause' in ops:
                block('controls','工單順序與機台分配可能同時改變。需固定訂單、設備及產能做控制比較，'
                      '只改合批規則，逐單分析等待與完工時間。')
            if req.get('check_wait'):
                block('waiting_check',WAITING)
                block('delivery_check',DEADLINE)
                if 'cause' not in ops and 'recommendation' not in ops:
                    # Put the requested check first without repeating the facts.
                    focus = req.get('risk_focus')
                    lead = {'evidence': proof['waiting_check'], 'delivery': proof['delivery_check']}.get(focus)
                    if not lead:
                        lead = risk + grouping + limit
                    lines.remove(lead)
                    lines.insert(0, lead)
        for m in req['metrics']:
            label=LABELS[m]
            tag=m+'.'
            entries=[f for f in facts if f['metric']==m]
            v=by.get((key,m))
            if 'delta' in ops:
                base=NAMES[v['baseline']]
                diff=F(v['difference'])
                up,down=('上升','下降') if m.endswith('rate') else ('多用','較少，節省') if m=='setup' else ('增加','減少')
                unit='個百分點' if m.endswith('rate') else v['unit']
                amount=fmt(abs(diff),2 if m.endswith('rate') else 1 if m=='delay' else 0)
                change=(up if diff>0 else down if diff<0 else '持平，差量為')+' '+amount+' '+unit
                lead=f'以{base}為基準，'
                detail=name+'的'+label+change+'。'
                add(lead+detail,**{tag+'baseline':lead,tag+'difference':detail})
                if m.endswith('rate'):
                    n=v['count_difference']
                    lines.append('準時工單'+('多' if n>0 else '少' if n<0 else '相差')+f' {abs(n)} 張。')
                if m=='setup' or 'relative' in ops:
                    rel=v['relative_change']
                    direction='增加' if diff>0 else ('節省' if m=='setup' else '減少') if diff<0 else '變化'
                    block(tag+'relative',('基準為零，無法計算相對變化率。' if rel is None else
                          f'相對{direction}約 {fmt(abs(F(rel)))}%（{amount} ÷ {fmt(F(v["denominator"]),2 if m.endswith("rate") else 1 if m=="delay" else 0)} × 100%）。'))
            if 'definition' in ops and m.endswith('rate'):
                n,d=v['raw_value']
                subset='A 級' if m=='a_rate' else ''
                block(tag+'numerator',f'{name}的{label}，分子是準時完成的{subset}工單數，共 {n} 張。')
                block(tag+'denominator',f'分母是全部{subset}工單數，共 {d} 張。')
                block(tag+'formula',f'{label} = 分子 ÷ 分母 × 100% = {n} ÷ {d} × 100% ≈ {fmt(F(v["exact_value"]))}%。')
            if 'unit' in ops:
                unit='百分比（%）' if m.endswith('rate') else v['unit']
                block(tag+'unit',f'{label}的單位為{unit}。')
            if 'rank' in ops and ('tradeoff' not in ops or 'tie' in ops):
                ordered=sorted(entries,key=lambda x:x['rank'])
                top=[x for x in ordered if x['rank']==1]
                scope=f'共 {len(ordered)} 種正式策略，不含人工班表。'
                highest='最高' if m.endswith('rate') else '最短' if m=='setup' else '最低'
                winners='、'.join(NAMES[x['strategy']] for x in top)+('並列' if len(top)>1 else '唯一')+highest+'。'
                lead=(name+'第 '+str(v['rank'])+' 名，' if v else '')
                add(label+'排名，'+lead+winners+scope,**{tag+'scope':scope,tag+'top':winners})
                for x in ordered:
                    k=x['strategy']
                    amount=NAMES[k]+'　'+x['display_value']
                    row=('並列' if x['ties']>1 else '')+f'第 {x["rank"]} 名　'+amount
                    add(row,**{tag+'rank.'+k:row,tag+'value.'+k:amount})
                if v and m.endswith('rate'):
                    count=top[0]['raw_value'][0]-v['raw_value'][0]
                    diff=F(top[0]['exact_value'])-F(v['exact_value'])
                    block(tag+'count_gap',f'{name}與最高組的準時工單相差 {abs(count)} 張，準時率相差約 {fmt(diff)} 個百分點。')
            if not set(ops)&{'tradeoff','cause'} or 'delta' in ops:
                for k in names:
                    if tag+'value.'+k not in proof:
                        block(tag+'value.'+k,NAMES[k]+'的'+label+'為 '+by[k,m]['display_value']+'。')
        if 'guide_id' in req:
            from .decision_guidance import render
            lines.append(render(req))
    return lines,proof


def _assemble(req,facts,candidates,decision,generated=None):
    from .decision_facts import projection
    if not req.get('clauses'):
        return _single(req,facts,candidates,decision,generated)
    lines=[]
    pending=[]
    proof={}
    required=[]
    explain=[]
    for i,p in enumerate(req['clauses']):
        issue=p['unavailable'] or p['ambiguity']
        if issue:
            pending.append(issue)
            continue
        r=projection(req,p)
        group=[f for f in facts if f['clause']==i]
        f=group[0]
        m=p['metric']
        op=p['operation']
        name=NAMES[p['subjects'][0]]
        if op=='count':
            subset='A 級' if m.startswith('a_') else '整體'
            summary = f"{name}的{subset}工單共 {f['total']} 張，準時 {f['on']} 張，延遲 {f['late']} 張"
            if f['unfinished'] or m.removeprefix('a_') != 'late':
                summary += f"，未排完 {f['unfinished']} 張（合計未準時 {f['total']-f['on']} 張）"
            segment=[summary + '。']
            if not f['total']:segment.append('目前此群組沒有樣本，準時率無法計算。')
        elif op=='convert':
            amount=f['converted_display']+' '+p['target_unit'] if 'converted_display' in f else f['display_value']
            segment=[f"{name}的{LABELS[m]}為 {amount}。"]
        else:
            segment,_=_single(r,group,candidates,decision,generated if op=='tradeoff' else None)
            if op=='delta' and f.get('converted_display'):
                segment[0]=segment[0][:-1]+f"（約 {f['converted_display']} {p['target_unit']}）。"
        for j,line in enumerate(segment):
            key=f'{i}.{op}.{m}.{j}'
            (explain if op=='tradeoff' else required).append(key)
            proof[key]=line
            if line not in lines:lines.append(line)
    if req.get('count_difference'):
        left, right = facts
        metric = left['metric']
        diff = F(left['exact_value']) - F(right['exact_value'])
        relation = '多' if diff>0 else '少' if diff<0 else '相差'
        label = LABELS[metric]
        line = (f"{NAMES[left['strategy']]}的{label}比{NAMES[right['strategy']]}{relation} {abs(diff)} 張。"
                if diff else f"兩種策略的{label}張數相同，相差 0 張。")
        lines.append(line)
        required.append('count_difference')
        proof['count_difference'] = line
    req.update(required_facts=required,required_explanations=explain)
    return lines+list(dict.fromkeys(pending)),proof


def compose(req,facts,candidates,decision,generated=None):
    if hasattr(req,'__dict__'):
        req.inputs=(tuple(candidates),decision,generated)
    return _assemble(req,facts,candidates,decision,generated)


def verify(req,lines,proof,item):
    from .decision_completeness import review
    return review(req,item)
