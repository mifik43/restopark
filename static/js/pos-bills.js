'use strict';
// POS bill operations share the existing authenticated API and visit state.
const operationStorageKey='restopark-pos-operation-v1-'+document.body.dataset.staffId;
let pendingOperation=null,pendingOperationDurable=false;
try {
    const p=JSON.parse(sessionStorage.getItem(operationStorageKey)||'null');
    if(p&&/^\/api\/pos\/visits\/\d+\/(transfer|orders\/\d+\/(split|discount|cancel))$/.test(p.url)&&
        /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(p.key)&&
        Number.isSafeInteger(p.visitId)&&p.body&&typeof p.body.reason==='string'){pendingOperation=p;pendingOperationDurable=true;}
} catch (_) {}
function persistOperation(){
    const ok=FinancialPending.persist(()=>window.sessionStorage,operationStorageKey,pendingOperation);
    pendingOperationDurable=Boolean(pendingOperation&&ok);
    renderPendingOperation();return ok;
}
function renderPendingOperation(){
    const area=$('pendingBillOperation');area.replaceChildren();area.hidden=!pendingOperation;
    if(!pendingOperation)return;
    const label={transfer:'Перенос стола',split:'Разделение заказа',discount:'Скидка',cancel:'Отмена позиции'}[pendingOperation.kind]||'Изменение счёта';
    area.append(node('strong',(pendingOperationDurable?'Не подтверждено: ':'Ключ повтора не сохранён: ')+label+' · счёт №'+pendingOperation.visitId),
        node('p',pendingOperationDurable?'Повторите точно ту же операцию, чтобы узнать результат без дубля. До подтверждения другие изменения счёта заблокированы.':'Восстановите хранилище браузера. Текущий запрос не отправлен; предыдущая попытка (если была) могла быть учтена. Не обновляйте страницу до сохранения.','small'),
        button('Повторить операцию',()=>run(executeOperation),'primary'));
}
async function executeOperation(){
    const op=pendingOperation;if(!op)return;
    if(!persistOperation())throw new Error('Запрос не отправлен: не удалось сохранить ключ повтора. Восстановите хранилище браузера и повторите без изменения операции.');
    let result;
    try{
        result=await api(op.url,op.body,op.key);
        if(!FinancialPending.billReceipt(op,result))throw new Error('Ответ операции не подтверждён. Повторите сохранённый запрос без изменений.');
    }
    catch(e){
        // A definitive client error did not commit this operation. An ambiguous
        // server/network error retains the exact request for idempotent replay.
        if(e.definitive&&([409,422].includes(e.status)||(e.status===400&&!/сессия|csrf/i.test(e.message)))){
            pendingOperation=null;persistOperation();
            await getHall();await refreshDetail();
            throw new Error(e.message+(e.status===409?' Данные обновлены. Проверьте счёт перед повторной операцией.':''));
        }
        throw e;
    }
    pendingOperation=null;persistOperation();
    if(op.kind==='transfer'){
        clearQr();
        if(visit?.id===op.visitId || !visit)selected=Number(result.table_id||op.body.target_table_id);
    }
    await getHall();
    // A replay can be resolved even after the bill was moved by another terminal.
    const actual=tables().find(t=>t.visit?.id===op.visitId);
    if(actual&&(visit?.id===op.visitId||op.kind==='transfer'||!visit))selected=actual.id;
    renderHall();await refreshDetail();
    $('billMessage').textContent=op.kind==='transfer'?'Счёт перенесён. Старый QR отключён; выпустите новый для гостей.':'Изменение счёта сохранено.';
}
function openBillDialog(kind,order=null,item=null){
    if(busy||pendingOperation||!detailReady||!visit)return;
    const visitId=visit.id,revision=order?.financial_revision;
    const titles={transfer:'Перенести счёт',split:'Разделить заказ',discount:'Изменить скидку',cancel:'Отменить позицию'};
    const dialog=node('dialog',null,'bill-dialog');const title=node('h2',titles[kind]);title.id='bill-dialog-title';dialog.setAttribute('aria-labelledby',title.id);dialog.append(title);
    const form=node('form'),fields=node('div',null,'bill-fields'),error=node('p',null,'status');error.setAttribute('role','alert');
    const label=(text,control)=>{const l=node('label',text);l.append(control);fields.append(l);};
    let read;
    if(kind==='transfer'){
        const targets=tables().filter(t=>t.active&&!t.visit&&!t.reservation&&t.id!==selected);
        if(!targets.length){$('detailError').textContent='Нет свободных активных столов.';return;}
        const target=node('select');targets.forEach(t=>target.append(new Option(t.room_name+' · '+t.label,t.id)));
        label('Новый стол',target);fields.append(node('p','Счёт, заказы и итог сохранятся. Старый QR перестанет действовать. Несохранённые блюда останутся в этом счёте.','small'));
        const expected=selected;read=()=>({target_table_id:Number(target.value),expected_table_id:expected});
    }else if(kind==='split'){
        fields.append(node('p','Заказ №'+order.order_number+' · '+fmt(order.total_price)+'. Выберите количество порций для нового заказа. Остаток останется в исходном.','small'));
        const lines=order.items.filter(i=>i.status!=='cancelled').map(i=>{
            const ctl=node('input');ctl.type='number';ctl.min='0';ctl.max=String(i.quantity);ctl.step='1';ctl.value='0';
            label(i.name+((i.modifiers||[]).length?' · '+i.modifiers.map(m=>m.name).join(', '):'')+' (из '+i.quantity+')',ctl);return {i,ctl};
        });
        read=()=>{const parts=lines.map(({i,ctl})=>({item_id:i.id,quantity:Number(ctl.value)}));const qty=parts.reduce((n,x)=>n+x.quantity,0);if(!qty||qty>=lines.reduce((n,x)=>n+x.i.quantity,0))throw new Error('Выберите часть порций: в исходном заказе должно остаться блюдо.');return {lines:parts.filter(x=>x.quantity>0),financial_revision:revision};};
    }else if(kind==='discount'){
        const mode=node('select');mode.append(new Option('Сумма, ₽','fixed'),new Option('Процент, %','percent'));
        const value=node('input');value.type='number';value.min='0';value.step='1';value.value='0';value.required=true;
        const subtotal=Number(order.subtotal_price??order.total_price),preview=node('p',null,'small');
        function update(){value.max=String(mode.value==='percent'?100:subtotal);const v=Number(value.value);const cut=mode.value==='percent'?Math.floor(subtotal*v/100):v;preview.textContent='Предварительно: скидка '+fmt(cut)+' · к оплате '+fmt(Math.max(0,subtotal-cut));}
        mode.onchange=update;value.oninput=update;label('Вид скидки',mode);label('Размер (0 — снять скидку)',value);fields.append(preview);update();
        read=()=>({mode:mode.value,value:Number(value.value),financial_revision:revision});
    }else{
        fields.append(node('p','Отменить всю позицию: '+item.name+' × '+item.quantity+' · '+fmt(item.price*item.quantity)+'. Она останется в истории, но исключится из суммы.'));
        if(item.recipe_state==='consumed')fields.append(node('p','Внимание: сырьё уже списано. Отмена позиции не возвращает ингредиенты на склад.','bill-discount'));
        read=()=>({item_id:item.id,financial_revision:revision,expected_status:item.status});
    }
    const reason=node('textarea');reason.required=true;reason.maxLength=200;reason.rows=3;reason.placeholder='Причина изменения (обязательно)';label('Причина',reason);
    const controls=node('div',null,'stack');const submit=node('button','Подтвердить изменение','primary');submit.type='submit';controls.append(submit,button('Назад',()=>dialog.close()));
    form.append(fields,error,controls);dialog.append(form);dialog.addEventListener('close',()=>dialog.remove(),{once:true});
    form.onsubmit=e=>{e.preventDefault();if(busy||pendingOperation)return;
        try{
            if(!detailReady||visit?.id!==visitId)throw new Error('Счёт изменился или не подтверждён. Обновите зал и откройте операцию заново.');
            const text=reason.value.trim();if(!text||text.length>200||/[\x00-\x1f\x7f]/.test(text))throw new Error('Укажите причину от 1 до 200 печатных символов в одну строку.');
            const body={...read(),reason:text};
            pendingOperation={kind,visitId,body,key:uuid(),url:'/api/pos/visits/'+visitId+'/'+(kind==='transfer'?'transfer':'orders/'+order.id+'/'+kind)};
            persistOperation();dialog.close();run(executeOperation);
        }catch(e){error.textContent=e.message;}
    };
    document.body.append(dialog);dialog.showModal();
}
function appendOrderBillControls(row,o){
    if(o.split_from_order_id)row.append(node('p','Разделён из заказа №'+o.split_from_order_id,'small'));
    if(Number(o.discount_amount)>0)row.append(node('p','Подытог '+fmt(o.subtotal_price)+' · скидка −'+fmt(o.discount_amount)+' · к оплате '+fmt(o.total_price),'bill-discount'));
    if(o.original_total_price!=null&&Number(o.original_total_price)!==Number(o.total_price))row.append(node('p','Первоначально: '+fmt(o.original_total_price),'small'));
    if(o.payment_status!=='unpaid'||o.payment_reconciliation==='requires_review'||o.status==='cancelled')return;
    const active=o.items.filter(i=>i.status!=='cancelled'),actions=node('div',null,'stack');
    if(!Number(o.discount_amount)&&active.reduce((n,i)=>n+i.quantity,0)>1)actions.append(button('Разделить заказ',()=>openBillDialog('split',o)));
    if(canConfigure&&active.length)actions.append(button(Number(o.discount_amount)>0?'Изменить скидку':'Скидка',()=>openBillDialog('discount',o)));
    if(pendingOperation)actions.querySelectorAll('button').forEach(b=>b.disabled=true);if(actions.childElementCount)row.append(actions);
}
function appendBillAudit(pane,operations){
    const details=node('details',null,'bill-audit');details.open=billAuditOpen;details.addEventListener('toggle',()=>{billAuditOpen=details.open;});details.append(node('summary','История изменений ('+operations.length+')'));
    const names={transfer:'Перенос стола',split:'Разделение заказа',discount:'Скидка',cancel:'Отмена позиции'};
    if(!operations.length)details.append(node('p','Изменений пока нет.','small'));
    operations.forEach(op=>{
        const entry=node('article',null,'audit-entry');const actor=typeof op.actor==='object'?(op.actor?.username||op.actor?.name||op.actor?.id):op.actor;
        entry.append(node('strong',names[op.type]||op.type),node('p',new Date(op.created_at).toLocaleString('ru-RU')+' · '+(actor||'Сотрудник'),'small'),node('p','Причина: '+op.reason));
        const d=op.detail||{};
        if(op.type==='transfer')entry.append(node('p',[d.from_room,d.from_table].filter(Boolean).join(' · ')+' → '+[d.to_room,d.to_table].filter(Boolean).join(' · ')));
        if(op.type==='split'){entry.append(node('p','Исходный заказ: '+fmt(d.old_total)+' → '+fmt(d.new_parent_total)+'; новый №'+d.new_order_id+' — '+fmt(d.new_order_total)));for(const l of d.lines||[])entry.append(node('p',l.name+' × '+l.quantity,'small'));}
        if(op.type==='cancel')entry.append(node('p',(d.name||'Позиция')+' × '+d.quantity+'; итог '+fmt(d.old_total)+' → '+fmt(d.new_total)));
        if(op.type==='discount')entry.append(node('p','Скидка '+fmt(d.old_discount)+' → '+fmt(d.new_discount)+'; итог '+fmt(d.old_total)+' → '+fmt(d.new_total)));
        details.append(entry);
    });pane.append(details);
}
let billAuditOpen=false;
