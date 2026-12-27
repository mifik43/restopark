/* Best-effort, anonymous session duration. No scores, no device identifiers,
 * no personal data. A telemetry error never interrupts a game. */
(() => {
    'use strict';
    async function post(url, data) {
        let timeout;
        try {
            const controller = new AbortController();
            timeout = setTimeout(() => controller.abort(), 5000);
            const response = await fetch(url, {
                signal: controller.signal,
                method: 'POST', credentials: 'same-origin', keepalive: true,
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(data)
            });
            return response.ok ? await response.json() : null;
        } catch (_) {
            return null;
        } finally {
            clearTimeout(timeout);
        }
    }

    function create(game) {
        let active = null;
        let resumeOnRestore = false;
        // A restart while a previous start is in flight must close the original
        // session, not the next session. Each promise belongs to its own run.
        let queue = Promise.resolve();
        let pending = 0;
        // A stalled connection and rapid restarts cannot accumulate an
        // unbounded chain of network requests. At most four queued actions
        // plus the matching close of an accepted start are kept.
        function enqueue(action) {
            pending++;
            queue = queue.then(action).finally(() => { pending--; });
            return queue;
        }
        function end() {
            if (!active) return queue;
            const run = active;
            active = null;
            return enqueue(async () => {
                const id = await run;
                return id ? post('/api/game/end', { session_id: id }) : null;
            });
        }
        function start() {
            end();
            if (pending >= 4) return Promise.resolve(null);
            active = enqueue(async () => {
                const result = await post('/api/game/start', { game_id: game });
                return Number.isInteger(result?.session_id) && result.session_id > 0
                    ? result.session_id : null;
            });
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
