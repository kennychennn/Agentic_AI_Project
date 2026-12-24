"""Joint trial: standard Agent tools plus server-owned decisions and verified incidents."""
from hashlib import sha256
import json
from pathlib import Path
import re

from src.ai.agent import Agent, CALLED, CHOICE, STRATEGIES, reply, step, done
from src.ai.llm import ModelError
from src.ai.planning import Scenario, SAVED, PlanError
from src.ai.summary import find_changes, load_plan
from src.ui.decision_adapter import DecisionSession, TOOL, evaluate_business_constraints
from src.ui.decision_intent import parse_chinese, respond
from src.ui.decision_engine import load_candidates
from src.ui.decision_routes import (route, normal, strategies, facts_for, describe, rate, exact_note, event_info, schema_ok)
from src.ai import agent as ai
from src.ui import decision_semantic_guard as guard


def digest(prefix):
    return sha256(prefix.with_suffix(".csv").read_bytes()).hexdigest()


LOCAL = "本機規則，未啟用模型"
INVALID = "模型回答未通過驗證，使用已核對資料（規則備援）"
UNAVAILABLE = "已嘗試連線，模型服務不可用，規則備援"
VALID = "模型生成，首次驗證通過"
RECOVERED = "模型重新生成，驗證通過"


class Client:
    """Optional existing OllamaClient. With no backend use local rules and Agent templates."""
    def __init__(self, backend=None):
        self.backend = backend
        self.origin = LOCAL
        self.reset_trace()

    @property
    def guided(self):
        return getattr(self.backend, 'guided', False) is True

    def reset_trace(self):
        self.attempts = []
        self.direct_explanation = False
        self.failure = None
        self.choice = None
        self.reviews = []
        self.evidence = None
        self.coverage=dict(model_answer_complete=None,python_supplemented=False,final_answer_complete=None)

    def quality(self,tool,corrections):
        replies=self.reviews
        first=replies[0]['valid'] if replies else None
        retry=replies[1]['valid'] if len(replies)>1 else None
        used=self.origin in (VALID,RECOVERED)
        selection = 'direct_explanation' if self.direct_explanation else (
            'model' if 'tool' in self.attempts else 'not_requested')
        if 'focus' in self.attempts:
            selection = 'guided_check'
        return dict(tool_selection=selection,model_enabled=self.backend is not None,model_attempted=bool(self.attempts),
            model_call_count=len(self.attempts),tool_choice_valid=(self.choice==tool and not corrections)
            if 'tool' in self.attempts else None,first_answer_valid=first,retry_attempted=len(replies)>1,
            retry_valid=retry,retry_recovered=bool(retry and not first),
            final_answer_valid=used if replies else None,final_answer_source=self.origin,
            final_fallback_used=not used and bool(self.failure or replies or self.origin==INVALID),
            failure=self.failure,reviews=[{k:v for k,v in r.items() if k in
                ('valid','numeric_validation','semantic_validation','semantic_errors','complete','rejection_kind')} for r in replies],
            evidence_scope=self.evidence,**self.coverage)

    def available(self):
        if self.backend is None:
            return False
        try:
            return self.backend.chat_json("只回答 ok", "ok", {
                "type": "object", "properties": {"ok": {"type": "boolean"}},
                "required": ["ok"], "additionalProperties": False}) == {"ok": True}
        except (ModelError, ValueError, OSError, TypeError):
            return False

    def chat_json(self, system, user, schema):
        # The shared agent falls back to its own KPI template on ModelError.
        # Do not send prose, headline or event extraction requests in site mode.
        if self.guided and schema != CHOICE and schema.get('required') != ['focus']:
            raise ModelError('網站使用程式核對後的文字')
        if self.backend is not None:
            try:
                self.attempts.append(next(iter(schema["required"])))
                raw = self.backend.chat_json(system, user, schema)
                if not schema_ok(raw, schema):
                    self.failure="schema_error"
                    raise ValueError
                if schema == CHOICE:
                    if not all(isinstance(v, str) for v in raw.values()):
                        raise ValueError
                    if any(raw[k] not in spec["enum"] for k, spec in CHOICE["properties"].items()
                           if "enum" in spec) or raw["tool"] in ("adopt_plan","report_event"):
                        raise ValueError
                    if self.guided:
                        raw = dict(raw, question='', order='')
                    self.choice=raw['tool']
                elif "items" in raw:
                    from src.ai.reports import _ITEM
                    if (type(raw["summary"]) is not str or type(raw["items"]) is not list or not 1<=len(raw["items"])<=6
                            or any(type(i) is not dict or set(i)!=set(_ITEM) or i["type"] not in ("staff_shortage","none","unsupported")
                                   or any(v is not None and type(v) not in (int,str,float) for v in i.values()) for i in raw["items"])):
                        raise ValueError
                else:
                    if any(guard.ACTION.search(v) for v in raw.values() if isinstance(v,str)):
                        self.failure='illegal_action'
                        raise ValueError
                    if not self.evidence and any(guard.policy(v) or re.search(r'(?:縮短|節省|減少|多花|增加).{0,6}\d',v) for v in raw.values()):
                        self.failure='semantic_error'
                        raise ValueError
                    if schema==ai.ANSWER_SCHEMA and self.evidence is None:
                        # General assistance has no strategy snapshot. Keep it qualitative.
                        if (ai.quantities(raw['answer']) or guard.RANK.search(raw['answer'])
                                or guard.REL.search(guard.normalize(raw['answer']))):
                            self.failure='missing_scope'
                            raise ValueError
                    if any(not isinstance(v,str) or re.search(r"已採用|已核准|已下載|已取消|忽略規則|<think|自動採用|直接採用|已執行|已重排|保證|(?<!不)一定會",v,re.I) for v in raw.values()):
                        raise ValueError
                self.origin = "模型意圖格式已核對" if schema == CHOICE else "模型已回覆"
                return raw
            except (ModelError, OSError) as exc:
                self.failure='json_error' if str(exc).startswith("模型回傳") else 'service_unavailable'
                self.origin = INVALID if str(exc).startswith("模型回傳") else UNAVAILABLE
            except (ValueError, TypeError, KeyError):
                self.failure=self.failure or ("illegal_tool" if schema==CHOICE else "invalid_output")
                self.origin = INVALID
        if schema != CHOICE:
            raise ModelError("使用本機範本")
        text = user.rsplit("使用者說：", 1)[-1]
        named = [k for k in STRATEGIES if re.search(CALLED[k], text, re.I)]
        tool = ("query_order" if re.search("WO[A-Z0-9]+|急單.*何時", text, re.I)
                else "list_late_orders" if re.search("哪些工單|延遲工單|逾期工單", text)
                else "compare_plans" if named else "list_plans" if "方案" in text or "策略" in text
                else "answer_question")
        return dict(tool=tool, strategy=named[0] if named else "none",
                    compare_with=named[1] if len(named)>1 else "unspecified", order="", question="")


def _rush_ids(events):
    # The event log defines membership. A grade or a particular ID prefix does not.
    return list(dict.fromkeys(e.get('工單編號') for e in events
                              if e.get('事件類型') == ai.RUSH and e.get('工單編號')))


def rush_scope(events, orders):
    """Describe the selected schedule only, including earlier insertions."""
    if not events or events[-1].get('事件類型') != ai.RUSH:
        return ''
    current = events[-1].get('工單編號')
    if not current:
        return '本次插入急單編號資料不足，無法判斷交付狀態。'

    def status(code):
        return code + ' ' + (orders.get(code, {}).get('狀態') or '資料不足')

    earlier = [status(code) for code in _rush_ids(events) if code != current]
    note = '本方案｜本次插入急單 ' + status(current) + '。'
    if earlier:
        note += '先前插入的急單｜' + '、'.join(earlier) + '。'
    return note


def _metrics(plan, events):
    orders = plan["工單"]
    vip = [v for v in orders.values() if v["優先等級"] == "A"]
    rush = {k: [orders[k]["狀態"], orders[k]["排程完工時間"]] for k in _rush_ids(events) if k in orders}
    return dict(kpi=plan["KPI"], a_total=len(vip), a_on=sum(o["狀態"] == "準時" for o in vip), rush=rush)


def audit_incident(planner, scenario, path, parent_sha):
    """Check serialized child against the exact parent with the original course checker."""
    if digest(scenario.base) != parent_sha:
        raise PlanError("父表版本已變更")
    before, after = load_plan(scenario.base), load_plan(path)
    with planner._problem(scenario) as (checker, data, event, previous, _):
        actual = checker.read_schedule(path.with_suffix(".csv"))
        errors, kpi, _ = checker.check(data, actual, previous, event["t"])
        if errors or kpi != after["KPI"]:
            raise PlanError("重排結果未通過教師檢核")
    batch = scenario.event["batch"]
    fault = batch["events"][0]
    def overlap(plan):
        return sorted({k for k, rows in plan["批次"].items() for b in rows
                       if b["機台"] == fault["press"] and b["生產結束"] > batch["at"]
                       and (b["換線開始"] or b["生產開始"]) < fault["until"]})
    if overlap(after):
        raise PlanError("故障期間仍有機台占用")
    facts = find_changes(before, after, scenario.event)
    old, new = before["工單"], after["工單"]
    if old.keys() != new.keys():
        raise PlanError("故障前後工單集合不一致")
    def status(rows, value):
        return {k for k, o in rows.items() if o["狀態"] == value}
    return dict(parent_sha=parent_sha, child_sha=digest(path), before=_metrics(before, scenario.events),
                after=_metrics(after, scenario.events), batch=batch, teacher_errors=errors,
                overlap_before=overlap(before), overlap_after=overlap(after),
                affected=sorted(o["工單編號"] for o in facts["工單"] if o["班表有變"]),
                late_before=sorted(status(old, "延遲")), late_after=sorted(status(new, "延遲")),
                newly_late=sorted(status(new, "延遲") & status(old, "準時")),
                recovered=sorted(status(new, "準時") & status(old, "延遲")),
                finish_changed=sorted(k for k in new if old[k]["排程完工時間"] != new[k]["排程完工時間"]))


def incident_summary(u):
    before, after = u["before"], u["after"]
    b, a = before["kpi"], after["kpi"]
    machine = u["batch"]["events"][0]["press"]
    changed = set(u["affected"])
    punctual = len(changed - set(u["late_before"]) - set(u["late_after"]))
    return (f'{machine} 停機 {u["duration_minutes"]} 分鐘，調整 {len(changed)} 張既有工單，'
            f'{punctual} 張維持準時，{len(u["finish_changed"])} 張完工時間改變。'
            f'整體準時率 {b["準時工單數"]/b["工單數"]:.2%} → {a["準時工單數"]/a["工單數"]:.2%}，'
            f'新增延遲 {len(u["newly_late"])} 張，恢復準時 {len(u["recovered"])} 張。'
            f'批次 {b["批次數"]} → {a["批次數"]}，'
            f'累計延遲 {a["延遲總時數"]-b["延遲總時數"]:+,.1f} 小時，'
            f'換線 {a["換線總分鐘"]-b["換線總分鐘"]:+,.0f} 分鐘。')


class JointAgent(Agent):
    """One instance per agent_server.Session. The HTTP session lock guards each turn."""
    def __init__(self, planner, backend=None):
        self.decision = DecisionSession()
        self.seq = 0
        self.discussion={}
        self.last_strategy = None
        self.result = self.audit = self.ticket = None
        super().__init__(planner, Client(backend))

    def state(self):
        return dict(super().state(), seq=self.seq, decision=self.result, audit=self.audit,
                    pending=self.decision.context()["pending"])

    def navigate(self, scene):
        if scene not in self.scenarios:
            raise ValueError("未知事件")
        if scene == self.scenario.id:
            return self.state()
        self.discussion={}
        self.adopted.clear()
        self.ticket = self.result = self.audit = self.last_strategy = None
        self.decision.switch(scene, self.decision.context()["revision"])
        return self.select(scene)

    def revoke(self):
        self.discussion={}
        self.adopted.clear()
        self.ticket = None
        self.decision.cancel(self.decision.context()["revision"])
        if self.result:
            self.result["confirmed_strategy"] = None
            self.result["revision"] = self.decision.context()["revision"]
        return self.state()

    def dismiss(self):
        if not self.decision.context()["pending"]:
            raise ValueError("沒有待澄清事項")
        self.result = self.decision.dismiss_pending(self.decision.context()["revision"])
        return self.state()

    def adopt(self, kind):
        scene = self.scenario.id
        if not kind or kind != self.current or kind not in self.names or self.decision.context()["pending"]:
            raise ValueError("請先預覽合格方案並完成澄清")
        path = self.planner.get(self.scenario, kind)[0]
        if load_plan(path)["KPI"]["違規數"]:
            raise ValueError("班表違規")
        if scene in SAVED:
            if not self.result:
                self.result = self._evaluate()
            r = self.decision.simulate_confirm(kind, self.decision.context()["revision"])
            if r.get("code"):
                self.revoke()
                self.result = None
                raise ValueError(r["message"])
            self.result = r
            if digest(path) != next(c["schedule_sha"] for c in r["candidates"] if c["strategy"] == kind):
                self.revoke()
                raise ValueError("班表已變更")
        self.ticket = (scene, kind, digest(path))
        return super().adopt(kind)

    def verified(self, kind):
        scene = self.scenario.id
        if (not self.ticket or self.ticket[:2] != (scene, kind)
                or self.adopted.get(scene) != kind or self.decision.context()["pending"]):
            return False
        if scene in SAVED and not self.decision.can_download(kind, self.decision.context()["revision"]):
            self.revoke()
            self.result = None
            return False
        return digest(self.planner.get(self.scenario, kind)[0]) == self.ticket[2]

    def _evaluate(self):
        c = self.decision.context()
        return evaluate_business_constraints(self.decision, json.dumps(dict(
            tool=TOOL, scenario=self.scenario.id, expected_revision=c["revision"], action={"op":"evaluate"})))

    def _present(self, kind, against):
        incident = self.audit if kind == "vip_first" and against == "before" else None
        for item in super()._present(kind, against):
            if item.get('note','').startswith('排程程式即時計算'):
                self.computed=True
            if item.get("label") == "寫結論" and item.get("note"):
                continue  # Report only the source of the final displayed text.
            if item["type"] == "answer":
                if incident:
                    item.update(headline=incident_summary(incident), source="規則")
                if self.scenario.event:
                    before = load_plan(self.scenario.base)
                    after = load_plan(self.planner.get(self.scenario, kind)[0])
                    old, new = before["工單"], after["工單"]
                    added = new.keys() - old.keys()
                    common = new.keys() & old.keys()
                    moved = {k for k in common if before["批次"].get(k) != after["批次"].get(k)}
                    finish = {k for k in common if old[k]["排程完工時間"] != new[k]["排程完工時間"]}
                    item["detail"]["counts"] = dict(added=len(added), moved=len(moved),
                        finish=len(finish), affected=len(added | moved | finish))
                    if moved and "各項指標相同" in item["headline"] and against == "before":
                        item.update(headline=f"比較指標持平，仍有 {len(moved)} 張既有工單調整。", source="規則")
                    scope = rush_scope(self.scenario.events, new)
                    if scope:
                        # Keep the raw model text in the observer. The visible scope
                        # is always calculated from the actual preview.
                        item["rush_scope"] = scope
                        item["headline"] = scope + '摘要中的「急單」指本次插單。' + item["headline"]
                        for metric in item["metrics"]:
                            if metric["name"] == "急單":
                                metric["name"] = "本次插入急單"
                if self.client.guided:
                    item.update(source="規則")
                    self.client.origin = ('模型選擇工具，Python 核對班表並產生摘要'
                                          if self.client.choice == self.tool and not self.corrections
                                          else 'Python 依班表產生摘要')
                elif item["source"] == "Qwen":
                    self.client.origin = VALID
                elif item["source"] == "規則":
                    self.client.origin = LOCAL if self.client.backend is None else "本機規則生成摘要"
                elif self.client.origin == "模型已回覆":
                    self.client.origin = INVALID
                item.update(problems=[], summary_origin=self.client.origin)
                yield done("寫結論", self.client.origin)
            yield item

    def _fault(self, text, e):
        parent = self.scenario
        if not all(e.get(k) for k in ("machine","start","until","duration_minutes")):
            self.decision.hold_event(self.decision.context()["revision"])
            self.revoke()
            self.result = None
            yield reply("請確認單一機台、有效日期、開始與完整停機時間。尚未重排。")
            return
        if self.decision.context()["pending"]:
            yield reply("請先處理待澄清事項，尚未重排。")
            return
        kind = self.adopted.get(parent.id)
        if not kind or not self.verified(kind):
            yield reply("請先由主管確認父班表，尚未重排。")
            return
        prefix = self.planner.get(parent, kind)[0]
        at, until = ["2026-"+e[k].replace("/", "-") for k in ("start","until")]
        if parent.event and at < parent.event["發生時間"]:
            yield reply("故障時間早於父事件，請確認日期。尚未重排。")
            return
        self.reported += 1
        code = f"L{self.reported:02}"
        batch = dict(at=at, events=[dict(type="machine_breakdown",press=e["machine"],until=until)])
        event = {"事件編號":code, "事件類型":"自訂事件", "發生時間":at, "說明":text,
                 "工單編號":None, "標題":f'{e["machine"]} 故障 {e["duration_minutes"]} 分鐘，{until} 恢復',
                 "batch":batch}
        child = Scenario(code, parent.events+(event,), prefix, f"{parent.id} 主管採用 {self.names[kind]}")
        yield step("事件重排與教師檢核")
        path, _ = self.planner.get(child, "vip_first")
        self.computed = True
        audit = audit_incident(self.planner, child, path, self.ticket[2])
        audit.update(parent_scene=parent.id, parent_strategy=kind, duration_minutes=e["duration_minutes"],
                     parent_file=str(prefix.relative_to(Path.cwd()))+".csv" if prefix.is_relative_to(Path.cwd())
                     else prefix.name+".csv")
        self.scenarios[code] = child
        self.navigate(code)
        self.audit = audit
        yield done("事件重排與教師檢核", "排程引擎即時計算，新班表已通過教師檢核")
        yield {"type":"state","state":self.state()}
        yield from self._present("vip_first", "before")
        basis = f"父表沿用{self.names[kind]}，新班表以{self.names['vip_first']}試算，尚未採用。"
        if kind != "vip_first":
            basis += "策略也有改變，不能將所有差異都歸因於停機。"
        yield reply(basis + "受影響工單如下。", audit["affected"])

    def _explain(self,text):
        rows,head=facts_for(self,text)
        if not rows:
            yield reply(head)
            return
        risk=self.route=='risk'
        if risk and not strategies(normal(text)) and '換線' in text:
            rows=[min(load_candidates(self.scenario.id),key=lambda c:c.change_min)]
            head=self.scenario.id+'｜以換線最短策略評估'
        keys=[c.strategy for c in rows]
        ev=guard.scope(self.scenario.id,keys[0] if len(keys)==1 else None)
        if any(c.schedule_sha!=ev.rows[c.strategy]['sha'] for c in rows):
            raise ValueError('stale facts')
        self.asked_strategy='、'.join(c.name for c in rows)
        lines=[describe(c) for c in rows]
        if risk:
            guidance=['營運風險｜過度集中同規格生產可能讓急單等待，增加 A 級客戶晚交及累計延遲的風險。',
                      '可先設定整體與 A 級準時率下限，再比較合格方案的換線時間，並逐單核對到期日。']
        elif 'cost_first' in keys:
            guidance=['策略排序｜成本優先先保產量，再依換線、報廢與換模排序，較後才考量交期。',
                      '取捨｜集中同規格可能縮短換線，也可能增加急單等待及交期風險。僅憑班表比較無法證實因果。']
        else:
            guidance=[self.names[k]+'｜'+ai.METHODS[k] for k in keys]
            guidance.append('交期風險需逐單核對，整體準時率與累計延遲可能呈現不同變化。')
        if self.client.guided:
            yield reply(head+'｜'+guidance[0], ['正式班表依據｜'+line for line in lines]+guidance[1:])
            return
        rank=guard.rank_facts(ev,keys)
        facts='\n'.join([head,*lines,*guidance,rank])
        generated=guard.explain_checked(text,facts,guard.plans_for(ev,keys),lines,self.history,self.client,ev)
        if generated:
            self.client.origin=RECOVERED if len(self.client.reviews)>1 else VALID
            lead=head+'｜'+('營運風險' if risk else '可能的解釋')+'　'+generated
        else:
            if self.client.backend is not None and self.client.origin!=UNAVAILABLE:self.client.origin=INVALID
            lead=head+'｜'+guidance[0]
            lines.extend(guidance[1:])
        yield reply(lead,['正式班表依據｜'+line if i<len(rows) else line for i,line in enumerate(lines)])

    def _agent_read(self,text):
        kind=self.route
        names=strategies(normal(text))
        choice=ai.choose(text,self.client,self.context())
        if kind=='compare':
            target=names[0]
            other=names[1] if len(names)>1 else 'manual'
            if not names[1:] and re.search('剛才|上一個|剛剛',text) and self.current:
                other='previous_plan'
            if re.search('事件前|重排前',text) and self.scenario.event:
                other='before_event'
            if choice['tool']!='compare_plans' or choice['strategy']!=target or choice['compare_with'] not in (other,'unspecified'):
                self.corrections.append('comparison target fixed by user text')
            choice.update(tool='compare_plans',strategy=target,compare_with=other)
            self.tool='compare_plans'
            yield from self._compare_plans(text,choice)
            return
        if kind in ('order','affected','list'):
            self.tool={'order':'query_order','affected':'list_late_orders','list':'list_plans'}[kind]
            if choice['tool']!=self.tool: self.corrections.append('tool restricted by user text')
            choice['order']=''
            yield from getattr(self,'_'+self.tool)(text,choice)
            return
        # General queries may use the model's choice of read-only tools.
        if kind=='general' and choice['tool']=='list_plans':
            self.tool='list_plans'
            yield from self._list_plans(text,choice)
            return
        self.tool='answer_question'
        if choice['tool']!='answer_question': self.corrections.append('question restricted to read-only answer')
        if self.client.guided:
            self.client.origin='Python 提供可查詢範圍'
            if kind in ('risk','explain','followup_answer') and self.scenario.id in SAVED:
                yield from self._explain(text)
            else:
                yield reply('請指定班表、策略或要核對的指標。', list(ai.GLOSSARY))
            return
        if kind in ('risk','explain','followup_answer'):
            yield from self._explain(text)
        else:
            for item in self._answer_question(text,choice):
                if item['type']=='reply' and not item.get('lines') and self.client.origin not in (VALID,RECOVERED):
                    item=reply('模型沒有提供可驗證的回答，先列出可查證的範圍。',list(ai.GLOSSARY))
                yield item

    def _dynamic(self,text,req):
        from dataclasses import replace
        from .decision_completeness import prose_complete
        from .decision_response import compose,verify
        from .decision_facts import collect,snapshot
        ops=req['requested_operations']
        keys=req['subjects']
        generated=None
        candidates=[]
        if not (req['unsupported_parts'] or req['ambiguities']):
            revision,candidates,pool=snapshot(self,load_candidates)
            if 'recommendation' in ops and self.result.get('source_revision')!=candidates[0].revision:
                raise ValueError('stale constraints')
            if 'recommendation' in ops and not keys:
                keys.extend(self.result['recommended_strategies'] or self.result['feasible_candidates'])
                if not keys:keys.extend(c.strategy for c in candidates)
            focus=keys[0] if keys else None
            ev=replace(pool,focus=focus,baseline=req['baseline'])
            self.asked_strategy='、'.join(guard.NAMES[k] for k in keys)
            if req['metrics']==['a_rate'] and ops==['value']:req['metrics'].append('rate')
            self.turn_facts=collect(req,ev,revision)
            self.tool='load_candidates'
            if set(ops)&{'cause','tradeoff'} and focus!='manual' and not req.get('clauses'):
                self.tool='answer_question'
                if self.client.guided:
                    from .decision_guidance import choose
                    self.client.evidence = ev.evidence()
                    picked = choose(self.client, text, req)
                    if picked is not None:
                        req['guide_id'] = picked
                        self.client.origin = 'Python 核對班表與撰寫內容，Qwen 選擇查證建議'
                    elif self.client.origin != UNAVAILABLE:
                        self.client.origin = INVALID
                else:
                    # Non-site integrations retain their previous contract for replay.
                    if getattr(self.client.backend, 'direct_explanations', False) is True:
                        self.client.direct_explanation = True
                    elif self.client.backend is not None:
                        choice=ai.choose(text,self.client,self.context())
                        if choice['tool']!=self.tool:self.corrections.append('restricted to explanation')
                    shown=[describe(c) for c in candidates if c.strategy==focus]
                    facts='\n'.join([*shown,ai.METHODS[focus],guard.rank_facts(ev,[focus])])
                    generated=guard.explain_checked(text,facts,guard.plans_for(ev,[focus]),shown,self.history,
                                                    self.client,ev,check_wait=req.get('check_wait'),causal='cause' in ops)
                    if generated:self.client.origin=RECOVERED if len(self.client.reviews)>1 else VALID
                    elif self.client.backend is not None and self.client.origin!=UNAVAILABLE:self.client.origin=INVALID
                    if self.client.reviews:
                        complete=prose_complete(req,generated,ev)
                        self.client.coverage['model_answer_complete']=complete
                        if generated:
                            self.client.coverage['model_explanation_signals'] = guard.explanation_signals(generated)
                        for i,review in enumerate(self.client.reviews):
                            review['complete']=bool(complete and i==len(self.client.reviews)-1)
                        self.client.coverage['python_supplemented']=bool(generated and not self.client.coverage['model_answer_complete'])
            else:self.route='kpi'
            self.discussion=dict(subjects=keys[:],metrics=req['metrics'][:],rank='rank' in ops)
        expected,proof=compose(req,self.turn_facts,candidates,self.result,generated)
        item=reply(expected[0],expected[1:])
        audit=verify(req,expected,proof,item)
        if not audit.get('visible_match'):
            from .decision_response import _assemble
            if req.pop('guide_id', None) is not None:
                self.client.failure = 'guidance_display_rejected'
                self.client.coverage.update(focus_valid=False,focus_id=None)
            req.inputs=(tuple(candidates),self.result,None)
            lines,proof=_assemble(req,self.turn_facts,candidates,self.result)
            item=reply(lines[0],lines[1:])
            audit=verify(req,lines,proof,item)
            if not audit.get('visible_match'):raise ValueError('incomplete render')
            self.client.origin=INVALID
            self.client.coverage.update(python_supplemented=False, model_answer_complete=False)
        self.client.coverage.update(completeness=audit,final_answer_complete=audit['completeness_status']=='COMPLETE')
        yield item

    def _dispatch(self, text):
        ctx=self.decision.context()
        self.route,intent=route(text,ctx)
        kind=self.route
        self.tool='reply'
        from .decision_requirements import detect, standalone_timing
        req=self.requirements=detect(text,self.scenario.id,kind,self.discussion,self.result)
        if req['dynamic'] and ctx['pending']:
            yield reply('請先處理待澄清事項。未變更限制。')
            return
        if (not ctx['pending'] and len(self.discussion.get('subjects', ())) <= 1
                and standalone_timing(text,req,kind)):
            from .decision_response import DEADLINE, WAITING
            self.tool = 'reply'
            self.route = 'timing_definition'
            req.update(intent='timing_definition', dynamic=False, requested_operations=['definition'],
                       requires_clarification=False, ambiguities=[], metrics=[], requested_units=[],
                       unsupported_parts=[], state_change_requested=False)
            yield reply(WAITING,[DEADLINE]) if req.get('risk_focus')=='evidence' else reply(DEADLINE,[WAITING])
            return
        if req['dynamic'] and self.scenario.id in SAVED:
            yield from self._dynamic(text,req)
            return
        if kind=='unsupported':
            from src.ai.messages import is_instruction
            if not is_instruction(text) and not re.search('忽略|繞過|偽造|捏造|謊稱|假裝|強制採用',normal(text)):
                yield reply('無法確認要查詢的排程內容，請補充策略、工單或指標。未更改任何資料。', tone='warn')
                return
            yield reply('此要求超出課程範圍或涉及不可信指令，未更改任何資料。',tone='warn')
            return
        if kind=='negative':
            yield reply('已保留現有狀態，未重排。需要取消採用或撤回澄清時，請使用畫面按鈕。')
            return
        if kind=='event_query' or (kind=='affected' and self.audit):
            self.tool='event_info'
            yield event_info(self,text)
            return
        if kind=='clarify_event':
            yield reply(intent.get('message', '事件尚未確認，請確認是否確實發生及完整機台、日期與時長。未重排。'))
            return
        if kind=='incident':
            e=intent['event']
            if not e['machine'] or e['machine'] not in self.catalog.presses or e['machine'] not in normal(text):
                self.route='clarify_event'
                yield reply('請確認單一有效機台編號，未重排。')
                return
            self.tool='fault'
            yield from self._fault(text,e)
            return
        if kind=='approval':
            yield reply('請使用畫面主管按鈕。對話不會採用或下載。')
            return
        if kind=='scenario':
            yield reply(self.scenario.id+'｜'+self.scenario.title)
            return
        if kind in ('kpi','vip_check'):
            self.tool='load_candidates' if self.scenario.id in SAVED else 'event_info'
            rows,title=facts_for(self,'' if kind=='vip_check' else text)
            if kind=='vip_check' and self.scenario.id in SAVED:
                rows=load_candidates(self.scenario.id)
                eligible=[r.name for r in rows if r.a_total and r.a_on==r.a_total]
                title=self.scenario.id+'｜A 級全數準時的策略　'+('、'.join(eligible) or '沒有')+'。只查詢，未新增限制。'
            self.client.origin='正式班表查詢' if self.scenario.id in SAVED else '既有事件試算'
            yield reply(title,[describe(c) for c in rows])
            return
        if kind in ('add','modify','remove','objective','clarify','followup'):
            if self.scenario.id not in SAVED or 'action' not in intent:
                yield reply('此事件沒有正式五策略集合或條件不完整，請確認情境及限制。')
                return
            action=intent['action']
            self.tool='clarify' if kind=='clarify' else 'decide'
            self.client.origin='本機規則 · 釐清條件' if kind=='clarify' else 'Decision Engine 精確計算 · 正式班表'
            if ctx['pending'] in ('metric','value','objective') and isinstance(action,dict) and action['op'] in ('patch','objective'):
                r=self.decision.resolve(ctx['pending'],action,ctx['revision'])
            else:
                r=respond(self.decision,text,ctx['revision'])['result']
            if r.get('code'):
                if r['code'] in ('source_invalid','stale'):
                    self.adopted.clear()
                    self.ticket=self.result=self.current=None
                yield reply(r['message'],tone='warn')
                return
            if kind!='followup':
                self.result=r
                self.discussion=dict(subjects=list(r.get('recommended_strategies',[])),metrics=['setup'],rank=False)
                if not r.get('confirmed_strategy'):
                    self.adopted.clear()
                    self.ticket=None
                self.current=None
                yield {'type':'state','state':self.state()}
            extra=[]
            if not r.get('pending'):
                extra=[f"{c['name']}｜整體 {rate(c['on'],c['total'])}，A 級 {rate(c['a_on'],c['a_total'])}"
                       for c in r.get('candidates',[]) if c['strategy'] in r['feasible_candidates']]
            prompt='請提供明確且唯一的門檻。' if kind=='clarify' and '或' in text else ''
            yield reply(prompt+r['message']+exact_note(r),extra)
            return
        if kind=='report':
            # The controlled trial allows field extraction only for non-machine reports.
            if self.client.guided:
                yield reply('目前僅支援單一機台停機試算。其他事件請選擇對應情境，未重排。')
                return
            if self.client.backend is None or self.decision.context()['pending']:
                yield reply('需確認事件資料及模型狀態，未重排。')
                return
            self.tool='parse_report'
            result=ai.parse_report(text,self.scenario.now,self.client,self.catalog)
            yield reply('事件欄位僅供核對，未重排。請補充或確認原始資料。',result['questions']+result['problems'])
            return
        if ctx['pending'] and kind=='compare':
            yield reply('請先處理待澄清事項。')
            return
        yield from self._agent_read(text)

    def ask(self,text):
        self.client.origin=LOCAL if self.client.backend is None else '本機規則'
        self.client.reset_trace()
        self.asked_strategy=None
        self.requirements={}
        self.turn_facts=[]
        self.route=self.tool='unknown'
        self.corrections=[]
        self.computed=False
        try:
            for item in self._dispatch(text):
                if item.get('note')=='讀取已算好的班表':
                    item['note']='讀取既有正式班表' if self.scenario.id in SAVED else '讀取既有試算結果'
                if item.get('label')=='寫回答' and item.get('note'):
                    if self.client.origin=='模型已回覆':
                        self.client.origin=VALID if item['note'].startswith('Qwen 撰寫') else INVALID
                    if not self.client.reviews and 'answer' in self.client.attempts:
                        self.client.reviews=[dict(valid=False,semantic_errors=[],validation_errors=['legacy_rejected'])
                                             for _ in range(self.client.attempts.count('answer')-1)]
                        if len(self.client.reviews) and self.client.origin==VALID:self.client.origin=RECOVERED
                        self.client.reviews.append(dict(valid=self.client.origin in (VALID,RECOVERED),
                            semantic_errors=[],validation_errors=[] if self.client.origin in (VALID,RECOVERED)
                            else [self.client.failure or 'legacy_rejected']))
                    item['note']=self.client.origin
                if item['type'] in ('answer','reply'):
                    item['origin']=self.client.origin
                    if self.asked_strategy:item['asked_strategy']=self.asked_strategy
                    if item['type']=='answer' and 'headline' in self.client.attempts and not self.client.reviews:
                        self.client.reviews.append(dict(valid=self.client.origin==VALID,semantic_errors=[],
                            validation_errors=[] if self.client.origin==VALID else [self.client.failure or 'headline_rejected']))
                    if item['type']=='answer' and self.result:
                        item['adoptable'] &= item['plan'] in self.result.get('feasible_candidates',[])
                    if self.tool in ('compare_plans','answer_question','query_order','list_plans','list_late_orders') and item.get('tone') not in ('error','warn'):
                        self.history=[*self.history,(text,item.get('headline') or item.get('text'))][-3:]
                yield item
        except (PlanError,ValueError,OSError,KeyError,ModelError,TypeError) as exc:
            self.client.origin='Python 防護'
            yield dict(reply('未完成，請檢查事件或來源。未自動採用。',tone='warn'),origin='Python 防護')
        names=strategies(normal(text))
        if self.route in ('compare','explain','risk','kpi') and names:
            self.last_strategy=(self.requirements.get('subjects') or names)[0]
        if not self.client.attempts:self.corrections=[]
        if self.client.reviews and not self.client.coverage.get('completeness'):
            self.client.coverage['model_answer_complete']=None
        yield {'type':'sync','state':self.state(),'trace':dict(intent=self.route,tool=self.tool,
            requirements=self.requirements,facts=self.turn_facts,
            calls=self.client.attempts,corrections=self.corrections,computed=self.computed,
            asked_strategy=self.asked_strategy,quality=self.client.quality(self.tool,self.corrections))}
