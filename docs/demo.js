// Keep the normal document (including its scroll positions and unsaved filters)
// alive beneath a modal. The same application runs with memory-only storage inside.
window.mountDemo = function () {
  const steps = [
    ['初始排程總覽','從 VNS 班表看準時率、延遲與換線代價。'],
    ['三種排程比較','比較人工、Greedy 和 VNS。搜尋改善交期，也要看耗損。'],
    ['五種企業偏好','切換主管偏好，辨別推薦與目前檢視的方案。'],
    ['成本與交期取捨','Pareto 前緣只比較既有候選。換線時間與耗損不等於金額。'],
    ['E01 急單插單','從現場通報追蹤新增工單，對照初始 VNS 與歷史重排。'],
    ['E02 機台故障','看停機時段、異動工單與延遲代價。此處為已檢核的歷史班表。'],
    ['AI 解析與驗證','比對 LINE 原文與預錄抽取值，再看 Python 如何核對停機時數。'],
    ['排程影響與分眾摘要','切換業務與現場。模型開頭須核對，未通過時使用固定範本。'],
    ['E03 雙重營運限制','保留 A 級門檻，親自調降整體門檻，查看合格集合如何變動。'],
    ['主管確認與匯出','核對可行方案後親自採用，下載七欄 CSV。展示紀錄不會寫回。']
  ];
  const dialog=document.createElement('dialog');
  dialog.id='tour';
  dialog.setAttribute('aria-label','期末展示');
  dialog.innerHTML=`<header>
    <div><b id="progress" aria-live="polite"></b>
    <select aria-label="跳至展示步驟" id="jump"></select>
    <button id="prev">上一步</button><button id="next">下一步</button>
    <button id="restart">重新開始</button><button id="exit">結束展示</button>
    <button id="fold" aria-expanded="true">收合</button></div>
    <p id="focus"></p></header><iframe title="M Factory 展示操作區"></iframe>`;
  document.body.append(dialog);
  const get=id=>dialog.querySelector('#'+id);
  const frame=dialog.querySelector('iframe');
  steps.forEach(([name],i)=>get('jump').add(new Option(String(i+1).padStart(2,'0')+' '+name,i+1)));
  let index=1, snapshot, ready=false;
  const inside=()=>frame.contentDocument;
  const modal=()=>ready && inside().querySelector('dialog[open]');
  window.demoOpen=()=>dialog.open;
  function show(n) {
    if (!ready || modal() || n<1 || n>steps.length) return;
    if (get('jump').value!==String(n)) get('jump').blur();
    const doc=inside(), win=frame.contentWindow, api=win.demoBridge;
    const $=id=>doc.getElementById(id);
    const input=(id,value)=>{
      $(id).value=value;
      $(id).dispatchEvent(new win.Event('input',{bubbles:true}));
    };
    index=n;
    get('jump').value=n;
    get('progress').textContent=String(n).padStart(2,'0')+' / 10';
    get('focus').textContent=steps[n-1][1];
    get('prev').disabled=n===1;
    get('next').disabled=n===10;
    doc.body.dataset.stage=n;
    api.workflow.hidden=!(n>=5 && n<=8);
    api.dashboard.hidden=!api.workflow.hidden;
    $('tour-note').textContent='';
    if (n<=2) {
      api.goTo('START');
      if(n===2) {
        const counts=['manual','greedy','vns'].map(k=>api.plans[k]?.kpi?.準時工單數);
        $('tour-note').textContent=counts.every(Number.isFinite)?
          '準時工單　人工 '+counts[0]+' 張　→　Greedy '+counts[1]+' 張　→　VNS '+counts[2]+' 張':'比較資料不足';
      }
    } else if(n<=4) {
      if($('es-scenario').value!=='START') input('es-scenario','START');
      if(n===4 && $('bc-status')) {
        const update=()=>{
          if(doc.body.dataset.stage==='4') $('tour-note').textContent=$('bc-status').textContent.split('。')[0].replace(/（[^）]*本次限制）/,'');
        };
        update();
        $('es-body').onkeyup=$('es-body').onclick=update;
      }
    } else if(n<=8) {
      if(!api.renderWorkflow) { $('tour-note').textContent='缺少工作台檔案'; return; }
      const id=n===5?'MSG002':'MSG003';
      if(!Array.from($('wf-picker').options).some(o=>o.value===id)) {
        $('wf-content').textContent='缺少對應訊息，已停止展示此案例。';
        return;
      }
      if(n!==8 || $('wf-picker').value!==id) input('wf-picker',id);
      api.renderWorkflow();
      if(n===5 || n===6) {
        const m=win.M_FACTORY_WORKFLOW?.messages?.find(r=>r.id===id);
        $('tour-note').textContent=m?.event && doc.querySelector('.wf-pair') ?
          [m.event,m.time,m.verified.機台 || m.verified.工單編號,m.correction?.split('。')[0]].filter(Boolean).join(' · '):'缺少已驗證事件';
      }
    } else {
      if ($('es-scenario').value!=='E03') {
        api.goTo('E03');
        input('es-scenario','E03');
        if (!$('bc-reset')) return;
        $('bc-reset').click();
        $('bc-vip').click();
      }
      if (!$('bc-result')) return;
      if (!$('relax')) {
        doc.querySelector('#bc').insertAdjacentHTML('afterbegin',
          '<div id="tour-limits"><strong id="tour-decision"></strong><button class="button primary" id="relax">載入整體 93% · A 級 85%</button></div>');
        doc.querySelector('#es-files').insertAdjacentHTML('afterend',
          '<p id="tour-check">教師檢核以 E02 為前表，按 E03 時點核對凍結、數量與資源。畫面顯示存檔結果，下載不會重跑檢核。</p>');
      }
      const sync=()=>{
        if (+doc.body.dataset.stage<9) return;
        const winner=doc.querySelector('#bc-result [data-winner]');
        const ok=winner && !$('bc-output').hidden;
        const message=ok ? '請核對候選與目前檢視，再由主管確認。' : '尚無合格方案，請先調整限制。';
        $('tour-decision').textContent=message;
        $('relax').hidden=!!ok;
        if (n===10 && ok && $('es-view').value!==winner.dataset.winner)
          input('es-view',winner.dataset.winner);
      };
      $('relax').onclick=()=>{
        $('bc-reset').click();
        $('bc-vip').click();
        input('bc-overall','93.00');
        sync();
      };
      $('bc-controls').onchange=sync;
      $('bc').oninput=sync;
      sync();
    }
    win.scrollTo({top:0,behavior:'instant'});
  }
  function keyboard(e) {
    if (!dialog.open || !ready || e.defaultPrevented || e.altKey || e.metaKey || e.ctrlKey || e.shiftKey ||
        e.isComposing || modal() || e.target.isContentEditable ||
        e.target.closest?.('input,select,textarea,[contenteditable],[role=slider],dialog[open]:not(#tour)')) return;
    const actions={ArrowLeft:()=>show(index-1),ArrowRight:()=>show(index+1),Home:()=>show(1),
      End:()=>show(10),Escape:finish};
    if (Object.hasOwn(actions,e.key)) {
      e.preventDefault();
      if(!e.repeat) actions[e.key]();
    }
  }
  function restart(){
    if(modal()) return;
    ready=false;
    get('focus').textContent='載入本機班表…';
    const url=new URL(location.href);
    url.hash='';
    url.searchParams.set('presentation','1');
    frame.contentWindow.location.replace(url.href);
  }
  frame.onload=()=>{
    if(!dialog.open) return;
    const win=frame.contentWindow, doc=inside();
    if(!win.demoBridge) {get('focus').textContent='展示資料未載入，請結束後檢查檔案。';return;}
    win.addEventListener('keydown',keyboard);
    const lock=()=>{dialog.querySelector('header').inert=!!doc.querySelector('dialog[open]');};
    new MutationObserver(lock).observe(doc.body,{attributes:true,attributeFilter:['open'],subtree:true});
    lock();
    const note=doc.createElement('div');
    note.id='tour-note';
    doc.body.prepend(note);
    ready=true;
    show(1);
    get('next').focus();
  };
  function enter() {
    if(dialog.open) return;
    snapshot={x:scrollX,y:scrollY,focus:document.activeElement};
    dialog.showModal();
    restart();
  }
  function leave() {
    if(!dialog.open) return;
    ready=false;
    dialog.querySelector('header').inert=false;
    frame.contentWindow.location.replace('about:blank');
    dialog.close();
    snapshot.focus?.focus({preventScroll:true});
    scrollTo({left:snapshot.x,top:snapshot.y,behavior:'instant'});
  }
  function finish() {
    if (modal()) return;
    if(history.state?.tour) history.back();
    else {history.replaceState(null,'',location.pathname+location.search);leave();}
  }
  document.querySelectorAll('[data-tour]').forEach(b=>b.onclick=()=>{
    history.pushState({tour:true},'','#demo');
    enter();
  });
  get('prev').onclick=()=>show(index-1);
  get('next').onclick=()=>show(index+1);
  get('jump').onchange=e=>{show(Number(e.target.value));e.target.blur();};
  get('restart').onclick=restart;
  get('exit').onclick=finish;
  get('fold').onclick=e=>{
    const folded=dialog.classList.toggle('folded');
    e.target.textContent=folded?'展開':'收合';
    e.target.setAttribute('aria-expanded',String(!folded));
  };
  dialog.oncancel=e=>e.preventDefault();
  addEventListener('keydown',keyboard);
  addEventListener('hashchange',()=>location.hash==='#demo'?enter():leave());
  if(location.hash==='#demo') enter();
};
