'use strict';
const $=id=>document.getElementById(id);
const configure=['admin','manager'].includes(document.body.dataset.role);
const headers={'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]').content};
let data={stations:[],items:[]}, busy=false;
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=String(text);if(cls)n.className=cls;return n;};
const btn=(text,action,cls)=>{const b=el('button',text,cls);b.type='button';b.onclick=action;return b;};
function field(text,type='text',value=''){const l=el('label',text),i=el('input');i.type=type;if(type==='checkbox')i.checked=Boolean(value);else i.value=value;l.append(i);return [l,i];}
async function api(url,body){const res=await fetch(url,body===undefined?{cache:'no-store'}:{method:'POST',headers,body:JSON.stringify(body)});const result=await res.json().catch(()=>({}));if(!res.ok)throw new Error(result.error||'Ошибка сервера '+res.status);return result;}
async function load(){data=await api('/api/kds/catalog');render();}
async function run(action){if(busy)return;busy=true;$('error').textContent='';$('message').textContent='';
 const disabled=[...document.querySelectorAll('button,input,select')].filter(n=>!n.disabled);disabled.forEach(n=>n.disabled=true);
 try{await action();$('message').textContent='Сохранено.';await load();}catch(e){$('error').textContent=e instanceof TypeError?'Нет связи с сервером.':e.message;}finally{disabled.forEach(n=>n.disabled=false);busy=false;}}
function stationEditor(s){const row=el('div',null,'row');const [l,name]=field('Название','text',s.name);const [a,active]=field('Активна','checkbox',s.active);row.append(l,a,btn('Сохранить',()=>run(()=>api('/api/kds/stations/'+s.id,{name:name.value.trim(),active:active.checked}))));return row;}
function editor(item){
 const outer=el('div'),groupsEl=el('div');const groupRows=[];
 function group(g={}){
  const block=el('div',null,'group'), row=el('div',null,'row'),opts=el('div');
  const [nl,name]=field('Группа','text',g.name||''),[ml,min]=field('Мин.','number',g.min_select??0),[xl,max]=field('Макс.','number',g.max_select??1);
  min.min=0;max.min=0;max.max=24;const optionRows=[];const record={name,min,max,optionRows};groupRows.push(record);
  function opt(o={}){const r=el('div',null,'row option');const [nl,n]=field('Вариант','text',o.name||''),[pl,p]=field('Доплата ₽','number',o.price_delta??0),[al,a]=field('Активен','checkbox',o.active??true);
   p.min=0;p.max=1000000;const item={n,p,a};optionRows.push(item);r.append(nl,pl,al,btn('Удалить',()=>{optionRows.splice(optionRows.indexOf(item),1);r.remove();}));opts.append(r);}
  row.append(nl,ml,xl,btn('Удалить группу',()=>{groupRows.splice(groupRows.indexOf(record),1);block.remove();}));block.append(row,opts,btn('Добавить вариант',()=>opt()));(g.options||[]).forEach(opt);groupsEl.append(block);}
 (item.modifier_groups||[]).forEach(group);
 outer.append(el('h3','Модификаторы'),el('p','Мин. 0 — необязательная группа. Доплата указывается за одну порцию. Сохранение заменяет набор вариантов.','muted'),groupsEl,btn('Добавить группу',()=>group()),btn('Сохранить модификаторы',()=>run(async()=>{
  const groups=groupRows.map(g=>({name:g.name.value.trim(),min_select:Number(g.min.value),max_select:Number(g.max.value),options:g.optionRows.map(o=>({name:o.n.value.trim(),price_delta:Number(o.p.value),active:o.a.checked}))}));
  if(groups.some(g=>!g.name||!Number.isInteger(g.min_select)||!Number.isInteger(g.max_select)||g.min_select<0||g.max_select<0||g.max_select>24||g.max_select<g.min_select||!g.options.length||g.options.some(o=>!o.name||!Number.isInteger(o.price_delta)||o.price_delta<0||o.price_delta>1000000)))throw new Error('Проверьте названия, допустимое количество и доплаты.');
  if(!confirm('Сохранить изменения модификаторов? Уже оформленные заказы не изменятся.'))return;
  await api('/api/kds/menu/'+item.id+'/modifiers',{groups,catalog_revision:item.catalog_revision});
 }),'primary'));return outer;
}
function itemCard(i){const card=el('article');card.append(el('h3',i.name+' · '+i.price+' ₽'),el('p',i.published===false?'Не опубликовано':i.stop_listed?'В стоп-листе':'Доступно','muted'));
 const toggle=btn(i.stop_listed?'Вернуть в меню':'В стоп-лист',()=>run(()=>api('/api/kds/menu/'+i.id+'/availability',{is_available:Boolean(i.stop_listed),catalog_revision:i.catalog_revision})));toggle.disabled=i.published===false;card.append(toggle);
 if(configure){const row=el('div',null,'row'),select=el('select');select.setAttribute('aria-label','Станция блюда '+i.name);select.append(new Option('Без станции',''));data.stations.forEach(s=>{if(s.active||s.id===i.station_id)select.append(new Option(s.name,s.id));});select.value=i.station_id??'';row.append(select,btn('Назначить станцию',()=>run(()=>api('/api/kds/menu/'+i.id+'/station',{station_id:select.value?Number(select.value):null,catalog_revision:i.catalog_revision}))));card.append(row);
 const details=el('details');details.append(el('summary','Настроить модификаторы'),editor(i));card.append(details);}
 return card;}
function filterItems(){const q=$('search').value.toLocaleLowerCase('ru');for(const card of $('items').children)card.hidden=!card.dataset.name.includes(q);}
function render(){if(configure)$('stations').replaceChildren(...data.stations.map(stationEditor));$('items').replaceChildren(...data.items.map(i=>{const card=itemCard(i);card.dataset.name=i.name.toLocaleLowerCase('ru');return card;}));filterItems();}
$('search').oninput=filterItems;
if(configure)$('newStation').onsubmit=e=>{e.preventDefault();run(async()=>{await api('/api/kds/stations',{name:$('stationName').value.trim()});$('stationName').value='';});};
load().catch(e=>$('error').textContent=e.message);
