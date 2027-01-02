// SPDX-License-Identifier: AGPL-3.0-or-later
// Checks that run inside the app Files.
window.onACallingFrequency = async () => {
  const real = ask;
  ask = async (what, more) => ({ ...await real(what, more), ...(what === "estimate" && { calling: true }) });
  await reckon();
  ask = real;
};
window.checkWhatComes = async () => {
  const wrong = [], check = (name, good) => { if (!good) wrong.push(name); };
  const good = ["0a1b2c3d", "x.txt", "9000", "5000", "3994", "01234567", "z"];
  check("good", readOffer(good) && !readOffer(good.slice(0, 6)) && !readOffer([...good, ""]));
  for (const [at, value] of [[0, "x"], [1, ""], [2, "2000001"], [2, "-1"], [3, "200001"], [3, "0"], [4, "3995"], [5, "1"], [6, "y"], [6, ""]]) {
    check("offer " + at + " " + value, readOffer(good.map((v, i) => (i === at ? value : v))) === null);
  }
  const text = new TextEncoder(), long = text.encode("The same again. ".repeat(5000)), less = await packed(long);
  const whole = (most) => through(new DecompressionStream("deflate"), less.data, most);
  check("packed", less.packed && less.data.length < 2000 && crc32(await whole(long.length)) === crc32(long));
  check("bomb", await whole(1000).catch((e) => e.message) === "too large");
  check("crc", crc32(text.encode("123456789")) === "cbf43926");
  const canvas = new OffscreenCanvas(1600, 1200), paint = canvas.getContext("2d");
  for (let i = 0; i < 4000; i++) {
    paint.fillStyle = `hsl(${i * 37 % 360} 70% 50%)`;
    paint.fillRect(i * 97 % 1600, i * 61 % 1200, 60, 40);
  }
  const small = await smaller(await canvas.convertToBlob({ type: "image/png" }));
  check("picture " + small.length, small.length <= PICTURE_BYTES && small[0] === 0xff && small[1] === 0xd8);
  check("numbers", numbers("0,2", 3).length === 2 && numbers("", 3).length === 0 && !numbers("3", 3) && !numbers("x", 3));
  const large = new Uint8Array(100000).map((_, i) => i * 7), f = { id: "ffffffff", sent: large.length };
  check("kept in several items", await keepData(f, large) && crc32(await readData(f)) === crc32(large));
  await forgetData(f);
  check("forgotten", await readData(f) === null);
  // Stopped while a piece is handed over, and while the file is read.
  const real = ask, one = () => ({ id: "0a0b0c0d", peer: "Q9ZZ", out: true, busy: true, name: "x", size: 10, sent: 10, piece: 5, there: [], state: "offered" });
  const stops = (at, f, asked) => async (what) => {
    asked.push(what);
    if (what === at) { f.busy = false; f.keys = f.data = undefined; f.state = "stopped"; }
    return what === "item" ? { data: new Uint8Array(10) } : {};
  };
  const handing = Object.assign(one(), { state: "sending", keys: new Map(), data: new Uint8Array(10) }), handed = [];
  ask = stops("send", handing, handed);
  check("stopped while a piece is handed over", await more(handing).then(() => handed.join() === "send", () => false));
  const reading = one(), read = [];
  ask = stops("item", reading, read);
  await begin(reading, []);
  check("stopped while it is read: " + read, reading.state === "stopped" && !reading.keys && read.at(-1) === "end_transfer");
  ask = real;
  view("list");
  return wrong;
};
void 0; // Playwright calls a script that ends in a function
