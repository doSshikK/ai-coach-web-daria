"""A checkout can be reviewed without creating a payment or granting a paid plan."""
import time
from app.webapp import product, product_store as store
from test_web_product import BrowserClient, signed_in


def test_subscription_and_profile_use_product_copy_and_checkout_navigation(signed_in):
    coach,_,_,_=signed_in
    page=coach.get('/subscription')
    assert page.status_code==200
    assert 'Тарифы и подписка' in page.text and 'История оплат' in page.text
    assert 'href="/subscription/checkout?plan=pro"' in page.text
    assert 'id="checkout-dialog"' in page.text
    assert '1\u00a0490\u00a0₽' in page.text
    assert 'До 50 активных спортсменов' in page.text
    assert '150 запусков ИИ за 30 дней' in page.text
    assert 'докупить 100 запусков ИИ за 490\u00a0₽' in page.text
    for path in ('/subscription','/subscription/checkout?plan=pro','/profile'):
        text=coach.get(path).text.lower()
        assert 'демо' not in text and 'учебный доступ' not in text and 'ненастоящ' not in text


def test_checkout_price_is_server_defined_and_payment_is_unavailable(signed_in):
    coach,_,_,_=signed_in
    page=coach.get('/subscription/checkout?plan=pro&price=1&period_days=365')
    assert page.status_code==200
    assert page.context['pro_plan']['price'] == 1490
    assert page.context['pro_plan']['period_days'] == 30
    assert 'Оплатить 1\u00a0490\u00a0₽' in page.text
    assert '150 запусков ИИ за 30 дней' in page.text
    assert 'type="button" disabled aria-describedby="payment-availability"' in page.text
    assert 'name="payment_method" value="card"' in page.text
    assert 'name="payment_method" value="sbp"' in page.text
    assert 'name="card_number"' not in page.text and 'name="cvc"' not in page.text
    assert 'Подписка активируется после успешной оплаты.' in page.text
    assert coach.get('/subscription/checkout?plan=unknown').status_code==422
    with store.connection() as db:
        assert db.execute('SELECT COUNT(*) AS n FROM demo_subscriptions').fetchone()['n']==0


def test_old_activation_route_cannot_grant_access_without_payment(signed_in):
    coach,_,_,_=signed_in
    assert coach.post('/subscription/demo',data={'action':'activate'}).status_code==410
    with store.connection() as db:
        assert db.execute('SELECT COUNT(*) AS n FROM demo_subscriptions').fetchone()['n']==0
    assert 'Пока нет оплаченных заказов' in coach.get('/subscription').text


def test_legacy_activation_is_not_presented_as_a_successful_payment(signed_in):
    coach,_,_,_=signed_in
    now=int(time.time())
    with store.connection() as db,store.write(db):
        db.execute('INSERT INTO demo_subscriptions VALUES (1,true,%s,%s)',(now,now+30*86400))
        before=db.execute('SELECT * FROM demo_subscriptions WHERE account_id=1').fetchone()
    page=coach.get('/subscription')
    assert 'Базовый <span class="badge positive">Активен</span>' in page.text
    assert 'Пока нет оплаченных заказов' in page.text
    coach.get('/subscription/checkout?plan=pro')
    with store.connection() as db:
        assert db.execute('SELECT * FROM demo_subscriptions WHERE account_id=1').fetchone()==before


def test_checkout_is_coach_only_and_requires_login(signed_in):
    _,athlete,_,_=signed_in
    assert athlete.get('/subscription/checkout?plan=pro').url.path=='/settings'
    with BrowserClient(product.app,base_url='http://localhost') as visitor:
        assert visitor.get('/subscription').url.path=='/login'
        assert visitor.get('/subscription/checkout?plan=pro').url.path=='/login'
