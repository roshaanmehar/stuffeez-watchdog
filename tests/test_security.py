from chatwatch import security

BODY = b'{"object":"instagram","entry":[{"id":"1","text":"caf\\u00e9"}]}'


def test_meta_signature_round_trip():
    sig = security.sign_meta(BODY, "s3cret")
    assert security.verify_meta(BODY, sig, "s3cret")
    assert security.verify_meta(BODY, sig.upper().replace("SHA256=", "sha256="), "s3cret")


def test_meta_signature_rejects_wrong_secret_body_or_header():
    sig = security.sign_meta(BODY, "s3cret")
    assert not security.verify_meta(BODY, sig, "other")
    assert not security.verify_meta(BODY + b" ", sig, "s3cret")  # re-serialised JSON does not match
    assert not security.verify_meta(BODY, None, "s3cret")
    assert not security.verify_meta(BODY, sig[7:], "s3cret")  # missing the sha256= prefix
    assert not security.verify_meta(BODY, sig, "")  # no secret configured never passes


def test_instagram_accepts_either_secret():
    sig = security.sign_meta(BODY, "instagram-app-secret")
    assert security.verify_meta_any(BODY, sig, ("meta-app-secret", "instagram-app-secret"))
    assert not security.verify_meta_any(BODY, sig, ("meta-app-secret",))
    assert not security.verify_meta_any(BODY, sig, ())


def test_360dialog_signature():
    sig = security.sign_360dialog(BODY, "platform")
    assert security.verify_360dialog(BODY, sig, "platform")
    assert not security.verify_360dialog(BODY, sig, "other")
    assert not security.verify_360dialog(BODY, None, "platform")


def test_ycloud_signature():
    header = security.sign_ycloud(BODY, "whsec_abc", 1797829200)
    assert header.startswith("t=1797829200,s=")
    assert security.verify_ycloud(BODY, header, "whsec_abc")
    assert not security.verify_ycloud(BODY, header, "whsec_other")
    assert not security.verify_ycloud(BODY, header.replace("t=1797829200", "t=1797829201"), "whsec_abc")
    assert not security.verify_ycloud(BODY, "s=deadbeef", "whsec_abc")
    assert not security.verify_ycloud(BODY, None, "whsec_abc")


def test_shared_token():
    assert security.verify_shared_token("abc", "abc")
    assert not security.verify_shared_token("abd", "abc")
    assert not security.verify_shared_token(None, "abc")
    assert not security.verify_shared_token("", "")
