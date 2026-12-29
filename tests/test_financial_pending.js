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
const {persist,cashReceipt,paymentReceipt}=sandbox.window.FinancialPending;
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
