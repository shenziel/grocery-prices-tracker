/* <pending-bar></pending-bar>: rows waiting in NovosGastos.xlsx to be copied to OneDrive.
 *
 * Shows the count, a download link and a "Já copiei" button that archives the
 * file (so the same rows are never copied twice). Pages call
 * document.dispatchEvent(new Event("pendentes-changed")) after saving rows.
 */
class PendingBar extends HTMLElement {
  connectedCallback() {
    this.refresh();
    document.addEventListener("pendentes-changed", () => this.refresh());
  }

  async refresh() {
    let d;
    try {
      const r = await fetch("/api/pendentes?limit=1");
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
      d = await r.json();
    } catch (e) {
      this.innerHTML = `<div class="pending-bar err">Linhas novas: erro — ${String(e.message).replace(/</g, "&lt;")}</div>`;
      return;
    }
    if (!d.count) {
      this.innerHTML = `<div class="pending-bar empty">Sem linhas por copiar. As linhas novas são gravadas em <b>${d.file}</b>, não no ficheiro original.</div>`;
      return;
    }
    this.innerHTML = `
      <div class="pending-bar">
        <span><b>${d.count}</b> linha${d.count === 1 ? "" : "s"} em <b>${d.file}</b> por copiar para o OneDrive</span>
        <a class="pb-btn" href="/api/pendentes/download" download>Descarregar</a>
        <button type="button" class="pb-btn secondary" id="pb-done">Já copiei — arquivar</button>
      </div>`;
    this.querySelector("#pb-done").addEventListener("click", () => this.archive(d));
  }

  async archive(d) {
    if (!confirm(`Confirma que as ${d.count} linhas de ${d.file} já foram copiadas para o ficheiro do OneDrive?\n\n` +
                 `O ficheiro passa para backups/ e a lista começa vazia.`)) return;
    const r = await fetch("/api/pendentes/arquivar", { method: "POST" });
    if (!r.ok) alert("Erro: " + ((await r.json().catch(() => ({}))).detail || r.statusText));
    document.dispatchEvent(new Event("pendentes-changed"));
  }
}
customElements.define("pending-bar", PendingBar);
