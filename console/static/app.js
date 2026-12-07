"use strict";
const cmd = document.getElementById("install-command");
const copy = document.getElementById("copy-command");
if (copy && cmd) copy.addEventListener("click", async () => {
    cmd.select();
    const status = document.getElementById("copy-status");
    try {
        await navigator.clipboard.writeText(cmd.value);
        status.textContent = "已复制";
    } catch (_) {
        status.textContent = "已选中，请按 Ctrl+C 复制";
    }
});
// Do not interrupt editing or copying. Refresh only when the visible tab is idle.
setInterval(() => {
    if (document.hidden || document.querySelector("details[open]") ||
        ["INPUT","TEXTAREA","SELECT"].includes(document.activeElement?.tagName)) return;
    location.reload();
}, 15000);
