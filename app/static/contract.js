// Wybór kontraktu uzupełnia kontrahenta i gatunek. Zgodność i tak sprawdza serwer.
const select = document.querySelector("select[name=contract_id]");
const { partner_id: partner, commodity_id: commodity } = select.form;

select.addEventListener("change", () => {
  const option = select.selectedOptions[0];
  if (!option.value) return;
  partner.value = option.dataset.partner;
  commodity.value = option.dataset.commodity;
});

// Zmiana kontrahenta albo gatunku na inny niż w kontrakcie zdejmuje kontrakt.
for (const field of [partner, commodity]) {
  field.addEventListener("change", () => {
    const option = select.selectedOptions[0];
    if (option.value && (option.dataset.partner !== partner.value || option.dataset.commodity !== commodity.value)) {
      select.value = "";
    }
  });
}
