from app.notifier import should_notify, format_notification


def test_notify_on_drop_enabled():
    assert should_notify(old=100.0, new=90.0, notify_on_drop=True, target_price=None, target_pct=None)


def test_no_notify_when_disabled_and_no_target():
    assert not should_notify(old=100.0, new=90.0, notify_on_drop=False, target_price=None, target_pct=None)


def test_no_notify_when_price_rises():
    assert not should_notify(old=80.0, new=90.0, notify_on_drop=True, target_price=None, target_pct=None)


def test_notify_target_price():
    assert should_notify(old=60.0, new=49.0, notify_on_drop=False, target_price=50.0, target_pct=None)


def test_no_notify_target_price_not_reached():
    assert not should_notify(old=60.0, new=51.0, notify_on_drop=False, target_price=50.0, target_pct=None)


def test_notify_target_percentage():
    # drops 15%, threshold 10%
    assert should_notify(old=100.0, new=85.0, notify_on_drop=False, target_price=None, target_pct=10.0)


def test_no_notify_target_percentage_not_reached():
    # drops 5%, threshold 10%
    assert not should_notify(old=100.0, new=95.0, notify_on_drop=False, target_price=None, target_pct=10.0)


def test_format_notification_contains_prices():
    msg = format_notification(name="Teclado", old_price=89.99, new_price=74.99, url="https://amazon.es/dp/X")
    assert "Teclado" in msg
    assert "74,99" in msg
    assert "89,99" in msg
    assert "https://amazon.es" in msg


def test_first_check_notifies_only_if_target_reached():
    assert should_notify(old=None, new=40.0, notify_on_drop=True, target_price=50.0, target_pct=None)
    assert not should_notify(old=None, new=60.0, notify_on_drop=True, target_price=50.0, target_pct=None)
    assert not should_notify(old=None, new=40.0, notify_on_drop=True, target_price=None, target_pct=None)


def test_historic_low_notifies_without_settings():
    assert should_notify(old=100.0, new=95.0, notify_on_drop=False, target_price=None, target_pct=None, historic_low=True)
    assert not should_notify(old=100.0, new=105.0, notify_on_drop=False, target_price=None, target_pct=None, historic_low=True)


def test_format_notification_currency_and_historic_low():
    msg = format_notification("X", 10.0, 8.0, "https://u", currency="USD", historic_low=True)
    assert "8,00 $" in msg and "Mínimo histórico" in msg


def test_format_notification_first_check_has_no_previous_price():
    assert "anterior" not in format_notification("X", None, 8.0, "https://u")


def test_telegram_logs_and_retries_on_failure(monkeypatch):
    from app import notifier
    monkeypatch.setattr(notifier.settings, "telegram_bot_token", "t")
    calls = []

    class R:
        ok = False
        status_code = 500

    monkeypatch.setattr(notifier.req, "post", lambda *a, **k: calls.append(1) or R())
    assert notifier.send_telegram_message("1", "hi") is False
    assert len(calls) == 2
