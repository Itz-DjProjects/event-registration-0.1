# ETHOS'27 — website plan

Goal: a seat-safe registration app for the events of ETHOS, IIM Sambalpur's
Business · Cultural · Sports fest. It keeps the neon ETHOS design.
Rules: registered ≤ seats always; one registration per roll number per event;
cancel frees a seat once, in one commit.

| Page | Route | Contents |
|---|---|---|
| Home | `/` | Hero, marquee, About, verticals, featured rail, **live seat board**, Experiences, Guests, Updates + FAQ, how-to band |
| Events | `/events` | Filter chips + search; each card shows seats left |
| Vertical | `/events/<slug>` | Vertical hero + its events |
| Event | `/event/<slug>` | Facts, seat meter, register panel (or waiting list), who's registered |
| Ticket | `/event/<slug>/register` (POST) | Registration number, status |
| My registration | `/cancel` | Look up by reg. no. + roll number, cancel |
| Summary | `/summary` | Registrations per event, seats, left, waiting |
| Schedule | `/schedule` | Grouped by date (TBA last) |
| Team | `/team` | Organising committees |
| Manager | `/admin/...` | Add/edit events, change seats, delete empty events, people, CSV, announcements |

Removed in this version:
- sponsors, gallery and poster art
- student accounts and the dashboard
- fees and payments, teams, prizes and rules, coordinators

Rules followed:
- no invented sponsors, guests, dates or contacts; those stay placeholders
- animations only use transform and opacity, and reduced motion is respected
