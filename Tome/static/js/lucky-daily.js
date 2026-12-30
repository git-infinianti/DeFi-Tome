// The daily wheel. The site decides where it stops (Lucky/daily.py). This asks once, turns the picture there and shows the words.
(() => {
    const FIRST = ['misty', 'sleepy', 'golden', 'quiet', 'mossy', 'silver', 'brave', 'gentle', 'dusky', 'velvet', 'merry', 'starry'];
    const SECOND = ['lantern', 'garden', 'moon', 'petal', 'river', 'acorn', 'comet', 'feather', 'pebble', 'willow', 'ember', 'clover'];
    const TURNS = 5;
    const LASTS = 4200;

    // As in lucky.js, so that a word looks the same everywhere.
    function randomWord() {
        const [one, two, three] = crypto.getRandomValues(new Uint32Array(3));
        return `${FIRST[one % FIRST.length]}-${SECOND[two % SECOND.length]}-${three % 9000 + 1000}`;
    }

    // "00:00 UTC (2:00 AM your time)". Left out where that is the same.
    function tellTimes(root) {
        root.querySelectorAll('[data-your-time]').forEach(place => {
            const time = new Date(place.dataset.yourTime);
            if (Number.isNaN(time.getTime()) || !time.getTimezoneOffset()) return;
            place.textContent = ` (${time.toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'})} your time)`;
        });
    }

    // ---------- Spinning ----------

    function open(root) {
        const go = root.querySelector('[data-daily-go]');
        const result = root.querySelector('[data-daily-result]');
        const problem = root.querySelector('[data-daily-problem]');
        const disc = root.querySelector('[data-disc]');
        const word = document.getElementById('daily-word');
        let isBusy = false;
        let skip = null;

        if (word && !word.value) word.value = randomWord();
        if (!go) return;

        function reloadButton(label) {
            go.textContent = label;
            go.removeAttribute('aria-disabled');
            isBusy = false;
            go.onclick = () => location.reload();
        }

        function say(text, label) {
            problem.textContent = text;
            problem.hidden = false;
            reloadButton(label);
        }

        // Anywhere on a piece of the place, each spot as likely as the next, so that a near miss is only ever chance.
        function turnTo(place) {
            const pieces = [...disc.querySelectorAll(`[data-place="${place}"]`)];
            const piece = pieces[Math.floor(Math.random() * pieces.length)];
            const [start, end] = [Number(piece.dataset.start), Number(piece.dataset.end)];
            const angle = TURNS * 360 - (start + (end - start) * (0.06 + 0.88 * Math.random()));
            const isCalm = matchMedia('(prefers-reduced-motion: reduce)').matches;
            disc.style.transform = `rotate(${angle}deg)`;
            const done = () => {
                piece.classList.add('is-hit');
                // On top of its neighbours, so that the whole edge can be seen.
                disc.append(piece);
            };
            if (isCalm || !disc.animate) return Promise.resolve(done());
            const animation = disc.animate([{transform: 'rotate(0deg)'}, {transform: `rotate(${angle}deg)`}], {duration: LASTS, easing: 'cubic-bezier(0.15, 0.6, 0.15, 1)'});
            skip = () => animation.finish();
            return animation.finished.catch(() => {}).then(() => { skip = null; done(); });
        }

        function showWheel() {
            const box = root.querySelector('.daily-stage').getBoundingClientRect();
            const head = document.querySelector('.site-header')?.offsetHeight || 0;
            if (box.top < head) scrollBy({top: box.top - head - 8, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
        }

        async function ask() {
            const stop = new AbortController();
            const timer = setTimeout(() => stop.abort(), 15000);
            try {
                const response = await fetch(root.dataset.spin, {
                    method: 'POST', signal: stop.signal, credentials: 'same-origin', cache: 'no-store',
                    headers: {Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRFToken': root.dataset.csrf},
                    body: JSON.stringify({word: word?.value.trim() || randomWord(), seen: root.dataset.seen}),
                });
                const isJson = (response.headers.get('Content-Type') || '').includes('json');
                return isJson && response.status < 500 ? await response.json() : null;
            } catch {
                return null;
            } finally {
                clearTimeout(timer);
            }
        }

        async function spin() {
            if (isBusy) { skip?.(); return; }
            isBusy = true;
            problem.hidden = true;
            // It keeps the focus, and a second click does nothing.
            go.setAttribute('aria-disabled', 'true');
            go.textContent = 'Spinning...';
            showWheel();
            const answer = await ask();
            if (!answer) return say('The connection dropped. If your spin reached the site, it is kept there for you.', 'See how it stands');
            if (!answer.ok) return say(answer.problem, 'Reload the page');
            if (word) word.readOnly = true;
            await turnTo(answer.place);
            const hadFocus = document.activeElement === go;
            result.innerHTML = answer.html;
            tellTimes(result);
            go.remove();
            if (hadFocus) result.focus({preventScroll: true});
            const balance = document.querySelector('[data-balance]');
            if (balance) balance.textContent = answer.balance.replace(/^\d+/, whole => whole.replace(/\B(?=(\d{3})+$)/g, ','));
        }

        go.onclick = spin;
        root.querySelector('.daily-stage').addEventListener('click', () => skip?.());
    }

    // ---------- Setting it up ----------

    // Only asks for what the chosen prize needs.
    function follow(form) {
        const choice = form.querySelector('select');
        const update = () => {
            const kind = choice.selectedOptions[0]?.dataset.kind;
            form.querySelectorAll('[data-for]').forEach(part => { part.hidden = !part.dataset.for.split(' ').includes(kind); });
        };
        choice.addEventListener('change', update);
        update();
    }

    tellTimes(document);
    document.querySelectorAll('[data-daily]').forEach(open);
    document.querySelectorAll('[data-daily-add]').forEach(follow);
    // Back from another page: the browser may show this one as it was left.
    window.addEventListener('pageshow', event => { if (event.persisted && document.querySelector('[data-daily]')) location.reload(); });
})();
