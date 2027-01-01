import pytest

from mobiletester.core import ui
from mobiletester.core.guard import classify


@pytest.mark.parametrize(
    ("label", "rid", "expected"),
    [
        ("Buy now", "", "payment"),
        ("", "btn_buyNow", "payment"),
        ("Start free trial", "", "payment"),
        ("Subscribe", "", "payment"),
        ("Send", "", "message"),
        ("Post comment", "", "message"),
        ("Log out", "", "account"),
        ("Sign out", "", "account"),
        ("Delete account", "", "account"),
        ("Settings", "", None),
        ("Sign in", "login_btn", None),
        ("Payments history", "", None),
        ("Buyer protection info", "", None),
        ("Place your order", "", "payment"),
        ("Submit order", "", "payment"),
        ("Order and pay now", "", "payment"),
        ("Check out", "", "payment"),
        ("check out our guide", "", None),
        ("Leave a tip", "", "payment"),
        ("Tip of the day", "", None),
        ("Transfer", "", "payment"),
        ("Rate", "", "message"),
        ("Rate this app", "", "message"),
        ("Heart rate", "", None),
        ("Post office", "", None),
        ("Post", "", "message"),
        ("Log me out", "", "account"),
        ("Close your account", "", "account"),
        ("Delete task", "", "account"),
    ],
)
def test_classify(label, rid, expected):
    assert classify(label, rid) == expected


def test_a_long_button_that_ends_an_account_is_flagged_and_a_question_is_not():
    def risk(text):
        return ui.risk(text, text, "")

    assert risk("Yes, delete my account and all of my data") == "account"
    assert risk("I agree, place my order and charge the saved card") == "payment"
    assert risk("Do you want to delete your account?") is None
    assert risk("You can always buy more storage later in the settings of this app") is None
