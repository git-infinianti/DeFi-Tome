// Small helpers every page shares: tappable choices, copy buttons and fresh balances.
(() => {
    const SHOWN_AT_FIRST = 6;

    const element = (tag, options = {}, ...children) => {
        const made = Object.assign(document.createElement(tag), options);
        made.append(...children);
        return made;
    };

    // ---------- Pick a coin or item by tapping it ----------
    //
    // <select data-picks> becomes a list of cards. An <input list="..." data-picks> does too, with
    // one more card for typing a name that is not listed. The field itself stays in the form and
    // keeps its value, so pages and the server work the same with or without this script.
    // The value has to be the full name. An option may carry data-balance (what the person holds).

    let pickerCount = 0;

    function makePicker(field) {
        const isSelect = field.tagName === 'SELECT';
        const source = isSelect ? field : field.list;
        if (!source || !field.id) return;
        const label = document.querySelector(`label[for="${CSS.escape(field.id)}"]`);
        const groupName = `pick-${++pickerCount}`;
        const box = element('div', {className: 'picks'});
        const search = element('input', {type: 'search', placeholder: 'Find by name', autocomplete: 'off', className: 'picks-search'});
        search.setAttribute('aria-label', 'Find by name');
        const more = element('button', {type: 'button', className: 'btn btn-small picks-more'});
        const error = element('p', {className: 'picks-error', hidden: true});
        error.setAttribute('role', 'alert');
        box.setAttribute('role', 'radiogroup');
        if (label) {
            label.id ||= `${field.id}-label`;
            box.setAttribute('aria-labelledby', label.id);
        }
        let showAll = false;
        let typesOther = false;

        const options = () => [...source.querySelectorAll('option')].filter(option => option.value && !option.hidden);

        function card(value, title, note, checked) {
            const radio = element('input', {type: 'radio', name: groupName, checked});
            // Belongs to no form, so it is never submitted. The real field is.
            radio.setAttribute('form', '');
            radio.addEventListener('change', () => choose(value));
            const text = element('span', {className: 'pick-text'}, element('strong', {textContent: title}));
            if (note) text.append(element('small', {textContent: note}));
            return element('label', {className: 'pick'}, radio, text);
        }

        function choose(value) {
            typesOther = value === null;
            field.value = typesOther ? '' : value;
            error.hidden = true;
            if (!isSelect) field.hidden = !typesOther;
            if (typesOther) field.focus();
            field.dispatchEvent(new Event('input', {bubbles: true}));
            field.dispatchEvent(new Event('change', {bubbles: true}));
        }

        function draw() {
            const all = options();
            const wanted = search.value.trim().toUpperCase();
            const found = all.filter(option => `${option.value} ${option.textContent}`.toUpperCase().includes(wanted));
            // The chosen one stays in sight even when it is far down the list.
            const visible = showAll || wanted ? found
                : found.filter((option, index) => index < SHOWN_AT_FIRST || option.value === field.value);
            const cards = visible.map(option => {
                const balance = option.dataset.balance;
                const held = balance === undefined ? '' : `You have ${Number(balance).toLocaleString(undefined, {maximumFractionDigits: 8})}`;
                const made = card(option.value, option.value, held, !typesOther && option.value === field.value);
                made.title = option.title;
                return made;
            });
            if (!isSelect) cards.push(card(null, 'Another one', 'Type its name', typesOther));
            box.replaceChildren(...cards);
            search.hidden = all.length <= SHOWN_AT_FIRST;
            more.hidden = visible.length === found.length;
            more.textContent = `Show all ${found.length}`;
        }

        search.addEventListener('input', draw);
        search.addEventListener('keydown', event => { if (event.key === 'Enter') event.preventDefault(); });
        more.addEventListener('click', () => { showAll = true; draw(); });
        // Pages may change the choices, for example to keep both sides of a pair different.
        field.form?.addEventListener('change', event => {
            if (!box.contains(event.target) && event.target !== search) setTimeout(() => {
                const active = box.contains(document.activeElement) ? [...box.children].indexOf(document.activeElement.closest('.pick')) : -1;
                draw();
                if (active >= 0) box.children[active]?.querySelector('input').focus({preventScroll: true});
            });
        });
        // A hidden field can't show the browser's own "fill this in" bubble.
        field.addEventListener('invalid', event => {
            if (!field.hidden) return;
            event.preventDefault();
            error.textContent = 'Pick one first.';
            error.hidden = false;
            box.scrollIntoView({block: 'center'});
        });

        if (!isSelect) typesOther = Boolean(field.value) && !options().some(option => option.value === field.value);
        field.hidden = isSelect || !typesOther;
        field.before(search, box, more, error);
        draw();
    }

    document.querySelectorAll('[data-picks]').forEach(makePicker);

    // ---------- Copy ----------

    // <button data-copy="text"> or <button data-copy-from="#id">
    document.addEventListener('click', async event => {
        const button = event.target.closest('[data-copy], [data-copy-from]');
        if (!button) return;
        const from = button.dataset.copyFrom && document.querySelector(button.dataset.copyFrom);
        const text = (from ? from.value ?? from.textContent : button.dataset.copy || '').trim();
        const before = button.dataset.words ||= button.textContent;
        try {
            await navigator.clipboard.writeText(text);
            button.textContent = 'Copied';
        } catch {
            // Without permission, or without https, select the text so it can be copied by hand.
            button.textContent = 'Copy the marked text';
            if (from && !('value' in from)) getSelection().selectAllChildren(from);
        }
        setTimeout(() => { button.textContent = before; }, 2500);
    });

    // ---------- The network a page was opened on ----------
    //
    // An admin can move the site to the other network while a form is open. The server compares.

    document.addEventListener('submit', ({target: form}) => {
        const network = document.documentElement.dataset.network;
        if (!network || form.method !== 'post' || form.querySelector('[name="page_network"]')) return;
        form.append(element('input', {type: 'hidden', name: 'page_network', value: network}));
    }, true);

    // ---------- Balances ----------

    // <p data-refresh-balances="url"> asks the network what the wallet holds now, and shows the
    // page again if that is something else than what it says.
    const refresh = document.querySelector('[data-refresh-balances]');
    if (refresh) {
        const token = document.querySelector('[name="csrfmiddlewaretoken"]')?.value || '';
        let touched = false;
        document.addEventListener('input', () => { touched = true; }, {once: true});
        refresh.textContent = 'Checking for changes...';
        fetch(refresh.dataset.refreshBalances, {
            method: 'POST', headers: {'X-CSRFToken': token, Accept: 'application/json'},
        }).then(response => {
            if (!response.ok) throw new Error();
            return response.json();
        }).then(({stamp}) => {
            if (stamp === refresh.dataset.stamp) refresh.textContent = 'Up to date.';
            else if (touched) refresh.textContent = 'Your balance has changed. Reload the page to see it.';
            // Once for each new balance, so a page can never keep reloading.
            else if (sessionStorage.getItem('balance-stamp') === stamp) refresh.textContent = '';
            else {
                sessionStorage.setItem('balance-stamp', stamp);
                window.location.reload();
            }
        }).catch(() => {
            refresh.textContent = 'The network is not answering, so these are your last known balances.';
        });
    }
})();
