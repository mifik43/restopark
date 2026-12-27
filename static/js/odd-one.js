(() => {
    'use strict';
    const levels = {easy: 4, normal: 6, hard: 9};
    const shapes = ['circle', 'square', 'triangle', 'diamond', 'heart'];
    const patterns = ['solid', 'dots', 'stripes'];
    const colors = ['mint', 'sun', 'coral', 'lilac', 'blue'];
    const totalRounds = 10;

    function select(items, rng, except) {
        const choices = items.filter(item => item !== except);
        return choices[Math.floor(rng() * choices.length)];
    }

    function shuffled(items, rng) {
        const copy = items.slice();
        for (let i = copy.length - 1; i > 0; i--) {
            const j = Math.floor(rng() * (i + 1));
            [copy[i], copy[j]] = [copy[j], copy[i]];
        }
        return copy;
    }

    function balanced(count, base, alternate, rng) {
        // Both nuisance attributes occur several times. No single card will be
        // identified by an unrelated colour or pattern instead of the task rule.
        const items = Array.from({length: count}, (_, i) => i < Math.floor(count / 2) ? base : alternate);
        return shuffled(items, rng);
    }

    function makeRound(difficulty, rng = Math.random, previousIndex = -1) {
        if (!Object.hasOwn(levels, difficulty)) throw new RangeError('Unknown difficulty');
        const count = levels[difficulty];
        const rule = difficulty === 'easy' ? 'shape' : select(['shape', 'pattern'], rng);
        const baseShape = select(shapes, rng);
        const basePattern = select(patterns, rng);
        const baseColor = select(colors, rng);
        const fill = value => Array(count).fill(value);
        let cardShapes = fill(baseShape);
        let cardPatterns = fill(basePattern);
        let cardColors = fill(baseColor);

        if (difficulty === 'hard') {
            if (rule === 'shape') {
                cardPatterns = balanced(count, basePattern, select(patterns, rng, basePattern), rng);
            } else {
                cardShapes = balanced(count, baseShape, select(shapes, rng, baseShape), rng);
            }
            cardColors = balanced(count, baseColor, select(colors, rng, baseColor), rng);
        }

        // Every possible location can be the odd card, but it doesn't occupy
        // the same location twice in succession in the same game.
        const oddIndex = select(Array.from({length: count}, (_, i) => i), rng, previousIndex);
        if (rule === 'shape') cardShapes[oddIndex] = select(shapes, rng, baseShape);
        else cardPatterns[oddIndex] = select(patterns, rng, basePattern);

        return {
            rule, oddIndex,
            cards: cardShapes.map((shape, i) => ({shape, pattern: cardPatterns[i], color: cardColors[i]})),
        };
    }

    // Shared pure generator, used by the browser and deterministic logic tests.
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = {makeRound, levels, totalRounds};
        return;
    }

    const stats = window.RestoGameStats?.create('odd_one');
    const difficultyEl = document.getElementById('oddDifficulty');
    const startEl = document.getElementById('oddStart');
    const hintEl = document.getElementById('oddHint');
    const nextEl = document.getElementById('oddNext');
    const ruleEl = document.getElementById('oddRule');
    const statusEl = document.getElementById('oddStatus');
    const boardEl = document.getElementById('oddBoard');
    const roundEl = document.getElementById('oddRound');
    const solvedEl = document.getElementById('oddSolved');
    const unaidedEl = document.getElementById('oddUnaided');
    const progressEl = document.getElementById('oddProgress');

    // Original, simple vector symbols. Patterns remain distinguishable in
    // monochrome and are also named in each accessible button label.
    const colorInfo = {
        mint: ['#87e2cc', 'мятный'], sun: ['#ffd675', 'жёлтый'],
        coral: ['#ff9b94', 'коралловый'], lilac: ['#cbacf9', 'сиреневый'],
        blue: ['#8dc6f6', 'голубой'],
    };
    const shapeInfo = {
        circle: ['M32 6a26 26 0 1 0 0 52 26 26 0 1 0 0-52Z', 'круг'],
        square: ['M12 9h40a3 3 0 0 1 3 3v40a3 3 0 0 1-3 3H12a3 3 0 0 1-3-3V12a3 3 0 0 1 3-3Z', 'квадрат'],
        triangle: ['M32 6 59 55H5Z', 'треугольник'],
        diamond: ['M32 3 59 32 32 61 5 32Z', 'ромб'],
        heart: ['M32 57C25 51 6 39 5 24 3 8 21 3 32 17 43 3 61 8 59 24 58 39 39 51 32 57Z', 'сердце'],
    };
    const patternInfo = {solid: 'без узора', dots: 'с точками', stripes: 'с полосками'};

    let state = 'ready';
    let round = null;
    let roundNo = 0;
    let solved = 0;
    let unaided = 0;
    let usedHint = false;
    let misses = new Set();

    function describe(card) {
        // Keep grammar neutral while announcing exactly the same features seen
        // on the card, without giving any hidden hint.
        return `цвет: ${colorInfo[card.color][1]}, ${shapeInfo[card.shape][1]}, ${patternInfo[card.pattern]}`;
    }

    function icon(card, index) {
        const [color] = colorInfo[card.color];
        const [path] = shapeInfo[card.shape];
        let pattern = '';
        if (card.pattern === 'dots') {
            pattern = Array.from({length: 16}, (_, i) =>
                `<circle cx="${8 + (i % 4) * 16}" cy="${8 + Math.floor(i / 4) * 16}" r="3.5"/>`).join('');
        } else if (card.pattern === 'stripes') {
            pattern = Array.from({length: 9}, (_, i) =>
                `<path d="M${-62 + i * 18} 0l64 64"/>`).join('');
        }
        // All markup derives only from fixed enums and bounded tile index.
        const clip = `odd-shape-clip-${index}`;
        return `<svg class="tile-art" viewBox="0 0 64 64" aria-hidden="true" focusable="false">
          <defs><clipPath id="${clip}"><path d="${path}"/></clipPath></defs>
          <path d="${path}" fill="${color}" stroke="#f8fafc" stroke-opacity=".7" stroke-width="1.5" stroke-linejoin="round"/>
          <g clip-path="url(#${clip})" fill="#26354a" stroke="#26354a" stroke-width="3.6">${pattern}</g>
        </svg>`;
    }

    function updateSummary() {
        roundEl.textContent = roundNo ? `${roundNo}/${totalRounds}` : '—';
        solvedEl.textContent = String(solved);
        unaidedEl.textContent = String(unaided);
        progressEl.setAttribute('aria-valuenow', String(solved));
        progressEl.firstElementChild.style.width = `${solved / totalRounds * 100}%`;
        hintEl.disabled = state !== 'playing' || usedHint;
        nextEl.disabled = state !== 'solved';
        startEl.textContent = state === 'ready' || state === 'finished' ? 'Начать игру' : 'Начать заново';
    }

    function showReady() {
        const count = levels[difficultyEl.value];
        boardEl.dataset.count = String(count);
        boardEl.replaceChildren();
        for (let index = 0; index < count; index++) {
            const tile = document.createElement('div');
            tile.className = 'odd-tile placeholder';
            tile.setAttribute('aria-hidden', 'true');
            tile.textContent = '?';
            boardEl.append(tile);
        }
        ruleEl.textContent = 'Готов играть?';
        delete ruleEl.dataset.rule;
        statusEl.textContent = 'Выбери сложность и нажми «Начать игру».';
        updateSummary();
    }

    function tiles() {
        return Array.from(boardEl.querySelectorAll('button[data-odd-index]'));
    }

    function decorateTiles() {
        tiles().forEach((tile, index) => {
            const correct = (state === 'solved' || state === 'finished') && index === round.oddIndex;
            const hint = usedHint && state === 'playing' && index === round.oddIndex;
            tile.disabled = state !== 'playing';
            tile.dataset.correct = String(correct);
            tile.dataset.hint = String(hint);
            tile.dataset.miss = String(misses.has(index));
            const card = round.cards[index];
            tile.setAttribute('aria-label', `Карточка ${index + 1}: ${describe(card)}${hint ? ', подсказка' : correct ? ', правильно' : ''}`);
            tile.querySelector('.tile-result').textContent = correct ? '✓' : hint ? '!' : '';
        });
    }

    function renderRound(previousIndex) {
        round = makeRound(difficultyEl.value, Math.random, previousIndex);
        state = 'playing';
        misses = new Set();
        usedHint = false;
        ruleEl.dataset.rule = round.rule;
        ruleEl.textContent = round.rule === 'shape' ? 'У какой фигуры другая форма?' : 'У какой фигуры другой узор?';
        statusEl.textContent = difficultyEl.value === 'hard'
            ? 'Смотри только на признак из задания: цвета и другие детали могут отличаться.'
            : 'Нажми на одну карточку, которая отличается.';
        boardEl.dataset.count = String(round.cards.length);
        boardEl.replaceChildren();
        round.cards.forEach((card, index) => {
            const tile = document.createElement('button');
            tile.type = 'button';
            tile.className = 'odd-tile';
            tile.dataset.oddIndex = String(index);
            tile.dataset.shape = card.shape;
            tile.dataset.pattern = card.pattern;
            tile.dataset.color = card.color;
            tile.innerHTML = `<span class="tile-number" aria-hidden="true">${index + 1}</span>${icon(card, index)}<span class="tile-result" aria-hidden="true"></span>`;
            tile.addEventListener('click', () => choose(index));
            tile.addEventListener('keydown', event => {
                if (state !== 'playing') return;
                const count = round.cards.length;
                const columns = count === 4 ? 2 : 3;
                let next;
                switch (event.key) {
                    case 'ArrowLeft': next = index - 1; break;
                    case 'ArrowRight': next = index + 1; break;
                    case 'ArrowUp': next = index - columns; break;
                    case 'ArrowDown': next = index + columns; break;
                    default: return;
                }
                event.preventDefault();
                tiles()[(next + count) % count].focus({preventScroll: true});
            });
            boardEl.append(tile);
        });
        decorateTiles();
        updateSummary();
        tiles()[0].focus({preventScroll: true});
    }

    function start() {
        roundNo = 1;
        solved = 0;
        unaided = 0;
        stats?.start();
        renderRound(-1);
    }

    function choose(index) {
        if (state !== 'playing') return;
        if (index !== round.oddIndex) {
            misses.add(index);
            statusEl.textContent = 'Эта карточка подходит к остальным. Попробуй другую!';
            decorateTiles();
            return;
        }

        solved += 1;
        if (!usedHint) unaided += 1;
        if (solved === totalRounds) {
            state = 'finished';
            ruleEl.textContent = 'Все задания выполнены!';
            statusEl.textContent = `Отличная работа! Найдено: ${solved} из ${totalRounds}. Без подсказок: ${unaided}.`;
            stats?.end();
            startEl.focus({preventScroll: true});
        } else {
            state = 'solved';
            statusEl.textContent = 'Верно! Нажми «Следующее задание», когда будешь готов.';
            nextEl.disabled = false;
            nextEl.focus({preventScroll: true});
        }
        decorateTiles();
        updateSummary();
    }

    function hint() {
        if (state !== 'playing' || usedHint) return;
        usedHint = true;
        statusEl.textContent = `Подсказка: посмотри на карточку ${round.oddIndex + 1}. Нажми на неё, если заметил отличие.`;
        decorateTiles();
        updateSummary();
        tiles()[round.oddIndex].focus({preventScroll: true});
    }

    startEl.addEventListener('click', start);
    hintEl.addEventListener('click', hint);
    nextEl.addEventListener('click', () => {
        if (state !== 'solved') return;
        roundNo += 1;
        renderRound(round.oddIndex);
    });
    difficultyEl.addEventListener('change', () => {
        if (state === 'playing' || state === 'solved') stats?.end();
        state = 'ready';
        round = null;
        roundNo = 0;
        solved = 0;
        unaided = 0;
        usedHint = false;
        misses = new Set();
        showReady();
    });
    window.addEventListener('keydown', event => {
        if (state !== 'playing' || event.repeat || event.ctrlKey || event.altKey || event.metaKey ||
            event.target instanceof HTMLSelectElement || !/^[1-9]$/.test(event.key)) return;
        const index = Number(event.key) - 1;
        if (index >= round.cards.length) return;
        event.preventDefault();
        tiles()[index].focus({preventScroll: true});
        choose(index);
    });

    showReady();
})();
