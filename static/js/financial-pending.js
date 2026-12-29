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
    window.FinancialPending={persist,cashReceipt,paymentReceipt,billReceipt,purchaseReceipt,stockReceipt,productionReceipt};
})();
