'use strict';
const $=id=>document.getElementById(id);
const manager=['admin','manager'].includes(document.body.dataset.role);
const headers={'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]').content};
const keyName='restopark-production-pending-v1-'+document.body.dataset.staffId;
const units={kg:'кг',l:'л',pcs:'шт.'};
let catalog={products:[],warehouses:[],today:''},cards=[],runs=[],cardCursor=null,runCursor=null,chosen=null,editing=false,lineValues=[],busy=false,pending=null,pendingDurable=false,catalogReady=false,cardsReady=false,cardsProductId=null,selectedProductId=null,runDraftCardId=null,runDraftProductId=null,runDraftSignature=null;
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=String(text);if(cls)n.className=cls;return n;};
const button=(text,action,cls)=>{const n=el('button',text,cls);n.type='button';n.onclick=action;return n;};
const date=t=>t?new Date(t).toLocaleString('ru-RU'):'—';
const money=k=>{if(k==null)return 'Неизвестна';const n=BigInt(k);return new Intl.NumberFormat('ru-RU').format(n/100n)+','+(n%100n).toString().padStart(2,'0')+' ₽';};
const pid=()=>Number($('productSelect').value)||null;
const prod=id=>catalog.products.find(x=>x.id===id);
const positiveId=x=>Number.isSafeInteger(x)&&x>0&&x<=2147483647;
const confirmedProduct=()=>catalogReady&&cardsReady&&cardsProductId===pid()&&selectedProductId===pid()?prod(pid()):null;
const card=()=>confirmedProduct()?cards.find(c=>c.id===chosen&&c.output_product_id===pid()):null;
const activeCard=()=>{const c=card(),p=confirmedProduct();return c?.status==='published'&&p?.active&&p.published_card_id===c.id?c:null;};
const editReady=()=>editing&&confirmedProduct()?.active&&editing.productId===pid()&&editing.expectedPublishedId===confirmedProduct().published_card_id;
const cardSignature=c=>JSON.stringify([c.id,c.output_product_id,c.version,c.base_unit,c.output_quantity,c.ingredients.map(l=>[l.product_id,l.base_unit,l.quantity])]);
const runReady=()=>{const c=activeCard();return c&&runDraftCardId===c.id&&runDraftProductId===pid()&&runDraftSignature===cardSignature(c)?c:null;};
const label=x=>x.sku+' · '+x.name+(x.active?'':' (неактивен)');
function uuid(){const b=crypto.getRandomValues(new Uint8Array(16));b[6]=b[6]&15|64;b[8]=b[8]&63|128;const h=Array.from(b,v=>v.toString(16).padStart(2,'0')).join('');return [h.slice(0,8),h.slice(8,12),h.slice(12,16),h.slice(16,20),h.slice(20)].join('-');}
function canonical(value){const s=String(value).trim().replace(',','.');if(!/^\d{1,13}(?:\.\d{1,3})?$/.test(s)||Number(s)<=0)throw new Error('Введите положительное количество: кг/л до 3 знаков, штуки целыми.');return s;}
function multiply(value,n){const [whole,fraction='']=value.split('.');const ticks=(BigInt(whole)*1000n+BigInt(fraction.padEnd(3,'0')))*BigInt(n);const rest=(ticks%1000n).toString().padStart(3,'0').replace(/0+$/,'');return (ticks/1000n).toString()+(rest?'.'+rest:'');}
async function api(url,body,key){const opt={cache:'no-store'};if(body!==undefined){opt.method='POST';opt.headers={...headers,'Idempotency-Key':key};opt.body=JSON.stringify(body);}const r=await fetch(url,opt),data=await r.json().catch(()=>({}));if(!r.ok){const e=new Error(typeof data?.error==='string'?data.error:'Ошибка сервера '+r.status);e.status=r.status;e.definitive=typeof data?.error==='string';throw e;}return data;}
try{const p=JSON.parse(sessionStorage.getItem(keyName)||'null');if(manager&&p&&/^\/api\/production\/cards(?:\/[1-9]\d*\/(post|retire))?$/.test(p.url)&&/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(p.key)&&p.body){pending=p;pendingDurable=true;}}catch(_){}
function persist(){const ok=FinancialPending.persist(()=>window.sessionStorage,keyName,pending);pendingDurable=Boolean(pending&&ok);renderPending();return ok;}
function renderPending(){
 const n=$('pending'),blocked=Boolean(pending)||busy;n.hidden=!pending;n.replaceChildren();if(pending){
    const retry=button('Повторить запрос',()=>run(execute),'primary');retry.disabled=busy;
    n.append(el('strong',pendingDurable?'Результат операции ещё не подтверждён.':'Ключ повтора не сохранён.'),el('p',pendingDurable?'Повторите тот же сохранённый запрос. Новые операции заблокированы до ответа.':'Восстановите хранилище браузера. Текущий запрос не отправлен; предыдущая попытка (если была) могла быть проведена. Не обновляйте страницу до сохранения.'),retry);
 }
 $('productSelect').disabled=blocked||!catalogReady;
 document.querySelectorAll('#versions button,#moreCards').forEach(b=>b.disabled=blocked||!confirmedProduct());
 if(manager){
    $('newCard').disabled=blocked||!confirmedProduct()?.active;
    $('cardForm').querySelector('button[type=submit]').disabled=blocked||!editReady();
    $('runForm').querySelector('button[type=submit]').disabled=blocked||!runReady();$('useNorms').disabled=blocked||!runReady();
    const retire=$('retireCard');if(retire)retire.disabled=blocked||!activeCard();
 }
}
async function run(action){if(busy)return;busy=true;$('error').textContent='';const controls=[...document.querySelectorAll('button,input,select,textarea')].filter(n=>!n.disabled);controls.forEach(n=>n.disabled=true);try{await action();}catch(e){$('error').textContent=e instanceof TypeError?'Нет связи. Если это операция, повторите сохранённый запрос.':e.message;}finally{controls.forEach(n=>{if(n.isConnected)n.disabled=false;});busy=false;renderPending();}}
async function execute(){if(!pending)return;const p=pending;
 if(!persist())throw new Error('Запрос не отправлен: не удалось сохранить ключ повтора. Восстановите хранилище браузера и повторите без изменения операции.');
 let data;try{data=await api(p.url,p.body,p.key);if(!FinancialPending.productionReceipt(p,data))throw new Error('Ответ операции не подтверждён. Повторите сохранённый запрос без изменений.');}
 catch(e){if(e.definitive&&([404,409,413,422].includes(e.status)||(e.status===400&&!/сессия|csrf/i.test(e.message)))){pending=null;persist();}throw e;}
 pending=null;persist();editing=false;if(manager){$('cardForm').hidden=true;resetRunDraft();}$('message').textContent=data.replayed?'Операция уже была проведена, повтор не создал дубль.':'Операция сохранена.';
 await refresh(true,data.card_id,p.productId??p.body.output_product_id);if(data.run_id)await openRun(data.run_id,data);
}
function submit(url,body){
 if(pending||busy)return;const p=confirmedProduct(),c=activeCard();
 if(!p||(url==='/api/production/cards'?(!editReady()||body.output_product_id!==p.id):(!c||!url.startsWith('/api/production/cards/'+c.id+'/')))){$('error').textContent='Контекст товара или техкарты не подтверждён. Нажмите «Обновить».';return;}
 pending={url,body,key:uuid(),productId:p.id};persist();run(execute);
}
function options(select,items,first,old=select.value,formatter=x=>x.name){select.replaceChildren(new Option(first,''));for(const x of items)select.append(new Option(formatter(x),x.id));if([...select.options].some(o=>o.value===String(old)))select.value=old;}
function validCatalog(data){
 if(!Array.isArray(data?.products)||!Array.isArray(data.warehouses)||typeof data.today!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(data.today))return false;
 const ids=new Set(),warehouses=new Set();
 return data.products.every(p=>{if(!positiveId(p?.id)||ids.has(p.id)||typeof p.active!=='boolean'||typeof p.name!=='string'||typeof p.sku!=='string'||!units[p.base_unit]||(p.published_card_id!==null&&!positiveId(p.published_card_id)))return false;ids.add(p.id);return true;})&&data.warehouses.every(w=>{if(!positiveId(w?.id)||warehouses.has(w.id)||typeof w.active!=='boolean'||typeof w.name!=='string')return false;warehouses.add(w.id);return true;});
}
async function loadCatalog(){
 const data=await api('/api/production/catalog');if(!validCatalog(data))throw new Error('Ответ справочника производства не соответствует ожидаемому. Нажмите «Обновить».');
 catalog=data;catalogReady=true;options($('productSelect'),catalog.products,'Выберите товар',pid(),x=>label(x)+(x.published_card_id?' · есть карта':''));
 if(manager){for(const id of ['source','destination'])options($(id),catalog.warehouses.filter(w=>w.active),'Выберите склад');$('expiry').min=catalog.today;$('businessDate').textContent='Дата производства по часовому поясу ресторана: '+catalog.today+'. Срок задаётся по принятой технологии.';}
}
function row(values){const tr=el('tr');for(const v of values){const td=el('td');if(v instanceof Node)td.append(v);else td.textContent=v??'—';tr.append(td);}return tr;}
function clearCards(){cards=[];cardCursor=null;cardsReady=false;cardsProductId=null;chosen=null;renderCards();}
function validCard(c,productId){
 const quantity=q=>typeof q==='string'&&/^\d{1,13}(?:\.\d{1,3})?$/.test(q)&&Number(q)>0;
 if(!positiveId(c?.id)||c.output_product_id!==productId||!positiveId(c.version)||!['published','retired'].includes(c.status)||!units[c.base_unit]||!quantity(c.output_quantity)||typeof c.name!=='string'||typeof c.sku!=='string'||!Array.isArray(c.ingredients)||!c.ingredients.length)return false;
 const ids=new Set();return c.ingredients.every(l=>{if(!positiveId(l?.product_id)||l.product_id===productId||ids.has(l.product_id)||!units[l.base_unit]||!quantity(l.quantity)||typeof l.name!=='string'||typeof l.sku!=='string')return false;ids.add(l.product_id);return true;});
}
async function loadCards(reset=true,select=null){
 const productId=pid(),preferred=select??chosen??(runDraftProductId===productId?runDraftCardId:null);
 if(reset)clearCards();
 if(!productId)return;
 if(!catalogReady||!prod(productId)||selectedProductId!==productId||(!reset&&!confirmedProduct()))throw new Error('Контекст товара не подтверждён. Нажмите «Обновить».');
 const old=reset?[]:[...cards],cursor=reset?null:cardCursor;if(!reset&&!cursor)return;
 const d=await api('/api/production/cards?product_id='+productId+(cursor?'&before_id='+cursor:''));
 if(pid()!==productId||selectedProductId!==productId||!Array.isArray(d?.cards)||d.cards.some(c=>!validCard(c,productId))||(d.next_before_id!==null&&(!positiveId(d.next_before_id)||!d.cards.length||d.next_before_id!==d.cards[d.cards.length-1].id)))throw new Error('Ответ не соответствует выбранному товару. Нажмите «Обновить».');
 const all=[...old,...d.cards],ids=new Set(all.map(c=>c.id)),versions=new Set(all.map(c=>c.version)),published=all.filter(c=>c.status==='published');
 if(ids.size!==all.length||versions.size!==all.length||published.length>1||(published[0]?.id??null)!==prod(productId).published_card_id||all.some((c,i)=>i>0&&c.id>=all[i-1].id))throw new Error('Список версий или действующая карта изменились. Нажмите «Обновить».');
 const draftCard=all.find(c=>c.id===runDraftCardId&&c.output_product_id===runDraftProductId);if(draftCard&&runDraftSignature!==cardSignature(draftCard))throw new Error('Состав прежней версии не подтверждён. Нажмите «Обновить».');
 cards=all;cardCursor=d.next_before_id;cardsReady=true;cardsProductId=productId;
 chosen=preferred&&cards.some(c=>c.id===preferred)?preferred:(runDraftProductId===productId&&runDraftCardId?null:(published[0]||cards[0])?.id||null);renderCards();
 if(manager&&editing&&editing.productId===productId&&!editReady())$('error').textContent='Действующая версия изменилась. Черновик сохранён, но для утверждения выберите актуальную карту и начните новую версию.';
}
function hasRunDraft(){return manager&&runDraftCardId&&[...$('actualIngredients').querySelectorAll('input'),$('actualOutput'),$('runReason'),$('expiry')].some(x=>x.value);}
function resetRunDraft(){if(!manager)return;runDraftCardId=runDraftProductId=runDraftSignature=null;$('actualIngredients').replaceChildren();$('batchCount').value=1;$('actualOutput').value='';$('expiry').value='';$('runReason').value='';$('runCard').textContent='';}
function chooseCard(c){
 if(busy||pending||!confirmedProduct()||c.output_product_id!==pid()||!cards.includes(c))return;
 if(editing&&!confirm('Отменить несохранённую версию?'))return;
 if(runDraftCardId!==c.id&&hasRunDraft()&&!confirm('Отменить введённый факт выпуска прежней версии?'))return;
 if(runDraftCardId!==c.id)resetRunDraft();editing=false;if(manager)$('cardForm').hidden=true;chosen=c.id;renderCards();
}
function renderCards(){
 const n=$('versions');n.replaceChildren();if(confirmedProduct())for(const c of cards){const b=button('Версия '+c.version+' · '+(c.status==='published'?'Действует':'Архив'),()=>chooseCard(c),'version'+(c.status==='published'?' active':''));b.setAttribute('aria-pressed',String(c.id===chosen));n.append(b);}
 $('moreCards').hidden=!confirmedProduct()||!cardCursor;
 if(!cards.length)n.append(el('p',!pid()?'Выберите товар.':confirmedProduct()?'У выбранного товара нет техкарты.':'Список версий выбранного товара не подтверждён. Нажмите «Обновить».','small'));
 renderCard();
}
function renderCard(){
 const n=$('cardDetail'),c=card();n.replaceChildren();if(c){n.append(el('h3',c.name+' · версия '+c.version),el('p','Выход за замес: '+c.output_quantity+' '+units[c.base_unit]),el('p','Утвердил: '+c.published_by+' · '+date(c.published_at),'small'),el('p','Основание: '+c.reason,'small'));if(c.retired_at)n.append(el('p','Снял: '+c.retired_by+' · '+date(c.retired_at)+' · '+c.retired_reason,'small'));const list=el('ul');for(const l of c.ingredients)list.append(el('li',l.name+' — '+l.quantity+' '+units[l.base_unit]));n.append(list);if(c.instructions)n.append(el('p',c.instructions,'pre'));if(manager&&activeCard()===c){const b=button('Снять с действия',()=>{if(busy||pending||activeCard()!==c)return;const reason=prompt('Причина снятия техкарты с действия:');if(reason&&confirm('Снять действующую техкарту? История сохранится.'))submit('/api/production/cards/'+c.id+'/retire',{reason});},'danger');b.id='retireCard';n.append(b);}}
 if(manager){const ready=activeCard();$('runForm').hidden=!ready;$('runEmpty').hidden=!!ready;$('runEmpty').textContent=confirmedProduct()?'Выберите действующую техкарту. Для проведённого выпуска потребуется фактическое количество каждого ингредиента.':'Техкарта выбранного товара не подтверждена. Обновите список версий.';
    if(ready){$('runCard').textContent=ready.name+' · версия '+ready.version;$('yieldUnit').textContent='('+units[ready.base_unit]+')';if(runDraftCardId!==ready.id||runDraftProductId!==pid()){resetRunDraft();runDraftCardId=ready.id;runDraftProductId=pid();runDraftSignature=cardSignature(ready);$('runCard').textContent=ready.name+' · версия '+ready.version;renderActual();}else updateNorms();}
 }renderPending();
}
function currentNorms(){const n=Number($('batchCount').value);if(!Number.isInteger(n)||n<1||n>1000)return null;return n;}
function renderActual(){const c=card(),n=$('actualIngredients');if(!c)return;n.replaceChildren();for(const l of c.ingredients){const box=el('div',null,'line actual'),info=el('div');info.append(el('strong',l.sku+' · '+l.name),el('p','', 'small'));const field=el('label','Факт, '+units[l.base_unit]),input=el('input');input.required=true;input.inputMode='decimal';input.maxLength=24;input.dataset.productId=l.product_id;field.append(input);box.append(info,field);n.append(box);}updateNorms();}
function updateNorms(){const n=currentNorms(),c=card();if(!c)return;$('standardYield').textContent=n?'Плановый выход: '+multiply(c.output_quantity,n)+' '+units[c.base_unit]:'Количество замесов: 1–1000';[...$('actualIngredients').children].forEach((box,i)=>box.querySelector('p').textContent=n?'Норма: '+multiply(c.ingredients[i].quantity,n)+' '+units[c.ingredients[i].base_unit]:'—');}
function startCard(){const p=confirmedProduct(),c=card();if(!p?.active||pending||busy)return;if(editing&&!confirm('Отменить несохранённую версию?'))return;editing={productId:p.id,expectedPublishedId:p.published_card_id};$('cardForm').hidden=false;$('outputUnit').textContent='('+units[p.base_unit]+')';$('standardOutput').value=c?.output_quantity||'';$('instructions').value=c?.instructions||'';$('cardReason').value='';lineValues=(c?.ingredients||[]).map(l=>({product_id:l.product_id,quantity:l.quantity}));if(!lineValues.length)lineValues=[{product_id:null,quantity:''}];renderLines();renderPending();}
function renderLines(){const n=$('cardIngredients');n.replaceChildren();lineValues.forEach((value,i)=>{const box=el('div',null,'line'),pfield=el('label','Сырьё'),select=el('select');select.required=true;options(select,catalog.products.filter(p=>p.id!==pid()&&(p.active||p.id===value.product_id)),'Выберите товар',value.product_id,label);pfield.append(select);const qfield=el('label','Норма, '+(units[prod(value.product_id)?.base_unit]||'—')),input=el('input');input.required=true;input.inputMode='decimal';input.maxLength=24;input.value=value.quantity||'';qfield.append(input);select.onchange=()=>{value.product_id=Number(select.value)||null;value.quantity='';renderLines();};input.oninput=()=>value.quantity=input.value;box.append(pfield,qfield,button('Удалить',()=>{lineValues.splice(i,1);renderLines();},'danger'));n.append(box);});}
function renderRuns(){const n=$('runs');n.replaceChildren(...runs.map(r=>row([date(r.created_at)+' · '+r.number,r.sku+' · '+r.name,r.batch_code+' · '+r.expires_on,r.planned_output+' / '+r.actual_output+' '+units[r.unit],r.actual_cost_kopecks==null?'Неизвестна (известная часть сырья: '+money(r.known_input_cost_kopecks)+')':money(r.actual_cost_kopecks),button('Подробнее',()=>run(()=>openRun(r.id,r)))])));if(!runs.length)n.append(row(['Нет выпусков','—','—','—','—','—']));$('moreRuns').hidden=!runCursor;}
async function loadRuns(reset=true){const d=await api('/api/production/runs'+(!reset&&runCursor?'?before_id='+runCursor:''));runs=reset?d.runs:[...runs,...d.runs];runCursor=d.next_before_id;renderRuns();}
async function openRun(id,expected){const n=$('runDetail');n.replaceChildren(el('p','Сведения о выбранном выпуске не подтверждены.','small'));const {run:r}=await api('/api/production/runs/'+id);if(!r||r.id!==id||!positiveId(r.document_id)||!positiveId(r.card_id)||!expected||r.document_id!==expected.document_id||r.card_id!==expected.card_id||!Array.isArray(r.ingredients))throw new Error('Ответ не соответствует выбранному выпуску. Повторите открытие.');n.replaceChildren(el('h3',r.number+' · '+r.name),el('p','Партия '+r.batch_code+' · произведено '+r.manufactured_on+' · годен до '+r.expires_on+' · '+r.actor),el('p','Склад сырья: '+r.from_warehouse+' → склад выпуска: '+r.to_warehouse),el('p','Выход план '+r.planned_output+', факт '+r.actual_output+', отклонение '+r.output_variance+' '+units[r.unit]),el('p','Себестоимость сырья: '+money(r.actual_cost_kopecks)+(r.actual_cost_kopecks==null?' · известная часть '+money(r.known_input_cost_kopecks):'')),el('p','За '+units[r.unit]+': '+(r.unit_cost_display===null?'неизвестно':r.unit_cost_display.replace('.',',')+' ₽ (округлено, справочно)'),'small'),el('p','Причина: '+r.reason,'small'));const link=el('a','Открыть складской документ и движение партий →');link.href='/stock?document_id='+r.document_id;n.append(link);const scroll=el('div',null,'scroll'),table=el('table');table.append(row(['Ингредиент','Норма','Факт','Отклонение','Стоимость расхода']));for(const l of r.ingredients)table.append(row([l.sku+' · '+l.name,l.planned+' '+units[l.unit],l.actual+' '+units[l.unit],l.variance+' '+units[l.unit],money(l.actual_cost_kopecks)]));scroll.append(table);n.append(scroll);}
async function refresh(reset,select=null,productId=null){
 const prev=pid(),preferred=select??chosen;catalogReady=false;clearCards();await loadCatalog();
 // The persisted UI context is not authority for the already durable replay.
 // Legacy pending requests can recover the product from the current card.
 const product=prod(productId)||catalog.products.find(x=>select&&x.published_card_id===select)||prod(prev);
 $('productSelect').value=product?String(product.id):'';selectedProductId=pid();
 if(manager&&editing&&editing.productId!==selectedProductId){$('cardForm').hidden=true;}
 await loadCards(reset,preferred);await loadRuns(reset);
}
$('productSelect').onchange=()=>{
 const next=pid();if(busy||pending){$('productSelect').value=selectedProductId||'';return;}
 if(next!==selectedProductId&&(editing||hasRunDraft())&&!confirm('Отменить несохранённую версию или введённый факт прежнего товара?')){$('productSelect').value=selectedProductId||'';return;}
 if(next!==selectedProductId){editing=false;if(manager){$('cardForm').hidden=true;resetRunDraft();}}
 selectedProductId=next;chosen=null;clearCards();run(()=>loadCards(true));
};$('refresh').onclick=()=>run(()=>refresh(true));$('moreCards').onclick=()=>run(()=>loadCards(false));$('reloadRuns').onclick=()=>run(()=>loadRuns(true));$('moreRuns').onclick=()=>run(()=>loadRuns(false));
if(manager){
 $('newCard').onclick=startCard;$('cancelCard').onclick=()=>{if(pending||busy)return;editing=false;$('cardForm').hidden=true;renderPending();};$('addIngredient').onclick=()=>{if(lineValues.length<100){lineValues.push({product_id:null,quantity:''});renderLines();}};
 $('cardForm').onsubmit=e=>{e.preventDefault();try{const p=confirmedProduct();if(!p||!editReady())throw new Error('Товар или действующая версия не подтверждены. Обновите данные и проверьте черновик.');const data={output_product_id:p.id,expected_published_id:editing.expectedPublishedId,output_quantity:canonical($('standardOutput').value),instructions:$('instructions').value,reason:$('cardReason').value,ingredients:lineValues.map(l=>({product_id:l.product_id,quantity:canonical(l.quantity)}))};if(confirm('Утвердить новую неизменяемую версию?'))submit('/api/production/cards',data);}catch(e){$('error').textContent=e.message;}};
 $('batchCount').oninput=updateNorms;$('useNorms').onclick=()=>{const n=currentNorms(),c=runReady();if(!n||!c||pending||busy)return;if([...$('actualIngredients').querySelectorAll('input'),$('actualOutput')].some(x=>x.value)&&!confirm('Заменить введённый факт нормативами?'))return;$('actualOutput').value=multiply(c.output_quantity,n);[...$('actualIngredients').querySelectorAll('input')].forEach((x,i)=>x.value=multiply(c.ingredients[i].quantity,n));};
 $('runForm').onsubmit=e=>{e.preventDefault();try{const c=runReady(),n=currentNorms(),inputs=[...$('actualIngredients').querySelectorAll('input')];if(!c||!n||inputs.length!==c.ingredients.length||inputs.some((x,i)=>Number(x.dataset.productId)!==c.ingredients[i].product_id))throw new Error('Выберите подтверждённую действующую техкарту и количество замесов');const data={from_warehouse_id:Number($('source').value),to_warehouse_id:Number($('destination').value),batch_count:n,actual_output:canonical($('actualOutput').value),expires_on:$('expiry').value,reason:$('runReason').value,ingredients:[...$('actualIngredients').querySelectorAll('input')].map(x=>({product_id:Number(x.dataset.productId),quantity:canonical(x.value)}))};if(confirm('Провести списание сырья и выпуск '+data.actual_output+' '+units[c.base_unit]+'? Документ станет неизменяемым.'))submit('/api/production/cards/'+c.id+'/post',data);}catch(e){$('error').textContent=e.message;}};
}
renderPending();run(()=>refresh(true,null,pending?.productId??pending?.body?.output_product_id));
