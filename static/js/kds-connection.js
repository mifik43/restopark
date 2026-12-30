'use strict';
// Shared kitchen/waiter connection boundary. Never retransmit a mutation
// automatically. Verify the exact item, including orders no longer "active".
(() => {
    const labels={confirmed:'Принят',cooking:'Готовится',ready:'Готов',completed:'Выдан',cancelled:'Отменён'};
    const rank={confirmed:0,cooking:1,ready:2,completed:3};
    async function json(url, options={}) {
        const controller=new AbortController();
        const timer=setTimeout(()=>controller.abort(),options.method==='POST'?20000:12000);
        try {
            const response=await fetch(url,{cache:'no-store',...options,signal:controller.signal});
            if(!response.ok){
                const data=await response.json().catch(()=>({}));
                const error=new Error(typeof data.error==='string'?data.error:
                    response.status===401||response.status===403?'Нет доступа. Войдите в систему сотрудника.':'Ошибка сервера ('+response.status+')');
                error.httpStatus=response.status;throw error;
            }
            return await response.json();
        } catch(error) {
            if(error.name==='AbortError')throw new Error('Время ожидания ответа истекло. Проверьте связь.');
            throw error;
        } finally {clearTimeout(timer);}
    }
    // Passive polling may skip an in-flight read; an explicit refresh (manual,
    // reconnect, or after a mutation) must not disappear. Coalesce any number
    // of requests into one newer read when the current request settles.
    function refreshQueue(read, blocked) {
        let running=false,pending=false;
        async function drain(){
            if(running||blocked())return false;
            running=true;pending=false;
            try{return await read();}
            finally{
                running=false;
                if(pending&&!blocked())void drain();
            }
        }
        return {
            get pending(){return pending;},
            poll:drain,
            request(){pending=true;return drain();}
        };
    }
    function create(refresh) {
        let fresh=false,last=null,pending=null,generation=0;
        const banner=document.getElementById('queueConnection'), feedback=document.getElementById('actionFeedback');
        function present(state,text){
            banner.dataset.state=state;
            if(banner.textContent!==text)banner.textContent=text;
        }
        function disable(){
            document.querySelectorAll('.order-card button').forEach(button=>button.disabled=true);
        }
        function stale(reason='Очередь не подтверждена сервером.'){
            fresh=false;generation++;disable();
            const time=last?' Последняя подтверждённая очередь: '+last+'.':'';
            present('stale',reason+time+' Действия временно недоступны. Обновите очередь.');
        }
        function confirmed(){
            fresh=true;last=new Date().toLocaleTimeString('ru-RU');
            present('fresh','Очередь актуальна · '+last);
        }
        function uncertain(id,itemId,target,error,subject){
            if(error.httpStatus>=400&&error.httpStatus<500)return false;
            pending={id,itemId,target,subject};
            feedback.textContent=subject+': Ответ на изменение статуса не подтверждён. Проверяем состояние на сервере; повтор автоматически не отправляется.';
            stale('Ожидаем подтверждение действия.');
            return true;
        }
        async function reconcile(){
            if(!pending)return;
            const {id,itemId,target,subject}=pending;
            const url='/api/kds/orders/'+encodeURIComponent(id)+(itemId==null?'':'/items/'+encodeURIComponent(itemId))+'/status';
            try{
                const result=await json(url);
                if(result.order_id!==id||result.item_id!==itemId||!Object.hasOwn(labels,result.status))
                    throw new Error('Некорректное подтверждение сервера.');
                if(Object.hasOwn(rank,result.status)&&rank[result.status]>=rank[target]){
                    feedback.textContent=subject+': состояние подтверждено сервером · '+labels[result.status]+'.';
                }else if(result.status==='cancelled'){
                    feedback.textContent=subject+': отмена подтверждена сервером. Действие повторять не нужно.';
                }else{
                    feedback.textContent=subject+': сервер пока показывает статус «'+labels[result.status]+'». Подтверждения действия нет; проверьте актуальную очередь перед повтором.';
                }
                pending=null;
            }catch(error){
                if(error.httpStatus===404){
                    pending=null;
                    feedback.textContent=subject+': позиция или заказ больше не найдены. Проверьте счёт: позиция могла быть перемещена. Повтор не отправлен.';
                    return;
                }
                stale('Не удалось проверить результат действия.');
                throw error;
            }
        }
        document.getElementById('refreshQueue').addEventListener('click',refresh);
        window.addEventListener('offline',()=>stale('Нет подключения к сети.'));
        window.addEventListener('online',refresh);
        return {get fresh(){return fresh;},get generation(){return generation;},stale,confirmed,uncertain,reconcile,clearFeedback(){feedback.textContent='';}};
    }
    // Guest service calls use the existing shared queue in kitchen and POS.
    // Keep them independent of the food queue: a table may call before ordering.
    function helpRequests(headers,{openVisit=false}={}) {
        const container=document.getElementById('helpRequestsContainer'),count=document.getElementById('helpCount');
        const error=document.getElementById('helpError'),feedback=document.getElementById('helpActionError');
        let rows=[],signature=null,fresh=false,resolving=false,generation=0,pending=null;
        const queue=refreshQueue(read,()=>resolving);
        function el(tag,classes,text){const node=document.createElement(tag);node.className=classes;if(text!=null)node.textContent=String(text);return node;}
        function controls(){container.querySelectorAll('button').forEach(button=>button.disabled=!fresh||resolving);}
        function stale(message){fresh=false;error.textContent=message;controls();}
        function render(){
            // Avoid replacing a staff member's focused control on unchanged polls.
            const next=JSON.stringify(rows);
            if(next!==signature){
                signature=next;count.textContent=String(rows.length);container.replaceChildren();
                if(!rows.length)container.append(el('p','text-light mb-0','Нет активных вызовов'));
                for(const req of rows){
                    const row=el('div','border rounded p-2 mb-2 d-flex flex-wrap gap-2 justify-content-between align-items-center');
                    const info=el('div','');
                    info.append(el('strong','',req.table_number?(req.room_name?req.room_name+' · ':'')+'Стол: '+req.table_number:'Без указания стола'));
                    const time=new Date(req.created_at);
                    info.append(el('br',''),el('small','text-light',Number.isFinite(time.getTime())?time.toLocaleTimeString('ru-RU'):'Время неизвестно'));
                    const actions=el('div','d-flex flex-wrap gap-2');
                    if(openVisit&&req.visit_id!=null){const link=el('a','btn btn-sm btn-outline-light','Открыть счёт');link.href='/pos?visit_id='+encodeURIComponent(req.visit_id);actions.append(link);}
                    const button=el('button','btn btn-sm btn-outline-warning','Принято');button.type='button';button.addEventListener('click',()=>resolve(req.id));
                    actions.append(button);row.append(info,actions);container.append(row);
                }
            }
            controls();
        }
        async function read(){
            const epoch=generation;
            try{
                const result=await json('/api/help-requests/active');
                if(!Array.isArray(result)||result.some(req=>!req||!Number.isSafeInteger(req.id)||req.id<=0||req.visit_id!=null&&(!Number.isSafeInteger(req.visit_id)||req.visit_id<=0)))throw new Error('Некорректный список вызовов');
                if(resolving||epoch!==generation||queue.pending||navigator.onLine===false)return false;
                rows=result;fresh=true;error.textContent='';render();
                if(pending){
                    if(rows.some(req=>req.id===pending.id))feedback.textContent='Вызов ещё активен. Проверьте стол перед повторным подтверждением.';
                    else feedback.textContent=pending.confirmed?'Вызов принят.':'Вызов больше не активен. Повтор не отправлен.';
                    pending=null;
                }
                return true;
            }catch(err){if(epoch===generation&&!resolving)stale('Список вызовов не подтверждён: '+err.message+'. Обновите вызовы.');return false;}
        }
        async function resolve(id){
            if(!fresh||resolving||!rows.some(req=>req.id===id))return;
            resolving=true;generation++;stale('Обновляем вызовы после действия.');feedback.textContent='';pending={id,confirmed:false};
            try{
                const result=await json('/api/help-request/'+encodeURIComponent(id)+'/resolve',{method:'POST',headers});
                if(result?.status!=='ok')throw new Error('Некорректное подтверждение');
                pending.confirmed=true;feedback.textContent='Вызов принят. Обновляем список.';
            }catch(err){feedback.textContent='Ответ не подтверждён: '+err.message+'. Проверяем активные вызовы; повтор не отправляется.';}
            finally{resolving=false;generation++;await queue.request();}
        }
        document.getElementById('refreshHelp').addEventListener('click',()=>queue.request());
        window.addEventListener('offline',()=>{generation++;stale('Нет подключения. Вызовы могут измениться.');});
        window.addEventListener('online',()=>queue.request());
        return queue;
    }
    window.KDSConnection={json,create,refreshQueue,helpRequests};
})();
