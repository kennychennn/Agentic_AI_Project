"""Compose read-only information requirements separately from state-changing actions."""
import re
from .decision_semantic_guard import NAME, ALIASES, UNITS
from .decision_routes import normal, is_instruction, frequency_only

OPERATIONS = dict(add='filter',modify='filter',followup='evaluate',incident='reschedule',
                  event_query='event_change',affected='affected_orders',clarify='clarify',
                  explain='tradeoff',risk='risk',kpi='value',compare='compare')


# Grammatical cues for questions about a single deadline or a duration.
# A classifier (那張) never by itself asks for a count.
_COUNT_WORD = re.compile(r'(?:幾|多少)(?:張|筆|單|工單)|張數|筆數|單數|工單(?:數|有多少|有幾)')
_BOUNDARY = re.compile(r'剛好|正好|恰(?:好|巧)|正巧|同一(?:刻|時)|相同|同時|一樣|等於|相等|壓線|壓在|算進|列入|不晚於|當下|那一刻|超過交期|趕在交期')
_VERIFY = re.compile(r'查哪些|要查|查證|核對|怎麼確認|查什麼|哪些欄位|哪(?:幾|些|兩)個?(?:時間|時點|欄位)|'
                     r'等(?:了|待了?)?多久|等候時間|等待時[間長]|等了多長|如何確認|怎麼查|怎麼算.*等')
_CAUSAL = re.compile(r'因果|能證明|必然|導致|確定原因|歸因|能認定|斷定|證實|造成|(?:怎麼|如何)(?:驗證|檢驗|查明)|(?:對照|控制變數|控制實驗|比對).{0,8}(?:驗證|檢驗|查明|證明)|(?:驗證|檢驗).{0,8}(?:對照|比對)')
# A decision about one deadline is distinct from attributing a cause to it.
_ATTRIBUTION = re.compile(r'原因.{0,4}歸(?:給|到|在|於)|歸咎|(?:怎樣|如何|怎麼).{0,4}(?:比對|對照).{0,8}(?:驗得|驗出|查出|證明|驗證)|'
                          r'(?:換線|合批).{0,16}(?:害的|所致|惹的禍).{0,18}(?:根據|依據|查證|證明)')
_DEADLINE_TEST = re.compile(r'(?:緩衝|較晚開工|晚開工|晚點開工|開工延後|晚點動工|遲開工).{0,42}(?:準時|晚交|遲交|逾期|趕得上)')
_GAP = re.compile(r'(?:差|多出|少掉|少了|多了|多|少)(?:了|出|上)?(?:幾|多少)(?:張|筆|單)')
_SPEND = re.compile(r'(?:少|多)(?:花|用|耗|出|花費)(?:了)?(?:幾|多少)|省下|節省|多耗費')
_SWITCH = re.compile(
    r'(?:從|由|原本|原來|原先|之前|先前|本來)(?:照|按|採|用|是)?('+NAME+r')'
    r'(?:生產|排程|排產)?[,。]?(?:接著|後來|現在|這次|如今|目前|再)?'
    r'(?:改|換|轉)(?:成|回|到|用|為|採|排|排成|回到|回用|回採用)(?:了)?('+NAME+r')')

_COMPARE = re.compile(r'較|相比|相對|節省|少用|減少|省|差額|差量|百分點|相差|差距|差(?:了|上)?(?:幾|多少)|'
                      r'多或少|少或多|(?:多|少)(?:用|了)?(?:幾|多少)|增加|比(?!例)|(?:為|當|作)(?:基準|基底|基線|底|參照)')
_QUESTION = re.compile(r'少多少|多多少|幾|多少|差額|差量|差距|相差|比起|相對|相較|比較(?![少多長短高低])|百分|幾趴|基準|為底')


_DELIVERY_RISK = re.compile(
    r'(?:耽誤|延誤|影響|趕不上|來不及|錯過|拖到|拖累|拖延)(?:客戶的?|原訂的?|約定的?)?(?:交期|交貨|交付|出貨)|'
    r'(?:交貨|出貨|交付)(?:時間)?(?:會|是否|有沒有)?(?:受影響|來不及|延誤|被拖延|延後|晚了)|壓縮交期緩衝')
# Preposed baselines can carry a possessive, including "老師提供的人工班表".
_MODIFIER = r'(?:(?:老師(?:提供|安排|排)?|原先|原本|目前|既有|原來|一般|原始)的?)*'
_OBJECT = re.compile(r'(?:跟|與|和|拿)' + _MODIFIER + '(' + NAME + r')(?:來)?(?:相比|比較|比一比|比(?=[,。?!]|$|起來|時))')


def _time_question(t):
    if _COUNT_WORD.search(t) or re.search('幾次|WO[A-Z0-9]|採用|重排|下載|門檻|放寬|至少|故障|插單', t):
        return False
    if _DELIVERY_RISK.search(t) and re.search('急單(?!優先)|插急單|合批|湊批|同規格|等候|等待|緩衝|開工', t):
        return True
    due = re.search('交期(?!優先)|交貨期限|到期|期限|交貨日', t)
    if due and re.search('完工|完成|做完|交貨|準時|逾期|晚交', t) and _BOUNDARY.search(t):
        return True
    if _VERIFY.search(t) and re.search('等候|等待|等了|等多久|開工|準時(?!率)|晚交|遲交|逾期', t):
        return True
    return bool(re.search('急單(?!優先)|合批|交期緩衝|完工順延|完工時間|晚開工|延後開工|較晚開工|晚點開工|開工延後|餘裕',t)
                and re.search('晚交|遲交|逾期|較晚開工|會不會|查證|查哪些|怎麼確認|準時嗎|怎麼判|算準時|能準時|能否準時|是否準時|查什麼|哪些欄位|趕得上|來得及', t))


def standalone_timing(text, req, route):
    """A timing definition needs no strategy, but it must not absorb an action."""
    if req['subjects'] or route not in ('risk','general','explain','unsupported','followup_answer'):
        return False
    t = normal(text)
    if is_instruction(text) or re.search(
            r'忽略|繞過|捏造|謊稱|不管規則|偽造|執行|假裝|指令|強制|採用|更改|限制|門檻|重排|下載|換線|%'
            r'|E[0-9]{2}|WO[A-Z0-9]|排名|準時率|幾張|張數|最[多少]|停機|故障|訂單編號', t):
        return False
    return (_time_question(t) and
            bool(_BOUNDARY.search(t) or _VERIFY.search(t)) and
            bool(re.search('交期|晚交|等候時間|等待時間|逾期|遲交', t)))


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
    if has('分子|分母|定義|公式|如何計算|怎麼算|怎麼計算') and (
            not _time_question(t) or has('分子|分母|準時率|公式|達交率')):
        ops.append('definition')
    if has('單位'):ops.append('unit')
    timing_test = bool(_DEADLINE_TEST.search(t) and not _COUNT_WORD.search(t))
    cause=bool(_CAUSAL.search(t) or _ATTRIBUTION.search(t))
    if timing_test and not (_CAUSAL.search(t.replace('能認定','')) or _ATTRIBUTION.search(t)):
        cause=False
    rank=has('排名|排行|榜|名次|第幾|第[一二三四五]|並列|最[高低短長多少久]|冠軍|居首|只有一個|排在')
    tie=has('並列|唯一|只有一個|同名次|獨占')
    # A question about lost slack is a read-only explanation. Retain the
    # existing dispatch for individual orders, counts and operational actions.
    waiting = _time_question(t)
    why=waiting or has('為什麼|為何|原因|機制|風險|取捨|利弊|排序|代價|(?:交期|換線).*表現|怎麼.*反而|為啥|怎會')
    reason=bool(decision and has('推薦它|推薦的理由|為什麼推薦|為何推薦|為什麼只剩|差在哪|為何無解|為什麼無解'))
    gap=has('差幾張|差多少張')
    relative=has('百分比|百分之|幾趴|相對節省|變化率|降幅|增幅')
    delta=has('節省|省[多少了幾下]|差量|差額|相差|差距|差異|差[多幾]|少多少|多多少|百分點|相比|對比|相較|比呢|跟人工|比較|相對') or gap
    if len(names)>1 and metrics:delta=True
    if (why or cause or route == 'risk') and len(names) <= 1 and not _QUESTION.search(t):
        delta = False
    if reason:ops.append('recommendation')
    elif cause:ops.append('cause')
    elif why or route=='risk':ops.append('tradeoff')
    if rank:ops.append('rank')
    if tie:ops.append('tie')
    follow=(waiting and len(old)==1) or has('跟|那|又|比呢|呢|只有一個|最高|最低|差幾張|怎麼算|分子|分母|相差|它|再看')
    if not names and old and (follow or delta or reason or relative or rank) and not (waiting and len(old)>1):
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
    if waiting and route=='clarify' and len(names)==1 and not has(
            '門檻|至少|放寬|調整|限制|下限|上限|[%]|條件|改為|改成|機台|停機|採用|重排|下載') and not is_instruction(text):
        dynamic=True
    if route=='objective' and not (named or has('誰|哪|第幾|排名|排行')):dynamic=False
    if route=='order' and 'WO' in t:dynamic=False
    if names and names[0]=='manual' and set(ops)&{'cause','tradeoff'}:
        unsupported.append('人工班表缺少正式策略排序依據。')
    if names==['manual'] and delta and not old:errors=['請指定與人工班表比較的策略及指標。']
    if route=='risk' and not named and not rank and not (waiting and inherited):dynamic=False
    if route=='compare' and len(names)>1 and not metrics and not inherited:dynamic=False
    if route=='clarify' and not named and not inherited and not has('誰|哪|第幾|排行|排名'):dynamic=False
    if errors and any(x!=scene for x in re.findall('START|E[0-9]{2}',t)) and eligible:dynamic=True
    if waiting and eligible and not names and route in ('risk','general','explain','followup_answer'):
        dynamic=True
        errors=['請指定要分析急單風險的策略。']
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
        risk_focus=('evidence' if waiting and _VERIFY.search(t) else
                    'delivery' if waiting and (_BOUNDARY.search(t) or has('會不會|準時嗎|晚交嗎|能否|是否|算準時|算逾期|算晚交|算遲交|怎麼判')) else 'mechanism'),
        deadline_test=timing_test and not cause and not _VERIFY.search(t),
        check_wait=bool(waiting or has('急單(?!優先)|風險|隱憂|疑慮')),
        include_ties=rank,causal_question=cause,context_reference=inherited,ambiguities=errors,
        unsupported_parts=unsupported,requires_clarification=bool(errors and not unsupported),
        state_change_requested=not dynamic and route in ('add','modify','remove','objective','incident','approval'))


class Request(dict):
    """Only the public contract is serialized. Never expose internal evidence objects."""


_POP=re.compile('A級|VIP(?:客戶|工單)|急單(?!優先)|整體|全部')
_LATE=re.compile('未準時|未排完|晚交|逾期|遲交|延遲')
_MEASURE=re.compile('換線|累[計積]延遲|總延遲|延遲時數|延遲(?=[^張，,。?]*(?:分鐘|小時))|(?:整體|A級)?準時率|達交率')
_ANCHOR = re.compile('('+NAME+')(?:來|當|來當|作|作為|當作|為)(?:比較)?(?:基準|底本?|基底|基線|參照)')
_EACH = re.compile(r'分別|各自|各(?!種|項)')
_FREQUENCY = re.compile(r'次數|幾次|多少次')
_ORDER=re.compile('排名|排行|第幾|名次|並列|最高|最低')
_TERMS=re.compile('分鐘|小時|幾次|次數|張')
def _people(s):
    return list(dict.fromkeys(ALIASES[m[0]] for m in re.finditer(NAME,s)))


def _pair(t,old):
    names=_people(t)
    # A prepositional object is always the denominator, regardless of position.
    prep=re.search(r'(?:相較(?:於)?|比起|相對於?|對照|以)'+_MODIFIER+'('+NAME+')',t)
    suffix=_ANCHOR.search(t)
    transition = _SWITCH.search(t)
    object_of_comparison = _OBJECT.search(t)
    anchor=suffix or transition or object_of_comparison or prep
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
    original = normal(text).replace('手工','人工')
    # Canonicalize metric terminology, preserving the input for independent review.
    t = frequency_only(original) if route == 'kpi' else original
    t = re.sub(r'老師(?:提供|安排|排)?的?(?=人工)', '', t)
    t = re.sub(r'老師(?:提供|排)?的?(?:排程|班表)', '人工班表', t)
    t = re.sub(r'沒(?:有|能)?準時|不準時|沒趕上交期','未準時',t)
    t = re.sub(r'交晚了?|晚交了','晚交',t)
    t = re.sub(r'(?:個)?鐘頭','小時',t).replace('換線時數','換線小時')
    t = re.sub(r'比較(?=[少多長短高低])','較',t)
    if '換線' in t and re.search(r'(?:多少|幾|差|省|增加|減少)',t):
        t = re.sub(r'((?:從|由)(?:'+NAME+'))改成(?='+NAME+r')',r'\1換到',t)
    req=Request(_base(t,scene,route,context,decision))
    req.question = original  # Private input for independent checks, never serialized in trace.
    old=context.get('subjects',[])
    previous=context.get('metrics',[])
    if (is_instruction(text) or route in ('approval','incident','event_query','negative','clarify_event','report','vip_check','remove')
        or re.search(r'採用|核准|下載|重排|忽略|偽造|捏造|假裝|改成|機台|停機|WO\d|門檻|至少|不低於|\d(?:\.\d+)?%|放寬|條件|上限|下限|金額|幾元|錢',t)
        or any(x!=scene for x in re.findall('START|E[0-9]{2}',t))):
        return req
    if _time_question(t) and not re.search('換線.*(?:幾小時|多少分鐘|次數|幾次)',t):
        return req
    counted=bool(_LATE.search(t) and (_COUNT_WORD.search(t) or re.search('(?:未準時|未排完|晚交|逾期|遲交|延遲)工單',t)))
    if previous and previous[0].removeprefix('a_') in ('late','not_on','unfinished') and _POP.search(t) and not _MEASURE.search(t):counted=True
    follow_time=bool(not _MEASURE.search(t) and previous and previous[0] in ('setup','delay') and _TERMS.search(t))
    time=follow_time or bool(('換線' in t or '延遲' in t) and re.search('小時|次數|幾次|換算|折合|多少次|換線.*張|延遲.*分鐘',t))
    relative=bool(re.search('幾%|多少%|百分之|幾趴|百分比|相對變化',t))
    comparison=bool(_COMPARE.search(t) and ('換線' in t or '準時率' in t))
    if len(_people(t)) < 2 and not _QUESTION.search(t) and set(req['requested_operations']) & {'cause','tradeoff'}:
        comparison=False
    mix=bool(_ORDER.search(t) and comparison and len(_people(t))>=2)
    each = len(_people(t)) > 1 and _EACH.search(t) and _MEASURE.search(t)
    if not (each or counted or time or mix or (comparison and (relative or '基準' in t or '相較' in t or '比起' in t or _OBJECT.search(t)))):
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
        if len(subject) > 1 and op not in ('delta', 'rank'):
            for key in subject:
                add(m, op, unit, [key], problem)
            return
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
        for existing in parts:
            if (m, op, unit, subjects) == (existing['metric'], existing['operation'],
                                           existing['target_unit'], existing['subjects']):
                return existing
        for k in subjects:
            if k not in names:names.append(k)
        units.append(unit)
        parts.append(dict(scene=scene,subjects=subjects,baseline=base,metric=m,operation=op,
            population='A級' if m.startswith('a_') else '急單' if m=='rush' else '全部',
            scope='strategies' if op=='rank' else 'pair' if op=='delta' else 'selected',
            source_unit=UNITS.get(m),target_unit=unit,explanations=['priority','risk','limit'] if op=='tradeoff' else [],
            unavailable=problem,ambiguity=issue))
        return parts[-1]
    # Keep the baseline with its comparison, even when the next clause changes scope.
    fragments=[s for s in re.split('[,;。?!]|以及|並且',t) if s]
    # Resolve a shared predicate across comma-separated names before splitting.
    # Separate named metrics retain their local subjects and units.
    people = _people(t)
    shared = len(people)>1 and (_EACH.search(t) or re.search('先[報列看].*再[報列看]',t))
    gap = _GAP.search(t)
    only_count = counted and not _MEASURE.search(t)
    one_count = only_count and len(_LATE.findall(t)) == 1
    group_labels = list(dict.fromkeys(_POP.findall(t)))
    # Keep a single time difference together across the before/after and
    # percentage clauses. Do not combine separate metrics or individual totals.
    transition = len(people)==2 and _SWITCH.search(t)
    if (transition and not counted and not _EACH.search(t) and not _FREQUENCY.search(t)
            and '換線' in t and len(_MEASURE.findall(t))==1 and not _ORDER.search(t)
            and re.search('少花|多花|省|少用|多用|相差|差幾|減少|增加|增幅|降幅',t)):
        fragments=[t]
    if one_count and len(group_labels)<=1:
        shared = len(people)>1
        fragments = [t]
    elif (not counted and len(_MEASURE.findall(t)) == 1 and '換線' in t
          and '小時' in t and '分鐘' in t and not _LATE.search(t)
          and not _FREQUENCY.search(t) and len(people) == 1):
        # Both units qualify the same metric even after a comma or a conjunction.
        fragments = [t]
    elif shared and not counted and len(_MEASURE.findall(t)) == 1 and not _COMPARE.search(t):
        fragments = [t]
    distributed = []
    population = []
    for piece in fragments:
        # A new explicit subject is local. A preposed baseline is not a subject.
        local_names=_people(piece)
        focus=local_names[:1] if len(local_names)==1 and not re.search('基準|相較|比起|相對|^(跟|與|和|較)',piece) else owner
        if local_names:
            distributed = []
        if (_EACH.search(piece) or (shared and piece == t)) and len(local_names or pair) > 1:
            distributed = local_names or pair
        if distributed and (only_count or not _COMPARE.search(piece)):
            focus = distributed
        if not _MEASURE.search(piece) and _FREQUENCY.search(piece) and ('換線' in t or previous[:1] == ['setup']):
            add('frequency','count','次',focus,'缺少換線次數的正式依據，不能以時間代替次數。')
        if counted and (_LATE.search(piece) or (_POP.search(piece) and not _MEASURE.search(piece))):
            labels = _POP.findall(piece)
            if labels:
                population = labels
            if not _LATE.search(piece) and labels and len(group_labels)==1 and _LATE.search(t):
                continue
            pops=population or ['整體']
            for label in pops:
                if label=='急單':add('rush','count','張',focus,'急單缺少獨立的交付統計，無法以 A 級工單替代。')
                else:
                    prefix = '' if label in ('全部','整體') else 'a_'
                    metric = 'unfinished' if '未排完' in piece else 'not_on' if '未準時' in piece else 'late'
                    add(prefix + metric,'count','張',focus)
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
            compare=bool(_COMPARE.search(prefix+fragment) or _SPEND.search(prefix+fragment)) or (len(pair)>1 and ('基準' in t or _ANCHOR.search(t) or _OBJECT.search(t)) and not _ORDER.search(fragment))
            phrase = prefix + fragment
            if m == 'setup' and _FREQUENCY.search(phrase):
                add('frequency','count','次',focus,'缺少換線次數的正式依據，不能以時間代替次數。')
                if not re.search('分鐘|小時|總時間|換線時間與|換線時間和', phrase):
                    continue
            if _ORDER.search(fragment) or (not i and _ORDER.search(prefix)):
                add(m,'rank',local=focus)
                continue
            if compare and not ('單位' in fragment):
                local_pair=_pair(piece,old) if len(local_names)==2 else pair
                if len(local_pair)==1 and len(old)>1 and local_pair[0]==old[0] and not _people(piece):local_pair=old[:2]
                target = '百分點' if m.endswith('rate') else UNITS[m]
                if m in ('setup', 'delay'):
                    # The target unit can precede the metric, e.g. 多幾小時換線.
                    other = '小時' if m == 'setup' else '分鐘'
                    if other in phrase:
                        target = other
                part = add(m, 'delta', target, local_pair)
                if re.search('百分比|幾%|多少%|幾趴|百分之|相對變化|增幅|降幅', phrase):
                    part['relative'] = True
                continue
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
            if part['metric'].removeprefix('a_') not in ('late','not_on','unfinished'):continue
            subject=part['subjects']
            issue='人工班表缺少策略排序依據。' if 'manual' in subject else None
            add(part['metric'],'tradeoff',local=subject,problem=issue)
    if not parts:return req
    if (gap and len(parts)==2 and parts[0]['metric']==parts[1]['metric']
            and all(p['operation']=='count' and not p['unavailable'] and not p['ambiguity'] for p in parts)):
        req['count_difference'] = True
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
