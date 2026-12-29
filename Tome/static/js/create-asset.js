// The step-by-step form that creates a coin or item. It shows one question at a time
// and leaves out the ones that do not apply to the chosen kind.
(() => {
    const form = document.getElementById('asset-form');
    if (!form) return;
    const byId = id => document.getElementById(id);
    const steps = [...form.querySelectorAll('[data-step]')];
    const kindInputs = [...form.querySelectorAll('[name="asset_kind"]')];
    const parentInputs = [...form.querySelectorAll('[name="parent_asset"]')];
    const nameInput = byId('asset_name');
    const quantity = byId('quantity');
    const units = byId('units');
    const verifier = byId('verifier_string');
    const back = byId('back');
    const next = byId('next');
    const finalButtons = [...form.querySelectorAll('[data-final]')];
    const tooLittle = byId('too-little');
    const cid = byId('ipfs_hash');
    const detailsFields = byId('details-fields');
    let current = 'kind';
    let uploading = false;

    const kind = () => kindInputs.find(input => input.checked);
    const isKind = value => kind()?.value === value;
    const isUnder = (input, need) => {
        const group = input.closest('.pick').dataset.group;
        return need === 'any' ? group === 'main' || group === 'sub' : group === need;
    };
    const parentChoices = () => parentInputs.filter(input => isUnder(input, kind().dataset.parent));
    const parent = () => (kind().dataset.parent ? parentChoices().find(input => input.checked && !input.disabled) : null);

    function applies(step) {
        const chosen = kind();
        if (!chosen) return step === 'kind';
        if (step === 'parent') return Boolean(chosen.dataset.parent);
        // A coin with a holder rule takes the name of the asset it goes with.
        if (step === 'name') return !isKind('restricted');
        if (step === 'amount') return 'supply' in chosen.dataset;
        return true;
    }

    // ---------- Name ----------

    const nameBefore = () => {
        const chosen = kind();
        if (isKind('restricted')) return '$';
        return (parent()?.value || '') + chosen.dataset.before;
    };
    const statusLine = () => byId(applies('name') ? 'name-status' : 'parent-status');
    let nameCheck = {key: '', promise: Promise.resolve({state: ''})};
    let nameTimer;

    function showName(answer) {
        const line = statusLine();
        line.dataset.state = answer.state;
        line.textContent = answer.message || '';
    }

    // Asks the site whether the name is allowed and free. The same question is asked only once.
    function checkName() {
        const query = new URLSearchParams({
            asset_kind: kind().value, parent_asset: parent()?.value || '',
            asset_name: applies('name') ? nameInput.value : '',
        });
        const key = query.toString();
        if (nameCheck.key !== key) {
            const promise = fetch(`${form.dataset.checkUrl}?${key}`, {headers: {Accept: 'application/json'}})
                .then(response => {
                    if (!response.ok || response.redirected) throw new Error();
                    return response.json();
                })
                .catch(() => {
                    nameCheck.key = '';
                    return {state: 'unknown', message: "This name can't be checked right now."};
                });
            nameCheck = {key, promise};
        }
        const asked = nameCheck;
        return asked.promise.then(answer => {
            if (asked === nameCheck) showName(answer);
            return answer;
        });
    }

    nameInput.addEventListener('input', () => {
        if (!isKind('unique')) {
            const caret = nameInput.selectionStart;
            nameInput.value = nameInput.value.toUpperCase();
            nameInput.setSelectionRange(caret, caret);
        }
        clearTimeout(nameTimer);
        // An answer still on its way is about the older text.
        nameCheck = {key: '', promise: nameCheck.promise};
        showName({state: '', message: nameInput.value ? `It will be called ${nameBefore()}${nameInput.value}` : ''});
        if (nameInput.value) nameTimer = setTimeout(checkName, 400);
    });

    // ---------- Showing the right parts ----------

    function filterParents() {
        const search = byId('parent-search').value.trim().toUpperCase();
        const choices = parentChoices();
        parentInputs.forEach(input => {
            input.closest('.pick').hidden = !choices.includes(input) || !input.value.includes(search);
        });
        byId('parent-search-box').hidden = choices.length < 7;
        const isLabel = kind().dataset.parent === 'label';
        byId('parent-title').textContent = isKind('restricted') ? 'Which of your assets gets the rule?'
            : isLabel ? 'Which of your labels does it go under?' : 'Which of your assets does it go under?';
        byId('parent-note').hidden = !choices.length;
        byId('no-parents').hidden = choices.length > 0;
        byId('no-parents-text').textContent = isLabel
            ? "You don't own a label yet. Make one first, then come back to add more under it."
            : "You don't own a main asset yet. Make one first, then come back to add more under it.";
        byId('make-parent').textContent = isLabel ? 'Make a label' : 'Make a main asset';
    }

    function updateKind() {
        const chosen = kind();
        if (!chosen) return;
        filterParents();
        // With only one possible asset there is nothing to choose.
        const usable = parentChoices().filter(input => !input.disabled);
        if (!parent() && usable.length === 1) usable[0].checked = true;
        form.querySelectorAll('[data-only="units"]').forEach(part => { part.hidden = !('units' in chosen.dataset); });
        form.querySelector('[data-only="rule"]').hidden = !isKind('restricted');
        byId('amount-note').textContent = Number(chosen.dataset.max) <= 10
            ? `All of them go to your wallet. Evrmore allows up to ${chosen.dataset.max}.` : 'All of them go to your wallet.';
        nameInput.placeholder = chosen.dataset.example.split(chosen.dataset.before || '\0').pop();
        if (tooLittle) {
            // The network fee comes on top, so exactly the cost is not enough.
            tooLittle.hidden = Number(tooLittle.dataset.balance) > Number(chosen.dataset.cost);
            byId('needed-evr').textContent = chosen.dataset.cost;
        }
        updateUnits();
    }

    function updateUnits() {
        const places = 'units' in (kind()?.dataset || {}) ? Number(units.value) : 0;
        quantity.step = quantity.min = places ? (1 / 10 ** places).toFixed(places) : '1';
        quantity.max = kind()?.dataset.max || '';
        quantity.inputMode = places ? 'decimal' : 'numeric';
    }

    function amountProblem() {
        updateUnits();
        if (quantity.validity.badInput || !quantity.value || Number(quantity.value) <= 0) return 'Type how many you want, such as 100.';
        if (quantity.validity.rangeOverflow) return `The most you can make is ${Number(quantity.max).toLocaleString()}.`;
        const decimals = (quantity.value.split('.')[1] || '').replace(/0+$/, '').length;
        const allowed = quantity.step === '1' ? 0 : Number(units.value);
        if (decimals > allowed) {
            return allowed ? `Use at most ${allowed} decimal place${allowed === 1 ? '' : 's'}, or allow smaller parts below.`
                : 'units' in kind().dataset ? 'Use a whole number, or allow smaller parts below.' : 'Use a whole number.';
        }
        return '';
    }

    const holderRule = () => form.querySelector('[name="holder_rule"]:checked').value;
    function updateRule() {
        const byLabels = holderRule() === 'labels';
        byId('rule-labels').hidden = !byLabels;
        if (!byLabels) verifier.value = 'true';
        else if (verifier.value === 'true') verifier.value = '';
        updateLabels();
    }
    function updateLabels() {
        const used = verifier.value.split(/[^A-Z0-9._#/]+/i);
        form.querySelectorAll('[data-label]:is(button)').forEach(button => {
            const isUsed = used.includes(button.dataset.label);
            button.classList.toggle('active', isUsed);
            button.setAttribute('aria-pressed', isUsed);
        });
    }
    form.querySelectorAll('button[data-label]').forEach(button => button.addEventListener('click', () => {
        const label = button.dataset.label;
        const parts = verifier.value.split('&').map(part => part.trim()).filter(Boolean);
        verifier.value = (parts.includes(label) ? parts.filter(part => part !== label) : [...parts, label]).join(' & ');
        updateLabels();
    }));

    const filledDetails = () => [...detailsFields.querySelectorAll('input:not([type="file"]), textarea')]
        .filter(field => (field.type === 'checkbox' ? field.checked : field.value.trim()));
    function detailsMode() {
        if (cid.value.trim()) return 'file';
        return !detailsFields.hidden && filledDetails().length ? 'write' : 'none';
    }

    function fillReview() {
        const chosen = kind();
        const name = isKind('restricted') ? `$${parent()?.value || ''}` : nameBefore() + nameInput.value.trim();
        byId('review-kind').textContent = chosen.dataset.label;
        byId('review-name').textContent = name;
        form.querySelector('[data-review="amount"]').hidden = !applies('amount');
        form.querySelector('[data-go="name"], [data-go="parent"]').dataset.go = applies('name') ? 'name' : 'parent';
        const parts = [quantity.value];
        if ('units' in chosen.dataset) {
            parts.push(units.selectedOptions[0].textContent.toLowerCase());
            parts.push(byId('reissuable').checked ? 'you can make more later' : 'no more can be made later');
        }
        if (isKind('restricted')) parts.push(holderRule() === 'labels' ? `holders need ${verifier.value}` : 'anyone can hold it');
        byId('review-amount').textContent = parts.join(', ');
        const mode = detailsMode();
        const written = filledDetails();
        const title = byId('id_details-name').value.trim();
        byId('review-details').textContent = mode === 'file' ? `The file ${cid.value.trim()}`
            : mode === 'none' ? "None. You can't add them on DeFi Tome later."
                : [title, byId('id_details-image_url').value ? 'with a picture' : 'no picture', `${written.length} detail${written.length === 1 ? '' : 's'} filled in`].filter(Boolean).join(', ');
        byId('review-cost').textContent = chosen.dataset.cost;
        byId('details_mode').value = mode;
    }

    // ---------- Moving between steps ----------

    function show(step, focus = true) {
        current = step;
        steps.forEach(section => { section.hidden = section.dataset.step !== step; });
        const path = steps.map(section => section.dataset.step).filter(applies);
        const position = path.indexOf(step) + 1;
        const hasKind = Boolean(kind());
        byId('step-count').textContent = hasKind ? `Step ${position} of ${path.length}` : 'Step 1';
        byId('step-progress').max = hasKind ? path.length : 6;
        byId('step-progress').value = position;
        back.hidden = position === 1;
        next.hidden = step === 'review';
        finalButtons.forEach(button => { button.hidden = step !== 'review'; });
        if (step === 'name') {
            byId('name-before').textContent = nameBefore();
            if (nameInput.value) checkName();
        }
        if (step === 'review') {
            fillReview();
            byId('review-status').textContent = '';
        }
        updateNext();
        if (!focus) return;
        form.scrollIntoView({block: 'start'});
        const section = steps.find(item => item.dataset.step === step);
        (step === 'name' ? nameInput : section.querySelector('h2')).focus({preventScroll: true});
    }

    function updateNext() {
        next.disabled = uploading || (current === 'kind' && !kind()) || (current === 'parent' && !parent());
        next.textContent = current === 'details' && detailsMode() === 'none' ? 'Skip this' : 'Next';
        finalButtons.forEach(button => { button.disabled = uploading; });
    }

    // Returns whether the answers of a step are good enough to go on.
    async function stepIsDone(step) {
        if (step === 'kind') return Boolean(kind());
        if (step === 'parent' && !parent()) return false;
        if (step === 'name' || (step === 'parent' && !applies('name'))) {
            clearTimeout(nameTimer);
            return (await checkName()).state !== 'problem';
        }
        if (step === 'amount') {
            const problem = amountProblem();
            byId('quantity-error').textContent = problem;
            if (problem) quantity.focus();
            else if (isKind('restricted') && !verifier.value.trim()) verifier.focus();
            return !problem && (!isKind('restricted') || Boolean(verifier.value.trim()));
        }
        return true;
    }

    async function goNext() {
        const from = current;
        next.disabled = true;
        const done = await stepIsDone(from);
        if (current !== from) return;
        updateNext();
        if (!done) return;
        const path = steps.map(section => section.dataset.step).filter(applies);
        show(path[path.indexOf(from) + 1]);
    }

    next.addEventListener('click', goNext);
    back.addEventListener('click', () => {
        const path = steps.map(section => section.dataset.step).filter(applies);
        show(path[path.indexOf(current) - 1]);
    });
    form.querySelectorAll('[data-go]').forEach(button => button.addEventListener('click', () => show(button.dataset.go)));
    byId('make-parent').addEventListener('click', () => {
        const wanted = kind().dataset.parent === 'label' ? 'qualifier' : 'main';
        kindInputs.find(input => input.value === wanted).checked = true;
        updateKind();
        show('name');
    });

    // Return on a phone keyboard means "next", never "create".
    form.addEventListener('keydown', event => {
        if (event.key !== 'Enter' || !event.target.matches('input')) return;
        event.preventDefault();
        if (!next.hidden && !next.disabled) goNext();
    });

    // Going back can leave an earlier answer that no longer fits, so all are looked at again.
    let isChecked = false;
    form.addEventListener('submit', async event => {
        if (isChecked) return;
        event.preventDefault();
        const button = event.submitter;
        if (!button || uploading) return;
        finalButtons.forEach(item => { item.disabled = true; });
        for (const step of steps.map(section => section.dataset.step).filter(applies)) {
            if (!await stepIsDone(step)) {
                show(step);
                return;
            }
        }
        // The browser ignores a second submission while it is still handling this one.
        await new Promise(resolve => { setTimeout(resolve); });
        fillReview();
        updateNext();
        isChecked = true;
        form.requestSubmit(button);
        finalButtons.forEach(item => { item.disabled = true; });
        byId('review-status').textContent = 'One moment...';
    });
    // The browser's Back button can bring this page back as it was left.
    window.addEventListener('pageshow', event => {
        if (!event.persisted) return;
        isChecked = false;
        byId('review-status').textContent = '';
        updateNext();
    });

    kindInputs.forEach(input => input.addEventListener('change', () => {
        updateKind();
        updateNext();
        byId('step-count').textContent = `Step 1 of ${steps.filter(section => applies(section.dataset.step)).length}`;
    }));
    parentInputs.forEach(input => input.addEventListener('change', () => {
        updateNext();
        if (!applies('name')) checkName();
        else byId('parent-status').textContent = '';
    }));
    byId('parent-search').addEventListener('input', filterParents);
    units.addEventListener('change', () => { byId('quantity-error').textContent = amountProblem(); });
    quantity.addEventListener('input', () => { byId('quantity-error').textContent = ''; });
    form.querySelectorAll('[name="holder_rule"]').forEach(input => input.addEventListener('change', updateRule));
    verifier.addEventListener('input', updateLabels);
    detailsFields.addEventListener('input', updateNext);
    cid.addEventListener('input', updateNext);

    // ---------- Picture ----------

    const imageFile = byId('image-file');
    const imageStatus = byId('image-status');
    const icon = byId('id_details-icon');
    const iconPreview = byId('icon-preview');

    function showIcon() {
        iconPreview.hidden = !icon.value;
        if (icon.value) iconPreview.src = `data:image/png;base64,${icon.value}`;
    }
    icon.addEventListener('input', showIcon);

    // The Evrmore format wants a 32x32 PNG, so the chosen image is fitted into one.
    async function makeIcon(file) {
        const image = await createImageBitmap(file);
        const canvas = document.createElement('canvas');
        canvas.width = canvas.height = 32;
        const scale = 32 / Math.max(image.width, image.height);
        const width = image.width * scale;
        const height = image.height * scale;
        const context = canvas.getContext('2d');
        context.imageSmoothingQuality = 'high';
        context.drawImage(image, (32 - width) / 2, (32 - height) / 2, width, height);
        return canvas.toDataURL('image/png').split(',')[1];
    }

    // Uploaded right away, because the password question after this form can't carry a file along.
    imageFile.addEventListener('change', async () => {
        const file = imageFile.files[0];
        if (!file) return;
        uploading = true;
        updateNext();
        imageStatus.textContent = 'Storing the picture...';
        try {
            const body = new FormData();
            body.append('file', file);
            const response = await fetch(form.dataset.uploadUrl, {
                method: 'POST', body,
                headers: {'X-CSRFToken': form.querySelector('[name="csrfmiddlewaretoken"]').value},
            });
            const answer = await response.json();
            if (!response.ok) throw new Error(answer.error);
            byId('id_details-image_url').value = answer.url;
            imageStatus.textContent = 'Picture stored.';
            icon.value = await makeIcon(file);
            showIcon();
        } catch (error) {
            imageStatus.textContent = `Something went wrong with this picture: ${error.message}`;
        } finally {
            imageFile.value = '';
            uploading = false;
            updateNext();
        }
    });

    // ---------- Start ----------

    showIcon();
    updateRule();
    updateKind();
    if (kind()?.closest('details')) kind().closest('details').open = true;
    if (form.querySelector('.field-error:not(:empty):not([id])')) show('details', false);
    else if ('return' in form.dataset && kind()) show('review', false);
    // A link from the wallet already says what it goes under.
    else if (kind() && parent()) show(applies('name') ? 'name' : 'parent', false);
    else show('kind', false);
})();
