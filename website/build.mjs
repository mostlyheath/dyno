import {
  readFileSync,
  writeFileSync,
  copyFileSync,
  mkdirSync,
  rmSync,
} from "node:fs";
import { dirname, join } from "node:path";
import MarkdownIt from "markdown-it";
import hljs from "highlight.js";
import { faGithub } from "@fortawesome/free-brands-svg-icons";
import { instance } from "@viz-js/viz";

process.chdir(import.meta.dirname);
const base = "https://dyno.mostlyheath.com",
  repo = "https://github.com/mostlyheath/dyno";
const read = (file) => readFileSync(file, "utf8");
const write = (file, data) => {
  mkdirSync(dirname("dist/" + file), { recursive: true });
  writeFileSync("dist/" + file, data);
};
const groups = {
  "Start here": [
    ["", "Overview", "house", "docs/README.md"],
    ["getting-started", "Getting started", "rocket"],
    ["cli", "CLI reference", "square-terminal"],
  ],
  Evaluation: [
    ["experiments", "Experiments", "flask-conical"],
    ["industrial", "Industrial IoT", "factory"],
    ["portable", "Portable experiments", "package"],
    ["edge-evaluation", "Edge evaluation", "cpu"],
    ["creating-evals", "Custom tasks", "blocks"],
    ["ifeval", "Instruction following", "list-checks"],
    ["methodology", "Methodology", "scale"],
    [
      "comparison",
      "Example comparison",
      "chart-no-axes-combined",
      "examples/comparison.md",
    ],
  ],
  Project: [
    ["architecture", "Architecture", "workflow"],
    ["roadmap", "Roadmap", "map"],
    ["contributing", "Contributing", "git-pull-request", "CONTRIBUTING.md"],
    ["security", "Security", "shield-check", "SECURITY.md"],
    ["changelog", "Changelog", "history", "CHANGELOG.md"],
  ],
};
const pages = Object.entries(groups).flatMap(([group, items]) =>
  items.map(([slug, title, icon, file = "docs/" + slug + ".md"]) => ({
    group,
    title,
    icon,
    file,
    href: slug ? "/" + slug + "/" : "/",
  })),
);
const downloads = [
  "examples/experiment.json",
  "examples/custom_eval.py",
  "examples/chat.example.json",
  "examples/decision.example.json",
  "examples/profiles/iq9-geniex.json",
  "examples/profiles/iq9-llama.json",
  "examples/sensor-aliases.json",
  "docs/demo.png",
];
rmSync("dist", { recursive: true, force: true });
for (const f of downloads) write(f, readFileSync("../" + f));
for (const f of ["site.css", "site.js", "chip.svg", "mark.svg"])
  copyFileSync(f, "dist/" + f);
for (const family of ["Sans", "Mono"])
  for (const weight of family === "Sans"
    ? ["Regular", "SemiBold"]
    : ["Regular"]) {
    const name = "IBMPlex" + family + "-" + weight + "-Latin1.woff2";
    copyFileSync("../dyno/fonts/" + name, "dist/" + name);
  }
write(
  "licenses.txt",
  [
    "../dyno/fonts/OFL.txt",
    "node_modules/lucide-static/LICENSE",
    "node_modules/@fortawesome/free-brands-svg-icons/LICENSE.txt",
  ]
    .map(read)
    .join("\n\n"),
);
const github = `<svg viewBox="0 0 512 512" aria-hidden="true"><path fill="currentColor" d="${faGithub.icon[4]}"/></svg>`;
const icon = (name) =>
  read("node_modules/lucide-static/icons/" + name + ".svg").replace(
    "<svg",
    '<svg aria-hidden="true"',
  );
const md = new MarkdownIt(),
  esc = md.utils.escapeHtml;
const slugify = (value) =>
  value
    .toLowerCase()
    .replace(/[^\p{L}\p{N} _-]/gu, "")
    .replaceAll(" ", "-");
const viz = await instance();
// Render the two simple flowcharts in the guides at build time.
function chart(src) {
  const lines = src.trim().split("\n").slice(1);
  let dot =
    'digraph {graph [rankdir=TB bgcolor="transparent" pad=.15]; node [shape=box style="rounded,filled" fillcolor="#fffaf5" fontname="sans-serif"]; edge [color="#de510f" fontname="sans-serif" fontsize=11];';
  for (const line of lines) {
    const edge = line.replace(/(\w+)\[([^\]]+)\]/g, (_, key, label) => {
      dot += key + " [label=" + JSON.stringify(label) + "];";
      return key;
    });
    const m = edge
      .trim()
      .match(/^(\w+)\s+(?:-->(?:\|(.+)\|)?|-\.\s(.+)\s\.->)\s+(\w+)$/);
    if (!m) throw Error("Unknown diagram syntax: " + line);
    dot +=
      m[1] +
      " -> " +
      m[4] +
      " [label=" +
      JSON.stringify(m[2] || m[3] || "") +
      "];";
  }
  return (
    '<div class="diagram">' +
    viz
      .renderString(dot + "}", { format: "svg" })
      .replace(
        /^[\s\S]*?<svg/,
        '<svg role="img" aria-label="Evaluation flow"',
      ) +
    "</div>"
  );
}
md.renderer.rules.fence = (tokens, i) => {
  const { info, content } = tokens[i];
  if (info === "mermaid") return chart(content);
  const code = hljs.getLanguage(info)
    ? hljs.highlight(content, { language: info }).value
    : esc(content);
  return `<div class="snippet"><div><span>${icon(info === "sh" ? "terminal" : "file-text")}${info === "sh" ? "Terminal" : esc(info.toUpperCase())}</span><button class="copy" aria-label="Copy code">${icon("copy")}${icon("check")}</button></div><pre><code>${code.trimEnd()}</code></pre></div>`;
};
md.renderer.rules.table_open = () => '<div class="table"><table>';
md.renderer.rules.table_close = () => "</table></div>";
const urls = new Map(pages.map((p) => [p.file, p.href]));
urls.set("README.md", "/");
urls.set("dyno/experiment.py", "/experiments/");
urls.set("dyno/simulate.py", "/experiments/#simulate-routing-offline");
function url(from, href) {
  if (/^(https?:|#|mailto:)/.test(href)) return href;
  const [local, fragment] = href.split("#");
  const file = join(dirname(from), local);
  if (urls.has(file)) return urls.get(file) + (fragment ? "#" + fragment : "");
  if (downloads.includes(file)) return "/" + file;
  if (file.endsWith(".md")) throw Error("Missing page " + file);
  return repo + (file.endsWith("/") ? "/tree/main/" : "/blob/main/") + file;
}
const search = [];
function render(page) {
  let source = read("../" + page.file).replace(/^\[Documentation\].*$/gm, "");
  if (!page.href.slice(1)) {
    source =
      "# Dyno documentation\n\n## Run the offline demo\n\nFrom the [repository](https://github.com/mostlyheath/dyno) root with Python 3.9 or later, run the self-test and compare two scripted agents.\n\n" +
      read("../README.md").match(/```sh[\s\S]*?```/)[0] +
      "\n\nOpen **`runs/demo/report.html`**. The regression loses 8 of 48 trials. [Inspect a missed sensor reading](../examples/comparison.md) to see how the grader checks the agent’s actions.\n\n[Preview the trial report](demo.png)\n\n" +
      source.slice(source.indexOf("## Start with one question"));
  }
  if (page.href === "/")
    source = source.replace(
      "From a source checkout",
      "This walkthrough uses the development version of Dyno. Check for `experiment` in `python3 -m dyno --help` before continuing.\n\nFrom a source checkout",
    );
  const tokens = md.parse(source, {});
  page.toc = [];
  let section;
  for (const [i, t] of tokens.entries()) {
    if (t.type === "heading_open") {
      const title = tokens[i + 1].content;
      const id = slugify(title);
      t.attrSet("id", id);
      if (t.tag === "h1") page.heading = title;
      else if (t.tag === "h2") page.toc.push({ id, title });
      section = {
        title,
        page: page.title,
        href: page.href + (t.tag === "h1" ? "" : "#" + id),
        body: "",
      };
      search.push(section);
    }
    if (t.type === "inline") {
      section.body +=
        " " + t.content.replace(/\]\(.*?\)/g, "]").replaceAll("`", "");
      for (const child of t.children) {
        if (child.type === "link_open")
          child.attrSet("href", url(page.file, child.attrGet("href")));
      }
    }
  }
  return md.renderer.render(tokens, md.options, {});
}
function hero() {
  return `<section class="hero"><div><span class="eyebrow">Dyno documentation</span><h1>Evaluate AI<br>on the edge<span>.</span></h1><p>Compare rules, models and agents on the same tasks. Trace every decision and measure performance on your target hardware.</p></div><img src="/chip.svg" alt=""></section>
  <div class="cards">${["getting-started", "experiments", "edge-evaluation"]
    .map((slug, i) => {
      const p = pages.find((p) => p.href === "/" + slug + "/");
      return `<a href="${p.href}">${icon(p.icon)}${icon("arrow-up-right")}<strong>${p.title}</strong><span>${["Run your first evaluation", "Compare routing strategies", "Test on your own device"][i]}</span></a>`;
    })
    .join("")}</div>`;
}
function template(page, content) {
  const home = page.href === "/",
    index = pages.indexOf(page);
  const nav = Object.keys(groups)
    .map(
      (g) =>
        `<div class="navgroup"><h2>${g}</h2>${pages
          .filter((x) => x.group === g)
          .map(
            (p) =>
              `<a href="${p.href}" ${p === page ? 'aria-current="page"' : ""}>${icon(p.icon)}${p.title}</a>`,
          )
          .join("")}</div>`,
    )
    .join("");
  const brand =
    '<a class="brand" href="/"><img alt="" src="/mark.svg">dyno</a>';
  const adjacent = (p, dir) =>
    p
      ? `<a class="${dir}" href="${p.href}">${icon(dir === "Next" ? "arrow-right" : "arrow-left")}<span><small>${dir}</small>${p.title}</span></a>`
      : "";
  const dev = ["Experiments", "Edge evaluation", "CLI reference"].includes(
    page.title,
  );
  const title = esc(
    home ? "Dyno — Evaluate AI on the edge" : page.title + " · Dyno docs",
  );
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
  <title>${title}</title><meta name="description" content="${esc(page.heading)}. Documentation for Dyno, a lightweight evaluation harness for AI on the edge.">
  <link rel="canonical" href="${base + page.href}"><link rel="icon" href="/mark.svg"><link rel="stylesheet" href="/site.css"><script src="/site.js"></script></head>
  <body class="${home ? "home" : ""}"><a class="skip" href="#content">Skip to content</a>
  <header><div class="top">
  <button id="menu" aria-label="Toggle navigation" aria-expanded="false" aria-controls="sidebar">${icon("menu")}</button>${brand}<span class="divider"></span><a class="docs" href="/">Docs</a><a class="version" href="/changelog/">0.1.0 dev</a>
  <button id="find" aria-label="Search documentation">${icon("search")}<span>Search docs</span><kbd>/</kbd></button>
  <a class="git" href="${repo}" aria-label="Dyno on GitHub">${github}<span>GitHub</span>${icon("arrow-up-right")}</a>
  <button id="theme" aria-label="Switch color theme">${icon("moon")}${icon("sun")}</button></div></header>
  <div class="layout"><div id="shade"></div><nav id="sidebar" aria-label="Documentation">${nav}</nav>
  <main id="content">${home ? hero() : `<div class="crumb">${esc(page.group)} ${icon("chevron-right")} ${page.title}</div>`}
  <article>${dev ? content.replace("</h1>", '</h1><aside class="note">Development preview · The experiment, analyze and simulate commands require a checkout that lists them in <code>dyno --help</code>.</aside>') : content}</article>
  <div class="pager">${adjacent(pages[index - 1], "Previous")}${adjacent(pages[index + 1], "Next")}</div>
  <footer>Dyno <span>·</span> <a href="${repo}/blob/main/LICENSE">Apache 2.0</a> <span>·</span> <a href="/licenses.txt">Font and icon licenses</a></footer></main>
  ${!home && page.toc.length ? `<aside class="toc"><h2>On this page</h2>${page.toc.map((h) => `<a href="#${h.id}">${esc(h.title)}</a>`).join("")}</aside>` : ""}
  </div><dialog aria-label="Search docs"><div class="query">${icon("search")}<input type="search" aria-label="Search docs" placeholder="Search docs…" autocomplete="off"><button aria-label="Close search">${icon("x")}</button></div><div id="matches"></div></dialog></body></html>`;
}
for (const p of pages)
  write(p.href.slice(1) + "index.html", template(p, render(p)));
write("search.json", JSON.stringify(search));
write(
  "404.html",
  template(
    {
      title: "Page not found",
      heading: "Page not found",
      group: "Dyno",
      href: "/404/",
      toc: [],
    },
    '<h1>Page not found</h1><p><a href="/">Return to the documentation</a> or search for another topic.</p>',
  ),
);
write(
  "sitemap.xml",
  '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' +
    pages.map((p) => "<url><loc>" + base + p.href + "</loc></url>").join("") +
    "</urlset>",
);
write(
  "_headers",
  "/*\n  X-Content-Type-Options: nosniff\n  Referrer-Policy: strict-origin-when-cross-origin\n  Content-Security-Policy: default-src 'self'; script-src 'self' https://static.cloudflareinsights.com; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'\n",
);
console.log("Built " + pages.length + " documentation pages");
