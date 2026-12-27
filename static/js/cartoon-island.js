/* Season 1: original hand-drawn vector animation and stories, with no imported
 * media, remote requests, sound, or character assets. All coordinates are
 * deterministic functions of the local playback time. */
(() => {
    'use strict';
    const W=960,H=540,TAU=Math.PI*2;
    const stories=[
        {id:'island-letter',season:1,number:'01',title:'Письмо от моря',duration:54,poster:34,
            scenes:[
                [0,8,'На Острове маленьких чудес жил Мохлик. Он любил гулять по берегу вместе с птичкой Пёрышем.'],
                [8,17,'В тот день волны принесли бумажную лодочку. Она качалась далеко от берега.'],
                [17,29,'Друзья придумали, как помочь лодочке: длинная веточка и петля из травинки стали спасательным багром.'],
                [29,39,'Мохлик осторожно подтянул лодочку к берегу. Внутри оказалось письмо с рисунком маяка!'],
                [39,48,'Письмо звало друзей на далёкий холм. Пёрыш заметил тропинку, ведущую в глубь острова.'],
                [48,54,'Лодочка спасена, письмо найдено. Друзья отправились дальше — навстречу новым чудесам.'],
            ]},
        {id:'island-bridge',season:1,number:'02',title:'Мостик для друга',duration:57,poster:42,
            scenes:[
                [0,9,'Мохлик и Пёрыш идут по тропинке с письмом. Впереди уже видна крыша маяка.'],
                [9,20,'Весёлый ручеёк стал шире после дождя. Старый мостик не дотягивался до другого берега.'],
                [20,30,'Пёрыш принёс сухие листочки, а Мохлик нашёл на берегу лёгкие дощечки.'],
                [30,41,'Шаг за шагом друзья вместе собрали новый мостик. Теперь переходить ручеёк было приятно.'],
                [41,51,'Мохлик перешёл на другой берег, а Пёрыш перелетел рядом. Они помогли друг другу!'],
                [51,57,'Ручеёк остался позади. Друзья помахали его рыбкам и увидели маяк совсем близко.'],
            ]},
        {id:'island-light',season:1,number:'03',title:'Свет на острове',duration:61,poster:53,
            scenes:[
                [0,10,'К вечеру Мохлик и Пёрыш добрались до маяка. Только его верхнее окошко почему-то не светилось.'],
                [10,21,'В письме был нарисован сверкающий морской камешек. Друзья поняли: нужно найти волшебное сердечко маяка.'],
                [21,33,'Пёрыш заметил что-то блестящее возле тропинки. Мохлик бережно поднял находку и очистил её от песка.'],
                [33,45,'Камешек оказался на своём месте в маленьком волшебном маяке, и башня засияла.'],
                [45,55,'Тёплый свет показал бумажной лодочке путь домой. В море зажглись отражения звёзд.'],
                [55,61,'Мохлик и Пёрыш встречали ночь на острове. Вместе они сделали три маленьких чуда. Конец первого сезона.'],
            ]},
    ];
    const clamp=n=>Math.max(0,Math.min(1,n));
    const smooth=n=>{n=clamp(n);return n*n*(3-2*n);};
    const p=(t,start,end)=>smooth((t-start)/(end-start));
    const mix=(a,b,n)=>a+(b-a)*n;
    const sin=(t,f=1)=>Math.sin(t*f);
    function poly(c,points,fill,stroke=null,width=2){
        c.beginPath();points.forEach(([x,y],i)=>i?c.lineTo(x,y):c.moveTo(x,y));c.closePath();
        if(fill){c.fillStyle=fill;c.fill();}
        if(stroke){c.lineWidth=width;c.strokeStyle=stroke;c.stroke();}
    }
    function oval(c,x,y,rx,ry,col,angle=0){
        if(rx<=0||ry<=0)return;c.beginPath();c.ellipse(x,y,rx,ry,angle,0,TAU);c.fillStyle=col;c.fill();
    }
    function dot(c,x,y,r,col){oval(c,x,y,r,r,col);}
    function box(c,x,y,w,h,r,col,stroke){
        if(w<=0||h<=0)return;r=Math.min(w/2,h/2,r);
        c.beginPath();c.moveTo(x+r,y);c.lineTo(x+w-r,y);c.quadraticCurveTo(x+w,y,x+w,y+r);
        c.lineTo(x+w,y+h-r);c.quadraticCurveTo(x+w,y+h,x+w-r,y+h);
        c.lineTo(x+r,y+h);c.quadraticCurveTo(x,y+h,x,y+h-r);c.lineTo(x,y+r);c.quadraticCurveTo(x,y,x+r,y);c.closePath();
        c.fillStyle=col;c.fill();if(stroke){c.strokeStyle=stroke;c.lineWidth=2;c.stroke();}
    }
    function line(c,x,y,pts,col,width=3){
        c.beginPath();c.moveTo(x,y);c.bezierCurveTo(...pts);c.strokeStyle=col;c.lineWidth=width;c.lineCap='round';c.stroke();
    }
    function grad(c,x1,y1,x2,y2,top,bottom){
        const g=c.createLinearGradient(x1,y1,x2,y2);g.addColorStop(0,top);g.addColorStop(1,bottom);return g;
    }
    function halo(c,x,y,r,start,end){
        const g=c.createRadialGradient(x,y,0,x,y,r);g.addColorStop(0,start);g.addColorStop(1,end);dot(c,x,y,r,g);
    }
    function face(c,x,y,s,kind='happy'){
        const col='#3b5257';
        oval(c,x-s*.23,y-s*.11,s*.052,s*.08,col);oval(c,x+s*.23,y-s*.11,s*.052,s*.08,col);
        oval(c,x-s*.32,y+s*.06,s*.10,s*.05,'#e4ad85');
        oval(c,x+s*.32,y+s*.06,s*.10,s*.05,'#e4ad85');
        if(kind==='sad')line(c,x-s*.12,y+s*.14,[x-s*.06,y,x+s*.06,y,x+s*.12,y+s*.14],col,2);
        else line(c,x-s*.12,y+s*.06,[x-s*.05,y+s*.2,x+s*.05,y+s*.2,x+s*.12,y+s*.06],col,2);
    }
    function leafy(c,x,y,w,h,ang,col){
        c.save();c.translate(x,y);c.rotate(ang);
        c.beginPath();c.moveTo(0,0);c.bezierCurveTo(-w*.8,-h*.3,-w*.45,-h*.8,0,-h);c.bezierCurveTo(w*.7,-h*.75,w*.6,-h*.24,0,0);
        c.fillStyle=col;c.fill();line(c,0,0,[0,-h*.25,0,-h*.57,0,-h*.83],'#d2e3a8',1.7);c.restore();
    }
    // A soft moss creature with a crescent leaf crest, satchel and two little boots.
    function moh(c,x,y,s,t,{walk=0,kind='happy',reach=0,motion=true,dir=1}={}){
        c.save();c.translate(x,y);c.scale(s*dir,s);
        oval(c,0,3,44,10,'#223b3b38');
        const step=motion?sin(t,7.2)*9*walk:0;
        ellipseBoot(-19,step);ellipseBoot(19,-step);
        c.save();c.translate(0,motion?sin(t,7.2)*2.3*walk:0);
        // Huggable bean shape built from overlapping irregular ovals.
        oval(c,0,-48,42,45,'#4d896b');
        oval(c,-8,-57,41,43,grad(c,0,-100,0,-8,'#a8c987','#75a873'));
        dot(c,-28,-72,8,'#b7d19a');dot(c,27,-54,5,'#8dbd83');
        leafy(c,-13,-91,12,32,-.61,'#537d59');leafy(c,1,-93,13,39,.33,'#88b77c');
        oval(c,-43,-35,11,18,'#699f71',.57);
        c.save();c.translate(37,-38);c.rotate(-reach*.8);
        oval(c,0,12,10,19,'#699f71',-.2);c.restore();
        face(c,2,-56,58,kind);
        // Canvas satchel and strap, not a licensed character design.
        line(c,-24,-83,[-8,-53,8,-27,20,-21],'#ab8954',6);
        box(c,10,-36,27,24,7,'#dbad6d','#987046');box(c,12,-35,23,11,5,'#ebc98e');
        dot(c,23,-25,2.4,'#a27042');
        c.restore();c.restore();
        function ellipseBoot(dx,dy){oval(c,dx,-8+dy*.43,15,12,'#586e60');oval(c,dx+3,-6+dy*.43,13,7,'#779483');}
    }
    // Pёрыш: an original tiny tan bird with a two-feather blue tail.
    function bird(c,x,y,s,t,motion=true,flight=false,dir=1){
        c.save();c.translate(x,y);c.scale(s*dir,s);
        if(!flight)oval(c,0,2,23,5,'#203d4238');
        const flap=motion&&flight?.4+Math.abs(sin(t,9))*.75:.75;
        poly(c,[[-21,-13],[-45,-34],[-36,-12],[-49,-5],[-19,-2]],'#7a9caa');
        oval(c,0,-16,26,22,'#dd9b72');oval(c,8,-25,18,18,'#f1c99b');
        oval(c,-1,-11,19,11,'#ebba88');
        c.save();c.translate(-8,-15);c.rotate(flight?-.65+flap*.6:.1);
        oval(c,-8,2,20,10*flap,'#b97861');c.restore();
        poly(c,[[23,-28],[35,-24],[23,-21]],'#a96f4a');
        dot(c,13,-30,3.8,'#3f5058');dot(c,14,-31,1.3,'#fef5e8');
        if(!flight){line(c,-2,0,[-3,4,-3,6,-6,8],'#6b7567',2);line(c,8,-1,[7,5,7,6,6,8],'#6b7567',2);}
        c.restore();
    }
    function cloud(c,x,y,s,col='#fff7e2bb'){
        oval(c,x-30*s,y,38*s,15*s,col);oval(c,x+3*s,y-9*s,35*s,24*s,col);oval(c,x+34*s,y+1*s,37*s,15*s,col);
    }
    function hill(c,y,col,points){
        c.beginPath();c.moveTo(0,y);points.forEach(a=>c.bezierCurveTo(...a));
        c.lineTo(W,H);c.lineTo(0,H);c.closePath();c.fillStyle=col;c.fill();
    }
    function grass(c,x,y,s,col='#688776'){
        line(c,x,y,[x-4*s,y-8*s,x-10*s,y-13*s,x-12*s,y-16*s],col,2);
        line(c,x,y,[x+2*s,y-9*s,x+4*s,y-14*s,x+1*s,y-22*s],col,2);
        line(c,x,y,[x+7*s,y-4*s,x+9*s,y-9*s,x+15*s,y-13*s],col,2);
    }
    function flower(c,x,y,s){
        line(c,x,y,[x,y-8*s,x-3*s,y-18*s,x,y-23*s],'#557d68',2);
        for(let i=0;i<5;i++){const a=i*TAU/5;oval(c,x+Math.cos(a)*5*s,y-23*s+Math.sin(a)*5*s,5*s,3*s,'#f0c5a6',a);}
        dot(c,x,y-23*s,3*s,'#e0ad76');
    }
    function stone(c,x,y,s,col='#b4a79a'){oval(c,x,y,16*s,7*s,col);oval(c,x-3*s,y-2*s,10*s,4*s,'#dbd0b750');}
    function pine(c,x,y,s,col){
        box(c,x-4*s,y-61*s,8*s,61*s,2,'#907c69');
        [0,22,44].forEach((v,i)=>poly(c,[[x,y-(105-v)*s],[x-(24+i*7)*s,y-(48-v)*s],[x+(24+i*7)*s,y-(48-v)*s]],col));
    }
    function tower(c,x,y,s,lit=0,t=0,motion=true){
        c.save();c.translate(x,y);c.scale(s,s);
        oval(c,0,10,51,13,'#5e71674d');
        poly(c,[[-33,0],[33,0],[23,-109],[-23,-109]],'#e4d7ba');
        poly(c,[[-30,-20],[30,-20],[26,-43],[-26,-43]],'#bc8d7e');
        poly(c,[[6,0],[33,0],[23,-109],[11,-109]],'#b2a7a5');
        box(c,-10,-24,20,25,5,'#68868b');dot(c,5,-11,2,'#e3cf9f');
        roundTowerLamp();
        c.restore();
        function roundTowerLamp(){
            if(lit>0){
                c.save();c.globalAlpha=lit;
                const endX=motion?370+sin(t,.35)*90:370;
                const endY=-109+(motion?sin(t,.35)*48:0);
                const beam=grad(c,0,-111,endX,endY,'#ffe9a8b8','#ffe9a800');
                poly(c,[[0,-117],[endX,endY-60],[endX,endY+60]],beam);
                halo(c,0,-118,110,'#ffe6a95c','#ffe6a900');c.restore();
            }
            box(c,-31,-119,62,20,4,'#748e94');
            box(c,-24,-146,48,30,4,lit?'#fff1c6':'#668391','#526c7c');
            box(c,-17,-140,34,19,3,lit?'#f7d58c':'#869da3');
            box(c,-2,-146,4,30,0,'#526c7c');
            poly(c,[[-33,-145],[0,-171],[33,-145]],'#9c6d6c');
            dot(c,0,-171,4,'#efca9b');
        }
    }
    function boat(c,x,y,s,t,motion,open=0){
        c.save();c.translate(x,y+(motion?sin(t,1.7)*3:0));c.scale(s,s);
        c.rotate(motion?sin(t,1.4)*.045:0);
        oval(c,0,12,49,6,'#5a82905c');
        poly(c,[[-52,-9],[52,-9],[34,13],[-29,13]],'#f6e8cd');
        poly(c,[[-53,-9],[-11,-36],[0,-10]],'#fff9e8');
        poly(c,[[0,-10],[11,-36],[52,-9]],'#e3d3b5');
        poly(c,[[-12,-15],[-1,-46],[13,-16]],'#f4debd');
        if(open>0){c.save();c.globalAlpha=open;letter(c,0,-36,0.65);c.restore();}
        c.restore();
    }
    function letter(c,x,y,s){
        c.save();c.translate(x,y);c.scale(s,s);c.rotate(-.08);
        box(c,-26,-18,52,36,3,'#f8eaca','#ad9378');
        poly(c,[[-26,-17],[0,2],[26,-17]],'#e8cfaa','#ad9378',1);
        dot(c,17,-8,5,'#bf8578');c.restore();
    }
    function paperMap(c,x,y,s){
        c.save();c.translate(x,y);c.scale(s,s);c.rotate(.06);
        poly(c,[[-40,-29],[-14,-19],[14,-29],[40,-18],[40,29],[14,20],[-14,29],[-40,19]],'#f6e7c7','#ab977b',2);
        line(c,-29,12,[-13,-14,-7,11,9,-2],'#af9e80',2);
        poly(c,[[11,11],[29,11],[26,-5],[14,-5]],'#b98275');
        poly(c,[[10,-4],[20,-13],[30,-4]],'#8f7370');
        dot(c,20,-.5,2.5,'#f9d69f');c.restore();
    }
    function pebbly(c,x,y,s,t){
        c.save();c.translate(x,y);c.scale(s,s);
        halo(c,0,0,50,'#ffe0a050','#ffe0a000');
        poly(c,[[-23,13],[-29,-8],[-12,-23],[17,-20],[28,-4],[19,19]],'#e2b070','#a47a54',2);
        poly(c,[[-29,-8],[-12,-23],[17,-20],[1,-4]],'#fff2b8');
        poly(c,[[1,-4],[17,-20],[28,-4],[19,19]],'#c3945c');
        c.restore();
    }
    function sea(c,t,motion){
        c.fillStyle=grad(c,0,246,0,H,'#85c5c6','#4f9fa9');c.fillRect(0,247,W,H-247);
        for(let i=0;i<20;i++){
            const x=(i*111)%W,y=282+(i*37)%233,phase=motion?sin(t*.9+i)*8:0;
            line(c,x+phase,y,[x+phase+17,y-5,x+phase+28,y+4,x+phase+53,y-1],i%3===0?'#dce9d28c':'#9ed0c8b0',2+i%2);
        }
    }
    function shore(c,t,motion){
        c.fillStyle=grad(c,0,0,0,280,'#95cfd1','#fff1d2');c.fillRect(0,0,W,H);
        halo(c,785,91,112,'#ffe4a798','#ffe4a700');dot(c,785,91,42,'#fee6ae');
        cloud(c,135+(motion?sin(t,.19)*12:0),89,1.1);cloud(c,529,113,.65);
        // Distant green headlands and the lighthouse, the constant landmark.
        hill(c,256,'#93b7a3',[[115,177,278,215,389,257],[512,305,589,199,721,217],[817,207,892,199,W,220]]);
        tower(c,837,234,.54,0,t,motion);
        sea(c,t,motion);
        c.beginPath();c.moveTo(0,336);c.bezierCurveTo(170,330,248,405,397,392);c.bezierCurveTo(510,381,619,421,960,469);c.lineTo(W,H);c.lineTo(0,H);c.closePath();
        c.fillStyle='#e6c6a0';c.fill();
        curveBeach();
        hill(c,493,'#89ad8d',[[110,438,175,468,279,503],[444,541,641,504,785,523],[876,522,920,508,960,515]]);
        for(let i=0;i<8;i++){const x=17+i*107,y=493+(i*31%38);grass(c,x,y,.6);if(i%3===0)flower(c,x+15,y+2,.65);}
        for(const [x,y,s] of [[111,422,.8],[367,445,.8],[677,492,.7],[890,502,.9]])stone(c,x,y,s);
        function curveBeach(){
            line(c,0,343,[170,338,248,412,397,399],'#fff4d2',6);
            line(c,397,399,[510,388,619,428,960,476],'#fff4d2',5);
        }
    }
    function episodeLetter(c,t,motion){
        shore(c,t,motion);
        const arrive=p(t,0,12), found=p(t,10,17), rescue=p(t,21,34), inspect=p(t,32,38), leave=p(t,47,54);
        const mx=mix(mix(118,411,arrive),666,leave), my=mix(mix(454,444,arrive),493,leave);
        let bx=mix(780,635,found),by=mix(308,361,found);
        bx=mix(bx,475,rescue);by=mix(by,409,rescue);
        if(t>39){bx=mix(475,509,p(t,39,47));by=mix(409,431,p(t,39,47));}
        boat(c,bx,by,.84,t,motion,inspect*(1-p(t,39,42)));
        if(t>=17&&t<37){
            const f=p(t,17,22)*(1-p(t,34,37));
            const reachX=mix(mx+25,bx-16,f),reachY=mix(my-30,by-4,f);
            line(c,mx+25,my-35,[mx+85,my-65,reachX-40,reachY-5,reachX,reachY],'#897d5c',8);
            line(c,mx+24,my-38,[mx+85,my-68,reachX-40,reachY-9,reachX,reachY-2],'#c4b38a',2.4);
            c.beginPath();c.ellipse(reachX+7,reachY,15,8,0,0,TAU);c.strokeStyle='#729581';c.lineWidth=4;c.stroke();
        }
        moh(c,mx,my,1.04,t,{walk:(1-arrive)+leave,reach:t>17&&t<37?.8:0,kind:t>9&&t<17?'sad':'happy',motion});
        let birdX=mix(mx+85,bx-10,p(t,14,23)*(1-p(t,26,32)));
        let birdY=mix(my-118,by-51,p(t,14,23)*(1-p(t,26,32)));
        if(t>=40){birdX=mix(mx+90,mx+165,p(t,40,47));birdY=my-90;}
        bird(c,birdX,birdY+(motion?sin(t,2)*5:0),.91,t,motion,true);
        if(t>=31&&t<44){
            c.save();c.globalAlpha=inspect*(1-p(t,41,44));
            paperMap(c,mx+75,my-108,1.3);
            c.restore();
        }
        if(t>=43)letter(c,mx+30,my-57,.45);
        // Gentle pebbles in the wet sand and water ripples around the saved boat.
        if(t>=29&&t<40){
            c.save();c.globalAlpha=.5*(1-p(t,36,40));
            for(let i=0;i<3;i++){c.beginPath();c.ellipse(bx,by+9,57+i*9,8+i*3,0,.2,Math.PI-.2);c.strokeStyle='#e4f0db';c.lineWidth=2;c.stroke();}
            c.restore();
        }
    }
    function streamValley(c,t,motion){
        c.fillStyle=grad(c,0,0,0,350,'#aed9d5','#fcf0cf');c.fillRect(0,0,W,H);
        dot(c,207,83,39,'#fae3aa');cloud(c,372,89,.75);cloud(c,680,117,1);
        hill(c,313,'#a4bf9e',[[176,174,277,265,388,282],[577,305,613,203,753,206],[857,209,924,243,960,267]]);
        tower(c,773,268,.61,0,t,motion);
        hill(c,375,'#82a78d',[[135,286,243,310,380,350],[565,404,660,296,754,311],[840,329,900,355,960,332]]);
        hill(c,436,'#b1bd89',[[141,333,270,379,365,409],[545,464,629,347,744,362],[856,375,921,411,960,398]]);
        // The narrow channel widens toward the viewer.
        c.beginPath();c.moveTo(517,281);
        c.bezierCurveTo(441,322,414,350,455,384);
        c.bezierCurveTo(515,437,494,467,426,540);
        c.lineTo(668,540);c.bezierCurveTo(706,473,660,420,582,382);
        c.bezierCurveTo(536,357,544,327,552,281);c.closePath();
        c.fillStyle=grad(c,0,281,0,H,'#9ccfca','#5aa8b2');c.fill();
        line(c,517,282,[441,322,414,350,455,384],'#e4edcc',3);
        line(c,455,384,[515,437,494,467,426,540],'#e4edcc',4);
        line(c,582,382,[660,420,706,473,668,540],'#d9e3bc',3);
        for(let i=0;i<11;i++){const x=483+(i*67)%127,y=384+i*13;const a=motion?sin(t,i*.05+.6)*8:0;line(c,x+a,y,[x+a+11,y-3,x+a+18,y+3,x+a+29,y-1],'#d8e6d3ad',2);}
        c.fillStyle='#dcc5a1';c.beginPath();c.moveTo(0,455);c.bezierCurveTo(168,424,261,405,451,419);c.lineTo(456,456);c.bezierCurveTo(303,463,175,472,0,503);c.closePath();c.fill();
        c.fillStyle='#dcc5a1';c.beginPath();c.moveTo(596,428);c.bezierCurveTo(693,400,737,358,770,306);c.lineTo(792,313);c.bezierCurveTo(780,371,732,425,612,461);c.closePath();c.fill();
        for(const [x,y,s] of [[71,432,.81],[122,437,.61],[859,424,.76],[917,446,1]])pine(c,x,y,s,'#6a957d');
        for(let i=0;i<14;i++){const x=20+(i*113)%900,y=497+(i*19)%35;if(x>435&&x<695)continue;grass(c,x,y,.65,'#789875');if(i%4===0)flower(c,x+12,y,.7);}
    }
    function bridge(c,amount,t){
        // Stepping boards placed from left to right with a woven railing.
        const n=9, baseX=419, y=429;
        for(let i=0;i<2;i++){
            const x=baseX+i*31;
            poly(c,[[x-7,y+24],[x+5,y+24],[x+14,y+3],[x+2,y+2]],'#806a5f');
            box(c,x-3,y-3,32,15,4,'#bd946a','#94785f');
        }
        for(let i=0;i<n;i++){
            const phase=clamp(amount*n-i);if(phase<=0)continue;
            const x=baseX+32+i*21,drop=(1-smooth(phase))*35;
            c.save();c.globalAlpha=phase;box(c,x,y-drop,24,16,3,'#d7ad81','#9e8167');line(c,x+2,y+8-drop,[x+6,y+5-drop,x+14,y+7-drop,x+20,y+6-drop],'#f0cda0',1.4);c.restore();
        }
        if(amount>.88){
            const alpha=p(amount,.88,1);c.save();c.globalAlpha=alpha;
            for(const x of [baseX+5,baseX+79,baseX+151,baseX+217]){box(c,x,y-28,6,40,2,'#97785f');}
            line(c,baseX+5,y-23,[baseX+80,y-4,baseX+150,y-4,baseX+221,y-23],'#b99c76',4);
            c.restore();
        }
    }
    function fish(c,x,y,t,motion){
        const m=motion?sin(t,1.8)*8:0;
        c.save();c.translate(x+m,y);
        oval(c,0,0,14,7,'#edc290');poly(c,[[-10,-1],[-22,-8],[-22,8]],'#d59b72');dot(c,8,-2,1.5,'#5b746b');c.restore();
    }
    function episodeBridge(c,t,motion){
        streamValley(c,t,motion);
        const arrive=p(t,0,13), search=p(t,18,25), returnHome=p(t,25,31), build=p(t,29,41), cross=p(t,42,51), finish=p(t,51,57);
        bridge(c,build,t);
        let mx=mix(142,400,arrive);mx=mix(mx,274,search*(1-returnHome));mx=mix(mx,405,returnHome);
        mx=mix(mx,657,cross);mx=mix(mx,760,finish);
        let my=mix(462,448,arrive);my=mix(my,461,search*(1-returnHome));my=mix(my,445,returnHome);my=mix(my,433,cross);my=mix(my,371,finish);
        if(t>=20&&t<30){
            for(let i=0;i<4;i++){box(c,245+i*9,470-i*5,63,12,3,'#c69c73','#9f8166');}
        }
        moh(c,mx,my,1.1,t,{walk:(t<14||t>42||t>20&&t<31)?1:0,kind:t>=10&&t<20?'sad':'happy',reach:t>29&&t<41?.75:0,motion});
        if(t>=24&&t<31)box(c,mx+20,my-33,61,13,4,'#d6ab80','#a28366');
        if(t>=30&&t<41){
            c.save();c.globalAlpha=.9;leafy(c,mx+45,my-38,10,18,.3,'#8eaa76');c.restore();
        }
        let bx=mix(mx+68,695,p(t,18,22)*(1-p(t,25,30))),by=mix(my-109,349,p(t,18,22)*(1-p(t,25,30)));
        if(t>=30&&t<41){bx=mix(610,490,p(t,30,40));by=mix(361,378,p(t,30,40));}
        bird(c,bx,by+(motion?sin(t,1.9)*5:0),.92,t,motion,true);
        if(t>=22&&t<31)leafy(c,bx+19,by-10,8,19,.7,'#a5bf82');
        if(t>=41)for(let i=0;i<3;i++)fish(c,531+i*30+(motion?sin(t,.2)*7:0),484+i*13,t+i,motion);
        if(t>51){
            c.save();c.globalAlpha=p(t,51,55);halo(c,773,216,62,'#fff0b875','#fff0b800');c.restore();
        }
    }
    function nightIsland(c,t,motion){
        c.fillStyle=grad(c,0,0,0,H,'#34445f','#af9f9e');c.fillRect(0,0,W,H);
        dot(c,159,94,34,'#f8e7c6');dot(c,178,84,29,'#3c4d69');
        for(let i=0;i<27;i++){
            const x=12+(i*131)%937,y=20+(i*47)%180;
            c.save();c.globalAlpha=.7+(motion?sin(t*.95+i)*.15:0);dot(c,x,y,1.3+i%3*.55,'#f0e2c6');c.restore();
        }
        hill(c,332,'#68848e',[[122,262,205,256,336,313],[519,360,647,201,780,253],[888,295,916,280,W,281]]);
        c.fillStyle=grad(c,0,307,0,H,'#728f98','#4d7685');c.fillRect(0,310,W,H-310);
        for(let i=0;i<13;i++){
            const x=18+(i*159)%915,y=339+(i*31)%176;
            line(c,x,y,[x+15,y-4,x+34,y+2,x+48,y], '#d9cba173',2);
        }
        c.beginPath();c.moveTo(0,477);c.bezierCurveTo(189,407,278,434,414,395);c.bezierCurveTo(574,347,665,320,755,372);c.bezierCurveTo(820,411,897,442,960,441);c.lineTo(W,H);c.lineTo(0,H);c.closePath();c.fillStyle='#77918b';c.fill();
        c.beginPath();c.moveTo(0,529);c.bezierCurveTo(232,491,323,454,434,442);c.bezierCurveTo(565,419,620,376,646,358);c.lineTo(678,363);c.bezierCurveTo(650,402,569,456,443,470);c.bezierCurveTo(350,493,206,520,170,H);c.closePath();c.fillStyle='#ccb697';c.fill();
        for(const [x,y,s] of [[83,463,.76],[143,461,.66],[879,424,.83],[934,445,1]])pine(c,x,y,s,'#4d7476');
        for(let i=0;i<10;i++){const x=22+(i*101)%931,y=509+(i*17)%28;if(x>260&&x<690)continue;grass(c,x,y,.6,'#5a7c77');}
        for(const [x,y,s] of [[328,454,1],[421,437,1.2],[459,447,.65],[752,427,.9]])stone(c,x,y,s,'#a7a4a0');
    }
    function episodeLight(c,t,motion){
        nightIsland(c,t,motion);
        const arrive=p(t,0,10), map=p(t,10,14)*(1-p(t,19,21)), found=p(t,21,30), carry=p(t,29,38), light=p(t,39,45), wave=p(t,54,61);
        tower(c,689,359,1.4,light,t,motion);
        const mx=mix(mix(mix(188,592,arrive),414,found),629,carry)-wave*24;
        const my=mix(mix(mix(463,411,arrive),453,found),391,carry);
        moh(c,mx,my,1.1,t,{walk:t<10||t>21&&t<37?1:0,kind:t>9&&t<27?'sad':'happy',reach:t>28&&t<39?.5:0,motion});
        bird(c,mx+77,my-103+(motion?sin(t,2)*4:0),.94,t,motion,true);
        if(map>0){c.save();c.globalAlpha=map;paperMap(c,mx-89,my-104,1.2);c.restore();}
        let px=414,py=438;
        if(t>=25){px=mix(px,mx+45,p(t,25,30));py=mix(py,my-48,p(t,25,30));}
        if(t>=35){px=mix(px,689,p(t,35,43));py=mix(py,188,p(t,35,43));}
        if(t>=19.8&&t<44){
            c.save();c.globalAlpha=p(t,19.8,22)*(1-p(t,42,44));pebbly(c,px,py,mix(.6,.9,p(t,26,30)),t);c.restore();
        }
        if(t>=45){
            const journey=p(t,45,56);boat(c,mix(900,804,journey),mix(354,326,journey),.63,t,motion);
            c.save();c.globalAlpha=light*.65;
            for(let i=0;i<11;i++){const x=805+(i*31)%146,y=321+i*4;line(c,x,y,[x+7,y-1,x+13,y+1,x+20,y],'#f4dda9',2);}
            c.restore();
        }
        if(t>=55){
            const end=p(t,55,59);c.save();c.globalAlpha=end;
            for(let i=0;i<8;i++){const x=529+(i*53)%213,y=287+(i*29)%65;dot(c,x,y,2+i%2,'#f8da9c');}
            c.restore();
        }
    }
    function draw(c,index,t,motion){
        if(index===0)episodeLetter(c,t,motion);
        else if(index===1)episodeBridge(c,t,motion);
        else episodeLight(c,t,motion);
    }
    window.RestoIsland=Object.freeze({stories:Object.freeze(stories),draw});
})();
