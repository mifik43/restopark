(() => {
    'use strict';
    const stats = window.RestoGameStats?.create('stars');
    const scoreEl = document.getElementById('starScore');
    const progressEl = document.getElementById('starProgress');
    const progressLabel = document.getElementById('starProgressLabel');
    const bestEl = document.getElementById('starBest');
    const modeEl = document.getElementById('starMode');
    const startEl = document.getElementById('starStart');
    const pauseEl = document.getElementById('starPause');
    const statusEl = document.getElementById('starStatus');
    const progressBar = document.getElementById('starBar');
    const tiles = Array.from(document.querySelectorAll('[data-star-index]'));

    const targetGoal = 15;
    const timeLimit = 30000;
    let state = 'ready';
    let score = 0;
    let target = -1;
    let remaining = timeLimit;
    let deadline = 0;
    let timerId = null;
    let record = 0;
    try {
        const saved = Number(localStorage.getItem('restopark.stars.best.v1'));
        record = Number.isSafeInteger(saved) && saved > 0 ? saved : 0;
    } catch (_) {
        // Private browsing or a full storage quota must not block playing.
    }

    function timed() {
        return modeEl.value === 'timed';
    }

    function setProgress(value, max) {
        progressBar.setAttribute('aria-valuenow', String(value));
        progressBar.setAttribute('aria-valuemax', String(max));
        progressBar.firstElementChild.style.width = `${100 * value / max}%`;
    }

    function render() {
        scoreEl.textContent = String(score);
        bestEl.textContent = record > 0 ? String(record) : '—';
        progressLabel.textContent = timed() ? 'Осталось, с' : 'Цель';
        progressEl.textContent = timed() ? String(Math.ceil(remaining / 1000)) : String(targetGoal);
        setProgress(timed() ? Math.ceil(remaining / 1000) : score, timed() ? timeLimit / 1000 : targetGoal);
        startEl.textContent = state === 'ready' || state === 'finished' ? 'Начать игру' : 'Начать заново';
        pauseEl.disabled = state !== 'playing' && state !== 'paused';
        pauseEl.textContent = state === 'paused' ? 'Продолжить' : 'Пауза';

        tiles.forEach((tile, index) => {
            const isTarget = state === 'playing' && index === target;
            tile.disabled = state !== 'playing';
            tile.dataset.target = String(isTarget);
            tile.setAttribute('aria-label', isTarget ? `Клетка ${index + 1}, звёздочка` : `Клетка ${index + 1}, пусто`);
        });
    }

    function chooseTarget() {
        // Choose among the other cells, so a double tap cannot count the same
        // target twice and the next star never occupies the previous cell.
        const choices = tiles.map((_, index) => index).filter(index => index !== target);
        target = choices[Math.floor(Math.random() * choices.length)];
    }

    function stopTimer() {
        if (timerId !== null) clearInterval(timerId);
        timerId = null;
    }

    function updateClock() {
        if (state !== 'playing' || !timed()) return;
        remaining = Math.max(0, deadline - performance.now());
        if (remaining === 0) {
            finish();
            return;
        }
        progressEl.textContent = String(Math.ceil(remaining / 1000));
        setProgress(Math.ceil(remaining / 1000), timeLimit / 1000);
    }

    function finish() {
        if (state !== 'playing') return;
        stopTimer();
        state = 'finished';
        target = -1;
        if (timed()) {
            remaining = 0;
            const improved = score > record;
            if (improved) {
                record = score;
                try { localStorage.setItem('restopark.stars.best.v1', String(record)); } catch (_) {}
            }
            statusEl.textContent = improved ? `Новый рекорд! Поймано звёзд: ${score}.` : `Время вышло! Поймано звёзд: ${score}. Можно сыграть снова.`;
        } else {
            statusEl.textContent = 'Готово! Все 15 звёздочек собраны. Отличная работа!';
        }
        stats?.end();
        render();
        startEl.focus({preventScroll: true});
    }

    function start() {
        stopTimer();
        score = 0;
        remaining = timeLimit;
        target = -1;
        state = 'playing';
        chooseTarget();
        stats?.start();
        if (timed()) {
            deadline = performance.now() + remaining;
            timerId = setInterval(updateClock, 100);
        }
        statusEl.textContent = `Найди жёлтую звезду в клетке ${target + 1}.`;
        render();
        // Keep keyboard focus predictable without jumping directly to the target.
        tiles[0].focus({preventScroll: true});
    }

    function pause() {
        if (state !== 'playing') return;
        if (timed()) {
            updateClock();
            if (state === 'finished') return;
        }
        stopTimer();
        state = 'paused';
        statusEl.textContent = 'Игра на паузе. Нажми «Продолжить», когда будешь готов.';
        render();
        pauseEl.focus({preventScroll: true});
    }

    function resume() {
        if (state !== 'paused') return;
        state = 'playing';
        if (timed()) {
            deadline = performance.now() + remaining;
            timerId = setInterval(updateClock, 100);
        }
        stats?.resume();
        statusEl.textContent = `Продолжаем! Звёздочка в клетке ${target + 1}.`;
        render();
        tiles[0].focus({preventScroll: true});
    }

    function hit(index) {
        if (state !== 'playing') return;
        if (timed()) {
            updateClock();
            if (state !== 'playing') return;
        }
        if (index !== target) {
            statusEl.textContent = `Пока пусто. Звезда в клетке ${target + 1}!`;
            return;
        }
        score += 1;
        if (!timed() && score >= targetGoal) {
            finish();
            return;
        }
        chooseTarget();
        statusEl.textContent = `Поймано: ${score}. Следующая звёздочка в клетке ${target + 1}!`;
        render();
    }

    startEl.addEventListener('click', start);
    pauseEl.addEventListener('click', () => state === 'playing' ? pause() : resume());
    modeEl.addEventListener('change', () => {
        if (state === 'playing' || state === 'paused') stats?.end();
        stopTimer();
        score = 0;
        target = -1;
        remaining = timeLimit;
        state = 'ready';
        statusEl.textContent = 'Нажми «Начать игру».';
        render();
    });

    tiles.forEach((tile, index) => {
        tile.addEventListener('click', () => hit(index));
        tile.addEventListener('keydown', event => {
            if (state !== 'playing') return;
            let next = index;
            if (event.key === 'ArrowLeft') next = (index + 8) % 9;
            else if (event.key === 'ArrowRight') next = (index + 1) % 9;
            else if (event.key === 'ArrowUp') next = (index + 6) % 9;
            else if (event.key === 'ArrowDown') next = (index + 3) % 9;
            else return;
            event.preventDefault();
            tiles[next].focus({preventScroll: true});
        });
    });

    window.addEventListener('keydown', event => {
        if (state !== 'playing' || event.repeat || event.ctrlKey || event.altKey || event.metaKey ||
            event.target instanceof HTMLSelectElement || !/^[1-9]$/.test(event.key)) return;
        event.preventDefault();
        const index = Number(event.key) - 1;
        tiles[index].focus({preventScroll: true});
        hit(index);
    });

    // Never consume a timed round while the browser is in the background.
    document.addEventListener('visibilitychange', () => {
        if (document.hidden && state === 'playing') pause();
    });
    window.addEventListener('pagehide', () => {
        if (state === 'playing') pause();
    });

    render();
})();
