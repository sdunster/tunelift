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
uv run tunelift clean             # delete the pulled copies that Music has its own copy of
uv run tunelift undo              # remove what the last import added

uv run tunelift transfer          # or: pull and import together, one song at a time, keeping no copies
```

`pull` and `import` can be stopped and run again; they carry on where they left off.

## Disk space

`pull` keeps every song in `~/Music/TuneLift`, plus a second copy of any whose artwork has to be added to the
file, and Music then makes its own. That is two to three times the size of the music, so `pull` stops at the
start if it might not fit (`--songs-only` overrides this). `clean` deletes the first two afterwards.

`transfer` ("Use less space while copying" in the app) copies, imports and deletes one song at a time, so it needs
room for Music's copies, a few songs and 1 GB. The space used in the end is the same as `pull`, `import` and
`clean`; only the free space needed along the way is less. If you have the room, use those instead, because with `transfer`:

- It is slower, as each song is added and checked separately.
- The phone must stay connected until the last song. The app has you unplug it while Music restarts, then plug it back in.
- Music can't be used for the whole run, not just the import.
- No copies are left on this Mac, so importing into another library, or again after an undo, needs the phone.
- Music must be set to copy files into its media folder.

It is also the one to use for later top-ups after `clean`, since `pull`
would copy everything again.

Both delete a song only once Music reports it in this library, stored outside `~/Music/TuneLift`, and that file
is there, readable and complete. Music has no documented way to ask whether "Copy files to Music Media folder
when adding to library" is on, so this checks what it did. If it is off, `transfer` stops at the first song and
takes it out again, and `clean` deletes nothing.

## Safety

- The phone is only ever read.
- `import`, `transfer`, `clean` and `undo` start straight away, without asking. `--dry-run` (not for `undo`) shows which library is open and what would change.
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

## Releasing

1. Set the version in `app/Info.plist` (and add one to `CFBundleVersion`) and `pyproject.toml`, run `uv lock`, and
   write `.github/release-notes/v<version>.md`.
2. Push that to `main`, then push a `v<version>` tag. GitHub Actions tests, builds, signs and notarises the app and
   leaves a draft release. Running the workflow by hand does the same without a release.
3. Try the app from the draft with a real iPhone and an empty library, then publish it.
4. Update the version on the web page (`docs/`), which goes live as soon as it is pushed.

The workflow needs these secrets, in a GitHub environment called `release`:

| Secret | What it is |
|---|---|
| `DEVELOPER_ID_P12` | the "Developer ID Application" certificate and its private key, exported as .p12, in base64 |
| `DEVELOPER_ID_P12_PASSWORD` | the password it was exported with |
| `NOTARY_KEY` | the text of an App Store Connect team API key (.p8) with the Developer role |
| `NOTARY_KEY_ID`, `NOTARY_ISSUER` | that key's ID, and the issuer ID shown above the list of keys |

## Tests

`uv run pytest`. They need macOS and `ffmpeg`, and use a fake phone and a fake Music app, so they never touch yours.

## Licence

This source code is under the [MIT licence](LICENSE). The built app also bundles `pymobiledevice3` (GPL-3.0) and
`mutagen` (GPL-2.0 or later), so the app as a whole is distributed under GPL-3.0.
