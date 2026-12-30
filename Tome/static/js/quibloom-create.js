// The form for a new game: names the coin next to every amount, estimates what a player earns, and scales all amounts.
(function () {
    const form = document.getElementById('quib-create');
    const field = (name) => form.elements[name];
    const amounts = [...form.querySelectorAll('[data-coin-name]')]
        .map((unit) => unit.parentElement.querySelector('input'))
        .filter((input) => input.name !== 'deposit');
    const estimate = document.getElementById('quib-estimate');
    const common = document.getElementById('quib-common');

    function coinName() {
        if (field('coin_choice').value === 'existing' && field('coin')) {
            const [root, name] = field('coin').value.split('/');
            const title = name && name.replaceAll('_', ' ').toLowerCase();
            return title && root === form.dataset.root ? title[0].toUpperCase() + title.slice(1) : field('coin').value;
        }
        const name = field('new_name').value.trim().replaceAll('_', ' ').toLowerCase();
        return name ? name[0].toUpperCase() + name.slice(1) : 'coins';
    }

    // The details of a new coin follow its name and the title of the game, until someone types there.
    const details = { name: field('details-name'), description: field('details-description') };
    const suggested = () => ({
        name: field('coin_choice').value === 'new' ? coinName() : details.name.value,
        description: form.dataset.description.replace('{title}', () => field('title').value.trim() || 'Quibloom'),
    });
    const lines = (text) => text.replaceAll('\r\n', '\n');
    const followers = Object.keys(details).filter((key) => details[key].value === lines(suggested()[key]));

    function showReissuable() {
        const place = document.getElementById('quib-more');
        if (!place) return;
        const chosen = field('coin').selectedOptions[0];
        const more = chosen && chosen.dataset.reissuable;
        place.textContent = more === 'yes' ? `More ${chosen.value} can be made later, by whoever has ${chosen.value}! in their wallet.`
            : more === 'no' ? `No more ${chosen.value} can ever be made.` : '';
    }

    // What is left of a full day, when each step of it pays less than the one before.
    function damped(day) {
        const step = Number(field('damp_after').value);
        const keep = 1 - field('damp_percent').value / 100;
        if (!(step > 0) || keep >= 1) return day;
        let total = 0;
        for (let n = 0, left = day; left > 0; n += 1, left -= step) {
            if (n === 20) return total + left * keep ** n;
            total += Math.min(left, step) * keep ** n;
        }
        return total;
    }

    // The average earning power of a new quib, and the most there can be. A quib of level n gets the best of n + 1 rolls.
    function powers() {
        const chances = ['uncommon', 'rare', 'epic', 'ultra'].map((level) => Number(field(`chance_${level}`).value));
        chances.unshift(100 - chances.reduce((sum, chance) => sum + chance, 0));
        let average = 0;
        let best = 0;
        ['common', 'uncommon', 'rare', 'epic', 'ultra'].forEach((level, n) => {
            const [low, high] = ['low', 'high'].map((side) => Number(field(`power_${side}_${level}`).value));
            average += chances[n] / 100 * (low + (high - low) * (n + 1) / (n + 2));
            if (chances[n] > 0) best = Math.max(best, high);
        });
        return { average, best };
    }

    function update() {
        const coin = coinName();
        followers.forEach((key) => { details[key].value = suggested()[key]; });
        showReissuable();
        form.querySelectorAll('[data-coin-name]').forEach((unit) => { unit.textContent = coin; });
        const day = damped(field('care_per_hour').value * 24 + field('per_catch').value * field('catches_per_day').value);
        const { average, best } = powers();
        const amount = (part) => (day * part / 100).toLocaleString('en-US', { maximumFractionDigits: 2 });
        estimate.textContent = Number.isFinite(day * average * best)
            ? `With an average quib, one player can earn up to about ${amount(average)} ${coin} a day, and ${amount(best)} with the best one. The bonus for growing up is not in this.`
            : '';
        const left = ['uncommon', 'rare', 'epic', 'ultra'].reduce((rest, level) => rest - field(`chance_${level}`).value, 100);
        common.textContent = left >= 0
            ? `The other ${left}% are common.`
            : `That is ${-left}% too much: together they can be 100% at most.`;
        if (!Number.isInteger(left)) common.textContent = '';
    }

    // Moves the decimal point in the text itself, so that no digit gets lost.
    function shift(text, places) {
        const match = /^(\d*)\.?(\d*)$/.exec(text.trim());
        if (!match || !text.trim()) return text;
        const digits = match[1].padStart(1, '0') + match[2];
        const point = Math.max(match[1].length, 1) + places;
        const wide = point > 0 ? digits.padEnd(point, '0') : digits.padStart(digits.length - point + 1, '0');
        const at = Math.max(point, 1);
        const rest = wide.slice(at).replace(/0+$/, '');
        return wide.slice(0, at).replace(/^0+(?=\d)/, '') + (rest && `.${rest}`);
    }

    form.querySelector('.quib-scale').hidden = false;
    form.addEventListener('click', (event) => {
        const places = Number(event.target.dataset.scale);
        if (!places) return;
        amounts.forEach((input) => { input.value = shift(input.value, places); });
        update();
    });
    form.addEventListener('input', (event) => {
        const typed = Object.keys(details).find((key) => details[key] === event.target);
        if (followers.includes(typed)) followers.splice(followers.indexOf(typed), 1);
        update();
    });
    // asset-picture.js is storing a picture.
    form.addEventListener('picture', (event) => { form.querySelector('[value="check"]').disabled = event.detail.busy; });
    update();

    const wrong = form.querySelector('.has-error input, .has-error select, .field:has(.field-error) input, .field:has(.field-error) textarea');
    if (wrong) {
        if (wrong.closest('details')) wrong.closest('details').open = true;
        wrong.focus();
    }
})();
