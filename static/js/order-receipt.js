'use strict';
// An HTTP 200 is not an order receipt. The acknowledgement must match the
// exact pending request and its visit (null only in unassigned demo mode).
(() => {
    const uuid4=/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
    const positiveId=value=>Number.isSafeInteger(value)&&value>0;
    function matches(receipt,{key,visitId,expectedTotal}) {
        return Boolean(receipt&&uuid4.test(key)&&receipt.request_key===key&&
            (visitId===null||positiveId(visitId))&&receipt.visit_id===visitId&&
            Number.isSafeInteger(expectedTotal)&&expectedTotal>=0&&receipt.total_price===expectedTotal&&
            positiveId(receipt.order_id)&&typeof receipt.order_number==='string'&&
            receipt.order_number.trim().length>0&&receipt.order_number.length<=20&&typeof receipt.replayed==='boolean');
    }
    window.OrderReceipt={matches};
})();
