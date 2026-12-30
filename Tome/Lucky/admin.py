from django.contrib import admin

from Quibloom.admin import ReadOnlyAdmin

from . import models


@admin.register(models.House)
class HouseAdmin(ReadOnlyAdmin):
    list_display = ('title', 'network_mode', 'coin', 'status', 'bank_sats', 'till_sats', 'created_by', 'created_at')
    list_select_related = ('created_by',)
    list_filter = ('network_mode', 'status')
    search_fields = ('title', 'coin')


@admin.register(models.Machine)
class MachineAdmin(ReadOnlyAdmin):
    list_display = ('title', 'house', 'game', 'coin', 'status', 'ran_empty', 'pool_sats', 'target_sats', 'owner', 'created_at')
    list_select_related = ('house', 'owner')
    list_filter = ('status', 'ran_empty', 'house')
    search_fields = ('title', 'coin')


@admin.register(models.Seat)
class SeatAdmin(ReadOnlyAdmin):
    list_display = ('id', 'house', 'user', 'balance_sats', 'updated_at')
    list_select_related = ('house', 'user')
    list_filter = ('house',)
    search_fields = ('user__username',)


@admin.register(models.Purse)
class PurseAdmin(ReadOnlyAdmin):
    list_display = ('id', 'seat', 'coin', 'balance_sats', 'updated_at')
    list_select_related = ('seat',)
    list_filter = ('seat__house',)
    search_fields = ('coin', 'seat__user__username')


@admin.register(models.Transfer)
class TransferAdmin(ReadOnlyAdmin):
    list_display = ('id', 'house', 'kind', 'coin', 'amount', 'evr', 'got', 'seat', 'machine', 'settled_at', 'action', 'created_at')
    list_select_related = ('house', 'seat', 'machine', 'action')
    list_filter = ('kind', 'house')
    search_fields = ('action__txid', 'proof_cid', 'seat__user__username')


@admin.register(models.Entry)
class EntryAdmin(ReadOnlyAdmin):
    list_display = ('id', 'seat', 'kind', 'coin', 'amount_sats', 'transfer', 'created_at')
    list_select_related = ('seat', 'transfer')
    list_filter = ('kind', 'seat__house')


@admin.register(models.Book)
class BookAdmin(ReadOnlyAdmin):
    # Whoever knows the secret of a book that is still in use knows its next results, so it is not here before it is revealed.
    fields = ('seat', 'commitment', 'word', 'rounds_count', 'revealed_at', 'revealed_secret', 'transfer', 'is_closed', 'created_at')
    readonly_fields = ('revealed_secret',)
    list_display = ('id', 'seat', 'commitment', 'rounds_count', 'revealed_at', 'created_at')
    list_select_related = ('seat',)
    list_filter = ('seat__house',)
    search_fields = ('commitment', 'seat__user__username')

    @admin.display(description='Secret')
    def revealed_secret(self, book):
        return book.secret if book.revealed_at else 'Not revealed yet'


@admin.register(models.Round)
class RoundAdmin(ReadOnlyAdmin):
    list_display = ('id', 'seat', 'game', 'machine', 'staked_sats', 'paid_sats', 'jackpot_sats', 'is_done', 'created_at')
    list_select_related = ('seat', 'machine')
    list_filter = ('is_done', 'game', 'seat__house')
    search_fields = ('seat__user__username',)


@admin.register(models.Trophy)
class TrophyAdmin(ReadOnlyAdmin):
    list_display = ('__str__', 'house', 'seat', 'level', 'status', 'created_at')
    list_select_related = ('house', 'seat')
    list_filter = ('status', 'level', 'house')
    search_fields = ('asset', 'title')


@admin.register(models.QuibGift)
class QuibGiftAdmin(ReadOnlyAdmin):
    list_display = ('id', 'house', 'quib', 'kind', 'amount_sats', 'item', 'day')
    list_select_related = ('house', 'quib')
    list_filter = ('kind', 'house')


@admin.register(models.Guest)
class GuestAdmin(ReadOnlyAdmin):
    list_display = ('address', 'network_mode', 'home', 'user', 'created_at')
    list_select_related = ('user',)
    search_fields = ('address', 'home')


@admin.register(models.SharedCasino)
class SharedCasinoAdmin(ReadOnlyAdmin):
    list_display = ('title', 'url', 'network_mode', 'coin', 'seen_at')
    search_fields = ('title', 'url')
