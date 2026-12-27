"""Inspect copied audio files: is it protected, what do its tags say, does it carry artwork?"""

from __future__ import annotations

import shutil
from pathlib import Path

import mutagen
from mutagen.id3 import APIC, ID3
from mutagen.mp4 import MP4, MP4Cover

from .models import Track

AUDIO_SUFFIXES = {".m4a", ".mp3", ".aac", ".wav", ".aif", ".aiff", ".aifc", ".m4b", ".mp4", ".m4p", ".alac"}
PROTECTED_SUFFIXES = {".m4p", ".movpkg"}
PROTECTED_CODECS = {"drms", "enca", "drmi", "encv"}


def protected_by_name(path: str) -> bool:
    return Path(path).suffix.lower() in PROTECTED_SUFFIXES


def inspect(path: Path) -> tuple[str, str]:
    """Return (status, detail) for a copied file."""
    try:
        audio = mutagen.File(path)
    except Exception as e:  # mutagen raises many types on malformed input
        return "unsupported", f"not readable as audio: {e}"
    if audio is None or audio.info is None:
        return "unsupported", "not a recognised audio file"
    codec = (getattr(audio.info, "codec", "") or "").split(".")[0].lower()
    if codec in PROTECTED_CODECS:
        return "drm", "protected by FairPlay"
    if not getattr(audio.info, "length", 0):
        return "unsupported", "contains no audio"
    return "ready", ""


def seconds(path: Path) -> float:
    try:
        return getattr(mutagen.File(path).info, "length", 0) or 0
    except Exception:
        return 0


def fill_from_tags(track: Track, path: Path) -> None:
    """Use the file's own tags for whatever the phone's database did not say."""
    try:
        audio = mutagen.File(path, easy=True)
    except Exception:
        return
    if audio is None:
        return
    if not track.duration_ms:
        track.duration_ms = int((getattr(audio.info, "length", 0) or 0) * 1000)
    tags = audio.tags or {}

    def first(key: str) -> str:
        try:
            return str((tags.get(key) or [""])[0]).strip()
        except (KeyError, ValueError, TypeError):
            return ""

    for attr, key in (("title", "title"), ("artist", "artist"), ("album", "album"),
                      ("album_artist", "albumartist"), ("composer", "composer"), ("genre", "genre")):
        if not getattr(track, attr):
            setattr(track, attr, first(key))
    for number, count, key in (("track_number", "track_count", "tracknumber"),
                               ("disc_number", "disc_count", "discnumber")):
        head, _, tail = first(key).partition("/")
        for attr, value in ((number, head), (count, tail)):
            if not getattr(track, attr) and value.isdigit():
                setattr(track, attr, int(value))
    if not track.year and first("date")[:4].isdigit():
        track.year = int(first("date")[:4])


def has_artwork(path: Path) -> bool:
    try:
        audio = mutagen.File(path)
    except Exception:
        return False
    tags = getattr(audio, "tags", None)
    if not tags:
        return False
    return bool(tags.get("covr")) if isinstance(audio, MP4) else any(k.startswith("APIC") for k in tags.keys())


def copy_with_artwork(source: Path, image: Path, destination: Path) -> bool:
    """Write a copy of `source` that embeds `image`. The original pulled file is never altered."""
    data = image.read_bytes()
    if data.startswith(b"\xff\xd8\xff"):
        mime, cover = "image/jpeg", MP4Cover.FORMAT_JPEG
    elif data.startswith(b"\x89PNG"):
        mime, cover = "image/png", MP4Cover.FORMAT_PNG
    else:
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_name("." + destination.name)
    try:
        shutil.copyfile(source, tmp)
        audio = mutagen.File(tmp)
        if isinstance(audio, MP4):
            if audio.tags is None:
                audio.add_tags()
            audio.tags["covr"] = [MP4Cover(data, imageformat=cover)]
        elif audio is not None and (audio.tags is None or isinstance(audio.tags, ID3)) and hasattr(audio, "add_tags"):
            if audio.tags is None:
                audio.add_tags()
            audio.tags.add(APIC(encoding=3, mime=mime, type=3, desc="", data=data))
        else:
            return False
        audio.save()
        if inspect(tmp)[0] != "ready":
            return False
        tmp.replace(destination)
        return True
    except Exception:  # artwork is a nicety: fall back to the untouched file
        return False
    finally:
        tmp.unlink(missing_ok=True)
