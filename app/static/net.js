// Podgląd netto przed zamknięciem. Ostateczną wartość liczy serwer.
const form = document.querySelector("form[data-first]");
const output = form.querySelector("output");

function show() {
  const text = form.second_kg.value.replace(/\s/g, "");
  if (!/^\d{1,6}$/.test(text)) { output.textContent = "–"; return; }
  const difference = Number(form.dataset.first) - Number(text);
  const net = form.dataset.direction === "przyjecie" ? difference : -difference;
  output.textContent = net > 0
    ? String(net).replace(/\B(?=(\d{3})+$)/g, " ") + " kg"
    : "sprawdź masę";
}

form.second_kg.addEventListener("input", show);
show();
