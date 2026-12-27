'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const {makeRound, levels, totalRounds} = require('../static/js/odd-one.js');

function counts(items) {
    const result = new Map();
    for (const item of items) result.set(item, (result.get(item) || 0) + 1);
    return result;
}

function generator(seed) {
    let n = seed >>> 0;
    return () => {
        n = (Math.imul(1664525, n) + 1013904223) >>> 0;
        return n / 4294967296;
    };
}

test('every difficulty has one unambiguous odd card for the requested property', () => {
    assert.equal(totalRounds, 10);
    for (const [level, count] of Object.entries(levels)) {
        const random = generator(48360);
        let previous = -1;
        const seen = new Set();
        for (let i = 0; i < 1000; i++) {
            const round = makeRound(level, random, previous);
            assert.equal(round.cards.length, count);
            assert.notEqual(round.oddIndex, previous);
            assert.ok(round.oddIndex >= 0 && round.oddIndex < count);
            seen.add(round.oddIndex);
            previous = round.oddIndex;
            assert.ok(['shape', 'pattern'].includes(round.rule));
            if (level === 'easy') assert.equal(round.rule, 'shape');

            const relevant = counts(round.cards.map(card => card[round.rule]));
            assert.deepEqual([...relevant.values()].sort((a,b) => a-b), [1,count-1]);
            assert.equal(relevant.get(round.cards[round.oddIndex][round.rule]), 1);

            const other = round.rule === 'shape' ? 'pattern' : 'shape';
            for (const feature of [other, 'color']) {
                const unrelated = counts(round.cards.map(card => card[feature]));
                // Colour is never the odd-card property, and distracting attributes
                // in the hard mode do not create an alternate unique card.
                assert.ok([...unrelated.values()].every(value => value >= 2));
                assert.equal(unrelated.size, level === 'hard' ? 2 : 1);
            }
        }
        assert.equal(seen.size, count);
    }
});

test('rejects unknown difficulty and generates valid round at RNG boundaries', () => {
    assert.throws(() => makeRound('bogus'), RangeError);
    assert.throws(() => makeRound('constructor'), RangeError);
    for (const rng of [() => 0, () => .999999]) {
        for (const level of Object.keys(levels)) {
            const first = makeRound(level, rng);
            const second = makeRound(level, rng, first.oddIndex);
            assert.notEqual(first.oddIndex, second.oddIndex);
            assert.equal(first.cards.length, levels[level]);
            assert.equal(second.cards.length, levels[level]);
        }
    }
});
