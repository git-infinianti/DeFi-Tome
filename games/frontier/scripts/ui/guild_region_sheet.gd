class_name GuildRegionSheet
extends UiSheet
## One region: who holds it, what it brought, who is about to win it, and a banner of one's own.

## The player wants to lock coins here. from_treasury: those of the guild.
signal plant(region: Dictionary, from_treasury: bool)
signal find_guild


func _init(region: Dictionary, guilds: Dictionary) -> void:
	super(region.name)
	# The numbers on the right stay clear of the scroll bar.
	_scroll.remove_child(body)
	var room := UiTheme.margin(body, 0)
	room.add_theme_constant_override("margin_right", 12)
	room.size_flags_horizontal = SIZE_EXPAND_FILL
	_scroll.add_child(room)
	var holder: Variant = region.holder
	var held := GuildLook.crest(holder, 48)
	if holder is Dictionary and not holder.has_ended:
		body.add_child(GuildLook.entry(held, "Held by " + holder.name, "They won it in the round before.", null, GuildLook.colour(holder).lightened(0.3)))
	elif holder is Dictionary:
		body.add_child(GuildLook.entry(held, "%s is no more" % holder.name, "Its members still get their part of this round."))
	else:
		body.add_child(GuildLook.entry(held, "Nobody holds it", "What it brings in this round goes to the chest of the town."))
	body.add_child(UiTheme.panel(GuildLook.entry(
		UiTheme.sprite("coin", 30), "%s so far this round" % GuildLook.coins(region.brought), GuildLook.SOURCES[region.key]), UiTheme.LINE, UiTheme.RAISED))
	body.add_child(GuildLook.heading("Who gets it next round"))
	if region.stands.is_empty():
		body.add_child(GuildLook.note("No banners yet. The first one wins it, unless somebody plants more."))
	for i in region.stands.size():
		body.add_child(_stand(region.stands[i], i == 0))
	if int(region.more):
		body.add_child(GuildLook.note("And %d more." % int(region.more)))
	body.add_child(Countdown.new(guilds.war.left, "Decided in %s", "Decided now", UiTheme.BODY, UiTheme.GOLD))
	_add_actions(region, guilds)
	body.add_child(GuildLook.note("Strength is coins times how long they stand, so planting early helps most. Quibs on guard add up to %d%%." % int(guilds.guard_bonus)))
	body.add_child(GuildLook.note(share_line(guilds)))


## What happens to the pay of a region, in one sentence.
static func share_line(guilds: Dictionary) -> String:
	var share := int(guilds.share)
	return "%d%% of what a region brings goes to the players whose banners won it, even if they have left the guild since, and %d%% to the treasury." % [
		share, 100 - share]


func _stand(one: Dictionary, is_first: bool) -> Control:
	var column := UiTheme.column(4)
	column.size_flags_horizontal = SIZE_EXPAND_FILL
	column.size_flags_vertical = SIZE_SHRINK_CENTER
	var head := UiTheme.row(6)
	head.add_child(UiTheme.title(one.name + (" (yours)" if one.is_mine else ""), UiTheme.BODY, UiTheme.GOLD if one.is_mine else UiTheme.TEXT))
	var strength := UiTheme.word(GuildLook.about(one.strength), UiTheme.BODY, UiTheme.TEXT, true)
	strength.size_flags_vertical = SIZE_SHRINK_CENTER
	head.add_child(strength)
	column.add_child(head)
	column.add_child(GuildBar.new(float(one.part), GuildLook.colour(one)))
	var text := "%s locked" % GuildLook.coins(one.coins)
	if float(one.bonus) >= 0.1:
		text += ", guards +%s%%" % Money.show(roundi(float(one.bonus) * 10.0) * 10000000)
	column.add_child(GuildLook.note(("Ahead. " if is_first else "") + text))
	var row := UiTheme.row(10)
	row.add_child(GuildLook.crest(one, 34))
	row.add_child(column)
	return row


func _add_actions(region: Dictionary, guilds: Dictionary) -> void:
	if Town.me().is_empty():
		add_button("Sign in to join a guild", "Primary", func() -> void: Town.site.go("login"))
		return
	if not guilds.mine is Dictionary:
		body.add_child(UiTheme.label("Only guilds can hold a region."))
		add_button("Find a guild", "Primary", func() -> void: find_guild.emit())
		return
	var has_one := Money.to_sats(region.mine) > 0
	var least := Money.to_sats(guilds.least)
	if has_one:
		body.add_child(UiTheme.line("banner", "Your banner here: %s" % GuildLook.coins(region.mine)))
	if Money.to_sats(region.treasury) > 0:
		body.add_child(UiTheme.line("banner", "From the treasury: %s" % GuildLook.coins(region.treasury)))
	var button := add_button("Strengthen your banner" if has_one else "Plant a banner", "Primary", func() -> void: plant.emit(region, false))
	if Town.has("coin") < least:
		button.disabled = true
		body.add_child(GuildLook.note("A banner takes at least %s." % GuildLook.coins(guilds.least)))
	if guilds.mine.is_leader and Money.to_sats(guilds.mine.treasury) >= least:
		add_button("Plant from the treasury: %s" % GuildLook.about(guilds.mine.treasury), "Quiet", func() -> void: plant.emit(region, true))
	var back := UiTheme.line("lock", "A banner is locked until a day after the round, in %s. Then all of it comes back by itself. You can't lose it." % Town.duration(
		maxf(0.0, float(guilds.war.back) - Town.since())))
	body.add_child(back)
