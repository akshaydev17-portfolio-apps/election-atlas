# Import inputs committed here

The D1 import reads the atlas data of the pinned github.io commit
(`backend/atlas-source.json`). A file under this directory, at the same path
relative to `data/`, replaces that file as the import input, or adds one the commit
lacks. Atlas data no longer lands on github.io, so a published file that changes or
is new after the move enters here.

| file | why it is here |
|---|---|
| `results/ls/{1980,1984,1989,1991,1996,2004}.json` | Rebuilt by `countries/IN/harvest/build-ls-results.py` from each year's ECI report PDF. The rebuild was made on the github.io branch `fm/pf-atlas-ls-legacy-rebuild` (`6e5a409`), whose PR there was closed unmerged so that the fix lands here instead. The files in the pinned commit gave 2 to 8 seats a year to IND, by a winner rule the builder has since fixed. Each file names its sources with sha256 and fetched_at, and rebuilding it from those exact files reproduces it byte for byte. |
| `results/ac/{STATE}/{cycle}.json` and `-detail.json` for 23 legislatures | The latest general election to each assembly the pinned data has no map or result for (and Assam 2021, held on the map before the 2023 redraw), written by `countries/IN/harvest/harvest-ac-results.py --out countries/IN/inputs/results/ac` from the Election Commission's statistical report spreadsheets. Each carries the `delimitation` it was held on; the maps are in `data/geo/ac/` (`docs/adr/0007-assembly-maps-for-every-legislature.md`). |

The deploy compares the D1 export against the pinned commit's data with this
directory laid over it.
