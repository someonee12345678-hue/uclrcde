"use strict";
(() => {
  const line = document.getElementById("vault-line");
  const field = document.getElementById("passphrase");
  document.getElementById("unlock").addEventListener("click", async () => {
    line.textContent = "Opening…";
    try {
      const reply = await fetch("/api/legal/app/workspace", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({op: "vault_unlock", passphrase: field.value})
      });
      const result = await reply.json();
      if (reply.ok && result.status === "OPEN") {
        window.location.assign("/");
        return;
      }
      line.textContent = result.reason || "That passphrase did not open the case database. Nothing was opened.";
    } catch (error) {
      line.textContent = "The app could not be reached. Nothing was opened.";
    }
    field.value = "";
  });
})();
