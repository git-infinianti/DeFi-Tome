class_name FairSheet
extends UiSheet
## How a player can tell that the draws are fair: the fingerprint, their own word, and the secret once it is out.


static func of(table: TableScreen) -> FairSheet:
	var sheet := FairSheet.new("How you can tell it's fair")
	sheet._fill(table)
	return sheet


static func revealed(row: Dictionary) -> FairSheet:
	var rounds := int(row.rounds)
	var sheet := FairSheet.new("The secret of your last %s" % ("round" if rounds == 1 else "%d rounds" % rounds))
	sheet._fact("Secret", row.secret)
	sheet._fact("Your word", row.word)
	sheet._fact("Fingerprint", row.commitment)
	sheet.body.add_child(UiTheme.label("Open any of these rounds to see it checked.", UiTheme.BODY, UiTheme.MUTED))
	sheet.add_button("See my rounds", "Button", Casino.go.bind("rounds"))
	return sheet


func _fill(table: TableScreen) -> void:
	body.add_child(UiTheme.label("Before you bet, the site picks a secret for this row of rounds and shows you its fingerprint, so it can't change the secret later. Your own word is mixed in, and the two together decide every result.", UiTheme.BODY, UiTheme.MUTED))
	var book: Dictionary = table.state.get("book", {})
	_fact("Fingerprint of this row", book.get("commitment", "..."))
	_fact("Rounds played in this row", str(int(book.get("rounds", 0))))
	body.add_child(UiTheme.title("Your word", UiTheme.BODY))
	var field := word_field(table.book_word(), book.get("word", "") != "")
	field.text_changed.connect(func(text: String) -> void: table.word = text)
	body.add_child(field)
	body.add_child(UiTheme.label("It's fixed for this row of rounds. A new row gets a new one." if not field.editable
		else "Change it to anything you like. It's fixed from your first bet on.", UiTheme.SMALL, UiTheme.MUTED))
	var show := add_button("Show the secret and start a new row", "Button", table.reveal)
	show.disabled = int(book.get("rounds", 0)) == 0 or table.busy != "" or table.is_open()


static func word_field(text: String, is_fixed := false) -> LineEdit:
	var field := LineEdit.new()
	field.text = text
	field.max_length = 64
	field.editable = not is_fixed
	field.custom_minimum_size.y = UiTheme.TOUCH
	return field


func _fact(what: String, text: String) -> void:
	body.add_child(UiTheme.title(what, UiTheme.SMALL, UiTheme.MUTED))
	var line := UiTheme.label(text, UiTheme.SMALL)
	line.autowrap_mode = TextServer.AUTOWRAP_ARBITRARY
	body.add_child(line)
