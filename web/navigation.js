/* Navigation between pages while retaining the active operational state.
   Payment operations and their permission checks remain in app.js. */
(() => {
  const sidebar = document.querySelector("#sidebar");
  const workspace = document.querySelector("#workspace");
  const group = document.querySelector("#alianzaMenuGroup");
  const groupButton = document.querySelector("#alianzaMenuButton");
  const submenu = document.querySelector("#alianzaSubmenu");
  const home = document.querySelector("#backButton");
  const openButton = document.querySelector("#openSidebarButton");
  const closeButton = document.querySelector("#closeSidebarButton");
  const collapseButton = document.querySelector("#collapseSidebarButton");
  const backdrop = document.querySelector("#sidebarBackdrop");
  const actions = [...document.querySelectorAll(".siesa-acciones .action-button")];
  const pageLinks = [...document.querySelectorAll("a[data-page]")];
  const pages = [...document.querySelectorAll(".workspace-page")];
  const pageTitle = document.querySelector("#pageTitle");
  const pageDescription = document.querySelector("#pageDescription");
  const alegraCards = [...document.querySelectorAll(".alegra-card")];
  const alegraLabels = { antiguo: "Alegra Antiguo", lidera: "Alegra Lidera", alianza: "Alegra Alianza", prosperar: "Alegra Prosperar", siesa: "Siesa Alianza" };
  const alegraViews = {
    pagos: { title: "Subir pagos", description: "Digita o pega los pagos como en la hoja y envíalos a Alegra." },
    registrados: { title: "Pagos registrados", description: "Pagos que Alegra confirmó, con quién los digitó y quién los envió." },
    informe: { title: "Informe", description: "Recibos registrados por mes: ingresos, egresos y total." },
  };
  const alegraGroups = [...document.querySelectorAll("[data-alegra-group]")];
  const homeLink = document.querySelector("#homeLink");
  const routes = {
    "/inicio": { id: "inicio", title: "Inicio", description: "Tus módulos de Siesa y Alegra, con lo que tienen pendiente." },
    "/configuracion": { id: "configuracion", title: "Configuración", description: "Apariencia y módulos de tu portal contable." },
    "/usuarios": { id: "usuarios", title: "Usuarios", description: "Personas con acceso a Siesa y Alegra. Solo los administradores las gestionan." },
    "/resumen": { id: "resumen", title: "Resumen operativo", description: "Estado de la conexión, pagos pendientes y pasos del proceso." },
    "/pagos": { id: "filas", title: "Subir pagos", description: "Revisa las filas de la hoja, valídalas y activa Siesa para crear los recibos de caja." },
    "/historico": { id: "historico", title: "Pagos registrados", description: "Recibos enviados a Siesa, sus confirmaciones y las coincidencias por revisar." },
  };
  const mobile = window.matchMedia("(max-width: 900px)");
  let expanded = true;
  let drawerOpen = false;
  let previousOverflow = null;
  let siesaStarted = false;

  function syncGroup() {
    const collapsed = !mobile.matches && document.body.classList.contains("lateral-colapsado");
    const visible = expanded && !collapsed;
    submenu.hidden = !visible;
    group.classList.toggle("grupo-lateral--abierto", visible);
    groupButton.setAttribute("aria-expanded", String(visible));
  }

  function syncDrawer() {
    const open = mobile.matches && drawerOpen;
    sidebar.classList.toggle("abierta", open);
    backdrop.classList.toggle("activo", open);
    sidebar.inert = mobile.matches && !open;
    workspace.inert = open;
    openButton.setAttribute("aria-expanded", String(open));
    if (open) {
      sidebar.setAttribute("role", "dialog");
      sidebar.setAttribute("aria-modal", "true");
      if (previousOverflow === null) previousOverflow = document.body.style.overflow;
      document.body.style.overflow = "hidden";
    } else {
      sidebar.removeAttribute("role");
      sidebar.removeAttribute("aria-modal");
      if (previousOverflow !== null) {
        document.body.style.overflow = previousOverflow;
        previousOverflow = null;
      }
    }
  }

  function closeDrawer(restoreFocus = true) {
    const wasOpen = drawerOpen;
    drawerOpen = false;
    syncDrawer();
    if (wasOpen && restoreFocus && mobile.matches) openButton.focus();
  }

  openButton.addEventListener("click", () => {
    drawerOpen = true;
    syncDrawer();
    closeButton.focus();
  });
  closeButton.addEventListener("click", () => closeDrawer());
  backdrop.addEventListener("click", () => closeDrawer());

  groupButton.addEventListener("click", () => {
    if (!mobile.matches && document.body.classList.contains("lateral-colapsado")) {
      document.body.classList.remove("lateral-colapsado");
      updateCollapseLabel();
      expanded = true;
    } else {
      expanded = !expanded;
    }
    syncGroup();
  });

  function updateCollapseLabel() {
    const collapsed = document.body.classList.contains("lateral-colapsado");
    const label = collapsed ? "Expandir menú" : "Contraer menú";
    collapseButton.setAttribute("aria-label", label);
    collapseButton.title = label;
  }

  collapseButton.addEventListener("click", () => {
    document.body.classList.toggle("lateral-colapsado");
    updateCollapseLabel();
    syncGroup();
  });

  function setAlegraGroup(groupElement, open) {
    const button = groupElement.querySelector(".alegra-grupo__boton");
    groupElement.querySelector(".grupo-lateral__menu").hidden = !open;
    groupElement.classList.toggle("grupo-lateral--abierto", open);
    button.setAttribute("aria-expanded", String(open));
  }

  // Empresas con la cuenta contable desactivada temporalmente: muestran un aviso en vez de abrirse.
  const disabledCompanies = new Set(["antiguo"]);
  const disabledDialog = document.querySelector("#alegraDesactivadaDialog");
  function showDisabled(name = "Alegra Antiguo") {
    if (!disabledDialog || disabledDialog.open) return;
    document.querySelector("#alegraDesactivadaTitulo").textContent = `${name} está desactivada`;
    document.querySelector("#alegraDesactivadaNombre").textContent = name;
    disabledDialog.showModal();
  }
  // Empresas de Siesa que aún no están habilitadas: solo muestran el aviso.
  for (const button of document.querySelectorAll("[data-desactivada]")) {
    button.addEventListener("click", () => showDisabled(button.dataset.desactivada));
  }
  document.querySelector("#alegraDesactivadaCerrar")?.addEventListener("click", () => disabledDialog.close());
  for (const groupElement of alegraGroups) {
    if (disabledCompanies.has(groupElement.dataset.alegraGroup)) {
      groupElement.classList.add("alegra-grupo--desactivada");
      groupElement.querySelector(".alegra-grupo__boton").title = "Desactivada temporalmente";
    }
  }

  for (const groupElement of alegraGroups) {
    groupElement.querySelector(".alegra-grupo__boton").addEventListener("click", () => {
      if (disabledCompanies.has(groupElement.dataset.alegraGroup)) { showDisabled(); return; }
      if (!mobile.matches && document.body.classList.contains("lateral-colapsado")) {
        document.body.classList.remove("lateral-colapsado");
        updateCollapseLabel();
        setAlegraGroup(groupElement, true);
        return;
      }
      setAlegraGroup(groupElement, groupElement.querySelector(".grupo-lateral__menu").hidden);
    });
  }

  function renderPage(focusHeading = false) {
    // Resultados y Datos de integración quedaron dentro de «Subir pagos».
    if (["/resultados", "/integracion"].includes(window.location.pathname)) window.history.replaceState({}, "", "/pagos" + window.location.search);
    // El activador Make se retiró: los pagos de Alegra se suben desde cada empresa.
    if (window.location.pathname === "/alegra") window.history.replaceState({}, "", "/inicio");
    const blocked = window.location.pathname.match(/^\/alegra\/([a-z]+)\//);
    if (blocked && disabledCompanies.has(blocked[1])) {
      window.history.replaceState({}, "", "/inicio");
      showDisabled();
    }
    const alegraMatch = window.location.pathname.match(/^\/alegra\/(antiguo|lidera|alianza|prosperar)\/(pagos|registrados|informe)$/);
    const siesaBeta = window.location.pathname === "/siesa/alianza/beta";
    const route = siesaBeta
      ? { id: "alegra-pagos", company: "siesa", title: "Subir pagos Beta", description: "Digita o pega los pagos como en Excel y envíalos a Siesa Alianza (versión de prueba)." }
      : alegraMatch
      ? { id: `alegra-${alegraMatch[2]}`, company: alegraMatch[1], title: alegraViews[alegraMatch[2]].title, description: alegraViews[alegraMatch[2]].description }
      : routes[window.location.pathname] || routes["/inicio"];
    let title = route.title;
    let description = route.description;
    if (route.id === "alegra") {
      const selectedCard = alegraCards.find(card => `#${card.id}` === window.location.hash) || alegraCards[0];
      if (window.location.hash !== `#${selectedCard.id}`) {
        window.history.replaceState({}, "", `/alegra${window.location.search}#${selectedCard.id}`);
      }
      for (const card of alegraCards) {
        card.hidden = card !== selectedCard;
        card.classList.toggle("alegra-card--selected", card === selectedCard);
      }
      title = selectedCard.querySelector("h3").textContent;
      description = "Activa esta cuenta con confirmación y una espera de 15 minutos entre órdenes.";
    }
    for (const page of pages) page.hidden = page.id !== route.id;
    pageTitle.textContent = title;
    pageDescription.textContent = description;
    const siesaPage = !["alegra", "configuracion", "usuarios", "inicio"].includes(route.id) && !route.company;
    document.title = `${title} | Avanzar`;
    const systemLabel = document.querySelector("#moduleSystemLabel");
    if (systemLabel) systemLabel.textContent = siesaPage ? "Siesa Alianza" : route.company ? alegraLabels[route.company] : route.id === "alegra" ? title : "Portal contable";
    const openCompany = route.company || (route.id === "alegra" ? window.location.hash.replace("#cuenta-", "") : "");
    for (const groupElement of alegraGroups) {
      const own = groupElement.dataset.alegraGroup === openCompany;
      if (own) setAlegraGroup(groupElement, true);
      groupElement.querySelector(".alegra-grupo__boton").classList.toggle("item-lateral--activo", own);
    }
    homeLink.classList.toggle("item-lateral--activo", route.id === "inicio");
    document.querySelector("#envPill").hidden = !siesaPage;
    const siesaBetaPage = route.company === "siesa";
    if (siesaBetaPage) { expanded = true; syncGroup(); }
    else if (!siesaPage) { expanded = false; syncGroup(); }
    if (route.id === "historico") window.dispatchEvent(new Event("siesa:history"));
    if (home) home.classList.toggle("item-lateral--activo", route.id === "resumen");
    groupButton.classList.toggle("item-lateral--activo", (siesaPage && route.id !== "resumen") || siesaBetaPage);
    for (const link of pageLinks) {
      const current = link.dataset.page === route.id && (route.id === "alegra"
        ? window.location.hash === `#cuenta-${link.dataset.account}`
        : route.company ? link.dataset.company === route.company : !link.dataset.account && !link.dataset.company);
      link.classList.toggle("subitem-lateral--activo", current && link.classList.contains("subitem-lateral"));
      if (link.classList.contains("item-lateral")) link.classList.toggle("item-lateral--activo", current);
      if (current) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    window.scrollTo({ top: 0, behavior: "instant" });
    if (focusHeading) pageTitle.focus({ preventScroll: true });
    window.dispatchEvent(new Event("portal:page"));
    if (siesaPage && !siesaStarted) {
      siesaStarted = true;
      showModule().catch(error => {
        setResult("No se pudo consultar el estado", error.message, ["Revisa la conexión y vuelve a consultar Sheets."], "warn");
      });
    }
  }

  function navigate(path, focusHeading = true) {
    if (window.location.pathname + window.location.search + window.location.hash !== path) window.history.pushState({}, "", path);
    closeDrawer(false);
    renderPage(focusHeading);
  }

  for (const link of pageLinks) {
    link.addEventListener("click", event => {
      if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      navigate(link.getAttribute("href"));
    });
  }

  window.addEventListener("popstate", () => {
    closeDrawer(false);
    renderPage(true);
  });
  window.addEventListener("hashchange", () => renderPage(true));

  for (const action of actions) {
    action.addEventListener("click", () => {
      // La respuesta aparece en esta misma página, debajo de los botones.
      const result = document.querySelector("#resultTitle");
      result.tabIndex = -1;
      result.closest(".operator-panel").scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  }

  document.addEventListener("keydown", event => {
    if (!mobile.matches || !drawerOpen) return;
    if (event.key === "Escape") {
      event.preventDefault();
      closeDrawer();
    } else if (event.key === "Tab") {
      const focusable = [...sidebar.querySelectorAll("button:not(:disabled), a[href], [tabindex='0']")]
        .filter(element => element.getClientRects().length && !element.closest("[hidden]"));
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  });

  mobile.addEventListener("change", () => {
    const focusWasInSidebar = sidebar.contains(document.activeElement);
    drawerOpen = false;
    syncDrawer();
    syncGroup();
    if (mobile.matches && focusWasInSidebar) openButton.focus();
  });

  syncDrawer();
  syncGroup();
  if (window.location.pathname === "/" || window.location.pathname === "/index.html") {
    window.history.replaceState({}, "", "/inicio" + window.location.search);
  }
  renderPage();
  // A page refresh resumes the original read sequence. Moving between pages
  // retains in-memory results and never repeats a payment operation.
})();
