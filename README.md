<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logos/passersby-primary-reverse.svg">
    <img src="brand/logos/passersby-primary.svg" alt="Passersby" width="340">
  </picture>
</h1>

**A crowd in your software.** · [Website](https://mohdjey123.github.io/passersby/) · [Brand](brand/)

Made-up people who use your app. They have names, moods, habits and different
amounts of patience. They sign in, do what they came for, mistype, click twice,
press Back at the wrong moment, get annoyed, come back, or give up. Passersby
checks that your app did the right thing each time and gives you a report with
evidence.

A dozen of them take a minute or two. There can be a thousand and more.

No accounts, no paid services, no AI. Everything runs on your computer, and the
same seed gives the same people.

## Try it

With Python 3.12 or newer:

```
pip install -r requirements.txt
python -m passersby run examples/notes/notes.toml --profile smoke --dashboard
```

On Windows it uses Edge. Elsewhere, first run `playwright install chromium`, or
choose another browser (`"browser": "chrome"`, see Settings).

The example is a small notes app with twelve bugs planted on purpose: notes
anyone can read, a double click that saves twice, colours lost at a restart.
60 people, 24 of them in browsers, found all twelve. With `--fixed` in its
`start` line the bugs are gone, and the people should find nothing.

## Your own app

Write a file such as `shop.toml`. Goals are plain steps:

```toml
name = "Shop"
url = "http://127.0.0.1:{port}"
start = ["npm", "run", "start", "--", "--port", "{port}"]   # or leave it out and start the app yourself

[sign_in]
steps = ['open /login', 'type "{username}" into "Email"', 'type "{password}" into "Password"', 'click "Sign in"', 'see "Your orders"']
wrong = 'see "Wrong email or password"'

[[accounts]]
username = "test@example.com"
password = "env:SHOP_TEST_PASSWORD"

[[goals]]
name = "put something in the basket"
area = "buying"
steps = ['open /', 'click "Add to basket"', 'see "In your basket"', 'reload', 'see "In your basket"']

[[goals]]
name = "write a review"
area = "reviews"
steps = ['open /lamp', 'type "{review}" into "Your review"', 'click "Save"', 'see once "{review}"']
mistakes = [{ field = "Your review", text = "", see = "Please write something" }]
api = ['POST /api/reviews {"text": "{review}"} expects 201', 'keep id as id', 'GET /api/reviews/{id}', 'answer has "{review}"']
at_the_end = ['GET /api/reviews/{id}', 'answer has "{review}"']
```

Start with `--profile smoke`. If everyone fails at the same step, the step is
probably not what your app says. Mistakes in the file are explained before
anything starts.

**`steps` are done in a real browser, `api` over HTTP.** Browsers find what
breaks on the screen. The API makes it possible to have hundreds of people at
once, because hundreds of browsers do not fit on one computer. A goal can have
both. People without a browser only have goals with `api`.

### Steps

| On the screen | |
| --- | --- |
| `open /path` | |
| `click "Save"` | a button, link, tab or text with that name |
| `click "Delete" next to "{note}"` | the one in the same row or card |
| `type "text" into "Title"` | the field's label, placeholder or name |
| `choose "Green" in "Colour"`, `check "Agree"`, `uncheck "Agree"` | |
| `upload "a.txt" into "File"` | a made-up text file |
| `press Enter`, `reload`, `go back`, `wait 2` | |
| `see "text"`, `see once "text"`, `do not see "text"` | waits for it; `see once` finds what was saved twice |

| Over the API | |
| --- | --- |
| `GET /path`, `POST /path {"a": "{b}"} expects 201` | also PUT, PATCH, DELETE, and `expects 200 or 404`. Without `expects`, 200 to 399 is fine |
| `POST /login form {"a": "b"}` | sends a form instead of JSON |
| `answer has "text"`, `answer does not have "text"` | |
| `keep data.id as id` | `{id}` in the steps after it |

Names in braces: `{username}`, `{password}`, `{name}` and `{email}` are the
person's. `{word…}`, `{number…}`, `{email…}` and `{text…}` (such as `{word2}`)
are made up and harmless. **Any other name is a made-up text that is sometimes
odd**: emoji, quotes, `<b>`, Arabic. Within one go it stays the same, so you can
look for it afterwards.

### Everything the file can have

| | |
| --- | --- |
| `name`, `url` | `{port}` is a free port |
| `start`, `folder`, `env` | how to start your app. `{port}`, `{data}` (an empty folder for this run) and `{python}` are filled in. Use `env` to turn off mail and payments |
| `ready`, `ready_seconds` | the address that answers when it is up, and how long that may take |
| `restart = false` | do not stop and start it again at the end |
| `api` | when the API has another address than the pages |
| `pages` | where people start looking around; links are followed |
| `[sign_up]`, `[sign_in]` | `steps` and `api`. With `sign_up` everyone makes an account. `wrong` (a screen step) and `wrong_api = [401]` say what a wrong password must lead to |
| `[[accounts]]` | `username`, `password`, `role`, `email` of test accounts. Fewer accounts than people are shared |
| `[headers]` | for the API, such as `Authorization = "Bearer {token}"` after `keep token as token` |
| `[roles]` | shares that add up to 1. Goals can have `roles = ["admin"]` |
| `also_load` | other addresses pages may load from, such as fonts |
| `leave_alone` | more buttons nobody may try out of curiosity |
| `explore_may_change = true` | people who try buttons may really change things |

| In a goal | |
| --- | --- |
| `name`, `area` | people like some areas more than others |
| `weight`, `hard` | how often, and how much thinking it takes |
| `mistakes` | `{ field, text, see }`: what people type wrongly, and what must be shown then. `{ send = 'POST …' }`: what the API must refuse |
| `private` | requests that must be refused when another person sends them |
| `at_the_end` | what must still be true after your app was stopped and started again |

### What is checked without writing anything

Errors in the browser, answers of 500 and above, missing pages and parts, blank
pages, "undefined" on the screen, sideways scrolling on each size of screen,
buttons and fields without a name, slow pages and answers, technical error
messages, errors in the app's log, crashes, memory that keeps growing, and
whether the app starts again after a sudden stop.

### Apps that need more

Goals can also be Python: a folder with a `target.py` that has a class `App`
(see `passersby/target.py`). That is how to check files on a disk, start several
servers, or use something that is not a web app. Put it in `targets/` (git
ignores that folder) or anywhere else, and give its name or path instead of the
`.toml` file.

### Android apps

Some people can use your app on an Android phone or emulator instead. Add:

```toml
[android]
package = "com.example.notes"      # the app's package name
apk = "app/build/outputs/apk/debug/app-debug.apk"   # installed first; leave it out if it is installed
```

Without `url` the app is only on phones, and the goals' `steps` are done on the
phone. With `url`, give a goal `android = [...]` steps of its own; goals without
them are left to browsers and the API. `[sign_up]` and `[sign_in]` can have
`android` steps too.

The steps are those of a browser. `click`, `type … into`, `choose … in`, `check`
and `see` find what is on the screen by its text, its description (what a screen
reader says) or a field's hint, and scroll through lists to find it.
`reload` closes the app and opens it again, so `see` afterwards checks what was
saved. `open` does the same, or opens `link` with the path filled in.
`press Back`, `press Enter` and `go back` press keys. There is no `upload`.

| In `[android]` | |
| --- | --- |
| `package` | needed |
| `apk` | installed on each device before the run |
| `activity` | what to start, when it is not the app's launcher activity |
| `extras` | strings given to the app each time it starts, such as `{ test_mode = "on" }` |
| `devices` | serials from `adb devices`; without them the one connected, or an emulator is started |
| `emulator` | which emulator to start when none is connected; the first one when left out |
| `fresh = false` | keep the app's data from one person to the next; it is cleared by default |
| `link` | for `open`, such as `"myapp://notes{path}"` |

Each device has one person at a time, so a few people use phones (`android_people`)
and the rest the API. An emulator Passersby starts has no window, unless
`--show-browsers`, and is stopped at the end; a device that was already there is
left as it was. Needs the Android SDK (Android Studio installs it; `adb` is found
in it) and `pip install uiautomator2`, which puts a small helper app on the
device.

What is checked on a phone, without writing anything: crashes, with the stack
from the device's log; the app not responding; "NaN", "undefined" and the like on
the screen; what was typed being lost when the phone is turned or the app goes
to the background and comes back; buttons without a name or smaller than a
fingertip; slow starts and slow taps. People turn the phone, press Back by
accident, switch to another app for a while, tap twice, and allow what the app
asks permission for.

The example in `examples/android-notes` has eight bugs planted on purpose.
Build it with `python examples/android-notes/build.py` (the Android SDK and a
JDK; Android Studio has both), then
`python -m passersby run examples/android-notes/notes.toml --profile smoke`.
With `planted_bugs = "off"` in its `extras` the bugs are gone.

On one headless emulator, `--profile smoke --seed 11 --mistakes 3
--android-people 6` took 11 minutes and found all eight bugs, in 10 findings
(two bugs were also reached another way). With the bugs off, the same run
did all 24 workflows and found nothing.

## Commands

| | |
| --- | --- |
| `run APP --profile smoke` | 12 people, about 2 minutes |
| `run APP --profile small` | 100 people |
| `run APP --profile full` | 1,000 people, up to 150 at once over the API and 3 browsers |
| `run APP --profile rush` | 1,000 people, all allowed at once, API only |
| `run APP --profile soak` | 1,000 people over two hours, 8 rush hours |
| `replay` | plays sittings with problems of the newest run again, each alone, and says which problems come back |
| `replay p00042-s1 --run NAME` | plays one sitting again |
| `--show-browsers` | with `run` or `replay`: the browsers open on the screen, and wait 300 ms before each action so you can follow them (`--slow-ms` changes that) |
| `dashboard` | shows the newest run at http://127.0.0.1:47811, live or finished, with what each person is doing or did, step by step. `?run=NAME` shows another run |
| `inventory APP` | what there is to test, and by which goals |
| `clean` | removes what broken-off runs left behind, keeps their results |

All start with `python -m passersby`. `run` also takes `--people`,
`--concurrent`, `--seed`, `--browsers`, `--browser-people`, `--mistakes`,
`--time-scale`, `--minutes`, `--config my.json`, `--replay`, `--keep` and
`--allow-host`. **Ctrl+C** stops a run; the report of what there is until then
is still written.

It ends with code 0 (nothing serious), 1 (critical or high problems) or 2
(mistakes in the simulation itself), so it can be part of a build.

## Results

In `out/<run>`, in the folder you start it from (or `PASSERSBY_OUT`):

| File | |
| --- | --- |
| `report.html` | everything on one page, compared with the run before |
| `issues.json`, `issues.csv` | each different problem once: severity, how often, how many and which people |
| `evidence/` | up to three pieces per problem: the person, their last 25 steps, request and answer, log, screenshot |
| `events.jsonl` | every action of every person |
| `sessions.csv`, `workflows.csv`, `features.csv`, `coverage.csv` | tables |
| `simulation-errors.json` | mistakes of Passersby itself, never mixed with your app's |
| `../<app>.db` | all runs: which problems are new, seen before, or gone |

**A slip is not a defect.** Each mistake made on purpose is written down as one.
It becomes a problem only when the app handles it wrongly.

**A finding is not yet a defect either.** Read the evidence before changing the
app.

**Population is not load.** The report always shows how many people exist and
took part, how many were there at the same moment, and how many requests were
under way at once.

## Safety

- **Only this computer**, unless you name a test server with `--allow-host`.
  Never name one that real people use: the visitors fill it with made-up data,
  put it under load, and that cannot be undone.
- Browsers load nothing from anywhere else, except what `also_load` names. The
  report lists what they were kept from.
- People who try buttons out of curiosity leave alone what deletes, pays, sends,
  shares, publishes or signs out, and whatever they try, no change gets through.
  Your own goals do what you write in them.
- **What your app does behind its back is yours to turn off**: mail, payments,
  messages. Give it test settings with `env`. Made-up addresses end in
  `example.com`.
- An Android app is not kept from the internet the way browsers are: use a test
  build that talks to test servers. Explorers on a phone leave alone what sounds
  like deleting, paying or sending, by its text or id; an unnamed button is
  tried.
- Passwords are made up for each run. Passwords, tokens, codes and the name of
  this computer's user are taken out of what is recorded. Screenshots and other
  data of your app are not, so look before you share a report.
- A run works in `C:\Users\Public\Passersby` or `/var/tmp/passersby` (or
  `PASSERSBY_WORK`) and removes its own folder at the end, and only that.

## Settings

`passersby/config.json` has the defaults, `config.py` the profiles. A file given
with `--config` and the options change them. Unknown settings are refused.

| Setting | |
| --- | --- |
| `seed` | decides everything about the people |
| `people` | 1 to 20,000 |
| `concurrent` | most people at once over the API |
| `sessions_per_person`, `session_minutes` | fewest and most, shortest and longest, in the person's own time |
| `ramp_up_seconds`, `minimum_minutes` | everyone arrives within this time; the sittings are spread over at least this long |
| `spikes`, `spike_share` | rush hours, and the share of people who come just then |
| `time_scale` | 1 is real thinking and typing time, 0.02 is fifty times faster |
| `browsers`, `browser_people`, `browser_session_seconds` | browsers at once, people who use them, real seconds each |
| `browser` | `msedge`, `chrome` or `chromium`; empty chooses |
| `show_browsers`, `browser_slow_ms` | browser windows on the screen; a pause before each browser action. Then pages are not judged slow |
| `android_people`, `android_session_seconds` | people with an Android phone, when the app has `[android]`; real seconds each |
| `roles`, `experience` | shares that add up to 1 |
| `mistake_scale`, `mistakes` | 0 nobody slips, 1 normal, 2 twice as often; the weight of each kind of slip |
| `slow_ms`, `request_timeout_seconds` | from when an answer is slow, and from when there is none |
| `allow_hosts`, `keep_world` | like `--allow-host` and `--keep` |

## How it works

| Part | File |
| --- | --- |
| People: experience, skill, patience, attention, curiosity, caution, typing speed, own kinds of slips, device, interests | `people.py` |
| How they choose what to do, from what they like, know and left unfinished | `goals.py` |
| Slips, from a person's habits, mood and tiredness | `mistakes.py` |
| A sitting: requests, thinking and typing time, mood, checks, giving up | `hands.py` |
| The same in a browser | `browser.py` |
| The same on an Android phone | `android.py` |
| Who comes when, how many at once | `engine.py` |
| What an app tells Passersby about itself | `target.py` |
| Any web app, from a `.toml` file | `web.py` |
| Writing down without secrets, grouping problems, reports | `record.py`, `issues.py`, `report.py`, `page.html`, `dashboard.py` |

`python -m pytest -q` runs its tests. Two of them let people use the example,
once with its bugs and once without.

## Limits

- For web apps, HTTP APIs and Android apps. Desktop programs and iPhone apps
  need a `target.py` that somebody writes.
- On Android, controls are found as a screen reader finds them. A control
  without text or a description can only be found by its resource id
  (`click "save_button"`). Games and apps drawn on a canvas show nothing to find.
- It finds what its checks look for. It does not know whether a page is ugly, a
  text is wrong, or a feature makes sense, and it does not replace real people.
- One computer does everything. With many people at once, Passersby and the app
  compete for the processor. The report shows how far behind it ran.
- The same seed gives the same people and choices, but timing is real, so two
  runs are alike and not identical. `replay` plays a sitting alone: what does not
  come back then needs other people at the same time.
- People over the API come from a loopback address each (127.x.y.z) where the
  system allows it, so limits for one address apply per person. People in
  browsers share one.
- Signing in with Google and the like, captchas and passkeys are not simulated.
- Screen readers are not run; names of buttons and fields are checked.
- Tried on Windows 11 with Python 3.13 and Edge. Nothing in it needs Windows,
  but macOS and Linux have not been tried yet.

## License

Apache 2.0, see [LICENSE](LICENSE).
