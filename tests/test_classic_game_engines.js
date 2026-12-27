'use strict';
// Deterministic game logic checks; run with node tests/test_classic_game_engines.js.
const assert=require('node:assert/strict');
const {SnakeEngine,SNAKE_DIRS}=require('../static/js/snake-game.js');
const {TetrisEngine,TETRIS_PIECES,TETRIS_ROWS,TETRIS_COLS}=require('../static/js/tetris-game.js');

{
    const g=new SnakeEngine(20,()=>0);
    assert.deepEqual(g.food,[0,0]);
    assert.equal(g.turn('left'),false);
    assert.equal(g.turn('up'),true);
    assert.equal(g.turn('down'),false);
    assert.equal(g.turn('left'),true);
    assert.equal(g.turn('down'),false); // bounded queue
    g.step();
    assert.deepEqual(g.snake[0],[10,9]);
    g.step();
    assert.deepEqual(g.snake[0],[9,9]);
    assert.equal(g.result,'playing');
    g.reset();
    g.food=[11,10];
    g.step();
    assert.equal(g.score,1);
    assert.equal(g.snake.length,4);
    assert.ok(!g.snake.some(cell=>String(cell)===String(g.food)));
    g.score=5;
    assert.equal(g.level,2);
    assert.ok(g.tickMs<180);
}
{
    const g=new SnakeEngine(4,()=>0);
    g.snake=[[1,1],[1,2],[0,2],[0,1]];
    g.direction=SNAKE_DIRS.left;
    g.food=[3,3];
    assert.equal(g.step(),'playing'); // next head moves into vacating tail
    assert.deepEqual(g.snake[0],[0,1]);
    assert.equal(g.step(),'lost'); // wall
    assert.equal(g.step(),'lost'); // terminal state is stable
    g.reset();
    g.snake=[[1,1],[1,2],[0,2],[0,1],[0,0]];
    g.direction=SNAKE_DIRS.left;
    g.food=[3,3];
    assert.equal(g.step(),'lost'); // same target now belongs to the body
}
{
    const g=new SnakeEngine(3,()=>0);
    g.snake=[[1,0],[0,0],[0,1],[1,1],[2,1],[2,2],[1,2],[0,2]];
    g.food=[2,0];
    g.direction=SNAKE_DIRS.right;
    assert.equal(g.step(),'won');
    assert.equal(g.food,null);
    assert.equal(g.snake.length,9); // no infinite food search on a full board
}
{
    const g=new TetrisEngine(()=>0.4);
    const sequence=[g.piece.type,g.nextPiece.type];
    for(let i=0;i<12;i++) sequence.push(g.takePiece().type);
    for(let i=0;i<14;i+=7) assert.equal(new Set(sequence.slice(i,i+7)).size,7);
    g.reset();
    g.piece={type:'I',shape:[[1],[1],[1],[1]],color:'cyan'};
    g.x=9;g.y=0;
    assert.equal(g.move(1),false);
    // Horizontal I needs a 3-cell kick at x=9.
    assert.equal(g.rotate(),true);
    assert.ok(g.fits(g.piece.shape,g.x,g.y));
    g.x=8;g.y=0;g.piece.shape=[[1],[1],[1],[1]];
    assert.equal(g.rotate(),true); // two-cell wall kick fits
    assert.ok(g.fits(g.piece.shape,g.x,g.y));
    g.x=4;g.y=19;g.piece.shape=[[1,1,1,1]];
    assert.equal(g.rotate(),true);
    assert.equal(g.y,16); // upward kick at the floor
    g.reset();
    const distance=g.landingY()-g.y;
    assert.equal(g.hardDrop(),true);
    assert.equal(g.score,2*distance);
    assert.equal(g.board.flat().filter(Boolean).length,4);
}
{
    const g=new TetrisEngine(()=>0.4);
    // A vertical I fills four rows, keeping every resulting row independent.
    for(let r=16;r<20;r++)g.board[r].fill('red',0,9);
    g.piece={type:'I',shape:[[1],[1],[1],[1]],color:'cyan'};
    g.x=9;g.y=16;g.lines=9;
    assert.equal(g.lock(),true);
    assert.equal(g.lines,13);
    assert.equal(g.score,1500);
    assert.equal(g.level,2);
    assert.equal(g.board.flat().filter(Boolean).length,0);
    g.board[0].fill('red');g.spawn();
    assert.equal(g.finished,true);
    assert.equal(g.hardDrop(),false);
    assert.equal(g.rotate(),false);
    assert.equal(g.down(),false);
    g.reset();
    assert.equal(g.finished,false);
    assert.equal(g.score,0);
    assert.equal(g.lines,0);
    assert.equal(g.board.length,TETRIS_ROWS);
    assert.ok(g.board.every(row=>row.length===TETRIS_COLS));
}
console.log('PASS: Snake turn queue, growth/food, tail collision, full-board win; Tetris 7-bag, kicks, drop, four lines, level, top-out, restart.');
