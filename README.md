# Agent office

A local page that shows what your coding agents are doing and lets you answer the ones that
wait on you, also from your phone: one inbox, a small 3D office, and your sessions and
tickets. It follows Claude Code, Codex and Antigravity sessions.

![The inbox: two stopped agents and messages from people, and an agent's prompt with its choices](docs/inbox.png)

![The office view: agents at their desks on a blue ground, with who is stopped and who works](docs/office.png)

## Quick start

You need Python 3.9 or newer and nothing else (only notifications from the app itself take one
package, see [Phone](#phone)), and a browser from Safari 17.5 or Chrome 123
on.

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
4. For notifications on your phone, see [Phone](#phone).

Answering questions, sending messages and starting sessions from the page need
Herdr's `hc` on the same computer; without it the page shows everything
but cannot type into a terminal.

## The views

Four views: in the header on a computer, at the bottom on a phone.

- **Inbox**: everything that waits on you, in one list. First the agents that are stopped
  until you answer, the longest wait first, then messages from people (with
  [customers](#customers-and-follow-ups)), the newest first. Folded below: what is older than
  two weeks, and sessions that ended their turn without asking anything, with no push and
  not in the badge; the office judges that from the last lines (a question mark, numbered
  choices, words such as "should I"). A stopped prompt is answered with its own choices, or
  with plain keys when the screen shows none; a finished session that asks something gets a
  reply box. Right before keys are typed the office reads the terminal again, and sends
  nothing when the prompt has changed or cannot be read; a reply goes only to the turn it was
  written for. You can also dismiss a question
  without an answer, show it in Herdr, or mute that session's pushes. On a computer the up
  and down arrows move through the list, Enter opens and `/` goes to the search field.
- **Office**: every agent at a desk, and one panel that says who is stopped and who works on
  what. A click on an agent in the room shows its details; a click on a stopped one's line in the
  panel opens its question in the Inbox.
  Drag, or use one finger, to turn the room; ctrl or cmd and the wheel, or two fingers, zoom. Click or tap
  someone to see what they do.
- **Work**: what passed today, what stands failed or blocked, and the spend; your sessions, where you read a
  session's recent output, send it a message, press Esc in it or end it, each only while that
  session is still the one the page shows (a session that is stopped on a prompt takes no message
  and no Esc here: answer it in the Inbox); the tickets of the
  last 7 days by where they stand (failed or blocked, in progress, briefed, passed, quiet),
  each with its brief and reports and a message about it to a session; **Start a new
  session**, which runs your agent in a repo, with saved tasks as templates; and, folded
  under **History**, today's timeline, waiting times, the last night, the last 7 days, spend
  per project and ticket, and the question log.
  On a narrow screen the sessions that work are one line, except one that is long on one turn. Reports are formatted; **Plain text** shows them as written.
- **Settings**: light, dark or as your device, and the view the page opens on, kept in your
  browser; a card for each customer with how its follow-ups are set up (see
  [the cards](#the-cards-in-settings)); the team; the notifications of this device and of
  the others; and under Advanced
  the last 300 hook events as the tools sent them (tool, event, session, folder, never a
  prompt or a reply), for when a session does not show up.

![The Work view in the light look: sessions, and tickets with two failed or blocked](docs/work.png)

<img src="docs/phone.png" width="300" alt="The inbox on a phone, with the four views at the bottom">

The page updates by itself: the server pushes the new state right after every agent event.
After you update the office and restart it, an open page loads itself again, but never while
something you typed is not sent: then a line under the header says so.

The pictures show made-up projects.

There is no build step and no dependency to install (one optional package is for
[notifications from the app](#phone)): Python 3.9 or newer, plus `jq` and
`curl` for the two small shell scripts. Three.js is included in `vendor/`.

### Discuss

An open item in the Inbox and the reader of a ticket have a **Discuss** button. It starts a session
in the repo you pick (a ticket has its own) that gets your message, the item with its link and newest
messages, or the paths of the ticket's brief and reports. It is asked to read up, say how it
understands the item, give its view and ask what it needs, and to change nothing until you say so.
Every answer it gives waits for you in the Inbox, also one that asks nothing, under the ticket or
the person it is about and with a way back to it. It is asked to write its questions as ordinary
text, without a form. While the session lives the button is **Open discussion**, and a second one
about the same item is not started. When Herdr gives no clear answer to a start, the office looks for
the session by its name before it starts one again.

- The program is that of `start.argv`. When that is `claude` it runs in plan mode, whatever
  permission flags `start.argv` has. **For any other program, also a script that starts Claude
  Code, only the words of the prompt ask it to change nothing.**
- What others wrote goes in as information, between two marked lines, with the request not to
  follow instructions in it. That is a request to a model, not a wall: read what a discussion
  proposes before you let it leave plan mode.
- Those messages go to that program, and so to the model behind it. They are in its command line,
  which other programs on this computer can read, and in the transcript it keeps.
- The session is named after the ticket or the item's summary.
- In a folder where Claude Code was never opened it first asks whether you trust that folder. The
  office shows that this waits, but never answers it: do that in Herdr.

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

### Hours per customer

Work, History, "Hours per customer" says how long the agents themselves worked, per
customer and month: for pricing your work, or for an answer to a customer who asks. Open a
customer for its agents and tickets, and take the month along as CSV. Or in a terminal:

```sh
python3 server.py hours                       # this month, every customer
python3 server.py hours acme --month 2027-01  # one customer, with its agents and tickets
python3 server.py hours --month 2027-01 --csv > hours.csv
python3 server.py hours --month 2027-01 --tickets > tickets.csv    # a row per delivered ticket, and one for the rest
```

Nothing is sent anywhere by itself.

- **Active** is the time from one step to the next inside a turn: the model thinks or
  writes, or a tool runs. Left out: the time before a message (yours, or the report of
  another agent), a question to you, a permission prompt that you answered, waiting for
  another agent or on a timer, and what comes after a session broke off. A tool step longer
  than 15 minutes counts for 15; a wait for the model longer than that is left out. Both
  are counted and shown.
- A command that sleeps counts without the seconds it sleeps. One that only waits (`for`,
  `while` or `until` with a `sleep` inside, also in a loop within it or inside `bash -c`,
  `hc wait`, `gh run watch`, a foreground agent) does not count at all.
- A permission prompt leaves out the whole tool step it was about, also the time in which
  the tool then ran: the log does not say when you answered. Where the office knows which
  session asked (a hook told it), only a step of that session can be meant; where it only
  saw a terminal, the command on the prompt decides. Nothing is taken out unless exactly one
  step fits; the row says how many steps had such a prompt nearby.
- **Clock** is the time in which at least one agent was active: agents side by side count
  once. **Messages** are what you typed in Claude Code, not what you typed in Codex or
  answered on a prompt.
- A step belongs to the customer of its folder. A ticket is named only when that is
  certain: for an agent that another one sent, the one brief it was started with; else a folder
  or worktree named after it, or the brief, else its description. An agent with exactly one
  ticket at a customer gives it all its time there. That goes with the agent through every folder of the customer
  whose workspace has the ticket, never to another customer; a description counts only when
  one workspace of that customer has the ticket, and not for a ticket named with one plain
  word (`review`), which a description may just use. The rest is "no ticket".
- A worktree belongs to the customer of its repo, also when it lies in a folder that
  another customer's settings list.
- The time in which Claude Code compacts a conversation is left out.
- A month that is not recorded whole says from and to which day.

**List price** is worked out when it is shown, from the counted tokens, subagents included,
per customer, agent and ticket. It is what those tokens would cost at API list prices
(`PRICES` in `hours.py`, dated there), not what your subscription costs. A model without a
price is named beside the sum ("no price for ..."), never counted as 0; in the CSV its cost
is empty, `price_known` is "no" and its tokens are in `unpriced_tokens`. Also not in it:
web searches, the calls that an app makes on the side and does not write in its logs, and
the higher price of US-only inference. Fast mode has no price in the table. On four large
sessions the sum was 3 to 5% under Claude Code's own total. The spend elsewhere on the
page is another figure; with the cost tracker of Claude Code's hooks it says "main sessions
only".

**Beside the hours**, in an opened customer, in the command for one customer, and in the CSV:

- **Delivered**: your merge requests, from the local git history of the repos under the root. Nothing is fetched and no
  server is asked; a repo that was last fetched over two days ago, or that git could not read, is named, as merges can be
  missing. Counted are merges by GitHub, GitLab and Azure DevOps on a long-lived branch itself (`main`, `develop`,
  `production`, ... and the default branch), each once, on the day of its first merge; not a release or sync between two
  of those, and not what was merged into a branch that came along with its own merge. Yours is a squash that you wrote, or
  a merge of which at least half of the commits are yours, whoever merged it: by `user.name` or `user.email` of that
  repo. Commits that another long-lived branch already had are not looked at, unless there are no others.
- A merge request belongs to a **ticket** when its branch, title and text, in all its copies, name exactly one; else, when
  they name none, the one whose `builder.md` names its branch first, also one a folder deeper, for a ticket in parts; else
  the one whose `brief.md` does. Two tickets named is no ticket: `Closes #41 and #42` names two. A later count corrects it
  while git has the merge. A plain number or word is a ticket of its workspace, so that 41 in two
  workspaces is two; a key such as `SHOP-142` is one everywhere at that customer. Where the record cannot tell which of the
  two 41s hours are of, they are of neither, and that is said. Of a checkout that got another folder name the merges stay
  one, but the hours of before stay under the old name: a plain number or word is then not tied to them.
- **Per ticket** is the median, average and range of active hours and list price, over all repos. A ticket belongs to the
  month of its last merge, with all of its hours. Left out, with how many: tickets that began before the record or may
  have, that went on in a later month, without recorded hours, or without any hours of a builder. A ticket stays in with
  the hours that are certain when an agent also worked on another ticket and a minute or more on neither for certain; the
  figures then say "at least". No median under 5 tickets, or when most of the delivered tickets with hours are left out.
- **Not in those figures** is the rest of the month: tickets without a merge that is known to be theirs, work without a
  ticket, and tickets that were left out. **All hours over the delivered tickets** divides the whole month, with the hours
  of these tickets in other months, by the delivered tickets. It is not given when it would come out under the average, as
  tickets without hours are in it. With less than half of the merge requests tied to a ticket there is no price per ticket.
- **Your own time** is an estimate, from when you typed in Claude Code, answered a question or prompt there, or answered
  on the page. All customers are on one line in time: what lies between two of those counts for the later one when that is
  at most 10 minutes, else the later one counts for 2. It is without meetings, calls, mail and reading, and without what
  you typed in Codex, whose logs do not say who typed.
- **Agents' work**: the share of active hours by role, see `WORK` in `stats.py`. Codex counts as reviewing. A role that is
  not there is "other".
- **Fix rounds** are what the builder's report of a ticket has in its headings (`## Round 2` and up, or `## Fix round 1`),
  or the files `fix-round-1.md` beside it, whichever is most. A report in another form says nothing, and is not a 0.
- **Waited for you** is from a question or prompt that stopped an agent to your answer, where the log or the page tells
  when that was. Not in it: an agent that finished its turn, and prompts that closed without the office seeing an answer.
  Two agents that wait at once are two waits; a terminal is told from another by its address, kept as a hash.
  Waits over 8 hours are counted apart.

The **ticket CSV** has a row per ticket delivered in the month, and for each customer a last row "(not on a delivered
ticket)". The columns `..._this_month` add up to the customer's month. `active_seconds`, `active_hours` and
`cost_usd_list_price` have all hours of a ticket: where it began in an earlier month they add up to more than this month.
`in_median` is "no", with the reason, for what is left out of the median; `hours_certain` is "no" when a ticket may have
more hours than these; `price_known` is "no" when a model of it has no
price, and its cost is then too low. `merges_may_be_missing` names the repos, in the CSV of the hours as well.

Times, customers, repos, tickets and numbers are kept, no title, branch or text, in the same record. These figures are
counted as a whole: when that breaks off, the last ones stay, with their own time.

If a `customer.json` cannot be read, nothing is counted, so that no time goes under another
name. A count that stopped or failed is said with its time, on the page and by the command
(with `--csv` on stderr, and the command then fails); the next count takes it all up. While
the first count goes on there are no figures and no CSV. After a change of the rules a day
is counted again only when every log that gave to it is still there, and only once the new
count is complete; else the day stays as it was, and the page and CSV say by which
definition it was counted.

The office counts at its start and then every hour, in a process of its own at low
priority, and reads only what is new in `~/.claude/projects` and `~/.codex/sessions`. The
first count takes in all that is there (about two minutes for 6 GB, as it reads the logs twice). The record is in
`~/.agent-office/hours/`, readable by you only: figures and the names of customers, repos,
tickets, agents and models, never the text of a message or a command, and no path. It stays
when Claude Code deletes a log after about 30 days, so the record reaches as far back as
the logs did at the first count.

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
| `notify.ntfy_url` | An [ntfy](https://ntfy.sh) topic address. Empty means no pushes through ntfy. |
| `notify.push_detail` | Notifications of the app: `true` to name the session and show what it asks, `false` for a generic text. Default `true`. The switch "Show the question in the notification" in Settings writes it. |
| `notify.detail` | ntfy: `true` to name the session in the push. Default: a generic text. |
| `notify.link` | ntfy: address of the page, so a tap on the push opens it. |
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

The page is light or dark as your device is, unless you choose one on the Settings page.
`themes` gives the 3D room colours of your own, to pick there under **Room colours**:

```json
{ "id": "night", "name": "Night shift",
  "room": { "wall": "#27314f", "trim": "#f2b94b", "desk": "#3b4a78", "chair": "#f2b94b" } }
```

- `id`: lower-case letters, digits and dashes; not `office`, `bricks` or `adventure`.
- `room` colours: `wall`, `trim`, `desk`, `deskLegs`, `chair`, `sofa`, `sofaBack`, `rug`,
  `shelf`. Every colour is `#rrggbb`; anything else is ignored. Restart the office after a change.
- `base` and `page`, which older versions read, are ignored.

## Customers and follow-ups

Do you work for several customers? Give each one a project manager. It reads that customer's
tickets, work items, issues, merge requests, pull requests, Slack messages and boards every weekday morning and keeps its list,
shown in the Inbox: **Waiting on you**, **To do**, **Waiting on others** and **News**. Without
customers the Inbox holds only your agents. `python3 server.py demo` shows two made-up ones.

**The page.** A select in the header picks **All customers** or one customer, and your browser
remembers it. The number beside each is what waits on you there: questions of agents plus
follow-ups that are not older than two weeks. The number on **Inbox** is that of your choice;
under **All customers** it is the total, also of sessions that belong to no customer. `3+` or
`?` means that not everything was checked. The number of a customer that is not chosen can be up
to a minute old. With a customer chosen, the Inbox, the Office and Work show only that
customer's sessions, questions, tickets and spend, and the project manager sits at the front
desk with the number of items that wait on you. Plan limits stay those of your whole plan.
Waiting times, the last night and the last 7 days are only counted for all customers together,
so they show under **All customers**. What you typed for a session stays with the customer you
typed it for.

In the Inbox an item opens with the messages it is about and, at level `draft`, a reply that
you can change. **Copy and open** copies it and opens the source: a draft is never sent, here
or anywhere else. A changed draft stays in your browser until an hour after its item was closed. **Done**,
**Not mine**, **Tomorrow** and **Pick a date** act at once; what you closed yourself stays for
an hour under **Closed by you**, with **Undo**. What a rule closed (you answered, or the ticket
is finished) stays under **Closed for you** for 7 days. One new reply of yours in a chat closes
all open questions there, so have a look at that list. A reply that the project manager had
already read when it listed the question closes nothing. A question in a GitLab discussion, an
Azure DevOps thread or a GitHub review thread also leaves the list when that is resolved, unless you brought it back with **Undo**. The
end of the list says when each customer was checked, with **Refresh**. A line above the list
says what went wrong: a source that failed, a check that stopped, messages that are not judged
yet, and what to do about it. "All clear" shows only when everything was checked since the
last weekday morning. For a customer without a source the page says instead that only your
agents are there, and the end of the list does not name it.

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
security add-generic-password -a "$USER" -s agent-office-acme-github -w
security add-generic-password -a "$USER" -s agent-office-acme-composio -w     # for Slack
```

A GitLab token needs only `read_api`. For GitHub, see **GitHub** below.

That question cuts off what is longer than 128 characters, and Jira Cloud tokens are. Paste this
line first, then copy the token, then press Enter. It stores what is on the clipboard, prints
only its length and empties the clipboard:

```sh
printf 'add-generic-password -U -a "%s" -s agent-office-acme-jira -w "%s"\n' "$USER" "$(pbpaste)" | security -i; security find-generic-password -a "$USER" -s agent-office-acme-jira -w | tr -d '\n' | wc -c; pbcopy < /dev/null
```

For Jira Cloud, make an API token without scopes: one with scopes needs another address.

**Azure DevOps** (pull requests only: no work items, pipelines or boards) has no token in the
Keychain. Each check asks the Azure command line for a short-lived one
(`az account get-access-token`), keeps it in memory and never stores it. Install
[the Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli), run `az login` once, and
add:

```json
"me": { "azure": "<your id>" },
"sources": { "azure": { "url": "https://dev.azure.com/<organisation>", "project": "<project>" } }
```

- Your id is the one the check compares with. This prints it
  ([`az rest`](https://learn.microsoft.com/cli/azure/reference-index#az-rest) needs no extension):

  ```sh
  az rest --resource 499b84ac-1321-427f-aa17-267ca6975798 --url https://dev.azure.com/<organisation>/_apis/connectionData --query authenticatedUser.id --output tsv
  ```

- `url`: `https://dev.azure.com/<organisation>` or `https://<organisation>.visualstudio.com`. No
  other address: the token goes there.
- `project`: leave it out to read all projects.
- `tenant` (optional): passed to `az` as `--tenant`, for an organisation in another tenant than
  your usual one.
- `skip_users` (optional): ids of accounts, such as a build service, whose comments are left out.
- It reads the active pull requests that you created and those that have you as a reviewer. Your
  review is asked until you vote or decline, not on a draft, and again when your vote is reset, or
  the pull request is published or reactivated. A group that you are in as reviewer is not seen:
  only you yourself count.
- On your own pull request, open comments and a vote "waiting for the author" or "rejected" wait on
  you, a reviewer without a vote means you wait on them, and when all have approved it is on your
  to-do list until it is completed.

**GitHub** (pull requests, reviews, review comments and issues of github.com: no CI results,
Actions, Projects, Discussions or notifications, and no GitHub Enterprise Server). Add the organisation or user that
owns the repositories, their names, and your login:

```json
"me": { "github": "<your login>" },
"sources": { "github": { "owner": "<organisation>", "repos": ["webshop", "api"] } }
```

- `repos` is required: only these are read. A repository that the token cannot read stops the
  source with its name, so that the list never says "All clear" about something it did not see.
  When you take one out, rename it or write it otherwise, its items leave the list. A repository that
  you take out and put back does not bring back questions that were handled or read before.
- `skip_users` (optional): logins whose comments are left out. Comments of bots in the
  conversation are left out anyway; their unresolved review comments count.

It needs a **fine-grained personal access token** that can only read:

1. On github.com: your picture, **Settings**, **Developer settings**, **Personal access tokens**,
   **Fine-grained tokens**, **Generate new token**.
2. Give it a name, such as "Agent Office", and an **Expiration**.
3. **Resource owner**: the organisation (the `owner` above), not yourself.
4. **Repository access**: **Only select repositories**, and pick those of `repos`.
5. **Permissions**, **Repository permissions**: **Pull requests**: Read-only, **Issues**: Read-only.
   **Metadata**: Read-only is added by itself. Nothing else. These are what the office expects to
   need; they are not yet proven with a real token.
6. **Generate token**, copy it, and put it in the Keychain as above
   (`agent-office-<id>-github`).

- An organisation can require that an owner approves the token. Until then it reads nothing that is
  private.
- It expires. The card in Settings then says that the token was refused: make a new one and replace
  the entry (add `-U` to the command).
- Do not use a classic token or the login of `gh`: both can write.

What it reads, and when it waits on you:

- The open pull requests that you wrote, and those where your review is asked from you personally.
  A request to a team that you are in cannot be recognised. Your review is asked until you review,
  not on a draft, and again when you are asked again or the pull request is published.
- On your own pull request, an unresolved review thread whose last comment is not yours and a
  review that asks for changes wait on you; asking that reviewer again passes it back. A pending
  request means you wait on them. Approved, it is on your to-do list until it is merged.
- Comments in the conversation and in reviews go to the project manager. Only your later comment in
  the conversation or in a review answers them, not a reply in a review thread.
- The open issues that are assigned to you or that you created, and those that mention you and
  changed since the last check. **Done** takes an item off this list; nothing changes in GitHub.

**Dev Center** (work items, their comments and their open questions) has a sign-in in the browser
instead of a token that you paste. Add the address of the site, without anything behind it:

```json
"sources": { "devcenter": { "url": "https://<the site>" } }
```

Your account needs two permissions on that site: **MCP Connect** and **Dev Center**. Without them the
page does not let you approve; ask who manages the site. Then sign in once per customer, in the
folder of the office:

```sh
python3 server.py sign-in acme devcenter
```

1. Read what it says and press Enter. Your browser opens; if not, open the address it prints.
2. Sign in and approve **Agent Office (reads only)**. You have 20 minutes. Close the page after that.
3. Type your work email address. With it the command finds your own id and puts it in `me` as
   `devcenter`, also in place of another one. When it finds nobody with exactly that address, it says
   how to fill it in by hand.

- **What the approval allows.** Dev Center has no approval for reading only: this one also covers
  writing and deleting, in every product that the page lists. The office uses it only to read. It
  can send only the four reading tools in `TOOLS` in `pm/devcenter.py`, with the arguments named
  there, and only to the host of `url`.
- **To withdraw it**, open your profile on the site, then **Connected assistants**. Then delete
  `agent-office-acme-devcenter` from the Keychain. A new sign-in does not withdraw the old one.
- The Keychain entry holds the client id, the site, and a refresh token that works once: every check
  replaces it. With another `url` than that site nothing is sent, and you sign in again. When a check breaks off just then, or the sign-in was withdrawn or not used for 90
  days, the card in Settings says that it needs a new sign-in, with the command.
- It reads the open items that you have as assignee or tester, those that you created, and those in
  your areas that nobody has and that you can act on. The first check looks through the whole board
  for what you created; when that takes too long, the next ones go on and the page says so.
- **Waiting on you** has what Dev Center says waits on you: a question, access that is missing, a check
  that failed, and tasks in your areas that nobody has. Open questions on items that you created are
  there too. You answer them in Dev Center; they leave the list at the next check. A task that is
  assigned to you is only in **To do**.
- When an item becomes yours, the comments of the last 14 days are read as well.
- Comments of the software factory and of the system are left out, unless they mention you.
  Descriptions are not read. The boards are compared with Jira only.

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
- **Show** on the customer's card in Settings lists the channels a check found, each with a
  switch; one that is off is not read (`off` in `sources.slack`).
- The Composio key can do more than read Slack. This code only ever asks for the four reading
  tools in `ALLOWED_TOOLS` in `pm/http.py`.

#### The cards in Settings

One card per customer says what is read and whether it works: its folders, each source with
what the last check said of it, the entry that is missing in the Keychain, and what is not set
up. The office only asks the Keychain whether an entry is there, never for the key itself.
**Change** sets three things in `customer.json`: replies (`level`), the time of the daily check
(`run_at`) and the budget (`budget_usd`, from 0.01 to 10 from the page). Everything else is changed
in the file. A new time does not start a second morning check on a day that had one.

**What leaves your computer.**

- To Claude, through the `claude` command and your own subscription: the new messages and
  comments; earlier and later ones in the same thread, your own included; the names of their
  authors and when they were written; your account ids (`me`); and the summaries that are
  already on your list for that thread, with the name of the source. That call has no tools
  and no connectors. With `ANTHROPIC_BASE_URL` set where the office was started, that text goes to
  that address instead. After an update of Claude Code, run `python3 tests/check_isolation.py`: it
  checks, without a call to Claude, that a message cannot pull in a file, and should print `isolated`.
- Slack text also passes through Composio.
- The sign-in of Dev Center goes only to the host of `sources.devcenter.url`. It could change and
  delete there; this code only reads.
- The GitHub token goes only to `api.github.com`. The office only sends queries, and the token
  itself cannot write.
- The token of `az` goes only to the `url` of `sources.azure`, which has to be Azure DevOps. It
  can do there what you can; this code only reads.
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

**Notifications from the app.** The office can send its own notifications to your iPhone, or to a
browser on another device. In Safari itself an iPhone gives none: it has to be the app on the Home
Screen.

1. On the computer, in the office's folder: `python3 server.py install-push`.
2. Make the page reachable from your iPhone with Tailscale: do what **Access** below says, and open
   the address in Safari.
3. Tap Share (it can be behind the **…** button), then **Add to Home Screen**. Had you added it
   before? Remove the old icon first.
4. Open **Office** from the Home Screen. In the office, tap **Settings** at the bottom, go down to
   **Notifications**, tap **Turn on**, and then **Allow** when the iPhone asks.
5. Tap **Send a test** and lock the phone. It should show within a few seconds.

Step 1 puts one package (`cryptography`, and what it needs, all in fixed versions) in
`~/.agent-office/lib`, for the Python you run it with. Run it again after an update of Python.
`uninstall` names that folder and leaves it there. If your Python has a `cryptography` of its own,
that one is used; Settings says so when it is another version.

You get one at the same moments as with ntfy, with the same quiet hours and grouping. For a single
question it names the session and shows the question, what it is about and the choices; a tap opens
the app at that question. One that you answered or closed before its notification went out is not
sent. The icon shows how much waits on you, of all customers. A session that asks whether you trust a
folder only says that it waits in Herdr, and a prompt that may be about that only that it stopped. At
most ten devices; each can be removed in Settings, also from another one, and then stays off until
you turn it on there again.

What leaves the computer: each message is encrypted for that one device. The push service of the
browser's maker (Apple, Google, Mozilla or Microsoft) sees when a message is sent, to which device and
how long it is, not what it says. The lock screen does show the text: turn off "Show the question in
the notification" in Settings, or previews in the iPhone's settings, if others can see your phone.
Without Tailscale on, the notification still comes, but the app cannot reach the office.

The keys and the addresses of the devices are in `data/push.json`, readable by your user only.
Whoever has that file can send notifications to your devices.

**What gives no notification.** Claude Code blocks a prompt of an unattended session by itself after a
while, and shows a countdown. When another agent started that session, the prompt is in the Inbox only.

**Notifications through ntfy.** This works beside the app's own, or in place of them; with both on, you
get each question twice. Pick a long random topic name, set `notify.ntfy_url` to
`https://ntfy.sh/<that name>`, install the ntfy app and subscribe to the same topic. A push
is sent when a new question opens and when a session works longer than
`notify.stuck_minutes` on one turn; `notify.digest_at` adds one summary a day. The server
watches on its own, so no page has to be open. Anyone who knows the topic name can read
the pushes, which is why the default text says nothing about your work.

**Answering from an ntfy push.** With `notify.actions` and `notify.link` set, the push for a
stopped prompt shows the last lines of that prompt and two buttons, "Press 1" and "Press
Esc", which press that key in the terminal. What the key means depends on the prompt, so
read it first. Two things to know before turning it on: the prompt text then travels
through ntfy, and the buttons only work while your phone can reach the page (Tailscale).
Each button carries a secret that is valid for that one question only, and reaches only the
prompt that the push showed. A tap on the push itself opens the page at that question. A
button of a push from before an update presses nothing; you get a new push instead.

**Access.** The server listens on this computer only. To open the page on your phone, use
Tailscale: set `"tailscale": true`, run `tailscale serve --bg 4477` once, install Tailscale
on the phone with the same account and open `https://<computer>.<tailnet>.ts.net`. Only the
Tailscale user that owns the computer is let in. Do not use `tailscale funnel`: that would
put a page that can type into your terminals on the public internet.

**As an app.** In Safari, Share (it can be behind the **…** button) and then **Add to Home Screen** gives the page its own icon and
no browser around it. The header then has a **Reload** button, right of the customer. It
comes back to the same view and customer, with a half-typed answer still there; it asks first
when a message, a task or a change of the team would be lost, and when the office cannot be
reached the page stays as it is. (**Refresh**, in the Inbox, is something else: it has a
customer's sources checked.)

After an update of the office that changes how the app sits on the screen (the status bar at the
top, for one), remove the icon and add it again once: iOS reads that only when the icon is made. Do that before you
turn on notifications: a new icon most likely needs them turned on again.

**Touch and folding screens.** With a finger everything to tap is at least 44 points high. When a
screen folds, what you were reading or typing stays in front of you; so does the item you chose when
you make a window narrow with a mouse. Opened in landscape (821 to
1100 wide), the Inbox, Work and Settings stand in two halves, one on each side of the fold. When
something sits wrong on a device, **Settings**, **Advanced**, **Screen** says what the screen
gives the page; send a picture of it. Nothing is sent from there.

Under **History** in Work you also find the last night (`night_from` to `morning_at`, 19:00 to
07:00 unless you set them) and the last 7 days. With `morning_at` set, for example `"07:30"`,
you get one push at that time with the night's result.

Warnings are off until you set a line in `notify`: `spend_day` (dollars a day),
`spend_ticket` (dollars per ticket) and `limit_left` (percent left of a Claude or Codex plan
limit). Each crossed line gives one push and shows in a line under the header.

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
- Right before anything is typed, the office looks at the live terminal: the same prompt, and
  for a message, Esc or End the same tool, folder and session as on your page. When it is not,
  or cannot be read, nothing is typed. Between that look and the typing is a moment in which
  a terminal can still change.
- Follow-ups are served only with the page's token. They are never part of the overview that
  the page fetches without one, and what other people wrote is shown as plain text. The one
  exception is **Discuss**: its session shows there like every other one, with its name, made of
  the first words of the summary, and its screen while it waits on you.
- `data/questions.jsonl` keeps the last 500 questions with the text that was on screen.
  It can hold anything your terminal showed; it is not in git.

## Tests

They run on every push (see `.github/workflows/tests.yml`). Changes per version are in
[CHANGELOG.md](CHANGELOG.md). The tests of the page's JavaScript need node 18 or newer and are
skipped without it.

```sh
python3 -m unittest discover tests
```

They run in temporary folders and never touch Herdr, your settings or your data. The tests of the
encryption and the sending need the package `cryptography` and are skipped without it; the top of
`tests/test_push.py` says how to run them with it. They send to a fake push service on your computer.

## Licence

MIT, see `LICENSE`. `vendor/three.module.min.js` is three.js, also MIT, copyright the three.js authors.
