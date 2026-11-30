// Podgląd kwoty przed zapisem. Ostateczną wartość liczy serwer, w ten sam sposób.
const form = document.querySelector("form[data-kind]");
const output = form.querySelector("output");

function grosze(field, empty) {
  if (!field) return 0;
  const text = field.value.replace(/\s|zł/g, "");
  if (!text) return empty;
  const match = /^(\d{1,9})(?:[.,](\d{1,2}))?$/.exec(text);
  return match ? Number(match[1]) * 100 + Number((match[2] || "").padEnd(2, "0")) : NaN;
}

function show() {
  const fumigation = grosze(form.elements.fumigation, NaN);
  const deduction = grosze(form.elements.deduction, 0);
  let amount = fumigation;
  if (form.dataset.kind !== "gazowanie") {
    const price = form.dataset.price ? Number(form.dataset.price) : grosze(form.elements.price, NaN);
    amount = Math.floor((Number(form.dataset.net) * price + 500) / 1000) - fumigation - deduction;
  }
  if (Number.isNaN(amount)) { output.textContent = "–"; return; }
  const whole = String(Math.floor(Math.abs(amount) / 100)).replace(/\B(?=(\d{3})+$)/g, " ");
  const text = `${whole},${String(Math.abs(amount) % 100).padStart(2, "0")} zł`;
  const wePay = form.dataset.kind === "zakup" && amount >= 0;
  output.textContent = `${text} (${wePay ? "płacimy my" : "płaci kontrahent"})`;
}

form.addEventListener("input", show);
show();
