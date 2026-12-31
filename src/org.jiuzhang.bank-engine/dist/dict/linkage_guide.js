(function () { "use strict"; function el(tag, className, text) { var node = document.createElement(tag); if (className) node.className = className; if (text != null) node.textContent = text; return node; }
function span(prefix, isLast, blank) { var wrap = el("span", "dkl-guide"); wrap.setAttribute("aria-hidden", "true"); prefix.forEach(function (open) { wrap.appendChild(el("span", open ? "dkl-guide-seg" : "dkl-guide-seg dkl-guide-blank")); }); wrap.appendChild(el("span", "dkl-guide-cur"
+ (isLast ? " dkl-guide-last" : "")
+ (blank ? " dkl-guide-blank-cur" : ""))); return wrap; }
function lineEl(col, last) { var node = el("span", "dkl-guide-line" + (last ? " dkl-guide-line-last" : "")); node.setAttribute("aria-hidden", "true"); node.style.setProperty("--col", String(col)); return node; }
function lines(prefix, last) { var wrap = el("span", "dkl-guide-lines"); wrap.setAttribute("aria-hidden", "true"); prefix.forEach(function (open, col) { if (open) wrap.appendChild(lineEl(col, false)); }); if (last !== null && last !== undefined) { wrap.appendChild(lineEl(prefix.length, !!last)); }
return wrap; }
function childPrefix(prefix, isLast) { return prefix.concat([!isLast]); }
function opButton(text, danger, label, onClick) { var button = el("button", "dkl-op" + (danger ? " dkl-op-danger" : ""), text); button.type = "button"; button.setAttribute("aria-label", label); button.addEventListener("click", function (event) { event.stopPropagation(); onClick(button); });
return button; }
function empty(prefix, text, add) { var li = el("li", "dkl-empty"); var hasLine = prefix.length > 0; li.appendChild(lines(prefix, hasLine ? true : null)); li.appendChild(span(prefix, true, !hasLine)); li.appendChild(el("span", "dkl-empty-text", text)); if (add) {
li.appendChild(window.DcTreeAdd.emptyAdd(add)); }
return li; }
function ghost(prefix, text, label, onClick, last) { var isLast = last !== false; return window.DcTreeAdd.ghostRow({ text: text, label: label, lines: function () { return lines(prefix, isLast); }, guide: function () { return span(prefix, isLast, false); }, onClick: onClick
}); }
function nameButton(text, label, edit, toggle) { var button = el("button", "dkl-name", text); button.type = "button"; if (edit) { button.title = "双击改名"; button.setAttribute("aria-label", label + "：双击改名"); } else { button.setAttribute("aria-label", label); }
window.DcEntityShared.bindNodeClick(button, { toggle: toggle, edit: edit ? function () { edit(button); } : null
}); return button; }
function sort(value, label, apply) { return window.DcLinkageSort.chip(value, label, apply); }
window.DcLinkGuide = { span: span, lines: lines, childPrefix: childPrefix, empty: empty, ghost: ghost, nameButton: nameButton, opButton: opButton, sort: sort
}; })();
