# data/ (nothing here is versioned)

| Folder | What | Written by |
|---|---|---|
| `raw/<id>/<vN>/` | the match's Wyscout files (events.json, match.json, ...), read-only copies | `matchcut add` |
| `manifests/<id>.json` | files, checksums, periods and the video offset of each match | `matchcut add`, `matchcut offset` |
| `video/<id>/` | the match video, only with `matchcut add --copy-video` (otherwise it stays where it is) | `matchcut add` |
| `labels/<id>_extensions.csv` | the analyst's extensions of parts (extend buttons) | the page |
| `cache/` | unzipped archives | the loader |
