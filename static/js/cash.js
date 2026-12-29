'use strict';
const $=id=>document.getElementById(id);
const role=document.body.dataset.role,manager=['admin','manager'].includes(role);
const csrf=document.querySelector('meta[name="csrf-token"]').content;
const storageKey='restopark-cash-pending-v1-'+document.body.dataset.staffId;
let registers=[],history=[],cursor=null,selectedRegister=null,selectedShift=null,detail=null,pending=null,pendingDurable=false,busy=false,polling=false,stateEpoch=0;
const fmt=n=>n==null?'—':new Intl.NumberFormat('ru-RU',{style:'currency',currency:'RUB'}).format(Number(n));
const date=s=>s?new Date(s).toLocaleString('ru-RU'):'—';
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=String(text);if(cls)n.className=cls;return n;};
const button=(text,action,cls)=>{const b=el('button',text,cls);b.type='button';b.onclick=action;return b;};
function uuid(){const b=crypto.getRandomValues(new Uint8Array(16));b[6]=b[6]&15|64;b[8]=b[8]&63|128;const h=Array.from(b,v=>v.toString(16).padStart(2,'0')).join('');return [h.slice(0,8),h.slice(8,12),h.slice(12,16),h.slice(16,20),h.slice(20)].join('-');}
async function api(url,body,key){const options={cache:'no-store'};if(body!==undefined){options.method='POST';options.headers={'Content-Type':'application/json','X-CSRFToken':csrf};if(key)options.headers['Idempotency-Key']=key;options.body=JSON.stringify(body);}const res=await fetch(url,options),data=await res.json().catch(()=>({}));if(!res.ok){const e=new Error(data?.error||'Ошибка сервера '+res.status);e.status=res.status;e.definitive=typeof data?.error==='string';throw e;}return data;}
try{const p=JSON.parse(sessionStorage.getItem(storageKey)||'null');if(p&&/^\/api\/cash\/(registers\/\d+\/open|shifts\/\d+\/(movement|close))$/.test(p.url)&&/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(p.key)&&p.body&&typeof p.body.reason==='string'){pending=p;pendingDurable=true;}}catch(_){}
function persist(){const ok=FinancialPending.persist(()=>window.sessionStorage,storageKey,pending);pendingDurable=Boolean(pending&&ok);renderPending();return ok;}
function renderPending(){const n=$('pending');n.replaceChildren();n.hidden=!pending;if(pending)n.append(el('strong',pendingDurable?'Операция не подтверждена':'Ключ повтора не сохранён'),el('p',pendingDurable?'Повторите сохранённый запрос без изменений. Другие операции заблокированы до подтверждения.':'Восстановите хранилище браузера. Текущий запрос не отправлен; предыдущая попытка (если была) могла быть учтена. Не перемещайте наличные повторно.','small'),button('Повторить операцию',()=>run(execute),'primary'));}
async function run(action){if(busy)return;stateEpoch++;busy=true;$('error').textContent='';$('message').textContent='';const controls=[...document.querySelectorAll('button,input,select')].filter(n=>!n.disabled);controls.forEach(n=>n.disabled=true);try{await action();}catch(e){if(e.status===409){try{await refresh();}catch(_){}}$('error').textContent=e instanceof TypeError?'Нет связи. Проверьте подключение и повторите.':e.message;}finally{controls.forEach(n=>n.disabled=false);busy=false;stateEpoch++;renderRegisters();renderHistory();renderDetail();renderPending();}}
async function loadRegisters(){registers=(await api('/api/cash/registers')).registers;}
async function loadHistory(reset=true){const d=await api('/api/cash/shifts'+(!reset&&cursor?'?before_id='+cursor:''));history=reset?d.shifts:[...history,...d.shifts.filter(s=>!history.some(h=>h.id===s.id))];cursor=d.next_before_id;}
async function refresh(){await loadRegisters();await loadHistory();if(selectedShift){detail=await api('/api/cash/shifts/'+selectedShift);}else if(selectedRegister){const r=registers.find(x=>x.id===selectedRegister);if(r?.shift){selectedShift=r.shift.id;detail=await api('/api/cash/shifts/'+selectedShift);}}}
function chooseRegister(r){run(async()=>{selectedRegister=r.id;selectedShift=r.shift?.id||null;detail=selectedShift?await api('/api/cash/shifts/'+selectedShift):null;});}
function chooseShift(s){run(async()=>{selectedRegister=s.register_id;selectedShift=s.id;detail=await api('/api/cash/shifts/'+s.id);});}
function renderRegisters(){const n=$('registers');n.replaceChildren();if(!registers.length)n.append(el('p','Кассы не настроены.','small'));
 for(const r of registers){const b=button(r.name,()=>chooseRegister(r),'register'+(r.shift?' open':''));b.setAttribute('aria-pressed',String(r.id===selectedRegister));b.append(el('div',r.shift?'Открыта смена №'+r.shift.id:r.active?'Нет открытой смены':'Неактивна','small'));if(r.shift)b.append(el('strong',fmt(r.shift.expected_cash)));n.append(b);}
 if(manager){const select=$('registerSelect'),old=select.value;select.replaceChildren(new Option('Новая касса',''));registers.forEach(r=>select.append(new Option(r.name,r.id)));if([...select.options].some(o=>o.value===old))select.value=old;$('registerActive').disabled=!select.value;}
}
function renderHistory(){const n=$('history');n.replaceChildren();if(!history.length)n.append(el('p','Смен пока нет.','small'));for(const s of history){const b=button('',()=>chooseShift(s),'history-button');b.append(el('strong',s.register_name+' · №'+s.id),el('span',date(s.opened_at)+' · '+(s.status==='open'?'Открыта':'Закрыта'),'small'));n.append(b);}$('more').hidden=!cursor;}
function metric(label,value,focus=false){const n=el('div',label,'metric'+(focus?' focus':''));n.append(el('strong',fmt(value)));return n;}
const kindNames={deposit:'Внесение',withdrawal:'Выемка',sale:'Наличная продажа',refund:'Возврат наличными',opening:'Открытие',open:'Открытие',close:'Закрытие',movement:'Движение наличных'};
function renderDetail(){const n=$('detail');n.replaceChildren();const r=registers.find(x=>x.id===selectedRegister),s=detail?.shift;
 $('shiftTitle').textContent=s?s.register_name+' · Смена №'+s.id:r?r.name:'Выберите кассу';
 if(!s){n.append(el('p',r?r.active?'Нет открытой смены.':'Касса неактивна.':'Выберите кассу слева.','small'));if(r?.active&&!r.shift){const b=button('Открыть смену',()=>openDialog('open',r),'primary');b.disabled=!!pending;n.append(b);}return;}
 n.append(el('p',(s.status==='open'?'Открыта':'Закрыта')+' · '+date(s.opened_at)+' · '+s.opened_by,'small'));
 if(s.opening_reason)n.append(el('p','Причина открытия: '+s.opening_reason,'small'));if(s.ledger_consistent===false)n.append(el('p','Внимание: итог журнала не совпадает с остатком закрытия. Требуется сверка.','error'));if(s.closed_at)n.append(el('p','Закрыл: '+s.closed_by+' · '+date(s.closed_at)+(s.close_reason?' · '+s.close_reason:''),'small'));
 const metrics=el('div',null,'metrics');metrics.append(metric('Начальный остаток',s.opening_cash),metric('Наличные продажи ('+s.sales_count+')',s.sales_total),metric('Внесено',s.deposit_total),metric('Выдано',s.withdrawal_total),metric('Возвраты наличными',s.cash_refunds_total),metric('Получено картой (вне наличных)',s.card_sales_total),metric('Возвраты на карту',s.card_refunds_total),metric('Ожидаемый остаток',s.expected_cash,true));
 if(s.status==='closed')metrics.append(metric('Пересчитано',s.counted_cash),metric('Расхождение',s.difference));n.append(metrics);
 const controls=el('div',null,'stack');
 if(s.status==='open'){if(manager)controls.append(button('Внести наличные',()=>openDialog('deposit',s)),button('Выдать наличные',()=>openDialog('withdrawal',s)));controls.append(button('Закрыть смену',()=>openDialog('close',s),'danger'));if(pending)controls.querySelectorAll('button').forEach(b=>b.disabled=true);}
 const csv=el('a','Скачать CSV');csv.href='/api/cash/shifts/'+s.id+'/export.csv';controls.append(csv);n.append(controls);
 if(s.status==='closed'&&r?.active&&!r.shift){const b=button('Открыть новую смену',()=>openDialog('open',r),'primary');b.disabled=!!pending;n.append(b);}
 n.append(el('h3','Движения наличных'));if(!detail.movements?.length)n.append(el('p','Движений пока нет.','small'));
 for(const m of detail.movements||[]){const row=el('div',null,'line'),left=el('div');left.append(el('strong',kindNames[m.kind]||m.kind),el('p',date(m.created_at)+' · '+m.actor+(m.order_number?' · Заказ №'+m.order_number:''),'small'));if(m.reason)left.append(el('p',m.reason));row.append(left,el('strong',(['withdrawal','refund'].includes(m.kind)?'−':'+')+fmt(m.amount)));n.append(row);}
 n.append(el('h3','Операции по карте (не входят в наличные)'));for(const p of detail.card_movements||[]){const row=el('div',null,'line'),left=el('div');left.append(el('strong',p.kind==='sale'?'Получено картой':'Возврат на карту'),el('p',date(p.created_at)+' · '+p.actor+' · Заказ №'+p.order_number,'small'),el('p','Документ: '+p.card_reference,'small'));row.append(left,el('strong',(p.kind==='refund'?'−':'+')+fmt(p.card_amount)));n.append(row);}
 n.append(el('h3','Журнал действий'));for(const op of detail.operations||[]){const row=el('div',null,'line');const left=el('div');left.append(el('strong',kindNames[op.type]||op.type),el('p',date(op.created_at)+' · '+op.actor,'small'),el('p',op.reason));row.append(left);n.append(row);}
}
async function execute(){
 const p=pending;if(!p)return;
 if(!persist())throw new Error('Запрос не отправлен: не удалось сохранить ключ повтора. Восстановите хранилище браузера и повторите запрос, не совершая движение денег заново.');
 let result;try{
    result=await api(p.url,p.body,p.key);
    if(!FinancialPending.cashReceipt(p,result))throw new Error('Ответ операции не подтверждён. Повторите сохранённый запрос без изменения суммы.');
 }catch(e){
    if(e.definitive&&([409,422].includes(e.status)||(e.status===400&&!/сессия|csrf/i.test(e.message))||(e.status===403&&p.url.endsWith('/close')&&e.message.includes('расхождении')))){
        pending=null;persist();await refresh();throw new Error(e.message+(e.status===409?' Данные обновлены. Проверьте остаток и повторите.':''));
    }throw e;
 }
 pending=null;const cleared=persist();selectedRegister=p.registerId||selectedRegister;selectedShift=result.shift_id||p.shiftId;await refresh();
 $('message').textContent=(result.replayed?'Операция уже была сохранена. Дубль не создан.':'Операция сохранена.')+(cleared?'':' Не удалось удалить локальный ключ; повтор старого запроса не создаст дубль.');
}

function openDialog(kind,target){if(busy||pending)return;const d=el('dialog',null,'cash-dialog'),title=el('h2',{open:'Открыть смену',deposit:'Внести наличные',withdrawal:'Выдать наличные',close:'Закрыть смену'}[kind]);title.id='cashDialogTitle';d.setAttribute('aria-labelledby',title.id);d.append(title);const f=el('form'),amount=el('input');amount.type='number';amount.min=kind==='deposit'||kind==='withdrawal'?'1':'0';amount.step='1';amount.required=true;amount.max='2147483647';if(kind==='withdrawal')amount.max=String(target.expected_cash);amount.value='';const a=el('label',kind==='open'?'Начальный остаток, ₽':kind==='close'?'Фактически пересчитано, ₽':'Сумма, ₽');a.append(amount);f.append(a);
 if(kind==='open'||kind==='close')f.append(el('p','Пересчитайте наличные физически и введите фактическую сумму, даже если она равна нулю.','small'));else f.append(el('p','Отмечайте только фактически совершённое движение. Повтор запроса не означает повторную выдачу или внесение наличных.','small'));
 const reason=el('textarea');reason.required=true;reason.maxLength=200;reason.rows=3;const l=el('label','Причина');l.append(reason);
 const comparison=el('p',null,'variance');if(kind==='close'){f.append(comparison);const update=()=>{const diff=Number(amount.value)-target.expected_cash;comparison.textContent='Ожидается '+fmt(target.expected_cash)+(amount.value===''?' · Укажите фактический остаток':' · Расхождение '+fmt(diff)+(diff&&!manager?' · Закрытие с расхождением доступно руководителю.':''));};amount.oninput=update;update();}
 const error=el('p',null,'error');error.setAttribute('role','alert');const controls=el('div',null,'stack'),submit=el('button','Подтвердить','primary');submit.type='submit';controls.append(submit,button('Назад',()=>d.close()));f.append(l,error,controls);d.append(f);d.addEventListener('close',()=>d.remove(),{once:true});
 f.onsubmit=e=>{e.preventDefault();const count=Number(amount.value),text=reason.value.trim();if(!text||/[\x00-\x1f\x7f]/.test(text)){error.textContent='Введите причину одной строкой (1–200 символов).';return;}if(!Number.isSafeInteger(count)||count<0||(kind==='deposit'||kind==='withdrawal')&&count===0){error.textContent='Введите допустимую целую сумму.';return;}let url,body,registerId,shiftId;if(kind==='open'){registerId=target.id;url='/api/cash/registers/'+target.id+'/open';body={opening_cash:count,reason:text};}else{registerId=target.register_id;shiftId=target.id;url='/api/cash/shifts/'+target.id+'/'+(kind==='close'?'close':'movement');body=kind==='close'?{counted_cash:count,expected_cash:target.expected_cash,revision:target.revision,reason:text}:{kind,amount:count,revision:target.revision,reason:text};}
 pending={url,body,registerId,shiftId,key:uuid()};persist();d.close();run(execute);};document.body.append(d);d.showModal();}
$('refresh').onclick=()=>run(refresh);$('more').onclick=()=>run(()=>loadHistory(false));
if(manager){$('registerSelect').onchange=()=>{const r=registers.find(x=>String(x.id)===$('registerSelect').value);$('registerName').value=r?.name||'';$('registerActive').checked=r?.active??true;$('registerActive').disabled=!r;};$('registerForm').onsubmit=e=>{e.preventDefault();run(async()=>{if(pending)throw new Error('Сначала подтвердите ожидающую операцию.');const r=registers.find(x=>String(x.id)===$('registerSelect').value),name=$('registerName').value.trim();await api('/api/cash/registers'+(r?'/'+r.id:''),r?{name,active:$('registerActive').checked,revision:r.revision}:{name});await refresh();$('registerSelect').value='';$('registerName').value='';$('registerActive').checked=true;$('message').textContent='Касса сохранена.';});};}
renderPending();run(async()=>{await refresh();if(pending){selectedRegister=pending.registerId;selectedShift=pending.shiftId||null;await refresh();}});

// Keep open shift totals current without replacing a dialog or editing a form.
async function poll(){
 if(busy||polling||pending||document.hidden||document.querySelector('dialog[open]')||document.activeElement?.closest('input,select,textarea'))return;
 polling=true;const epoch=stateEpoch,reg=selectedRegister,sid=selectedShift;
 try{const data=await api('/api/cash/registers');const nextId=sid||(data.registers.find(r=>r.id===reg)?.shift?.id??null);
     const nextDetail=nextId?await api('/api/cash/shifts/'+nextId):null;
     if(busy||pending||epoch!==stateEpoch||selectedRegister!==reg||selectedShift!==sid||document.querySelector('dialog[open]'))return;
     registers=data.registers;selectedShift=nextId;detail=nextDetail;
     if(nextDetail){const index=history.findIndex(s=>s.id===nextId);if(index>=0)history[index]=nextDetail.shift;}
     renderRegisters();renderHistory();renderDetail();
 }catch(_){/* Explicit refresh can report the error; don't erase a valid display. */}
 finally{polling=false;}
}
setInterval(poll,5000);
