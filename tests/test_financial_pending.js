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
const {persist,cashReceipt,paymentReceipt,billReceipt,purchaseReceipt,stockReceipt,productionReceipt,supplierReceiptId,supplierRecord,personnelReceipt,recipeContext,recipeReceipt,recipeRejected}=sandbox.window.FinancialPending;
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

test('supplier acknowledgement requires exact immutable return or ledger record',()=>{
    const ret={path:'/api/supplier-returns',body:{layer_id:3,quantity:'0.500',reference:' Return A ',reason:'Synthetic'},context:{supplierId:5,receiptId:7}};
    const ack={return_id:2,replayed:true},row={id:2,document_id:9,layer_id:3,quantity:'0.5',supplier_id:5,receipt_document_id:7,reference:'Return A',reason:'Synthetic'};
    assert.equal(supplierReceiptId(ret,{return_id:2}),null);
    assert.equal(supplierRecord(ret,ack,row),true);
    assert.equal(supplierRecord(ret,ack,{...row,layer_id:4}),false);
    assert.equal(supplierRecord(ret,ack,{...row,receipt_document_id:8}),false);
    assert.equal(supplierRecord(ret,ack,{...row,supplier_id:6}),false);
    assert.equal(supplierRecord(ret,ack,{...row,quantity:'0.6'}),false);
    const entry={path:'/api/supplier-settlements/entries',body:{supplier_id:5,kind:'invoice',amount:'10.25',document_date:'2026-01-01',reference:'INV',reason:'Synthetic',receipt_document_id:7,return_id:null}};
    const ackEntry={entry_id:3,replayed:false},ledger={id:3,supplier_id:5,kind:'invoice',delta_kopecks:1025,document_date:'2026-01-01',reference:'INV',reason:'Synthetic',receipt_document_id:7,return_id:null,reverses_id:null};
    assert.equal(supplierRecord(entry,ackEntry,ledger,5),true);
    assert.equal(supplierRecord(entry,ackEntry,{...ledger,supplier_id:6},5),false);
    assert.equal(supplierRecord(entry,ackEntry,{...ledger,delta_kopecks:1000},5),false);
    assert.equal(supplierRecord(entry,ackEntry,{...ledger,receipt_document_id:8},5),false);
    const reverse={path:'/api/supplier-settlements/reversals',body:{entry_id:3,document_date:'2026-01-01',reference:'FIX',reason:'Synthetic'},context:{supplierId:5,delta:1025}};
    const ackReverse={entry_id:4,replayed:true},reversal={...ledger,id:4,kind:'reversal',reference:'FIX',delta_kopecks:-1025,receipt_document_id:null,reverses_id:3};
    assert.equal(supplierRecord(reverse,ackReverse,reversal,5),true);
    assert.equal(supplierRecord(reverse,ackReverse,{...reversal,reverses_id:2},5),false);
    assert.equal(supplierRecord(reverse,ackReverse,{...reversal,delta_kopecks:-1000},5),false);
});


test('personnel acknowledges the exact operation key, shift, revision and transition',()=>{
    const key='00000000-0000-4000-8000-000000000001';
    const creation={url:'/api/personnel/shifts',key,data:{employee_id:4}};
    const created={request_key:key,shift_id:7,revision:0,status:'scheduled',replayed:false};
    assert.equal(personnelReceipt(creation,created),true);
    assert.equal(personnelReceipt({...creation,key:undefined},{...created,request_key:undefined}),false);
    assert.equal(personnelReceipt(creation,{...created,status:'missed',replayed:true}),true);
    for(const bad of [{request_key:'other'},{request_key:undefined},{shift_id:0},{shift_id:'7'},{revision:1},{status:'working'},{replayed:undefined}])assert.equal(personnelReceipt(creation,{...created,...bad}),false);
    for(const [action,status] of Object.entries({edit:'scheduled',cancel:'cancelled',clock_in:'working',clock_out:'completed',supervisor_out:'completed'})){
        const op={url:'/api/personnel/shifts/7/'+action,key,data:{revision:1}};
        const ack={...created,status,revision:2,replayed:true};
        assert.equal(personnelReceipt(op,ack),true);
        for(const bad of [{shift_id:8},{revision:1},{status:'unknown'},{request_key:'other'},{replayed:'true'}])assert.equal(personnelReceipt(op,{...ack,...bad}),false);
    }
    assert.equal(personnelReceipt({url:'/api/personnel/shifts/7/edit',key,data:{revision:0}},{...created,revision:1,status:'missed'}),true);
    assert.equal(personnelReceipt({url:'/api/personnel/shifts/7/edit',key,data:{revision:-1}},created),false);
});


test('recipe journals acknowledge exact key, menu, version, action, revision and historical status',()=>{
    const key=pending.key,create={url:'/api/recipes/versions',key,menuId:7,body:{menu_item_id:7}},base={recipe_id:9,request_key:key,operation:'create',menu_item_id:7,revision:0,status:'draft',replayed:false};
    assert.equal(recipeReceipt(create,base),true);
    for(const bad of [{...base,request_key:'wrong'},{...base,menu_item_id:8},{...base,recipe_id:0},{...base,revision:1},{...base,status:'published'},{...base,operation:'edit'},{...base,replayed:undefined},{}])assert.equal(recipeReceipt(create,bad),false);
    for(const [operation,status] of [['edit','draft'],['publish','published'],['retire','retired'],['void','void']]){
        const p={url:'/api/recipes/versions/9/'+operation,key,menuId:7,body:{menu_item_id:7,revision:3}};
        const r={...base,operation,status,revision:4,replayed:true};assert.equal(recipeReceipt(p,r),true);assert.equal(recipeReceipt(p,{...r,recipe_id:10}),false);assert.equal(recipeReceipt(p,{...r,revision:3}),false);
        const reject={code:'recipe_not_committed',error:'Conflict',request_key:key,operation,recipe_id:9,menu_item_id:7,expected_revision:3};
        assert.equal(recipeRejected(p,reject,409),true);assert.equal(recipeRejected(p,reject,503),false);
        for(const bad of [{...reject,request_key:'wrong'},{...reject,recipe_id:10},{...reject,menu_item_id:8},{...reject,operation:'create'},{...reject,expected_revision:4},{...reject,code:'conflict'},{...reject,replayed:false},{}])assert.equal(recipeRejected(p,bad,409),false);
    }
    assert.equal(recipeContext({...create,menuId:8}),null);
    assert.equal(recipeRejected(create,{code:'recipe_not_committed',error:'Invalid',request_key:key,operation:'create',recipe_id:null,menu_item_id:7,expected_revision:null},400),true);
});
