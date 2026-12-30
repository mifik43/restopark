'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const {test}=require('node:test');
const sandbox={window:{}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/js/pos-drafts.js'),'utf8'),sandbox);
const create=sandbox.window.POSDrafts.create;
const key='11111111-1111-4111-8111-111111111111';
const item={id:1,name:'Soup',price:250,quantity:2,modifier_ids:[3],modifier_names:['Spice'],course_number:2};
const draft=(visitId,tableId=1)=>({visitId,tableId,items:[item],key});
function memory(){
    const m=new Map();return {getItem:k=>m.get(k)??null,setItem:(k,v)=>m.set(k,v),removeItem:k=>m.delete(k),m};
}
test('legacy draft migrates once; visit identity, staff scope and frozen key survive reload and transfer',()=>{
    const store=memory();
    store.setItem('restopark-pos-draft-v1-1',JSON.stringify(draft(7)));
    const a=create(store,'1');assert.equal(a.selected,7);assert.equal(a.get(7).key,key);
    assert.equal(store.getItem('restopark-pos-draft-v1-1'),null);
    assert.equal(a.save(draft(8,2)),true);assert.equal(a.get(7).items[0].quantity,2);
    a.select(7);const reloaded=create(store,'1');assert.equal(reloaded.selected,7);
    assert.equal(reloaded.get(8).key,key);assert.equal(reloaded.get(8).tableId,2);
    assert.equal(reloaded.save(draft(7,3)),true);assert.equal(reloaded.get(7).tableId,3);
    assert.equal(reloaded.get(7).key,key);assert.equal(reloaded.get(9),null);
    assert.equal(create(store,'2').list().length,0);
    reloaded.remove(7);assert.equal(reloaded.get(8).key,key);
    reloaded.clear();assert.equal(create(store,'1').list().length,0);
});
test('bounded store refuses overflow and malformed lines, never evicts an outstanding key',()=>{
    const store=memory(),a=create(store,'1');
    for(let i=1;i<=a.limit;i++)assert.equal(a.save(draft(i)),true);
    assert.equal(a.canAdd(21),false);assert.equal(a.save(draft(21)),false);
    assert.equal(a.get(1).key,key);assert.equal(a.get(20).key,key);
    assert.equal(a.save({...draft(1),key:'malformed'}),false);
    assert.equal(a.save({...draft(1),items:[item,item]}),false);
    assert.equal(a.get(1).items.length,1);a.remove(2);
    assert.equal(a.save(draft(21)),true);
});
test('failed storage write retains current draft in memory and reports failure, does not remove legacy',()=>{
    const store=memory();store.setItem('restopark-pos-draft-v1-1',JSON.stringify(draft(7)));
    store.setItem=()=>{throw new Error('quota');};
    const a=create(store,'1');assert.equal(a.failed,true);assert.equal(a.get(7).key,key);
    assert.notEqual(store.getItem('restopark-pos-draft-v1-1'),null);
    assert.equal(a.save(draft(8)),false);assert.equal(a.get(8).key,key);
});
test('interrupted legacy cleanup cannot resurrect already removed migrated draft',()=>{
    const store=memory();store.setItem('restopark-pos-draft-v1-1',JSON.stringify(draft(7)));
    const realRemove=store.removeItem;store.removeItem=k=>{if(k.includes('draft-v1'))throw new Error('partial cleanup');realRemove(k);};
    const a=create(store,'1');assert.equal(a.failed,true);assert.notEqual(store.getItem('restopark-pos-drafts-v2-1'),null);
    store.removeItem=realRemove;
    const b=create(store,'1');assert.equal(b.get(7).key,key);assert.equal(store.getItem('restopark-pos-draft-v1-1'),null);
    assert.equal(b.clear(),true);assert.equal(create(store,'1').list().length,0);
});

test('order receipt binds the frozen UUID, exact visit, original total, order identity and replay marker',()=>{
    vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/js/order-receipt.js'),'utf8'),sandbox);
    const matches=sandbox.window.OrderReceipt.matches, pending={key,visitId:7,expectedTotal:500};
    const valid={request_key:key,visit_id:7,total_price:500,order_id:3,order_number:'SYNTH',replayed:false};
    assert.equal(matches(valid,pending),true);
    assert.equal(matches({...valid,replayed:true},pending),true);
    for(const invalid of [{},{...valid,request_key:'22222222-2222-4222-8222-222222222222'}, {...valid,visit_id:8},{...valid,visit_id:null},
        {...valid,total_price:501},{...valid,total_price:'500'},{...valid,order_id:0},{...valid,order_id:'3'},{...valid,order_number:''},{...valid,replayed:null}])assert.equal(matches(invalid,pending),false);
    assert.equal(matches({...valid,visit_id:null},{...pending,visitId:null}),true);
    assert.equal(matches({...valid,total_price:0},{...pending,expectedTotal:0}),true);
    assert.equal(matches({...valid,request_key:undefined},{...pending,key:undefined}),false);
});


test('menu rejection must prove exact pending key and visit, never look like an order receipt',()=>{
    const sandbox={window:{}};vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/js/order-receipt.js'),'utf8'),sandbox);
    const rejected=sandbox.window.OrderReceipt.menuRejected, pending={key,visitId:7};
    const valid={code:'menu_changed',request_key:key,visit_id:7,error:'Price changed'};
    assert.equal(rejected(valid,pending),true);
    for(const variant of [{...valid,code:'conflict'},{...valid,request_key:'wrong'},{...valid,visit_id:8},{...valid,visit_id:'7'},{...valid,error:''},{...valid,error:'x'.repeat(1001)},{...valid,order_id:12},{...valid,order_number:'AB'},{...valid,total_price:50},{...valid,replayed:false},null,{}])assert.equal(rejected(variant,pending),false);
    assert.equal(rejected(valid,{key,visitId:null}),false);
});
