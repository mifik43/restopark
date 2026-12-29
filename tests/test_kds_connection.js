'use strict';
// No HTTP: prove bounded read/write wait and AbortController propagation
// with accelerated timers; real Chromium covers end-to-end recovery.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const {test}=require('node:test');
test('KDS JSON requests abort after bounded read and mutation waits',async()=>{
    const requestedTimeouts=[];
    const requests=[];
    const sandbox={
        window:{},
        AbortController,
        setTimeout(fn,ms){requestedTimeouts.push(ms);return setTimeout(fn,1);},
        clearTimeout,
        fetch(url,options){
            requests.push({url,method:options.method,signal:options.signal});
            return new Promise((resolve,reject)=>{
                options.signal.addEventListener('abort',()=>reject(new DOMException('Aborted','AbortError')),{once:true});
            });
        }
    };
    vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/js/kds-connection.js'),'utf8'),sandbox);
    const json=sandbox.window.KDSConnection.json;
    await assert.rejects(json('/api/orders/active'),/Время ожидания ответа истекло/);
    await assert.rejects(json('/api/order/1/items/1/status',{method:'POST'}),/Время ожидания ответа истекло/);
    assert.deepEqual(requestedTimeouts,[12000,20000]);
    assert.equal(requests.length,2);
    assert.ok(requests.every(x=>x.signal.aborted));
});
