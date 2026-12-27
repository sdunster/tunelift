"""Command-line front end. All printing and prompting lives here."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from . import importer
from .device import FolderSource, list_devices, open_device, wait_for_device
from .models import Manifest, TuneLiftError
from .musicapp import MusicApp
from .pull import DEFAULT_ROOT, Workspace, default_workspace, list_songs, pull, scan



class TerminalUI:
    def __init__(self):
        self.live = False

    def _end(self):
        if self.live:
            print(file=sys.stderr)
            self.live = False

    def info(self, message):
        self._end()
        print(message, flush=True)

    def warn(self, message):
        self._end()
        print(f"Warning: {message}", file=sys.stderr, flush=True)

    def progress(self, done, total, label):
        if sys.stderr.isatty():
            print(f"\r\033[K[{done}/{total}] {label[:60]}", end="", file=sys.stderr, flush=True)
            self.live = True
        elif done == total or done % 50 == 1:
            print(f"[{done}/{total}] {label}", file=sys.stderr, flush=True)


@asynccontextmanager
async def open_source(args, ui):
    if args.from_folder:
        yield FolderSource(args.from_folder)
    else:
        async with open_device(args.udid, ui.info) as source:
            yield source


def workspace_for(args, source_info=None) -> Workspace:
    if args.workspace:
        return Workspace(args.workspace)
    if source_info:
        return default_workspace(source_info)
    found = sorted(DEFAULT_ROOT.glob("*/manifest.json"))
    if not found:
        raise TuneLiftError("Nothing has been copied from a phone yet. Run: tunelift pull")
    if len(found) > 1:
        raise TuneLiftError("Music from more than one phone is here. Choose with --workspace:\n  "
                            + "\n  ".join(str(f.parent) for f in found))
    return Workspace(found[0].parent)


def summarise(m: Manifest, ui) -> None:
    count = Counter(t.status for t in m.tracks)
    ui.info(f"\n{m.device_name}{f' (iOS {m.ios_version})' if m.ios_version else ''}")
    for status, text in (("pending", "songs that can be copied"), ("ready", "songs copied and ready to import"),
                         ("drm", "protected by FairPlay, skipped"), ("missing", "listed but with no file on the phone"),
                         ("unsupported", "not usable audio"), ("failed", "failed to copy (run pull again to retry)")):
        if count[status]:
            size = sum(t.size for t in m.tracks if t.status == status) / 1e9
            ui.info(f"  {count[status]:>6}  {text}" + (f" ({size:.2f} GB)" if size >= 0.01 else ""))
    if m.cloud_only:
        ui.info(f"  {m.cloud_only:>6}  in the cloud only, not stored on the phone")
    if m.not_music:
        ui.info(f"  {m.not_music:>6}  not music (podcasts, videos and so on), ignored")
    if m.unlisted:
        ui.info(f"  {len(m.unlisted):>6}  audio files the phone's library does not list (add with pull --include-unlisted)")
    real = [p for p in m.playlists if not p.is_folder]
    ui.info(f"  {len(real):>6}  playlists" + (f", {n} of them smart" if (n := sum(p.is_smart for p in real)) else ""))
    for note in m.notes:
        ui.warn(note)


async def cmd_scan(args, ui):
    async with open_source(args, ui) as source:
        with TemporaryDirectory(prefix="tunelift-") as tmp:
            m = await scan(source, Path(tmp))
    summarise(m, ui)
    if args.verbose:
        for t in m.tracks:
            stars = "*" * (t.rating // 20)
            ui.info(f"  [{t.status}] {t.label} | {t.album} | plays {t.play_count} {stars}{' favourite' if t.favorited else ''}")
        for p in m.playlists:
            ui.info(f"  {'folder' if p.is_folder else 'playlist'}: {p.name} ({len(p.track_ids)})")


async def cmd_pull(args, ui):
    async with open_source(args, ui) as source:
        ws = workspace_for(args, source.info)
        ui.info(f"Copying to {ws.root}")
        try:
            m = await pull(source, ws, ui, args.include_unlisted, MusicApp().preferences()[1], importer.imported_ids(ws), args.songs_only)
        except TuneLiftError as e:
            if e.code == "space":
                raise TuneLiftError(f"{e}\nTo need less free space, but take longer, run: tunelift transfer\nTo copy the songs anyway, run: tunelift pull --songs-only") from e
            raise
    summarise(m, ui)
    for t in m.tracks:
        if t.status in ("failed", "unsupported", "missing"):
            ui.warn(f"{t.label}: {t.detail}")
    ui.info("\nNothing has been added to Music yet. Preview that with: tunelift import --dry-run")


def show_plan(plan, m, ui):
    ui.info(f"\nPlan\n  {len(plan.add):>6}  songs to add ({plan.bytes / 1e9:.2f} GB)")
    for n, text in ((len(plan.finish), "songs from an interrupted import to finish"),
                    (plan.already_imported, "songs already imported"),
                    (plan.duplicates, "songs already in this library (left alone, but used in playlists)"),
                    (len(plan.blocked), "songs that cannot be imported"),
                    (len(plan.changed), "copied files that have gone missing (run pull again)"),
                    (len(plan.playlists), "playlists and folders to create"),
                    (plan.empty_playlists, "playlists skipped because none of their songs are available")):
        if n:
            ui.info(f"  {n:>6}  {text}")
    if plan.same_name:
        ui.info(f"  {len(plan.same_name):>6}  playlists skipped because Music already has one of that name: {', '.join(plan.same_name)}")
    if any(p.is_smart for p in plan.playlists):
        ui.info("Smart playlists are imported as ordinary ones, holding the songs they contain now.")
    ui.info("Music sets 'date added' to today. Songs are added oldest first, so the order is kept.")


async def cmd_import(args, ui):
    ws, music = workspace_for(args), MusicApp()
    m = Manifest.load(ws.manifest)
    ui.info("Reading the Music library. If macOS asks for permission to control Music, allow it.")
    plan = importer.build_plan(ws, m, music.library())
    show_plan(plan, m, ui)
    if not _should_import(args, plan, ui):
        return
    session = importer.run_import(ws, m, plan, music, ui)
    report(m, session, music, ui)
    if spare := importer.spare_copies(ws, m, music).bytes:
        ui.info(f"Music has its own copies now. To free {spare / 1e9:.2f} GB by deleting the ones in {ws.root}: tunelift clean")


async def cmd_transfer(args, ui):
    music = MusicApp()
    async with open_source(args, ui) as source:
        ws = workspace_for(args, source.info)
        m = await list_songs(source, ws, ui, args.include_unlisted)
    summarise(m, ui)
    ui.info("Reading the Music library. If macOS asks for permission to control Music, allow it.")
    plan = importer.build_plan(ws, m, music.library(), from_phone=True)
    show_plan(plan, m, ui)
    if not _should_import(args, plan, ui):
        return

    @asynccontextmanager
    async def connect():
        if not args.from_folder:
            args.udid = m.udid
            await wait_for_device(m.udid, ui.info)
        async with open_source(args, ui) as source:
            yield source

    session = await importer.run_import_from_phone(ws, m, plan, music, ui, connect)
    report(m, session, music, ui)
    if kept := importer.spare_copies(ws, m, music).kept:
        ui.warn(f"{kept} songs were left in {ws.root}, because it was not certain that Music has its own copy.")


def _should_import(args, plan, ui) -> bool:
    if args.verbose:
        for t in plan.add:
            ui.info(f"  + {t.label} | {t.album}")
        for p in plan.playlists:
            ui.info(f"  + {'folder' if p.is_folder else 'playlist'} {p.name}")
    if args.dry_run:
        ui.info(f"\nDry run: nothing was changed.\n  Library: {plan.library.path} ({plan.library.track_count} tracks)")
        return False
    if not plan.has_work:
        ui.info("\nThere is nothing to import.")
        return False
    return True


def report(m, session, music, ui) -> None:
    r = importer.verify(m, session, music)
    ui.info(f"\nDone. Music now has {r.added} new songs and {r.playlists} new playlists and folders.")
    for label, why in r.failed:
        ui.warn(f"Not imported: {label}: {why}")
    if r.missing or r.without_file:
        ui.warn(f"{r.missing} added songs are no longer in the library; {r.without_file} have no file.")
    for d in r.different[:20]:
        ui.warn(d)
    for w in r.warnings[:20]:
        ui.warn(w)
    if len(r.warnings) > 20:
        ui.warn(f"...and {len(r.warnings) - 20} more in {session.journal}")
    ui.info(f"To take this back: tunelift undo\nLibrary backup: {session.details['backup']}")


async def cmd_clean(args, ui):
    ws, music = workspace_for(args), MusicApp()
    m = Manifest.load(ws.manifest)
    ui.info(f"Checking the songs in {ws.root} against {music.preferences()[0]}...")
    c = importer.spare_copies(ws, m, music) if args.dry_run else importer.clean_up(ws, m, music)
    ui.info(f"{'Would delete' if args.dry_run else 'Deleted'} the copies of {len(c.songs)} songs that Music has its own copy of ({c.bytes / 1e9:.2f} GB).")
    if c.kept:
        ui.info(f"Kept {c.kept} songs ({c.kept_bytes / 1e9:.2f} GB) that TuneLift did not add to this library, that another library may use, "
                "or that Music has no copy of.")


async def cmd_undo(args, ui):
    ws = workspace_for(args)
    found = [s for s in importer.sessions(ws) if (st := s.state())["added"] or st["playlist-added"]]
    if not found:
        raise TuneLiftError("There is no import to undo.")
    tracks, playlists, files = importer.undo(found[-1], MusicApp(), ui)
    ui.info(f"Removed {tracks} songs and {playlists} playlists and folders from Music.")
    if tracks:
        ui.info(f"Their audio files are in the Trash. Any copies still in {ws.root} are untouched.")
    for f in files:
        ui.warn(f"Could not be moved to the Trash: {f}")


async def cmd_doctor(args, ui):
    for udid, kind in await list_devices():
        ui.info(f"Device: {udid} ({kind})")
    music = MusicApp()
    library, media = music.preferences()
    ui.info(f"Music library: {library}\nMedia folder:  {media}\nMusic running: {music.is_running()}")
    lib = music.library(timeout=45)
    ui.info(f"Music {lib.music_version}: {lib.track_count} tracks, {lib.playlist_count} playlists, "
            f"{lib.cloud_synced} synced through iCloud. Control of Music is allowed.")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tunelift", description="Copy your own music off an iPhone and into the Music app.")
    sub = p.add_subparsers(dest="command", required=True)

    def command(name, func, help, phone=False, workspace=True, verbose=True):
        c = sub.add_parser(name, help=help, description=help)
        c.set_defaults(func=func)
        if phone:
            c.add_argument("--udid", help="which device, if several are connected")
            c.add_argument("--from-folder", type=Path, help="read a folder laid out like a phone instead of a phone")
        if workspace:
            c.add_argument("--workspace", type=Path, help=f"where copies are kept (default: a folder in {DEFAULT_ROOT})")
        if verbose:
            c.add_argument("-v", "--verbose", action="store_true", help="list every song")
        return c

    command("doctor", cmd_doctor, "Check that the phone and Music can be reached. Changes nothing.", workspace=False, verbose=False)
    command("scan", cmd_scan, "Show what is on the phone. Changes nothing.", phone=True, workspace=False)
    c = command("pull", cmd_pull, "Copy music from the phone to this Mac. Does not touch Music.", phone=True, verbose=False)
    unlisted = {"action": "store_true", "help": "also copy audio the phone's library does not list"}
    c.add_argument("--include-unlisted", **unlisted)
    c.add_argument("--songs-only", action="store_true", help="start even if there may not be room for the copies made later")
    command("import", cmd_import, "Add the copied music to the library that is open in Music. Starts straight away; use --dry-run to preview."
            ).add_argument("-n", "--dry-run", action="store_true", help="show what would happen and stop")
    c = command("transfer", cmd_transfer, "Pull and import in one go, one song at a time. Needs less free space while it runs, but is slower, "
                "needs the phone connected and Music left alone until the end, and keeps no copies on this Mac. "
                "Starts straight away; use --dry-run to preview.", phone=True)
    c.add_argument("-n", "--dry-run", action="store_true", help="show what would happen and stop")
    c.add_argument("--include-unlisted", **unlisted)
    command("clean", cmd_clean, "Delete the copies made by pull of songs that Music now has its own copy of.", verbose=False
            ).add_argument("-n", "--dry-run", action="store_true", help="show what would be deleted and stop")
    command("undo", cmd_undo, "Remove what the last import added to Music.", verbose=False)
    return p


def main(argv: list[str] | None = None) -> int:
    args, ui = parser().parse_args(argv), TerminalUI()
    try:
        asyncio.run(args.func(args, ui))
        return 0
    except TuneLiftError as e:
        ui._end()
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        ui._end()
        print("Stopped. Anything already done is recorded; run the same command to carry on.", file=sys.stderr)
        return 130
