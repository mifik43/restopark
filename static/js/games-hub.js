'use strict';
const filterGroup = document.querySelector('.filters');
const filters = [...filterGroup.querySelectorAll('button[data-filter]')];
const games = [...document.querySelectorAll('.game-card')];
const counter = document.getElementById('catalog-count');
for (const button of filters) button.addEventListener('click', () => {
    let count = 0;
    for (const game of games) {
        const shown = button.dataset.filter === 'all' || game.dataset.category === button.dataset.filter;
        game.hidden = !shown;
        if (shown) count++;
    }
    for (const other of filters) other.setAttribute('aria-pressed', String(other === button));
    counter.textContent = 'Показано: ' + count + ' из ' + games.length;
});
filterGroup.hidden = false;
