const cards = [...document.querySelectorAll(".card")];
const search = document.querySelector("#search");
const category = document.querySelector("#category");
const maturity = document.querySelector("#maturity");
function filter() {
  let count = 0;
  const query = search.value.trim().toLowerCase();
  for (const card of cards) {
    const shown = card.dataset.search.includes(query) &&
      (!category.value || card.dataset.category === category.value) &&
      (!maturity.value || card.dataset.maturity === maturity.value);
    card.hidden = !shown;
    count += Number(shown);
  }
  document.querySelector("#count").textContent = count + (count === 1 ? " project" : " projects");
  document.querySelector("#empty").hidden = count !== 0;
}
for (const control of [search, category, maturity]) control.addEventListener("input", filter);
