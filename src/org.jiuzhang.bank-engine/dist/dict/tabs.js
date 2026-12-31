(function () { "use strict"; function DcTabs(tabBar, panelBox, options) { this.tabBar = tabBar; this.panelBox = panelBox; this.onChange = (options && options.onChange) || function () {}; this.tabs = []; this.activeKey = null; this._onKeydown = this._onKeydown.bind(this);
this.tabBar.addEventListener("keydown", this._onKeydown); }
DcTabs.prototype.has = function (key) { return this.tabs.some(function (tab) { return tab.key === key; }); }; DcTabs.prototype.get = function (key) { for (var i = 0; i < this.tabs.length; i += 1) { if (this.tabs[i].key === key) return this.tabs[i]; }
return null; }; DcTabs.prototype.open = function (key, title, render, options) { var tab = this.get(key); if (tab) { this.activate(key); return tab; }
var self = this; var shell = document.createElement("div"); shell.className = "dc-tab"; shell.setAttribute("data-active", "false"); var button = document.createElement("button"); button.type = "button"; button.className = "dc-tab-main"; button.id = "dcTab-" + key; button.setAttribute("role", "tab");
button.setAttribute("aria-selected", "false"); button.setAttribute("aria-controls", "dcPanel-" + key); button.tabIndex = -1; button.textContent = title; button.addEventListener("click", function () { self.activate(key); }); shell.appendChild(button); var pinned = !!(options && options.pinned);
var closer = null; if (!pinned) { closer = document.createElement("button"); closer.type = "button"; closer.className = "dc-tab-close"; closer.setAttribute("aria-label", "关闭页签 " + title); closer.textContent = "×"; closer.addEventListener("click", function (event) { event.stopPropagation();
self.close(key); }); shell.appendChild(closer); }
var panel = document.createElement("section"); panel.className = "dc-panel"; panel.id = "dcPanel-" + key; panel.setAttribute("role", "tabpanel"); panel.setAttribute("aria-labelledby", button.id); panel.hidden = true; tab = { key: key, title: title, shell: shell, button: button, closer: closer,
panel: panel, render: render, rendered: false, pinned: pinned
}; this.tabs.push(tab); this.tabBar.appendChild(shell); this.panelBox.appendChild(panel); this.activate(key); return tab; }; DcTabs.prototype.activate = function (key) { var tab = this.get(key); if (!tab) return; this.activeKey = key; this.tabs.forEach(function (item) {
var selected = item.key === key; item.shell.setAttribute("data-active", selected ? "true" : "false"); item.button.setAttribute("aria-selected", selected ? "true" : "false"); item.button.tabIndex = selected ? 0 : -1; item.panel.hidden = !selected; });
if (!tab.rendered && typeof tab.render === "function") { tab.rendered = true; tab.render(tab.panel, tab); }
tab.shell.scrollIntoView({ block: "nearest", inline: "nearest" }); this.onChange(key); }; DcTabs.prototype.close = function (key) { var tab = this.get(key); if (!tab || tab.pinned) return; var index = this.tabs.indexOf(tab); this.tabs.splice(index, 1);
if (tab.shell.parentNode) tab.shell.parentNode.removeChild(tab.shell); if (tab.panel.parentNode) tab.panel.parentNode.removeChild(tab.panel); if (this.activeKey === key) { var next = this.tabs[index] || this.tabs[index - 1] || this.tabs[0]; this.activeKey = null; if (next) { this.activate(next.key);
next.button.focus(); }
}
this.onChange(this.activeKey); }; DcTabs.prototype._onKeydown = function (event) { var keys = ["ArrowLeft", "ArrowRight", "Home", "End"]; if (keys.indexOf(event.key) === -1) return; var current = this.get(this.activeKey); if (!current || event.target !== current.button) return;
event.preventDefault(); var index = this.tabs.indexOf(current); var nextIndex = index; if (event.key === "ArrowRight") nextIndex = (index + 1) % this.tabs.length; if (event.key === "ArrowLeft") nextIndex = (index - 1 + this.tabs.length) % this.tabs.length; if (event.key === "Home") nextIndex = 0;
if (event.key === "End") nextIndex = this.tabs.length - 1; var next = this.tabs[nextIndex]; this.activate(next.key); next.button.focus(); }; window.DcTabs = DcTabs; })();
