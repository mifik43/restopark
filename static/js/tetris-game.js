'use strict';

const TETRIS_COLS = 10, TETRIS_ROWS = 20;
const TETRIS_PIECES = [
    { type:'I',shape:[[1,1,1,1]],color:'#47c9ec' },
    { type:'O',shape:[[1,1],[1,1]],color:'#fbd562' },
    { type:'T',shape:[[0,1,0],[1,1,1]],color:'#c7a2fa' },
    { type:'L',shape:[[1,0,0],[1,1,1]],color:'#ffad64' },
    { type:'J',shape:[[0,0,1],[1,1,1]],color:'#729cf7' },
    { type:'S',shape:[[0,1,1],[1,1,0]],color:'#76dc97' },
    { type:'Z',shape:[[1,1,0],[0,1,1]],color:'#f77e8a' }
];
function copyPiece(piece) {
    return {...piece,shape:piece.shape.map(row => row.slice())};
}

class TetrisEngine {
    constructor(random = Math.random) {
        this.random = random;
        this.reset();
    }
    reset() {
        this.board = Array.from({length:TETRIS_ROWS}, () => Array(TETRIS_COLS).fill(null));
        this.score = 0;
        this.lines = 0;
        this.bag = [];
        this.finished = false;
        this.nextPiece = this.takePiece();
        this.spawn();
    }
    get level() { return 1 + Math.floor(this.lines / 10); }
    get tickMs() { return Math.max(100, 650 - (this.level - 1) * 55); }
    takePiece() {
        if (!this.bag.length) {
            this.bag = TETRIS_PIECES.map(copyPiece);
            for (let i=this.bag.length-1;i>0;i--) {
                const j = Math.floor(this.random()*(i+1));
                [this.bag[i],this.bag[j]] = [this.bag[j],this.bag[i]];
            }
        }
        return this.bag.pop();
    }
    spawn() {
        this.piece = this.nextPiece;
        this.nextPiece = this.takePiece();
        this.x = Math.floor((TETRIS_COLS - this.piece.shape[0].length)/2);
        this.y = 0;
        if (!this.fits(this.piece.shape,this.x,this.y)) {
            this.finished = true;
            this.piece = null;
        }
    }
    fits(shape,x,y) {
        for (let r=0;r<shape.length;r++) {
            for (let c=0;c<shape[r].length;c++) {
                if (!shape[r][c]) continue;
                const bx=x+c,by=y+r;
                if (bx<0 || bx>=TETRIS_COLS || by<0 || by>=TETRIS_ROWS || this.board[by][bx]) return false;
            }
        }
        return true;
    }
    move(dx) {
        if (this.finished || !this.piece || !this.fits(this.piece.shape,this.x+dx,this.y)) return false;
        this.x+=dx;
        return true;
    }
    rotate() {
        if (this.finished || !this.piece) return false;
        if (this.piece.type === 'O') return true;
        const old = this.piece.shape;
        const shape = old[0].map((_,col) => old.map(row => row[col]).reverse());
        // Small horizontal and upward kicks near edges/floor; never overlap settled blocks.
        const kicks = [[0,0],[-1,0],[1,0],[-2,0],[2,0],[0,-1],[-1,-1],[1,-1],[0,-2],[-2,-2],[2,-2]];
        if (this.piece.type === 'I') kicks.push([-3,0],[3,0],[0,-3],[-1,-3],[1,-3],[-2,-3],[2,-3]);
        for (const [dx,dy] of kicks) {
            if (this.fits(shape,this.x+dx,this.y+dy)) {
                this.x+=dx;
                this.y+=dy;
                this.piece.shape=shape;
                return true;
            }
        }
        return false;
    }
    landingY() {
        if (this.finished || !this.piece) return this.y;
        let y=this.y;
        while (this.fits(this.piece.shape,this.x,y+1)) y++;
        return y;
    }
    down(manual = false) {
        if (this.finished || !this.piece) return false;
        if (this.fits(this.piece.shape,this.x,this.y+1)) {
            this.y++;
            if (manual) this.score++;
            return false;
        }
        this.lock();
        return true;
    }
    hardDrop() {
        if (this.finished || !this.piece) return false;
        const y=this.landingY();
        this.score += (y-this.y)*2;
        this.y=y;
        this.lock();
        return true;
    }
    lock() {
        if (this.finished || !this.piece || !this.fits(this.piece.shape,this.x,this.y)) return false;
        this.piece.shape.forEach((row,r) => row.forEach((cell,c) => {
            if (cell) this.board[this.y+r][this.x+c]=this.piece.color;
        }));
        const remaining = this.board.filter(row => row.some(cell=>!cell));
        const count = TETRIS_ROWS-remaining.length;
        if (count) {
            this.score += (count <= 4 ? [0,100,300,700,1500][count] : count*400)*this.level;
            this.lines += count;
            this.board = [...Array.from({length:count},()=>Array(TETRIS_COLS).fill(null)),...remaining];
        }
        this.spawn();
        return true;
    }
}

if (typeof module !== 'undefined' && module.exports) module.exports = { TetrisEngine, TETRIS_PIECES, TETRIS_ROWS, TETRIS_COLS };

if (typeof document !== 'undefined') (() => {
    const canvas = document.getElementById('gameCanvas');
    const ctx = canvas.getContext('2d');
    const preview = document.getElementById('nextCanvas');
    const nextCtx=preview.getContext('2d');
    const game = new TetrisEngine();
    const stats = window.RestoGameStats?.create('tetris');
    const startBtn = document.getElementById('restartBtn');
    const pauseBtn = document.getElementById('pauseBtn');
    const status = document.getElementById('gameStatus');
    const scoreEl = document.getElementById('scoreDisplay');
    const linesEl = document.getElementById('linesDisplay');
    const levelEl = document.getElementById('levelDisplay');
    const bestEl = document.getElementById('bestDisplay');
    const controls = Array.from(document.querySelectorAll('[data-action]'));
    let state='ready',timer=null,best=0;
    try {
        best = Math.max(0,Math.min(Number.MAX_SAFE_INTEGER,parseInt(localStorage.getItem('restopark.tetris.best')||'0',10)||0));
    } catch (_) {}
    const size = canvas.width/TETRIS_COLS;
    function ui() {
        scoreEl.textContent=game.score;
        linesEl.textContent=game.lines;
        levelEl.textContent=game.level;
        if (game.score>best) {
            best=game.score;
            try {localStorage.setItem('restopark.tetris.best',String(best));} catch (_) {}
        }
        bestEl.textContent=best;
        startBtn.textContent=state==='ready'||state==='finished'?'Начать игру':'Заново';
        pauseBtn.textContent=state==='paused'?'Продолжить':'Пауза';
        pauseBtn.disabled=state!=='running'&&state!=='paused';
        controls.forEach(button=>{button.disabled=state!=='running';});
    }
    function block(context,x,y,unit,color,ghost=false) {
        if (ghost) {
            context.strokeStyle=color;
            context.lineWidth=2;
            context.strokeRect(x*unit+3,y*unit+3,unit-6,unit-6);
            return;
        }
        context.fillStyle=color;
        context.fillRect(x*unit+1,y*unit+1,unit-2,unit-2);
        context.fillStyle='#ffffff38';
        context.fillRect(x*unit+3,y*unit+3,unit-6,Math.max(1,unit*.1));
    }
    function drawPiece(context,piece,x,y,unit,ghost=false) {
        piece.shape.forEach((row,r)=>row.forEach((cell,c)=>{
            if (cell) block(context,x+c,y+r,unit,piece.color,ghost);
        }));
    }
    function draw() {
        ctx.fillStyle='#08131c';
        ctx.fillRect(0,0,canvas.width,canvas.height);
        ctx.strokeStyle='#142833';
        ctx.lineWidth=1;
        ctx.beginPath();
        for (let x=1;x<TETRIS_COLS;x++){ctx.moveTo(x*size,0);ctx.lineTo(x*size,canvas.height);}
        for (let y=1;y<TETRIS_ROWS;y++){ctx.moveTo(0,y*size);ctx.lineTo(canvas.width,y*size);}
        ctx.stroke();
        game.board.forEach((row,r)=>row.forEach((color,c)=>{
            if(color)block(ctx,c,r,size,color);
        }));
        if (game.piece) {
            const landing=game.landingY();
            if(landing!==game.y) drawPiece(ctx,game.piece,game.x,landing,size,true);
            drawPiece(ctx,game.piece,game.x,game.y,size);
        }
        if(state!=='running'){
            ctx.fillStyle='#031017cc';
            ctx.fillRect(0,0,canvas.width,canvas.height);
            ctx.fillStyle='#f2fff9';
            ctx.textAlign='center';
            ctx.font='bold 24px system-ui, sans-serif';
            ctx.fillText(state==='ready'?'Начнём?':state==='paused'?'Пауза':'Игра окончена',canvas.width/2,canvas.height/2);
            ctx.font='16px system-ui, sans-serif';
            ctx.fillText(state==='finished'?'Счёт: '+game.score:state==='paused'?'Нажмите «Продолжить»':'Собирайте линии',canvas.width/2,canvas.height/2+32);
        }
        nextCtx.clearRect(0,0,preview.width,preview.height);
        if(game.nextPiece) {
            const unit=20,cols=preview.width/unit,rows=preview.height/unit;
            drawPiece(nextCtx,game.nextPiece,(cols-game.nextPiece.shape[0].length)/2,(rows-game.nextPiece.shape.length)/2,unit);
            preview.setAttribute('aria-label','Следующая фигура: '+game.nextPiece.type);
        }
    }
    function render(){ui();draw();}
    function stopTimer(){if(timer!==null)clearTimeout(timer);timer=null;}
    function schedule(){
        stopTimer();
        if(state!=='running')return;
        timer=setTimeout(()=>{
            timer=null;
            if(state!=='running')return;
            const prev=game.lines;
            game.down();
            afterAction(prev);
            schedule();
        },game.tickMs);
    }
    function afterAction(prevLines){
        if(game.finished){
            state='finished';
            stopTimer();
            stats?.end();
            status.textContent='Игра окончена. Попробуйте ещё раз!';
        }else if(game.lines>prevLines){
            status.textContent='Отлично! Линий за игру: '+game.lines+'.';
        }
        render();
    }
    function start(){
        stopTimer();
        if(state==='running'||state==='paused')stats?.end();
        game.reset();
        state='running';
        status.textContent='Собирайте полные линии!';
        stats?.start();
        render();
        canvas.focus({preventScroll:true});
        schedule();
    }
    function pause(){
        if(state!=='running')return;
        state='paused';
        stopTimer();
        status.textContent='Пауза. Продолжите, когда будете готовы.';
        render();
    }
    function togglePause(){
        if(state==='running')pause();
        else if(state==='paused'){
            state='running';
            status.textContent='Собирайте полные линии!';
            render();
            canvas.focus({preventScroll:true});
            schedule();
        }
    }
    function act(action){
        if(state!=='running'||game.finished)return;
        let locked=false;
        const previousLines=game.lines;
        switch(action){
            case 'left':game.move(-1);break;
            case 'right':game.move(1);break;
            case 'rotate':game.rotate();break;
            case 'down':locked=game.down(true);break;
            case 'drop':locked=game.hardDrop();break;
        }
        afterAction(previousLines);
        if(locked)schedule();
    }
    startBtn.addEventListener('click',start);
    pauseBtn.addEventListener('click',togglePause);
    controls.forEach(button=>button.addEventListener('click',()=>act(button.dataset.action)));
    const keys=new Map([['ArrowLeft','left'],['ArrowRight','right'],['ArrowUp','rotate'],['ArrowDown','down'],['Space','drop'],['KeyA','left'],['KeyD','right'],['KeyW','rotate'],['KeyS','down']]);
    window.addEventListener('keydown',e=>{
        if(e.ctrlKey||e.metaKey||e.altKey||e.target.closest?.('input,textarea,select,[contenteditable="true"]'))return;
        if(e.code==='KeyP'&&(state==='running'||state==='paused')&&!e.repeat){
            e.preventDefault();
            togglePause();
            return;
        }
        if(state!=='running'||!keys.has(e.code))return;
        // Space on a focused button invokes that button natively, not an unintended hard drop.
        if(e.code==='Space'&&e.target.closest?.('button,a'))return;
        e.preventDefault();
        if(e.repeat&&(e.code==='Space'||e.code==='ArrowUp'||e.code==='KeyW'))return;
        act(keys.get(e.code));
    });
    document.addEventListener('visibilitychange',()=>{if(document.hidden)pause();});
    window.addEventListener('pagehide',pause);
    render();
})();
