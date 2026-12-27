const assert = require('node:assert/strict');
const { MemoryGame } = require('../static/js/memory-game.js');

for (const count of [6, 8]) {
    const game = new MemoryGame(count);
    assert.equal(game.deck.length, count * 2);
    assert.deepEqual([...new Set(game.deck)].sort((a,b) => a-b), Array.from({length: count}, (_,i) => i));
    for (let i=0; i<count; i++) assert.equal(game.deck.filter(n=>n===i).length,2);
}
const game = new MemoryGame(6,()=>0.99999);
assert.equal(game.reveal(-1),'ignored');
assert.equal(game.reveal(13),'ignored');
assert.equal(game.reveal(0),'first');
assert.equal(game.reveal(0),'ignored');
assert.equal(game.moves,0);
assert.equal(game.reveal(1),'miss');
assert.equal(game.moves,1);
assert.equal(game.reveal(6),'ignored');
assert(game.hideMismatch());
assert.deepEqual(game.opened,[]);
for(let i=0;i<6;i++) {
    assert.equal(game.reveal(i),'first');
    assert.equal(game.reveal(i+6),i===5?'win':'match');
    assert.equal(game.reveal(i),'ignored');
}
assert.equal(game.found.size,12);
assert.equal(game.moves,7);
assert.equal(game.finished,true);
assert.equal(game.reveal(0),'ignored');
game.reset(8);
assert.equal(game.count,8);
assert.equal(game.moves,0);
assert.equal(game.found.size,0);
assert.equal(game.finished,false);
assert.deepEqual(game.opened,[]);
assert.equal(game.hideMismatch(),false);
console.log('PASS: memory deck, exactly two of each face, ignored double/third flips, mismatch, matches, win, reset.');
