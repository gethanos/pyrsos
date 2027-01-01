// SPDX-License-Identifier: AGPL-3.0-or-later
// Asked inside EmComm Map: which points it takes, and which version of one it keeps.
async () => {
  const line = (...more) => ["8ea89be1", "", ...more].join(PART), rest = ["", "f", "o", "3803000", "2335000", "", "A", "b"];
  const bad = [[], ["0", "1", "", ...rest], ["1", "x", "", ...rest], ["1", "1", "no call", ...rest],
    ["1", "1", "", "", "F", "o", "1", "1", "", "", ""], ["1", "1", "", "", "f", "o", "9000001", "1", "", "", ""],
    ["1", "1", "", "", "f", "o", "1", "1", "", "n".repeat(81), ""]].map((one) => unpack(line(...one), "SV1TEU"));
  const good = unpack(line("1", "5", "", ...rest, "later"), "SV1TEU");
  const again = unpack(pack(good, "SV2ABC"), "SV2ABC");
  const versions = [[1, 9, "B"], [2, 1, "B"], [2, 3, "A"], [2, 3, "B"]], ends = new Set();
  for (const order of [[0, 1, 2, 3], [3, 2, 1, 0], [2, 3, 0, 1]]) {
    points.clear();
    for (const i of order) {
      const [count, time, by] = versions[i];
      await take({ ...good, count, time, by }, "QA1AA");
    }
    ends.add([...points.values()].map(versionOf).join());
  }
  const close = (at, lat, lon) => Math.abs(at.lat - lat) < 1e-4 && Math.abs(at.lon - lon) < 1e-4;
  return [bad.every((one) => one === null), again.origin, again.more[0], good.name === "A", [...ends].join(" "),
    close(whereIs("-33,9 18,4"), -33.9, 18.4), close(whereIs("KN10"), 40.5, 23), whereIs("91, 0"),
    close(unproject(project(23.5, 38.1)), 38.1, 23.5)];
}
