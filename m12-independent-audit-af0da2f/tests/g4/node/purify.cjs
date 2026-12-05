// M12-G4 audit: DOMPurify (tree's own node_modules) with SafeHtml.tsx's PURIFY_CONFIG on HTML strings from pytest.
"use strict";
const fs = require("fs");
const NM = "/Users/arturtaim/skh-m12-independent-audit/tip/frontend/node_modules/";
const { JSDOM } = require(NM + "jsdom");
const createDOMPurify = require(NM + "dompurify");
const DOMPurify = createDOMPurify(new JSDOM("").window);
const PURIFY_CONFIG = {
  USE_PROFILES: { html: true },
  FORBID_TAGS: ["style", "img", "svg", "math", "form", "input", "button", "iframe", "object", "embed"],
  FORBID_ATTR: ["style", "srcset"],
  ALLOWED_URI_REGEXP: /^(?:https?:|mailto:|\/(?!\/)|#)/i,
  ADD_URI_SAFE_ATTR: ["rowspan", "colspan"],
};
const inputs = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
process.stdout.write(JSON.stringify(inputs.map((h) => DOMPurify.sanitize(h, PURIFY_CONFIG))));
