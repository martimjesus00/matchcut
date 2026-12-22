# data/ (nothing here is versioned)

| Folder | What | Written by |
|---|---|---|
| `raw/<id>/<vN>/` or `raw/<id>/table/` | the match's Wyscout files, or its event table, read-only copies | `matchcut add`, the app |
| `manifests/<id>.json` | files, checksums, periods and the video offset of each match | `matchcut add`, `matchcut offset` |
| `video/<id>/` | the match video when it was uploaded in the app or added with `--copy-video` (otherwise it stays where it is) | `matchcut add`, the app |
| `labels/<id>_extensions.csv` | the analyst's extensions of parts (extend buttons) | the app |
| `uploads/<token>/` | files uploaded in the app, until the match is added | the app |
| `cache/` | unzipped archives | the loader |
