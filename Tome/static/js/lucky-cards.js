// The card tables. Knights, queens and kings are dressed quibs, and the joker deals.
(() => {
    const SUITS = {C: 'clubs', H: 'hearts', S: 'spades', D: 'diamonds'};
    const RANKS = {A: 'Ace', J: 'Jack', Q: 'Queen', K: 'King'};
    const FACES = {J: 'knight', Q: 'queen', K: 'king'};

    // What all card games share: cards, hands, and dealing only what is new.
    function deck({el, sprite, motion, sound, stage}) {
        const cardName = text => `${RANKS[text.slice(0, -1)] || text.slice(0, -1)} of ${SUITS[text.slice(-1)]}`;

        function card(text) {
            if (!text) {
                const back = el('span', {className: 'pcard is-back', role: 'img', 'aria-label': 'A hidden card'}, sprite('card_back', 64));
                back.firstChild.height = 88;
                return back;
            }
            const [rank, suit] = [text.slice(0, -1), text.slice(-1)];
            const face = FACES[rank];
            return el('span', {className: `pcard is-${suit.toLowerCase()}${face ? ' is-face' : ''}${rank === 'A' ? ' is-ace' : ''}`, role: 'img', 'aria-label': cardName(text)},
                el('b', {textContent: rank}), el('i'), face ? sprite(face, 64) : el('em'));
        }

        // The cards that were on the table before. Whatever isn't among them is dealt with movement.
        let before = new Set();
        const felt = el('div', {className: 'felt'});

        function hand({zone, title, cards, note = '', isActive, tag, tagKind, isSmall}) {
            const row = el('div', {className: 'hand-cards'}, ...cards.map((text, place) => {
                const made = card(text);
                made.dataset.key = `${zone}-${place}-${text}`;
                return made;
            }));
            row.style.setProperty('--count', cards.length);
            return el('section', {className: `hand${isActive ? ' is-active' : ''}${isSmall ? ' is-small' : ''}`},
                el('h3', {}, zone === 'dealer' ? sprite('joker', 32) : null, el('span', {textContent: title}), note ? el('b', {className: 'hand-note', textContent: note}) : null,
                    tag ? el('em', {className: `hand-tag is-${tagKind || 'plain'}`, textContent: tag}) : null), row);
        }

        // order: zones in the order that they are dealt. Two rounds of the table for the first cards.
        async function deal(isNew, parts, sorted = cards => cards) {
            if (!felt.isConnected) stage.replaceChildren(felt);
            felt.replaceChildren(...parts.filter(Boolean));
            const all = [...felt.querySelectorAll('.pcard[data-key]')];
            const fresh = sorted(all.filter(one => !before.has(one.dataset.key)));
            before = new Set(all.map(one => one.dataset.key));
            if (!isNew || motion.isOff || !fresh.length) return;
            felt.classList.add('is-dealing');
            fresh.forEach(one => { one.style.visibility = 'hidden'; });
            const length = Math.min(230, 1700 / fresh.length);
            for (const one of fresh) {
                one.style.visibility = '';
                if (motion.isOff) continue;
                sound.card();
                await motion.run(one, [{transform: 'translate(30px, -46px) rotate(9deg)', opacity: 0}, {transform: 'none', opacity: 1}], {duration: length});
            }
            felt.classList.remove('is-dealing');
        }

        const backs = count => Array(count).fill('');
        return {card, hand, deal, felt, backs, cardName, forget: () => { before = new Set(); }};
    }

    // One card for each hand, then the next one, as a dealer does.
    const around = cards => [...cards].sort((one, other) => Number(one.dataset.key.split('-')[1]) - Number(other.dataset.key.split('-')[1]));

    // "What would a good player do?" Stays open for the next move once somebody opened it.
    function adviser({el, aside}, words) {
        let isOpen = false;
        const text = el('p', {hidden: true, 'aria-live': 'polite'});
        const button = el('button', {type: 'button', textContent: 'What would a good player do?', 'aria-expanded': false});
        const box = el('div', {className: 'advice'}, button, text);
        const draw = () => { button.setAttribute('aria-expanded', String(isOpen)); text.hidden = !isOpen; };
        button.addEventListener('click', () => { isOpen = !isOpen; draw(); });
        return advice => {
            text.textContent = advice ? `${words[advice]} That is best in the long run. It can still lose this time.` : '';
            draw();
            aside(advice ? box : null);
        };
    }

    // ---------- Blackjack ----------

    Lucky.define(['blackjack'], table => {
        const {hand, deal, backs, forget} = deck(table);
        const {el} = table;
        const advise = adviser(table, {hit: 'Take a card.', stand: 'Stand.', double: 'Double.', split: 'Split.'});
        const total = ({total: points, soft}) => (soft && points < 21 ? `${points - 10} or ${points}` : String(points));
        const TAGS = {blackjack: ['Blackjack', 'win'], win: ['Wins', 'win'], push: ['Same, bet back', 'plain'], lose: ['Loses', 'plain']};

        return {
            startLabel: 'Deal',
            idle() {
                forget();
                deal(false, [hand({zone: 'dealer', title: 'Dealer', cards: backs(2)}), hand({zone: 'h0', title: 'You', cards: backs(2)})]);
                forget();
            },
            async show({view}, isNew) {
                const {hands, dealer, active} = view;
                const isSplit = hands.length > 1;
                advise(active === null ? '' : view.advice);
                await deal(isNew, [
                    hand({zone: 'dealer', title: 'Dealer', cards: dealer.hidden ? [...dealer.cards, ''] : dealer.cards, note: total(dealer)}),
                    el('div', {className: `hands${isSplit ? ' is-split' : ''}`}, ...hands.map((one, place) => {
                        const [tag, tagKind] = view.results ? TAGS[view.results[place]] : one.total > 21 ? ['Over 21', 'plain'] : [];
                        return hand({
                            zone: `h${place}`, title: isSplit ? ['First hand', 'Second hand'][place] : 'You', cards: one.cards, note: total(one),
                            isActive: active === place, tag, tagKind,
                        });
                    })),
                ], cards => (cards.length > 2 && !view.results ? around(cards) : cards.sort((one, other) => one.dataset.key.startsWith('dealer') - other.dataset.key.startsWith('dealer'))));
            },
            prompt: ({view}) => `${view.hands.length > 1 ? `${['First', 'Second'][view.active]} hand: you` : 'You'} have ${total(view.hands[view.active])}, the dealer shows ${total(view.dealer)}.`,
            moves: ({can, bet}) => [
                {label: 'Take a card', move: 'hit'}, {label: 'Stand', move: 'stand'},
                {label: 'Double', move: 'double', needs: 1, note: `${bet} more, one card`}, {label: 'Split', move: 'split', needs: 1, note: `${bet} more, two hands`},
            ].filter(one => can.includes(one.move)),
            verdict({view}) {
                const {hands, dealer, results} = view;
                if (hands.length > 1) return `First hand ${({win: 'wins', push: 'ties', lose: 'loses'})[results[0]]}, second hand ${({win: 'wins', push: 'ties', lose: 'loses'})[results[1]]}.`;
                if (results[0] === 'blackjack') return 'You have a blackjack.';
                if (results[0] === 'push') return `You both have ${dealer.total}.`;
                if (hands[0].total > 21) return `You went over 21 with ${hands[0].total}.`;
                if (dealer.total === 21 && dealer.cards.length === 2) return 'The dealer has a blackjack.';
                if (dealer.total > 21) return `The dealer went over 21 with ${dealer.total}.`;
                return `You have ${hands[0].total}, the dealer has ${dealer.total}.`;
            },
        };
    });

    // ---------- Video Poker ----------

    Lucky.define(['video-poker'], table => {
        const {card, deal, forget, backs, cardName} = deck(table);
        const {el, rules, money} = table;
        let kept = new Set();
        const byHand = Object.fromEntries(rules.pays.map(one => [one.hand, one]));

        const payTable = (now, isDone) => el('ul', {className: 'vp-pays'}, ...rules.pays.map(({hand, name, pays}) => el('li', {className: hand === now ? `is-now${isDone && pays > 1 ? ' is-paid' : ''}` : ''},
            el('span', {textContent: name}), el('b', {textContent: money(pays)}))));

        // The button that swaps cards says what it will do.
        function drawSwap() {
            const button = document.querySelector('[data-move="hold"]');
            if (button) button.firstChild.textContent = kept.size === 5 ? 'Keep all five' : kept.size ? `Swap ${5 - kept.size} ${kept.size === 4 ? 'card' : 'cards'}` : 'Swap all five';
        }

        function row(cards, held, isChoosing) {
            return el('div', {className: 'vp-cards hand-cards'}, ...cards.map((text, place) => {
                const made = card(text);
                made.dataset.key = `h-${place}-${text}`;
                if (!isChoosing) return el('div', {className: `vp-card${held.includes(place) ? ' is-kept' : ''}`}, made, el('small', {textContent: held.includes(place) ? 'Kept' : ''}));
                const mark = el('small', {textContent: 'Tap to keep'});
                const button = el('button', {type: 'button', className: 'vp-card', 'aria-label': `Keep the ${cardName(text)}`, 'aria-pressed': false}, made, mark);
                button.addEventListener('click', () => {
                    if (table.isBusy()) return;
                    if (kept.has(place)) kept.delete(place); else kept.add(place);
                    button.setAttribute('aria-pressed', String(kept.has(place)));
                    button.classList.toggle('is-kept', kept.has(place));
                    mark.textContent = kept.has(place) ? 'Kept' : 'Tap to keep';
                    table.sound.tick();
                    drawSwap();
                });
                return button;
            }));
        }

        return {
            startLabel: 'Deal',
            idle() {
                forget();
                deal(false, [payTable(''), row(backs(5), [], false)]);
                forget();
            },
            async show({view, is_done: isDone}, isNew) {
                if (!isDone) kept = new Set();
                await deal(isNew, [payTable(view.hand, isDone), row(view.cards, view.held, !isDone)]);
            },
            prompt: ({view}) => `${view.hand ? `You have ${byHand[view.hand].name.toLowerCase()}.` : 'Nothing that pays yet.'} Tap the cards you want to keep.`,
            moves: () => [{label: 'Swap all five', move: 'hold', isPrimary: true, choose: () => [...kept].sort((one, other) => one - other)}],
            verdict: ({view}) => (view.hand ? `${byHand[view.hand].name}.` : 'Nothing that pays.'),
        };
    });

    // ---------- Three Card Poker ----------

    Lucky.define(['three-card'], table => {
        const {hand, deal, backs, forget} = deck(table);
        const advise = adviser(table, {raise: 'Raise.', fold: 'Fold.'});
        const TAGS = {win: ['Wins', 'win'], dealer_out: ['Wins', 'win'], push: ['Same, bets back', 'plain'], lose: ['Loses', 'plain'], fold: ['Folded', 'plain']};

        return {
            startLabel: 'Deal',
            idle() {
                forget();
                deal(false, [hand({zone: 'dealer', title: 'Dealer', cards: backs(3)}), hand({zone: 'h0', title: 'You', cards: backs(3)})]);
                forget();
            },
            async show({view, is_done: isDone}, isNew) {
                const [tag, tagKind] = TAGS[view.result] || [];
                advise(isDone ? '' : view.advice);
                await deal(isNew, [
                    hand({zone: 'dealer', title: 'Dealer', cards: view.dealer.length ? view.dealer : backs(3), note: view.dealer_hand}),
                    hand({zone: 'h0', title: 'You', cards: view.cards, note: view.hand, tag, tagKind}),
                ], isDone ? undefined : around);
            },
            prompt: ({view}) => `You have: ${view.hand.toLowerCase()}. Raise with a second bet, or fold.`,
            moves: ({bet}) => [{label: 'Raise', move: 'raise', needs: 1, note: `${bet} more`}, {label: 'Fold', move: 'fold', note: 'Lose your bet'}],
            verdict: ({view}) => ({
                fold: 'You folded.', dealer_out: 'The dealer has less than a queen and doesn\'t play.', push: 'Both hands are the same.',
                win: 'Your hand is better.', lose: 'The dealer\'s hand is better.',
            })[view.result] + (view.bonus ? ` Your ${view.hand.toLowerCase()} adds a bonus of ${table.money(view.bonus)}.` : ''),
        };
    });

    // ---------- Baccarat ----------

    Lucky.define(['baccarat'], table => {
        const {hand, deal, backs, forget} = deck(table);
        const draw = (isNew, player, bank, more = {}) => deal(isNew, [
            hand({zone: 'player', title: 'Player', cards: player, ...more.player}), hand({zone: 'bank', title: 'Bank', cards: bank, ...more.bank}),
        ], around);
        const about = (view, side, place) => ({
            note: String(view.totals[place]), isActive: view.bet === side, tag: view.winner === side ? 'Closer to 9' : view.winner === 'tie' ? 'Tie' : '',
            tagKind: view.winner === view.bet && view.bet === side ? 'win' : 'plain',
        });

        return {
            startLabel: 'Deal',
            idle() { forget(); draw(false, backs(2), backs(2)); forget(); },
            show: ({view}, isNew) => draw(isNew, view.player, view.bank, {player: about(view, 'player', 0), bank: about(view, 'bank', 1)}),
            verdict: ({view}) => (view.winner === 'tie' ? `Both have ${view.totals[0]}: a tie.`
                : `${view.winner === 'player' ? 'Player' : 'Bank'} is closer to 9, with ${Math.max(...view.totals)} against ${Math.min(...view.totals)}.`),
        };
    });

    // ---------- Higher or Lower ----------

    Lucky.define(['high-low'], table => {
        const {hand, deal, card, felt, forget} = deck(table);
        const {el} = table;

        return {
            startLabel: 'Deal a card',
            idle() {
                forget();
                deal(false, [hand({zone: 'now', title: 'The card', cards: ['']})]);
                forget();
                felt.classList.add('is-highlow');
            },
            async show({view}, isNew) {
                felt.classList.add('is-highlow');
                const {cards} = view;
                const past = cards.slice(0, -1);
                const current = hand({zone: `now${cards.length}`, title: cards.length === 1 ? 'The card' : 'The new card', cards: cards.slice(-1), tag: view.is_wrong ? 'Wrong' : past.length ? 'Right' : '', tagKind: 'plain'});
                await deal(isNew, [current, past.length ? el('div', {className: 'past', role: 'group', 'aria-label': 'Cards before'}, ...past.slice(-8).map(card)) : null]);
            },
            prompt: ({view}) => `${view.cards.length === 1 ? '' : 'Right. '}Is the next card higher or lower? The same rank counts for both.`,
            moves: ({can, view}) => ['higher', 'lower', 'stop'].filter(move => can.includes(move)).map(move => (move === 'stop'
                ? {label: `Stop and take ${table.money(view.now)}`, move, isPrimary: true}
                : {label: move === 'higher' ? '▲ Higher' : '▼ Lower', move, note: `${Math.round(view.guesses[move].chance * 100)}% chance, for ${table.money(view.guesses[move].pays)}`})),
            verdict: ({view}) => (view.is_wrong ? 'That was a wrong guess.' : `${view.cards.length === 2 ? 'One right guess' : `${view.cards.length - 1} right guesses`}.`),
        };
    });
})();
