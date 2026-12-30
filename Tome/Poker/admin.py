from django.contrib import admin

from .models import PokerHandRecord, PokerSeat, PokerTable


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PokerTable)
class PokerTableAdmin(ReadOnlyAdmin):
    list_display = ('id', 'name', 'host', 'house', 'buy_in_sats', 'entry_evr', 'status', 'winner', 'prize_status', 'created_at')
    list_filter = ('status', 'prize_status')
    search_fields = ('name', 'host__username', 'prize_txid')
    # The state holds everyone's hidden cards and the next seed while a game is on.
    exclude = ('state',)


@admin.register(PokerSeat)
class PokerSeatAdmin(ReadOnlyAdmin):
    list_display = ('id', 'table', 'player', 'entry_status', 'place', 'joined_at', 'left_at')
    list_filter = ('entry_status',)
    search_fields = ('player__username', 'entry_txid', 'refund_txid')


@admin.register(PokerHandRecord)
class PokerHandRecordAdmin(ReadOnlyAdmin):
    list_display = ('table', 'number', 'created_at')

    def get_queryset(self, request):
        # Folded cards stay hidden, even from staff who may be playing, until the game is over.
        return super().get_queryset(request).filter(table__finished_at__isnull=False)
