from test_web_product import BrowserClient, signed_in
from app.webapp import product


def test_visitors_get_product_introduction_with_real_auth_routes(signed_in):
    coach, athlete, profile, _ = signed_in
    with BrowserClient(product.app, base_url='http://localhost') as visitor:
        for path in ('/', '/welcome'):
            page = visitor.get(path)
            assert page.status_code == 200 and page.url.path == path
            assert 'Больше внимания' in page.text
            assert 'class="public landing-page"' in page.text
            assert 'aria-label="Вход и регистрация"' in page.text
            assert '<form' not in page.text
            assert 'Тестовый тренер' not in page.text and 'Тестовый спортсмен' not in page.text
            assert 'href="/login"' in page.text and 'href="/register"' in page.text
            assert 'href="/activate"' in page.text and 'href="/login?role=athlete"' in page.text
        assert 'Войти как тренер' in visitor.get('/login').text
        assert 'Создать кабинет тренера' in visitor.get('/register').text
        assert 'Код приглашения' in visitor.get('/activate').text
        assert visitor.get('/settings').url.path == '/login'
    assert coach.get('/').context['view'] == 'overview'
    assert athlete.get('/').url.path == profile
    assert 'Больше внимания' in coach.get('/welcome').text


def test_logout_returns_to_welcome_without_leaving_access_to_cabinet(signed_in):
    coach, _, _, _ = signed_in
    token = coach.cookies.get(product.COOKIE)
    # Cancelling the confirmation still preserves the authenticated session.
    assert 'Выйти из аккаунта?' in coach.get('/logout').text
    assert coach.cookies.get(product.COOKIE) == token
    assert coach.get('/settings').status_code == 200
    page = coach.post('/logout', data={'confirm':'yes'})
    assert page.url.path == '/' and 'Больше внимания' in page.text
    assert not coach.cookies.get(product.COOKIE)
    assert coach.get('/settings').url.path == '/login'
