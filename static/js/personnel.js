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
 let pending=null,busy=false,recoveryUnknown=false,reloading=false;
 const forms=[...document.querySelectorAll('form.mutation')];
 function message(text,error=false){status.textContent=text;status.className=error?'warning':'notice';}
 function controls(){
   retry.hidden=!pending&&!recoveryUnknown;retry.disabled=busy||reloading;
   retry.textContent=recoveryUnknown?'Проверить сохранённую операцию':'Повторить неподтверждённую операцию';
   for(const form of forms)for(const button of form.querySelectorAll('button[type=submit]'))button.disabled=busy||reloading||!!pending||recoveryUnknown;
 }
 function restore(){
   try{
     const raw=sessionStorage.getItem(keyName);
     if(raw===null){pending=null;recoveryUnknown=false;return true;}
     const stored=JSON.parse(raw);
     if(!stored||typeof stored.url!=='string'||!route.test(stored.url)||typeof stored.key!=='string'||!/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(stored.key)||!stored.data||typeof stored.data!=='object'||Array.isArray(stored.data))throw new Error('Pending');
     pending=stored;recoveryUnknown=false;return true;
   }catch(_){recoveryUnknown=true;return false;}
 }
 function checkPending(){
   if(!restore()){message('Не удалось проверить сохранённую операцию. Восстановите доступ к хранилищу браузера и повторите проверку.',true);controls();return false;}
   if(pending)message('Есть неподтверждённая операция. Повторите её с тем же ключом.',true);
   controls();return true;
 }
 function persist(value){return Boolean(window.FinancialPending?.persist(()=>window.sessionStorage,keyName,value));}
 function clearPending(){
   if(!persist(null)){
     message('Ответ получен, но не удалось удалить сохранённый ключ. Восстановите хранилище браузера и повторите тот же запрос.',true);
     return false;
   }
   pending=null;return true;
 }
 async function send(){
   if(busy||reloading||recoveryUnknown||!pending)return;
   busy=true;controls();
   try{
     // Do not POST until this exact request can be recovered after reload.
     if(!persist(pending)){
       message('Запрос не отправлен: не удалось сохранить ключ повтора. Восстановите хранилище браузера и повторите без изменения операции.',true);return;
     }
     const response=await fetch(pending.url,{method:'POST',credentials:'same-origin',cache:'no-store',
       headers:{'Content-Type':'application/json','X-CSRFToken':token,'Idempotency-Key':pending.key},body:JSON.stringify(pending.data)});
     const data=await response.json().catch(()=>({}));
     if(response.ok){
       if(!window.FinancialPending?.personnelReceipt(pending,data)){
         message('Ответ операции не подтверждён. Повторите сохранённый запрос без изменений.',true);return;
       }
       if(clearPending()){reloading=true;location.reload();}
       return;
     }
     // Only a definite API rejection may release the exact key. Session/CSRF,
     // a proxy response, and an ambiguous transport failure preserve it.
     const error=typeof data?.error==='string'?data.error:null;
     if(error&&([404,409,413,422].includes(response.status)||(response.status===400&&!/csrf|сессия|токен|форм.*устар/i.test(error)))){
       if(!clearPending())return;
     }
     message(error||'Результат не подтверждён. Повторите операцию с тем же ключом.',true);
   }catch(_){message('Нет ответа сервера. Повторите сохранённую операцию с тем же ключом.',true);}
   finally{busy=false;controls();}
 }
 checkPending();
 retry.addEventListener('click',()=>{
   if(recoveryUnknown){
     if(!checkPending())return;
     if(!pending){message('Хранилище восстановлено. Можно продолжать работу.');return;}
   }
   send();
 });
 for(const form of forms)form.addEventListener('submit',e=>{
   e.preventDefault();if(busy||reloading||pending||recoveryUnknown||!route.test(form.dataset.action))return;
   // Re-read before creating a new request; a temporarily inaccessible store
   // must not let an older saved operation be overwritten.
   if(!checkPending()||pending)return;
   if(form.dataset.confirm&&!confirm(form.dataset.confirm))return;
   const data=Object.fromEntries(new FormData(form));
   for(const k of ['employee_id','revision'])if(k in data)data[k]=Number(data[k]);
   pending={url:form.dataset.action,data,key:uuid()};send();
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
