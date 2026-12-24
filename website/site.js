const $ = (s) => document.querySelector(s);
const root = document.documentElement;
try {
  root.dataset.theme = localStorage.getItem("theme") || "light";
} catch {}
document.addEventListener("DOMContentLoaded", () => {
  $("#theme").onclick = () => {
    root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
    try {
      localStorage.setItem("theme", root.dataset.theme);
    } catch {}
  };
  function menu(open) {
    document.body.classList.toggle("open", open);
    $("#menu").setAttribute("aria-expanded", String(open));
  }
  $("#menu").onclick = () => menu(!document.body.classList.contains("open"));
  $("#shade").onclick = () => menu(false);
  $("#sidebar").onclick = () => menu(false);
  const here = $("nav [aria-current]");
  if (here && here.offsetTop > innerHeight - 100)
    $("#sidebar").scrollTop = here.offsetTop - 160;
  const toc = Array.from(document.querySelectorAll(".toc a"));
  function update() {
    let current = toc[0];
    for (const a of toc)
      if (
        document.getElementById(a.hash.slice(1)).getBoundingClientRect().top <
        120
      )
        current = a;
    for (const a of toc) a.classList.toggle("active", current === a);
  }
  update();
  window.addEventListener("scroll", update, { passive: true });
  for (const b of document.querySelectorAll(".copy")) {
    b.onclick = async () => {
      const block = b.closest(".snippet").querySelector("code");
      try {
        await navigator.clipboard.writeText(block.textContent);
        b.classList.add("done");
        b.setAttribute("aria-label", "Copied");
        setTimeout(() => {
          b.classList.remove("done");
          b.setAttribute("aria-label", "Copy code");
        }, 1700);
      } catch {
        window.getSelection().selectAllChildren(block);
        b.setAttribute("aria-label", "Code selected for manual copy");
      }
    };
  }
  const dialog = $("dialog"),
    input = $("dialog input"),
    list = $("#matches");
  let index, selected;
  function select(i) {
    const rows = list.children;
    if (!rows.length) return;
    selected = (i + rows.length) % rows.length;
    for (const row of rows)
      row.classList.toggle("selected", row === rows[selected]);
    rows[selected].scrollIntoView({ block: "nearest" });
  }
  function results() {
    if (!index) return;
    const words = input.value.toLowerCase().trim().split(/\s+/);
    const matches = index
      .map((entry) => {
        const score = words.map((w) =>
          entry.title.toLowerCase().includes(w)
            ? 5
            : entry.page.toLowerCase().includes(w)
              ? 3
              : entry.body.toLowerCase().includes(w)
                ? 1
                : 0,
        );
        return {
          entry,
          score: score.includes(0) ? 0 : score.reduce((a, b) => a + b),
        };
      })
      .filter((r) => r.score)
      .sort((a, b) => b.score - a.score);
    list.replaceChildren();
    for (const { entry } of matches.slice(0, 40)) {
      const link = document.createElement("a");
      link.href = entry.href;
      link.className = "match";
      const label = document.createElement("small");
      label.textContent = entry.page;
      link.append(label, entry.title);
      link.onclick = () => dialog.close();
      list.append(link);
    }
    if (!matches.length) list.textContent = "No matching sections";
    select(0);
  }
  $("#find").onclick = async () => {
    menu(false);
    dialog.showModal();
    input.focus();
    input.select();
    try {
      index ??= await fetch("/search.json").then((r) => r.json());
      results();
    } catch {
      list.textContent = "Unable to load the search index.";
    }
  };
  dialog.onclick = (e) => {
    if (e.target === dialog) dialog.close();
  };
  $(".query button").onclick = () => dialog.close();
  input.oninput = results;
  input.onkeydown = (e) => {
    if (["ArrowUp", "ArrowDown"].includes(e.key)) {
      e.preventDefault();
      select(selected + (e.key === "ArrowUp" ? -1 : 1));
    }
    if (e.key === "Enter") list.children[selected]?.click();
  };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") menu(false);
    if (
      !dialog.open &&
      (e.key === "/" || ((e.ctrlKey || e.metaKey) && e.key === "k"))
    ) {
      e.preventDefault();
      $("#find").click();
    }
  });
});
