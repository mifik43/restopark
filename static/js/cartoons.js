/* Original vector stories: hand-written artwork and motion, no network or audio. */
(() => {
    'use strict';
    const W = 960, H = 540;
    const stories = [
        {
            id: 'garden', title: 'Листри и маленький сад', number: '01', duration: 44,
            scenes: [
                [0, 7, 'Утром маленькое облачко Листри отправилось навстречу солнцу.'],
                [7, 15, 'На земле оно заметило грустный росток. В горшочке почти не осталось воды.'],
                [15, 24, 'Листри набрало капельки и осторожно полило своего нового друга.'],
                [24, 34, 'Росток расправил листочки, потянулся к свету и превратился в цветок.'],
                [34, 44, 'После дождя пришла радуга. Доброе дело сделало день ярче!'],
            ],
        },
        {
            id: 'star', title: 'Фонарик и потерянная звёздочка', number: '02', duration: 47,
            scenes: [
                [0, 8, 'Вечером маленький Фонарик отправился гулять по тропинке.'],
                [8, 16, 'С неба тихонько спустилась звёздочка. Она не могла найти дорогу домой.'],
                [16, 25, 'Фонарик осветил тропинку, чтобы звёздочка больше не боялась темноты.'],
                [25, 35, 'Они вместе добрались до вершины холма, ближе всех к небу.'],
                [35, 41, 'Звёздочка взлетела и нашла своё место среди друзей.'],
                [41, 47, 'С тех пор маленькие огоньки светят друг другу издалека.'],
            ],
        },
    ];
    const island = window.RestoIsland;
    if (island) stories.push(...island.stories);
    const canvas = document.getElementById('filmCanvas');
    const ctx = canvas.getContext('2d');
    const reduceQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
    const TAU = Math.PI * 2;
    const clamp = (n, lo = 0, hi = 1) => Math.min(hi, Math.max(lo, n));
    const ease = n => { n = clamp(n); return n * n * (3 - 2 * n); };
    const progress = (t, a, b) => ease((t - a) / (b - a));
    const lerp = (a, b, f) => a + (b - a) * f;
    const bob = (t, a = 1, speed = 1) => a * Math.sin(t * speed);
    let reduced = reduceQuery.matches;

    function path(c, points, fill, stroke, width = 2) {
        c.beginPath();
        points.forEach(([x, y], i) => i ? c.lineTo(x, y) : c.moveTo(x, y));
        c.closePath();
        if (fill) { c.fillStyle = fill; c.fill(); }
        if (stroke) { c.strokeStyle = stroke; c.lineWidth = width; c.stroke(); }
    }
    function ellipse(c, x, y, rx, ry, fill, rotation = 0) {
        if (rx <= 0 || ry <= 0) return;
        c.beginPath(); c.ellipse(x, y, rx, ry, rotation, 0, TAU);
        c.fillStyle = fill; c.fill();
    }
    function circle(c, x, y, r, color) { ellipse(c, x, y, r, r, color); }
    function roundRect(c, x, y, w, h, r, fill, stroke = null) {
        r = Math.min(r, w / 2, h / 2);
        c.beginPath();
        if (typeof c.roundRect === 'function') c.roundRect(x, y, w, h, r);
        else {
            // Canvas roundRect is newer than quadraticCurveTo on legacy tablets.
            c.moveTo(x+r,y);c.lineTo(x+w-r,y);c.quadraticCurveTo(x+w,y,x+w,y+r);
            c.lineTo(x+w,y+h-r);c.quadraticCurveTo(x+w,y+h,x+w-r,y+h);
            c.lineTo(x+r,y+h);c.quadraticCurveTo(x,y+h,x,y+h-r);
            c.lineTo(x,y+r);c.quadraticCurveTo(x,y,x+r,y);c.closePath();
        }
        c.fillStyle = fill; c.fill();
        if (stroke) { c.strokeStyle = stroke; c.lineWidth = 2; c.stroke(); }
    }
    function curve(c, start, controls, stroke, width = 3) {
        c.beginPath(); c.moveTo(...start); c.bezierCurveTo(...controls);
        c.strokeStyle = stroke; c.lineWidth = width; c.lineCap = 'round'; c.stroke();
    }
    function gradient(c, a, b, top, bottom) {
        const g = c.createLinearGradient(0, a, 0, b);
        g.addColorStop(0, top); g.addColorStop(1, bottom); return g;
    }
    function glow(c, x, y, r, center, edge) {
        const g = c.createRadialGradient(x, y, 0, x, y, r);
        g.addColorStop(0, center); g.addColorStop(1, edge);
        circle(c, x, y, r, g);
    }
    function star(c, x, y, radius, color, angle = -Math.PI / 2) {
        const pts = Array.from({length: 10}, (_, i) => {
            const a = angle + i * Math.PI / 5;
            const r = i % 2 ? radius * .45 : radius;
            return [x + Math.cos(a) * r, y + Math.sin(a) * r];
        });
        path(c, pts, color);
    }
    function smile(c, x, y, size, color = '#3b465b', expression = 'happy') {
        const eyeY = y - size * .14;
        ellipse(c, x - size * .24, eyeY, size * .055, size * .088, color);
        ellipse(c, x + size * .24, eyeY, size * .055, size * .088, color);
        if (expression === 'sad') {
            curve(c, [x - size * .14, y + size * .14], [x - size * .075, y + size * .02, x + size * .075, y + size * .02, x + size * .14, y + size * .14], color, 2.5);
        } else {
            curve(c, [x - size * .14, y + size * .055], [x - size * .07, y + size * .23, x + size * .07, y + size * .23, x + size * .14, y + size * .055], color, 2.5);
        }
    }
    function cloud(c, x, y, scale = 1, rain = 0, character = true) {
        c.save(); c.translate(x, y); c.scale(scale, scale);
        ellipse(c, 0, 20, 86, 34, '#94b8c5', 0);
        const color = rain > .15 ? '#c1d9e8' : '#f9f8ef';
        const shade = rain > .15 ? '#a7c7da' : '#dfe9e8';
        ellipse(c, -56, 6, 39, 29, shade);
        ellipse(c, -34, -13, 43, 41, color);
        ellipse(c, 18, -28, 51, 46, color);
        ellipse(c, 58, 2, 39, 33, color);
        roundRect(c, -83, 7, 169, 40, 20, color);
        if (character) {
            ellipse(c, -35, 23, 11, 6, '#ebbdac');
            ellipse(c, 38, 23, 11, 6, '#ebbdac');
            smile(c, 1, 21, 64, '#45677a');
        }
        c.restore();
    }
    function hill(c, y, color, points) {
        c.beginPath(); c.moveTo(0, y);
        for (const p of points) c.bezierCurveTo(...p);
        c.lineTo(W, H); c.lineTo(0, H); c.closePath(); c.fillStyle = color; c.fill();
    }
    function flower(c, x, y, scale, hue = '#f9bd74') {
        c.save(); c.translate(x, y); c.scale(scale, scale);
        for (let i=0; i<7; i++) {
            const a = i * TAU / 7;
            ellipse(c, Math.cos(a) * 15, Math.sin(a) * 15, 15, 10, hue, a);
        }
        circle(c, 0, 0, 13, '#ffe29a');
        circle(c, 0, 0, 6, '#d99956');
        c.restore();
    }
    function leaf(c, ax, ay, bx, by, size, color) {
        const dx = bx - ax, dy = by - ay, len = Math.hypot(dx, dy) || 1;
        const nx = -dy / len * size, ny = dx / len * size;
        c.beginPath(); c.moveTo(ax, ay);
        c.bezierCurveTo(ax + dx*.38 + nx, ay + dy*.38 + ny, bx + nx*.65, by + ny*.65, bx, by);
        c.bezierCurveTo(bx - nx*.65, by - ny*.65, ax + dx*.38 - nx, ay + dy*.38 - ny, ax, ay);
        c.fillStyle = color; c.fill();
        curve(c, [ax, ay], [ax + dx*.22, ay + dy*.22, ax + dx*.6, ay + dy*.6, bx, by], '#d4e5ac', 1.8);
    }
    function grass(c, x, y, s, color) {
        curve(c, [x, y], [x-8*s, y-11*s, x-10*s, y-17*s, x-14*s, y-22*s], color, 2.2);
        curve(c, [x, y], [x+4*s, y-8*s, x+1*s, y-18*s, x+3*s, y-27*s], color, 2.2);
        curve(c, [x, y], [x+7*s, y-7*s, x+14*s, y-10*s, x+15*s, y-15*s], color, 2.2);
    }
    function butterfly(c, x, y, t, direction, motion) {
        c.save(); c.translate(x, y); c.scale(direction, 1);
        const flap = motion ? .5 + .5 * Math.abs(Math.sin(t * 4)) : .85;
        ellipse(c, -9 * flap, -6, 12 * flap, 9, '#f7be69', -.55);
        ellipse(c, -7 * flap, 7, 8 * flap, 6, '#d98d6a', .3);
        ellipse(c, 9 * flap, -6, 12 * flap, 9, '#ffe0a6', .55);
        ellipse(c, 7 * flap, 7, 8 * flap, 6, '#dd9875', -.3);
        ellipse(c, 0, 2, 2.5, 11, '#6d6a7c');
        c.restore();
    }
    function drawGarden(c, t, motion) {
        const rainy = progress(t, 14, 17) * (1-progress(t, 22, 25));
        const ending = progress(t, 33, 39);
        const grow = progress(t, 23, 34);
        const wet = progress(t, 17, 24);
        c.fillStyle = gradient(c, 0, H, '#92d7df', '#fdf1cc');
        c.fillRect(0, 0, W, H);
        c.save(); c.globalAlpha = rainy * .49;
        c.fillStyle = gradient(c, 0, H, '#91aebf', '#dfded1'); c.fillRect(0,0,W,H); c.restore();
        glow(c, 810, 102, 105, '#ffe7a7a5', '#ffe7a700');
        circle(c, 810, 102, 45, '#ffe4a0');
        const sunAngle = motion ? t*.055 : .2;
        for (let i=0; i<12; i++) {
            const a = i * TAU/12 + sunAngle;
            curve(c, [810+Math.cos(a)*57,102+Math.sin(a)*57], [810+Math.cos(a)*62,102+Math.sin(a)*62,810+Math.cos(a)*66,102+Math.sin(a)*66,810+Math.cos(a)*71,102+Math.sin(a)*71], '#f9e3b2', 4);
        }
        // Three layers of low, rounded hills form an original little garden landscape.
        hill(c, 333, '#b8d7af', [[130,228,220,281,310,309],[480,365,539,211,688,260],[800,299,853,242,960,270]]);
        hill(c, 398, '#86b4a1', [[140,320,219,342,350,380],[485,418,574,315,654,320],[734,323,868,377,960,342]]);
        hill(c, 432, '#739d7c', [[122,379,190,430,310,424],[485,417,590,402,755,430],[870,452,926,414,960,410]]);
        c.fillStyle = '#d5ba8e';
        c.beginPath(); c.moveTo(287,H); c.bezierCurveTo(366,493,524,478,657,456); c.bezierCurveTo(780,435,864,453,W,492); c.lineTo(W,H); c.closePath(); c.fill();
        for (let i=0; i<18; i++) {
            const x = 20 + i*55, y = 480 + (i*37%54), s=.52+(i%3)*.17;
            if (x > 310 && x < 820) continue;
            grass(c, x, y, s, '#456b58');
            if(i%3===0) flower(c,x+8,y-10,.22,'#f8d69c');
        }
        // Distant orchard trees.
        for (const [x,y,s] of [[85,402,.85],[171,401,.6],[875,392,.7]]) {
            roundRect(c,x-4*s,y-64*s,8*s,65*s,3,'#8a8069');
            ellipse(c,x,y-70*s,28*s,36*s,'#638e77');
            ellipse(c,x-7*s,y-77*s,18*s,24*s,'#85b59a');
        }
        const rainbow = progress(t, 34, 40);
        if (rainbow > 0) {
            c.save(); c.globalAlpha = rainbow*.65; c.lineCap='round';
            ['#e88d8f','#ffd191','#f7e7af','#a9d2b2','#9dbad5'].forEach((col,i) => {
                c.beginPath(); c.arc(675,324,176-i*13,Math.PI*1.08,Math.PI*1.92);
                c.lineWidth=11; c.strokeStyle=col; c.stroke();
            }); c.restore();
        }
        // Small pot with living plant, the emotional focus of the story.
        const potX=530, potY=441;
        ellipse(c,potX,potY+78,92,16,'#65583d42');
        path(c,[[potX-64,potY],[potX+64,potY],[potX+44,potY+69],[potX-44,potY+69]],'#be755a');
        path(c,[[potX+23,potY],[potX+64,potY],[potX+44,potY+69],[potX+17,potY+69]],'#8f584f');
        roundRect(c,potX-70,potY-5,140,21,6,'#dfa17c');
        ellipse(c,potX,potY-3,58,11,wet>.4?'#695844':'#94734e');
        ellipse(c,potX-11,potY-4,9,3,'#b49a67');
        const stemH = lerp(46,156,grow), sway = motion ? Math.sin(t*1.25)*3*grow : 0;
        const tipX = potX + lerp(15,-3,grow) + sway;
        const tipY = potY-stemH;
        curve(c,[potX,potY],[potX+4,potY-stemH*.34,tipX-3,tipY+stemH*.31,tipX,tipY],'#467c62',8);
        const leftY=potY-stemH*.36, rightY=potY-stemH*.63;
        leaf(c,potX,leftY,potX-lerp(32,66,grow),leftY-lerp(2,34,grow),lerp(7,17,grow),'#77ae78');
        leaf(c,potX+3,rightY,potX+lerp(29,66,grow),rightY-lerp(-8,25,grow),lerp(7,17,grow),'#96c683');
        if (grow>.48) {
            const fs = (grow-.48)/.52*1.44;
            flower(c,tipX,tipY,fs,'#eeaa94');
            if (grow>.9) smile(c,tipX,tipY+1,19,'#965c4c');
        } else {
            leaf(c,tipX,tipY,tipX+7,tipY+14,9,'#8eae73');
        }
        if (t>14 && t<25) {
            const alpha = clamp((t-14)/1.4)*clamp((25-t)/1.3);
            // Droplets travel from the moving cloud towards the garden. Repeated positions are time-derived.
            c.save(); c.globalAlpha=alpha;
            for (let i=0;i<27;i++) {
                const f=(t*1.06+i*.137)%1;
                const x=potX+(i*29%96)-48+f*10;
                const y=197+f*238;
                const r=3+((i*3)%4);
                ellipse(c,x,y,r*.54,r*1.1,'#629cb8',-.07);
                if(f>.94) ellipse(c,x,442,3+f*4,1.3,'#d9f0e9');
            } c.restore();
        }
        // The cloud enters from the left, takes care of the plant, and leaves at sunset.
        let cloudX = lerp(80,316,progress(t,0,9));
        cloudX=lerp(cloudX,530,progress(t,9,16));
        cloudX=lerp(cloudX,728,progress(t,33,44));
        const cloudY=lerp(136,150,progress(t,9,16))+ (motion?bob(t,4,.9):0);
        cloud(c,cloudX,cloudY,1.2,rainy,true);
        cloud(c,810,190,.47,0,false);
        if(grow>.72) {
            const a=clamp((grow-.72)/.28);
            c.save(); c.globalAlpha=a;
            butterfly(c,tipX-90+bob(t,49,.55),tipY-30+bob(t,14,1.4),t,1,motion);
            butterfly(c,tipX+97+bob(t,42,.49),tipY+15+bob(t,12,1),t,-1,motion);
            c.restore();
        }
        c.save(); c.globalAlpha=ending*.12;
        c.fillStyle='#ffdfb6'; c.fillRect(0,0,W,H); c.restore();
    }
    // A second original world: a quiet forest road, distant cottages, paper lantern.
    const stars = Array.from({length: 31}, (_, i) => [23+(i*139)%916,22+(i*47)%226,1.5+(i%4)*.68]);
    function pine(c,x,y,s,shade) {
        roundRect(c,x-4*s,y-78*s,8*s,79*s,3,'#223b4b');
        path(c,[[x,y-145*s],[x-38*s,y-47*s],[x+38*s,y-47*s]],shade);
        path(c,[[x,y-113*s],[x-49*s,y-23*s],[x+49*s,y-23*s]],shade);
        path(c,[[x,y-78*s],[x-55*s,y],[x+55*s,y]],shade);
    }
    function cottage(c,x,y,s) {
        roundRect(c,x-30*s,y-34*s,60*s,35*s,3,'#526579');
        path(c,[[x-38*s,y-32*s],[x,y-64*s],[x+37*s,y-32*s]],'#344f63');
        roundRect(c,x-19*s,y-22*s,12*s,11*s,2,'#f7d8a1');
        roundRect(c,x+8*s,y-22*s,12*s,11*s,2,'#f5cb91');
        roundRect(c,x-4*s,y-13*s,8*s,13*s,2,'#354759');
    }
    function lantern(c,x,y,scale,t,light,motion) {
        c.save(); c.translate(x,y); c.scale(scale,scale);
        glow(c,0,-12,110,light?'#ffd88a61':'#ffedd221','#ffdb8900');
        ellipse(c,0,49,44,9,'#09162566');
        const swing=motion?Math.sin(t*2.7)*.12:0;
        c.save(); c.rotate(swing);
        c.beginPath(); c.arc(0,-64,21,Math.PI,0); c.strokeStyle='#e8a970'; c.lineWidth=7; c.stroke();
        roundRect(c,-43,-56,86,80,15,'#997b68');
        roundRect(c,-35,-48,70,64,10,gradient(c,-48,16,'#fff0ad','#ecb36d'));
        roundRect(c,-42,-59,84,12,5,'#704f62');
        roundRect(c,-43,17,86,12,5,'#704f62');
        path(c,[[-25,27],[25,27],[35,43],[-35,43]],'#704f62');
        curve(c,[-33,-45],[-19,-14,-19,8,-33,17],'#f6d79e',4);
        curve(c,[33,-45],[19,-14,19,8,33,17],'#dba169',4);
        smile(c,0,-8,55,'#875849');
        ellipse(c,-22,2,7,4,'#e6a487'); ellipse(c,22,2,7,4,'#e6a487');
        c.restore(); c.restore();
    }
    function tinyStar(c,x,y,s,t,sad,motion) {
        c.save(); c.translate(x,y); c.scale(s,s);
        glow(c,0,0,68,'#ffe7a34d','#ffe7a300');
        const angle=-Math.PI/2+(motion?bob(t,.08,1.6):0);
        star(c,0,0,35,'#fbe4a0',angle);
        star(c,-2,-3,25,'#fff1c1',angle);
        smile(c,0,1,39,'#9b7958',sad?'sad':'happy');
        c.restore();
    }
    function drawStar(c,t,motion) {
        c.fillStyle=gradient(c,0,H,'#17243e','#647c97');c.fillRect(0,0,W,H);
        glow(c,759,103,116,'#e0edf63d','#e0edf600');
        circle(c,760,102,47,'#dce8e7');circle(c,783,88,45,'#223555');
        for (let i=0;i<stars.length;i++) {
            const [x,y,r]=stars[i]; const opacity=motion?.63+.19*Math.sin(t*.7+i):.8;
            c.save(); c.globalAlpha=opacity;circle(c,x,y,r,'#e9ebd2');c.restore();
        }
        hill(c,327,'#526780',[[125,233,238,270,340,315],[444,359,486,310,600,270],[748,211,866,316,960,300]]);
        hill(c,415,'#304d61',[[136,360,260,409,377,360],[480,319,604,265,717,304],[859,334,876,356,960,365]]);
        hill(c,484,'#263f4c',[[180,397,215,421,342,431],[493,443,569,342,716,379],[823,407,891,422,960,419]]);
        for(const [x,y,s] of [[64,436,.9],[123,419,.63],[250,427,.55],[823,436,.9],[903,452,1.2]]) pine(c,x,y,s,'#233d4a');
        for (const [x,y,s] of [[65,373,.68],[104,375,.5],[171,391,.6]]) cottage(c,x,y,s);
        // Path rises uphill to a rounded summit. The journey is always visible.
        c.beginPath(); c.moveTo(0,539); c.bezierCurveTo(206,474,365,488,487,425);
        c.bezierCurveTo(606,363,682,315,716,330);
        c.bezierCurveTo(698,363,690,382,622,431);
        c.bezierCurveTo(494,525,397,531,328,540);c.closePath();
        c.fillStyle='#89918f';c.fill();
        curve(c,[15,535],[280,501,352,490,485,433],'#b4b5a2',2);
        // Little wildflowers and rounded stones in the grass.
        for(let i=0;i<17;i++) {
            const x=13+(i*61)%935,y=460+(i*29)%65;
            if(x>210&&x<740)continue;
            ellipse(c,x,y,8+(i%4),3.7,'#5b746e');
            if(i%2===0) grass(c,x,y+1,.48,'#678e8e');
        }
        const falling=progress(t,7.8,13.8);
        const stay=progress(t,13.8,16);
        const journey=progress(t,23.5,35);
        const lift=progress(t,34.8,40.5);
        // Gentle wandering, then escort the friend up the hill.
        let lx=lerp(93,326,progress(t,0,9));
        lx=lerp(lx,461,progress(t,13,22));
        lx=lerp(lx,685,journey);
        let ly=lerp(462,445,progress(t,0,9));
        ly=lerp(ly,418,progress(t,13,22));
        ly=lerp(ly,343,journey);
        if(t>35) lx=lerp(lx,657,progress(t,40,47));
        if(motion&&t<35) ly+=bob(t,3,2.4);
        let sx=lerp(681,496,falling),sy=lerp(61,395,falling);
        if(t>=13.8) { sx=lerp(496,509,stay);sy=lerp(395,389,stay); }
        if(t>=23.5) { sx=lerp(509,704,journey); sy=lerp(389,306,journey); }
        if(t>=34.8) { sx=lerp(704,667,lift);sy=lerp(306,63,lift); }
        if(t>=16&&t<41&&motion) sy+=bob(t,4,1.6);
        if(t>=7.8&&t<13.8) {
            // Past positions along the fall trace make the path readable.
            for(let i=1;i<=5;i++) {
                const q=progress(t-i*.18,7.8,13.8);
                c.save();c.globalAlpha=.16*(1-i/6);circle(c,lerp(681,496,q),lerp(61,395,q),8-i*.8,'#ffe5a7');c.restore();
            }
        }
        if(t>=14&&t<39.4) {
            const aura=progress(t,15,20)*(1-progress(t,35,39.4));
            c.save();c.globalAlpha=aura*.6;
            glow(c,(lx+sx)/2,(ly+sy)/2-12,96,'#f4d0a33a','#ffd88a00');c.restore();
        }
        lantern(c,lx,ly,1.12,t,t>=15&&t<42,motion);
        const sScale=t<7.8?.38:lerp(.38,.93,falling)*(1-.55*lift);
        tinyStar(c,sx,sy,sScale,t, t>12&&t<20,motion);
        if(t>40.5) {
            const end=progress(t,40.5,45.5);
            c.save();c.globalAlpha=end*.60;
            curve(c,[sx,sy],[sx-18,sy+14,sx-33,sy+35,sx-57,sy+40],'#c1d6e0',1.8);
            curve(c,[sx,sy],[sx+21,sy-13,sx+40,sy-18,sx+63,sy-22],'#c1d6e0',1.8);
            star(c,sx-57,sy+40,9,'#f2dfbe'); star(c,sx+63,sy-22,7,'#f5e1b4');
            c.restore();
        }
    }
    function renderFrame(c, storyIndex, time, motion = true) {
        if (!c) return;
        c.save();c.setTransform(c.canvas.width/W,0,0,c.canvas.height/H,0,0);
        c.lineJoin='round';c.lineCap='round';
        if (storyIndex===0) drawGarden(c,time,motion);
        else if (storyIndex===1) drawStar(c,time,motion);
        else if (island) island.draw(c,storyIndex-2,time,motion);
        c.restore();
    }

    const caption = document.getElementById('filmCaption'), title = document.getElementById('episodeTitle');
    const number = document.getElementById('episodeNumber'), seek = document.getElementById('filmSeek');
    const currentTime = document.getElementById('currentTime'), totalTime = document.getElementById('totalTime');
    const playButton = document.getElementById('playPause'), bigPlay = document.getElementById('bigPlay');
    const replay = document.getElementById('replayFilm'), status = document.getElementById('playerStatus');
    const cards = [...document.querySelectorAll('[data-episode]')];
    const transcript = document.getElementById('storyText');
    const seasonNav=document.getElementById('seasonNav'), previous=document.getElementById('previousEpisode');
    const next=document.getElementById('nextEpisode'), seasonPosition=document.getElementById('seasonPosition');
    const resumeSeason=document.getElementById('resumeSeason'), summary=document.getElementById('seasonProgressSummary');
    const seasonEntries=stories.filter(story=>story.season===1);
    const storageKey='restopark.cartoonSeason1.v1';
    let index=0, time=0, playing=false, raf=0, baseline=0, baseTime=0, sceneIndex=-1, lastSaved=0;
    const timeLabel = n => Math.floor(n/60)+':'+String(Math.floor(n%60)).padStart(2,'0');
    // Only three bounded numeric positions and an episode name are stored. No
    // identifiers, cookies, cross-device tracking, or network writes.
    const watchState={last:null,positions:Object.create(null),completed:Object.create(null)};
    function readProgress() {
        try {
            const stored=window.localStorage.getItem(storageKey)||'null';
            if(stored.length>2048)return;
            const raw=JSON.parse(stored);
            if(!raw||typeof raw!=='object'||Array.isArray(raw))return;
            if(seasonEntries.some(st=>st.id===raw.last))watchState.last=raw.last;
            for(const st of seasonEntries) {
                const value=raw.positions&&raw.positions[st.id];
                if(typeof value==='number'&&Number.isFinite(value)&&value>=0)watchState.positions[st.id]=clamp(value,0,st.duration);
                if(raw.completed&&raw.completed[st.id]===true)watchState.completed[st.id]=true;
                if(watchState.positions[st.id]===st.duration)watchState.completed[st.id]=true;
            }
        } catch(_) { /* corrupt or unavailable local storage does not prevent playback */ }
    }
    function savedPosition(story) { return watchState.positions[story.id]||0; }
    function updateSeasonCatalog() {
        let watched=0;
        for(const st of seasonEntries) {
            const pos=savedPosition(st);
            const completed=watchState.completed[st.id];
            if(completed)watched++;
            const card=cards.find(el=>el.dataset.episode===st.id);
            if(!card)continue;
            card.querySelector('progress').value=pos;
            card.querySelector('.series-progress-text').textContent=completed?(pos<st.duration?'Просмотрено · Повтор '+timeLabel(pos):'Просмотрено'):pos>0?'Позиция '+timeLabel(pos)+' из '+timeLabel(st.duration):'Не начато';
        }
        summary.textContent=watched+' из '+seasonEntries.length+' просмотрено';
        resumeSeason.disabled=!seasonEntries.length;
        resumeSeason.textContent=watchState.last?'▶ Продолжить сериал':'▶ Перейти к сериалу';
    }
    function saveProgress(force=false) {
        const story=stories[index];
        if(!story.season)return;
        const now=performance.now();
        if(!force&&now-lastSaved<1000)return;
        lastSaved=now;
        watchState.last=story.id;
        // Never round up an almost-complete episode into a completed one.
        watchState.positions[story.id]=time>=story.duration?story.duration:Math.floor(time*10)/10;
        if(time>=story.duration)watchState.completed[story.id]=true;
        try { window.localStorage.setItem(storageKey,JSON.stringify(watchState)); } catch(_) { /* keep in-memory progress */ }
        updateSeasonCatalog();
    }
    function updateFrame() {
        const story=stories[index];
        renderFrame(ctx,index,time,!reduced);
        seek.value=String(time);
        seek.setAttribute('aria-valuetext',timeLabel(time)+' из '+timeLabel(story.duration));
        currentTime.textContent=timeLabel(time);
        const nextScene=story.scenes.findIndex((s,i)=> time>=s[0]&&(time<s[1]||i===story.scenes.length-1));
        if (nextScene!==sceneIndex&&nextScene>=0) {
            sceneIndex=nextScene;caption.textContent=story.scenes[nextScene][2];
            canvas.setAttribute('aria-label','Кадр мультфильма «'+story.title+'». '+story.scenes[nextScene][2]);
        }
    }
    function updateButtons() {
        playButton.textContent=playing?'❚❚ Пауза': time>=stories[index].duration?'▶ Ещё раз':'▶ Смотреть';
        bigPlay.hidden=playing;
        bigPlay.setAttribute('aria-label',time>=stories[index].duration?'Повторить мультфильм':'Смотреть мультфильм');
    }
    function pause(message='Пауза. Продолжите в любое время.') {
        if(raf)cancelAnimationFrame(raf);
        raf=0;playing=false;updateButtons();status.textContent=message;
        saveProgress(true);
    }
    function endMessage() {
        const story=stories[index];
        if(story.season&&story===seasonEntries[seasonEntries.length-1])return 'Конец первого сезона. Спасибо, что смотрели! Можно повторить любую серию.';
        return story.season?'Конец серии. Выберите следующую или посмотрите эту ещё раз.':'Конец истории. Можно посмотреть ещё раз или выбрать другую.';
    }
    function tick(now) {
        if(!playing)return;
        time=clamp(baseTime+(now-baseline)/1000,0,stories[index].duration);
        updateFrame();
        if(time>=stories[index].duration)pause(endMessage());
        else { saveProgress(false);raf=requestAnimationFrame(tick); }
    }
    function play() {
        if(!ctx) { status.textContent='Рисование не поддерживается браузером. Историю можно прочитать ниже.';return; }
        if(playing||document.hidden)return;
        if(time>=stories[index].duration)time=0;
        baseTime=time;baseline=performance.now();playing=true;
        updateButtons();status.textContent='Идёт показ · Без звука';updateFrame();saveProgress(true);
        raf=requestAnimationFrame(tick);
    }
    function toggle() { if(playing)pause();else play(); }
    function updateSeasonNav() {
        const story=stories[index];
        const offset=seasonEntries.findIndex(st=>st.id===story.id);
        seasonNav.hidden=offset<0;
        previous.disabled=offset<=0;
        next.disabled=offset<0||offset>=seasonEntries.length-1;
        seasonPosition.textContent=offset<0?'':'Серия '+(offset+1)+' из '+seasonEntries.length;
    }
    function select(newIndex) {
        if(newIndex<0||newIndex>=stories.length)return;
        const changed=newIndex!==index;
        pause('История готова. Нажмите «Смотреть».');
        index=newIndex;sceneIndex=-1;
        const story=stories[index];
        time=story.season?savedPosition(story):0;
        title.textContent=story.title;
        number.textContent=story.season?'СЕЗОН '+story.season+' · СЕРИЯ '+story.number+' · '+story.duration+' СЕК':'ИСТОРИЯ '+story.number+' · '+story.duration+' СЕК';
        totalTime.textContent=timeLabel(story.duration);
        seek.max=String(story.duration);
        transcript.replaceChildren(...story.scenes.map(s=>{
            const li=document.createElement('li');
            const segment=document.createElement('strong');segment.textContent=timeLabel(s[0])+' — ';
            li.append(segment,document.createTextNode(s[2]));return li;
        }));
        cards.forEach(card=>card.setAttribute('aria-pressed',String(card.dataset.episode===story.id)));
        updateFrame();updateButtons();updateSeasonNav();
        if(story.season){ watchState.last=story.id;saveProgress(true); }
        if(story.season&&time>0)status.textContent=time>=story.duration?'Серия просмотрена. Нажмите «Ещё раз» для повтора.':'Позиция восстановлена: '+timeLabel(time)+'. Нажмите «Смотреть».';
        else if(reduced)status.textContent='Движение фона уменьшено. Показ запускается только по вашему выбору.';
        else if(changed)status.textContent=story.season?'Серия готова. Нажмите «Смотреть».':'История готова. Нажмите «Смотреть».';
    }
    function moveEpisode(delta) {
        const offset=seasonEntries.findIndex(st=>st.id===stories[index].id)+delta;
        if(offset<0||offset>=seasonEntries.length)return;
        select(stories.findIndex(st=>st.id===seasonEntries[offset].id));
    }
    playButton.addEventListener('click',toggle);
    bigPlay.addEventListener('click',()=>{
        play();
        if(playing)playButton.focus({preventScroll:true});
    });
    replay.addEventListener('click',()=>{pause('История с начала.');time=0;updateFrame();play();});
    seek.addEventListener('input',()=>{
        time=clamp(Number(seek.value)||0,0,stories[index].duration);
        baseTime=time; baseline=performance.now();updateFrame();saveProgress(true);
        if(time>=stories[index].duration)pause(endMessage());
        else if(!playing){ updateButtons(); status.textContent='Выбран момент истории. Нажмите «Смотреть».'; }
    });
    cards.forEach(card=>card.addEventListener('click',()=>{
        const i=stories.findIndex(st=>st.id===card.dataset.episode);
        if(i>=0){select(i);focusFilm();}
    }));
    function focusFilm(){
        title.scrollIntoView({block:'center',behavior:reduced?'auto':'smooth'});
        playButton.focus({preventScroll:true});
    }
    previous.addEventListener('click',()=>moveEpisode(-1));
    next.addEventListener('click',()=>moveEpisode(1));
    resumeSeason.addEventListener('click',()=>{
        if(!seasonEntries.length)return;
        let selected=seasonEntries.find(st=>st.id===watchState.last)||seasonEntries[0];
        const k=seasonEntries.indexOf(selected);
        if(savedPosition(selected)>=selected.duration&&k<seasonEntries.length-1)selected=seasonEntries[k+1];
        select(stories.findIndex(st=>st.id===selected.id));focusFilm();
    });
    document.addEventListener('visibilitychange',()=>{if(document.hidden&&playing)pause('Показ остановлен, пока вкладка скрыта.');});
    window.addEventListener('pagehide',()=>{if(playing)pause('Показ остановлен.');else saveProgress(true);});
    if(reduceQuery.addEventListener)reduceQuery.addEventListener('change',e=>{ reduced=e.matches;updateFrame(); });
    renderFrame(document.getElementById('gardenPoster').getContext('2d'),0,37,false);
    renderFrame(document.getElementById('starPoster').getContext('2d'),1,24,false);
    ['islandLetterPoster','islandBridgePoster','islandLightPoster'].forEach((poster,i)=>{
        if(seasonEntries[i])renderFrame(document.getElementById(poster).getContext('2d'),i+2,seasonEntries[i].poster,false);
    });
    readProgress();updateSeasonCatalog();
    const remembered=stories.findIndex(st=>st.season&&st.id===watchState.last);
    select(remembered>=0?remembered:0);
})();
