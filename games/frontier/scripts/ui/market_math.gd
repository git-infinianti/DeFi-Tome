class_name MarketMath
extends RefCounted
## What a trade comes to, so that the numbers are there while the player still chooses. It counts exactly like work_out() in
## Tome/Frontier/market.py, which has the last word. tests/samples/market_cases.json proves that to both sides.

const LEAVES := 5
## Above what a town can hold. A result that is larger is -1.
const LIMIT := 1000000000000000000


## a * b / c without losing anything on the way, though a * b doesn't fit in 64 bits. All below 2 * LIMIT, and c below 4 * LIMIT.
static func part(a: int, b: int, c: int, round_up := false) -> int:
	@warning_ignore("integer_division")
	var whole := b / c
	if whole > 0 and a > LIMIT / whole:
		return -1
	var rest := b % c
	var found := 0
	var over := 0
	for i in range(61, -1, -1):
		found *= 2
		over *= 2
		if over >= c:
			over -= c
			found += 1
		if a >> i & 1:
			over += rest
			if over >= c:
				over -= c
				found += 1
	found += a * whole
	if found >= LIMIT:
		return -1
	return found + (1 if round_up and over > 0 else 0)


## amount: coins for "buy", goods for "sell". fee_parts: of 10000. The answer has get, fee, and the stall after it: coins and goods.
static func trade(coins: int, goods: int, side: String, amount: int, fee_parts: int) -> Dictionary:
	if side == "buy":
		var fee := part(amount, fee_parts, 10000, true)
		var get_now := part(goods, amount - fee, coins + amount - fee)
		@warning_ignore("integer_division")
		return {"get": get_now, "fee": fee, "coins": coins + amount - fee / LEAVES, "goods": goods - get_now}
	var gross := part(coins, amount, goods + amount)
	var fee_now := part(gross, fee_parts, 10000, true)
	var gets := gross - fee_now
	@warning_ignore("integer_division")
	return {"get": gets, "fee": fee_now, "coins": coins - gets - fee_now / LEAVES, "goods": goods + amount}


## trade() with the sales tax of the town, tax_parts of 10000, in coins: out of what a buyer gives, or out of what a seller gets. The answer
## has what trade() has, with get after the tax, and tax. Counts like with_tax() in Tome/Frontier/market.py, see tests/samples/taxed_cases.json.
static func taxed(coins: int, goods: int, side: String, amount: int, fee_parts: int, tax_parts: int) -> Dictionary:
	if side == "buy":
		var tax := part(amount, tax_parts, 10000, true)
		var told := trade(coins, goods, side, amount - tax, fee_parts)
		told["tax"] = tax
		return told
	var sold := trade(coins, goods, side, amount, fee_parts)
	var tax_now := mini(part(sold.get, tax_parts, 10000, true), sold.get) if sold.get > 0 else 0
	sold["get"] = sold.get - tax_now
	sold["tax"] = tax_now
	return sold


## How far that moves the price, in percent. Only for showing.
static func moves(coins: int, goods: int, after: Dictionary) -> float:
	return absf(float(after.coins) / coins * goods / after.goods - 1.0) * 100.0


## The worst result that a player agrees to: one percent below what they saw.
static func least(sats: int) -> int:
	return maxi(1, part(sats, 99, 100))


## The most goods that a player agrees to add: one percent above what they saw, but no more than they have.
static func most(sats: int, has: int) -> int:
	return mini(has, part(sats, 101, 100, true))
