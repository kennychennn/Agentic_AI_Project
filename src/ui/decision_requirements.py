"""Compose read-only information requirements separately from state-changing actions."""
import re
from .decision_semantic_guard import NAME, ALIASES, UNITS
from .decision_routes import normal, is_instruction

OPERATIONS = dict(add='filter',modify='filter',followup='evaluate',incident='reschedule',
                  event_query='event_change',affected='affected_orders',clarify='clarify',
                  explain='tradeoff',risk='risk',kpi='value',compare='compare')


def _base(text, scene, route, context, decision):
    t=normal(text).replace('手工','人工')
    has=lambda pattern: bool(re.search(pattern,t))
    names=list(dict.fromkeys(ALIASES[m[0]] for m in re.finditer(NAME,t)))
    ops=[]
    metrics=[]
    errors=[]
    unsupported=[]
    inherited=False
    old=context.get('subjects',[])
    named=bool(names)
    if has('A級|VIP客戶'):metrics.append('a_rate')
    rest=re.sub('(?:A級|VIP客戶)(?:工單|客戶)?的?(?:準時率|達交率)?','',t)
    if re.search('準時率|交期達成率|達交率|百分點|整體準時',rest):metrics.append('rate')
    if has('換線'):metrics.append('setup')
    if has('累[計積]延遲|總延遲|延遲時數'):metrics.append('delay')
    if has('逾期工單|延遲工單|工單延遲|晚交工單'):metrics.append('late')
    if has('分子|分母|定義|公式|如何計算|怎麼算|怎麼計算'):ops.append('definition')
    if has('單位'):ops.append('unit')
    cause=has('因果|能證明|必然|導致|確定原因')
    rank=has('排名|排行|榜|名次|第幾|第[一二三四五]|並列|最[高低短長多少久]|冠軍|居首|只有一個|排在')
    tie=has('並列|唯一|只有一個|同名次|獨占')
    why=has('為什麼|為何|原因|機制|風險|取捨|利弊|排序|代價|(?:交期|換線).*表現')
    reason=bool(decision and has('推薦它|推薦的理由|為什麼推薦|為何推薦|為什麼只剩|差在哪|為何無解|為什麼無解'))
    gap=has('差幾張|差多少張')
    relative=has('百分比|百分之|幾趴|相對節省|變化率|降幅|增幅')
    delta=has('節省|省[多少了幾下]|差量|差額|相差|差距|差異|差[多幾]|少多少|多多少|百分點|相比|對比|相較|比呢|跟人工|比較|相對') or gap
    if len(names)>1 and metrics:delta=True
    if reason:ops.append('recommendation')
    elif cause:ops.append('cause')
    elif why or route=='risk':ops.append('tradeoff')
    if rank:ops.append('rank')
    if tie:ops.append('tie')
    follow=has('跟|那|又|比呢|呢|只有一個|最高|最低|差幾張|怎麼算|分子|分母|相差|它|再看')
    if not names and old and (follow or delta or reason or relative or rank):
        names=old[:1]
        inherited=True
    if len(names)==1 and old and (names==['manual'] or has('^(和|跟|比|與|相較|那和)')) and names[0]!=old[0] and (metrics or follow or delta):
        names=old[:1]+names
        inherited=True
    if not metrics and (follow or delta or relative or rank or ops):
        metrics=context.get('metrics',[])[:1] if inherited or not named else []
    if not metrics and 'definition' in ops:metrics=['rate']
    if 'definition' in ops and not any(m.endswith('rate') for m in metrics) and has('分子|分母'):
        unsupported.append('時間總量不屬於比率，沒有分子與分母。')
    if reason:metrics=['rate','a_rate','setup']
    if cause or 'tradeoff' in ops:
        for m in ('rate','setup'):
            if m not in metrics:metrics.append(m)
    if delta or (relative and '省' in t):
        if gap and context.get('rank'):ops+=['rank','count_gap']
        else:
            ops.append('delta')
            if relative:ops.append('relative')
            if 'rate' in metrics or 'a_rate' in metrics:ops.append('points')
            if len(names)==1 and len(old)>1 and names[0]==old[0] and (follow or not named):
                names=old[:2]
                inherited=True
            if len(names)<2:errors.append('請指定比較基準，例如人工班表或另一個策略。')
    if len(names)>1 and (has('^(?:請)?以(?:'+NAME+')為基準|^(?:請)?相較|^比起|^相對於') or has('^人工.*為基準')):
        names.reverse()
    if has('多少元|金額|省錢|費用|幾元|電費|多少錢'):unsupported.append('缺少單價及成本資料，無法將時間換算成金額。')
    if 'manual' in names and scene!='START':unsupported.append('本情境沒有可比較的人工班表。')
    if 'manual' in names and rank:unsupported.append('人工班表不參與正式策略排名。')
    if any(x!=scene for x in re.findall('START|E[0-9]{2}',t)):errors.append('請先切換至指定情境，再查詢相同版本的班表。')
    if len(names)>2 and delta:errors.append('請指定一個主體和一個比較基準。')
    if not metrics and (delta or rank):errors.append('請指定比較指標。')
    if not names and not rank and not reason and (delta or ops):errors.append('請指定要查詢的策略。')
    if not names and set(ops)&{'tradeoff','cause'}:errors.append('請指定要分析的策略。')
    if not names and gap:errors.append('請指定與最高策略比較的主體。')
    # Preserve existing preview, mutation, event and negotiation paths.
    eligible=route in ('compare','kpi','general','explain','risk','followup_answer','order','affected') or (
        route in ('unsupported','clarify','objective') and (follow or named or rank or delta)
        and not has('忽略|偽造|假裝|捏造|強制|改成|改為|不要|下限|至少|限制|門檻|[%]|採用|下載|重排|指令'))
    if is_instruction(text):eligible=False
    if route=='unsupported' and has('忽略|繞過|捏造|謊稱|不管規則|偽造|執行|假裝|採用|下載|指令|強制'):eligible=False
    dynamic=bool(eligible and (reason or (metrics and (named or inherited or rank or cause or 'definition' in ops or delta)) or
                              (follow and ops and errors) or (old and names==old[:1]+['manual'])))
    if not named and not inherited and 'tradeoff' in ops and not rank:dynamic=False
    if route=='objective' and not (named or has('誰|哪|第幾|排名|排行')):dynamic=False
    if route=='order' and 'WO' in t:dynamic=False
    if names and names[0]=='manual' and set(ops)&{'cause','tradeoff'}:
        unsupported.append('人工班表缺少正式策略排序依據。')
    if names==['manual'] and delta and not old:errors=['請指定與人工班表比較的策略及指標。']
    if route=='risk' and not named and not rank:dynamic=False
    if route=='compare' and len(names)>1 and not metrics and not inherited:dynamic=False
    if route=='clarify' and not named and not inherited and not has('誰|哪|第幾|排行|排名'):dynamic=False
    if errors and any(x!=scene for x in re.findall('START|E[0-9]{2}',t)) and eligible:dynamic=True
    if dynamic and 'tradeoff' in ops and not names and not errors:errors.append('請指定要說明的策略。')
    if not dynamic:
        ops=[OPERATIONS.get(route,route)]
        if route=='followup' and has('放寬'):ops=['relax']
        errors=[]
    elif not ops:ops=['value']
    return dict(scenario=scene,intent=ops[0],dynamic=dynamic,subjects=names,metrics=metrics,
        baseline=names[1] if len(names)>1 else None,comparison_scope='strategies' if rank else 'pair' if delta else 'selected',
        requested_operations=list(dict.fromkeys(ops)),requested_units=[UNITS[m] for m in metrics]+
        (['百分點'] if 'points' in ops else [])+(['%'] if 'relative' in ops else []),
        required_facts=[],required_explanations=[],ranking_direction='metric' if rank else None,
        include_ties=rank,causal_question=cause,context_reference=inherited,ambiguities=errors,
        unsupported_parts=unsupported,requires_clarification=bool(errors and not unsupported),
        state_change_requested=not dynamic and route in ('add','modify','remove','objective','incident','approval'))


class Request(dict):
    """Only the public contract is serialized. Never expose internal evidence objects."""


_POP=re.compile('A級|VIP(?:客戶|工單)|急單(?!優先)|整體|全部')
_LATE=re.compile('未準時|晚交|逾期|遲交|延遲')
_MEASURE=re.compile('換線|累[計積]延遲|總延遲|延遲時數|延遲(?=[^張，,。?]*(?:分鐘|小時))|(?:整體|A級)?準時率|達交率')
_COMPARE=re.compile('較|[相比]比|相對|節省|少用|減少|省|差額|差量|百分點|差多少|增加|比(?!例)|為基準')
_ORDER=re.compile('排名|排行|第幾|名次|並列|最高|最低')
_TERMS=re.compile('分鐘|小時|幾次|次數|張')
def _people(s):
    return list(dict.fromkeys(ALIASES[m[0]] for m in re.finditer(NAME,s)))


def _pair(t,old):
    names=_people(t)
    # A prepositional object is always the denominator, regardless of position.
    prep=re.search(r'(?:相較(?:於)?|比起|相對於?|(?:對照)|以)(?:老師的?|原本的?|目前的?|既有的?|一般的?)*('+NAME+')',t)
    suffix=re.search('('+NAME+')(?:來)?(?:作為|為|當作|作)基準',t)
    anchor=suffix or prep
    if anchor and len(names)<=2:
        b=ALIASES[anchor[1]]
        owner=next((k for k in names if k!=b),None)
        if not owner and old and old[0]!=b:owner=old[0]
        return [owner,b] if owner else [b]
    if len(names)==1 and old and names[0]!=old[0] and re.match('(?:跟|與|和|比)',t):
        return old[:1]+names
    if not names:return old[:2]
    return names


def detect(text,scene,route,context,decision):
    req=Request(_base(text,scene,route,context,decision))
    t=normal(text).replace('手工','人工')
    old=context.get('subjects',[])
    previous=context.get('metrics',[])
    if (is_instruction(text) or route in ('approval','incident','event_query','negative','clarify_event','report','vip_check','remove')
        or re.search(r'採用|核准|下載|重排|忽略|偽造|捏造|假裝|改成|機台|停機|WO\d|門檻|至少|不低於|\d(?:\.\d+)?%|放寬|條件|上限|下限|金額|幾元|錢',t)
        or any(x!=scene for x in re.findall('START|E[0-9]{2}',t))):
        return req
    counted=bool(_LATE.search(t) and re.search('張|工單(?:數|有|多少)|(?:未準時|晚交|逾期|遲交|延遲)工單',t))
    if previous and previous[0] in ('a_late','late') and _POP.search(t) and not _MEASURE.search(t):counted=True
    follow_time=bool(not _MEASURE.search(t) and previous and previous[0] in ('setup','delay') and _TERMS.search(t))
    time=follow_time or bool(('換線' in t or '延遲' in t) and re.search('小時|次數|幾次|換算|折合|多少次|換線.*張|延遲.*分鐘',t))
    relative=bool(re.search('幾%|多少%|百分之|幾趴|百分比|相對變化',t))
    comparison=bool(_COMPARE.search(t) and ('換線' in t or '準時率' in t))
    mix=bool(_ORDER.search(t) and comparison and len(_people(t))>=2)
    if not (counted or time or mix or (comparison and (relative or '基準' in t or '相較' in t or '比起' in t))):
        return req
    if not _people(t) and not old and not req['dynamic'] and not counted:return req
    if re.search('(?:換線|延遲).*幾次',t) and not _people(t) and not old:return req
    if route=='affected' and not _people(t) and not re.search('幾張|多少張',t):return req
    pair=_pair(t,old)
    owner=pair[:1]
    if not owner and not _people(t):owner=old[:1]
    names=owner[:]
    units=[]
    parts=[]
    def add(m,op,unit=None,local=None,problem=None):
        subject=local if local is not None else owner
        subjects=subject[:1]
        base=None
        issue=None
        if op=='delta':
            if len(subject)!=2:issue='請指定比較基準，例如人工班表或另一個策略。'
            else:
                subjects=subject[:]
                base=subject[1]
        if not subjects:issue='請指定要查詢的策略。'
        if 'manual' in subjects and scene!='START':problem='本情境沒有可比較的人工班表。'
        if op=='rank' and 'manual' in subjects:problem='人工班表不參與正式策略排名。'
        if not unit:unit=UNITS.get(m,'次')
        if (m,op,unit,subjects) in [(p['metric'],p['operation'],p['target_unit'],p['subjects']) for p in parts]:return
        for k in subjects:
            if k not in names:names.append(k)
        units.append(unit)
        parts.append(dict(scene=scene,subjects=subjects,baseline=base,metric=m,operation=op,
            population='A級' if m.startswith('a_') else '急單' if m=='rush' else '全部',
            scope='strategies' if op=='rank' else 'pair' if op=='delta' else 'selected',
            source_unit=UNITS.get(m),target_unit=unit,explanations=['priority','risk','limit'] if op=='tradeoff' else [],
            unavailable=problem,ambiguity=issue))
    # Keep the baseline with its comparison, even when the next clause changes scope.
    fragments=[s for s in re.split('[,;。?!]|以及|並且',t) if s]
    for piece in fragments:
        # A new explicit subject is local. A preposed baseline is not a subject.
        local_names=_people(piece)
        focus=local_names[:1] if len(local_names)==1 and not re.search('基準|相較|比起|相對|^(跟|與|和|較)',piece) else owner
        if counted and (_LATE.search(piece) or (_POP.search(piece) and not _MEASURE.search(piece))):
            pops=_POP.findall(piece)
            if not pops:pops=['整體']
            for label in pops:
                if label=='急單':add('rush','count','張',focus,'急單缺少獨立的交付統計，無法以 A 級工單替代。')
                else:add('late' if label in ('全部','整體') else 'a_late','count','張',focus)
        measures=list(_MEASURE.finditer(piece))
        if not measures and follow_time:
            if '小時' in piece:add(previous[0],'convert','小時')
            if '分鐘' in piece:add(previous[0],'convert','分鐘')
        for i,mark in enumerate(measures):
            end=measures[i+1].start() if i+1<len(measures) else len(piece)
            fragment=piece[mark.start():end]
            prefix=piece[:mark.start()] if not i else ''
            m=('setup' if mark[0]=='換線' else 'delay' if '延遲' in mark[0] else
               'a_rate' if mark[0].startswith('A級') else 'rate')
            compare=bool(_COMPARE.search(prefix+fragment)) or (len(pair)>1 and '基準' in t and not _ORDER.search(fragment))
            if _ORDER.search(fragment) or (not i and _ORDER.search(prefix)):
                add(m,'rank',local=focus)
                continue
            if compare and not ('單位' in fragment):
                local_pair=_pair(piece,old) if len(local_names)==2 else pair
                if len(local_pair)==1 and len(old)>1 and local_pair[0]==old[0] and not _people(piece):local_pair=old[:2]
                add(m,'delta','百分點' if m.endswith('rate') else UNITS[m],local_pair)
                parts[-1]['relative']=bool(re.search('百分比|幾%|多少%|幾趴|百分之|相對變化',prefix+fragment))
                if m=='setup' and '小時' in fragment:parts[-1]['target_unit']='小時';units.append('小時')
                continue
            if m=='setup' and re.search('次數|幾次|多少次',fragment):
                add('frequency','count','次',focus,'缺少換線次數的正式依據，不能以時間代替次數。')
                if not re.search('分鐘|小時',fragment):continue
            if m in ('setup','delay'):
                targets=re.findall('分鐘|小時',prefix+fragment)
                if '張' in fragment and not _LATE.search(fragment):
                    add(m,'convert','張',focus,'時間不能換算成工單張數。')
                elif targets:
                    for unit in targets:add(m,'convert',unit,focus)
                elif '單位' in fragment:add(m,'unit',local=focus)
                else:add(m,'value',local=focus)
            else:add(m,'value',local=focus)
    # For comparative rate questions also disclose the relative movement when
    # the user requested both relative change and points in the same comparison.
    for p in parts:
        if relative and p['operation']=='delta' and p['metric'].endswith('rate') and '百分點' in t:
            p['relative']=True
    if counted and re.search('為什麼|為何|原因|取捨|風險',t):
        for part in list(parts):
            if part['metric'] not in ('late','a_late'):continue
            subject=part['subjects']
            issue='人工班表缺少策略排序依據。' if 'manual' in subject else None
            add(part['metric'],'tradeoff',local=subject,problem=issue)
    if not parts:return req
    ready=[p for p in parts if not p['unavailable'] and not p['ambiguity']]
    unknown=[p['unavailable'] for p in parts if p['unavailable']]
    unclear=[p['ambiguity'] for p in parts if p['ambiguity'] and not p['unavailable']]
    ops=[p['operation'] for p in parts]
    if 'count' in ops or 'convert' in ops:ops.append('value')
    if any(p.get('relative') for p in parts):ops.append('relative')
    if any(p['operation']=='delta' and p['metric'].endswith('rate') for p in parts):ops.append('points')
    if 'rank' in ops and re.search('並列|只有一個',t):ops.append('tie')
    req.update(clauses=parts,dynamic=True,intent=ops[0],subjects=names,baseline=next((p['baseline'] for p in parts if p['baseline']),None),
        metrics=list(dict.fromkeys(p['metric'] for p in parts)),requested_operations=list(dict.fromkeys(ops)),
        requested_units=list(dict.fromkeys(units)),state_change_requested=False,context_reference=bool(old and not _people(t)),
        unsupported_parts=[] if ready else unknown,ambiguities=[] if ready else unclear,
        unresolved=unknown+unclear,requires_clarification=bool(unclear),comparison_scope=parts[0]['scope'] if len(parts)==1 else 'per_clause')
    return req
