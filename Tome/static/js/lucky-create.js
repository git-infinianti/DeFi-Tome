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

    // The details of a new coin follow what suggested() gives until someone types there. Returns a function that brings them up to date.
    function followDetails(form, suggested) {
        const fields = { name: form.elements['details-name'], description: form.elements['details-description'] };
        const lines = (text) => text.replaceAll('\r\n', '\n');
        const followers = Object.keys(fields).filter((key) => fields[key].value === lines(suggested()[key]));
        form.addEventListener('input', (event) => {
            const typed = followers.findIndex((key) => fields[key] === event.target);
            if (typed >= 0) followers.splice(typed, 1);
        });
        // asset-picture.js is storing a picture.
        form.addEventListener('picture', (event) => { form.querySelector('[value="check"]').disabled = event.detail.busy; });
        return () => followers.forEach((key) => { fields[key].value = suggested()[key]; });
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

        const follow = followDetails(casino, () => ({
            name: titled(field('new_name').value.trim()),
            description: casino.dataset.description.replace('{title}', () => field('title').value.trim() || 'Lucky Tome'),
        }));

        function update() {
            const coin = coinName();
            follow();
            casino.querySelectorAll('[data-coin-name]').forEach((unit) => { unit.textContent = coin; });
            const one = game();
            if (one) {
                document.getElementById('lucky-fund').textContent = `Up to ${shown(number(one.dataset.most))} ${one.dataset.coin}, a quarter of it, so that pets are still paid.`;
                document.getElementById('lucky-held').textContent = `You have ${shown(number(one.dataset.held))} ${one.dataset.coin}. The reward fund stays as it is.`;
            }
        }

        casino.addEventListener('input', (event) => {
            if (event.target.name === 'start') startIsOurs = false;
            if (startIsOurs && ['garden', 'start_from'].includes(event.target.name)) {
                field('start').value = field('start_from').value === 'fund' ? game().dataset.start : '';
            }
            update();
        });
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
        const follow = followDetails(machine, () => ({
            name: titled(field('new_name').value.trim()),
            description: machine.dataset.description.replace('{title}', () => field('title').value.trim()),
        }));
        // What a win pays when nobody typed it: 1 of a new coin.
        let rateIsOurs = false;
        const rates = () => [...(field('coin')?.options || [])].map((one) => one.dataset.rate).filter(Boolean);

        function update(event) {
            // The name and the rate follow the choice until someone types their own.
            if (event?.target.name === 'game' && (names.includes(field('title').value) || !field('title').value)) field('title').value = kind().dataset.name;
            follow();
            const pays = field('pays').value, paysChips = pays === 'chips', isNew = pays === 'new';
            const chosen = isNew ? null : coin(), today = chosen?.dataset.rate;
            const other = (isNew ? titled(field('new_name').value.trim()) : chosen?.dataset.name) || 'coins', prize = paysChips ? machine.dataset.chips : other;
            const changed = !event || ['coin', 'pays'].includes(event.target.name), rate = field('rate');
            if (event?.target === rate) rateIsOurs = false;
            if (changed && !paysChips && (!rate.value || rateIsOurs || rates().includes(rate.value))) {
                rate.value = isNew ? '1' : today || '';
                rateIsOurs = isNew;
            }
            machine.querySelectorAll('[data-prize-name]').forEach((unit) => { unit.textContent = unit.closest('.lucky-if-other') ? other : prize; });
            if (chosen || isNew) {
                const text = isNew
                    ? 'You decide what the coin is worth in chips. Up to half of the pool is also offered to players at that price.'
                    : today
                    ? `At today's price in the swap pool, bets can pay for ${shown(number(today))} ${chosen.dataset.name}. With more, the machine loses in the long run.`
                    : `Nobody trades ${chosen.dataset.name} for ${machine.dataset.chips} on this site yet, so you decide. Up to half of the pool is then also offered to players at that price.`;
                const place = document.getElementById('lucky-price');
                if (place.textContent !== text) place.textContent = text;
                document.getElementById('lucky-follow').hidden = !today;
            }
            tellPool(machine.querySelector('[data-live]'), {
                most: number(kind()?.dataset.most), paysChips, rate: number(field('rate')?.value), least: number(field('min_bet').value),
                highest: number(field('max_bet').value), pool: number(field(isNew ? 'new_supply' : 'amount').value), chips: machine.dataset.chips, prize,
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
