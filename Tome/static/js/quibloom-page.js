// The page around the game: the wallet number, the shop, and messages to and from the game.
(function () {
    const root = document.getElementById('quibloom');
    const frame = document.getElementById('quib-frame');
    const collectForm = document.getElementById('quib-collect');
    const buyForm = document.getElementById('quib-buy');
    const status = document.getElementById('quib-status');
    const waiting = document.getElementById('quib-waiting');
    const card = document.getElementById('quib-card');
    const upkeep = document.getElementById('quib-upkeep');
    const rows = [...buyForm.querySelectorAll('[data-item]')];
    const coin = root.dataset.coin;
    const evr = root.dataset.evr;
    const wasSettingUp = root.dataset.status === 'setting_up';
    const isOpen = root.dataset.status === 'open';
    const RETRY_MS = 20000;
    const REFRESH_MS = 60000;

    // Amounts are counted in hundred-millionths, so that nothing is rounded.
    const PLACES = 8;
    const read = (text) => {
        const [whole, part = ''] = String(text).split('.');
        return BigInt(whole + part.padEnd(PLACES, '0'));
    };
    const plain = (amount) => {
        const digits = amount.toString().padStart(PLACES + 1, '0');
        const part = digits.slice(-PLACES).replace(/0+$/, '');
        return BigInt(digits.slice(0, -PLACES)).toLocaleString('en-US') + (part && `.${part}`);
    };
    const show = (amount, name = coin) => `${plain(amount)} ${name}`;

    const least = read(root.dataset.least);
    let ready = !wasSettingUp;
    let earned = read(document.getElementById('quib-earned').dataset.amount);
    let held = null;
    let fees = null;  // what the network asks, and the EVR in the wallet
    const isEvr = 'isEvr' in root.dataset;
    let asked = false;
    let retry = 0;
    let loadedAt = 0;

    const inputOf = (row) => row.querySelector('input');
    const tell = (message) => frame.contentWindow.postMessage(message, location.origin);
    const tellWallet = () => tell({ quibloom: 'wallet', sparks: held === null ? null : plain(held).replaceAll(',', '') });

    function setCount(row, count) {
        const input = inputOf(row);
        input.value = Math.max(0, Math.min(Number(input.max), Math.floor(count) || 0));
    }

    // Only there where upkeep is paid in the coin that players earn.
    const fromEarnedButton = () => upkeep.querySelector('[name=from][value=earned]');
    const canPay = (what) => !fees || fees.wallet_evr >= fees[what];

    // What the network asks for something, or how much is missing for it.
    function showFee(what) {
        const place = root.querySelector(`[data-fee="${what}"]`);
        place.classList.toggle('is-short', !canPay(what));
        if (!fees) {
            place.textContent = what === 'upkeep' && fromEarnedButton() ? 'From your wallet, you pay the network fee.' : 'You pay the network fee.';
        } else if (canPay(what)) {
            const from = what === 'upkeep' && fromEarnedButton() ? 'Network fee from your wallet' : 'Network fee';
            place.textContent = `${from}: about ${plain(fees[what])} ${evr}, paid by you.`;
        } else {
            place.textContent = `You need about ${plain(fees[what])} ${evr} for the network fee, and you have ${plain(fees.wallet_evr)}. `;
            const link = document.createElement('a');
            link.href = root.dataset.receive;
            link.textContent = 'Receive some first';
            place.append(link);
        }
    }

    function update() {
        document.getElementById('quib-wallet').textContent = held === null ? (asked ? '–' : '…') : plain(held);
        document.getElementById('quib-earned').textContent = plain(earned);
        collectForm.querySelector('button').disabled = !ready || !earned || earned < least || !canPay('collect');
        showFee('collect');
        showFee('buy');

        let total = 0n;
        rows.forEach((row) => {
            const input = inputOf(row);
            const count = Number(input.value);
            total += BigInt(Math.trunc(count)) * read(row.dataset.price);
            row.querySelector('[data-step="-1"]').disabled = count <= 0;
            row.querySelector('[data-step="1"]').disabled = count >= Number(input.max);
            row.classList.toggle('is-chosen', count > 0);
        });
        const costs = total && isEvr && fees ? total + fees.buy : total;
        const short = held !== null && costs > held;
        document.getElementById('quib-total').textContent = show(total);
        document.getElementById('quib-short').textContent = short ? `That is ${show(costs - held)} more than you have${isEvr ? ', with the network fee' : ''}.` : '';
        buyForm.querySelector('[type="submit"]').disabled = !isOpen || !total || held === null || short || !canPay('buy');
        updateUpkeep();
    }

    // How the site drew a part of the page, without the token of its forms, which is different each time.
    function drawn(html) {
        const part = document.createElement('div');
        part.innerHTML = html;
        part.querySelectorAll('[name=csrfmiddlewaretoken]').forEach((field) => field.setAttribute('value', ''));
        return part.innerHTML.trim();
    }
    const shown = new Map([card, upkeep].map((part) => [part, drawn(part.innerHTML)]));

    // Only when something is new, so that nothing closes or moves under someone's finger.
    function showPart(part, html) {
        if (shown.get(part) === drawn(html)) return;
        shown.set(part, drawn(html));
        const opened = [...part.querySelectorAll('details')].map((details) => details.open);
        part.innerHTML = html;
        part.querySelectorAll('details').forEach((details, n) => { details.open = Boolean(opened[n]); });
    }

    // What the chosen time costs, until when it reaches, and which ways there are to pay it.
    function updateUpkeep() {
        const form = upkeep.querySelector('form');
        if (!form) return;
        const { until, owed, coin: money, isEvr: inEvr } = upkeep.querySelector('.quib-upkeep').dataset;
        const { days, price } = form.querySelector('[name=period]:checked').dataset;
        const input = form.elements.count;
        const count = Number(input.value);
        const isRight = Number.isInteger(count) && count >= 1 && count <= Number(input.max);
        const total = read(price) * BigInt(isRight ? count : 0);
        const date = new Date((Number(until) + days * count * 86400) * 1000)
            .toLocaleDateString('en-US', { timeZone: 'UTC', year: 'numeric', month: 'long', day: 'numeric' });
        const isLate = days * count < Number(owed);
        const sum = form.querySelector('[data-upkeep-sum]');
        sum.classList.toggle('is-short', isRight && isLate);
        if (!isRight) sum.textContent = `Choose a number from 1 to ${input.max}.`;
        else if (isLate) sum.textContent = `${show(total, money)} for ${days * count} of the ${owed} days you need. Your quib would still leave unless you pay more.`;
        else sum.textContent = `${show(total, money)}, and your quib is paid until ${date}.`;

        // In EVR the network fee comes out of the same money.
        const inWallet = inEvr === undefined ? held : fees && fees.wallet_evr;
        const costs = inEvr !== undefined && fees ? total + fees.upkeep : total;
        const isShort = inWallet !== null && inWallet < costs;
        const fromEarned = fromEarnedButton();
        const hasEarned = earned >= total;
        form.querySelector('[value=wallet]').disabled = !isRight || inWallet === null || isShort || !canPay('upkeep');
        if (fromEarned) fromEarned.disabled = !isRight || !hasEarned;
        form.querySelector('[data-upkeep-note]').textContent = (!fromEarned ? '' : `You have earned ${show(earned)}${hasEarned ? '. Paying from it has no network fee.' : ', which is not enough for this.'} `)
            + (inWallet === null ? '' : `In your wallet: ${show(inWallet, money)}${isShort ? ', which is not enough from there' : ''}.`);
        showFee('upkeep');
    }

    async function loadWallet() {
        clearTimeout(retry);
        loadedAt = Date.now();
        let answer;
        try {
            const response = await fetch(root.dataset.wallet, { headers: { Accept: 'application/json' } });
            answer = await response.json();
        } catch (error) {
            answer = null;
        }
        asked = true;
        if (answer) {
            if (wasSettingUp && answer.ready) {
                location.reload();
                return;
            }
            ready = answer.ready;
            held = answer.amount === null ? null : read(answer.amount);
            earned = read(answer.earned);
            fees = answer.fees && Object.fromEntries(Object.entries(answer.fees).map(([what, amount]) => [what, read(amount)]));
            showPart(card, answer.card);
            showPart(upkeep, answer.upkeep);
            rows.forEach((row) => {
                const item = answer.bag[row.dataset.item];
                row.querySelector('.quib-have').textContent = item.have;
                inputOf(row).max = item.room;
                setCount(row, Number(inputOf(row).value));
            });
            status.textContent = '';
            tellWallet();
            if (waiting && !waiting.hidden && !answer.waiting) {
                waiting.hidden = true;
                tell({ quibloom: 'refresh' });
            }
        } else {
            held = null;
        }
        if (ready && held === null) {
            status.textContent = 'Your wallet can\'t be reached right now. Keep playing: what you earn adds up, and you can collect it later.';
        }
        update();
        if (held === null || (waiting && !waiting.hidden)) retry = setTimeout(loadWallet, RETRY_MS);
    }

    function openShop(item) {
        const row = rows.find((candidate) => candidate.dataset.item === item);
        if (row) setCount(row, 1);
        update();
        (row || document.getElementById('shop')).scrollIntoView({ block: row ? 'center' : 'start' });
        if (row) inputOf(row).focus({ preventScroll: true });
        loadWallet();
    }

    function collect() {
        const button = collectForm.querySelector('button');
        if (button.disabled) document.getElementById('earnings').scrollIntoView({ block: 'center' });
        else collectForm.requestSubmit(button);
    }

    window.addEventListener('message', (event) => {
        if (event.origin !== location.origin || event.source !== frame.contentWindow || !event.data) return;
        const { quibloom, item } = event.data;
        if (quibloom === 'shop') openShop(item);
        if (quibloom === 'collect') collect();
        if (quibloom === 'upkeep') (upkeep.querySelector('form') ? upkeep : card).scrollIntoView({ block: 'start' });
        if (quibloom === 'adopt') location.href = root.dataset.new;
        if (quibloom === 'earned' && /^\d+(\.\d{1,8})?$/.test(event.data.earned)) {
            const isMore = read(event.data.earned) > earned;
            earned = read(event.data.earned);
            update();
            // What the next reward pays may have changed.
            if (isMore && Date.now() - loadedAt > REFRESH_MS) loadWallet();
            // Something is earned only after hatching, so the egg on the card is out of date.
            if (earned && card.querySelector('[data-form="egg"]')) loadWallet();
        }
    });

    buyForm.addEventListener('click', (event) => {
        const step = Number(event.target.dataset.step);
        if (!step) return;
        const row = event.target.closest('[data-item]');
        setCount(row, Number(inputOf(row).value) + step);
        update();
    });
    buyForm.addEventListener('input', update);
    upkeep.addEventListener('input', updateUpkeep);
    // Whether a quib can be taken out may have changed while playing.
    card.addEventListener('toggle', (event) => { if (event.target.open) loadWallet(); }, true);
    buyForm.addEventListener('change', (event) => {
        const row = event.target.closest('[data-item]');
        setCount(row, Number(event.target.value));
        update();
    });
    // The game asks nothing before it has loaded, so tell it the wallet number then.
    frame.addEventListener('load', tellWallet);

    update();
    loadWallet();
})();
