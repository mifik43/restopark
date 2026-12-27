const assert = require('node:assert/strict');
const {Game,chooseMove,outcome}=require('../static/js/tic-tac-toe.js');

const game=new Game();
assert.equal(game.move(-1),false);
assert.equal(game.move(9),false);
assert.equal(game.move(0),true);
assert.equal(game.turn,'O');
assert.equal(game.move(0),false);
assert.equal(game.turn,'O');
for(const i of [3,1,4,2]) assert.equal(game.move(i),true);
assert.deepEqual(game.result,{winner:'X',line:[0,1,2]});
assert.equal(game.move(8),false);
game.reset();
for(const i of [0,3,1,4,8,5]) assert.equal(game.move(i),true);
assert.equal(game.result.winner,'O');
game.reset();
for(const i of [0,1,2,4,3,5,7,6,8]) assert.equal(game.move(i),true);
assert.deepEqual(game.result,{winner:'draw',line:[]});
assert.equal(chooseMove(game.board,'O','easy'),-1);
const board=['X','X','','','O','','','',''];
assert.equal(chooseMove(board,'O','hard'),2);
assert.deepEqual(board,['X','X','','','O','','','','']);
assert.equal(chooseMove(['O','O','','X','X','','','',''],'O','hard'),2);
assert.equal(chooseMove(['X','','','','','','','',''],'O','easy',()=>0),1);
assert.equal(chooseMove(['X','','','','','','','',''],'O','easy',()=>0.99999),8);

// Exhaust all possible human strategies against hard O: a perfect opponent never loses.
let endings=0;
function simulate(state,turn) {
    const result=outcome(state);
    if(result) {
        assert.notEqual(result.winner,'X');
        endings++;
        return;
    }
    const choices=turn==='O'?[chooseMove(state,'O','hard')]:state.flatMap((v,i)=>v?[]:[i]);
    for (const i of choices) {
        const copy=state.slice();
        assert.equal(copy[i],'');
        copy[i]=turn;
        simulate(copy,turn==='X'?'O':'X');
    }
}
simulate(Array(9).fill(''),'X');
assert(endings>100);
console.log('PASS: alternating turns, illegal/repeated moves, all outcomes, both AI levels, exhaustive perfect opponent ('+endings+' endings), reset.');
