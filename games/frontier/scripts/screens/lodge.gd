class_name LodgeScreen
extends UiScreen
## The lodge: borrowing, savings, town bonds, and what others could not pay back.

const TABS := [["borrow", "Borrow", "lodge"], ["savings", "Savings", "granary"], ["offers", "For sale", "key"]]
## Falling prices are fetched again this often while they are on the screen.
const PRICES_AGAIN := 10.0

var tab := "borrow"
var form := LodgeForm.new()
var _is_form_open := false
var _list := UiScroll.new(10)
var _wait := 0.0
## What is on the screen, and what was replaced while a sheet that it opened was still in use.
var _parts: Array[Control] = []
var _old: Array[Control] = []
var _sheet: UiSheet
var _fixed := LodgeFixed.new()
var _bonds := LodgeBonds.new()


func _init() -> void:
	super()
	title = "Lodge"
	add_child(_list)
	form.sheet_wanted.connect(_open_sheet)
	_fixed.sheet_wanted.connect(_open_sheet)
	_bonds.sheet_wanted.connect(_open_sheet)
	form.borrowed.connect(func() -> void:
		_is_form_open = false
		_list.scroll_vertical = 0
		draw_state())


func _notification(what: int) -> void:
	if what == NOTIFICATION_PREDELETE:
		for part: Control in [form] + _old:
			if is_instance_valid(part) and part.get_parent() == null:
				part.free()


func _process(delta: float) -> void:
	if _old and not Town.busy and not is_instance_valid(_sheet):
		for part in _old:
			part.queue_free()
		_old.clear()
	_wait += delta
	if _wait >= PRICES_AGAIN:
		_wait = 0.0
		if tab == "offers" and LodgeOffers.has_sale() and not Town.busy:
			Town.fetch()


func show_tab(next: String) -> void:
	tab = next
	_list.scroll_vertical = 0
	draw_state()


func open_form(is_open := true) -> void:
	_is_form_open = is_open
	draw_state()


func draw_state() -> void:
	if form.get_parent():
		form.get_parent().remove_child(form)
	for part in _parts:
		_list.body.remove_child(part)
	_old += _parts
	_parts = []
	UiTheme.clear(_list.body)
	if not Town.state.get("lodge", {}).has("prices"):
		_list.body.add_child(UiTheme.label("The lodge is not open yet.", UiTheme.BODY, UiTheme.MUTED, true))
		return
	_draw_tabs()
	match tab:
		"savings":
			_show(LodgeSavings.new())
			_fixed.draw(_list.body)
			_bonds.draw(_list.body)
		"offers":
			_show(LodgeOffers.new())
		_:
			_draw_borrow()


func _show(part: Control) -> void:
	part.connect("sheet_wanted", _open_sheet)
	_parts.append(part)
	_list.body.add_child(part)


func _open_sheet(sheet: UiSheet) -> void:
	_sheet = sheet
	sheet_wanted.emit(sheet)


func _draw_tabs() -> void:
	var tabs := UiTheme.row(6)
	for one: Array in TABS:
		var button := UiTheme.wide_button(one[1], "Chosen" if tab == one[0] else "Quiet", show_tab.bind(one[0]))
		button.icon = Art.sprite(one[2])
		button.add_theme_constant_override("icon_max_width", 22)
		button.autowrap_mode = TextServer.AUTOWRAP_OFF
		tabs.add_child(button)
	_list.body.add_child(tabs)


func _draw_borrow() -> void:
	if Town.me().is_empty():
		_draw_how()
		_list.body.add_child(UiTheme.label("Sign in to borrow coins.", UiTheme.BODY, UiTheme.MUTED, true))
		return
	var loans: Array = Town.state.lodge.loans.duplicate()
	loans.sort_custom(func(a: Dictionary, b: Dictionary) -> bool: return a.status != "good" and b.status == "good")
	for loan: Dictionary in loans:
		_show(LodgeLoan.new(loan))
	if loans.is_empty():
		_draw_how()
	if loans.is_empty() or _is_form_open:
		_list.body.add_child(form)
		form.refresh()
		if not loans.is_empty():
			_list.body.add_child(UiTheme.wide_button("Not now", "Quiet", open_form.bind(false)))
	elif loans.size() < int(Town.state.lodge.most_loans):
		_list.body.add_child(UiTheme.wide_button("Take out another loan", "Button", open_form))
	if not loans.is_empty():
		_draw_how()


func _draw_how() -> void:
	var how := LodgeWords.panel(_list.body, "lodge", "How borrowing works")
	how.add_child(LodgeWords.small("Need coins now, but don't want to sell? Leave a quib or goods as security and borrow coins against them. "
		+ "Pay back when you like, with interest for the time, and your security is free again."))
	how.add_child(LodgeWords.small("Interest is %s a year right now. The coins come from the savings of other players and of the town." % LodgeWords.percent(Town.state.lodge.rate)))
