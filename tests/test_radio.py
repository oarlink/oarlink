def test_a_dongle_that_does_not_answer_is_tried_again_then_left(monkeypatch, caplog):
    """13 Dec 2026: taking the dongle from BlueZ timed out and Oarlink stopped; now it tries again
    and carries on without it."""
    from oarlink import radio

    calls = []

    def ioctl(request, index):
        calls.append(index)
        if len(calls) < 3:
            raise TimeoutError(110, "Connection timed out")

    monkeypatch.setattr(radio, "_ioctl", ioctl)
    dongle = radio.Adapter(name="hci1", index=1, mac="A8:29:DC:00:00:03", usb=True)
    assert radio.release(dongle, wait_s=0) and len(calls) == 3
    calls.clear()
    monkeypatch.setattr(radio, "_ioctl", lambda r, i: (_ for _ in ()).throw(TimeoutError(110, "timed out")))
    assert not radio.release(dongle, wait_s=0)
    assert "stay off until a restart" in caplog.text


def test_the_built_in_radio_gets_a_moment_after_it_is_taken(monkeypatch):
    """21 Dec 2026: taken at once, the Pi's built-in radio gave no answer to Bumble's reset."""
    from oarlink import radio

    slept = []
    monkeypatch.setattr(radio, "_ioctl", lambda r, i: None)
    monkeypatch.setattr(radio.time, "sleep", slept.append)
    assert radio.release(radio.Adapter(name="hci0", index=0, mac="B8:27:EB:00:00:01", usb=False))
    assert slept == [radio.BUILT_IN_SETTLE_S]
    assert radio.release(radio.Adapter(name="hci1", index=1, mac="A8:29:DC:00:00:03", usb=True))
    assert slept == [radio.BUILT_IN_SETTLE_S]  # a dongle needs none
