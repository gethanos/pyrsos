<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Security

## Reporting a vulnerability

Please report security problems privately, not in a public issue: use
GitHub's **Report a vulnerability** button on the repository's *Security* tab.
Describe what you found, how to reproduce it, and what it affects (the
protocol specification, the gateway, its API or web interface, or a tool).

You will get an answer within a week. Fixes are released as soon as they are
ready, and reporters are credited unless they prefer not to be.

## Scope

In scope: the reference implementation in this repository, including the
gateway, its REST API, event stream and web interface, the demo, and the
codecs; and the specification where a rule itself makes an attack possible.

Version 1 of the protocol sends everything in the clear and has no
authentication on the air (specification 13.1). That is a stated design choice
for amateur radio, not a vulnerability; reports about it are welcome as
enhancement proposals instead.

## Supported versions

Until version 1.0 of the software, only the latest release receives fixes.
