# The coach

[Back to the documentation](README.md)

The coach is on by default and works from the force curve: a SmartRow pulley, a Concept2 PM, or a flywheel sensor. With another rower it stays quiet and says so. It runs on the Pi; nothing leaves it unless you turn on Claude's report.

## While you row

- **Full screen.** The live page is made for the whole screen, without the browser's bars: tap **Full screen** at the top before you row (on a phone: under **Options**). Every other page has the same button at the top, to go into it and out of it. It stays on when you open **Settings** or **Devices** from the live page. Oarlink remembers it on that device: the next time you open the live page, the first tap anywhere brings full screen back (a browser doesn't let a page do so by itself). Tap **Exit full screen** to leave it for good: on the live page under **Options**, on every other page at the top. The button is not there where the browser has no full screen, such as on an iPhone. To open Oarlink from an icon, choose **Add to home screen** in the browser's menu.
- **Your Easy stroke.** In the warm-up the curve area shows your Easy shape from your last row; then the coach learns today's, and each stroke is drawn over it.
- **Efforts.** The coach finds your harder efforts by itself, compares each with your Easy stroke, and cues you during it: stronger finish, earlier push, longer strokes, better transition. Between efforts it cues your Easy rowing. **Stronger finish** is a short reminder: about five strokes, once per effort or stretch of Easy rowing. A finish that keeps fading is often tiredness or strength, so the coach then keeps quiet about it, shows **…** unless there is something else to say, and tells you in the summary.
- **Rhythm.** The drive against the recovery, with an aim that moves with your stroke rate: about 1:2.2 at 20 strokes a minute, 1:1.5 at 30. With a seat sensor the bar under the curve shows one stroke in its parts, each as wide as it lasts:
  - **legs**: the seat moves back;
  - **body + arms**: the seat has stopped, the handle still comes to you;
  - **hands away**: from the finish until the seat moves again, the time for your hands and body to go forward;
  - **slide**: the seat rolls forward to the catch.

  The small white marks at the edges are where the drive would end at the aim. At the right: how long the drive took, and the drive against the recovery.
- **Planned workouts.** A FIT workout file in the workouts folder (`/var/lib/oarlink/workouts`, for example exported from intervals.icu) is followed from your next stroke, with each step's target, a countdown and beeps.
- **Your numbers.** FTP, W′ and heart-rate zones from **Settings, Coach**, or from intervals.icu once linked: read when Oarlink starts and once a day after that, and used from your next session. Without an FTP, the power zones are set from today's Easy rowing.
- **On the page.** **Options, Spoken cues** says the cues out loud (on that tablet or phone; off until you turn it on); **Live cues** off rows without cues, with the summary afterwards.

## With a seat sensor

The coach times each part of the stroke (legs, body, arms, the recovery) and grades five technique measures per stroke against targets for your stroke rate, at a level you choose: rhythm, legs rhythm, legs stopped, style and legs speed. The end of the drive comes from the rower, the rest from the seat. A SmartRow gives it with every stroke, also a pulley that sends no drive flag; then only the moment the handle takes load is left out.

## After the row

Tap **Done**, then **Finish?**, and the summary of your row opens; it makes way for the live page when you row again. Without Done the session ends ten minutes after your last stroke, and **Your last row** on the live page opens its summary.

The session's summary lists your efforts, each with its power, rate, heart rate and how its stroke held its shape, and findings on the whole row: rhythm, heart-rate drift at the same Easy power, W′ balance, ladders. A row of 28 minutes or more also gets its last 15 minutes against minutes 3 to 18, at about the same power: whether your stroke held, or became lighter and quicker. A few figures after Valery Kleshnev, *The Biomechanics of Rowing* (2nd edition, 2020), each given beside his values from rowing on the water:

- the **handle drag factor**, with a seat sensor to time the drive: how heavy the handle feels, against his values for boats;
- how even your **stroke rate** and **peak force** stay;
- the **average force per kg** of body weight (set your weight under **Settings, Coach**);
- the **legs' share** of the stroke length, with a seat sensor;
- **work per stroke**, and what the same strokes give at other rates;
- for a 500 m, 1, 2 or 5 km piece: the **weight-corrected time**, the rate that suits the distance, and for 2 km your 500 m splits beside the winners'.

The shape of your curve (how full it is, how fast the force comes on) is shown and kept, but not graded: there is no ideal curve for everyone (Warmenhoven and others, 2018).

**Progress** shows your trends over weeks: bests from 500 m to a marathon (once you have rowed that far) and best 1-, 5- and 20-minute power, your Easy stroke, and the time per power zone each week.

- **Fitter?** says in short whether you are: watts per heartbeat at steady pace, how fast your heart rate falls after an effort, and your best 20 minutes, the start of the period against now. It needs six rows with such a figure.
- **Your FTP and maximum heart rate**: Progress proposes another FTP when 95 % of your best 20 minutes of the last six weeks is at least 3 % above it (the usual rule, from cycling), and another maximum when your heart rate stayed above it for 20 seconds in the last three months. Nothing changes until you tap it: a row is not a test, and a strap can misread. A number that comes from intervals.icu you change there.
- **Peak force** shows how your strength moves, on the rower you used last. Compare rows with the same resistance.
- **Compare**, under each best time, opens the table of that distance on [Rowing Level](https://rowinglevel.com/rowing-times): times by age and sex, from Beginner to Elite. They come from Concept2 rowers, so on another rower they are a rough guide. Oarlink sends nothing about you along.

## Claude's report

Off by default. After each session Claude (Anthropic's API) reads the coach's numbers and writes a short report in the language of your pages: what went well, what to watch, and the next session.

- **What it uses**: the session, your earlier sessions (up to eight, from the last six weeks), your training load (the last four weeks per zone, and fitness, fatigue and form from intervals.icu when linked), your goal and how often you row (**Settings, Claude's report**), and background from rowing research and training physiology, with their sources. It never invents a number and gives no medical advice.
- **The next workout**: Claude also gives the next session as steps in your power zones. On the session's page, **Put ready for the next row** puts it in the workouts folder, where it starts with your next stroke.
- **What leaves the Pi**: the session's totals and the coach's analysis, heart rate included. No force curves, strokes or beat-to-beat intervals.
- **Set up**: an Anthropic API key under **Settings, Claude's report**, or `python -m oarlink --setup-claude`.
- **Cost**: about 2 cents a session with the default model. If a report fails, the session is still saved and uploaded, and the report is tried again later.

## Sources

- Boillet, A., Haas, B., Samozino, P., Morel, B., Bowen, M., Cohen, C. and Messonnier, L. A. (2022). Is the most commonly used strategy for the first 1,500 m of a 2,000 m rowing ergometer race the most appropriate? *Frontiers in Physiology*, 13, 827875. [doi:10.3389/fphys.2022.827875](https://doi.org/10.3389/fphys.2022.827875)
- Garland, S. W. (2005). An analysis of the pacing strategy adopted by elite competitors in 2000 m rowing. *British Journal of Sports Medicine*, 39(1), 39-42. [PMC1725010](https://pmc.ncbi.nlm.nih.gov/articles/PMC1725010)
- Kleshnev, V. (2020). *The Biomechanics of Rowing* (2nd edition). The Crowood Press. [Amazon](https://www.amazon.com/dp/1785007777)
- Seiler, K. S. and Kjerland, G. Ø. (2006). Quantifying training intensity distribution in elite endurance athletes: is there evidence for an "optimal" distribution? *Scandinavian Journal of Medicine and Science in Sports*, 16(1), 49-56. [doi:10.1111/j.1600-0838.2004.00418.x](https://doi.org/10.1111/j.1600-0838.2004.00418.x)
- Warmenhoven, J., Cobley, S., Draper, C. and Smith, R. (2018). Over 50 years of researching force profiles in rowing: what do we know? *Sports Medicine*, 48, 2703-2714. [doi:10.1007/s40279-018-0992-3](https://doi.org/10.1007/s40279-018-0992-3)

The coach on the Pi is SmartRowBridge's coach, ported, with Oarlink's additions (the technique measures, the seat pod, Kleshnev's figures, spoken cues and the next workout).
