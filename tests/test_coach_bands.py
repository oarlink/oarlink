"""The power bar's zones without an FTP: set from today's Easy rowing once the warm-up is over, then
kept for the session, so a zone's watts don't move while you row (13 Dec 2026)."""

from oarlink.coach import IntervalCoach, intensity_bands


def test_bands_stay_put_after_the_warm_up(monkeypatch):
    c = IntervalCoach()
    easy = [95.0]
    warm = [True]
    monkeypatch.setattr(c, "steady_power", lambda: easy[0])
    monkeypatch.setattr(c, "warming_up", lambda: warm[0])
    monkeypatch.setattr(IntervalCoach, "ready", property(lambda self: True))
    assert c.band_easy_w() == 95  # warming up: as it is now
    easy[0] = 98
    assert c.band_easy_w() == 98
    warm[0] = False
    assert c.band_easy_w() == 98  # set now
    easy[0] = 90  # Easy drifts later in the row ...
    assert c.band_easy_w() == 98  # ... the zones don't
    c.reset()
    assert c.band_easy_w() == 90  # a new session sets them afresh


def test_an_ftp_sets_the_bands():
    assert intensity_bands(200, 90) == intensity_bands(200, 120)


def test_an_effort_as_a_lap():
    from oarlink.coach import IntervalSummary

    c = IntervalCoach()
    # (time, distance, power, spm, heart rate, ...): one stroke every 2 s, 9 m each, heart rate rising
    c.stroke_log = [(t, t * 4.5, 200.0, 30.0, 120 + t, 125.0) for t in range(0, 80, 2)]
    i = IntervalSummary(
        index=1,
        duration_s=60,
        strokes=30,
        power_w=200,
        stroke_rate_spm=30,
        length_cm=125,
        peak_n=700,
        back_share=0.4,
        steady_back_share=0.4,
        steady_length_cm=120,
        curve=[],
        steady_curve=[],
        first_third_back_share=0.4,
        last_third_back_share=0.4,
        started_at=10,
        ended_at=84,
    )  # its end confirmed 14 s later
    lap = c.lap_figures(i)
    assert lap["distance_m"] == round(70 * 4.5 - 8 * 4.5)  # from the stroke before it to its last
    assert lap["pace_s"] == round(60 * 500 / lap["distance_m"])
    assert lap["hr_avg"] == 160 and lap["hr_max"] == 190
