/* Shared navigation menu: <app-menu></app-menu>
 *
 * To add a page, add one entry to PAGES. The current page is highlighted
 * automatically. On narrow screens the links collapse behind a ☰ button.
 */
const PAGES = [
  { href: "/",      label: "Procurar preços", icon: "🔎" },
  { href: "/novo",  label: "Novo gasto",      icon: "✏️" },
  { href: "/talao", label: "Talão (foto)",    icon: "📷" },
  { href: "/ficheiro", label: "Ficheiro",      icon: "📁" },
];

class AppMenu extends HTMLElement {
  connectedCallback() {
    const here = location.pathname.replace(/\.html$/, "").replace(/\/index$/, "/").replace(/(.)\/$/, "$1") || "/";
    const links = PAGES.map(p => {
      const current = p.href === here ? ' aria-current="page"' : "";
      return `<a href="${p.href}"${current}><span class="menu-icon" aria-hidden="true">${p.icon}</span>${p.label}</a>`;
    }).join("");
    const currentLabel = PAGES.find(p => p.href === here)?.label ?? "Menu";
    this.innerHTML = `
      <nav class="menu" aria-label="Páginas">
        <button type="button" class="menu-toggle" aria-expanded="false" aria-controls="menu-links">
          <span aria-hidden="true">☰</span> ${currentLabel}
        </button>
        <div class="menu-links" id="menu-links">${links}</div>
      </nav>`;
    const nav = this.querySelector("nav"), btn = this.querySelector(".menu-toggle");
    btn.addEventListener("click", () => {
      const open = nav.classList.toggle("open");
      btn.setAttribute("aria-expanded", open);
    });
    document.addEventListener("keydown", e => {
      if (e.key === "Escape" && nav.classList.contains("open")) { nav.classList.remove("open"); btn.setAttribute("aria-expanded", false); btn.focus(); }
    });
    document.addEventListener("click", e => {
      if (!this.contains(e.target)) { nav.classList.remove("open"); btn.setAttribute("aria-expanded", false); }
    });
  }
}
customElements.define("app-menu", AppMenu);
