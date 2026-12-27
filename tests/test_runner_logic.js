const assert = require('node:assert/strict');
const {test} = require('node:test');
const {Run, STEP, LANES} = require('../static/js/runner.js');

const fresh = () => {
    const run = new Run(() => .5);
    run.entities=[]; run.nextRow=Infinity; return run;
};
const steps = (run,n) => {for(let i=0;i<n;i++) run.step(STEP);};

test('lane controls agree with physical left and right; cannot go past road',()=>{
    const r=fresh();
    r.action('left'); steps(r,20); assert.equal(r.lane,0); assert.equal(r.x,LANES[0]);
    r.action('left');steps(r,20);assert.equal(r.lane,0);
    r.action('right');r.action('right');steps(r,40);assert.equal(r.x,LANES[2]);
    r.action('right');steps(r,20);assert.equal(r.lane,2);
});
test('hurdle collides at standing height, but correct jump clears it',()=>{
    const standing=fresh();standing.entities=[{kind:'hurdle',lane:1,distance:5}];steps(standing,30);assert.equal(standing.over,true);
    const jump=fresh();jump.entities=[{kind:'hurdle',lane:1,distance:5}];jump.action('jump');steps(jump,30);assert.equal(jump.over,false);
    steps(jump,80);assert.equal(jump.y,0);assert.equal(jump.vy,0);
});
test('gate blocks upright player and allows sliding; block requires another lane',()=>{
    const gate=fresh();gate.entities=[{kind:'gate',lane:1,distance:4}];steps(gate,25);assert.equal(gate.over,true);
    const slide=fresh();slide.entities=[{kind:'gate',lane:1,distance:4}];slide.action('slide');steps(slide,40);assert.equal(slide.over,false);
    const block=fresh();block.entities=[{kind:'block',lane:1,distance:9}];block.action('left');steps(block,50);assert.equal(block.over,false);
});
test('coins are counted exactly once; shoes, pizza and fries are collectible',()=>{
    const r=fresh();r.entities=[{kind:'coin',lane:1,distance:.5}];steps(r,2);assert.equal(r.coins,1);
    steps(r,50);assert.equal(r.coins,1);
    r.collect({kind:'shoes'});assert.equal(r.shoes,7);assert.equal(r.speed,Math.min(42,18+r.distance/95)+3);
    r.collect({kind:'fries'});assert.equal(r.shield,3);
    r.collect({kind:'pizza'});assert.equal(r.fly,8);assert.equal(r.y,5.3);
});
test('shield is spent once per collision and expiration leaves landing grace',()=>{
    const r=fresh();r.collect({kind:'fries'});
    r.entities=[1,4,7,10].map(distance=>({kind:'block',lane:1,distance}));
    steps(r,8);assert.equal(r.shield,2);
    steps(r,28);assert.equal(r.shield,0);assert.equal(r.over,true);
    const fly=fresh();fly.collect({kind:'pizza'});fly.fly=.005;
    fly.entities=[{kind:'block',lane:1,distance:.2}];
    fly.step(STEP);assert.equal(fly.over,false);assert.ok(fly.grace>1);
});
test('every obstacle row leaves a safe lane, collectibles do not overlap an obstacle',()=>{
    let seed=42;
    const r=new Run(()=>{seed=(1664525*seed+1013904223)>>>0;return seed/2**32;});
    r.entities=[];r.distance=999;
    for(let i=0;i<2000;i++){
        r.entities=[];r.row(1100);
        const hazards=r.entities.filter(e=>['hurdle','gate','block'].includes(e.kind));
        assert.ok(hazards.length<3);
        assert.equal(new Set(r.entities.map(e=>e.lane)).size,r.entities.length);
    }
});
test('physics depends on game time, not visual frame count; bad delta ignored and reset clears state',()=>{
    const r=fresh();r.step(99);assert.equal(r.distance,0);
    steps(r,60);assert.ok(r.distance>=18&&r.distance<19);
    assert.ok(Math.abs(r.elapsed-1)<1e-8);
    r.action('right');r.collect({kind:'fries'});r.collect({kind:'coin'});r.reset();
    assert.equal(r.lane,1);assert.equal(r.coins,0);assert.equal(r.score,0);assert.equal(r.shield,0);assert.equal(r.elapsed,0);assert.equal(r.over,false);
});

test('three original scenic checkpoints follow distance, not time or score, and cycle',()=>{
    const {routeInfo,ROUTE_NAMES,ROUTE_LEG}=require('../static/js/runner.js');
    assert.equal(routeInfo(0).name,ROUTE_NAMES[0]);
    assert.equal(routeInfo(ROUTE_LEG-.1).remaining,1);
    assert.equal(routeInfo(ROUTE_LEG).name,ROUTE_NAMES[1]);
    assert.equal(routeInfo(ROUTE_LEG*2).index,2);
    assert.equal(routeInfo(ROUTE_LEG*3).name,ROUTE_NAMES[0]);
    assert.equal(routeInfo(ROUTE_LEG*3).lap,3);
    const r=fresh();r.distance=ROUTE_LEG-.1;r.step(STEP);
    assert.deepEqual(r.drainEvents(),[{kind:'checkpoint',index:1}]);
    assert.equal(r.score,Math.floor(r.distance/2));
    steps(r,20);assert.deepEqual(r.drainEvents(),[]);
});

test('pickup, shield, obstacle and landing feedback are bounded, consumed once and reset',()=>{
    const r=fresh();r.entities=[{kind:'coin',lane:1,distance:.5}];steps(r,3);
    assert.deepEqual(r.drainEvents(),[{kind:'coin'}]);assert.equal(r.coins,1);
    r.action('jump');r.action('jump');assert.deepEqual(r.drainEvents(),[{kind:'jump'}]);
    steps(r,60);assert.deepEqual(r.drainEvents(),[{kind:'touchdown'}]);
    r.collect({kind:'fries'});assert.deepEqual(r.drainEvents(),[{kind:'fries'}]);
    r.entities=[{kind:'block',lane:1,distance:r.distance+.4}];steps(r,3);
    assert.deepEqual(r.drainEvents(),[{kind:'absorbed',obstacle:'block'}]);assert.equal(r.shield,2);
    r.shield=0;r.entities=[{kind:'gate',lane:1,distance:r.distance+.4}];steps(r,3);
    assert.deepEqual(r.drainEvents(),[{kind:'collision',obstacle:'gate'}]);assert.equal(r.lastHit,'gate');
    for(let i=0;i<100;i++)r.emit('test');assert.equal(r.events.length,32);
    r.reset();assert.equal(r.lastHit,null);assert.deepEqual(r.drainEvents(),[]);
});
