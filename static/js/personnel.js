'use strict';
(()=>{
 const actor=document.body.dataset.staffId;
 const token=document.querySelector('meta[name=csrf-token]')?.content;
 const status=document.getElementById('operationStatus');
 const retry=document.getElementById('retryOperation');
 if(!status||!retry||!token)return;
 const keyName='rp-personnel-pending-v1-'+actor;
 const route=/^\/api\/personnel\/shifts(?:\/[1-9]\d{0,9}\/(?:edit|cancel|clock_in|clock_out|supervisor_out))?$/;
 function uuid(){
   const bytes=crypto.getRandomValues(new Uint8Array(16));bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128;
   const h=Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');return [h.slice(0,8),h.slice(8,12),h.slice(12,16),h.slice(16,20),h.slice(20)].join('-');
 }
 let pending=null,busy=false;
 try {
   const stored=JSON.parse(sessionStorage.getItem(keyName)||'null');
   if(stored&&route.test(stored.url)&&/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(stored.key)&&stored.data&&typeof stored.data==='object')pending=stored;
 }catch(_){}
 const forms=[...document.querySelectorAll('form.mutation')];
 function message(text,error=false){status.textContent=text;status.className=error?'warning':'notice';}
 function controls(){
   retry.hidden=!pending;retry.disabled=busy;
   for(const form of forms)for(const button of form.querySelectorAll('button[type=submit]'))button.disabled=busy||!!pending;
 }
 function persist(){try{if(pending)sessionStorage.setItem(keyName,JSON.stringify(pending));else sessionStorage.removeItem(keyName);}catch(_){}controls();}
 async function send(){
   if(busy||!pending)return;
   busy=true;controls();
   try{
     const response=await fetch(pending.url,{method:'POST',credentials:'same-origin',cache:'no-store',
       headers:{'Content-Type':'application/json','X-CSRFToken':token,'Idempotency-Key':pending.key},body:JSON.stringify(pending.data)});
     const data=await response.json().catch(()=>({}));
     if(response.ok){pending=null;persist();location.reload();return;}
     // Session/CSRF failures and uncertain transport leave the assigned UUID
     // intact. Other definite client-side rejection can be corrected.
     if(response.status>=400&&response.status<500&&![401,403,429].includes(response.status)&&
       !(response.status===400&&/csrf|сессия|токен|форм.*устар/i.test(data.error||''))){pending=null;persist();}
     message(data.error||'Результат не подтверждён. Повторите операцию или обновите страницу.',true);
   }catch(_){message('Нет ответа сервера. Повторите сохранённую операцию с тем же ключом.',true);}
   finally{busy=false;controls();}
 }
 if(pending)message('Есть неподтверждённая операция. Повторите её с тем же ключом.',true);
 retry.addEventListener('click',send);controls();
 for(const form of forms)form.addEventListener('submit',e=>{
   e.preventDefault();if(busy||pending||!route.test(form.dataset.action))return;
   if(form.dataset.confirm&&!confirm(form.dataset.confirm))return;
   const data=Object.fromEntries(new FormData(form));
   for(const k of ['employee_id','revision'])if(k in data)data[k]=Number(data[k]);
   pending={url:form.dataset.action,data,key:uuid()};persist();send();
 });
 const types={create:'Назначение',edit:'Изменение плана',cancel:'Отмена',clock_in:'Начало смены',clock_out:'Окончание смены',supervisor_out:'Окончание подтверждено'};
 for(const details of document.querySelectorAll('details.audit')){
   let cursor=null,loaded=false,inFlight=false;
   const list=details.querySelector('.audit-list'),more=details.querySelector('.load-more');
   async function load(append){
     if(inFlight)return;inFlight=true;more.disabled=true;
     try{
       const r=await fetch(details.dataset.auditUrl+(append&&cursor?'?before_id='+cursor:''),{cache:'no-store'});
       const d=await r.json();if(!r.ok)throw new Error(d.error||'Ошибка');
       if(!append)list.replaceChildren();
       for(const entry of d.operations){
         const row=document.createElement('div');row.className='audit-entry';
         const title=document.createElement('strong');title.textContent=(types[entry.action]||entry.action)+' · '+entry.actor;
         const reason=document.createElement('p');reason.textContent=entry.reason;
         const date=document.createElement('p');date.textContent=entry.created_at?new Date(entry.created_at).toISOString().replace('T',' ').slice(0,16)+' UTC':'';
         date.className='small';row.append(title,reason,date);
         for(const [label,snap] of [['До',entry.detail.before],['После',entry.detail.after]])if(snap){
           const text=document.createElement('p');text.className='small';
           const utc=x=>x?new Date(x).toISOString().replace('T',' ').slice(0,16)+' UTC':'—';
           text.textContent=label+': план '+utc(snap.planned_start)+' / '+utc(snap.planned_end)+'; факт '+utc(snap.actual_start)+' / '+utc(snap.actual_end);
           row.append(text);
         }
         list.append(row);
       }
       if(!d.operations.length&&!append)list.textContent='Записей пока нет.';
       cursor=d.next_before_id;more.hidden=!cursor;loaded=true;
     }catch(_){if(!append)list.textContent='Не удалось загрузить журнал. Откройте его повторно.';}
     finally{inFlight=false;more.disabled=false;}
   }
   details.addEventListener('toggle',()=>{if(details.open&&!loaded)load(false)});more.addEventListener('click',()=>load(true));
 }
})();
