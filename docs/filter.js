const cards = [...document.querySelectorAll(".card")];
const search = document.querySelector("#search");
const category = document.querySelector("#category");
const maturity = document.querySelector("#maturity");
// Names in the address, so a filtered view can be shared.
const controls = { q: search, category, status: maturity };

function filter() {
  let count = 0;
  const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
  for (const card of cards) {
    const shown =
      words.every((word) => card.dataset.search.includes(word)) &&
      (!category.value || card.dataset.category === category.value) &&
      (!maturity.value || card.dataset.maturity === maturity.value);
    card.hidden = !shown;
    count += Number(shown);
  }
  document.querySelector("#count").textContent = count + (count === 1 ? " project" : " projects");
  document.querySelector("#empty").hidden = count !== 0;
}

function remember() {
  const query = new URLSearchParams();
  for (const [name, control] of Object.entries(controls)) {
    if (control.value.trim()) query.set(name, control.value.trim());
  }
  history.replaceState(null, "", query.size ? "?" + query : location.pathname);
}

const saved = new URLSearchParams(location.search);
for (const [name, control] of Object.entries(controls)) {
  control.value = saved.get(name) ?? "";
  // A select ignores a value it does not list; fall back to showing everything.
  if (control.selectedIndex === -1) control.value = "";
  control.addEventListener("input", () => {
    filter();
    remember();
  });
}
filter();
