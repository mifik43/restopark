'use strict';
// Synthetic storage only. Financial writes are not attempted until this
// exact persisted-request check succeeds; real Chromium exercises the callers.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const {test}=require('node:test');
const sandbox={window:{}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/js/financial-pending.js'),'utf8'),sandbox);
const {persist,cashReceipt,paymentReceipt,billReceipt,purchaseReceipt,stockReceipt,productionReceipt}=sandbox.window.FinancialPending;
const pending={url:'/api/cash/shifts/2/movement',key:'00000000-0000-4000-8000-000000000001',body:{amount:50,revision:0,kind:'deposit',reason:'Synthetic'}};
test('financial pending write requires exact readback, handles denied access and silent discard',()=>{
    const mem=new Map();
    const storage={getItem:k=>mem.get(k)??null,setItem:(k,v)=>mem.set(k,v),removeItem:k=>mem.delete(k)};
    assert.equal(persist(()=>storage,'pending',pending),true);
    assert.equal(mem.get('pending'),JSON.stringify(pending));
    assert.equal(persist(()=>{throw Error('Storage denied');},'pending',pending),false);
    assert.equal(persist(()=>({...storage,setItem(){throw Error('quota');}}),'pending',pending),false);
    assert.equal(persist(()=>({...storage,getItem:()=>null,setItem:()=>{}}),'other',pending),false);
    assert.equal(persist(()=>({...storage,removeItem(){}}),'pending',null),false);
    assert.equal(mem.get('pending'),JSON.stringify(pending));
    assert.equal(persist(()=>storage,'pending',null),true);
    assert.equal(mem.size,0);
});
test('cash receipts cannot clear an unrelated or malformed pending request',()=>{
    assert.equal(cashReceipt(pending,{}),false);
    assert.equal(cashReceipt(pending,{shift_id:3,movement_id:9,replayed:true}),false);
    assert.equal(cashReceipt(pending,{shift_id:2,replayed:true}),false);
    assert.equal(cashReceipt(pending,{shift_id:2,movement_id:9}),false);
    assert.equal(cashReceipt(pending,{shift_id:2,movement_id:9,replayed:true}),true);
    assert.equal(cashReceipt({url:'/api/cash/shifts/2/close'},{shift_id:2,replayed:false}),true);
    assert.equal(cashReceipt({url:'/api/cash/registers/2/open'},{shift_id:8,replayed:false}),true);
});
test('payment and external document receipts must confirm exact order/event and required identifiers',()=>{
    const sale={url:'/api/payments/orders/1/sale',order:1};
    assert.equal(paymentReceipt(sale,{event_id:2,order_id:3,financial_revision:1,replayed:true}),false);
    assert.equal(paymentReceipt(sale,{event_id:2,order_id:1,replayed:true}),false);
    assert.equal(paymentReceipt(sale,{event_id:2,order_id:1,financial_revision:1,replayed:true}),true);
    const fiscal={url:'/api/payments/events/2/external-fiscal-document',order:1};
    assert.equal(paymentReceipt(fiscal,{event_id:3,evidence_id:1,status:'external_document_recorded_unverified',replayed:true}),false);
    assert.equal(paymentReceipt(fiscal,{event_id:2,evidence_id:1,status:'external_document_recorded_unverified',replayed:true}),true);
});

test('bill receipts confirm exact visit, order and target before clearing a pending key',()=>{
    const transfer={url:'/api/pos/visits/1/transfer',visitId:1,kind:'transfer',body:{target_table_id:2}};
    assert.equal(billReceipt(transfer,{}),false);
    assert.equal(billReceipt(transfer,{visit_id:1,table_id:9,replayed:true}),false);
    assert.equal(billReceipt(transfer,{visit_id:1,table_id:2,replayed:true}),true);
    const split={url:'/api/pos/visits/1/orders/5/split',visitId:1,kind:'split'};
    assert.equal(billReceipt(split,{visit_id:2,order_id:5,new_order_id:6,replayed:false}),false);
    assert.equal(billReceipt(split,{visit_id:1,order_id:9,new_order_id:6,replayed:false}),false);
    assert.equal(billReceipt(split,{visit_id:1,order_id:5,new_order_id:5,replayed:false}),false);
    assert.equal(billReceipt(split,{visit_id:1,order_id:5,replayed:false}),false);
    assert.equal(billReceipt(split,{visit_id:1,order_id:5,new_order_id:6,replayed:false}),true);
    for(const kind of ['discount','cancel']) {
        const op={url:'/api/pos/visits/1/orders/5/'+kind,visitId:1,kind};
        assert.equal(billReceipt(op,{visit_id:1,order_id:5,replayed:true}),true);
        assert.equal(billReceipt(op,{visit_id:1,order_id:5}),false);
    }
});

test('purchase receipts validate creation, exact existing order and actual receipt identifiers',()=>{
    const create={url:'/api/purchases/orders'};
    assert.equal(purchaseReceipt(create,{}),false);
    assert.equal(purchaseReceipt(create,{order_id:3}),false);
    assert.equal(purchaseReceipt(create,{order_id:0,replayed:false}),false);
    assert.equal(purchaseReceipt(create,{order_id:3,receipt_id:1,document_id:4,replayed:false}),false);
    assert.equal(purchaseReceipt(create,{order_id:3,replayed:false}),true);
    const receive={url:'/api/purchases/orders/9/receive'};
    assert.equal(purchaseReceipt(receive,{order_id:8,receipt_id:2,document_id:4,replayed:true}),false);
    assert.equal(purchaseReceipt(receive,{order_id:9,document_id:4,replayed:true}),false);
    assert.equal(purchaseReceipt(receive,{order_id:9,receipt_id:2,replayed:true}),false);
    assert.equal(purchaseReceipt(receive,{order_id:9,receipt_id:2,document_id:4,replayed:true}),true);
    for(const action of ['edit','approve','close','cancel']) {
        const transition={url:'/api/purchases/orders/9/'+action};
        assert.equal(purchaseReceipt(transition,{order_id:9,replayed:true}),true);
        assert.equal(purchaseReceipt(transition,{order_id:8,replayed:true}),false);
        assert.equal(purchaseReceipt(transition,{order_id:9,receipt_id:2,document_id:4,replayed:true}),false);
    }
});

test('stock receipts confirm the new ID or exact existing document and replay marker',()=>{
    const create={url:'/api/stock/documents'};
    assert.equal(stockReceipt(create,{}),false);
    assert.equal(stockReceipt(create,{document_id:3}),false);
    assert.equal(stockReceipt(create,{document_id:0,replayed:false}),false);
    assert.equal(stockReceipt(create,{document_id:3,replayed:false}),true);
    for(const action of ['edit','post','void']) {
        const op={url:'/api/stock/documents/9/'+action};
        assert.equal(stockReceipt(op,{document_id:9,replayed:true}),true);
        assert.equal(stockReceipt(op,{document_id:8,replayed:true}),false);
        assert.equal(stockReceipt(op,{document_id:9}),false);
        assert.equal(stockReceipt(op,{document_id:'9',replayed:true}),false);
    }
});

test('production results identify a new card or exact card and posted run/document',()=>{
    const publish={url:'/api/production/cards'};
    assert.equal(productionReceipt(publish,{}),false);
    assert.equal(productionReceipt(publish,{card_id:3}),false);
    assert.equal(productionReceipt(publish,{card_id:3,replayed:false}),true);
    assert.equal(productionReceipt(publish,{card_id:3,run_id:1,document_id:4,replayed:false}),false);
    const post={url:'/api/production/cards/9/post'};
    assert.equal(productionReceipt(post,{card_id:8,run_id:2,document_id:4,replayed:true}),false);
    assert.equal(productionReceipt(post,{card_id:9,document_id:4,replayed:true}),false);
    assert.equal(productionReceipt(post,{card_id:9,run_id:2,replayed:true}),false);
    assert.equal(productionReceipt(post,{card_id:9,run_id:2,document_id:4,replayed:true}),true);
    const retire={url:'/api/production/cards/9/retire'};
    assert.equal(productionReceipt(retire,{card_id:9,replayed:true}),true);
    assert.equal(productionReceipt(retire,{card_id:8,replayed:true}),false);
    assert.equal(productionReceipt(retire,{card_id:9,run_id:2,document_id:4,replayed:true}),false);
});
