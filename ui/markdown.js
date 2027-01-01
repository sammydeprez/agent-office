// Reports as formatted text. Others write them: everything goes in as text, through h(), and only http and https
// addresses become links. Each character is looked at a fixed number of times and no pattern can run away, so a
// broken or very long report is at worst shown as it is.

import { h } from "./dom.js";

const DEPTH = 8;                  // of quotes and lists in each other, and of emphasis that is open
const FENCE = /^ {0,3}(`{3,}|~{3,})/;
const HEAD = /^ {0,3}(#{1,6})(?![^ \t])/;
const ITEM = /^([ \t]*)([-*+]|\d{1,9}[.)])(?![^ \t])/;
const QUOTE = /^ {0,3}>/;
const ANGLE = /<(https?:\/\/[^\s<>]+)>/iy;
const BARE = /https?:\/\/[^\s<>"'`]+/iy, IN_BRACKETS = /https?:\/\/[^\s<>"'`[\]]+/iy;
const SPACE = /\s/, PUNCT = /[\p{P}\p{S}]/u, WORD = /[\p{L}\p{N}]/u;

const width = c => (c === "\t" ? 4 : c === " " ? 1 : 0);
function indentOf(line) {
  let n = 0;
  for (let i = 0; width(line[i]); i++) n += width(line[i]);
  return n;
}
function dedent(line, columns) {
  let i = 0;
  for (let n = 0; n < columns && width(line[i]); i++) n += width(line[i]);
  return line.slice(i);
}
function runOf(s, i) {
  let n = 1;
  while (s[i + n] === s[i]) n++;
  return n;
}
function fenceOf(line) {
  const m = FENCE.exec(line);
  // ```a``` in a line is code in the text, not the start of a block
  return m && !(m[1][0] === "`" && line.includes("`", m[0].length)) ? m : null;
}
function isRule(line) {
  const t = line.replace(/[ \t]/g, "");
  return indentOf(line) < 4 && t.length >= 3 && "-*_".includes(t[0]) && t === t[0].repeat(t.length);
}
function cells(line) {
  const t = line.trim(), out = [];
  let cell = "";
  for (let i = t[0] === "|" ? 1 : 0; i < t.length; i++) {
    if (t[i] === "\\" && t[i + 1] === "|") cell += t[++i];
    else if (t[i] === "|") { out.push(cell.trim()); cell = ""; }
    else cell += t[i];
  }
  if (cell.trim()) out.push(cell.trim());
  return out;
}
function isTable(lines, i) {
  const under = lines[i + 1];
  if (under === undefined || !lines[i].includes("|") || !under.includes("-") || !/^[ \t|:-]*$/.test(under)) return false;
  const marks = cells(under);
  return marks.every(c => /^:?-+:?$/.test(c)) && marks.length === cells(lines[i]).length;
}
// whether this line ends a paragraph above it
function starts(lines, i) {
  const line = lines[i], item = ITEM.exec(line);
  return !line.trim() || !!fenceOf(line) || HEAD.test(line) || QUOTE.test(line) || isRule(line) || isTable(lines, i)
    || (!!item && (!/\d/.test(item[2]) || parseInt(item[2], 10) === 1) && !!line.slice(item[0].length).trim());
}

const link = (href, kids) => h("a", { href, target: "_blank", rel: "noopener noreferrer" }, kids);

/* The text of one paragraph, cell or heading. */
function inline(s) {
  const out = [], open = [], brackets = [], count = {};      // out: words and nodes; open, brackets: places in it
  const ticks = new Map();                                   // length of a run of backticks -> where they are, and how far we are
  for (let i = s.indexOf("`"); i >= 0; ) {
    const n = runOf(s, i);
    if (!ticks.has(n)) ticks.set(n, { at: [], next: 0 });
    ticks.get(n).at.push(i);
    i = s.indexOf("`", i + n);
  }
  let words = "";
  const flush = () => { if (words) out.push(words); words = ""; };
  // what stood after a mark goes into one node that takes the place of the mark
  const wrap = (at, make) => {
    out[at] = make(out.splice(at + 1));
    while (brackets.length && brackets[brackets.length - 1] >= at) brackets.pop();
    while (open.length && open[open.length - 1].at >= at) count[open.pop().mark]--;
  };
  const matched = (re, i) => { re.lastIndex = i; return re.exec(s); };

  for (let i = 0; i < s.length; ) {
    const c = s[i];
    if (c === "\\" && PUNCT.test(s[i + 1] || "")) { words += s[i + 1]; i += 2; continue; }
    if (c === "\n" && (s[i - 1] === "\\" || (s[i - 1] === " " && s[i - 2] === " "))) {
      words = words.trimEnd();
      if (s[i - 1] === "\\") words = words.slice(0, -1);
      flush(); out.push(h("br")); i++; continue;
    }
    if (c === "`") {
      const n = runOf(s, i), same = ticks.get(n);
      while (same && same.next < same.at.length && same.at[same.next] <= i) same.next++;
      const end = same ? same.at[same.next] : undefined;
      if (end === undefined) { words += s.slice(i, i + n); i += n; continue; }
      let code = s.slice(i + n, end).replace(/\n/g, " ");
      if (code.startsWith(" ") && code.endsWith(" ") && code.trim()) code = code.slice(1, -1);
      flush(); out.push(h("code", {}, code)); i = end + n; continue;
    }
    if (c === "<") {
      const m = matched(ANGLE, i);
      if (m) { flush(); out.push(link(m[1], m[1])); i += m[0].length; continue; }
    }
    if (c === "[" && s[i - 1] !== "!") { flush(); brackets.push(out.length); out.push("["); i++; continue; }
    if (c === "]" && brackets.length) {
      const at = brackets.pop();
      if (s[i + 1] === "(") {
        let end = i + 2;
        // an address has few brackets in it: that also ends the look in "[a]([a]([a](…"
        for (let level = 0; end < s.length && end < i + 2000 && level < 4 && !SPACE.test(s[end]); end++) {
          if (s[end] === "(") level++;
          else if (s[end] === ")" && level-- === 0) break;
        }
        const href = s.slice(i + 2, end);
        if (s[end] === ")" && /^https?:\/\//i.test(href)) {
          flush();
          wrap(at, kids => link(href, kids.length ? kids.map(k => (k.tagName === "A" ? k.textContent : k)) : href));
          brackets.length = 0;               // no link in a link
          i = end + 1; continue;
        }
      }
    }
    if ((c === "h" || c === "H") && !WORD.test(s[i - 1] || "")) {
      const m = matched(brackets.length ? IN_BRACKETS : BARE, i);
      if (m) {
        // the full stop or bracket after an address is not part of it
        const url = m[0];
        let end = url.length, over = url.split(")").length - url.split("(").length;
        while (".,;:!?*_~".includes(url[end - 1]) || (url[end - 1] === ")" && over-- > 0)) end--;
        flush(); out.push(link(url.slice(0, end), url.slice(0, end))); i += end; continue;
      }
    }
    if (c === "*" || c === "_") {
      const n = runOf(s, i), before = s[i - 1] || " ", after = s[i + n] || " ";
      if (n > 3) { words += s.slice(i, i + n); i += n; continue; }
      const left = !SPACE.test(after) && (!PUNCT.test(after) || SPACE.test(before) || PUNCT.test(before));
      const right = !SPACE.test(before) && (!PUNCT.test(before) || SPACE.test(after) || PUNCT.test(after));
      const opens = left && (c === "*" || !right || PUNCT.test(before)), closes = right && (c === "*" || !left || PUNCT.test(after));
      let rest = n;
      if (!opens && !closes) { words += s.slice(i, i + n); i += n; continue; }
      flush();
      while (closes && rest) {
        const top = open[open.length - 1];
        const size = top && top.mark[0] === c && top.mark.length <= rest ? top.mark.length : rest > 1 && count[c + c] ? 2 : count[c] ? 1 : 0;
        if (!size) break;
        let k = open.length - 1;
        while (open[k].mark !== c.repeat(size)) k--;
        wrap(open[k].at, kids => h(size === 2 ? "strong" : "em", {}, kids));
        rest -= size;
      }
      while (opens && rest) {
        const mark = c.repeat(rest > 1 ? 2 : 1);
        if (open.length === DEPTH) count[open.shift().mark]--;      // the oldest stays as text
        open.push({ mark, at: out.length });
        count[mark] = (count[mark] || 0) + 1;
        out.push(mark);
        rest -= mark.length;
      }
      words = c.repeat(rest); i += n; continue;
    }
    words += c; i++;
  }
  flush();
  markAlone(out);
  return out;
}

// A link that is a line by itself, with at most punctuation beside it, is marked: a finger gets more room for it.
function markAlone(nodes) {
  let line = [];
  for (const n of [...nodes, null]) {
    if (n && n.tagName !== "BR") {
      if (typeof n !== "string" || /[^\s\p{P}]/u.test(n)) line.push(n);
      continue;
    }
    let one = line.length === 1 ? line[0] : null;
    while (one && (one.tagName === "STRONG" || one.tagName === "EM") && one.childNodes.length === 1) one = one.firstChild;
    if (one && one.tagName === "A") one.className = "alone";
    line = [];
  }
}

function list(lines, i, depth) {
  const first = ITEM.exec(lines[i]), indent = indentOf(lines[i]), numbered = /\d/.test(first[2]), items = [];
  let end = i;
  while (end < lines.length) {
    let at = end;
    while (at < lines.length && !lines[at].trim()) at++;
    const m = at < lines.length && ITEM.exec(lines[at]);
    if (!m || /\d/.test(m[2]) !== numbered || isRule(lines[at]) || indentOf(lines[at]) < indent || indentOf(lines[at]) >= indent + 2) break;
    const gap = indentOf(lines[at].slice(m[0].length)), column = indentOf(lines[at]) + m[2].length + (gap > 4 ? 1 : gap || 1);
    const body = [lines[at].slice(m[0].length).trimStart()];
    for (end = at + 1; end < lines.length; end++) {
      const line = lines[end];
      if (!line.trim()) {
        let next = end;
        while (next < lines.length && !lines[next].trim()) next++;
        if (next === lines.length || indentOf(lines[next]) < indent + 2) break;
        while (end < next - 1) { body.push(""); end++; }
        body.push("");
      } else if (indentOf(line) >= indent + 2) body.push(dedent(line, column));
      else if (!starts(lines, end) && !ITEM.test(line) && body[body.length - 1].trim()) body.push(line.trimStart());
      else break;
    }
    items.push(h("li", {}, blocks(body, depth + 1)));
  }
  const from = parseInt(first[2], 10);
  return [h(numbered ? "ol" : "ul", numbered && from !== 1 ? { start: from } : {}, items), end];
}

// what can be wider than the screen: the keyboard gets there to scroll it, and a screen reader says what it is
const wide = name => ({ tabindex: "0", role: "group", "aria-label": name });
const codeBlock = body => h("pre", wide("Code"), h("code", {}, body.join("\n")));

function blocks(lines, depth) {
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    let m;
    if (!line.trim()) i++;
    else if ((m = fenceOf(line))) {
      const mark = m[1], indent = indentOf(line), body = [];
      for (i++; i < lines.length; i++) {
        const t = lines[i].trim();
        if (indentOf(lines[i]) < 4 && t.startsWith(mark) && t === mark[0].repeat(t.length)) { i++; break; }
        body.push(dedent(lines[i], indent));
      }
      out.push(codeBlock(body));
    } else if ((m = HEAD.exec(line))) {
      let text = line.slice(m[0].length).trim(), end = text.length;
      while (text[end - 1] === "#") end--;
      if (!end || SPACE.test(text[end - 1] || "")) text = text.slice(0, end).trim();
      // under the reader's own headings
      out.push(h("h" + Math.min(6, m[1].length + 3), { class: "h" + m[1].length }, inline(text)));
      i++;
    } else if (isRule(line)) { out.push(h("hr")); i++; }
    else if (isTable(lines, i)) {
      const head = cells(line), rows = [];
      for (i += 2; i < lines.length && lines[i].includes("|") && !starts(lines, i); i++) rows.push(h("tr", {}, cells(lines[i]).map(c => h("td", {}, inline(c)))));
      out.push(h("div", { class: "scroll", ...wide("Table") }, h("table", {}, h("thead", {}, h("tr", {}, head.map(c => h("th", {}, inline(c))))), h("tbody", {}, rows))));
    } else if (depth < DEPTH && QUOTE.test(line)) {
      const body = [];
      for (; i < lines.length; i++) {
        if (QUOTE.test(lines[i])) body.push(lines[i].replace(/^ {0,3}> ?/, ""));
        else if (!starts(lines, i) && body[body.length - 1].trim()) body.push(lines[i]);
        else break;
      }
      out.push(h("blockquote", {}, blocks(body, depth + 1)));
    } else if (depth < DEPTH && ITEM.test(line)) {
      const [node, end] = list(lines, i, depth);
      out.push(node); i = end;
    } else if (indentOf(line) >= 4) {
      const body = [];
      for (; i < lines.length && (!lines[i].trim() || indentOf(lines[i]) >= 4); i++) body.push(dedent(lines[i], 4));
      while (!body[body.length - 1].trim()) body.pop();
      out.push(codeBlock(body));
    } else {
      const body = [line.trimStart()];
      for (i++; i < lines.length && !starts(lines, i); i++) body.push(lines[i].trimStart());
      out.push(h("p", {}, inline(body.join("\n").trimEnd())));
    }
  }
  return out;
}

export function markdown(text) {
  try { return blocks(String(text).split(/\r\n?|\n/), 0); }
  catch (e) { return [h("pre", {}, String(text))]; }
}
