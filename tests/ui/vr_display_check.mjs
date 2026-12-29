// Checks of itemDisplay in modules/vr/logic.js: what a file puts on the VR screen. Run: node tests/ui/vr_display_check.mjs
import { itemDisplay } from "../../modules/vr/logic.js";

let fails = 0;
const check = (label, ok, detail = "") => { if (!ok) fails += 1; console.log(`${ok ? "PASS" : "FAIL"} ${label}${ok ? "" : `  (${JSON.stringify(detail)})`}`); };
const show = (path, extra = {}) => itemDisplay({ root: "r", path, ...extra });

for (const p of ["a/Rec_Full_SBS.mp4", "a/rec full-sbs.mkv", "FullSBS.mp4", "a/pic_full_sbs.jpg"]) {
  const d = show(p);
  check(`side by side as it is: ${p}`, d.mode === "sbs" && d.native === true && d.srcPath === p && d.srcRoot === "r" && /file/.test(d.url), d);
}
for (const p of ["a/plain.mp4", "a/x_half_sbs.mp4", "a/x_VR180.mp4", "Full_SBS/plain.mp4", "a/fullsbsx.mp4"]) {
  const d = show(p);
  check(`flat: ${p}`, d.mode === "mono" && !d.native, d);
}
check("an item's own url is kept", show("a/x_Full_SBS.mp4", { url: "/u" }).url === "/u");
const done = show("a/x_Full_SBS.mp4", { status: { state: "done", key: "k", sbs_url: "/s", kind: "video", eye_w: 10, eye_h: 10 } });
check("a converted copy goes first", done.url === "/s" && !done.native, done);

console.log(fails ? `${fails} FAILED` : "all passed");
process.exit(fails ? 1 : 0);
