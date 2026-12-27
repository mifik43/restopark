'use strict';
const $=id=>document.getElementById(id),manager=['admin','manager'].includes(document.body.dataset.role);
const view=document.body.dataset.view,csrf=document.querySelector('meta[name=csrf-token]').content;
const storageKey='restopark-supplier-ledger-'+document.body.dataset.staffId+'-'+view;
const units={kg:'кг',l:'л',pcs:'шт.'},kindLabels={invoice:'Обязательство',opening:'Начальный остаток',payment:'Оплата',credit:'Уменьшение обязательства',reversal:'Сторно'};
const n=(tag,text,cls)=>{const a=document.createElement(tag);if(text!=null)a.textContent=text;if(cls)a.className=cls;return a;};
const button=(text,handler)=>{const b=n('button',text);b.type='button';b.onclick=handler;return b;};
const link=(text,href)=>{const a=n('a',text);a.href=href;return a;};
const stack=(...values)=>{const e=n('div',null,'stacked');for(const v of values)e.append(v instanceof Node?v:n('span',String(v)));return e;};
const row=values=>{const tr=n('tr');for(const value of values){const td=n('td');td.append(value instanceof Node?value:n('span',value??'—'));tr.append(td);}return tr;};
function blank(target,cols,text){const tr=n('tr'),td=n('td',text);td.colSpan=cols;tr.append(td);target.replaceChildren(tr);}
function currency(value){if(value==null)return 'Неизвестно';const i=BigInt(value),a=i<0n?-i:i;return (i<0n?'−':'')+String(a/100n)+','+String(a%100n).padStart(2,'0')+' ₽';}
const date=value=>value?new Date(value).toLocaleString('ru-RU'):'—';
const findId=value=>/^[1-9]\d{0,9}$/.test(value||'')?Number(value):null;
const decimal=field=>field.value.trim().replace(',','.');
function options(select,values,heading,formatter=x=>x.name){const old=select.value;select.replaceChildren(n('option',heading));select.options[0].value='';for(const val of values){const o=n('option',formatter(val));o.value=val.id;select.append(o);}if([...select.options].some(o=>o.value===old))select.value=old;}
let busy=false,pending=null;
try{const p=JSON.parse(sessionStorage.getItem(storageKey)||'null');
 if(p&&typeof p.key==='string'&&/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(p.key)&&p.body&&
 ((view==='returns'&&p.path==='/api/supplier-returns')||(view==='ledger'&&['/api/supplier-settlements/entries','/api/supplier-settlements/reversals'].includes(p.path))))pending=p;
}catch{}
function syncPending(){const panel=$('pending');panel.hidden=!pending;panel.replaceChildren();if(pending)panel.append(n('strong','Результат операции не подтверждён.'),n('p','Повторите точно тот же сохранённый запрос. Новые операции заблокированы до ответа.'),button('Повторить запрос',()=>run(retry)));
 if(storageFailed&&pending)panel.append(n('p','Запрос не удалось сохранить в браузере. Не перезагружайте страницу, пока не получите подтверждение.'));for(const b of document.querySelectorAll('form button[type=submit]'))b.disabled=busy||!!pending;}
let storageFailed=false;
function persist(){try{if(pending)sessionStorage.setItem(storageKey,JSON.stringify(pending));else sessionStorage.removeItem(storageKey);storageFailed=false;}catch{storageFailed=true;}syncPending();}
function uuid(){if(crypto.randomUUID)return crypto.randomUUID();const b=crypto.getRandomValues(new Uint8Array(16));b[6]=(b[6]&15)|64;b[8]=(b[8]&63)|128;const h=Array.from(b,v=>v.toString(16).padStart(2,'0')).join('');return[h.slice(0,8),h.slice(8,12),h.slice(12,16),h.slice(16,20),h.slice(20)].join('-');}
async function request(path,data,key){const opt={cache:'no-store',credentials:'same-origin'};if(data!==undefined)Object.assign(opt,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf,'Idempotency-Key':key},body:JSON.stringify(data)});const r=await fetch(path,opt),d=await r.json().catch(()=>({}));if(!r.ok){const e=new Error(d.error||'Ошибка сервера '+r.status);e.status=r.status;throw e;}return d;}
async function run(action){if(busy)return;busy=true;syncPending();$('error').textContent='';try{await action();}catch(e){$('error').textContent=e instanceof TypeError?'Нет связи. Если это операция, повторите сохранённый запрос.':e.message;}finally{busy=false;syncPending();}}
async function retry(){if(!pending)return;const p=pending;let r;try{r=await request(p.path,p.body,p.key);const ident=view==='returns'?r.return_id:r.entry_id;if(!Number.isInteger(ident)||ident<=0||typeof r.replayed!=='boolean')throw new TypeError('Unconfirmed operation response');}catch(e){if(e.status>=400&&e.status<500&&![401,403,429].includes(e.status)&&!(e.status===400&&/csrf|сессия/i.test(e.message))){pending=null;persist();}throw e;}pending=null;persist();
 $('message').textContent=r.replayed?'Операция уже выполнена; повтор не создал дубля.':'Операция сохранена.';
 if(view==='returns'){if($('returnForm'))$('returnForm').hidden=true;selected=null;historyFilter={};await loadLayers(true);await loadReturns(true);}
 else{$('entryForm').reset();$('reverseForm').hidden=true;selectedEntry=null;await refreshLedger();}}
function submit(path,body){if(pending||busy||!manager)return;pending={path,body,key:uuid()};persist();run(retry);}
const qs=new URLSearchParams(location.search);
let selected=null,layerCursor=null,returnCursor=null,historyFilter={};
async function loadLayers(reset,specific=null){const p=new URLSearchParams();for(const [id,k] of [['warehouse','warehouse_id'],['supplier','supplier_id'],['product','product_id']])if($(id).value)p.set(k,$(id).value);
 if(specific)p.set('layer_id',specific);if(!reset&&layerCursor)p.set('before_id',layerCursor);const d=await request('/api/supplier-returns/layers?'+p);layerCursor=d.next_before_id;const target=$('layers');if(reset)target.replaceChildren();
 for(const x of d.layers){const cols=[stack(x.name+' · '+x.sku,x.warehouse_name),stack(x.batch_code||'Без номера',x.expires_on||'Без срока'),stack(x.supplier_name,link(x.receipt_number+(x.receipt_reference?' · '+x.receipt_reference:''),'/stock?document_id='+x.receipt_document_id)),x.remaining+' '+units[x.unit]];if(manager)cols.push(button('Подготовить возврат',()=>chooseLayer(x)));target.append(row(cols));}
 if(!target.children.length)blank(target,manager?5:4,'Нет партий с подтверждённым приходом и остатком.');$('moreLayers').hidden=!layerCursor;if(specific&&d.layers.length&&manager)chooseLayer(d.layers[0]);}
function chooseLayer(x){if(pending||busy&&selected)return;selected=x;$('selectedLayer').textContent=x.name+' · '+x.warehouse_name+' · '+x.supplier_name+' · '+x.receipt_number+' · '+x.remaining+' '+units[x.unit];$('returnQuantity').value=x.remaining;$('returnReference').value='';$('returnReason').value='';$('returnForm').hidden=false;$('returnQuantity').focus();}
async function loadReturns(reset){const p=new URLSearchParams(historyFilter);if(!reset&&returnCursor)p.set('before_id',returnCursor);if($('supplier').value)p.set('supplier_id',$('supplier').value);
 const d=await request('/api/supplier-returns?'+p);returnCursor=d.next_before_id;const target=$('returns');if(reset)target.replaceChildren();
 for(const x of d.returns){const cols=[stack(date(x.created_at),x.actor),stack(link(x.number,'/stock?document_id='+x.document_id),link('Приход '+x.receipt_number,'/stock?document_id='+x.receipt_document_id)),stack(x.supplier_name,x.name+' · '+x.sku,x.warehouse_name),x.quantity+' '+units[x.unit]];if(manager)cols.push(currency(x.cost_kopecks));cols.push(stack(x.reference,x.reason));target.append(row(cols));}
 if(!target.children.length)blank(target,manager?6:5,'Возвратов нет.');$('moreReturns').hidden=!returnCursor;$('clearHistory').hidden=!Object.keys(historyFilter).length;}
async function initReturns(){const c=await request('/api/stock/catalog');options($('warehouse'),c.warehouses,'Все склады');options($('supplier'),c.suppliers,'Все поставщики');options($('product'),c.products,'Все товары',x=>x.sku+' · '+x.name);
 const it=findId(qs.get('return_id')),rt=findId(qs.get('receipt_document_id')),ly=findId(qs.get('layer_id'));if(it)historyFilter.return_id=it;if(rt)historyFilter.receipt_document_id=rt;
 for(const id of ['warehouse','supplier','product'])$(id).onchange=()=>run(async()=>{if($('returnForm'))$('returnForm').hidden=true;selected=null;await loadLayers(true);await loadReturns(true);});$('refresh').onclick=()=>run(async()=>{selected=null;if($('returnForm'))$('returnForm').hidden=true;await loadLayers(true);await loadReturns(true);});
 $('moreLayers').onclick=()=>run(()=>loadLayers(false));$('moreReturns').onclick=()=>run(()=>loadReturns(false));$('clearHistory').onclick=()=>run(async()=>{historyFilter={};await loadReturns(true);});
 if(manager){$('cancelReturn').onclick=()=>{$('returnForm').hidden=true;selected=null;};$('returnForm').onsubmit=e=>{e.preventDefault();if(!selected||!confirm('Провести фактически переданный поставщику возврат? Остаток уменьшится.'))return;submit('/api/supplier-returns',{layer_id:selected.id,layer_revision:selected.revision,quantity:decimal($('returnQuantity')),reference:$('returnReference').value,reason:$('returnReason').value});};}
 await loadLayers(true,ly);await loadReturns(true);
}
let ledgerCursor=null,selectedEntry=null,today='',supplierList=[];
function changeKind(){const k=$('kind').value;$('directionField').hidden=k!=='opening';$('receiptField').hidden=k!=='invoice';$('creditField').hidden=k!=='credit';}
async function refreshLedger(){const d=await request('/api/supplier-settlements/suppliers');today=d.today;supplierList=d.suppliers;options($('ledgerSupplier'),supplierList,'Выберите поставщика',x=>x.name+(x.active?'':' (неактивен)'));
 const s=supplierList.find(x=>String(x.id)===$('ledgerSupplier').value);$('entryForm').hidden=!s;$('export').hidden=!s;$('docDate').max=today;$('reverseDate').max=today;if(!$('docDate').value)$('docDate').value=today;changeKind();if(!s){$('balance').textContent='Выберите поставщика';blank($('entries'),6,'Выберите поставщика');return;}
 $('export').href='/api/supplier-settlements/export.csv?supplier_id='+s.id;
 $('balance').textContent=s.net_kopecks==null?'Данные взаиморасчётов не установлены.':(BigInt(s.net_kopecks)>0n?'Учтённый долг: ':BigInt(s.net_kopecks)<0n?'Учтённый аванс / превышение: ':'Учтённый итог: ')+currency(BigInt(s.net_kopecks)<0n?-BigInt(s.net_kopecks):s.net_kopecks)+' · записей '+s.entry_count;
 const refs=await request('/api/supplier-settlements/references?supplier_id='+s.id);
 options($('receipt'),refs.receipts,'Без ссылки на приход',x=>x.number+(x.reference?' · '+x.reference:''));options($('creditReturn'),refs.returns,'Без ссылки на возврат',x=>'#'+x.id+' · '+x.reference);await loadEntries(true);}
async function loadEntries(reset){const sid=findId($('ledgerSupplier').value);if(!sid)return;const q=new URLSearchParams({supplier_id:sid});if(!reset&&ledgerCursor)q.set('before_id',ledgerCursor);const d=await request('/api/supplier-settlements/entries?'+q);ledgerCursor=d.next_before_id;const target=$('entries');if(reset)target.replaceChildren();
 for(const e of d.entries){const refs=[];if(e.receipt_document_id)refs.push(link('Приход #'+e.receipt_document_id,'/stock?document_id='+e.receipt_document_id));if(e.return_id)refs.push(link('Возврат #'+e.return_id,'/supplier-returns?return_id='+e.return_id));if(e.reverses_id)refs.push('Сторно записи #'+e.reverses_id);if(e.reversed_by)refs.push('Сторнировано #'+e.reversed_by);
 const actions=e.kind!=='reversal'&&!e.reversed_by?button('Сторнировать',()=>chooseReverse(e)):'—';target.append(row([stack(e.document_date,e.actor,date(e.created_at)),kindLabels[e.kind]+' #'+e.id,currency(e.delta_kopecks),stack(e.reference,e.reason),stack(...refs),actions]));}
 if(!target.children.length)blank(target,6,'Нет подтверждённых записей.');$('moreEntries').hidden=!ledgerCursor;}
function chooseReverse(e){if(pending||busy)return;selectedEntry=e;$('reverseInfo').textContent='Запись #'+e.id+' · '+kindLabels[e.kind]+' · '+currency(e.delta_kopecks)+' · '+e.reference;$('reverseDate').value=today;$('reverseReference').value='';$('reverseReason').value='';$('reverseConfirmed').checked=false;$('reverseForm').hidden=false;$('reverseReference').focus();}
async function initLedger(){ $('kind').onchange=changeKind;$('ledgerSupplier').onchange=()=>run(async()=>{$('entryForm').reset();$('reverseForm').hidden=true;selectedEntry=null;await refreshLedger();});$('refreshLedger').onclick=()=>run(refreshLedger);$('moreEntries').onclick=()=>run(()=>loadEntries(false));$('cancelReverse').onclick=()=>{$('reverseForm').hidden=true;selectedEntry=null;};
 $('entryForm').onsubmit=e=>{e.preventDefault();const kind=$('kind').value;submit('/api/supplier-settlements/entries',{supplier_id:findId($('ledgerSupplier').value),kind,opening_direction:$('direction').value,
 amount:decimal($('amount')),document_date:$('docDate').value,reference:$('entryReference').value,reason:$('entryReason').value,confirmed:$('confirmed').checked,
 receipt_document_id:kind==='invoice'?findId($('receipt').value):null,return_id:kind==='credit'?findId($('creditReturn').value):null});};
 $('reverseForm').onsubmit=e=>{e.preventDefault();if(!selectedEntry)return;submit('/api/supplier-settlements/reversals',{entry_id:selectedEntry.id,document_date:$('reverseDate').value,reference:$('reverseReference').value,reason:$('reverseReason').value,confirmed:$('reverseConfirmed').checked});};await refreshLedger();}
run(view==='returns'?initReturns:initLedger);
