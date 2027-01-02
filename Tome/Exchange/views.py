"""The pages of Quib Exchange. Trading happens in the market of the site; these pages only lead there or place the same orders."""
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from Casino import shared_games
from Casino.models import SharedGame
from Listings import shared_markets
from Listings.models import TradingPair
from Frontier.house import lending
from Chain.chain import EVR, NodeUnavailable, ChainError, balance, coin_data, to_amount, user_addresses
from Chain.issuer import get_issuer
from Chain.models import ChainAction
from Chain.page import announce, attempt, chain_view
from Quibloom.coin import fee_for
from Tome.rpc_client import get_current_network_mode
from User.password_check import password_required
from Wallet.addresses import public_address

from . import companies, earnings, fees, founding, payroll, rules, trade, work
from .models import Bet, Company, Handover, Job, Notice, Payout, Term

PAST_SHOWN = 6
REISSUE_COST = 100
GROWTH = ((0, 'Pay all of it out'), (25, 'A quarter into growth'), (50, 'Half into growth'), (75, 'Three quarters into growth'), (100, 'All of it into growth'))


def _company(company_id):
    company = Company.objects.here().filter(pk=company_id).select_related('founder', 'manager', 'vault', 'chief').first()
    if company is None:
        raise Http404('This company is not on the network that this site uses now.')
    return company


def one_url(company):
    return reverse('exchange_company', args=[company.pk])


def _evr(sats):
    return to_amount(int(sats or 0))


def _plain(done, coin, side):
    text = f'You {"bought" if side == "buy" else "sold"} {done.filled_quantity.normalize():f} {coin} at {done.average_price.normalize():f} EVR on average.'
    return f'{text} {done.problem}'.strip()


# ---------- The floor ----------

@require_GET
@chain_view
def home(request):
    rows = [_row(company) for company in Company.objects.here().exclude(status=Company.CLOSED)]
    mine = {}
    if request.user.is_authenticated:
        mine = {
            'jobs': [{'job': job, **work.describe(job.quib)} for job in work.open_jobs(request.user).filter(company__network_mode=get_current_network_mode())],
            'bets': [trade.bet_state(bet) for bet in _open_bets(request.user)] ,
            'paid': _paid_to(request.user),
        }
    season = Term.objects.filter(company__in=[row['company'].pk for row in rows], ended_at=None).order_by('-started_at').first()
    return render(request, 'exchange/home.html', {
        'rows': rows, 'season': season, 'elsewhere': _elsewhere(),
        **mine,
    })


def _elsewhere():
    """Companies of other copies of the site, with the market where their coin can be traded from here."""
    found = list(shared_games.open_elsewhere().filter(kind=SharedGame.EXCHANGE)[:shared_games.SHOWN])
    if not found:
        return found
    network = get_current_network_mode()
    markets = {one.base_token: reverse('shared_market', args=[one.slug]) for one in shared_markets.markets(network) if one.quote_token == EVR}
    here = TradingPair.objects.filter(network_mode=network, quote_token=EVR, is_active=True, base_token__in=[one.coin for one in found])
    markets.update({pair.base_token: reverse('dex_orderbook', args=[pair.pair_slug]) for pair in here})
    for one in found:
        one.market_url = markets.get(one.coin)
    return found


def _row(company):
    term, last = company.term, company.company_terms.exclude(ended_at=None).first()
    return {
        'company': company, 'term': term, 'pair': earnings.market_of(company), 'last_price': earnings.last_price(company), 'last': last and _report(last),
        'quibs': company.jobs.filter(ended_at=None, kind=Job.WORK).count(),
        'wanted': dict(Company.TRADES)[term.wanted] if term else '',
    }


def _report(term):
    """What the report of an earnings day says, as amounts."""
    result = term.result
    parts = {f'{coin}_{kind}': _evr(result.get(coin, {}).get(kind)) for coin in ('evr', 'coin') for kind in ('holder', 'worker')}
    total = parts['evr_holder'] + parts['evr_worker'] + _evr(result.get('growth'))
    held = _evr(result.get('held'))
    return {
        'term': term, **parts, 'growth': _evr(result.get('growth')), 'total': total, 'fees': _evr(result.get('fees')), 'volume': _evr(result.get('volume')),
        'each': (parts['evr_holder'] / held) if held else None, 'raw': result,
        'bought': _evr(sum(term.purchases.values_list('evr_sats', flat=True))), 'made_total': total > 0,
        'wage_coin': result.get('root_payroll', {}).get('coin', ''),
        'wage_worker': _evr(result.get('root_payroll', {}).get('worker')),
        'wage_refund': _evr(result.get('root_payroll', {}).get('refund')),
    }


def _paid_to(user):
    """What somebody got from companies so far, in EVR."""
    addresses = user_addresses(user)
    sats = Payout.objects.filter(address__in=addresses, coin=EVR, payroll=False, term__company__network_mode=get_current_network_mode()).exclude(action=None).values_list('sats', flat=True)
    return _evr(sum(sats))


def _open_bets(user):
    return Bet.objects.filter(user=user, company__network_mode=get_current_network_mode(), loan__status='active').select_related('company', 'loan__market', 'loan__open_action', 'user')


@require_GET
def how(request):
    return render(request, 'exchange/how.html', {'rules': rules, 'terms': rules.TERMS})


# ---------- A company ----------

@require_GET
@chain_view
def company(request, company_id):
    one = _company(company_id)
    row = _row(one)
    past = [_report(term) for term in one.company_terms.exclude(ended_at=None)[:PAST_SHOWN]]
    context = {
        **row, 'past': past, 'used_in': companies.used_in(one), 'has_most': one.largest.get('has_most'),
        'top_percent': one.largest.get('percent'), 'top_address': one.largest.get('address'), 'handovers': Handover.objects.filter(company=one),
        'manager_address': public_address(one.manager, one.network_mode), 'founder_address': public_address(one.founder, one.network_mode),
        'working': row['quibs'], 'growth_choices': GROWTH, 'lending': trade.lending_market(one), 'fee': one.terms['fee'], 'days': one.terms['days'],
        'chief_name': one.chief and work.name_of(one.chief), 'growth_waiting': _evr(one.growth_sats),
    }
    if row['term']:
        context['lunch'] = rules.lunch_price(one, row['term'])
        context['workers_part'] = rules.workers_percent(one, row['term'])
    context['setting_up'] = founding.setting_up(one)
    try:
        context['payroll'] = payroll.shown(one)
    except ChainError as exc:
        context['payroll_problem'] = str(exc)
    try:
        data = coin_data(one.coin)
        context.update(supply=Decimal(str(data['amount'])), can_grow=bool(int(data.get('reissuable') or 0)))
        if request.user.is_authenticated:
            context.update(_mine(request.user, one, row['term']))
    except NodeUnavailable as exc:
        context['node_problem'] = str(exc)
    except ChainError:
        if not context['setting_up']:
            raise
        context['node_problem'] = 'Its new coin is on the network after the next block.'
    return render(request, 'exchange/company.html', context)


def _mine(user, company, term):
    held = balance(user_addresses(user), company.coin)
    found = {
        'held': held, 'evr_held': balance(user_addresses(user), EVR), 'runs': user.pk == company.manager_id, 'founded': user.pk == company.founder_id,
        'gave_back': user.pk == company.stepped_down_id, 'ballot': company.ballots.filter(user=user).first(),
        'bets': [trade.bet_state(bet) for bet in _open_bets(user).filter(company=company)],
        'can_run': user.pk in (company.manager_id, company.founder_id, company.stepped_down_id) or companies.owns_coin(user, company.coin),
        'candidates': [{'quib': job.quib, 'name': work.name_of(job.quib)} for job in company.jobs.filter(ended_at=None, kind=Job.WORK).select_related('quib')[:50]],
    }
    if company.payroll_coin:
        rows = Payout.objects.filter(term__company=company, payroll=True, kind=Payout.WORKER,
                                     coin=company.payroll_coin, address__in=user_addresses(user))
        found['my_wages_paid'] = _evr(sum(rows.filter(action__status=ChainAction.STATUS_CONFIRMED).values_list('sats', flat=True)))
        found['my_wages_owed'] = _evr(sum(rows.exclude(action__status=ChainAction.STATUS_CONFIRMED).values_list('sats', flat=True)))
    if term is None:
        return found
    jobs = {job.quib_id: job for job in work.open_jobs(user)}
    quibs = []
    for quib in work.quibs_of(user, company.network_mode):
        job = jobs.get(quib.pk)
        effort = job and job.efforts.filter(term=term).select_related('lunch').first()
        here = job and job.company_id == company.pk
        quibs.append({
            **work.describe(quib), 'job': job, 'is_here': here, 'had_lunch': bool(here and work.has_lunch(effort)),
            'fits': work.talent_of(quib) == company.trade, 'is_wanted': work.talent_of(quib) == term.wanted,
        })
    looked = work.researched(user, term)
    clue = rules.clue(term, user.pk, looked, fees.earned(term))
    return {**found, 'quibs': quibs, 'clue': clue and [_evr(part) for part in clue], 'research_hours': looked // 3600}


# ---------- Trading ----------

@login_required
@require_POST
@password_required('trade', recent_ok=True)
def trade_coin(request, company_id):
    one, side = _company(company_id), request.POST.get('side')
    done = attempt(request, trade.trade, request.user, one, side, request.POST.get('quantity'))
    if done:
        (messages.success if not done.remaining_quantity else messages.warning)(request, _plain(done, one.coin, side))
    return redirect(f'{one_url(one)}#trade')


@login_required
@require_http_methods(['GET', 'POST'])
@password_required('buy a slice of every company', recent_ok=True)
def basket(request):
    if request.method == 'POST':
        found = attempt(request, trade.buy_basket, request.user, request.POST.get('evr'))
        if found:
            return render(request, 'exchange/basket.html', {'found': found, 'is_done': True, 'spent': sum(one.paid for one in found.slices)})
        return redirect('exchange')
    if 'evr' not in request.GET:
        return redirect('exchange')
    found = attempt(request, trade.basket, request.user, request.GET.get('evr'))
    if found is None:
        return redirect('exchange')
    return render(request, 'exchange/basket.html', {'found': found, 'evr_typed': request.GET.get('evr'), 'network_fees': trade.KEPT_FOR_FEES * len(found.slices)})


# ---------- Quibs ----------

@login_required
@require_POST
def start_job(request, company_id):
    one = _company(company_id)
    job = attempt(request, work.start, request.user, one, request.POST.get('quib'), request.POST.get('kind'))
    if job:
        doing = 'works for' if job.kind == Job.WORK else 'looks into'
        messages.success(request, f'{work.name_of(job.quib)} {doing} {one.title} now. Keep it in your wallet, or it stops.')
    return redirect(f'{one_url(one)}#quibs')


@login_required
@require_POST
def stop_job(request, job_id):
    job = attempt(request, work.stop, request.user, job_id)
    if job is None:
        return redirect('exchange')
    messages.success(request, f'{work.name_of(job.quib)} rests now. What it did until now still counts on the next earnings day.')
    return redirect(f'{one_url(job.company)}#quibs')


@login_required
@require_POST
@password_required('pay for lunch', recent_ok=True)
def lunch(request, job_id):
    job = get_object_or_404(Job, pk=job_id, user=request.user)
    action = attempt(request, work.buy_lunch, request.user, job_id, request.POST.get('price'))
    if action:
        announce(request, action, f'{work.name_of(job.quib)} had lunch and works harder until the earnings day.')
    return redirect(f'{one_url(job.company)}#quibs')


def _funding_summary(request):
    one = _company(request.resolver_match.kwargs['company_id'])
    coin = one.payroll_coin or one.coin
    return (f'Contribute {request.POST.get("amount", "0")} {coin} to the wages of '
            f'{one.title}, and {request.POST.get("fee_reserve", "0")} EVR for its network fees, plus this transfer fee.')


@login_required
@require_POST
@password_required('fund this company’s worker wages', summarize=_funding_summary)
def fund_wages(request, company_id):
    one = _company(company_id)
    action = attempt(request, payroll.fund, request.user, one, request.POST.get('amount'), request.POST.get('fee_reserve'))
    if action:
        announce(request, action, 'Your contribution is on its way. Only confirmed contributions can be set aside for wages.')
    return redirect(f'{one_url(one)}#payroll')


@login_required
@require_POST
def vote(request, company_id):
    one = _company(company_id)
    if attempt(request, companies.vote, request.user, one, request.POST.get('growth'), request.POST.get('chief') or None):
        messages.success(request, 'Your vote is in. It counts by the coins you have, on every earnings day until you change it.')
    return redirect(f'{one_url(one)}#vote')


# ---------- Betting on a fall ----------

@login_required
@require_http_methods(['GET', 'POST'])
@chain_view
@password_required('borrow for this bet', recent_ok=True)
def fall(request, company_id):
    one = _company(company_id)
    market = trade.lending_market(one)
    typed = request.POST if request.method == 'POST' else request.GET
    amount, locked, terms = typed.get('amount', ''), typed.get('locked', ''), None
    if request.method == 'POST':
        try:
            most = Decimal(request.POST.get('most_rate', ''))
        except InvalidOperation:
            most = Decimal(0)
        bet = attempt(request, trade.start_bet, request.user, one, amount, locked, most)
        if bet:
            announce(request, bet.loan.open_action, f'You borrowed {bet.loan.principal.normalize():f} {one.coin}. Sell them as soon as the loan is final.')
            return redirect(f'{one_url(one)}#bets')
    elif amount and locked:
        terms = attempt(request, trade.quote_bet, one, amount, locked)
    context = {'company': one, 'market': market, 'amount': amount, 'locked': locked, 'terms': terms, 'pair': earnings.market_of(one)}
    try:
        context.update(price=lending.current_price(one.coin), evr_held=balance(user_addresses(request.user), EVR))
        if market:
            context['left'] = lending.market_state(market).cash
    except NodeUnavailable as exc:
        context['node_problem'] = str(exc)
    return render(request, 'exchange/fall.html', context)


@login_required
@require_POST
@password_required('go on with this bet', recent_ok=True)
def bet_step(request, bet_id):
    bet = get_object_or_404(Bet, pk=bet_id, user=request.user)
    text = attempt(request, trade.next_step, request.user, bet_id, request.POST.get('step'))
    if text:
        messages.success(request, text)
    return redirect(f'{one_url(bet.company)}#bets')


# ---------- Founding and running ----------

def _values(request, terms, is_new=False):
    """A new company can leave the price of lunch to the site."""
    return [
        {'setting': one, 'value': terms.get(one.key, '' if is_new and one.key == 'lunch' else f'{one.default}'), 'can_be_empty': is_new and one.key == 'lunch'}
        for one in rules.TERMS
    ]


def _founding(request):
    """One line about what starting the company is about to cost, for the password prompt."""
    costs = founding.costs()
    burned = costs['new_cost'] if request.POST.get('kind') == 'new' else costs['change_cost']
    return f'Starting the company costs {costs["fee"].normalize():f} EVR, {burned.normalize():f} EVR that Evrmore burns, and the network fee.'


@login_required
@require_http_methods(['GET', 'POST'])
@password_required('start a company', recent_ok=True, summarize=_founding)
@chain_view
def found(request):
    post = request.POST
    if request.method == 'POST':
        if post.get('kind') == 'new':
            one = attempt(
                request, companies.found_new, request.user, post.get('coin_name'), post.get('supply'), post.get('units'),
                post.get('title'), post.get('about'), post.get('trade'), post,
            )
        else:
            one = attempt(request, companies.found, request.user, post.get('coin'), post.get('title'), post.get('about'), post.get('trade'), post)
        if one:
            messages.success(request, (
                f'{one.title} is starting. It is open once its transaction is in a block, in about a minute. Its coin trades in the market '
                f'of the site, and the company earns {one.terms["fee"]}% of each trade there.'
            ))
            return redirect(one_url(one))
    context = {
        'trades': Company.TRADES, 'typed': post, 'fields': _values(request, post, is_new=True),
        'chosen': post.get('coin') or request.GET.get('coin', ''), 'kind': post.get('kind') or ('existing' if request.GET.get('coin') else 'new'),
        'costs': founding.costs(), 'issuer': get_issuer(),
    }
    try:
        context['coins'], context['fixed'] = companies.coins_to_found_split(request.user)
        context['towns'] = companies.towns_to_list(context['coins'])
        context['evr_held'] = balance(user_addresses(request.user), EVR)
        context['costs']['fee_address'] = founding.fee_address()
    except NodeUnavailable as exc:
        context['node_problem'] = str(exc)
    except ChainError as exc:
        context['cannot'] = str(exc)
    return render(request, 'exchange/found.html', context)


@login_required
@require_GET
@chain_view
def run(request, company_id):
    one = _company(company_id)
    user = request.user
    owns = companies.owns_coin(user, one.coin)
    if not owns and user.pk not in (one.manager_id, one.founder_id, one.stepped_down_id):
        messages.error(request, 'Only whoever runs this company or owns its coin can open that page.')
        return redirect(one_url(one))
    supply = Decimal(str(coin_data(one.coin)['amount']))
    new = companies.heir(one) if user.pk == one.founder_id else None
    return render(request, 'exchange/run.html', {
        'company': one, 'fields': _values(request, one.next_terms or one.terms), 'owns': owns, 'supply': supply, 'units': one.units,
        'runs': user.pk == one.manager_id, 'founded': user.pk == one.founder_id, 'gave_back': user.pk == one.stepped_down_id,
        'was_taken': one.manager_id != one.founder_id, 'why_not_more': companies.why_not_more(user, one, supply), 'reissue_cost': REISSUE_COST, 'can_claim': companies.can_claim(user, one),
        'heir_address': new and public_address(new, one.network_mode), 'top_percent': one.largest.get('percent'), 'term': one.term,
        'why_not_close': companies.why_not_close(user, one), 'handover_fee': fee_for(600), 'step': f'{Decimal(1).scaleb(-one.units):f}', 'is_open': one.status == Company.OPEN,
    })


DECISIONS = {
    'claim': (lambda request, one: companies.claim(request.user, one), 'You are the founder of this company now.'),
    'terms': (lambda request, one: companies.change(request.user, one, request.POST.get('about'), request.POST), 'Saved. New terms start after the next earnings day.'),
    'close': (lambda request, one: companies.close_down(request.user, one), 'The company closes on the next earnings day, when everything it earned is paid out.'),
    'step-down': (lambda request, one: companies.step_down(request.user, one), 'You gave the company back to its founder. Your coins are still yours.'),
    'step-up': (lambda request, one: companies.step_up(request.user, one), 'If you still have more than half of the coins on the next earnings day, you run the company again.'),
}


@login_required
@require_POST
def decide(request, company_id, what):
    one = _company(company_id)
    if what not in DECISIONS:
        raise Http404
    function, text = DECISIONS[what]
    if attempt(request, lambda: (function(request, one), True)):
        messages.success(request, text)
        if what == 'step-down' and request.user.pk != one.founder_id:
            return redirect(one_url(one))
    return redirect('exchange_run', one.pk)


@login_required
@require_POST
@password_required('make more of this coin')
def more(request, company_id):
    one = _company(company_id)
    action = attempt(request, companies.make_more, request.user, one, request.POST.get('amount'), request.POST.get('typed'))
    if action:
        announce(request, action, f'{action.details["amount"]} more {one.coin} are on their way to your wallet. The shareholders were told.')
    return redirect('exchange_run', one.pk)


@login_required
@require_POST
@password_required('hand this coin over for good')
def hand_over(request, company_id):
    one = _company(company_id)
    action = attempt(request, companies.hand_over, request.user, one, request.POST.get('address'), request.POST.get('typed'))
    if action:
        announce(request, action, f'You handed {one.coin} over. Its new owner was told.')
        return redirect(one_url(one))
    return redirect('exchange_run', one.pk)


@login_required
@require_POST
def close_notice(request, notice_id):
    notice = get_object_or_404(Notice, pk=notice_id, user=request.user)
    Notice.objects.filter(pk=notice.pk, seen_at=None).update(seen_at=timezone.now())
    return redirect(one_url(notice.company) if notice.company.network_mode == get_current_network_mode() else 'exchange')
