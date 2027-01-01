"""Hardening the casino's fee paths: rent the bank could not pay yet is still owed to the town."""
from datetime import timedelta
from unittest.mock import patch
from decimal import Decimal

from django.utils import timezone

from Chain.chain import EVR, to_sats
from Frontier.models import COIN

from . import district, play
from .models import District, House, Transfer
from .tests_district import DistrictCase


class RentShortfallTests(DistrictCase):
    def setUp(self):
        super().setUp()
        self.joined = self.join('1')
        self.arrive(self.anna, self.land, COIN, 100)
        self.ledger['anna', EVR] = to_sats(5)
        district.to_seat(self.house, self.anna, '50')
        self.confirm()
        for _round in range(10):
            self.spin(self.house, bet=1)
        self.payers.clear()

    def _leave_only(self, sats):
        house = House.objects.get(pk=self.house.pk)
        House.objects.filter(pk=house.pk).update(bank_sats=play.at_risk(house) + sats)

    def test_rent_the_bank_could_not_pay_is_still_owed(self):
        self.assertEqual(district.rent_due(self.joined)[0], to_sats('0.1'))
        self._leave_only(to_sats('0.04'))
        action = district.pay_rent(House.objects.get(pk=self.house.pk))
        self.assertEqual(Transfer.objects.get(action=action).amount, Decimal('0.04'))
        self.confirm()
        # The other 0.06 was not forgiven: it is paid the next time, once the bank has it.
        self._leave_only(to_sats(10))
        Transfer.objects.filter(kind=Transfer.KIND_RENT).update(created_at=timezone.now() - timedelta(days=1, seconds=1))
        self.assertEqual(district.rent_due(District.objects.get(pk=self.joined.pk))[0], to_sats('0.06'))
        with patch('Lucky.district.store_asset_metadata', wraps=lambda data: 'Qm' + 'a' * 44) as stored:
            action = district.pay_rent(House.objects.get(pk=self.house.pk))
        self.assertEqual(Transfer.objects.get(action=action).amount, Decimal('0.06'))
        statement = stored.call_args.args[0]
        self.assertEqual((statement['owed_before'], statement['due'], statement['paid'], statement['owed_after']), ('0.06', '0.06', '0.06', '0'))
        self.assertEqual(District.objects.get(pk=self.joined.pk).rent_owed_sats, 0)

    def test_a_refused_partial_rent_is_owed_in_full_again(self):
        from Chain.actions import fail_action
        self._leave_only(to_sats('0.04'))
        fail_action(district.pay_rent(House.objects.get(pk=self.house.pk)), 'no')
        self._leave_only(to_sats(10))
        self.assertEqual(district.rent_due(District.objects.get(pk=self.joined.pk))[0], to_sats('0.1'))
