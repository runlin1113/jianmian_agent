/* Focus remains inside visible dialogs; closing returns to the triggering control. */
export function installModalAccessibility() {
  let active = null;
  let previous = null;
  const focusable = () => active ? [...active.querySelectorAll("button,input,textarea,select,a[href],[tabindex]")]
    .filter(node => !node.disabled && node.getClientRects().length) : [];
  const sync = () => {
    const next = document.querySelector(".modal:not([hidden])");
    if (next === active) return;
    if (next) {
      previous = document.activeElement;
      active = next;
      active.setAttribute("role","dialog"); active.setAttribute("aria-modal","true");
      active.setAttribute("aria-label",active.querySelector(".modal-head b")?.textContent || "对话框");
      focusable()[0]?.focus();
    } else {
      active = null; previous?.focus(); previous = null;
    }
  };
  new MutationObserver(sync).observe(document.body,{subtree:true,attributes:true,attributeFilter:["hidden"]});
  document.addEventListener("keydown", event => {
    if (event.key !== "Tab" || !active) return;
    const nodes=focusable(), first=nodes[0], last=nodes.at(-1);
    if (!first) { event.preventDefault(); return; }
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
}
