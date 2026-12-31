# SPDX-License-Identifier: AGPL-3.0-or-later
"""The apps that come with the gateway (decision 0172): each is one file here. The maintainer
chooses them, they are reviewed and tested as the rest is, and a release brings its own."""

from importlib import resources

from pyrsos.gateway.appfile import AppFile, read_app


def station_apps() -> list[AppFile]:
    here = resources.files(__name__).iterdir()
    files = sorted((f for f in here if f.name.endswith(".html")), key=lambda f: f.name)
    return [read_app(f.read_bytes(), ours=True) for f in files]
