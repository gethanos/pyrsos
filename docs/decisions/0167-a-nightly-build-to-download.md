<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0167 A nightly build to download, beside the releases

- Task: T7.27
- Status: accepted
- Wire impact: none

## Context

Between releases `main` changes often. The installer and the packages are built for each change (0162, 0166), but only a signed-in user of
GitHub can fetch them from a run of CI. Two stations understand each other only while what goes over the air agrees (0142).

## Decisions

1. **The release is the version to use.** The project page, the README and the gateway's own look for a newer version (0149) point to it.
2. **Each night, if all long tests of `main` pass, its installer and packages are published** as a pre-release on GitHub, with the tag
   `nightly`, in the place of the one before. If a test fails, or `main` has nothing newer than the last release or the last build,
   nothing changes. The files have the commit in their names.
3. **A nightly build always talks on the air with the last release.** A change that ends that goes out as a release:
   `docs/registry/on-the-air.toml` names the oldest release that `main` talks with. While that is later than the last release, no nightly build
   goes out, and the run says that a release is due.
4. **The question cannot be forgotten.** The same file has the SHA-256 of the files that define what goes over the air: the golden vectors, the
   registry, and the modem's sources. A change to one of them fails CI until somebody has said whether the last release
   still understands it.

## Limits

- Timers and procedures are not in those files. A change to them that ends a contact is a matter of review.
- Nothing has shown the last release and a nightly build in contact: the vectors say that they send the same.
- A newer build can change the store, and a release then refuses it. The text on the page of the build says so.
- The files are not signed, so an antivirus program may hold each new one.
