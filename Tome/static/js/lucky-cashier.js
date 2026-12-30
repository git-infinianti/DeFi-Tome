// The cashier: what an amount costs before anybody agrees to it, and a look now and then at payments on their way.
// Without this script every form still works. The server checks every amount again and shows a total to agree to.
(() => {
    const root = document.querySelector('[data-cashier]');
    if (!root) return;
    const evr = root.dataset.evr;
    const LOOK_AGAIN_MS = 20000;

    // Amounts are counted in hundred-millionths, prices with 18 places, so that nothing is lost on the way.
    const PLACES = 8;
    const PRICE_PLACES = 18;
    const ONE = 10n ** BigInt(PLACES);
    const read = (text, places = PLACES) => {
        const found = /^(\d*)(?:\.(\d*))?$/.exec(String(text ?? '').trim());
        if (!found || !(found[1] || found[2]) || (found[2] || '').length > places) return null;
        return BigInt((found[1] || '0') + (found[2] || '').padEnd(places, '0'));
    };
    const plain = (sats) => {
        const digits = sats.toString().padStart(PLACES + 1, '0');
        const part = digits.slice(-PLACES).replace(/0+$/, '');
        return digits.slice(0, -PLACES) + (part && `.${part}`);
    };
    const show = (sats, unit) => {
        const [whole, part] = plain(sats).split('.');
        return `${BigInt(whole).toLocaleString('en-US')}${part ? `.${part}` : ''} ${unit}`;
    };

    function cost(amount, price, up) {
        const scale = 10n ** BigInt(PRICE_PLACES);
        return (amount * price + (up ? scale - 1n : 0n)) / scale;
    }

    // What is wrong with an amount, or ''.
    function problem(form, amount, total) {
        const { min, max, wallet, fee } = form.dataset;
        const isBuying = 'buy' in form.dataset;
        if (min && amount < read(min)) return form.dataset.few;
        if (max && amount > read(max)) return form.dataset.short;
        if (!wallet || total === null) return '';
        const needed = total + (fee ? read(fee) : 0n);
        if (needed <= read(wallet)) return '';
        return isBuying ? `That takes about ${show(needed, evr)} with the network fee, and you have ${show(read(wallet), evr)} in your wallet.` : form.dataset.poor;
    }

    function update(form) {
        const input = form.elements.amount;
        const amount = read(input.value);
        const { price } = form.dataset;
        const isBuying = 'buy' in form.dataset;
        const isRight = amount !== null && amount > 0n;
        const total = isRight && price ? cost(amount, read(price, PRICE_PLACES), form.dataset.round !== 'down') : null;
        const wrong = isRight ? problem(form, amount, total) : '';
        form.querySelector('[data-note]').textContent = wrong || '';
        input.toggleAttribute('aria-invalid', Boolean(wrong));
        form.querySelectorAll('[data-fill][aria-pressed]').forEach((button) => {
            button.setAttribute('aria-pressed', String(isRight && read(button.dataset.fill) === amount));
        });

        if (isBuying) {
            const sum = form.querySelector('[data-sum]');
            sum.hidden = total === null;
            if (total === null) return;
            const admins = total * BigInt(form.dataset.admins) / 100n;
            sum.querySelector('[data-total]').textContent = show(total, evr);
            sum.querySelector('[data-to-jackpot]').textContent = show(total - admins, evr);
            const toAdmins = sum.querySelector('[data-to-admins]');
            if (toAdmins) toAdmins.textContent = show(admins, evr);
        } else if (price) {
            const line = form.querySelector('[data-costs]');
            if (line) line.textContent = total === null || wrong ? '' : `${line.dataset.costs} ${show(total, form.dataset.unit)}.`;
            form.elements.total.value = total === null ? '' : plain(total);
        }
    }

    root.querySelectorAll('[data-money]').forEach((form) => {
        form.addEventListener('input', () => update(form));
        form.querySelectorAll('[data-fill]').forEach((button) => button.addEventListener('click', () => {
            form.elements.amount.value = button.dataset.fill;
            update(form);
        }));
        // One tap is one payment. The button comes back when the page does.
        const submit = form.querySelector('[type=submit]');
        if (submit) {
            form.addEventListener('submit', () => { if (!submit.disabled) { submit.disabled = true; submit.dataset.sent = ''; } });
            addEventListener('pageshow', () => { if ('sent' in submit.dataset) { submit.disabled = false; delete submit.dataset.sent; } });
        }
        if (form.elements.amount) update(form);
    });
    // A browser can put back what was typed after this ran.
    addEventListener('pageshow', () => root.querySelectorAll('[data-money]').forEach((form) => { if (form.elements.amount) update(form); }));

    // ---------- Payments on their way ----------

    const waiting = root.dataset.waiting;
    const isTyping = () => root.contains(document.activeElement) && document.activeElement.matches('input');

    async function look() {
        if (!document.hidden && !isTyping()) {
            try {
                const response = await fetch(location.pathname, { headers: { Accept: 'text/html' } });
                const page = response.ok && new DOMParser().parseFromString(await response.text(), 'text/html').querySelector('[data-cashier]');
                if (page && page.dataset.waiting !== waiting && !isTyping()) {
                    location.replace(location.pathname);
                    return;
                }
            } catch {
                // No connection. The next look tries again.
            }
        }
        setTimeout(look, LOOK_AGAIN_MS);
    }
    if (waiting) setTimeout(look, LOOK_AGAIN_MS);
})();
