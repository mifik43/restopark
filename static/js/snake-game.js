'use strict';

const SNAKE_DIRS = Object.freeze({ up: [0,-1], down: [0,1], left: [-1,0], right: [1,0] });

class SnakeEngine {
    constructor(size = 20, random = Math.random) {
        this.size = size;
        this.random = random;
        this.reset();
    }
    reset() {
        const center = Math.floor(this.size / 2);
        this.snake = [[center, center], [center - 1, center], [center - 2, center]];
        this.direction = SNAKE_DIRS.right;
        this.turns = [];
        this.score = 0;
        this.result = 'playing';
        this.food = this.freeCell();
    }
    get level() { return 1 + Math.floor(this.score / 5); }
    get tickMs() { return Math.max(70, 180 - (this.level - 1) * 15); }
    freeCell() {
        const occupied = new Set(this.snake.map(([x,y]) => y * this.size + x));
        const free = [];
        for (let i = 0; i < this.size * this.size; i++) {
            if (!occupied.has(i)) free.push(i);
        }
        if (!free.length) return null;
        const chosen = free[Math.floor(this.random() * free.length)];
        return [chosen % this.size, Math.floor(chosen / this.size)];
    }
    turn(name) {
        if (this.result !== 'playing' || !Object.hasOwn(SNAKE_DIRS, name) || this.turns.length >= 2) return false;
        const next = SNAKE_DIRS[name];
        const last = this.turns.at(-1) || this.direction;
        // One change per game tick; successive input cannot reverse direction in that tick.
        if (last[0] * next[0] + last[1] * next[1] !== 0) return false;
        this.turns.push(next);
        return true;
    }
    step() {
        if (this.result !== 'playing') return this.result;
        if (this.turns.length) this.direction = this.turns.shift();
        const head = [this.snake[0][0] + this.direction[0], this.snake[0][1] + this.direction[1]];
        const outside = head.some(v => v < 0 || v >= this.size);
        const eats = this.food && head[0] === this.food[0] && head[1] === this.food[1];
        // The last tail segment vacates this cell unless the snake grows this tick.
        const body = eats ? this.snake : this.snake.slice(0, -1);
        if (outside || body.some(([x,y]) => x === head[0] && y === head[1])) {
            this.result = 'lost';
            return this.result;
        }
        this.snake.unshift(head);
        if (eats) {
            this.score++;
            this.food = this.freeCell();
            if (!this.food) this.result = 'won';
        } else {
            this.snake.pop();
        }
        return this.result;
    }
}

if (typeof module !== 'undefined' && module.exports) module.exports = { SnakeEngine, SNAKE_DIRS };

if (typeof document !== 'undefined') (() => {
    const canvas = document.getElementById('gameCanvas');
    const ctx = canvas.getContext('2d');
    const game = new SnakeEngine();
    const stats = window.RestoGameStats?.create('snake');
    const startBtn = document.getElementById('restartBtn');
    const pauseBtn = document.getElementById('pauseBtn');
    const status = document.getElementById('gameStatus');
    const scoreEl = document.getElementById('scoreDisplay');
    const levelEl = document.getElementById('levelDisplay');
    const bestEl = document.getElementById('bestDisplay');
    const controls = Array.from(document.querySelectorAll('[data-direction]'));
    let state = 'ready';
    let timer = null;
    let best = 0;
    try {
        best = Math.min(397, Math.max(0, parseInt(localStorage.getItem('restopark.snake.best') || '0', 10) || 0));
    } catch (_) {}
    const cell = canvas.width / game.size;
    function ui() {
        scoreEl.textContent = game.score;
        levelEl.textContent = game.level;
        if (game.score > best) {
            best = game.score;
            try { localStorage.setItem('restopark.snake.best', String(best)); } catch (_) {}
        }
        bestEl.textContent = best;
        startBtn.textContent = state === 'ready' || state === 'finished' ? 'Начать игру' : 'Заново';
        pauseBtn.textContent = state === 'paused' ? 'Продолжить' : 'Пауза';
        pauseBtn.disabled = state !== 'running' && state !== 'paused';
        controls.forEach(button => { button.disabled = state !== 'running'; });
    }
    function draw() {
        ctx.fillStyle = '#09171b';
        ctx.fillRect(0,0,canvas.width,canvas.height);
        for (let y = 0; y < game.size; y++) {
            for (let x = 0; x < game.size; x++) {
                if ((x + y) % 2 === 0) {
                    ctx.fillStyle = '#10242a';
                    ctx.fillRect(x * cell, y * cell, cell, cell);
                }
            }
        }
        if (game.food) {
            const [x,y] = game.food;
            ctx.fillStyle = '#ff665f';
            ctx.beginPath();
            ctx.arc((x + .5) * cell, (y + .52) * cell, cell * .4, 0, Math.PI * 2);
            ctx.fill();
            ctx.fillStyle = '#95df89';
            ctx.fillRect((x+.48)*cell,y*cell,cell*.12,cell*.22);
        }
        game.snake.forEach(([x,y], i) => {
            ctx.fillStyle = i === 0 ? '#a1f8b5' : '#45b982';
            ctx.fillRect(x*cell+1,y*cell+1,cell-2,cell-2);
            if (i === 0) {
                const [dx,dy] = game.direction;
                ctx.fillStyle = '#143a32';
                for (const sign of [-1,1]) {
                    ctx.beginPath();
                    ctx.arc((x+.5+dx*.2+dy*.2*sign)*cell,(y+.5+dy*.2+dx*.2*sign)*cell,cell*.08,0,Math.PI*2);
                    ctx.fill();
                }
            }
        });
        if (state !== 'running') {
            ctx.fillStyle = '#031017cc';
            ctx.fillRect(0,0,canvas.width,canvas.height);
            ctx.fillStyle = '#f2fff9';
            ctx.textAlign = 'center';
            ctx.font = 'bold 25px system-ui, sans-serif';
            const title = state === 'ready' ? 'Начнём?' : state === 'paused' ? 'Пауза' : game.result === 'won' ? 'Победа!' : 'Игра окончена';
            ctx.fillText(title,canvas.width/2,canvas.height/2);
            ctx.font = '16px system-ui, sans-serif';
            ctx.fillText(state === 'paused' ? 'Продолжить можно в любой момент' : state === 'finished' ? 'Счёт: '+game.score : 'Соберите как можно больше яблок',canvas.width/2,canvas.height/2+30);
        }
    }
    function stopTimer() { if (timer !== null) clearTimeout(timer); timer = null; }
    function render() { ui(); draw(); }
    function schedule() {
        stopTimer();
        if (state !== 'running') return;
        timer = setTimeout(() => {
            timer = null;
            if (state !== 'running') return;
            game.step();
            if (game.result !== 'playing') {
                state = 'finished';
                stats?.end();
                status.textContent = game.result === 'won' ? 'Поле заполнено! Вы победили.' : 'Игра окончена. Попробуйте ещё раз!';
            }
            render();
            schedule();
        }, game.tickMs);
    }
    function start() {
        stopTimer();
        if (state === 'running' || state === 'paused') stats?.end();
        game.reset();
        state = 'running';
        status.textContent = 'Собирайте яблоки!';
        stats?.start();
        render();
        canvas.focus({preventScroll: true});
        schedule();
    }
    function pause() {
        if (state !== 'running') return;
        state = 'paused';
        stopTimer();
        game.turns = [];
        status.textContent = 'Пауза. Продолжите, когда будете готовы.';
        render();
    }
    function togglePause() {
        if (state === 'running') pause();
        else if (state === 'paused') {
            state = 'running';
            status.textContent = 'Собирайте яблоки!';
            render();
            canvas.focus({preventScroll: true});
            schedule();
        }
    }
    function turn(name) { if (state === 'running') game.turn(name); }
    startBtn.addEventListener('click', start);
    pauseBtn.addEventListener('click', togglePause);
    controls.forEach(button => button.addEventListener('click', () => turn(button.dataset.direction)));
    const keys = new Map([
        ['ArrowUp','up'],['ArrowDown','down'],['ArrowLeft','left'],['ArrowRight','right'],
        ['KeyW','up'],['KeyS','down'],['KeyA','left'],['KeyD','right']
    ]);
    window.addEventListener('keydown', e => {
        if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest?.('input,textarea,select,[contenteditable="true"]')) return;
        if (e.code === 'KeyP' && !e.repeat && (state === 'running' || state === 'paused')) {
            e.preventDefault();
            togglePause();
        } else if (state === 'running' && keys.has(e.code)) {
            e.preventDefault();
            if (!e.repeat) turn(keys.get(e.code));
        }
    });
    let pointer = null;
    canvas.addEventListener('pointerdown', e => {
        if (!e.isPrimary || (e.pointerType === 'mouse' && e.button !== 0) || state !== 'running') return;
        pointer = {id:e.pointerId,x:e.clientX,y:e.clientY};
        canvas.setPointerCapture(e.pointerId);
    });
    canvas.addEventListener('pointermove', e => {
        if (pointer?.id !== e.pointerId || state !== 'running') return;
        const dx = e.clientX - pointer.x, dy = e.clientY - pointer.y;
        if (Math.max(Math.abs(dx),Math.abs(dy)) < 18) return;
        turn(Math.abs(dx) >= Math.abs(dy) ? (dx > 0 ? 'right' : 'left') : (dy > 0 ? 'down' : 'up'));
        pointer.x = e.clientX;
        pointer.y = e.clientY;
    });
    ['pointerup','pointercancel','lostpointercapture'].forEach(event => canvas.addEventListener(event, e => {
        if (pointer?.id === e.pointerId) pointer = null;
    }));
    document.addEventListener('visibilitychange', () => { if (document.hidden) pause(); });
    window.addEventListener('pagehide', pause);
    render();
})();
