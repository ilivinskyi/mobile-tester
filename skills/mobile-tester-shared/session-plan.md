# Session plan

`dt` is the platform's device tool: `adt` on Android, `idt` on iOS.

Every session starts here (after onboarding, the first time). It ends with one question, and after Go the session runs without stopping until the wrap-up (see [autopilot.md](autopilot.md)).

## 1. What to test

- **When the request already says it** (the app and what to do: "explore the Notes app for 30 minutes", a ticket, a test-case file, "check what's fixed in 1.2"): ask nothing and go to the plan.
- **Otherwise** ask one open question: "What should I test this time?"

Fill in the rest from the answer, the app profile, the config and the device list:

| Item | From |
|---|---|
| App | the name or package: `dt app find "<what the user typed>"`. One `match:` is confirmed in the plan; several candidates or none are a gap (pick one, or install a build from a file) |
| Ticket | a key or URL in the request: read it with Jira tools when available (summary, description, acceptance criteria); otherwise the user's paste |
| Mode | explore by default; repro for a bug ticket; test-case for a test-case file; retest when they mention a new build with fixes; memory for leaks or slowness over time; ui-review for layout or accessibility |
| Charter | the ticket, or what they asked for; for explore without either, the first entries of `about.main_flows`. `about.not_in_scope` is always out |
| Device | the only ready one, else a saved test device; a personal phone only when it's the only choice or they asked for it. When the profile has `target_devices`, prefer one of those, and say in the plan which ones this session leaves out |
| Build | installed when a matching version is; a file path in the request means installing it |
| Login, start state | the profile's `login` and `reset.strategy` |
| Time box | from the request, else the config's default |
| Extra checks | what they asked for, plus the mode guide's usual ones (explore: offline, the app killed in the background, a permission taken away; ui-review: font size, display size, dark mode, landscape, RTL, and the screen sizes in `target_devices`) |
| Telemetry | on when they asked for numbers or it's a benchmark run, else the config's default (off) |

A missing `about.description` in the profile is a gap: ask the first onboarding question ("What is your app about?") and save the answer.
Gaps go into one round of at most four questions, before the plan.

## 2. The plan

Show it as a short block, values inferred rather than given marked with "(assumed)":

- **App and build:** name, package, version, installed or from a file.
- **Device:** name, test device or personal phone, emulator or simulator.
- **Mode, charter, time box.**
- **Start state and login:** reset strategy, login method.
- **Evidence:** screen recording, the app log, crash watch, performance (Android), "Show taps" on a test device or emulator.
- **Extra checks:** offline, background kill, permissions, config stress, links.
- **Never done:** the standard list in [autopilot.md](autopilot.md) plus the profile's `forbidden`; reaching one is skipped and noted in the report.
- **Allowed this session:** the profile's `grants`, and any new ones from the request.
- **Needs your yes (personal phone only):** every system change the plan would make (offline, font size, dark mode, "Show taps", clearing app data, installing a build). On a test device or emulator this line is left out: nothing there needs a yes.
- **Questions:** asked only if testing can't go on without the answer; everything else is collected and asked at the end.
- **Telemetry:** on or off. **Files:** the `.gitignore` lines, on the first session.

Then one question with four options:
1. **Go:** the plan, its approvals and grants count as the user's yes for this session. Start.
2. **Add notes:** free text that changes the plan (focus, things to skip, extra checks, grants). Update the plan, show it again with the same four options.
3. **Cancel:** stop here. Touch neither the device nor the run folder.
4. **Restart:** drop the plan and ask "What should I test this time?" again (on the first session: the three onboarding questions).

**When nobody is there to answer** (a scheduled or unattended run, or an agent working for another one), no question gets an answer, and silence is never a Go:
- The request itself names the app and asks for the test, and the run uses only a simulator, an emulator or a saved test device: that request is the Go. Write the plan into the session (`--charter`, `--forbidden`), start, and add `dt report add RUN approvals "no one to answer: started from the request '<its words>'"`. Grant nothing the request doesn't name.
- Anything else (a personal phone, a login only the user can do, an app that isn't named, an action that needs approval): do not touch the device. Write the plan and the open questions as your answer, and stop.
- Questions that come up later go to `open_questions`; the report lists them.

With autopilot off, every later decision asks as before; the plan still comes first.

## 3. After Go

Start the session with the plan in the same call, so the report shows what was agreed:
`dt session start ... --charter "..." [--ticket KEY] --time-box MIN --install-source "<where the build came from>" --forbidden "<action>" ... --grants "<action>" ...`, and on a personal phone `--approvals "session plan: <system change>" ...`.
Something agreed later goes in with `dt report set` / `dt report add`.
- Add the `.gitignore` lines when the plan listed them.

Pass an approval to the tool that asks for it, with the words of the plan: `--allow-risk "session plan: <what was approved or granted>"` for a tap, typing, `app install`, `app clear` and `app reset`; on Android `--approval "session plan: ..."` for `env`, `rotate`, `net` and `touches`. They count only for this session.
