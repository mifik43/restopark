/* Скандиk: pure gameplay model and local Canvas perspective renderer.
 * All time quantities are in seconds, distance is in game-world units.
 * No CDN, external assets, WebGL requirement or background audio. */
(function () {
    'use strict';
    const LANES = [-2.25, 0, 2.25];
    const STEP = 1 / 60;
    const MAX_DISTANCE = 90; // Physics and obstacle spawn range
    const LANDSCAPE_DISTANCE = 182; // Scenic depth only, never alters collision or spawning
    // A continuous path across all worlds. Subtract the current tangent so
    // the camera/hero stay centered at z=0. The bounded smooth projection
    // leaves lateral room for all three lanes even on narrow phones.
    const curveWave=d=>13*Math.sin(d/33+.3)+6*Math.sin(d/18-.5);
    const curveTangent=d=>13/33*Math.cos(d/33+.3)+6/18*Math.cos(d/18-.5);
    function bendFromCamera(distance,z,origin,tangent){
        const cap=.235*Math.max(3,z+12);
        return cap*Math.tanh((curveWave(distance+z)-origin-tangent*z)/cap);
    }
    function roadBend(distance,z){
        return bendFromCamera(distance,z,curveWave(distance),curveTangent(distance));
    }
    function depthSamples(near,far){
        if(!Number.isFinite(near)||!Number.isFinite(far)||far<=near)return [];
        const samples=[near];
        for(let z=near;z<far;){
            z=Math.min(far,z+(z<24?1.7:z<70?3.5:6.5));
            samples.push(z);
        }
        return samples;
    }
    function stampCount(mask){
        return ((mask&1)!==0)+((mask&2)!==0)+((mask&4)!==0);
    }
    const LOCAL_LOOP_LIMIT=999999;
    // The postcards are cosmetic checkpoints; distance, score and obstacle
    // difficulty use the original fixed-step simulation, not the renderer.
    const ROUTE_LEG = 180;
    const ROUTE_NAMES = ['Солнечная деревня', 'Медовый лес', 'Долина фонариков'];
    const ROUTE_CIRCLE=ROUTE_LEG*ROUTE_NAMES.length;
    function routeInfo(distance) {
        const lap = Math.floor(Math.max(0, distance) / ROUTE_LEG);
        const progress = (Math.max(0, distance) % ROUTE_LEG) / ROUTE_LEG;
        return {lap, index: lap % ROUTE_NAMES.length, name: ROUTE_NAMES[lap % ROUTE_NAMES.length],
            next: ROUTE_NAMES[(lap+1) % ROUTE_NAMES.length], progress,
            remaining: Math.ceil(ROUTE_LEG*(1-progress)), meters: Math.floor(Math.max(0, distance))};
    }
    // Each route has a genuine deck crossing over a river; the same three
    // lanes continue across it. Absolute bridge ranges also drive rendering.
    const BRIDGES = [
        {start:94,end:134,name:'Ивовый мост',type:'stone'},
        {start:77,end:118,name:'Лесной мост',type:'wood'},
        {start:104,end:145,name:'Мост фонариков',type:'lantern'}
    ];
    function bridgeForLap(lap) {
        if(lap<0)return null;
        const theme=lap%BRIDGES.length, b=BRIDGES[theme], offset=lap*ROUTE_LEG;
        return {id:lap,theme,name:b.name,type:b.type,start:b.start+offset,end:b.end+offset};
    }
    function bridgeAt(distance) {
        if(distance<0)return null;
        const b=bridgeForLap(Math.floor(distance/ROUTE_LEG));
        return distance>=b.start&&distance<b.end?b:null;
    }
    // Volumes agree with the drawn vehicle length/width. Short carts can be
    // jumped, overhead road barriers slid under; lane changes clear tall traffic.
    const OBSTACLES = {
        cart: {bottom:0,top:.92,width:1.55,depth:1.50,hint:'Перепрыгни тележку или уйди в соседнюю полосу.', cue:'up'},
        gate: {bottom:1.28,top:1.72,width:1.70,depth:.45,hint:'Под шлагбаумом можно проскользить.',cue:'down'},
        car: {bottom:0,top:2.05,width:1.72,depth:3.25,hint:'Обходи машины по свободной полосе.',cue:'side'},
        tractor: {bottom:0,top:2.82,width:1.88,depth:3.50,hint:'Обходи тракторы по свободной полосе.',cue:'side'},
        truck: {bottom:0,top:3.30,width:1.84,depth:4.65,hint:'Грузовику нужна свободная соседняя полоса.',cue:'side'},
        van: {bottom:0,top:2.62,width:1.77,depth:3.60,hint:'Обходи фургоны по свободной полосе.',cue:'side'}
    };
    const POWER_GAP=230, POWER_FIRST=70;
    const POWER_DURATION={shoes:4,pizza:3,fries:5,landing:.8};
    const clamp = (v, min, max) => Math.min(max, Math.max(min, v));
    const laneX = lane => LANES[lane];

    class Run {
        constructor(random = Math.random) {
            this.random = random;
            this.reset();
        }

        reset() {
            this.lane = 1; this.x = 0; this.y = 0; this.vy = 0;
            this.distance = 0; this.coins = 0; this.score = 0; this.elapsed = 0;
            this.slide = 0; this.shoes = 0; this.fly = 0; this.shield = 0; this.shieldTime = 0; this.grace = 0; this.flyLane = 1;
            this.entities = []; this.events = []; this.over = false; this.lastHit = null;
            this.nextRow = 28; this.nextFlyRow = 0; this.lastPowerSpawn=-Infinity;
            this.stampsMask=0;this.completedLoops=0;
            this.entities.push({kind: 'coin', lane: 1, distance: 18});
        }

        // Bounded feedback, separate from gameplay and from telemetry.
        // Consume once after each simulation frame; no renderer-dependent RNG.
        emit(kind, data = {}) {
            this.events.push({kind, ...data});
            if (this.events.length > 32) this.events.shift();
        }
        drainEvents() { return this.events.splice(0); }

        action(action) {
            if (this.over) return;
            if (action === 'left' || action === 'right') {
                const previous = this.lane;
                this.lane = clamp(this.lane + (action === 'left' ? -1 : 1), 0, 2);
                if (previous !== this.lane) this.emit('move');
            } else if (action === 'jump' && this.fly <= 0 && this.y <= 0 && this.slide <= 0 && this.vy <= 0) {
                this.vy = this.shoes > 0 ? 16.8 : 13.2; this.emit('jump');
            } else if (action === 'slide' && this.fly <= 0 && this.y <= 0 && this.slide <= 0 && this.vy <= 0) {
                this.slide = .8; this.emit('slide');
            }
        }

        row(at) {
            const blocked = new Set(), r = this.random(), lane = Math.floor(this.random()*3);
            // At least one lane is always open. At most two vehicles share
            // a row, and adjacent rows leave time for two lateral lane changes.
            const count = at>280 && r<.19 ? 2 : r<.72 ? 1 : 0;
            for(let i=0;i<count;i++){
                const index=(lane+i)%3;blocked.add(index);
                const choice=this.random();
                const kind=choice<.19?'cart':choice<.31?'gate':choice<.55?'car':choice<.75?'tractor':choice<.9?'truck':'van';
                this.entities.push({kind,lane:index,distance:at});
            }
            const free=[0,1,2].filter(index=>!blocked.has(index));
            const bonusLane=free[Math.floor(this.random()*free.length)], bonus=this.random();
            // Coins remain reliable lane guides; powers are rare and separated
            // by world distance, not just independent random chances.
            let kind='coin';
            if(at>=POWER_FIRST && at-this.lastPowerSpawn>=POWER_GAP &&
                !bridgeAt(at) && bonus<.085){
                kind=bonus<.045?'shoes':bonus<.065?'pizza':'fries';
                this.lastPowerSpawn=at;
            }
            this.entities.push({kind,lane:bonusLane,distance:at});
        }

        get speed() {
            return Math.min(42, 18 + this.distance / 95) + (this.shoes > 0 ? 3 : 0);
        }

        collect(item) {
            if(item.kind==='coin'||item.kind==='skyCoin')this.coins++;
            else if(item.kind==='shoes')this.shoes=POWER_DURATION.shoes;
            else if(item.kind==='pizza'){
                this.fly=POWER_DURATION.pizza;this.y=5.3;this.vy=0;this.slide=0;
                this.flyLane=this.lane;this.nextFlyRow=this.distance+18;
            }else if(item.kind==='fries'){
                // One impact or five seconds. Never accumulates charges.
                this.shield=1;this.shieldTime=POWER_DURATION.fries;
            }
            this.emit(item.kind);
        }

        step(dt = STEP) {
            if (this.over || !(dt > 0) || dt > .04) return;
            const prev = this.distance;
            const flying = this.fly > 0;
            this.distance += this.speed * dt;
            this.elapsed += dt;
            const decay = key => { this[key] = Math.max(0, this[key] - dt); };
            decay('slide'); decay('shoes'); decay('fly'); decay('grace');decay('shieldTime');
            if(this.shield && this.shieldTime<=0){this.shield=0;this.emit('shield-expired');}
            if (flying && this.fly === 0) {
                // A short visible landing grace prevents an unavoidable obstacle at touchdown.
                this.grace = POWER_DURATION.landing; this.vy = 0; this.emit('landing');
            }
            const target = laneX(this.lane);
            this.x += clamp(target - this.x, -12 * dt, 12 * dt);
            if (this.fly > 0) this.y = 5.3;
            else if (this.y > 0 || this.vy > 0) {
                this.y += this.vy * dt;
                this.vy -= 32 * dt;
                if (this.y <= 0) {
                    this.y = 0; this.vy = 0; this.emit('touchdown');
                }
            }
            while (this.nextRow < this.distance + MAX_DISTANCE) {
                this.row(this.nextRow);
                // Even at maximum speed there is time for a lane change or chosen action.
                this.nextRow += Math.max(16, this.speed * .84);
            }
            if (this.fly > 0) {
                while (this.nextFlyRow < this.distance + 40) {
                    this.entities.push({kind: 'skyCoin', lane: this.flyLane, distance: this.nextFlyRow});
                    this.flyLane = this.flyLane === 1 ? (this.random() < .5 ? 0 : 2) : 1;
                    this.nextFlyRow += 13;
                }
            }
            // Resolve swept depth at a fixed, bounded physics step. The avatar's y denotes its feet.
            // Collision shape reflects its drawn full-height head or compact sliding posture.
            for (const entity of this.entities) {
                if (entity.hit) continue;
                const z0 = entity.distance - prev, z = entity.distance - this.distance;
                const hazard=OBSTACLES[entity.kind];
                const reach=hazard?hazard.depth/2+.24:1;
                if(z>reach||z0< -reach)continue;
                const dx=Math.abs(this.x-laneX(entity.lane));
                if (hazard) {
                    if (this.fly > 0 || this.grace > 0 || dx >= hazard.width/2+.31) continue;
                    const top = this.y + (this.slide > 0 ? .79 : 1.78);
                    if (this.y >= hazard.top || top <= hazard.bottom) continue;
                    entity.hit = true;
                    if (this.shield > 0) {
                        this.shield=0; this.shieldTime=0; this.emit('absorbed', {obstacle: entity.kind});
                    } else {
                        this.lastHit = entity.kind; this.emit('collision', {obstacle: entity.kind});
                        this.over = true; break;
                    }
                } else {
                    const air = entity.kind === 'skyCoin';
                    if (dx >= .76 || air !== (this.fly > 0)) continue;
                    if (Math.abs(this.y - (air ? 5.3 : 0)) > 1.05) continue;
                    entity.hit = true;
                    this.collect(entity);
                }
            }
            if(!this.over){
                const checkpoint = Math.floor(this.distance / ROUTE_LEG);
                if(checkpoint!==Math.floor(prev/ROUTE_LEG)){
                    this.emit('checkpoint',{index:checkpoint});
                    if(checkpoint>0&&checkpoint%ROUTE_NAMES.length===0){
                        this.completedLoops++;
                        this.emit('circuit',{count:this.completedLoops});
                    }
                }
                const beforeBridge=bridgeAt(prev), bridge=bridgeAt(this.distance);
                if(bridge && bridge.id!==beforeBridge?.id)this.emit('bridge-enter',{name:bridge.name});
                if(beforeBridge&&beforeBridge.id!==bridge?.id){
                    const bit=1<<beforeBridge.theme,stampNew=!(this.stampsMask&bit);
                    this.stampsMask|=bit;
                    this.emit('bridge-exit',{name:beforeBridge.name,stampNew,stamps:stampCount(this.stampsMask)});
                }
            }
            this.entities = this.entities.filter(item => !item.hit &&
                item.distance >= this.distance - 8 && (item.kind !== 'skyCoin' || this.fly > 0));
            this.score = Math.floor(this.distance / 2) + this.coins * 10;
        }
    }

    // Export only the simulation in Node for deterministic mechanics regression tests.
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = {Run, STEP, LANES, OBSTACLES, ROUTE_LEG, ROUTE_NAMES, routeInfo, BRIDGES, bridgeAt, bridgeForLap, POWER_GAP, POWER_FIRST, POWER_DURATION, roadBend, depthSamples, stampCount, ROUTE_CIRCLE};
        return;
    }

    const canvas = document.getElementById('runnerCanvas');
    const ctx = canvas.getContext('2d');
    const overlay = document.getElementById('gameOverlay');
    const title = document.getElementById('overlayTitle');
    const message = document.getElementById('overlayMessage');
    const startButton = document.getElementById('startButton');
    const restartButton = document.getElementById('restartButton');
    const pauseButton = document.getElementById('pauseButton');
    const controls = [...document.querySelectorAll('[data-action]')];
    const scoreEl = document.getElementById('scoreSpan');
    const bestEl = document.getElementById('bestSpan');
    const coinsEl = document.getElementById('coinCounter');
    const allEl = document.getElementById('skandiCounter');
    const powerEl = document.getElementById('powerState');
    const routeEl = document.getElementById('routeName');
    const detailsEl = document.getElementById('routeDetails');
    const progressEl = document.getElementById('routeProgress');
    const eventEl = document.getElementById('worldEvent');
    const passportEl=document.getElementById('routePassport');
    const stampEls=[...passportEl.querySelectorAll('[data-stamp]')];
    const passportCountEl=document.getElementById('passportCount');
    const loopEl=document.getElementById('passportLoop');
    const savedPassportEl=document.getElementById('savedPassport');
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    let motion = !reducedMotion.matches;
    const particles = [];
    let noticeUntil = 0, notice = '', popup = null;
    if (!ctx) {
        title.textContent = 'Игра недоступна на этом устройстве';
        message.textContent = 'Нужна поддержка Canvas. Попробуй другую игру.';
        startButton.disabled = true;
        return;
    }

    const stats = window.RestoGameStats?.create('game-3d') ?? {start(){}, end(){}, resume(){}};
    const run = new Run();
    const readCount = key => {
        try {
            const value = Number(localStorage.getItem(key));
            return Number.isSafeInteger(value) && value >= 0 ? value : 0;
        } catch { return 0; }
    };
    const writeCount = (key, value) => { try { localStorage.setItem(key, String(value)); } catch {} };
    let totalCoins = readCount('totalSkandiCoins'), best = readCount('restopark:runner:best');
    const readPassportNumber=(key,max)=>{
        try{
            const raw=localStorage.getItem(key);
            if(typeof raw!=='string'||raw.length>8||!/^(0|[1-9][0-9]*)$/.test(raw))return 0;
            const value=Number(raw);
            return Number.isSafeInteger(value)&&value<=max?value:0;
        }catch{return 0;}
    };
    const readStamps=()=>readPassportNumber('restopark:runner:route-stamps',7);
    const readLoops=()=>readPassportNumber('restopark:runner:route-loops',LOCAL_LOOP_LIMIT);
    let savedStamps=readStamps(),savedLoops=readLoops(),accountedStamps=-1,accountedLoops=-1;
    let accountedCoins = 0, state = 'idle', raf = 0, last = null, debt = 0, hudAt = -1, needsNewSession = false, savedBest = best, lastBestWrite = 0;
    let width = 1, height = 1, focal = 1, horizon = .32;
    const uiStatus = 'Редкие бонусы: 👟 4 с · 🍕 3 с · 🍟 1 удар или 5 с';

    function record(force = false) {
        if (run.coins > accountedCoins) {
            totalCoins = Math.min(Number.MAX_SAFE_INTEGER, Math.max(totalCoins, readCount('totalSkandiCoins')) + run.coins - accountedCoins);
            accountedCoins = run.coins;
            writeCount('totalSkandiCoins', totalCoins);
        }
        // Collectible postcards are only a local game achievement. Merge
        // bounded values across tabs, and never let storage alter simulation.
        if(run.stampsMask!==accountedStamps){
            accountedStamps=run.stampsMask;
            const combined=savedStamps|readStamps()|run.stampsMask;
            if(combined!==savedStamps){savedStamps=combined;writeCount('restopark:runner:route-stamps',savedStamps);}
        }
        if(run.completedLoops!==accountedLoops){
            accountedLoops=run.completedLoops;
            const loops=Math.min(LOCAL_LOOP_LIMIT,Math.max(savedLoops,readLoops(),run.completedLoops));
            if(loops!==savedLoops){savedLoops=loops;writeCount('restopark:runner:route-loops',savedLoops);}
        }
        best = Math.max(run.score,best);
        // Persist the rising score at most once per second; flush on exit/restart.
        const now = performance.now();
        if (best>savedBest && (force || now-lastBestWrite >= 1000)) {
            best = Math.max(best, readCount('restopark:runner:best'));
            writeCount('restopark:runner:best', best); savedBest=best; lastBestWrite=now;
        }
    }

    function hud(force = false) {
        if (!force && run.elapsed - hudAt < .13) return;
        hudAt = run.elapsed;
        scoreEl.textContent = run.score;
        bestEl.textContent = best;
        coinsEl.textContent = run.coins;
        allEl.textContent = Math.floor(totalCoins / 100);
        allEl.title = 'Всего монет: ' + totalCoins;
        allEl.setAttribute('aria-label', Math.floor(totalCoins / 100) + ' условных блюд, всего ' + totalCoins + ' монет');
        const effects = [];
        if (run.shoes > 0) effects.push('👟 Прыжок ' + Math.ceil(run.shoes) + ' с');
        if (run.fly > 0) effects.push('🍕 Полёт ' + Math.ceil(run.fly) + ' с');
        if (run.shield > 0) effects.push('🍟 Щит: 1 удар · '+Math.ceil(run.shieldTime)+' с');
        if (run.grace > 0) effects.push('Приземление');
        const status = effects.join(' · ') || uiStatus;
        if (powerEl.textContent !== status) powerEl.textContent = status;
        const route = routeInfo(run.distance);
        if (routeEl.textContent !== route.name) routeEl.textContent = route.name;
        const bridge=bridgeAt(run.distance);
        const details = route.meters+' м · '+(bridge?bridge.name:'до следующего этапа '+route.remaining+' м');
        if (detailsEl.textContent !== details) detailsEl.textContent = details;
        progressEl.value = route.progress * 100;
        progressEl.setAttribute('aria-valuetext', route.name + ': ' + Math.floor(route.progress*100) + '%');
        const stamps=stampCount(run.stampsMask);
        for(let i=0;i<stampEls.length;i++){
            stampEls[i].classList.toggle('earned',Boolean(run.stampsMask&(1<<i)));
        }
        const stampText=stamps+'/3 печати',loopsText='Круг '+run.completedLoops;
        if(passportCountEl.textContent!==stampText)passportCountEl.textContent=stampText;
        if(loopEl.textContent!==loopsText)loopEl.textContent=loopsText;
        const savedText='Паспорт на устройстве: '+stampCount(savedStamps)+'/3 · рекорд кругов: '+savedLoops;
        if(savedPassportEl.textContent!==savedText)savedPassportEl.textContent=savedText;
        const liveNotice = run.elapsed < noticeUntil ? notice : '';
        if (eventEl.textContent !== liveNotice) eventEl.textContent = liveNotice;
    }

    const projectionOffsets=new Map(),meshDepths=new Map();
    let curveOrigin=0,curveSlope=0;
    function project(x,y,z) {
        const scale=focal/Math.max(3,z+12);
        let bend=projectionOffsets.get(z);
        if(bend===undefined){bend=bendFromCamera(run.distance,z,curveOrigin,curveSlope);projectionOffsets.set(z,bend);}
        return {x:width/2+(x+bend)*scale,y:horizon+(4.9-y)*scale,s:scale};
    }
    function polygon(points, color, outline, outlineWidth = 1) {
        ctx.beginPath();
        points.forEach((point, index) => index ? ctx.lineTo(point.x, point.y) : ctx.moveTo(point.x, point.y));
        ctx.closePath(); ctx.fillStyle = color; ctx.fill();
        if (outline) { ctx.strokeStyle = outline; ctx.lineWidth = outlineWidth; ctx.stroke(); }
    }
    function meshSamples(near,far){
        if(far-near<8)return depthSamples(near,far);
        const key=near+':'+far;
        let samples=meshDepths.get(key);
        if(!samples){samples=depthSamples(near,far);meshDepths.set(key,samples);}
        return samples;
    }
    function flatRect(l,r,near,far,y,color){
        const depths=meshSamples(near,far);
        if(!depths.length)return;
        ctx.beginPath();
        for(let i=0;i<depths.length;i++){
            const p=project(l,y,depths[i]);
            if(i===0)ctx.moveTo(p.x,p.y);else ctx.lineTo(p.x,p.y);
        }
        for(let i=depths.length-1;i>=0;i--){
            const p=project(r,y,depths[i]);ctx.lineTo(p.x,p.y);
        }
        ctx.closePath();ctx.fillStyle=color;ctx.fill();
    }
    function sideRect(x,low,high,near,far,color){
        const depths=meshSamples(near,far);
        if(!depths.length)return;
        ctx.beginPath();
        for(let i=0;i<depths.length;i++){
            const p=project(x,low,depths[i]);
            if(i===0)ctx.moveTo(p.x,p.y);else ctx.lineTo(p.x,p.y);
        }
        for(let i=depths.length-1;i>=0;i--){
            const p=project(x,high,depths[i]);ctx.lineTo(p.x,p.y);
        }
        ctx.closePath();ctx.fillStyle=color;ctx.fill();
    }
    function box(x, y, z, w, h, depth, colors) {
        const l = x - w / 2, r = x + w / 2, near = z - depth / 2, far = z + depth / 2;
        const a = project(l,y,near), b = project(r,y,near);
        const c = project(r,y+h,near), d = project(l,y+h,near);
        const e = project(l,y+h,far), f = project(r,y+h,far);
        if (x > 0) polygon([a,d,e,project(l,y,far)], colors[1]);
        else if (x < 0) polygon([b,c,f,project(r,y,far)], colors[1]);
        polygon([a,b,c,d], colors[0], '#17243a88');
        polygon([d,c,f,e], colors[2]);
    }
    function ellipse(x, y, rx, ry, color) {
        ctx.fillStyle = color; ctx.beginPath();
        ctx.ellipse(x,y,Math.max(rx,.001),Math.max(ry,.001),0,0,Math.PI*2); ctx.fill();
    }
    // All scenery is drawn from simple original geometric shapes. The
    // deterministic decoration stream never calls the gameplay random source.
    const PALETTES = [
        {sky:'#5cb4d3', skyMid:'#aee0de', horizon:'#ffdf9f', farPeak:'#a7c7c6', peakShade:'#86afbd', ridge:'#7eb9ad', hills:'#43978b', ground:'#67a984', groundHaze:'#9cbe99', groundNear:'#477f63', verge:'#b9d98e', road:'#374d65', edge:'#fae1a4', ink:'#213c55', cloud:'#fff8eb', sun:'#fff0af', house:'#efad76', roof:'#d36858', pine:'#388b73', trim:'#f3d9a0'},
        {sky:'#478caa', skyMid:'#a1d0c1', horizon:'#e8e4ae', farPeak:'#9ab9bb', peakShade:'#759eaa', ridge:'#70ae9d', hills:'#337f70', ground:'#4a926d', groundHaze:'#86b69b', groundNear:'#285e53', verge:'#99c289', road:'#354e60', edge:'#fbe0a4', ink:'#163b4b', cloud:'#f5f6db', sun:'#fff0a1', house:'#dfbd72', roof:'#ba654b', pine:'#206e60', trim:'#e5bf7d'},
        {sky:'#252955', skyMid:'#75658e', horizon:'#f6ae87', farPeak:'#8c7d9d', peakShade:'#675d89', ridge:'#74669b', hills:'#4b557f', ground:'#4c697e', groundHaze:'#878b9b', groundNear:'#293f61', verge:'#9b92a1', road:'#2c3858', edge:'#ffd796', ink:'#22304b', cloud:'#eed1da', sun:'#ffe7bb', house:'#c489ae', roof:'#86659b', pine:'#475875', trim:'#ffd58a'}
    ];
    const hash = n => {
        let v = Math.imul((n | 0) ^ 0x79a5134e, 2654435761);
        v ^= v >>> 16; v = Math.imul(v, 1597334677); v ^= v >>> 15;
        return (v >>> 0) / 4294967296;
    };
    function mixColor(a,b,t) {
        const av=parseInt(a.slice(1),16), bv=parseInt(b.slice(1),16);
        const mix=(shift)=>Math.round(((av>>shift)&255)*(1-t)+((bv>>shift)&255)*t);
        return 'rgb('+mix(16)+','+mix(8)+','+mix(0)+')';
    }
    function palette() {
        const route=routeInfo(run.distance), a=PALETTES[route.index];
        const fraction=clamp((route.progress-.79)/.21,0,1);
        if (fraction<=0) return a;
        const t=fraction*fraction*(3-2*fraction), b=PALETTES[(route.index+1)%PALETTES.length];
        return Object.fromEntries(Object.keys(a).map(k=>[k,mixColor(a[k],b[k],t)]));
    }
    function rrect(x,y,w,h,r,color,outline) {
        const radius=Math.max(0,Math.min(r,w/2,h/2));
        ctx.beginPath();ctx.moveTo(x+radius,y);ctx.lineTo(x+w-radius,y);
        ctx.quadraticCurveTo(x+w,y,x+w,y+radius);ctx.lineTo(x+w,y+h-radius);
        ctx.quadraticCurveTo(x+w,y+h,x+w-radius,y+h);ctx.lineTo(x+radius,y+h);
        ctx.quadraticCurveTo(x,y+h,x,y+h-radius);ctx.lineTo(x,y+radius);
        ctx.quadraticCurveTo(x,y,x+radius,y);ctx.closePath();
        ctx.fillStyle=color;ctx.fill();
        if(outline){ctx.strokeStyle=outline;ctx.lineWidth=.035;ctx.stroke();}
    }
    function stroke(points,color,size) {
        ctx.beginPath();points.forEach((p,i)=>i?ctx.lineTo(p[0],p[1]):ctx.moveTo(p[0],p[1]));
        ctx.strokeStyle=color;ctx.lineWidth=size;ctx.lineCap='round';ctx.lineJoin='round';ctx.stroke();
    }
    function star(x,y,r,color) {
        const points=[];
        for(let i=0;i<10;i++){
            const angle=-Math.PI/2+i*Math.PI/5, d=i%2?r*.43:r;
            points.push({x:x+Math.cos(angle)*d,y:y+Math.sin(angle)*d});
        }
        polygon(points,color);
    }
    function hills(color, amplitude, baseline, spacing, parallax, seed, rounded=false) {
        // Wrapped silhouette follows world travel at two different rates.
        const offset=motion?run.distance*parallax:0, shift=offset%spacing, begin=Math.floor(offset/spacing);
        const points=[{x:-spacing,y:height}];
        for(let i=-1;i<Math.ceil(width/spacing)+2;i++){
            const x=i*spacing-shift;
            points.push({x,y:baseline-amplitude*(.22+.78*hash(begin+i+seed))});
            points.push({x:x+spacing*.52,y:baseline-amplitude*(.12+.35*hash(begin+i+seed*3))});
        }
        points.push({x:width+spacing,y:height});
        if(!rounded){polygon(points,color);return;}
        ctx.beginPath();ctx.moveTo(points[0].x,points[0].y);ctx.lineTo(points[1].x,points[1].y);
        for(let i=1;i<points.length-2;i++){
            const a=points[i],b=points[i+1];
            ctx.quadraticCurveTo(a.x,a.y,(a.x+b.x)/2,(a.y+b.y)/2);
        }
        const last=points[points.length-1];ctx.lineTo(last.x,last.y);ctx.closePath();
        ctx.fillStyle=color;ctx.fill();
    }
    function cloud(x,y,size,color) {
        ellipse(x,y,size*.9,size*.29,color);ellipse(x-size*.32,y-size*.17,size*.43,size*.38,color);
        ellipse(x+size*.22,y-size*.21,size*.49,size*.43,color);
    }
    function mountainRange(c,seed){
        const spacing=Math.max(65,width*.19),shift=(run.distance*.12+curveTangent(run.distance)*width*.045)%spacing;
        const baseline=horizon+2, heightRange=horizon*.64;
        for(let i=-1;i<Math.ceil(width/spacing)+2;i++){
            const rand=hash(seed+i*13), x=i*spacing-shift, peakX=x+spacing*(.40+hash(seed+i*31)*.23), peakY=baseline-heightRange*(.48+rand*.52);
            const left={x:x-spacing*.28,y:baseline},right={x:x+spacing*1.22,y:baseline},peak={x:peakX,y:peakY};
            polygon([left,peak,right],c.farPeak);
            polygon([peak,{x:peakX+spacing*.12,y:peakY+(baseline-peakY)*.45},right,{x:peakX+spacing*.11,y:baseline}],c.peakShade);
            // The very distant facets are soft and not visual obstacles.
            if(rand>.38){
                const y=peakY+(baseline-peakY)*.26;
                polygon([peak,{x:peakX-spacing*.12,y},{x:peakX+spacing*.025,y:y-spacing*.035},{x:peakX+spacing*.13,y}],c.skyMid);
            }
        }
        const mist=ctx.createLinearGradient(0,horizon*.40,0,horizon);
        mist.addColorStop(0,'#eaddbd00');mist.addColorStop(1,'#eaddbd2c');
        ctx.fillStyle=mist;ctx.fillRect(0,horizon*.40,width,horizon*.60);
    }
    function drawSky(c){
        const route=routeInfo(run.distance),g=ctx.createLinearGradient(0,0,0,horizon+Math.max(30,height*.1));
        g.addColorStop(0,c.sky);g.addColorStop(.57,c.skyMid);g.addColorStop(1,c.horizon);
        ctx.fillStyle=g;ctx.fillRect(0,0,width,height);
        const moonAlpha=route.index===2?clamp(route.progress*8,0,1):0;
        if(moonAlpha){
            ctx.save();ctx.globalAlpha=moonAlpha*.87;
            for(let i=0;i<42;i++){
                const x=hash(i+901)*width,y=hash(i+1850)*horizon*.70,r=1+hash(i+318)*1.5;
                if(i%7===0)star(x,y,r*1.25,'#fff2cd');else ellipse(x,y,r*.58,r*.58,'#fff2d6');
            }
            ctx.restore();
        }
        const radius=Math.min(width,height)*.062, sx=width*.78,sy=horizon*.31;
        const halo=ctx.createRadialGradient(sx,sy,radius*.35,sx,sy,radius*2.7);
        halo.addColorStop(0,route.index===2?'#ffebc35c':'#fff3bd98');
        halo.addColorStop(1,'#fff5ce00');
        ctx.fillStyle=halo;ctx.beginPath();ctx.arc(sx,sy,radius*2.7,0,Math.PI*2);ctx.fill();
        ellipse(sx,sy,radius,radius,c.sun);
        if(route.index===2){
            ctx.save();ctx.beginPath();ctx.arc(sx,sy,radius,0,Math.PI*2);ctx.clip();
            ellipse(sx+radius*.31,sy-radius*.21,radius*.89,radius*.89,c.sky);
            ctx.restore();
        }
        const drift=motion?run.distance*.31:0,span=width+200;
        ctx.save();ctx.globalAlpha=.57;
        for(let i=0;i<5;i++){
            const px=((width*.25*i+34-drift*(.51+i*.13))%span+span)%span-100;
            const y=horizon*(.18+hash(70+i)*.40),s=Math.max(13,Math.min(58,width*.079))*(.62+hash(i+438)*.70);
            cloud(px,y+s*.09,s,c.skyMid); cloud(px,y,s*.96,c.cloud);
        }
        ctx.restore();
        mountainRange(c,route.index===2?127:91);
        hills(c.ridge,height*.16,horizon+height*.015,Math.max(56,width*.19),.20,101,true);
        hills(c.hills,height*.10,horizon+height*.011,Math.max(45,width*.13),.44,277,true);
        // Birds follow a separate gentle sky path; the night sky instead has stars.
        if(route.index!==2){
            for(let i=0;i<5;i++){
                const span=width+110,px=((width*.19+i*21+(motion?run.distance*.42:0))%span+span)%span-55;
                const py=horizon*.40+i%2*13,w=Math.max(2.4,width*.0048);
                const flap=motion?Math.sin(run.elapsed*4+i)*w*.55:0;
                stroke([[px-w*1.6,py-w*.4+flap],[px,py+w*.5],[px+w*1.6,py-w*.4-flap]],'#476b7e',Math.max(1,width*.0016));
            }
        }
    }
    function shadow(x,z,rx=.8,color='#17395150') {
        const p=project(x,.02,z);ellipse(p.x,p.y,p.s*rx,p.s*rx*.30,color);
    }
    function visibleBridges() {
        const first=Math.max(0,Math.floor((run.distance-8)/ROUTE_LEG));
        const last=Math.floor((run.distance+LANDSCAPE_DISTANCE)/ROUTE_LEG), result=[];
        for(let lap=first;lap<=last;lap++){
            const b=bridgeForLap(lap),near=Math.max(-8,b.start-run.distance),far=Math.min(LANDSCAPE_DISTANCE,b.end-run.distance);
            if(far>near)result.push({...b,near,far});
        }
        // Far landscape features first.
        return result.sort((a,b)=>b.start-a.start);
    }
    function drawWater(bridges) {
        for(const b of bridges){
            const {near,far}=b, c=PALETTES[b.theme];
            const bank= b.type==='wood'?'#9ca378':b.type==='lantern'?'#7a7c92':'#b8cd97';
            flatRect(-40,40,Math.max(-8,near-.8),Math.min(LANDSCAPE_DISTANCE,far+.8),.01,bank);
            const y0=project(0,-.26,far).y,y1=project(0,-.26,near).y;
            const water=ctx.createLinearGradient(0,y0,0,Math.max(y0+1,y1));
            const colors=b.type==='lantern'?['#527eae','#294e77']:b.type==='wood'?['#69babe','#3b93a4']:['#7cc4d3','#408dbc'];
            water.addColorStop(0,colors[0]);water.addColorStop(1,colors[1]);
            flatRect(-40,40,near,far,-.26,water);
            // Synced perspective reflections, seeded independently of gameplay.
            // Every segment is bounded to the river and off the road deck.
            const start=Math.floor((run.distance+near)/2.8);
            for(let slot=start;slot<=Math.ceil((run.distance+far)/2.8);slot++){
                const z=slot*2.8-run.distance;
                if(z<=near+.3||z>=far-.3||z>(width<420?92:118))continue;
                for(const side of [-1,1]){
                    for(let n=0;n<3;n++){
                        const seed=slot*97+n*31+side+900, x=side*(5.2+hash(seed)*17);
                        const drift=motion?Math.sin(run.elapsed*1.35+seed)*.35:0;
                        const a=project(x+drift,-.252,z),f=project(x+side*(.45+hash(seed+11)*2.1)+drift,-.252,z);
                        stroke([[a.x,a.y],[f.x,f.y]],b.type==='lantern'?'#ffd2935d':'#d7f0e57d',Math.max(.5,a.s*.035));
                    }
                }
            }
            // Riverbank reeds appear on the two ends of the crossing.
            for(const z of [b.start-run.distance-.35,b.end-run.distance+.35]){
                if(z<-8||z>MAX_DISTANCE)continue;
                for(const side of [-1,1]){
                    for(let i=0;i<5;i++){
                        const x=side*(5.0+i*1.2),p=project(x,0,z),s=p.s;
                        stroke([[p.x,p.y],[p.x-s*.18,p.y-s*.32]],c.pine,Math.max(.5,s*.06));
                        stroke([[p.x+s*.14,p.y],[p.x+s*.24,p.y-s*.40]],'#bdc58a',Math.max(.5,s*.06));
                    }
                }
            }
        }
    }
    function drawDeck(bridges) {
        for(const b of bridges){
            const {near,far}=b, wooden=b.type==='wood',lit=b.type==='lantern';
            const edge=wooden?'#866850':lit?'#4c6789':'#b9b19e';
            // Real raised deck sides, above the water surface. The three
            // walkable lanes extend straight across, without phantom gaps.
            for(const x of [-4.25,4.25]){
                sideRect(x,-.38,0,near,far,edge);
            }
            flatRect(-4.25,4.25,near,far,.018,wooden?'#ae885e':lit?'#384d70':'#59666d');
            flatRect(-3.42,3.42,near,far,.026,wooden?'#9a7958':lit?'#36476a':'#526169');
            const stride=wooden?1.8:5.0;
            const first=Math.ceil((run.distance+near-b.start)/stride);
            for(let n=first;n<Math.ceil((run.distance+far-b.start)/stride);n++){
                const z=b.start+n*stride-run.distance;
                if(z>=near&&z+.04<=far&&(z<92||n%2===0)){
                    flatRect(-4.24,4.24,z,z+(wooden?.10:.065),.033,wooden?'#594c49':'#b6c3cb35');
                    if(wooden)flatRect(-4.24,4.24,z+.10,Math.min(far,z+.16),.035,'#e3bf8a70');
                }
            }
            for(const z of [b.start-run.distance,b.end-run.distance]){
                if(z>-7.8&&z<MAX_DISTANCE-.3){
                    flatRect(-4.25,4.25,z-.24,z+.24,.041,lit?'#f4cb82':'#dfd0aa');
                    flatRect(-3.30,3.30,z-.12,z+.12,.043,'#dee2d1');
                }
            }
        }
    }
    function beam(x,y,b,color,thickness=.11){
        const {near,far}=b;
        flatRect(x-thickness/2,x+thickness/2,near,far,y,color);
    }
    function bridgeRails(bridges) {
        for(const b of bridges){
            const wooden=b.type==='wood',lit=b.type==='lantern',c=PALETTES[b.theme],step=wooden?3.5:4.7;
            const rail=wooden?'#795c48':lit?'#547c8b':'#dbcdaf',shadowColor=wooden?'#523f36':lit?'#344d6a':'#8f9289',highlight=wooden?'#d7ae7b':lit?'#8eb6b2':'#f1e7c9';
            for(const side of [-1,1]){
                const x=side*4.02;
                // Rail beams are beyond the usable lanes, including on mobile.
                const p0=project(x,.85,b.near);
                sideRect(x,.22,.39,b.near,b.far,shadowColor);
                sideRect(x,.77,.98,b.near,b.far,rail);
                beam(x,.99,b,highlight,.21);
                if(!wooden)sideRect(x,.44,.56,b.near,b.far,highlight);
                const first=Math.floor((run.distance+b.near-b.start)/step);
                const last=Math.ceil((run.distance+b.far-b.start)/step);
                for(let n=last;n>=first;n--){
                    const at=b.start+n*step,z=at-run.distance;
                    if(at< b.start-.001||at>b.end+.001||z<b.near-.01||z>b.far+.01)continue;
                    const thick=wooden?.24:lit?.19:.36;
                    if(z>(width<420?76:105)){
                        // Posts stay present at depth; their tiny cap/tassel
                        // details are deliberately omitted below pixel scale.
                        frontRect(x,.57,z,thick,1.14,.02,rail);
                        continue;
                    }
                    box(x,0,z,thick,1.14,thick,[rail,shadowColor,highlight]);
                    if(wooden){
                        const end=Math.min(b.far,z+step);
                        if(end>z+.05){
                            const points=[];
                            for(let i=0;i<=6;i++){
                                const f=i/6,q=project(x,.69-Math.sin(f*Math.PI)*.17,z+(end-z)*f);
                                points.push([q.x,q.y]);
                            }
                            stroke(points,'#f2d2a0',Math.max(.6,p0.s*.027));
                        }
                    }else if(lit&&n%2===0)drawLamp(x,z,c,true);
                    else if(!lit){
                        box(x,1.13,z,.44,.11,.44,[highlight,shadowColor,'#f4edda']);
                        frontRect(x,.76,z-.19,.20,.10,.018,'#b19b7e');
                    }
                }
                // Entry piers distinguish each architecture, without an
                // overhead collision or any reduction of lane width.
                for(const at of [b.start,b.end]){
                    const z=at-run.distance;
                    if(z<-7.5||z>MAX_DISTANCE)continue;
                    box(x,0,z,.58,wooden?1.65:1.55,.62,[rail,shadowColor,highlight]);
                    box(x,wooden?1.64:1.54,z,.74,.15,.78,[highlight,shadowColor,highlight]);
                    if(lit)drawLamp(x,z,c,true);
                    else if(wooden){
                        const top=project(x,1.83,z),s=top.s;
                        polygon([{x:top.x-s*.24,y:top.y},{x:top.x,y:top.y-s*.34},{x:top.x+s*.24,y:top.y}],shadowColor);
                    } else {
                        const top=project(x,1.74,z),s=top.s;
                        ellipse(top.x,top.y,s*.22,s*.20,highlight);
                    }
                }
            }
        }
    }
    function drawRoad(c,bridges){
        const floor=ctx.createLinearGradient(0,horizon,0,height);
        floor.addColorStop(0,c.groundHaze);floor.addColorStop(.28,c.ground);floor.addColorStop(1,c.groundNear);
        ctx.fillStyle=floor;ctx.fillRect(0,horizon,width,height-horizon);
        drawFields();
        // Curved short meadow ribbons outside shoulders, not in lanes.
        for(let slot=Math.floor((run.distance+LANDSCAPE_DISTANCE)/10);slot>=Math.floor((run.distance-8)/10);slot--){
            const z=slot*10-run.distance;
            if(z<-8||z>LANDSCAPE_DISTANCE||(z>90&&slot%2))continue;
            const theme=routeInfo(Math.max(0,slot*10)).index;
            if(theme===0)continue;
            for(const side of [-1,1]){
                const x=side*(7+hash(slot*13+side)*8),w=2.3+hash(slot*19-side)*3.2;
                flatRect(x-w,x+w,Math.max(-8,z-3.8),z,.008,theme===2?'#b8b2c019':'#b8d2a321');
            }
        }
        flatRect(-4.75,-3.52,-8,LANDSCAPE_DISTANCE,.01,c.verge);
        flatRect(3.52,4.75,-8,LANDSCAPE_DISTANCE,.01,c.verge);
        drawWater(bridges);
        flatRect(-3.75,3.75,-8,LANDSCAPE_DISTANCE,0,c.road);
        // Atmospheric distance fade on the road, still aligned to every lane.
        flatRect(-3.74,3.74,90,LANDSCAPE_DISTANCE,.008,'#d7e3dd22');
        flatRect(-3.74,3.74,132,LANDSCAPE_DISTANCE,.009,'#dbe8de20');
        drawDeck(bridges);
        flatRect(-3.75,-3.48,-8,LANDSCAPE_DISTANCE,.04,c.edge);
        flatRect(3.48,3.75,-8,LANDSCAPE_DISTANCE,.04,c.edge);
        flatRect(-1.11,1.11,-8,LANDSCAPE_DISTANCE,.01,'#ffffff08');
        for(let z=LANDSCAPE_DISTANCE-run.distance%8,i=0;z>-8;z-=8,i++) {
            if(z>112&&i%2)continue;
            for(const x of [-1.125,1.125])
                flatRect(x-.04,x+.04,Math.max(-8,z-3),z,.035,'#e1e5d6');
            for(const x of [-4.25,4.25]) {
                if(bridgeAt(run.distance+z)||bridgeAt(run.distance+z-1.6))continue;
                // Short tiles along each verge emphasize travel in perspective.
                flatRect(x-.20,x+.20,Math.max(-8,z-1.6),z,.025,'#fdf2d45c');
            }
        }
        // A warm small directional chevron on every lane, spaced far apart.
        for(let z=MAX_DISTANCE-run.distance%36;z>1;z-=36) {
            for(const x of LANES) {
                polygon([project(x-.35,.04,z-1.1),project(x,.04,z+.7),project(x+.35,.04,z-1.1),
                    project(x,.04,z-.48)],'#c6dcdf60');
            }
        }
    }
    function drawTree(x,z,scale,c,variant) {
        shadow(x,z,scale*.86);
        box(x,0,z,.23*scale,1.0*scale,.24*scale,['#95654b','#715345','#bb8c65']);
        if(variant%2===0) {
            const base=project(x,.98*scale,z), s=base.s*scale;
            for(let i=0;i<3;i++){
                polygon([{x:base.x,y:base.y-s*(1.77+i*.3)},{x:base.x-s*(.91-i*.18),y:base.y-s*i*.56},{x:base.x+s*(.91-i*.18),y:base.y-s*i*.56}],i%2?c.hills:c.pine);
            }
            ellipse(base.x-.19*s,base.y-1.19*s,.25*s,.19*s,'#ffffff14');
        } else {
            const p=project(x,1.32*scale,z),s=p.s*scale;
            ellipse(p.x-.44*s,p.y-.16*s,.64*s,.66*s,c.pine);
            ellipse(p.x+.44*s,p.y-.14*s,.64*s,.68*s,c.pine);
            ellipse(p.x,p.y-.53*s,.82*s,.8*s,c.hills);
            ellipse(p.x-.25*s,p.y-.68*s,.37*s,.33*s,'#fff2b635');
            if(variant%4===1) {
                for(const [a,b] of [[-.43,-.23],[.47,-.28],[.15,-.91]])
                    ellipse(p.x+a*s,p.y+b*s,.105*s,.1*s,'#ffcf6f');
            }
        }
    }
    function drawHouse(x,z,c,variant) {
        const w=2.3,h=1.95+(variant%3)*.22,d=1.75,near=z-d/2,far=z+d/2,l=x-w/2,r=x+w/2;
        shadow(x,z,1.75);
        box(x,0,z,w,h,d,[c.house,c.roof,c.trim]);
        polygon([project(l-.15,h,z-d*.6),project(x,h+.85,z-d*.6),project(r+.15,h,z-d*.6)],c.roof,c.ink);
        polygon([project(l-.15,h,near),project(x,h+.85,near),project(x,h+.85,far),project(l-.15,h,far)],c.roof);
        // Lit windows and a cozy doorway, projected to the front wall.
        const a=project(x-.63,h*.62,near-.02), b=project(x+.63,h*.62,near-.02), scale=a.s;
        for(const p of [a,b]) {
            rrect(p.x-scale*.29,p.y-scale*.26,scale*.58,scale*.51,scale*.045,'#fdf0b5');
            stroke([[p.x-scale*.25,p.y],[p.x+scale*.25,p.y]],'#845c5f',Math.max(1,scale*.035));
            stroke([[p.x,p.y-scale*.23],[p.x,p.y+scale*.23]],'#845c5f',Math.max(1,scale*.035));
        }
        const door=project(x,.02,near-.03);
        rrect(door.x-scale*.34,door.y-scale*.91,scale*.68,scale*.91,scale*.08,c.ink);
        ellipse(door.x+scale*.18,door.y-scale*.39,scale*.042,scale*.042,'#ffd57b');
    }
    function drawLamp(x,z,c,festive) {
        shadow(x,z,.45);
        box(x,0,z,.12,2.4,.15,[c.ink,'#233047',c.trim]);
        const p=project(x,2.44,z),s=p.s;
        if(festive) {
            // Glowing lanterns come from two hanging round panels.
            ellipse(p.x,p.y,s*.57,s*.58,'#ffd36b24');
            ellipse(p.x,p.y,s*.31,s*.36,'#ec875a');
            ellipse(p.x,p.y,s*.20,s*.30,'#ffdb8d');
            ctx.fillStyle=c.ink;ctx.fillRect(p.x-s*.22,p.y-s*.39,s*.44,s*.08);
            ctx.fillRect(p.x-s*.22,p.y+s*.33,s*.44,s*.07);
            stroke([[p.x,p.y+s*.37],[p.x,p.y+s*.61]],'#eec880',s*.055);
        } else {
            box(x,2.36,z,.57,.40,.48,['#ffe8ae',c.trim,'#fff0c4']);
            box(x,2.76,z,.68,.10,.55,[c.ink,c.roof,c.trim]);
        }
    }
    function meadow(side,z,c,seed,theme) {
        // Small repeated patches of grass, forest mushrooms and fireflies use
        // seeded coordinates, not collision entities or the gameplay RNG.
        for(let i=0;i<3;i++){
            const x=side*(6.65+hash(seed+i*37)*3.9),depth=z+hash(seed+i*71)*2;
            if(depth<-6)return;
            const p=project(x,.02,depth),s=p.s;
            ellipse(p.x,p.y,s*.55,s*.13,'#24495016');
            if(theme===1&&hash(seed+i+85)>.53){
                const cap=project(x,.27,depth);
                rrect(cap.x-s*.055,cap.y,s*.11,s*.26,s*.04,'#f3dbac');
                ellipse(cap.x,cap.y,s*.19,s*.095,'#edac71');
                ellipse(cap.x-s*.064,cap.y-s*.024,s*.029,s*.022,'#fff2c7');
            }else if(theme===2) {
                ellipse(p.x,p.y-s*.62,s*.13,s*.13,'#ffeaa329');
                ellipse(p.x,p.y-s*.62,s*.037,s*.037,'#ffeaa3');
            }else{
                stroke([[p.x-s*.12,p.y],[p.x-s*.25,p.y-s*.17]],c.pine,Math.max(.7,s*.04));
                stroke([[p.x,p.y],[p.x+s*.02,p.y-s*.24]],c.pine,Math.max(.7,s*.04));
                stroke([[p.x+s*.09,p.y],[p.x+s*.27,p.y-s*.15]],c.pine,Math.max(.7,s*.04));
            }
        }
    }
    function drawFlowers(x,z,c,seed) {
        const p=project(x,.13,z),s=p.s;
        for(let j=0;j<3;j++){
            const px=p.x+(hash(seed+j*23)-.5)*s*.68,py=p.y+(hash(seed+j*53)-.5)*s*.15;
            ellipse(px,py+s*.06,s*.09,s*.065,c.pine);
            ellipse(px,py,s*.066,s*.074,j%2?'#ffcd70':'#f9a58b');
        }
    }
    function sceneLaps(){
        const first=Math.max(0,Math.floor((run.distance-8)/ROUTE_LEG)),last=Math.floor((run.distance+LANDSCAPE_DISTANCE)/ROUTE_LEG);
        return Array.from({length:last-first+1},(_,i)=>first+i);
    }
    function drawFields(){
        // Golden grain and young green crops: discrete cultivated plots,
        // curved with the road and tapering away in genuine perspective.
        for(const lap of sceneLaps().reverse()){
            if(lap%3!==0)continue;
            const origin=lap*ROUTE_LEG;
            for(const [a,b,side] of [[4,38,-1],[38,78,1],[144,176,-1],[152,178,1]]){
                const near=Math.max(-8,origin+a-run.distance),far=Math.min(LANDSCAPE_DISTANCE,origin+b-run.distance);
                if(far<=near)continue;
                const l=side<0?-24:7.1,r=side<0?-7.1:24, grain=(a%2===0&&side<0);
                flatRect(l,r,near,far,.008,grain?'#b6b974':'#6a9c62');
                flatRect(l+.32,r-.32,near+.12,far-.12,.009,grain?'#c9bd79':'#8ab16f');
                const rowStep=near>90?3.9:near>55&&width<420?2.75:1.38;
                for(let x=l+.7;x<r-.35;x+=rowStep){
                    flatRect(x,x+.24,near+.18,far-.18,.012,grain?'#987d4c95':'#467f5f90');
                    flatRect(x+.31,x+.53,near+.18,far-.18,.013,grain?'#e7d39798':'#b0c88a80');
                }
                for(const z of [near,far]){
                    flatRect(l,r,Math.max(near,z-.18),Math.min(far,z+.18),.017,grain?'#e4d7a2':'#b3c58a');
                }
            }
        }
    }
    function distantGrove(x,z,c,seed){
        // A cheap silhouette past the obstacle horizon: no detailed meshes.
        const p=project(x,0,z),s=p.s;
        const count=z>122?2:3;
        for(let i=0;i<count;i++){
            const dx=(i-1)*s*.75,h=s*(1.15+hash(seed+i)*1.45),w=s*(.40+hash(seed+i+41)*.38);
            polygon([{x:p.x+dx-w,y:p.y},{x:p.x+dx,y:p.y-h},{x:p.x+dx+w,y:p.y}],i%2?c.ridge:c.hills);
            if(z<110)ellipse(p.x+dx,p.y,s*.09,s*.065,c.ridge);
        }
    }
    function drawFence(x,z,c,seed){
        const far=z+3.3,near=z-3.1;
        if(near<-8||far>LANDSCAPE_DISTANCE)return;
        for(const y of [.29,.64]){
            sideRect(x,y,y+.09,near,far,'#d9c18b');
            flatRect(x-.055,x+.055,near,far,y+.10,'#f5e0b0');
        }
        for(const depth of [far,z,near]){
            box(x,0,depth,.17,.89,.19,['#e2cb9c','#ad946d','#f7e5b6']);
            const q=project(x,.90,depth),s=q.s;
            polygon([{x:q.x-s*.095,y:q.y},{x:q.x,y:q.y-s*.14},{x:q.x+s*.095,y:q.y}],'#b49a7b');
        }
    }
    function drawBales(x,z,c,seed){
        for(let i=0;i<3;i++){
            const dx=(i%2)*.9,depth=z+Math.floor(i/2)*1.2,q=project(x+dx,.38,depth),s=q.s;
            ellipse(q.x,q.y+s*.33,s*.50,s*.13,'#324f4260');
            ellipse(q.x,q.y,s*.49,s*.39,'#c39350');
            ellipse(q.x-s*.09,q.y-s*.035,s*.37,s*.31,'#ebc577');
            for(let n=0;n<3;n++){
                ctx.strokeStyle='#b48a51';ctx.lineWidth=Math.max(.5,s*.026);
                ctx.beginPath();ctx.ellipse(q.x-s*.09,q.y-s*.035,s*(.105+n*.08),s*(.083+n*.066),-.25,0,Math.PI*1.83);ctx.stroke();
            }
        }
    }
    function drawWindmill(x,z,c){
        // Original timber mill, rotating cloth sails and a round stone base.
        const w=2.0,h=3.45,d=1.65,front=z-d/2;
        shadow(x,z,1.3,'#314e475e');
        const profile=[[-1.02,0],[-.81,2.95],[-.49,h],[.49,h],[.81,2.95],[1.02,0]];
        const p=profile.map(([dx,y])=>project(x+dx,y,front));
        const back=profile.map(([dx,y])=>project(x+dx,y,z+d/2));
        polygon([p[0],p[1],back[1],back[0]],'#ae9271');
        polygon([p[2],p[3],back[3],back[2]],'#f7e6be');
        polygon(p,'#e7d6ac','#866f5d',.8);
        for(let y=.32;y<2.8;y+=.31){
            const width=.91-y*.08;
            frontLine(x,front-.01,[[-width,y],[width,y]],'#c1b196',.025);
        }
        rearShape(x,front-.03,[[-.88,2.87],[-.55,3.44],[0,3.95],[.55,3.44],[.88,2.87]],'#ad644f','#674b51');
        const door=project(x,.52,front-.03),s=door.s;
        rrect(door.x-s*.27,door.y-s*.49,s*.54,s*.99,s*.21,'#53636a');
        ellipse(door.x+s*.17,door.y,s*.035,s*.035,'#f4ce79');
        const q=project(x,2.68,front-.11),k=q.s,phase=motion?run.elapsed*.69:.34;
        for(let i=0;i<4;i++){
            const t=phase+i*Math.PI/2,ux=Math.cos(t),uy=Math.sin(t),vx=-uy,vy=ux;
            const point=(r,w)=>({x:q.x+(ux*r+vx*w)*k,y:q.y+(uy*r+vy*w)*k});
            const tip=point(1.70,0), inner=point(.18,0);
            stroke([[inner.x,inner.y],[tip.x,tip.y]],'#745941',Math.max(1,k*.11));
            polygon([point(.39,.03),point(1.70,.03),point(1.70,.43),point(.57,.33)],'#fff0d0','#93744e',Math.max(.5,k*.022));
            for(let j=1;j<=4;j++){
                const r=.39+j*.24,a=point(r,.04),b=point(r,.35+(r-.9)*.05);
                stroke([[a.x,a.y],[b.x,b.y]],'#c2a77e',Math.max(.5,k*.027));
            }
        }
        ellipse(q.x,q.y,k*.17,k*.17,'#6d5645');
        ellipse(q.x,q.y,k*.09,k*.09,'#f9d99d');
    }
    function drawWaterfall(x,z,c){
        const base=project(x,.04,z),s=base.s;
        // Layered lichen-covered rocks and water pool off the playable road.
        ellipse(base.x,base.y,s*2.30,s*.48,'#306e79');
        ellipse(base.x-s*.11,base.y-s*.04,s*1.98,s*.34,'#7fc1c1');
        const rock=(dx,y,w,h,tone)=>rearShape(x+dx,z+.68,[
            [-w*.52,y],[-w*.59,y+h*.32],[-w*.39,y+h*.83],[-w*.10,y+h],
            [w*.43,y+h*.89],[w*.58,y+h*.39],[w*.46,y]],tone,'#47636a');
        rock(-.82,0,2.35,3.85,'#7f9296');rock(.80,0,2.10,3.38,'#617c83');
        rock(-1.22,0,1.44,1.51,'#819d99');rock(1.30,0,1.54,1.84,'#93a79e');
        rearShape(x,z+.52,[[-1.58,2.95],[-.87,3.50],[.48,3.43],[1.03,3.13],[.52,2.92],[-.76,3.04]],'#75a272');
        const a=project(x,3.44,z+.17),b=project(x,.13,z-.12),width=s*.52;
        const water=ctx.createLinearGradient(a.x,a.y,b.x,b.y);
        water.addColorStop(0,'#e3f3d9');water.addColorStop(.36,'#8bd3d0');water.addColorStop(1,'#5aa5b2');
        polygon([{x:a.x-width,y:a.y},{x:a.x+width,y:a.y},{x:b.x+width*1.32,y:b.y},{x:b.x-width*1.28,y:b.y}],water);
        for(let i=0;i<7;i++){
            const f=motion?(run.elapsed*.91+i*.146)%1:i/7,xp=a.x+(i%3-1)*width*.50,yp=a.y+(b.y-a.y)*f;
            stroke([[xp,yp],[xp+Math.sin(i)*s*.08,Math.min(b.y,yp+s*.43)]],'#e9fff0b0',Math.max(.7,s*.055));
        }
        for(let i=0;i<5;i++){
            const q=project(x+(i-2)*.31,.13+(i%2)*.14,z-.32);
            ellipse(q.x,q.y,s*.26,s*.13,'#def2e5ad');
        }
        for(let i=0;i<3;i++){
            const q=project(x+1.50+i*.34,.02,z-.4),k=q.s;
            stroke([[q.x,q.y],[q.x-k*.12,q.y-k*.42]],c.pine,Math.max(.7,k*.055));
            stroke([[q.x,q.y],[q.x+k*.18,q.y-k*.37]],'#b7d08b',Math.max(.7,k*.05));
        }
    }
    function drawRabbit(x,z,c){
        const y=motion?Math.max(0,Math.sin(run.elapsed*2.2+z*.08))*.055:0,p=project(x,y,z),s=p.s;
        shadow(x,z,.35,'#253f4e3b');
        ellipse(p.x-s*.13,p.y-s*.19,s*.26,s*.20,'#b89272');
        ellipse(p.x+s*.09,p.y-s*.35,s*.19,s*.19,'#d8b695');
        ellipse(p.x-s*.31,p.y-s*.23,s*.12,s*.105,'#f0e2c8');
        for(const dx of [.015,.20]){
            ctx.save();ctx.translate(p.x+dx*s,p.y-s*.53);ctx.rotate(dx>0?.25:-.18);
            ellipse(0,-s*.105,s*.062,s*.19,'#c7a284');
            ellipse(0,-s*.09,s*.028,s*.135,'#f2c5bd');ctx.restore();
        }
        ellipse(p.x+s*.19,p.y-s*.36,s*.035,s*.035,'#273b3d');
        ellipse(p.x+s*.25,p.y-s*.30,s*.045,s*.034,'#f2d5a9');
    }
    function drawPavilion(x,z,c){
        const w=2.95,depth=1.95,h=2.55,near=z-depth/2,far=z+depth/2;
        shadow(x,z,1.7,'#1c35595f');
        box(x,0,z,w+.45,.20,depth+.78,['#a89b9c','#676785','#cfbcb6']);
        for(const side of [-1,1])for(const q of [far-.10,near+.08]){
            box(x+side*w*.43,.20,q,.18,h-.20,.22,['#a86d72','#724c66','#f0b887']);
            box(x+side*w*.43,.25,q,.32,.16,.34,['#5c526f','#443f66','#b5a7a5']);
        }
        const roofShape=[[-w*.68,h-.10],[-w*.45,h+.31],[0,h+.76],[w*.45,h+.31],[w*.68,h-.10],[w*.49,h-.02],[0,h+.44],[-w*.49,h-.02]];
        rearShape(x,near-.16,roofShape,'#7c608c','#413f64');
        polygon([project(x-w*.68,h-.10,near-.16),project(x,h+.76,near-.16),project(x,h+.76,far+.18),project(x-w*.68,h-.10,far+.18)],'#9e79a7');
        const a=project(x,h+.80,near-.18);
        star(a.x,a.y,Math.max(2,a.s*.15),'#ffd27d');
        for(const side of [-1,0,1]){
            const p=project(x+side*w*.34,h-.38,near-.12),s=p.s,sway=motion?Math.sin(run.elapsed*1.5+side)*s*.03:0;
            const glow=ctx.createRadialGradient(p.x+sway,p.y,0,p.x+sway,p.y,s*.63);
            glow.addColorStop(0,'#ffe19a86');glow.addColorStop(1,'#ffb56600');
            ctx.fillStyle=glow;ctx.beginPath();ctx.arc(p.x+sway,p.y,s*.63,0,Math.PI*2);ctx.fill();
            stroke([[p.x,p.y-s*.26],[p.x+sway,p.y-s*.11]],'#ffd093',Math.max(.6,s*.035));
            ellipse(p.x+sway,p.y,s*.19,s*.24,'#ed8758');
            ellipse(p.x+sway,p.y,s*.115,s*.205,'#ffe3a2');
            stroke([[p.x+sway,p.y+s*.24],[p.x+sway,p.y+s*.37]],'#ffd293',Math.max(.6,s*.033));
        }
        // Warm reflection on the paving, away from obstacle and coin lanes.
        const glow=project(x,.23,z),s=glow.s;
        ellipse(glow.x,glow.y,s*1.18,s*.32,'#ffd3a228');
    }
    const LANDMARKS=[
        [{offset:50,side:1,x:8.1,kind:'mill'},{offset:71,side:-1,x:7.2,kind:'bales'},{offset:156,side:1,x:7.4,kind:'mill'}],
        [{offset:43,side:-1,x:8.0,kind:'waterfall'},{offset:58,side:1,x:5.25,kind:'rabbit'},{offset:149,side:-1,x:8.7,kind:'waterfall'}],
        [{offset:49,side:1,x:7.55,kind:'pavilion'},{offset:77,side:-1,x:7.8,kind:'pavilion'},{offset:159,side:1,x:7.6,kind:'pavilion'}]
    ];
    function visibleLandmarks(){
        const list=[];
        for(const lap of sceneLaps()){
            for(const entry of LANDMARKS[lap%3]){
                const at=lap*ROUTE_LEG+entry.offset,z=at-run.distance;
                if(z>=-6&&z<=LANDSCAPE_DISTANCE)list.push({...entry,at,z,theme:lap%3});
            }
        }
        return list;
    }
    function drawLandmark(item){
        const c=PALETTES[item.theme],x=item.side*item.x,z=item.z;
        if(z>(width<420?80:108)){
            const p=project(x,1.35,z),s=p.s;
            if(item.kind==='mill'){
                rrect(p.x-s*.5,p.y-s*1.35,s,s*2.7,s*.1,'#d7c6a2');
                const q=project(x,2.7,z);
                for(const angle of [0,Math.PI/2,Math.PI,Math.PI*1.5]){
                    stroke([[q.x,q.y],[q.x+Math.cos(angle)*s*1.25,q.y+Math.sin(angle)*s*1.25]],'#e9d8b8',Math.max(.7,s*.16));
                }
            }else if(item.kind==='waterfall'){
                polygon([{x:p.x-s*1.7,y:p.y+s*1.35},{x:p.x-s*.8,y:p.y-s*1.7},{x:p.x+s*.9,y:p.y-s*1.5},{x:p.x+s*1.7,y:p.y+s*1.35}],'#80969a');
                frontRect(x,1.67,z,1.0,2.65,.08,'#a5e0dc');
            }else if(item.kind==='pavilion'){
                for(const side of [-1,1])frontRect(x+side*1.2,1.35,z,.18,2.5,.04,'#b592a2');
                polygon([{x:p.x-s*1.6,y:p.y-s*.8},{x:p.x,y:p.y-s*1.8},{x:p.x+s*1.6,y:p.y-s*.8}],c.roof);
                ellipse(p.x,p.y-s*.58,s*.17,s*.17,'#ffe0a2');
            }else distantGrove(x,z,c,Math.floor(item.at));
            return;
        }
        if(item.kind==='mill')drawWindmill(x,z,c);
        else if(item.kind==='waterfall')drawWaterfall(x,z,c);
        else if(item.kind==='rabbit')drawRabbit(x,z,c);
        else if(item.kind==='bales')drawBales(x,z,c,Math.floor(item.at));
        else drawPavilion(x,z,c);
    }
    function roadside(){
        const spacing=12, start=Math.floor((run.distance+LANDSCAPE_DISTANCE)/spacing),end=Math.floor((run.distance-6)/spacing);
        const landmarks=visibleLandmarks(),decor=landmarks.map(item=>({z:item.z,landmark:item}));
        for(let slot=start;slot>=end;slot--){
            const at=slot*spacing,z=at-run.distance;
            if(z<-6||z>LANDSCAPE_DISTANCE||bridgeAt(at-4)||bridgeAt(at)||bridgeAt(at+3))continue;
            decor.push({slot,at,z});
        }
        decor.sort((a,b)=>b.z-a.z);
        for(const entry of decor){
            if(entry.landmark){drawLandmark(entry.landmark);continue;}
            const {slot,at,z}=entry,theme=routeInfo(Math.max(0,at)).index,c=PALETTES[theme];
            for(const side of [-1,1]){
                const seed=2*slot+(side>0?1:0),kind=Math.floor(hash(seed+117)*10),x=side*(5.2+hash(seed+327)*.6);
                if(landmarks.some(l=>l.side===side&&Math.abs(l.at-at)<6.7))continue;
                if(z>(width<420?72:MAX_DISTANCE)){
                    distantGrove(side*(6.35+hash(seed+301)*3.0),z,c,seed);
                    if(z<128&&width>=420)distantGrove(side*(10.2+hash(seed+72)*4.0),z+2,c,seed+57);
                    continue;
                }
                // A second, staggered row of varied woodland/field scenery
                // gives depth while leaving the shoulder visibly separate.
                if((theme===1 || kind>5)&&(width>=420||z<44))
                    drawTree(side*(8.1+hash(seed+728)*3.0),z+2,.84+hash(seed+44)*.61,c,kind+1);
                meadow(side,z,c,seed+231,theme);
                if(theme===0&&kind<5 || theme===2&&kind<3){
                    drawHouse(x+side*.65,z,c,kind);
                    if(theme===0&&kind%2===0)drawFence(side*8.15,z+2,c,seed);
                }else drawTree(x+side*.3,z,.72+hash(seed+57)*.5,c,kind);
                if(slot%2===0||theme===2)drawLamp(side*4.55,z-3,c,theme===2);
                if(theme!==2)drawFlowers(side*4.15,z,c,seed);
                else if(z>2&&z<48){
                    for(let i=0;i<3;i++){
                        const q=project(side*(5.1+hash(seed+i*19)*1.4),.45+hash(seed+i*31)*.85,z+i*.8),r=q.s*.07;
                        ellipse(q.x,q.y,r*2,r*2,'#ffe4a728');
                        ellipse(q.x,q.y,r*.48,r*.48,'#ffe2a1');
                    }
                }
            }
        }
    }
    function drawScenery() {
        const c=palette(),bridges=visibleBridges();drawSky(c);drawRoad(c,bridges);roadside();bridgeRails(bridges);
    }
    // Vehicles are original perspective meshes with tires, layered bodywork,
    // glazed cabins, lights and cargo. No photos, sprite downloads or fonts.
    const VEHICLE_PAINT=[
        ['#df665b','#a84149','#f5a281','#ffe2d1'],
        ['#409b9f','#286c7e','#8cd5cd','#ddf3e7'],
        ['#e8ae4e','#af7336','#ffdb83','#fff0c7'],
        ['#6488bd','#40568b','#a0bfed','#e3edf8'],
        ['#a67bb4','#714e89','#e1b4df','#f7d8ec']
    ];
    const vehColor=(item)=>VEHICLE_PAINT[Math.floor(hash(Math.floor(item.distance*11)+item.lane*503)*VEHICLE_PAINT.length)];
    function rearShape(x,z,points,color,outline) {
        polygon(points.map(([dx,y])=>project(x+dx,y,z)),color,outline,outline ? .32 : 1);
    }
    function frontRect(x,y,z,w,h,r,color) {
        const p=project(x,y,z),s=p.s;
        rrect(p.x-w*s/2,p.y-h*s/2,w*s,h*s,r*s,color);
    }
    function frontLine(x,z,points,color,thickness=.035) {
        const p=project(x,0,z);
        stroke(points.map(([dx,y])=>{const q=project(x+dx,y,z);return [q.x,q.y];}),color,Math.max(.7,p.s*thickness));
    }
    function wheel(x,z,radius,wide=.28) {
        const p=project(x,radius,z),s=p.s;
        ellipse(p.x,p.y,s*wide,s*radius,'#192a36');
        ellipse(p.x,p.y,s*wide*.76,s*radius*.80,'#3a4855');
        ellipse(p.x,p.y,s*wide*.43,s*radius*.50,'#8997a2');
        ellipse(p.x,p.y,s*wide*.19,s*radius*.22,'#d4d7cf');
        const q=project(x,radius*.14,z);
        stroke([[q.x-wide*s*.47,q.y],[q.x+wide*s*.47,q.y]],'#23323c',Math.max(1,s*.041));
    }
    function wheels(x,z,w,d,r,wide=.21,rearR=r) {
        for(const depth of [d*.29,-d*.35]){
            const radius=depth<0?rearR:r;
            for(const side of [-1,1]) wheel(x+side*(w*.5-wide*.53),z+depth,radius,wide);
        }
    }
    function shell(x,zn,zf,profile,frontProfile,paint) {
        // Rear face follows the visible outer contour; roof and the side
        // facing the viewing axis are actual projected facets.
        const rear=profile.map(([dx,y])=>project(x+dx,y,zn));
        const far=frontProfile.map(([dx,y])=>project(x+dx,y,zf));
        const n=rear.length, top=Math.floor(n/2)-1;
        for(let i=0;i<n-1;i++){
            const upper=i>=top-1&&i<=top+1;
            const face=x>=0?i<top:i>top;
            if(upper||face)polygon([rear[i],far[i],far[i+1],rear[i+1]],upper?paint[2]:paint[1],'#24374955',.55);
        }
        polygon(rear,paint[0],'#263b4e99',.65);
    }
    function tailLights(x,y,zn,w,height=.14) {
        for(const side of [-1,1]){
            frontRect(x+side*w*.32,y,zn,w*.22,height,.04,'#7d3446');
            frontRect(x+side*w*.32,y+.018,zn-.01,w*.17,height*.63,.025,'#ffb39e');
            frontRect(x+side*w*.39,y-.012,zn-.015,w*.062,height*.37,.016,'#fff0bd');
        }
    }
    function plate(x,y,z,w=.44) {
        frontRect(x,y,z,w,.16,.035,'#263847');
        frontRect(x,y+.008,z-.02,w*.81,.095,.025,'#e4e6d3');
        frontLine(x,z-.03,[[-w*.23,y],[w*.22,y]],'#89958d',.02);
    }
    function glass(x,zn,coords) {
        rearShape(x,zn,coords,'#203d56','#2e4d66');
        // One transparent diagonal reflection; narrow enough that windows
        // remain dark and clearly distinguishable from the body paint.
        const [l,b]=coords[0], [r,t]=coords[2];
        rearShape(x,zn-.012,[[l+.08,b+.035],[l+.23,b+.035],[r-.06,t-.03],[r-.19,t-.03]],'#a4d6e75b');
    }
    function drawCar(item,x,z,hazard) {
        const w=hazard.width,d=hazard.depth,h=hazard.top,paint=vehColor(item),zn=z-d/2,zf=z+d/2;
        wheels(x,z,w*.96,d,.34,.22);
        const p=[[-w*.44,.34],[-w*.50,.61],[-w*.48,h*.56],[-w*.33,h], [w*.33,h],[w*.48,h*.56],[w*.50,.61],[w*.44,.34]];
        const f=[[-w*.43,.34],[-w*.49,.61],[-w*.46,h*.48],[-w*.26,h*.86],[w*.26,h*.86],[w*.46,h*.48],[w*.49,.61],[w*.43,.34]];
        shell(x,zn+.08,zf-.05,p,f,paint);
        glass(x,zn+.065,[[-w*.36,h*.60],[w*.36,h*.60],[w*.26,h*.93],[-w*.26,h*.93]]);
        frontLine(x,zn+.04,[[-w*.23,h*.75],[w*.20,h*.75]],'#688a9e',.021);
        frontLine(x,zn+.04,[[-w*.34,h*.54],[w*.34,h*.54]],paint[1],.044);
        tailLights(x,h*.36,zn+.04,w,.20);
        frontRect(x,.41,zn,.83*w,.20,.06,'#2d4050');
        frontRect(x,.40,zn-.025,.68*w,.06,.025,'#c4cbd0');
        plate(x,.69,zn-.03,.46);
        // Visible sill and door handle along the closest side.
        const side=x>0?-1:1;
        const a=project(x+side*w*.48,h*.54,zn+.35), b=project(x+side*w*.47,h*.50,zf-.65);
        stroke([[a.x,a.y],[b.x,b.y]],paint[3],Math.max(.6,a.s*.035));
        const m=project(x+side*w*.49,h*.46,z+.28);
        stroke([[m.x-m.s*.10,m.y],[m.x+m.s*.10,m.y]],'#32485b',Math.max(.5,m.s*.041));
    }
    function drawVan(item,x,z,hazard) {
        const w=hazard.width,d=hazard.depth,h=hazard.top,paint=vehColor(item),zn=z-d/2,zf=z+d/2;
        wheels(x,z,w,d,.38,.235);
        const p=[[-w*.45,.45],[-w*.5,.68],[-w*.5,h-.24],[-w*.40,h], [w*.40,h],[w*.5,h-.24],[w*.5,.68],[w*.45,.45]];
        const f=[[-w*.45,.44],[-w*.49,.68],[-w*.46,h*.68],[-w*.36,h*.94],[w*.36,h*.94],[w*.46,h*.68],[w*.49,.68],[w*.45,.44]];
        shell(x,zn+.07,zf,p,f,paint);
        for(const side of [-1,1]){
            const dx=side*w*.235,ww=w*.36;
            glass(x+dx,zn+.04,[[-ww*.46,h*.51],[ww*.46,h*.51],[ww*.46,h*.88],[-ww*.46,h*.88]]);
            frontRect(x+side*w*.43,.79,zn+.03,w*.095,.34,.035,'#903a49');
            frontRect(x+side*w*.43,.84,zn+.01,w*.06,.17,.025,'#ff988f');
        }
        frontLine(x,zn+.02,[[0,.61],[0,h-.13]],paint[1],.035);
        frontLine(x,zn+.01,[[-w*.12,h*.43],[w*.12,h*.43]],'#263b4c',.06);
        frontRect(x,.44,zn,w*.88,.23,.06,'#273b50');
        plate(x,.70,zn-.025,.48);
        frontLine(x,zn+.025,[[-w*.37,h*.37],[w*.37,h*.37]],paint[3],.035);
    }
    function drawTruck(item,x,z,hazard) {
        const w=hazard.width,d=hazard.depth,h=hazard.top,paint=vehColor(item),zn=z-d/2,zf=z+d/2;
        wheels(x,z,w,d,.41,.25,.46);
        // The small cab is just ahead of the cargo body, visible on side lanes.
        const cabP=[[-w*.41,.55],[-w*.49,.78],[-w*.47,2.50],[-w*.34,2.76],[w*.34,2.76],[w*.47,2.50],[w*.49,.78],[w*.41,.55]];
        shell(x,z+.65,zf,cabP,cabP,paint);
        const side=x>0?-1:1;
        const sx=x+side*w*.47;
        polygon([project(sx,1.62,z+.83),project(sx,1.62,zf-.28),project(sx,2.48,zf-.38),project(sx,2.48,z+1.0)],'#203d56','#6c93aa',.6);
        box(x+side*w*.52,1.75,zf-.35,.15,.28,.19,['#354b62','#21364a','#8197a1']);
        const bodyP=[[-w*.43,.84],[-w*.50,1.05],[-w*.50,h-.14],[-w*.43,h],[w*.43,h],[w*.50,h-.14],[w*.50,1.05],[w*.43,.84]];
        const cargo=['#ece4d3','#b7c1c5','#f8f3e6','#d4e5e3'];
        shell(x,zn+.05,z+1.0,bodyP,bodyP,cargo);
        const frontZ=zn+.015;
        // Two articulated doors, hinges, colored corner reflectors.
        for(const dx of [-w*.23,w*.23]){
            frontRect(x+dx,2.11,frontZ,w*.40,2.23,.06,'#c0c6c2');
            frontRect(x+dx,2.11,frontZ-.02,w*.36,2.11,.05,'#e0dfd1');
            frontRect(x+dx,1.38,frontZ-.034,w*.29,.22,.025,paint[0]);
            frontLine(x+dx,frontZ-.04,[[-.03,1.12],[-.03,3.10]],'#738493',.035);
            for(const y of [1.22,2.96])frontRect(x+dx*2,y,frontZ-.045,.10,.19,.018,'#738493');
        }
        frontRect(x,.53,zn,w*.91,.22,.035,'#304655');
        tailLights(x,.72,zn-.02,w,.16);
        plate(x,.55,zn-.03,.46);
        for(const side2 of [-1,1]){
            frontRect(x+side2*w*.42,3.16,frontZ-.05,.10,.13,.025,'#f3bf67');
            frontLine(x+side2*w*.43,frontZ-.03,[[0,.94],[side2*.07,1.12]],paint[0],.06);
        }
        const sideNear=project(x+side*w*.5,1.08,zn+.12), sideFar=project(x+side*w*.5,1.08,z+.9);
        stroke([[sideNear.x,sideNear.y],[sideFar.x,sideFar.y]],paint[0],Math.max(.7,sideNear.s*.065));
    }
    function drawTractor(item,x,z,hazard) {
        const w=hazard.width,d=hazard.depth,h=hazard.top,zn=z-d/2,zf=z+d/2;
        const paint=hash(Math.floor(item.distance*7))<.5?['#de994d','#a97638','#ffcb75','#fff3c1']:['#73a057','#437d55','#afcf7b','#e3efaf'];
        // Front little wheels and large, grooved rear tires.
        for(const side of [-1,1])wheel(x+side*w*.35,zf-.42,.40,.22);
        box(x,.52,z+.80,w*.58,.76,d*.45,paint);
        box(x-(x>=0?1:-1)*w*.12,1.24,z+.59,.15,.98,.18,['#425361','#263b49','#9ba3a2']);
        const p=[[-w*.28,.69],[-w*.30,.89],[-w*.31,h-.19],[-w*.25,h],[w*.25,h],[w*.31,h-.19],[w*.30,.89],[w*.28,.69]];
        shell(x,zn+.65,z+.37,p,p,paint);
        glass(x,zn+.60,[[-w*.24,1.62],[w*.24,1.62],[w*.24,h-.27],[-w*.24,h-.27]]);
        frontLine(x,zn+.56,[[0,1.65],[0,h-.28]],'#b5c8b7',.026);
        for(const side of [-1,1]){
            const tx=x+side*w*.36,tz=zn+.48,p0=project(tx,.71,tz),s=p0.s;
            wheel(tx,tz,.69,.27);
            // Coarse tire tread gives the tractor a distinctive silhouette.
            for(let i=0;i<5;i++){
                const y=p0.y+(-.46+i*.23)*s;
                stroke([[p0.x-s*.22,y-s*.04],[p0.x+s*.19,y+s*.075]],'#66716d',Math.max(.6,s*.038));
            }
            const f=project(tx,1.40,tz-.04);
            ellipse(f.x,f.y,s*.325,s*.18,paint[0]);
            frontRect(tx,.92,tz-.025,.19,.15,.027,'#faad68');
        }
        frontRect(x,.74,zn+.36,w*.54,.20,.06,'#344e5b');
        frontRect(x,.64,zn+.27,.25,.17,.05,'#77917e');
        frontRect(x,h-.16,zn+.49,.28,.13,.025,'#fbd47c');
    }
    function drawCart(item,x,z,hazard) {
        const w=hazard.width,d=hazard.depth,h=hazard.top,zn=z-d/2;
        wheels(x,z,w,d,.25,.17);
        const p=[[-w*.47,.28],[-w*.50,.38],[-w*.46,.69],[-w*.32,.75],[w*.32,.75],[w*.46,.69],[w*.50,.38],[w*.47,.28]];
        shell(x,zn+.02,z+d/2,p,p,['#af754a','#754d40','#e1af6a']);
        for(let i=0;i<3;i++){
            const q=project(x+(i-1)*w*.25,h-.085,z+.03),s=q.s;
            ellipse(q.x,q.y,s*.24,s*.16,'#e5bf69');
            ellipse(q.x-s*.04,q.y-s*.045,s*.16,s*.085,'#f7d88e');
        }
        for(const y of [.40,.61])frontLine(x,zn-.015,[[-w*.41,y],[w*.41,y]],'#e4b774',.035);
        for(const side of [-1,1])frontRect(x+side*w*.33,.47,zn-.03,.08,.28,.018,'#79543f');
        frontRect(x,.35,zn-.04,.25,.12,.02,'#df8a51');
    }
    function drawGate(x,z,hazard) {
        const w=hazard.width,h=hazard.top-hazard.bottom,zn=z-hazard.depth/2;
        for(const side of [-1,1]){
            const sx=x+side*w*.45;
            const p=project(sx,.05,z),s=p.s;
            ellipse(p.x,p.y,s*.21,s*.08,'#23384a');
            rearShape(sx,zn,[[-.16,.06],[-.07,1.33],[.07,1.33],[.16,.06]],'#d6924f','#854c43');
            frontRect(sx,.80,zn-.03,.21,.17,.02,'#f5e1ba');
        }
        box(x,hazard.bottom,z,w,h,hazard.depth,['#f6c45f','#c88c42','#fff2ba']);
        for(let i=-2;i<=2;i++){
            const dx=i*w*.17;
            rearShape(x,zn-.015,[[dx-.15,hazard.bottom+.04],[dx-.04,hazard.bottom+.04],[dx+.14,hazard.top-.04],[dx+.03,hazard.top-.04]],'#b86643');
        }
        const q=project(x-w*.43,hazard.top+.06,zn),s=q.s;
        ellipse(q.x,q.y,s*.082,s*.085,'#ee9460');
    }
    function drawCue(item,x,z,hazard) {
        if(z<0||z>38)return;
        const p=project(x,hazard.top+.24,z-hazard.depth*.24),s=Math.max(2.5,Math.min(11,p.s*.26));
        ellipse(p.x,p.y,s*1.0,s*.92,'#183b4ed9');
        ellipse(p.x,p.y,s*.83,s*.74,'#fff3cf');
        const ink='#243d50',t=Math.max(1.15,s*.16);
        if(hazard.cue==='up'){
            stroke([[p.x-s*.43,p.y+s*.20],[p.x,p.y-s*.32],[p.x+s*.43,p.y+s*.20]],ink,t);
        }else if(hazard.cue==='down'){
            stroke([[p.x-s*.43,p.y-s*.20],[p.x,p.y+s*.32],[p.x+s*.43,p.y-s*.20]],ink,t);
        }else{
            stroke([[p.x-s*.52,p.y],[p.x+s*.52,p.y]],ink,t);
            stroke([[p.x-s*.2,p.y-s*.25],[p.x-s*.52,p.y],[p.x-s*.2,p.y+s*.25]],ink,t);
            stroke([[p.x+s*.2,p.y-s*.25],[p.x+s*.52,p.y],[p.x+s*.2,p.y+s*.25]],ink,t);
        }
    }
    function drawTraffic(item,x,z,hazard) {
        // Ground shadow and a narrow amber outline mark only this lane.
        const nz=z-hazard.depth/2,fz=z+hazard.depth/2;
        flatRect(x-hazard.width*.57,x+hazard.width*.57,nz-.18,fz+.1,.025,'#14283d52');
        if(z>1&&z<22){
            const w=hazard.width/2+.09;
            flatRect(x-w,x+w,nz-.85,nz+.12,.045,'#ffcb7957');
            flatRect(x-w,x-w+.10,nz-.85,fz,.045,'#ffdd9b');
            flatRect(x+w-.10,x+w,nz-.85,fz,.045,'#ffdd9b');
        }
        if(item.kind==='car')drawCar(item,x,z,hazard);
        else if(item.kind==='truck')drawTruck(item,x,z,hazard);
        else if(item.kind==='tractor')drawTractor(item,x,z,hazard);
        else if(item.kind==='van')drawVan(item,x,z,hazard);
        else if(item.kind==='cart')drawCart(item,x,z,hazard);
        else drawGate(x,z,hazard);
        drawCue(item,x,z,hazard);
    }
    function drawBonus(p,kind) {
        ctx.save();ctx.translate(p.x,p.y);ctx.scale(p.s,p.s);
        ellipse(0,0,.43,.43,'#ffdf9360');
        ellipse(0,0,.35,.35,'#fff2c4');
        if(kind==='shoes') {
            rrect(-.25,-.035,.52,.16,.07,'#ff785f','#7d3b3e');
            rrect(-.23,-.25,.25,.29,.07,'#4e86b9','#203f58');
            stroke([[-.17,-.17],[.01,-.17],[-.15,-.1],[.02,-.1]],'#e6f4f3',.024);
            rrect(-.26,.105,.55,.07,.02,'#fff6d8');
        } else if(kind==='pizza') {
            polygon([{x:-.27,y:-.18},{x:.27,y:-.18},{x:0,y:.30}],'#ed9150','#a85742',.035);
            polygon([{x:-.21,y:-.14},{x:.21,y:-.14},{x:0,y:.22}],'#ffd27d');
            stroke([[-.26,-.18],[0,-.235],[.26,-.18]],'#cb7243',.09);
            for(const [x,y] of [[-.12,-.08],[.10,-.1],[0,.045]])ellipse(x,y,.055,.05,'#e65b65');
        } else {
            for(let i=0;i<5;i++){
                const x=-.23+i*.105,b=-.24+(i%2)*.07;
                rrect(x,b,.086,.36,.027,'#f4c968','#bb803f');
            }
            polygon([{x:-.24,y:-.015},{x:.24,y:-.015},{x:.16,y:.245},{x:-.16,y:.245}],'#ee7367','#ae464c',.035);
            star(0,.115,.087,'#fff3b7');
        }
        ctx.restore();
    }
    function drawEntity(item) {
        const x=laneX(item.lane),z=item.distance-run.distance,hazard=OBSTACLES[item.kind];
        if(hazard){drawTraffic(item,x,z,hazard);return;}
        const air=item.kind==='skyCoin';
        const bob=motion?Math.sin(run.elapsed*4+item.distance*.21)*.085:0;
        const y=(air?6.0:.67)+bob,p=project(x,y,z),size=p.s*.34;
        if(!air)shadow(x,z,.35,'#17395143');
        if(item.kind==='coin'||air){
            const spin=motion?.48+.52*Math.abs(Math.cos(run.elapsed*3.4+item.distance*.16)):1;
            ellipse(p.x,p.y,size*1.23,size*1.23,'#ffe27c38');
            ellipse(p.x,p.y,size*spin,size,'#c3841b');
            ellipse(p.x,p.y,size*.78*spin,size*.8,'#ffdc7f');
            ctx.save();ctx.translate(p.x,p.y);ctx.scale(spin,1);
            star(0,0,size*.51,'#af7323');ctx.restore();
        }else drawBonus(p,item.kind);
    }
    function drawPlayer() {
        const floor=project(run.x,.025,0),p=project(run.x,run.y,0),s=p.s;
        const airborne=run.fly>0||run.y>.045, sliding=run.slide>0;
        const compress=sliding?.44:1;
        const sway=motion?clamp((laneX(run.lane)-run.x)*.085,-.14,.14):0;
        const phase=motion?run.elapsed*(run.shoes>0?13:10):0;
        const liftA=motion&&!airborne&&!sliding?Math.max(0,Math.sin(phase))*.15:0;
        const liftB=motion&&!airborne&&!sliding?Math.max(0,-Math.sin(phase))*.15:0;
        const tucked=airborne?.13:0;
        ellipse(floor.x,floor.y,s*(.57-run.y*.045),s*.17,'#11283865');
        if(run.shield>0||run.grace>0) {
            const center=project(run.x,run.y+.84*compress,0);
            ellipse(center.x,center.y,s*.78,s*(.96*compress+.1),run.shield>0?'#99e7f132':'#eff8ff22');
            ctx.strokeStyle=run.shield>0?'#91ebee':'#f2dfb6';ctx.lineWidth=Math.max(1.7,s*.055);
            ctx.beginPath();ctx.ellipse(center.x,center.y,s*.77,s*(.97*compress+.1),0,0,Math.PI*2);ctx.stroke();
            if(run.shield>0)for(let i=0;i<run.shield;i++)star(center.x+(i-(run.shield-1)/2)*s*.24,center.y-s*(.95*compress+.18),s*.10,'#fff3ae');
        }
        if(motion&&(sliding||run.fly>0||run.shoes>0)){
            for(let i=0;i<4;i++){
                const phase=(run.elapsed*4+i*.25)%1, q=project(run.x+(i%2?.28:-.28),run.y+(sliding?.08:.18),-phase*3);
                ctx.save();ctx.globalAlpha=(1-phase)*.55;
                if(run.fly>0)star(q.x,q.y,q.s*.13,'#ffe7a0');
                else stroke([[q.x-q.s*.11,q.y],[q.x+q.s*.11,q.y+q.s*.13]],run.shoes>0?'#ffe9a7':'#d7e5d2',q.s*.055);
                ctx.restore();
            }
        }
        ctx.save();ctx.translate(p.x,p.y);ctx.scale(s,s*compress);ctx.rotate(sway);
        // A scarf flows behind a warm, originally drawn little traveler.
        // Running legs and elbows move, but the silhouette's height follows
        // the simulator (1.78 standing / .79 sliding).
        const scarf=motion?Math.sin(phase*.78)*.07:0;
        polygon([{x:.27,y:-1.22},{x:.58,y:-1.19+scarf},{x:.68,y:-.99-scarf},{x:.43,y:-1.06},{x:.23,y:-1.12}],'#ff8b67','#693b50',.035);
        stroke([[-.27,-1.23],[.29,-1.23]],'#fbc16b',.15);
        for(const [x,lift] of [[-.23,liftA],[.23,liftB]]){
            const y=-lift-tucked,foot=x+(airborne?Math.sign(x)*.075:(motion?Math.sin(phase*1.1+x*4)*.045:0));
            stroke([[x,-.57],[x*.86,-.30-lift*.45],[foot,y-.08]],'#214a69',.24);
            rrect(foot-.17,y-.17,.35,.17,.07,run.shoes>0?'#f8bc58':'#fff0c7','#28455b');
            stroke([[foot-.12,y-.045],[foot+.13,y-.045]],'#5f90ae',.035);
        }
        ctx.translate(0,motion&&!airborne&&!sliding?(1-Math.cos(phase*2))*.023:0);
        for(const [i,x] of [[-1,-.38],[1,.38]]){
            const swing=motion&&!sliding?Math.sin(phase+i*Math.PI/2)*.14:0;
            stroke([[x*.8,-1.09],[x-i*.12,-.83+swing],[x*.95,-.61+swing]],'#3888ad',.20);
            ellipse(x*.95,-.60+swing,.105,.12,'#ffd2a7');
        }
        rrect(-.4,-1.20,.80,.72,.24,'#58aeb3','#234b63');
        rrect(-.32,-1.10,.64,.59,.19,'#eb9064','#9d584c');
        rrect(-.22,-.91,.44,.28,.10,'#ffd98b','#ad664e');
        star(0,-.77,.125,'#ca704f');
        stroke([[-.24,-1.08],[-.24,-.58]],'#f4bb77',.065);
        stroke([[.24,-1.08],[.24,-.58]],'#f4bb77',.065);
        ellipse(0,-1.42,.34,.30,'#f6bb91');
        ellipse(-.30,-1.42,.092,.10,'#efaa8d');ellipse(.30,-1.42,.092,.10,'#efaa8d');
        // Round cap with a brim and a contrasting stitched stripe.
        ctx.fillStyle='#355a79';ctx.beginPath();ctx.ellipse(0,-1.50,.36,.28,0,Math.PI,0);ctx.lineTo(.36,-1.50);ctx.fill();
        rrect(-.40,-1.55,.80,.085,.045,'#26445f');
        rrect(-.044,-1.76,.088,.084,.028,'#ffb76f');
        stroke([[-.21,-1.64],[-.04,-1.70],[.19,-1.64]],'#6c9eb6',.035);
        // A glancing cheek and a profile eye are visible from the side.
        ellipse(.24,-1.39,.068,.07,'#f09983');
        ellipse(.20,-1.45,.032,.048,'#24394d');
        ctx.restore();
    }

    function burst(count,color,velocity=1) {
        if(!motion)return;
        const p=project(run.x,run.y+.48,0),seed=Math.floor(run.elapsed*1000)+particles.length*97;
        for(let i=0;i<count;i++){
            if(particles.length>=70)particles.shift();
            const theta=hash(seed+i*13)*Math.PI*2, speed=p.s*(.65+hash(seed+i*53)*1.1)*velocity;
            particles.push({x:p.x,y:p.y,vx:Math.cos(theta)*speed,vy:Math.sin(theta)*speed-p.s*.5,
                born:run.elapsed,life:.42+hash(seed+i*107)*.38,size:Math.max(1.1,p.s*.036),color});
        }
    }
    function receiveEvents() {
        const bonusText={shoes:'Высокий прыжок на 4 с!',pizza:'Полёт на 3 с!',fries:'Щит: один удар или 5 с',absorbed:'Щит израсходован!',landing:'Мягкая посадка','shield-expired':'Время щита истекло'};
        for(const e of run.drainEvents()){
            if(e.kind==='coin'||e.kind==='skyCoin') {
                burst(7,'#ffdd83');
                if(motion)popup={message:'+1',at:run.elapsed,color:'#ffeb9f',life:.58};
            }else if(e.kind==='checkpoint'){
                notice='Новый этап: '+routeInfo(run.distance).name;
                noticeUntil=run.elapsed+2.7;
                if(motion)popup={message:'Новый этап!',at:run.elapsed,color:'#fff2c0',life:1.5};
                burst(17,'#fae09c',1.25);
            }else if(e.kind==='bridge-enter'||e.kind==='bridge-exit'){
                notice=e.kind==='bridge-enter'?'На мосту — '+e.name:
                    e.stampNew?'Мост пройден · печати '+e.stamps+'/3':'Мост пройден: '+e.name;
                noticeUntil=run.elapsed+2.6;
                if(motion&&e.kind==='bridge-exit')popup={message:'Мост пройден!',at:run.elapsed,color:'#fff2bd',life:1.3};
            }else if(e.kind==='circuit'){
                notice='Круг пройден! '+(run.completedLoops*ROUTE_CIRCLE)+' м';noticeUntil=run.elapsed+3.1;
                if(motion)popup={message:'Круг пройден!',at:run.elapsed,color:'#fff0a5',life:1.55};
                burst(24,'#ffecad',1.25);
            }else if(bonusText[e.kind]){
                notice=bonusText[e.kind];noticeUntil=run.elapsed+2.6;
                if(motion)popup={message:bonusText[e.kind],at:run.elapsed,color:'#c8faff',life:1.2};
                burst(11,e.kind==='absorbed'?'#82d9e8':'#ffce87');
            }else if(e.kind==='collision')burst(15,'#f4a48b');
            else if(e.kind==='jump'||e.kind==='slide'||e.kind==='touchdown')burst(5,'#d7e5d2',.7);
        }
    }
    function drawEffects() {
        if(!motion){particles.length=0;popup=null;return;}
        for(let i=particles.length-1;i>=0;i--){
            const p=particles[i],age=run.elapsed-p.born;
            if(age>=p.life){particles.splice(i,1);continue;}
            ctx.save();ctx.globalAlpha=1-age/p.life;
            const x=p.x+p.vx*age,y=p.y+p.vy*age+age*age*42;
            star(x,y,p.size*(1+age),p.color);ctx.restore();
        }
        if(popup){
            const age=run.elapsed-popup.at;
            if(age>=popup.life){popup=null;return;}
            const p=project(run.x,run.y+1.9,0);
            ctx.save();ctx.globalAlpha=clamp((popup.life-age)*3,0,1);
            ctx.font='bold '+Math.max(12,Math.min(p.s*.48,21))+'px system-ui';ctx.textAlign='center';ctx.textBaseline='middle';
            const x=clamp(p.x,Math.min(width*.49,ctx.measureText(popup.message).width*.5+8),Math.max(width*.51,width-ctx.measureText(popup.message).width*.5-8)),y=Math.max(70,p.y-age*17);
            ctx.lineWidth=3;ctx.strokeStyle='#203548';ctx.strokeText(popup.message,x,y);
            ctx.fillStyle=popup.color;ctx.fillText(popup.message,x,y);ctx.restore();
        }
    }
    function draw() {
        projectionOffsets.clear();meshDepths.clear();curveOrigin=curveWave(run.distance);curveSlope=curveTangent(run.distance);
        drawScenery();
        const visible=run.entities.filter(item=>item.distance-run.distance> -6&&item.distance-run.distance<MAX_DISTANCE);
        visible.sort((a,b)=>b.distance-a.distance);
        for(const item of visible.filter(item=>item.distance>=run.distance))drawEntity(item);
        drawPlayer();
        for(const item of visible.filter(item=>item.distance<run.distance))drawEntity(item);
        drawEffects();
    }
    function resize() {
        const rect=canvas.getBoundingClientRect();
        width=Math.max(1,rect.width); height=Math.max(1,rect.height);
        const dpr=Math.min(window.devicePixelRatio || 1,2);
        canvas.width=Math.round(width*dpr); canvas.height=Math.round(height*dpr);
        ctx.setTransform(dpr,0,0,dpr,0,0);
        focal=Math.min(width*1.22,height*1.08); horizon=height*.30;
        draw();
    }

    function stopLoop() { if (raf) cancelAnimationFrame(raf); raf=0; last=null; debt=0; }
    function setControls(enabled) { controls.forEach(button => {button.disabled=!enabled;}); pauseButton.disabled=!enabled; }
    function tick(now) {
        raf=0;
        if (state!=='running') return;
        if (last!==null) debt+=Math.min(.10,(now-last)/1000);
        last=now;
        while (debt+1e-8 >= STEP) {
            run.step(STEP); debt-=STEP;
            if (run.over) break;
        }
        receiveEvents();record();hud();draw();
        if (run.over) { finish();return; }
        raf=requestAnimationFrame(tick);
    }
    function begin() {
        stopLoop(); record(true); run.reset(); accountedCoins=0; hudAt=-1; particles.length=0; popup=null; notice=""; noticeUntil=0;
        needsNewSession=false;stats.start(); resume();
    }
    function resume() {
        if(needsNewSession){stats.resume();needsNewSession=false;}
        state='running'; overlay.hidden=true; restartButton.hidden=true;
        setControls(true); pauseButton.textContent='❚❚ Пауза'; hud(true);draw();
        canvas.focus({preventScroll:true}); raf=requestAnimationFrame(tick);
    }
    function pause() {
        if(state!=='running') return;
        state='paused';stopLoop();setControls(false);pauseButton.disabled=false;pauseButton.textContent='▶ Продолжить';
        title.textContent='Пауза';message.textContent='Забег на паузе. Монеты и время бонусов не меняются.';
        startButton.textContent='Продолжить';restartButton.hidden=false;overlay.hidden=false;
        startButton.focus({preventScroll:true});
    }
    function finish() {
        stopLoop(); record(true);hud(true);state='ended';stats.end();setControls(false);
        title.textContent='Забег завершён';
        const tips=Object.fromEntries(Object.entries(OBSTACLES).map(([key,value])=>[key,value.hint]));
        message.textContent='Очки: '+run.score+' · Монеты: '+run.coins+' · Дистанция: '+Math.floor(run.distance)+' м · Рекорд: '+best+' · Печати: '+stampCount(run.stampsMask)+'/3 · Кругов: '+run.completedLoops+'. '+(tips[run.lastHit]||'Попробуй ещё раз!');
        startButton.textContent='Играть снова';restartButton.hidden=true;overlay.hidden=false;
        startButton.focus({preventScroll:true});
    }
    function togglePause(){ if(state==='running') pause(); else if(state==='paused') resume(); }
    function action(name) { if(state==='running') run.action(name); }
    startButton.addEventListener('click',()=>state==='paused'?resume():begin());
    restartButton.addEventListener('click',()=>{stats.end();begin();});
    pauseButton.addEventListener('click',togglePause);
    controls.forEach(button=>button.addEventListener('click',()=>action(button.dataset.action)));
    const keys = {arrowleft:'left',a:'left',ф:'left',arrowright:'right',d:'right',в:'right',arrowup:'jump',w:'jump',ц:'jump',' ':'jump',arrowdown:'slide',s:'slide',ы:'slide'};
    document.addEventListener('keydown',event=>{
        if (event.ctrlKey||event.altKey||event.metaKey) return;
        const key=event.key.toLowerCase();
        if (key==='escape'||key==='p'||key==='з') {
            if(state==='running'||state==='paused'){event.preventDefault();if(!event.repeat)togglePause();}
            return;
        }
        if(state!=='running'||!keys[key]) return;
        if (key===' ' && event.target instanceof HTMLButtonElement) return;
        event.preventDefault();if(!event.repeat)action(keys[key]);
    });
    let gesture=null;
    canvas.addEventListener('pointerdown',event=>{
        if(state!=='running'||!event.isPrimary||event.button!==0) return;
        gesture={id:event.pointerId,x:event.clientX,y:event.clientY};
        canvas.setPointerCapture(event.pointerId);
    });
    canvas.addEventListener('pointerup',event=>{
        if(!gesture||gesture.id!==event.pointerId)return;
        const dx=event.clientX-gesture.x,dy=event.clientY-gesture.y;gesture=null;
        if(state!=='running')return;
        if(Math.max(Math.abs(dx),Math.abs(dy))<24) action('jump');
        else if(Math.abs(dx)>Math.abs(dy)) action(dx>0?'right':'left');
        else action(dy<0?'jump':'slide');
    });
    canvas.addEventListener('pointercancel',()=>{gesture=null;});
    document.addEventListener('visibilitychange',()=>{if(document.hidden)pause();});
    window.addEventListener('pagehide',()=>{
        record(true);if(state==='running'||state==='paused')needsNewSession=true;
        if(state==='running')pause();
    });
    window.addEventListener('resize',()=>{particles.length=0;resize();});
    const motionChange=event=>{motion=!event.matches;particles.length=0;popup=null;draw();};
    if(reducedMotion.addEventListener)reducedMotion.addEventListener('change',motionChange);
    hud(true);resize();
})();
