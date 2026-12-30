# 10. Assembly maps for every legislature: Esri India's layer for 23, reused under a licence held by the owner

Status: Accepted when this change merges
Date: 2026-12-30

## Context

India has 31 legislative assemblies. The atlas drew the constituencies of 8 (Bihar, Chhattisgarh,
Haryana, Odisha, Punjab, Tamil Nadu, Uttar Pradesh, West Bengal) from DataMeet's `India_AC`, and
held assembly results for those 8 only. On the state page of each of the other 23 the assembly
panel read "There is no map of this state's assembly constituencies here.", followed by a sentence
on why the only current national boundary set was not drawn from. This change removes both.

That boundary set is Esri India's "India Legislative Assembly Boundaries"
(`https://www.arcgis.com/home/item.html?id=b3404a82175444a49fdb1ce223ff8b6c`), credited on its own
page to the Election Commission of India and Esri India. DataMeet's set cannot stand in for it: its
README says the shapes of Jammu and Kashmir, Jharkhand, Assam, Manipur, Nagaland and Arunachal
Pradesh "appear to be pre-delimitation boundaries", and it predates Telangana and the redraws of
Assam (2023) and Jammu and Kashmir (2022).

## Decision

**The owner decided on 2026-12-28 that the maps of all 23 come from Esri India's layer.** The owner
stated on 2026-12-28 that the owner holds a licence that permits the reuse and that the licence
document cannot be shown.

Every sentence in this record on that subject is one of a fixed set, kept in
`countries/IN/boundary-licence-statements.json`; `tools/test_licence_statements.py` fails on any
other.

### What the layer's own page says, and what this repository holds

This is stated plainly because the two do not agree on their face.

- **The layer's published terms do not permit export for offline use.** Read on 2026-12-30, the
  item page says: "This work is licensed under the Esri India Master Terms of Use. Important Note:
  This layer is intended to support online visualization and analysis. Users are not permitted to
  export data for offline use."
- The same page says the item needs an ArcGIS organisational subscription or developer account.
  The service answered the harvester's requests without one. The harvester sends no credential and
  no token, and none is stored anywhere in this repository.
- **This public repository holds shapes derived from the layer on the owner's statements of
  2026-12-28.**
- **No one who has worked on this repository has seen the licence, and nothing here verifies
  it.** The record says so in `licence_note` in `countries/IN/sources.json`. If the statement
  stops holding, the 23 files and their entries in
  `data/geo/ac/coverage.json` are what to remove: a state with no entry draws no assembly map and
  says "No map of …'s assembly constituencies has been added yet."

What is committed is derived shapes, not the layer: each seat's outline simplified to about
sixteen points a seat on average, on a 10,000-step grid, with the seat's name and number and the
Lok Sabha seat it is a segment of. The layer's answers themselves are not committed; a harvest
keeps them in a cache outside the repository.

### The line beside every map

The provenance wording is fixed and is not shortened: **publisher, title and address, the day it
was fetched, and "Reused under a licence held by the owner (owner statements 2026-12-28)."** The
state page prints it under the assembly map, the link going to the layer's own page. The words
come from one place, `boundaries` in `countries/IN/sources.json`; `coverage.json` carries a copy
for the pages, and the provenance gate fails if the copy differs by a word, if a source whose
`licence` is `owner-held-licence` lacks its `published_terms` or its `basis`, or if a map names a
source the registry does not hold.

### How it is fetched

`countries/IN/harvest/harvest-ac-boundaries.py` asks the layer's query endpoint once a state (twice
for Madhya Pradesh, whose 230 seats in one answer the server refused with a 500), through
`harvest/politefetch.py`: one request at a time, a gap between requests, and the atlas's client
string `Election Atlas (+https://akshayprabhakant.com/elections/)`. Each map's entry records the
exact address asked, the time, and the sha256 of the answer. The harvester stops, writing nothing,
on a state whose seats are not numbered 1 to N once each, an answer cut short, a row of another
state, a seat whose name is not the one the Election Commission gives that number, or a name with a
control character in it. (Four Assam names reach the harvester with U+0002 and a space where a hyphen
was lost; the hyphen is put back.) One pair of names is corrected by hand: the layer calls Meghalaya's
seat 50 South Tura and 51 North Tura, while the Commission and DataMeet both have them the other way
round, with the same numbers and shapes. The harvester keeps the layer's numbers and shapes and
exchanges the two names (`MISNAMED`).

### The earlier maps of Assam and Jammu and Kashmir

Two legislatures were redrawn after the 2008 order, and an election is drawn on the map it was
held on:

| legislature | current map | earlier map | elections on the earlier map |
| --- | --- | --- | --- |
| Assam | 2023 redraw, 126 seats, Esri India | 1976 order, 126 seats, DataMeet | 2021 |
| Jammu and Kashmir | 2022 redraw, 90 seats, Esri India | 1995 order, 87 seats (Ladakh's 4 among them), DataMeet | 2014 |

The earlier maps come from DataMeet's `India_AC`. DataMeet's licence was read on 2026-12-30 in the
folder's README: "The dataset is shared under Creative Commons Attribution 2.5 India license."
Attribution is due and is printed beside each map drawn from it. The same README notes "some shift
in the data"; these are the same file and the same caveat as the 8 maps the atlas has always drawn.
Each earlier map's seats were checked against the result of the election held on it: every seat
number of the 2021 Assam report is on the 1976 map and no other.

The record of the 8 older maps said DataMeet's licence was MIT. It is CC BY 2.5 India, and now says
so. Those 8 files are unchanged; they were derived before a record of the fetch was kept, so their
entries are marked `record: checked` and carry what a comparison with DataMeet's file found on
2026-12-29 (seat numbers identical; between 87 of 90 and all of each state's seats cover the
interior point of the same seat in DataMeet's file).

### One map a delimitation, keyed per election

`data/geo/ac/coverage.json` holds, for each legislature, `maps` keyed by the delimitation's year,
`current` (the one in force, always the file `geo/ac/{region}.json`, so no page's address changed),
and `cycles`, the map each general election was held on. A map that has been replaced takes its
year in its name (`geo/ac/IN-AS-1976.json`). When a new delimitation is published for a state, its
map is added as a new entry, `current` moves, the map it replaces is renamed with its year, and
elections already held stay on the map they were held on. Nothing in the pages names a state.

An assembly result document carries the `delimitation` it was held on. The database's `seat` table
was already keyed by delimitation, so the two Assam elections land on two sets of 126 seats and
**no migration is needed**. The provenance gate fails a result whose `delimitation` or seat numbers
are not those of the map `cycles` gives that election.

Four legislatures (Arunachal Pradesh, Jharkhand, Manipur, Nagaland) were not redrawn by the 2008
order. Their one map is keyed `2008` like the others, for one rule across the country, and its
entry says in a note that these are the seats in force, drawn earlier.

### Which Lok Sabha seat each assembly seat belongs to

The layer does not say. It is taken from the Election Commission's General Election 2024 report,
table 34 ("Details of Assembly Segment of PC"), joined by seat number, with the seat's name
compared on the way. That table lists nothing for Surat, whose member was returned unopposed in
2024. Surat's seven segments are placed by a rule the harvester applies to any state: when the
table leaves out the segments of exactly one Lok Sabha seat of a state, the unlisted assembly seats
are that seat's, provided each lies inside it on the atlas's own Lok Sabha map. The map's entry
records which seats were placed this way (`nesting_by_position`); today it is Surat alone.

### Results

The latest general election to each of the 23 assemblies comes from the Election Commission's
statistical report spreadsheets, by the harvester and the cross-checks the first 8 use (table 10,
against tables 5 and 9), plus Assam 2021 on the earlier map. Three things the reports do that the
first 8 never did:

- **A member returned unopposed** (ten seats in Arunachal Pradesh 2024, one in Nagaland 2023). Table
  10 leaves the seat out, or lists one candidate with no votes. The member is taken from table 8
  (Constituency Data Summary) only where that table says the seat was uncontested; the document
  lists the seat under `uncontested`, and the pages say the member was returned unopposed and that
  no poll was held, rather than show a margin of nothing.
- **Meghalaya 2023**: table 10 prints the "none of the above" row for one seat only, while its own
  grand total counts all sixty. The other 59 rows are taken from table 8, and only because they
  close the gap to that grand total exactly; the document lists them under `nota_from_table_8`.
- **Sikkim's Sangha seat** (32) is reserved for the monastic community and has no territory. It is a
  seat of the map with no shape; under the map the page says so, says that
  the seat is counted in the table of seats won, and links its MLA page, where its result is.

### Seats too small to read

Measured on the built state page, in a browser, with every map shown whole in one frame: at 1440 px
no legislature but Delhi's had every seat as wide as 12 px, none had every seat as wide as 24, and
at 360 px Uttar Pradesh's 403 seats shared a frame 320 px wide. Two things are done about it, both
in the one map component the state page draws its two maps with (`frontend/lib/mapview.ts` holds
the arithmetic).

- **Puducherry is drawn as four named insets.** Its territory lies in four parts hundreds of
  kilometres apart (Puducherry, Karaikal, Mahe, Yanam). In one frame its 30 seats covered 0.04% of
  the frame, the widest of them 1.9% of its width. Each part now has its own frame, fitted to that
  part alone, under its name, as a printed atlas draws it. `data/geo/areas.json` lists the parts,
  with the Government of Puducherry's page as the source of their names; a state absent from that
  file is drawn in one frame as before. Insets were chosen over a zoom alone here because the parts
  are few, named and far apart: a zoom alone leaves the first view a scatter of specks that a
  visitor has to find before anything can be read.
- **Every map zooms.** Insets cannot do this for the rest: every large state has city seats a
  few pixels wide (Mumbai's draw under 1 px at 360), an inset a city would need a hand-kept list of
  cities and several frames a state, and on a phone no arrangement of frames gives 403 seats 24 px
  each. So a click or tap on a seat drawn smaller than 24 CSS px zooms in on that seat instead of
  acting on it, buttons under the map zoom in, out and back to the whole map, and a zoomed map is
  moved by a drag. 24 CSS px is the minimum target size of WCAG 2.2 (success criterion 2.5.8): a
  circle that wide must fit inside the seat as drawn. Each map zooms as close as its own smallest
  seat needs and no closer. A Lok Sabha seat is a link: under 24 px the first click zooms, and at
  size it opens its page; a key press on the link opens it at any size. On a zoomed map, keyboard
  focus brings the focused seat into the frame at the same zoom. A year with state-level results
  only is drawn as one fill, with no seats, and does not zoom.

What the tests hold the page to, in a browser on the built site at 1440 px and at 360 px, for both
maps of all 31 mapped legislatures: shown whole, the seats cover at least a tenth of the frame (one
frame's emptiest, Andhra Pradesh, covers a quarter; Puducherry's insets 12% at the least); at the
closest zoom the buttons reach, a 24 px circle fits inside every seat; and tapping where each
legislature's smallest seat is, again as the map zooms, arrives at that seat at size, in the frame.

Not done, and said here so it is not taken as done: the Lok Sabha map and the map of states this
repository holds have no shape for Mahe, so on the Lok Sabha map Mahe's inset is drawn empty and
says "Not on this map"; the national map of Lok Sabha seats is as it was, with its own small seats;
and an assembly seat still opens nothing from the state page's map, as before.

Jammu and Kashmir 2014 is published only as PDF. It is listed as an election on the 1995 map, the
page draws that map unfilled and says the result is not available yet.

## Consequences

- **This change brings 48 new result documents, and no import is run by hand.** The deploy to
  pre-prod that follows the merge imports them into pre-prod's copy of the database, and the
  release imports them into the live one, by the same step of `deploy.yml`
  ([ADR 0006](0006-new-data-reaches-pre-prod-on-the-merge-and-the-live-database-inside-the-release.md)).
  The committed `data/availability.json` lists them, and is checked against the export made after
  that import.
- An import of the new documents alone is 45,307 rows written. A database built from nothing with
  them is 44,762 rows larger: 165,094 against 120,332. These are estimates, printed by
  `backend/d1/ingest.py` at this commit, not readings from D1. The import runs once into pre-prod,
  on the merge; again there only when a later deploy makes a new copy of the live database before
  the release; and once into the live database. ADR 0006 sets the rows written against the
  account's allowance, and
  [ADR 0008](0008-the-pre-prod-database-is-copied-only-when-needed-and-a-guard-on-rows-written.md)
  says when a copy is made and sets the guard on rows written.
- The repository grows by 25 map files, 775,007 bytes together, and 48 result files, about 1.7 MB.
  A state page loads one map file, the largest new one being Maharashtra's 81,992 bytes (Uttar
  Pradesh's, already there, is 119,730), and a second only when a visitor chooses an election held
  on an earlier map. Each assembly map is drawn inside its own outline, its seats merged, since the
  state outline the Lok Sabha panel uses comes from another source and an earlier map need not
  cover today's state.
- The Lok Sabha pages of the 23 now list their assembly segments: 537 of the 543 seats do, the
  other 6 being the union territories with no assembly.
- A map is only as current as its fetch. A seat renamed or redrawn after 2026-12-29 is not picked
  up until the harvester is run again, and the page prints the fetch day so a reader can tell.
- This public repository holds shapes derived from the layer on the owner's statements of
  2026-12-28. Nothing else here supports the reuse.
