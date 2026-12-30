'use strict';
// A journal mutation may be sent only after its exact idempotency payload
// can be recovered in this tab. The server remains the financial authority.
(() => {
    const id=value=>Number.isSafeInteger(value)&&value>0&&value<=2147483647;
    const validBase=result=>result&&typeof result==='object'&&typeof result.replayed==='boolean';
    function persist(getStorage,key,pending){
        try{
            const storage=getStorage();
            if(pending===null){
                storage.removeItem(key);
                return storage.getItem(key)===null;
            }
            const exact=JSON.stringify(pending);
            storage.setItem(key,exact);
            return storage.getItem(key)===exact;
        }catch(_){return false;}
    }
    function cashReceipt(pending,result){
        if(!validBase(result)||!id(result.shift_id))return false;
        if(/^\/api\/cash\/registers\/[1-9]\d*\/open$/.test(pending.url))return true;
        const path=/^\/api\/cash\/shifts\/([1-9]\d*)\/(movement|close)$/.exec(pending.url);
        if(!path||Number(path[1])!==result.shift_id)return false;
        return path[2]==='close'||id(result.movement_id);
    }
    function paymentReceipt(pending,result){
        if(!validBase(result)||!id(result.event_id))return false;
        const order=/^\/api\/payments\/orders\/([1-9]\d*)\/(sale|refund)$/.exec(pending.url);
        if(order)return Number(order[1])===Number(pending.order)&&result.order_id===Number(order[1])&&id(result.financial_revision);
        const fiscal=/^\/api\/payments\/events\/([1-9]\d*)\/external-fiscal-document$/.exec(pending.url);
        return Boolean(fiscal&&result.event_id===Number(fiscal[1])&&id(result.evidence_id)&&result.status==='external_document_recorded_unverified');
    }
    function billReceipt(pending,result){
        if(!validBase(result)||!id(pending.visitId)||result.visit_id!==pending.visitId)return false;
        const path=/^\/api\/pos\/visits\/([1-9]\d*)\/(transfer|orders\/([1-9]\d*)\/(split|discount|cancel))$/.exec(pending.url);
        if(!path||Number(path[1])!==pending.visitId)return false;
        if(path[2]==='transfer')return pending.kind==='transfer'&&id(result.table_id)&&result.table_id===pending.body?.target_table_id;
        const order=Number(path[3]);
        if(pending.kind!==path[4]||!id(order)||result.order_id!==order)return false;
        return path[4]!=='split'||(id(result.new_order_id)&&result.new_order_id!==order);
    }
    function purchaseReceipt(pending,result){
        if(!validBase(result)||!id(result.order_id))return false;
        // Creation allocates an ID on the server; every subsequent mutation
        // must acknowledge the exact order already encoded in the request.
        if(pending.url==='/api/purchases/orders')return result.receipt_id===undefined&&result.document_id===undefined;
        const path=/^\/api\/purchases\/orders\/([1-9]\d*)\/(edit|approve|receive|close|cancel)$/.exec(pending.url);
        if(!path||Number(path[1])!==result.order_id)return false;
        return path[2]==='receive'?id(result.receipt_id)&&id(result.document_id):result.receipt_id===undefined&&result.document_id===undefined;
    }
    function stockReceipt(pending,result){
        if(!validBase(result)||!id(result.document_id))return false;
        if(pending.url==='/api/stock/documents')return true;
        const path=/^\/api\/stock\/documents\/([1-9]\d*)\/(edit|post|void)$/.exec(pending.url);
        return Boolean(path&&Number(path[1])===result.document_id);
    }
    function productionReceipt(pending,result){
        if(!validBase(result)||!id(result.card_id))return false;
        if(pending.url==='/api/production/cards')return result.run_id===undefined&&result.document_id===undefined;
        const path=/^\/api\/production\/cards\/([1-9]\d*)\/(post|retire)$/.exec(pending.url);
        if(!path||Number(path[1])!==result.card_id)return false;
        return path[2]==='post'?id(result.run_id)&&id(result.document_id):result.run_id===undefined&&result.document_id===undefined;
    }
    function supplierReceiptId(pending,result){
        if(!validBase(result))return null;
        if(pending.path==='/api/supplier-returns')return id(result.return_id)&&result.entry_id===undefined?result.return_id:null;
        if(['/api/supplier-settlements/entries','/api/supplier-settlements/reversals'].includes(pending.path))
            return id(result.entry_id)&&result.return_id===undefined?result.entry_id:null;
        return null;
    }
    function decimalTicks(value,places){
        if(typeof value!=='string'||!new RegExp('^\\d{1,13}(?:\\.\\d{1,'+places+'})?$').test(value))return null;
        const [whole,fraction='']=value.split('.');return BigInt(whole)*10n**BigInt(places)+BigInt(fraction.padEnd(places,'0'));
    }
    function supplierRecord(pending,result,record,supplierId){
        const ident=supplierReceiptId(pending,result),body=pending.body,context=pending.context;
        if(!ident||!record||record.id!==ident||!body||record.reference!==String(body.reference??'').trim()||record.reason!==String(body.reason??'').trim())return false;
        if(pending.path==='/api/supplier-returns'){
            const requested=decimalTicks(body.quantity,3),actual=decimalTicks(record.quantity,3);
            return id(body.layer_id)&&record.layer_id===body.layer_id&&id(record.document_id)&&id(record.supplier_id)&&id(record.receipt_document_id)&&requested!==null&&requested===actual&&
                (!context?.supplierId||record.supplier_id===context.supplierId)&&(!context?.receiptId||record.receipt_document_id===context.receiptId);
        }
        if(!id(supplierId)||record.supplier_id!==supplierId||record.document_date!==body.document_date||!Number.isSafeInteger(record.delta_kopecks))return false;
        if(pending.path==='/api/supplier-settlements/reversals')return record.kind==='reversal'&&id(body.entry_id)&&record.reverses_id===body.entry_id&&record.receipt_document_id===null&&record.return_id===null&&
            (!Number.isSafeInteger(context?.delta)||record.delta_kopecks===-context.delta);
        const amount=decimalTicks(body.amount,2),sign=body.kind==='invoice'||(body.kind==='opening'&&body.opening_direction==='payable')?1n:-1n;
        return id(body.supplier_id)&&body.supplier_id===supplierId&&record.kind===body.kind&&amount!==null&&BigInt(record.delta_kopecks)===amount*sign&&
            record.receipt_document_id===(body.receipt_document_id??null)&&record.return_id===(body.return_id??null)&&record.reverses_id===null;
    }
    function personnelReceipt(pending,result){
        if(!validBase(result)||!id(result.shift_id)||typeof pending.key!=='string'||!/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(pending.key)||result.request_key!==pending.key)return false;
        if(pending.url==='/api/personnel/shifts')return result.revision===0&&['scheduled','missed'].includes(result.status);
        const path=/^\/api\/personnel\/shifts\/([1-9]\d{0,9})\/(edit|cancel|clock_in|clock_out|supervisor_out)$/.exec(pending.url);
        const revision=pending.data?.revision;
        if(!path||Number(path[1])!==result.shift_id||!Number.isInteger(revision)||revision<0||revision>=2147483647||result.revision!==revision+1)return false;
        const states={edit:['scheduled','missed'],cancel:['cancelled'],clock_in:['working'],clock_out:['completed'],supervisor_out:['completed']};
        return states[path[2]].includes(result.status);
    }
    function recipeContext(pending){
        if(!pending||typeof pending.key!=='string'||!/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(pending.key)||!id(pending.menuId)||!pending.body||typeof pending.body!=='object'||Array.isArray(pending.body))return null;
        if(pending.url==='/api/recipes/versions')return pending.body.menu_item_id===pending.menuId?{operation:'create',recipeId:null,revision:null}:null;
        const path=/^\/api\/recipes\/versions\/([1-9]\d{0,9})\/(edit|publish|retire|void)$/.exec(pending.url),revision=pending.body.revision;
        if(!path||!id(Number(path[1]))||!Number.isSafeInteger(revision)||revision<0||revision>=2147483647||(path[2]==='edit'&&pending.body.menu_item_id!==pending.menuId))return null;
        return {operation:path[2],recipeId:Number(path[1]),revision};
    }
    function recipeReceipt(pending,result){
        const c=recipeContext(pending);if(!c||!validBase(result)||!id(result.recipe_id)||result.request_key!==pending.key||result.operation!==c.operation||result.menu_item_id!==pending.menuId)return false;
        if(c.recipeId!==null&&result.recipe_id!==c.recipeId)return false;
        const states={create:'draft',edit:'draft',publish:'published',retire:'retired',void:'void'};
        return result.revision===(c.revision===null?0:c.revision+1)&&result.status===states[c.operation];
    }
    function recipeRejected(pending,result,status){
        const c=recipeContext(pending);
        return Boolean(c&&[400,404,409,413,422].includes(status)&&result&&result.code==='recipe_not_committed'&&result.request_key===pending.key&&result.operation===c.operation&&result.menu_item_id===pending.menuId&&result.recipe_id===c.recipeId&&result.expected_revision===c.revision&&typeof result.error==='string'&&result.error.trim().length>0&&!('replayed' in result)&&!('status' in result));
    }
    window.FinancialPending={persist,cashReceipt,paymentReceipt,billReceipt,purchaseReceipt,stockReceipt,productionReceipt,supplierReceiptId,supplierRecord,personnelReceipt,recipeContext,recipeReceipt,recipeRejected};
})();
