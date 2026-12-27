/* Original local memory game. No network except the shared anonymous game session. */
(() => {
    'use strict';
    const ICONS = Object.freeze([
        { icon: '🍎', name: 'яблоко' }, { icon: '🍐', name: 'груша' },
        { icon: '🍓', name: 'клубника' }, { icon: '🍉', name: 'арбуз' },
        { icon: '🍋', name: 'лимон' }, { icon: '🍒', name: 'вишня' },
        { icon: '🍇', name: 'виноград' }, { icon: '🍊', name: 'апельсин' }
    ]);
    const validPairs = count => count === 8 ? 8 : 6;

    class MemoryGame {
        constructor(count = 6, random = Math.random) {
            this.random = random;
            this.reset(count);
        }
        reset(count = this.count) {
            this.count = validPairs(count);
            const ids = Array.from({length: this.count}, (_, i) => i);
            this.deck = ids.concat(ids);
            for (let i = this.deck.length - 1; i > 0; --i) {
                const j = Math.floor(this.random() * (i + 1));
                [this.deck[i], this.deck[j]] = [this.deck[j], this.deck[i]];
            }
            this.opened = [];
            this.found = new Set();
            this.moves = 0;
            this.finished = false;
        }
        reveal(index) {
            if (this.finished || !Number.isInteger(index) || index < 0 ||
                index >= this.deck.length || this.found.has(index) ||
                this.opened.includes(index) || this.opened.length === 2) return 'ignored';
            this.opened.push(index);
            if (this.opened.length === 1) return 'first';
            this.moves += 1;
            const [a, b] = this.opened;
            if (this.deck[a] !== this.deck[b]) return 'miss';
            this.found.add(a);
            this.found.add(b);
            this.opened = [];
            if (this.found.size === this.deck.length) {
                this.finished = true;
                return 'win';
            }
            return 'match';
        }
        hideMismatch() {
            if (this.opened.length !== 2) return false;
            this.opened = [];
            return true;
        }
    }

    if (typeof module !== 'undefined' && module.exports) module.exports = {MemoryGame};
    if (typeof document === 'undefined') return;

    const get = id => document.getElementById(id);
    const board = get('memoryBoard'), countInput = get('pairCount'), pauseBtn = get('pauseBtn');
    const status = get('gameStatus'), result = get('resultPanel'), again = get('againBtn');
    const stats = window.RestoGameStats?.create('memory');
    const game = new MemoryGame(Number(countInput.value));
    const missDelay = 650;
    let buttons = [], phase = 'ready', accumulated = 0, startedAt = null;
    let clockTimer = null, missTimer = null, missDue = 0, missRemaining = 0;
    let focusIndex = 0;

    const elapsed = () => accumulated + (startedAt === null ? 0 : performance.now() - startedAt);
    function duration(ms) {
        const sec = Math.max(0, Math.floor(ms / 1000));
        return Math.floor(sec / 60) + ':' + String(sec % 60).padStart(2, '0');
    }
    function refreshClock() { get('timeDisplay').textContent = duration(elapsed()); }
    function startClock() {
        startedAt = performance.now();
        clearInterval(clockTimer);
        clockTimer = setInterval(refreshClock, 200);
        refreshClock();
    }
    function stopClock() {
        if (startedAt !== null) accumulated += performance.now() - startedAt;
        startedAt = null;
        clearInterval(clockTimer);
        clockTimer = null;
        refreshClock();
    }
    const memoryRecords = new Map();
    const recordKey = () => 'restopark.memory.best.' + game.count;
    function readRecord() {
        try {
            const value = JSON.parse(localStorage.getItem(recordKey()) || 'null');
            if (value && Number.isInteger(value.moves) && value.moves >= game.count &&
                Number.isFinite(value.ms) && value.ms >= 0) return value;
        } catch (_) {}
        return memoryRecords.get(recordKey()) || null;
    }
    function displayRecord() {
        const best = readRecord();
        get('bestDisplay').textContent = best ? best.moves + ' ход. · ' + duration(best.ms) : 'ещё нет';
    }
    function saveRecord() {
        const ms = elapsed();
        const previous = readRecord();
        const better = !previous || game.moves < previous.moves ||
            (game.moves === previous.moves && ms < previous.ms);
        if (!better) return false;
        const value = {moves: game.moves, ms};
        memoryRecords.set(recordKey(), value);
        try { localStorage.setItem(recordKey(), JSON.stringify(value)); } catch (_) {}
        displayRecord();
        return true;
    }
    function draw() {
        get('pairsDisplay').textContent = (game.found.size / 2) + '/' + game.count;
        get('movesDisplay').textContent = game.moves;
        pauseBtn.textContent = phase === 'paused' ? 'Продолжить' : 'Пауза';
        pauseBtn.disabled = phase !== 'running' && phase !== 'paused';
        const concealed = phase === 'paused';
        buttons.forEach((button, index) => {
            const found = game.found.has(index);
            const open = !concealed && game.opened.includes(index);
            const picture = ICONS[game.deck[index]];
            button.classList.toggle('is-open', open && !found);
            button.classList.toggle('is-found', found);
            button.querySelector('.tile-icon').textContent = found || open ? picture.icon : '?';
            button.querySelector('.tile-marker').textContent = found ? '✓' : '';
            button.setAttribute('aria-label', 'Карточка ' + (index + 1) + ', ' +
                (found ? picture.name + ', пара найдена' : open ? picture.name : 'закрыта'));
            button.setAttribute('aria-pressed', String(open || found));
            // Preserve focus on the opened tile while blocking repeat reveals in the engine.
            button.disabled = phase === 'finished' || concealed;
            button.setAttribute('aria-disabled', String(button.disabled || found || game.opened.includes(index) ||
                game.opened.length === 2));
            button.tabIndex = index === focusIndex ? 0 : -1;
        });
        refreshClock();
    }

    function concealMismatch() {
        missTimer = null;
        missRemaining = 0;
        if (phase !== 'running') return;
        game.hideMismatch();
        status.textContent = 'Попробуйте другие карточки.';
        draw();
    }
    function scheduleMismatch(delay) {
        missRemaining = delay;
        missDue = performance.now() + delay;
        missTimer = setTimeout(concealMismatch, delay);
    }
    function cancelMismatch() {
        clearTimeout(missTimer);
        missTimer = null;
        missRemaining = 0;
    }
    function choose(index) {
        if (phase !== 'ready' && phase !== 'running') return;
        const outcome = game.reveal(index);
        if (outcome === 'ignored') return;
        focusIndex = index;
        if (phase === 'ready') {
            phase = 'running';
            startClock();
            stats?.start();
        }
        if (outcome === 'first') status.textContent = 'Найдите такую же картинку.';
        if (outcome === 'match') status.textContent = 'Отлично, пара найдена!';
        if (outcome === 'miss') {
            status.textContent = 'Эти картинки разные. Запомните их!';
            scheduleMismatch(missDelay);
        }
        if (outcome === 'win') {
            phase = 'finished';
            stopClock();
            stats?.end();
            const newRecord = saveRecord();
            status.textContent = 'Все пары найдены! Молодец!';
            get('resultMessage').textContent = game.moves + ' ход. · ' + duration(elapsed()) +
                (newRecord ? ' · Новый рекорд!' : '');
            result.hidden = false;
        }
        draw();
        if (outcome === 'win') again.focus({preventScroll: true});
    }
    function reset(focus = false) {
        stats?.end();
        cancelMismatch();
        stopClock();
        accumulated = 0;
        phase = 'ready';
        game.reset(Number(countInput.value));
        focusIndex = 0;
        result.hidden = true;
        status.textContent = 'Откройте любую карточку!';
        board.replaceChildren();
        buttons = game.deck.map((_, index) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'memory-tile';
            if (index === 0) button.dataset.gameStart = '';
            const icon = document.createElement('span');
            icon.className = 'tile-icon';
            icon.setAttribute('aria-hidden', 'true');
            const marker = document.createElement('span');
            marker.className = 'tile-marker';
            marker.setAttribute('aria-hidden', 'true');
            button.append(icon, marker);
            button.addEventListener('focus', () => {
                focusIndex = index;
                buttons.forEach((btn, i) => btn.tabIndex = i === index ? 0 : -1);
            });
            button.addEventListener('click', () => choose(index));
            button.addEventListener('keydown', event => {
                const moves = {ArrowLeft: -1, ArrowRight: 1, ArrowUp: -4, ArrowDown: 4, Home: -index,
                    End: game.deck.length - 1 - index};
                const move = moves[event.key];
                if (move === undefined || phase === 'paused' || phase === 'finished') return;
                event.preventDefault();
                const target = Math.max(0, Math.min(game.deck.length - 1, index + move));
                buttons[target].focus();
            });
            board.append(button);
            return button;
        });
        displayRecord();
        draw();
        if (focus) buttons[0].focus({preventScroll: true});
    }
    function pause() {
        if (phase !== 'running') return;
        const boardFocused = board.contains(document.activeElement);
        phase = 'paused';
        stopClock();
        if (missTimer !== null) {
            missRemaining = Math.max(0, missDue - performance.now());
            clearTimeout(missTimer);
            missTimer = null;
        }
        status.textContent = 'Пауза. Нажмите «Продолжить», когда будете готовы.';
        draw();
        if (boardFocused) pauseBtn.focus({preventScroll: true});
    }
    function resume() {
        if (phase !== 'paused' || document.hidden) return;
        phase = 'running';
        startClock();
        if (game.opened.length === 2) scheduleMismatch(missRemaining);
        status.textContent = 'Продолжим поиск пар!';
        draw();
        buttons[focusIndex].focus({preventScroll: true});
    }
    function togglePause() { if (phase === 'paused') resume(); else pause(); }
    pauseBtn.addEventListener('click', togglePause);
    get('restartBtn').addEventListener('click', () => reset(true));
    again.addEventListener('click', () => reset(true));
    countInput.addEventListener('change', () => reset());
    window.addEventListener('keydown', event => {
        if (event.code === 'KeyP' && !event.repeat && !event.ctrlKey && !event.altKey &&
            !event.metaKey && !event.target.matches?.('input,textarea,select')) {
            if (phase === 'running' || phase === 'paused') {
                event.preventDefault();
                togglePause();
            }
        }
    });
    document.addEventListener('visibilitychange', () => { if (document.hidden) pause(); });
    window.addEventListener('pagehide', pause);
    reset();
})();
