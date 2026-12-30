'use strict';
const $=id=>document.getElementById(id);
const role=document.body.dataset.role, canConfigure=['admin','manager'].includes(role), canPay=['admin','cashier'].includes(role);
let cashShifts=[],chosenCashShift=null;
async function refreshCashShifts(){if(!canPay)return;try{const data=await api('/api/cash/registers');cashShifts=data.registers.map(r=>r.shift).filter(Boolean);if(!cashShifts.some(s=>s.id===chosenCashShift))chosenCashShift=null;}catch(e){cashShifts=[];chosenCashShift=null;}}
const csrf=document.querySelector('meta[name="csrf-token"]').content;
let rooms=[], selected=null, visit=null, detailReady=false, orders=[], operations=[], helpRequests=[], catalog=[], cart=new Map(), key=null, busy=false, polling=false, qrExpiry=null, stateEpoch=0;
// An explicit booking/waiter link is a visit identity, not a table or draft preference.
let requestedVisit=new URLSearchParams(location.search).get('visit_id'),restorePreferred=true;
let browserDraftStorage;try{browserDraftStorage=window.sessionStorage;}catch(_){browserDraftStorage={getItem(){throw new Error('Storage unavailable');},setItem(){throw new Error('Storage unavailable');},removeItem(){throw new Error('Storage unavailable');}};}
const draftStore=POSDrafts.create(browserDraftStorage,document.body.dataset.staffId);
function storeDraft(){if(!visit||visit.closed_at)return true;if(cart.size)return draftStore.save({tableId:visit.table_id||selected,visitId:visit.id,items:[...cart.values()].map(({id,name,price,quantity,modifier_ids,modifier_names,course_number})=>({id:Number(id),name,price,quantity,modifier_ids,modifier_names,course_number:course_number||1})),key});return draftStore.remove(visit.id);}
function persistDraft(){const ok=storeDraft();renderDraftIndicators(ok);return ok;}
function restoreDraft(data){cart.clear();key=null;if(!data||data.closed_at)return;const d=draftStore.get(data.id);if(d){cart=new Map(d.items.map(i=>[courseVariantKey(i.id,i.modifier_ids,i.course_number),{...i}]));key=d.key;}draftStore.select(data.id);}
function renderDraftIndicators(ok=true){
 const rows=draftStore.list(),active=new Set(tables().filter(t=>t.visit).map(t=>t.visit.id));
 const message=(!ok||draftStore.failed?'Не удалось сохранить черновик в браузере. Не обновляйте страницу до сохранения. ':'')+(rows.length?'Черновики счетов: '+rows.length+' / '+draftStore.limit+'. При смене стола позиции и ключи повтора сохраняются в этой вкладке.':'Черновики заказов сохраняются отдельно для каждого счёта в этой вкладке.');if($('draftNotice').textContent!==message)$('draftNotice').textContent=message;
 for(const b of document.querySelectorAll('.table[data-visit-id]')){const d=draftStore.get(Number(b.dataset.visitId));let flag=b.querySelector('.draft-indicator');if(!flag){flag=node('span',null,'draft-indicator small');b.append(flag);}flag.hidden=!d;flag.textContent=d?(d.key?'Отправка не подтверждена · ':'Черновик · ')+d.items.reduce((n,i)=>n+i.quantity,0)+' порций':'';}
 const closed=$('closedDrafts');closed.replaceChildren();if(!rooms.length)return;
 for(const d of rows.filter(x=>!active.has(x.visitId))){const row=node('div',null,'stack');row.append(node('span','Счёт №'+d.visitId+' закрыт или недоступен. '+(d.key?'Отправка не подтверждена. Проверьте прежний счёт; черновик не переносится.':'Черновик не переносится на новый счёт.')),button('Убрать черновик счёта №'+d.visitId,()=>{if(busy)return;if(!confirm(d.key?'Убедитесь, что исходная отправка проверена в истории счёта. Убрать только локальный черновик?':'Удалить локальный черновик закрытого счёта?'))return;renderDraftIndicators(draftStore.remove(d.visitId));}));closed.append(row);}
}
const courseVariantKey=(id,mods,course=1)=>variantKey(id,mods)+(course===1?'':':course'+course);
function clearQr(){qrExpiry=null;$('qr').replaceChildren();}
function abandonChangedVisit(){if(visit&&cart.size){storeDraft();$('detailError').textContent=key?'Счёт изменился после неподтверждённой отправки. Черновик сохранён отдельно; проверьте прежний счёт.':'Счёт закрыт или заменён. Черновик сохранён отдельно и не переносится.';}cart.clear();key=null;clearQr();}

function mayEditPending(){return !key||confirm('Ответ на предыдущую отправку не подтверждён. Проверьте счёт перед изменением заказа, чтобы не создать дубль. Изменить корзину?');}

const fmt=n=>new Intl.NumberFormat('ru-RU',{style:'currency',currency:'RUB'}).format(Number(n)||0);
const names={confirmed:'Принят',cooking:'Готовится',ready:'Готов',completed:'Выдан',paid:'Принят',cancelled:'Отменён'};
const node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=String(text);if(cls)n.className=cls;return n;};
const button=(text,action,cls)=>{const b=node('button',text,cls);b.type='button';b.addEventListener('click',action);return b;};
function uuid(){const b=crypto.getRandomValues(new Uint8Array(16));b[6]=b[6]&15|64;b[8]=b[8]&63|128;const h=Array.from(b,v=>v.toString(16).padStart(2,'0')).join('');return [h.slice(0,8),h.slice(8,12),h.slice(12,16),h.slice(16,20),h.slice(20)].join('-');}
async function api(url,body,keyValue){const options={cache:'no-store'};if(body!==undefined){options.method='POST';options.headers={'Content-Type':'application/json','X-CSRFToken':csrf};if(keyValue)options.headers['Idempotency-Key']=keyValue;options.body=JSON.stringify(body);}const res=await fetch(url,options);const data=await res.json().catch(()=>({}));if(!res.ok){const e=new Error(typeof data?.error==='string'?data.error:'Ошибка сервера ('+res.status+')');e.status=res.status;e.definitive=typeof data?.error==='string';throw e;}return data;}
function lock(value){busy=value;document.querySelectorAll('button,input,select').forEach(n=>{if(value){n.dataset.wasDisabled=n.disabled?'1':'0';n.disabled=true;}else if('wasDisabled' in n.dataset){n.disabled=n.dataset.wasDisabled==='1';delete n.dataset.wasDisabled;}});}
async function run(action,errorId='detailError'){if(busy)return;stateEpoch++;$(errorId).textContent='';if(errorId==='hallError')delete $('hallError').dataset.billReadError;lock(true);try{await action();}catch(e){$(errorId).textContent=e instanceof TypeError?'Нет связи. Проверьте подключение и повторите.':e.message;}finally{stateEpoch++;lock(false);renderBasket();}}
const tables=()=>rooms.flatMap(r=>r.tables.map(t=>({...t,room_id:r.id,room_name:r.name})));
function options(select,values,first){const previous=select.value;select.replaceChildren();if(first)select.append(new Option(first,''));values.forEach(([id,label])=>select.append(new Option(label,id)));if(Array.from(select.options).some(o=>o.value===previous))select.value=previous;}
function renderHall(){
 const hall=$('hall');hall.replaceChildren();
 if(!rooms.length)hall.append(node('p','Залы пока не настроены.'));
 rooms.forEach(room=>{const box=node('section');box.append(node('h3',room.name));const grid=node('div',null,'room-grid');
 const visible=room.tables.filter(t=>t.active||canConfigure);const cols=Math.max(1,...visible.map(t=>t.x));grid.style.gridTemplateColumns='repeat('+cols+', minmax(100px, 1fr))';
 const sorted=[...visible].sort((a,b)=>a.y-b.y||a.x-b.x||a.id-b.id);
 sorted.forEach(t=>{if(!t.active&&!canConfigure)return;const b=button(t.label,()=>choose(t.id),'table '+(!t.active?'inactive':t.visit?'occupied':t.reservation?'reserved':''));if(busy){b.disabled=true;b.dataset.wasDisabled='0';}
 b.style.gridColumn=String(t.x);b.style.gridRow=String(t.y);b.setAttribute('aria-pressed',String(selected===t.id));b.append(node('span',t.active?(t.visit?'Открытый счёт':t.reservation?'Забронирован':'Свободен'):'Неактивен','small'),node('span',t.seats+' мест','small'));
 if(t.reservation)b.append(node('span','Бронь · '+t.reservation.party_size+' гостей','reservation-flag'));
 if(t.visit){b.dataset.visitId=String(t.visit.id);b.append(node('strong',t.visit.reconciliation_count?'Нужна сверка':fmt(t.visit.balance)+' остаток'));if(t.visit.help_count)b.append(node('span','🔔 Вызов официанта','help-flag'));}
 grid.append(b);});box.append(grid);hall.append(box);});
 renderDraftIndicators();
 if(canConfigure){options($('roomSelect'),rooms.map(r=>[r.id,r.name]),'Новый зал');options($('tableRoom'),rooms.map(r=>[r.id,r.name]));options($('tableSelect'),tables().map(t=>[t.id,t.room_name+' / '+t.label]),'Новый стол');}
}
// The selected table is not an authoritative bill until its exact open visit
// is read. Keep any local draft bound to its old visit while hiding actions.
function markDetailUnavailable(){detailReady=false;renderDetail();}
function validHall(data){
 const tableIds=new Set(),visitIds=new Set(),positive=id=>Number.isSafeInteger(id)&&id>0;
 return Array.isArray(data?.rooms)&&data.rooms.every(r=>positive(r?.id)&&Array.isArray(r.tables)&&r.tables.every(t=>{
  if(!positive(t?.id)||t.room_id!==r.id||tableIds.has(t.id))return false;tableIds.add(t.id);
  if(t.visit===null)return true;
  if(!positive(t.visit?.id)||t.visit.table_id!==t.id||t.visit.closed_at!==null||visitIds.has(t.visit.id))return false;
  visitIds.add(t.visit.id);return true;
 }));
}
function matchingDetail(t,data){
 const id=t?.visit?.id;
 return Number.isSafeInteger(id)&&id>0&&data?.visit?.id===id&&data.visit.table_id===t.id&&data.visit.closed_at===null&&
  Array.isArray(data.orders)&&data.orders.every(o=>o?.visit_id===id&&Array.isArray(o.items))&&
  Array.isArray(data.operations)&&data.operations.every(o=>o?.visit_id===id)&&Array.isArray(data.help_requests);
}
async function readDetail(t){const data=await api('/api/pos/visits/'+t.visit.id);if(!matchingDetail(t,data))throw new Error('Ответ не соответствует выбранному счёту. Обновите зал.');return data;}
async function getHall(){try{const data=await api('/api/pos/hall');if(!validHall(data))throw new Error('Некорректный план залов. Обновите зал.');rooms=data.rooms;renderHall();const t=tables().find(t=>t.id===selected);if(detailReady&&selected&&(!t||(t.visit?.id??null)!==(visit?.id??null)))markDetailUnavailable();}catch(e){markDetailUnavailable();throw e;}}
function applyDetail(data){detailReady=true;const changed=visit?.id!==data?.visit?.id||Boolean(data?.visit?.closed_at);if(visit&&changed)abandonChangedVisit();if(data){if(qrExpiry&&qrExpiry!==data.visit.qr_expires_at){clearQr();$('detailError').textContent='QR этого счёта заменён.';}visit=data.visit;orders=data.orders;operations=data.operations||[];helpRequests=data.help_requests||[];if(changed)restoreDraft(visit);}else{visit=null;orders=[];operations=[];helpRequests=[];cart.clear();key=null;draftStore.select(null);clearQr();}renderDetail();}

function clearLinkedSelection(){
 // The unresolved visit link must neither display an unrelated bill nor
 // remove the previously selected draft from this tab's storage.
 if(visit&&cart.size)abandonChangedVisit();
 selected=null;visit=null;detailReady=false;orders=[];operations=[];helpRequests=[];cart.clear();key=null;clearQr();
 renderHall();renderDetail();$('detail').append(node('p','Счёт по ссылке пока не открыт. Нажмите «Обновить» или выберите другой стол вручную.','small'));
}
async function refreshLinkedVisit(){
 const requested=requestedVisit;
 clearLinkedSelection();$('detailError').textContent='';
 const target=/^[1-9]\d*$/.test(requested)?tables().find(t=>t.visit&&String(t.visit.id)===requested):null;
 if(!target){$('hallError').textContent='Счёт по ссылке уже закрыт или не найден. Обновите зал или выберите стол вручную.';return;}
 try{
   const data=await api('/api/pos/visits/'+target.visit.id);
   // The detail can arrive after a transfer/closure or be the wrong response.
   // Keep the original link unresolved until the hall and actual open bill agree.
   if(String(data?.visit?.id)!==requested||!matchingDetail(target,data)){
     $('detailError').textContent='Ответ не соответствует счёту по ссылке. Обновите зал.';return;
   }
   selected=target.id;renderHall();applyDetail(data);requestedVisit=null;$('hallError').textContent='';
 }catch(e){clearLinkedSelection();$('detailError').textContent='Не удалось открыть счёт по ссылке. Обновите зал. '+(e instanceof TypeError?'Нет связи.':e.message);}
}
async function refreshDetail(){
 if(requestedVisit!==null){await refreshLinkedVisit();return;}
 const moved=visit&&tables().find(t=>t.visit?.id===visit.id);
 if(moved&&moved.id!==selected){selected=moved.id;clearQr();renderHall();}
 markDetailUnavailable();const t=tables().find(t=>t.id===selected);
 if(!t){selected=null;applyDetail(null);return;}
 applyDetail(t.visit?await readDetail(t):null);
}
async function refreshWorkspace(){
 markDetailUnavailable();await refreshCashShifts();await getHall();
 if(restorePreferred){restorePreferred=false;if(requestedVisit===null){const preferred=tables().find(t=>t.visit?.id===draftStore.selected)||tables().find(t=>t.visit&&draftStore.get(t.visit.id));if(preferred){selected=preferred.id;renderHall();}}}
 // The menu is independent of accessing an already-open account.
 await refreshDetail();await refreshCatalog();
}
function choose(id){run(async()=>{if(id!==selected){if(cart.size&&!persistDraft())throw new Error('Черновик не сохранён. Не меняйте стол до восстановления хранилища.');cart.clear();key=null;visit=null;orders=[];operations=[];helpRequests=[];detailReady=false;$('courseForNew').value='1';clearQr();}
 // Only an explicit manual table choice leaves the deep-link context (also
 // on a later page reload). Failed reads never fall back to another draft.
 const url=new URL(location.href);if(url.searchParams.has('visit_id')){url.searchParams.delete('visit_id');history.replaceState(history.state,'',url.pathname+url.search+url.hash);$('hallError').textContent='';}
 requestedVisit=null;restorePreferred=false;selected=id;renderHall();await refreshDetail();});}

function metric(label,value){const n=node('div',label,'metric');n.append(node('strong',value==null?'Нужна сверка':fmt(value)));return n;}
function renderDetail(){const pane=$('detail');pane.replaceChildren();$('orderPane').hidden=!detailReady||!visit||Boolean(visit.closed_at);$('qr').hidden=!detailReady||!visit;const t=tables().find(t=>t.id===selected);$('visitTitle').textContent=t?t.room_name+' · '+t.label:'Выберите стол';if(!t){renderBasket();return;}
 if(!detailReady){pane.append(node('p','Счёт этого стола пока не подтверждён. Обновите зал, чтобы продолжить. Черновики не переносятся между счетами.','help-flag'));renderBasket();return;}
 if(!visit){pane.append(node('p',t.active?(t.reservation?'Стол защищён бронированием':'Стол свободен'):'Стол неактивен'));if(t.reservation){const link=node('a','Перейти к бронированиям для посадки');link.href='/pos/reservations?table_id='+t.id;pane.append(link);}else if(t.active)pane.append(button('Открыть счёт',()=>run(async()=>{await api('/api/pos/tables/'+t.id+'/open',{});await getHall();await refreshDetail();}),'primary'));renderBasket();return;}
 pane.append(node('p','Счёт №'+visit.id+' · '+visit.order_count+' заказов','small'));
 if(helpRequests.length){const help=node('div','🔔 Гость вызвал официанта','help-flag');if(['admin','manager','waiter'].includes(role)){for(const req of helpRequests)help.append(button('Принять вызов',()=>run(async()=>{await api('/api/help-request/'+req.id+'/resolve',{});await getHall();await refreshDetail();})));}pane.append(help);}
 const metrics=node('div',null,'metrics');metrics.append(metric('Итого',visit.total),metric('Учтено до возвратов',visit.recorded_paid),metric('Остаток',visit.reconciliation_count?null:visit.balance));if(visit.refunded_total)metrics.append(metric('Возвращено',visit.refunded_total),metric('Нетто после возвратов',visit.net_recorded));pane.append(metrics);if(visit.reconciliation_count)pane.append(node('p','Есть противоречивые записи оплаты. Остаток требует сверки; не получайте деньги повторно.','help-flag'));
 if(canPay&&orders.some(o=>o.payment_status==='unpaid'&&o.payment_reconciliation!=='requires_review'&&Number(o.total_price)>0)){
 const wrap=node('div',null,'stack'),label=node('label','Кассовая смена'),select=node('select');select.id='paymentShift';label.htmlFor=select.id;select.append(new Option('Выберите открытую смену',''));cashShifts.forEach(s=>select.append(new Option(s.register_name+' · смена №'+s.id,s.id)));select.value=chosenCashShift??'';select.onchange=()=>{chosenCashShift=select.value?Number(select.value):null;renderDetail();};const link=node('a',cashShifts.length?'Кассовые смены':'Нет открытой смены — открыть кассу');link.href='/cash';wrap.append(label,select,link);pane.append(wrap);}
 const controls=node('div',null,'stack');controls.append(button(visit.qr_expires_at&&new Date(visit.qr_expires_at)>Date.now()?'Новый QR для гостя':'QR для гостя',()=>run(async()=>{if(visit.qr_expires_at&&new Date(visit.qr_expires_at)>Date.now()&&!confirm('Новый QR отключит ранее подключённых гостей этого стола. Выпустить новый?'))return;clearQr();const qr=$('qr');const result=await api('/api/pos/visits/'+visit.id+'/qr',{});qrExpiry=result.expires_at;visit.qr_expires_at=result.expires_at;qr.replaceChildren(node('h3','QR этого счёта'),node('p','Действует до '+new Date(result.expires_at).toLocaleString('ru-RU'),'small'));
 if(/^data:image\/(png);base64,[A-Za-z0-9+/=]+$/.test(result.qr_image)){const img=node('img');img.src=result.qr_image;img.alt='QR-код подключения гостя';qr.append(img);}
 const input=node('input');input.readOnly=true;input.value=result.url;input.setAttribute('aria-label','Ссылка для гостя');input.addEventListener('click',()=>input.select());qr.append(input);
 })));
 const close=button('Закрыть счёт',()=>run(async()=>{if(pendingOperation)throw new Error('Сначала подтвердите ожидающую операцию.');if(cart.size)throw new Error('Сначала отправьте или удалите блюда из нового заказа.');if(!confirm('Закрыть счёт этого стола?'))return;await api('/api/pos/visits/'+visit.id+'/close',{});await getHall();await refreshDetail();}),'danger');close.disabled=!visit.can_close||Boolean(pendingOperation);const transfer=button('Перенести счёт',()=>openBillDialog('transfer'));transfer.disabled=Boolean(pendingOperation);controls.append(transfer,close);pane.append(controls);if(!visit.can_close)pane.append(node('p','Закрытие доступно после выдачи и учёта оплаты всех заказов.','small'));
 orders.forEach(o=>{const row=node('section',null,'order');row.append(node('h3','#'+o.order_number+' · '+(names[o.status]||o.status)),node('p',(['staff','pos'].includes(o.source)?'Официант':'Гость')+' · '+fmt(o.total_price),'small'));
 if(o.next_course){const box=node('div',null,'course-release');box.append(node('p','Следующий курс '+o.next_course+' · '+o.next_course_portions+' порций'+(o.course_split_group?' · общий для разделённых счетов':''),'small'));const fire=button('Разрешить курс '+o.next_course+' на кухню',()=>run(async()=>{if(pendingOperation)throw new Error('Сначала подтвердите ожидающую операцию.');await api('/api/pos/visits/'+visit.id+'/orders/'+o.id+'/courses/'+o.next_course+'/release',{});await getHall();await refreshDetail();}),'primary');fire.disabled=!o.can_release_course||Boolean(pendingOperation);box.append(fire);if(!o.can_release_course)box.append(node('p','Сначала выдайте или отмените все позиции предыдущих курсов.','small'));row.append(box);}
 (o.items||[]).forEach(i=>{
 const line=node('div',null,i.status==='cancelled'?'cancelled-line':i.course_held?'line course-held':'line');const text='Курс '+(i.course_number||1)+(i.course_held?' · ожидает разрешения':'')+' · '+i.name+' × '+i.quantity+((i.modifiers||[]).length?' · '+i.modifiers.map(m=>m.name).join(', '):'');
 if(i.status==='cancelled'){line.append(node('strong','Отменено: '+text),node('p','Причина: '+(i.cancel_reason||'—')),node('small','Не включено в итог; '+fmt(i.price*i.quantity)));}
 else{line.append(node('span',text),node('span',fmt(i.price*i.quantity)));if(canConfigure&&o.payment_status==='unpaid'&&o.payment_reconciliation!=='requires_review'&&!Number(o.discount_amount)&&i.status!=='completed'&&o.status!=='cancelled'){const cancel=button('Отменить позицию',()=>openBillDialog('cancel',o,i),'danger');cancel.disabled=Boolean(pendingOperation);line.append(cancel);}}
 if(i.recipe_state==='consumed')line.append(node('small','Сырьё списано'+(i.consumption_document_number?' · '+i.consumption_document_number:''),'small'));row.append(line);
 });appendOrderBillControls(row,o);row.append(node('p',Number(o.total_price)===0&&o.payment_status==='unpaid'?'Без оплаты':o.payment_status==='recorded'?(o.payment_method==='manual_cash'?'Наличные учтены':o.payment_method==='manual_card'?'Карта учтена':o.payment_method==='manual_mixed'?'Смешанная оплата учтена':'Оплата учтена'):o.payment_status==='legacy_unverified'?'Старая отметка — нужна сверка':'Не оплачено','small'));
 if(canPay&&o.payment_status==='unpaid'&&o.payment_reconciliation!=='requires_review'&&Number(o.total_price)>0){const pay=button('Учесть полученные наличные',()=>run(async()=>{if(pendingOperation)throw new Error('Сначала подтвердите ожидающую операцию.');if(!chosenCashShift)throw new Error('Выберите открытую кассовую смену.');if(!confirm('Наличные '+fmt(o.total_price)+' уже получены? Эта отметка не заменяет фискальный чек.'))return;try{await api('/api/order/'+o.id+'/pay',{method:'manual_cash',expected_total:o.total_price,expected_financial_revision:o.financial_revision,cash_shift_id:chosenCashShift});}catch(e){if(e.status===409){await refreshCashShifts();await getHall();await refreshDetail();}throw e;}await refreshCashShifts();await getHall();await refreshDetail();}));pay.disabled=Boolean(pendingOperation)||!chosenCashShift;row.append(pay);}
 if(o.refunded_total)row.append(node('p','Возвращено '+fmt(o.refunded_total)+(o.net_recorded!=null?' · Нетто '+fmt(o.net_recorded):' · Нетто требует сверки'),'small'));if(o.payment_reconciliation==='requires_review')row.append(node('p','Нужна сверка оплаты. Не повторяйте её.','help-flag'));
 if(['admin','cashier','manager'].includes(role)){const moneyLink=node('a','Оплата картой / смешанная оплата и возвраты');moneyLink.href='/payments?order_id='+encodeURIComponent(o.id);row.append(moneyLink);}
 if(o.cash_shift_id)row.append(node('p','Кассовая смена №'+o.cash_shift_id,'small'));pane.append(row);});appendBillAudit(pane,operations);renderBasket();}
async function refreshCatalog(){const cats=await api('/api/categories');catalog=cats.flatMap(c=>c.items||[]);renderCatalog();}
function renderCatalog(){const q=$('search').value.toLocaleLowerCase('ru');const c=$('catalog');c.replaceChildren();catalog.filter(i=>i.is_available!==false).filter(i=>i.name.toLocaleLowerCase('ru').includes(q)).forEach(i=>c.append(button(i.name+' · '+fmt(i.price),()=>{if(busy||!detailReady||!visit||!mayEditPending())return;if(!draftStore.canAdd(visit.id)){$('detailError').textContent='Достигнут лимит черновиков. Завершите или уберите один из существующих.';return;}const visitId=visit.id;chooseModifiers(i,choice=>{if(busy||!detailReady||!visit||visit.id!==visitId)return;const course=Number($('courseForNew').value)||1;const id=courseVariantKey(i.id,choice.modifier_ids,course);const old=cart.get(id);cart.set(id,{...i,...choice,course_number:course,quantity:(old?.quantity||0)+1});key=null;renderBasket();});})));}
function renderBasket(){const b=$('basket');b.replaceChildren();let total=0;[...cart.entries()].sort((a,b)=>(a[1].course_number||1)-(b[1].course_number||1)).forEach(([id,i])=>{total+=i.price*i.quantity;const row=node('div',null,'line'),actions=node('div',null,'stack');const label=node('label','Курс '),selector=node('select');selector.setAttribute('aria-label','Курс блюда '+i.name);for(let c=1;c<=6;c++)selector.append(new Option(String(c),c));selector.value=i.course_number||1;selector.disabled=busy;selector.onchange=()=>moveCourse(id,Number(selector.value));label.append(selector);actions.append(button('−',()=>change(id,-1)),node('span',i.quantity),button('+',()=>change(id,1)));row.append(node('span',i.name+((i.modifier_names||[]).length?' · '+i.modifier_names.join(', '):'')),label,actions,node('strong',fmt(i.price*i.quantity)));b.append(row);});b.append(node('strong','Итого: '+fmt(total)));const missingFirst=cart.size>0&&![...cart.values()].some(i=>(i.course_number||1)===1);$('send').disabled=!cart.size||busy||!detailReady||!visit||Boolean(pendingOperation)||missingFirst;$('send').textContent=key?'Повторить отправку':'Отправить на кухню';$('basketNotice').textContent=key?'Ответ не подтверждён. Повторите без изменений для защиты от дубля.':missingFirst?'Назначьте хотя бы одно блюдо в курс 1.':'';persistDraft();}
function moveCourse(id,course){if(busy||!detailReady||!mayEditPending()){renderBasket();return;}const item=cart.get(id);if(!item||course===(item.course_number||1)){renderBasket();return;}const next=courseVariantKey(item.id,item.modifier_ids,course),existing=cart.get(next);if(existing&&existing.price!==item.price){$('detailError').textContent='Разные цены блюда. Обновите корзину перед объединением.';renderBasket();return;}cart.delete(id);cart.set(next,{...item,course_number:course,quantity:item.quantity+(existing?.quantity||0)});key=null;renderBasket();}
function change(id,delta){if(busy||!detailReady||!mayEditPending())return;const item=cart.get(id);item.quantity+=delta;if(item.quantity<=0)cart.delete(id);key=null;renderBasket();}
$('send').onclick=()=>run(async()=>{if(!detailReady||!visit||!cart.size||pendingOperation)return;if(!key)key=uuid();if(!persistDraft())throw new Error('Не удалось сохранить ключ отправки. Восстановите хранилище браузера и повторите без изменения корзины.');const visitId=visit.id,items=[...cart.values()],expectedTotal=items.reduce((sum,i)=>sum+i.price*i.quantity,0);const receipt=await api('/api/pos/visits/'+visitId+'/orders',{cart:items.map(i=>({id:Number(i.id),quantity:i.quantity,expected_unit_price:i.price,...((i.course_number||1)>1?{course_number:i.course_number}:{}),...(i.modifier_ids?.length?{modifier_ids:i.modifier_ids}:{})})),serve_time:'now',customer_name:'Гость',is_main_order:true},key);if(!OrderReceipt.matches(receipt,{key,visitId,expectedTotal}))throw new Error('Ответ не соответствует отправленному заказу. Повторите отправку без изменений.');cart.clear();key=null;$('courseForNew').value='1';persistDraft();await getHall();await refreshDetail();});
$('search').oninput=renderCatalog;$('refresh').onclick=()=>run(refreshWorkspace,'hallError');
if(canConfigure){
 $('roomSelect').onchange=()=>{$('roomName').value=rooms.find(r=>String(r.id)===$('roomSelect').value)?.name||'';};
 $('tableSelect').onchange=()=>{const t=tables().find(t=>String(t.id)===$('tableSelect').value);$('tableLabel').value=t?.label||'';$('tableSeats').value=t?.seats||4;$('tableX').value=t?.x??1;$('tableY').value=t?.y??1;$('tableActive').checked=t?.active??true;if(t)$('tableRoom').value=t.room_id;};
 $('roomForm').onsubmit=e=>{e.preventDefault();run(async()=>{await api('/api/pos/rooms'+($('roomSelect').value?'/'+$('roomSelect').value:''),{name:$('roomName').value.trim()});await getHall();$('roomName').value='';$('roomSelect').value='';},'hallError');};
 $('tableForm').onsubmit=e=>{e.preventDefault();run(async()=>{await api('/api/pos/tables'+($('tableSelect').value?'/'+$('tableSelect').value:''),{room_id:Number($('tableRoom').value),label:$('tableLabel').value.trim(),seats:Number($('tableSeats').value),x:Number($('tableX').value),y:Number($('tableY').value),active:$('tableActive').checked});await getHall();await refreshDetail();$('tableSelect').value='';$('tableSelect').onchange();},'hallError');};
}
$('logoutForm').onsubmit=e=>{if(pendingOperation&&!confirm('Операция не подтверждена. Сохраните её до выхода, чтобы избежать дубля. Всё равно выйти?')){e.preventDefault();return;}persistDraft();const drafts=draftStore.list();if(drafts.length&&!confirm(drafts.some(d=>d.key)?'Есть неподтверждённые отправки. Проверьте счета перед выходом. Удалить локальные черновики и выйти?':'Все локальные черновики этой вкладки будут удалены. Выйти?')){e.preventDefault();return;}draftStore.clear();try{sessionStorage.removeItem(operationStorageKey);}catch(_){}};
renderPendingOperation();run(refreshWorkspace,'hallError');

async function poll(){
 if(busy||polling||requestedVisit!==null||document.hidden||document.activeElement?.closest('input,select,textarea'))return;
 polling=true;const wanted=selected,epoch=stateEpoch;let billConfirmed=false;
 try{
  await refreshCashShifts();const data=await api('/api/pos/hall');if(!validHall(data))throw new Error('Некорректный план залов.');
  const flat=data.rooms.flatMap(r=>r.tables);const t=(visit&&flat.find(x=>x.visit?.id===visit.id))||flat.find(x=>x.id===wanted);
  const detail=t?.visit?await readDetail(t):null;if(busy||selected!==wanted||stateEpoch!==epoch)return;
  rooms=data.rooms;
  if(t&&visit&&t.visit?.id===visit.id&&t.id!==wanted){selected=t.id;clearQr();$('billMessage').textContent='Счёт перенесён. Новый стол выбран.';}
  else if(wanted&&!t)selected=null;
  renderHall();if(wanted)applyDetail(detail);billConfirmed=true;
  if($('hallError').dataset.billReadError==='1'){$('hallError').textContent='';delete $('hallError').dataset.billReadError;}
  if(!document.querySelector('dialog[open]'))await refreshCatalog();
 }catch(e){
  if(!busy&&selected===wanted&&stateEpoch===epoch){
   if(!billConfirmed){markDetailUnavailable();$('hallError').dataset.billReadError='1';$('hallError').textContent='Не удалось обновить зал. '+(e instanceof TypeError?'Проверьте соединение.':e.message);}
   else $('hallError').textContent='Меню не обновлено; подтверждённый счёт доступен.';
  }
 }finally{polling=false;}
}
setInterval(poll,5000);
