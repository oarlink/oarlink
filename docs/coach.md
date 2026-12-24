# The coach

[Back to the documentation](README.md)

The coach is on by default and works from the force curve: a SmartRow pulley, a Concept2 PM, or a flywheel sensor. With another rower it stays quiet and says so. It runs on the Pi; nothing leaves it unless you turn on Claude's report.

## While you row

- **Full screen.** The live page is made for the whole screen, without the browser's bars: tap **Full screen** at the top before you row (on a phone: under **Options**). It stays on when you open **Settings** or **Devices**. Tap **Exit full screen** under **Options** to leave. The button is not there where the browser has no full screen, such as on an iPhone. On Android it can also [start in full screen](#start-in-full-screen-on-android) from an icon.
- **Your Easy stroke.** In the warm-up the curve area shows your Easy shape from your last row; then the coach learns today's, and each stroke is drawn over it.
- **Efforts.** The coach finds your harder efforts by itself, compares each with your Easy stroke, and cues you during it: stronger finish, earlier push, longer strokes, better transition. Between efforts it cues your Easy rowing. **Stronger finish** is a short reminder: about five strokes, once per effort or stretch of Easy rowing. A finish that keeps fading is often tiredness or strength, so the coach then keeps quiet about it, shows **…** unless there is something else to say, and tells you in the summary.
- **Rhythm.** The drive against the recovery, with an aim that moves with your stroke rate: about 1:2.2 at 20 strokes a minute, 1:1.5 at 30.
- **Planned workouts.** A FIT workout file in the workouts folder (`/var/lib/oarlink/workouts`, for example exported from intervals.icu) is followed from your next stroke, with each step's target, a countdown and beeps.
- **Your numbers.** FTP, W′ and heart-rate zones from **Settings, Coach**, or from intervals.icu once linked. Without an FTP, the power zones are set from today's Easy rowing.
- **On the page.** **Options, Voice** says the cues out loud (on that tablet or phone); **Live cues** off rows without cues, with the summary afterwards.

### Start in full screen on Android

A page can only go to full screen from a tap. Installed as an app, Oarlink starts in it. On some tablets Android's bars stay until you tap the live page once. Chrome installs apps from secure (https) addresses only, and Oarlink's own page is plain http on your home network, so you first tell Chrome to accept that one address:

1. Open `chrome://flags/#unsafely-treat-insecure-origin-as-secure` in Chrome.
2. Fill in Oarlink's address as it stands in the address bar, such as `http://raspberrypi.local`, choose **Enabled** and tap **Relaunch**.
3. Open Oarlink's page and choose **Add to home screen** in Chrome's menu (⋮), then **Install**, not **Create shortcut**: a shortcut opens with the address bar.

The exception holds for that address only, and in Chrome on that device only. Leave it out on a device you also use on networks you don't trust. Swipe from the edge of the screen to see Android's bars.

## With a seat sensor

The coach times each part of the stroke (legs, body, arms, the recovery) and grades five technique measures per stroke against targets for your stroke rate, at a level you choose: rhythm, legs rhythm, legs stopped, style and legs speed. The end of the drive comes from the rower, the rest from the seat. A SmartRow gives it with every stroke, also a pulley that sends no drive flag; then only the moment the handle takes load is left out.

## After the row

Tap **Done** and the summary of your row opens; it makes way for the live page when you row again. Without Done the session ends two minutes after your last stroke, and **Your last row** on the live page opens its summary.

The session's summary lists your efforts, each with its power, rate, heart rate and how its stroke held its shape, and findings on the whole row: rhythm, heart-rate drift at the same Easy power, W′ balance, ladders. A few figures after Valery Kleshnev, *The Biomechanics of Rowing* (2nd edition, 2020), each given beside his values from rowing on the water:

- the **handle drag factor**, with a seat sensor to time the drive: how heavy the handle feels, against his values for boats;
- how even your **stroke rate** and **peak force** stay;
- the **average force per kg** of body weight (set your weight under **Settings, Coach**);
- the **legs' share** of the stroke length, with a seat sensor;
- **work per stroke**, and what the same strokes give at other rates;
- for a 500 m, 1, 2 or 5 km piece: the **weight-corrected time**, the rate that suits the distance, and for 2 km your 500 m splits beside the winners'.

The shape of your curve (how full it is, how fast the force comes on) is shown and kept, but not graded: there is no ideal curve for everyone (Warmenhoven and others, 2018).

**Progress** shows your trends over weeks: bests from 500 m to 5 km and best 1-, 5- and 20-minute power, your Easy stroke, and the time per power zone each week.

## Claude's report

Off by default. After each session Claude (Anthropic's API) reads the coach's numbers and writes a short report in your language: what went well, what to watch, and the next session.

- **What it uses**: the session, your earlier sessions (up to eight, from the last six weeks), your training load (the last four weeks per zone, and fitness, fatigue and form from intervals.icu when linked), your goal and how often you row (**Settings, Claude's report**), and background from rowing research and training physiology, with their sources. It never invents a number and gives no medical advice.
- **The next workout**: Claude also gives the next session as steps in your power zones. On the session's page, **Put ready for the next row** puts it in the workouts folder, where it starts with your next stroke.
- **What leaves the Pi**: the session's totals and the coach's analysis, heart rate included. No force curves, strokes or beat-to-beat intervals.
- **Set up**: an Anthropic API key under **Settings, Claude's report**, or `python -m oarlink --setup-claude`.
- **Cost**: about 2 cents a session with the default model. If a report fails, the session is still saved and uploaded, and the report is tried again later.

## Sources

- Kleshnev, V. (2020). *The Biomechanics of Rowing* (2nd edition). The Crowood Press.
- Warmenhoven, J., Cobley, S., Draper, C. and Smith, R. (2018). Over 50 years of researching force profiles in rowing: what do we know? *Sports Medicine*, 48, 2703-2714. [doi:10.1007/s40279-018-0992-3](https://doi.org/10.1007/s40279-018-0992-3)
- Seiler, K. S. and Kjerland, G. Ø. (2006). Quantifying training intensity distribution in elite endurance athletes: is there evidence for an "optimal" distribution? *Scandinavian Journal of Medicine and Science in Sports*, 16(1), 49-56. [doi:10.1111/j.1600-0838.2004.00418.x](https://doi.org/10.1111/j.1600-0838.2004.00418.x)

The coach on the Pi is SmartRowBridge's coach, ported, with Oarlink's additions (the technique measures, the seat pod, Kleshnev's figures, spoken cues and the next workout).
