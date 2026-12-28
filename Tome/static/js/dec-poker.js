/* The dealer game, for real tables and the practice table: the prize preview and the clocks. */
(function () {
    "use strict";
    const game = document.currentScript.dataset;
    const betInput = document.getElementById("bet-amount");
    const DECIMALS = 8;

    // Prizes are worked out in whole numbers, so they round down exactly as the server does.
    function toWhole(text, decimals) {
        const match = /^(\d+)(?:\.(\d*))?$/.exec(String(text).replace(/,/g, "").trim());
        if (!match || (match[2] || "").length > decimals) return null;
        return BigInt(match[1] + (match[2] || "").padEnd(decimals, "0"));
    }

    function toText(whole, decimals) {
        const digits = whole.toString().padStart(decimals + 1, "0");
        const cut = digits.length - decimals;
        const fraction = digits.slice(cut).replace(/0+$/, "");
        return digits.slice(0, cut).replace(/\B(?=(\d{3})+$)/g, ",") + (fraction ? "." + fraction : "");
    }

    function showPrizes() {
        const minimum = toWhole(game.minimum, DECIMALS);
        const bet = toWhole(game.bet || (betInput ? betInput.value : game.minimum), DECIMALS);
        const allowed = bet !== null && bet >= minimum && bet <= toWhole(game.maximum, DECIMALS);
        const units = Number(game.units);
        document.querySelectorAll("[data-prize-multiple]").forEach((cell) => {
            if (!allowed) {
                cell.textContent = `Bet ${game.minimum} to ${game.maximum}`;
                return;
            }
            const tenths = toWhole(cell.dataset.prizeMultiple, 1);
            const steps = toWhole(game.prize, DECIMALS) * bet * tenths * 10n ** BigInt(units)
                / (minimum * 10n * 10n ** BigInt(DECIMALS));
            cell.textContent = `${toText(steps, units)} ${game.currency}`;
        });
    }

    function countDown(seconds, show, done) {
        const end = Date.now() + seconds * 1000;
        (function tick() {
            const left = Math.ceil((end - Date.now()) / 1000);
            if (left <= 0) {
                done();
                return;
            }
            show(left);
            setTimeout(tick, 250);
        })();
    }

    showPrizes();
    if (betInput) betInput.addEventListener("input", showPrizes);

    const form = document.getElementById("bet-form");
    const button = document.getElementById("deal-button");
    const wait = document.getElementById("bet-wait");
    if (wait && button.disabled) {
        const label = document.getElementById("bet-wait-seconds");
        countDown(Number(button.dataset.wait), (left) => { label.textContent = left; }, () => {
            button.disabled = false;
            wait.hidden = true;
        });
    }
    if (form) {
        form.addEventListener("submit", () => {
            button.disabled = true;
            button.textContent = "Dealing…";
        });
    }

    const clock = document.getElementById("choice-clock");
    if (clock) {
        countDown(Number(clock.dataset.seconds), (left) => {
            const minutes = Math.floor(left / 60);
            clock.textContent = minutes
                ? `${minutes}:${String(left % 60).padStart(2, "0")} minutes`
                : `${left} seconds`;
        }, () => window.location.reload());
    }
    const choices = document.getElementById("choice-form");
    if (choices) {
        choices.addEventListener("submit", () => {
            // The pressed button's value is read after this event, so disable it a moment later.
            setTimeout(() => choices.querySelectorAll("button").forEach((item) => { item.disabled = true; }), 0);
        });
    }

    // Coming back with the browser's Back button restores the page as it was left.
    window.addEventListener("pageshow", (event) => {
        if (event.persisted) window.location.reload();
    });
})();
