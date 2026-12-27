"""The app's side door: runs one task and reports it as a line of JSON per event on stdout."""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import threading
import time
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path

from . import importer
from .device import FolderSource, list_devices, open_device, wait_for_device
from .models import Manifest, TuneLiftError
from .musicapp import MusicApp, same_path
from .pull import DEFAULT_ROOT, Workspace, default_workspace, list_songs, pull


def emit(event: str, **data) -> None:
    print(json.dumps({"event": event, **data}, ensure_ascii=False), flush=True)


class JsonUI:
    last = 0.0

    def info(self, message):
        emit("info", message=message.strip())

    def warn(self, message):
        emit("warning", message=message.strip())

    def progress(self, done, total, label):
        if done == total or time.monotonic() - self.last > 0.1:
            self.last = time.monotonic()
            emit("progress", done=done, total=total, label=label)


async def _describe(udid: str, kind: str) -> dict:
    """The phone tells anyone its name, so this neither needs nor asks for trust."""
    from pymobiledevice3.lockdown import create_using_usbmux

    name = model = ""
    try:
        async with asyncio.timeout(6):
            client = await create_using_usbmux(serial=udid, connection_type=kind, autopair=False)
            try:
                name, model = client.all_values.get("DeviceName", ""), client.all_values.get("DeviceClass", "")
            finally:
                await client.close()
    except Exception as e:
        print(f"could not name {udid[-6:]}: {type(e).__name__}", file=sys.stderr)
    return {"udid": udid, "name": name or model or "iPhone", "wifi": kind != "USB"}


async def watch(args) -> None:
    """Report connected devices whenever they change, until the app closes our stdin."""
    closed = threading.Event()
    threading.Thread(target=lambda: (sys.stdin.read(), closed.set()), daemon=True).start()
    known: dict[tuple[str, str], dict] = {}
    first = True
    while not closed.is_set():
        try:
            now = await list_devices()
        except TuneLiftError:
            now = []
        if first or set(now) != set(known):
            known = {d: known.get(d) or await _describe(*d) for d in now}
            emit("devices", devices=list(known.values()))
            first = False
        await asyncio.sleep(1)


def _find_libraries(home: Path) -> list[Path]:
    music = home / "Music"
    found = [*music.glob("*.musiclibrary"), *music.glob("*/*.musiclibrary")]
    try:
        r = subprocess.run(["/usr/bin/mdfind", 'kMDItemFSName == "*.musiclibrary"c'], capture_output=True, text=True, timeout=5)
        found += [Path(p) for p in r.stdout.splitlines() if p]
    except subprocess.TimeoutExpired:
        pass
    return found


async def libraries(args) -> None:
    current, _ = MusicApp().preferences()
    result: dict[str, dict] = {}
    for p in ([current] if current else []) + _find_libraries(Path.home()):
        database = p / "Library.musicdb"
        ours = p.is_relative_to(DEFAULT_ROOT) or "imports" in p.parts and "backup" in p.parts  # our own backups
        if ours or not database.is_file() or ".Trash" in p.parts:
            continue
        result.setdefault(str(p.resolve()), {
            "path": str(p), "name": p.stem, "current": same_path(p, current), "modified": database.stat().st_mtime})
    emit("libraries", libraries=sorted(result.values(), key=lambda x: (not x["current"], -x["modified"])))


async def do_pull(args) -> None:
    ui = JsonUI()

    async def go(source):
        ws = Workspace(args.workspace) if args.workspace else default_workspace(source.info)
        if args.list_only:
            return ws, await list_songs(source, ws, ui)
        return ws, await pull(source, ws, ui, media=MusicApp().preferences()[1], imported=importer.imported_ids(ws),
                              songs_only=args.songs_only)

    if args.from_folder:
        ws, m = await go(FolderSource(args.from_folder))
    else:
        async with open_device(args.udid, ui.info) as source:
            ws, m = await go(source)
    count = Counter(t.status for t in m.tracks)
    emit("pulled", workspace=str(ws.root), ready=count["ready"] + count["pending"], protected=count["drm"], cloud=m.cloud_only,
         playlists=sum(not p.is_folder and bool(p.track_ids) for p in m.playlists),
         problems=[f"{t.label}: {t.detail}" for t in m.tracks if t.status in ("failed", "unsupported", "missing")],
         notes=m.notes)


def _plan(args) -> tuple[Workspace, Manifest, importer.Plan, MusicApp]:
    ws, music = Workspace(args.workspace), MusicApp()
    m = Manifest.load(ws.manifest)
    lib = music.library()
    if not same_path(lib.path, args.library):
        raise TuneLiftError(f"Music has a different library open: {lib.path}", "library")
    return ws, m, importer.build_plan(ws, m, lib, args.from_phone), music


async def plan(args) -> None:
    _, _, p, _ = _plan(args)
    emit("plan", add=len(p.add), finish=len(p.finish), already=p.already_imported + p.duplicates, protected=len(p.blocked),
         playlists=sum(not x.is_folder for x in p.playlists), same_name=p.same_name, bytes=p.bytes,
         library=str(p.library.path), library_tracks=p.library.track_count, cloud_synced=p.library.cloud_synced,
         songs=[t.label for t in p.add], has_work=p.has_work)


async def do_import(args) -> None:
    ws, m, p, music = _plan(args)
    if not p.has_work:
        raise TuneLiftError("There is nothing left to import.")
    ui = JsonUI()
    if args.from_phone:
        @asynccontextmanager
        async def connect():
            if args.from_folder:
                yield FolderSource(args.from_folder)
                return
            await wait_for_device(m.udid, ui.info)
            async with open_device(m.udid, ui.info) as source:
                yield source

        s = await importer.run_import_from_phone(ws, m, p, music, ui, connect)
    else:
        s = importer.run_import(ws, m, p, music, ui)
    r = importer.verify(m, s, music)
    spare = importer.spare_copies(ws, m, music)
    emit("imported", added=r.added, playlists=r.playlists, backup=s.details["backup"], spare_bytes=spare.bytes,
         problems=[f"{label}: {why}" for label, why in r.failed] + r.different + r.warnings)


async def clean(args) -> None:
    ws, music = Workspace(args.workspace), MusicApp()
    if not same_path(music.preferences()[0], args.library):
        raise TuneLiftError("Music has a different library open, so nothing was deleted.", "library")
    c = importer.clean_up(ws, Manifest.load(ws.manifest), music)
    emit("cleaned", bytes=c.bytes, kept=c.kept, kept_bytes=c.kept_bytes)


def _undoable() -> tuple[Workspace, importer.Session] | None:
    found = []
    for root in DEFAULT_ROOT.glob("*") if DEFAULT_ROOT.is_dir() else []:
        for s in importer.sessions(Workspace(root)):
            if (st := s.state())["added"] or st["playlist-added"]:
                found.append((s.details["started"], Workspace(root), s))
    return max(found, key=lambda f: f[0])[1:] if found else None


async def history(args) -> None:
    last = _undoable()
    if last is None:
        emit("history")
        return
    d, st = last[1].details, last[1].state()
    emit("history", undo={"started": d["started"], "library": d["library_path"], "songs": len(st["added"]),
                          "playlists": len(st["playlist-added"])})


async def undo(args) -> None:
    last = _undoable()
    if last is None:
        raise TuneLiftError("There is no import to undo.")
    tracks, playlists, left = importer.undo(last[1], MusicApp(), JsonUI())
    emit("undone", songs=tracks, playlists=playlists, problems=[f"Could not move to the Trash: {f}" for f in left])


async def selftest(args) -> None:
    """Prove a packaged copy has everything it needs, without a phone or Music."""
    from importlib import resources

    import pymobiledevice3.lockdown  # noqa: F401
    import pymobiledevice3.services.afc  # noqa: F401

    names = sorted(p.name for p in (resources.files("tunelift") / "scripts").iterdir())
    await list_devices()
    emit("selftest", scripts=names, library=str(MusicApp().preferences()[0]))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tunelift-helper")
    sub = p.add_subparsers(required=True)
    for name, func in (("watch", watch), ("libraries", libraries), ("pull", do_pull), ("plan", plan),
                       ("import", do_import), ("clean", clean), ("history", history), ("undo", undo), ("selftest", selftest)):
        c = sub.add_parser(name)
        c.set_defaults(func=func)
        c.add_argument("--udid")
        c.add_argument("--from-folder", type=Path)
        c.add_argument("--workspace", type=Path)
        c.add_argument("--library", type=Path)
        c.add_argument("--list-only", action="store_true")
        c.add_argument("--songs-only", action="store_true")
        c.add_argument("--from-phone", action="store_true")
    args = p.parse_args(argv)
    try:
        asyncio.run(args.func(args))
        return 0
    except TuneLiftError as e:
        emit("error", message=str(e), code=e.code)
    except KeyboardInterrupt:
        emit("error", message="Stopped. Anything already done is kept, and you can carry on from there.", code="stopped")
    except Exception as e:
        import traceback

        traceback.print_exc()
        emit("error", message=f"Something unexpected went wrong: {type(e).__name__}: {e}", code="unexpected")
    return 1
