/* Скандиk: pure gameplay model and local Canvas perspective renderer.
 * All time quantities are in seconds, distance is in game-world units.
 * No CDN, external assets, WebGL requirement or background audio. */
(function () {
    'use strict';
    const LANES = [-2.25, 0, 2.25];
    const STEP = 1 / 60;
    const MAX_DISTANCE = 90;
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
            this.entities = []; this.over = false; this.nextRow = 28; this.nextFlyRow = 0;
            this.entities.push({kind: 'coin', lane: 1, distance: 18});
        }

        action(action) {
            if (this.over) return;
            if (action === 'left' || action === 'right') {
                this.lane = clamp(this.lane + (action === 'left' ? -1 : 1), 0, 2);
            } else if (action === 'jump' && this.fly <= 0 && this.y <= 0 && this.slide <= 0) {
                this.vy = this.shoes > 0 ? 16.8 : 13.2;
            } else if (action === 'slide' && this.fly <= 0 && this.y <= 0 && this.slide <= 0 && this.vy <= 0) {
                this.slide = .8;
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
        }

        step(dt = STEP) {
            if (this.over || !(dt > 0) || dt > .04) return;
            const prev = this.distance;
            const flying = this.fly > 0;
            this.distance += this.speed * dt;
            this.elapsed += dt;
            const decay = key => { this[key] = Math.max(0, this[key] - dt); };
            decay('slide'); decay('shoes'); decay('fly'); decay('grace');
            if (flying && this.fly === 0) {
                // A short visible landing grace prevents an unavoidable obstacle at touchdown.
                this.grace = 1.25; this.vy = 0;
            }
            const target = laneX(this.lane);
            this.x += clamp(target - this.x, -12 * dt, 12 * dt);
            if (this.fly > 0) this.y = 5.3;
            else if (this.y > 0 || this.vy > 0) {
                this.y += this.vy * dt;
                this.vy -= 32 * dt;
                if (this.y <= 0) { this.y = 0; this.vy = 0; }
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
                    if (this.shield > 0) this.shield--;
                    else { this.over = true; break; }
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
        module.exports = {Run, STEP, LANES, OBSTACLES};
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
    }

    function project(x, y, z) {
        const scale = focal / Math.max(3, z + 12);
        return {x: width / 2 + x * scale, y: horizon + (4.9 - y) * scale, s: scale};
    }
    function polygon(points, color, outline) {
        ctx.beginPath();
        points.forEach((point, index) => index ? ctx.lineTo(point.x, point.y) : ctx.moveTo(point.x, point.y));
        ctx.closePath(); ctx.fillStyle = color; ctx.fill();
        if (outline) { ctx.strokeStyle = outline; ctx.lineWidth = 1; ctx.stroke(); }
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
        ctx.ellipse(x,y,Math.max(rx,.2),Math.max(ry,.2),0,0,Math.PI*2); ctx.fill();
    }
    function drawScenery() {
        const sky = ctx.createLinearGradient(0,0,0,height);
        sky.addColorStop(0,'#1c3554'); sky.addColorStop(.55,'#566d87'); sky.addColorStop(1,'#24374b');
        ctx.fillStyle=sky; ctx.fillRect(0,0,width,height);
        ellipse(width*.78,height*.15,Math.min(width,height)*.062,Math.min(width,height)*.062,'#f8cb7c');
        for (let i=0;i<5;i++) {
            const x=width*(i*.24-.1);
            polygon([{x,y:horizon+5},{x:x+width*.15,y:horizon-height*(.13+i%2*.075)},{x:x+width*.38,y:horizon+5}],i%2?'#435b72':'#354d65');
        }
        ctx.fillStyle='#213648'; ctx.fillRect(0,horizon,width,height-horizon);
        flatRect(-3.75,3.75,-8,MAX_DISTANCE,0,'#29394c');
        flatRect(-3.75,-3.45,-8,MAX_DISTANCE,.02,'#dfc787');
        flatRect(3.45,3.75,-8,MAX_DISTANCE,.02,'#dfc787');
        for (const x of [-1.125,1.125]) {
            for(let z=MAX_DISTANCE-run.distance%8;z>-8;z-=8) {
                flatRect(x-.035,x+.035,Math.max(-8,z-3),z,0.03,'#aec3d1');
            }
        }
        for (let z=MAX_DISTANCE-run.distance%16; z>2; z-=16) {
            for (const x of [-5,5]) {
                box(x,0,z,.21,1.95,.21,['#6d7585','#53616e','#798fa3']);
                box(x,1.95,z,1.0,.38,.48,['#ffe0a2','#c6a674','#fcebd0']);
            }
        }
    }
    function drawEntity(item) {
        const x = laneX(item.lane), z = item.distance-run.distance;
        const hazard = OBSTACLES[item.kind];
        if (hazard) {
            const h = hazard.top-hazard.bottom;
            if(item.kind==='gate') {
                box(x-.8,0,z,.22,1.28,.45,['#8472bd','#544985','#b6a1e5']);
                box(x+.8,0,z,.22,1.28,.45,['#8472bd','#544985','#b6a1e5']);
            }
            box(x,hazard.bottom,z,1.65,h,.65,[hazard.color,'#60435a','#fbdaaf']);
            const p=project(x,hazard.bottom+h*.52,z-.36);
            if (p.s >= 11) {
                ctx.fillStyle='#142033'; ctx.font='bold '+Math.min(18,p.s*.48)+'px system-ui'; ctx.textAlign='center'; ctx.textBaseline='middle';
                ctx.fillText(item.kind==='hurdle'?'↑':item.kind==='gate'?'↓':'×',p.x,p.y);
            }
            return;
        }
        const y=item.kind==='skyCoin'?6.0:.67;
        const p=project(x,y,z), size=p.s*.34;
        if(item.kind==='coin' || item.kind==='skyCoin') {
            ellipse(p.x,p.y,size,size,'#c3841b');
            ellipse(p.x,p.y,size*.76,size*.76,'#ffd56a');
            ctx.fillStyle='#96600c'; ctx.textAlign='center'; ctx.textBaseline='middle'; ctx.font='bold '+Math.max(6,size*1.12)+'px system-ui'; ctx.fillText('★',p.x,p.y);
        } else {
            ellipse(p.x,p.y,size*1.38,size*1.38,'#f4e3b2');
            ctx.textAlign='center'; ctx.textBaseline='middle'; ctx.font=Math.max(9,p.s*.72)+'px system-ui';
            ctx.fillText(item.kind==='shoes'?'👟':item.kind==='pizza'?'🍕':'🍟',p.x,p.y);
        }
    }
    function drawPlayer() {
        const p=project(run.x,.025,0);
        ellipse(p.x,p.y,p.s*.52,p.s*.17,'#0a142d77');
        const slide=run.slide>0? .44:1;
        if (run.shield>0 || run.grace>0) {
            const effect=project(run.x,run.y+1,0);
            ctx.strokeStyle=run.shield>0?'#84e6f4':'#e6f4ff'; ctx.lineWidth=2;
            ctx.beginPath(); ctx.ellipse(effect.x,effect.y,effect.s*.75,effect.s*1.05,0,0,Math.PI*2);ctx.stroke();
        }
        box(run.x-.24,run.y,0,.32,.5*slide,.45,['#24446b','#18334d','#81acd9']);
        box(run.x+.24,run.y,0,.32,.5*slide,.45,['#24446b','#18334d','#81acd9']);
        box(run.x,run.y+.45*slide,0,.87,.82*slide,.55,['#418fe5','#2963a7','#76b9ff']);
        box(run.x,run.y+1.24*slide,0,.72,.54*slide,.64,['#f5a46f','#d07d4b','#ffd5a9']);
        box(run.x,run.y+.55*slide,-.36,.63,.64*slide,.26,['#ed8f38','#9b5729','#ffd27e']);
        const head=project(run.x,run.y+1.52*slide,-.34);
        ctx.fillStyle='#20314a';ctx.fillRect(head.x-head.s*.28,head.y-head.s*.08*slide,head.s*.56,head.s*.12*slide);
    }
    function draw() {
        drawScenery();
        const visible = run.entities.filter(item => item.distance-run.distance> -6 && item.distance-run.distance<MAX_DISTANCE);
        visible.sort((a,b)=>b.distance-a.distance);
        for (const item of visible.filter(item=>item.distance>=run.distance)) drawEntity(item);
        drawPlayer();
        for (const item of visible.filter(item=>item.distance<run.distance)) drawEntity(item);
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
        record();hud();draw();
        if (run.over) { finish();return; }
        raf=requestAnimationFrame(tick);
    }
    function begin() {
        stopLoop(); record(true); run.reset(); accountedCoins=0; hudAt=-1;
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
        title.textContent='Забег завершён';message.textContent='Очки: '+run.score+' · Монеты: '+run.coins+' · Рекорд: '+best;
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
    window.addEventListener('resize',resize);
    hud(true);resize();
})();
