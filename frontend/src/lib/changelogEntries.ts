import changelogRaw from "../../../CHANGELOG.md?raw";

import { parseChangelog } from "./changelog";

/** Il CHANGELOG già letto: un modulo a parte, caricato solo quando serve. */
export default parseChangelog(changelogRaw);
