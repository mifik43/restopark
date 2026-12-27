const assert = require('node:assert/strict');
const {test} = require('node:test');
const {Run, STEP, LANES, OBSTACLES, POWER_GAP, POWER_FIRST, POWER_DURATION, BRIDGES, bridgeAt, bridgeForLap} = require('../static/js/runner.js');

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
test('cart collides at standing height, but correct jump clears it',()=>{
    const standing=fresh();standing.entities=[{kind:'cart',lane:1,distance:5}];steps(standing,30);assert.equal(standing.over,true);
    const jump=fresh();jump.entities=[{kind:'cart',lane:1,distance:5}];jump.action('jump');steps(jump,30);assert.equal(jump.over,false);
    steps(jump,80);assert.equal(jump.y,0);assert.equal(jump.vy,0);
});
test('gate blocks upright player and allows sliding; truck requires another lane',()=>{
    const gate=fresh();gate.entities=[{kind:'gate',lane:1,distance:4}];steps(gate,25);assert.equal(gate.over,true);
    const slide=fresh();slide.entities=[{kind:'gate',lane:1,distance:4}];slide.action('slide');steps(slide,40);assert.equal(slide.over,false);
    const truck=fresh();truck.entities=[{kind:'truck',lane:1,distance:9}];truck.action('left');steps(truck,50);assert.equal(truck.over,false);
});
test('coins are counted exactly once; shoes, pizza and fries are collectible',()=>{
    const r=fresh();r.entities=[{kind:'coin',lane:1,distance:.5}];steps(r,2);assert.equal(r.coins,1);
    steps(r,50);assert.equal(r.coins,1);
    r.collect({kind:'shoes'});assert.equal(r.shoes,POWER_DURATION.shoes);assert.equal(r.speed,Math.min(42,18+r.distance/95)+3);
    r.collect({kind:'fries'});assert.equal(r.shield,1);
    r.collect({kind:'pizza'});assert.equal(r.fly,POWER_DURATION.pizza);assert.equal(r.y,5.3);
});
test('shield spends one charge, expires in five seconds and landing gets bounded grace',()=>{
    const r=fresh();r.collect({kind:'fries'});r.collect({kind:'fries'});
    assert.equal(r.shield,1);
    r.entities=[1,10].map(distance=>({kind:'tractor',lane:1,distance}));
    steps(r,8);assert.equal(r.shield,0);assert.equal(r.shieldTime,0);
    steps(r,28);assert.equal(r.over,true);
    const expiry=fresh();expiry.collect({kind:'fries'});
    steps(expiry,Math.ceil((POWER_DURATION.fries+.1)/STEP));
    assert.equal(expiry.shield,0);assert.equal(expiry.shieldTime,0);
    const fly=fresh();fly.collect({kind:'pizza'});fly.fly=.005;
    fly.entities=[{kind:'truck',lane:1,distance:.2}];
    fly.step(STEP);assert.equal(fly.over,false);assert.equal(fly.grace,POWER_DURATION.landing);
});

test('every obstacle row leaves a safe lane, collectibles do not overlap an obstacle',()=>{
    let seed=42;
    const r=new Run(()=>{seed=(1664525*seed+1013904223)>>>0;return seed/2**32;});
    r.entities=[];r.distance=999;
    for(let i=0;i<2000;i++){
        r.entities=[];r.row(1100);
        const hazards=r.entities.filter(e=>Boolean(OBSTACLES[e.kind]));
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
    r.entities=[{kind:'tractor',lane:1,distance:r.distance+.4}];steps(r,3);
    assert.deepEqual(r.drainEvents(),[{kind:'absorbed',obstacle:'tractor'}]);assert.equal(r.shield,0);
    r.shield=0;r.entities=[{kind:'gate',lane:1,distance:r.distance+.4}];steps(r,3);
    assert.deepEqual(r.drainEvents(),[{kind:'collision',obstacle:'gate'}]);assert.equal(r.lastHit,'gate');
    for(let i=0;i<100;i++)r.emit('test');assert.equal(r.events.length,32);
    r.reset();assert.equal(r.lastHit,null);assert.deepEqual(r.drainEvents(),[]);
});

test('rare powers are separated by a hard distance gap, not merely lucky random draws',()=>{
    // Adversarial RNG: requests a bonus every row. The gap still wins.
    const run=new Run(()=>.01), specials=[];
    run.entities=[];
    for(let d=0;d<12000;d+=16){
        run.entities=[];run.row(d);
        const item=run.entities.find(e=>['pizza','fries','shoes'].includes(e.kind));
        if(item)specials.push(item.distance);
    }
    assert.ok(specials.length>5);
    assert.ok(specials[0]>=POWER_FIRST);
    for(let i=1;i<specials.length;i++)assert.ok(specials[i]-specials[i-1]>=POWER_GAP);
    for(const d of specials)assert.equal(bridgeAt(d),null);
    assert.ok(specials.length<=Math.ceil(12000/POWER_GAP));
    run.reset();assert.equal(run.lastPowerSpawn,-Infinity);
    // Seeded stream: all six vehicle types occur, and powers remain much
    // less frequent than the previous 27 percent of rows.
    let seed=381;
    const r=new Run(()=>{seed=(1664525*seed+1013904223)>>>0;return seed/2**32;});
    const kinds=new Set();let powers=0, rows=0;
    for(let d=28;d<160000;d+=26){
        r.entities=[];r.row(d);rows++;
        for(const e of r.entities){if(OBSTACLES[e.kind])kinds.add(e.kind);if(['pizza','fries','shoes'].includes(e.kind))powers++;}
    }
    assert.deepEqual([...kinds].sort(),Object.keys(OBSTACLES).sort());
    assert.ok(powers/rows<.085 && powers/rows>.015);
});

test('vehicle collision extends through the entire length and leaves an adjacent lane clear',()=>{
    for(const kind of ['car','tractor','truck','van']){
        const h=OBSTACLES[kind], r=fresh();
        r.entities=[{kind,lane:1,distance:h.depth/2+.24+.3}];
        steps(r,3);assert.equal(r.over,true,kind); // front of hazard, before its center
        const safe=fresh();safe.entities=[{kind,lane:1,distance:9}];
        safe.action('right');steps(safe,60);assert.equal(safe.over,false,kind);
    }
    // Passing the back of a long vehicle is still unsafe; a short cart
    // and a low barrier retain their jump/slide affordances.
    const late=fresh();late.entities=[{kind:'truck',lane:1,distance:-1.6}];
    late.step(STEP);assert.equal(late.over,true);
});

test('bridges are bounded sections, emit entry/exit once and share normal lanes',()=>{
    for(let i=0;i<9;i++){
        const b=bridgeForLap(i), local=BRIDGES[i%3];
        assert.equal(b.start,i*180+local.start);assert.equal(b.end,i*180+local.end);
        assert.equal(bridgeAt(b.start-.001),null);assert.equal(bridgeAt(b.start).id,i);
        assert.equal(bridgeAt(b.end-.001).name,local.name);assert.equal(bridgeAt(b.end),null);
    }
    const r=fresh();const b=bridgeForLap(0);
    r.distance=b.start-.1;r.step(STEP);
    assert.deepEqual(r.drainEvents(),[{kind:'bridge-enter',name:b.name}]);
    r.action('left');steps(r,18);assert.equal(r.x,LANES[0]);assert.equal(r.over,false);
    r.drainEvents();r.distance=b.end-.1;r.step(STEP);
    assert.deepEqual(r.drainEvents(),[{kind:'bridge-exit',name:b.name}]);
    steps(r,10);assert.deepEqual(r.drainEvents(),[]);
});
