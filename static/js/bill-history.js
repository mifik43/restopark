'use strict';
const $=id=>document.getElementById(id);
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=String(text);if(cls)n.className=cls;return n;};
const fmt=n=>new Intl.NumberFormat('ru-RU',{style:'currency',currency:'RUB'}).format(Number(n)||0);
const names={transfer:'Перенос стола',split:'Разделение заказа',discount:'Скидка',cancel:'Отмена позиции'};
let cursor=null,busy=false,seen=new Set();
function record(op){
 const a=el('article',null,'record');a.append(el('h2',names[op.type]||op.type),el('p',new Date(op.created_at).toLocaleString('ru-RU')+' · '+(op.actor||'Сотрудник')+' · Счёт №'+op.visit_id+(op.order_id?' · Заказ (ID) '+op.order_id:''),'meta'),el('p','Причина: '+op.reason));const d=op.detail||{};
 if(op.type==='transfer')a.append(el('p',[d.from_room,d.from_table].filter(Boolean).join(' · ')+' → '+[d.to_room,d.to_table].filter(Boolean).join(' · ')));
 if(op.type==='split'){a.append(el('p','Исходный заказ '+fmt(d.old_total)+' → '+fmt(d.new_parent_total)+'; новый (ID) '+d.new_order_id+' — '+fmt(d.new_order_total)));for(const l of d.lines||[])a.append(el('p',l.name+' × '+l.quantity,'meta'));}
 if(op.type==='cancel')a.append(el('p',(d.name||'Позиция')+' × '+d.quantity+'; итог '+fmt(d.old_total)+' → '+fmt(d.new_total)));
 if(op.type==='discount')a.append(el('p','Скидка '+fmt(d.old_discount)+' → '+fmt(d.new_discount)+'; итог '+fmt(d.old_total)+' → '+fmt(d.new_total)));
 return a;
}
async function load(reset=false){
 if(busy)return;busy=true;$('refresh').disabled=true;$('more').disabled=true;$('error').textContent='';
 try{const before=reset?null:cursor;const res=await fetch('/api/pos/operations'+(before?'?before_id='+encodeURIComponent(before):''),{cache:'no-store'});const d=await res.json().catch(()=>({}));if(!res.ok)throw new Error(d.error||'Ошибка сервера '+res.status);if(!Array.isArray(d.operations))throw new Error('Некорректный ответ');
 if(reset){$('records').replaceChildren();seen=new Set();}for(const op of d.operations){if(seen.has(op.id))continue;seen.add(op.id);$('records').append(record(op));}
 cursor=Number.isSafeInteger(d.next_before_id)?d.next_before_id:null;$('more').hidden=!cursor;$('status').textContent=seen.size?'Показано записей: '+seen.size:'Операций пока нет.';
 }catch(e){$('error').textContent=e instanceof TypeError?'Нет связи с сервером.':e.message;}finally{busy=false;$('refresh').disabled=false;$('more').disabled=false;}
}
$('refresh').onclick=()=>load(true);$('more').onclick=()=>load();load(true);
