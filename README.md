# Agent office

A local page that shows what your coding agents are doing, as a small 3D office, and lets
you answer the ones that wait on you, also from your phone. It follows Claude Code, Codex
and Antigravity sessions.

![A few seconds of the office: agents walk to their desks, the cat does its round](docs/office.gif)

![The office view: agents at their desks, with who needs you and the latest reports](docs/office.png)

## Quick start

You need Python 3.9 or newer and nothing else.

```sh
git clone https://github.com/sammydeprez/agent-office && cd agent-office
python3 server.py demo       # made-up data on http://127.0.0.1:4478, changes nothing
```

Like it? Then, in your first five minutes:

1. `python3 server.py install` starts it at login and adds the hooks. Open
   http://127.0.0.1:4477.
2. Start or continue a Claude Code session. It walks into the office within seconds.
3. If your repos are not under `~/Work`, copy `config.example.json` to `config.json` and set
   `root`.
4. For pushes on your phone, set `notify.ntfy_url` (see [Phone](#phone)).

Answering questions, sending messages and starting sessions from the page need
Herdr's `hc` on the same computer; without it the page shows everything
but cannot type into a terminal.

## The views

- **Office**: every agent at a desk. You see who is working, who wrote a report, who is on a
  break and who needs you.
- **Needs you**: the questions that wait on you, answered with the prompt's own choices or
  a reply box. A session that ended its turn without asking anything sits in a quiet list
  below, with no push and not in the badge; the office judges that from its last lines (a
  question mark, numbered choices, words such as "should I"). Any card can be closed without
  an answer, and a session's pushes can be muted.
  Under **Your sessions** you read a session's recent output, send it a message, press Esc
  in it or end it. **Start a new session** runs your agent in a repo, with saved tasks as
  templates. A click on a ticket opens its brief and reports, and can send a message about
  it to a session. Beside it: failed reports, sessions that work unusually long, board
  lines that wait on you, and the question log. With **answer here** in the Office view the
  question cards sit beside the room, so you answer without leaving it.

- **Follow-ups** (only when you have [customers](#customers-and-follow-ups)): what waits on
  you, what you wait for, what is still to do and what is new for one customer, with a draft
  reply to copy.
- **Board**: every agent session on one line, the ones that need you first, and the tickets
  of the last 7 days in columns by their newest report: briefed, in progress, failed or
  blocked, passed, and quiet (no Status line and untouched for a day). Each repo has a
  colour and a filter chip; below the columns, every report per ticket.
- **Today**: a timeline of the day. Briefs and reports as the agents write them, each
  question with how long it waited for your answer, the totals, what the last night
  delivered, the last 7 days, and the spend per project and per ticket.
- **Settings**: the theme and the view the page opens on, kept in your browser; the team;
  and the last 300 hook events as the tools sent them (tool, event, session, folder, never a
  prompt or a reply), for when a session does not show up.

Agents on a break who stand close to each other chat in made-up words. It means nothing,
and Settings has a switch for it.

![The needs-you view: an open question, failed reports, spend and tickets](docs/needs.png)

![The Today view: totals, waiting times and a timeline of reports](docs/today.png)

The room comes in three themes: the office, toy bricks and an adventure village.

| Toy bricks | Adventure village |
|---|---|
| ![The office built from toy bricks](docs/theme-bricks.png) | ![The office as a village hall on the grass](docs/theme-adventure.png) |

The page updates by itself: the server pushes the new state right after every agent event.

The screenshots show made-up projects.

There is no build step and no dependency to install: Python 3.9 or newer, plus `jq` and
`curl` for the two small shell scripts. Three.js is included in `vendor/`.

## Start

```sh
python3 server.py demo       # look around first: made-up data on http://127.0.0.1:4478
python3 server.py            # then open http://127.0.0.1:4477
python3 server.py install    # start at login, add the status line and the hooks
python3 server.py uninstall  # undo that
```

`install` changes these things, and `uninstall` reverts them:

- `~/.claude/settings.json`: it adds hook entries that run `hook.sh`, and a status line
  that runs `usage-statusline.sh` if you have none. A copy of the file from before the
  first change is kept as `settings.json.before-agent-office`.
- If Codex is installed, `~/.codex/hooks.json`: hook entries that run the same `hook.sh`.
  Codex skips them until you start `codex`, type `/hooks` and trust them, and asks again
  whenever the entries change.
- If Antigravity (`agy`) is installed, `~/.gemini/config/hooks.json`: one group named
  `agent-office`.
- On macOS, a login item `~/Library/LaunchAgents/local.agent-office.plist`. The log is
  `~/Library/Logs/agent-office.log`. On Linux, a systemd user service
  `~/.config/systemd/user/agent-office.service` (log: `journalctl --user -u agent-office`).
  Tried on Ubuntu 24.04 in a container: install, start after a reboot and uninstall. For a
  start at boot before you log in, run `loginctl enable-linger $USER` once.

## Where the data comes from

| Source | Gives | Needed |
|---|---|---|
| Claude Code hooks (`hook.sh`) | sessions, running subagents, "needs input" | `install` |
| Codex hooks (same `hook.sh`) | Codex sessions and their permission requests | `install`, then trust them with `/hooks` in Codex |
| Antigravity hooks (same `hook.sh`) | Antigravity (`agy`) sessions: working or finished | `install` |
| Status line (`usage-statusline.sh`) | plan limits left, cost per session | `install` |
| Herdr (`hc`) | terminals, their screens, and answering from the page | optional |
| `.agent-work/` folders | tickets, reports and their `Status:` lines, boards | optional |

Without Herdr the page still shows sessions, subagents and questions, but it cannot type
an answer into a terminal: you answer there yourself. Without `.agent-work/` folders the
ticket panels stay empty.

The three tools do not report the same things:

| | Claude Code | Codex | Antigravity |
|---|---|---|---|
| Working and finished | yes | yes | yes |
| Waiting on a permission | yes | yes | no |
| Running subagents | yes | yes | no |
| Session ended | yes | yes | no (an idle session leaves after 30 minutes) |

The plan limits appear only on a Claude subscription, after the first reply of a session.
The spend figures in money cover Claude Code only and are what the sessions would cost at
API list prices. A session in a folder named after a ticket (a worktree such as
`shop-SHOP-142`) counts for that ticket. For the rest, spend per ticket is an estimate: a
rise in a session's cost goes to the tickets that were active in that session's folder at
that moment, and the page says how much belongs to no ticket.

For Codex the page shows what Codex itself records in `~/.codex/sessions`: its plan limits
and the tokens per project. Only the folder and the counters are read, not the conversation.

### The `.agent-work/` convention

The page looks for folders named `.agent-work` up to four levels below the work root:

```
<repo>/.agent-work/
  board.md                     free text; lines under a "Blocked" or "Waiting" heading are listed
  tickets/<ticket>/brief.md    the task
  tickets/<ticket>/<file>.md   one report per agent; <file> is the "file" of a roster entry
```

A report may hold a line `Status: pass`, `Status: fail: <why>` or `Status: blocked: <why>`.
The last such line in the file is shown as the chip for that agent.

## Settings

Copy `config.example.json` to `config.json` and change what you need. Every key is optional.

| Key | Meaning |
|---|---|
| `root` | Folder that is scanned for `.agent-work`. Default `~/Work`. |
| `port` | Default 4477. Run `install` again after changing it. |
| `tailscale` | `true` to allow access through `tailscale serve` (see below). |
| `notify.ntfy_url` | An [ntfy](https://ntfy.sh) topic address. Empty means no notifications. |
| `notify.detail` | `true` to name the session in the push. Default: a generic text. |
| `notify.link` | Address of the page, so a tap on the push opens it. |
| `notify.group_seconds` | Pushes that arrive within this time become one. Default 20. |
| `notify.quiet` | Hours without pushes, for example `["22:00", "07:00"]`. Held pushes go out after. |
| `notify.stuck_minutes` | Push when a session works this long on one turn. Default 60, 0 turns it off. |
| `notify.digest_at` | A time such as `"18:00"` for one daily summary push. Empty means none. |
| `notify.actions` | `true` to answer a stopped prompt from the push itself. See below. Default off. |
| `roster` | Your team. Leave it out for the default team of 16. |

`start.argv` is the program that **Start a new session** on the page runs in a new Herdr
terminal, with your task added as its last argument. The default is `["claude"]`; a team
with a coordinator agent could use `["claude", "--agent", "coordinator"]`.

The team can be edited on the Settings page, which writes `roster` for you. A roster entry is `{ "file", "name", "role", "room", "robot", "tool", "match" }`:

- `file` is both the name of the agent's report file and its Claude Code agent type, so a
  subagent of type `reviewer` lights up the entry with `"file": "reviewer"`.
- `room` is one of `Lead`, `Workshop`, `Review room`, `Checks`, `Studio`, `Back office`. The
  office has 18 desks; anyone beyond that stays in the break area.
- `robot` draws the agent as a robot.
- `tool` set to `"codex"` or `"antigravity"` makes the entry stand for sessions of that
  tool. With several entries for one tool, add `"match"`: the session goes to the entry
  whose match word, or file name, is in its first prompt, and otherwise to the first one. In
  the default team Rex is the Codex reviewer and Sol takes the sessions whose prompt says
  "adversarial". Without any entry, Codex sessions count for the lead and Antigravity
  visits as a guest.

A subagent whose type is not on the roster visits as a guest.

`start.templates` holds the saved tasks for **Start a new session**, as
`[{ "name", "task" }]`. The page writes them for you with **Save as template**.

`themes` adds looks of your own to the Settings page, without touching the code. A theme is
colours on top of a built-in one:

```json
{ "id": "night", "name": "Night shift", "base": "office",
  "room": { "wall": "#27314f", "trim": "#f2b94b", "desk": "#3b4a78", "chair": "#f2b94b" },
  "page": { "bg": "#070a14", "card": "#101627", "line": "#222c48", "accent": "#f2b94b" } }
```

- `id`: lower-case letters, digits and dashes. `base`: `office`, `bricks` or `adventure`,
  which gives the floor, the props and the characters.
- `room` colours: `wall`, `trim`, `desk`, `deskLegs`, `chair`, `sofa`, `sofaBack`, `rug`,
  `shelf`. `page` colours: `bg`, `card`, `line`, `ink`, `muted`, `accent`.
- Every colour is `#rrggbb`; anything else is ignored. Restart the office after a change.

## Customers and follow-ups

Do you work for several customers? Give each one a project manager. It reads that customer's
tickets, merge requests, Slack messages and boards every weekday morning and keeps one list: **Waiting on
you**, **You're waiting on**, **Still to do** and **New and changed**. Without customers the
page looks as it always did. `python3 server.py demo` shows two made-up ones.

**The page.** A switch above the room picks **All** or one customer, and your browser
remembers it. The number on each is what waits on you there: questions of agents plus
follow-ups. **All** has the total, also of sessions that belong to no customer. `3+` or `?`
means that not everything was checked. The number of a customer that is not chosen can be up
to a minute old. With a customer chosen, every tab shows only that
customer's sessions, questions, tickets and spend, and the project manager sits at the front
desk with the number of items that wait on you. Plan limits stay those of your whole plan.
Waiting times, the last night and the last 7 days are only counted for all customers together,
so they show under **All**. What you typed for a session stays with the customer you typed it for.

In the **Follow-ups** tab, **Done**, **Not mine**, **Tomorrow** and **Pick a date** act at
once and leave an **Undo** in place. **Show draft** opens a reply for you to copy: a draft is
never sent, here or anywhere else. What a rule closed (you answered, or the ticket is
finished) stays under **Closed for you** for 7 days. One new reply of yours in a chat closes all
open questions there, so have a look at that list. A reply that the project manager had already
read when it listed the question closes nothing. A question in a GitLab discussion also leaves
the list when that discussion is resolved, unless you brought it back with **Undo**. The top
of the tab says when the list was checked and what went wrong: a source that failed, a check that stopped, messages that are not
judged yet, and what to do about it. An empty part says "Nothing here" only when everything
was checked since the last weekday morning. With **All** chosen the tab has one line per
customer.

**Setup.** Each customer has a private folder on this computer, outside every repo:
`~/.agent-office/customers/<id>/`. The id is made of lower-case letters, digits and dashes.
Put a `customer.json` in it:

```json
{ "name": "Acme", "folders": ["/Users/you/Work/acme", "/Users/you/worktrees/acme"],
  "level": "draft", "run_at": "07:30", "budget_usd": 0.5,
  "me": { "jira": "<your Jira account id>", "gitlab": "<your GitLab user id>" },
  "sources": { "jira": { "url": "https://jira.example", "email": "you@acme.example" },
               "gitlab": { "url": "https://gitlab.example" } } }
```

- `folders`: absolute paths. A session, repo or cost line in one of them belongs to this
  customer; the longest match wins, also for the boards that are read. A folder under your work root that no customer lists goes
  by its own name (without `C-`), so one named exactly like a customer id counts for that
  customer.
- `level`: `read` gives the list, `draft` adds draft replies. The default is `read`.
- `run_at`: when the morning check starts, on weekdays. **Refresh** starts one at any time.
- `budget_usd`: the most one check may spend on Claude. What did not fit waits for the next one.
  What the checks cost is not in the spend per customer on the page.
- `sources`: leave out what the customer does not use. For Jira Cloud, `team_query` (JQL) adds
  tickets of your team, and `sprint_field` (such as `customfield_10020`) names the field that
  holds the sprint. Boards need no settings: they are found in the folders.

Tokens never go into that file. They are in the macOS Keychain, so this part needs a Mac. The
name is `agent-office-<id>-<source>`; the command asks for the token without showing it:

```sh
security add-generic-password -a "$USER" -s agent-office-acme-gitlab -w
security add-generic-password -a "$USER" -s agent-office-acme-composio -w     # for Slack
```

A GitLab token needs only `read_api`.

That question cuts off what is longer than 128 characters, and Jira Cloud tokens are. Paste this
line first, then copy the token, then press Enter. It stores what is on the clipboard, prints
only its length and empties the clipboard:

```sh
printf 'add-generic-password -U -a "%s" -s agent-office-acme-jira -w "%s"\n' "$USER" "$(pbpaste)" | security -i; security find-generic-password -a "$USER" -s agent-office-acme-jira -w | tr -d '\n' | wc -c; pbcopy < /dev/null
```

For Jira Cloud, make an API token without scopes: one with scopes needs another address.

**Slack** is read through [Composio](https://composio.dev). Put your Slack member id in `me` as
`slack`, and this in `sources`:

```json
"slack": { "account": "<the Composio account>", "workspace_url": "https://<workspace>.slack.com",
           "skip_users": ["<member id of an app to ignore>"] }
```

- `account` is required: without it Composio could pick the Slack of another customer. A message
  from another workspace than `workspace_url` stops the source, and nothing is saved.
- A check reads your own channels and chats. Messages of bots are left out, unless a person
  replied in their thread or they mention you. The first check goes back 14 days and can take
  20 minutes. What does not fit follows at the next check, and the page says so.
- Settings lists the channels a check found, each with a switch; one that is off is not read
  (`off` in `sources.slack`).
- The Composio key can do more than read Slack. This code only ever asks for the four reading
  tools in `ALLOWED_TOOLS` in `pm/http.py`.

**What leaves your computer.**

- To Claude, through the `claude` command and your own subscription: the new messages and
  comments; earlier and later ones in the same thread, your own included; the names of their
  authors and when they were written; your account ids (`me`); and the summaries that are
  already on your list for that thread, with the name of the source. That call has no tools
  and no connectors. With `ANTHROPIC_BASE_URL` set where the office was started, that text goes to
  that address instead. After an update of Claude Code, run `python3 tests/check_isolation.py`: it
  checks, without a call to Claude, that a message cannot pull in a file, and should print `isolated`.
- Slack text also passes through Composio.
- The push after the morning check holds counts only, also of sources that failed. When both
  tries of a morning failed, or a `customer.json` cannot be read, it says that the check did not
  work.

**Limits to know.**

- The list is in `pm.db` in the customer's folder, readable by your Mac user only. Everything
  that runs as the same user, your coding agents too, can read it. For a harder wall, give a
  customer a Mac user or a computer of its own.
- A draft never holds a link. Any name with a dot in it, such as `report.pdf`, therefore
  becomes `[link]`, and you fill it in yourself.

## Phone

**Notifications.** Pick a long random topic name, set `notify.ntfy_url` to
`https://ntfy.sh/<that name>`, install the ntfy app and subscribe to the same topic. A push
is sent when a new question opens and when a session works longer than
`notify.stuck_minutes` on one turn; `notify.digest_at` adds one summary a day. The server
watches on its own, so no page has to be open. Anyone who knows the topic name can read
the pushes, which is why the default text says nothing about your work.

**Answering from the push.** With `notify.actions` and `notify.link` set, the push for a
stopped prompt shows the last lines of that prompt and two buttons, "Press 1" and "Press
Esc", which press that key in the terminal. What the key means depends on the prompt, so
read it first. Two things to know before turning it on: the prompt text then travels
through ntfy, and the buttons only work while your phone can reach the page (Tailscale).
Each button carries a secret that is valid for that one question only.

**Access.** The server listens on this computer only. To open the page on your phone, use
Tailscale: set `"tailscale": true`, run `tailscale serve --bg 4477` once, install Tailscale
on the phone with the same account and open `https://<computer>.<tailnet>.ts.net`. Only the
Tailscale user that owns the computer is let in. Do not use `tailscale funnel`: that would
put a page that can type into your terminals on the public internet.

The Today view also shows the last night (`night_from` to `morning_at`, 19:00 to 07:00 unless
you set them) and the last 7 days. With `morning_at` set, for example `"07:30"`, you get one
push at that time with the night's result.

Warnings are off until you set a line in `notify`: `spend_day` (dollars a day),
`spend_ticket` (dollars per ticket) and `limit_left` (percent left of a Claude or Codex plan
limit). Each crossed line gives one push and shows under "Worth a look".

## A second computer

Sessions on another computer can show in the same office. The main computer runs the office
with Tailscale access (see above). On the second one, clone this repo and run:

```sh
python3 server.py install --report-to https://<main computer>.<tailnet>.ts.net --token <token>
```

The token is the content of `~/.claude/state/agent-office-token` on the main computer. No
server runs on the second computer; its hooks send their events to the main office, which
shows those sessions with `@<computer name>` behind the folder. Their questions appear too,
but can only be answered in their own terminal. Tickets, spend and plan limits still come
from the main computer only.

## Safety

- The server binds to `127.0.0.1`. Every request must come from the computer itself or,
  in Tailscale mode, from the owner through `tailscale serve`.
- Anything that acts (answer, message, hook event) also needs a token that only the page
  and `hook.sh` have (`~/.claude/state/agent-office-token`). The one exception, and only
  with `notify.actions` on, is a notification button: it carries a secret for its own
  question and can only press a key from the fixed list there.
- `hook.sh` only forwards events. It never blocks a session or changes what a tool does.
- An answer goes to the terminal that asked. A message goes only to one of your own agent
  sessions. For a permission prompt the page sends single keys from a fixed list.
- Follow-ups are served only with the page's token. They are never part of the overview that
  the page fetches without one, and what other people wrote is shown as plain text.
- `data/questions.jsonl` keeps the last 500 questions with the text that was on screen.
  It can hold anything your terminal showed; it is not in git.

## Tests

They run on every push (see `.github/workflows/tests.yml`). Changes per version are in
[CHANGELOG.md](CHANGELOG.md).

```sh
python3 -m unittest discover tests
```

They run in temporary folders and never touch Herdr, your settings or your data.

## Licence

MIT, see `LICENSE`. `vendor/three.module.min.js` is three.js, also MIT, copyright the three.js authors.
