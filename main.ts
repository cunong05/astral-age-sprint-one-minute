// Astral Age Sprint — entry program (make.fun harness, Node 22, stdlib only).
//
// The video itself was made before entry by make_video.py (run on the
// entrant's own machine): it renders 8 original procedural shots into
// video.mp4 and builds keyframes.jpg with the exact ffmpeg commands from
// the bounty rules. This program only hands that sheet in: it copies
// keyframes.jpg to /output/entry.png and prints the path.
import { copyFileSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const outDir = process.env.MAKEFUN_OUTPUT_DIR || "/output";
mkdirSync(outDir, { recursive: true });
const out = join(outDir, "entry.png");
copyFileSync(join(here, "keyframes.jpg"), out);
console.log(out);
