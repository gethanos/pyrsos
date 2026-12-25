# SPDX-License-Identifier: AGPL-3.0-or-later
"""Virtual sound cards for tests in real time: a PulseAudio server of the test's own,
with one null sink for each direction between two stations.

The tests skip where PulseAudio or ALSA's plug-in for it is missing, except where
PYRSOS_REQUIRE_SOUND is set, as in CI."""

import os
import random
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

REQUIRED = os.environ.get("PYRSOS_REQUIRE_SOUND") == "1"
_PLUGINS = Path("/usr/lib").glob("*/alsa-lib/libasound_module_pcm_pulse.so")
INSTALLED = all(map(shutil.which, ("pulseaudio", "pacat"))) and any(_PLUGINS)

needs_sound = pytest.mark.skipif(
    not INSTALLED and not REQUIRED, reason="PulseAudio and ALSA's plug-in for it are not installed"
)


class SoundServer:
    """Cards "a" and "b", each hearing what the other plays. ``NAME.out`` and
    ``NAME.in`` are their ALSA devices."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._folder = tempfile.TemporaryDirectory(prefix="pyrsos-sound-")
        self.folder = Path(self._folder.name)
        self.socket = self.folder / "pulse.socket"
        config = self.folder / "asound.conf"
        lines = ["</usr/share/alsa/alsa.conf>"]
        for name, other in (("a", "b"), ("b", "a")):
            for end, device in (("out", f"from_{name}"), ("in", f"from_{other}.monitor")):
                lines.append(
                    f'pcm.{name}_{end} {{ type pulse server "unix:{self.socket}" device {device} }}'
                )
            lines.append(
                f'ctl.{name} {{ type pulse server "unix:{self.socket}" device from_{name}'
                f" source from_{other}.monitor }}"
            )
        config.write_text("\n".join(lines) + "\n")
        monkeypatch.setenv("ALSA_CONFIG_PATH", str(config))
        self._pacers: list[subprocess.Popen[bytes]] = []
        self.process: subprocess.Popen[bytes] | None = None
        self.start()

    def start(self) -> None:
        self.socket.unlink(missing_ok=True)
        home = {"HOME": str(self.folder), "XDG_RUNTIME_DIR": str(self.folder)}
        sinks = [
            f"--load=module-null-sink sink_name=from_{name} rate=48000 channels=2" for name in "ab"
        ]
        self.process = subprocess.Popen(
            [
                "pulseaudio",
                "-n",
                "--daemonize=no",
                "--use-pid-file=no",
                "--exit-idle-time=-1",
                f"--load=module-native-protocol-unix socket={self.socket} auth-anonymous=1",
                *sinks,
            ],
            env=os.environ | home,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        end = time.monotonic() + 10  # noqa: TID251
        while not self.socket.exists():
            assert time.monotonic() < end and self.process.poll() is None  # noqa: TID251
            time.sleep(0.02)
        # A sink that nobody plays to works in steps of two seconds, and a card does not:
        # silence with a short latency keeps it at a card's pace.
        for name in "ab":
            command = ["pacat", f"--server=unix:{self.socket}", f"--device=from_{name}"]
            with open("/dev/zero", "rb") as zero:
                self._pacers.append(
                    subprocess.Popen(
                        [*command, "--latency-msec=20"], stdin=zero, stderr=subprocess.DEVNULL
                    )
                )
        time.sleep(2.5)  # the first step

    @contextmanager
    def noise(self, name: str) -> Iterator[None]:
        """Card ``name`` plays white noise that the other one hears."""
        sound = self.folder / "noise.raw"
        rng = random.Random(1)
        samples = (rng.randrange(-3_000, 3_000) for _ in range(2 * 44_100))
        second = b"".join(x.to_bytes(2, "little", signed=True) for x in samples)
        sound.write_bytes(second * 90)
        command = ["pacat", f"--server=unix:{self.socket}", f"--device=from_{name}", str(sound)]
        player = subprocess.Popen(command, stderr=subprocess.DEVNULL)
        try:
            yield
        finally:
            player.kill()
            player.wait()

    def _signal(self, number: int) -> None:
        assert self.process is not None
        self.process.send_signal(number)

    def kill(self) -> None:
        """The cards disappear."""
        self._signal(signal.SIGKILL)
        assert self.process is not None
        self.process.wait()
        while self._pacers:
            pacer = self._pacers.pop()
            pacer.kill()
            pacer.wait()

    def freeze(self) -> None:
        self._signal(signal.SIGSTOP)

    def close(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.kill()
        self._folder.cleanup()
