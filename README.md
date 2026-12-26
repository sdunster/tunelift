# TuneLift

Copies your own music off an iPhone and into the macOS Music app, with ratings, play counts,
favourites, lyrics, artwork and playlists. Needs macOS 14 or later.

```
uv sync
uv run tunelift doctor            # can it reach the phone and Music?
uv run tunelift scan -v           # what is on the phone
uv run tunelift pull              # copy it to ~/Music/TuneLift; Music is not touched
uv run tunelift import --dry-run  # what would be added
uv run tunelift import            # add it to whichever library is open
uv run tunelift undo              # remove what the last import added
```

`pull` and `import` can be stopped and run again; they carry on where they left off.

## Safety

- The phone is only ever read.
- `import` and `undo` start straight away, without asking. `import --dry-run` shows which library is open and what would change.
- Music is closed, its library database backed up, and reopened. If the library is then a different
  one or a different size, the import stops.
- One song is imported and checked before the rest.
- Songs already in the library (same title, artist, album and length) are left alone, as are existing playlists: one of the same name is skipped, not duplicated.
- Each addition is journalled as it happens. `undo` removes only those. It moves their audio files to the Trash.

To restore a backup by hand: quit Music, then replace the `.musiclibrary` named in
`imports/<date>/session.json` with the copy in `imports/<date>/backup`.

**With Sync Library on, additions and removals also reach your other devices.**

### Trying it on an empty library

Quit Music, then hold Option while opening it and choose Create Library. Hold Option again later to go
back to your usual one. `tunelift` uses whichever library is open, and shows you which.

## Limits

- FairPlay-protected files (Apple Music downloads, old `.m4p` purchases) are skipped.
- Music does not let anything set "date added". Songs are added oldest first to keep the order.
- Smart playlists become ordinary ones.
- The phone's database is undocumented. If it cannot be read, song tags are used and playlists,
  ratings and play counts are lost; the tool says so.

## Layout

Paths are inside `src/tunelift/`.

| File | Role |
|---|---|
| `device.py` | read-only phone access (AFC) |
| `library_db.py` | reads the phone's music database |
| `pull.py`, `audio.py` | copying, DRM detection, tags, artwork |
| `musicapp.py`, `scripts/` | control of Music, by AppleScript |
| `importer.py` | plan, import, verify, undo |
| `cli.py` | the only place that prints or prompts |

| `api.py` | the same tasks as JSON events, for the app |
| `/app/` | the SwiftUI app, which bundles the above as a helper |

## The app

`app/build.sh` builds `dist/TuneLift.app` (Apple silicon, macOS 14 or later). To send it to someone else it
must be notarised, or their Mac will refuse to open it:

1. In Xcode > Settings > Accounts > Manage Certificates, add a "Developer ID Application" certificate.
2. Run `xcrun notarytool store-credentials tunelift` once and follow the prompts.
3. Run `app/build.sh notarise` and send `dist/TuneLift.zip`.

The app carries its licences and this source (Help > Licences and Source Code).
Music cannot be told which library to open, so for any other library the app has the person hold Option.

## Tests

`uv run pytest`. They need macOS and `ffmpeg`, and use a fake phone and a fake Music app, so they never touch yours.

## Licence

This source code is under the [MIT licence](LICENSE). The built app also bundles `pymobiledevice3` (GPL-3.0) and
`mutagen` (GPL-2.0 or later), so the app as a whole is distributed under GPL-3.0.
