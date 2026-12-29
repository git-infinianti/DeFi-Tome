// The page for a new quib: fills in a random word, so that a player only has to choose one if they like.
(function () {
    const word = document.getElementById('word');
    const another = document.getElementById('quib-another');
    if (!another) return;

    // 5 pairs of 85 make 4 billion words that can still be said.
    function randomWord() {
        const pick = (letters) => letters[crypto.getRandomValues(new Uint32Array(1))[0] % letters.length];
        return Array.from({ length: 5 }, () => pick('bcdfghjklmnprstvz') + pick('aeiou')).join('');
    }

    if (!word.value) word.value = randomWord();
    another.hidden = false;
    another.addEventListener('click', () => { word.value = randomWord(); });
})();
