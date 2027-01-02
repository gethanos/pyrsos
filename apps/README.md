<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Apps to try

Apps for the Pyrsos gateway that do not come with it. Download one, then on the gateway's page choose *Apps*, *Add an app from a file*, and turn it on.
The other station needs the same app, turned on, and both need Pyrsos 0.5.0 or newer, or what the table says. Without a radio, the two stations of the demo do.

| App | What it does |
| --- | --- |
| [Four in a row](four-in-a-row.html) | A game between two stations, not on a calling frequency. A move is a few bytes. It goes on after the app or the session was closed, and a move that was lost can be sent again |
| [Weather report](../src/pyrsos/demo/weather-report.html) | Two stations exchange weather reports, not on a calling frequency. It is in the demo from the start |

On the page of a file, the button *Download raw file* at the top right saves it.

Each names this folder or the one of the demo as the place of its newest file. If you allow it, a gateway newer than release 0.6.0 looks there and offers the update.

All are registered: each has a [number of its own](../docs/registry/app-profiles.toml), and what it sends is published in [`docs/profiles`](../docs/profiles).
Each says its licence in its first lines. [Write an app](../docs/apps.md) tells how to make your own.

Developers show their apps in [Show and tell](https://github.com/gethanos/pyrsos/discussions/categories/show-and-tell). Those are their own work, and the project
has not checked them.
