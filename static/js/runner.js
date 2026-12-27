/* Скандиk: pure gameplay model and local Canvas perspective renderer.
 * All time quantities are in seconds, distance is in game-world units.
 * No CDN, external assets, WebGL requirement or background audio. */
(function () {
    'use strict';
    const LANES = [-2.25, 0, 2.25];
    const STEP = 1 / 60;
    const MAX_DISTANCE = 90;
    // The postcards are cosmetic checkpoints; distance, score and obstacle
    // difficulty use the original fixed-step simulation, not the renderer.
    const ROUTE_LEG = 180;
    const ROUTE_NAMES = ['Солнечная деревня', 'Медовый лес', 'Долина фонариков'];
    function routeInfo(distance) {
        const lap = Math.floor(Math.max(0, distance) / ROUTE_LEG);
        const progress = (Math.max(0, distance) % ROUTE_LEG) / ROUTE_LEG;
        return {lap, index: lap % ROUTE_NAMES.length, name: ROUTE_NAMES[lap % ROUTE_NAMES.length],
            next: ROUTE_NAMES[(lap+1) % ROUTE_NAMES.length], progress,
            remaining: Math.ceil(ROUTE_LEG*(1-progress)), meters: Math.floor(Math.max(0, distance))};
    }
    const OBSTACLES = {
        hurdle: {bottom: 0, top: .85, color: '#f5ae45'},
        gate: {bottom: 1.28, top: 3.15, color: '#a285df'},
        block: {bottom: 0, top: 3.4, color: '#e65f62'}
    };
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
            this.slide = 0; this.shoes = 0; this.fly = 0; this.shield = 0; this.grace = 0; this.flyLane = 1;
            this.entities = []; this.events = []; this.over = false; this.lastHit = null;
            this.nextRow = 28; this.nextFlyRow = 0;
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
            const blocked = new Set();
            const r = this.random();
            const lane = Math.floor(this.random() * 3);
            // Maintain at least one open lane; adjacent obstacle rows are never overcrowded.
            const count = this.distance > 280 && r < .19 ? 2 : r < .68 ? 1 : 0;
            for (let i = 0; i < count; i++) {
                const index = (lane + i) % 3;
                blocked.add(index);
                const choice = this.random();
                const kind = choice < .38 ? 'hurdle' : choice < .68 ? 'gate' : 'block';
                this.entities.push({kind, lane: index, distance: at});
            }
            const free = [0, 1, 2].filter(index => !blocked.has(index));
            const bonusLane = free[Math.floor(this.random() * free.length)];
            const bonus = this.random();
            const kind = bonus < .73 ? 'coin' : bonus < .83 ? 'shoes' : bonus < .91 ? 'pizza' : 'fries';
            this.entities.push({kind, lane: bonusLane, distance: at});
        }

        get speed() {
            return Math.min(42, 18 + this.distance / 95) + (this.shoes > 0 ? 3 : 0);
        }

        collect(item) {
            if (item.kind === 'coin' || item.kind === 'skyCoin') this.coins++;
            else if (item.kind === 'shoes') this.shoes = 7;
            else if (item.kind === 'pizza') {
                this.fly = 8; this.y = 5.3; this.vy = 0; this.slide = 0;
                this.flyLane = this.lane; this.nextFlyRow = this.distance + 18;
            } else if (item.kind === 'fries') this.shield = 3;
            this.emit(item.kind);
        }

        step(dt = STEP) {
            if (this.over || !(dt > 0) || dt > .04) return;
            const prev = this.distance;
            const flying = this.fly > 0;
            this.distance += this.speed * dt;
            this.elapsed += dt;
            const checkpoint = Math.floor(this.distance / ROUTE_LEG);
            if (checkpoint !== Math.floor(prev / ROUTE_LEG)) this.emit('checkpoint', {index: checkpoint});
            const decay = key => { this[key] = Math.max(0, this[key] - dt); };
            decay('slide'); decay('shoes'); decay('fly'); decay('grace');
            if (flying && this.fly === 0) {
                // A short visible landing grace prevents an unavoidable obstacle at touchdown.
                this.grace = 1.25; this.vy = 0; this.emit('landing');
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
                if (z > 1.0 || z0 < -1.0) continue;
                const dx = Math.abs(this.x - laneX(entity.lane));
                const hazard = OBSTACLES[entity.kind];
                if (hazard) {
                    if (this.fly > 0 || this.grace > 0 || dx >= .93) continue;
                    const top = this.y + (this.slide > 0 ? .79 : 1.78);
                    if (this.y >= hazard.top || top <= hazard.bottom) continue;
                    entity.hit = true;
                    if (this.shield > 0) {
                        this.shield--; this.emit('absorbed', {obstacle: entity.kind});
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
            this.entities = this.entities.filter(item => !item.hit &&
                item.distance >= this.distance - 8 && (item.kind !== 'skyCoin' || this.fly > 0));
            this.score = Math.floor(this.distance / 2) + this.coins * 10;
        }
    }

    // Export only the simulation in Node for deterministic mechanics regression tests.
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = {Run, STEP, LANES, OBSTACLES, ROUTE_LEG, ROUTE_NAMES, routeInfo};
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
    let accountedCoins = 0, state = 'idle', raf = 0, last = null, debt = 0, hudAt = -1, needsNewSession = false, savedBest = best, lastBestWrite = 0;
    let width = 1, height = 1, focal = 1, horizon = .32;
    const uiStatus = 'Бонусы: 👟 высокий прыжок · 🍕 полёт · 🍟 щит';

    function record(force = false) {
        if (run.coins > accountedCoins) {
            totalCoins = Math.min(Number.MAX_SAFE_INTEGER, Math.max(totalCoins, readCount('totalSkandiCoins')) + run.coins - accountedCoins);
            accountedCoins = run.coins;
            writeCount('totalSkandiCoins', totalCoins);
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
        if (run.shield > 0) effects.push('🍟 Щит × ' + run.shield);
        if (run.grace > 0) effects.push('Приземление');
        const status = effects.join(' · ') || uiStatus;
        if (powerEl.textContent !== status) powerEl.textContent = status;
        const route = routeInfo(run.distance);
        if (routeEl.textContent !== route.name) routeEl.textContent = route.name;
        const details = route.meters + ' м · до следующего этапа ' + route.remaining + ' м';
        if (detailsEl.textContent !== details) detailsEl.textContent = details;
        progressEl.value = route.progress * 100;
        progressEl.setAttribute('aria-valuetext', route.name + ': ' + Math.floor(route.progress*100) + '%');
        const liveNotice = run.elapsed < noticeUntil ? notice : '';
        if (eventEl.textContent !== liveNotice) eventEl.textContent = liveNotice;
    }

    function project(x, y, z) {
        const scale = focal / Math.max(3, z + 12);
        return {x: width / 2 + x * scale, y: horizon + (4.9 - y) * scale, s: scale};
    }
    function polygon(points, color, outline, outlineWidth = 1) {
        ctx.beginPath();
        points.forEach((point, index) => index ? ctx.lineTo(point.x, point.y) : ctx.moveTo(point.x, point.y));
        ctx.closePath(); ctx.fillStyle = color; ctx.fill();
        if (outline) { ctx.strokeStyle = outline; ctx.lineWidth = outlineWidth; ctx.stroke(); }
    }
    function flatRect(l, r, near, far, y, color) {
        polygon([project(l,y,near),project(r,y,near),project(r,y,far),project(l,y,far)], color);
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
        {sky:'#7ec9d9', horizon:'#ffe0a6', ridge:'#81bbaa', hills:'#4d9b94', ground:'#65ad83', verge:'#b9d98e', road:'#374d65', edge:'#fae1a4', ink:'#213c55', cloud:'#fff8eb', sun:'#fff0af', house:'#efad76', roof:'#d36858', pine:'#388b73', trim:'#f3d9a0'},
        {sky:'#639bb6', horizon:'#d9e8ad', ridge:'#80b9a2', hills:'#39837f', ground:'#478e6e', verge:'#99c289', road:'#354e60', edge:'#fbe0a4', ink:'#163b4b', cloud:'#f5f6db', sun:'#fff0a1', house:'#dfbd72', roof:'#ba654b', pine:'#206e60', trim:'#e5bf7d'},
        {sky:'#34376d', horizon:'#f8a27f', ridge:'#7d6ca1', hills:'#4c547e', ground:'#4d6980', verge:'#9b92a1', road:'#2c3858', edge:'#ffd796', ink:'#22304b', cloud:'#eed1da', sun:'#ffe7bb', house:'#c489ae', roof:'#86659b', pine:'#475875', trim:'#ffd58a'}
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
    function drawSky(c) {
        const g=ctx.createLinearGradient(0,0,0,horizon+Math.max(30,height*.1));
        g.addColorStop(0,c.sky);g.addColorStop(1,c.horizon);
        ctx.fillStyle=g;ctx.fillRect(0,0,width,height);
        const route=routeInfo(run.distance);
        const moonAlpha=route.index===2 ? clamp(route.progress*8,0,1) : 0;
        if(moonAlpha) {
            ctx.save();ctx.globalAlpha=moonAlpha*.85;
            for(let i=0;i<22;i++) {
                const x=hash(i+901)*width,y=hash(i+1850)*horizon*.54;
                star(x,y,1.3+hash(i+318)*1.5,'#fff2cd');
            }
            ctx.restore();
        }
        const radius=Math.min(width,height)*.062, sx=width*.77, sy=horizon*.39;
        ellipse(sx,sy,radius*1.35,radius*1.35,'#ffecb340');ellipse(sx,sy,radius,radius,c.sun);
        const drift=motion?run.distance*.22:0, span=width+160;
        ctx.save();ctx.globalAlpha=.73;
        for(let i=0;i<4;i++){
            const px=((width*.27*i+40-drift*(.5+i*.16))%span+span)%span-80;
            cloud(px,horizon*(.30+hash(70+i)*.37),Math.max(17,Math.min(70,width*.09))* (.75+hash(i+438)*.5),c.cloud);
        }
        ctx.restore();
        hills(c.ridge,height*.16,horizon+height*.055,Math.max(54,width*.18),.18,101);
        hills(c.hills,height*.11,horizon+height*.07,Math.max(40,width*.14),.36,277,true);
        // Birds follow a separate gentle sky path; the night sky instead has stars.
        if(route.index!==2) {
            for(let i=0;i<4;i++){
                const span=width+110, px=((width*.17+i*23+(motion?run.distance*.42:0))%span+span)%span-55;
                const py=horizon*.42+i%2*13, w=Math.max(2.4,width*.0048);
                const flap=motion?Math.sin(run.elapsed*4+i)*w*.55:0;
                stroke([[px-w*1.6,py-w*.4+flap],[px,py+w*.5],[px+w*1.6,py-w*.4-flap]],'#476b7e',Math.max(1,width*.0016));
            }
        }
    }
    function shadow(x,z,rx=.8,color='#17395150') {
        const p=project(x,.02,z);ellipse(p.x,p.y,p.s*rx,p.s*rx*.30,color);
    }
    function drawRoad(c) {
        ctx.fillStyle=c.ground;ctx.fillRect(0,horizon,width,height-horizon);
        // Broad subtle bands and small grassy tufts travel with the ground,
        // beyond the shoulder so they can never be mistaken for hazards.
        for(let z=MAX_DISTANCE-run.distance%12;z>-8;z-=12){
            for(const side of [-1,1]){
                const x=side*4.85;
                flatRect(side<0?-28:x,side<0?x:28,Math.max(-8,z-5.8),z,.005,'#e6f4ce0d');
            }
        }
        flatRect(-4.75,-3.52,-8,MAX_DISTANCE,.01,c.verge);
        flatRect(3.52,4.75,-8,MAX_DISTANCE,.01,c.verge);
        flatRect(-3.75,3.75,-8,MAX_DISTANCE,0,c.road);
        flatRect(-3.75,-3.48,-8,MAX_DISTANCE,.02,c.edge);
        flatRect(3.48,3.75,-8,MAX_DISTANCE,.02,c.edge);
        flatRect(-1.11,1.11,-8,MAX_DISTANCE,.01,'#ffffff08');
        for(let z=MAX_DISTANCE-run.distance%8;z>-8;z-=8) {
            for(const x of [-1.125,1.125])
                flatRect(x-.04,x+.04,Math.max(-8,z-3),z,.035,'#e1e5d6');
            for(const x of [-4.25,4.25]) {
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
    function roadside() {
        const spacing=14, start=Math.floor((run.distance+MAX_DISTANCE)/spacing), end=Math.floor((run.distance-6)/spacing);
        for(let slot=start;slot>=end;slot--){
            const at=slot*spacing,z=at-run.distance;
            if(z<-6||z>MAX_DISTANCE)continue;
            const color=PALETTES[routeInfo(Math.max(0,at)).index], theme=routeInfo(Math.max(0,at)).index;
            for(const side of [-1,1]){
                const seed=2*slot+(side>0?1:0),kind=Math.floor(hash(seed+117)*10);
                const x=side*(5.2+hash(seed+327)*.6);
                meadow(side,z,color,seed+231,theme);
                if(theme===0&&kind<5 || theme===2&&kind<3) drawHouse(x+side*.65,z,color,kind);
                else drawTree(x+side*.3,z,.72+hash(seed+57)*.5,color,kind);
                if(slot%2===0||theme===2)drawLamp(side*4.55,z-3,color,theme===2);
                if(theme!==2) drawFlowers(side*4.15,z,color,seed);
            }
        }
    }
    function drawScenery() {
        const c=palette();drawSky(c);drawRoad(c);roadside();
    }
    function drawArrow(p,kind) {
        const color='#17273b';const s=Math.min(p.s*.45,22);
        if(s<3.2)return;
        if(kind==='hurdle'){
            stroke([[p.x-s*.64,p.y+s*.2],[p.x,p.y-s*.4],[p.x+s*.64,p.y+s*.2]],color,Math.max(1.3,s*.21));
        }else if(kind==='gate'){
            stroke([[p.x-s*.64,p.y-s*.2],[p.x,p.y+s*.4],[p.x+s*.64,p.y-s*.2]],color,Math.max(1.3,s*.21));
        }else{
            stroke([[p.x-s*.4,p.y-s*.4],[p.x+s*.4,p.y+s*.4]],color,Math.max(1.3,s*.20));
            stroke([[p.x+s*.4,p.y-s*.4],[p.x-s*.4,p.y+s*.4]],color,Math.max(1.3,s*.20));
        }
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
        if(hazard) {
            shadow(x,z,1.01,'#17243a67');
            // Near obstacles get a steady painted warning strip in their own
            // lane. It highlights the route without changing collision geometry.
            if(z>1&&z<19) {
                flatRect(x-.91,x+.91,z-1.45,z+.68,.045,'#ffc7794a');
                flatRect(x-.91,x-.78,z-1.45,z+.68,.045,'#ffd37e');
                flatRect(x+.78,x+.91,z-1.45,z+.68,.045,'#ffd37e');
            }
            const h=hazard.top-hazard.bottom;
            if(item.kind==='gate'){
                box(x-.8,0,z,.22,1.28,.45,['#9673bb','#58466f','#e7c7f1']);
                box(x+.8,0,z,.22,1.28,.45,['#9673bb','#58466f','#e7c7f1']);
            }
            const colors=item.kind==='hurdle'?['#f5ae45','#ac6a39','#ffe2a1']:
                item.kind==='gate'?['#b494e1','#715b9c','#dccaf6']:['#e66569','#a23f52','#ffc5ae'];
            box(x,hazard.bottom,z,1.65,h,.65,colors);
            const p=project(x,hazard.bottom+h*.52,z-.36),s=p.s;
            // Keep the hazard symbol readable even on small mobile screens.
            ellipse(p.x,p.y,s*.44,s*.36,'#fff3d0');
            drawArrow(p,item.kind);
            const stripe=project(x,hazard.bottom+h*.12,z-.37);
            stroke([[stripe.x-s*.68,stripe.y],[stripe.x+s*.68,stripe.y]],'#fff4bdab',Math.max(1,s*.065));
            return;
        }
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
        const bonusText={shoes:'Высокий прыжок!',pizza:'Летим за звёздными монетами!',fries:'Три защиты от препятствий',absorbed:'Щит спас Скандика!',landing:'Готовимся к мягкой посадке'};
        for(const e of run.drainEvents()){
            if(e.kind==='coin'||e.kind==='skyCoin') {
                burst(7,'#ffdd83');
                if(motion)popup={message:'+1',at:run.elapsed,color:'#ffeb9f',life:.58};
            }else if(e.kind==='checkpoint'){
                notice='Новый этап: '+routeInfo(run.distance).name;
                noticeUntil=run.elapsed+2.7;
                if(motion)popup={message:'Новый этап!',at:run.elapsed,color:'#fff2c0',life:1.5};
                burst(17,'#fae09c',1.25);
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
        const tips={hurdle:'Барьеры можно перепрыгивать.',gate:'Под воротами нужно проскользить.',block:'Красные блоки нужно обходить.'};
        message.textContent='Очки: '+run.score+' · Монеты: '+run.coins+' · Дистанция: '+Math.floor(run.distance)+' м · Рекорд: '+best+'. '+(tips[run.lastHit]||'Попробуй ещё раз!');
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
