// The page around every game of the casino: chips, bets, the connection to the site and the result in words.
// How each game looks is in lucky-slots.js, lucky-minis.js and lucky-cards.js. The site decides every result
// (Lucky/api.py). Nothing here can change one: this only asks, waits and shows.
//
// A game is made by Lucky.define(slugs, table => ({
//     startLabel,                 what the play button says
//     idle(choice),               the table before a round
//     pending(),                  the bet is on its way (optional)
//     show(round, isNew),         a round as far as it went. isNew: with movement. Resolves when all of it can be seen
//     prompt(round),              what to say while the player has to choose (optional)
//     moves(round),               [{label, move, isPrimary, needs, note}]. needs: bets that have to be added (optional)
//     verdict(round),             a short sentence before the one about the money (optional)
//     details(round),             a node with more about the result (optional)
// }))
window.Lucky = (() => {
    const SATS = 100000000n;
    const makers = {};

    // ---------- Small helpers ----------

    function el(tag, options = {}, ...children) {
        const made = document.createElement(tag);
        for (const [key, value] of Object.entries(options)) {
            if (key === 'data') Object.assign(made.dataset, value);
            else if (key in made) made[key] = value;
            else made.setAttribute(key, value);
        }
        made.append(...children.filter(child => child !== null && child !== undefined && child !== ''));
        return made;
    }

    // Amounts come as texts and are counted in hundred-millionths, so that nothing is lost on the way.
    function toSats(text) {
        const found = /^(\d*)(?:\.(\d*))?$/.exec(String(text).trim().replace(',', '.'));
        if (!found || !(found[1] || found[2]) || (found[2] || '').length > 8) return null;
        return BigInt(found[1] || 0) * SATS + BigInt((found[2] || '').padEnd(8, '0') || 0);
    }

    function plain(sats) {
        const rest = String(sats % SATS).padStart(8, '0').replace(/0+$/, '');
        return `${sats / SATS}${rest && `.${rest}`}`;
    }

    // For reading: 1,234.5678. Four places are enough, but for very small amounts.
    function amount(sats) {
        const [whole, rest = ''] = plain(sats).split('.');
        const shown = sats >= SATS / 100n ? rest.slice(0, 4).replace(/0+$/, '') : rest;
        return whole.replace(/\B(?=(\d{3})+$)/g, ',') + (shown && `.${shown}`);
    }

    const least = (...values) => values.reduce((one, other) => (other < one ? other : one));
    const pause = ms => new Promise(resolve => { setTimeout(resolve, ms); });

    // What this browser remembers. Without storage it just forgets.
    const memory = {
        get(key) { try { return localStorage.getItem(`lucky-${key}`); } catch { return null; } },
        set(key, value) { try { localStorage.setItem(`lucky-${key}`, value); } catch { /* It only forgets. */ } },
    };

    // ---------- Movement that a tap can skip ----------

    const calm = matchMedia('(prefers-reduced-motion: reduce)');
    const running = new Set();
    let skipping = false;

    const motion = {
        get isOff() { return skipping || calm.matches; },
        begin() { skipping = false; },
        skip() {
            skipping = true;
            [...running].forEach(stop => stop());
        },
        wait(ms) {
            if (motion.isOff) return Promise.resolve();
            return new Promise(resolve => {
                const done = () => { clearTimeout(timer); running.delete(done); resolve(); };
                const timer = setTimeout(done, ms);
                running.add(done);
            });
        },
        // From the first frame to the last. The element has to look like the last frame already.
        run(element, frames, options) {
            if (motion.isOff || !element.animate) return Promise.resolve();
            const animation = element.animate(frames, {fill: 'backwards', easing: 'ease-out', ...options});
            const stop = () => animation.finish();
            running.add(stop);
            return animation.finished.catch(() => {}).then(() => { running.delete(stop); });
        },
    };

    // ---------- Sound, off until somebody turns it on ----------

    const sound = {
        isOn: memory.get('sound') === 'on',
        tone(pitch, length, after = 0, volume = 0.05) {
            if (!sound.isOn) return;
            try {
                sound.context ||= new AudioContext();
                sound.context.resume();
                const start = sound.context.currentTime + after;
                const wave = sound.context.createOscillator();
                const level = sound.context.createGain();
                wave.type = 'triangle';
                wave.frequency.value = pitch;
                level.gain.setValueAtTime(volume, start);
                level.gain.exponentialRampToValueAtTime(0.0001, start + length);
                wave.connect(level).connect(sound.context.destination);
                wave.start(start);
                wave.stop(start + length);
            } catch { /* No sound is fine too. */ }
        },
        tick() { sound.tone(620, 0.05); },
        card() { sound.tone(240, 0.07); },
        win() { [523, 659, 784].forEach((pitch, place) => sound.tone(pitch, 0.22, place * 0.09)); },
        end() { sound.tone(200, 0.12, 0, 0.03); },
    };

    // ---------- A friendly word to begin with ----------

    const FIRST = ['misty', 'sleepy', 'golden', 'quiet', 'mossy', 'silver', 'brave', 'gentle', 'dusky', 'velvet', 'merry', 'starry'];
    const SECOND = ['lantern', 'garden', 'moon', 'petal', 'river', 'acorn', 'comet', 'feather', 'pebble', 'willow', 'ember', 'clover'];

    function randomWord() {
        const [one, two, three] = crypto.getRandomValues(new Uint32Array(3));
        return `${FIRST[one % FIRST.length]}-${SECOND[two % SECOND.length]}-${three % 9000 + 1000}`;
    }

    // ---------- The table ----------

    function open(root, config) {
        const find = name => root.querySelector(`[data-${name}]`);
        const stage = find('stage');
        const sprite = (name, size = 32, alt = '') => {
            const picture = el('img', {className: 'lucky-sprite', src: `${config.sprites}${name}.png`, alt, width: size, height: size, draggable: false});
            return picture;
        };

        let round = null;
        let state = null;
        const table = {
            stage, config, rules: config.rules, el, sprite, motion, sound, amount,
            // A multiple of the bet, in coins. 0 bets nothing yet.
            money: (multiple, bet = round ? toSats(round.bet) : currentBet()) => amount(BigInt(Math.floor(Number(bet) * multiple * prizeRate() + 1e-4))),
            coin: config.coin,
            act: move => send('move', {round: round.id, count: round.count, move}),
            // Something to stand under the buttons of an open round.
            aside: (...nodes) => { document.querySelector('[data-aside]')?.replaceChildren(...nodes.filter(Boolean)); },
            offer, isBusy: () => Boolean(busy),
        };
        const game = makers[config.slug](table);

        function setRound(next) { round = next; }

        // What a win of one chip pays. Only a machine that pays another coin has something else than 1.
        function prizeRate() { return Number(round ? round.rate : state?.machine?.rate || 1); }

        if (config.shown) {
            // Only to look at.
            setRound(config.shown);
            stage.replaceChildren();
            game.show(round, false);
            find('details').replaceChildren(...[game.verdict?.(round) && el('p', {className: 'lucky-verdict', textContent: game.verdict(round)}), game.details?.(round)].filter(Boolean));
            return;
        }

        // ---------- Parts of the page ----------

        const notice = find('notice');
        const result = find('result');
        const details = find('details');
        const controls = find('controls');
        const fair = find('fair');
        const wordField = fair.querySelector('input');
        const revealButton = find('reveal');

        // '', 'asking', 'showing' or 'lost'.
        let busy = 'asking';
        let busySince = 0;
        let choice = config.choices.length ? config.choices[0][0] : '';
        const betKey = `bet-${config.place}`;

        const betField = el('input', {type: 'text', inputMode: 'decimal', id: 'lucky-bet', autocomplete: 'off'});
        const less = el('button', {type: 'button', className: 'bet-step', 'aria-label': 'Bet less', textContent: '−'});
        const more = el('button', {type: 'button', className: 'bet-step', 'aria-label': 'Bet more', textContent: '+'});
        const quick = el('div', {className: 'bet-quick', role: 'group', 'aria-label': 'Quick bets'});
        const betNote = el('p', {className: 'lucky-note bet-note'});
        const playButton = el('button', {type: 'button', className: 'btn-primary lucky-go'});
        const soundButton = el('button', {type: 'button', className: 'lucky-sound'});
        const choices = el('fieldset', {className: 'lucky-choices', hidden: !config.choices.length});
        choices.append(el('legend', {textContent: {wheel: 'Wheel', 'light-drop': 'Risk', thorns: 'Thorns', baccarat: 'Bet on'}[config.slug] || 'Choose'}));
        config.choices.forEach(([value, label]) => {
            const radio = el('input', {type: 'radio', name: 'lucky-choice', value, checked: value === choice});
            radio.addEventListener('change', () => { choice = value; if (!busy) clearTable(); });
            choices.append(el('label', {}, radio, el('span', {textContent: label})));
        });
        // The button comes first, so that it fits on a phone together with the game.
        const betBox = el('div', {className: 'lucky-bet'}, playButton,
            el('div', {className: 'bet-row'}, less, el('label', {className: 'bet-field'}, el('span', {textContent: 'Your bet'}), betField), more),
            quick, choices, betNote);
        const moveBox = el('div', {className: 'lucky-moves-box', hidden: true});
        const besideMoves = el('div', {data: {aside: ''}});
        controls.replaceChildren(betBox, moveBox, besideMoves, soundButton);

        // ---------- The bet ----------

        const need = () => toSats(state.machine?.min_bet || state.min_bet);
        const chips = () => toSats(state.balance);
        const highest = () => toSats((config.machine ? state.machine?.highest : state.highest[config.slug]) || '0');
        const cap = () => { const step = toSats(state.step); return least(highest(), chips()) / step * step; };

        function currentBet() { return toSats(betField.value) || 0n; }

        function ladder() {
            const steps = [1, 2, 3, 4, 5, 10, 15, 20, 25, 50, 75].map(BigInt);
            for (let size = 100n; size <= 10n ** 10n; size *= 10n) steps.push(size, size * 3n / 2n, size * 2n, size * 5n / 2n, size * 5n, size * 15n / 2n);
            const most = cap();
            const found = steps.map(step => step * need()).filter(bet => bet <= most);
            if (found.length && found[found.length - 1] !== most) found.push(most);
            return found;
        }

        function setBet(bet, remembers = true) {
            const step = toSats(state.step);
            let next = bet / step * step;
            if (next > cap()) next = cap();
            if (next < need()) next = need();
            betField.value = plain(next);
            if (remembers) memory.set(betKey, plain(next));
            drawBet();
            if (!busy && !round) game.idle(choice);
        }

        function drawBet() {
            const bet = currentBet();
            const steps = ladder();
            less.disabled = !steps.some(step => step < bet);
            more.disabled = !steps.some(step => step > bet);
            quick.replaceChildren(...[1n, 5n, 10n, 25n, 50n, 100n, 500n, 1000n].map(times => times * need()).filter(one => one <= cap()).slice(0, 5).map(one => {
                const chip = el('button', {type: 'button', textContent: amount(one), 'aria-pressed': one === bet, 'aria-label': `Bet ${amount(one)}`});
                chip.addEventListener('click', () => { if (!busy) setBet(one); });
                return chip;
            }));
            playButton.textContent = `${game.startLabel} for ${amount(bet)}`;
            const limit = highest() <= chips() ? `Highest bet now: ${amount(highest())} ${config.coin}.` : `You have ${amount(chips())} ${config.coin}.`;
            betNote.textContent = `Smallest bet: ${amount(need())}. ${limit}`;
        }

        // ---------- What stands in the way of a new round ----------

        function link(text, href, isMain) { return el('a', {className: `btn${isMain ? ' btn-primary' : ''}`, href, textContent: text}); }

        function obstacle() {
            const open = state.round && !state.round.is_done && state.round;
            if (open && open.game !== config.slug) {
                return [`Your round of ${config.names[open.game]} is still open. Finish it first.`,
                    link(`Go to ${config.names[open.game]}`, config.urls.game.replace('/any/', `/${open.game}/`), true)];
            }
            if (state.is_paused) return ['This casino is closed for bets right now. Your chips are safe, and you can still cash out.', link('Go to the cashier', config.urls.cashier)];
            if (config.machine && !state.machine) return ['This machine has closed: its pool could no longer pay the biggest win. Your chips and all you won are safe.', link('See the other games', config.urls.floor, true)];
            if (toSats(state.balance) < need()) {
                return [toSats(state.balance) ? `You have less than the smallest bet, which is ${amount(need())} ${config.coin}.` : `You have no chips here yet. The smallest bet is ${amount(need())} ${config.coin}.`,
                    link('Go to the cashier', config.urls.cashier, true)];
            }
            if (!highest() && config.machine) return ['This machine is paused right now. Your chips are safe.', link('See the other games', config.urls.floor, true)];
            if (!highest()) return ['The bank is too low for this game right now. Your chips are safe. Try another game, or come back later.'];
            return null;
        }

        // ---------- Drawing ----------

        function say(text, ...more) {
            notice.replaceChildren(...(text ? [el('p', {textContent: text}), ...more.filter(Boolean)] : []));
            notice.hidden = !text;
        }

        function showBalance(sats) {
            const shown = find('balance');
            shown.textContent = amount(sats);
            shown.title = plain(sats);
        }

        function showPool() {
            const shown = find('pool');
            if (shown && state.machine) shown.textContent = amount(toSats(state.machine.pool));
            const jackpot = find('jackpot');
            if (jackpot) jackpot.textContent = amount(toSats(state.jackpot) / 1000000n * 1000000n);
            const bought = find('bought');
            if (bought && state.bought !== undefined) bought.textContent = amount(toSats(state.bought));
        }

        function clearResult() {
            result.textContent = '';
            result.className = '';
            details.replaceChildren();
        }

        function clearTable() {
            if (round && !round.is_done) return;
            setRound(null);
            clearResult();
            game.idle(choice);
        }

        // Buttons stay where they are while the site is asked, so that nobody loses the focus or their place.
        function setBusy(next) {
            if (next && !busy) busySince = Date.now();
            busy = next;
            controls.classList.toggle('is-busy', Boolean(next));
            controls.setAttribute('aria-busy', String(Boolean(next)));
        }

        function drawControls() {
            const isOpen = Boolean(round && !round.is_done);
            const hadFocus = moveBox.contains(document.activeElement) || betBox.contains(document.activeElement);
            const blocked = !isOpen && obstacle();
            betBox.hidden = isOpen || Boolean(blocked);
            moveBox.hidden = besideMoves.hidden = !isOpen;
            moveBox.replaceChildren(...(isOpen ? moveButtons() : []));
            if (blocked && notice.hidden) say(...blocked);
            if (!betBox.hidden) drawBet();
            if (hadFocus) {
                const next = isOpen ? moveBox.querySelector('button:not(:disabled)') : betBox.hidden ? null : playButton;
                next?.focus({preventScroll: true});
            }
        }

        function moveButtons() {
            const balance = toSats(state.balance);
            return (game.moves?.(round) || []).map(({label, move, isPrimary, needs = 0, note, choose}) => {
                const button = el('button', {type: 'button', className: isPrimary ? 'btn-primary' : '', data: {move: String(move)}}, label, note ? el('small', {textContent: note}) : '');
                if (toSats(round.bet) * BigInt(needs) > balance) {
                    button.disabled = true;
                    button.append(el('small', {textContent: 'Not enough chips'}));
                }
                button.addEventListener('click', () => { if (busy) quicker(); else table.act(choose ? choose() : move); });
                return button;
            });
        }

        // A button for while something is shown, such as the rest of a scratch card.
        function offer(label, action) {
            const button = el('button', {type: 'button', className: 'btn-primary', textContent: label});
            const hadFocus = controls.contains(document.activeElement);
            button.addEventListener('click', action);
            betBox.hidden = true;
            moveBox.hidden = false;
            moveBox.replaceChildren(button);
            if (hadFocus) button.focus({preventScroll: true});
        }

        function drawBook() {
            const {commitment, word, rounds} = state.book;
            find('commitment').textContent = commitment;
            find('row-count').textContent = String(rounds);
            wordField.readOnly = Boolean(word);
            if (word) wordField.value = word;
            else if (fair.dataset.word !== commitment) wordField.value = randomWord();
            fair.dataset.word = word ? '' : commitment;
            find('word-note').textContent = word ? 'It\'s fixed for this row of rounds. A new row gets a new one.' : 'Change it to anything you like. It\'s fixed from your first bet on.';
            revealButton.disabled = !rounds;
        }

        function drawRevealed({commitment, secret, word, rounds}) {
            const line = (label, text) => el('div', {}, el('dt', {textContent: label}), el('dd', {}, el('code', {textContent: text})));
            find('revealed').replaceChildren(
                el('h3', {textContent: `The secret of your last ${rounds === 1 ? 'round' : `${rounds} rounds`}`}),
                el('dl', {className: 'lucky-fair'}, line('Secret', secret), line('Your word', word), line('Fingerprint', commitment)),
                el('p', {}, 'Open any of these rounds to see it checked: ', el('a', {href: config.urls.rounds, textContent: 'My rounds'}), '.'),
            );
        }

        function drawQuib() {
            const box = find('quib');
            const quib = state.extras?.quib;
            box.hidden = !quib;
            if (!quib || box.dataset.shown === JSON.stringify(quib)) return;
            box.dataset.shown = JSON.stringify(quib);
            const picture = quib.picture && el('img', {src: quib.picture, alt: '', width: 72, height: 72});
            picture && picture.addEventListener('error', () => picture.remove());
            box.replaceChildren(...[picture, el('p', {}, el('strong', {textContent: quib.name || 'Your quib'}), el('span', {textContent: quib.mood_text || ''}))].filter(Boolean));
        }

        // ---------- The result in words ----------

        function moneyText({staked, paid, pays_chips: paysChips, paid_coin: coin}) {
            const [bet, back] = [toSats(staked), toSats(paid)];
            if (back && !paysChips) return `You bet ${amount(bet)} ${config.coin} and won ${amount(back)} ${coin}.`;
            if (!back) return `You lost your bet of ${amount(bet)}.`;
            if (back === bet) return `You got your ${amount(bet)} back.`;
            if (back < bet) return `You bet ${amount(bet)} and got ${amount(back)} back: ${amount(bet - back)} less.`;
            return `You won ${amount(back)}: ${amount(back - bet)} more than you bet.`;
        }

        function drawResult(isNew) {
            const isWin = round.is_win;
            result.className = isWin ? 'is-win' : '';
            result.textContent = [game.verdict?.(round), moneyText(round)].filter(Boolean).join(' ');
            const parts = [];
            if (round.jackpot) {
                parts.push(el('p', {className: 'lucky-jackpot is-won'}, sprite('crown', 48), el('span', {},
                    el('strong', {textContent: `You won the jackpot of ${amount(toSats(round.jackpot))} ${config.evr}!`}), ' ',
                    el('a', {href: config.urls.cashier, textContent: 'Move it to your wallet at the cashier'}))));
            }
            if (round.trophy) {
                parts.push(el('p', {className: 'lucky-trophy'}, sprite('crown', 32), el('span', {},
                    `This is a rare result: ${round.trophy.title}. `,
                    el('a', {href: config.urls.trophies, textContent: 'See your trophies'}))));
            }
            (isNew && state.extras?.notes || []).forEach(note => parts.push(el('p', {className: 'lucky-extra', textContent: note})));
            const extra = game.details?.(round);
            if (extra) parts.push(extra);
            details.replaceChildren(...parts);
            if (isNew) sound[isWin ? 'win' : 'end']();
        }

        // ---------- Asking the site ----------

        async function ask(what, data) {
            const stop = new AbortController();
            const timer = setTimeout(() => stop.abort(), 15000);
            try {
                const response = await fetch(data || !config.machine ? config.urls[what] : `${config.urls[what]}?machine=${config.machine}`, {
                    method: data ? 'POST' : 'GET', signal: stop.signal, credentials: 'same-origin', cache: 'no-store',
                    headers: {Accept: 'application/json', ...(data && {'Content-Type': 'application/json', 'X-CSRFToken': root.dataset.csrf})},
                    ...(data && {body: JSON.stringify(config.machine ? {...data, machine: config.machine} : data)}),
                });
                const isJson = (response.headers.get('Content-Type') || '').includes('json');
                if (response.status === 401) return {gone: 'You\'re signed out. Your chips are safe. Sign in again to play on.', href: config.urls.login, label: 'Sign in'};
                if (response.status === 403 && !isJson) return {gone: 'This page was open for too long. Reload it to play on.', href: '', label: 'Reload the page'};
                if (!isJson || response.status >= 500) return {isLost: true};
                const answer = await response.json();
                return 'balance' in answer ? {answer} : {gone: answer.problem || 'Something went wrong. Reload the page.', href: '', label: 'Reload the page'};
            } catch {
                return {isLost: true};
            } finally {
                clearTimeout(timer);
            }
        }

        function shut({gone, href, label}) {
            const button = href ? link(label, href, true) : el('button', {type: 'button', className: 'btn-primary', textContent: label});
            if (!href) button.addEventListener('click', () => location.reload());
            say(gone, button);
            betBox.hidden = moveBox.hidden = true;
            if (!round) game.idle(choice);
        }

        // Nobody should miss what happens because the table is scrolled away.
        function showStage() {
            const {top, bottom} = stage.getBoundingClientRect();
            const head = document.querySelector('.site-header')?.offsetHeight || 0;
            const by = top < head ? top - head - 8 : bottom > innerHeight ? Math.min(bottom - innerHeight + 8, top - head - 8) : 0;
            if (by) scrollBy({top: by, behavior: calm.matches ? 'auto' : 'smooth'});
        }

        async function send(what, data) {
            if (busy || !state) return;
            const before = {round, state};
            motion.begin();
            say('');
            setBusy('asking');
            if (what !== 'reveal') showStage();
            if (what === 'start') {
                clearResult();
                setRound(null);
                showBalance(toSats(state.balance) - toSats(data.bet));
                game.idle(choice);
                game.pending?.();
            }
            const got = await ask(what, data);
            if (got.gone) shut(got);
            else if (got.isLost) await recover(what, before);
            else await take(got.answer, what);
        }

        async function take(answer, what) {
            state = answer;
            const next = answer.round && answer.round.game === config.slug ? answer.round : null;
            if (answer.revealed) drawRevealed(answer.revealed);
            drawBook();
            drawQuib();
            if (answer.ok === false || !next || what === 'state') {
                // Nothing new happened. Show how things stand.
                const kept = next || (what === 'reveal' || what === 'move' ? round : null);
                setRound(kept);
                if (kept) await game.show(kept, false); else { clearResult(); game.idle(choice); }
                if (kept?.is_done) drawResult(false);
                if (kept && !kept.is_done) prompt();
                showBalance(toSats(answer.balance));
                showPool();
                if (answer.problem) say(answer.problem);
                setBusy('');
                drawControls();
                return;
            }
            setRound(next);
            setBusy('showing');
            // The balance would tell the result before the table does.
            showBalance(toSats(answer.balance) - (next.is_done && next.pays_chips ? toSats(next.paid) : 0n));
            try {
                await game.show(next, true);
            } catch (problem) {
                // A picture that fails must not hide a result.
                console.error(problem);
            }
            showBalance(toSats(answer.balance));
            showPool();
            if (next.is_done) drawResult(true); else prompt();
            setBusy('');
            drawControls();
        }

        function prompt() {
            result.className = '';
            result.textContent = game.prompt?.(round) || '';
            details.replaceChildren();
        }

        // The answer didn't come. The round is safe on the site, so find out what became of it.
        async function recover(what, before) {
            setBusy('lost');
            say('The connection dropped. Looking up how your round stands...');
            for (const delay of [600, 1500, 3000]) {
                await pause(delay);
                const got = await ask('state');
                if (got.gone) return shut(got);
                if (got.answer) return found(got.answer, what, before);
            }
            const again = el('button', {type: 'button', className: 'btn-primary', textContent: 'Try again'});
            again.addEventListener('click', () => { recover(what, before); });
            say('The site can\'t be reached. Nothing is lost: your round and your chips are kept there.', again);
        }

        async function found(answer, what, before) {
            const old = before.state;
            const moved = answer.book.commitment !== old.book.commitment || answer.book.rounds !== old.book.rounds;
            const isOver = !answer.round && (what === 'move' || moved);
            setRound(null);
            say('');
            await take(answer, 'state');
            if (what === 'state') return;
            if (what === 'reveal') say(moved ? 'The new row of rounds has started.' : 'Nothing was changed. Try again.');
            else if (isOver) {
                say('The connection was gone for a moment, but your round was played to the end. Your balance is up to date.',
                    link('See how it went', what === 'move' ? config.urls.round.replace('/0/', `/${before.round.id}/`) : config.urls.rounds));
            } else if (answer.round) say('You\'re back. Here is your round as it stands.');
            else say('Your bet didn\'t reach the site, so nothing was bet.');
        }

        async function load() {
            setBusy('asking');
            const got = await ask('state');
            if (got.gone) return shut(got);
            if (got.isLost) {
                const again = el('button', {type: 'button', className: 'btn-primary', textContent: 'Try again'});
                again.addEventListener('click', load);
                betBox.hidden = true;
                return say('The site can\'t be reached right now. If you have an open round, it\'s kept there for you.', again);
            }
            say('');
            state = got.answer;
            const last = toSats(memory.get(betKey) || '') || need();
            setBet(last, false);
            stage.replaceChildren();
            if (state.round?.game === config.slug) {
                const [chosen] = [state.round.view.count].map(String);
                const radio = choices.querySelector(`input[value="${CSS.escape(chosen)}"]`);
                if (radio) { radio.checked = true; choice = radio.value; }
            }
            await take(state, 'state');
            if (round && !round.is_done) say('You left this round open. Go on where you stopped.');
        }

        // ---------- What people press ----------

        function quicker() {
            // The second half of a double click is not meant to skip anything.
            if (busy === 'showing' && Date.now() - busySince > 350) motion.skip();
        }

        function begin() {
            if (busy) return quicker();
            if (!state || betBox.hidden) return;
            setBet(currentBet());
            send('start', {game: config.slug, bet: betField.value, choice, word: wordField.value.trim() || randomWord()});
        }

        playButton.addEventListener('click', begin);
        less.addEventListener('click', () => { if (!busy) setBet(ladder().filter(step => step < currentBet()).pop() ?? need()); });
        more.addEventListener('click', () => { if (!busy) setBet(ladder().find(step => step > currentBet()) ?? cap()); });
        betField.addEventListener('change', () => { if (state) setBet(currentBet()); });
        betField.addEventListener('focus', () => betField.select());
        betField.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); begin(); } });
        stage.addEventListener('click', () => { if (busy === 'showing') quicker(); });
        revealButton.addEventListener('click', () => send('reveal', {}));

        function drawSound() {
            soundButton.textContent = sound.isOn ? 'Sound is on' : 'Sound is off';
            soundButton.setAttribute('aria-pressed', String(sound.isOn));
        }
        soundButton.addEventListener('click', () => {
            sound.isOn = !sound.isOn;
            memory.set('sound', sound.isOn ? 'on' : 'off');
            drawSound();
            sound.tick();
        });
        drawSound();

        document.addEventListener('keydown', event => {
            if (event.key !== ' ' && event.key !== 'Enter' || event.ctrlKey || event.metaKey || event.altKey) return;
            // A key that is held down must not bet again and again.
            if (event.repeat && controls.contains(event.target)) return event.preventDefault();
            if (event.repeat || event.target.closest('button, a, input, textarea, select, summary, [tabindex]')) return;
            event.preventDefault();
            if (busy) quicker(); else if (round && !round.is_done) moveBox.querySelector('button.btn-primary:not(:disabled)')?.click(); else begin();
        });
        // Back from another page: the browser may show this one as it was left.
        window.addEventListener('pageshow', event => { if (event.persisted) load(); });

        game.idle(choice);
        load();
    }

    document.addEventListener('DOMContentLoaded', () => {
        const root = document.querySelector('.lucky-game');
        const config = document.getElementById('lucky-config');
        if (root && config) open(root, JSON.parse(config.textContent));
    });

    return {define(slugs, make) { slugs.forEach(slug => { makers[slug] = make; }); }};
})();
