(() => {
  const root = document.querySelector("[data-public-calculator]");
  if (!root) return;
  const form = root.querySelector("[data-calculator-form]");
  const money = new Intl.NumberFormat("ro-RO", {style: "currency", currency: "RON"});
  const count = new Intl.NumberFormat("ro-RO");
  const field = (name) => form.elements.namedItem(name);
  const show = (name, value) => { root.querySelector(`[data-${name}]`).textContent = value; };

  function update() {
    show("unit-label", field("unit").value);
    const names = ["quantity", "size_a", "price_a", "size_b", "price_b"];
    const valid = names.every((name) => field(name).value !== "" && field(name).validity.valid);
    if (!valid) {
      ["a", "b"].forEach((option) => {
        ["unit-price", "packages", "total"].forEach((key) => show(`${key}-${option}`, "—"));
      });
      show("difference", "—");
      show("verdict", "Completează valori valide pentru a calcula costul.");
      return;
    }
    const quantity = Math.round(Number(field("quantity").value) * 1000);
    const costs = ["a", "b"].map((option) => {
      const size = Math.round(Number(field(`size_${option}`).value) * 1000);
      const price = Math.round(Number(field(`price_${option}`).value) * 100);
      const packages = Math.ceil(quantity / size);
      const total = packages * price;
      show(`unit-price-${option}`, money.format(price * 10 / size));
      show(`packages-${option}`, count.format(packages));
      show(`total-${option}`, money.format(total / 100));
      return total;
    });
    show("difference", money.format(Math.abs(costs[0] - costs[1]) / 100));
    show("verdict", costs[0] === costs[1]
      ? "Ambele oferte au același cost."
      : `Oferta ${costs[0] < costs[1] ? "A" : "B"} are costul mai mic.`);
  }

  form.addEventListener("input", update);
  form.addEventListener("change", update);
  update();
})();
