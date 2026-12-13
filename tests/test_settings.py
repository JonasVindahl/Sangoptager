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


def test_auto_balance_is_remembered(home):
    s = Settings()
    s.auto_balance = False
    s.save()
    assert Settings.load().auto_balance is False
