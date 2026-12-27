/* Local 3×3 game with two-player and computer modes, with no external assets. */
(() => {
    'use strict';
    const WIN_LINES = [[0,1,2],[3,4,5],[6,7,8],[0,3,6],[1,4,7],[2,5,8],[0,4,8],[2,4,6]];
    const other = mark => mark === 'X' ? 'O' : 'X';
    const freeCells = board => board.reduce((indices, value, i) => value === '' ? [...indices,i] : indices, []);
    function outcome(board) {
        const line = WIN_LINES.find(([a,b,c]) => board[a] && board[a] === board[b] && board[b] === board[c]);
        if (line) return { winner: board[line[0]], line };
        if (board.every(Boolean)) return { winner: 'draw', line: [] };
        return null;
    }

    class Game {
        constructor() { this.reset(); }
        reset() {
            this.board = Array(9).fill('');
            this.turn = 'X';
            this.result = null;
        }
        move(index) {
            if (this.result || !Number.isInteger(index) || index < 0 || index >= 9 || this.board[index]) return false;
            this.board[index] = this.turn;
            this.result = outcome(this.board);
            if (!this.result) this.turn = other(this.turn);
            return true;
        }
    }

    function chooseMove(board, mark, level, rng = Math.random) {
        const positions = freeCells(board);
        if (!positions.length || outcome(board)) return -1;
        if (level !== 'hard') return positions[Math.floor(rng() * positions.length)];
        const copy = board.slice();
        // Perfect-play minimax. A faster win or a delayed defeat is preferable.
        function rate(turn, depth) {
            const result = outcome(copy);
            if (result) return result.winner === 'draw' ? 0 :
                result.winner === mark ? 10 - depth : depth - 10;
            const scores = freeCells(copy).map(index => {
                copy[index] = turn;
                const score = rate(other(turn), depth + 1);
                copy[index] = '';
                return score;
            });
            return turn === mark ? Math.max(...scores) : Math.min(...scores);
        }
        // Prefer centre, corners, then sides on equally strong branches.
        const ordered = [4,0,2,6,8,1,3,5,7].filter(i => positions.includes(i));
        let best = -Infinity, choice = ordered[0];
        for (const index of ordered) {
            copy[index] = mark;
            const score = rate(other(mark), 1);
            copy[index] = '';
            if (score > best) { best = score; choice = index; }
        }
        return choice;
    }

    if (typeof module !== 'undefined' && module.exports) module.exports = {Game,chooseMove,outcome};
    if (typeof document === 'undefined') return;

    const get = id => document.getElementById(id);
    const boardEl = get('tttBoard'), mode = get('gameMode'), difficulty = get('difficulty');
    const status = get('gameStatus'), nextBtn = get('newRoundBtn');
    const stats = window.RestoGameStats?.create('tic_tac_toe');
    const game = new Game();
    const counts = { X: 0, O: 0, draw: 0 };
    let started = false, focusIndex = 0, generation = 0, computerTimer = null;
    const vsComputer = () => mode.value === 'computer';
    const computerTurn = () => vsComputer() && game.turn === 'O' && !game.result;
    const markName = mark => mark === 'X' ? 'крестик' : 'нолик';
    const cells = game.board.map((_, index) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'ttt-cell';
        if (index === 0) button.dataset.gameStart = '';
        const symbol = document.createElement('span');
        symbol.setAttribute('aria-hidden', 'true');
        button.append(symbol);
        button.addEventListener('focus', () => {
            focusIndex = index;
            cells.forEach((cell,j) => cell.tabIndex = index === j ? 0 : -1);
        });
        button.addEventListener('click', () => {
            if (computerTurn() || game.result) return;
            play(index);
        });
        button.addEventListener('keydown', event => {
            const col = index % 3, row = Math.floor(index / 3);
            let target = null;
            if (event.key === 'ArrowLeft') target = row*3 + Math.max(0,col-1);
            if (event.key === 'ArrowRight') target = row*3 + Math.min(2,col+1);
            if (event.key === 'ArrowUp') target = Math.max(0,row-1)*3 + col;
            if (event.key === 'ArrowDown') target = Math.min(2,row+1)*3 + col;
            if (event.key === 'Home') target = 0;
            if (event.key === 'End') target = 8;
            if (target !== null) {
                event.preventDefault();
                cells[target].focus();
            }
        });
        boardEl.append(button);
        return button;
    });
    function updateStatus() {
        if (game.result) {
            const winner = game.result.winner;
            status.textContent = winner === 'draw' ? 'Ничья! Начните ещё раунд.' : vsComputer() ?
                winner === 'X' ? 'Победа! Вы собрали три крестика.' : 'Компьютер победил. Попробуйте ещё раз!' :
                winner === 'X' ? 'Крестики победили!' : 'Нолики победили!';
        } else if (computerTurn()) status.textContent = 'Ход компьютера…';
        else if (vsComputer()) status.textContent = 'Ваш ход: поставьте крестик.';
        else status.textContent = game.turn === 'X' ? 'Ход крестиков (X).' : 'Ход ноликов (O).';
    }
    function render() {
        get('scoreX').textContent = counts.X;
        get('scoreO').textContent = counts.O;
        get('scoreDraw').textContent = counts.draw;
        get('scoreXName').textContent = vsComputer() ? 'Вы' : 'Игрок 1';
        get('scoreOName').textContent = vsComputer() ? 'Компьютер' : 'Игрок 2';
        get('difficultyLabel').hidden = !vsComputer();
        nextBtn.textContent = game.result ? 'Новый раунд' : 'Заново';
        cells.forEach((cell,index) => {
            const value = game.board[index], win = game.result?.line.includes(index) || false;
            cell.firstChild.textContent = value === 'X' ? '×' : value === 'O' ? '○' : '';
            cell.classList.toggle('mark-x', value === 'X');
            cell.classList.toggle('mark-o', value === 'O');
            cell.classList.toggle('winning', win);
            cell.setAttribute('aria-label', 'Клетка ' + (index + 1) + ', ' +
                (value ? markName(value) : 'свободна') + (win ? ', победная линия' : ''));
            cell.setAttribute('aria-disabled', String(!!value || !!game.result || computerTurn()));
            cell.tabIndex = focusIndex === index ? 0 : -1;
        });
        updateStatus();
    }
    function stopComputer() {
        clearTimeout(computerTimer);
        computerTimer = null;
    }
    function scheduleComputer() {
        stopComputer();
        if (!computerTurn() || document.hidden) return;
        const expected = generation;
        computerTimer = setTimeout(() => {
            computerTimer = null;
            if (generation !== expected || !computerTurn() || document.hidden) return;
            const move = chooseMove(game.board, game.turn, difficulty.value);
            if (move >= 0) play(move);
        }, 400);
    }
    function play(index) {
        if (!game.move(index)) return;
        if (!started) {
            started = true;
            stats?.start();
        }
        if (game.result) {
            counts[game.result.winner] += 1;
            stats?.end();
            stopComputer();
        } else if (computerTurn()) scheduleComputer();
        render();
        if (game.result && boardEl.contains(document.activeElement)) nextBtn.focus({preventScroll:true});
    }
    function reset(clearScore = false, focus = false) {
        generation += 1;
        stopComputer();
        stats?.end();
        started = false;
        game.reset();
        if (clearScore) Object.keys(counts).forEach(key => counts[key] = 0);
        focusIndex = 0;
        render();
        if (focus) cells[0].focus({preventScroll:true});
    }
    mode.addEventListener('change', () => reset(true));
    difficulty.addEventListener('change', () => reset(true));
    nextBtn.addEventListener('click', () => reset(false,true));
    get('resetScoreBtn').addEventListener('click', () => reset(true,true));
    document.addEventListener('visibilitychange', () => {
        if (document.hidden) stopComputer(); else scheduleComputer();
    });
    window.addEventListener('pagehide', stopComputer);
    window.addEventListener('pageshow', event => { if (event.persisted) scheduleComputer(); });
    render();
})();
