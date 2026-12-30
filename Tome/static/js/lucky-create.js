// The forms of the casino's admin pages: a new casino, a new slot machine, and the settings of one. They all work without it.
(function () {
    const number = (value) => Number(String(value ?? '').trim() || NaN);
    const shown = (value) => value.toLocaleString('en-US', { maximumFractionDigits: 8 });
    const titled = (name) => name && name[0].toUpperCase() + name.slice(1).toLowerCase().replaceAll('_', ' ');

    // Below a form that came back, go to the first thing that is wrong.
    function showWrong(form) {
        const wrong = form.querySelector('.has-error input:not([hidden]), .has-error select:not([hidden]), .has-error .picks input, .field:has(.field-error) input, .field:has(.field-error) textarea');
        if (!wrong) return;
        const fold = wrong.closest('details');
        if (fold) fold.open = true;
        wrong.focus();
    }

    // What a pool has to hold for the biggest win of the smallest bet, and how often it has that. As in Lucky/machines.py.
    // Of chips the bet itself stays in the pool, so the machine only adds the rest of the win.
    function tellPool(place, { most, paysChips, rate, least, highest, pool, chips, prize, units }) {
        const times = paysChips ? most : (most + 1) * rate;
        const needed = least * times;
        let text = '', isShort = false;
        if (needed > 0 && Number.isFinite(needed)) {
            text = `The biggest win of the smallest bet takes ${shown(needed)} ${prize}. `;
            if (!(pool > 0)) {
                text += 'The pool needs at least that much.';
            } else if (pool < needed) {
                text += 'The pool is too small for it, so the machine can\'t open.';
                isShort = true;
            } else {
                const covers = Math.floor(pool / needed + 1e-9);
                const step = 10 ** -units;
                const can = Math.floor(Math.min(highest || Infinity, pool / times) / step + 1e-6) * step;
                text += `The pool can pay it ${covers === 1 ? 'once' : `${shown(covers)} times`}. The highest bet is then ${shown(can)} ${chips}.`;
            }
        }
        if (place.textContent !== text) place.textContent = text;
        place.classList.toggle('is-short', isShort);
    }

    // ---------- A new casino ----------

    const casino = document.getElementById('lucky-create');
    if (casino) {
        const field = (name) => casino.elements[name];
        const choice = () => field('coin_choice').value;
        const game = () => field('garden')?.selectedOptions?.[0];
        let startIsOurs = Boolean(field('start')) && field('start').value === (game()?.dataset.start ?? '');

        function coinName() {
            if (choice() === 'shared') return game()?.dataset.coin || 'chips';
            if (choice() === 'existing') {
                const [root, name] = (field('coin')?.value || '').split('/');
                return name && root === casino.dataset.root ? titled(name) : root + (name ? `/${name}` : '') || 'coins';
            }
            return titled(field('new_name').value.trim()) || 'chips';
        }

        // The details of a new coin follow its name and that of the casino, until someone types there.
        const details = { name: field('details-name'), description: field('details-description') };
        const suggested = () => ({
            name: titled(field('new_name').value.trim()),
            description: casino.dataset.description.replace('{title}', () => field('title').value.trim() || 'Lucky Tome'),
        });
        const lines = (text) => text.replaceAll('\r\n', '\n');
        const followers = Object.keys(details).filter((key) => details[key].value === lines(suggested()[key]));

        function update() {
            const coin = coinName();
            followers.forEach((key) => { details[key].value = suggested()[key]; });
            casino.querySelectorAll('[data-coin-name]').forEach((unit) => { unit.textContent = coin; });
            const one = game();
            if (one) {
                document.getElementById('lucky-fund').textContent = `Up to ${shown(number(one.dataset.most))} ${one.dataset.coin}, a quarter of it, so that pets are still paid.`;
                document.getElementById('lucky-held').textContent = `You have ${shown(number(one.dataset.held))} ${one.dataset.coin}. The reward fund stays as it is.`;
            }
        }

        casino.addEventListener('input', (event) => {
            const typed = Object.keys(details).find((key) => details[key] === event.target);
            if (followers.includes(typed)) followers.splice(followers.indexOf(typed), 1);
            if (event.target.name === 'start') startIsOurs = false;
            if (startIsOurs && ['garden', 'start_from'].includes(event.target.name)) {
                field('start').value = field('start_from').value === 'fund' ? game().dataset.start : '';
            }
            update();
        });
        // asset-picture.js is storing a picture.
        casino.addEventListener('picture', (event) => { casino.querySelector('[value="check"]').disabled = event.detail.busy; });
        update();
        showWrong(casino);
    }

    // ---------- A new slot machine ----------

    const machine = document.getElementById('lucky-machine');
    if (machine) {
        const field = (name) => machine.elements[name];
        const kind = () => machine.querySelector('[name="game"]:checked');
        const coin = () => field('coin')?.selectedOptions?.[0];
        const names = [...machine.querySelectorAll('[name="game"]')].map((one) => one.dataset.name);
        const rates = () => [...(field('coin')?.options || [])].map((one) => one.dataset.rate).filter(Boolean);

        function update(event) {
            // The name and the rate follow the choice until someone types their own.
            if (event?.target.name === 'game' && (names.includes(field('title').value) || !field('title').value)) field('title').value = kind().dataset.name;
            const paysChips = field('pays').value !== 'coin', chosen = coin(), today = chosen?.dataset.rate;
            const prize = paysChips ? machine.dataset.chips : chosen?.dataset.name || 'coins';
            const changed = !event || ['coin', 'pays'].includes(event.target.name), rate = field('rate');
            if (rate && changed && (!rate.value || rates().includes(rate.value))) rate.value = today || '';
            machine.querySelectorAll('[data-prize-name]').forEach((unit) => { unit.textContent = unit.closest('.lucky-if-coin') ? chosen?.dataset.name || 'coins' : prize; });
            if (chosen) {
                const text = today
                    ? `At today's price in the swap pool, bets can pay for ${shown(number(today))} ${chosen.dataset.name}. With more, the machine loses in the long run.`
                    : `Nobody trades ${chosen.dataset.name} for ${machine.dataset.chips} on this site yet, so you decide. Up to half of the pool is then also offered to players at that price.`;
                const place = document.getElementById('lucky-price');
                if (place.textContent !== text) place.textContent = text;
                document.getElementById('lucky-follow').hidden = !today;
            }
            tellPool(machine.querySelector('[data-live]'), {
                most: number(kind()?.dataset.most), paysChips, rate: number(field('rate')?.value), least: number(field('min_bet').value),
                highest: number(field('max_bet').value), pool: number(field('amount').value), chips: machine.dataset.chips, prize,
                units: number(machine.dataset.units),
            });
        }
        machine.addEventListener('input', update);
        update();
        showWrong(machine);
    }

    // ---------- The settings of a slot machine ----------

    const terms = document.getElementById('lucky-terms');
    if (terms) {
        const update = () => tellPool(terms.querySelector('[data-live]'), {
            most: number(terms.dataset.most), paysChips: terms.dataset.pays === 'chips', rate: number(terms.elements.rate?.value),
            least: number(terms.elements.min_bet.value), highest: number(terms.elements.max_bet.value), pool: number(terms.dataset.pool),
            chips: terms.dataset.chips, prize: terms.dataset.prize, units: number(terms.dataset.units),
        });
        terms.addEventListener('input', update);
        update();
    }
})();
