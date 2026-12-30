class_name PaySheet
extends UiSheet
## What is about to be bought and everything it costs, before anything is paid.

signal back_asked

const FEW := 6  # more items get smaller lines, so that all fit on a small phone

var fee_label: Label
var held_label: Label
var problem_label: Label
var pay_button: Button
var receive_button: Button
var back_button: Button
var _paying := false


func _init(bottom_inset := 12.0) -> void:
	super("Buy these?", "", bottom_inset)
	var list := UiTheme.column(2)
	var items := Game.order()
	for id: String in items:
		list.add_child(_line("%d × %s" % [items[id], UiWords.item_name(id)], UiWords.price_of(id, items[id]), UiTheme.BODY if items.size() <= FEW else UiTheme.SMALL))
	body.add_child(list)
	body.add_child(UiTheme.title("Total: %s" % UiWords.coins(UiWords.order_total()), UiTheme.BODY, UiTheme.GLOW))
	fee_label = _small()
	held_label = _small()
	body.add_child(UiTheme.label(Game.pay_rule, UiTheme.SMALL, UiTheme.MUTED))
	problem_label = UiTheme.label("", UiTheme.BODY, UiTheme.WARN)
	body.add_child(problem_label)
	pay_button = add_button("Pay %s" % UiWords.coins(UiWords.order_total()), "Primary", _on_pay, false)
	pay_button.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	var foot := UiTheme.row(8)
	receive_button = UiTheme.button("Receive %s" % Game.evr_name, "Button", Game.receive_evr)
	back_button = UiTheme.button("Back to the bag", "Quiet", back_asked.emit)
	for b: Button in [receive_button, back_button]:
		b.size_flags_horizontal = SIZE_EXPAND_FILL
		foot.add_child(b)
	body.add_child(foot)
	refresh()


func _small() -> Label:
	var l := UiTheme.label("", UiTheme.SMALL, UiTheme.MUTED)
	body.add_child(l)
	return l


func _line(what: String, price: String, size: int) -> Control:
	var h := UiTheme.row(8)
	var name_label := UiTheme.label(what, size, UiTheme.TEXT, false)
	name_label.size_flags_horizontal = SIZE_EXPAND_FILL
	h.add_child(name_label)
	var price_label := UiTheme.label(price, size)
	price_label.autowrap_mode = TextServer.AUTOWRAP_OFF
	h.add_child(price_label)
	return h


func refresh() -> void:
	fee_label.text = "You also pay the network fee." if Game.fee == "" else "You also pay the network fee: about %s %s." % [Game.fee, Game.evr_name]
	held_label.text = "" if Game.wallet == "" else "In your wallet: %s" % UiWords.coins(Game.wallet)
	held_label.visible = held_label.text != ""
	var problem := UiWords.pay_problem()
	problem_label.text = problem
	problem_label.visible = problem != ""
	receive_button.visible = UiWords.lacks_fee()
	pay_button.disabled = problem != "" or _paying


## The site may ask for the password first. It shows the same total again.
func _on_pay() -> void:
	_paying = true
	pay_button.text = "One moment…"
	refresh()
	Game.buy()
