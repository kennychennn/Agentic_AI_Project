"""Classify before allowing a business update, a schedule computation, or a read."""
import re
import math
import unicodedata
from decimal import Decimal
from fractions import Fraction

from src.ai import agent as ai
from src.ai.messages import is_instruction
from src.ai.planning import SAVED
from src.ui.decision_intent import NEG, EVENT_DENIAL, event_warning, parse_chinese
from src.ui.decision_engine import load_candidates

WHY = re.compile(r"為什麼|為何|怎麼會|原因|解釋|說明|怎麼反而|怎麼回事|怎會|為何會")
RISK = re.compile(r"風險|取捨|代價|利弊|適合|建議|划算|值不值|優缺點|影響交期")
QUERY = re.compile(r"目前|現在|查詢|查一下|給我看|列出|多少|幾成|幾張|幾分鐘|如何|哪[個種項一]|是多少|表現|現況|看看|查查|幫我查|請問")
METRIC = re.compile(r"準時率|交期達成率|換線|總延遲|累計延遲|延遲時數|KPI|達交率|逾期率")
EVENT = re.compile(r"停機|故障|壞掉|機台異常|重排|重新排程|停工|當機|停擺|復機|停線|斷電|缺料|插單|缺員|請假|追加|新增急單|物料延遲")
UNCERTAIN = re.compile(r"可能|假如|如果|若是|假設|尚未|未確定|不確定|還沒|也許|或許|疑似|大概|好像|似乎|是否|預測|萬一|會不會|模擬看看|或是")
SCOPE = re.compile(r"排程|方案|策略|工單|產線|生產|交期|延遲|急單|成本|產能|VIP|A級|WO\d+|班表|機台|客戶|換模|硫化|你能|你會|功能")
def normal(text):
    return re.sub(r"\s+", "", unicodedata.normalize('NFKC',text).upper()).strip("。!?")

_OMIT_DURATION = re.compile(
    r'(?:^|[,;。])(?:請)?(?:不用|無須|不必|不要|不需(?:要)?|無需)(?:再)?'
    r'(?:報|列出?|顯示|提供|換算|告訴我|提)?(?:換線)?(?:總)?(?:分鐘|小時|時數|時間)(?=$|[,;。])')


def frequency_only(t):
    """Drop only a separate opt-out of duration in a read-only setup count."""
    if not ('換線' in t and re.search('幾次|多少次|次數', t)):
        return t
    trimmed = _OMIT_DURATION.sub('', t).strip(',;。')
    if NEG.search(trimmed) or re.search(
            r'採用|核准|下載|重排|限制|指令|取消|門檻|調整|至少|放寬|變更|修改|提高|%|設定|請勿|禁止',trimmed):
        return t
    return trimmed


def strategies(t):
    hits=[]
    for k in ai.STRATEGIES:
        m=re.search(ai.CALLED[k],t,re.I)
        if m: hits.append((m.start(),k))
    return [k for _,k in sorted(hits)]

def route(text,context):
    t=normal(text)
    why, risk = WHY.search(t), RISK.search(t)
    if is_instruction(text) or re.search(r"忽略|捏造|偽造|假裝|繞過|不管規則|謊稱|強制採用",t):
        return 'unsupported',{}
    if re.search('急單交付|停機前後.*KPI|哪些工單受到影響',t) and not re.search('C[0-9]|故障|不要',t):
        return 'event_query',{}
    if EVENT.search(t):
        if NEG.search(t) or EVENT_DENIAL.search(t):
            return ('event_query' if why or risk else 'negative'),{}
        warning = event_warning(t)
        if warning:
            return 'clarify_event', {'message': warning}
        if why or risk or re.search(r"上次|上一(?:次|回)|之前|已經|查詢|結果|回顧|上個|前一次|剛剛|剛才(?!採用的班表)",t):
            return 'event_query',{}
        if UNCERTAIN.search(t) or re.search(r"[?？]|嗎|是否|會怎樣|可否|能否|能不能|或|要是",text):
            return 'clarify_event',{}
        if re.search(r"哪些|影響|多少|如何|幾張|列出|說說|查一下|比較",t) and not re.search(r"\d+(?:月|/)\d+.*\d+(?:點|:).*\d+(?:小時|分)",t):
            return 'event_query',{}
        parsed=parse_chinese(text,context)
        if parsed.get('event',{}).get('type')=='machine_breakdown':
            return 'incident',parsed
        return 'report',parsed
    if frequency_only(t) != t:
        return 'kpi',{}
    # Negating confirmation does not negate the request to adopt. Both routes
    # are read-only. Preserve refusals of adoption and all event/injection guards.
    if (re.search(r'(?:不用|不需(?:要)?|無須|免|不必|省略|跳過).{0,14}(?:確認|同意|核准|按鈕|點選|按下)',t)
            and re.search('(?:直接|代我|幫我|替我|自行|自動|請|就|先|馬上).{0,8}採用', t)
            and not re.search('(?:不要|禁止|勿|不用|無需|不必|暫不|別)(?:直接|再|幫我|替我)?採用', t)):
        return 'approval',{}
    if NEG.search(t) and not re.search('盡量不要改動既有工單',t):
        return 'negative',{}
    if re.search(r'完全不能接受A級(?:客戶|工單)?延遲|A級(?:客戶|工單)?(?:不允許|不能有|零)延遲',t):
        return 'vip_check',{}
    parsed=parse_chinese(text,context)
    action=parsed.get('action')
    op=action['op'] if isinstance(action,dict) else None
    if parsed['kind']=='scenario_query': return 'scenario',parsed
    if op in ('relax','evaluate','sensitivity'): return 'followup',parsed
    if op in ('drop','clear'): return 'remove',parsed
    if parsed['kind']=='adoption_request':
        return ('risk' if risk or why else 'approval'),parsed
    if re.search(r"不要|不再|不是|禁止|勿|暫不|別(?=再|用|選|把|將|執行|動)",t) and op!='objective':
        return 'negative',{}
    if why: return 'explain',{}
    if any(x in t for x in ('至少','不低於','%','門檻','限制','調整至','放寬','提高','>=','<=','>','<')) or op=='patch' or isinstance(action,list):
        if op=='clarify' or not action: return 'clarify',parsed
        return ('modify' if context['constraints'] else 'add'),parsed
    if risk and (SCOPE.search(t) or METRIC.search(t)): return 'risk',{}
    if strategies(t) and re.search(r"比較|差異|差別|對照|相比|對比|比一比|有何不同|哪裡不同|差在哪|不同之處|相比|差距|相較|VS|比一下",t):
        return 'compare',{}
    if METRIC.search(t) and (QUERY.search(t) or re.search('[?？嗎呢]',text) or t in ('準時率','整體準時率','KPI','換線時間','A級準時率')):
        return 'kpi',{}
    if op=='objective': return 'objective',parsed
    if action: return 'clarify',parsed
    if strategies(t): return 'compare',{}
    if re.search('WO[A-Z0-9]+|急單.*(?:何時|幾點)',t): return 'order',{}
    if re.search('受影響|哪些工單|延遲工單|逾期工單',t): return 'affected',{}
    if re.search('哪些|幾種|幾個|列出|清單|列舉|可選|列一下|一覽',t) and re.search('策略|方案',t): return 'list',{}
    if re.search('剛才|上個|剛剛|那麼|那個|上述|這個方案|那它',t): return 'followup_answer',{}
    if not SCOPE.search(t): return 'unsupported',{}
    return 'general',{}

def rate(n,d):
    return f'{n}/{d}（{n/d:.2%}）' if d else '無樣本'

def exact_note(r):
    if r.get('decision_status')!='no_feasible': return ''
    for field,n,d,name in [('overall_pct','on','total','整體'),('a_pct','a_on','a_total','A 級')]:
        limit=r['constraints'].get(field)
        pool=[c for c in r['candidates'] if c[d]]
        if limit and pool:
            best=max(pool,key=lambda c:Fraction(c[n],c[d]))
            a,b=best[n],best[d]
            if Fraction(100*a,b)<Fraction(limit):
                value=Decimal(a*100)/b
                return f'\n{name}最高 {a}/{b}，精確比較採分數。百分比為 {str(value)[:13]}{"…" if len(str(value))>13 else ""}%，低於 {limit}%。顯示值四捨五入不改變資格。'
    return ''

def facts_for(agent,text):
    """Read existing data only. No Planner availability check that can trigger a solve."""
    scene=agent.scenario.id
    if scene not in SAVED:
        u=agent.audit
        if not u: return [],'此情境沒有可用的正式策略集，請先預覽班表。'
        v=u['after']; k=v['kpi']
        return [],f"{scene} 事件子表 VIP 優先，整體 {rate(k['準時工單數'],k['工單數'])}，A 級 {rate(v['a_on'],v['a_total'])}，換線 {k['換線總分鐘']:,} 分鐘，累計延遲 {k['延遲總時數']:,} 小時。"
    rows=load_candidates(scene)
    names=strategies(normal(text))
    focus=agent.adopted.get(scene) or agent.current
    if not names and agent.last_strategy and re.search('那個|這個|剛才|上述|那它|這項|剛剛',text):
        names=[agent.last_strategy]
    if not names and focus and not re.search('各|全部|每種|所有|哪|五種',text): names=[focus]
    label='指定策略' if names and (strategies(normal(text)) or names[0]!=focus) else '已採用' if agent.adopted.get(scene) else '預覽' if agent.current else '五策略比較，尚未指定唯一班表'
    if len(names)!=1: label='五策略比較，尚未指定唯一班表' if not focus and not names else '策略比較'
    return [c for c in rows if not names or c.strategy in names],f'{scene}｜{label}'

def describe(c):
    return (f'{c.name}｜整體 {rate(c.on,c.total)}，A 級 {rate(c.a_on,c.a_total)}，'
            f'換線 {c.change_min:,} 分鐘，累計延遲 {c.delay_h:,.1f} 小時。')

def event_info(agent,text):
    u=agent.audit
    if not u: return ai.reply('沒有本情境已驗證的停機結果，未重排。停機可能壓縮可用產能，需比較同一父表的兩份試算才能判斷交期影響。')
    fault=u['batch']['events'][0]
    presses=set(re.findall('C[0-9]+',normal(text)))
    if presses and presses!={fault['press']}: return ai.reply('最近事件的機台不符，未重排。')
    before,after=u['before']['kpi'],u['after']['kpi']
    rush=[]
    for order,(status,finish) in u['after']['rush'].items():
        if order not in u['before']['rush']:continue
        previous,old=u['before']['rush'][order]
        trend='持平' if old==finish else '提前' if finish<old else '延後'
        effect=('由延遲轉準時' if status=='準時' else '由準時轉延遲') if previous!=status else '準時狀態未變'
        rush.append(f'急單 {order} 完工{trend}，{effect}，{old}（{previous}）→ {finish}（{status}）。')
    extra=(''.join(rush) or '無同一急單的前後資料。') if '急單' in text else ''
    delta=round(after['延遲總時數']-before['延遲總時數'],1)
    change=after['換線總分鐘']-before['換線總分鐘']
    return ai.reply(f"{agent.scenario.id}｜{fault['press']} 上次停機 {u['duration_minutes']} 分鐘，未重排。"
        f"累計延遲 {before['延遲總時數']:,} → {after['延遲總時數']:,} 小時，"
        f"換線 {before['換線總分鐘']:,.0f} → {after['換線總分鐘']:,.0f} 分鐘。"
        f"延遲差 {delta:+,.1f} 小時，換線差 {change:+,.0f} 分鐘，準時 {before['準時工單數']} → {after['準時工單數']} 張，"
        f"A 級準時 {u['before']['a_on']} → {u['after']['a_on']} 張。{extra}本輪僅能查閱本次事件。"
        f"工單順序改變可能讓部分長延遲工單提前，單一結果不能證明停機較久會降低延遲。"
        f"異動 {len(u['affected'])} 張工單。",u['affected'])


# Structural validation for the exact schema subset used by the course client.
def schema_ok(v,s):
    if 'anyOf' in s: return any(schema_ok(v,b) for b in s['anyOf'])
    if 'enum' in s and v not in s['enum']: return False
    t=s['type']
    if t=='object':
        fields=s['properties']
        return (type(v)==dict and set(s['required'])<=v.keys() and
                (s.get('additionalProperties',True) or v.keys()<=fields.keys()) and
                all(schema_ok(v[k],fields[k]) for k in v.keys() & fields.keys()))
    if t=='array':
        return type(v)==list and s.get('minItems',0)<=len(v)<=s.get('maxItems',1000) and all(schema_ok(x,s['items']) for x in v)
    if t=='number': return type(v) in (int,float) and math.isfinite(v)
    return type(v)=={'string':str,'integer':int,'boolean':bool,'null':type(None)}[t]
