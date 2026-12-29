'use strict';
const $=id=>document.getElementById(id);
const role=document.body.dataset.role,canPay=['admin','cashier'].includes(role),manager=['admin','manager'].includes(role);
const csrf=document.querySelector('meta[name="csrf-token"]').content;
const storageKey='restopark-payments-pending-v1-'+document.body.dataset.staffId;
let orders=[],chosen=null,cursor=null,detail=null,pending=null,pendingDurable=false,busy=false;
const fmt=n=>n==null?'Неизвестно':new Intl.NumberFormat('ru-RU',{style:'currency',currency:'RUB',maximumFractionDigits:0}).format(n);
const date=s=>s?new Date(s).toLocaleString('ru-RU'):'—';
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=String(text);if(cls)n.className=cls;return n;};
const btn=(text,action,cls)=>{const b=el('button',text,cls);b.type='button';b.onclick=action;return b;};
const link=(text,url)=>{const a=el('a',text);a.href=url;return a;};
const positiveId=s=>/^[1-9]\d{0,9}$/.test(String(s));
const statusText={confirmed:'Принят',cooking:'Готовится',ready:'Готов',completed:'Выдан',cancelled:'Отменён'};
const paymentText={unpaid:'Не оплачен',legacy_unverified:'Старая отметка без подтверждения',recorded:'Оплата учтена'};
function uuid(){const b=crypto.getRandomValues(new Uint8Array(16));b[6]=b[6]&15|64;b[8]=b[8]&63|128;const h=Array.from(b,v=>v.toString(16).padStart(2,'0')).join('');return[h.slice(0,8),h.slice(8,12),h.slice(12,16),h.slice(16,20),h.slice(20)].join('-');}
async function api(url,body,key){const options={cache:'no-store'};if(body!==undefined){options.method='POST';options.headers={'Content-Type':'application/json','X-CSRFToken':csrf,'Idempotency-Key':key};options.body=JSON.stringify(body);}const r=await fetch(url,options),data=await r.json().catch(()=>({}));if(!r.ok){const e=new Error(data?.error||'Ошибка сервера '+r.status);e.status=r.status;e.definitive=typeof data?.error==='string';throw e;}return data;}
try{const p=JSON.parse(sessionStorage.getItem(storageKey)||'null');if(p&&positiveId(p.order)&&/^\/api\/payments\/(orders\/[1-9]\d*\/(sale|refund)|events\/[1-9]\d*\/external-fiscal-document)$/.test(p.url)&&/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(p.key)&&p.body&&p.body.confirmed===true){pending=p;pendingDurable=true;}}catch(_){}
function persist(){const ok=FinancialPending.persist(()=>window.sessionStorage,storageKey,pending);pendingDurable=Boolean(pending&&ok);renderPending();return ok;}
function renderPending(){const n=$('pending');n.replaceChildren();n.hidden=!pending;if(pending)n.append(el('strong',pendingDurable?'Результат операции ещё не подтверждён.':'Ключ повтора не сохранён'),el('p',pendingDurable?'Не повторяйте фактическое движение денег. Повторите только сохранённый запрос в журнал, чтобы не создать дубль.':'Восстановите хранилище браузера. Текущий запрос не отправлен; предыдущая попытка (если была) могла быть учтена. Деньги повторно не перемещайте.','small'),btn('Повторить запрос',()=>run(execute),'primary'));}
async function run(action){if(busy)return;busy=true;$('error').textContent='';const controls=[...document.querySelectorAll('button,input,select,textarea')].filter(n=>!n.disabled);controls.forEach(n=>n.disabled=true);try{await action();}catch(e){$('error').textContent=e instanceof TypeError?'Нет связи. Если результат операции неизвестен, повторите сохранённый запрос.':e.message;}finally{controls.forEach(n=>{if(n.isConnected)n.disabled=false;});busy=false;renderOrders();renderDetail();renderPending();}}
async function loadOrders(reset=true){const params=new URLSearchParams();const number=$('searchNumber').value.trim();if(number)params.set('number',number);if(!reset&&cursor)params.set('before_id',cursor);const d=await api('/api/payments/orders?'+params);orders=reset?d.orders:[...orders,...d.orders];cursor=d.next_before_id;renderOrders();}
async function openOrder(id){if(pending&&pending.order!==id)throw new Error('Сначала подтвердите ожидающую операцию.');detail=await api('/api/payments/orders/'+id);chosen=id;renderDetail();}
function renderOrders(){const n=$('orderList');n.replaceChildren();for(const o of orders){const b=btn('',()=>run(()=>openOrder(o.id)),'pay-order');b.setAttribute('aria-pressed',String(o.id===chosen));b.append(el('strong','#'+o.order_number+' · '+fmt(o.total_price)),el('span',(statusText[o.status]||o.status)+' · '+(paymentText[o.payment_status]||o.payment_status),'small'),el('span',date(o.created_at),'small'));b.disabled=!!pending&&pending.order!==o.id;n.append(b);}if(!orders.length)n.append(el('p','Нет заказов по выбранным условиям.','small'));$('moreOrders').hidden=!cursor;}
function metric(label,value){const n=el('div',label,'pay-metric');n.append(el('strong',value));return n;}
function renderDetail(){const n=$('detail');n.replaceChildren();const o=detail?.order;if(!o){$('detailTitle').textContent='Выберите заказ';n.append(el('p','Выберите заказ для просмотра.','small'));return;}
 $('detailTitle').textContent='Заказ №'+o.order_number;const metrics=el('div',null,'pay-metrics');metrics.append(metric('Сумма заказа',fmt(o.total_price)),metric('Статус',paymentText[o.payment_status]||o.payment_status));if(o.payment_status==='recorded'){metrics.append(metric('Получено наличными',fmt(o.cash_paid)),metric('Получено картой',fmt(o.card_paid)),metric('Возврат наличными',fmt(o.cash_returned)),metric('Возврат на карту',fmt(o.card_returned)));if(o.payment_reconciliation!=='requires_review'&&o.cash_paid!==null&&o.card_paid!==null)metrics.append(metric('Нетто после возвратов',fmt(o.cash_paid+o.card_paid-o.cash_returned-o.card_returned)));}n.append(metrics,el('p','Выдача: '+(statusText[o.status]||o.status)+' · Версия расчёта '+o.financial_revision,'small'));
 if(o.payment_reconciliation==='requires_review')n.append(el('p','Запись оплаты противоречит журналу: требуется сверка. Не проводите новую оплату.','warning'));
 if(o.payment_source==='verified_legacy_cash_movement')n.append(el('p','Подтверждена наличная запись прежнего кассового журнала. Реквизиты старого фискального документа не переносились.','small'));else if(o.payment_status==='recorded'&&o.payment_source==null)n.append(el('p','Нужна ручная сверка: нет подтверждённой разбивки по каналам. Возврат через журнал недоступен.','warning'));
 const actions=el('div',null,'toolbar');
 if(canPay&&o.payment_status==='unpaid'&&o.payment_reconciliation!=='requires_review'&&o.total_price>0&&o.status!=='cancelled'){const b=btn('Учесть полученные деньги',()=>moneyDialog('sale'),'primary');b.disabled=!!pending||!detail.shifts.length;actions.append(b);}
 if(manager&&o.refundable){const b=btn('Учесть фактический возврат',()=>moneyDialog('refund'),'danger');b.disabled=!!pending||!detail.shifts.length;actions.append(b);}
 if(!detail.shifts.length)actions.append(link('Открыть кассовую смену','/cash'));n.append(actions);
 if(o.payment_reconciliation!=='requires_review'&&o.payment_status==='recorded'&&o.cash_paid!==null&&o.card_paid!==null){if(o.refundable)n.append(el('p','Доступно к возврату: наличные '+fmt(o.cash_refundable)+' · карта '+fmt(o.card_refundable)+'.','notice'));else if(o.cash_paid+o.card_paid===o.cash_returned+o.card_returned)n.append(el('p','Деньги возвращены полностью. Выдача, списание и история заказа сохранены.','notice'));else if(o.status!=='completed')n.append(el('p','Возврат доступен только после завершения выдачи. Не отменяет приготовление и списание продуктов.','small'));}
 n.append(el('h3','Денежный журнал'));for(const event of o.events||[]){const c=el('div',null,'payment-card');c.append(el('strong',(event.kind==='sale'?'Получено':'Возвращено')+' · '+fmt(event.total)),el('p','Наличные '+fmt(event.cash_amount)+' · карта '+fmt(event.card_amount)),el('p',date(event.created_at)+' · '+event.actor+' · Смена №'+event.shift_id,'small'),el('p',event.reason));if(event.card_reference)c.append(el('p','Ссылка на документ: '+event.card_reference,'small'));const f=event.external_fiscal_document;if(f)c.append(el('p','Внешние реквизиты внесены оператором, ОФД не проверен: ФН '+f.fiscal_drive+' · ФД '+f.document_number+' · ФПД '+f.fiscal_sign,'small'));else{c.append(el('p','ККТ/ОФД: не отправлено. Внешний документ не внесён.','small'));if(manager){const b=btn('Внести реквизиты внешнего документа',()=>fiscalDialog(event));b.disabled=!!pending;c.append(b);}}n.append(c);}
 if(!o.events?.length)n.append(el('p','Новых денежных операций пока нет.','small'));if(o.more_events)n.append(el('p','Показаны последние 100 операций.','small'));
}
function field(name,input){const label=el('label',name);label.append(input);return label;}
function amountField(max){const i=el('input');i.type='number';i.min='0';i.max=String(max);i.step='1';i.value='0';i.required=true;return i;}
function checkbox(text){const l=el('label',null,'confirm'),input=el('input');input.type='checkbox';input.required=true;l.append(input,el('span',text));return [l,input];}
function modal(title){const d=el('dialog'),h=el('h2',title);h.id='paymentDialogTitle';d.setAttribute('aria-labelledby',h.id);d.append(h);const f=el('form');d.append(f);d.addEventListener('close',()=>d.remove(),{once:true});document.body.append(d);return {d,f};}
function submitPending(url,body){if(pending||busy)return;pending={url,body,order:chosen,key:uuid()};persist();run(execute);}
function moneyDialog(kind){if(pending||busy)return;const o=detail.order,isRefund=kind==='refund';const {d,f}=modal(isRefund?'Учёт фактического возврата':'Учёт полученной оплаты');
 const select=el('select');select.required=true;select.append(new Option('Выберите открытую смену',''));for(const s of detail.shifts)select.append(new Option(s.register_name+' · №'+s.id,s.id));
 const cash=amountField(isRefund?o.cash_refundable:o.total_price),card=amountField(isRefund?o.card_refundable:o.total_price),ref=el('input'),reason=el('textarea');ref.maxLength=48;ref.autocomplete='off';reason.maxLength=200;reason.required=true;reason.rows=3;
 const reference=field('Уникальная ссылка на документ терминала (без номера карты)',ref);reference.hidden=true;
 const status=el('p',null,'notice'),err=el('p',null,'error');err.setAttribute('role','alert');const [check,confirmed]=checkbox(isRefund?'Деньги уже фактически возвращены по указанным каналам.':'Деньги уже фактически получены по указанным каналам.');
 const update=()=>{const sum=Number(cash.value)+Number(card.value);status.textContent=isRefund?'Сумма возврата: '+fmt(sum):'Сумма оплаты: '+fmt(sum)+' из '+fmt(o.total_price);reference.hidden=Number(card.value)===0;ref.required=!reference.hidden;if(reference.hidden)ref.value='';};cash.oninput=update;card.oninput=update;update();
 const submit=el('button','Записать в журнал','primary');submit.type='submit';const controls=el('div',null,'toolbar');controls.append(submit,btn('Отмена',()=>d.close()));
 f.append(el('p','Это только учёт уже выполненной операции. Не вводите PAN, CVV, PIN или другие банковские реквизиты. Ссылку на документ задайте коротким уникальным идентификатором (не более 11 цифр).','warning'),
    field('Кассовая смена',select),field('Наличными, ₽',cash),field('Картой, ₽',card),reference,status,
    field('Причина / пояснение (без данных карты)',reason),check,err,controls);
 f.onsubmit=e=>{e.preventDefault();const ch=Number(cash.value),ca=Number(card.value),sum=ch+ca;if(!Number.isSafeInteger(ch)||!Number.isSafeInteger(ca)||ch<0||ca<0||sum<=0||sum>2147483647||(!isRefund&&sum!==o.total_price)||(isRefund&&(ch>o.cash_refundable||ca>o.card_refundable))){err.textContent='Проверьте сумму и допустимый канал оплаты / возврата.';return;}if(!confirmed.checked)return;
 const body={confirmed:true,expected_total:o.total_price,expected_financial_revision:o.financial_revision,cash_shift_id:Number(select.value),cash_amount:ch,card_amount:ca,card_reference:ca?ref.value.trim():null,reason:reason.value.trim()};d.close();submitPending('/api/payments/orders/'+o.id+'/'+kind,body);};d.showModal();}
function fiscalDialog(event){if(pending||busy)return;const {d,f}=modal('Реквизиты внешнего документа');
 function digits(max,pattern){const i=el('input');i.inputMode='numeric';i.maxLength=max;i.pattern=pattern;i.required=true;return i;}
 const fn=digits(16,'[0-9]{16}'),fd=digits(10,'[1-9][0-9]{0,9}'),fp=digits(10,'[0-9]{1,10}');const [check,confirmed]=checkbox('Документ уже оформлен внешней ККТ. Переписал реквизиты из него.');
 const submit=el('button','Сохранить реквизиты','primary');submit.type='submit';const controls=el('div',null,'toolbar');controls.append(submit,btn('Отмена',()=>d.close()));
 f.append(el('p','Запись не формирует чек, не отправляет в ОФД и не проверяет его подлинность.','warning'),field('ФН (16 цифр)',fn),field('ФД',fd),field('ФПД',fp),check,controls);
 f.onsubmit=e=>{e.preventDefault();if(!confirmed.checked)return;const body={confirmed:true,fiscal_drive:fn.value,document_number:fd.value,fiscal_sign:fp.value};d.close();submitPending('/api/payments/events/'+event.id+'/external-fiscal-document',body);};d.showModal();}
async function execute(){
 const p=pending;if(!p)return;
 if(!persist())throw new Error('Запрос не отправлен: не удалось сохранить ключ повтора. Восстановите хранилище браузера и повторите запрос, не совершая движение денег заново.');
 let r;try{
    r=await api(p.url,p.body,p.key);
    if(!FinancialPending.paymentReceipt(p,r))throw new Error('Ответ операции не подтверждён. Повторите сохранённый запрос без изменения суммы.');
 }catch(e){
    if(e.definitive&&([409,422].includes(e.status)||(e.status===400&&!/сессия|csrf/i.test(e.message)))){pending=null;persist();await loadOrders(true);await openOrder(p.order);}
    throw e;
 }
 pending=null;const cleared=persist();await loadOrders(true);await openOrder(p.order);
 $('message').textContent=(r.replayed?'Операция уже была сохранена. Дубль не создан.':'Операция учтена в журнале. Это не фискальный чек.')+(cleared?'':' Не удалось удалить локальный ключ; повтор старого запроса не создаст дубль.');
}

$('searchForm').onsubmit=e=>{e.preventDefault();run(()=>loadOrders(true));};$('refreshOrders').onclick=()=>run(async()=>{await loadOrders(true);if(chosen)await openOrder(chosen);});$('moreOrders').onclick=()=>run(()=>loadOrders(false));
renderPending();run(async()=>{await loadOrders(true);const id=new URLSearchParams(location.search).get('order_id');if(pending)await openOrder(pending.order);else if(id&&positiveId(id))await openOrder(Number(id));});
