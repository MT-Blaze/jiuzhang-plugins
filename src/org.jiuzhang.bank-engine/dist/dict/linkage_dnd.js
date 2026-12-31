(function () { "use strict"; function closestItem(node, listEl) { while (node && node !== listEl) { if (node.nodeType === 1 && node.hasAttribute("data-id") && node.parentNode === listEl) return node; node = node.parentNode; }
return null; }
function currentIds(listEl) { return Array.prototype.map.call( listEl.querySelectorAll(":scope > [data-id]"), function (item) { return Number(item.getAttribute("data-id")); }
); }
function focusItem(item) { var target = item.querySelector("button") || item; if (typeof target.focus === "function") target.focus(); }
function attach(listEl, options) { var dragged = null; listEl.addEventListener("dragstart", function (event) { var item = closestItem(event.target, listEl); if (!item) return; dragged = item; item.classList.add("dkl-dragging"); if (event.dataTransfer) { event.dataTransfer.effectAllowed = "move";
try { event.dataTransfer.setData("text/plain", item.getAttribute("data-id")); } catch (error) {   }
}
}); listEl.addEventListener("dragover", function (event) { if (!dragged) return; event.preventDefault(); if (event.dataTransfer) event.dataTransfer.dropEffect = "move"; var target = closestItem(event.target, listEl); if (!target || target === dragged) return;
var rect = target.getBoundingClientRect(); var before = event.clientY - rect.top < rect.height / 2; listEl.insertBefore(dragged, before ? target : target.nextSibling); }); listEl.addEventListener("drop", function (event) { if (dragged) event.preventDefault(); });
listEl.addEventListener("dragend", function () { if (!dragged) return; dragged.classList.remove("dkl-dragging"); dragged = null; options.onOrder(currentIds(listEl)); }); listEl.addEventListener("keydown", function (event) {
if (!event.altKey || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) return; var item = closestItem(event.target, listEl); if (!item) return; event.preventDefault(); var prev = item.previousElementSibling; var next = item.nextElementSibling;
if (event.key === "ArrowUp" && prev && prev.hasAttribute("data-id")) { listEl.insertBefore(item, prev); }
if (event.key === "ArrowDown" && next && next.hasAttribute("data-id")) { listEl.insertBefore(next, item); }
focusItem(item); options.onOrder(currentIds(listEl)); }); }
window.DcDnd = { attach: attach, currentIds: currentIds }; })();
