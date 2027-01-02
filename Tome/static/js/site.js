// Small helpers every page shares: tappable choices, copy buttons and fresh balances.
(() => {
    const SHOWN_AT_FIRST = 6;

    const element = (tag, options = {}, ...children) => {
        const made = Object.assign(document.createElement(tag), options);
        made.append(...children);
        return made;
    };

    // ---------- Names of assets ----------
    //
    // TOME0808/SUB is shown as SUB, with a small mark that says what kind it is. The same rules as
    // in Wallet/asset_display.py, for what is drawn here.

    function readName(full) {
        const isControl = full.endsWith('!');
        const parts = full.replace(/!$/, '').split('/');
        const last = parts.pop().replace(/^[$#]/, '');
        const [, above, sign, tag] = last.match(/^([^#~]+)([#~])(.+)$/) || [];
        const kind = full.toUpperCase() === 'EVR' ? '' : isControl ? 'Control' : full.startsWith('$') ? 'Members-only'
            : full.startsWith('#') ? (parts.length ? 'Sub badge' : 'Badge')
                : full.includes('~') ? 'Channel' : sign ? 'Unique' : parts.length ? 'Sub' : 'Main';
        const name = !sign ? last : /\p{L}/u.test(tag) ? tag : `${above} #${tag}`;
        const under = [...parts, ...(sign ? [above] : [])].map(part => part.replace(/^[$#]/, '')).join(' › ');
        return {name, kind, under};
    }

    // Two assets can have the same short name. Where both are on one page, each also says what it
    // belongs to. full: every name that is shown together.
    function sameNames(full) {
        const seen = new Map();
        for (const each of new Set(full)) {
            const {name} = readName(each);
            seen.set(name, (seen.get(name) || 0) + 1);
        }
        return each => seen.get(readName(each).name) > 1 && readName(each).under ? `in ${readName(each).under}` : '';
    }

    function tellApart() {
        // One note for a name or a pair. When the two sides differ, it says which side is which.
        const note = (names, where) => {
            const found = names.filter(where);
            const places = new Set(found.map(where));
            if (places.size < 2) return [...places].join('');
            return found.map(name => `${readName(name).name} ${where(name)}`).join(', ');
        };
        const shown = [...document.querySelectorAll('.asset-name[data-asset]')];
        const where = sameNames(shown.map(one => one.dataset.asset));
        for (const start of new Set(shown.map(one => one.closest('.asset-pair') || one))) {
            const names = start.matches('.asset-name') ? [start] : [...start.querySelectorAll('.asset-name[data-asset]')];
            const text = note(names.map(one => one.dataset.asset), where);
            if (start.dataset.told || !text) continue;
            start.dataset.told = 'yes';
            const after = start.nextElementSibling?.matches('.asset-mark') ? start.nextElementSibling : start;
            after.after(' ', element('small', {className: 'asset-under', textContent: text}));
        }
        for (const list of document.querySelectorAll('select:has(option[data-asset])')) {
            const options = [...list.querySelectorAll('option[data-asset]')];
            const whereIn = sameNames(options.flatMap(option => option.dataset.asset.split(' ')));
            for (const option of options) {
                const text = option.dataset.told ? '' : note(option.dataset.asset.split(' '), whereIn);
                if (!text) continue;
                option.dataset.told = 'yes';
                option.textContent = `${option.textContent.trim()} (${text})`;
            }
        }
    }

    // For pages that draw their own lists: safe HTML, the same as the asset_label filter gives.
    window.assetLabel = full => {
        const {name, kind} = readName(full);
        const label = element('span', {className: 'asset-name', title: full, textContent: name});
        label.dataset.asset = full;
        return label.outerHTML + (kind ? ` <span class="asset-mark">${kind}</span>` : '');
    };

    tellApart();
    // Some pages bring in fresh parts by themselves.
    let isTelling = 0;
    new MutationObserver(changes => {
        const hasNames = changes.some(change => [...change.addedNodes].some(node => node.querySelector?.('.asset-name') || node.matches?.('.asset-name')));
        if (!hasNames) return;
        cancelAnimationFrame(isTelling);
        isTelling = requestAnimationFrame(tellApart);
    }).observe(document.body, {childList: true, subtree: true});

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

        function card(value, title, note, checked, kind) {
            const radio = element('input', {type: 'radio', name: groupName, checked});
            // Belongs to no form, so it is never submitted. The real field is.
            radio.setAttribute('form', '');
            radio.addEventListener('change', () => choose(value));
            const text = element('span', {className: 'pick-text'}, element('strong', {textContent: title}));
            if (kind) text.firstChild.append(' ', element('span', {className: 'asset-mark', textContent: kind}));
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
            const where = sameNames(all.map(option => option.value));
            const cards = visible.map(option => {
                const {name, kind} = readName(option.value);
                const balance = option.dataset.balance;
                const held = balance === undefined ? '' : `You have ${Number(balance).toLocaleString(undefined, {maximumFractionDigits: 8})}`;
                const made = card(
                    option.value, name, [where(option.value), held].filter(Boolean).join('. ').replace(/^in/, 'In'),
                    !typesOther && option.value === field.value, kind,
                );
                made.title = option.title || option.value;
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

    // ---------- Items someone created ----------

    // <section data-issuance-states="url"> asks the site's node where each creation stands, and
    // writes it into the [data-issuance-state="txid"] beside it.
    const issuances = document.querySelector('[data-issuance-states]');
    if (issuances) {
        const cells = [...issuances.querySelectorAll('[data-issuance-state]')];
        fetch(issuances.dataset.issuanceStates, {headers: {Accept: 'application/json'}, redirect: 'error'}).then(response => {
            if (!response.ok) throw new Error();
            return response.json();
        }).then(states => {
            for (const cell of cells) {
                const found = states[cell.dataset.issuanceState];
                if (!found) continue;
                cell.textContent = found.text;
                cell.title = found.hint || '';
                cell.classList.add(found.state);
            }
        }).catch(() => {
            for (const cell of cells) {
                cell.textContent = "Can't check right now";
                cell.classList.add('unknown');
            }
        });
    }

    // ---------- Balances ----------

    // <p data-refresh-balances="url"> asks the node what the wallet holds.
    // With private chain notifications enabled, poll only a tiny local tip
    // revision while visible, then use the same authoritative balance sync.
    const refresh = document.querySelector('[data-refresh-balances]');
    if (refresh) {
        const token = document.querySelector('[name="csrfmiddlewaretoken"]')?.value || '';
        const network = document.documentElement.dataset.network;
        let touched = false, stopped = false, lastSync = 0, revision = null;
        document.addEventListener('input', () => { touched = true; }, {once: true});

        function changedNetwork() {
            stopped = true;
            refresh.textContent = 'The site changed network. Reload this page before continuing.';
        }

        async function updateBalances() {
            if (stopped || document.hidden) return;
            lastSync = Date.now();
            refresh.textContent = 'Checking for changes...';
            try {
                const response = await fetch(refresh.dataset.refreshBalances, {
                    method: 'POST',
                    headers: {'X-CSRFToken': token, Accept: 'application/json'},
                    body: new URLSearchParams({page_network: network || ''}),
                });
                if (response.status === 409) {
                    changedNetwork();
                    return;
                }
                if (!response.ok) throw new Error();
                const {stamp} = await response.json();
                if (stamp === refresh.dataset.stamp) refresh.textContent = 'Up to date.';
                else if (touched) refresh.textContent = 'Your balance has changed. Reload the page to see it.';
                // Once for each new balance on this network, so a page can never keep reloading.
                else if (sessionStorage.getItem('balance-stamp-' + network) === stamp) refresh.textContent = '';
                else {
                    sessionStorage.setItem('balance-stamp-' + network, stamp);
                    stopped = true;
                    window.location.reload();
                }
            } catch {
                refresh.textContent = 'The network is not answering, so these are your last known balances.';
            }
        }

        if (!refresh.dataset.balanceEvents) {
            // Unchanged default: one RPC-backed check when the page opens.
            if (document.hidden) {
                const deferred = () => {
                    if (!document.hidden) {
                        document.removeEventListener('visibilitychange', deferred);
                        updateBalances();
                    }
                };
                document.addEventListener('visibilitychange', deferred);
            } else updateBalances();
        } else {
            const POLL_MS = 15000, FALLBACK_MS = 120000;
            async function lookForEvent() {
                if (stopped) return;
                if (!document.hidden) {
                    let changed = false;
                    try {
                        const response = await fetch(refresh.dataset.balanceEvents, {
                            headers: {Accept: 'application/json'}, cache: 'no-store',
                        });
                        if (!response.ok) throw new Error();
                        const event = await response.json();
                        if (event.network !== network) {
                            changedNetwork();
                            return;
                        }
                        if (!event.enabled) {
                            if (!lastSync) await updateBalances();
                            return;
                        }
                        changed = event.revision != null && event.revision !== revision;
                        revision = event.revision;
                    } catch {
                        // The subscriber/status file is optional; ordinary RPC still works.
                    }
                    if (changed || Date.now() - lastSync >= FALLBACK_MS) await updateBalances();
                }
                // A single timer after the request finishes, never overlapping RPC calls.
                if (!stopped) window.setTimeout(lookForEvent, POLL_MS);
            }
            lookForEvent();
        }
    }
})();
