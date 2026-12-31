// The wharf of a town: "All" fills in what there is, an amount that is too much is said at once, and the page looks again
// while something is on its way. Every form works without it, and the site checks every amount again.
(() => {
    const root = document.querySelector('[data-wharf]');
    if (!root) return;
    let touched = false;

    root.querySelectorAll('form[data-most]').forEach((form) => {
        const input = form.elements.amount;
        const note = form.querySelector('[data-note]');
        const check = () => {
            const most = form.dataset.most;
            note.textContent = most !== '' && Number(input.value) > Number(most) ? form.dataset.short : '';
        };
        form.querySelector('[data-all]')?.addEventListener('click', () => {
            input.value = form.dataset.most;
            touched = true;
            check();
        });
        input.addEventListener('input', () => { touched = true; check(); });
    });

    // The network adds a block about once a minute.
    if (root.dataset.wharf === 'waiting') {
        setInterval(() => { if (!touched && !document.hidden) location.reload(); }, 25000);
    }
})();
