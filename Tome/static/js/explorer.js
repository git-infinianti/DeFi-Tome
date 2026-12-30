// Names while someone types, pages that keep themselves up to date, and the numbers behind the charts.
(() => {
    // ---------- Asset names in the search box ----------

    document.querySelectorAll('.explorer-search').forEach(form => {
        const input = form.querySelector('input[type="search"]');
        const list = form.querySelector('.explorer-names');
        let timer = 0;
        let asked = '';
        const close = () => { list.hidden = true; };
        input.addEventListener('input', () => {
            clearTimeout(timer);
            const text = input.value.trim();
            asked = text;
            // Long texts are addresses and transaction IDs.
            if (text.length < 2 || text.length > 32 || /^\d+$/.test(text)) return close();
            timer = setTimeout(async () => {
                try {
                    const query = new URLSearchParams(new FormData(form));
                    query.set('q', text);
                    const answer = await fetch(`${form.dataset.suggest}?${query}`);
                    const {names} = await answer.json();
                    if (asked !== text) return;
                    list.replaceChildren(...names.map(name => {
                        const link = document.createElement('a');
                        link.textContent = name;
                        const target = new URLSearchParams(query);
                        target.delete('q');
                        target.set('search', name);
                        link.href = `${form.action}?${target}`;
                        const item = document.createElement('li');
                        item.append(link);
                        return item;
                    }));
                    list.hidden = !names.length;
                } catch {
                    close();
                }
            }, 200);
        });
        form.addEventListener('keydown', event => {
            if (event.key === 'Escape') return close();
            if (list.hidden || (event.key !== 'ArrowDown' && event.key !== 'ArrowUp')) return;
            const stops = [input, ...list.querySelectorAll('a')];
            const next = stops.indexOf(document.activeElement) + (event.key === 'ArrowDown' ? 1 : -1);
            event.preventDefault();
            stops[(next + stops.length) % stops.length].focus();
        });
        document.addEventListener('click', event => { if (!form.contains(event.target)) close(); });
    });

    // ---------- Parts that stay up to date ----------

    // <div id="..." data-live="20"> is fetched again every 20 seconds while the page is in sight.
    document.querySelectorAll('[data-live]').forEach(part => {
        const {id} = part;
        const again = async () => {
            const now = document.getElementById(id);
            const seconds = Number(now?.dataset.live);
            if (!seconds) return;
            // Not while something inside is being read or used.
            const busy = document.hidden || now.contains(document.activeElement) || now.querySelector('details[open]')
                || !getSelection().isCollapsed;
            if (!busy) {
                try {
                    const answer = await fetch(location.href);
                    if (answer.ok) {
                        const fresh = new DOMParser().parseFromString(await answer.text(), 'text/html').getElementById(id);
                        if (fresh) now.replaceWith(document.adoptNode(fresh));
                    }
                } catch { /* The next round tries again. */ }
            }
            setTimeout(again, seconds * 1000);
        };
        setTimeout(again, Number(part.dataset.live) * 1000);
    });

    // ---------- Charts ----------

    document.querySelectorAll('.chart').forEach(chart => {
        const tip = chart.querySelector('.chart-tip');
        const before = tip.textContent;
        const show = event => {
            const column = event.target.closest('g[data-tip]');
            tip.textContent = column ? column.dataset.tip : before;
        };
        chart.addEventListener('pointerover', show);
        chart.addEventListener('focusin', show);
        chart.addEventListener('click', show);
        chart.addEventListener('pointerleave', () => { tip.textContent = before; });
    });
})();
