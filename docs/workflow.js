// Historical evidence only. The dashboard owns all decisions and downloads.
window.setupWorkflow = function ({data, plans, selected, adopt, undo, open, download, notify}) {
  const $ = id => document.getElementById(id);
  const root = $('ai-workflow'), picker = $('wf-picker'), content = $('wf-content');
  const archive = window.M_FACTORY_WORKFLOW;
  const messages = Array.isArray(archive?.messages) ? archive.messages : [];
  const labels = {order_id:'工單編號',press:'機台',quantity:'數量',due_time:'需求完工時間',
    down_hours:'停機小時數',down_until:'停機結束時間',lot_id:'到貨批號',arrival_time:'新預計到貨時間',
    customer_type:'客戶類型',pattern:'花紋',size:'規格',version:'版本',hours_from:'時數起算'};
  const metrics = [['工單數','張'],['準時工單數','張'],['準時率','%'],['延遲總時數','小時'],
    ['換線總分鐘','分鐘'],['首模報廢生胎重量kg_估計','kg'],['違規數','項']];
  const number = n => n.toLocaleString('zh-TW',{maximumFractionDigits:2});
  let reader = '業務';

  function add(parent, tag, text, cls) {
    const el = document.createElement(tag);
    if (text != null) el.textContent = text;
    if (cls) el.className = cls;
    parent.append(el);
    return el;
  }
  function button(parent, text, action, primary=false) {
    const el = add(parent,'button',text,primary?'button primary':'button');
    el.disabled = !action;
    el.onclick = action;
    return el;
  }
  function panel(parent,n,title) {
    const box = add(parent,'article',null,'panel');
    const head = add(box,'h2');
    add(head,'span',n);
    add(head,'b',title);
    return box;
  }
  function detail(box,title,value) {
    const d = add(box,'details');
    add(d,'summary',title);
    add(d,'pre',JSON.stringify(value,null,2));
  }
  function field(box,label,value) {
    const line = add(box,'div',null,'wf-line');
    add(line,'span',label);
    add(line,'b',value ?? '—');
  }
  function context(m) {
    if (!m.event || m.review !== false || m.status !== '可重排' || !m.reschedule ||
        !m.method || m.issues?.length !== 0 || !m.raw || m.guard?.kind !== 'report' ||
        m.raw.event_type !== m.verified?.事件類型 || m.time !== m.verified?.發生時間 ||
        m.keys?.length !== 2 || messages.filter(x=>x.event===m.event).length!==1) return;
    const step = data.steps.find(s=>s.id===m.event);
    if (!step || step.kind!==m.raw.event_type || step.recommended!==m.plan ||
        m.plan!=='events_stable/'+m.event || Date.parse(m.time.replace(' ','T')+'Z') !==
        Date.parse(data.origin+'T00:00Z')+step.time*60000) return;
    if (step.target && step.target!==m.verified.工單編號) return;
    for (const [key,field] of [['press','機台'],['order_id','工單編號'],['lot_id','到貨批號']]) {
      if (m.verified[field] && m.raw[key]!==m.verified[field]) return;
    }
    const choice = step.choices.find(c=>c.plan===m.plan);
    const before=plans[step.base], after=plans[m.plan];
    if (!choice || !after?.kpi || !metrics.every(([k])=>m.historyKpi?.[k]===after.kpi[k]) ||
        ![before,after].every(p=>p?.batches?.length && p.orders.length===p.kpi?.工單數 &&
        metrics.every(([k])=>Number.isFinite(p.kpi[k]) && p.kpi[k]>=0) && p.kpi.違規數===0)) return;
    return {step,choice,before,after};
  }
  function evidence(m,ctx) {
    const grid = add(content,'div',null,'wf-grid');
    const original=panel(grid,'01','教師模擬原文');
    add(original,'strong',m.id+' · '+(ctx?m.event:m.status),'wf-tag');
    add(original,'p',m.text,'wf-message');
    add(original,'small',[m.sender,m.channel,m.time].join(' · '));
    add(original,'p',ctx?'可重排 · 採用前請人工覆核':m.status);
    const model=panel(grid,'02','預錄模型解析');
    add(model,'strong',m.raw?.event_type || '缺少資料','wf-tag');
    add(model,'p',m.guard?.kind==='report'?'現場通報 · '+m.guard.reason:m.guard?.reason || '缺少分類紀錄');
    for (const [k,name] of Object.entries(labels)) {
      if (m.raw?.[k]!=null || ['order_id','press','quantity','due_time','down_hours','down_until'].includes(k))
        field(model,name,m.raw?.[k]);
    }
    detail(model,'原始回覆及來源',{...archive.metadata,keys:m.keys,guard:m.guard,raw:m.raw});
    const checks=panel(grid,'03','Python 程式驗證');
    const skip=m.status==='不需重排';
    const status=ctx ? m.validation : skip ? '無須重排' :
      !m.raw?.event_type ? '缺少資料 · 需人工確認' :
      m.review && m.validation!=='驗證失敗' ? '需人工確認' : '驗證失敗';
    add(checks,'strong',status,ctx?'wf-ok':'wf-tag');
    if (m.correction) {
      add(checks,'p',m.correction.split('。')[0],'wf-math');
      add(checks,'p',m.correction.split('。')[1]);
    }
    if (ctx) {
      add(checks,'small','欄位　模型原值 → Python 核對結果');
      for (const [name,value] of Object.entries(m.verified)) {
        if (['事件類型','發生時間'].includes(name)) continue;
        const raw=m.raw[Object.keys(labels).find(k=>labels[k]===name)];
        field(checks,name,(raw??'—')+' → '+value);
      }
      add(checks,'small','代號與主檔、必要欄位及歷史事件核對一致。'+
        (m.verified.料號?'料號及既有訂單資料由程式查表。':''));
    } else add(checks,'p',m.issues?.join('、') || m.reason || '資料不足，請人工核對。');
    detail(checks,'驗證紀錄',{結果:m.verified,問題:m.issues,模型理由:m.reason,歷史來源:m.plan});
  }
  function impact(box,m,{step,choice,before,after}) {
    add(box,'small','歷史班表 · 差額由 JavaScript 即時計算');
    add(box,'strong',step.base.split('/').pop().toUpperCase()+' → '+m.event+' · '+m.method,'wf-tag');
    const table=add(box,'table');
    const header=table.createTHead().insertRow();
    for (const title of ['指標','前一版','歷史重排','變化']) add(header,'th',title);
    const body=table.createTBody();
    for (const [k,u] of metrics) {
      const row=body.insertRow(), pct=u==='%';
      const a=before.kpi[k], b=after.kpi[k];
      const fmt=v=>pct?(100*v).toFixed(2)+'%':number(v)+' '+u;
      const diff=Math.round((b-a)*(pct?10000:100))/100;
      add(row,'th',k.startsWith('首模')?'首模估計耗損':k);
      add(row,'td',fmt(a)); add(row,'td',fmt(b));
      add(row,'td',!diff?'持平':(diff>0?'增加 ':'減少 ')+number(Math.abs(diff))+(pct?' 個百分點':' '+u));
    }
    const orders=Object.keys(choice.changes || {});
    add(box,'p','受影響工單（含新增） · '+orders.length+' 張');
    if (orders.length>4) detail(box,'查看工單',orders);
    else add(box,'small',orders.join('、') || '無異動');
    const nav=add(box,'div',null,'wf-actions');
    for (const [target,title] of [['top','查看事件'],['schedule','甘特圖'],['orders','工單明細']])
      button(nav,title,()=>open(m,target));
  }
  function summary(box,choice) {
    const tabs=add(box,'div',null,'wf-actions');
    for (const name of ['業務','現場']) {
      const tab=button(tabs,name+'版',()=>{reader=name; render(); $('wf-'+name)?.focus({preventScroll:true});},name===reader);
      tab.id='wf-'+name;
      tab.setAttribute('aria-pressed',String(name===reader));
    }
    const draft=choice.summary?.[reader];
    if (!draft || !['模型','固定範本'].includes(draft.來源) || typeof draft.開頭!=='string' ||
        !draft.開頭.trim() || ![draft.明細,draft.未採用原因].every(a=>Array.isArray(a) && a.every(x=>typeof x==='string'))) {
      add(box,'p','缺少可核對的摘要，請查看班表。'); return;
    }
    add(box,'small',draft.來源==='模型'?'開頭 · 預錄 Qwen，已經程式核對':'開頭 · 固定範本備援');
    add(box,'p',draft.開頭);
    if (draft.來源==='固定範本') add(box,'p',draft.未採用原因.join('、') || '未使用模型');
    add(box,'small','明細 · Python 比對前後班表');
    add(box,'p',[...draft.明細,draft.其餘,draft.提醒].filter(Boolean).join('\n'));
    button(box,'複製草稿',async()=>{
      try {
        await navigator.clipboard.writeText([draft.開頭,...draft.明細,draft.其餘,draft.提醒].filter(Boolean).join('\n'));
        notify('已複製，請先人工覆核');
      } catch { notify('請手動選取文字複製'); }
    });
    add(box,'small','發送前請人工覆核。此處不會傳送訊息。');
  }
  function decisions(box,m,{step,choice,after}) {
    const saved=step.choices.find(c=>c.plan===selected(step.id));
    add(box,'p','目前檢視 '+step.id+' 歷史班表 · 系統推薦 '+choice.label+' · 主管已採用 '+(saved?.label || '尚無'));
    add(box,'small',step.id==='E03'?'E03 五策略請至企業策略另選 E03，採用紀錄分開保存。':'此情境尚未提供五策略比較。');
    const actions=add(box,'div',null,'wf-actions');
    button(actions,'比較方案',()=>open(m,'compare'));
    button(actions,'模擬採用目前班表',saved===choice?null:()=>adopt(m),true);
    button(actions,'撤銷採用',saved?()=>{undo(m); render();}:null);
    button(actions,'匯出檢視班表 CSV',()=>download(after,step.id));
    add(box,'small',document.body.hasAttribute('data-stage')?'展示操作只在本次展示有效。':'主管採用紀錄保留於瀏覽器，不會改寫後續歷史排程、控制機台或傳送正式生產指令。');
  }
  function render() {
    content.replaceChildren();
    try {
      const m=messages.find(r=>r.id===picker.value);
      if (!m) throw Error();
      const ctx=context(m);
      evidence(m,ctx);
      if (!ctx) {
        add(content,'p','沒有可用的對應班表。排程影響、摘要、採用及下載均停用。','panel');
        return;
      }
      const grid=add(content,'div',null,'wf-grid wf-pair');
      impact(panel(grid,'04','歷史排程影響'),m,ctx);
      summary(panel(grid,'05','AI 變更摘要'),ctx.choice);
      decisions(panel(content,'06','主管決策'),m,ctx);
    } catch {
      content.textContent='資料不足或格式錯誤，已停用下游操作。請返回排程總覽。';
    }
  }
  for (const m of messages) {
    if (typeof m?.id==='string') picker.add(new Option([m.id,m.raw?.event_type || m.status,m.event].filter(Boolean).join(' · '),m.id));
  }
  if (messages.some(m=>m?.id==='MSG003' && m.event==='E02' && !m.review)) picker.value='MSG003';
  picker.oninput=()=>{reader='業務';render();};
  $('confirm').addEventListener('close',()=>{if (!root.hidden) render();});
  return render;
};
