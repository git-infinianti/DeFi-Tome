// Draws a Hold'em table from the JSON the server sends, and sends the player's moves.
// Names are written by players, so everything goes into the page as text, never as HTML.
(function () {
    const page = document.getElementById("poker-page");
    const POLL_MS = 1500;
    const HIDDEN_POLL_MS = 10000;
    // Seat positions around the table, clockwise from the viewer at the bottom.
    const SPOTS = { 1: [0], 2: [0, 3], 3: [0, 2, 4], 4: [0, 2, 3, 4], 5: [0, 1, 2, 4, 5], 6: [0, 1, 2, 3, 4, 5] };
    const byId = (id) => document.getElementById(id);
    const chips = (number) => number.toLocaleString("en-US");

    const copy = byId("copy-link");
    if (copy) {
        copy.addEventListener("click", async () => {
            const field = byId("share-link");
            field.select();
            try {
                await navigator.clipboard.writeText(field.value);
                copy.textContent = "Copied";
            } catch (error) {
                copy.textContent = "Press Ctrl+C";
            }
        });
    }

    const firstView = byId("first-view");
    let view = firstView ? JSON.parse(firstView.textContent) : null;
    const quibs = firstView ? JSON.parse(byId("quibs").textContent) : {};
    let version = Number(page.dataset.version);
    let clockEnds = 0;
    let sending = false;
    let timer = null;
    let raiseTurn = null;
    const drawn = {};

    function make(tag, className, text) {
        const element = document.createElement(tag);
        if (className) element.className = className;
        if (text !== undefined) element.textContent = text;
        return element;
    }

    function picture(source, size) {
        const image = make("img");
        image.src = source;
        image.alt = "";
        image.width = image.height = size;
        return image;
    }

    // The cards of the casino: a king, a queen and a knight are quibs in costume. Styles are in lucky.css.
    function cardElement(card, isNew) {
        const fresh = isNew ? " is-new-card" : "";
        if (!card) {
            const back = make("span", "pcard is-back" + fresh);
            back.setAttribute("aria-hidden", "true");
            back.append(picture(page.dataset.sprites + "card_back.png", 64));
            return back;
        }
        const element = make("span", `pcard is-${card.suit}${card.face ? " is-face" : ""}${card.rank === "A" ? " is-ace" : ""}${fresh}`);
        element.setAttribute("role", "img");
        element.setAttribute("aria-label", card.name);
        element.append(make("b", "", card.rank), make("i"));
        element.append(card.face ? picture(`${page.dataset.sprites}${card.face}.png`, 64) : make("em"));
        return element;
    }

    // The quib of a player, or the first letter of their name.
    function avatar(seat) {
        const quib = quibs[seat.player];
        if (!quib) {
            const letter = make("span", "seat-quib is-letter", seat.name.charAt(0).toUpperCase());
            letter.setAttribute("aria-hidden", "true");
            return letter;
        }
        const image = picture(quib.picture, 44);
        image.className = "seat-quib";
        image.alt = quib.name;
        return image;
    }

    // Redraw a part only when what it shows has changed, so cards don't flicker.
    function changed(part, value) {
        const text = JSON.stringify(value);
        if (drawn[part] === text) return false;
        drawn[part] = text;
        return true;
    }

    function seatNote(seat) {
        if (seat.won) return ["Wins " + chips(seat.won), true];
        if (seat.place && !seat.in_hand) return ["Out", false];
        if (seat.folded) return ["Folded", false];
        if (seat.all_in) return ["All in", false];
        if (seat.hand) return [seat.hand.charAt(0).toUpperCase() + seat.hand.slice(1), false];
        if (seat.bet) return ["Bet " + chips(seat.bet), false];
        if (seat.away) return ["Away", false];
        return ["", false];
    }

    function drawSeats() {
        const box = byId("seats");
        const me = view.seats.findIndex((seat) => seat.is_you);
        const start = Math.max(0, me);
        const count = view.seats.length;
        view.seats.forEach((seat, index) => {
            const key = "seat" + seat.position;
            let element = box.querySelector(`[data-position="${seat.position}"]`);
            if (!element) {
                element = make("div", "holdem-seat");
                element.dataset.position = seat.position;
                element.dataset.spot = SPOTS[count][(index - start + count) % count];
                const clock = make("span", "turn-clock");
                clock.append(make("span"));
                element.append(avatar(seat), make("span", "seat-player"), make("span", "seat-chips"), make("div", "card-row"),
                    make("span", "seat-note"), clock);
                element.setAttribute("role", "group");
                element.setAttribute("aria-label", seat.name);
                box.append(element);
            }
            if (!changed(key, seat)) return;
            element.classList.toggle("is-you", seat.is_you);
            element.classList.toggle("is-turn", seat.is_turn);
            element.classList.toggle("is-folded", seat.folded);
            element.classList.toggle("is-out", Boolean(seat.place) && !seat.in_hand);
            const [, name, stack, cards, note, clock] = element.children;
            name.textContent = seat.is_you ? "You" : seat.name;
            if (seat.is_button) {
                const button = make("span", "dealer-button", "D");
                button.title = "Dealer button";
                name.append(button);
            }
            stack.textContent = `${chips(seat.chips)} ${view.unit}`;
            const shown = seat.in_hand ? seat.cards || [null, null] : [];
            if (changed(key + "cards", [view.hand_number, shown])) {
                cards.replaceChildren(...shown.map((card) => cardElement(card, true)));
            }
            const [text, isWin] = seatNote(seat);
            note.textContent = text;
            note.classList.toggle("is-win", isWin);
            clock.style.visibility = seat.is_turn ? "visible" : "hidden";
        });
    }

    function drawBoard() {
        const before = drawn.board ? JSON.parse(drawn.board) : [0, []];
        if (!changed("board", [view.hand_number, view.board])) return;
        const old = before[0] === view.hand_number ? before[1].length : 0;
        const nodes = view.board.map((card, index) => cardElement(card, index >= old));
        while (nodes.length < 5) nodes.push(make("span", "board-slot"));
        byId("board").replaceChildren(...nodes);
    }

    function statusText() {
        if (view.results.length) return view.results.join(" ");
        const turn = view.seats.find((seat) => seat.is_turn);
        if (!turn) return "";
        return turn.is_you ? "Your turn" : `Waiting for ${turn.name}`;
    }

    function drawControls() {
        const controls = byId("controls");
        if (!controls) return;
        const me = view.seats.find((seat) => seat.is_you);
        byId("away").hidden = !(me && me.away && !me.place);
        const mine = view.your_hand && me && me.cards ? me.cards : [];
        if (changed("mine", [view.hand_number, mine])) {
            byId("your-cards").replaceChildren(...mine.map((card) => cardElement(card, false)));
        }
        byId("your-hand").textContent = view.your_hand ? `You have ${view.your_hand}.` : "";
        const choices = view.choices;
        byId("moves").hidden = !choices;
        controls.hidden = !choices && byId("away").hidden && !view.your_hand && !byId("move-error").textContent;
        if (!choices) return;
        byId("call").textContent = choices.can_check ? "Check" : `Call ${chips(choices.to_call)}`;
        byId("raise-row").hidden = !choices.can_raise;
        byId("raise").hidden = !choices.can_raise;
        document.querySelector(".move-buttons").classList.toggle("no-raise", !choices.can_raise);
        if (choices.can_raise && raiseTurn !== view.turn) {
            raiseTurn = view.turn;
            for (const input of [byId("raise-range"), byId("raise-amount")]) {
                input.min = choices.min_raise_to;
                input.max = choices.max_raise_to;
            }
            setRaise(choices.min_raise_to);
        }
        for (const id of ["fold", "call", "raise"]) byId(id).disabled = sending;
    }

    function setRaise(amount) {
        const { min_raise_to: low, max_raise_to: high } = view.choices;
        const value = Math.max(low, Math.min(high, Math.round(amount) || low));
        byId("raise-range").value = value;
        byId("raise-amount").value = value;
        labelRaise(value);
    }

    function labelRaise(value) {
        const allIn = value >= view.choices.max_raise_to;
        const verb = view.choices.is_first_bet ? "Bet" : "Raise to";
        byId("raise").textContent = allIn ? `All in, ${chips(value)}` : `${verb} ${chips(value)}`;
    }

    function draw() {
        if (view.seconds_left !== null) clockEnds = Date.now() + view.seconds_left * 1000;
        drawSeats();
        drawBoard();
        byId("pot").textContent = view.pot ? `Pot: ${chips(view.pot)}` : "";
        const status = statusText();
        byId("status").textContent = status;
        if (changed("announce", [view.hand_number, status])) byId("announcer").textContent = status;
        byId("hand-number").textContent = view.hand_number;
        byId("blinds").textContent = view.blinds.map(chips).join(" and ");
        byId("fingerprint").textContent = view.fingerprint;
        if (changed("log", view.log)) byId("log").replaceChildren(...view.log.map((line) => make("li", "", line)));
        drawControls();
        drawClock();
    }

    function drawClock() {
        const bar = document.querySelector(".holdem-seat.is-turn .turn-clock span");
        if (!bar) return;
        const left = Math.max(0, clockEnds - Date.now()) / 1000;
        bar.style.width = `${Math.min(100, (left / view.turn_seconds) * 100)}%`;
    }

    function receive(data) {
        const table = data.table;
        // Answers can overtake each other. An older one must not undo a newer one.
        if (table.version < version) return;
        if (table.unchanged) {
            if (table.seconds_left !== null) clockEnds = Date.now() + table.seconds_left * 1000;
            return;
        }
        const newStatus = table.status !== page.dataset.status;
        version = table.version;
        if (!firstView) {
            // Reloading would throw away what someone is typing.
            const typing = document.activeElement && document.activeElement.matches("input:not([readonly])");
            if (newStatus || !typing) window.location.reload();
            return;
        }
        view = table;
        draw();
        // Leave the last cards on the table for a moment before showing the result page.
        if (newStatus) setTimeout(() => window.location.reload(), 7000);
        else if (table.prize_status !== page.dataset.prize) window.location.reload();
    }

    async function poll() {
        clearTimeout(timer);
        try {
            const response = await fetch(`${page.dataset.stateUrl}?version=${version}`, { headers: { Accept: "application/json" } });
            if (response.redirected) {
                window.location.reload();
                return;
            }
            if (response.ok) receive(await response.json());
        } catch (error) {
            // The connection may come back, so keep asking.
        }
        if (page.dataset.status === "cancelled") return;
        if (view && view.status === "finished" && !["due", "sending"].includes(view.prize_status)) return;
        timer = setTimeout(poll, document.hidden ? HIDDEN_POLL_MS : POLL_MS);
    }

    async function post(url, fields) {
        if (sending) return;
        sending = true;
        drawControls();
        const error = byId("move-error");
        error.textContent = "";
        try {
            const response = await fetch(url, {
                method: "POST",
                headers: { "X-CSRFToken": page.querySelector("[name=csrfmiddlewaretoken]").value },
                body: new URLSearchParams(fields),
            });
            if (response.redirected || !response.ok) throw new Error("Unexpected answer");
            const data = await response.json();
            error.textContent = data.error;
            sending = false;
            receive(data);
        } catch (problem) {
            error.textContent = "Your move may not have arrived. Check the table before you try again.";
        }
        sending = false;
        drawControls();
    }

    if (firstView) {
        draw();
        setInterval(drawClock, 250);
    }
    if (firstView && byId("controls")) {
        const move = (action, amount) => {
            const fields = { action, turn: view.turn };
            if (amount !== undefined) fields.amount = amount;
            post(page.dataset.actUrl, fields);
        };
        byId("fold").addEventListener("click", () => move("fold"));
        byId("call").addEventListener("click", () => move(view.choices.can_check ? "check" : "call"));
        byId("raise").addEventListener("click", () => {
            setRaise(Number(byId("raise-amount").value));
            move("raise", byId("raise-amount").value);
        });
        byId("raise-range").addEventListener("input", (event) => setRaise(Number(event.target.value)));
        byId("raise-amount").addEventListener("input", (event) => {
            const value = Number(event.target.value);
            byId("raise-range").value = value;
            labelRaise(value);
        });
        byId("raise-amount").addEventListener("change", (event) => setRaise(Number(event.target.value)));
        document.querySelectorAll("[data-quick]").forEach((button) => button.addEventListener("click", () => {
            const { min_raise_to: low, max_raise_to: high, to_call: call, pot, bet } = view.choices;
            // A pot-sized raise: call first, then bet what is in the middle.
            const raiseBy = (part) => bet + call + (pot + call) * part;
            setRaise({ min: low, half: raiseBy(0.5), pot: raiseBy(1), max: high }[button.dataset.quick]);
        }));
        byId("come-back").addEventListener("click", () => post(page.dataset.backUrl, {}));
    }
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) poll();
    });
    timer = setTimeout(poll, POLL_MS);
})();
