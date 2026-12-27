/* Telemetry remains best-effort and bounded even with a hung connection and
 * rapid replays; never confuse a late result with a different game run. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(require('node:path').join(__dirname, '../static/js/game-stats.js'), 'utf8');
(async () => {
    const calls = [], timers = [], listeners={};
    const window={addEventListener:(name,fn)=>listeners[name]=fn};
    const flush = async () => {for(let n=0;n<40;n++) await Promise.resolve();};
    let next=1;
    const context={window,AbortController,Promise,Number,JSON,
        setTimeout:fn=>{timers.push(fn);return timers.length-1;},
        clearTimeout:i=>{delete timers[i];},
        fetch:(url, options)=>new Promise((resolve,reject)=>{
            const call={url,body:JSON.parse(options.body),options,resolve,reject};calls.push(call);
            options.signal.addEventListener('abort',()=>reject(new Error('timeout')),{once:true});
            call.finish=()=>resolve({ok:true,json:async()=>url.endsWith('start')?{session_id:next++}:{status:'ok'}});
        })
    };
    vm.runInNewContext(source,context);
    const stats=window.RestoGameStats.create('game-3d');
    for(let i=0;i<1000;i++) stats.start();
    await flush();
    assert.equal(calls.length,1);
    // Expire the original network request; it never gets retried or closed
    // using an invented ID. At most one other admitted start remains queued.
    timers.filter(Boolean).forEach(fn=>fn());
    await flush();
    assert.equal(calls.length,2);
    calls[1].finish();
    await flush();
    assert.equal(calls.length,3);
    assert.deepEqual(calls[2].body,{session_id:1});
    calls[2].finish();
    await flush();
    const restarted=stats.start();
    await flush();
    assert.equal(calls.length,4);
    calls[3].finish();
    assert.equal(await restarted,2);
    const closed=stats.end();
    await flush();
    assert.deepEqual(calls[4].body,{session_id:2});
    calls[4].finish(); await closed;
    assert.equal(calls.length,5);
    assert(calls.every(c=>c.options.credentials==='same-origin' && c.options.keepalive));
    assert(calls.filter(c=>c.url.endsWith('start')).every(c=>Object.keys(c.body).length===1 && c.body.game_id==='game-3d'));
    console.log('Telemetry timeout, bounded restart queue and exact session close PASS');
})().catch(err=>{console.error(err);process.exitCode=1;});
