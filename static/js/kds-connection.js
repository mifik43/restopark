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
    window.KDSConnection={json,create,refreshQueue};
})();
