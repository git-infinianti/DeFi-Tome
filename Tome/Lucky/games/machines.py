"""The four slot machines. A quib garden at night, and what is out after dark.

What each one gives back follows from its reels and pays alone, and the tests work it out again. Change a letter
here and `returned` has to change with it.
"""
from .slots import LINES_3, LINES_5, SlotMachine


class LuckyLanterns(SlotMachine):
    slug, name = 'lucky-lanterns', 'Lucky Lanterns'
    tagline = 'Three reels, five lines. The classic one.'
    how = (
        'Three reels stop at random places. Five lines run across them: the three rows and the two diagonals. Your bet is split '
        'evenly over the lines, and three of the same symbol on a line pay.',
        'The golden light is wild: it stands for any other symbol. Three golden lights on a line pay the most, 300 times your bet, '
        'and no spin pays more than that.',
        'Every spin starts from scratch. What came before does not change what comes next.',
    )
    reels = (
        'KOLGC7OLCG7OWCLGOKC7OLGC',
        'KL7COLGCWOLGCOKL7COGL7CO',
        'KOLCGOKLCGO7LCGOW7CGOLC7',
    )
    symbols = {
        'W': ('Golden light', {3: 1500}), 'K': ('King Solquib', {3: 80}), '7': ('Seven', {3: 50}), 'G': ('Gem', {3: 25}),
        'L': ('Lantern', {3: 12}), 'C': ('Clover', {3: 6}), 'O': ('Coin', {3: 4}),
    }
    art = {'W': 'golden_light', 'K': 'king', '7': 'seven', 'G': 'gem', 'L': 'lantern', 'C': 'clover', 'O': 'coin'}
    lines = LINES_3
    most_paid = 300
    returned = '95.07'


class NightGarden(SlotMachine):
    slug, name = 'night-garden', 'Night Garden'
    tagline = 'Twenty lines through the flower beds, and eggs that bring free spins.'
    how = (
        'Five reels stop at random places, and 20 lines run across them. Your bet is split evenly over the lines. Three or more of the '
        'same symbol on a line, starting at the left reel, pay. The golden light is wild: it stands for everything but the egg.',
        'Eggs count anywhere. Three or more of them pay on the whole bet and give 10 free spins, in which every win counts twice. '
        'Free spins do not give more free spins.',
        'One round, with its free spins, never pays more than 1,000 times your bet. Every spin starts from scratch, whatever came before.',
    )
    reels = (
        'JMSRQVBJZAQMKZAVQMKAVQWBAKQRBAKQ',
        'ABRJKMVWJRKVBJQKMZJASKZJQMBAKJMV',
        'QJKVAZQJRMBAVQMZJAWKBQVARSQKBMA',
        'MKZVQJABZQSJAMKVJRABKMVABQKMJWQR',
        'QKVBJARQKMABJKQMZVJQAWZMRKVBMSAJ',
    )
    symbols = {
        'W': ('Golden light', {3: 250, 4: 1000, 5: 10000}), 'S': ('Egg', {}),
        'R': ('Queen Peonquib', {3: 100, 4: 400, 5: 2000}), 'Z': ('Wizard', {3: 75, 4: 250, 5: 1000}),
        'B': ('Bloomquib', {3: 60, 4: 200, 5: 700}), 'V': ('Violquib', {3: 50, 4: 150, 5: 400}),
        'M': ('Mossquib', {3: 25, 4: 100, 5: 300}), 'A': ('Ace', {3: 10, 4: 40, 5: 150}), 'K': ('King', {3: 10, 4: 40, 5: 150}),
        'Q': ('Queen', {3: 5, 4: 25, 5: 100}), 'J': ('Jack', {3: 5, 4: 25, 5: 100}),
    }
    art = {
        'W': 'golden_light', 'S': 'egg', 'R': 'queen', 'Z': 'wizard', 'B': 'bloomquib', 'V': 'violquib', 'M': 'mossquib',
        'A': 'card_a', 'K': 'card_k', 'Q': 'card_q', 'J': 'card_j',
    }
    lines = LINES_5
    scatter_pays = {3: 2, 4: 15, 5: 100}
    free_spins, free_times = 10, 2
    returned = '96.17'


class TidePool(SlotMachine):
    slug, name = 'tide-pool', 'Tide Pool'
    tagline = 'No lines: neighbours count wherever they lie. Stars bring free spins.'
    how = (
        'Five reels stop at random places. There are no lines: the same symbol on three or more reels in a row pays, starting at the left '
        'reel, no matter how high or low it lies. Each way to go from reel to reel pays by itself, a multiple of a 25th of your bet.',
        'The moon drop is wild and stands for everything but the star. It is only on the three reels in the middle. Three or more stars '
        'anywhere pay on the whole bet and give 8 free spins, in which every win counts three times. Free spins do not give more free spins.',
        'One round, with its free spins, never pays more than 1,000 times your bet. Every spin starts from scratch, whatever came before.',
    )
    reels = (
        'QCTAMQOCAPGQOJAMKQOAJGQSACTQMKAG',
        'OQMKJGOWKJPTAKQOJAKMGCJSKOMGTCKJ',
        'QCKGJQTAKGJPQSAMKJOGMTCJOMWQCGOA',
        'OAQMJOCGKTQCOMKGQAMSOTJAKPCGAQKWJ',
        'GQAOKJTGQOCKSMPAJKMCAGJMOQKGACTOJ',
    )
    symbols = {
        'W': ('Moon drop', {}), 'S': ('Star', {}), 'P': ('Pirate', {3: 100, 4: 500, 5: 5000}),
        'T': ('Tidequib', {3: 75, 4: 250, 5: 1200}), 'C': ('Coralquib', {3: 40, 4: 125, 5: 500}),
        'M': ('Murkquib', {3: 30, 4: 80, 5: 300}), 'G': ('Gem', {3: 20, 4: 60, 5: 250}), 'O': ('Coin', {3: 15, 4: 50, 5: 150}),
        'A': ('Ace', {3: 10, 4: 25, 5: 100}), 'K': ('King', {3: 10, 4: 25, 5: 100}),
        'Q': ('Queen', {3: 5, 4: 20, 5: 75}), 'J': ('Jack', {3: 5, 4: 20, 5: 75}),
    }
    art = {
        'W': 'moon_drop', 'S': 'star', 'P': 'pirate', 'T': 'tidequib', 'C': 'coralquib', 'M': 'murkquib', 'G': 'gem', 'O': 'coin',
        'A': 'card_a', 'K': 'card_k', 'Q': 'card_q', 'J': 'card_j',
    }
    scatter_pays = {3: 2, 4: 10, 5: 50}
    free_spins, free_times = 8, 3
    returned = '95.26'


class Starfall(SlotMachine):
    slug, name = 'starfall', 'Starfall'
    tagline = 'Ten lines, and every spin draws what its wins are multiplied by.'
    how = (
        'Five reels stop at random places, and 10 lines run across them. Your bet is split evenly over the lines. Three or more of the '
        'same symbol on a line, starting at the left reel, pay. The star is wild: it stands for any other symbol.',
        'Each spin also draws a multiplier from 1 to 10 for all its wins. Most of the time it is 1. A spin without a win stays without one.',
        'There are no free spins here. One spin never pays more than 1,000 times your bet, and every spin starts from scratch, whatever '
        'came before.',
    )
    reels = (
        'AMJD7LAKWMLJAKN7LJKMDXJKMA7JKN',
        'AK7MDJKLX7MKLAJNKWDJANMKJAL7MJ',
        'D7XMJL7AMJNKDAJMK7WAJMKLDANKJL',
        'KMJNAKMJW7LKAMDJKAMNLJAX7KDJL7',
        'JAKWMJLK7AJXM7KDALNKJMAD7JKNLM',
    )
    symbols = {
        'W': ('Star', {3: 200, 4: 1000, 5: 2500}), 'X': ('Crown', {3: 100, 4: 400, 5: 2000}),
        'N': ('Knight', {3: 50, 4: 200, 5: 1000}), 'D': ('Dusquib', {3: 40, 4: 125, 5: 500}),
        'L': ('Lunquib', {3: 20, 4: 75, 5: 250}), '7': ('Seven', {3: 20, 4: 60, 5: 200}), 'M': ('Moon drop', {3: 10, 4: 30, 5: 120}),
        'A': ('Ace', {3: 6, 4: 20, 5: 75}), 'K': ('King', {3: 5, 4: 15, 5: 60}), 'J': ('Jack', {3: 5, 4: 15, 5: 60}),
    }
    art = {
        'W': 'star', 'X': 'crown', 'N': 'knight', 'D': 'dusquib', 'L': 'lunquib', '7': 'seven', 'M': 'moon_drop',
        'A': 'card_a', 'K': 'card_k', 'J': 'card_j',
    }
    lines = LINES_5[:10]
    boosts = ((1, 60), (2, 25), (3, 10), (5, 4), (10, 1))
    returned = '95.63'
