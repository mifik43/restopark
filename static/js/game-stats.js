/* Best-effort, anonymous session duration. No scores, no device identifiers,
 * no personal data. A telemetry error never interrupts a game. */
(() => {
    'use strict';
    async function post(url, data) {
        try {
            const response = await fetch(url, {
                method: 'POST', credentials: 'same-origin', keepalive: true,
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(data)
            });
            return response.ok ? await response.json() : null;
        } catch (_) {
            return null;
        }
    }

    function create(game) {
        let active = null;
        let resumeOnRestore = false;
        // A restart while a previous start is in flight must close the original
        // session, not the next session. Each promise belongs to its own run.
        let queue = Promise.resolve();
        function end() {
            if (!active) return queue;
            const run = active;
            active = null;
            queue = run.then(id => id ? post('/api/game/end', { session_id: id }) : null);
            return queue;
        }
        function start() {
            end();
            active = queue.then(async () => {
                const result = await post('/api/game/start', { game_id: game });
                return Number.isInteger(result?.session_id) && result.session_id > 0
                    ? result.session_id : null;
            });
            queue = active;
            return active;
        }
        // A normal navigation or bfcache entry closes the run. Closing a tab,
        // losing the network or killing a process may still leave it unfinished;
        // we deliberately do not invent an end time or retry ambiguous starts.
        window.addEventListener('pagehide', event => {
            resumeOnRestore = !!active && event.persisted;
            end();
        });
        // Browsers may restore a page with the original paused game state.
        // Re-open only a previously active run; subsequent explicit resume
        // does not generate a second record.
        function resume() { return active || start(); }
        window.addEventListener('pageshow', event => {
            if (event.persisted && resumeOnRestore) resume();
            resumeOnRestore = false;
        });
        return Object.freeze({ start, end, resume });
    }
    window.RestoGameStats = Object.freeze({ create });
})();
