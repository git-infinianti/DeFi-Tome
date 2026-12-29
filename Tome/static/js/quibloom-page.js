// The page around the game: the wallet number, the shop, and messages to and from the game.
(function () {
    const root = document.getElementById('quibloom');
    const frame = document.getElementById('quib-frame');
    const collectForm = document.getElementById('quib-collect');
    const buyForm = document.getElementById('quib-buy');
    const status = document.getElementById('quib-status');
    const waiting = document.getElementById('quib-waiting');
    const card = document.getElementById('quib-card');
    const rows = [...buyForm.querySelectorAll('[data-item]')];
    const coin = root.dataset.coin;
    const wasSettingUp = root.dataset.status === 'setting_up';
    const isOpen = root.dataset.status === 'open';
    const RETRY_MS = 20000;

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
    const show = (amount) => `${plain(amount)} ${coin}`;

    const least = read(root.dataset.least);
    let ready = !wasSettingUp;
    let earned = read(document.getElementById('quib-earned').dataset.amount);
    let held = null;
    let fees = null;  // what the network asks, and the EVR in the wallet
    const isEvr = 'isEvr' in root.dataset;
    let asked = false;
    let retry = 0;

    const inputOf = (row) => row.querySelector('input');
    const tell = (message) => frame.contentWindow.postMessage(message, location.origin);
    const tellWallet = () => tell({ quibloom: 'wallet', sparks: held === null ? null : plain(held).replaceAll(',', '') });

    function setCount(row, count) {
        const input = inputOf(row);
        input.value = Math.max(0, Math.min(Number(input.max), Math.floor(count) || 0));
    }

    const canPay = (what) => !fees || fees.wallet_evr >= fees[what];

    // What the network asks for something, or how much is missing for it.
    function showFee(what) {
        const place = root.querySelector(`[data-fee="${what}"]`);
        place.classList.toggle('is-short', !canPay(what));
        if (!fees) {
            place.textContent = 'You pay the network fee.';
        } else if (canPay(what)) {
            place.textContent = `Network fee: about ${plain(fees[what])} test EVR, paid by you.`;
        } else {
            place.textContent = `You need about ${plain(fees[what])} test EVR for the network fee, and you have ${plain(fees.wallet_evr)}. `;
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
    }

    // Only when something is new, so that nothing closes or moves under someone's finger.
    function showCard(html) {
        const now = document.createElement('div');
        now.innerHTML = html;
        now.querySelectorAll('[name=csrfmiddlewaretoken]').forEach((field) => { field.value = ''; });
        const was = card.cloneNode(true);
        was.querySelectorAll('[name=csrfmiddlewaretoken]').forEach((field) => { field.value = ''; });
        was.querySelectorAll('details').forEach((part) => { part.open = false; });
        if (now.innerHTML.trim() !== was.innerHTML.trim()) card.innerHTML = html;
    }

    async function loadWallet() {
        clearTimeout(retry);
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
            showCard(answer.card);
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
        if (quibloom === 'adopt') location.href = root.dataset.new;
        if (quibloom === 'earned' && /^\d+(\.\d{1,8})?$/.test(event.data.earned)) {
            earned = read(event.data.earned);
            update();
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
