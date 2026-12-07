const state = { items: [] };

function render() {
  const list = document.getElementById("items");
  list.innerHTML = state.items.map((i) => `<li>${i.name} x${i.qty}</li>`).join("");
  const sum = state.items.reduce((s, i) => s + i.price * i.qty, 0);
  document.getElementById("total").textContent = `Total: ${sum}`;
}

function addPen(target) {
  target.items.push({ name: "pen", price: 2, qty: 1 });
}

if (typeof document !== "undefined") {
  document.getElementById("add").addEventListener("click", () => {
    addPen(state);
    render();
  });
}

if (typeof module !== "undefined") {
  module.exports = { addPen };
}
