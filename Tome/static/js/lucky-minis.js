// The small games: a wheel, a falling light, a scratch card and a field of thorns.
(() => {
    const SPACE = 'http://www.w3.org/2000/svg';

    function svg(tag, attributes = {}, ...children) {
        const made = document.createElementNS(SPACE, tag);
        Object.entries(attributes).forEach(([key, value]) => made.setAttribute(key, value));
        made.append(...children);
        return made;
    }
    const times = value => `${value.toLocaleString('en', {maximumFractionDigits: 2})}x`;
    // How bright a prize is drawn. One that pays less than the bet stays dim.
    const level = pays => (pays >= 10 ? 'top' : pays >= 3 ? 'high' : pays > 1 ? 'good' : pays > 0 ? 'low' : 'none');

    // ---------- Moon Wheel ----------

    Lucky.define(['wheel'], table => {
        const {el, sprite, motion, sound, rules, stage} = table;
        const point = (angle, radius) => [radius * Math.sin(angle), -radius * Math.cos(angle)].map(one => one.toFixed(2)).join(' ');
        let turned = 0;
        let disc = null;
        let drawn = '';

        function draw(name, wheel) {
            if (drawn === name && disc?.isConnected) return;
            drawn = name;
            const part = 2 * Math.PI / wheel.length;
            disc = svg('g', {class: 'wheel-disc'}, ...wheel.map((pays, place) => {
                const middle = place * part;
                const text = svg('text', {transform: `rotate(${middle * 180 / Math.PI}) translate(0 -80)`, 'text-anchor': 'middle'});
                text.textContent = pays ? times(pays) : '0';
                return svg('g', {class: `wheel-part is-${level(pays)}`, 'data-place': place},
                    svg('path', {d: `M0 0L${point(middle - part / 2, 96)}A96 96 0 0 1 ${point(middle + part / 2, 96)}Z`}), text);
            }));
            const lamps = Array.from({length: 24}, (_none, place) => {
                const [cx, cy] = point((place + 0.5) * part, 100.5).split(' ');
                return svg('circle', {cx, cy, r: 1.6, class: 'wheel-lamp'});
            });
            const picture = svg('svg', {viewBox: '-106 -112 212 218', class: 'wheel', role: 'img'},
                svg('circle', {r: 105, class: 'wheel-rim'}), disc, ...lamps,
                svg('circle', {r: 26, class: 'wheel-hub'}), svg('path', {d: 'M-9 -111H9L0 -90Z', class: 'wheel-pointer'}));
            turned = 0;
            stage.replaceChildren(el('div', {className: 'wheel-box'}, picture, el('span', {className: 'wheel-moon'}, sprite('lunquib', 64))));
        }

        const look = angle => { disc.style.transform = `rotate(${angle}deg)`; };

        function rest(view) {
            disc.querySelector('.is-hit')?.classList.remove('is-hit');
            stage.querySelector('.wheel').setAttribute('aria-label', view ? `The wheel stopped at ${times(view.wheel[view.place])}` : 'The wheel, with 24 places');
            if (!view) return;
            const hit = disc.querySelector(`[data-place="${view.place}"]`);
            hit.classList.add('is-hit');
            // On top of its neighbours, so that the whole edge can be seen.
            disc.append(hit);
        }

        return {
            startLabel: 'Spin the wheel',
            idle(choice) {
                draw(choice, rules.wheels[choice]);
                look(turned);
                rest(null);
            },
            async show({view}, isNew) {
                const name = Object.keys(rules.wheels).find(one => String(rules.wheels[one]) === String(view.wheel)) || 'other';
                draw(name, view.wheel);
                rest(null);
                const target = -view.place * 360 / view.wheel.length;
                const before = turned % 360;
                turned = target;
                look(target);
                if (isNew) {
                    [0, 0.12, 0.26, 0.42, 0.62, 0.88, 1.25].forEach(after => { if (!motion.isOff) sound.tone(620, 0.04, after); });
                    await motion.run(disc, [{transform: `rotate(${before - 1440 - (before - target > 0 ? 0 : 360)}deg)`}, {transform: `rotate(${target}deg)`}],
                        {duration: 1900, easing: 'cubic-bezier(0.15, 0.6, 0.2, 1)'});
                }
                rest(view);
            },
            verdict: ({view}) => `The wheel stopped at ${view.wheel[view.place] ? times(view.wheel[view.place]) : 'an empty place'}.`,
        };
    });

    // ---------- Light Drop ----------

    Lucky.define(['light-drop'], table => {
        const {el, sprite, motion, sound, rules, stage} = table;
        const WIDTH = rules.rows + 1;
        // Where the light is after so many steps, of which some went right. In places, from the left.
        const across = (row, rights) => (WIDTH - row) / 2 + rights;
        const HEIGHT = rules.rows + 1.4;
        let board = null;

        function draw(slots) {
            const pegs = [];
            for (let row = 0; row < rules.rows; row++) {
                for (let place = 0; place <= row; place++) {
                    const peg = el('i', {className: 'drop-peg', data: {peg: `${row}-${place}`}});
                    peg.style.left = `${across(row, place) / WIDTH * 100}%`;
                    peg.style.top = `${(row + 1) / HEIGHT * 100}%`;
                    pegs.push(peg);
                }
            }
            const light = sprite('light', 32);
            light.classList.add('drop-light');
            board = el('div', {className: 'drop', role: 'img', 'aria-label': 'Twelve rows of lanterns above 13 places'},
                el('div', {className: 'drop-field'}, ...pegs, light),
                el('div', {className: 'drop-slots'}, ...slots.map(pays => el('span', {className: `is-${level(pays)}`, textContent: pays >= 100 ? String(pays) : pays.toString().replace(/^0\./, '.')}))));
            stage.replaceChildren(board);
            place(0, 0);
        }

        const position = (row, rights) => ({left: `${across(row, rights) / WIDTH * 100}%`, top: `${(row + (row ? 0.62 : 0.3)) / HEIGHT * 100}%`});
        function place(row, rights) { Object.assign(board.querySelector('.drop-light').style, position(row, rights)); }

        return {
            startLabel: 'Let a light go',
            idle(choice) { draw(rules.slots[choice]); },
            async show({view}, isNew) {
                draw(view.slots);
                const light = board.querySelector('.drop-light');
                let rights = 0;
                for (const [row, step] of view.path.entries()) {
                    board.querySelector(`[data-peg="${row}-${rights}"]`).classList.add('is-lit');
                    const before = position(row, rights);
                    rights += step;
                    place(row + 1, rights);
                    if (isNew && !motion.isOff) {
                        sound.tone(380 + row * 30, 0.05);
                        await motion.run(light, [before, position(row + 1, rights)], {duration: 135, easing: 'ease-in'});
                    }
                }
                board.querySelectorAll('.drop-slots span')[view.slot].classList.add('is-hit');
                board.setAttribute('aria-label', `The light landed in place ${view.slot + 1} of 13, which pays ${times(view.slots[view.slot])}`);
            },
            verdict: ({view}) => `The light landed on ${times(view.slots[view.slot])}.`,
        };
    });

    // ---------- Garden Scratch ----------

    Lucky.define(['scratch'], table => {
        const {el, sprite, rules, stage, motion, sound} = table;
        const ART = {sun: 'sun_drop', moon: 'moon_drop'};
        const prizes = Object.fromEntries(rules.prizes.map(prize => [prize.symbol, prize]));

        const field = symbol => el('div', {className: 'scratch-field', data: {symbol}},
            symbol ? sprite(ART[symbol] || symbol, 64) : sprite('egg', 64), el('small', {textContent: symbol ? times(prizes[symbol].pays) : ''}));

        function draw(symbols) {
            const fields = el('div', {className: 'scratch-fields'}, ...symbols.map(field));
            const card = el('div', {className: 'scratch'}, el('p', {className: 'scratch-name', textContent: 'Three of the same win'}), fields);
            stage.replaceChildren(card);
            return fields;
        }

        // Silver over the fields, which a finger takes off. Resolves when enough of it is gone.
        function cover(fields) {
            const canvas = el('canvas', {className: 'scratch-cover'});
            const size = fields.getBoundingClientRect();
            const scale = Math.min(2, devicePixelRatio || 1);
            canvas.width = size.width * scale;
            canvas.height = size.height * scale;
            const paint = canvas.getContext('2d', {willReadFrequently: true});
            const block = canvas.width / 48;
            for (let y = 0; y * block < canvas.height; y++) {
                for (let x = 0; x < 48; x++) {
                    paint.fillStyle = ['#8d7fc0', '#9789c9', '#857ab6'][(x * 7 + y * 13 + (x * y) % 5) % 3];
                    paint.fillRect(Math.floor(x * block), Math.floor(y * block), Math.ceil(block), Math.ceil(block));
                }
            }
            paint.fillStyle = '#1d1535';
            paint.font = `600 ${canvas.width / 17}px "IBM Plex Sans", sans-serif`;
            paint.textAlign = 'center';
            paint.fillText('Scratch here', canvas.width / 2, canvas.height / 2);
            fields.append(canvas);
            return new Promise(resolve => {
                let last = null;
                let strokes = 0;
                const done = () => { canvas.remove(); resolve(); };
                const spot = event => {
                    const box = canvas.getBoundingClientRect();
                    return [(event.clientX - box.left) * canvas.width / box.width, (event.clientY - box.top) * canvas.height / box.height];
                };
                function isMostlyGone() {
                    const pixels = paint.getImageData(0, 0, canvas.width, canvas.height).data;
                    let gone = 0;
                    let seen = 0;
                    for (let place = 3; place < pixels.length; place += 4 * 97) { seen++; if (!pixels[place]) gone++; }
                    return gone > seen * 0.6;
                }
                function rub(event) {
                    const here = spot(event);
                    paint.globalCompositeOperation = 'destination-out';
                    paint.lineWidth = canvas.width / 7;
                    paint.lineCap = 'round';
                    paint.beginPath();
                    paint.moveTo(...(last || here));
                    paint.lineTo(...here);
                    paint.stroke();
                    last = here;
                    if (++strokes % 6 === 0) {
                        sound.tone(900 + strokes % 5 * 40, 0.03, 0, 0.015);
                        if (isMostlyGone()) done();
                    }
                }
                canvas.addEventListener('pointerdown', event => { canvas.setPointerCapture(event.pointerId); last = null; rub(event); });
                canvas.addEventListener('pointermove', event => { if (event.buttons || event.pointerType === 'touch') rub(event); });
                canvas.addEventListener('pointerup', () => { last = null; if (isMostlyGone()) done(); });
                table.offer('Show all', done);
            });
        }

        return {
            startLabel: 'Buy a card',
            idle() { draw(Array(9).fill('')).classList.add('is-blank'); },
            async show({view}, isNew) {
                const fields = draw(view.fields);
                if (isNew) await cover(fields);
                fields.querySelectorAll('.scratch-field').forEach(one => one.classList.toggle('is-lit', Boolean(view.won) && one.dataset.symbol === view.won));
                if (view.won) fields.classList.add('has-wins');
                if (isNew && !motion.isOff) await motion.wait(150);
            },
            verdict: ({view}) => (view.won ? `Three times ${prizes[view.won].name.toLowerCase()}.` : 'No three of the same.'),
        };
    });

    // ---------- Thorn Field ----------

    Lucky.define(['thorns'], table => {
        const {el, sprite, motion, sound, rules, stage} = table;
        const leaves = Array.from({length: rules.fields}, (_none, place) => {
            const button = el('button', {type: 'button', className: 'leaf'});
            button.addEventListener('click', () => {
                if (table.isBusy() || button.getAttribute('aria-disabled') === 'true') return;
                button.classList.add('is-asked');
                table.act(place);
            });
            return button;
        });
        const field = el('div', {className: 'thorns', role: 'group', 'aria-label': 'Field of 25 leaves'}, ...leaves);
        const facts = el('dl', {className: 'thorns-facts'});

        function put(place, what, isLast) {
            const button = leaves[place];
            const name = {leaf: 'closed', light: 'a light', thorn: 'a thorn'}[what];
            if (button.dataset.what !== what) button.replaceChildren(sprite(what, 32));
            button.dataset.what = what;
            button.className = `leaf is-${what}${isLast ? ' is-last' : ''}`;
            button.setAttribute('aria-label', `Leaf ${place + 1}, ${name}`);
        }

        function draw(view, isOpen) {
            if (!field.isConnected) stage.replaceChildren(facts, field);
            leaves.forEach((button, place) => {
                const what = view?.turned.includes(place) ? 'light' : view?.thorns.includes(place) || view?.hit === place ? 'thorn' : 'leaf';
                put(place, what, view && (view.hit === place || view.hit === null && view.turned.at(-1) === place));
                button.setAttribute('aria-disabled', String(!isOpen || what !== 'leaf'));
            });
            field.classList.toggle('is-open', Boolean(isOpen));
        }

        const fact = (label, text) => el('div', {}, el('dt', {textContent: label}), el('dd', {textContent: text}));

        return {
            startLabel: 'Plant the field',
            idle(choice) {
                draw(null, false);
                facts.replaceChildren(fact('Thorns', choice), fact('Leaves', String(rules.fields)));
            },
            async show(round, isNew) {
                const {view} = round;
                draw(view, !round.is_done);
                facts.replaceChildren(...(view.next !== null && !round.is_done ? [
                    fact('Stopping pays', view.turned.length ? table.money(view.now) : 'Not yet'), fact('One more light', table.money(view.next)),
                    fact('Chance of a light', `${Math.round(view.chance * 100)}%`),
                ] : [fact('Lights found', String(view.turned.length)), fact('Thorns', String(view.count))]));
                if (!isNew || motion.isOff) return;
                const last = view.hit ?? view.turned.at(-1);
                if (last === undefined) return;
                sound.tone(view.hit === null ? 500 + view.turned.length * 40 : 150, 0.12);
                await motion.run(leaves[last].firstChild, [{transform: 'scaleX(0)'}, {transform: 'none'}], {duration: 180});
            },
            prompt: ({view}) => (view.turned.length ? `${view.turned.length === 1 ? 'One light' : `${view.turned.length} lights`} found. Turn over another leaf, or stop.` : 'Turn over a leaf.'),
            moves: ({can, view}) => (can.includes('stop') ? [{label: `Stop and take ${table.money(view.now)}`, move: 'stop', isPrimary: true}] : []),
            verdict: ({view}) => (view.hit !== null ? 'That was a thorn.' : `You stopped with ${view.turned.length === 1 ? 'one light' : `${view.turned.length} lights`}.`),
        };
    });
})();
