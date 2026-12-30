'use strict';
(() => {
const $=id=>document.getElementById(id), csrf=document.querySelector('meta[name="csrf-token"]').content;
const label={booked:'Ожидаются',arrived:'Гости прибыли',seated:'За столом',completed:'Завершено',cancelled:'Отменено',no_show:'Неявка'};
const eventLabel={created:'Создана',edited:'Изменена',arrived:'Прибытие',seated:'Посадка',cancelled:'Отмена',no_show:'Неявка'};
let bookings=[],tables=[],page=1,now=null,edited=null,busy=false,pending=null,calendarScope=null,calendarMore=false,draftTouched=false;
const initialTable=new URLSearchParams(location.search).get('table_id');let initialFilter=initialTable&&/^\d+$/.test(initialTable)?initialTable:null;
const n=(tag,text,cls)=>{const x=document.createElement(tag);if(text!=null)x.textContent=String(text);if(cls)x.className=cls;return x;};
function button(text,fn,cls){const x=n('button',text,cls);x.type='button';x.onclick=fn;return x;}
function uuid(){const b=crypto.getRandomValues(new Uint8Array(16));b[6]=b[6]&15|64;b[8]=b[8]&63|128;const h=Array.from(b,v=>v.toString(16).padStart(2,'0')).join('');return [h.slice(0,8),h.slice(8,12),h.slice(12,16),h.slice(16,20),h.slice(20)].join('-');}
async function api(url,body,key){const opt={cache:'no-store'};if(body!==undefined){opt.method='POST';opt.headers={'Content-Type':'application/json','X-CSRFToken':csrf};if(key)opt.headers['Idempotency-Key']=key;opt.body=JSON.stringify(body);}const r=await fetch(url,opt),d=await r.json().catch(()=>({}));if(!r.ok){const e=new Error(d.error||'Ошибка сервера ('+r.status+')');e.status=r.status;throw e;}return d;}
function currentScope(){return {day:$('day').value,state:$('state').value,tableId:initialFilter||$('tableFilter').value,page};}
function calendarCurrent(){return calendarScope!==null&&calendarScope===ReservationCalendar.signature(currentScope());}
function calendarControls(){
 for(const field of ['day','state','tableFilter','today'])$(field).disabled=busy;
 for(const field of ['prevDay','nextDay','refresh'])$(field).disabled=busy||!$('day').value;
 $('prevPage').disabled=busy||!calendarCurrent()||page<=1;
 $('nextPage').disabled=busy||!calendarCurrent()||!calendarMore;
 $('reservations').setAttribute('aria-busy',String(busy));
 for(const b of $('reservations').querySelectorAll('[data-calendar-allowed]'))b.disabled=busy||!calendarCurrent()||b.dataset.calendarAllowed!=='1';
}
function invalidateCalendar(message){calendarScope=null;calendarMore=false;bookings=[];$('reservations').replaceChildren(n('p',message,'muted'));$('pageNumber').textContent='Страница '+page+' · не подтверждена';calendarControls();}
function currentBooking(row){
 if(!busy&&calendarCurrent()&&bookings.includes(row))return true;
 $('error').textContent='Расписание изменилось или ещё не подтверждено. Обновите список и выберите бронь заново.';return false;
}
function selectOptions(select,items,first='Выберите стол'){const old=select.value;select.replaceChildren(new Option(first,''));for(const t of items)select.append(new Option(`${t.room} / ${t.label} · ${t.seats} мест${t.occupied?' · занят сейчас':''}`,t.id));if([...select.options].some(o=>o.value===old))select.value=old;}
function hint(){const t=tables.find(x=>String(x.id)===$('tableId').value);$('tableHint').textContent=t?`${t.seats} мест${t.occupied?' · сейчас открыт счёт; это не мешает запланировать будущую посадку':''}`:'';$('partySize').max=30;}
function localShift(value,minutes){const [date,time]=value.split('T');const [y,m,d]=date.split('-').map(Number),[h,mi]=time.split(':').map(Number);const x=new Date(Date.UTC(y,m-1,d,h,mi+minutes));return x.toISOString().slice(0,16);}
function defaults(){if(!$('day').value)return;const start=now&&now.startsWith($('day').value)?localShift(now,15):$('day').value+'T18:00';$('startsAt').value=start;$('endsAt').value=localShift(start,120);}
function hasDraft(){return Boolean(draftTouched||edited||pending);}
function draftContext(){
 const formDay=$('startsAt').value.slice(0,10),calendarDay=$('day').value,notice=$('draftContext');
 const differing=hasDraft()&&formDay&&formDay!==calendarDay;
 notice.hidden=!differing;
 notice.textContent=differing?`Дата брони: ${formDay}. Расписание: ${calendarDay||'дата не выбрана'}. Поля сохранены; для переноса брони измените «Начало».`:'';
}
function markDraft(){draftTouched=true;draftContext();}
let lookupGeneration=0;
function clearAvailability(){lookupGeneration++;$('availabilityResults').replaceChildren();$('availabilityMessage').textContent='Подберите столы заново после изменения времени или числа гостей. Перед сохранением доступность проверяется автоматически.';}
async function lookupTables(){
 const generation=++lookupGeneration;const params=new URLSearchParams({party_size:$('partySize').value,starts_at:$('startsAt').value,ends_at:$('endsAt').value});
 if(edited){params.set('reservation_id',String(edited.id));params.set('revision',String(edited.revision));}
 $('availabilityResults').replaceChildren();$('availabilityMessage').textContent='Проверяем расписание…';
 try{const d=await api('/api/pos/reservations/availability?'+params);if(generation!==lookupGeneration)return;
 const states={available:'Свободен для брони',occupied_future:'Открыт счёт сейчас; будущая бронь допустима, освобождение не гарантируется',current_slot:'Текущая бронь; стол сейчас занят',reserved:'Пересекается с другой бронью',occupied:'Сейчас открыт счёт'};
 $('availabilityMessage').textContent=`Подходящих: ${d.available_count} из ${d.tables.length}${d.more?' (показано не более 1000 столов)':''}. Снимок на ${d.checked_at.replace('T',' ')}. При сохранении проверим заново.`;
 if(!d.tables.length)$('availabilityResults').append(n('p','Нет активных столов нужной вместимости.','muted'));
 for(const t of d.tables){const row=n('div',null,'availability-row');row.dataset.available=String(t.selectable);row.dataset.state=t.state;const info=n('p',`${t.room} / ${t.label} · ${t.seats} мест`);info.append(n('small',states[t.state]));row.append(info);
 if(t.selectable)row.append(button('Выбрать',()=>{if(generation!==lookupGeneration)return;const select=$('tableId');if(![...select.options].some(o=>o.value===String(t.id)))select.append(new Option(`${t.room} / ${t.label} · ${t.seats} мест`,t.id));if(!tables.some(x=>x.id===t.id))tables.push({...t,occupied:t.state!=='available'});select.value=String(t.id);markDraft();hint();$('availabilityMessage').textContent=`Выбран стол ${t.label}. Доступность проверится при сохранении.`;}));
 $('availabilityResults').append(row);}
 }catch(err){if(generation===lookupGeneration)$('availabilityMessage').textContent=err.message;}
}
function reset(force=false){if(pending&&!force&&!confirm('Ответ на создание брони не подтверждён. Сначала проверьте расписание. Сбросить форму?'))return;pending=null;edited=null;draftTouched=false;clearAvailability();$('bookingForm').reset();$('formTitle').textContent='Новая бронь';$('submitBooking').textContent='Создать бронь';$('formError').textContent='';defaults();hint();draftContext();}
async function run(fn,form=false){if(busy)return;busy=true;calendarControls();const e=form?$('formError'):$('error');e.textContent='';$('submitBooking').disabled=true;try{await fn();}catch(err){e.textContent=err instanceof TypeError?'Нет связи. Проверьте расписание и повторите без изменения данных.':err.message;}finally{busy=false;$('submitBooking').disabled=false;calendarControls();}}
function showEdit(r){if(!currentBooking(r))return;if(pending){$('error').textContent='Сначала завершите повтор создания или сбросьте форму.';return;}edited=r;clearAvailability();$('formTitle').textContent='Редактирование брони №'+r.id;$('submitBooking').textContent='Сохранить изменения';$('tableId').value=String(r.table_id);$('partySize').value=r.party_size;$('startsAt').value=r.starts_at;$('endsAt').value=r.ends_at;$('guestName').value=r.guest_name;$('phone').value=r.phone||'';$('note').value=r.note||'';hint();draftContext();$('formError').textContent='';$('formTitle').scrollIntoView({block:'start'});}
function action(r,kind){if(!currentBooking(r))return;run(async()=>{if(['cancelled','no_show'].includes(kind)&&!confirm(kind==='cancelled'?'Отменить эту бронь?':'Отметить неявку и освободить интервал?'))return;const d=await api('/api/pos/reservations/'+r.id+'/'+kind,{revision:r.revision});if(kind==='seat'){if(!Number.isSafeInteger(d.visit_id))throw new Error('Счёт не найден. Обновите список.');location.assign('/pos?visit_id='+d.visit_id);return;}$('message').textContent='Бронь обновлена.';if(edited?.id===r.id)reset(true);await load();});}
function render(){const root=$('reservations');root.replaceChildren();if(!bookings.length)root.append(n('p','На выбранный день нет бронирований.','muted'));for(const r of bookings){const box=n('article',null,'booking');box.dataset.state=r.status;const title=n('h3',`${r.starts_at.slice(11)} – ${r.ends_at.slice(0,10)===r.starts_at.slice(0,10)?r.ends_at.slice(11):r.ends_at.replace('T',' ')} · ${r.guest_name}`);title.append(n('span',label[r.status]||r.status,'badge'));box.append(title,n('p',`${r.room} / ${r.table} · ${r.party_size} гостей · №${r.id}`));if(r.phone)box.append(n('p','Телефон: '+r.phone,'muted'));if(r.note)box.append(n('p','Примечание: '+r.note,'muted'));if(['booked','arrived'].includes(r.status)){if(r.occupied)box.append(n('p','Сейчас стол занят. Посадка после закрытия счёта или переноса брони.','warning'));else if(r.earlier_hold)box.append(n('p','Предыдущая бронь ещё действует. Посадка после её окончания или переноса.','warning'));const controls=n('div',null,'toolbar');const inWindow=now&&now>=localShift(r.starts_at,-15)&&now<r.ends_at;if(r.status==='booked'){const arrived=button('Гости прибыли',()=>action(r,'arrived'));arrived.disabled=!inWindow;controls.append(arrived);}const seat=button('Посадить и открыть счёт',()=>action(r,'seat'),'primary');seat.disabled=!r.can_seat;controls.append(seat,button('Изменить',()=>showEdit(r)),button('Отменить',()=>action(r,'cancelled'),'danger'));if(r.can_no_show)controls.append(button('Неявка',()=>action(r,'no_show')));for(const b of controls.querySelectorAll('button'))b.dataset.calendarAllowed=b.disabled?'0':'1';box.append(controls);}if(r.status==='seated'&&r.visit_id){const link=n('a','Открыть счёт №'+r.visit_id);link.href='/pos?visit_id='+r.visit_id;box.append(link);}const history=n('details'),summary=n('summary','История действий'),body=n('div');history.append(summary,body);history.ontoggle=async()=>{if(!history.open||body.childNodes.length)return;try{const d=await api('/api/pos/reservations/'+r.id+'/history');for(const e of d.events)body.append(n('p',`${e.at.replace('T',' ')} · ${eventLabel[e.action]||e.action} · ${e.actor} · стол №${e.table_id}, гостей: ${e.party_size}`,'history-row'));if(!d.events.length)body.append(n('p','История пуста.','muted'));if(d.more)body.append(n('p','Показаны последние 100 событий.','muted'));}catch(e){body.append(n('p',e.message,'error'));}};box.append(history);root.append(box);}}
async function load(){
 const scope=currentScope();if(!scope.day){invalidateCalendar('Выберите дату расписания.');draftContext();return;}
 const signature=ReservationCalendar.signature(scope),params=new URLSearchParams({day:scope.day,state:scope.state,page:String(scope.page)});if(scope.tableId)params.set('table_id',scope.tableId);
 invalidateCalendar('Загружаем расписание выбранного дня…');
 try{
    const data=await api('/api/pos/reservations?'+params);
    if(signature!==ReservationCalendar.signature(currentScope())||!ReservationCalendar.responseMatches(scope,data))throw new Error('Ответ не соответствует выбранному расписанию.');
    bookings=data.reservations;tables=data.tables;now=data.local_now;selectOptions($('tableId'),tables);selectOptions($('tableFilter'),tables,'Все столы');
    // Inactive or truncated tables remain valid historical filters. Never
    // relabel their response as an unfiltered list.
    if(scope.tableId&&!Array.from($('tableFilter').options).some(o=>o.value===scope.tableId))$('tableFilter').append(new Option('Стол №'+scope.tableId+' (вне списка активных)',scope.tableId));
    $('tableFilter').value=scope.tableId;initialFilter=null;
    calendarScope=signature;calendarMore=data.more;hint();render();$('pageNumber').textContent='Страница '+page;calendarControls();
    if(data.table_limit)$('message').textContent='Показаны первые 1000 столов. Уточните настройку зала.';if(!$('startsAt').value&&!hasDraft())defaults();draftContext();
 }catch(error){invalidateCalendar('Не удалось загрузить расписание выбранного дня. Нажмите «Обновить».');throw error;}
}
// Browsing the calendar must not silently retime a table the user is
// already choosing, or overwrite a partially entered reservation.
function selectedDayChanged(){
 if(busy)return;page=1;
 if(!$('day').value){invalidateCalendar('Выберите дату расписания.');draftContext();return;}
 if(!hasDraft()){defaults();clearAvailability();}
 draftContext();run(load);
}
function changeDay(delta){if(busy||!$('day').value)return;const d=new Date($('day').value+'T12:00:00Z');d.setUTCDate(d.getUTCDate()+delta);$('day').value=d.toISOString().slice(0,10);selectedDayChanged();}
$('day').onchange=selectedDayChanged;$('state').onchange=$('tableFilter').onchange=()=>{if(busy)return;page=1;run(load);};$('prevDay').onclick=()=>changeDay(-1);$('nextDay').onclick=()=>changeDay(1);$('today').onclick=()=>{$('day').value=(now||document.body.dataset.day).slice(0,10);$('day').onchange();};$('refresh').onclick=()=>run(load);$('prevPage').onclick=()=>{if(!busy&&calendarCurrent()&&page>1){page--;run(load);}};$('nextPage').onclick=()=>{if(!busy&&calendarCurrent()&&calendarMore){page++;run(load);}};$('tableId').onchange=hint;$('startsAt').onchange=()=>{if($('startsAt').value&&(!$('endsAt').value||$('endsAt').value<=$('startsAt').value))$('endsAt').value=localShift($('startsAt').value,120);};$('resetForm').onclick=()=>reset();$('findTables').onclick=()=>{if(!busy&&!pending)lookupTables();else $('availabilityMessage').textContent='Сначала завершите сохранение или повтор запроса.';};for(const id of ['partySize','startsAt','endsAt'])$(id).addEventListener('input',clearAvailability);
$('bookingForm').addEventListener('input',markDraft);$('bookingForm').addEventListener('change',markDraft);
$('bookingForm').onsubmit=e=>{e.preventDefault();run(async()=>{const body={table_id:Number($('tableId').value),party_size:Number($('partySize').value),starts_at:$('startsAt').value,ends_at:$('endsAt').value,guest_name:$('guestName').value,phone:$('phone').value,note:$('note').value};if(edited){body.revision=edited.revision;await api('/api/pos/reservations/'+edited.id+'/edit',body);}else{const signature=JSON.stringify(body);if(pending&&pending.signature!==signature)throw new Error('Ответ предыдущего запроса не подтверждён. Верните исходные поля или проверьте список и сбросьте форму.');if(!pending)pending={key:uuid(),signature};try{await api('/api/pos/reservations',body,pending.key);}catch(err){if(err.status>=400&&err.status<500)pending=null;else $('submitBooking').textContent='Повторить создание';throw err;}}$('day').value=body.starts_at.slice(0,10);page=1;$('state').value='all';$('tableFilter').value='';initialFilter=null;$('message').textContent='Бронь сохранена.';reset(true);await load();},true);};
run(load);
setInterval(()=>{if(!busy&&$('day').value&&!document.hidden&&!edited&&!pending&&!document.activeElement?.closest('input,select,textarea')&&!document.querySelector('details[open]'))run(load);},20000);
})();
