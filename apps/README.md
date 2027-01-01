<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Apps to try

Apps for the Pyrsos gateway that do not come with it. Download one, then on the gateway's page choose *Apps*, *Add an app from a file*, and turn it on.
The other station needs the same app, turned on, and both need Pyrsos 0.5.0 or newer, or what the table says. Without a radio, the two stations of the demo do.

| App | What it does |
| --- | --- |
| [Four in a row](four-in-a-row.html) | A game between two stations. A move is a few bytes. It goes on after the app or the session was closed, and a move that was lost can be sent again |
| [Forms](forms.html) | Messages, check-ins, situation reports, requests and answers to them, for emergency nets and exercises. A form goes as short text, each station reads it in its own language, keeps it, can pass it on and can save it as a file. Forms of an exercise are marked. It needs a version of Pyrsos after 0.5.0 |
| [Weather report](../src/pyrsos/demo/weather-report.html) | Two stations exchange weather reports. It is in the demo from the start |

On the page of a file, the button *Download raw file* at the top right saves it.

All are registered: each has a [number of its own](../docs/registry/app-profiles.toml), and what it sends is published in [`docs/profiles`](../docs/profiles).
Each says its licence in its first lines. [Write an app](../docs/apps.md) tells how to make your own.

Developers show their apps in [Show and tell](https://github.com/gethanos/pyrsos/discussions/categories/show-and-tell). Those are their own work, and the project
has not checked them.
