# Changelog

## Unreleased

- Hours per customer (Work, History, and `python3 server.py hours`): how long the agents themselves worked, without the
  time they waited for you, for another agent or on a timer; with clock hours, the messages you typed, the list-price
  cost of the counted tokens, agents, tickets and a CSV. The spend elsewhere on the page says "main sessions only" where
  it lacks the subagents. The record is kept in `~/.agent-office/hours/`, without any text, and outlives the logs.
- Beside those hours, in an opened customer: your merge requests and the tickets they delivered (from the local git
  history), the median and average hours and list price per ticket with what is not in them, an estimate of your own time,
  the share of reviewing, fix rounds and how long agents waited for you. "Delivered tickets (CSV)" (`--tickets`) has a row
  per delivered ticket. The CSV of the hours has new columns behind the others.
- Hours are tied to a ticket by the brief of an agent before the folder it stands in, and an agent with one ticket gives it
  all its time at that customer. The first count after this update reads the logs once more for that; the totals per day
  and customer do not change, and a day of which a log is gone keeps its figures.
- Inbox: an agent that finished its turn shows the last thing it said, not only that it waits. Where that
  ends in code, a table or a bare "Done", it still says that it waits. Notifications are unchanged.
- Inbox: To do names the source in place of your own name, every row shows its customer under All customers,
  and on a phone the text takes two lines.
- A board that cannot be read is told on the customer's card in Settings, no longer above the Inbox and in its count.
- The screen text of a question gets shorter until the reply field, or the choices of a stopped prompt, show;
  where that is not enough, "Reply" or "Answer" goes there. A stopped prompt is never cut through: what stands
  around it goes, or nothing does. An item opens at its top.
- Work on a phone and in a narrow window shows only the sessions that wait for you, are stopped or are long on one
  turn; the others are one line. On a wide screen sessions are on the left and tickets on the right.
- The reports of a ticket read as formatted text, with "Plain text" for the original.
- Office: name tags no longer cover each other. In a crowd a long name is cut short, and who does nothing loses the
  tag: tap or point to see the name. On a phone the room takes only the height it needs, and two fingers zoom.
- With a finger: 16 px text in fields, so that an iPhone does not zoom in, no zoom on a double tap, a tap shows at
  once, and targets stand apart.
- GitHub as a source of follow-ups: your pull requests, those that wait for your review, open review
  comments and the issues that are yours, in the repositories that you name. It reads only, with a
  fine-grained token of your own in the Keychain. Setup is in the README.
- One notification for a prompt that Claude Code will block by itself, not one each 20 seconds: the countdown
  on it counted as another question. For the same reason an answer from the page was often refused.
- No notification for such a prompt when another agent started the session: that one goes on without an
  answer. The prompt is in the Inbox while it is open, and a prompt that waits for you still notifies.
- Dev Center as a source of follow-ups, a ticket tracker like Jira: your work items, new comments of
  others, status changes and the questions that wait on you. Sign in once with
  `python3 server.py sign-in <customer> devcenter`. That approval technically allows writing and
  deleting too; the office only reads. Setup, and how to withdraw it, is in the README.
- Azure DevOps as a source of follow-ups, beside GitLab: your active pull requests, those that wait
  for your review and their open comments. It signs in with `az login`, so there is no key to keep.
  Setup is in the README.
- Notifications from the app itself, on an iPhone from the Home Screen and in other browsers, beside ntfy
  or without it: `python3 server.py install-push` once, then Settings, Notifications, Turn on. They are
  encrypted, show the question, and a tap opens the app at that question without losing what you typed.
- The icon of the installed app shows the number that waits on you.
- A link to a question that is newer than the open page no longer says that it is closed.
- Codex and older versions of Claude Code ask in other words whether you trust a folder. The page and ntfy
  now know those too, and one with more lines below it: that is answered in Herdr only.
- As an app on an iPhone: remove the icon and add it again once, before you turn on notifications. The
  status bar is no longer see-through, which closes the strip that stayed under the bar at the bottom.
- Folding screens: what you chose, typed in or have the focus in stays open when the screen folds, with
  "‹ Inbox" and Back. Opened in landscape, Inbox, Work and Settings stand in two halves around the fold.
- With a finger everything to tap is at least 44 high, the four parts of the Inbox always fit, and on a
  low screen the buttons of an item no longer stay over the text. With a mouse one thing changes:
  a window made narrow keeps the item you chose open, as a fold does.
- The page keeps clear of the side insets, and Settings, Advanced, shows the screen's measurements.
- Restart the office after updating: the new page does not work with the old server.
- Four views: Inbox, Office, Work and Settings, at the bottom on a phone. Old addresses such as
  `#needs` and `#board`, also in earlier pushes, still lead to the right one.
- One inbox for what waits on you: agents that are stopped first, then people. What is older than
  two weeks is folded and not in the badge.
- Work takes the place of Board and Today: figures of today, your sessions, the tickets of the
  last 7 days by where they stand, a new session, and History. A long group of tickets shows the
  rest on a click.
- The room no longer says who handed in a report, and History no longer repeats the figures of
  today or lists every report per ticket.
- A new look, light and dark: as your device, or as you choose in Settings.
- Customers: a select in the header shows one customer's sessions, questions, tickets and spend,
  with that customer's project manager at the front desk. The number on it is what waits on you.
- Follow-ups, in the Inbox: what waits on you, what you wait for, what is still to do and what is
  new, from Jira, GitLab, Slack and the boards. Checked every weekday morning and on Refresh, with
  the messages and a draft reply to change and copy. Nothing is ever sent.
- What you close yourself can be undone for an hour.
- Right before keys are typed into a stopped prompt, from the page or a push, the office reads the
  terminal again and sends nothing when the prompt has changed or cannot be read. Output of another
  command above a Codex prompt, or a moved ❯ when you press a number or Esc, is no change.
- A reply, a message, Esc and End look at the live session first too, and send nothing when another
  session has that address by now. A session that is stopped on a prompt takes no message and no Esc
  in Work: answer it in the Inbox.
- After an update an open page loads itself again, never over something you typed. A push from before
  the update presses nothing any more: you get a new one, and a tap on it opens that question.
- Discuss, on every open item in the Inbox and in the ticket reader: starts a session that has read the
  item or the ticket, says how it understands it and changes nothing until you say so (Claude Code runs in
  plan mode). Each of its answers waits for you in the Inbox, under the item or the ticket it is about.
- Claude's question whether you trust a folder is shown as what it is: answer it in Herdr, not on the page.
- An error of a start that takes too long no longer shows the whole command.
- An error of Herdr instead of its list of terminals no longer counts as "no terminals".
- A Reload button in the header when the page is installed as an app, on an iPhone for example.
- The first Slack check of a customer in a busy workspace asks far less of Slack, and when its time
  runs out the next check gets further instead of stopping at the same place.
- Settings has a card for each customer: its folders, what is read and whether it works, a key that
  is missing in the Keychain and what is not set up. Replies, the time of the daily check and the
  budget can be changed there.
- The Slack channels of a customer, each with a switch, are on its card.
- A customer without a source is no longer called "All clear" in the Inbox.
- The demo has two made-up customers.
- Hook events in Settings: the last 300 events as they arrived, with a filter.
- Removed: the toy bricks theme, the adventure village theme, and the small talk of agents on a
  break, with their switches. In `themes` in config.json, `base` and `page` are now ignored; the
  room colours still work.
- The page needs Safari 17.5 or Chrome 123, or newer.

## 0.2.0 (2026-12-24)

- A session that ends its turn without asking anything goes to a quiet list, "Finished,
  nothing asked": no push, not in the badge. Judged from its last lines.
- Mute pushes for one session.
- Your sessions: read a session's recent output, press Esc in it or end it, from the page.
- Templates: saved tasks for "Start a new session".
- A ticket's dialog can send a message about that ticket to one of your sessions.
- A warning when a tool's hook events stop arriving while Herdr shows its sessions working.
- Spend and limit warnings are remembered over a restart, so they do not push twice.
- Your own themes in config.json: colours for the room and the page, on top of a built-in theme.
- A quick start at the top of the README.

- Start a new session from the page: pick a repo, type the task.
- A stopped prompt shows its own choices as buttons, on the page and on the push.
- A click on a ticket opens its brief and reports.
- Team editor in Settings, saved to config.json.
- An agent started by another agent no longer counts as a question for you when it finishes
  its turn; a prompt it is stopped on still does.
- Warnings: a push when the day's spend, a ticket's spend or a plan limit crosses a line you set.
- The timeline fills in today's reports at start.
- A short demo GIF in the README.
- Today view: the last night's result (with an optional morning push) and the last 7 days.
- Themes: brick and stone walls, scenery outside the room (brick trees and a baseplate; pines,
  a well, a signpost and fireflies), a campfire, shields, potions and a slime in the village.
- A question card can be closed without an answer, for when it was only a message.
- The Linux install (systemd user service) is tried on Ubuntu 24.04 in a container.
- Sending a message to a session that is stopped on a prompt is refused with a clear note.

## 0.1.0 (2026-12-24)

The first tagged version.

### The page

- **Office**: a 3D room with every agent at a desk, in three themes (office, toy bricks,
  adventure village).
- **Needs you**: open questions with an answer box, a box to send a new message, failed
  reports, sessions that work unusually long, spend per project and per ticket, Codex plan
  limits and tokens, and the tickets of the last 7 days.
- **Today**: a timeline of briefs and reports, and how long each question waited.
- **Settings**: theme and opening view, kept in the browser.
- Live updates: the server pushes the state right after every agent event.
- A phone layout, a home-screen icon and access over Tailscale.

### What it follows

- Claude Code, Codex and Antigravity sessions, through their hooks.
- Sessions on a second computer (`install --report-to`).
- The agent team's files in `.agent-work/`: board, tickets and reports with a status line.
- Herdr terminals, when Herdr is installed, for reading screens and sending answers.

### Notifications

- Pushes through ntfy for new questions, sessions that work too long and a daily digest,
  with grouping and quiet hours. Answer buttons on the push are opt-in.

### Known limits

- Spend in money covers Claude Code only; Codex is shown in tokens.
- The Linux service (systemd) and the second-computer setup are not yet tried on real machines.
- The answer buttons on a push are covered by tests only.
