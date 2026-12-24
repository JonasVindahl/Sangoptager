"""Indstillingerne i config.json."""

import json

from sangoptager.settings import Settings


def test_auto_balance_is_on_by_default_also_for_old_configs(home):
    """En config fra før v1.18.0 har ingen auto_balance. Auto er slået til,
    fordi det er den balance, der blev godkendt ved lytning."""
    s = Settings()
    s.save()
    with open(s.path, encoding="utf-8") as fh:
        data = json.load(fh)
    del data["auto_balance"]
    with open(s.path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    assert Settings.load().auto_balance is True


def test_old_balance_is_not_added_on_top_of_auto(home, caplog):
    """Til og med v1.17.0 var balancen absolut. Med Auto er den finjustering
    oven i det, Auto finder. En gammel kompensation (fx flyttet mod Stemme
    efter klip-advarslen i v1.17.0) ville ellers give 4 dB for meget stemme
    i første sang efter opdateringen, uden at nogen fik det at vide."""
    import logging

    s = Settings()
    s.balance = 0.65
    s.save()
    with open(s.path, encoding="utf-8") as fh:
        data = json.load(fh)
    del data["auto_balance"]
    with open(s.path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    with caplog.at_level(logging.INFO, logger="sangoptager"):
        loaded = Settings.load()
    assert loaded.auto_balance is True
    assert loaded.balance == 0.5
    assert any("0.65" in r.getMessage() for r in caplog.records)


def test_balance_with_auto_key_is_kept(home):
    s = Settings()
    s.balance = 0.65
    s.save()
    assert Settings.load().balance == 0.65


def test_auto_balance_is_remembered(home):
    s = Settings()
    s.auto_balance = False
    s.save()
    assert Settings.load().auto_balance is False


def test_tuning_is_remembered_and_the_ceiling_is_never_zero(home):
    s = Settings()
    s.tuned_on, s.tuned_mic, s.needs_tuning = "2026-12-23", "G-Track", True
    s.mic_ceiling = 0.0
    s.save()
    loaded = Settings.load()
    assert (loaded.tuned_on, loaded.tuned_mic, loaded.needs_tuning) == (
        "2026-12-23", "G-Track", True)
    assert loaded.mic_ceiling == 0.05
