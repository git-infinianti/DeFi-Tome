class_name Money
extends RefCounted
## Amounts come as texts and are counted in hundred-millionths, so that nothing is lost on the way.

const SATS := 100000000


## -1 for anything that is not an amount.
static func to_sats(text: Variant) -> int:
	var parts := str(text).strip_edges().replace(",", ".").split(".")
	if parts.size() > 2 or "".join(parts) == "":
		return -1
	var whole := parts[0]
	var rest := parts[1] if parts.size() == 2 else ""
	if whole.length() > 11 or rest.length() > 8:
		return -1
	for c in whole + rest:
		if c < "0" or c > "9":
			return -1
	return whole.to_int() * SATS + rest.rpad(8, "0").to_int()


static func plain(sats: int) -> String:
	@warning_ignore("integer_division")
	var whole := str(sats / SATS)
	var rest := str(sats % SATS).lpad(8, "0").rstrip("0")
	return whole if rest == "" else whole + "." + rest


## For reading: 1,234.5678. Four places are enough, but for very small amounts.
static func show(sats: int) -> String:
	var parts := plain(sats).split(".")
	var rest := parts[1] if parts.size() == 2 else ""
	if sats >= 1000000:
		rest = rest.left(4).rstrip("0")
	return thousands(parts[0]) + ("" if rest == "" else "." + rest)


static func text(amount: Variant) -> String:
	return show(maxi(0, to_sats(amount)))


static func thousands(digits: Variant) -> String:
	var whole := str(digits)
	var shown := ""
	while whole.length() > 3:
		shown = "," + whole.right(3) + shown
		whole = whole.left(-3)
	return whole + shown


## What a multiple of the bet comes to, never rounded up.
static func times(multiple: float, bet: int, rate := 1.0) -> int:
	return floori(bet * multiple * rate + 1e-4)


## "2.5x"
static func factor(value: float) -> String:
	return thousands_of(value) + "x"


static func thousands_of(value: float) -> String:
	return show(roundi(value * 100.0) * 1000000)
