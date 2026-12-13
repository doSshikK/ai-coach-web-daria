import re
import pytest

from app.webapp import product, product_store as store
from test_web_product import BrowserClient, signed_in


@pytest.mark.parametrize('role', ['coach', 'athlete'])
def test_password_change_keeps_current_login_and_revokes_other_logins(signed_in, role):
    coach, athlete, profile, _ = signed_in
    client = coach if role == 'coach' else athlete
    account_id = 1 if role == 'coach' else 2
    old_password = 'test-' + role + '-passphrase'
    new_password = 'Newpass8'
    login = role + '-test'
    with BrowserClient(product.app, base_url='http://localhost') as second:
        second.post('/login', data={'login':login, 'password':old_password, 'role':role})
        page = client.get('/account')
        assert page.status_code == 200 and 'name="current_password"' in page.text
        with store.connection() as db:
            before=db.execute('SELECT password_hash FROM accounts WHERE id=%s',(account_id,)).fetchone()['password_hash']
        changed=client.post('/account/password',data={'current_password':old_password,'new_password':new_password,'confirm_password':new_password})
        assert changed.status_code == 200 and 'Пароль изменён' in changed.text
        assert old_password not in changed.text and new_password not in changed.text
        assert client.get('/').url.path != '/login'
        assert second.get('/').url.path == '/login'
        assert (athlete if role == 'coach' else coach).get('/').url.path != '/login'
        assert second.post('/login',data={'login':login,'password':old_password,'role':role}).status_code == 401
        assert second.post('/login',data={'login':login,'password':new_password,'role':role}).status_code == 200
        with store.connection() as db:
            after=db.execute('SELECT password_hash FROM accounts WHERE id=%s',(account_id,)).fetchone()['password_hash']
        assert before != after and new_password not in after
        assert product.password_hash(new_password,bytes.fromhex(after.split(':')[0]))==after


@pytest.mark.parametrize('current,new,confirm,status', [
    ('incorrect-current-passphrase','new-test-passphrase','new-test-passphrase',400),
    ('test-coach-passphrase','1234567','1234567',422),
    ('test-coach-passphrase','new-test-passphrase','different-new-passphrase',422),
    ('test-coach-passphrase','test-coach-passphrase','test-coach-passphrase',422),
    ('test-coach-passphrase',' '*12,' '*12,422),
])
def test_invalid_password_change_preserves_credentials_and_never_echoes_secrets(signed_in,current,new,confirm,status):
    coach,_,_,_=signed_in
    with store.connection() as db:
        before=db.execute('SELECT password_hash FROM accounts WHERE id=1').fetchone()['password_hash']
    response=coach.post('/account/password',data={'current_password':current,'new_password':new,'confirm_password':confirm})
    assert response.status_code==status
    assert current not in response.text
    if new.strip(): assert new not in response.text
    with store.connection() as db:
        assert db.execute('SELECT password_hash FROM accounts WHERE id=1').fetchone()['password_hash']==before


def test_password_change_requires_csrf_and_an_authenticated_account(signed_in):
    coach,_,_,_=signed_in
    values={'current_password':'test-coach-passphrase','new_password':'new-test-passphrase','confirm_password':'new-test-passphrase'}
    assert coach.post('/account/password',data={**values,'csrf':'invalid'}).status_code==403
    with BrowserClient(product.app,base_url='http://localhost') as visitor:
        assert visitor.get('/account').url.path=='/login'
        assert visitor.post('/account/password',data=values).url.path=='/login'


def test_demo_subscription_is_persistent_separate_and_reversible(signed_in):
    coach,_,_,_=signed_in
    assert 'Бесплатный доступ' in coach.get('/subscription').text
    page=coach.post('/subscription/demo',data={'action':'activate'})
    assert page.status_code==200 and 'AI Coach Pro · демо' in page.text
    assert 'Деньги не списываются' in page.text
    with store.connection() as db:
        before=db.execute('SELECT * FROM demo_subscriptions WHERE account_id=1').fetchone()
    coach.post('/subscription/demo',data={'action':'activate'})
    with store.connection() as db:
        assert db.execute('SELECT * FROM demo_subscriptions WHERE account_id=1').fetchone()==before
    with BrowserClient(product.app,base_url='http://localhost') as other:
        other.post('/register',data={'name':'Другой Тренер','login':'demo-private','password':'demo-private-passphrase'})
        assert 'Бесплатный доступ' in other.get('/subscription').text
        assert not other.get('/subscription').context['demo_active']
    assert coach.get('/subscription').context['demo_active']
    canceled=coach.post('/subscription/demo',data={'action':'cancel'})
    assert canceled.status_code==200 and 'Бесплатный доступ' in canceled.text
    assert not coach.get('/subscription').context['demo_active']


def test_expired_demo_subscription_is_not_active(signed_in):
    coach,_,_,_=signed_in
    coach.post('/subscription/demo',data={'action':'activate'})
    with store.connection() as db,store.write(db):
        db.execute('UPDATE demo_subscriptions SET activated_at=activated_at-40*86400,expires_at=expires_at-40*86400 WHERE account_id=1')
    assert not coach.get('/subscription').context['demo_active']


def test_athlete_is_invited_without_own_subscription_and_cannot_activate_a_coach_tariff(signed_in):
    coach,athlete,_,_=signed_in
    page=athlete.get('/account')
    assert 'Подписка и доступ' not in page.text
    assert 'Мой доступ' not in page.text and 'Пароль и доступ' not in page.text
    assert 'href="/subscription"' not in page.text
    assert 'Не менее 8 символов.' in page.text
    assert athlete.get('/subscription').url.path=='/account'
    assert 'Подписка и доступ' in coach.get('/profile').text
    assert athlete.post('/subscription/demo',data={'action':'activate'}).status_code==403
    assert coach.post('/subscription/demo',data={'action':'activate','csrf':'invalid'}).status_code==403
    with store.connection() as db:
        assert db.execute('SELECT COUNT(*) AS n FROM demo_subscriptions').fetchone()['n']==0


def test_registration_activation_and_login_accept_eight_character_passwords():
    with BrowserClient(product.app,base_url='http://localhost') as coach, BrowserClient(product.app,base_url='http://localhost') as athlete:
        registration={'name':'Тестовый Тренер','login':'eight-coach','password':'Coach888'}
        assert coach.post('/register',data={**registration,'password':'1234567'}).status_code==422
        assert coach.post('/register',data=registration).status_code==200
        created=coach.post('/athletes',data={'name':'Тестовый Спортсмен','sport':'Бег','goal':'Пробежать 5 км'})
        profile=created.url.path
        invited=coach.post(profile+'/invite')
        code=re.search(r'id="invite-code" readonly value="([^"]+)"',invited.text).group(1)
        credentials={'name':'Тестовый Спортсмен','login':'eight-athlete','password':'Sport888','code':code}
        assert athlete.post('/activate',data={**credentials,'password':'1234567'}).status_code==422
        assert athlete.post('/activate',data=credentials).status_code==200
        for client,login,password,role in ((coach,'eight-coach','Coach888','coach'),(athlete,'eight-athlete','Sport888','athlete')):
            client.post('/logout',data={'confirm':'yes'})
            assert client.post('/login',data={'login':login,'password':password,'role':role}).status_code==200
