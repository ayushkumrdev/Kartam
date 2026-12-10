import pytest

from kartam_server import safety
from kartam_server.protocol import Action, Tool


def keys(*k):
    return Action(tool=Tool.PRESS_KEYS, args={"keys": list(k)})


@pytest.mark.parametrize("combo", [("ctrl", "alt", "del"), ("ctrl", "alt", "delete"),
                                   ("win", "l"), ("win", "r"), ("ctrl", "shift", "esc")])
def test_system_keys_are_blocked(combo):
    with pytest.raises(safety.Blocked):
        safety.check(keys(*combo))


@pytest.mark.parametrize("combo", [("alt", "f4"), ("win", "d"), ("ctrl", "t"), ("volume_up",)])
def test_normal_keys_pass(combo):
    assert not safety.check(keys(*combo)).needs_confirmation


def test_click_by_number_is_judged_by_what_it_is():
    from kartam_server import safety
    from kartam_server.protocol import Action, Tool
    screen = 'Things on screen (click by number):\n[1] button "Ayush"\n[2] button "Pay now"\n'
    pay = Action(tool=Tool.CLICK, args={"target": {"element": 2}})
    profile = Action(tool=Tool.CLICK, args={"target": {"element": 1}})
    assert safety.check(pay, screen).needs_confirmation
    assert not safety.check(profile, screen).needs_confirmation
    assert safety.element_label(screen, 12) == ""
