// The slot machines. The reels turn past their real symbols, in their real order, and stop where the site said.
Lucky.define(['lucky-lanterns', 'night-garden', 'tide-pool', 'starfall'], table => {
    const {el, sprite, motion, sound, rules, stage} = table;
    const ROWS = 3;
    const COLORS = ['#ffd36b', '#ff8fb8', '#6fe0d0', '#b79bff', '#ff9d5c', '#a6e36f'];
    const PASSING = 14;
    const SPACE = 'http://www.w3.org/2000/svg';

    const symbol = letter => rules.symbols[letter];
    const cell = letter => el('div', {className: `cell${letter === 'W' ? ' is-wild' : ''}`}, sprite(rules.art[letter], 64));
    const at = (reel, place) => reel[(place % reel.length + reel.length) % reel.length];

    const sign = el('p', {className: 'slots-sign'});
    const reels = rules.reels.map(() => el('div', {className: 'reel'}, el('div', {className: 'strip'})));
    const lines = document.createElementNS(SPACE, 'svg');
    lines.setAttribute('viewBox', `0 0 ${reels.length * 10} ${ROWS * 10}`);
    lines.setAttribute('class', 'slots-lines');
    lines.setAttribute('aria-hidden', 'true');
    const windows = el('div', {className: 'reels', role: 'img'}, ...reels, lines);
    windows.style.setProperty('--reels', reels.length);
    const machine = el('div', {className: 'slots'}, sign, windows);

    // Somewhere on the reels, until the first round.
    let shown = rules.reels.map((reel, number) => [0, 1, 2].map(row => at(reel, number * 7 + 3 + row)));

    const usual = () => (rules.lines?.length ? `${rules.lines.length} lines` : 'No lines, neighbours count');

    function drawLine(line, count, color) {
        const path = document.createElementNS(SPACE, 'polyline');
        path.setAttribute('points', line.slice(0, count).map((row, reel) => `${reel * 10 + 5},${row * 10 + 5}`).join(' '));
        path.setAttribute('stroke', color);
        lines.append(path);
    }

    function put(grid) {
        shown = grid;
        lines.replaceChildren();
        windows.classList.remove('has-wins');
        reels.forEach((reel, number) => {
            reel.classList.remove('is-turning');
            reel.firstChild.replaceChildren(...grid[number].map(cell));
        });
        windows.setAttribute('aria-label', grid.map((column, number) => `Reel ${number + 1}: ${column.map(letter => symbol(letter).name).join(', ')}`).join('. '));
    }

    // Light up what won. only: the number of one win, or nothing for all of them.
    function light(spin, only) {
        const wins = only === undefined ? spin.wins : [spin.wins[only]];
        const cells = wins.flatMap(win => win.cells);
        const pays = scatterPays(spin);
        if (pays && only === undefined) spin.grid.forEach((column, reel) => column.forEach((letter, row) => { if (letter === 'S') cells.push([reel, row]); }));
        lines.replaceChildren();
        windows.classList.toggle('has-wins', cells.length > 0);
        reels.forEach((reel, number) => [...reel.firstChild.children].forEach((one, row) => {
            one.classList.toggle('is-lit', cells.some(([x, y]) => x === number && y === row));
        }));
        if (rules.lines?.length) wins.forEach(win => drawLine(rules.lines[win.line - 1], win.count, COLORS[spin.wins.indexOf(win) % COLORS.length]));
    }

    const scatterPays = spin => rules.scatter_pays?.[spin.scatters] || 0;
    const total = spin => spin.wins.reduce((sum, win) => sum + win.pays, 0) + scatterPays(spin) * spin.times;

    async function turn(spin, length, between) {
        const {grid, stops} = spin;
        sign.textContent = spin.label;
        put(grid);
        await Promise.all(reels.map(async (reel, number) => {
            const strip = reel.firstChild;
            const passing = Array.from({length: PASSING}, (_none, place) => cell(at(rules.reels[number], stops[number] + ROWS + place)));
            strip.append(...passing);
            await motion.run(strip, [
                {transform: `translateY(${-100 * PASSING / (PASSING + ROWS)}%)`}, {transform: 'none'},
            ], {duration: length + number * between, easing: 'cubic-bezier(0.3, 0.6, 0.35, 1)'});
            passing.forEach(one => one.remove());
            if (!motion.isOff) sound.tick();
        }));
        light(spin);
        if (spin.wins.length && spin.boost > 1) sign.textContent = `Wins of this spin count ${spin.boost} times`;
    }

    function spinsOf({view}) {
        const count = view.free.length;
        return [
            {...view, times: 1, name: 'First spin', label: usual()},
            ...view.free.map((spin, place) => ({
                ...spin, times: rules.free_times, name: `Free ${place + 1}`, label: `Free spin ${place + 1} of ${count}, wins count ${rules.free_times} times`,
            })),
        ];
    }

    function winList(spin) {
        const rows = spin.wins.map((win, place) => {
            const button = el('button', {type: 'button', className: 'slots-win'},
                sprite(rules.art[win.symbol], 32),
                el('span', {textContent: `${win.count} × ${symbol(win.symbol).name}, ${win.line ? `line ${win.line}` : `${win.ways} ${win.ways === 1 ? 'way' : 'ways'}`}`}),
                el('strong', {textContent: table.money(win.pays)}));
            button.addEventListener('click', () => {
                const isOn = button.getAttribute('aria-pressed') !== 'true';
                list.querySelectorAll('button').forEach(one => one.setAttribute('aria-pressed', 'false'));
                button.setAttribute('aria-pressed', String(isOn));
                light(spin, isOn ? place : undefined);
            });
            button.setAttribute('aria-pressed', 'false');
            return el('li', {}, button);
        });
        if (scatterPays(spin)) {
            rows.push(el('li', {}, el('span', {className: 'slots-win'}, sprite(rules.art.S, 32),
                el('span', {textContent: `${spin.scatters} × ${symbol('S').name}, anywhere`}), el('strong', {textContent: table.money(scatterPays(spin) * spin.times)}))));
        }
        const list = el('ul', {className: 'slots-wins'}, ...rows);
        return rows.length ? list : el('p', {className: 'lucky-note', textContent: 'Nothing on this spin.'});
    }

    function details(round) {
        const spins = spinsOf(round);
        const box = el('div', {});
        if (round.view.is_capped) box.append(el('p', {className: 'lucky-note', textContent: `This round reached the most it can pay, ${rules.most_paid} times the bet.`}));
        if (spins.length === 1) {
            if (spins[0].wins.length || scatterPays(spins[0])) box.append(winList(spins[0]));
            return box.childNodes.length ? box : null;
        }
        const list = el('div', {});
        const show = place => {
            put(spins[place].grid);
            sign.textContent = spins[place].label;
            light(spins[place]);
            list.replaceChildren(winList(spins[place]));
            tabs.querySelectorAll('button').forEach((one, number) => one.setAttribute('aria-pressed', String(number === place)));
        };
        const tabs = el('div', {className: 'slots-spins', role: 'group', 'aria-label': 'Look at each spin again'}, ...spins.map((spin, place) => {
            const button = el('button', {type: 'button', 'aria-pressed': false}, spin.name, el('strong', {textContent: total(spin) ? table.money(total(spin)) : '0'}));
            button.addEventListener('click', () => { if (!table.isBusy()) show(place); });
            return button;
        }));
        box.append(tabs, list);
        show(spins.length - 1);
        return box;
    }

    // Pictures next to the names in the table of what pays, and a small drawing of every line.
    function decorate() {
        const box = document.querySelector('.lucky-fold');
        const letters = Object.fromEntries(Object.entries(rules.symbols).map(([letter, {name}]) => [name, letter]));
        box?.querySelectorAll('tbody td:first-child').forEach(one => {
            const letter = letters[one.textContent];
            if (letter) one.prepend(sprite(rules.art[letter], 32), ' ');
        });
        if (!rules.lines?.length || !box) return;
        box.querySelector('div').append(el('h3', {textContent: 'The lines'}), el('ol', {className: 'slots-line-list'}, ...rules.lines.map((line, number) => {
            const drawing = document.createElementNS(SPACE, 'svg');
            drawing.setAttribute('viewBox', `0 0 ${line.length * 10} 30`);
            drawing.setAttribute('role', 'img');
            drawing.setAttribute('aria-label', `Line ${number + 1}: ${line.map(row => ['top', 'middle', 'bottom'][row]).join(', ')}`);
            line.forEach((lit, reel) => [0, 1, 2].forEach(row => {
                const box = document.createElementNS(SPACE, 'rect');
                Object.entries({x: reel * 10 + 1, y: row * 10 + 1, width: 8, height: 8, class: row === lit ? 'is-on' : ''}).forEach(pair => box.setAttribute(...pair));
                drawing.append(box);
            }));
            return el('li', {}, drawing, el('span', {textContent: String(number + 1), 'aria-hidden': 'true'}));
        })));
    }
    decorate();

    return {
        startLabel: 'Spin',
        idle() {
            if (!machine.isConnected) stage.replaceChildren(machine);
            sign.textContent = usual();
            put(shown);
        },
        pending() {
            if (motion.isOff) return;
            reels.forEach((reel, number) => {
                const letters = Array.from({length: PASSING}, (_none, place) => at(rules.reels[number], place));
                reel.firstChild.replaceChildren(...[...letters, ...letters.slice(0, ROWS)].map(cell));
                reel.classList.add('is-turning');
            });
        },
        async show(round, isNew) {
            if (!machine.isConnected) stage.replaceChildren(machine);
            const spins = spinsOf(round);
            if (!isNew || motion.isOff) {
                put(spins[0].grid);
                light(spins[0]);
                sign.textContent = spins[0].label;
                return;
            }
            await turn(spins[0], 550, 170);
            if (spins.length === 1) return;
            table.offer('Show all free spins', motion.skip);
            await motion.wait(900);
            for (const spin of spins.slice(1)) {
                await turn(spin, 300, 40);
                await motion.wait(total(spin) ? 400 : 80);
            }
        },
        verdict: ({view}) => (view.free.length ? `${view.scatters} × ${symbol('S').name} gave you ${view.free.length} free spins.` : ''),
        details,
    };
});
