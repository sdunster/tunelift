"""Read-only access to a phone's media folder.

Nothing here can write to the phone: `AfcSource` keeps the AFC client private and exposes only
listing, stat and reading.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, Protocol

from .models import TuneLiftError

CHUNK = 1 << 20


@dataclass
class DeviceInfo:
    name: str
    udid: str
    ios_version: str


@dataclass
class FileStat:
    size: int
    mtime: float
    is_dir: bool


class Source(Protocol):
    info: DeviceInfo

    async def stat(self, path: str) -> FileStat | None: ...
    async def listdir(self, path: str) -> list[str]: ...
    def read(self, path: str) -> AsyncIterator[bytes]: ...


class FolderSource:
    """A local folder laid out like a phone's media folder. For tests and for already-copied data."""

    def __init__(self, root: Path, name: str = "Folder"):
        self.root = Path(root)
        if not self.root.is_dir():
            raise TuneLiftError(f"{root} is not a folder.")
        self.info = DeviceInfo(name, "folder", "")

    async def stat(self, path: str) -> FileStat | None:
        try:
            s = (self.root / path).stat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        return FileStat(s.st_size, s.st_mtime, (self.root / path).is_dir())

    async def listdir(self, path: str) -> list[str]:
        p = self.root / path
        return sorted(c.name for c in p.iterdir()) if p.is_dir() else []

    async def read(self, path: str) -> AsyncIterator[bytes]:
        with (self.root / path).open("rb") as f:
            while chunk := f.read(CHUNK):
                yield chunk


class AfcSource:
    def __init__(self, afc, info: DeviceInfo):
        self.__afc = afc
        self.info = info

    async def stat(self, path: str) -> FileStat | None:
        from pymobiledevice3.exceptions import AfcFileNotFoundError

        try:
            s = await self.__afc.stat("/" + path)
        except AfcFileNotFoundError:
            return None
        return FileStat(s["st_size"], s["st_mtime"].timestamp(), s.get("st_ifmt") == "S_IFDIR")

    async def listdir(self, path: str) -> list[str]:
        s = await self.stat(path)
        if s is None or not s.is_dir:
            return []
        return sorted(n for n in await self.__afc.listdir("/" + path) if n not in (".", ".."))

    async def read(self, path: str) -> AsyncIterator[bytes]:
        handle = await self.__afc.fopen("/" + path, "r")
        try:
            offset = 0
            while chunk := await self.__afc.pread(handle, CHUNK, offset):
                yield chunk
                offset += len(chunk)
        finally:
            await self.__afc.fclose(handle)


async def list_devices() -> list[tuple[str, str]]:
    """(udid, connection type) for each phone, preferring USB when one is reachable both ways."""
    from pymobiledevice3 import exceptions, usbmux

    try:
        devices = await usbmux.list_devices()
    except exceptions.ConnectionFailedToUsbmuxdError as e:
        raise TuneLiftError("macOS's device service (usbmuxd) is not responding. Try restarting the Mac.") from e
    found: dict[str, str] = {}
    for d in devices:
        if d.serial not in found or d.is_usb:
            found[d.serial] = d.connection_type
    return list(found.items())


async def wait_for_device(udid: str, on_wait=lambda message: None, seconds: int = 900) -> None:
    """Give someone who unplugged the phone time to plug it back in."""
    if udid in dict(await list_devices()):
        return
    on_wait("Plug your iPhone back in and unlock it.")
    for _ in range(seconds):
        await asyncio.sleep(1)
        if udid in dict(await list_devices()):
            return
    raise TuneLiftError("The iPhone was not plugged back in. Connect it and try again.", "device")


@asynccontextmanager
async def open_device(udid: str | None = None, on_wait=lambda message: None):
    from pymobiledevice3 import exceptions as ex
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.services.afc import AfcService

    devices = dict(await list_devices())
    if not devices:
        raise TuneLiftError("No iPhone found. Connect it with a cable, unlock it, and try again.")
    if udid is None:
        usb = [u for u, kind in devices.items() if kind == "USB"]
        candidates = usb or list(devices)
        if len(candidates) > 1:
            raise TuneLiftError("More than one device is connected. Choose one with --udid:\n  " + "\n  ".join(candidates))
        udid = candidates[0]
    elif udid not in devices:
        raise TuneLiftError(f"Device {udid} is not connected.")

    on_wait("Connecting. If the phone asks, unlock it and tap Trust.")
    try:
        lockdown = await create_using_usbmux(serial=udid, connection_type=devices[udid], pair_timeout=90)
    except (ex.PasswordRequiredError, ex.PasscodeRequiredError) as e:
        raise TuneLiftError("The phone is locked. Unlock it and try again.") from e
    except ex.UserDeniedPairingError as e:
        raise TuneLiftError("The phone refused the connection: Don't Trust was tapped. Reconnect it and tap Trust.") from e
    except (ex.PairingError, ex.NotPairedError, ex.NotTrustedError) as e:
        raise TuneLiftError("The phone does not trust this Mac yet. Unlock it, tap Trust, and try again.") from e
    except ex.PyMobileDevice3Exception as e:
        raise TuneLiftError(f"Could not connect to the phone: {e or type(e).__name__}") from e
    try:
        values = lockdown.all_values
        info = DeviceInfo(values.get("DeviceName") or "iPhone", udid, values.get("ProductVersion") or "")
        async with AfcService(lockdown) as afc:
            yield AfcSource(afc, info)
    except (ex.ConnectionTerminatedError, ConnectionError) as e:
        raise TuneLiftError("The phone disconnected. Reconnect it and run the same command to resume.") from e
    finally:
        await lockdown.close()
