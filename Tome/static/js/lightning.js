// Bitcoin pages: copying, the balance in the wallet, the live total, the countdown and following a purchase.
(function () {
    'use strict';

    // ---------- Copy buttons ----------

    async function copy(text) {
        if (navigator.clipboard && window.isSecureContext) {
            return navigator.clipboard.writeText(text);
        }
        const field = document.createElement('textarea');
        field.value = text;
        field.style.position = 'fixed';
        field.style.opacity = '0';
        document.body.appendChild(field);
        field.select();
        const worked = document.execCommand('copy');
        field.remove();
        if (!worked) throw new Error('copy refused');
    }

    document.addEventListener('click', async (event) => {
        const button = event.target.closest('[data-copy]');
        if (!button) return;
        const label = button.dataset.label || button.textContent;
        button.dataset.label = label;
        try {
            await copy(button.dataset.copy);
            button.textContent = 'Copied';
        } catch (error) {
            button.textContent = 'Copying did not work';
        }
        setTimeout(() => { button.textContent = label; }, 2000);
    });

    // ---------- Bitcoin on the Wallet page ----------

    // Asked for separately, so that the page does not wait for the Lightning node.
    const bitcoinCard = document.querySelector('[data-bitcoin-card]');
    if (bitcoinCard) {
        const area = bitcoinCard.querySelector('[data-bitcoin-state]');
        fetch(bitcoinCard.dataset.bitcoinCard, {redirect: 'error'}).then(async (response) => {
            if (!response.ok) throw new Error(response.status);
            area.innerHTML = await response.text();
        }).catch(() => { area.textContent = 'Your bitcoin balance can\'t be shown right now. Reload the page to try again.'; });
    }

    // ---------- What a number of items costs ----------

    const buyForm = document.querySelector('[data-total-url]');
    if (buyForm) {
        const quantity = buyForm.querySelector('[name="quantity"]');
        const total = buyForm.querySelector('[data-total]');
        let timer = null;
        let latest = 0;
        const update = async () => {
            const asked = ++latest;
            let text = 'Try again in a moment';
            try {
                const url = `${buyForm.dataset.totalUrl}?quantity=${encodeURIComponent(quantity.value)}`;
                const answer = await (await fetch(url)).json();
                text = answer.error || `${answer.sats.toLocaleString('en-US')} sats`;
            } catch (error) { /* The text above says it. */ }
            if (asked === latest) total.textContent = text;
        };
        quantity.addEventListener('input', () => {
            clearTimeout(timer);
            timer = setTimeout(update, 200);
        });
    }

    // ---------- Time left to pay ----------

    function showTimeLeft() {
        document.querySelectorAll('[data-expires]').forEach((element) => {
            const seconds = Math.max(0, Math.floor((new Date(element.dataset.expires) - Date.now()) / 1000));
            const minutes = Math.floor(seconds / 60);
            element.textContent = minutes >= 60
                ? `${Math.floor(minutes / 60)} h ${minutes % 60} min`
                : `${minutes}:${String(seconds % 60).padStart(2, '0')}`;
        });
    }
    showTimeLeft();
    setInterval(showTimeLeft, 1000);

    // ---------- Following a purchase ----------

    const purchase = document.querySelector('[data-status-url]');
    if (purchase) {
        const area = purchase.querySelector('[data-purchase-state]');
        const problem = purchase.querySelector('[data-problem]');
        const cancel = document.querySelector('[data-cancel]');
        const token = purchase.querySelector('[name="csrfmiddlewaretoken"]').value;
        let timer = null;
        let isAsking = false;

        const check = async () => {
            clearTimeout(timer);
            if (isAsking) return;
            isAsking = true;
            let goOn = true;
            try {
                const response = await fetch(purchase.dataset.statusUrl, {
                    method: 'POST', headers: {'X-CSRFToken': token}, redirect: 'error',
                });
                if (!response.ok) throw new Error(response.status);
                const answer = await response.json();
                if (answer.version !== purchase.dataset.version) {
                    purchase.dataset.version = answer.version;
                    area.innerHTML = answer.html;
                    showTimeLeft();
                }
                cancel.hidden = !answer.can_cancel;
                document.querySelector('[data-while-open]').hidden = !answer.is_open;
                problem.textContent = answer.problem;
                problem.hidden = !answer.problem;
                goOn = answer.is_open;
            } catch (error) {
                problem.textContent = 'This page lost its connection. It tries again by itself. If that takes long, reload it.';
                problem.hidden = false;
            }
            isAsking = false;
            if (goOn) timer = setTimeout(check, 3000);
        };

        // Coming back from a wallet app shows the news at once.
        document.addEventListener('visibilitychange', () => { if (!document.hidden && timer) check(); });
        check();
    }
}());
