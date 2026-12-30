from fontes.adapters.errors import scrub


def test_scrub_hides_percent_encoded_password() -> None:
    assert (
        scrub("postgresql://u:p%40ss%2Fw@h/db failed", "p@ss/w") == "postgresql://u:***@h/db failed"
    )


def test_scrub_hides_plain_password() -> None:
    assert scrub("auth failed for p@ss/w", "p@ss/w") == "auth failed for ***"


def test_scrub_without_secret_is_unchanged() -> None:
    assert scrub("boom", None) == "boom"
    assert scrub("boom", "") == "boom"


def test_scrub_replaces_the_longest_encoded_form_first() -> None:
    # "100%" encodes to "100%25"; replacing the raw form first would leave "25" behind.
    assert scrub("url 100%25 and 100%", "100%") == "url *** and ***"
