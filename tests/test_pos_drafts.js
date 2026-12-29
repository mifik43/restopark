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
