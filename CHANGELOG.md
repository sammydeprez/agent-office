# Changelog

## Unreleased

- Restart the office after updating: the new page does not work with the old server.
- Customers: a switch above the room shows one customer's sessions, questions, tickets and
  spend on every tab, with that customer's project manager at the front desk. The number on it
  is what waits on you per customer.
- Follow-ups tab: one list per customer of what waits on you, what you wait for, what is still
  to do and what is new, from Jira, GitLab, Slack and the boards. Checked every weekday morning
  and on Refresh, with draft replies to copy. Nothing is ever sent.
- The first Slack check of a customer in a busy workspace asks far less of Slack, and when its time
  runs out the next check gets further instead of stopping at the same place.
- Settings lists a customer's Slack channels, each with a switch.
- The demo has two made-up customers.
- Small talk: agents on a break who stand close to each other chat in made-up words, with
  speech bubbles. Can be switched off in Settings.
- Board tab: one line per session, and the tickets in columns by their newest report.
  Each repo has its own colour, with filter chips on top; a click on a session line shows
  only the tickets of that session's folder.
- Answer panel in the Office view: "answer here" puts the question cards beside the room.
- A slimmer Needs you tab: spend moved to Today, the ticket list to Board, the phone setup
  to Settings.
- On a phone the parts of a page are tabs instead of one long page: "To answer" and "To
  review" in Needs you, and one tab per column on the Board.
- Hook events in Settings: the last 300 events as they arrived, with a filter.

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
