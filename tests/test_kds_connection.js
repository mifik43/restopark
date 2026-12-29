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

test('explicit refresh survives a slow read; passive polling does not create a backlog',async()=>{
    const sandbox={window:{}};
    vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/js/kds-connection.js'),'utf8'),sandbox);
    const reads=[];let sending=false;
    const queue=sandbox.window.KDSConnection.refreshQueue(()=>new Promise(resolve=>reads.push(resolve)),()=>sending);
    const first=queue.poll();assert.equal(reads.length,1);
    assert.equal(await queue.poll(),false);assert.equal(queue.pending,false);
    assert.equal(await queue.request(),false);assert.equal(await queue.request(),false);
    assert.equal(queue.pending,true);assert.equal(reads.length,1);
    reads[0](true);await first;
    assert.equal(reads.length,2);assert.equal(queue.pending,false);
    reads[1](true);await Promise.resolve();await Promise.resolve();
    assert.equal(reads.length,2);
    // A previous GET can finish during a staff mutation. The mandatory refresh
    // stays queued until the action releases the gate, even after 150ms.
    const older=queue.poll();assert.equal(reads.length,3);
    sending=true;assert.equal(await queue.request(),false);
    reads[2](false);await older;assert.equal(queue.pending,true);assert.equal(reads.length,3);
    sending=false;const after=queue.request();assert.equal(reads.length,4);assert.equal(queue.pending,false);
    assert.equal(await queue.poll(),false);reads[3](true);assert.equal(await after,true);
    assert.equal(reads.length,4);
});
