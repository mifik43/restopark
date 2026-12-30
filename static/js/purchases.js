'use strict';
const $=id=>document.getElementById(id);
const manager=['admin','manager'].includes(document.body.dataset.role);
const headers={'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]').content};
const keyName='restopark-purchase-pending-v1-'+document.body.dataset.staffId;
const units={kg:'кг',l:'л',pcs:'шт.',g:'г',ml:'мл'},statuses={draft:'Черновик',approved:'Утверждён',partial:'Частично принят',received:'Получен полностью',closed:'Закрыт с недопоставкой',cancelled:'Отменён'},ops={create:'Создан',edit:'Изменён',approve:'Утверждён',receive:'Принято',close:'Закрыт остаток',cancel:'Отменён'};
let needsWarehouseId=null,needsGeneration=0,needsState='unconfirmed';
let forecastOrigin=null; // Only the unsaved draft created from a verified forecast.
let catalog={products:[],warehouses:[],suppliers:[],today:''},needs=[],selectedNeeds=new Set(),orders=[],cursor=null,chosen=null,detail=null,editing=null,receiving=false,draftLines=[],receiptLines=[],receiptCursor=null,operationCursor=null,busy=false,pending=null,pendingDurable=false;
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=String(text);if(cls)n.className=cls;return n;};
const btn=(text,action,cls)=>{const b=el('button',text,cls);b.type='button';b.onclick=action;return b;};
const link=(text,url)=>{const a=el('a',text,'link');a.href=url;return a;};
const date=t=>t?new Date(t).toLocaleString('ru-RU'):'—';
const money=k=>{if(k==null)return 'Неизвестна';const raw=BigInt(k),n=raw<0n?-raw:raw;return (raw<0n?'−':'')+new Intl.NumberFormat('ru-RU').format(n/100n)+','+(n%100n).toString().padStart(2,'0')+' ₽';};
const asRub=k=>k==null?'':(BigInt(k)/100n).toString()+'.'+(BigInt(k)%100n).toString().padStart(2,'0');
const product=id=>catalog.products.find(x=>x.id===id);
const label=x=>x.sku+' · '+x.name+(x.active?'':' (неактивен)');
function uuid(){const b=crypto.getRandomValues(new Uint8Array(16));b[6]=b[6]&15|64;b[8]=b[8]&63|128;const h=Array.from(b,v=>v.toString(16).padStart(2,'0')).join('');return[h.slice(0,8),h.slice(8,12),h.slice(12,16),h.slice(16,20),h.slice(20)].join('-');}
function numeric(value,places=3,zero=false){const s=String(value??'').trim().replace(',','.');if(!new RegExp('^\\d{1,13}(?:\\.\\d{1,'+places+'})?$').test(s)||(!zero&&Number(s)<=0))throw new Error('Проверьте количество и сумму.');return s;}
function optionalCost(value){return String(value??'').trim()?numeric(value,2,true):null;}
async function api(url,body,key){const opt={cache:'no-store'};if(body!==undefined){opt.method='POST';opt.headers={...headers,'Idempotency-Key':key};opt.body=JSON.stringify(body);}const r=await fetch(url,opt),data=await r.json().catch(()=>({}));if(!r.ok){const e=new Error(typeof data?.error==='string'?data.error:'Ошибка сервера '+r.status);e.status=r.status;e.definitive=typeof data?.error==='string';throw e;}return data;}
try{const p=JSON.parse(sessionStorage.getItem(keyName)||'null');if(p&&/^\/api\/purchases\/orders(?:\/[1-9]\d*\/(edit|approve|receive|close|cancel))?$/.test(p.url)&&/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(p.key)&&p.body&&(manager||p.url.endsWith('/receive'))){pending=p;pendingDurable=true;}}catch(_){}
function persist(){const ok=FinancialPending.persist(()=>window.sessionStorage,keyName,pending);pendingDurable=Boolean(pending&&ok);renderPending();return ok;}
function renderPending(){
 const n=$('pending'),blocked=Boolean(pending)||busy;
 n.hidden=!pending;n.replaceChildren();if(pending){
    const retry=btn('Повторить запрос',()=>run(execute),'primary');retry.disabled=busy;
    n.append(el('strong',pendingDurable?'Результат операции ещё не подтверждён.':'Ключ повтора не сохранён.'),el('p',pendingDurable?'Повторите сохранённый запрос. Новые операции заблокированы до ответа.':'Восстановите хранилище браузера. Текущий запрос не отправлен; предыдущая попытка (если была) могла быть проведена. Не обновляйте страницу до сохранения.'),retry);
 }
 if(manager){$('newOrder').disabled=blocked;$('newFromNeeds').disabled=blocked||!needsContextValid()||!selectedNeeds.size;$('orderForm').querySelector('button[type=submit]').disabled=blocked;}
 $('receiveForm').querySelector('button[type=submit]').disabled=blocked;
 document.querySelectorAll('[data-mutation]').forEach(x=>x.disabled=blocked);
}
async function run(action){if(busy)return;busy=true;$('error').textContent='';const controls=[...document.querySelectorAll('button,input,select,textarea')].filter(n=>!n.disabled);controls.forEach(n=>n.disabled=true);try{await action();}catch(e){$('error').textContent=e instanceof TypeError?'Нет связи. Если это операция, повторите сохранённый запрос.':e.message;}finally{controls.forEach(n=>{if(n.isConnected)n.disabled=false;});busy=false;renderPending();}}
async function execute(){if(!pending)return;const p=pending;
 if(!persist())throw new Error('Запрос не отправлен: не удалось сохранить ключ повтора. Восстановите хранилище браузера и повторите без изменения операции.');
 let r;try{r=await api(p.url,p.body,p.key);if(!FinancialPending.purchaseReceipt(p,r))throw new Error('Ответ операции не подтверждён. Повторите сохранённый запрос без изменений.');}
 catch(e){if(e.definitive&&([404,409,413,422].includes(e.status)||(e.status===400&&!/сессия|csrf/i.test(e.message)))){pending=null;persist();}throw e;}
 pending=null;persist();editing=null;receiving=false;hideForms();$('message').textContent=r.replayed?'Операция уже выполнена; повтор не создал дубль.':'Операция сохранена.';await loadCatalog();await loadOrders(true);await openOrder(r.order_id);if($('needsWarehouse').value)await loadNeeds();}
function submit(url,body){if(pending||busy)return;pending={url,body,key:uuid()};persist();run(execute);}
function options(select,items,first,old=select.value,formatter=x=>x.name){select.replaceChildren(new Option(first,''));for(const x of items)select.append(new Option(formatter(x),x.id));if([...select.options].some(o=>o.value===String(old)))select.value=old;}
function row(values,cls){const tr=el('tr',null,cls);for(const v of values){const td=el('td');if(v instanceof Node)td.append(v);else td.textContent=v??'—';tr.append(td);}return tr;}
function showTab(name){document.querySelectorAll('[data-tab]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.tab===name)));['needs','orders'].forEach(x=>$('tab-'+x).hidden=x!==name);}
function leaveForecast(nextWarehouse){
 if(!forecastOrigin)return;
 forecastOrigin=null;
 // A deliberate switch/cancel/save leaves the forecast link so reload cannot
 // resurrect its old quantities. No server draft is written by this action.
 const url=new URL(location.href);
 for(const name of ['forecast_history','forecast_horizon','forecast_product'])url.searchParams.delete(name);
 if(nextWarehouse!==undefined){if(nextWarehouse)url.searchParams.set('warehouse_id',nextWarehouse);else url.searchParams.delete('warehouse_id');}
 window.history.replaceState(window.history.state,'',url.pathname+url.search+url.hash);
}
function changeForecastWarehouse(){
 const wh=$('draftWarehouse').value,origin=forecastOrigin;
 if(!origin||wh===origin.warehouse)return;
 if(!confirm('Расчёт сделан для склада «'+origin.name+'». При смене склада количества и суммы будут очищены, список товаров сохранится. Продолжить?')){$('draftWarehouse').value=origin.warehouse;return;}
 draftLines=draftLines.map(l=>({...l,quantity:'',cost:''}));
 if($('draftReason').value===origin.reason)$('draftReason').value='';
 leaveForecast(wh);renderDraft();
 $('message').textContent='Склад изменён. Количества и суммы очищены; список товаров сохранён. Укажите количества для нового склада.';
}
function hideForms(){if(manager)$('orderForm').hidden=true;$('receiveForm').hidden=true;leaveForecast();}
async function loadCatalog(){catalog=await api('/api/purchases/catalog');const warehouses=catalog.warehouses.filter(x=>x.active);const old=$('needsWarehouse').value;options($('needsWarehouse'),warehouses,'Выберите склад',old);if(!$('needsWarehouse').value&&warehouses.length)$('needsWarehouse').value=warehouses[0].id;if($('needsWarehouse').value!==old)invalidateNeeds();options($('orderWarehouse'),catalog.warehouses,'Все склады');if(manager){options($('draftWarehouse'),warehouses,'Выберите склад');options($('draftSupplier'),catalog.suppliers.filter(x=>x.active),'Выберите поставщика');$('draftDue').min=catalog.today;}}
function needsContextValid(){
 const wh=$('needsWarehouse').value;
 return Boolean(wh&&needsState==='ready'&&needsWarehouseId===wh);
}
function invalidateNeeds(state='unconfirmed'){
 needsGeneration++;needsWarehouseId=null;needsState=state;needs=[];selectedNeeds.clear();renderNeeds();
}
async function loadNeeds(){
 const wh=$('needsWarehouse').value;
 // Clear old recommendations before starting the asynchronous read, even
 // when the new request fails. Neither old values nor old checkbox handlers
 // may be applied to a different warehouse or calculation.
 invalidateNeeds(wh?'loading':'unconfirmed');
 const generation=needsGeneration;
 if(!wh)return;
 try{
    const d=await api('/api/purchases/needs?warehouse_id='+wh);
    if(generation!==needsGeneration||$('needsWarehouse').value!==wh)return;
    if(String(d.warehouse_id)!==wh||!Array.isArray(d.rows)||d.rows.some(r=>String(r.warehouse_id)!==wh||!Number.isSafeInteger(r.product_id)||r.product_id<=0)||new Set(d.rows.map(r=>r.product_id)).size!==d.rows.length)
        throw new Error('Ответ не соответствует потребности выбранного склада.');
    needs=d.rows;needsWarehouseId=wh;needsState='ready';
 }catch(error){
    if(generation!==needsGeneration||$('needsWarehouse').value!==wh)return;
    needsState='error';renderNeeds();throw error;
 }
 renderNeeds();
}
function renderNeeds(){
 const root=$('needsRows');root.replaceChildren();
 if(!needsContextValid()){
    const message=needsState==='loading'?'Рассчитываем потребность выбранного склада…':needsState==='error'?'Не удалось рассчитать потребность выбранного склада. Нажмите «Рассчитать».':'Рассчитайте потребность выбранного склада.';
    const tr=el('tr'),td=el('td',message,'small');td.colSpan=manager?7:6;td.setAttribute('role','status');tr.append(td);root.append(tr);
    renderPending();return;
 }
 const generation=needsGeneration,shown=needs.filter(x=>!$('onlyNeed').checked||x.suggested_quantity===null||Number(x.deficit_quantity)>0||Number(x.overdue_quantity)>0);
 for(const n of shown){
    const unit=units[n.base_unit],values=[];
    if(manager){
        const checkbox=el('input');checkbox.type='checkbox';checkbox.setAttribute('aria-label','Выбрать '+n.name);checkbox.checked=selectedNeeds.has(n.product_id);checkbox.disabled=!(Number(n.suggested_quantity)>0);
        checkbox.onchange=()=>{
            if(busy||pending||!needsContextValid()||generation!==needsGeneration||!(Number(n.suggested_quantity)>0)){checkbox.checked=false;return;}
            if(checkbox.checked&&selectedNeeds.size>=100){checkbox.checked=false;$('error').textContent='До 100 товаров в одном заказе.';return;}
            checkbox.checked?selectedNeeds.add(n.product_id):selectedNeeds.delete(n.product_id);renderPending();
        };
        values.push(checkbox);
    }
    values.push(n.sku+' · '+n.name,n.quantity+' / '+(n.usable_quantity??'Расхождение')+' '+unit,n.minimum_quantity+' '+unit,n.expected_quantity+' / '+n.overdue_quantity+' '+unit,n.deficit_quantity===null?'Неизвестно':n.deficit_quantity+' '+unit,n.suggested_quantity===null?'Требуется сверка':n.suggested_quantity+' '+unit);
    root.append(row(values,n.suggested_quantity===null?'need-error':Number(n.suggested_quantity)>0||Number(n.overdue_quantity)>0?'need-warning':null));
 }
 if(!shown.length)root.append(row([manager?'—':'Нет рекомендаций','Нет потребности по выбранным условиям',...Array(manager?5:4).fill('—')]));
 renderPending();
}

async function loadOrders(reset=true){const params=new URLSearchParams({status:$('statusFilter').value});if($('orderWarehouse').value)params.set('warehouse_id',$('orderWarehouse').value);if(!reset&&cursor)params.set('before_id',cursor);const d=await api('/api/purchases/orders?'+params);orders=reset?d.orders:[...orders,...d.orders];cursor=d.next_before_id;renderOrders();}
function renderOrders(){const n=$('orderList');n.replaceChildren();for(const o of orders){const b=btn('',()=>run(()=>openOrder(o.id)),'order-card'+(o.overdue?' overdue':''));b.setAttribute('aria-pressed',String(o.id===chosen));b.append(el('strong',o.number+' · '+o.supplier_name),el('span',statuses[o.status]+' · '+o.warehouse_name+' · '+o.due_on+(o.overdue?' · просрочен':''),'small'));n.append(b);}if(!orders.length)n.append(el('p','Нет заказов по выбранным условиям.','small'));$('moreOrders').hidden=!cursor;}
function mutation(text,fn,cls){const b=btn(text,fn,cls);b.dataset.mutation='1';b.disabled=!!pending;return b;}
function transition(kind,question){const o=detail.order;if(pending)return;const reason=prompt('Причина операции:');if(reason&&confirm(question))submit('/api/purchases/orders/'+o.id+'/'+kind,{revision:o.revision,reason});}
async function openOrder(id,more=null){if(!more&&(editing||receiving)&&!confirm('Закрыть несохранённую форму?'))return;showTab('orders');const d=await api('/api/purchases/orders/'+id+(more==='receipts'&&receiptCursor?'?before_receipt_id='+receiptCursor:more==='ops'&&operationCursor?'?before_operation_id='+operationCursor:''));if(more==='receipts'&&detail?.order.id===id){d.receipts=[...detail.receipts,...d.receipts];d.operations=detail.operations;d.next_operation_id=operationCursor;}if(more==='ops'&&detail?.order.id===id){d.operations=[...detail.operations,...d.operations];d.receipts=detail.receipts;d.next_receipt_id=receiptCursor;}detail=d;chosen=id;receiptCursor=d.next_receipt_id;operationCursor=d.next_operation_id;editing=null;receiving=false;hideForms();renderOrders();renderDetail();}
function renderDetail(){const n=$('orderDetail'),o=detail?.order;n.replaceChildren();$('detailTitle').textContent=o?o.number+' · '+statuses[o.status]:'Выберите заказ';if(!o)return;const meta=el('div',null,'detail-meta');meta.append(el('p',o.supplier_name+' → '+o.warehouse_name),el('p','Ожидается: '+o.due_on+(o.overdue?' · Поставка опаздывает':''),o.overdue?'danger-text':''),el('p','Создал: '+o.created_by+' · '+date(o.created_at),'small'),el('p','Причина: '+o.reason));if(o.approved_at)meta.append(el('p','Утвердил: '+o.approved_by+' · '+date(o.approved_at),'small'));if(o.closed_at)meta.append(el('p','Закрыл: '+o.closed_by+' · '+o.closed_reason,'small'));meta.append(el('p','Плановая сумма: '+money(o.planned_cost_kopecks)),el('p','Стоимость фактических приходов: '+(detail.receipt_line_count===0?'Приёмок пока нет':money(detail.actual_cost_kopecks)+(detail.actual_cost_kopecks===null?' (известная часть: '+money(detail.known_actual_cost_kopecks)+')':''))));if(detail.cost_variance_kopecks!==null)meta.append(el('p','Отклонение полной стоимости от плана: '+money(detail.cost_variance_kopecks)));n.append(meta);const scroll=el('div',null,'scroll'),table=el('table');table.append(row(['Товар','Заказано','Получено','Не поставлено','Плановая сумма']));for(const l of o.lines)table.append(row([l.sku+' · '+l.name,l.ordered+' '+units[l.unit],l.received+' '+units[l.unit],l.remaining+' '+units[l.unit],money(l.planned_cost_kopecks)]));scroll.append(table);n.append(scroll);
 const actions=el('div',null,'toolbar');actions.append(link('Скачать заказ CSV','/api/purchases/orders/'+o.id+'/export.csv'));
 if(manager&&o.status==='draft'){actions.append(mutation('Редактировать черновик',()=>startDraft(o)),mutation('Утвердить заказ',()=>transition('approve','Утвердить внутренний заказ? Остатки не изменятся.'),'primary'));}
 if(manager&&['draft','approved'].includes(o.status))actions.append(mutation('Отменить заказ',()=>transition('cancel','Отменить заказ без приёмки?'),'danger'));
 if(['approved','partial'].includes(o.status))actions.append(mutation('Принять поставку',startReceipt,'primary'));
 if(manager&&o.status==='partial')actions.append(mutation('Закрыть недопоставку',()=>transition('close','Закрыть оставшееся количество без прихода? Уже принятые партии сохранятся.'),'danger'));
 n.append(actions,el('h3','Фактические накладные'));for(const r of detail.receipts){const d=r.document;const wrap=el('div',null,'audit');wrap.append(el('strong',d.reference+' · '+d.number),el('p',date(d.posted_at)+' · '+d.posted_by+' · '+money(d.receipt_cost_kopecks),'small'),link('Открыть складской приход →','/stock?document_id='+d.id));for(const l of d.lines)wrap.append(el('p',l.name+' · '+l.quantity+' '+units[l.unit]+(l.batch_code?' · '+l.batch_code:'')+(l.expires_on?' · годен до '+l.expires_on:''),'small'));n.append(wrap);}if(!detail.receipts.length)n.append(el('p','Приёмок пока нет.','small'));if(receiptCursor)n.append(btn('Более ранние накладные',()=>run(()=>openOrder(o.id,'receipts'))));n.append(el('h3','Журнал действий'));for(const log of detail.operations){const item=el('div',null,'audit');item.append(el('strong',ops[log.type]||log.type),el('p',log.actor+' · '+date(log.created_at)+' · '+log.reason,'small'));if(log.type==='edit'&&log.detail.before){const before=log.detail.before;item.append(el('p','До изменения: '+before.supplier_name+' → '+before.warehouse_name+' · '+before.due_on,'small'));for(const l of before.lines)item.append(el('p',l.name+' · '+l.ordered+' '+units[l.unit],'small'));}n.append(item);}if(operationCursor)n.append(btn('Более ранние действия',()=>run(()=>openOrder(o.id,'ops'))));renderPending();}
function startDraft(o=null,fromNeeds=false){if(pending||!manager)return;let suggested=[];
 if(fromNeeds){
    if(!busy&&needsContextValid())suggested=needs.filter(l=>selectedNeeds.has(l.product_id)&&Number(l.suggested_quantity)>0);
    if(!suggested.length||suggested.length!==selectedNeeds.size){
        $('error').textContent='Рассчитайте потребность выбранного склада и заново выберите товары.';renderPending();return;
    }
 }
 if((editing||receiving)&&!confirm('Закрыть несохранённую форму?'))return;showTab('orders');editing={id:o?.id||null,revision:o?.revision??null};receiving=false;hideForms();$('orderForm').hidden=false;$('formTitle').textContent=o?'Редактирование '+o.number:'Новый заказ';$('draftWarehouse').value=o?.warehouse_id||(fromNeeds?needsWarehouseId:'');$('draftSupplier').value=o?.supplier_id||'';$('draftDue').value=o?.due_on||catalog.today;$('draftReason').value=o?.reason||'';draftLines=o?o.lines.map(l=>({product_id:l.product_id,quantity:l.ordered,cost:asRub(l.planned_cost_kopecks)})):fromNeeds?suggested.map(l=>({product_id:l.product_id,quantity:l.suggested_quantity,cost:''})):[{product_id:null,quantity:'',cost:''}];renderDraft();$('orderForm').scrollIntoView({block:'start'});}
function field(text,input){const label=el('label',text);label.append(input);return label;}
function input(text,value,change,type='text'){const n=el('input');n.type=type;if(type==='text')n.maxLength=120;n.value=value||'';n.oninput=()=>change(n.value);return field(text,n);}
function renderDraft(){const root=$('draftLines');root.replaceChildren();draftLines.forEach((v,i)=>{const box=el('div',null,'draft-line'),select=el('select');select.required=true;options(select,catalog.products.filter(x=>x.active||x.id===v.product_id),'Выберите товар',v.product_id,label);select.onchange=()=>{v.product_id=Number(select.value)||null;v.quantity='';v.cost='';renderDraft();};box.append(field('Товар',select),input('Количество, '+(units[product(v.product_id)?.base_unit]||'—'),v.quantity,x=>v.quantity=x),input('Плановая сумма ₽',v.cost,x=>v.cost=x),btn('Удалить',()=>{draftLines.splice(i,1);renderDraft();},'danger'));root.append(box);});}
function blank(){return {product_id:null,unit:'',quantity:'',cost:'',batch:'',made:'',expiry:''};}
function startReceipt(){if(pending)return;if((editing||receiving)&&!confirm('Закрыть несохранённую форму?'))return;editing=null;receiving=true;hideForms();$('receiveForm').hidden=false;$('invoice').value='';$('receiptReason').value='';receiptLines=[blank()];renderReceipt();$('receiveForm').scrollIntoView({block:'start'});}
function renderReceipt(){const root=$('receiptLines'),o=detail.order;root.replaceChildren();receiptLines.forEach((v,i)=>{const box=el('div',null,'receipt-line'),select=el('select');select.required=true;const available=o.lines.filter(l=>Number(l.remaining)>0).map(l=>({...l,id:l.product_id,name:l.sku+' · '+l.name+' · осталось '+l.remaining+' '+units[l.unit]}));options(select,available,'Выберите товар',v.product_id);select.onchange=()=>{const l=o.lines.find(l=>l.product_id===Number(select.value));Object.assign(v,blank(),{product_id:l?.product_id||null,unit:l?.unit||''});renderReceipt();};const p=product(v.product_id);const unit=el('select');unit.required=true;for(const u of p?.units||[])unit.append(new Option(u.label,u.code));unit.value=v.unit;unit.onchange=()=>v.unit=unit.value;const f=field('Товар',select);f.className='wide';const qty=input('Фактическое количество',v.quantity,x=>v.quantity=x),cost=input('Фактическая сумма ₽ (необязательно)',v.cost,x=>v.cost=x);qty.querySelector('input').inputMode='decimal';cost.querySelector('input').inputMode='decimal';const made=input('Произведено',v.made,x=>v.made=x,'date');made.querySelector('input').max=catalog.today;box.append(f,field('Единица',unit),qty,cost,input('Номер партии'+(p?.expiry_required?' *':''),v.batch,x=>v.batch=x),made,input('Годен до'+(p?.expiry_required?' *':''),v.expiry,x=>v.expiry=x,'date'),btn('Удалить строку',()=>{receiptLines.splice(i,1);renderReceipt();},'danger'));root.append(box);});}
$('needsWarehouse').onchange=()=>{invalidateNeeds();run(loadNeeds);};$('refreshNeeds').onclick=()=>run(loadNeeds);$('onlyNeed').onchange=renderNeeds;$('statusFilter').onchange=()=>run(()=>loadOrders(true));$('orderWarehouse').onchange=()=>run(()=>loadOrders(true));$('refreshOrders').onclick=()=>run(()=>loadOrders(true));$('moreOrders').onclick=()=>run(()=>loadOrders(false));
document.querySelectorAll('[data-tab]').forEach(b=>b.onclick=()=>showTab(b.dataset.tab));
if(manager){$('newOrder').onclick=()=>startDraft();$('newFromNeeds').onclick=()=>startDraft(null,true);$('cancelDraft').onclick=()=>{editing=null;$('orderForm').hidden=true;leaveForecast();};$('draftWarehouse').onchange=changeForecastWarehouse;$('addDraftLine').onclick=()=>{if(draftLines.length<100){draftLines.push({product_id:null,quantity:'',cost:''});renderDraft();}};$('orderForm').onsubmit=e=>{e.preventDefault();try{if(!editing)return;if(forecastOrigin&&$('draftWarehouse').value!==forecastOrigin.warehouse)throw new Error('Склад черновика не соответствует прогнозу. Выберите склад заново.');const data={warehouse_id:Number($('draftWarehouse').value),supplier_id:Number($('draftSupplier').value),due_on:$('draftDue').value,reason:$('draftReason').value,lines:draftLines.map(l=>({product_id:l.product_id,quantity:numeric(l.quantity),planned_cost:optionalCost(l.cost)}))};if(editing.id)data.revision=editing.revision;submit('/api/purchases/orders'+(editing.id?'/'+editing.id+'/edit':''),data);}catch(e){$('error').textContent=e.message;}};}
$('cancelReceive').onclick=()=>{receiving=false;$('receiveForm').hidden=true;};$('addReceiptLine').onclick=()=>{if(receiptLines.length<100){receiptLines.push(blank());renderReceipt();}};$('fillRemaining').onclick=()=>{if(receiptLines.some(x=>x.product_id||x.quantity)&&!confirm('Заменить введённые строки остатками заказа?'))return;receiptLines=detail.order.lines.filter(l=>Number(l.remaining)>0).map(l=>({...blank(),product_id:l.product_id,unit:l.unit,quantity:l.remaining}));renderReceipt();};
$('receiveForm').onsubmit=e=>{e.preventDefault();try{if(!receiving)return;const o=detail.order,data={revision:o.revision,reference:$('invoice').value,reason:$('receiptReason').value,lines:receiptLines.map(l=>({product_id:l.product_id,unit:l.unit,quantity:numeric(l.quantity),receipt_cost:optionalCost(l.cost),batch_code:l.batch,manufactured_on:l.made,expires_on:l.expiry}))};if(confirm('Провести фактическую поставку? Остатки увеличатся, документ станет неизменяемым.'))submit('/api/purchases/orders/'+o.id+'/receive',data);}catch(e){$('error').textContent=e.message;}};
// Forecast handoff only fills an unsaved draft. Quantities are recalculated
// server-side from current data; the GET URL contains identifiers, not prices
// or quantities. The regular draft endpoint still validates every line.
async function draftFromForecast(params){
 const wh=params.get('warehouse_id'),history=params.get('forecast_history'),horizon=params.get('forecast_horizon'),raw=params.getAll('forecast_product');
 const hasForecast=params.has('forecast_history')||params.has('forecast_horizon')||params.has('forecast_product');
 if(!manager||pending||!hasForecast)return;
 const warehouse=catalog.warehouses.find(w=>w.active&&String(w.id)===wh);
 if(!warehouse||!raw.length||raw.length>100||new Set(raw).size!==raw.length||raw.some(id=>!(/^[1-9]\d{0,9}$/.test(id))))throw new Error('Выберите от 1 до 100 товаров в актуальном прогнозе.');
 if(!/^[1-9]\d?$/.test(history||'')||Number(history)<7||Number(history)>90||!/^([1-9]|[12]\d|30)$/.test(horizon||''))throw new Error('Некорректный диапазон прогноза. Вернитесь к планированию.');
 const d=await api('/api/planning/forecast?'+new URLSearchParams({warehouse_id:wh,history,horizon}));
 // The response must acknowledge this warehouse and scenario; another
 // syntactically valid calculation may carry different quantities of the same products.
 if(!d||d.warehouse_id!==warehouse.id||d.history_days!==Number(history)||d.horizon!==Number(horizon)||!Array.isArray(d.rows)||!Array.isArray(d.exclusions)||!Array.isArray(d.unseen)||
    ![d.start,d.history_end,d.horizon_start,d.horizon_end].every(day=>typeof day==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(day))||
    d.rows.some(r=>!r||!Number.isSafeInteger(r.product_id)||r.product_id<=0)||new Set(d.rows.map(r=>r.product_id)).size!==d.rows.length)
     throw new Error('Ответ не соответствует выбранному прогнозу. Обновите страницу для повторного расчёта.');
 const selected=d.rows.filter(r=>raw.includes(String(r.product_id)));
 if(selected.length!==raw.length||selected.some(r=>{
     const p=product(r.product_id);
     return r.draftable!==true||!p?.active||r.unit!==p.base_unit||typeof r.suggestion!=='string'||!(r.unit==='pcs'?/^\d{1,13}$/:/^\d{1,13}(?:\.\d{1,3})?$/).test(r.suggestion)||Number(r.suggestion)<=0||Number(r.suggestion)>(r.unit==='pcs'?1e12:1e9);
 }))throw new Error('Потребность изменилась. Вернитесь к прогнозу и заново выберите товары.');
 startDraft();$('draftWarehouse').value=wh;
 const reason='Прогноз по выдачам '+d.start+' – '+d.history_end+'; горизонт до '+d.horizon_end;
 $('draftReason').value=reason;forecastOrigin={warehouse:wh,name:warehouse.name,reason};
 draftLines=selected.map(r=>({product_id:r.product_id,quantity:r.suggestion,cost:''}));renderDraft();
 $('message').textContent='Прогноз пересчитан для склада «'+warehouse.name+'». Черновик не сохранён. Проверьте количества, поставщика и сроки.'+(d.exclusions.length||d.unseen.length?' Покрытие истории неполное: проверьте исключения в прогнозе.':'');
 $('orderForm').scrollIntoView({block:'start'});
}
renderPending();run(async()=>{
 await loadCatalog();
 const params=new URLSearchParams(location.search),wh=params.get('warehouse_id');if(catalog.warehouses.some(w=>w.active&&String(w.id)===wh))$('needsWarehouse').value=wh;
 // The calculation/explicit order is the requested destination; unrelated
 // ordinary needs and list reads must not stop that handoff. Preserve
 // their own errors and leave the independently verified draft available.
 const errors=[];
 async function read(label,action,hint=''){try{await action();}catch(e){const retryable=e instanceof TypeError||e.status>=500||e.status===429;errors.push(label+': '+(e instanceof TypeError?'Нет связи.':e.message)+(hint&&retryable?' '+hint:''));}}
 const id=params.get('order_id');
 if(id&&/^[1-9]\d{0,9}$/.test(id))await read('Заказ',()=>openOrder(Number(id)));
 else if(!pending)await read('Прогноз',()=>draftFromForecast(params),'Для повторного расчёта обновите страницу.');
 if(pending)showTab('orders');
 await read('Обычная потребность',loadNeeds);await read('Список заказов',()=>loadOrders(true));
 if(errors.length)$('error').textContent=errors.join(' · ');
});
