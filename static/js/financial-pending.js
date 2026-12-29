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
    window.FinancialPending={persist,cashReceipt,paymentReceipt};
})();
