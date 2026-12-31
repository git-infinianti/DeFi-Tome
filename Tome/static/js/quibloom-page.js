// The page around the game: the wallet, payments, and messages to and from the game.
(function () {
    const root = document.getElementById('quibloom');
    const frame = document.getElementById('quib-frame');
    const collectForm = document.getElementById('quib-collect');
    const buyForm = document.getElementById('quib-buy');
    const status = document.getElementById('quib-status');
    const waiting = document.getElementById('quib-waiting');
    const card = document.getElementById('quib-card');
    const upkeep = document.getElementById('quib-upkeep');
    const interest = document.getElementById('quib-interest');
    const coin = root.dataset.coin;
    const evr = root.dataset.evr;
    const wasSettingUp = root.dataset.status === 'setting_up';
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
    let asked = false;
    let retry = 0;
    let loadedAt = 0;

    const tell = (message) => frame.contentWindow.postMessage(message, location.origin);
    const bare = (amount) => plain(amount).replaceAll(',', '');
    const tellWallet = () => tell({
        quibloom: 'wallet',
        sparks: held === null ? null : bare(held),
        fee: fees && bare(fees.buy),
        evr: fees && bare(fees.wallet_evr),
        evr_name: evr,
    });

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

        updateUpkeep();
    }

    // How the site drew a part of the page, without the token of its forms, which is different each time.
    function drawn(html) {
        const part = document.createElement('div');
        part.innerHTML = html;
        part.querySelectorAll('[name=csrfmiddlewaretoken]').forEach((field) => field.setAttribute('value', ''));
        return part.innerHTML.trim();
    }
    const shown = new Map([card, upkeep, interest].map((part) => [part, drawn(part.innerHTML)]));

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
        const { days, price, coinPrice } = form.querySelector('[name=period]:checked').dataset;
        const input = form.elements.count;
        const count = Number(input.value);
        const isRight = Number.isInteger(count) && count >= 1 && count <= Number(input.max);
        const total = read(price) * BigInt(isRight ? count : 0);
        // On top of EVR, some of the game's coin.
        const onTop = read(coinPrice) * BigInt(isRight ? count : 0);
        const all = show(total, money) + (onTop ? ` and ${show(onTop)}` : '');
        const date = new Date((Number(until) + days * count * 86400) * 1000)
            .toLocaleDateString('en-US', { timeZone: 'UTC', year: 'numeric', month: 'long', day: 'numeric' });
        const isLate = days * count < Number(owed);
        const sum = form.querySelector('[data-upkeep-sum]');
        sum.classList.toggle('is-short', isRight && isLate);
        if (!isRight) sum.textContent = `Choose a number from 1 to ${input.max}.`;
        else if (isLate) sum.textContent = `${all} for ${days * count} of the ${owed} days you need. Your quib would still leave unless you pay more.`;
        else sum.textContent = `${all}, and your quib is paid until ${date}.`;

        // In EVR the network fee comes out of the same money.
        const inWallet = inEvr === undefined ? held : fees && fees.wallet_evr;
        const costs = inEvr !== undefined && fees ? total + fees.upkeep : total;
        const isShort = inWallet !== null && inWallet < costs;
        const lacksCoin = onTop > 0n && held !== null && held < onTop;
        const fromEarned = fromEarnedButton();
        const hasEarned = earned >= total;
        form.querySelector('[value=wallet]').disabled = !isRight || inWallet === null || isShort || (onTop > 0n && held === null) || lacksCoin || !canPay('upkeep');
        if (fromEarned) fromEarned.disabled = !isRight || !hasEarned;
        form.querySelector('[data-upkeep-note]').textContent = (!fromEarned ? '' : `You have earned ${show(earned)}${hasEarned ? '. Paying from it has no network fee.' : ', which is not enough for this.'} `)
            + (inWallet === null ? '' : `In your wallet: ${show(inWallet, money)}${isShort ? ', which is not enough from there' : ''}.`)
            + (!onTop || held === null ? '' : ` And ${show(held)}${lacksCoin ? `, which is not enough. ${earned >= least ? 'Collect what you earned first' : 'Earn some more first'}` : ''}.`);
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
            showPart(interest, answer.interest);
            status.textContent = '';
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
        tellWallet();
        update();
        if (held === null || (waiting && !waiting.hidden)) retry = setTimeout(loadWallet, RETRY_MS);
    }

    // Once, however often it is asked: the page is already on its way to the payment.
    let buying = false;
    function buy(items) {
        if (buying || !items || typeof items !== 'object') return;
        buying = true;
        buyForm.querySelectorAll('[name^=qty_]').forEach((field) => field.remove());
        Object.entries(items).forEach(([item, count]) => {
            const field = document.createElement('input');
            Object.assign(field, { type: 'hidden', name: `qty_${item}`, value: Math.trunc(count) });
            buyForm.append(field);
        });
        buyForm.submit();
    }
    window.addEventListener('pageshow', () => { buying = false; });

    function collect() {
        const button = collectForm.querySelector('button');
        if (button.disabled) document.getElementById('earnings').scrollIntoView({ block: 'center' });
        else collectForm.requestSubmit(button);
    }

    window.addEventListener('message', (event) => {
        if (event.origin !== location.origin || event.source !== frame.contentWindow || !event.data) return;
        const { quibloom, items } = event.data;
        if (quibloom === 'wallet') loadWallet();
        if (quibloom === 'buy') buy(items);
        if (quibloom === 'receive') location.href = root.dataset.receive;
        if (quibloom === 'collect') collect();
        if (quibloom === 'upkeep') (upkeep.querySelector('form') ? upkeep : card).scrollIntoView({ block: 'start' });
        if (quibloom === 'adopt') location.href = root.dataset.new;
        if (quibloom === 'reroll') location.href = root.dataset.reroll;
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

    upkeep.addEventListener('input', updateUpkeep);
    // Whether a quib can be taken out may have changed while playing.
    card.addEventListener('toggle', (event) => { if (event.target.open) loadWallet(); }, true);
    // The game asks nothing before it has loaded, so tell it the wallet number then.
    frame.addEventListener('load', tellWallet);

    update();
    loadWallet();
})();
