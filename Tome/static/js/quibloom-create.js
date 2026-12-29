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

    function update() {
        const coin = coinName();
        form.querySelectorAll('[data-coin-name]').forEach((unit) => { unit.textContent = coin; });
        const most = field('care_per_hour').value * 24 + field('per_catch').value * field('catches_per_day').value;
        estimate.textContent = Number.isFinite(most)
            ? `One player can earn up to about ${most.toLocaleString('en-US', { maximumFractionDigits: 8 })} ${coin} a day, without the bonus for growing up.`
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
    form.addEventListener('input', update);
    update();

    const wrong = form.querySelector('.has-error input, .has-error select');
    if (wrong) wrong.focus();
})();
