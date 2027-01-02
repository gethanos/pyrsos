<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0150 The daily look for a newer version is on by default

- Task: T7.19
- Status: accepted
- Wire impact: none

## Context

With decision 0149 the gateway looked for a newer version only when asked. An operator who does not know of the button does not learn of
a new release. While the link profile is not settled a release may change what goes on the air (decision 0142), and two stations then need the
same one.

## Decisions

1. **The gateway looks once a day until the operator turns that off,** under Status. The choice holds over a restart, and one made before
   this change stays as it is.
2. **The rest of 0149 holds:** the look takes place while an operator has the page open, it says nothing about the station, no answer is no
   fault, and nothing is installed.
3. **It is the only thing that the gateway asks of the internet by itself.** Everything else works as before without it.
   *Added since in 0181: and newer files of the apps for which the operator allowed it, at the same time.*

## Limits

- GitHub sees the internet address of the gateway, once a day.
