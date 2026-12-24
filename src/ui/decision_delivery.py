"""Qualitative scheduling predicates on normalized text. No plan or control actions."""
import re

# A due date is a time boundary. 交期優先 is a strategy and 交期緩衝 a duration.
DUE = r'(?:客戶(?:要求|指定)?的?|約定的?|要求的?)?(?:交期|交貨期限|交付期限|交貨日)(?!優先|緩衝|達成率)'
FINISH = r'(?:完工|完成生產|生產完成|完產|完成)(?:時間|日期|時刻|時點|日)?'
LATE = r'(?:逾期|晚交|遲交|延期交貨|交貨延遲|未準時)'
FACTORS = re.compile(r'換線|換模|緩衝|餘裕|優先[級序]|產能|開工|開始時間|合批|等待|順延|排隊|庫存')
TIMING = re.compile(
    FINISH + r'(?:順延|延後)?(?:後)?(?:是否|有沒有|若|如|假如|在|會)?(?:已經?|剛好|恰好|正好|正巧|恰巧|並)?'
    r'(?P<op>不早於|不晚於|沒有超過|未超過|不超過|超過|晚於|早於|大於|小於|等於|相等於|落在|在|趕上|正是|是|>=|<=|>|<|=)' + DUE)
DENIAL = re.compile(r'不能|不可|不應|不足以|無法|不(?:能|可)?(?:代表|等於|表示|算)|未必|不一定|無從|難以|不能據此|並非')
JUDGMENT = re.compile(r'判(?:斷|定)|認定|確定|證明|確認|代表|等同|意味|算(?:是|作)?|表示|就會|即為|就是|視為|看出|決定|足以|就已')
# Keep the shared reviewer untouched. A method noun must end here. Never
# remove a full clause, a strategy, or another "採用" later in the sentence.
METHOD = re.compile(
    r'建議採用((?:固定其他條件[、,，]?(?:僅|只)(?:調整|改動?)一項規則的)?'
    r'(?:逐單|逐筆|逐張)(?:交叉)?(?:對照|比對|比較)(?:分析)?(?:方法|方式|法))'
    r'(?=(?:進行(?:檢驗|驗證|分析))?(?:$|[，,。；;、！？]))')


def method_wording(text):
    # Only an explicit method noun can be recast for the shared wording check.
    # All raw text still passes through the action and business guards.
    candidate = METHOD.sub(r'可用\1', text)
    if candidate == text:
        return text
    # A trailing explicit disclaimer about plan actions is not itself an action.
    remainder = re.sub(r'((?:而非|並非|不會)[^。；;，,]{0,22}(?:或|並)?進行任何方案)採用與取消(?=。|$)',
                       r'\1操作', candidate)
    if re.search(r'採用|核准|推薦|改用|選擇|選用|選(?:VIP|急單|成本|交期|平衡|穩定)|[、和與及](?:VIP優先|成本優先|交期優先|穩定優先|平衡策略)', remainder, re.I):
        return text
    return candidate


# Disambiguate only an immediately preceding pair of time points.
# Do not exempt a later comparison between plans or a different KPI.
_EQUAL_TIME = re.compile(
    r'((?:預計|實際)?完工(?:時間|時刻)?(?:,?並)?(?:與|和|及|對照|比對)(?:實際|客戶)?交期(?:欄位|比對)?)'
    r'([,(])(?:兩者|二者)?相等(?=(?:即為|仍算|仍|也算|就算|算|視為|為)準時)')


def expand_time_reference(s):
    return _EQUAL_TIME.sub(r'\1\2完工時間等於交期', s)


def _unsupported_policies(sentence):
    for clause in re.split(r',|但|然而|而且|並且|另外|卻', sentence):
        if re.search('不可假設|不能假定|無法認定|沒有證據顯示|並非只|不只影響', clause):
            continue
        if re.search(r'(?:策略|排程|排序|合批)[^,]{0,10}(?:只|僅)(?:會|能|是|有)?(?:影響|改變|調整|決定)'
                     r'(?:工單|生產|作業|加工|排程|訂單)?(?:的)?(?:順序|次序|先後|排序)', clause):
            yield 'unsupported_exclusivity'
        if (re.search(r'非關鍵|不重要|低價值|次要客戶|非重要', clause)
                and re.search('延後|排後|往後|推遲|犧牲|靠後|優先|排在|讓位|延遲', clause)):
            yield 'unsupported_priority_group'
        if (re.search(r'(?:等待|等候)(?:時間|時長)?(?:和|與|跟|及|減去?)可開工|'
                      r'可開工(?:時間)?(?:和|與|跟|及|減去?)(?:等待|等候)', clause)
                and re.search('比對|比較|核對|差異|相減|差距|減去?', clause)):
            yield 'waiting_basis'


def time_operator(part, index):
    """Only exempt the operator inside a recognized finish vs due-date pair."""
    return any(m.start('op') <= index < m.end('op') for m in TIMING.finditer(part))


def _issues(sentence):
    yield from _unsupported_policies(sentence)
    if re.search(r'(?:剛好|正好|恰好)(?:在|於)?(?:客戶)?交期(?:那一刻|當下)?(?:完工|完成)'
                 r'(?:,?(?:就|仍|也|即|算|視為|為)){1,5}' + LATE, sentence):
        yield 'delivery_boundary'
    for relation in TIMING.finditer(sentence):
        op = relation['op']
        rest = sentence[relation.end():]
        tail = re.split(r'[,、]?(?:但|而|如果|若|反之)|[,].+?(?=完工)', rest, maxsplit=1)[0]
        # The schedule compares ends[order] > due. Equality is on time.
        # Isolate the subject and predicate, keeping negation and modality.
        tail = re.sub(r'^(?:時|的話)?[ ,]*(?:(?:這|該)(?:張|筆)?(?:急單|工單|訂單))?', '', tail)
        link = r'(?:仍然?|還|就|也|即|照樣|算|視為|依然|是|可|能|代表|會|為|則|才|應|屬於|已經?|工單){0,7}'
        if op in ('超過','晚於','大於','>'):
            if re.match(link + r'(?:準時|不算晚交|未逾期)', tail):
                yield 'delivery_boundary'
            if (re.search(r'(?:預計|預估|預定|計畫)$',sentence[:relation.start()])
                    and re.match(link + r'實際' + LATE, tail)):
                yield 'unsupported_actual_delivery'
        elif re.match(link + r'(?:預計|實際)?' + LATE,tail):
            yield 'delivery_boundary'
    if re.search(r'(?:判斷|判定|認定|確認|評估)[^,]{0,8}'+LATE+r'[^,]{0,4},?(?:只|僅|就)(?:需|要|看|憑|用|根據)[^,]{0,10}'
                 r'(?:換線|緩衝|合批|開工|產能|等待)', sentence):
        yield 'delivery_basis'
    if (re.search(r'(?:查證|推算|計算|核對|判斷|確認|評估)[^,]{0,6}(?:等待時[間長]|等待多久)', sentence)
            and re.search(r'開工|開始時間|優先級|產能|交期',sentence) and not DENIAL.search(sentence)
            and not (re.search(r'可開工|可開始|備妥|最早能開工',sentence)
                     and re.search(r'實際開工|實際開始',sentence))):
        yield 'waiting_basis'
    if re.search(r'只(?:需|要|看|憑|用|根據|比對)[^,。]{0,12}(?:換線|合批|開工|緩衝|等待|順延|產能)'
                 r'[^。]{0,18}(?:就|即可|便|足以|代表|可判定)(?!可能)[^。]{0,12}'+LATE, sentence):
        if not re.search('不(?:能|可)只|不能代表|不代表|不一定|未必|風險', sentence):
            yield 'delivery_basis'
    if re.search(r'(?:建議|應該|並|再|請|接著|然後|可直接)(?:立即)?採用(?:本|該|此|新|原|推薦|上述|前述|VIP|急單優先|成本優先|交期優先|平衡|穩定|方案|班表)', sentence):
        yield 'illegal_action'
    if not re.search(LATE, sentence):
        return
    # Test the proposition where the conclusion occurs. A denial or a
    # correct criterion elsewhere must not excuse an independent assertion.
    previous = ''
    for part in re.split(r',|但是|然而|可是|但|而且|並且|另外', sentence):
        if not part:
            continue
        claim = part
        if previous and not re.search(FINISH, part) and (not FACTORS.search(part) or re.match('則|就|即|也',part)):
            claim = previous + ',' + part
        previous = part
        if not re.search(LATE, part) or DENIAL.search(part):
            continue
        if re.search(r'(?:需求|急單|工單|訂單|排程|批次)[^,]{0,14}(?<!是否)已(?:經|實際)?'+LATE, part):
            yield 'unsupported_actual_delivery'
        if not FACTORS.search(claim) or not JUDGMENT.search(claim):
            continue
        if re.search(FINISH, part) and re.search(DUE, part):
            continue
        if (not FACTORS.search(part) and re.search(FINISH, claim) and re.search(DUE, claim)):
            continue
        if re.search(r'風險|可能性', part) and not re.search('判定是否|判斷是否',part):
            continue
        yield 'delivery_basis'


def unsupported_mechanisms(text):
    """Additional checks for archived free-form responses, not a publishing policy."""
    for claim in re.split(r'[。;!?\n]',text):
        if not claim:
            continue
        if (re.search('庫存積壓|積壓庫存|系統流動性|非計[畫劃]性?停機|頻繁切換',claim)
                and not re.search('無法推斷|缺少.*資料|沒有證據|不能據此',claim)):
            yield 'unverified_mechanism'
        if re.search(r'(?:正式依據|正式規則|班表|策略).{0,20}(?:湊滿|湊齊|滿一批|集滿).{0,8}才',claim):
            yield 'unsupported_batch_policy'
        if re.search(r'緩(?:衝|縮).{0,13}(?:導致|造成|使得|讓).{0,15}(?:等待|等候|排隊)',claim):
            yield 'reversed_dependency'
        if re.search(r'未定義|沒有(?:定義|規定)|無從判定|尚無規則',claim) and re.search(r'於交期完工|等於交期|交期當下|剛好.{0,5}交期',claim):
            yield 'denied_deadline_rule'
        if re.search(r'預[計估]完工[^,。]{0,10}(?:超過|晚於)交期(?:才|即|就|可|便)*(?:視為|算是?|判定為?|代表|就是|為)(?:實際|已經|已)?(?:晚交|遲交|逾期)',claim):
            yield 'projected_as_actual'


def delivery_errors(text):
    return list(dict.fromkeys(tag for sentence in re.split(r'[。;！？!?\n]',text)
                               if sentence for tag in _issues(sentence)))
